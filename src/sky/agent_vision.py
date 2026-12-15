"""Observe(pixels) -> plan -> act loop. The planner receives only the screenshot bytes."""
from __future__ import annotations

from typing import Any, Callable

from .humanize import Humanizer
from .vision import capture

VisionPlanner = Callable[[str, bytes, list], dict]


def execute_vision(page, hum: Humanizer, act: dict) -> bool:
    """Run one coordinate-space action. Returns True when the agent says it is done."""
    t = act.get("type")
    if t == "click":
        hum.click(float(act["x"]), float(act["y"]))
        return False
    if t == "move":
        hum.move_to(float(act["x"]), float(act["y"]))
        return False
    if t == "type":
        hum.type_text(str(act["text"]))
        return False
    if t == "press":
        hum.press(str(act["key"]))
        return False
    if t == "scroll":
        hum.scroll(float(act.get("dy", 400)), x=act.get("x"), y=act.get("y"))
        return False
    if t == "wait":
        page.wait_for_timeout(int(act.get("ms", 1000)))
        return False
    if t == "goto":
        page.goto(act["url"], wait_until="domcontentloaded")
        return False
    if t == "done":
        return True
    raise ValueError(f"unknown vision action type: {t!r}")


def run_vision_agent(page, planner: VisionPlanner, goal: str, *,
                     max_steps: int = 30, fmt: str = "jpeg", quality: int = 80,
                     seeds: int | None = None):
    """Loop: capture screenshot -> planner(goal, image, history) -> execute action."""
    hum = Humanizer(page, seed=seeds)
    history: list[dict[str, Any]] = []
    for step in range(max_steps):
        image = capture(page, fmt=fmt, quality=quality)
        act = planner(goal, image, history)
        history.append({"step": step, "action": act})
        if execute_vision(page, hum, act):
            return history, "done"
    return history, "max_steps"
