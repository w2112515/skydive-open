"""DeepSeek vision planner for desktop computer use (semantic targets, no coordinates)."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from .tasksheet import sheet_block

API = "https://api.deepseek.com/anthropic/v1/messages"


def _sheet_and_hint(sheet, hint: str = "") -> str:
    parts = []
    if sheet:
        parts.append("\n" + sheet_block(sheet))
    if hint:
        parts.append("\nNOTE: " + hint)
    return "".join(parts)


def _session() -> requests.Session:
    s = requests.Session()
    retry = Retry(total=3, backoff_factor=0.5, status_forcelist=(429, 500, 502, 503, 504),
                  allowed_methods=("POST", "GET"))
    s.mount("https://", HTTPAdapter(max_retries=retry))
    s.mount("http://", HTTPAdapter(max_retries=retry))
    return s

def _first_json(text: str):
    """Extract the first complete JSON object from model text (tolerates extra/trailing objects)."""
    dec = json.JSONDecoder()
    i = 0
    while True:
        j = text.find("{", i)
        if j < 0:
            return None
        try:
            obj, _ = dec.raw_decode(text, j)
            return obj
        except json.JSONDecodeError:
            i = j + 1


SYSTEM = """You are the planner of a computer-use agent controlling a Linux desktop browser.
You only see a screenshot of the whole 1366x800 screen and the task. You cannot read the DOM or run scripts.
SOCIAL SITES / MULTI-BROWSER: act only through the visible UI.
If you receive a grid of several screenshots, they are recent frames in chronological order: the LAST
(bottom-right) frame is the CURRENT screen; targets and coordinates refer to it.

Return EXACTLY ONE JSON object and nothing else. Allowed actions:
{"type":"click","target":"<short visual description of the element to click, e.g. text input with placeholder Your name>"}
{"type":"type","text":"<text to type into the currently focused element>"}
{"type":"press","key":"<key or chord: Enter, Tab, Esc, ctrl+l ...>"}
{"type":"scroll","dy":<pixels>}
{"type":"run_code","code":"<short python using the desk API>"}
{"type":"checkpoint","id":<N>}
{"type":"search","query":"<web query>"}
{"type":"fetch","url":"https://..."}
{"type":"reset"}
{"type":"done"}

run_code: a python snippet runs in one model turn with the `desk` API (no imports, no file/network):
  desk.click(x, y) / desk.move(x, y) / desk.type_text(text) / desk.press(key)
  desk.scroll(dy) / desk.wait(ms) / desk.wait_change(timeout=6.0) -> bool / desk.size() -> (w, h)
  Set `result = <something small>` to report back. Use it for multi-step sequences, loops or
  conditionals (e.g. scroll until something appears). Prefer run_code when you can already plan
  2+ deterministic UI steps in one go (e.g. click a field then type); use single actions when the
  next step depends on seeing the result. Plain actions remain fine for a single step.
`search` / `fetch` call the DeepSeek web search / page-fetch APIs; their results are appended to HISTORY
(use them when you need to look something up; they do not change the screen).
`checkpoint` marks the current TASK SHEET checkpoint as done (after it is visibly complete) and moves
the current objective to the next one. `reset` clears the pending plan and streak counters when stuck.
TASK SHEET (when present) is authoritative: every action must serve the CURRENT checkpoint; never work
on later checkpoints early; if you are stuck, change approach instead of repeating yourself.

Rules:
- The environment automatically waits for the screen to change after every action (up to ~8s).
  The wait action is disabled — never emit it. If you truly need a delay, use run_code with desk.wait(ms).
- If your last action succeeded (changed=true or effect_p>=0.2), do NOT repeat it — move on to the next step.
- Use scroll only when the element you need is not visible on screen.
- Do NOT log out, delete the account, or start a new login session unless the task explicitly asks for it.
- Prefer click with a semantic target; a separate grounding model will locate it and click.
- Use type only when the right element is already focused (or after you clicked it).
- Say done only when the expected final state is visible on screen.
- History entries carry "outcome": {"changed": bool, "done_check": float, "state": ...}.
  If your last action produced changed=false, do not repeat it blindly - try another approach.
  If a done_check was below 0.8, the page was not actually complete - keep fixing it.
