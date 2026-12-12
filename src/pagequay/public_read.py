"""Anonymous public page acquisition with a bounded media-based browser fallback."""

import asyncio
import hashlib
import json
from contextlib import asynccontextmanager
from urllib.parse import urldefrag, urlsplit
from urllib.robotparser import RobotFileParser

import httpx
from playwright.async_api import Error as BrowserError
from playwright.async_api import async_playwright

from .browser import challenge_detected
from .errors import PQError
from .frame_context import register_frame_selector
from .navigation import NavigationEvidence, exact_error, redirect_guard, require_https, utc_now
from .network import EgressProxy
from .page_reader import isolated_read
from .public_transport import ObscuraUnavailable, PublicRelay, obscura_page, read_bounded
from .storage import uid
from .structured import extract_structured

MEDIA = """async function(decodeBudget) {
  const images = document.images;
  const owners = document.querySelectorAll('iframe,frame');
  const relevant = el => !el.closest('[hidden],[aria-hidden="true"]') &&
    getComputedStyle(el).display !== 'none' && getComputedStyle(el).visibility !== 'hidden';
  let expected = 0, missing = 0; const slots=[], sample=[];
  for (let i=0; i<Math.min(images.length,512); i++) {
    const img = images[i];
    if (!relevant(img) || !(img.currentSrc || img.getAttribute('src') ||
          img.getAttribute('srcset') || img.getAttribute('data-src'))) continue;
    if (img.naturalWidth === 1 && img.naturalHeight === 1 &&
        img.width <= 1 && img.height <= 1) continue;
    expected++;
    if (!img.complete || img.naturalWidth <= 1 || img.naturalHeight <= 1) missing++;
    else if (sample.length < decodeBudget) sample.push(img);
  }
  for (let i=0; i<Math.min(owners.length,32); i++) {
    const f=owners[i], box=f.getBoundingClientRect();
    if (relevant(f) && box.width>1 && box.height>1 &&
        (f.getAttribute('src') || f.getAttribute('data-src') || f.hasAttribute('srcdoc')))
      slots.push(i);
  }
  const decoded = await Promise.all(sample.map(async img => {
    try {
      return await Promise.race([img.decode().then(() => true),
        new Promise(resolve => setTimeout(() => resolve(false), 1200))]);
    } catch { return false; }
  }));
  return JSON.stringify({value:{images_expected:expected,images_missing:missing,
    decode_checked:sample.length,decode_failed:decoded.filter(ok => !ok).length,
    slots,limited:images.length>512 || owners.length>32}});
}"""


async def check_public_robots(client, url, user_agent):
    robots = f"https://{urlsplit(url).netloc}/robots.txt"
    try:
        # Construct a request explicitly, without the client's ambient cookie jar.
        response = await client.send(
            httpx.Request(
                "GET", robots, headers={"user-agent": user_agent, "accept-encoding": "identity"}
            ),
            stream=True,
        )
        try:
            status = response.status_code
            evidence = dict(
                status="checked",
                url=robots,
                http_status=status,
                observed_at=utc_now(),
                user_agent=user_agent,
                content_type=response.headers.get("content-type", "")[:256],
            )
            if status in {401, 403}:
                raise PQError("ROBOTS_DENIED", "Robots access refused", 403, details=evidence)
            if status in {404, 410}:
                return dict(evidence, allowed=True, basis="robots_not_found")
            if status == 429:
                raise PQError(
                    "RATE_LIMITED", "Upstream robots returned HTTP 429", 429, details=evidence
                )
            if status != 200 or not evidence["content_type"].lower().startswith("text/plain"):
                raise PQError(
                    "ROBOTS_UNAVAILABLE", "Robots plain text unavailable", 503, details=evidence
                )
            if response.headers.get("content-encoding", "identity").lower() != "identity":
                raise PQError("ROBOTS_UNAVAILABLE", "Unexpected robots encoding", 503)
            raw = await read_bounded(response, 65536)
        finally:
            await response.aclose()
    except httpx.HTTPError as exc:
        raise PQError("ROBOTS_UNAVAILABLE", "Robots request failed", 503) from exc
    parser = RobotFileParser(robots)
    parser.parse(raw.decode("utf-8-sig", errors="replace").splitlines())
    if not parser.can_fetch(user_agent, url):
        raise PQError("ROBOTS_DENIED", "Robots disallows this URL", 403, details=evidence)
    return dict(
        evidence, allowed=True, basis="robots_rules", body_sha256=hashlib.sha256(raw).hexdigest()
    )


