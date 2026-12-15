#!/usr/bin/env python3
"""入队 3 个任务并用 scheduler 并发跑(离线脚本 planner,不需要模型 key)。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sky.profiles import ProfileStore  # noqa: E402
from sky.scheduler import run_queue  # noqa: E402
from sky.tasks import TaskStore  # noqa: E402


def main() -> int:
    db = ROOT / ".state" / "demo.db"
    db.parent.mkdir(parents=True, exist_ok=True)
    for f in db.parent.glob("demo.db*"):
        f.unlink()
    store = TaskStore(db)
    for name in ("sched-a", "sched-b", "sched-c"):
        store.enqueue(f"fill the demo form and submit (profile {name})", name, planner="scripted")
    store.close()
    summary = run_queue(db, max_workers=3, planner="scripted")
    print("requeued:", summary["requeued"])
    for t in summary["tasks"]:
        print(f"  task {t['id']} {t['profile']}: {t['status']} {t['report']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
