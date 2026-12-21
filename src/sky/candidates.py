"""OCR utilities: local boxed OCR first (~15ms, 0 Token), official DeepSeek `/v1/tools/ocr` for dense text."""
from __future__ import annotations

import os
import re
from io import BytesIO

import requests
from PIL import Image, ImageOps

from .grounding import get_tesseract_lang
from .pixels import prepare_planner_jpeg

try:
    import pytesseract
except Exception:  # pragma: no cover
    pytesseract = None

_OCR_SESSION: requests.Session | None = None


def _session() -> requests.Session:
    global _OCR_SESSION
    if _OCR_SESSION is None:
        _OCR_SESSION = requests.Session()
    return _OCR_SESSION


def _deepseek_key() -> str | None:
    key = os.environ.get("DEEPSEEK_API_KEY")
    if key:
        return key
    try:
        with open(os.path.expanduser("~/.dsh/.credentials.yaml"), encoding="utf-8") as fh:
            for line in fh:
                m = re.match(r"\s*DEEPSEEK_API_KEY:\s*(\S+)", line)
                if m:
                    return m.group(1).strip("'\"")
    except OSError:
        pass
    return None


def ocr_lines_deepseek(image_bytes: bytes, timeout: float = 35.0) -> list[dict] | None:
    """Official DeepSeek OCR API (text extraction & provenance verification; no pixel boxes)."""
    key = _deepseek_key()
    if not key or os.environ.get("SKY_DS_OCR", "1") == "0":
        return None
    try:
        jpeg = prepare_planner_jpeg(image_bytes, max_width=1280, quality=82)
        r = _session().post(
            "https://api.deepseek.com/v1/tools/ocr",
            headers={"Authorization": "Bearer " + key},
            files={"file": ("frame.jpg", jpeg, "image/jpeg")},
            data={"purpose": "text_recognition"},
            timeout=timeout,
        )
        if r.status_code != 200:
            return None
        text = "\n".join(p.get("text", "") for p in (r.json().get("pages") or []))
        out, seen = [], set()
        for ln in text.splitlines():
            ln = re.sub(r"\s+", " ", ln.strip().lstrip("#").strip())
            if len(ln) < 2 or ln.lower() in seen:
                continue
            seen.add(ln.lower())
            out.append({"text": ln[:120], "box": None})
        return out
    except Exception:  # noqa: BLE001
        return None


def ocr_text_for_verification(image_bytes: bytes) -> str:
    """Extract screen text for anti-hallucination URL/evidence checks (local tesseract -> DeepSeek OCR)."""
    local = ocr_lines(image_bytes)
    if local:
        return "\n".join(it["text"] for it in local)
    remote = ocr_lines_deepseek(image_bytes)
    if remote:
        return "\n".join(it["text"] for it in remote)
    return ""


def ocr_lines(image_bytes: bytes, min_conf: float = 35.0, min_len: int = 2) -> list[dict]:
    """Return visible text lines WITH pixel boxes via local tesseract (~15-120ms, zero network RTT)."""
    if pytesseract is None:
        return []
    img = Image.open(BytesIO(image_bytes)).convert("RGB")

    def _extract_from_pil(pil_in: Image.Image) -> list[dict]:
        try:
            data = pytesseract.image_to_data(
                pil_in, lang=get_tesseract_lang(), output_type=pytesseract.Output.DICT
            )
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
            l, t, w, h = data["left"][i], data["top"][i], data["width"][i], data["height"][i]
            it = lines.setdefault(key, {"text": [], "left": l, "top": t, "right": l + w, "bottom": t + h})
            it["text"].append(txt)
            it["left"] = min(it["left"], l)
            it["top"] = min(it["top"], t)
            it["right"] = max(it["right"], l + w)
            it["bottom"] = max(it["bottom"], t + h)
        out_l, seen_l = [], set()
        for it in lines.values():
            text = re.sub(r"\s+", " ", " ".join(it["text"])).strip()
            if len(text) < min_len or text.lower() in seen_l:
                continue
            seen_l.add(text.lower())
            out_l.append({"text": text[:80],
                          "box": {"left": it["left"], "top": it["top"], "right": it["right"], "bottom": it["bottom"]}})
        out_l.sort(key=lambda x: (x["box"]["top"], x["box"]["left"]))
        return out_l

    out = _extract_from_pil(img)
    if len(out) <= 1:
        gray = img.convert("L")
        hist = gray.histogram()
        tot = max(1, gray.width * gray.height)
        mean_luma = sum(idx * cnt for idx, cnt in enumerate(hist)) / float(tot)
        if mean_luma < 110.0:
            inv_out = _extract_from_pil(ImageOps.autocontrast(ImageOps.invert(gray), cutoff=1))
            if len(inv_out) > len(out):
                return inv_out
    return out


def build_candidates(frame: bytes, goal: str = "", checkpoint: str = "",
                     max_candidates: int = 10) -> list[dict]:
    """Prefer local boxed OCR first (fast + includes coordinates); fall back to DeepSeek OCR only if unavailable."""
    lines = ocr_lines(frame)
    if not lines:
        lines = ocr_lines_deepseek(frame) or []
    kw = set(re.findall(r"[\u4e00-\u9fff]+|[A-Za-z0-9]+", (goal + " " + checkpoint).lower()))
    scored = []
    for ln in lines:
        text = ln["text"]
        toks = set(re.findall(r"[\u4e00-\u9fff]+|[A-Za-z0-9]+", text.lower()))
        score = len(toks & kw)
        if score:
            scored.append((score, text, ln["box"]))
    scored.sort(key=lambda x: (-x[0], x[1]))
    picked = []
    for _, text, box in scored[: max_candidates - 4]:
        cand = {
            "kind": "click", "label": text, "text": text,
            "target": f"visible text: {text}",
            "desc": f"click the visible element with text '{text}'",
        }
        if box:
            cand["box"] = box
        picked.append(cand)
    quotes = re.findall(r"['\"`]([^'\"`]{1,80})['\"`]", goal + " " + checkpoint)
    for q in list(dict.fromkeys(quotes))[:4]:
        picked.append({
            "kind": "type", "label": f"type {q}", "text": q,
            "desc": f"type the text '{q}' into the currently focused field",
        })
    for generic in (
        {"kind": "scroll", "dy": 500, "label": "scroll down", "desc": "scroll the page down"},
        {"kind": "scroll", "dy": -500, "label": "scroll up", "desc": "scroll the page up"},
        {"kind": "press", "key": "Enter", "label": "press Enter", "desc": "press the Enter key"},
        {"kind": "done", "label": "done", "desc": "the task is complete"},
    ):
        picked.append(generic)
    return picked[:max_candidates]