@asynccontextmanager
async def chromium_page(pw, proxy, relay):
    address = f"http://127.0.0.1:{proxy.port}"
    browser = await pw.chromium.launch(
        channel="chromium",
        headless=True,
        chromium_sandbox=True,
        proxy={"server": address, "bypass": "<-loopback>"},
        ignore_default_args=[f"--proxy-server={address}"],
        args=[
            f"--proxy-server={proxy.browser_proxy_rules}",
            "--disable-quic",
            "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
            "--disable-background-networking",
        ],
    )
    try:
        context = await browser.new_context(
            accept_downloads=False, service_workers="block", viewport={"width": 1280, "height": 900}
        )
        page = await context.new_page()

        async def guard(route):
            req = route.request
            try:
                relay.job.check_authorization()
                require_https(req.url)
                if req.method not in {"GET", "HEAD"}:
                    raise PQError(
                        "NAVIGATION_BLOCKED",
                        "Public reader accepts GET and HEAD",
                        403,
                        details={"cause": "public_read_method"},
                    )
                if req.is_navigation_request() and req.frame == req.frame.page.main_frame:
                    if req.frame.page != page or urldefrag(req.url)[0] != urldefrag(relay.url)[0]:
                        raise exact_error(req.url)
                await relay.network.resolve(req.url)
            except PQError as exc:
                if req.is_navigation_request() and req.frame == page.main_frame:
                    relay.main_error = exc
                relay.refuse(req, page, exc)
                await route.abort()
            else:
                await route.continue_()

        await context.route("**/*", guard)
        async with redirect_guard(
            page, relay.network, expected_url=relay.url, allow_redirects=False, https_only=True
        ) as errors:
            try:
                yield page
            finally:
                if errors:
                    raise errors[0]
    finally:
        await browser.close()


async def inspect_media(page, snapshot, check, engine):
    """Match each visible iframe owner to the actual child artifact, including nested frames."""
    live = [page.main_frame, *(f for f in page.frames if f != page.main_frame)]
    artifacts = {entry["frame_id"]: entry for entry in snapshot["frames"]}
    identities = {frame: f"f{index}" for index, frame in enumerate(live)}
    queue = [page.main_frame]
    counts = dict(
        images_expected=0,
        images_missing=0,
        decode_checked=0,
        decode_failed=0,
        frames_expected=0,
        frames_readable=0,
        frames_missing=0,
        limited=snapshot["frame_limit_reached"],
    )
    while queue:
        check()
        parent = queue.pop()
        try:
            probe = await isolated_read(
                page, MEDIA, 12 - counts["decode_checked"], frame=parent, max_bytes=2048
            )
        except (BrowserError, TimeoutError):
            counts["limited"] = True
            continue
        except PQError as exc:
            if exc.code not in {"UNAVAILABLE", "TIMEOUT"}:
                raise
            counts["limited"] = True
            continue
        counts["decode_checked"] += probe["decode_checked"]
        counts["decode_failed"] += probe["decode_failed"]
        counts["images_expected"] += probe["images_expected"]
        counts["images_missing"] += probe["images_missing"]
        counts["limited"] |= probe["limited"]
        for index in probe["slots"]:
            if counts["frames_expected"] >= 32:
                counts["limited"] = True
                break
            counts["frames_expected"] += 1
            owner = None
            try:
                owner = await parent.locator("iframe,frame").nth(index).element_handle(timeout=500)
                child = await owner.content_frame() if owner else None
                entry = artifacts.get(identities.get(child), {})
                doc = entry.get("document") or {}
                if entry.get("status") == "extracted" and any(
                    doc.get(field)
                    for field in ("blocks", "images", "controls", "tables", "visuals")
                ):
                    counts["frames_readable"] += 1
                    queue.append(child)
                else:
                    counts["frames_missing"] += 1
            except BrowserError:
                counts["frames_missing"] += 1
            finally:
                if owner:
                    await owner.dispose()
    counts["hidden_web_frames"] = sum(
        item.get("reason") == "hidden_frame" and urlsplit(item["url"]).scheme in {"http", "https"}
        for item in snapshot["frames"]
    )
    counts["reasons"] = media_reasons(counts, snapshot, engine)
    return counts


def media_reasons(counts, snapshot, engine):
    reasons = []
    if counts["images_missing"] or counts["decode_failed"]:
        reasons.append("incomplete_images")
    if counts["frames_missing"] or any(f["status"] == "unavailable" for f in snapshot["frames"]):
        reasons.append("incomplete_iframes")
    elif engine == "obscura" and not counts["frames_expected"] and counts["hidden_web_frames"]:
        # Its layout can classify a mounted third-party form as zero-sized.
        reasons.append("iframe_visibility_unverified")
    if counts["limited"] or "images" in snapshot.get("truncation_reasons", []):
        reasons.append("inventory_limit")
    return reasons


