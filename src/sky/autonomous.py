"""JEV-autonomous experiment: controller proposes candidates from OCR, JEV Choice picks the next
action, JEV Box/state/Noul verify; DeepSeek is only consulted when the controller is stuck."""
from __future__ import annotations

import json
import time
from pathlib import Path

from .candidates import build_candidates
from .pixels import shrink_png, to_jpeg
from .tasksheet import sheet_block


def _expectation_text(act: dict) -> str:
    kind = act.get("type", "")
    if kind == "click":
        return f"The UI responded to clicking '{act.get('target', '')}'."
    if kind == "type":
        return f"The focused input now contains '{act.get('text', '')}'."
    if kind == "press":
        return f"The UI responded to pressing {act.get('key', '')}."
    if kind == "scroll":
        return "The viewport scrolled to reveal new content."
    return "The screen updated after the action."


def run_jev_task(desk, jev, goal: str, *, planner=None, max_steps: int = 30,
                   shots: Path | None = None, store=None, task_id: int | None = None,
                   privacy: str = "full", should_stop=None, change_timeout: float = 8.0,
                   jev_scale: float = 0.75, no_change_limit: int = 3,
                   choice_min_conf: float = 0.45) -> tuple[list, str]:
    from .orchestrator import _save, _screen_state, run_task

    if jev is None:
        if planner is None:
            raise RuntimeError("Either `planner` (DeepSeekPlanner) or `jev` must be provided")
        return run_task(
            desk, planner, None, goal, max_steps=max_steps, shots=shots,
            store=store, task_id=task_id, privacy=privacy, should_stop=should_stop,
            change_timeout=change_timeout, no_change_limit=no_change_limit,
        )

    history: list = []
    no_change = 0
    last_sig = None
    reps = 0
    sheet = None
    sheet_done_ctx = ""

    for step in range(max_steps):
        if should_stop is not None and should_stop():
            return history, "blocked"
        frame = desk.get_frame() if hasattr(desk, "get_frame") else desk.grab(fmt="png")
        jev_frame = shrink_png(frame, jev_scale)
        state = _screen_state(jev, jev_frame)
        if state.get("choice") not in ("normal", "login_form") and float(state.get("confidence", 0)) >= 0.9:
            history.append({"step": step, "action": {"type": "blocked"}, "outcome": {"state": state}})
            return history, "blocked"

        cur = None
        if sheet:
            for c in sheet.get("checkpoints", []):
                if c.get("status") == "in_progress":
                    cur = c
                    break
        cands = build_candidates(frame, goal, (cur or {}).get("title", ""), max_candidates=10)
        # unique labels
        seen = {}
        for i, c in enumerate(cands):
            lab = c["label"]
            if lab in seen:
                lab = f"{lab} #{i}"
                c["label"] = lab
            seen[lab] = c
        criteria = {c["label"]: c["desc"] for c in cands}
        ctx = ""
        if sheet:
            ctx = "\n" + sheet_block(sheet)
        ans = jev.choice(jev_frame,
                         "Task: " + goal + ctx + "\nCurrent screen: which single next action is best?",
                         criteria)
        pick_label = ans.get("choice")
        pick_conf = float(ans.get("confidence", 0))
        pick = seen.get(pick_label)

        if pick is None or pick_conf < choice_min_conf:
            # controller doesn't know -> ask DeepSeek (low effort) for a guide/sheet once
            if planner is not None and hasattr(planner, "plan_sheet") and sheet is None:
                try:
                    done_ctx = "; ".join(
                        f"{e['action'].get('type')} {(e['action'].get('target') or e['action'].get('text') or '')[:40]}"
                        for e in history[-10:])
                    cps = planner.plan_sheet(goal, to_jpeg(frame), done_ctx)
                    if cps and cps.get("checkpoints"):
                        from .tasksheet import new_sheet
                        sheet = new_sheet(goal, cps["checkpoints"])
                        if store is not None and task_id is not None:
                            store.set_sheet(task_id, sheet)
                        continue
                except Exception:  # noqa: BLE001
                    pass
            history.append({"step": step, "action": {"type": "no_choice"},
                            "outcome": {"choice": pick_label, "confidence": pick_conf}})
            return history, "blocked"

        kind = pick["kind"]
        act = {"type": kind}
        if kind == "click":
            act["target"] = pick["target"]
        elif kind == "type":
            act["text"] = pick["text"]
        elif kind == "scroll":
            act["dy"] = pick["dy"]
        elif kind == "press":
            act["key"] = pick["key"]

        sig = json.dumps([kind, act.get("target"), act.get("text"), act.get("key")], sort_keys=True)
        if sig == last_sig:
            reps += 1
        else:
            reps = 0
        last_sig = sig

        if kind == "done":
            p = jev.noul(jev_frame, f"The screenshot shows the task is complete: {goal}")
            history.append({"step": step, "action": act, "outcome": {"done_check": round(p, 3),
                                                                     "choice_conf": pick_conf}})
            if p >= 0.8:
                return history, "done"
            continue

        base_seq = desk.capture_change_seq() if hasattr(desk, "capture_change_seq") else None
        t0 = time.time()
        if kind == "click":
            b = pick.get("box")
            if b:
                desk.click((b["left"] + b["right"]) / 2.0, (b["top"] + b["bottom"]) / 2.0)
            else:
                bb = jev.box(jev_frame, pick.get("target") or pick.get("text") or pick["label"])
                bx = bb.get("box") or {}
                desk.click((bx.get("left", 0.45) + bx.get("right", 0.55)) / 2.0 * desk.width,
                           (bx.get("top", 0.45) + bx.get("bottom", 0.55)) / 2.0 * desk.height)
        elif kind == "type":
            desk.type_text(str(act.get("text", "")))
        elif kind == "press":
            desk.press(str(act.get("key", "Enter")))
        elif kind == "scroll":
            desk.scroll(float(act.get("dy", 0)))
        after, changed, waited = desk.wait_for_change(timeout=change_timeout, since=base_seq)
        eff = None
        if kind in ("click", "type", "press", "scroll"):
            try:
                eff = round(float(jev.noul(shrink_png(after, jev_scale), _expectation_text(act))), 3)
            except Exception:  # noqa: BLE001
                eff = None
        outcome = {"changed": changed, "wait_s": round(waited, 2), "effect_p": eff,
                   "choice_conf": pick_conf, "latency_ms": int((time.time() - t0) * 1000)}
        history.append({"step": step, "action": act, "outcome": outcome})
        if store is not None and task_id is not None:
            try:
                store.add_step(task_id, step, act, outcome=outcome,
                               before_path=_save(shots, f"step-{step:02d}-before.png", frame, privacy),
                               after_path=_save(shots, f"step-{step:02d}-after.png", after, privacy))
            except Exception:  # noqa: BLE001
                pass
        no_change = no_change + 1 if not changed else 0
        if no_change >= no_change_limit or reps >= no_change_limit:
            return history, "blocked"
    return history, "max_steps"
