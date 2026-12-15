#!/usr/bin/env python3
"""多开验证:每个 worker 进程一个 private Xvfb + 一个 Chromium + 一个 profile 目录。
3 个 worker 同时跑,各自填不同名字并提交。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sky.agent_desktop import run_desktop_agent  # noqa: E402
from sky.desktop import Desktop  # noqa: E402

# 输入框 / Submit 中心(1366x800 桌面,Debian/Kali Chromium 布局)
INPUT_XY = (460, 419)
SUBMIT_XY = (300, 516)


def main(name: str) -> int:
    desk = Desktop(1366, 800).start()
    try:
        html = (ROOT / "scripts" / "demo_page.html").resolve().as_uri()
        proc = desk.launch_browser(str((ROOT / ".profiles" / f"multi-{name}").resolve()), url=html)
        desk.wait_browser_ready(proc)

        def planner(goal, frame, history):
            n = len(history)
            if n == 0:
                return {"type": "click", "x": INPUT_XY[0], "y": INPUT_XY[1]}
            if n == 1:
                return {"type": "type", "text": f"User {name}"}
            if n == 2:
                return {"type": "click", "x": SUBMIT_XY[0], "y": SUBMIT_XY[1]}
            if n == 3:
                return {"type": "wait", "ms": 200}
            return {"type": "done"}

        history, status = run_desktop_agent(desk, planner, f"fill {name}", max_steps=6, fmt="png")
        shots = ROOT / ".screenshots" / "multi"
        shots.mkdir(parents=True, exist_ok=True)
        (shots / f"{name}.png").write_bytes(desk.grab(fmt="png"))
        print(f"{name}: display={desk.display} status={status} steps={len(history)}", flush=True)
    finally:
        desk.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1] if len(sys.argv) > 1 else "a"))