async def attempt(engine, pw, proxy, client, manager, project, url, job):
    relay = PublicRelay(client, proxy.policy, job, url)
    runner = (
        obscura_page(pw, manager.settings.obscura_executable, relay)
        if engine == "obscura"
        else chromium_page(pw, proxy, relay)
    )
    async with runner as page:
        evidence = NavigationEvidence(page)
        agent = await page.evaluate("navigator.userAgent")
        relay.user_agent = agent
        robots = await check_public_robots(client, url, agent)
        job.check_authorization()
        try:
            response = await page.goto(
                url,
                wait_until="domcontentloaded",
                timeout=manager.db.policy(project).navigation_timeout_seconds * 1000,
            )
        finally:
            if relay.main_error:
                raise relay.main_error
        loaded_id = evidence.navigation_id
        manager._upstream_limit(response)
        status = (
            relay.main_response["http_status"]
            if relay.main_response
            else (response.status if response else None)
        )
        if status is None or not 200 <= status < 300:
            raise PQError(
                "UPSTREAM_UNAVAILABLE",
                "Public document did not return success",
                502,
                details={"http_status": status},
            )
        if await challenge_detected(page, evidence=evidence):
            raise PQError("CHALLENGE_REQUIRED", "Public page requires human verification", 403)
        for fraction in (0, 0.25, 0.5, 0.75, 1, 0):
            await page.evaluate(
                "f => window.scrollTo(0, f * document.documentElement.scrollHeight)", fraction
            )
            await asyncio.sleep(0.8)
        await asyncio.sleep(4)
        checkpoint = evidence.checkpoint(url)
        if evidence.navigation_id != loaded_id:
            raise PQError("NAVIGATION_CHANGED", "Main document changed after navigation", 409)

        def check():
            job.check_authorization()
            evidence.verify(checkpoint, url)
            if relay.main_error:
                raise relay.main_error

        check()
        if await challenge_detected(page, evidence=evidence):
            raise PQError("CHALLENGE_REQUIRED", "Public page requires human verification", 403)
        snapshot = await extract_structured(
            page, max_bytes=manager.settings.max_content_bytes, check=check
        )
        check()
        if snapshot["url"] != url:
            raise exact_error(snapshot["url"])
        media = await inspect_media(page, snapshot, check, engine)
        if await challenge_detected(page, evidence=evidence):
            raise PQError("CHALLENGE_REQUIRED", "Public page requires human verification", 403)
        check()
        navigation = evidence.snapshot()
        if response and response.url == url and navigation["http_status"] is None:
            navigation.update(
                http_status=response.status,
                http_status_reason=None,
                content_type=response.headers.get("content-type"),
                main_document_response={
                    "url": response.url,
                    "http_status": response.status,
                    "content_type": response.headers.get("content-type"),
                    "observed_at": navigation["observed_at"],
                },
            )
        if relay.main_response:
            snapshot["relay_main_document_response"] = relay.main_response
        snapshot.update(
            navigation=navigation,
            robots=robots,
            captured_at=utc_now(),
            network_policy={
                "dns": "all_addresses_public",
                "connect": "validated_literal_ip",
                "websockets": "blocked",
                "refused_requests": relay.denied,
                "refusals": relay.refusals,
                "refusals_truncated": relay.denied > len(relay.refusals),
            },
        )
        snapshot["partial"] |= bool(relay.denied or media["reasons"])
        if media["reasons"]:
            snapshot["truncation_reasons"].append("media_incomplete")
        return snapshot, media


async def select_reader(run, attempts):
    for engine in ("obscura", "chromium"):
        row = {"engine": engine}
        attempts.append(row)
        try:
            snapshot, media = await run(engine)
        except ObscuraUnavailable:
            if engine != "obscura":
                raise
            row["reasons"] = ["engine_unavailable"]
            continue
        except PQError as exc:
            row["error"] = exc.code
            raise
        row.update(media)
        if engine == "chromium" or not media["reasons"]:
            return snapshot, dict(
                engine=engine, media_complete=not media["reasons"], attempts=attempts
            )
    raise RuntimeError("No public reader selected")


async def read_public_page(manager, project, url, job):
    proxy = EgressProxy(manager.network_factory(manager.db.policy(project)))
    async with manager.public_reader_slot(project, proxy):
        try:
            address = await proxy.start()
            async with (
                async_playwright() as pw,
                httpx.AsyncClient(
                    proxy=address, trust_env=False, timeout=15, follow_redirects=False
                ) as client,
            ):
                await register_frame_selector(pw)

                async def run(engine):
                    job.check_authorization()
                    return await attempt(engine, pw, proxy, client, manager, project, url, job)

                attempts = []
                job.partial_result = {"attempts": attempts}
                snapshot, routing = await select_reader(run, attempts)
        finally:
            await proxy.close()
    job.check_authorization()
    aid = uid()
    snapshot.update(artifact_id=aid, browser_routing=routing)
    data = json.dumps(snapshot, ensure_ascii=False, allow_nan=False).encode()
    artifact = manager.artifacts.put(project, data, "application/json", artifact_id=aid)
    job.uncommitted_artifact = aid
    return {**artifact, "browser_routing": routing, "navigation": snapshot["navigation"]}
