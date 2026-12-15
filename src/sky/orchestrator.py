"""DeepSeek (planner) + JEV (grounding/verification) + XTEST executor.

Each step: screenshot -> screen-state gate -> plan -> act -> wait for visual change ->
record (before/after + action + outcome) -> loop. Planner 'done' must pass a JEV Noul check.
"""
from __future__ import annotations

import time
from pathlib import Path

from .desktop import Desktop
from .jev import Jev
from .pixels import wait_for_change
from .planner_deepseek import DeepSeekPlanner


def _center(box: dict, w: int, h: int) -> tuple[float, float]:
    x = (float(box["left"]) + float(box["right"])) / 2.0 * w
    y = (float(box["top"]) + float(box["bottom"])) / 2.0 * h
    return x, y


def _save(shots: Path | None, name: str, data: bytes) -> str | None:
    if shots is None:
        return None
    shots.mkdir(parents=True, exist_ok=True)
    p = shots / name
    p.write_bytes(data)
    return str(p)


def _screen_state(jev: Jev, frame: bytes) -> dict:
    return jev.choice(
        frame,
        "What state is this screen in?",
        {
            "normal": "an ordinary usable page or application",
            "captcha_or_login": "a CAPTCHA, human verification, login wall, or two-factor prompt",
            "error": "an error page, access denied page, or browser crash/error",
        },
    )


def _perform(desk: Desktop, jev: Jev, frame: bytes, act: dict) -> dict | None:
    kind = act.get("type")
    if kind == "click":
        target = act.get("target")
        if target:
            ans = jev.box(frame, target)
            box = ans["box"]
            x, y = _center(box, desk.width, desk.height)
            grounded = {"target": target, "box": box, "confidence": ans.get("confidence"),
                        "x": round(x), "y": round(y)}
            desk.click(x, y)
            return grounded
        desk.click(float(act["x"]), float(act["y"]))
        return None
    if kind == "type":
        desk.type_text(str(act.get("text", "")))
        return None
    if kind == "press":
        desk.press(str(act.get("key", "Enter")))
        return None
    if kind == "scroll":
        desk.scroll(float(act.get("dy", 400)))
        return None
    if kind == "wait":
        time.sleep(max(0.0, float(act.get("ms", 500)) / 1000.0))
        return None
    raise ValueError(f"unknown action: {act}")


def run_task(desk: Desktop, planner: DeepSeekPlanner, jev: Jev, goal: str, *,
             max_steps: int = 15, shots: Path | None = None, store=None, task_id: int | None = None,
             assignment_id: int | None = None, verify: bool = True, done_confidence: float = 0.8,
             blocked_confidence: float = 0.7, no_change_limit: int = 2,
             change_timeout: float = 6.0) -> tuple[list, str]:
    history: list = []
    no_change_streak = 0
    premature_done = 0

    def record(step_no: int, action: dict, *, grounded=None, outcome=None,
               before_path=None, after_path=None, latency_ms=None):
        if store is not None and task_id is not None:
            store.add_step(task_id, step_no, action, assignment_id=assignment_id,
                           grounded=grounded, outcome=outcome,
                           before_path=before_path, after_path=after_path, latency_ms=latency_ms)

    for step in range(max_steps):
        frame = desk.grab(fmt="png")
        before_path = _save(shots, f"step-{step:02d}-before.png", frame)

        state = None
        if verify:
            state = _screen_state(jev, frame)
            if state.get("choice") != "normal" and float(state.get("confidence", 0)) >= blocked_confidence:
                outcome = {"state": state, "reason": "screen requires a human"}
                history.append({"step": step, "action": {"type": "blocked"}, "outcome": outcome})
                record(step, {"type": "blocked"}, outcome=outcome, before_path=before_path)
                return history, "blocked"

        act = planner.plan(goal, frame, history)
        kind = act.get("type")
        entry = {"step": step, "action": act}

        if kind == "done":
            p = 1.0
            if verify:
                p = float(jev.noul(frame, f"The screenshot shows the task is complete: {goal}"))
            outcome = {"done_check": round(p, 3)}
            entry["outcome"] = outcome
            history.append(entry)
            record(step, act, outcome=outcome, before_path=before_path)
            if p >= done_confidence or not verify:
                return history, "done"
            premature_done += 1
            if premature_done >= 2:
                return history, "blocked"
            continue

        t0 = time.time()
        grounded = _perform(desk, jev, frame, act) if kind in ("click", "type", "press", "scroll", "wait") \
            else _raise_unknown(kind)
        if kind == "wait":
            after = desk.grab(fmt="png")
            changed, waited = False, float(act.get("ms", 500)) / 1000.0
        else:
            after, changed, waited = wait_for_change(desk, frame, timeout=change_timeout)
            no_change_streak = 0 if changed else no_change_streak + 1
        after_path = _save(shots, f"step-{step:02d}-after.png", after)
        outcome = {"changed": changed, "wait_s": round(waited, 2), "no_change_streak": no_change_streak}
        if state is not None:
            outcome["state"] = state
        entry["grounded"] = grounded
        entry["outcome"] = outcome
        history.append(entry)
        record(step, act, grounded=grounded, outcome=outcome, before_path=before_path,
               after_path=after_path, latency_ms=int((time.time() - t0) * 1000))

        if no_change_streak >= no_change_limit:
            return history, "blocked"

    return history, "max_steps"


def _raise_unknown(kind):
    raise ValueError(f"unknown action type: {kind}")
