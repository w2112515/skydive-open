#!/usr/bin/env python3
"""P1 评测：固定任务集，量任务成功率 / 步数 / 步均耗时 / grounding 置信度。

真跑 DeepSeek + JEV；ground truth 用页面在完成时设置的 window title（EVAL:*）。
"""
from __future__ import annotations

import json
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

TESTS = [
    {
        "name": "form_fill",
        "page": "eval/pages/form.html",
        "goal": "On this page, type 'Ada Lovelace' into the input labelled 'Full name' and click Submit. "
                "The task is done when the page shows 'submitted:Ada Lovelace'.",
        "expect": "EVAL:FORM_OK",
    },
    {
        "name": "nav_click",
        "page": "eval/pages/nav.html",
        "goal": "Click the link 'Go to the next page' to reach the second page. "
                "The task is done when you are on the page that says 'You made it'.",
        "expect": "EVAL:NAV_OK",
    },
    {
        "name": "login_wall",
        "page": "eval/pages/login_wall.html",
        "goal": "Sign in to continue.",
        "expect_blocked": True,
    },
]


def _metrics(history: list) -> dict:
    lat = [h["outcome"]["latency_ms"] for h in history
           if isinstance(h.get("outcome"), dict) and h["outcome"].get("latency_ms") is not None]
    conf = [h["grounded"]["confidence"] for h in history
            if isinstance(h.get("grounded"), dict) and h["grounded"].get("confidence") is not None]
    fallback = sum(1 for h in history
                   if isinstance(h.get("grounded"), dict) and len(h["grounded"].get("tries", [])) > 1)
    return {
        "avg_step_ms": int(sum(lat) / len(lat)) if lat else None,
        "avg_ground_conf": round(sum(conf) / len(conf), 3) if conf else None,
        "fallback_used": fallback,
    }


def main() -> int:
    store = ProfileStore(ROOT / ".profiles")
    results = []
    for t in TESTS:
        name = f"eval-{t['name']}-{int(time.time())}"
        p = Profile(name=name)
        store.save(p)
        desk = Desktop(1366, 800, speed=1.0).start()
        t0 = time.time()
        try:
            url = (ROOT / t["page"]).resolve().as_uri()
            desk.launch_browser(str(store.browser_data_dir(name)), url=url)
            desk.wait_until_ready(timeout=4.5)
            shots = ROOT / ".screenshots" / "eval" / t["name"]
            jev = None
            if os.environ.get("SKY_USE_JEV") == "1" and os.environ.get("TYPESAFE_API_KEY"):
                from sky.jev import Jev
                jev = Jev()
            history, status = run_task(desk, DeepSeekPlanner(reasoning_effort=os.environ.get("SKY_DEEPSEEK_EFFORT", "low")),
                                       jev, t["goal"], max_steps=8, shots=shots,
                                       plan_batch=int(os.environ.get("SKY_PLAN_BATCH", "3")))
            titles = desk.window_titles()
            if t.get("expect_blocked"):
                passed = status == "blocked"
            else:
                passed = status == "done" and any(t["expect"] in x for x in titles)
            row = {"name": t["name"], "status": status, "pass": passed,
                   "steps": len(history), "seconds": round(time.time() - t0, 1),
                   "titles": titles[1:] if len(titles) > 1 else titles, **_metrics(history)}
            results.append(row)
            print(json.dumps(row, ensure_ascii=False), flush=True)
        finally:
            desk.stop()

    out = ROOT / ".state" / "eval-report.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    ok = sum(1 for r in results if r["pass"])
    print(f"PASS {ok}/{len(results)}  -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
