"""Replay a ranked JSON export through PageQuay's isolated search reader."""

import argparse
import asyncio
import html
import json
from pathlib import Path
from urllib.parse import quote

from playwright.async_api import async_playwright

from pagequay.frame_context import register_frame_selector
from pagequay.page_reader import read_page
from pagequay.search import ADAPTERS


async def replay(args):
    async with async_playwright() as pw:
        await register_frame_selector(pw)
        if args.cdp:
            browser = await pw.chromium.connect_over_cdp(args.cdp, timeout=10000)
        else:
            browser = await pw.chromium.launch(channel="chromium", chromium_sandbox=True)
        try:
            for path in args.export:
                payload = json.loads(
                    await asyncio.to_thread(Path(path).read_text, encoding="utf-8")
                )
                rows = payload.get("result", payload)["results"]
                if not rows:
                    raise ValueError("This positive control requires at least one result")
                expected = []
                fragments = []
                for item in rows:
                    url = item.get("exact_url") or item["url"]
                    snippet = item.get("snippet") or item.get("description") or ""
                    expected.append((item["title"], url, snippet))
                    href = "https://duckduckgo.com/l/?uddg=" + quote(url, safe="")
                    fragments.append(
                        f'<div class="result"><a class="result__a" href="{html.escape(href)}">'
                        f'{html.escape(item["title"])}</a><p class="result__snippet">'
                        f"{html.escape(snippet)}</p></div>"
                    )
                page = await browser.new_page()
                try:
                    await page.set_content("<html><body>" + "".join(fragments) + "</body></html>")
                    rendered = await read_page(page, "html")
                    parsed = ADAPTERS["duckduckgo"].parse(rendered, len(expected))
                    actual = [(r["title"], r["exact_url"], r["snippet"]) for r in parsed]
                    print(
                        json.dumps(
                            {
                                "query": payload["query"],
                                "count": len(actual),
                                "expected": len(expected),
                                "exact_order_and_fields": actual == expected,
                            }
                        ),
                        flush=True,
                    )
                    if actual != expected:
                        raise ValueError("Ranked output differs from the original public fields")
                finally:
                    await page.close()
        finally:
            await browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cdp", help="Dedicated test browser endpoint")
    parser.add_argument("export", nargs="+", help="UniversRobot search result JSON")
    asyncio.run(replay(parser.parse_args()))