"""


class DeepSeekPlanner:
    def __init__(self, api_key: str | None = None, model: str = "deepseek-flash", timeout: float = 120.0,
                 reasoning_effort: str | None = None, use_tools: bool | None = None,
                 use_files_api: bool | None = None):
        self.api_key = api_key or os.environ.get("DEEPSEEK_API_KEY") or self._from_credentials()
        if not self.api_key:
            raise RuntimeError("DEEPSEEK_API_KEY not set")
        self.model = model
        self.timeout = timeout
        # DeepSeek Messages: thinking enabled by default (server default effort). "off" disables thinking;
        # "low" | "high" | "max" map to output_config.effort. None = server default.
        self.reasoning_effort = reasoning_effort or os.environ.get("SKY_DEEPSEEK_EFFORT")
        self.session = _session()
        self.usage = {"input_tokens": 0, "output_tokens": 0, "cache_read_input_tokens": 0, "calls": 0}
        self.use_tools = (os.environ.get("SKY_USE_TOOLS", "1") == "1") if use_tools is None else use_tools
        self.use_files_api = (os.environ.get("SKY_USE_FILES_API", "0") == "1") if use_files_api is None else use_files_api
        self._file_cache: dict = {}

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

    def _headers(self) -> dict:
        h = {"content-type": "application/json", "x-api-key": self.api_key,
             "anthropic-version": "2023-06-01"}
        if self.use_files_api:
            h["anthropic-beta"] = "files-api-2025-04-14"
        return h

    def _upload_cached(self, frame: bytes) -> str | None:
        h = hashlib.sha1(frame).hexdigest()
        if h in self._file_cache:
            return self._file_cache[h]
        try:
            r = self.session.post("https://api.deepseek.com/files",
                                  headers={"Authorization": "Bearer " + self.api_key},
                                  files={"file": ("frame.png", frame, "image/png")},
                                  data={"purpose": "user_data"}, timeout=60)
            r.raise_for_status()
            fid = (r.json() or {}).get("id")
            if fid:
                self._file_cache[h] = fid
                if len(self._file_cache) > 64:
                    self._file_cache = dict(list(self._file_cache.items())[-64:])
            return fid
        except Exception:  # noqa: BLE001
            return None

    def _image_block(self, frame: bytes) -> dict:
        if self.use_files_api:
            fid = self._upload_cached(frame)
            if fid:
                return {"type": "image", "source": {"type": "file", "file_id": fid}}
        media = "image/jpeg" if frame[:2] == b"\xff\xd8" else "image/png"
        return {"type": "image", "source": {"type": "base64", "media_type": media,
                                            "data": base64.b64encode(frame).decode()}}

    def _chat(self, frame: bytes, text: str, effort: str | None = None) -> str:
        body = {
            "model": self.model,
            "max_tokens": 8192,
            "system": SYSTEM,
            "messages": [{
                "role": "user",
                "content": [
                    self._image_block(frame),
                    {"type": "text", "text": text},
                ],
            }],
        }
        effort = (effort or self.reasoning_effort or "").lower()
        if effort in ("off", "none", "disabled"):
            body["thinking"] = {"type": "disabled"}
        elif effort in ("low", "high", "max"):
            body["thinking"] = {"type": "enabled"}
            body["output_config"] = {"effort": effort}
        r = self.session.post(API, headers=self._headers(), json=body, timeout=self.timeout)
        r.raise_for_status()
        data = r.json()
        u = data.get("usage") or {}
        self.usage["input_tokens"] += int(u.get("input_tokens", 0) or 0)
        self.usage["output_tokens"] += int(u.get("output_tokens", 0) or 0)
        self.usage["cache_read_input_tokens"] += int(u.get("cache_read_input_tokens", 0) or 0)
        self.usage["calls"] += 1
        return "\n".join(c.get("text", "") for c in data.get("content", []) if c.get("type") == "text").strip()

    def _tool_schema(self) -> list[dict]:
        return [{
            "name": "computer_actions",
            "description": "Take computer actions in order. Call this tool with 1..n steps; the first is next.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "steps": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "type": {"type": "string", "enum": ["click", "type", "press", "scroll",
                                                                     "run_code", "checkpoint", "reset", "done",
                                                                     "search", "fetch"]},
                                "target": {"type": "string"}, "text": {"type": "string"},
                                "key": {"type": "string"}, "dy": {"type": "number"},
                                "ms": {"type": "number"}, "code": {"type": "string"},
                                "id": {"type": "integer"}, "query": {"type": "string"},
                                "url": {"type": "string"},
                            },
                            "required": ["type"],
                        },
                    }
                },
                "required": ["steps"],
            },
        }]

    def _chat_tool(self, frame: bytes, text: str, n: int = 1, effort: str | None = None):
        """Official Anthropic-format tool calling; returns a list of action dicts or None."""
        body = {
            "model": self.model, "max_tokens": 8192,
            "system": SYSTEM + f"\n\nTOOL MODE: call the computer_actions tool with at most {n} steps; "
                               "do not write JSON text.",
            "tools": self._tool_schema(),
            "messages": [{"role": "user", "content": [self._image_block(frame), {"type": "text", "text": text}]}],
        }
        eff = (effort or self.reasoning_effort or "").lower()
        if eff in ("off", "none", "disabled"):
            body["thinking"] = {"type": "disabled"}
        elif eff in ("low", "high", "max"):
            body["thinking"] = {"type": "enabled"}
            body["output_config"] = {"effort": eff}
        try:
            r = self.session.post(API, headers=self._headers(), json=body, timeout=self.timeout)
            r.raise_for_status()
            data = r.json()
        except Exception:  # noqa: BLE001
            return None
        u = data.get("usage") or {}
        self.usage["input_tokens"] += int(u.get("input_tokens", 0) or 0)
        self.usage["output_tokens"] += int(u.get("output_tokens", 0) or 0)
        self.usage["cache_read_input_tokens"] += int(u.get("cache_read_input_tokens", 0) or 0)
        self.usage["calls"] += 1
        for c in data.get("content", []):
            if c.get("type") == "tool_use":
                inp = c.get("input") or {}
                steps = inp.get("steps") if isinstance(inp, dict) else None
                if isinstance(steps, list):
                    acts = [x for x in steps if isinstance(x, dict) and x.get("type")]
                    if acts:
                        return acts[:n]
        return None

    def plan(self, goal: str, frame: bytes, history: list, recent_plans: list | None = None,
             sheet: dict | None = None, hint: str = "") -> dict:
        recent = history[-10:]
        plans_txt = ""
        if recent_plans:
            plans_txt = ("\nREcent PLANS (oldest -> newest; historical, may be stale - if the current screen "
                         "contradicts them, ignore them): " + json.dumps(recent_plans, ensure_ascii=False))
        base_prompt = ("TASK: " + goal
                       + "\nHISTORY (actions already taken): " + json.dumps(recent, ensure_ascii=False)
                       + plans_txt + _sheet_and_hint(sheet, hint))
        if self.use_tools:
            tc = self._chat_tool(frame, base_prompt, 1)
            if tc:
                return tc[0]
        text = self._chat(frame, base_prompt + "\nReturn the next JSON action only.")
        obj = _first_json(text)
        if not isinstance(obj, dict):
            raise ValueError("no JSON object in planner reply: " + text[:200])
        return obj

    def plan_batch(self, goal: str, frame: bytes, history: list, n: int = 3,
                   recent_plans: list | None = None, sheet: dict | None = None,
                   hint: str = "") -> list[dict]:
        """Ask for up to `n` actions at once; returns a list of action dicts (first is next)."""
        recent = history[-8:]
        plans_txt = ""
        if recent_plans:
            plans_txt = ("\nRECENT PLANS (oldest -> newest; historical, may be stale - if the current screen "
                         "contradicts them, ignore them): " + json.dumps(recent_plans, ensure_ascii=False))
        base_prompt = ("The first action must be based on what you see now. Later actions may assume the previous ones "
                       "worked as expected; if an action depends on seeing an unknown result, stop the list there."
                       "\nPut {\"type\":\"done\"} last only if the task will be complete after these steps."
                       "\nTASK: " + goal
                       + "\nHISTORY: " + json.dumps(recent, ensure_ascii=False)
                       + plans_txt + _sheet_and_hint(sheet, hint))
        if self.use_tools:
            tc = self._chat_tool(frame, base_prompt, n)
            if tc:
                return tc
        prompt = ("Instead of ONE action, return ONE JSON object: {\"steps\": [<action>, ...]} with at most "
                  + str(n) + " actions in the order you would perform them." + base_prompt)
        text = self._chat(frame, prompt)
        d = _first_json(text)
        if not isinstance(d, dict):
            return []
        steps = d.get("steps") if isinstance(d, dict) else None
        if not isinstance(steps, list):
            steps = [d] if isinstance(d, dict) and d.get("type") else []
        out = [x for x in steps if isinstance(x, dict) and x.get("type")]
        return out[:n]


    def plan_stream(self, goal: str, frame: bytes, history: list, n: int = 3,
                    recent_plans: list | None = None, sheet: dict | None = None, hint: str = ""):
        """Stream actions as JSON lines (NDJSON); yields each action as soon as its line is complete."""
        recent = history[-8:]
        plans_txt = ""
        if recent_plans:
            plans_txt = ("\nRECENT PLANS (oldest -> newest; historical, may be stale - if the current screen "
                         "contradicts them, ignore them): " + json.dumps(recent_plans, ensure_ascii=False))
        prompt = ("Return up to " + str(n) + " actions as JSON LINES: ONE JSON object per line, no array, "
                  "no wrapping text, no code fence. Each line has this shape, e.g. "
                  '{"type":"click","target":"..."} or {"type":"type","text":"..."} or {"type":"done"}.'
                  "\nThe first action must be based on what you see now; later lines may assume earlier ones "
                  "worked as expected. Use the same action rules as before."
                  + "\nTASK: " + goal
                  + "\nHISTORY: " + json.dumps(recent, ensure_ascii=False) + plans_txt
                  + _sheet_and_hint(sheet, hint)
                  + "\nOutput one JSON object per line now.")
        media = "image/jpeg" if frame[:2] == b"\xff\xd8" else "image/png"
        body = {
            "model": self.model,
            "max_tokens": 8192,
            "system": SYSTEM,
            "stream": True,
            "messages": [{
                "role": "user",
                "content": [
                    self._image_block(frame),
                    {"type": "text", "text": prompt},
                ],
            }],
        }
        effort = (self.reasoning_effort or "").lower()
        if effort in ("off", "none", "disabled"):
            body["thinking"] = {"type": "disabled"}
        elif effort in ("low", "high", "max"):
            body["thinking"] = {"type": "enabled"}
            body["output_config"] = {"effort": effort}
        with self.session.post(API, headers=self._headers(), json=body, timeout=self.timeout, stream=True) as r:
            r.raise_for_status()
            buf = ""
            for raw in r.iter_lines():
                if raw is None:
                    continue
                line = raw.decode("utf-8", "ignore") if isinstance(raw, bytes) else raw
                if not line.startswith("data:"):
                    continue
                try:
                    ev = json.loads(line[5:].strip())
                except json.JSONDecodeError:
                    continue
                t = ev.get("type")
                if t == "message_start":
                    u = (ev.get("message") or {}).get("usage") or {}
                    self.usage["input_tokens"] += int(u.get("input_tokens", 0) or 0)
                elif t == "message_delta":
                    u = ev.get("usage") or {}
                    self.usage["output_tokens"] += int(u.get("output_tokens", 0) or 0)
                elif t == "content_block_delta":
                    d = ev.get("delta") or {}
                    if d.get("type") == "text_delta":
                        buf += d.get("text", "")
                        while "\n" in buf:
                            one, buf = buf.split("\n", 1)
                            one = one.strip()
                            if one:
                                try:
                                    a = json.loads(one)
                                except json.JSONDecodeError:
                                    continue
                                if isinstance(a, dict) and a.get("type"):
                                    self.usage["calls"] += 1
                                    yield a
                elif t == "message_stop":
                    break
            tail = buf.strip()
            if tail:
                try:
                    a = json.loads(tail)
                except json.JSONDecodeError:
                    a = None
                if isinstance(a, dict) and a.get("type"):
                    self.usage["calls"] += 1
                    yield a

    def plan_sheet(self, goal: str, frame: bytes, done_context: str = "",
                   high_effort: bool = False) -> dict | None:
        """Create the persistent task sheet (2-5 coarse checkpoints) from goal + screenshot (+ what is done)."""
        prompt = ("You are setting up a persistent TASK SHEET for this desktop task.\nFINAL GOAL: " + goal
                  + ("\nALREADY DONE (from the action history; do NOT list these as checkpoints): " + done_context
                     if done_context else "")
                  + "\nLook at the screenshot and split the goal into 2-5 COARSE ordered milestones. Each milestone "
                    "must group several UI actions and be verifiable from one screenshot - never one checkpoint per "
                    "click or per field. Return ONLY JSON: {\"checkpoints\":[{\"title\":\"...\",\"done_when\":\"...\"}, ...]}"
                    " with at most 5 checkpoints and no extra text.")
        text = self._chat(frame, prompt, effort="high" if high_effort else None)
        d = _first_json(text)
        if not isinstance(d, dict):
            return None
        cps = d.get("checkpoints")
        if not isinstance(cps, list) or not cps:
            return None
        return {"checkpoints": cps[:6]}

    def locate(self, frame: bytes, target: str) -> dict | None:
        """Fallback grounding: ask DeepSeek directly for pixel coordinates of `target`."""
        text = ("Return ONLY JSON {\"x\":<int>,\"y\":<int>} giving the centre of: " + target +
                " in this screenshot of a 1366x800 screen (coordinates in screen pixels).")
        raw = self._chat(frame, text)
        d = _first_json(raw)
        if not isinstance(d, dict):
            return None
        try:
            return {"x": float(d["x"]), "y": float(d["y"])}
        except Exception:  # noqa: BLE001
            return None
