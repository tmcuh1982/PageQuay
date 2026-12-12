"""Exercise the public API on the UniversRobot corpus with a temporary project and key."""

import argparse
import json
import re
import tempfile
import time
from pathlib import Path

from benchmark_live_pages import SITES
from fastapi.testclient import TestClient

from pagequay.main import create_app
from pagequay.settings import Policy, Settings


def rendered_text(value):
    """Include nested list items and table cells as well as paragraph blocks."""
    if isinstance(value, dict):
        for key, child in value.items():
            if key == "text" and isinstance(child, str):
                yield child
            else:
                yield from rendered_text(child)
    elif isinstance(value, list):
        for child in value:
            yield from rendered_text(child)


def check_page(client, url, markers, artifact_path):
    response = client.post("/v1/projects/universrobot/read", json={"url": url})
    response.raise_for_status()
    path = response.json()["url"]
    while True:
        response = client.get(path)
        response.raise_for_status()
        job = response.json()
        if job["status"] not in {"queued", "running", "waiting_for_human"}:
            break
        time.sleep(3)
    result = {"url": url, "status": job["status"]}
    if job["status"] != "completed":
        return {**result, "error": job["error"], "routing": job["result"]}
    response = client.get(job["result"]["url"])
    response.raise_for_status()
    doc = response.json()
    if artifact_path:
        artifact_path.write_bytes(response.content)
    text = " ".join(rendered_text([doc["blocks"], doc["tables"]]))
    return {
        **result,
        "captured_at": doc["captured_at"],
        "routing": doc["browser_routing"],
        "http_status": doc["navigation"]["http_status"],
        "partial": doc["partial"],
        "blocks": len(doc["blocks"]),
        "images": len(doc["images"]),
        "frames": len(doc["frames"]),
        "network_refusals": doc["network_policy"]["refused_requests"],
        "markers_found": [
            key for key, pattern in markers.items() if re.search(pattern, text, re.I)
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--obscura", required=True, type=Path)
    parser.add_argument("--artifacts", type=Path, help="Optional directory for the raw artifacts")
    args = parser.parse_args()
    if args.artifacts:
        args.artifacts.mkdir(mode=0o700, parents=True, exist_ok=True)
    sites = {**SITES, "UnitreeSansSlash": ("https://www.unitree.com/g1", SITES["Unitree"][1])}
    with tempfile.TemporaryDirectory() as work:
        app = create_app(
            Settings(
                data_dir=Path(work), obscura_executable=args.obscura, policy=Policy(headless=True)
            )
        )
        with TestClient(app, base_url="http://127.0.0.1:8766", client=("127.0.0.1", 12345)) as c:
            rt = app.state.rt
            project = rt.db.create_project("universrobot", "Essai de lecture publique")
            _, token = rt.auth.create_key(project, "Essai", ["browser:interact", "content:read"])
            c.headers["authorization"] = f"Bearer {token}"
            for name, (url, markers) in sites.items():
                dest = args.artifacts / f"{name}.json" if args.artifacts else None
                summary = check_page(c, url, markers, dest)
                print(json.dumps({"site": name, **summary}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
