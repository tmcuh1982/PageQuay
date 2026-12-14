"""Progressive filing tables must be ready before any export is published."""

import json
import os
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from playwright.async_api import async_playwright

from pagequay import content_readiness
from pagequay.browser import BrowserManager, Tab
from pagequay.content_readiness import LoadingActivity, wait_for_content_ready
from pagequay.errors import PQError
from pagequay.navigation import NavigationEvidence
from pagequay.structured import extract_structured

URL = "https://capedge.com/company/1664703/filings/chronological"
BROWSER = pytest.mark.skipif(os.environ.get("PQ_BROWSER_TESTS") != "1", reason="Use --browser")


@pytest.mark.parametrize(
    "url", ["https://example.org/report", "https://capedge.com/", "about:blank"]
)
async def test_every_url_uses_the_same_readiness_strategy(monkeypatch, url):
    frame = object()
    page = SimpleNamespace(url=url, main_frame=frame, frames=[frame])
    reader = AsyncMock(
        return_value={
            "ready": True,
            "url": url,
            "document_id": 1,
            "signature": [1, 2, 3],
            "limited": False,
        }
    )
    monkeypatch.setattr(content_readiness, "isolated_read", reader)
    monkeypatch.setattr(content_readiness, "STABLE_SECONDS", 0.001)
    result = await wait_for_content_ready(
        page, url, deadline=time.monotonic() + 1, check=AsyncMock()
    )
    assert result["strategy"] == "rendered_content_and_network"
    assert result["completion_guaranteed"] is False
    assert reader.await_count >= 2


@pytest.mark.parametrize("code", ["scope_changed", "UNAUTHORIZED", "NAVIGATION_BLOCKED"])
async def test_readiness_never_swallows_access_failures(code):
    check = AsyncMock(side_effect=PQError(code, "Stopped", 403))
    with pytest.raises(PQError) as error:
        await wait_for_content_ready(
            SimpleNamespace(url=URL), URL, deadline=time.monotonic() + 1, check=check
        )
    assert error.value.code == code


async def test_busy_document_times_out_without_returning_ready(monkeypatch):
    monkeypatch.setattr(
        content_readiness, "isolated_read", AsyncMock(return_value={"ready": False})
    )
    with pytest.raises(PQError) as error:
        await wait_for_content_ready(
            SimpleNamespace(url=URL, main_frame=object(), frames=[]),
            URL,
            deadline=time.monotonic() + 0.02,
            check=AsyncMock(),
        )
    assert error.value.code == "TIMEOUT"
    assert error.value.details["cause"] == "content_not_ready"


@pytest.mark.browser
@BROWSER
@pytest.mark.parametrize("format", ["structured", "text", "html"])
@pytest.mark.parametrize("url", [URL, "https://example.org/report"])
async def test_export_waits_for_both_progressively_filled_tables(format, url):
    @asynccontextmanager
    async def operation(*args, **kwargs):
        yield

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            # No external network; an initially empty application streams chunks.
            await page.route(
                "**/*", lambda route: route.fulfill(body="<main></main>", content_type="text/html")
            )
            evidence = NavigationEvidence(page)
            activity = LoadingActivity(page)
            await page.goto(url)
            await page.evaluate(
                """names => {
              const row = i => '<tr><td><a href="/filing/' + i + '">10-Q</a></td>' +
                '<td>Filing ' + i + '</td><td>Oct 22, 2026</td></tr>';
              setTimeout(() => {
                document.querySelector('main').innerHTML = names.map(name =>
                  '<table data-test="' + name + '"><thead><tr><th>Type</th>' +
                  '<th>Description</th><th>Date</th></tr></thead><tbody>' +
                  Array.from({length: 16}, (_, i) => row(i)).join('') + '</tbody></table>'
                ).join('');
              }, 100);
              setTimeout(() => {
                document.querySelectorAll('tbody')[0].innerHTML =
                  Array.from({length: 50}, (_, i) => row(i)).join('');
              }, 350);
              setTimeout(() => {
                document.querySelectorAll('tbody')[1].innerHTML =
                  Array.from({length: 50}, (_, i) => row(i + 100)).join('');
              }, 700);
            }""",
                ["Any first table", "Any second table"],
            )
            tab = Tab("tab", page, evidence=evidence, scope_url=url, loading_activity=activity)
            tab.audit = SimpleNamespace(operation=operation)
            manager = object.__new__(BrowserManager)
            manager.tab = lambda *args: tab
            manager.db = SimpleNamespace(
                policy=lambda _: SimpleNamespace(navigation_timeout_seconds=5)
            )
            manager.settings = SimpleNamespace(max_content_bytes=2_000_000)
            published = []

            def put(project, data, media, **kwargs):
                published.append(data.decode())
                return {"artifact_id": "test"}

            manager.artifacts = SimpleNamespace(put=put)
            manager.network_attestation = lambda _: {}
            manager.human_guard = AsyncMock()
            job = SimpleNamespace(
                set_tab=Mock(), check_authorization=Mock(), request_id="test", id="test"
            )
            result = await manager.extract({}, "tab", format, job, expected_url=url)
            assert result["readiness"]["status"] == "stable"
            assert result["readiness"]["network_observed"]
            assert result["readiness"]["wait_ms"] >= 700
            assert len(published) == 1
            if format == "structured":
                doc = json.loads(published[0])
                assert [len(table["rows"]) for table in doc["tables"]] == [51, 51]
                assert not doc["partial"]
                assert doc["tables"][0]["rows"][-1][1]["text"] == "Filing 49"
                assert doc["tables"][1]["rows"][-1][1]["text"] == "Filing 149"
            else:
                assert "Filing 49" in published[0] and "Filing 149" in published[0]
        finally:
            await browser.close()


@pytest.mark.browser
@BROWSER
@pytest.mark.parametrize("header_kind", ["thead", "th", "aria", "none"])
@pytest.mark.parametrize("row_header", ['role="rowheader"', 'scope="row"'])
@pytest.mark.parametrize("count", [50, 51])
async def test_fifty_data_rows_do_not_share_the_header_budget(header_kind, count, row_header):
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            header = {
                "thead": "<thead><tr><td>Header</td></tr></thead>",
                "th": "<tr><th>Header</th></tr>",
                "aria": '<tr><td role="columnheader">Header</td></tr>',
                "none": "",
            }[header_kind]
            await page.set_content(
                "<table>"
                + header
                + "<tbody>"
                + "".join(
                    f"<tr><th {row_header}>Record {i}</th><td>{i}</td></tr>" for i in range(count)
                )
                + "</tbody></table>"
            )
            doc = await extract_structured(page)
            rows = doc["tables"][0]["rows"]
            assert len(rows) == 50 + (header_kind != "none")
            assert rows[-1][-1]["text"] == "49"
            assert ("table_rows" in doc["truncation_reasons"]) is (count > 50)
        finally:
            await browser.close()


@pytest.mark.browser
@BROWSER
async def test_header_flood_has_its_own_bounded_budget():
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await page.set_content(
                "<table><thead>"
                + "<tr><th>Header</th></tr>" * 11
                + "</thead><tbody><tr><td>Record</td></tr></tbody></table>"
            )
            doc = await extract_structured(page)
            assert len(doc["tables"][0]["rows"]) == 11
            assert doc["tables"][0]["rows"][-1][0]["text"] == "Record"
            assert doc["truncation_reasons"] == ["table_header_rows"]
        finally:
            await browser.close()
