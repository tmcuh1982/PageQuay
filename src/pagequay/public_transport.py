"""Public-read transport. Obscura gets document bytes via CDP, no outbound socket."""

import asyncio
import json
import os
import shutil
import sys
import tempfile
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from urllib.parse import urldefrag, urljoin

import httpx
from playwright.async_api import Error as BrowserError

from .errors import PQError
from .navigation import exact_error, require_https, utc_now
from .network_diagnostics import network_refusal

MAX_RESOURCE = 8 * 1024 * 1024
MAX_PAGE_TRANSFER = 96 * 1024 * 1024


class ObscuraUnavailable(Exception):
    """The local executable or its sandbox could not start."""


async def read_bounded(response, limit):
    body = bytearray()
    async for chunk in response.aiter_raw(65536):
        if len(body) + len(chunk) > limit:
            raise PQError("RESOURCE_LIMIT", "Public resource exceeds the read budget", 413)
        body.extend(chunk)
    return bytes(body)


class PublicRelay:
    def __init__(self, client, network, job, url):
        self.url = url
        self.main_response = None
        self.user_agent = None
        self.refusals = []
        self.client, self.network, self.job = client, network, job
        self.bytes = 0
        self.requests = 0
        self.pending = set()
        self.slots = asyncio.Semaphore(8)
        self.denied = 0
        self.main_error = None

    def refuse(self, req, page, error):
        self.denied += 1
        if len(self.refusals) < 32:
            self.refusals.append(network_refusal(req, page, error))

    async def route(self, route):
        task = asyncio.current_task()
        self.pending.add(task)
        req = route.request
        try:
            self.requests += 1
            if len(self.pending) > 128 or self.requests > 1500 or self.bytes >= MAX_PAGE_TRANSFER:
                raise PQError("RESOURCE_LIMIT", "Public read request budget exhausted", 413)
            async with self.slots:
                self.job.check_authorization()
                if req.method not in {"GET", "HEAD"}:
                    raise PQError(
                        "NAVIGATION_BLOCKED",
                        "Public reader accepts GET and HEAD",
                        403,
                        details={"cause": "public_read_method"},
                    )
                require_https(req.url)
                main = req.is_navigation_request() and req.frame == req.frame.page.main_frame
                if main and urldefrag(req.url)[0] != urldefrag(self.url)[0]:
                    raise exact_error(req.url)
                await self.network.resolve(req.url)
                # Build a fresh request so browser cookies, ambient credentials, and
                # cookies accumulated by the HTTP client cannot cross requests.
                headers = {
                    k: v
                    for k, v in req.headers.items()
                    if k in {"accept", "accept-language", "range", "user-agent", "origin"}
                }
                headers["accept-encoding"] = "identity"
                headers["user-agent"] = self.user_agent
                request = httpx.Request(req.method, req.url, headers=headers)
                response = await self.client.send(request, stream=True)
                try:
                    if main:
                        self.main_response = {
                            "url": str(response.url),
                            "http_status": response.status_code,
                            "content_type": response.headers.get("content-type", "")[:256],
                            "observed_at": utc_now(),
                        }
                        if response.status_code == 429:
                            raise PQError(
                                "RATE_LIMITED", "Upstream document returned HTTP 429", 429
                            )
                        if response.headers.get("cf-mitigated") == "challenge":
                            raise PQError(
                                "CHALLENGE_REQUIRED", "Public page requires human verification", 403
                            )
                    if 300 <= response.status_code < 400 and response.headers.get("location"):
                        target = urljoin(req.url, response.headers["location"])
                        if main:
                            raise exact_error(target, "REDIRECT_BLOCKED")
                        require_https(target)
                        await self.network.resolve(target)
                    body = await read_bounded(response, MAX_RESOURCE)
                    self.bytes += len(body)
                    if self.bytes > MAX_PAGE_TRANSFER:
                        raise PQError(
                            "RESOURCE_LIMIT", "Public read transfer budget exhausted", 413
                        )
                    filtered = {
                        k: v
                        for k, v in response.headers.items()
                        if k
                        not in {"transfer-encoding", "connection", "set-cookie", "content-length"}
                    }
                    await route.fulfill(status=response.status_code, headers=filtered, body=body)
                finally:
                    await response.aclose()
        except (PQError, httpx.HTTPError, BrowserError, ValueError) as exc:
            with suppress(BrowserError):
                if req.is_navigation_request() and req.frame == req.frame.page.main_frame:
                    self.main_error = (
                        exc
                        if isinstance(exc, PQError)
                        else PQError(
                            "UPSTREAM_UNAVAILABLE", "Public document transport failed", 502
                        )
                    )
                error = (
                    exc
                    if isinstance(exc, PQError)
                    else PQError("UPSTREAM_UNAVAILABLE", "Resource unavailable", 502)
                )
                self.refuse(req, req.frame.page, error)
                await route.abort()
        finally:
            self.pending.discard(task)

    async def stop(self):
        for task in list(self.pending):
            task.cancel()
        await asyncio.gather(*list(self.pending), return_exceptions=True)


