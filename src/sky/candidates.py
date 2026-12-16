"""OCR-based candidate action generation from a screenshot (no DOM, no LLM).

The controller proposes 3-10 candidate next actions from visible text; JEV Choice picks one.
DeepSeek is only asked (for a strategy guide) when no candidate looks applicable.
"""
from __future__ import annotations

import os
import re
from io import BytesIO

from PIL import Image

try:
    import pytesseract
except Exception:  # pragma: no cover - optional dependency
    pytesseract = None


def _deepseek_key() -> str | None:
    key = os.environ.get("DEEPSEEK_API_KEY")
    if key:
        return key
    try:
        for line in open(os.path.expanduser("~/.dsh/.credentials.yaml"), encoding="utf-8"):
            m = re.match(r"\s*DEEPSEEK_API_KEY:\s*(\S+)", line)
            if m:
                return m.group(1)
    except OSError:
        pass
    return None


def ocr_lines_deepseek(image_bytes: bytes, timeout: float = 120.0) -> list[dict] | None:
    """Official DeepSeek OCR API (text only, no boxes); returns None on failure."""
    key = _deepseek_key()
    if not key or os.environ.get("SKY_DS_OCR", "1") == "0":
        return None
    try:
        import requests
        r = requests.post("https://api.deepseek.com/v1/tools/ocr",
                          headers={"Authorization": "Bearer " + key},
                          files={"file": ("frame.png", image_bytes, "image/png")},
                          data={"purpose": "text_recognition"}, timeout=timeout)
        if r.status_code != 200:
            return None
        text = "\n".join(p.get("text", "") for p in (r.json().get("pages") or []))
        out, seen = [], set()
        for ln in text.splitlines():
            ln = re.sub(r"\s+", " ", ln.strip().lstrip("#").strip())
            if len(ln) < 2 or ln.lower() in seen:
                continue
            seen.add(ln.lower())
            out.append({"text": ln[:80], "box": None})
        return out
    except Exception:  # noqa: BLE001
        return None


def ocr_lines(image_bytes: bytes, min_conf: float = 35.0, min_len: int = 2) -> list[dict]:
    """Return visible text lines with pixel boxes (top-left origin)."""
    if pytesseract is None:
        return []
    img = Image.open(BytesIO(image_bytes)).convert("RGB")
    try:
        data = pytesseract.image_to_data(img, output_type=pytesseract.Output.DICT)
    except Exception:  # noqa: BLE001
        return []
    lines: dict = {}
    n = len(data.get("text", []))
    for i in range(n):
        txt = (data["text"][i] or "").strip()
        try:
            conf = float(data["conf"][i])
        except (TypeError, ValueError):
            conf = -1.0
        if not txt or conf < min_conf:
            continue
        key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
        l = data["left"][i]
        t = data["top"][i]
        w = data["width"][i]
        h = data["height"][i]
        it = lines.setdefault(key, {"text": [], "left": l, "top": t, "right": l + w, "bottom": t + h})
        it["text"].append(txt)
        it["left"] = min(it["left"], l)
        it["top"] = min(it["top"], t)
        it["right"] = max(it["right"], l + w)
        it["bottom"] = max(it["bottom"], t + h)
    out = []
    seen = set()
    for it in lines.values():
        text = re.sub(r"\s+", " ", " ".join(it["text"])).strip()
        if len(text) < min_len or text.lower() in seen:
            continue
        seen.add(text.lower())
        out.append({"text": text[:80],
                    "box": {"left": it["left"], "top": it["top"], "right": it["right"], "bottom": it["bottom"]}})
    out.sort(key=lambda x: (x["box"]["top"], x["box"]["left"]))
    return out


def build_candidates(frame: bytes, goal: str = "", checkpoint: str = "",
                     max_candidates: int = 10) -> list[dict]:
    """Candidates from OCR text (click) + generic actions (scroll/enter/done)."""
    lines = ocr_lines_deepseek(frame)
    if not lines:
        lines = ocr_lines(frame)
    kw = set(re.findall(r"[A-Za-z0-9]+", (goal + " " + checkpoint).lower()))
    scored = []
    for ln in lines:
        text = ln["text"]
        toks = set(re.findall(r"[A-Za-z0-9]+", text.lower()))
        score = len(toks & kw)
        if score:
            scored.append((score, text, ln["box"]))
    scored.sort(key=lambda x: (-x[0], x[1]))
    picked = []
    for _, text, box in scored[: max_candidates - 4]:
        cand = {"kind": "click", "label": text, "text": text,
                "target": f"visible text: {text}",
                "desc": f"click the visible element with text '{text}'"}
        if box:
            cand["box"] = box
        picked.append(cand)
    quotes = re.findall(r"['\"`]([^'\"`]{1,80})['\"`]", goal + " " + checkpoint)
    for q in list(dict.fromkeys(quotes))[:4]:
        picked.append({"kind": "type", "label": f"type {q}", "text": q,
                       "desc": f"type the text '{q}' into the currently focused field"})
    for generic in (
        {"kind": "scroll", "dy": 500, "label": "scroll down", "desc": "scroll the page down"},
        {"kind": "scroll", "dy": -500, "label": "scroll up", "desc": "scroll the page up"},
        {"kind": "press", "key": "Enter", "label": "press Enter", "desc": "press the Enter key"},
        {"kind": "done", "label": "done", "desc": "the task is complete"},
    ):
        picked.append(generic)
    return picked[:max_candidates]
