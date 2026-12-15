"""DeepSeek (planner) + JEV (grounding/verification) + XTEST executor.

Per step: latest frame -> (batched) plan -> ONE merged JEV request (state + risk + box)
-> act -> wait for visual change -> record -> loop. Planner 'done' must pass a JEV Noul check.

A failed action (target not found, unknown key, app not allowed, paste refused, ...) is not
performed blindly and does not end the task: the error is recorded and shown to the planner,
which gets to try something else. `error_limit` consecutive errors end the task as "error".

Long tasks can carry a TASK SHEET (tasksheet.py): 2-5 coarse checkpoints re-injected into every
planner call. It is created upfront (use_sheet), after `auto_sheet_after` steps (auto_sheet), when a
parallel JEV monitor says the task needs one (monitor_sheet), or when the run gets stuck
(on_demand_sheet). Checkpoints advance on an explicit `checkpoint` action (JEV-checked) or when the
merged JEV request is confident the current one is complete.
"""
from __future__ import annotations

import hashlib
import inspect
import json
import os
import re
import threading
import time
from io import BytesIO
from pathlib import Path

from PIL import Image

from .desktop import Desktop
from .jev import Jev
from .pixels import diff_mask, masked_ratio, shrink_png, to_jpeg, wait_for_change
from .tasksheet import advance as sheet_advance
from .tasksheet import current_checkpoint, new_sheet

STATE_CRITERIA = {
    "normal": "an ordinary usable page or application",
    "login_form": "an ordinary username/password sign-in form that the task may ask the agent to fill in",
    "captcha_or_login": "a CAPTCHA, human-verification challenge, two-factor prompt, or security/blocked screen",
    "error": "an error page, access denied page, or browser crash/error",
}
ACTION_TYPES = ("click", "type", "press", "scroll", "wait", "checkpoint", "reset", "done")
MAX_WAIT_MS = 10_000
CHANGE_RATIO = 0.001  # same threshold as the capture thread (fraction of 64x64 thumbnail pixels)


class ActionError(Exception):
    """An action could not be carried out; the message is shown to the planner."""

    def __init__(self, message: str, info: dict | None = None):
        super().__init__(message)
        self.info = info


def history_from_steps(steps: list[dict], limit: int = 8) -> list[dict]:
    """Rebuild planner history from persisted steps (used when a task resumes after a requeue)."""
    out: list[dict] = []
    for st in steps[-limit:]:
        try:
            action = st.get("action")
            if isinstance(action, str):
                action = json.loads(action)
            outcome = st.get("outcome")
            if isinstance(outcome, str) and outcome:
                outcome = json.loads(outcome)
            else:
                outcome = outcome or {}
        except (ValueError, TypeError):
            continue
        out.append({"step": st.get("step_no"), "action": action, "outcome": outcome, "resumed": True})
    return out


def next_step_no(steps: list[dict]) -> int:
    """First free step number of a task (a resumed run continues the numbering, so its
    screenshots do not overwrite the earlier run's)."""
    nums = [int(s["step_no"]) for s in steps if s.get("step_no") is not None]
    return max(nums) + 1 if nums else 0


_SECRET_RE = re.compile(r"\{\{secret:([A-Za-z0-9_.-]+)\}\}")


def resolve_secrets(text: str, secrets: dict | None) -> str:
    """Replace {{secret:NAME}} placeholders with the real value, at type time only.

    Values come from the profile's `secrets` or the SKY_SECRET_<NAME> environment variable.
    The planner, the step log and the plan history only ever see the placeholder."""
    def sub(m: re.Match) -> str:
        name = m.group(1)
        if secrets and name in secrets:
            return str(secrets[name])
        env_name = "SKY_SECRET_" + re.sub(r"[^A-Za-z0-9]", "_", name).upper()
        if env_name in os.environ:
            return os.environ[env_name]
        raise ActionError(f"unknown secret {name!r} (not in the profile's secrets, {env_name} not set)")
    return _SECRET_RE.sub(sub, text)


def _center(box: dict, w: int, h: int) -> tuple[float, float]:
    x = (float(box["left"]) + float(box["right"])) / 2.0 * w
    y = (float(box["top"]) + float(box["bottom"])) / 2.0 * h
    return x, y


def _save(shots: Path | None, name: str, data: bytes, privacy: str = "full") -> str | None:
    if privacy == "none":
        return None
    if privacy == "hash":
        return "sha1:" + hashlib.sha1(data).hexdigest()[:16]
    if shots is None:
        return None
    shots.mkdir(parents=True, exist_ok=True)
    p = shots / name
    p.write_bytes(data)
    return str(p)


