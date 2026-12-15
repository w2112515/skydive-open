"""Queue runner: claims queued tasks, spawns one worker process per task, reaps and recovers.

From dsh-superagent: state lives in the store (transactional writes); workers are replaceable
executors; an interrupted Assignment is detected by its missing heartbeat and requeued (on
startup and every `stale_check` seconds while running).
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

from .policy import Policy
from .tasks import TaskStore

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_WORKER = ROOT / "scripts" / "worker_runner.py"


def run_queue(db_path: str | Path, *, max_workers: int = 2, planner: str | None = None,
              worker_script: str | Path | None = None, stale_after: float = 120.0,
              poll: float = 0.5, env: dict | None = None, verbose: bool = True,
              max_per_site: int | None = 1, site_cooldown: float = 0.0,
              policy_path: str | Path | None = None, stale_check: float = 30.0) -> dict:
    store = TaskStore(db_path)
    requeued = store.requeue_stale(stale_after)
    last_stale_check = time.time()
    policy = Policy.load(policy_path)

    def accept(t):
        return policy.site_allowed(t.get("site") or "")

    # policy may have changed since enqueue: re-check queued tasks before claiming
    for t in store.list("queued"):
        if not accept(t):
            store.mark_denied(t["id"], "site not allowed by current policy")
    if planner:
        # allow forcing the planner for every queued task (tests / scheduled runs)
        store.conn.execute("UPDATE tasks SET planner=? WHERE status='queued'", (planner,))
        store.conn.commit()
    worker_script = Path(worker_script or DEFAULT_WORKER)
    procs: dict[int, tuple[subprocess.Popen, dict]] = {}
    seq = 0
    while True:
        if time.time() - last_stale_check >= stale_check:
            requeued += store.requeue_stale(stale_after)
            last_stale_check = time.time()
        while len(procs) < max_workers:
            seq += 1
            task = store.claim_next(f"worker-{os.getpid()}-{seq}",
                                    max_per_site=max_per_site, site_cooldown=site_cooldown,
                                    accept=accept)
            if task is None:
                break
            cmd = [sys.executable, str(worker_script), "--db", str(db_path), "--task-id", str(task["id"]),
                   "--assignment-id", str(task["assignment_id"])]
            if policy_path:
                cmd += ["--policy", str(policy_path)]
            p = subprocess.Popen(cmd, env=env)
            procs[p.pid] = (p, task)
            if verbose:
                print(f"[scheduler] start task {task['id']} ({task['profile']}) pid={p.pid}", flush=True)
        for pid, (p, task) in list(procs.items()):
            rc = p.poll()
            if rc is None:
                continue
            del procs[pid]
            # fenced by the assignment: a no-op if the worker finished, or if the lease was
            # already recovered and the task requeued / claimed again meanwhile
            store.finish(task["id"], "failed", f"worker exited rc={rc} without finishing",
                         assignment_id=task["assignment_id"])
            if verbose:
                print(f"[scheduler] task {task['id']} exit rc={rc}", flush=True)
        if not procs and store.count("queued") == 0:
            break
        if not procs:
            # 剩下的 queued 全被 policy 拒了就直接退出,否则等冷却/限额
            if not any(accept(t) for t in store.list("queued")):
                break
            time.sleep(poll)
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
