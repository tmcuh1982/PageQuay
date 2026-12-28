from types import SimpleNamespace
from unittest.mock import AsyncMock

from pagequay import browser


async def test_manual_confirmation_stays_pending_until_results(monkeypatch):
    page = SimpleNamespace(url="https://duckduckgo.com/anomaly.js?q=fixture")
    sample = dict(title="OK", text="Search results", frame=False)
    read = AsyncMock(
        side_effect=[
            sample,
            '<form class="anomaly-modal__success-form"></form>',
            sample,
            sample,
            "<p>Other</p>",
            sample,
        ]
    )
    monkeypatch.setattr(browser, "read_page", read)
    assert await browser.challenge_state(page) == "human"
    page.url = "https://html.duckduckgo.com/html/"
    assert await browser.challenge_state(page) is None
    page.url = "https://duckduckgo.com/anomaly.js"
    assert await browser.challenge_state(page) is None
    page.url = "https://example.org/anomaly.js"
    assert await browser.challenge_state(page) is None
    assert read.await_count == 6
