#!/usr/bin/env python3
"""Real-site smoke test: open a URL in Chromium on Xvfb and run the DeepSeek+JEV agent loop.

  python3 scripts/test_live.py --url https://www.wikipedia.org/ --goal "..."
Prints steps/outcomes/window titles; saves final screenshot.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sky.desktop import Desktop  # noqa: E402
from sky.orchestrator import run_task  # noqa: E402
from sky.planner_deepseek import DeepSeekPlanner  # noqa: E402
from sky.profiles import Profile, ProfileStore  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--goal", required=True)
    ap.add_argument("--profile", default="live-test")
    ap.add_argument("--max-steps", type=int, default=8)
    ap.add_argument("--wait", type=float, default=7.0)
    args = ap.parse_args()

    ps = ProfileStore(Path(ROOT / ".profiles"))
    ps.save(Profile(name=args.profile))
    d = Desktop(1366, 800).start()
    try:
        d.launch_browser(str(ps.browser_data_dir(args.profile)), url=args.url)
        d.wait_until_ready(timeout=args.wait)
        p = DeepSeekPlanner(reasoning_effort="low")
        j = None
        if os.environ.get("SKY_USE_JEV") == "1" and os.environ.get("TYPESAFE_API_KEY"):
            from sky.jev import Jev
            j = Jev()
        t0 = time.time()
        h, status = run_task(d, p, j, args.goal, max_steps=args.max_steps, plan_batch=3,
                             shots=Path(ROOT / ".screenshots" / args.profile))
        print("status:", status, "steps:", len(h), "elapsed %.1fs" % (time.time() - t0))
        print("deepseek calls:", p.usage["calls"], "| jev calls:", j.usage["calls"] if j else 0)
        for x in h:
            a, o = x.get("action", {}), x.get("outcome", {})
            print(x["step"], a.get("type"),
                  (a.get("target") or a.get("text") or a.get("code") or "")[:60].replace("\n", "; "),
                  "| changed", o.get("changed"), "| effect", o.get("effect_p"),
                  "| done", o.get("done_check"))
        print("titles:", d.window_titles())
        (Path(ROOT / ".screenshots") / f"{args.profile}-final.png").write_bytes(d.grab(fmt="png"))
    finally:
        d.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