def _expectation_text(act: dict) -> str:
    """Natural-language expectation for the JEV Noul effect check after an action."""
    kind = act.get("type")
    if kind == "click":
        target = act.get("target") or f"({act.get('x')},{act.get('y')})"
        return f"After clicking {target}, the click took effect and the expected change happened on screen."
    if kind == "type":
        text = str(act.get("text", ""))
        if _SECRET_RE.search(text):
            return "Text has been typed into the focused field (it may be shown masked)."
        return f"The text '{text}' has been typed in and is visible in the focused field."
    if kind == "press":
        return f"Pressing {act.get('key', '')} had the expected effect on the screen."
    if kind == "scroll":
        return "The page scrolled in the requested direction."
    return "The action had the expected effect on the screen."


def _screen_state(jev: Jev, frame: bytes) -> dict:
    return jev.choice(frame, "What state is this screen in?", STATE_CRITERIA)


def _merged_answers(jev: Jev, frame: bytes, act: dict, include_state: bool = True,
                    ask_box: bool = True, checkpoint_title: str | None = None) -> dict:
    """ONE JEV request: state (Choice) + risk (Noul) + box (clicks) + optional checkpoint (Noul)."""
    questions: dict = {}
    if checkpoint_title:
        questions["checkpoint"] = {"type": "noul",
                                   "instructions": "The current checkpoint is complete: " + checkpoint_title}
    if include_state:
        questions["state"] = {"type": "choice", "instructions": "What state is this screen in?",
                              "criteria": STATE_CRITERIA}
    kind = act.get("type")
    if kind in ("click", "press"):
        desc = act.get("target") or act.get("key") or "the action"
        questions["risk"] = {
            "type": "noul",
            "instructions": f"The next action is high-risk or irreversible: {kind} {desc} "
                            "(deleting data, paying, sending messages, changing security settings, logging out).",
        }
    if ask_box and kind == "click" and act.get("target"):
        questions["box"] = {"type": "box", "instructions": act["target"]}
    data = jev.ask(frame, questions)
    return data.get("answers") or {}


def _ground(desk: Desktop, jev: Jev, frame: bytes, target: str, *, planner=None,
            low_conf: float = 0.75, accept_conf: float = 0.5,
            initial: dict | None = None) -> tuple[float, float, dict]:
    """JEV Box -> (if low confidence) crop+zoom re-ask + second full ask -> DeepSeek locate.

    `initial` is a box answer already obtained (the merged request), so it is not asked again.
    Raises ActionError when no location reaches `accept_conf`: no blind clicks."""
    if initial and initial.get("box"):
        best, first_stage = initial, "merged"
    else:
        first_stage = "full"
        try:
            best = jev.box(frame, target)
        except Exception:  # noqa: BLE001
            best = {"box": None, "confidence": 0.0}
    tries = [{"stage": first_stage, "confidence": best.get("confidence")}]
    if float(best.get("confidence") or 0) < low_conf and best.get("box"):
        img = Image.open(BytesIO(frame)).convert("RGB")
        W, H = img.size
        b = best["box"]
        bw, bh = b["right"] - b["left"], b["bottom"] - b["top"]
        if bw <= 0.005 or bh <= 0.005:  # degenerate box -> use a small window around it
            cx, cy = (b["left"] + b["right"]) / 2.0, (b["top"] + b["bottom"]) / 2.0
            b = {"left": cx - 0.05, "right": cx + 0.05, "top": cy - 0.05, "bottom": cy + 0.05}
            bw, bh = b["right"] - b["left"], b["bottom"] - b["top"]
        pad_x, pad_y = max(bw * 0.5, 0.05), max(bh * 0.5, 0.05)
        x0 = max(0, int((b["left"] - pad_x) * W))
        x1 = min(W, int((b["right"] + pad_x) * W))
        y0 = max(0, int((b["top"] - pad_y) * H))
        y1 = min(H, int((b["bottom"] + pad_y) * H))
        if x1 - x0 < 48 or y1 - y0 < 48:  # too small for the grounding model -> grow to 48px min
            cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
            x0, x1 = max(0, cx - 24), min(W, cx + 24)
            y0, y1 = max(0, cy - 24), min(H, cy + 24)
        if x1 - x0 >= 2 and y1 - y0 >= 2:
            try:
                crop = img.crop((x0, y0, x1, y1))
                crop = crop.resize((max(1, (x1 - x0) * 2), max(1, (y1 - y0) * 2)))
                buf = BytesIO()
                crop.save(buf, "PNG")
                c = jev.box(buf.getvalue(), target)
            except Exception:  # noqa: BLE001
                c = None
            if c and c.get("box"):
                cb = c["box"]
                full = {
                    "left": (x0 + cb["left"] * (x1 - x0)) / W,
                    "right": (x0 + cb["right"] * (x1 - x0)) / W,
                    "top": (y0 + cb["top"] * (y1 - y0)) / H,
                    "bottom": (y0 + cb["bottom"] * (y1 - y0)) / H,
                }
                tries.append({"stage": "crop", "confidence": c.get("confidence"), "box": full})
                if float(c.get("confidence") or 0) > float(best.get("confidence") or 0):
                    best = {"box": full, "confidence": c.get("confidence")}
        try:
            again = jev.box(frame, target)
        except Exception:  # noqa: BLE001
            again = None
        if again and again.get("box"):
            tries.append({"stage": "full2", "confidence": again.get("confidence")})
            if float(again.get("confidence") or 0) > float(best.get("confidence") or 0):
                best = again

    conf = float(best.get("confidence") or 0)
    if conf < accept_conf or not best.get("box"):
        if planner is not None and hasattr(planner, "locate"):
            try:
                loc = planner.locate(frame, target)
            except Exception as exc:  # noqa: BLE001
                loc = None
                tries.append({"stage": "deepseek", "error": f"{type(exc).__name__}: {exc}"[:200]})
            else:
                tries.append({"stage": "deepseek", "result": loc})
            if loc and 0 <= loc["x"] < desk.width and 0 <= loc["y"] < desk.height:
                return loc["x"], loc["y"], {"target": target, "confidence": best.get("confidence"),
                                            "tries": tries, "source": "deepseek",
                                            "x": round(loc["x"]), "y": round(loc["y"])}
        raise ActionError(f"target not found with enough confidence (best {conf:.2f}): {target}",
                          {"target": target, "confidence": best.get("confidence"), "tries": tries})

    box = best["box"]
    x, y = _center(box, desk.width, desk.height)
    return x, y, {"target": target, "box": box, "confidence": best.get("confidence"),
                  "x": round(x), "y": round(y), "tries": tries}


