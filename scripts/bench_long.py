#!/usr/bin/env python3
"""Benchmark runner for long tasks: compares configs on the same goal with fresh profiles.

  python3 scripts/bench_long.py --runs 3 --configs I,G --proxy socks5://127.0.0.1:10808
Appends one JSON line per run to docs/bench-results.jsonl.
"""
from __future__ import annotations

import argparse
import json
import secrets
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sky.desktop import Desktop  # noqa: E402
from sky.jev import Jev  # noqa: E402
from sky.orchestrator import run_task  # noqa: E402
from sky.planner_deepseek import DeepSeekPlanner  # noqa: E402
from sky.profiles import Profile, ProfileStore  # noqa: E402
from sky.tasks import TaskStore  # noqa: E402

GOAL = ("Log in with Email Address 'skydive.tester.978450@mailinator.com' and Password 'SkyDive2026', click Login. "
        "Then open the Products page, search for 'Blue Top', add the first result to the cart, open the Cart page, "
        "and click 'Proceed To Checkout'. The task is done when the Checkout page (address details) is shown.")

_G_BASE = dict(use_sheet=False, auto_sheet=False, monitor_sheet=True, monitor_interval=3, on_demand_sheet=False)
CONFIGS = {
    "I": dict(use_sheet=False, auto_sheet=False, monitor_sheet=False, on_demand_sheet=True),
    "G": dict(_G_BASE, multi_frame=2),
    "GJ": dict(_G_BASE, multi_frame=1, _planner=dict(use_tools=False)),
    "GT": dict(_G_BASE, multi_frame=1, _planner=dict(use_tools=True)),
    "GM": dict(_G_BASE, multi_frame=2, _planner=dict(use_tools=True)),
}


def run_once(cfg: str, run_idx: int, proxy: str | None, max_steps: int) -> dict:
    ps = ProfileStore(ROOT / ".profiles")
    name = f"bench-{cfg}-{run_idx}-{secrets.token_hex(2)}"
    ps.save(Profile(name=name, proxy=proxy))
    prof = ps.load(name)
    db = ROOT / ".state" / f"{name}.db"
    for f in db.parent.glob(db.name + "*"):
        f.unlink()
    st = TaskStore(db)
    st.enqueue(GOAL, name, planner="auto")
    d = Desktop(1366, 800).start()
    rec: dict = {"cfg": cfg, "run": run_idx, "profile": name, "ts": datetime.now(timezone.utc).isoformat()}
    try:
        d.launch_browser(str(ps.dir_for(name)), url="https://automationexercise.com/login", proxy=prof.proxy)
        time.sleep(7)
        run_kw = dict(CONFIGS[cfg])
        plan_kw = run_kw.pop("_planner", {})
        p = DeepSeekPlanner(reasoning_effort="low", **plan_kw)
        j = Jev()
        t0 = time.time()
        h, status = run_task(d, p, j, GOAL, max_steps=max_steps, plan_batch=3, store=st, task_id=1,
                             risk_review=lambda info: True, **run_kw)
        rec.update(status=status, steps=len(h), seconds=round(time.time() - t0, 1),
                   ds_calls=p.usage["calls"], jev_calls=j.usage["calls"])
        sheet = st.get_sheet(1)
        rec["sheet"] = bool(sheet)
        rec["checkpoints"] = [{"title": c["title"], "status": c["status"]} for c in (sheet or {}).get("checkpoints", [])]
        rec["titles"] = d.window_titles()
        Path(ROOT / ".screenshots").mkdir(exist_ok=True)
        (ROOT / ".screenshots" / f"{name}-final.png").write_bytes(d.grab(fmt="png"))
    except Exception as exc:  # noqa: BLE001
        rec.update(status="error", error=f"{type(exc).__name__}: {exc}")
    finally:
        d.stop()
        st.close()
    return rec


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--configs", default="I,G")
    ap.add_argument("--proxy", default=None)
    ap.add_argument("--max-steps", type=int, default=45)
    ap.add_argument("--out", default=str(ROOT / "docs" / "bench-results.jsonl"))
    args = ap.parse_args()
    cfgs = [c.strip().upper() for c in args.configs.split(",") if c.strip()]
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    for i in range(args.runs):
        for cfg in cfgs:
            rec = run_once(cfg, i, args.proxy, args.max_steps)
            with out.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            print(json.dumps({k: rec.get(k) for k in ("cfg", "run", "status", "steps", "seconds",
                                                      "ds_calls", "jev_calls", "sheet", "error")},
                             ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
