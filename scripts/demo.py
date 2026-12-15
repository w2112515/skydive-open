#!/usr/bin/env python3
"""快速验证:在私有 Xvfb 里开一个 headful 持久化 Chromium,走一遍 快照 -> 点击 -> 输入 -> 提交。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from playwright.sync_api import sync_playwright  # noqa: E402

from sky.agent import run_agent  # noqa: E402
from sky.browser import launch  # noqa: E402
from sky.humanize import Humanizer  # noqa: E402
from sky.observe import snapshot  # noqa: E402
from sky.profiles import Profile, ProfileStore  # noqa: E402

HTML = """<!doctype html><html><head><title>Sky Demo</title></head><body style="font:16px sans-serif;padding:40px">
<h1>Sky Demo</h1>
<form onsubmit="event.preventDefault();document.getElementById('out').textContent='submitted:'+document.getElementById('name').value">
<input id="name" placeholder="Your name" style="padding:8px"/>
<button type="submit" style="padding:8px 14px">Submit</button>
</form>
<p id="out"></p></body></html>"""


def scripted_planner(goal: str, obs: dict, history: list) -> dict:
    n = len(history)
    if n == 0:
        idx = next(e["idx"] for e in obs["elements"] if e["tag"] == "input")
        return {"type": "click", "index": idx}
    if n == 1:
        return {"type": "type", "text": "Ada Lovelace"}
    if n == 2:
        btn = next(e for e in obs["elements"] if e["tag"] == "button" and "Submit" in e["text"])
        return {"type": "click", "index": btn["idx"]}
    if n == 3:
        return {"type": "wait", "ms": 200}
    return {"type": "done"}


def main() -> int:
    store = ProfileStore(ROOT / ".profiles")
    profile = store.load("demo")
    store.save(profile)
    with sync_playwright() as pw:
        sess = launch(pw, profile, store)
        try:
            page = sess.page
            page.set_content(HTML)
            snap = snapshot(page)
            print("snapshot:", json.dumps({k: snap[k] for k in ("url", "title", "viewport")}, ensure_ascii=False))
            print("elements:", json.dumps([(e["idx"], e["tag"], e["text"] or e["placeholder"]) for e in snap["elements"]], ensure_ascii=False))
            hum = Humanizer(page, seed=7)
            history, status = run_agent(page, hum, scripted_planner, "fill the demo form", max_steps=8)
            print("steps:", len(history), "status:", status)
            print("result:", page.inner_text("#out"))
            print("display:", sess.display.display if sess.display else "headless")
        finally:
            sess.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
