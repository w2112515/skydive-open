"""DeepSeek (planner) + JEV (grounding/verification) + XTEST executor.

Per step: latest frame -> (batched plan) -> ONE merged JEV request (state + risk + box)
-> act -> wait for visual change -> record -> loop. Planner 'done' must pass a JEV Noul check.
"""
from __future__ import annotations

import hashlib
import json
import time
from io import BytesIO
from pathlib import Path

from PIL import Image

from .desktop import Desktop
from .jev import Jev
from .pixels import montage_jpeg, shrink_png, to_jpeg, wait_for_change
from .tasksheet import advance as sheet_advance
from .tasksheet import current_checkpoint, new_sheet

STATE_CRITERIA = {
    "normal": "an ordinary usable page or application",
    "login_form": "an ordinary username/password sign-in form that the task may ask the agent to fill in",
    "captcha_or_login": "a CAPTCHA, human-verification challenge, two-factor prompt, or security/blocked screen",
    "error": "an error page, access denied page, or browser crash/error",
}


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
        return f"The text '{act.get('text', '')}' has been typed in and is visible in the focused field."
    if kind == "press":
        return f"Pressing {act.get('key', '')} had the expected effect on the screen."
    if kind == "scroll":
        return "The page scrolled in the requested direction."
    return "The action had the expected effect on the screen."


def _screen_state(jev: Jev, frame: bytes) -> dict:
    return jev.choice(frame, "What state is this screen in?", STATE_CRITERIA)


_BOX_MEM: dict = {}


def _box_key(frame: bytes, target: str) -> str:
    return hashlib.sha1(frame).hexdigest()[:20] + "|" + target.strip().lower()


def _box_cache_get(store, key: str) -> dict | None:
    if store is not None and hasattr(store, "get_box_cache"):
        try:
            v = store.get_box_cache(key)
            if v:
                return v
        except Exception:  # noqa: BLE001
            pass
    return _BOX_MEM.get(key)


def _box_cache_put(store, key: str, box: dict | None) -> None:
    if not box:
        return
    if store is not None and hasattr(store, "put_box_cache"):
        try:
            store.put_box_cache(key, box.get("box") or {}, box.get("confidence"))
            return
        except Exception:  # noqa: BLE001
            pass
    if len(_BOX_MEM) > 500:
        _BOX_MEM.clear()
    _BOX_MEM[key] = box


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
            low_conf: float = 0.75, accept_conf: float = 0.5) -> tuple[float, float, dict]:
    """JEV Box -> (if low confidence) crop+zoom re-ask + second full ask -> DeepSeek locate."""
    try:
        best = jev.box(frame, target)
    except Exception:  # noqa: BLE001
        best = {"box": None, "confidence": 0.0}
    tries = [{"stage": "full", "confidence": best.get("confidence")}]
    if float(best.get("confidence", 0)) < low_conf and best.get("box"):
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
                if float(c.get("confidence", 0)) > float(best.get("confidence", 0)):
                    best = {"box": full, "confidence": c.get("confidence")}
        try:
            again = jev.box(frame, target)
        except Exception:  # noqa: BLE001
            again = None
        if again and again.get("box"):
            tries.append({"stage": "full2", "confidence": again.get("confidence")})
            if float(again.get("confidence", 0)) > float(best.get("confidence", 0)):
                best = again

    if float(best.get("confidence", 0)) < accept_conf and planner is not None and hasattr(planner, "locate"):
        loc = planner.locate(frame, target)
        tries.append({"stage": "deepseek", "result": loc})
        if loc:
            return loc["x"], loc["y"], {"target": target, "confidence": best.get("confidence"),
                                        "tries": tries, "source": "deepseek",
                                        "x": round(loc["x"]), "y": round(loc["y"])}

    box = best.get("box") or {"left": 0.4, "right": 0.6, "top": 0.45, "bottom": 0.55}
    x, y = _center(box, desk.width, desk.height)
    return x, y, {"target": target, "box": box, "confidence": best.get("confidence"),
                  "x": round(x), "y": round(y), "tries": tries}


