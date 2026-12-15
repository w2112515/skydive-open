#!/usr/bin/env python3
"""桌面级纯视觉自测(Xvfb + 真 Chromium 窗口 + XTEST 鼠标键盘,不碰 DOM/CDP)。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sky.agent_desktop import run_desktop_agent  # noqa: E402
from sky.desktop import Desktop  # noqa: E402

SHOTS = ROOT / ".screenshots"
SHOTS.mkdir(exist_ok=True)

# 布局见 demo_page.html:输入框中心约 (460, 419),按钮中心约 (300, 516)(1366x800 桌面, Chromium)
def scripted_planner(goal: str, frame: bytes, history: list) -> dict:
    n = len(history)
    if n == 0:
        return {"type": "click", "x": 460, "y": 419}
    if n == 1:
        return {"type": "type", "text": "Ada Lovelace"}
    if n == 2:
        return {"type": "click", "x": 300, "y": 516}
    if n == 3:
        return {"type": "wait", "ms": 300}
    return {"type": "done"}


def main() -> int:
    desk = Desktop(1366, 800).start()
    try:
        html = (ROOT / "scripts" / "demo_page.html").resolve().as_uri()
        profile = (ROOT / ".profiles" / "desktop-demo").resolve()
        proc = desk.launch_browser(str(profile), url=html)
        desk.wait_browser_ready(proc)

        seq = []

        def capturing_planner(goal, frame, history):
            (SHOTS / f"desktop-{len(history)}.png").write_bytes(frame)
            seq.append(len(frame))
            return scripted_planner(goal, frame, history)

        history, status = run_desktop_agent(desk, capturing_planner, "fill the form",
                                            max_steps=8, fmt="png")
        (SHOTS / "desktop-final.png").write_bytes(desk.grab(fmt="png"))
        print("frames (bytes):", seq)
        print("steps:", len(history), "status:", status)
        print("display:", desk.display)
    finally:
        desk.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
