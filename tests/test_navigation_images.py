import hashlib
import io
from unittest.mock import Mock

import pytest
from PIL import Image
from playwright.async_api import async_playwright

from pagequay.errors import PQError
from pagequay.navigation_images import Images, targets


def test_exact():
    with pytest.raises(PQError):
        targets(
            "a" * 64,
            Mock(url="https://site.test", expected_url="https://site.test", allow_redirects=True),
        )


async def test_passive():
    url = "https://site.test/"
    asset = url + "a.png?sig=secret"
    key = hashlib.sha256(asset.encode()).hexdigest()
    data = io.BytesIO()
    Image.new("RGB", (32, 32), "red").save(data, "PNG")
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        page = await browser.new_page()
        calls = []

        async def route(r):
            calls.append(r.request.url)
            if r.request.url == url:
                await r.fulfill(
                    content_type="text/html",
                    body='<img src="a.png?sig=secret"><img src="other.png">',
                )
            else:
                await r.fulfill(content_type="image/png", body=data.getvalue())

        await page.route("**/*", route)
        images = Images([key], url)
        await images.attach(await page.context.new_cdp_session(page))
        await page.goto(url)
        tab = Mock(owner_key_id="owner")
        tab.evidence.snapshot.return_value = dict(
            requested_url=url,
            final_url=url,
            http_status=200,
            redirect_chain=[],
            navigation_id="nav",
        )
        job = Mock(key_id="owner")
        service = Mock()
        service.artifacts.put.return_value = {}
        out = await images.export(service, {}, tab, job, "html")
        assert out["navigation_images"]["images"][0]["asset_sha256"] == key
        assert "secret" not in str(out)
        assert not await images.export(service, {}, tab, job, "html")
        service.artifacts.put.assert_called_once_with({}, data.getvalue(), "image/png", image=True)
        assert calls.count(asset) == 1
        await browser.close()


def test_passive_scope():
    from pagequay.navigation_images import T8_PAGE, T8_FILES, passive_key

    for path in T8_FILES:
        url = path + "?sign=" + "a" * 32 + "&t=0123abcd"
        assert passive_key(T8_PAGE, url)
        for bad in (
            url + "&other=x",
            url.replace("cn/", "cn.example/"),
            url.replace("uploads", "upload"),
            path,
        ):
            assert not passive_key(T8_PAGE, bad)
        assert not passive_key(T8_PAGE + "/", url)
