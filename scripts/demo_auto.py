#!/usr/bin/env python3
"""全自动闭环：DeepSeek 看图规划 -> JEV Box 定位 -> XTEST 点击/输入 -> 再截图。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sky.desktop import Desktop  # noqa: E402
from sky.jev import Jev  # noqa: E402
from sky.orchestrator import run_task  # noqa: E402
from sky.planner_deepseek import DeepSeekPlanner  # noqa: E402

GOAL = ("On this page, type 'Ada Lovelace' into the text input whose placeholder is 'Your name', "
        "then click the Submit button. The task is done when the page shows 'submitted:Ada Lovelace'.")


def main() -> int:
    desk = Desktop(1366, 800).start()
    try:
        html = (ROOT / "scripts" / "demo_page.html").resolve().as_uri()
        proc = desk.launch_browser(str((ROOT / ".profiles" / "desktop-auto").resolve()), url=html)
        desk.wait_browser_ready(proc)
        planner = DeepSeekPlanner()
        jev = Jev()
        shots = ROOT / ".screenshots" / "auto"
        history, status = run_task(desk, planner, jev, GOAL, max_steps=12, shots=shots)
        for h in history:
            print(h["step"], h["action"], "->", h.get("grounded", ""))
        print("status:", status)
        final = desk.grab(fmt="png")
        shots.mkdir(parents=True, exist_ok=True)
        (shots / "final.png").write_bytes(final)
        p = jev.noul(final, "The page shows the text 'submitted:Ada Lovelace'.")
        print("JEV final check (P(submitted)):", p)
    finally:
        desk.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
