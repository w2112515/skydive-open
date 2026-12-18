"""Pluggable Zero-Output-Token Multimodal Decision Engine (`Gemini Decision 2` & `TypeSafe JEV`).

Architectural guarantees (AGENTS.md Rule #2 & Issue #13):
  1. **Zero Mandatory Paid Dependency**: Defaults to `SKY_DECISION_PROVIDER=none` (pure DeepSeek + local
     OCR/2D-FFT playbook). Never crashes when `GEMINI_API_KEY` / `TYPESAFE_API_KEY` are unset.
  2. **123ms Multi-Question Single-Pass Evaluation (`Gemini Decision 2`)**: Evaluates up to 1,000 typed
     questions (`noul`, `choice` up to 255 options, `score` up to 255 levels) in one forward pass at
     0 output tokens (~$0.0001 per screenshot; >1,000 questions are automatically chunked).
  3. **Dual-Axis `choice` Sub-Grid Centroid Grounding**: Converts 0..100 reticle-grid coordinate lookup
     into two concurrent 51-tick `choice` distributions (`gx`, `gy`) and computes the local neighborhood
     probability-weighted centroid for continuous sub-tick accuracy in 123ms and 0 output tokens.
"""
from __future__ import annotations

import base64
import io
import ipaddress
import json
import math
import os
import threading
from typing import Any
from urllib.parse import urlparse

import requests
from PIL import Image, ImageDraw
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from .pixels import prepare_planner_jpeg

GEMINI_DECISIONS_API = "https://generativelanguage.googleapis.com/v1beta/decisions"
TYPESAFE_JEV_API = "https://api.typesafe.ai/v1/systemone"
DEFAULT_JEV_LTS_MODEL = "jev-1.16.0"
_LONG_CONTEXT_AUTO_CHARS = 24_000

MAX_QUESTIONS_PER_CALL = 1000
MAX_CHOICE_OPTIONS = 255


def _validate_decision_endpoint_url(endpoint_url: str, *, label: str) -> str:
    clean = str(endpoint_url or "").strip()
    u = urlparse(clean)
    host_lower = (u.hostname or "").lower().strip("[]")
    if u.scheme not in ("https", "http") or not host_lower:
        raise ValueError(f"invalid {label} endpoint_url: {clean!r}")
    if host_lower in ("169.254.169.254", "metadata.google.internal", "100.100.100.200", "fd00:ec2::254"):
        raise ValueError("cloud metadata endpoint_url rejected")
    try:
        ip_obj = ipaddress.ip_address(host_lower)
        chk_ip = ip_obj.ipv4_mapped if getattr(ip_obj, "ipv4_mapped", None) is not None else ip_obj
        if chk_ip.is_link_local or str(chk_ip).lower() in ("100.100.100.200", "fd00:ec2::254"):
            raise ValueError("cloud metadata / link-local endpoint_url rejected")
    except ValueError as exc:
        if "metadata" in str(exc) or "link-local" in str(exc):
            raise
    if u.scheme == "http" and host_lower not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError(f"insecure non-HTTPS {label} endpoint_url rejected")
    return clean

# 51 ticks across 0..100 (step=2, well within 255-option limit while keeping prompt compact ~500 tokens)
_GRID_TICKS: tuple[int, ...] = tuple(range(0, 101, 2))
_GX_CRITERIA: dict[str, str] = {
    str(t): f"Target center horizontal reticle coordinate is near gx={t} (0=left, 50=red center line, 100=right)."
    for t in _GRID_TICKS
}
_GY_CRITERIA: dict[str, str] = {
    str(t): f"Target center vertical reticle coordinate is near gy={t} (0=top, 50=red center line, 100=bottom)."
    for t in _GRID_TICKS
}

SCREEN_STATE_CRITERIA: dict[str, str] = {
    "normal": "An ordinary usable webpage or application interface ready for normal interaction.",
    "login_form": "An ordinary fillable username/email/password/OTP sign-in or sign-up form.",
    "captcha_or_login": "A blocking CAPTCHA, slider puzzle, QR-code login wall, or 2FA/security challenge.",
    "error": "A browser crash, network failure, rate-limit block, or HTTP 4xx/5xx error screen.",
}


def _safe_float(val: Any, default: float = 0.0) -> float:
    if val is None:
        return default
    try:
        f = float(val)
        return default if (math.isnan(f) or math.isinf(f)) else f
    except (TypeError, ValueError):
        return default


def _http_session() -> requests.Session:
    s = requests.Session()
    retry = Retry(
        total=2,
        backoff_factor=0.35,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=("POST", "GET"),
    )
    adapter = HTTPAdapter(max_retries=retry, pool_connections=16, pool_maxsize=32)
    s.mount("https://", adapter)
    s.mount("http://", adapter)
    return s


def render_fullscreen_reticle_jpeg(image_bytes: bytes, *, max_width: int = 1024, quality: int = 82) -> bytes:
    """Overlay a lightweight 0..100 coordinate reticle across a full screenshot for 1-shot `box()` lookup."""
    img = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    if img.width > max_width:
        sc = max_width / float(img.width)
        img = img.resize((max_width, max(1, int(img.height * sc))), Image.Resampling.BILINEAR)
    zw, zh = img.size
    draw = ImageDraw.Draw(img)
    for step in range(10, 100, 10):
        gx = int(round(zw * step / 100.0))
        gy = int(round(zh * step / 100.0))
        col = (225, 45, 65) if step == 50 else ((55, 130, 235) if step % 20 == 0 else (155, 165, 180))
        draw.line([(gx, 0), (gx, zh)], fill=col, width=1)
        draw.line([(0, gy), (zw, gy)], fill=col, width=1)
        if step % 20 == 0:
            draw.rectangle((gx + 2, 2, gx + 22, 14), fill=(18, 20, 24))
            draw.text((gx + 4, 2), str(step), fill=(245, 248, 255))
            draw.rectangle((2, gy + 2, 22, gy + 14), fill=(18, 20, 24))
            draw.text((4, gy + 2), str(step), fill=(245, 248, 255))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


