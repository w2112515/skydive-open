"""Desktop-level vision loop: screen frame -> planner -> XTEST pointer/keyboard action."""
from __future__ import annotations

import time
from typing import Any, Callable

from .desktop import Desktop

DesktopPlanner = Callable[[str, bytes, list], dict]


def execute_desktop(desk: Desktop, act: dict) -> bool:
    """One coordinate action on the real desktop. Returns True on 'done'."""
    t = act.get("type")
    if t == "click":
        desk.click(float(act["x"]), float(act["y"]), button=int(act.get("button", 1)))
        return False
    if t == "double_click":
        desk.double_click(float(act["x"]), float(act["y"]), button=int(act.get("button", 1)))
        return False
    if t == "move":
        desk.move_to(float(act["x"]), float(act["y"]))
        return False
    if t == "type":
        desk.type_text(str(act["text"]))
        return False
    if t == "press":
        desk.press(str(act["key"]))
        return False
    if t == "scroll":
        desk.scroll(float(act.get("dy", 400)), x=act.get("x"), y=act.get("y"))
        return False
    if t == "wait":
        time.sleep(max(0.0, float(act.get("ms", 1000)) / 1000.0))
        return False
    if t == "done":
        return True
    raise ValueError(f"unknown desktop action type: {t!r}")


def run_desktop_agent(desk: Desktop, planner: DesktopPlanner, goal: str, *,
                      max_steps: int = 30, fmt: str = "jpeg", quality: int = 80):
    """Loop: grab screen -> planner(goal, frame_bytes, history) -> execute action."""
    history: list[dict[str, Any]] = []
    for step in range(max_steps):
        frame = desk.grab(fmt=fmt, quality=quality)
        act = planner(goal, frame, history)
        history.append({"step": step, "action": act})
        if execute_desktop(desk, act):
            return history, "done"
    return history, "max_steps"
