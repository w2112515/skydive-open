"""DeepSeek vision planner for desktop computer use (semantic targets, no coordinates)."""
from __future__ import annotations

import base64
import json
import os
import re

import requests

API = "https://api.deepseek.com/anthropic/v1/messages"

SYSTEM = """You are the planner of a computer-use agent controlling a Linux desktop browser.
You only see a screenshot of the whole 1366x800 screen and the task. You cannot read the DOM or run scripts.
SOCIAL SITES / MULTI-BROWSER: act only through the visible UI.

Return EXACTLY ONE JSON object and nothing else. Allowed actions:
{"type":"click","target":"<short visual description of the element to click, e.g. text input with placeholder Your name>"}
{"type":"type","text":"<text to type into the currently focused element>"}
{"type":"press","key":"<key or chord: Enter, Tab, Esc, ctrl+l ...>"}
{"type":"scroll","dy":<pixels>}
{"type":"wait","ms":<ms>}
{"type":"done"}

Rules:
- Prefer click with a semantic target; a separate grounding model will locate it and click.
- Use type only when the right element is already focused (or after you clicked it).
- Say done only when the expected final state is visible on screen.
- History entries carry "outcome": {"changed": bool, "done_check": float, "state": ...}.
  If your last action produced changed=false, do not repeat it blindly - try another approach.
  If a done_check was below 0.8, the page was not actually complete - keep fixing it.
"""


class DeepSeekPlanner:
    def __init__(self, api_key: str | None = None, model: str = "deepseek-flash", timeout: float = 120.0):
        self.api_key = api_key or os.environ.get("DEEPSEEK_API_KEY") or self._from_credentials()
        if not self.api_key:
            raise RuntimeError("DEEPSEEK_API_KEY not set")
        self.model = model
        self.timeout = timeout
        self.usage = {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0, "calls": 0}

    @staticmethod
    def _from_credentials() -> str | None:
        p = os.path.expanduser("~/.dsh/.credentials.yaml")
        try:
            for line in open(p, encoding="utf-8"):
                m = re.match(r"\s*DEEPSEEK_API_KEY:\s*(\S+)", line)
                if m:
                    return m.group(1)
        except OSError:
            pass
        return None

    def _chat(self, frame: bytes, text: str) -> str:
        media = "image/jpeg" if frame[:2] == b"\xff\xd8" else "image/png"
        body = {
            "model": self.model,
            "max_tokens": 1200,
            "messages": [{
                "role": "user",
                "content": [
                    {"type": "image", "source": {"type": "base64", "media_type": media,
                                                 "data": base64.b64encode(frame).decode()}},
                    {"type": "text", "text": text},
                ],
            }],
        }
        r = requests.post(
            API,
            headers={"content-type": "application/json", "x-api-key": self.api_key,
                     "anthropic-version": "2023-06-01"},
            json=body, timeout=self.timeout,
        )
        r.raise_for_status()
        data = r.json()
        u = data.get("usage") or {}
        self.usage["input_tokens"] += int(u.get("input_tokens", 0) or 0)
        self.usage["output_tokens"] += int(u.get("output_tokens", 0) or 0)
        self.usage["cache_read_input_tokens"] += int(u.get("cache_read_input_tokens", 0) or 0)
        self.usage["calls"] += 1
        return "\n".join(c.get("text", "") for c in data.get("content", []) if c.get("type") == "text").strip()

    def plan(self, goal: str, frame: bytes, history: list) -> dict:
        recent = history[-10:]
        prompt = (SYSTEM
                  + "\nTASK: " + goal
                  + "\nHISTORY (actions already taken): " + json.dumps(recent, ensure_ascii=False)
                  + "\nReturn the next JSON action only.")
        text = self._chat(frame, prompt)
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            raise ValueError("no JSON in planner reply: " + text[:200])
        return json.loads(m.group(0))

    def locate(self, frame: bytes, target: str) -> dict | None:
        """Fallback grounding: ask DeepSeek directly for pixel coordinates of `target`."""
        text = ("Return ONLY JSON {\"x\":<int>,\"y\":<int>} giving the centre of: " + target +
                " in this screenshot of a 1366x800 screen (coordinates in screen pixels).")
        raw = self._chat(frame, text)
        m = re.search(r"\{.*\}", raw, re.S)
        if not m:
            return None
        try:
            d = json.loads(m.group(0))
            return {"x": float(d["x"]), "y": float(d["y"])}
        except Exception:  # noqa: BLE001
            return None
