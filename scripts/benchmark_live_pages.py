"""Paired cold, live macOS browser measurements on five public manufacturer pages."""

import argparse
import asyncio
import ctypes
import hashlib
import io
import json
import re
import socket
import subprocess
import tempfile
import time
from collections import Counter
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import httpx
from benchmark_browser_memory import sample_tree
from PIL import Image, UnidentifiedImageError
from playwright.async_api import Error as BrowserError
from playwright.async_api import async_playwright

from pagequay.frame_context import register_frame_selector
from pagequay.network import EgressProxy, NetworkPolicy
from pagequay.page_reader import read_page
from pagequay.settings import Policy

SITES = {
    "Oz": (
        "https://www.naio-technologies.com/oz/",
        {
            "GNSS RTK": r"GNSS\s*RTK",
            "8 h": r"\b8\s*h\b",
            "60 kg": r"\b60\s*kg",
            "100 cm": r"100\s*cm",
        },
    ),
    "Unitree": (
        "https://www.unitree.com/g1/",
        {
            "G1 EDU": r"G1\s*EDU",
            "poids avec batterie": r"weight\s*\(with battery\)",
            "charge du bras": r"arm maximum payload",
        },
    ),
    "Ottano": (
        "https://carbonix.com.au/ottano/",
        {
            "Ottano": r"Ottano",
            "voilure fixe": r"fixed[ -]wing",
            "VTOL": r"VTOL",
            "6,5 m": r"6[.,]5\s*m\b",
        },
    ),
    "AgXeed": (
        "https://www.agxeed.com/",
        {"AgBot T2 5 Series": r"AgBot T2 5 Series", "attelage trois points": r"3.point linkage"},
    ),
    "Clearpath": (
        "https://clearpathrobotics.com/husky-a300-unmanned-ground-vehicle-robot/",
        {
            "Husky A300": r"Husky A300",
            "2 m/s": r"2\s*m/s",
            "100 kg": r"100\s*kg",
            "ROS 2": r"ROS\s*2",
            "IP54": r"IP54",
        },
    ),
}
PROBE = Path(__file__).with_name("live_document_probe.js").read_text()
IMAGE_TEST = """async () => {
  const imgs = Array.from(document.images)
    .filter(i => i.complete && i.naturalWidth>1 && i.naturalHeight>1).slice(0,12);
  return await Promise.all(imgs.map(async img => {
    let decode = 'unavailable', pixels = false;
    if (typeof img.decode === 'function') {
      try {decode = await Promise.race([img.decode().then(()=>'ok'),
        new Promise(r => setTimeout(()=>r('timeout'),1200))]);}
      catch {decode='error';}
    }
    try {
      const c=document.createElement('canvas');c.width=12;c.height=12;
      const ctx=c.getContext('2d');ctx.drawImage(img,0,0,12,12);
      const d=ctx.getImageData(0,0,12,12).data;
      const colors=new Set();
      for(let j=0;j<d.length;j+=4) if(d[j+3]) colors.add((d[j]<<16)+(d[j+1]<<8)+d[j+2]);
      pixels=colors.size>1;
    } catch {}
    return {decode,pixels};
  }));
}"""
BLOCK = """() => new RegExp(
 'just a moment|verify you are human|confirm you are human|checking your browser|'
 +'vérifiez que vous êtes humain','i').test(
    document.title+' '+(document.body?.innerText || '').slice(0,1800))"""
FRAME = """() => ({url: location.href, text:(document.body?.innerText || '').trim().slice(0,1600),
    title:document.title.slice(0,160), media:document.querySelectorAll('video,audio').length})"""


async def allowed(proxy_url, url, agent):
    origin = urlsplit(url)
    robots = f"{origin.scheme}://{origin.netloc}/robots.txt"
    async with httpx.AsyncClient(proxy=proxy_url, trust_env=False, timeout=12) as client:
        response = await client.get(robots, headers={"User-Agent": agent})
    if response.status_code in {404, 410}:
        return True
    if response.status_code != 200 or "text/plain" not in response.headers.get("content-type", ""):
        return False
    rules = RobotFileParser(robots)
    rules.parse(response.text.splitlines())
    return rules.can_fetch(agent, url)


