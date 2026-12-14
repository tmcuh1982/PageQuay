"""Generic readiness signals: pending data, busy UI, frames and persistent churn."""

import asyncio
import os
import time
from unittest.mock import AsyncMock

import pytest
from playwright.async_api import async_playwright

from pagequay.content_readiness import LoadingActivity, wait_for_content_ready
from pagequay.errors import PQError
from pagequay.frame_context import register_frame_selector

pytestmark = [
    pytest.mark.browser,
    pytest.mark.skipif(os.environ.get("PQ_BROWSER_TESTS") != "1", reason="Use --browser"),
]


@pytest.fixture
async def page():
    async with async_playwright() as pw:
        await register_frame_selector(pw)
        browser = await pw.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await page.route(
                "**/*",
                lambda route: route.fulfill(body="<main>Initial</main>", content_type="text/html"),
            )
            yield page
        finally:
            await browser.close()


async def wait(page, activity=None, seconds=5):
    return await wait_for_content_ready(
        page, page.url, deadline=time.monotonic() + seconds, check=AsyncMock(), activity=activity
    )


async def test_inflight_data_request_blocks_a_static_dom_until_finished(page):
    release, started = asyncio.Event(), asyncio.Event()

    async def data(route):
        started.set()
        await release.wait()
        await route.fulfill(body="Loaded data", content_type="text/plain")

    await page.route("**/data", data)
    activity = LoadingActivity(page)
    await page.goto("https://example.org/report")
    await page.evaluate(
        "void fetch('/data').then(r=>r.text())"
        ".then(t=>document.querySelector('main').textContent=t)"
    )
    await started.wait()
    task = asyncio.create_task(wait(page, activity))
    try:
        await asyncio.sleep(1.2)
        assert not task.done()  # DOM alone would already have appeared stable.
        release.set()
        result = await task
        assert result["network_observed"]
        assert await page.locator("main").inner_text() == "Loaded data"
        assert not activity.pending
    finally:
        release.set()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_busy_marker_prevents_premature_stability(page):
    await page.goto("https://example.org/report")
    await page.evaluate("document.querySelector('main').setAttribute('aria-busy','true')")
    with pytest.raises(PQError) as error:
        await wait(page, seconds=0.15)
    assert error.value.code == "TIMEOUT"
    await page.evaluate("document.querySelector('main').removeAttribute('aria-busy')")
    assert (await wait(page))["status"] == "stable"


async def test_changing_content_times_out_without_claiming_completion(page):
    await page.goto("https://example.org/report")
    await page.evaluate(
        "setInterval(()=>document.querySelector('main').textContent=String(Date.now()),100)"
    )
    with pytest.raises(PQError) as error:
        await wait(page, seconds=1.5)
    assert error.value.details["cause"] == "content_not_ready"


async def test_hidden_churn_does_not_block_readable_static_content(page):
    await page.goto("https://example.org/report")
    await page.evaluate("""() => {
      const hidden=document.createElement('div'); hidden.hidden=true;
      document.body.append(hidden);
      setInterval(()=>hidden.textContent=String(Date.now()),50);
    }""")
    assert (await wait(page))["status"] == "stable"


async def test_small_table_is_ready_without_any_expected_row_count(page):
    await page.goto("https://example.org/report")
    await page.locator("main").evaluate(
        "el=>el.innerHTML='<table><tr><td>Only record</td></tr></table>'"
    )
    assert (await wait(page))["status"] == "stable"


@pytest.mark.parametrize("kind", ["shadow", "frame"])
async def test_child_document_and_open_shadow_changes_restart_stability(page, kind):
    await page.goto("https://example.org/report")
    if kind == "shadow":
        await page.evaluate("""() => {
          const root=document.querySelector('main').attachShadow({mode:'open'});
          root.innerHTML='<p>Initial</p>';
          setTimeout(()=>root.querySelector('p').textContent='Final',700);
        }""")
    else:
        await page.evaluate("""() => {
          const f=document.createElement('iframe');
          f.srcdoc='<p>Initial</p><script>setTimeout(()=>document.querySelector(\"p\").textContent=\"Final\",700)</'+'script>';
          document.querySelector('main').append(f);
        }""")
        await page.locator("iframe").wait_for()
    result = await wait(page)
    assert result["wait_ms"] >= 1500
    assert result["documents_observed"] == (2 if kind == "frame" else 1)


async def test_probe_budget_is_explicit_for_large_documents(page):
    await page.goto("https://example.org/report")
    await page.locator("main").evaluate("el=>el.textContent='x'.repeat(1000001)")
    assert (await wait(page))["observation_limited"]
