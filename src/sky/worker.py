"""Shared body of both workers: run ONE claimed task on a private desktop.

scripts/worker_runner.py (local SQLite store) and scripts/remote_worker.py (coordinator over
HTTP) both call run_claimed_task(), so they get the same planner settings, the same limits and
the same control signals. Stop requests and review answers travel through the store (the
heartbeat answer and the attention table), so they reach workers on other machines too.
"""
from __future__ import annotations

import io
import json
import os
import sys
import threading
import time
from pathlib import Path

from .desktop import Desktop
from .notify import notify
from .orchestrator import history_from_steps, next_step_no, run_task
from .profiles import Profile, ProfileStore

ROOT = Path(__file__).resolve().parents[2]
DEMO_PAGE = ROOT / "scripts" / "demo_page.html"
STATE_DIR = ROOT / ".state"
APPROVE_ANSWERS = {"approve", "approved", "yes", "y", "ok"}

# centre of the input / Submit button of scripts/demo_page.html on the 1366x800 desktop (Chromium)
INPUT_XY = (460, 419)
SUBMIT_XY = (300, 516)


class ScriptedPlanner:
    """Offline planner for the bundled demo page (no model calls)."""

    def __init__(self, name: str):
        self.name = name

    def plan(self, goal, frame, history, recent_plans=None):
        n = sum(1 for h in history if not h.get("resumed"))
        if n == 0:
            return {"type": "click", "x": INPUT_XY[0], "y": INPUT_XY[1]}
        if n == 1:
            return {"type": "type", "text": f"User {self.name}"}
        if n == 2:
            return {"type": "click", "x": SUBMIT_XY[0], "y": SUBMIT_XY[1]}
        if n == 3:
            return {"type": "wait", "ms": 200}
        return {"type": "done"}


class Lease:
    """Heartbeat thread for one assignment. The heartbeat answer carries the control signals:
    lease 'lost' (the task was recovered and may already run elsewhere: stop acting at once)
    and 'stop' (an operator asked this task to stop)."""

    def __init__(self, store_factory, assignment_id: int | None, *, interval: float = 5.0,
                 close_store: bool = False):
        self._factory = store_factory
        self.assignment_id = assignment_id
        self.interval = interval
        self._close = close_store
        self._quit = threading.Event()
        self._thread: threading.Thread | None = None
        self.lost = False
        self.stop_requested = False
        self.error: str | None = None

    def start(self) -> "Lease":
        if self.assignment_id is not None:
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()
        return self

    def _run(self) -> None:
        st = self._factory()
        try:
            while True:
                try:
                    ans = st.heartbeat(self.assignment_id) or {}
                    self.lost = ans.get("lease") == "lost"
                    self.stop_requested = bool(ans.get("stop"))
                    self.error = None
                except Exception as exc:  # noqa: BLE001  (coordinator unreachable: keep trying)
                    self.error = f"{type(exc).__name__}: {exc}"
                if self.lost or self._quit.wait(self.interval):
                    break
        finally:
            if self._close:
                st.close()

    def stop(self) -> None:
        self._quit.set()


class FrameUploader:
    """Forwards the newest saved frame to the coordinator in the background (latest wins), so
    the live view there can show tasks that run on other machines (privacy_mode 'full' only)."""

    def __init__(self, store, task_id: int, assignment_id: int | None, *, max_side: int = 960,
                 quality: int = 70):
        self.store, self.task_id, self.assignment_id = store, task_id, assignment_id
        self.max_side, self.quality = max_side, quality
        self._slot = None
        self._quit = False
        self._warned = False
        self._cond = threading.Condition()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def __call__(self, name: str, png: bytes) -> None:
        with self._cond:
            self._slot = (name, png)
            self._cond.notify()

    def _run(self) -> None:
        from PIL import Image
        while True:
            with self._cond:
                while self._slot is None and not self._quit:
                    self._cond.wait(1.0)
                if self._slot is None:
                    return
                name, png = self._slot
                self._slot = None
            try:
                img = Image.open(io.BytesIO(png)).convert("RGB")
                img.thumbnail((self.max_side, self.max_side))
                buf = io.BytesIO()
                img.save(buf, "JPEG", quality=self.quality)
                self.store.put_frame(self.task_id, self.assignment_id,
                                     name.rsplit(".", 1)[0] + ".jpg", buf.getvalue())
            except Exception as exc:  # noqa: BLE001
                if not self._warned:  # the live view just stays stale; say so once
                    print(f"task {self.task_id}: frame upload failed: {exc}", file=sys.stderr, flush=True)
                    self._warned = True

    def close(self) -> None:
        with self._cond:
            self._quit = True
            self._cond.notify()
        self._thread.join(timeout=10)  # the last frame is still sent