def launch(engine, binary, port, tmp, proxy, url):
    if engine == "chromium":
        cmd = [
            binary,
            "--headless",
            f"--user-data-dir={tmp}",
            "--no-first-run",
            "--disable-background-networking",
            "--no-default-browser-check",
            "--disable-quic",
            "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
            f"--proxy-server={proxy.browser_proxy_rules}",
            "--proxy-bypass-list=<-loopback>",
            "--remote-debugging-address=127.0.0.1",
            f"--remote-debugging-port={port}",
            "about:blank",
        ]
    else:
        profile = f"""(version 1)(allow default)(deny network*)
        (allow network-inbound (local tcp "localhost:{port}"))
        (allow network-bind (local tcp "localhost:{port}"))
        (allow network-outbound (remote tcp "localhost:{proxy.port}"))
        (allow network-outbound (remote unix-socket (path "/private/var/run/mDNSResponder")))
        (deny file-read* (subpath "/Users"))(deny file-write*)(allow file-write* (subpath "{tmp}"))
        (allow file-write* (literal "/dev/null"))(deny process-fork)(deny appleevent-send)"""
        cmd = [
            "/usr/bin/sandbox-exec",
            "-p",
            profile,
            binary,
            "serve",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--proxy",
            url,
        ]
    return subprocess.Popen(
        cmd,
        cwd=tmp,
        env={"HOME": tmp, "TMPDIR": tmp, "PATH": "/usr/bin:/bin"} if engine == "obscura" else None,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def error_code(exc):
    return getattr(exc, "code", None) or type(exc).__name__


async def frame_inventory(page):
    frames = [f for f in page.frames if f != page.main_frame]
    records = []
    for frame in frames[:24]:
        record = {"host": urlsplit(frame.url).hostname or "", "state": "unreadable"}
        try:
            d = await asyncio.wait_for(frame.evaluate(FRAME), 1.5)
            t = d["text"]
            record["host"] = urlsplit(d["url"]).hostname or ""
            if not d["url"].startswith(("https://", "http://")):
                record["state"] = "local_document"
            elif re.search(
                "verify you are human|sign in to confirm|video unavailable|error 153|"
                "player configuration error|checking your browser",
                t,
                re.I,
            ):
                record["state"] = "notice"
            else:
                record["state"] = "text" if t else "empty"
            record["text_chars_capped"] = len(t)
            record["media_elements"] = d["media"]
        except (BrowserError, TimeoutError, ValueError):
            pass
        records.append(record)
    return {"attached": len(frames), "inspected": records}


async def inspect_assets(page, responses, row):
    # Reuse completed browser requests, without refetching from Python.
    urls = await page.evaluate("""() => [...new Set(Array.from(document.images)
        .map(i=>i.currentSrc || i.src).filter(u=>/^https?:/.test(u)))].sort()""")
    assets = []
    row["image_selection"] = counts = {
        "dom_urls": len(urls),
        "matched_response": 0,
        "raster_type": 0,
        "bounded_size": 0,
    }
    eligible_types = {"image/png", "image/jpeg", "image/webp", "image/avif", "image/gif"}
    for url in urls:
        res = responses.get(url)
        if res is None:
            continue
        counts["matched_response"] += 1
        headers = res.headers
        size = headers.get("content-length", "")
        if headers.get("content-type", "").split(";")[0] not in eligible_types:
            continue
        counts["raster_type"] += 1
        if not size.isdecimal():
            try:
                sizes = await asyncio.wait_for(res.request.sizes(), 0.6)
                size = str(sizes["responseBodySize"])
            except (BrowserError, TimeoutError, KeyError):
                continue
        if not size.isdecimal() or not 0 < int(size) <= 2_000_000:
            continue
        counts["bounded_size"] += 1
        record = {"url_sha256": hashlib.sha256(url.encode()).hexdigest()}
        try:
            body = await asyncio.wait_for(res.body(), 3)
            if not 0 < len(body) <= 2_000_000:
                raise ValueError("Body size outside test budget")
            with Image.open(io.BytesIO(body)) as img:
                if img.width * img.height > 16_000_000:
                    raise ValueError("Pixel budget exceeded")
                img.load()
                record.update(
                    sha256=hashlib.sha256(body).hexdigest(),
                    dimensions=list(img.size),
                    format=img.format,
                )
        except (BrowserError, TimeoutError, ValueError, OSError, UnidentifiedImageError) as exc:
            record["error"] = error_code(exc)
        assets.append(record)
        if len(assets) == 6:
            break
    return assets


async def paint(page):
    try:
        png = await asyncio.wait_for(page.screenshot(type="png", timeout=6000), 8)
        with Image.open(io.BytesIO(png)) as capture:
            capture.load()
            colors = len(capture.convert("RGB").resize((64, 45)).getcolors(64 * 45))
            return {"dimensions": list(capture.size), "sampled_colors": colors}
    except (BrowserError, TimeoutError, OSError) as exc:
        return {"error": error_code(exc)}


async def inspect(page, url, fields, row, assets):
    network = Counter()
    responses = {}

    def response(res):
        if (
            assets
            and res.request.resource_type == "image"
            and res.status == 200
            and len(responses) < 512
        ):
            responses[res.url] = res
        if res.request.resource_type in {"document", "image", "script"}:
            group = "2xx" if 200 <= res.status < 300 else "other"
            network[f"{res.request.resource_type}_{group}"] += 1

    page.on("response", response)
    page.on("pageerror", lambda _: network.update(["page_errors"]))
    try:
        try:
            res = await page.goto(url, wait_until="domcontentloaded", timeout=30000)
            row["http_status"] = res.status if res else None
        except BrowserError as exc:
            row["navigation_error"] = error_code(exc)
        if not page.url.startswith(("http://", "https://")):
            row["status"] = "no_document"
            return
        if await page.evaluate(BLOCK):
            row["status"] = "challenge"
            return
        # Same scroll schedule exercises native lazy loading without interacting with controls.
        scroll = []
        for fraction in (0, 0.25, 0.5, 0.75, 1, 0):
            pos = await page.evaluate(
                """p=>{let h=Math.max(0,document.documentElement.scrollHeight-innerHeight);
                window.scrollTo(0,h*p);return Math.round(window.scrollY)}""",
                fraction,
            )
            scroll.append(pos)
            await asyncio.sleep(0.8)
        row["scroll_peak_px"] = max(scroll)
        await asyncio.sleep(4)
        if await page.evaluate(BLOCK):
            row["status"] = "challenge"
            return
        captured = await page.evaluate(PROBE)
        current = captured.pop("url")
        row["exact_url"] = current == url
        row["observed_path"] = urlsplit(current).path[:160]
        row["document"] = captured
        row["frames"] = await frame_inventory(page)
        try:
            tests = await asyncio.wait_for(page.evaluate(IMAGE_TEST), 4)
            row["decode_test"] = {
                "tested": len(tests),
                "decode_ok": sum(t["decode"] == "ok" for t in tests),
                "canvas_verified": sum(t["pixels"] for t in tests),
                "decode_states": dict(Counter(t["decode"] for t in tests)),
            }
        except (BrowserError, TimeoutError) as exc:
            row["decode_test"] = {"error": error_code(exc)}
        if assets:
            row["paint"] = await paint(page)
            row["image_bodies"] = await inspect_assets(page, responses, row)
        if current != url or page.url != url:
            row["status"] = "scope_changed"
            return
        text = await asyncio.wait_for(read_page(page, "text"), 12)
        if page.url != url:
            row["status"] = "scope_changed"
            return
        row["text_chars"] = len(text)
        if assets and "unitree.com" in urlsplit(url).netloc:
            flat = " ".join(text.split())
            evidence = {}
            for label in ("Weight (With Battery)", "Arm Maximum Payload", "Battery Life"):
                pos = flat.casefold().find(label.casefold())
                if pos >= 0:
                    evidence[label] = flat[pos : pos + 92]
            row["unitree_excerpt"] = evidence
        row["fields"] = [k for k, pattern in fields.items() if re.search(pattern, text, re.I)]
        row["status"] = "read"
    finally:
        row["network_events"] = dict(network)


async def trial(pw, engine, binary, site, pair, usage, assets, canonical):
    url, fields = SITES[site]
    if site == "Unitree" and canonical:
        url = url.rstrip("/")
    row = {
        "pair": pair,
        "site": site,
        "engine": engine,
        "url": url,
        "utc": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    proxy = EgressProxy(NetworkPolicy(Policy()))
    try:
        proxy_url = await proxy.start()
        with tempfile.TemporaryDirectory() as tmp:
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            proc = launch(engine, binary, port, tmp, proxy, proxy_url)
            samples = []

            async def monitor():
                while proc.poll() is None:
                    s = await asyncio.to_thread(sample_tree, proc.pid, usage)
                    if s:
                        samples.append(s)
                    await asyncio.sleep(0.12)

            sampler = None
            browser = None
            try:
                async with asyncio.timeout(90):
                    while True:
                        if proc.poll() is not None:
                            raise RuntimeError("browser exited")
                        try:
                            _, w = await asyncio.open_connection("127.0.0.1", port)
                        except OSError:
                            await asyncio.sleep(0.1)
                            continue
                        w.close()
                        await w.wait_closed()
                        break
                    browser = await pw.chromium.connect_over_cdp(
                        f"http://127.0.0.1:{port}", timeout=12000
                    )
                    ctx = browser.contexts[0]
                    page = ctx.pages[0] if ctx.pages else await ctx.new_page()
                    await page.set_viewport_size({"width": 1280, "height": 900})
                    ua = await page.evaluate("navigator.userAgent")
                    if not await allowed(proxy_url, url, ua):
                        row["status"] = "robots_unavailable_or_denied"
                    else:
                        sampler = asyncio.create_task(monitor())
                        start = time.monotonic()
                        try:
                            await inspect(page, url, fields, row, assets)
                        finally:
                            row["seconds"] = round(time.monotonic() - start, 1)
            except Exception as exc:
                row.update(status="error", error=error_code(exc))
            finally:
                if sampler:
                    sampler.cancel()
                    with suppress(asyncio.CancelledError, RuntimeError):
                        await sampler
                if samples:
                    row["memory"] = {
                        "footprint_peak_mib": round(max(s[1] for s in samples) / 2**20, 1),
                        "rss_peak_mib": round(max(s[0] for s in samples) / 2**20, 1),
                        "processes_max": max(s[2] for s in samples),
                        "samples": len(samples),
                    }
                if browser:
                    with suppress(BrowserError, TimeoutError):
                        await asyncio.wait_for(browser.close(), 3)
                if proc.poll() is None:
                    proc.terminate()
                try:
                    await asyncio.to_thread(proc.wait, 4)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    await asyncio.to_thread(proc.wait)
    finally:
        await proxy.close()
    return row


async def main(args):
    usage = ctypes.CDLL("/usr/lib/libproc.dylib").proc_pid_rusage
    usage.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
    usage.restype = ctypes.c_int
    async with async_playwright() as pw:
        await register_frame_selector(pw)
        engines = [
            ("chromium", pw.chromium.executable_path),
            ("obscura", str(args.obscura.resolve())),
        ]
        for pair in range(args.first, args.first + args.pairs):
            for i, site in enumerate(args.sites):
                for engine, binary in engines if (pair + i) % 2 else reversed(engines):
                    row = await trial(
                        pw, engine, binary, site, pair, usage, args.assets, args.canonical_unitree
                    )
                    print(json.dumps(row, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--obscura", type=Path, required=True)
    parser.add_argument(
        "--assets", action="store_true", help="Also capture viewport and verify network image bytes"
    )
    parser.add_argument(
        "--canonical-unitree", action="store_true", help="Test the no-slash G1 URL independently"
    )
    parser.add_argument("--pairs", type=int, default=3)
    parser.add_argument("--first", type=int, default=1)
    parser.add_argument("--sites", nargs="+", choices=list(SITES), default=list(SITES))
    asyncio.run(main(parser.parse_args()))
