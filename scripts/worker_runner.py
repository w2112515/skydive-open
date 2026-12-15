#!/usr/bin/env python3
"""One task -> one worker process -> one private Xvfb desktop. Heartbeat + step log + task store."""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sky.desktop import Desktop  # noqa: E402
from sky.orchestrator import history_from_steps, run_task  # noqa: E402
from sky.policy import Policy  # noqa: E402
from sky.profiles import ProfileStore  # noqa: E402
from sky.tasks import TaskStore  # noqa: E402

INPUT_XY = (460, 419)
SUBMIT_XY = (300, 516)


class ScriptedPlanner:
    """Offline planner for the demo page (no model calls)."""

    def __init__(self, name: str):
        self.name = name

    def plan(self, goal, frame, history):
        n = len(history)
        if n == 0:
            return {"type": "click", "x": INPUT_XY[0], "y": INPUT_XY[1]}
        if n == 1:
            return {"type": "type", "text": f"User {self.name}"}
        if n == 2:
            return {"type": "click", "x": SUBMIT_XY[0], "y": SUBMIT_XY[1]}
        if n == 3:
            return {"type": "wait", "ms": 200}
        return {"type": "done"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--task-id", type=int, required=True)
    ap.add_argument("--assignment-id", type=int, default=None)
    ap.add_argument("--policy", default=None)
    args = ap.parse_args()

    store = TaskStore(args.db)
    task = store.get(args.task_id)
    if not task:
        print("task not found", args.task_id)
        return 2

    policy = Policy.load(args.policy or (ROOT / ".state" / "policy.json"))

    # 心跳线程:用自己的连接,长任务不会被 requeue_stale 误回收
    stop_hb = threading.Event()

    def beat():
        hb = TaskStore(args.db)
        try:
            while not stop_hb.wait(10):
                if args.assignment_id is not None:
                    hb.heartbeat(args.assignment_id)
        finally:
            hb.close()

    if args.assignment_id is not None:
        threading.Thread(target=beat, daemon=True).start()

    pstore = ProfileStore(ROOT / ".profiles")
    profile = pstore.load(task["profile"])
    pstore.save(profile)
    desk = Desktop(1366, 800, speed=profile.speed, allowed_apps=profile.allowed_apps).start()
    try:
        url = profile.start_url or (ROOT / "scripts" / "demo_page.html").resolve().as_uri()
        desk.launch_browser(
            str(pstore.dir_for(profile.name)), url=url, proxy=profile.proxy,
            locale=profile.locale, timezone_id=profile.timezone_id,
        )
        time.sleep(4)

        if profile.proxy:
            try:
                from sky.egress import check_egress, summarize_egress
                eg = summarize_egress(check_egress(profile.proxy), expected_timezone=profile.timezone_id)
                store.add_event("egress", json.dumps(eg, ensure_ascii=False))
                print(f"egress: {eg.get('ip')} {eg.get('country')} tz={eg.get('timezone')}", flush=True)
            except Exception as exc:  # noqa: BLE001
                store.add_event("egress_error", str(exc))

        esc_ev = desk.start_esc2_stop()

        def should_stop() -> bool:
            return (esc_ev.is_set() or desk.human_moved()
                    or (ROOT / ".state" / "STOP").exists()
                    or (ROOT / ".state" / f"STOP-{task['id']}").exists())

        def risk_review(info) -> bool:
            from sky.notify import notify
            q = f"task {task['id']} risk review: {info}"
            store.raise_attention(task["id"], "risk_review", q)
            notify(q, kind="risk_review")
            p = ROOT / ".state" / f"APPROVE-{task['id']}"
            deadline = time.time() + float(os.environ.get("SKY_REVIEW_TIMEOUT", "10"))
            while time.time() < deadline:
                if p.exists():
                    try:
                        p.unlink()
                    except OSError:
                        pass
                    return True
                time.sleep(0.25)
            return False

        budget_steps = 999
        if policy.max_steps_per_profile_per_day is not None:
            remaining = policy.max_steps_per_profile_per_day - store.count_steps_day(profile.name)
            if remaining <= 0:
                store.finish(task["id"], "blocked", "daily step budget exhausted",
                             assignment_id=args.assignment_id)
                print(f"task {task['id']} blocked: daily step budget exhausted", flush=True)
                return 0
            budget_steps = remaining

        shots = ROOT / ".screenshots" / "tasks" / f"task-{task['id']}"
        try:
            prior = store.list_steps(task["id"]) if hasattr(store, "list_steps") else []
        except Exception:  # noqa: BLE001
            prior = []
        initial_history = history_from_steps(prior[-8:])
        planner_mode = (task.get("planner") or "auto").lower()
        usage = None
        if planner_mode == "auto":
            from sky.jev import Jev
            from sky.planner_deepseek import DeepSeekPlanner
            planner = DeepSeekPlanner(reasoning_effort=os.environ.get("SKY_DEEPSEEK_EFFORT", "low"))
            jev = Jev()
            history, status = run_task(
                desk, planner, jev, task["goal"], max_steps=min(12, budget_steps),
                shots=shots, store=store, task_id=task["id"], assignment_id=args.assignment_id,
                should_stop=should_stop, plan_batch=int(os.environ.get("SKY_PLAN_BATCH", "3")),
                privacy=profile.privacy_mode, risk_review=risk_review,
                initial_history=initial_history,
                dry_run=(profile.mode == "guide"), review_all=(profile.mode == "review"),
                use_sheet=os.environ.get("SKY_USE_SHEET", "0") == "1",
            )
            usage = {"deepseek": dict(planner.usage), "jev": dict(jev.usage)}
        else:
            history, status = run_task(
                desk, ScriptedPlanner(profile.name), None, task["goal"],
                max_steps=min(8, budget_steps),
                shots=shots, store=store, task_id=task["id"], assignment_id=args.assignment_id,
                verify=False, should_stop=should_stop, privacy=profile.privacy_mode,
                initial_history=initial_history,
            )

        final_status = {"done": "done", "blocked": "blocked"}.get(status, "failed")
        report = json.dumps({"status": status, "steps": len(history), "usage": usage}, ensure_ascii=False)
        store.finish(task["id"], final_status, report, assignment_id=args.assignment_id)
        if final_status == "blocked":
            from sky.notify import notify
            q = (f"task {task['id']} ({task['profile']}) is blocked and needs a human: "
                 f"{(task['goal'] or '')[:120]}")
            store.raise_attention(task["id"], "blocked", q)
            notify(q)
        print(f"task {task['id']} {status} display={desk.display} steps={len(history)}", flush=True)
    except Exception as exc:  # noqa: BLE001
        store.finish(task["id"], "failed", f"error: {exc}", assignment_id=args.assignment_id)
        print(f"task {task['id']} failed: {exc}", flush=True)
        return 1
    finally:
        stop_hb.set()
        desk.stop()
        store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
