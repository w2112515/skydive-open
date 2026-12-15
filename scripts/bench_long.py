#!/usr/bin/env python3
"""Benchmark runner for long tasks: compares configs on the same goal with fresh profiles.

  python3 scripts/bench_long.py --runs 3 --configs I,G --proxy socks5://127.0.0.1:10808
Appends one JSON line per run to docs/bench-results.jsonl (the goal text is unchanged, so new
lines compare with the recorded ones). Each line also carries the code version, where the
time went (ms per phase, summed over steps), what went wrong (no-change steps, repeats,
rejected checkpoints, errors, the final reason) and token usage; the full step history of
each run goes to --trace-dir for failure analysis.

Configs: I and G as recorded; Gx = G with the old change detection (no local window), for an
A/B of that change alone; U = G's high-effort sheet made upfront without the JEV judgement,
to test whether the judgement itself helps.
"""
from __future__ import annotations

import argparse
import json
import secrets
import subprocess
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

CONFIGS = {
    "I": dict(use_sheet=False, auto_sheet=False, monitor_sheet=False, on_demand_sheet=True),
    "G": dict(use_sheet=False, auto_sheet=False, monitor_sheet=True, monitor_interval=3, on_demand_sheet=False),
    "Gx": dict(use_sheet=False, auto_sheet=False, monitor_sheet=True, monitor_interval=3, on_demand_sheet=False,
               local_watch=False),
    # G without the JEV "needs a sheet?" judgement: the high-effort sheet is made upfront
    "U": dict(use_sheet=True, sheet_high_effort=True, auto_sheet=False, monitor_sheet=False, on_demand_sheet=False),
}
PHASES = ("plan", "jev", "act", "wait", "effect", "sheet", "monitor_wait", "review")


def code_version() -> str:
    try:
        rev = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True,
                             text=True, check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=ROOT,
                               capture_output=True, text=True, check=True).stdout.strip()
        return rev + ("+dirty" if dirty else "")
    except Exception:  # noqa: BLE001
        return "unknown"


def summarize(history: list) -> dict:
    """Where the time went and what went wrong, from the step outcomes."""
    ms = dict.fromkeys(PHASES, 0)
    counts = {"no_change": 0, "local_change": 0, "repeat": 0, "checkpoint_rejected": 0,
              "checkpoint_advanced": 0, "checkpoint_auto": 0, "errors": 0, "plan_errors": 0}
    for e in history:
        act, oc = e.get("action") or {}, e.get("outcome") or {}
        for k in PHASES:
            ms[k] += int((oc.get("t") or {}).get(k, 0))
        kind = act.get("type")
        if kind in ("click", "type", "press", "scroll") and "changed" in oc and not oc["changed"]:
            counts["no_change"] += 1
        counts["local_change"] += 1 if oc.get("local_change") else 0
        counts["repeat"] += 1 if oc.get("repeat") else 0
        counts["checkpoint_rejected"] += 1 if oc.get("sheet_status") == "rejected" else 0
        counts["checkpoint_advanced"] += 1 if oc.get("sheet_status") == "advanced" else 0
        counts["checkpoint_auto"] += 1 if oc.get("checkpoint_auto") else 0
        if kind == "plan_error":
            counts["plan_errors"] += 1
        elif oc.get("error"):
            counts["errors"] += 1
    last = (history[-1].get("outcome") or {}) if history else {}
    return {"ms": ms, "counts": counts, "reason": last.get("reason") or last.get("error")}


def run_once(cfg: str, run_idx: int, proxy: str | None, max_steps: int, trace_dir: Path) -> dict:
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
    rec: dict = {"cfg": cfg, "run": run_idx, "profile": name, "ts": datetime.now(timezone.utc).isoformat(),
                 "code": code_version()}
    try:
        proc = d.launch_browser(str(ps.dir_for(name)), url="https://automationexercise.com/login", proxy=prof.proxy)
        waited = d.wait_browser_ready(proc)  # fails fast if Chrome cannot start
        time.sleep(max(0.0, 7.0 - waited))  # same start-up allowance as the recorded runs
        p = DeepSeekPlanner(reasoning_effort="low")
        j = Jev()
        t0 = time.time()
        h, status = run_task(d, p, j, GOAL, max_steps=max_steps, plan_batch=3, store=st, task_id=1,
                             risk_review=lambda info: True, **CONFIGS[cfg])
        rec.update(status=status, steps=len(h), seconds=round(time.time() - t0, 1),
                   ds_calls=p.usage["calls"], jev_calls=j.usage["calls"])
        sheet = st.get_sheet(1)
        rec["sheet"] = bool(sheet)
        rec["checkpoints"] = [{"title": c["title"], "status": c["status"]} for c in (sheet or {}).get("checkpoints", [])]
        rec["titles"] = d.window_titles()
        rec.update(summarize(h))
        rec["ds_tokens"] = {k: v for k, v in p.usage.items() if k != "calls"}
        trace_dir.mkdir(parents=True, exist_ok=True)
        (trace_dir / f"{name}.json").write_text(json.dumps(h, ensure_ascii=False, indent=1, default=str))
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
    ap.add_argument("--trace-dir", default=str(ROOT / ".state" / "bench-traces"))
    args = ap.parse_args()
    cfgs = [c.strip() for c in args.configs.split(",") if c.strip()]
    unknown = [c for c in cfgs if c not in CONFIGS]
    if unknown:
        ap.error(f"unknown config(s) {unknown}; known: {sorted(CONFIGS)}")
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    for i in range(args.runs):
        for cfg in cfgs:  # interleaved, so both configs see the same time windows
            rec = run_once(cfg, i, args.proxy, args.max_steps, Path(args.trace_dir))
            with out.open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            print(json.dumps({k: rec.get(k) for k in ("cfg", "run", "status", "steps", "seconds", "ds_calls",
                                                      "jev_calls", "reason", "ms", "error")},
                             ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
