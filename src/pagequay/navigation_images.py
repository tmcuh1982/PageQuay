"""Passive, opt-in collection of approved main-frame image responses."""

import base64
import hashlib
import re
from contextlib import suppress

from playwright.async_api import Error

from .errors import PQError
from .image_validator import validate_image


def targets(header, body):
    if not header:
        return ()
    values = header.split(",")
    if (
        len(values) > 32
        or body.expected_url != body.url
        or body.allow_redirects
        or not body.url.startswith("https://")
        or any(not re.fullmatch("[a-f0-9]{64}", v) for v in values)
    ):
        raise PQError("INVALID_INPUT", "Exact HTTPS navigation and image digests required")
    return tuple(sorted(set(values)))


T8_PAGE = "https://www.keenon.com/spa/product/T8"
T8_FILES = {
    "https://storage.keenon.cn/uploads/20260722/a26e84c58078c4dcd193e527492f6081.jpg": (
        "bdd0ef24a68aa01d990fb2895cc8c7a52931bf5bd75022f1fa3f3367e338e035"
    ),
    "https://storage.keenon.cn/uploads/20260416/65498a39f57bb67ad72cc24f501581f8.webp": (
        "f06e130bb828fdadd6c0f23706bd82c72fc5c055f83a411a48f2632c89fa3f88"
    ),
}


def passive_key(page, url):
    path, _, query = url.partition("?")
    if (
        page == T8_PAGE
        and path in T8_FILES
        and re.fullmatch(r"sign=[0-9a-fA-F]{32}&t=[0-9a-fA-F]{8}", query)
    ):
        return hashlib.sha256(("passive-v1:" + page + ":" + path).encode()).hexdigest()
    return None


class Images:
    def __init__(self, wanted, url):
        self.wanted = wanted
        self.url = url
        self.bindings = {}
        self.pending = {}
        self.ready = {}
        self.seen = set()
        self.document = None
        self.used = False

    async def attach(self, session):
        self.session = session
        session.on("Network.requestWillBeSent", self.request)
        session.on("Network.responseReceived", self.response)
        session.on("Network.loadingFinished", self.finished)
        await session.send(
            "Network.enable", {"maxTotalBufferSize": 16000000, "maxResourceBufferSize": 5000000}
        )

    def request(self, e):
        rid = e["requestId"]
        self.pending.pop(rid, None)
        req = e["request"]
        url = req["url"]
        doc = (e.get("frameId"), e.get("loaderId"))
        if e.get("type") == "Document":
            if self.document and doc[0] == self.document[0]:
                self.used = True
            if not self.document and url == self.url and all(doc) and "redirectResponse" not in e:
                self.document = doc
            return
        if (
            self.used
            or not self.document
            or doc != self.document
            or e.get("type") != "Image"
            or req["method"] != "GET"
            or "redirectResponse" in e
            or not url.startswith("https://")
            or e.get("documentURL") != self.url
        ):
            return
        key = hashlib.sha256(url.encode()).hexdigest()
        scope = passive_key(self.url, url)
        if scope in self.wanted and key not in self.wanted:
            self.bindings[key] = scope
        if key in self.wanted or key in self.bindings:
            if key in self.seen:
                self.ready.pop(key, None)
                self.pending = {k: v for k, v in self.pending.items() if v[0] != key}
                return
            self.seen.add(key)
            self.pending[rid] = (key, None)

    def response(self, e):
        rid = e["requestId"]
        if rid not in self.pending:
            return
        key, _ = self.pending.pop(rid)
        r = e["response"]
        mime = r["mimeType"]
        if (
            r["status"] == 200
            and not r.get("fromServiceWorker")
            and not r.get("fromDiskCache")
            and mime in ("image/jpeg", "image/png", "image/webp")
            and hashlib.sha256(r["url"].encode()).hexdigest() == key
            and not {"content-range", "content-encoding"} & {k.lower() for k in r["headers"]}
        ):
            self.pending[rid] = (key, mime)

    def finished(self, e):
        key, mime = self.pending.pop(e["requestId"], (None, None))
        if mime and 0 < e["encodedDataLength"] <= 5000000:
            self.ready[key] = (e["requestId"], mime)

    async def export(self, browser, project, tab, job, data):
        nav = tab.evidence.snapshot()
        if (
            self.used
            or not self.ready
            or tab.owner_key_id != job.key_id
            or not job.key_id
            or nav["requested_url"] != self.url
            or nav["final_url"] != self.url
            or nav["http_status"] != 200
            or nav["redirect_chain"]
        ):
            return {}
        self.used = True
        rows = []
        total = 0
        for key, (rid, mime) in list(self.ready.items()):
            job.check_authorization()
            job.manager.auth.authorize({"id": job.key_id}, project, "browser:interact")
            with suppress(Error, ValueError, PQError):
                body = await self.session.send("Network.getResponseBody", {"requestId": rid})
                if not body["base64Encoded"]:
                    continue
                raw = base64.b64decode(body["body"], validate=True)
                total += len(raw)
                if total > 12000000:
                    break
                await validate_image(raw, mime)
                if nav != tab.evidence.snapshot():
                    return {}
                job.check_authorization()
                artifact = browser.artifacts.put(project, raw, mime, image=True)
                rows.append(
                    dict(
                        **artifact,
                        asset_sha256=key,
                        passive_scope=self.bindings.get(key),
                        sha256=hashlib.sha256(raw).hexdigest(),
                        redirect_chain=[],
                        http_status=200,
                        job_id=job.id,
                        request_id=job.request_id,
                        tab_id=tab.id,
                        frame_id=self.document[0],
                        network_request_id=rid,
                        original_bytes=True,
                    )
                )
        return {
            "navigation_images": dict(
                contract="pagequay-navigation-images/1",
                navigation_id=nav["navigation_id"],
                html_sha256=hashlib.sha256(data.encode()).hexdigest(),
                tab_id=tab.id,
                images=rows,
            )
        }
