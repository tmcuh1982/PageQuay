from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from pagequay.errors import PQError
from pagequay.public_read import media_reasons, select_reader
from pagequay.public_transport import ObscuraUnavailable


@pytest.mark.parametrize(
    ("first", "second", "selected"),
    [
        ([], None, "obscura"),
        (["incomplete_images"], [], "chromium"),
        (["incomplete_iframes"], ["incomplete_iframes"], "chromium"),
        (ObscuraUnavailable(), [], "chromium"),
    ],
)
async def test_public_read_selection(first, second, selected):
    calls = []

    async def run(engine):
        calls.append(engine)
        reasons = first if engine == "obscura" else second
        if isinstance(reasons, Exception):
            raise reasons
        return {"source_engine": engine}, {"reasons": reasons}

    doc, routing = await select_reader(run, [])
    assert calls == (["obscura"] if selected == "obscura" else ["obscura", "chromium"])
    assert routing["engine"] == doc["source_engine"] == selected
    assert routing["media_complete"] is (not (first if selected == "obscura" else second))
    assert [row["engine"] for row in routing["attempts"]] == calls


@pytest.mark.parametrize(
    "code",
    [
        "ROBOTS_DENIED",
        "CHALLENGE_REQUIRED",
        "REDIRECT_BLOCKED",
        "UPSTREAM_UNAVAILABLE",
        "RATE_LIMITED",
        "FORBIDDEN",
    ],
)
async def test_policy_or_upstream_failure_ends_read(code):
    run = AsyncMock(side_effect=PQError(code, "Refused", 403))
    attempts = []
    with pytest.raises(PQError):
        await select_reader(run, attempts)
    run.assert_awaited_once_with("obscura")
    assert attempts == [{"engine": "obscura", "error": code}]


def test_bounded_media_and_unreadable_frames():
    counts = dict(decode_failed=0, images_missing=2, frames_missing=0, limited=True)
    doc = dict(frames=[{"status": "unavailable"}], truncation_reasons=[])
    assert media_reasons(counts, doc, "obscura") == [
        "incomplete_images",
        "incomplete_iframes",
        "inventory_limit",
    ]


def test_public_read_requires_both_scopes(client, projects):
    a, b, _, _, read, interact = projects
    for project, token in ((a, read), (b, interact)):
        response = client.post(
            f"/v1/projects/{project['slug']}/read",
            json={"url": "https://example.com/"},
            headers={"authorization": f"Bearer {token}"},
        )
        assert response.status_code == 403


def test_hidden_only_iframes_need_second_layout():
    counts = dict(
        decode_failed=0,
        images_missing=0,
        frames_missing=0,
        frames_expected=0,
        hidden_web_frames=1,
        limited=False,
    )
    doc = dict(frames=[{"status": "omitted"}], truncation_reasons=[])
    assert media_reasons(counts, doc, "obscura") == ["iframe_visibility_unverified"]
    assert media_reasons(counts, doc, "chromium") == []


async def test_public_read_reserves_capacity_and_tracks_policy(client):
    from pagequay.network import EgressProxy

    rt = client.app.state.rt
    project = rt.db.create_project("test-read", "Test")
    rt.db.execute(
        "UPDATE settings SET value=? WHERE name='policy'", ('{"max_concurrent_browsers":1}',)
    )
    proxy = EgressProxy(SimpleNamespace())
    async with rt.browser.public_reader_slot(project, proxy):
        with pytest.raises(PQError, match="Concurrent browser limit"):
            rt.browser.check_browser_capacity()
        rt.browser.update_network_policies()
        assert proxy.policy.policy.max_concurrent_browsers == 1
    rt.browser.check_browser_capacity()


@pytest.mark.parametrize("status", [200, 302, 429])
async def test_public_relay_controls_main_response(status):
    import httpx

    from pagequay.public_transport import PublicRelay

    url = "https://example.com/public"
    frame = SimpleNamespace()
    frame.page = SimpleNamespace(main_frame=frame)
    req = SimpleNamespace(
        method="GET",
        url=url,
        is_navigation_request=lambda: True,
        frame=frame,
        resource_type="document",
        headers={"authorization": "Bearer private", "cookie": "private=1"},
    )
    route = SimpleNamespace(request=req, fulfill=AsyncMock(), abort=AsyncMock())
    responses = []

    def handler(request):
        responses.append(request)
        return httpx.Response(
            status,
            headers={"location": "https://example.org/next", "set-cookie": "remote=1"},
            stream=httpx.ByteStream(b"public"),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        network = SimpleNamespace(resolve=AsyncMock())
        relay = PublicRelay(client, network, SimpleNamespace(check_authorization=lambda: None), url)
        relay.user_agent = "PageQuay test"
        await relay.route(route)
    assert len(responses) == 1
    assert "authorization" not in responses[0].headers and "cookie" not in responses[0].headers
    assert relay.main_response["http_status"] == status
    if status == 200:
        assert route.fulfill.await_args.kwargs["body"] == b"public"
        assert "set-cookie" not in route.fulfill.await_args.kwargs["headers"]
    else:
        route.abort.assert_awaited_once()
        assert relay.main_error.code == ("REDIRECT_BLOCKED" if status == 302 else "RATE_LIMITED")


async def test_public_media_reads_real_dom(request):
    if not request.config.getoption("--browser"):
        pytest.skip("Use --browser to launch Chromium")
    from playwright.async_api import async_playwright

    from pagequay.frame_context import register_frame_selector
    from pagequay.public_read import inspect_media
    from pagequay.structured import extract_structured

    async with async_playwright() as pw:
        await register_frame_selector(pw)
        browser = await pw.chromium.launch(channel="chromium", chromium_sandbox=True)
        try:
            page = await browser.new_page()
            await page.set_content("""<img src="data:image/png;base64,YnJva2Vu">
                <iframe srcdoc="<p>Readable frame</p>"></iframe>
                <iframe srcdoc=""></iframe>""")
            doc = await extract_structured(page)
            counts = await inspect_media(page, doc, lambda: None, "chromium")
            assert counts["images_missing"] == 1
            assert counts["frames_expected"] == 2
            assert counts["frames_readable"] == counts["frames_missing"] == 1
            assert counts["reasons"] == ["incomplete_images", "incomplete_iframes"]
        finally:
            await browser.close()