def browser_preflight(timeout: float = 40.0) -> None:
    """Start a throwaway desktop + browser once. Raises (with the browser's own error) when
    the browser cannot run on this machine, so a broken worker does not claim tasks and fail
    every one of them."""
    import tempfile
    with tempfile.TemporaryDirectory(prefix="sky-preflight-") as profile_dir:
        desk = Desktop(800, 600).start()
        try:
            proc = desk.launch_browser(profile_dir, url="about:blank")
            desk.wait_browser_ready(proc, timeout=timeout, max_settle=1.0)
        finally:
            desk.stop()


def run_claimed_task(store, task: dict, profile: Profile, *, assignment_id: int | None,
                     pstore: ProfileStore, hb_store_factory, close_hb_store: bool = False,
                     max_steps: int = 15, risk_threshold: float = 0.7, step_budget: int | None = None,
                     upload_frames: bool = False) -> str:
    """Run a claimed task to its end and report it. Returns the final task status
    (done / blocked / failed), or 'lease_lost' when the result was not ours to report."""
    task_id = task["id"]
    uploader = None

    def finish(status: str, report: str) -> bool:
        if uploader is not None:
            uploader.close()  # the last frames go out while the lease still accepts them
        ok = store.finish(task_id, status, report, assignment_id=assignment_id)
        if not ok:
            print(f"task {task_id}: lease lost, result '{status}' discarded", flush=True)
        return ok

    if step_budget is not None:
        max_steps = min(max_steps, int(step_budget))
    if max_steps <= 0:
        finish("blocked", "daily step budget exhausted")
        print(f"task {task_id} blocked: daily step budget exhausted", flush=True)
        return "blocked"

    lease = Lease(hb_store_factory, assignment_id, close_store=close_hb_store).start()
    uploader = (FrameUploader(store, task_id, assignment_id)
                if upload_frames and profile.privacy_mode == "full" and hasattr(store, "put_frame") else None)
    desk = Desktop(1366, 800, speed=profile.speed, allowed_apps=profile.allowed_apps).start()
    try:
        url = profile.start_url or DEMO_PAGE.resolve().as_uri()
        proc = desk.launch_browser(str(pstore.dir_for(profile.name)), url=url, proxy=profile.proxy,
                                   locale=profile.locale, timezone_id=profile.timezone_id)
        desk.wait_browser_ready(proc)

        if profile.proxy:
            try:
                from .egress import check_egress, summarize_egress
                eg = summarize_egress(check_egress(profile.proxy), expected_timezone=profile.timezone_id)
                store.add_event("egress", json.dumps(eg, ensure_ascii=False))
                print(f"egress: {eg.get('ip')} {eg.get('country')} tz={eg.get('timezone')}", flush=True)
            except Exception as exc:  # noqa: BLE001  (recorded; the task still runs)
                store.add_event("egress_error", f"{type(exc).__name__}: {exc}")

        esc_ev = desk.start_esc2_stop()

        def should_stop():
            if lease.lost:
                return "lease lost: the task was recovered and may run elsewhere"
            if lease.stop_requested:
                return "operator stop (live view / attention_cli)"
            if esc_ev.is_set():
                return "Esc pressed twice on the worker desktop"
            if desk.human_moved():
                return "pointer moved by a human"
            if (STATE_DIR / "STOP").exists() or (STATE_DIR / f"STOP-{task_id}").exists():
                return "local STOP file"
            return None

        review_timeout = float(os.environ.get("SKY_REVIEW_TIMEOUT", "600"))

        def risk_review(info: dict) -> bool:
            """Ask a human about THIS action; only an answer to this attention row counts."""
            q = (f"task {task_id} step {info.get('step')}: {info.get('type')} {info.get('target')!r} "
                 f"(risk {info.get('risk')}, review={info.get('review')}) - approve?")
            att_id = store.raise_attention(task_id, "risk_review", q, assignment_id=assignment_id,
                                           step_no=info.get("step"), action=info.get("action"))
            notify(f"{q} [attention {att_id}: approve/reject in the live view or attention_cli]",
                   kind="risk_review")
            deadline = time.time() + review_timeout
            row = None
            while time.time() < deadline and not should_stop():
                row = store.get_attention(att_id)
                if row and row.get("answered_at"):
                    break
                time.sleep(1.0)
            if not (row and row.get("answered_at")):
                row = store.close_attention(att_id, "expired")  # keeps an answer that raced in
            return str((row or {}).get("answer") or "").strip().lower() in APPROVE_ANSWERS

        shots = ROOT / ".screenshots" / "tasks" / f"task-{task_id}"
        prior = store.list_steps(task_id)
        initial_history = history_from_steps(prior[-8:])
        common = dict(max_steps=max_steps, shots=shots, store=store, task_id=task_id,
                      assignment_id=assignment_id, should_stop=should_stop, privacy=profile.privacy_mode,
                      initial_history=initial_history, step_offset=next_step_no(prior), on_frame=uploader)
        usage = None
        if (task.get("planner") or "auto").lower() == "auto":
            from .jev import Jev
            from .planner_deepseek import DeepSeekPlanner
            planner = DeepSeekPlanner(reasoning_effort=os.environ.get("SKY_DEEPSEEK_EFFORT", "low"),
                                      screen=(desk.width, desk.height))
            jev = Jev()
            history, status = run_task(
                desk, planner, jev, task["goal"], **common,
                plan_batch=int(os.environ.get("SKY_PLAN_BATCH", "3")),
                risk_review=risk_review, risk_threshold=risk_threshold, secrets=profile.secrets,
                dry_run=(profile.mode == "guide"), review_all=(profile.mode == "review"),
                use_sheet=os.environ.get("SKY_USE_SHEET", "0") == "1",
            )
            usage = {"deepseek": dict(planner.usage), "jev": dict(jev.usage)}
        else:
            history, status = run_task(desk, ScriptedPlanner(profile.name), None, task["goal"],
                                       verify=False, **common)

        if lease.lost:
            print(f"task {task_id}: lease lost during the run; not reporting a result", flush=True)
            return "lease_lost"
        final = {"done": "done", "blocked": "blocked"}.get(status, "failed")
        report = {"status": status, "steps": len(history) - len(initial_history), "usage": usage}
        last = history[-1] if history else {}
        why = (last.get("outcome") or {}).get("reason") or (last.get("outcome") or {}).get("error")
        if final != "done" and why:
            report["reason"] = why
        if not finish(final, json.dumps(report, ensure_ascii=False)):
            return "lease_lost"
        if final == "blocked":
            q = (f"task {task_id} ({task['profile']}) is blocked and needs a human: {why or status}; "
                 f"goal: {(task['goal'] or '')[:120]}")
            store.raise_attention(task_id, "blocked", q)
            notify(q)
        print(f"task {task_id} {status} display={desk.display} steps={report['steps']}", flush=True)
        return final
    except Exception as exc:  # noqa: BLE001
        if lease.lost:
            print(f"task {task_id}: lease lost ({type(exc).__name__}: {exc})", flush=True)
            return "lease_lost"
        finish("failed", f"error: {type(exc).__name__}: {exc}")
        print(f"task {task_id} failed: {type(exc).__name__}: {exc}", flush=True)
        return "failed"
    finally:
        lease.stop()
        if uploader is not None:
            uploader.close()
        desk.stop()
