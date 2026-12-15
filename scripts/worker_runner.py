#!/usr/bin/env python3
"""One task -> one worker process -> one private Xvfb desktop. Updates the task store."""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sky.agent_desktop import run_desktop_agent  # noqa: E402
from sky.desktop import Desktop  # noqa: E402
from sky.profiles import ProfileStore  # noqa: E402
from sky.tasks import TaskStore  # noqa: E402

INPUT_XY = (460, 474)
SUBMIT_XY = (300, 574)


def scripted_planner(name: str):
    def planner(goal, frame, history):
        n = len(history)
        if n == 0:
            return {"type": "click", "x": INPUT_XY[0], "y": INPUT_XY[1]}
        if n == 1:
            return {"type": "type", "text": f"User {name}"}
        if n == 2:
            return {"type": "click", "x": SUBMIT_XY[0], "y": SUBMIT_XY[1]}
        if n == 3:
            return {"type": "wait", "ms": 200}
        return {"type": "done"}
    return planner


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--task-id", type=int, required=True)
    args = ap.parse_args()

    store = TaskStore(args.db)
    task = store.get(args.task_id)
    if not task:
        print("task not found", args.task_id)
        return 2

    desk = Desktop(1366, 800).start()
    try:
        pstore = ProfileStore(ROOT / ".profiles")
        profile = pstore.load(task["profile"])
        pstore.save(profile)
        url = profile.start_url or (ROOT / "scripts" / "demo_page.html").resolve().as_uri()
        desk.launch_browser(
            str(pstore.dir_for(profile.name)), url=url, proxy=profile.proxy,
            locale=profile.locale, timezone_id=profile.timezone_id,
        )
        time.sleep(4)

        planner_mode = (task.get("planner") or "auto").lower()
        if planner_mode == "auto":
            from sky.jev import Jev
            from sky.orchestrator import run_task
            from sky.planner_deepseek import DeepSeekPlanner
            history, status = run_task(desk, DeepSeekPlanner(), Jev(), task["goal"], max_steps=12)
        else:
            history, status = run_desktop_agent(
                desk, scripted_planner(profile.name), task["goal"], max_steps=8, fmt="png"
            )

        shots = ROOT / ".screenshots" / "tasks"
        shots.mkdir(parents=True, exist_ok=True)
        (shots / f"task-{task['id']}-final.png").write_bytes(desk.grab(fmt="png"))
        report = json.dumps({"status": status, "steps": len(history)}, ensure_ascii=False)
        store.finish(task["id"], "done" if status == "done" else "failed", report)
        print(f"task {task['id']} {status} display={desk.display} steps={len(history)}", flush=True)
    except Exception as exc:  # noqa: BLE001
        store.finish(task["id"], "failed", f"error: {exc}")
        print(f"task {task['id']} failed: {exc}", flush=True)
        return 1
    finally:
        desk.stop()
        store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