def compute_axis_centroid(
    ans: dict[str, Any] | None,
    *,
    neighborhood_radius: float = 6.0,
) -> tuple[float, float] | None:
    """Compute sub-grid continuous coordinate `(coord_0_100, local_mass_confidence)` from a `choice` distribution.

    Summing probability mass across `[peak - 6, peak + 6]` properly credits probability split across
    two adjacent ticks (e.g. `48: 0.47, 50: 0.47` -> `coord=49.0, conf=0.94`) while rejecting flat noise.
    """
    if not isinstance(ans, dict):
        return None
    probs_raw = ans.get("probabilities")
    parsed: list[tuple[float, float]] = []
    if isinstance(probs_raw, dict) and probs_raw:
        for k, v in probs_raw.items():
            try:
                coord = float(k)
                p = float(v)
            except (TypeError, ValueError):
                continue
            if not (math.isfinite(coord) and math.isfinite(p)):
                continue
            if 0.0 <= coord <= 100.0 and p >= 0.0:
                parsed.append((coord, p))

    if not parsed:
        top_choice = ans.get("choice")
        if top_choice is None:
            return None
        try:
            raw_c = float(top_choice)
            if not math.isfinite(raw_c):
                return None
            c_val = max(0.0, min(100.0, raw_c))
            conf = max(0.0, min(1.0, _safe_float(ans.get("confidence"), 0.75)))
            return c_val, conf
        except (TypeError, ValueError):
            return None

    peak_coord, _ = max(parsed, key=lambda item: item[1])
    local_mass = 0.0
    weighted_sum = 0.0
    total_mass = sum(p for _, p in parsed)
    if total_mass <= 1e-9 or not math.isfinite(total_mass):
        return peak_coord, 0.0
    for coord, p in parsed:
        norm_p = p / total_mass
        if abs(coord - peak_coord) <= neighborhood_radius:
            local_mass += norm_p
            weighted_sum += coord * norm_p

    if local_mass <= 1e-6 or not math.isfinite(local_mass):
        return peak_coord, 0.0
    raw_centroid = weighted_sum / local_mass
    if not math.isfinite(raw_centroid):
        return peak_coord, 0.0
    centroid = max(0.0, min(100.0, raw_centroid))
    return round(centroid, 3), round(min(1.0, max(0.0, local_mass)), 4)


def _validate_questions_batch(questions: dict[str, dict[str, Any]]) -> None:
    if not isinstance(questions, dict) or not questions:
        raise ValueError("questions must be a non-empty dict mapping question_id -> spec")
    for qid, spec in questions.items():
        if not isinstance(spec, dict):
            raise ValueError(f"question {qid!r} spec must be a dict")
        qtype = str(spec.get("type") or "").lower()
        if qtype == "choice":
            crit = spec.get("criteria")
            if not isinstance(crit, dict) or len(crit) < 2 or len(crit) > MAX_CHOICE_OPTIONS:
                raise ValueError(
                    f"choice question {qid!r} criteria must contain 2..{MAX_CHOICE_OPTIONS} options (got {len(crit) if isinstance(crit, dict) else 0})"
                )
        elif qtype == "score":
            lvls = spec.get("levels")
            if not isinstance(lvls, (list, tuple)) or len(lvls) < 2 or len(lvls) > MAX_CHOICE_OPTIONS:
                raise ValueError(
                    f"score question {qid!r} levels must contain 2..{MAX_CHOICE_OPTIONS} items"
                )
        elif qtype not in ("noul", "box"):
            raise ValueError(f"unsupported decision question type {qtype!r} on {qid!r}")


