"""Queue runner: claims queued tasks, spawns one worker process per task, reaps and recovers.

From dsh-superagent: state lives in the store (transactional writes); workers are replaceable
executors; an interrupted Assignment is detected by heartbeat and requeued on startup.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

from .tasks import TaskStore

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_WORKER = ROOT / "scripts" / "worker_runner.py"


def run_queue(db_path: str | Path, *, max_workers: int = 2, planner: str | None = None,
              worker_script: str | Path | None = None, stale_after: float = 600.0,
              poll: float = 0.5, env: dict | None = None, verbose: bool = True,
              max_per_site: int | None = 1, site_cooldown: float = 0.0) -> dict:
    store = TaskStore(db_path)
    requeued = store.requeue_stale(stale_after)
    if planner:
        # allow forcing the planner for every queued task (tests / scheduled runs)
        store.conn.execute("UPDATE tasks SET planner=? WHERE status='queued'", (planner,))
        store.conn.commit()
    worker_script = Path(worker_script or DEFAULT_WORKER)
    procs: dict[int, tuple[subprocess.Popen, dict]] = {}
    seq = 0
    while True:
        while len(procs) < max_workers:
            seq += 1
            task = store.claim_next(f"worker-{os.getpid()}-{seq}",
                                    max_per_site=max_per_site, site_cooldown=site_cooldown)
            if task is None:
                break
            cmd = [sys.executable, str(worker_script), "--db", str(db_path), "--task-id", str(task["id"]),
                   "--assignment-id", str(task["assignment_id"])]
            p = subprocess.Popen(cmd, env=env)
            procs[p.pid] = (p, task)
            if verbose:
                print(f"[scheduler] start task {task['id']} ({task['profile']}) pid={p.pid}", flush=True)
        for pid, (p, task) in list(procs.items()):
            rc = p.poll()
            if rc is None:
                continue
            del procs[pid]
            t = store.get(task["id"])
            if t and t["status"] == "running":
                store.finish(task["id"], "failed", f"worker exited rc={rc} without finishing")
            if verbose:
                print(f"[scheduler] task {task['id']} exit rc={rc}", flush=True)
        if not procs and store.count("queued") == 0:
            break
        if not procs:
            # queued but nothing claimed: avoid a busy loop
            time.sleep(poll)
            if store.count("queued") == 0:
                break
        time.sleep(poll)
    summary = {
        "requeued": requeued,
        "done": store.count("done"),
        "failed": store.count("failed"),
        "blocked": store.count("blocked"),
        "queued": store.count("queued"),
        "tasks": store.list(),
    }
    store.close()
    return summary
