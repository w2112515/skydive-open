"""Persistent task sheet: final goal + checkpoints + current checkpoint.

The sheet is re-injected into every planner call ("recitation"), so the model keeps the
final goal and the current objective in view and cannot get lost in side quests.
"""
from __future__ import annotations

import time


def new_sheet(goal: str, checkpoints: list) -> dict:
    items = []
    for i, c in enumerate(checkpoints or []):
        if isinstance(c, dict):
            title = str(c.get("title") or c.get("name") or c.get("checkpoint") or f"step {i + 1}")
            done_when = str(c.get("done_when") or "")
        else:
            title, done_when = str(c), ""
        items.append({"id": i + 1, "title": title, "done_when": done_when,
                      "status": "pending", "done": False})
    if items:
        items[0]["status"] = "in_progress"
    return {"goal": goal, "checkpoints": items, "current": 1 if items else 0,
            "created_at": time.time(), "updated_at": time.time()}


def current_checkpoint(sheet: dict | None):
    for c in (sheet or {}).get("checkpoints", []):
        if c.get("status") == "in_progress":
            return c
    return None


def advance(sheet: dict, cp_id: int | None = None) -> dict:
    """Mark a checkpoint done and move current to the next pending one."""
    items = sheet.get("checkpoints", [])
    target = None
    if cp_id is not None:
        target = next((c for c in items if int(c.get("id", 0)) == int(cp_id)), None)
    if target is None:
        target = current_checkpoint(sheet)
    if target is not None:
        target["status"] = "done"
        target["done"] = True
    nxt = next((c for c in items if c.get("status") == "pending"), None)
    if nxt is not None:
        nxt["status"] = "in_progress"
        sheet["current"] = nxt["id"]
    else:
        sheet["current"] = 0
    sheet["updated_at"] = time.time()
    return sheet


def sheet_block(sheet: dict | None) -> str:
    if not sheet:
        return ""
    lines = ["TASK SHEET (persistent; stay focused on the CURRENT checkpoint; do not get distracted by side quests):",
             "FINAL GOAL: " + str(sheet.get("goal", ""))]
    for c in sheet.get("checkpoints", []):
        mark = {"done": "[x]", "in_progress": "[>]", "pending": "[ ]", "blocked": "[!]"}.get(c.get("status"), "[ ]")
        line = f"{mark} {c.get('id')}. {c.get('title')}"
        if c.get("done_when"):
            line += f" (done when: {c['done_when']})"
        lines.append(line)
    cur = current_checkpoint(sheet)
    if cur:
        lines.append(f"CURRENT CHECKPOINT: [{cur['id']}] {cur['title']}")
        lines.append("Every action must serve the CURRENT checkpoint. When it is complete and visible on screen, "
                     'emit {"type":"checkpoint","id":' + str(cur["id"]) + "} to mark it done and move on. "
                     "If you are stuck, change approach instead of repeating the same action.")
    else:
        lines.append('All checkpoints done - verify the final state and emit {"type":"done"}.')
    return "\n".join(lines)