class GeminiDecision2Provider:
    """Google `Gemini Decision 2` (`POST /v1beta/decisions`) client: ~123ms, 0 output tokens, up to 1,000 Qs/pass."""

    provider_name = "gemini_decision_2"

    def __init__(
        self,
        api_key: str | None = None,
        *,
        model: str | None = None,
        endpoint_url: str | None = None,
        timeout: float = 15.0,
        default_resolution: str = "medium",
        max_image_width: int = 1024,
        jpeg_quality: int = 80,
    ):
        self.api_key = (
            api_key
            or os.environ.get("GEMINI_API_KEY")
            or os.environ.get("GOOGLE_API_KEY")
        )
        if not self.api_key:
            raise RuntimeError("GEMINI_API_KEY (or GOOGLE_API_KEY) not set")
        self.model = model or os.environ.get("SKY_GEMINI_DECISION_MODEL", "gemini-decision-2")
        self.endpoint_url = _validate_decision_endpoint_url(
            endpoint_url
            or os.environ.get("SKY_GEMINI_DECISIONS_URL")
            or GEMINI_DECISIONS_API,
            label="Gemini Decisions",
        )

        self.timeout = float(timeout)
        self.default_resolution = default_resolution
        self.max_image_width = int(max_image_width)
        self.jpeg_quality = int(jpeg_quality)
        self.session = _http_session()
        self._usage_lock = threading.Lock()
        self.usage: dict[str, int] = {"input_tokens": 0, "output_tokens": 0, "calls": 0}

    def _headers(self) -> dict[str, str]:
        host = (urlparse(self.endpoint_url).hostname or "").lower()
        h = {"Content-Type": "application/json"}
        if host == "googleapis.com" or host.endswith(".googleapis.com"):
            h["x-goog-api-key"] = str(self.api_key)
        else:
            # Support OpenRouter / enterprise proxy gateways transparently
            h["Authorization"] = f"Bearer {self.api_key}"
            h["x-goog-api-key"] = str(self.api_key)
        return h

    def _encode_image_block(
        self,
        image: bytes,
        *,
        resolution: str | None = None,
        keep_exact_image: bool = False,
    ) -> dict[str, Any]:
        is_jpeg = len(image) >= 3 and image[:3] == b"\xff\xd8\xff"
        if keep_exact_image and is_jpeg:
            payload_bytes = image
        else:
            payload_bytes = prepare_planner_jpeg(
                image, max_width=self.max_image_width, quality=self.jpeg_quality
            )
        return {
            "type": "image",
            "data": base64.b64encode(payload_bytes).decode("ascii"),
            "mime_type": "image/jpeg",
            "resolution": resolution or self.default_resolution,
        }

    def _record_usage(self, data: dict[str, Any]) -> None:
        um = data.get("usageMetadata") or data.get("usage") or {}
        in_tok = int(um.get("inputTokenCount") or um.get("input_tokens") or um.get("prompt_tokens") or 0)
        out_tok = int(um.get("outputTokenCount") or um.get("output_tokens") or 0)
        with self._usage_lock:
            self.usage["input_tokens"] += in_tok
            self.usage["output_tokens"] += out_tok
            self.usage["calls"] += 1

    def ask(
        self,
        image: bytes | None,
        questions: dict[str, dict[str, Any]],
        *,
        text_context: str = "",
        resolution: str | None = None,
        keep_exact_image: bool = False,
    ) -> dict[str, Any]:
        """Evaluate 1..N structured questions (auto-chunking at 1,000 Qs/request) with 0 output tokens."""
        # Handle single-option degenerate `choice` locally without API error
        passthrough_answers: dict[str, Any] = {}
        active_questions: dict[str, dict[str, Any]] = {}
        if not isinstance(questions, dict) or not questions:
            raise ValueError("questions must be a non-empty dict")

        for qid, spec in questions.items():
            if not isinstance(spec, dict):
                raise ValueError(f"question {qid!r} spec must be a dict")
            if str(spec.get("type") or "").lower() == "choice":
                crit = spec.get("criteria")
                if isinstance(crit, dict) and len(crit) == 1:
                    only_k = next(iter(crit))
                    passthrough_answers[qid] = {
                        "type": "choice",
                        "choice": only_k,
                        "probabilities": {only_k: 1.0},
                        "confidence": 1.0,
                    }
                    continue
            active_questions[qid] = spec

        if not active_questions:
            return {"answers": passthrough_answers, "usageMetadata": {"inputTokenCount": 0, "outputTokenCount": 0}}

        _validate_questions_batch(active_questions)

        inputs: list[dict[str, Any]] = []
        if image is not None:
            inputs.append(
                self._encode_image_block(
                    image, resolution=resolution, keep_exact_image=keep_exact_image
                )
            )
        if text_context and text_context.strip():
            inputs.append({"type": "text", "text": text_context.strip()})
        if not inputs:
            raise ValueError("Decision request requires at least an image or non-empty text_context")

        items = list(active_questions.items())
        merged_answers: dict[str, Any] = dict(passthrough_answers)
        total_in_tok = 0
        total_out_tok = 0

        for off in range(0, len(items), MAX_QUESTIONS_PER_CALL):
            chunk_q = dict(items[off:off + MAX_QUESTIONS_PER_CALL])
            payload = {
                "model": self.model,
                "input": inputs,
                "questions": chunk_q,
            }
            resp = self.session.post(
                self.endpoint_url,
                headers=self._headers(),
                json=payload,
                timeout=self.timeout,
            )
            resp.raise_for_status()
            data = resp.json()
            self._record_usage(data)
            um = data.get("usageMetadata") or data.get("usage") or {}
            total_in_tok += int(um.get("inputTokenCount") or um.get("input_tokens") or 0)
            total_out_tok += int(um.get("outputTokenCount") or um.get("output_tokens") or 0)
            ans_map = data.get("answers") or {}
            if isinstance(ans_map, dict):
                merged_answers.update(ans_map)

        return {
            "answers": merged_answers,
            "usageMetadata": {
                "inputTokenCount": total_in_tok,
                "outputTokenCount": total_out_tok,
            },
        }

    def noul(self, image: bytes, instructions: str, *, text_context: str = "") -> float:
        """Calibrated `[0.0, 1.0]` yes/no probability in ~123ms and 0 output tokens."""
        data = self.ask(
            image,
            {"q": {"type": "noul", "instructions": instructions}},
            text_context=text_context,
        )
        ans = (data.get("answers") or {}).get("q") or {}
        val = _safe_float(ans.get("noul"), 0.0)
        return max(0.0, min(1.0, val))

    def choice(
        self,
        image: bytes,
        instructions: str,
        criteria: dict[str, str],
        *,
        text_context: str = "",
    ) -> dict[str, Any]:
        """Single-select over `2..255` options returning `{'choice', 'confidence', 'probabilities'}`."""
        data = self.ask(
            image,
            {"q": {"type": "choice", "instructions": instructions, "criteria": criteria}},
            text_context=text_context,
        )
        ans = dict((data.get("answers") or {}).get("q") or {})
        probs = ans.get("probabilities") if isinstance(ans.get("probabilities"), dict) else {}
        winner = ans.get("choice")
        if winner is None and probs:
            winner = max(probs.items(), key=lambda kv: _safe_float(kv[1], 0.0))[0]
        conf = ans.get("confidence")
        if conf is None:
            conf = _safe_float(probs.get(winner), 0.0) if (winner in probs) else 0.0
        return {
            "choice": winner,
            "confidence": max(0.0, min(1.0, _safe_float(conf, 0.0))),
            "probabilities": {str(k): _safe_float(v, 0.0) for k, v in probs.items()},
        }

    def score(
        self,
        image: bytes,
        instructions: str,
        levels: list[str],
        *,
        text_context: str = "",
    ) -> dict[str, Any]:
        """Rubric rating across ordered `levels` (`2..255` items)."""
        data = self.ask(
            image,
            {"q": {"type": "score", "instructions": instructions, "levels": list(levels)}},
            text_context=text_context,
        )
        return dict((data.get("answers") or {}).get("q") or {})

    def locate_in_reticle_crop(
        self,
        crop_grid_jpeg: bytes,
        target: str,
    ) -> dict[str, float] | None:
        """123ms 0-output-token dual-axis (`gx`, `gy`) `choice` centroid locator over a 0..100 reticle crop."""
        questions = {
            "present": {
                "type": "noul",
                "instructions": f"Is the clickable UI element '{target}' visibly present inside this zoomed grid image?",
            },
            "gx": {
                "type": "choice",
                "instructions": (
                    f"Using the horizontal 0..100 grid lines (red vertical line = 50), select the horizontal "
                    f"coordinate gx of the clickable center of: {target}"
                ),
                "criteria": _GX_CRITERIA,
            },
            "gy": {
                "type": "choice",
                "instructions": (
                    f"Using the vertical 0..100 grid lines (red horizontal line = 50), select the vertical "
                    f"coordinate gy of the clickable center of: {target}"
                ),
                "criteria": _GY_CRITERIA,
            },
        }
        data = self.ask(
            crop_grid_jpeg,
            questions,
            resolution="high",
            keep_exact_image=True,
        )
        answers = data.get("answers") or {}
        p_present = _safe_float((answers.get("present") or {}).get("noul"), 0.0)
        if p_present < 0.35:
            return None
        cx_res = compute_axis_centroid(answers.get("gx"))
        cy_res = compute_axis_centroid(answers.get("gy"))
        if cx_res is None or cy_res is None:
            return None
        gx, conf_x = cx_res
        gy, conf_y = cy_res
        joint_conf = round(math.sqrt(max(0.0, conf_x) * max(0.0, conf_y)) * min(1.0, p_present + 0.15), 4)
        return {"gx": gx, "gy": gy, "confidence": min(1.0, joint_conf)}

    def box(self, image: bytes, instructions: str) -> dict[str, Any]:
        """Full-screen bounding box estimator compatible with `jev.box(image, target)` using 4 concurrent Qs."""
        reticle_jpeg = render_fullscreen_reticle_jpeg(image, max_width=self.max_image_width)
        questions = {
            "present": {
                "type": "noul",
                "instructions": f"Is the UI target '{instructions}' visibly present on this screen?",
            },
            "gx": {
                "type": "choice",
                "instructions": f"Select the horizontal 0..100 grid coordinate gx (red line=50) of: {instructions}",
                "criteria": _GX_CRITERIA,
            },
            "gy": {
                "type": "choice",
                "instructions": f"Select the vertical 0..100 grid coordinate gy (red line=50) of: {instructions}",
                "criteria": _GY_CRITERIA,
            },
            "extent": {
                "type": "choice",
                "instructions": f"What is the approximate size class of '{instructions}' on screen?",
                "criteria": {
                    "tiny_icon": "Small icon, close X, checkbox, or avatar (roughly 2%..3% of screen width).",
                    "button": "Standard button, tab, link, or menu item (roughly 6%..10% of screen width).",
                    "wide_input": "Wide text input bar, search box, or banner (roughly 18%..28% of screen width).",
                },
            },
        }
        data = self.ask(reticle_jpeg, questions, resolution="high", keep_exact_image=True)
        answers = data.get("answers") or {}
        p_present = _safe_float((answers.get("present") or {}).get("noul"), 0.0)
        if p_present < 0.35:
            return {"box": None, "confidence": round(p_present, 4)}
        cx_res = compute_axis_centroid(answers.get("gx"))
        cy_res = compute_axis_centroid(answers.get("gy"))
        if cx_res is None or cy_res is None:
            return {"box": None, "confidence": 0.0}
        gx, conf_x = cx_res
        gy, conf_y = cy_res
        ext_choice = str((answers.get("extent") or {}).get("choice") or "button")
        hw, hh = {
            "tiny_icon": (0.016, 0.022),
            "button": (0.042, 0.028),
            "wide_input": (0.11, 0.028),
        }.get(ext_choice, (0.042, 0.028))
        cx01 = gx / 100.0
        cy01 = gy / 100.0
        b = {
            "left": round(max(0.0, cx01 - hw), 4),
            "top": round(max(0.0, cy01 - hh), 4),
            "right": round(min(1.0, cx01 + hw), 4),
            "bottom": round(min(1.0, cy01 + hh), 4),
        }
        conf = min(1.0, math.sqrt(max(0.0, conf_x) * max(0.0, conf_y)) * p_present)
        return {"box": b, "confidence": round(conf, 4)}

    def inspect_screen(
        self,
        image: bytes,
        *,
        goal: str = "",
        check_done: bool = False,
        proposed_result: Any = None,
        risk_action_desc: str = "",
        text_context: str = "",
    ) -> dict[str, Any]:
        """Single-pass ~123ms multi-question triage: screen state + done + risk + optional loop check."""
        questions: dict[str, dict[str, Any]] = {
            "screen_state": {
                "type": "choice",
                "instructions": "Classify the current operational state of this browser/desktop screen.",
                "criteria": SCREEN_STATE_CRITERIA,
            }
        }
        if check_done and goal:
            res_note = (
                f" Proposed extracted result: {json.dumps(proposed_result, ensure_ascii=False)[:400]}"
                if proposed_result is not None else ""
            )
            questions["goal_done"] = {
                "type": "noul",
                "instructions": (
                    f"Does this screenshot visibly confirm that the task goal has been completed without "
                    f"pending errors or unsolved challenges? Goal: {goal}.{res_note}"
                ),
            }
        if risk_action_desc:
            questions["is_high_risk"] = {
                "type": "noul",
                "instructions": (
                    f"Would executing '{risk_action_desc}' on this screen trigger an irreversible destructive "
                    f"operation, account deletion, logout, or financial payment?"
                ),
            }
        ctx_clean = str(text_context or "").strip()
        if ctx_clean:
            questions["stuck_in_loop"] = {
                "type": "noul",
                "instructions": (
                    "Based on the recent action trajectory and current screen, is the agent stuck repeating "
                    "dead-end or oscillating actions without making real progress?"
                ),
            }
        data = self.ask(image, questions, text_context=ctx_clean)
        answers = data.get("answers") or {}
        st_ans = answers.get("screen_state") or {}
        out: dict[str, Any] = {
            "state": {
                "choice": st_ans.get("choice") or "normal",
                "confidence": max(0.0, min(1.0, _safe_float(st_ans.get("confidence"), 0.0))),
                "probabilities": st_ans.get("probabilities") or {},
            }
        }
        if "goal_done" in questions:
            out["goal_done_prob"] = max(0.0, min(1.0, _safe_float((answers.get("goal_done") or {}).get("noul"), 0.0)))
        if "is_high_risk" in questions:
            out["risk_prob"] = max(0.0, min(1.0, _safe_float((answers.get("is_high_risk") or {}).get("noul"), 0.0)))
        if "stuck_in_loop" in questions:
            out["stuck_in_loop_prob"] = max(
                0.0, min(1.0, _safe_float((answers.get("stuck_in_loop") or {}).get("noul"), 0.0))
            )
        return out

    def audit_long_trajectory(
        self,
        trajectory_text: str,
        *,
        goal: str = "",
        image: bytes | None = None,
    ) -> dict[str, Any]:
        """Single-pass audit over a long-horizon step/log trajectory with optional current screenshot."""
        ctx = f"GOAL: {goal}\n{str(trajectory_text or '').strip()}".strip() if goal else str(trajectory_text or "").strip()
        if not ctx and image is None:
            raise ValueError("audit_long_trajectory requires trajectory_text or image")
        questions = {
            "stuck_in_loop": {
                "type": "noul",
                "instructions": "Is the agent stuck repeating dead-end or ineffective steps without progress?",
            },
            "milestone_verified": {
                "type": "noul",
                "instructions": "Has the requested goal or current milestone visibly succeeded in this state?",
            },
            "recommended_mode": {
                "type": "choice",
                "instructions": "Select the optimal next orchestrator action given this long trajectory.",
                "criteria": {
                    "continue_fast": "Continue executing fast brain steps cleanly.",
                    "escalate_strategist": "Wake slow high-effort strategist to repair the plan/approach.",
                    "request_human_rescue": "Escalate to human operator for CAPTCHA, login, or destructive gate.",
                    "complete_done": "Goal is verified complete and ready to close.",
                },
            },
        }
        data = self.ask(image, questions, text_context=ctx)
        ans = data.get("answers") or {}
        rec = ans.get("recommended_mode") or {}
        return {
            "stuck_in_loop_prob": max(0.0, min(1.0, _safe_float((ans.get("stuck_in_loop") or {}).get("noul"), 0.0))),
            "milestone_verified_prob": max(0.0, min(1.0, _safe_float((ans.get("milestone_verified") or {}).get("noul"), 0.0))),
            "recommended_mode": str(rec.get("choice") or "continue_fast"),
            "mode_confidence": max(0.0, min(1.0, _safe_float(rec.get("confidence"), 0.0))),
        }

    def evaluate_watch_signals(
        self,
        image: bytes,
        signals: list[str],
        *,
        threshold: float = 0.65,
        site: str = "",
    ) -> dict[str, Any]:
        """`pulse_24x7` 100-Question Radar: evaluate business lead signals + screen health in ONE 123ms pass!"""
        clean_sigs = [str(s).strip() for s in (signals or []) if str(s).strip()]
        if not clean_sigs:
            return {
                "triggered": True,
                "matched_signals": [],
                "max_probability": 1.0,
                "evaluated_count": 0,
                "screen_state": {"choice": "normal", "confidence": 0.0},
            }

        questions: dict[str, dict[str, Any]] = {
            "__screen_state__": {
                "type": "choice",
                "instructions": "Classify the current operational state of this browser/desktop screen.",
                "criteria": SCREEN_STATE_CRITERIA,
            }
        }
        for idx, sig in enumerate(clean_sigs):
            questions[f"sig_{idx}"] = {
                "type": "noul",
                "instructions": sig,
            }
        ctx = f"Target site feed screenshot: {site}" if site else ""
        data = self.ask(image, questions, text_context=ctx)
        answers = data.get("answers") or {}
        st_ans = answers.get("__screen_state__") or {}

        matched: list[dict[str, Any]] = []
        max_p = 0.0
        cutoff = max(0.05, min(0.99, _safe_float(threshold, 0.65)))
        for idx, sig in enumerate(clean_sigs):
            p = max(0.0, min(1.0, _safe_float((answers.get(f"sig_{idx}") or {}).get("noul"), 0.0)))
            if p > max_p:
                max_p = p
            if p >= cutoff:
                matched.append({"index": idx, "signal": sig, "probability": round(p, 4)})
        matched.sort(key=lambda item: item["probability"], reverse=True)
        return {
            "triggered": len(matched) > 0,
            "matched_signals": matched,
            "max_probability": round(max_p, 4),
            "evaluated_count": len(clean_sigs),
            "screen_state": {
                "choice": st_ans.get("choice") or "normal",
                "confidence": max(0.0, min(1.0, _safe_float(st_ans.get("confidence"), 0.0))),
            },
        }


