#!/usr/bin/env python3
"""纯视觉自测:截图给 planner(这里用脚本 planner 模拟),按坐标点击/输入,不读 DOM。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from playwright.sync_api import sync_playwright  # noqa: E402

from sky.agent_vision import run_vision_agent  # noqa: E402
from sky.browser import launch  # noqa: E402
from sky.profiles import Profile, ProfileStore  # noqa: E402

HTML = """<!doctype html><html><head><title>Vision Demo</title></head>
<body style="margin:0;font:16px sans-serif;background:#fff">
<h1 style="position:absolute;left:40px;top:30px">Vision Demo</h1>
<input id="name" placeholder="Your name" style="position:absolute;left:40px;top:120px;width:240px;height:40px;font-size:16px">
<button id="go" style="position:absolute;left:300px;top:120px;width:100px;height:40px"
  onclick="document.getElementById('out').textContent='submitted:'+document.getElementById('name').value">Submit</button>
<p id="out" style="position:absolute;left:40px;top:200px"></p>
</body></html>"""


def scripted_vision_planner(goal: str, image: bytes, history: list) -> dict:
    """假装是视觉模型:输入区中心约 (160,140),按钮中心约 (350,140)。"""
    n = len(history)
    if n == 0:
        return {"type": "click", "x": 160, "y": 140}
    if n == 1:
        return {"type": "type", "text": "Ada Lovelace"}
    if n == 2:
        return {"type": "click", "x": 350, "y": 140}
    if n == 3:
        return {"type": "wait", "ms": 200}
    return {"type": "done"}


def main() -> int:
    store = ProfileStore(ROOT / ".profiles")
    profile = store.load("vision-demo")
    store.save(profile)
    shots = ROOT / ".screenshots"
    shots.mkdir(exist_ok=True)
    with sync_playwright() as pw:
        sess = launch(pw, profile, store)
        try:
            page = sess.page
            page.set_content(HTML)
            seq = []
            def capturing_planner(goal, image, history):
                (shots / f"step-{len(history)}.jpeg").write_bytes(image)
                seq.append(len(image))
                return scripted_vision_planner(goal, image, history)
            history, status = run_vision_agent(page, capturing_planner, "fill the form", seeds=7, max_steps=8)
            print("frames (bytes):", seq)
            print("steps:", len(history), "status:", status)
            print("result:", page.inner_text("#out"))  # 仅自测断言用,planner 看不到
            print("display:", sess.display.display if sess.display else "headless")
        finally:
            sess.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