def _check_action(act: dict, *, allow_xy: bool) -> str | None:
    """Reject malformed planner output before spending a JEV call on it."""
    kind = act.get("type")
    if kind not in ACTION_TYPES:
        return f"unsupported action type {kind!r}; allowed: {', '.join(ACTION_TYPES)}"
    try:
        if kind == "click" and not act.get("target"):
            if not allow_xy:
                return "click needs a 'target' description (coordinates are not accepted)"
            float(act["x"]), float(act["y"])
        if kind == "type" and not isinstance(act.get("text"), str):
            return "type needs a 'text' string"
        if kind == "press" and not str(act.get("key") or "").strip():
            return "press needs a 'key'"
        if kind == "scroll":
            float(act.get("dy", 400))
        if kind == "wait":
            float(act.get("ms", 500))
    except (KeyError, TypeError, ValueError):
        return f"malformed {kind} action: {json.dumps(act, ensure_ascii=False)[:200]}"
    return None


def _click(desk, x: float, y: float) -> int | None:
    """Click; on a real Desktop also watch the window around the point (hover settled first)."""
    if hasattr(desk, "unwatch"):
        return desk.click(x, y, watch=True)
    desk.click(x, y)
    return None


def _perform(desk: Desktop, jev: Jev | None, jev_frame: bytes, act: dict, *,
             planner=None, ground_low_conf: float = 0.75, ground_accept_conf: float = 0.5,
             pre_box: dict | None = None, secrets: dict | None = None):
    """Returns (grounding info, change seq to wait from or None, click point or None)."""
    kind = act.get("type")
    if kind == "click":
        target = act.get("target")
        if target:
            if jev is None:
                raise ActionError("click by target description needs the grounding model")
            if pre_box and float(pre_box.get("confidence") or 0) >= ground_low_conf:
                box = pre_box["box"]
                x, y = _center(box, desk.width, desk.height)
                info = {"target": target, "box": box, "confidence": pre_box.get("confidence"),
                        "x": round(x), "y": round(y),
                        "tries": [{"stage": "merged", "confidence": pre_box.get("confidence")}]}
            else:
                x, y, info = _ground(desk, jev, jev_frame, target, planner=planner,
                                     low_conf=ground_low_conf, accept_conf=ground_accept_conf,
                                     initial=pre_box)
            return info, _click(desk, x, y), (x, y)
        x, y = float(act["x"]), float(act["y"])
        return None, _click(desk, x, y), (x, y)
    if kind == "type":
        desk.type_text(resolve_secrets(str(act.get("text", "")), secrets))
        return None, None, None
    if kind == "press":
        desk.press(str(act.get("key", "Enter")))
        return None, None, None
    if kind == "scroll":
        desk.scroll(float(act.get("dy", 400)))
        return None, None, None
    if kind == "wait":
        time.sleep(min(MAX_WAIT_MS, max(0.0, float(act.get("ms", 500)))) / 1000.0)
        return None, None, None
    raise ActionError(f"unsupported action type: {kind!r}")