class TypeSafeJevProvider:
    """LTSafe `jev-1.16.0` SystemOne (`Jev`) adapter with 262K long-context & full `DecisionProvider` parity."""

    provider_name = "typesafe_jev"

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        timeout: float = 60.0,
        *,
        endpoint_url: str | None = None,
        long_context: bool = False,
    ):
        self.api_key = api_key or os.environ.get("TYPESAFE_API_KEY")
        if not self.api_key:
            raise RuntimeError("TYPESAFE_API_KEY not set")
        self.model = (model or os.environ.get("SKY_JEV_MODEL") or DEFAULT_JEV_LTS_MODEL).strip()
        self.endpoint_url = _validate_decision_endpoint_url(
            endpoint_url or os.environ.get("SKY_TYPESAFE_API_URL") or TYPESAFE_JEV_API,
            label="TypeSafe JEV",
        )
        self.long_context = bool(long_context)
        self.timeout = float(timeout)
        self.session = _http_session()
        self._usage_lock = threading.Lock()
        self.usage: dict[str, int] = {"input_tokens": 0, "output_tokens": 0, "calls": 0}

    def ask(
        self,
        image: bytes | None,
        questions: dict,
        *,
        part: str = "frame",
        text_context: str = "",
        long_context: bool | None = None,
        **kwargs,
    ) -> dict:
        del kwargs
        if not isinstance(questions, dict) or not questions:
            raise ValueError("questions must be a non-empty dict")

        passthrough_answers: dict[str, Any] = {}
        active_questions: dict[str, dict[str, Any]] = {}
        for qid, spec in questions.items():
            if not isinstance(spec, dict):
                raise ValueError(f"question {qid!r} spec must be a dict")
            if str(spec.get("type") or "").lower() == "choice":
                crit = spec.get("criteria")
                if isinstance(crit, dict) and len(crit) == 1:
                    only_k = next(iter(crit))
                    passthrough_answers[qid] = {
                        "type": "choice",
                        "choice": only_k,
                        "probabilities": {only_k: 1.0},
                        "confidence": 1.0,
                    }
                    continue
            active_questions[qid] = spec

        if not active_questions:
            return {"answers": passthrough_answers, "usage": {"input_tokens": 0, "output_tokens": 0}}

        _validate_questions_batch(active_questions)

        ctx_clean = str(text_context or "").strip()
        if image is None and not ctx_clean:
            raise ValueError("Decision request requires at least an image or non-empty text_context")

        use_long_ctx = self.long_context if long_context is None else bool(long_context)
        if len(ctx_clean) >= _LONG_CONTEXT_AUTO_CHARS:
            use_long_ctx = True

        headers: dict[str, str] = {"Authorization": f"Bearer {self.api_key}"}
        if use_long_ctx:
            headers["TypeSafe-Danger-Zone-Long-Context"] = "true"

        is_jpeg = bool(image is not None and len(image) >= 3 and image[:3] == b"\xff\xd8\xff")
        fname, fmime = ("frame.jpg", "image/jpeg") if is_jpeg else ("frame.png", "image/png")

        items = list(active_questions.items())
        merged_answers: dict[str, Any] = dict(passthrough_answers)
        total_in = 0
        total_out = 0
        for off in range(0, len(items), MAX_QUESTIONS_PER_CALL):
            chunk_q = dict(items[off:off + MAX_QUESTIONS_PER_CALL])
            if image is not None:
                req_headers = dict(headers)
                req_headers["TypeSafe-Danger-Zone-Images"] = "true"
                state_obj: dict[str, Any] = {"shot": "frame-1"}
                if ctx_clean:
                    state_obj["context"] = ctx_clean
                request = {
                    "model": self.model,
                    "state": state_obj,
                    "assets": {"frame-1": {"type": "image", "part": part}},
                    "questions": chunk_q,
                }
                r = self.session.post(
                    self.endpoint_url,
                    headers=req_headers,
                    files={
                        "request": (None, json.dumps(request), "application/json"),
                        part: (fname, image, fmime),
                    },
                    timeout=self.timeout,
                )
            else:
                request = {
                    "model": self.model,
                    "state": ctx_clean,
                    "questions": chunk_q,
                }
                r = self.session.post(
                    self.endpoint_url,
                    headers=headers,
                    json=request,
                    timeout=self.timeout,
                )
            r.raise_for_status()
            data = r.json()
            u = data.get("usage") or {}
            in_tok = int(u.get("input_tokens") or u.get("inputTokenCount") or 0)
            out_tok = int(u.get("output_tokens") or u.get("outputTokenCount") or 0)
            total_in += in_tok
            total_out += out_tok
            with self._usage_lock:
                self.usage["input_tokens"] += in_tok
                self.usage["output_tokens"] += out_tok
                self.usage["calls"] += 1
            ans_map = data.get("answers") or {}
            if isinstance(ans_map, dict):
                merged_answers.update(ans_map)
        return {"answers": merged_answers, "usage": {"input_tokens": total_in, "output_tokens": total_out}}

    def box(self, image: bytes, instructions: str, *, text_context: str = "") -> dict:
        data = self.ask(
            image,
            {"target": {"type": "box", "instructions": instructions}},
            text_context=text_context,
        )
        return (data.get("answers") or {}).get("target") or {"box": None, "confidence": 0.0}

    def noul(self, image: bytes | None, instructions: str, *, text_context: str = "") -> float:
        data = self.ask(
            image,
            {"q": {"type": "noul", "instructions": instructions}},
            text_context=text_context,
        )
        ans = (data.get("answers") or {}).get("q") or {}
        return max(0.0, min(1.0, _safe_float(ans.get("noul"), 0.0)))

    def choice(
        self,
        image: bytes | None,
        instructions: str,
        criteria: dict[str, str],
        *,
        text_context: str = "",
    ) -> dict[str, Any]:
        data = self.ask(
            image,
            {"q": {"type": "choice", "instructions": instructions, "criteria": criteria}},
            text_context=text_context,
        )
        ans = dict((data.get("answers") or {}).get("q") or {})
        probs = ans.get("probabilities") if isinstance(ans.get("probabilities"), dict) else {}
        winner = ans.get("choice")
        if winner is None and probs:
            winner = max(probs.items(), key=lambda kv: _safe_float(kv[1], 0.0))[0]
        conf = ans.get("confidence")
        if conf is None:
            conf = _safe_float(probs.get(winner), 0.0) if (winner in probs) else 0.0
        return {
            "choice": winner,
            "confidence": max(0.0, min(1.0, _safe_float(conf, 0.0))),
            "probabilities": {str(k): _safe_float(v, 0.0) for k, v in probs.items()},
        }

    def score(
        self,
        image: bytes | None,
        instructions: str,
        levels: list[str],
        *,
        text_context: str = "",
    ) -> dict[str, Any]:
        data = self.ask(
            image,
            {"q": {"type": "score", "instructions": instructions, "levels": list(levels)}},
            text_context=text_context,
        )
        return dict((data.get("answers") or {}).get("q") or {})

    def locate_in_reticle_crop(
        self,
        crop_grid_jpeg: bytes,
        target: str,
    ) -> dict[str, float] | None:
        """Single-pass zoomed crop localization via Jev 1.16 `present` (`noul`) + `box`."""
        questions = {
            "present": {
                "type": "noul",
                "instructions": f"Is the clickable UI element '{target}' visibly present inside this cropped image?",
            },
            "target_box": {
                "type": "box",
                "instructions": f"Locate the tight bounding box of the clickable UI element: {target}",
            },
        }
        data = self.ask(crop_grid_jpeg, questions)
        answers = data.get("answers") or {}
        p_present = _safe_float((answers.get("present") or {}).get("noul"), 0.0)
        if p_present < 0.35:
            return None
        box_ans = answers.get("target_box") or {}
        b = box_ans.get("box") if isinstance(box_ans, dict) else None
        if isinstance(b, dict) and all(k in b for k in ("left", "right", "top", "bottom")):
            gx = max(0.0, min(100.0, ((float(b["left"]) + float(b["right"])) / 2.0) * 100.0))
            gy = max(0.0, min(100.0, ((float(b["top"]) + float(b["bottom"])) / 2.0) * 100.0))
            b_conf = max(0.0, min(1.0, _safe_float(box_ans.get("confidence"), 0.8)))
            joint_conf = round(min(1.0, math.sqrt(max(0.0, b_conf) * max(0.0, p_present)) * min(1.0, p_present + 0.15)), 4)
            return {"gx": round(gx, 3), "gy": round(gy, 3), "confidence": joint_conf}
        return None

    def inspect_screen(
        self,
        image: bytes,
        *,
        goal: str = "",
        check_done: bool = False,
        proposed_result: Any = None,
        risk_action_desc: str = "",
        text_context: str = "",
    ) -> dict[str, Any]:
        """Single-pass multi-question triage: screen state + goal completion + risk + optional loop detection."""
        questions: dict[str, dict[str, Any]] = {
            "screen_state": {
                "type": "choice",
                "instructions": "Classify the current operational state of this browser/desktop screen.",
                "criteria": SCREEN_STATE_CRITERIA,
            }
        }
        if check_done and goal:
            res_note = (
                f" Proposed extracted result: {json.dumps(proposed_result, ensure_ascii=False)[:400]}"
                if proposed_result is not None else ""
            )
            questions["goal_done"] = {
                "type": "noul",
                "instructions": (
                    f"Does this screenshot visibly confirm that the task goal has been completed without "
                    f"pending errors or unsolved challenges? Goal: {goal}.{res_note}"
                ),
            }
        if risk_action_desc:
            questions["is_high_risk"] = {
                "type": "noul",
                "instructions": (
                    f"Would executing '{risk_action_desc}' on this screen trigger an irreversible destructive "
                    f"operation, account deletion, logout, or financial payment?"
                ),
            }
        ctx_clean = str(text_context or "").strip()
        if ctx_clean:
            questions["stuck_in_loop"] = {
                "type": "noul",
                "instructions": (
                    "Based on the recent action trajectory and current screen, is the agent stuck repeating "
                    "dead-end or oscillating actions without making real progress?"
                ),
            }
        data = self.ask(image, questions, text_context=ctx_clean)
        answers = data.get("answers") or {}
        st_ans = answers.get("screen_state") or {}
        probs = st_ans.get("probabilities") if isinstance(st_ans.get("probabilities"), dict) else {}
        choice_val = st_ans.get("choice") or "normal"
        conf_val = st_ans.get("confidence")
        if conf_val is None and isinstance(probs, dict):
            conf_val = _safe_float(probs.get(choice_val), 0.0)
        out: dict[str, Any] = {
            "state": {
                "choice": choice_val,
                "confidence": max(0.0, min(1.0, _safe_float(conf_val, 0.0))),
                "probabilities": probs,
            }
        }
        if "goal_done" in questions:
            out["goal_done_prob"] = max(0.0, min(1.0, _safe_float((answers.get("goal_done") or {}).get("noul"), 0.0)))
        if "is_high_risk" in questions:
            out["risk_prob"] = max(0.0, min(1.0, _safe_float((answers.get("is_high_risk") or {}).get("noul"), 0.0)))
        if "stuck_in_loop" in questions:
            out["stuck_in_loop_prob"] = max(
                0.0, min(1.0, _safe_float((answers.get("stuck_in_loop") or {}).get("noul"), 0.0))
            )
        return out

    def audit_long_trajectory(
        self,
        trajectory_text: str,
        *,
        goal: str = "",
        image: bytes | None = None,
    ) -> dict[str, Any]:
        """Single-pass audit over a long-horizon trajectory (`262K` opt-in long-context via `jev-1.16.0`)."""
        ctx = f"GOAL: {goal}\n{str(trajectory_text or '').strip()}".strip() if goal else str(trajectory_text or "").strip()
        if not ctx and image is None:
            raise ValueError("audit_long_trajectory requires trajectory_text or image")
        questions = {
            "stuck_in_loop": {
                "type": "noul",
                "instructions": "Is the agent stuck repeating dead-end or ineffective steps without progress?",
            },
            "milestone_verified": {
                "type": "noul",
                "instructions": "Has the requested goal or current milestone visibly succeeded in this state?",
            },
            "recommended_mode": {
                "type": "choice",
                "instructions": "Select the optimal next orchestrator action given this long trajectory.",
                "criteria": {
                    "continue_fast": "Continue executing fast brain steps cleanly.",
                    "escalate_strategist": "Wake slow high-effort strategist to repair the plan/approach.",
                    "request_human_rescue": "Escalate to human operator for CAPTCHA, login, or destructive gate.",
                    "complete_done": "Goal is verified complete and ready to close.",
                },
            },
        }
        data = self.ask(image, questions, text_context=ctx, long_context=True)
        ans = data.get("answers") or {}
        rec = ans.get("recommended_mode") or {}
        rec_probs = rec.get("probabilities") if isinstance(rec.get("probabilities"), dict) else {}
        rec_choice = str(rec.get("choice") or "continue_fast")
        rec_conf = rec.get("confidence")
        if rec_conf is None and isinstance(rec_probs, dict):
            rec_conf = _safe_float(rec_probs.get(rec_choice), 0.0)
        return {
            "stuck_in_loop_prob": max(0.0, min(1.0, _safe_float((ans.get("stuck_in_loop") or {}).get("noul"), 0.0))),
            "milestone_verified_prob": max(0.0, min(1.0, _safe_float((ans.get("milestone_verified") or {}).get("noul"), 0.0))),
            "recommended_mode": rec_choice,
            "mode_confidence": max(0.0, min(1.0, _safe_float(rec_conf, 0.0))),
        }

    def evaluate_watch_signals(
        self,
        image: bytes,
        signals: list[str],
        *,
        threshold: float = 0.65,
        site: str = "",
    ) -> dict[str, Any]:
        clean_sigs = [str(s).strip() for s in (signals or []) if str(s).strip()]
        if not clean_sigs:
            return {
                "triggered": True,
                "matched_signals": [],
                "max_probability": 1.0,
                "evaluated_count": 0,
                "screen_state": {"choice": "normal", "confidence": 0.0},
            }
        questions: dict[str, dict[str, Any]] = {
            "__screen_state__": {
                "type": "choice",
                "instructions": "Classify the current operational state of this browser/desktop screen.",
                "criteria": SCREEN_STATE_CRITERIA,
            }
        }
        for i, s in enumerate(clean_sigs):
            questions[f"sig_{i}"] = {"type": "noul", "instructions": s}
        ctx = f"Target site feed screenshot: {site}" if site else ""
        data = self.ask(image, questions, text_context=ctx)
        answers = data.get("answers") or {}
        st_ans = answers.get("__screen_state__") or {}
        matched = []
        max_p = 0.0
        cutoff = max(0.05, min(0.99, _safe_float(threshold, 0.65)))
        for idx, sig in enumerate(clean_sigs):
            p = max(0.0, min(1.0, _safe_float((answers.get(f"sig_{idx}") or {}).get("noul"), 0.0)))
            max_p = max(max_p, p)
            if p >= cutoff:
                matched.append({"index": idx, "signal": sig, "probability": round(p, 4)})
        matched.sort(key=lambda item: item["probability"], reverse=True)
        return {
            "triggered": len(matched) > 0,
            "matched_signals": matched,
            "max_probability": round(max_p, 4),
            "evaluated_count": len(clean_sigs),
            "screen_state": {
                "choice": st_ans.get("choice") or "normal",
                "confidence": max(0.0, min(1.0, _safe_float(st_ans.get("confidence"), 0.0))),
            },
        }


