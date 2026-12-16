#!/usr/bin/env python3
"""Remote worker: polls the coordinator for a task, runs it in a local Xvfb desktop,
reports steps/heartbeat/finish over HTTP. Runs anywhere that can reach the coordinator."""
from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sky.desktop import Desktop  # noqa: E402
from sky.orchestrator import history_from_steps, run_task  # noqa: E402
from sky.profiles import Profile, ProfileStore  # noqa: E402
from sky.remote_store import RemoteStore  # noqa: E402

INPUT_XY = (460, 419)
SUBMIT_XY = (300, 516)


class ScriptedPlanner:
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


def process(claim: dict, store: RemoteStore) -> None:
    task = claim["task"]
    aid = claim["assignment_id"]
    profile = Profile.from_dict(claim.get("profile") or {"name": task["profile"]})
    budget = claim.get("step_budget")
    pstore = ProfileStore(ROOT / ".profiles")
    pstore.save(profile)

    stop_hb = threading.Event()

    def beat():
        while not stop_hb.wait(10):
            try:
                store.heartbeat(aid)
            except Exception:  # noqa: BLE001
                pass

    if aid is not None:
        threading.Thread(target=beat, daemon=True).start()

    w, h = profile.window or (1366, 768)
    desk = Desktop(w, h, speed=profile.speed, allowed_apps=profile.allowed_apps).start()
    try:
        url = profile.start_url or (ROOT / "scripts" / "demo_page.html").resolve().as_uri()
        desk.launch_browser(
            str(pstore.browser_data_dir(profile.name, tenant_id=profile.tenant_id)),
            url=url,
            engine=profile.browser_engine,
            proxy=profile.proxy,
            locale=profile.locale,
            timezone_id=profile.timezone_id,
            download_dir=str(pstore.media_dir(profile.name, tenant_id=profile.tenant_id)),
        )
        desk.wait_until_ready(timeout=4.5)

        mode = (task.get("planner") or "auto").lower()
        max_steps = 30 if mode == "auto" else 8
        if budget is not None:
            max_steps = min(max_steps, int(budget))
        if max_steps <= 0:
            store.finish(task["id"], "blocked", "daily step budget exhausted", assignment_id=aid)
            return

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

        shots = ROOT / ".screenshots" / "tasks" / f"task-{task['id']}"
        try:
            prior = store.list_steps(task["id"]) if hasattr(store, "list_steps") else []
        except Exception:  # noqa: BLE001
            prior = []
        initial_history = history_from_steps(prior[-8:])
        usage = None
        if mode == "auto":
            from sky.planner_deepseek import DeepSeekPlanner
            planner = DeepSeekPlanner()
            jev = None
            if os.environ.get("SKY_USE_JEV") == "1" and os.environ.get("TYPESAFE_API_KEY"):
                from sky.jev import Jev
                jev = Jev()
            history, status = run_task(desk, planner, jev, task["goal"], max_steps=max_steps,
                                       shots=shots, store=store, task_id=task["id"], assignment_id=aid,
                                       tenant_id=profile.tenant_id,
                                       should_stop=should_stop, privacy=profile.privacy_mode,
                                       risk_review=risk_review, initial_history=initial_history,
                                       dry_run=(profile.mode == "guide"),
                                       review_all=(profile.mode == "review"),
                                       use_sheet=os.environ.get("SKY_USE_SHEET", "0") == "1")
            usage = {"deepseek": dict(planner.usage), "jev": dict(jev.usage) if jev else None}
        else:
            history, status = run_task(desk, ScriptedPlanner(profile.name), None, task["goal"],
                                       max_steps=max_steps, shots=shots, store=store, task_id=task["id"],
                                       assignment_id=aid, verify=False, should_stop=should_stop,
                                       privacy=profile.privacy_mode, initial_history=initial_history)

        final = {"done": "done", "blocked": "blocked"}.get(status, "failed")
        store.finish(task["id"], final,
                     json.dumps({"status": status, "steps": len(history), "usage": usage}, ensure_ascii=False),
                     assignment_id=aid)
        if final == "blocked":
            from sky.notify import notify
            q = f"task {task['id']} ({task['profile']}) blocked: needs a human"
            store.raise_attention(task["id"], "blocked", q)
            notify(q)
        print(f"task {task['id']} {status} steps={len(history)}", flush=True)
    except Exception as exc:  # noqa: BLE001
        store.finish(task["id"], "failed", f"error: {exc}", assignment_id=aid)
        print(f"task {task['id']} failed: {exc}", flush=True)
    finally:
        stop_hb.set()
        desk.stop()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--coordinator", required=True)
    ap.add_argument("--token", default=None)
    ap.add_argument("--worker-id", default=None)
    ap.add_argument("--poll", type=float, default=2.0)
    ap.add_argument("--once", action="store_true")
    args = ap.parse_args()
    worker = args.worker_id or f"remote-{socket.gethostname()}-{os.getpid()}"
    store = RemoteStore(args.coordinator, args.token)
    while True:
        claim = store.claim(worker)
        if claim:
            process(claim, store)
            if args.once:
                break
        else:
            if args.once:
                break
            time.sleep(args.poll)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