def _perform(desk: Desktop, jev: Jev | None, jev_frame: bytes, act: dict, *,
             planner=None, ground_low_conf: float = 0.75, ground_accept_conf: float = 0.5,
             pre_box: dict | None = None) -> dict | None:
    kind = act.get("type")
    if kind == "click":
        target = act.get("target")
        if target and jev is not None:
            if pre_box and float(pre_box.get("confidence", 0)) >= ground_low_conf:
                box = pre_box["box"]
                x, y = _center(box, desk.width, desk.height)
                info = {"target": target, "box": box, "confidence": pre_box.get("confidence"),
                        "x": round(x), "y": round(y),
                        "tries": [{"stage": "merged", "confidence": pre_box.get("confidence")}]}
            else:
                x, y, info = _ground(desk, jev, jev_frame, target, planner=planner,
                                     low_conf=ground_low_conf, accept_conf=ground_accept_conf)
            desk.click(x, y)
            return info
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


def run_task(desk: Desktop, planner, jev, goal: str, *,
             max_steps: int = 15, shots: Path | None = None, store=None, task_id: int | None = None,
             assignment_id: int | None = None, verify: bool = True, done_confidence: float = 0.8,
             blocked_confidence: float = 0.9, no_change_limit: int = 3,
             change_timeout: float = 8.0, jev_scale: float = 0.75, planner_jpeg_quality: int = 80,
             ground_low_conf: float = 0.75, ground_accept_conf: float = 0.5,
             risk_gate: bool = True, risk_threshold: float = 0.7,
             should_stop=None, plan_batch: int = 1, privacy: str = "full",
             risk_review=None, initial_history: list | None = None,
             run_code_timeout: float = 20.0, verify_effect: bool = True,
             verify_threshold: float = 0.1, verify_fail_limit: int = 3,
             parallel_state: bool = False, stream_plan: bool = False,
             dry_run: bool = False, review_all: bool = False, use_sheet: bool = False,
             auto_sheet: bool = True, auto_sheet_after: int = 8,
             monitor_sheet: bool = False, monitor_interval: int = 3,
             on_demand_sheet: bool = False, checkpoint_conf: float = 0.7,
             multi_frame: int = 2) -> tuple[list, str]:
    history: list = list(initial_history or [])
    pending: list[dict] = []
    no_change_streak = 0
    premature_done = 0
    verify_fail_streak = 0
    recent_plans: list = []
    if store is not None and task_id is not None and hasattr(store, "recent_plans"):
        try:
            recent_plans = store.recent_plans(task_id, 3)
        except Exception:  # noqa: BLE001
            recent_plans = []

    sheet = None
    if use_sheet and store is not None and task_id is not None:
        try:
            sheet = store.get_sheet(task_id)
        except Exception:  # noqa: BLE001
            sheet = None
        if sheet is None and hasattr(planner, "plan_sheet") and verify:
            try:
                f0 = desk.get_frame() if hasattr(desk, "get_frame") else desk.grab(fmt="png")
                cps = planner.plan_sheet(goal, to_jpeg(f0, planner_jpeg_quality))
                if cps and cps.get("checkpoints"):
                    sheet = new_sheet(goal, cps["checkpoints"])
                    store.set_sheet(task_id, sheet)
            except Exception:  # noqa: BLE001
                sheet = None
    last_sig = None
    repeat_count = 0
    focus_hint = ""
    sheet_attempted = sheet is not None
    monitor_next = 0

    def record(step_no: int, action: dict, *, grounded=None, outcome=None,
               before_path=None, after_path=None, latency_ms=None):
        if store is not None and task_id is not None:
            store.add_step(task_id, step_no, action, assignment_id=assignment_id,
                           grounded=grounded, outcome=outcome,
                           before_path=before_path, after_path=after_path, latency_ms=latency_ms)

    stream_q = None
    prev_frames: list[bytes] = []

    def _planner_img() -> bytes:
        fr = prev_frames[-max(1, multi_frame):] if prev_frames else []
        if len(fr) > 1:
            return montage_jpeg(fr, cols=2, scale=0.5, quality=planner_jpeg_quality)
        cur = fr[-1] if fr else (desk.get_frame() if hasattr(desk, "get_frame") else desk.grab(fmt="png"))
        return to_jpeg(cur, planner_jpeg_quality)

    def _drain_stream():
        nonlocal stream_q
        if stream_q is not None:
            while True:
                try:
                    it = stream_q.get_nowait()
                except Exception:  # noqa: BLE001
                    break
                if it is None:
                    break
            stream_q = None

    def _sync_plan(img):
        acts: list[dict] = []
        if plan_batch > 1 and hasattr(planner, "plan_batch"):
            try:
                acts = planner.plan_batch(goal, img, history, plan_batch, recent_plans=recent_plans,
                                          sheet=sheet, hint=focus_hint)
            except TypeError:
                try:
                    acts = planner.plan_batch(goal, img, history, plan_batch, recent_plans=recent_plans)
                except TypeError:
                    try:
                        acts = planner.plan_batch(goal, img, history, plan_batch)
                    except Exception:  # noqa: BLE001
                        acts = []
                except Exception:  # noqa: BLE001
                    acts = []
            except Exception:  # noqa: BLE001
                acts = []
        if not acts:
            try:
                acts = [planner.plan(goal, img, history, recent_plans=recent_plans,
                                     sheet=sheet, hint=focus_hint)]
            except TypeError:
                acts = [planner.plan(goal, img, history)]
        return acts

    for step in range(max_steps):
        frame = desk.get_frame() if hasattr(desk, "get_frame") else desk.grab(fmt="png")
        if multi_frame > 1:
            prev_frames.append(frame)
            prev_frames = prev_frames[-multi_frame:]
        before_path = _save(shots, f"step-{step:02d}-before.png", frame, privacy)

        if should_stop is not None and should_stop():
            outcome = {"reason": "operator stop switch", "stopped": True}
            history.append({"step": step, "action": {"type": "stopped"}, "outcome": outcome})
            record(step, {"type": "stopped"}, outcome=outcome, before_path=before_path)
            return history, "blocked"

        jev_frame = shrink_png(frame, jev_scale) if verify else frame

        # parallel JEV monitor: does this task need a checkpoint sheet?
        monitor_thread = None
        monitor_box: dict = {}
        if (verify and jev is not None and monitor_sheet and sheet is None
                and step >= monitor_next):
            import threading as _threading

            def _do_monitor(fr=jev_frame, g=goal):
                try:
                    q = {"needs_sheet": {
                        "type": "choice",
                        "instructions": "Task: " + g + " -- does this task need a checkpoint plan (task sheet)?",
                        "criteria": {"needs_sheet": "long multi-step task with many fields/pages, or the agent is going in circles",
                                     "no_sheet": "short/simple task, or the task is almost finished"}}}
                    a = jev.ask(fr, q).get("answers", {}).get("needs_sheet")
                    monitor_box["v"] = a
                except Exception:  # noqa: BLE001
                    monitor_box["v"] = None

            monitor_thread = _threading.Thread(target=_do_monitor, daemon=True)
            monitor_thread.start()

        # lazy task-sheet activation: only for tasks that actually run long (no cost for short ones)
        if (not sheet and auto_sheet and not sheet_attempted and verify
                and step >= auto_sheet_after and store is not None and task_id is not None
                and hasattr(planner, "plan_sheet")):
            sheet_attempted = True
            try:
                done_ctx = "; ".join(
                    f"{e.get('action', {}).get('type')} {(e.get('action', {}).get('target') or e.get('action', {}).get('text') or '')[:50]}"
                    for e in history[-10:] if e.get("action", {}).get("type"))
                cps = planner.plan_sheet(goal, to_jpeg(frame, planner_jpeg_quality), done_ctx)
                if cps and cps.get("checkpoints"):
                    sheet = new_sheet(goal, cps["checkpoints"])
                    store.set_sheet(task_id, sheet)
            except Exception:  # noqa: BLE001
                sheet = None

        # ---- start the JEV screen-state check in parallel with planner call
        state_box: dict = {}
        state_thread = None
        if verify and jev is not None and parallel_state:
            import threading as _threading

            def _do_state(fr=jev_frame):
                try:
                    state_box["v"] = _screen_state(jev, fr)
                except Exception:  # noqa: BLE001
                    state_box["v"] = None

            state_thread = _threading.Thread(target=_do_state, daemon=True)
            state_thread.start()

        # ---- choose the next action: pending -> streaming planner -> sync planner
        if pending:
            act = pending.pop(0)
        elif stream_plan and hasattr(planner, "plan_stream"):
            if stream_q is None:
                import queue as _queue
                import threading as _threading
                stream_q = _queue.Queue()
                _img = _planner_img()
                _hist = list(history)
                _rp = list(recent_plans)
                _sheet = sheet
                _hint = focus_hint

                def _stream_worker(q=stream_q, img=_img, hist=_hist, rp=_rp, sh=_sheet, hi=_hint):
                    try:
                        for a in planner.plan_stream(goal, img, hist, plan_batch, recent_plans=rp,
                                                     sheet=sh, hint=hi):
                            q.put(a)
                    except Exception:  # noqa: BLE001
                        pass
                    finally:
                        q.put(None)

                _threading.Thread(target=_stream_worker, daemon=True).start()
            try:
                item = stream_q.get(timeout=30)
            except Exception:  # noqa: BLE001
                item = None
            if item is None:
                stream_q = None
                acts = _sync_plan(_planner_img())
                act = acts[0]
                pending = list(acts[1:])
            else:
                act = item
        else:
            acts = _sync_plan(_planner_img())
            act = acts[0]
            pending = list(acts[1:])
            if store is not None and task_id is not None:
                try:
                    store.add_plan(task_id, acts)
                except Exception:  # noqa: BLE001
                    pass
                recent_plans = (recent_plans + [{"steps": acts}])[-3:]
        if monitor_thread is not None:
            monitor_thread.join(timeout=15)
            ans = monitor_box.get("v") or {}
            try:
                if store is not None and hasattr(store, "add_event"):
                    store.add_event("sheet_monitor", json.dumps(ans, ensure_ascii=False))
            except Exception:  # noqa: BLE001
                pass
            if (ans.get("choice") == "needs_sheet"
                    and float(ans.get("confidence", 0)) >= 0.6
                    and store is not None and task_id is not None
                    and hasattr(planner, "plan_sheet")):
                try:
                    done_ctx = "; ".join(
                        f"{e.get('action', {}).get('type')} {(e.get('action', {}).get('target') or e.get('action', {}).get('text') or '')[:50]}"
                        for e in history[-10:] if e.get("action", {}).get("type"))
                    cps = planner.plan_sheet(goal, to_jpeg(frame, planner_jpeg_quality), done_ctx,
                                             high_effort=True)
                    if cps and cps.get("checkpoints"):
                        sheet = new_sheet(goal, cps["checkpoints"])
                        store.set_sheet(task_id, sheet)
                except Exception:  # noqa: BLE001
                    pass
            if (sheet is None and (ans.get("choice") != "needs_sheet"
                                   or float(ans.get("confidence", 0)) < 0.6)):
                monitor_next = step + monitor_interval * 2  # backoff after a "no sheet" / low-confidence answer

        kind = act.get("type")
        entry = {"step": step, "action": act}

        if kind in ("search", "fetch"):
            from .websearch import fetch as _fetch
            from .websearch import search as _search
            try:
                if kind == "search":
                    res = _search(str(act.get("query") or ""))
                    items = res.get("results")
                    if isinstance(items, list):
                        brief = [{"title": it.get("title"), "url": it.get("url"),
                                  "summary": (it.get("summary") or it.get("snippet") or "")[:400]}
                                 for it in items[:5] if isinstance(it, dict)]
                    else:
                        brief = str(res)[:800]
                    outcome = {"search": str(act.get("query") or "")[:200], "results": brief}
                else:
                    res = _fetch(str(act.get("url") or ""))
                    outcome = {"fetch": str(act.get("url") or "")[:300],
                               "title": (res.get("title") or "")[:200],
                               "content": str(res.get("content") or "")[:1500]}
            except Exception as exc:  # noqa: BLE001
                outcome = {"error": f"{type(exc).__name__}: {exc}"}
            history.append({"step": step, "action": act, "outcome": outcome})
            record(step, act, outcome=outcome, before_path=before_path)
            continue

        if kind == "checkpoint":
            cid = act.get("id")
            cur = current_checkpoint(sheet) if sheet else None
            pc = None
            ok = True
            if verify and jev is not None and cur is not None:
                try:
                    pc = round(float(jev.noul(jev_frame, "The current checkpoint is complete: "
                                              + str(cur.get("title", "")))), 3)
                except Exception:  # noqa: BLE001
                    pc = None
                if pc is not None and pc < 0.25:
                    ok = False
            if not ok:
                focus_hint = (f"Checkpoint {cid} was REJECTED by the verifier (score {pc}). Do not log out or restart; "
                              "finish that checkpoint first, then emit it again.")
            if ok and sheet is not None:
                sheet = sheet_advance(sheet, cid)
                if store is not None and task_id is not None:
                    try:
                        store.set_sheet(task_id, sheet)
                    except Exception:  # noqa: BLE001
                        pass
                outcome = {"checkpoint": cid, "done_check": pc, "sheet_status": "advanced"}
            else:
                outcome = {"checkpoint": cid, "done_check": pc, "sheet_status": "rejected"}
            history.append({"step": step, "action": act, "outcome": outcome})
            record(step, act, outcome=outcome, before_path=before_path)
            continue

        if kind == "reset":
            pending.clear()
            no_change_streak = 0
            premature_done = 0
            verify_fail_streak = 0
            outcome = {"reset": True}
            history.append({"step": step, "action": act, "outcome": outcome})
            record(step, act, outcome=outcome, before_path=before_path)
            continue

        if kind == "done":
            p = 1.0
            if verify:
                p = float(jev.noul(jev_frame, f"The screenshot shows the task is complete: {goal}"))
            outcome = {"done_check": round(p, 3)}
            entry["outcome"] = outcome
            history.append(entry)
            record(step, act, outcome=outcome, before_path=before_path)
            if p >= done_confidence or not verify:
                return history, "done"
            premature_done += 1
            pending.clear()
            if premature_done >= 2:
                return history, "blocked"
            continue

        # ---- state result (from the parallel thread when enabled)
        state = None
        if parallel_state and state_thread is not None:
            state_thread.join(timeout=20)
            state = state_box.get("v")
            if state is None and verify and jev is not None:
                try:
                    state = _screen_state(jev, jev_frame)
                except Exception:  # noqa: BLE001
                    state = None

        # ---- grounding cache: (jev_frame hash, target) -> box
        box_cache_key = None
        cached_box = None
        if kind == "click" and act.get("target"):
            box_cache_key = _box_key(jev_frame, str(act["target"]))
            cached_box = _box_cache_get(store, box_cache_key)

        # ---- merged JEV request for risk + box (state included only in the serial path)
        cp_title = None
        if sheet is not None:
            _cur = current_checkpoint(sheet)
            if _cur:
                cp_title = str(_cur.get("title", ""))
        answers: dict = {}
        if verify and jev is not None and kind != "wait":
            try:
                answers = _merged_answers(jev, jev_frame, act, include_state=not parallel_state,
                                          ask_box=cached_box is None, checkpoint_title=cp_title)
            except Exception:  # noqa: BLE001
                answers = {}
        cp_auto = None
        if cp_title and isinstance(answers.get("checkpoint"), dict):
            cp_auto = answers["checkpoint"].get("noul")
        if (cached_box is None and box_cache_key is not None
                and isinstance(answers.get("box"), dict)):
            _box_cache_put(store, box_cache_key, answers["box"])
        if box_cache_key is not None and cached_box is None and "box" in answers:
            pass
        if not parallel_state:
            state = answers.get("state")
        if (state and state.get("choice") not in ("normal", "login_form")
                and float(state.get("confidence", 0)) >= blocked_confidence):
            # transient states (loading/error right after reload or navigation) can flip back:
            # confirm once after a short settle before blocking.
            try:
                time.sleep(1.5)
                f2 = desk.get_frame() if hasattr(desk, "get_frame") else desk.grab(fmt="png")
                st2 = _screen_state(jev, shrink_png(f2, jev_scale))
                if st2:
                    state = st2
            except Exception:  # noqa: BLE001
                pass
        if (state and state.get("choice") not in ("normal", "login_form")
                and float(state.get("confidence", 0)) >= blocked_confidence):
            outcome = {"state": state, "reason": "screen requires a human"}
            history.append({"step": step, "action": act, "outcome": outcome})
            record(step, act, outcome=outcome, before_path=before_path)
            return history, "blocked"

        reviewed = False
        if verify and review_all and kind in ("click", "press") and risk_review is not None:
            approved = bool(risk_review({"type": kind, "target": act.get("target") or act.get("key"),
                                         "risk": answers.get("risk", {}).get("noul"), "review": "all"}))
            reviewed = True
            if not approved:
                outcome = {"reason": "review not approved", "review": "all"}
                history.append({"step": step, "action": act, "outcome": outcome})
                record(step, act, outcome=outcome, before_path=before_path)
                return history, "blocked"

        risk = None
        if risk_gate and "risk" in answers:
            risk = round(float(answers["risk"].get("noul", 0.0)), 3)
            if risk >= risk_threshold:
                approved = reviewed
                if not approved and risk_review is not None:
                    try:
                        approved = bool(risk_review({"type": kind,
                                                     "target": act.get("target") or act.get("key"),
                                                     "risk": risk}))
                    except Exception:  # noqa: BLE001
                        approved = False
                outcome = {"risk": risk, "reason": "risk gate approved" if approved else "risk gate blocked"}
                if state is not None:
                    outcome["state"] = state
                if not approved:
                    history.append({"step": step, "action": act, "outcome": outcome})
                    record(step, act, outcome=outcome, before_path=before_path)
                    return history, "blocked"
                risk = None  # approved: proceed; keep the outcome risk recorded below only if failed

        # ---- act
        t0 = time.time()
        base_seq = desk.capture_change_seq() if hasattr(desk, "capture_change_seq") else None
        if dry_run:
            outcome = {"dry_run": True, "planned": act, "grounded": answers.get("box")}
            history.append({"step": step, "action": act, "outcome": outcome})
            record(step, act, outcome=outcome, before_path=before_path)
            continue

        rc_res = None
        if kind == "run_code":
            from .ptc import run_code as _run_code
            rc_res = _run_code(desk, str(act.get("code", "")), timeout=run_code_timeout)
            grounded = None
        else:
            grounded = _perform(desk, jev, jev_frame, act, planner=planner,
                                ground_low_conf=ground_low_conf, ground_accept_conf=ground_accept_conf,
                                pre_box=(cached_box or answers.get("box")))
        if kind == "wait":
            after = desk.get_frame() if hasattr(desk, "get_frame") else desk.grab(fmt="png")
            changed, waited = False, float(act.get("ms", 500)) / 1000.0
        elif hasattr(desk, "wait_for_change"):
            after, changed, waited = desk.wait_for_change(timeout=change_timeout, since=base_seq)
            no_change_streak = 0 if changed else no_change_streak + 1
        else:
            after, changed, waited = wait_for_change(desk, frame, timeout=change_timeout)
            no_change_streak = 0 if changed else no_change_streak + 1
        if not changed and kind != "wait":
            pending.clear()  # state changed less than expected -> re-plan from a fresh frame
            _drain_stream()
        effect_p = None
        outcome_effect_override = False
        if verify and verify_effect and kind in ("click", "type", "press", "scroll"):
            try:
                after_jev = shrink_png(after, jev_scale)
                effect_p = round(float(jev.noul(after_jev, _expectation_text(act))), 3)
            except Exception:  # noqa: BLE001
                effect_p = None
            if effect_p is not None:
                verify_fail_streak = 0  # effect_p is informational only (JEV Noul gives low scores on success too)
                # tiny UI changes (radio/checkbox dots) can be below the pixel-diff threshold:
                # if the effect check is confident, treat the action as effective.
                if not changed and effect_p >= 0.2:
                    changed = True
                    no_change_streak = 0
                    outcome_effect_override = True
        after_path = _save(shots, f"step-{step:02d}-after.png", after, privacy)
        latency_ms = int((time.time() - t0) * 1000)
        outcome = {"changed": changed, "wait_s": round(waited, 2),
                   "no_change_streak": no_change_streak, "latency_ms": latency_ms}
        if effect_p is not None:
            outcome["effect_p"] = effect_p
        if outcome_effect_override:
            outcome["changed_by_effect"] = True
        if rc_res is not None:
            outcome["run_code"] = rc_res
        if risk is not None:
            outcome["risk"] = risk
        if state is not None:
            outcome["state"] = state
        if cp_auto is not None:
            outcome["checkpoint_p"] = round(float(cp_auto), 3)
            if sheet is not None and float(cp_auto) >= checkpoint_conf:
                sheet = sheet_advance(sheet, None)
                if store is not None and task_id is not None:
                    try:
                        store.set_sheet(task_id, sheet)
                    except Exception:  # noqa: BLE001
                        pass
                outcome["checkpoint_auto"] = True
        entry["grounded"] = grounded
        entry["outcome"] = outcome
        sig = json.dumps([act.get("type"), act.get("target"), act.get("text"), act.get("key")],
                         ensure_ascii=False, sort_keys=True)
        effect_ok = (effect_p is None) or (effect_p >= 0.2)
        progressed = (bool(changed) and effect_ok) or kind == "wait"
        if sig == last_sig and not progressed:
            repeat_count += 1
        else:
            repeat_count = 0
        last_sig = sig
        if repeat_count >= 1:
            focus_hint = ("You repeated the same action with no progress - do NOT repeat it; change approach "
                          "or target, and re-read the TASK SHEET.")
            pending.clear()
        elif progressed:
            focus_hint = ""
        history.append(entry)
        record(step, act, grounded=grounded, outcome=outcome, before_path=before_path,
               after_path=after_path, latency_ms=latency_ms)

        # JEV-first flow: only when the executor gets stuck, ask DeepSeek (low effort) for a task sheet.
        if (on_demand_sheet and sheet is None and not sheet_attempted and verify
                and store is not None and task_id is not None and hasattr(planner, "plan_sheet")
                and (not changed or repeat_count >= 1
                     or (effect_p is not None and effect_p < verify_threshold))):
            sheet_attempted = True
            try:
                done_ctx = "; ".join(
                    f"{e.get('action', {}).get('type')} {(e.get('action', {}).get('target') or e.get('action', {}).get('text') or '')[:50]}"
                    for e in history[-10:] if e.get("action", {}).get("type"))
                cps = planner.plan_sheet(goal, to_jpeg(after, planner_jpeg_quality), done_ctx)
                if cps and cps.get("checkpoints"):
                    sheet = new_sheet(goal, cps["checkpoints"])
                    store.set_sheet(task_id, sheet)
            except Exception:  # noqa: BLE001
                pass

        if no_change_streak >= no_change_limit or verify_fail_streak >= verify_fail_limit:
            return history, "blocked"

    return history, "max_steps"