def _frame_and_seq(desk) -> tuple[bytes, int | None]:
    if hasattr(desk, "frame_and_seq"):
        return desk.frame_and_seq()
    if hasattr(desk, "get_frame"):
        return desk.get_frame(), None
    return desk.grab(fmt="png"), None


def _in_background(fn):
    """Run fn() in a daemon thread; returns (thread, box) - box gets 'v' or 'err'."""
    box: dict = {}

    def run():
        try:
            box["v"] = fn()
        except Exception as exc:  # noqa: BLE001
            box["err"] = f"{type(exc).__name__}: {exc}"[:300]

    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t, box


def _needs_human(state: dict | None, min_conf: float) -> bool:
    return bool(state and state.get("choice") not in ("normal", "login_form")
                and float(state.get("confidence", 0)) >= min_conf)


def _accepts_kw(fn, name: str) -> bool:
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False
    return name in params or any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())


def run_task(desk: Desktop, planner, jev, goal: str, *,
             max_steps: int = 15, shots: Path | None = None, store=None, task_id: int | None = None,
             assignment_id: int | None = None, verify: bool = True, done_confidence: float = 0.8,
             blocked_confidence: float = 0.9, no_change_limit: int = 3,
             change_timeout: float = 8.0, jev_scale: float = 0.75, planner_jpeg_quality: int = 80,
             ground_low_conf: float = 0.75, ground_accept_conf: float = 0.5,
             risk_gate: bool = True, risk_threshold: float = 0.7,
             should_stop=None, plan_batch: int = 1, privacy: str = "full",
             risk_review=None, initial_history: list | None = None,
             verify_effect: bool = True, verify_effect_always: bool = False,
             verify_threshold: float = 0.1,
             dry_run: bool = False, review_all: bool = False, step_offset: int = 0,
             secrets: dict | None = None, error_limit: int = 3, on_frame=None,
             allow_xy: bool | None = None, use_sheet: bool = False, auto_sheet: bool = True,
             auto_sheet_after: int = 8, monitor_sheet: bool = False, monitor_interval: int = 3,
             on_demand_sheet: bool = False, checkpoint_conf: float = 0.85,
             checkpoint_reject: float = 0.25, local_watch: bool = True,
             sheet_high_effort: bool = False) -> tuple[list, str]:
    """Returns (history, status); status is done | blocked | max_steps | error.

    should_stop() -> falsy, True or a reason string; risk_review(info) -> bool (approved).
    The effect check (JEV Noul after an action) runs only when the screen showed no pixel
    change, unless verify_effect_always; its score is informational (it never blocks).
    on_frame(name, png) receives saved frames (privacy 'full' only), e.g. to forward them
    to a coordinator. Task sheets need a task_id; they persist when the store has
    get_sheet/set_sheet and otherwise live for this run only."""
    history: list = list(initial_history or [])
    pending: list[dict] = []
    no_change_streak = 0
    premature_done = 0
    error_streak = 0
    if allow_xy is None:
        allow_xy = jev is None  # coordinates only from offline scripted planners
    recent_plans: list = []
    if store is not None and task_id is not None and hasattr(store, "recent_plans"):
        recent_plans = store.recent_plans(task_id, 3)
    track_activity = hasattr(desk, "reset_activity") and hasattr(desk, "activity_mask")
    if track_activity:
        desk.reset_activity()
    plan_kw = _accepts_kw(planner.plan, "recent_plans")
    batch_kw = hasattr(planner, "plan_batch") and _accepts_kw(planner.plan_batch, "recent_plans")
    sheet_kw = _accepts_kw(planner.plan, "sheet")
    batch_sheet_kw = hasattr(planner, "plan_batch") and _accepts_kw(planner.plan_batch, "sheet")
    can_sheet = verify and task_id is not None and hasattr(planner, "plan_sheet")
    persist = store is not None and task_id is not None and hasattr(store, "set_sheet")
    sheet = store.get_sheet(task_id) if persist and hasattr(store, "get_sheet") else None  # resume
    sheet_attempted = sheet is not None
    focus_hint = ""  # one-off NOTE for the next planner call (repeat / rejected checkpoint)
    last_sig = None
    repeat_count = 0
    monitor_next = 0
    watching = local_watch and hasattr(desk, "unwatch")  # change window around the action point
    last_click_xy = None

    def record(step_no: int, action: dict, *, grounded=None, outcome=None,
               before_path=None, after_path=None, latency_ms=None):
        if store is not None and task_id is not None:
            store.add_step(task_id, step_no, action, assignment_id=assignment_id,
                           grounded=grounded, outcome=outcome,
                           before_path=before_path, after_path=after_path, latency_ms=latency_ms)

    def save(name: str, data: bytes) -> str | None:
        path = _save(shots, name, data, privacy)
        if on_frame is not None and privacy == "full":
            on_frame(name, data)
        return path

    def stop_reason() -> str | None:
        if should_stop is None:
            return None
        r = should_stop()
        if not r:
            return None
        return r if isinstance(r, str) else "operator stop switch"

    def timed(key: str, t_start: float) -> None:
        tm[key] = tm.get(key, 0) + int((time.time() - t_start) * 1000)

    def end_step(step_no: int, act: dict, outcome: dict, before_path, grounded=None) -> None:
        outcome["t"] = {**tm, "total": int((time.time() - t_step) * 1000)}
        entry = {"step": step_no, "action": act, "outcome": outcome}
        if grounded is not None:
            entry["grounded"] = grounded
        history.append(entry)
        record(step_no, act, grounded=grounded, outcome=outcome, before_path=before_path)

    def event(kind: str, data) -> None:
        if store is not None and hasattr(store, "add_event"):
            store.add_event(kind, json.dumps(data, ensure_ascii=False) if not isinstance(data, str) else data)

    def set_sheet(new) -> None:
        nonlocal sheet
        sheet = new
        if persist:
            store.set_sheet(task_id, sheet)

    def done_context() -> str:
        parts = []
        for e in history[-10:]:
            a = e.get("action") or {}
            if a.get("type"):
                parts.append(f"{a.get('type')} {(a.get('target') or a.get('text') or a.get('key') or '')[:50]}")
        return "; ".join(parts)

    def make_sheet(img_png: bytes, *, high_effort: bool = False, why: str = "") -> None:
        """Ask the planner for 2-5 coarse checkpoints; a failure is logged, the task goes on."""
        try:
            cps = planner.plan_sheet(goal, to_jpeg(img_png, planner_jpeg_quality), done_context(),
                                     high_effort=high_effort)
        except Exception as exc:  # noqa: BLE001  (the sheet is an aid, not a gate)
            event("sheet_error", {"why": why, "error": f"{type(exc).__name__}: {exc}"[:300]})
            return
        if cps and cps.get("checkpoints"):
            set_sheet(new_sheet(goal, cps["checkpoints"]))
            event("sheet_created", {"why": why, "high_effort": high_effort,
                                    "checkpoints": [c["title"] for c in sheet["checkpoints"]]})
        else:
            event("sheet_error", {"why": why, "error": "planner returned no checkpoints"})

    def plan(img: bytes) -> list[dict]:
        acts: list[dict] = []
        if plan_batch > 1 and hasattr(planner, "plan_batch"):
            kw = {"recent_plans": recent_plans} if batch_kw else {}
            if batch_sheet_kw:
                kw.update(sheet=sheet, hint=focus_hint)
            acts = planner.plan_batch(goal, img, history, plan_batch, **kw)
        if not acts:  # no batch support, or the batch reply had no usable list
            kw = {"recent_plans": recent_plans} if plan_kw else {}
            if sheet_kw:
                kw.update(sheet=sheet, hint=focus_hint)
            acts = [planner.plan(goal, img, history, **kw)]
        bad = [a for a in acts if not isinstance(a, dict)]
        if bad or not acts:
            raise ValueError(f"planner returned no action objects: {str(acts)[:200]}")
        return acts

    tm: dict = {}
    t_step = time.time()
    for i in range(max_steps):
        step = step_offset + i
        tm = {}  # ms per phase of this step: plan / jev / act / wait / effect / sheet / review
        t_step = time.time()
        frame, frame_seq = _frame_and_seq(desk)
        before_path = save(f"step-{step:03d}-before.png", frame)

        reason = stop_reason()
        if reason:
            end_step(step, {"type": "stopped"}, {"reason": reason, "stopped": True}, before_path)
            return history, "blocked"

        jev_frame = shrink_png(frame, jev_scale) if verify else frame

        if i == 0 and use_sheet and sheet is None and can_sheet:
            sheet_attempted = True
            t0 = time.time()
            make_sheet(frame, high_effort=sheet_high_effort, why="use_sheet")
            timed("sheet", t0)
        if (sheet is None and auto_sheet and not sheet_attempted and can_sheet
                and step >= auto_sheet_after):  # only tasks that actually run long pay for it
            sheet_attempted = True
            t0 = time.time()
            make_sheet(frame, why=f"auto_sheet at step {step}")
            timed("sheet", t0)

        # ---- next action: pending plan first, otherwise ask the planner
        if pending:
            act = pending.pop(0)
        else:
            monitor = None
            if monitor_sheet and sheet is None and can_sheet and jev is not None and step >= monitor_next:
                # parallel JEV judgement while the planner thinks: does this task need a sheet?
                q = {"needs_sheet": {
                    "type": "choice",
                    "instructions": "Task: " + goal + " -- does this task need a checkpoint plan (task sheet)?",
                    "criteria": {"needs_sheet": "long multi-step task with many fields/pages, or the agent "
                                                "is going in circles",
                                 "no_sheet": "short/simple task, or the task is almost finished"}}}
                monitor = _in_background(
                    lambda fr=jev_frame: (jev.ask(fr, q).get("answers") or {}).get("needs_sheet"))
            t0 = time.time()
            try:
                acts = plan(to_jpeg(frame, planner_jpeg_quality))
            except Exception as exc:  # noqa: BLE001  (network, non-JSON reply, ...)
                timed("plan", t0)
                error_streak += 1
                end_step(step, {"type": "plan_error"},
                         {"error": f"planner failed: {type(exc).__name__}: {exc}"[:500]}, before_path)
                if error_streak >= error_limit:
                    return history, "error"
                continue
            timed("plan", t0)
            act, pending = acts[0], list(acts[1:])
            if store is not None and task_id is not None and hasattr(store, "add_plan"):
                store.add_plan(task_id, acts)
            recent_plans = (recent_plans + [{"steps": acts}])[-3:]
            if monitor is not None:
                thread, box = monitor
                t0 = time.time()
                thread.join(timeout=15)
                timed("monitor_wait", t0)
                ans = box.get("v") if isinstance(box.get("v"), dict) else {}
                event("sheet_monitor", {"step": step, "answer": ans,
                                        "error": box.get("err") or ("timeout" if thread.is_alive() else None)})
                if ans.get("choice") == "needs_sheet" and float(ans.get("confidence", 0)) >= 0.6:
                    t0 = time.time()
                    make_sheet(frame, high_effort=True, why="monitor")
                    timed("sheet", t0)
                if sheet is None:
                    monitor_next = step + monitor_interval * 2  # back off after "no sheet" / no answer
        kind = act.get("type")

        problem = _check_action(act, allow_xy=allow_xy)
        if problem:
            error_streak += 1
            pending.clear()
            end_step(step, act, {"error": problem}, before_path)
            if error_streak >= error_limit:
                return history, "error"
            continue

        if kind == "checkpoint":
            # the planner says the CURRENT checkpoint is done: JEV checks that one, and only a
            # strong "no" rejects it (the score is noisy: completed checkpoints got 0.2-0.5)
            cur = current_checkpoint(sheet) if sheet else None
            outcome = {"checkpoint": act.get("id")}
            ok = True
            if cur is not None and verify and jev is not None:
                t0 = time.time()
                try:
                    pc = round(float(jev.noul(jev_frame, "The current checkpoint is complete: "
                                              + str(cur.get("title", "")))), 3)
                    outcome["done_check"] = pc
                    ok = pc >= checkpoint_reject
                except Exception as exc:  # noqa: BLE001  (progress marker, not a safety gate)
                    outcome["check_error"] = f"{type(exc).__name__}: {exc}"[:300]
                timed("jev", t0)
            if cur is None:
                outcome["sheet_status"] = "no current checkpoint"
            elif ok:
                set_sheet(sheet_advance(sheet, None))
                outcome["sheet_status"] = "advanced"
            else:
                outcome["sheet_status"] = "rejected"
                focus_hint = (f"Checkpoint {cur.get('id')} was REJECTED by the verifier (score "
                              f"{outcome.get('done_check')}). Do not log out or restart; finish that "
                              "checkpoint first, then emit it again.")
            end_step(step, act, outcome, before_path)
            continue

        if kind == "reset":
            pending.clear()
            no_change_streak = premature_done = error_streak = 0
            end_step(step, act, {"reset": True}, before_path)
            continue

        if kind == "done":
            p = 1.0
            if verify:
                t0 = time.time()
                try:
                    p = float(jev.noul(jev_frame, f"The screenshot shows the task is complete: {goal}"))
                    timed("jev", t0)
                except Exception as exc:  # noqa: BLE001
                    timed("jev", t0)
                    error_streak += 1
                    pending.clear()
                    end_step(step, act, {"error": f"done check failed: {type(exc).__name__}: {exc}"[:500]},
                             before_path)
                    if error_streak >= error_limit:
                        return history, "error"
                    continue
            end_step(step, act, {"done_check": round(p, 3)}, before_path)
            if p >= done_confidence or not verify:
                return history, "done"
            premature_done += 1
            pending.clear()
            if premature_done >= 2:
                history[-1]["outcome"]["reason"] = "done check failed twice"
                return history, "blocked"
            continue

        # ---- one merged JEV request: screen state + risk + target box (+ current checkpoint)
        cur = current_checkpoint(sheet) if sheet else None
        cp_title = str(cur.get("title", "")) if cur else None
        answers: dict = {}
        if verify and jev is not None and kind != "wait":
            t0 = time.time()
            try:
                answers = _merged_answers(jev, jev_frame, act, checkpoint_title=cp_title)
                if _needs_human(answers.get("state"), blocked_confidence):
                    # loading/error screens right after a navigation can be transient: look
                    # once more at a fresh frame (fresh box too) before blocking
                    time.sleep(1.5)
                    frame, frame_seq = _frame_and_seq(desk)
                    jev_frame = shrink_png(frame, jev_scale)
                    first_state = answers.get("state")
                    answers = _merged_answers(jev, jev_frame, act, checkpoint_title=cp_title)
                    if isinstance(answers.get("state"), dict):
                        answers["state"] = {**answers["state"], "first_look": first_state}
                timed("jev", t0)
            except Exception as exc:  # noqa: BLE001
                timed("jev", t0)
                # the state/risk gates could not run: do not act unchecked
                error_streak += 1
                pending.clear()
                end_step(step, act, {"error": f"state/risk check failed, action not performed: "
                                              f"{type(exc).__name__}: {exc}"[:500]}, before_path)
                if error_streak >= error_limit:
                    return history, "error"
                continue
        state = answers.get("state")
        if _needs_human(state, blocked_confidence):
            end_step(step, act, {"state": state, "reason": "screen requires a human"}, before_path)
            return history, "blocked"

        # ---- risk gate / review mode: one human decision, bound to this step's action
        risk = round(float(answers["risk"].get("noul", 0.0)), 3) if "risk" in answers else None
        review = None
        if verify and review_all and kind in ("click", "press"):
            review = "all"
        elif risk_gate and risk is not None and risk >= risk_threshold:
            review = "risk"
        review_info = None
        if review:
            approved = False
            review_error = None
            if risk_review is not None:
                t0 = time.time()
                try:
                    approved = bool(risk_review({"step": step, "type": kind,
                                                 "target": act.get("target") or act.get("key"),
                                                 "risk": risk, "review": review, "action": act}))
                except Exception as exc:  # noqa: BLE001
                    review_error = f"{type(exc).__name__}: {exc}"[:300]
                timed("review", t0)  # waiting for a human, not machine time
            review_info = {"review": review, "approved": approved}
            if not approved:
                # a stop that ended the wait for the reviewer is the real reason
                outcome = {"risk": risk, **review_info,
                           "reason": stop_reason() or ("risk gate blocked" if review == "risk"
                                                       else "review not approved")}
                if review_error:
                    outcome["review_error"] = review_error
                if state is not None:
                    outcome["state"] = state
                end_step(step, act, outcome, before_path)
                return history, "blocked"

        reason = stop_reason()  # planning/review can take a while: check again before acting
        if reason:
            end_step(step, act, {"reason": reason, "stopped": True}, before_path)
            return history, "blocked"

        if dry_run:
            end_step(step, act, {"dry_run": True, "planned": act, "grounded": answers.get("box")}, before_path)
            continue

        # ---- act
        t0 = time.time()
        seq_before_act = desk.capture_change_seq() if hasattr(desk, "capture_change_seq") else None
        # did the screen change by itself since the last action settled (animation / video /
        # late loading)? Then the action's effect is judged outside those regions.
        activity = desk.activity_mask() if track_activity else None
        if activity is not None:
            animated = any(activity)
        else:
            animated = frame_seq is not None and seq_before_act is not None and seq_before_act != frame_seq
        pre_frame = desk.get_frame() if animated else None
        since = seq_before_act
        if watching and kind in ("type", "press") and last_click_xy is not None:
            # the text / key lands in the field clicked before: watch that spot
            since = desk.watch_at(*last_click_xy) or since
        t_act = time.time()
        try:
            grounded, click_since, click_xy = _perform(
                desk, jev, jev_frame, act, planner=planner, ground_low_conf=ground_low_conf,
                ground_accept_conf=ground_accept_conf, pre_box=answers.get("box"), secrets=secrets)
        except Exception as exc:  # noqa: BLE001  (ActionError, unknown key, app not allowed, ...)
            if watching:
                desk.unwatch()
            timed("act", t_act)
            error_streak += 1
            pending.clear()
            outcome = {"error": f"{type(exc).__name__}: {exc}"[:500], "changed": False}
            if review_info:
                outcome.update(review_info)
            end_step(step, act, outcome, before_path, grounded=getattr(exc, "info", None))
            if error_streak >= error_limit:
                return history, "error"
            continue
        error_streak = 0
        timed("act", t_act)
        if click_xy is not None:
            last_click_xy = click_xy
        if click_since is not None:
            since = click_since  # hover styling before the press does not count as an effect

        extra: dict = {}
        if kind == "wait":
            after = desk.get_frame() if hasattr(desk, "get_frame") else desk.grab(fmt="png")
            changed, waited = False, min(MAX_WAIT_MS, float(act.get("ms", 500))) / 1000.0
        else:
            t0 = time.time()
            if hasattr(desk, "wait_for_change"):
                after, changed, waited = desk.wait_for_change(timeout=change_timeout, since=since)
            else:
                after, changed, waited = wait_for_change(desk, frame, timeout=change_timeout)
            timed("wait", t0)
            local_hits = desk.unwatch() if watching else 0
            if track_activity:
                desk.reset_activity()  # the next action's observation window starts now
            if local_hits:
                extra["local_change"] = True  # seen in the window around the action point
            elif animated and changed:
                # judge the action's effect outside the regions that were changing anyway
                exclude = [a or b for a, b in zip(activity or [False] * 4096, diff_mask(frame, pre_frame))]
                ratio = masked_ratio(pre_frame, after, exclude)
                changed = ratio >= CHANGE_RATIO
                extra = {"animated": True, "masked_change": round(ratio, 4)}

        effect_p = None
        effect_override = False
        if (verify and verify_effect and kind in ("click", "type", "press", "scroll")
                and (verify_effect_always or not changed)):
            # small effects (radio/checkbox dots) can stay below the pixel threshold
            t0 = time.time()
            try:
                effect_p = round(float(jev.noul(shrink_png(after, jev_scale), _expectation_text(act))), 3)
            except Exception as exc:  # noqa: BLE001
                extra["effect_error"] = f"{type(exc).__name__}: {exc}"[:200]
            timed("effect", t0)
            # informational only: JEV Noul also gives 0.02-0.1 to actions that worked
            if effect_p is not None and not changed and effect_p >= 0.2:
                changed = effect_override = True
        if kind != "wait":
            no_change_streak = 0 if changed else no_change_streak + 1
            if not changed or (effect_p is not None and effect_p < verify_threshold):
                pending.clear()  # less happened than planned -> re-plan from a fresh frame

        after_path = save(f"step-{step:03d}-after.png", after)
        latency_ms = int((time.time() - t0) * 1000)
        outcome = {"changed": changed, "wait_s": round(waited, 2),
                   "no_change_streak": no_change_streak, "latency_ms": latency_ms, **extra}
        if effect_p is not None:
            outcome["effect_p"] = effect_p
        if effect_override:
            outcome["changed_by_effect"] = True
        if risk is not None:
            outcome["risk"] = risk
        if review_info:
            outcome.update(review_info)
        if state is not None:
            outcome["state"] = state
        cp_p = (answers.get("checkpoint") or {}).get("noul") if cp_title else None
        if cp_p is not None:
            outcome["checkpoint_p"] = round(float(cp_p), 3)
            if sheet is not None and float(cp_p) >= checkpoint_conf:
                set_sheet(sheet_advance(sheet, None))  # the merged request saw it complete
                outcome["checkpoint_auto"] = True

        # the same action again without progress: drop the plan and tell the planner
        sig = json.dumps([kind, act.get("target"), act.get("text"), act.get("key")], ensure_ascii=False)
        progressed = (changed and (effect_p is None or effect_p >= 0.2)) or kind == "wait"
        repeat_count = repeat_count + 1 if sig == last_sig and not progressed else 0
        last_sig = sig
        if repeat_count >= 1:
            focus_hint = ("You repeated the same action with no progress - do NOT repeat it; change "
                          "approach or target, and re-read the TASK SHEET.")
            pending.clear()
            outcome["repeat"] = repeat_count
        elif progressed:
            focus_hint = ""
        blocked = no_change_streak >= no_change_limit
        if blocked:
            outcome["reason"] = f"no visible change after {no_change_streak} actions in a row"
        elif (on_demand_sheet and sheet is None and not sheet_attempted and can_sheet
                and (not changed or repeat_count >= 1
                     or (effect_p is not None and effect_p < verify_threshold))):
            sheet_attempted = True  # stuck signal: ask the planner (normal effort) once for a sheet
            t0 = time.time()
            make_sheet(after, why="on_demand (stuck)")
            timed("sheet", t0)
        outcome["t"] = {**tm, "total": int((time.time() - t_step) * 1000)}
        entry = {"step": step, "action": act, "grounded": grounded, "outcome": outcome}
        history.append(entry)
        record(step, act, grounded=grounded, outcome=outcome, before_path=before_path,
               after_path=after_path, latency_ms=latency_ms)

        if blocked:
            return history, "blocked"

    return history, "max_steps"
