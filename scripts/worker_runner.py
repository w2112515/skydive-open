#!/usr/bin/env python3
"""One task -> one worker process -> one private Xvfb desktop (local SQLite store).

Started by the scheduler with the task's assignment id; the run itself lives in sky.worker."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sky.policy import Policy  # noqa: E402
from sky.profiles import ProfileStore  # noqa: E402
from sky.tasks import TaskStore  # noqa: E402
from sky.worker import run_claimed_task  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--task-id", type=int, required=True)
    ap.add_argument("--assignment-id", type=int, default=None)
    ap.add_argument("--policy", default=None)
    args = ap.parse_args()

    store = TaskStore(args.db)
    try:
        task = store.get(args.task_id)
        if not task:
            print("task not found", args.task_id)
            return 2
        policy = Policy.load(args.policy or (ROOT / ".state" / "policy.json"))
        pstore = ProfileStore(ROOT / ".profiles")
        profile = pstore.load(task["profile"])
        pstore.save(profile)
        ok, reason = policy.task_allowed(task, profile.start_url)
        if not ok:
            store.finish(task["id"], "denied", reason, assignment_id=args.assignment_id)
            print(f"task {task['id']} denied: {reason}", flush=True)
            return 0
        budget = None
        if policy.max_steps_per_profile_per_day is not None:
            budget = policy.max_steps_per_profile_per_day - store.count_steps_day(profile.name)
        run_claimed_task(store, task, profile, assignment_id=args.assignment_id, pstore=pstore,
                         hb_store_factory=lambda: TaskStore(args.db, init_schema=False),
                         close_hb_store=True, max_steps=policy.max_steps_per_task,
                         risk_threshold=policy.risk_threshold, step_budget=budget)
    finally:
        store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