@asynccontextmanager
async def obscura_page(pw, executable, relay):
    binary = str(executable) if executable else shutil.which("obscura")
    if (
        sys.platform != "darwin"
        or not binary
        or not os.access(binary, os.X_OK)
        or not os.access("/usr/bin/sandbox-exec", os.X_OK)
    ):
        raise ObscuraUnavailable()
    binary = str(await asyncio.to_thread(Path(binary).resolve))
    with tempfile.TemporaryDirectory() as work:
        work = str(await asyncio.to_thread(Path(work).resolve))
        ready = Path(work) / "ready"
        # Restricted file access and loopback listening only. All web traffic must
        # be explicitly fulfilled by the Python relay via the existing CDP connection.
        profile = f"""(version 1)(allow default)
        (deny network*)(deny process-fork)(deny appleevent-send)
        (deny file-read* (subpath "/Users") (subpath "/Volumes")
                         (subpath "/private") (subpath "/opt"))
        (deny file-write*)(allow file-read-metadata)
        (allow file-read* (subpath "/System") (subpath "/usr") (subpath "/Library/Apple")
          (subpath "/private/var/db/timezone") (subpath "/private/preboot") (subpath "/dev")
          (literal {json.dumps(binary)}) (subpath {json.dumps(work)}))
        (allow file-write* (subpath {json.dumps(work)}) (literal "/dev/null"))
        (allow network-bind (local tcp "localhost:*"))
        (allow network-inbound (local tcp "localhost:*"))"""
        proc = await asyncio.create_subprocess_exec(
            "/usr/bin/sandbox-exec",
            "-p",
            profile,
            binary,
            "serve",
            "--host",
            "127.0.0.1",
            "--port",
            "0",
            "--ready-file",
            str(ready),
            cwd=work,
            env={"HOME": work, "TMPDIR": work, "PATH": "/usr/bin:/bin"},
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        browser = None
        try:
            try:
                async with asyncio.timeout(8):
                    while not ready.exists():
                        if proc.returncode is not None:
                            raise ObscuraUnavailable()
                        await asyncio.sleep(0.05)
                    info = json.loads(ready.read_bytes())
                    port = info["port"]
                    if (
                        info["pid"] != proc.pid
                        or info["host"] != "127.0.0.1"
                        or type(port) is not int
                        or not 0 < port < 65536
                    ):
                        raise ObscuraUnavailable()
                    browser = await pw.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
                    context = browser.contexts[0]
                    await context.route("**/*", relay.route)
                    page = await context.new_page()
            except (TimeoutError, BrowserError, OSError, ValueError, KeyError) as exc:
                raise ObscuraUnavailable() from exc
            yield page
        finally:
            await relay.stop()
            if browser:
                with suppress(BrowserError, TimeoutError):
                    await asyncio.wait_for(browser.close(), 2)
            if proc.returncode is None:
                with suppress(ProcessLookupError):
                    proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), 2)
            except TimeoutError:
                with suppress(ProcessLookupError):
                    proc.kill()
                await proc.wait()
