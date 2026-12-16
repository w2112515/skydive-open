#!/usr/bin/env python3
"""全自动闭环：DeepSeek 看图规划 -> JEV Box 定位 -> XTEST 点击/输入 -> 再截图。"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sky.desktop import Desktop  # noqa: E402
from sky.orchestrator import run_task  # noqa: E402
from sky.planner_deepseek import DeepSeekPlanner  # noqa: E402
from sky.profiles import ProfileStore  # noqa: E402

GOAL = ("On this page, type 'Ada Lovelace' into the text input whose placeholder is 'Your name', "
        "then click the Submit button. The task is done when the page shows 'submitted:Ada Lovelace'.")


def main() -> int:
    pstore = ProfileStore(ROOT / ".profiles")
    desk = Desktop(1366, 768).start()
    try:
        html = (ROOT / "scripts" / "demo_page.html").resolve().as_uri()
        desk.launch_browser(str(pstore.browser_data_dir("desktop-auto")), url=html)
        desk.wait_until_ready(timeout=4.5)
        planner = DeepSeekPlanner()
        jev = None
        if os.environ.get("SKY_USE_JEV") == "1" and os.environ.get("TYPESAFE_API_KEY"):
            from sky.jev import Jev
            jev = Jev()
        shots = ROOT / ".screenshots" / "auto"
        history, status = run_task(desk, planner, jev, GOAL, max_steps=12, shots=shots)
        for h in history:
            print(h["step"], h["action"], "->", h.get("grounded", ""))
        print("status:", status)
        final_jpg = desk.get_frame(fmt="jpeg")
        shots.mkdir(parents=True, exist_ok=True)
        (shots / "final.jpg").write_bytes(final_jpg)
        if jev is not None:
            p = jev.noul(desk.grab(fmt="png"), "The page shows the text 'submitted:Ada Lovelace'.")
            print("JEV final check (P(submitted)):", p)
        else:
            v = planner.verify_goal(GOAL, final_jpg)
            print("DeepSeek final check:", v)
    finally:
        desk.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
