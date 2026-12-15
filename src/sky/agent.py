"""Minimal observe -> plan -> act loop. The planner is a pluggable callable."""
from __future__ import annotations

from typing import Any, Callable

from .humanize import Humanizer
from .observe import snapshot

Planner = Callable[[str, dict, list], dict]


def execute(page, hum: Humanizer, act: dict, obs: dict) -> bool:
    """Run one action. Returns True when the agent says it is done."""
    t = act.get("type")
    if t == "goto":
        page.goto(act["url"], wait_until="domcontentloaded")
        return False
    if t == "click":
        hum.click_selector(f'[data-sky-idx="{act["index"]}"]')
        return False
    if t == "click_xy":
        hum.click(act["x"], act["y"])
        return False
    if t == "type":
        hum.type_text(act["text"])
        return False
    if t == "type_into":
        hum.click_selector(f'[data-sky-idx="{act["index"]}"]')
        hum.type_text(act["text"])
        return False
    if t == "press":
        hum.press(act["key"])
        return False
    if t == "scroll":
        hum.scroll(act.get("dy", 400))
        return False
    if t == "wait":
        page.wait_for_timeout(int(act.get("ms", 1000)))
        return False
    if t == "done":
        return True
    raise ValueError(f"unknown action type: {t!r}")


def run_agent(page, hum: Humanizer, planner: Planner, goal: str, max_steps: int = 30):
    """Loop until planner returns {'type':'done'} or max_steps is reached."""
    history: list[dict[str, Any]] = []
    for step in range(max_steps):
        obs = snapshot(page)
        act = planner(goal, obs, history)
        history.append({"step": step, "url": obs.get("url"), "action": act})
        if execute(page, hum, act, obs):
            return history, "done"
    return history, "max_steps"
