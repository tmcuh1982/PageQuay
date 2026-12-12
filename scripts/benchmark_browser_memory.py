"""Measure a headless browser process tree on local UniversRobot exports on macOS."""

import argparse
import asyncio
import ctypes
import html
import json
import socket
import subprocess
import tempfile
from pathlib import Path

from bs4 import BeautifulSoup
from playwright.async_api import async_playwright
from replay_obscura_search import search_document

from pagequay.frame_context import register_frame_selector
from pagequay.page_reader import read_page
from pagequay.search import ADAPTERS


class RusageV0(ctypes.Structure):
    """Darwin sys/resource.h, struct rusage_info_v0."""

    _fields_ = [("uuid", ctypes.c_ubyte * 16)] + [
        (field, ctypes.c_uint64)
        for field in (
            "user_time",
            "system_time",
            "pkg_idle_wkups",
            "interrupt_wkups",
            "pageins",
            "wired_size",
            "resident_size",
            "phys_footprint",
            "start_abstime",
            "exit_abstime",
        )
    ]


def sample_tree(root, usage):
    lines = subprocess.check_output(
        ["/bin/ps", "-axo", "pid=,ppid=,rss="], text=True, timeout=3
    ).splitlines()
    children = {}
    memory = {}
    for line in lines:
        pid, parent, rss = map(int, line.split())
        children.setdefault(parent, []).append(pid)
        memory[pid] = rss * 1024
    if root not in memory:
        raise RuntimeError("Browser exited during measurement")
    stack = [root]
    rss = footprint = count = 0
    while stack:
        pid = stack.pop()
        stack.extend(children.get(pid, []))
        info = RusageV0()
        if usage(pid, 0, ctypes.byref(info)) != 0:
            # Discard this sample if a process exited between ps and proc_pid_rusage.
            return None
        rss += memory[pid]
        footprint += info.phys_footprint
        count += 1
    return rss, footprint, count


async def run_trial(pw, engine, binary, documents, usage):
    with tempfile.TemporaryDirectory() as tmp:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        flags = ["serve", "--host", "127.0.0.1", "--port", str(port)]
        if engine == "chromium":
            flags = [
                "--headless",
                f"--user-data-dir={tmp}",
                "--no-first-run",
                "--disable-background-networking",
                "--no-default-browser-check",
                "--remote-debugging-address=127.0.0.1",
                f"--remote-debugging-port={port}",
                "about:blank",
            ]
        proc = await asyncio.create_subprocess_exec(
            binary, *flags, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        samples = []
        phase = "startup"

        async def monitor():
            while True:
                label = phase
                sample = await asyncio.to_thread(sample_tree, proc.pid, usage)
                if sample and phase == label:
                    samples.append((label, *sample))
                await asyncio.sleep(0.075)

        sampler = asyncio.create_task(monitor())
        browser = None
        try:
            async with asyncio.timeout(30):
                while True:
                    if proc.returncode is not None:
                        raise RuntimeError(f"{engine} exited before CDP became available")
                    try:
                        _, writer = await asyncio.open_connection("127.0.0.1", port)
                    except OSError:
                        await asyncio.sleep(0.05)
                    else:
                        writer.close()
                        await writer.wait_closed()
                        break
                browser = await pw.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
                context = browser.contexts[0]
                page = context.pages[0] if context.pages else await context.new_page()
                for label, document, expected in documents:
                    phase = label
                    await page.set_content(document)
                    if expected:
                        rendered = await read_page(page, "html")
                        ranked = ADAPTERS["duckduckgo"].parse(rendered, len(expected))
                        assert [
                            (r["title"], r["exact_url"], r["snippet"]) for r in ranked
                        ] == expected
                    else:
                        rendered = await read_page(page, "text")
                        if label == "product" and "G1" not in rendered:
                            raise ValueError("Missing G1 marker in product document")
                    await asyncio.sleep(0.8)
        finally:
            sampler.cancel()
            try:
                await sampler
            except asyncio.CancelledError:
                pass
            finally:
                try:
                    if browser:
                        await asyncio.wait_for(browser.close(), 5)
                finally:
                    if proc.returncode is None:
                        proc.terminate()
                    try:
                        await asyncio.wait_for(proc.wait(), 5)
                    except TimeoutError:
                        proc.kill()
                        await proc.wait()
        output = {}
        for label, _, _ in documents:
            rows = [s for s in samples if s[0] == label]
            if len(rows) < 3:
                raise RuntimeError(f"Too few complete samples for {label}")
            output[label] = {
                "samples": len(rows),
                "rss_peak_mib": round(max(s[1] for s in rows) / 2**20, 1),
                "footprint_peak_mib": round(max(s[2] for s in rows) / 2**20, 1),
                "max_processes": max(s[3] for s in rows),
            }
        return output


def workload(args):
    documents = [("blank", "<html><body></body></html>", None)]
    for i, path in enumerate(args.export, 1):
        content, expected = search_document(json.loads(path.read_text(encoding="utf-8")))
        documents.append((f"search_{i}", content, expected))
    soup = BeautifulSoup(args.product.read_text(encoding="utf-8"), "html.parser")
    for tag in soup.select("script,style,template,noscript,svg,iframe"):
        tag.decompose()
    lines = [html.escape(s) for s in soup.stripped_strings]
    documents.append(("product", "<main><p>" + "</p><p>".join(lines) + "</p></main>", None))
    return documents


async def measure(args, documents):
    usage = ctypes.CDLL("/usr/lib/libproc.dylib").proc_pid_rusage
    usage.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
    usage.restype = ctypes.c_int
    async with async_playwright() as pw:
        await register_frame_selector(pw)
        engines = [("chromium", pw.chromium.executable_path), ("obscura", args.obscura)]
        for trial in range(1, args.pairs + 1):
            for engine, binary in engines if trial % 2 else reversed(engines):
                result = await run_trial(pw, engine, binary, documents, usage)
                print(json.dumps({"pair": trial, "engine": engine, "phases": result}), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--obscura", required=True)
    parser.add_argument(
        "--product", type=Path, required=True, help="Local Unitree G1 HTML snapshot"
    )
    parser.add_argument("--pairs", type=int, default=5)
    parser.add_argument("export", nargs="+", type=Path, help="Ranked UniversRobot search exports")
    args = parser.parse_args()
    asyncio.run(measure(args, workload(args)))
