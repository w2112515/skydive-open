"""DeepSeek (planner) + JEV (visual grounding + confirmation) + XTEST desktop executor."""
from __future__ import annotations

import time
from pathlib import Path

from .desktop import Desktop
from .jev import Jev
from .planner_deepseek import DeepSeekPlanner


def _center(box: dict, w: int, h: int) -> tuple[float, float]:
    x = (float(box["left"]) + float(box["right"])) / 2.0 * w
    y = (float(box["top"]) + float(box["bottom"])) / 2.0 * h
    return x, y


def run_task(desk: Desktop, planner: DeepSeekPlanner, jev: Jev, goal: str, *,
             max_steps: int = 15, shots: Path | None = None) -> tuple[list, str]:
    history: list = []
    for step in range(max_steps):
        frame = desk.grab(fmt="png")
        if shots is not None:
            shots.mkdir(parents=True, exist_ok=True)
            (shots / f"step-{step:02d}.png").write_bytes(frame)
        act = planner.plan(goal, frame, history)
        kind = act.get("type")
        entry = {"step": step, "action": act}
        if kind == "done":
            history.append(entry)
            return history, "done"
        if kind == "click":
            target = act.get("target")
            if target:
                ans = jev.box(frame, target)
                box = ans["box"]
                x, y = _center(box, desk.width, desk.height)
                entry["grounded"] = {"target": target, "box": box,
                                     "confidence": ans.get("confidence"),
                                     "x": round(x), "y": round(y)}
                desk.click(x, y)
            else:
                desk.click(float(act["x"]), float(act["y"]))
        elif kind == "type":
            desk.type_text(str(act.get("text", "")))
        elif kind == "press":
            desk.press(str(act.get("key", "Enter")))
        elif kind == "scroll":
            desk.scroll(float(act.get("dy", 400)))
        elif kind == "wait":
            time.sleep(max(0.0, float(act.get("ms", 500)) / 1000.0))
        else:
            raise ValueError(f"unknown action: {act}")
        history.append(entry)
        time.sleep(0.4)
    return history, "max_steps"