def create_decision_provider(
    provider: str | None = None,
    *,
    strict: bool = False,
) -> GeminiDecision2Provider | TypeSafeJevProvider | None:
    """Instantiate the configured optional `DecisionProvider`, defaulting to `None` (pure DeepSeek).

    `SKY_DECISION_PROVIDER`:
      - `"none"` (default): returns `None` unless legacy `SKY_USE_JEV=1` + `TYPESAFE_API_KEY` is active.
      - `"gemini"` / `"gemini_decision_2"` / `"gemini-decision-2"`: `GeminiDecision2Provider`.
      - `"jev"` / `"typesafe_jev"`: `TypeSafeJevProvider`.
      - `"auto"`: prefers `GeminiDecision2Provider` if `GEMINI_API_KEY`/`GOOGLE_API_KEY` is set, else JEV, else `None`.
    """
    raw_mode = provider if provider is not None else os.environ.get("SKY_DECISION_PROVIDER", "")
    mode = raw_mode.strip().lower()

    if not mode or mode in ("none", "off", "0", "false", "disabled"):
        if not mode and os.environ.get("SKY_USE_JEV") == "1" and os.environ.get("TYPESAFE_API_KEY"):
            mode = "typesafe_jev"
        else:
            return None

    if mode in ("gemini", "gemini_decision_2", "gemini-decision-2", "gemini_decision", "decisions"):
        try:
            return GeminiDecision2Provider()
        except Exception:  # noqa: BLE001
            if strict:
                raise
            return None

    if mode in ("jev", "typesafe", "typesafe_jev", "systemone"):
        try:
            return TypeSafeJevProvider()
        except Exception:  # noqa: BLE001
            if strict:
                raise
            return None

    if mode == "auto":
        if os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"):
            try:
                return GeminiDecision2Provider()
            except Exception:  # noqa: BLE001
                pass
        if os.environ.get("TYPESAFE_API_KEY"):
            try:
                return TypeSafeJevProvider()
            except Exception:  # noqa: BLE001
                pass
        return None

    if strict:
        raise ValueError(f"unsupported SKY_DECISION_PROVIDER: {raw_mode!r}")
    return None
