"""VSCR 100x Dual-Artifact Engine: `SemanticSOP` + Viewport-Bucketed Vectorized `VisualPlaybook` & Partial-Step Re-entry.

Zero DOM, zero CDP. Compiles a verified Canary explorer run into TWO synchronized artifacts:
  1. `VisualPlaybook`: viewport-bucketed parameterized visual locators (local ROI OCR + C-speed Sobel
     Edge-ZNCC + X11 window assertions + host `await_otp` bridge) executing accounts 2..1000 in 0 LLM Tokens.
  2. `SemanticSOP`: ~200-token distilled recovery SOP passed ONLY when a step's visual anchor misses
     (e.g. unexpected A/B promo popup), enabling `DS Low` to dismiss the obstacle in 1 step and
     immediately re-enter (`find_reentry_step`) the 0-Token `ReflexRunner` for all remaining steps!
"""
from __future__ import annotations

import base64
import hashlib
import math
import random
import re
import time
from typing import Any, Callable

from PIL import Image, ImageChops, ImageFilter

from .grounding import local_ocr_snap, normalize_box_01
from .pixels import dhash_bytes, hamming_distance_hex

try:
    import numpy as _np  # type: ignore[import-not-found]
    _HAS_NUMPY = True
except Exception:  # noqa: BLE001
    _np = None  # type: ignore[assignment]
    _HAS_NUMPY = False

_QUOTE_PARAM_RE = re.compile(r"(['\"`])([^'\"`]{1,120})\1")
_SLOT_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
_QUOTED_SLOT_RE = re.compile(r"['\"`](\{[A-Za-z_][A-Za-z0-9_]*\})['\"`]")
_RISK_TITLE_RE = re.compile(
    r"(just a moment|attention required|verify you are human|security check|captcha|"
    r"challenge|access denied|安全验证|验证码|扫码登录|账号异常)",
    re.IGNORECASE,
)

PATCH_W = 36
PATCH_H = 36


def format_viewport_bucket(viewport: tuple[int, int] | list[int] | None) -> str:
    """Canonical resolution bucket key (e.g. `'1366x768'`) preventing cross-resolution template mismatch."""
    if not viewport or len(viewport) < 2:
        return "any"
    w, h = int(viewport[0]), int(viewport[1])
    if w <= 0 or h <= 0:
        return "any"
    return f"{w}x{h}"


def make_playbook_id(site: str, intent_sig: str, viewport_bucket: str = "any") -> str:
    norm_site = (site or "generic").strip().lower()
    norm_sig = re.sub(r"\s+", " ", (intent_sig or "").lower()).strip()
    vb = (viewport_bucket or "any").strip().lower()
    seed = f"{norm_site}||{norm_sig}" if vb == "any" else f"{norm_site}||{norm_sig}||{vb}"
    digest = hashlib.sha1(seed.encode("utf-8")).hexdigest()[:16]
    return f"pb_{re.sub(r'[^a-z0-9]+', '_', norm_site).strip('_') or 'any'}_{digest}"


def canonicalize_goal_template(site: str, goal_template: str) -> tuple[str, str, list[str]]:
    """Normalize a Campaign `goal_template` (supporting `{email}` or `'{email}'`) into `(pb_id, intent_sig, slots)`."""
    unquoted = _QUOTED_SLOT_RE.sub(r"\1", (goal_template or "").strip())
    slots: list[str] = []
    for m in _SLOT_RE.finditer(unquoted):
        nm = m.group(1)
        if nm not in slots:
            slots.append(nm)
    norm_sig = re.sub(r"\s+", " ", unquoted.lower()).strip()
    slot_map_lc = {s.lower(): "{" + s + "}" for s in slots}
    if slot_map_lc:
        norm_sig = re.sub(
            r"\{([a-z_][a-z0-9_]*)\}",
            lambda m: slot_map_lc.get(m.group(1), m.group(0)),
            norm_sig,
        )
    pb_id = make_playbook_id(site, norm_sig)
    return pb_id, norm_sig, slots


def extract_intent_and_params(site: str, goal: str) -> tuple[str, str, dict[str, str]]:
    """Decompose a concrete goal into a reusable intent signature + `{p0}`, `{p1}` parameter map.

    Example:
      goal = "Log in with Email 'a@b.com' and search 'Blue Top'"
      -> intent_sig = "log in with email {p0} and search {p1}"
      -> params = {"p0": "a@b.com", "p1": "Blue Top"}
    """
    params: dict[str, str] = {}
    idx = 0

    def _repl(m: re.Match) -> str:
        nonlocal idx
        val = m.group(2)
        key = f"p{idx}"
        params[key] = val
        idx += 1
        return "{" + key + "}"

    templated = _QUOTE_PARAM_RE.sub(_repl, goal.strip())
    norm_sig = re.sub(r"\s+", " ", templated.lower()).strip()
    playbook_id = make_playbook_id(site, norm_sig)
    return playbook_id, norm_sig, params


def _edge_array(img: Image.Image) -> tuple[int, int, bytes]:
    """C-accelerated border-artifact-free Sobel-style central gradient map (<0.1ms via Pillow `ImageChops`)."""
    gray = img.convert("L")
    w, h = gray.size
    if w <= 1 or h <= 1:
        return w, h, bytes(w * h)
    padded = Image.new("L", (w + 2, h + 2))
    padded.paste(gray, (1, 1))
    padded.paste(gray.crop((0, 0, 1, h)), (0, 1))
    padded.paste(gray.crop((w - 1, 0, w, h)), (w + 1, 1))
    padded.paste(padded.crop((0, 1, w + 2, 2)), (0, 0))
    padded.paste(padded.crop((0, h, w + 2, h + 1)), (0, h + 1))

    left = padded.crop((0, 1, w, h + 1))
    right = padded.crop((2, 1, w + 2, h + 1))
    up = padded.crop((1, 0, w + 1, h))
    down = padded.crop((1, 2, w + 1, h + 2))

    gx = ImageChops.difference(right, left)
    gy = ImageChops.difference(down, up)
    # 1px C-level BoxBlur widens 1.5px SVG stroke ridges into smooth 5px basins so coarse stride never misses thin icons!
    edges = ImageChops.add(gx, gy).filter(ImageFilter.BoxBlur(1))
    return w, h, edges.tobytes()


def extract_edge_patch_b64(
    img: Image.Image,
    center_xy: tuple[float, float],
    *,
    patch_w: int = PATCH_W,
    patch_h: int = PATCH_H,
) -> str | None:
    """Crop a `patch_w x patch_h` Sobel edge template around `(cx, cy)` and encode as base64."""
    w, h = img.size
    cx, cy = int(round(center_xy[0])), int(round(center_xy[1]))
    x0 = max(0, min(w - patch_w, cx - patch_w // 2))
    y0 = max(0, min(h - patch_h, cy - patch_h // 2))
    if x0 < 0 or y0 < 0 or x0 + patch_w > w or y0 + patch_h > h:
        return None
    crop = img.crop((x0, y0, x0 + patch_w, y0 + patch_h))
    _, _, raw = _edge_array(crop)
    # Require non-flat texture so blank background clicks don't produce false template matches
    mean = sum(raw) / len(raw)
    var = sum((v - mean) ** 2 for v in raw) / len(raw)
    if var < 16.0:
        return None
    return base64.b64encode(raw).decode("ascii")


def _zncc_at(
    roi_bytes: bytes,
    roi_w: int,
    ox: int,
    oy: int,
    tpl: list[float],
    tpl_norm: float,
    pw: int,
    ph: int,
) -> float:
    n = pw * ph
    s = 0
    sq = 0
    dot = 0.0
    t_idx = 0
    for r in range(ph):
        row_base = (oy + r) * roi_w + ox
        for c in range(pw):
            v = roi_bytes[row_base + c]
            s += v
            sq += v * v
            dot += v * tpl[t_idx]
            t_idx += 1
    mean = s / n
    # Since sum(tpl) == 0, sum((v - mean) * tpl_i) == sum(v * tpl_i)
    var_sum = sq - s * mean
    if var_sum <= 1e-6:
        return 0.0
    return dot / (math.sqrt(var_sum) * tpl_norm)


def match_edge_patch_ncc(
    img: Image.Image,
    edge_patch_b64: str,
    search_roi_01: dict[str, float],
    *,
    patch_w: int = PATCH_W,
    patch_h: int = PATCH_H,
) -> tuple[float, tuple[float, float] | None]:
    """Vectorized (`numpy` <1.5ms) or C-edge coarse-to-fine (<8ms) Zero-Mean Normalized Cross-Correlation.

    Immune to light/dark background inversion and layout drift up to the ROI margin (~+-90px).
    Returns `(best_ncc_score, (screen_x, screen_y))`.
    """
    try:
        tpl_raw = base64.b64decode(edge_patch_b64)
    except Exception:  # noqa: BLE001
        return 0.0, None
    if len(tpl_raw) != patch_w * patch_h:
        return 0.0, None

    w, h = img.size
    x0 = max(0, int(search_roi_01["left"] * w))
    y0 = max(0, int(search_roi_01["top"] * h))
    x1 = min(w, int(search_roi_01["right"] * w))
    y1 = min(h, int(search_roi_01["bottom"] * h))
    if x1 - x0 < patch_w or y1 - y0 < patch_h:
        return 0.0, None

    roi_crop = img.crop((x0, y0, x1, y1))
    rw, rh, roi_edges = _edge_array(roi_crop)

    if _HAS_NUMPY and _np is not None:
        tpl_arr = _np.frombuffer(tpl_raw, dtype=_np.uint8).astype(_np.float64).reshape((patch_h, patch_w))
        tpl_zero_np = tpl_arr - float(tpl_arr.mean())
        tpl_norm_np = float(_np.linalg.norm(tpl_zero_np))
        if tpl_norm_np <= 1e-6:
            return 0.0, None
        roi_arr = _np.frombuffer(roi_edges, dtype=_np.uint8).astype(_np.float64).reshape((rh, rw))
        oh = rh - patch_h + 1
        ow = rw - patch_w + 1
        # 2D integral-image local variance + 2D FFT cross-correlation (<0.8ms, zero 230MB sliding-window copy!)
        pad_r = _np.zeros((rh + 1, rw + 1), dtype=_np.float64)
        pad_sq = _np.zeros((rh + 1, rw + 1), dtype=_np.float64)
        pad_r[1:, 1:] = _np.cumsum(_np.cumsum(roi_arr, axis=0), axis=1)
        pad_sq[1:, 1:] = _np.cumsum(_np.cumsum(roi_arr * roi_arr, axis=0), axis=1)
        win_sum = (
            pad_r[patch_h:patch_h + oh, patch_w:patch_w + ow]
            - pad_r[:oh, patch_w:patch_w + ow]
            - pad_r[patch_h:patch_h + oh, :ow]
            + pad_r[:oh, :ow]
        )
        win_sq = (
            pad_sq[patch_h:patch_h + oh, patch_w:patch_w + ow]
            - pad_sq[:oh, patch_w:patch_w + ow]
            - pad_sq[patch_h:patch_h + oh, :ow]
            + pad_sq[:oh, :ow]
        )
        n = float(patch_w * patch_h)
        var_sum = win_sq - (win_sum * win_sum) / n
        # Pad FFT dimensions to 2/3/5-smooth radix lengths (3x faster than prime-factor dimensions like 170x190!)
        def _fast_len(m: int) -> int:
            k = max(1, int(m))
            while True:
                t = k
                for p in (2, 3, 5):
                    while t % p == 0:
                        t //= p
                if t == 1:
                    return k
                k += 1

        fft_shape = (_fast_len(rh), _fast_len(rw))
        dots_2d = _np.fft.irfft2(
            _np.fft.rfft2(roi_arr, s=fft_shape) * _np.conj(_np.fft.rfft2(tpl_zero_np, s=fft_shape)),
            s=fft_shape,
        )[:oh, :ow]
        denom = _np.sqrt(_np.maximum(var_sum, 0.0)) * tpl_norm_np
        scores = _np.where(var_sum > 1e-6, dots_2d / _np.maximum(denom, 1e-9), -1.0)
        flat_idx = int(_np.argmax(scores))
        best_oy, best_ox = divmod(flat_idx, ow)
        best_score = float(scores[best_oy, best_ox])
        cx = x0 + best_ox + patch_w * 0.5
        cy = y0 + best_oy + patch_h * 0.5
        return round(best_score, 4), (cx, cy)

    t_mean = sum(tpl_raw) / len(tpl_raw)
    tpl_zero = [v - t_mean for v in tpl_raw]
    tpl_norm = math.sqrt(sum(z * z for z in tpl_zero))
    if tpl_norm <= 1e-6:
        return 0.0, None

    max_ox = rw - patch_w
    max_oy = rh - patch_h

    # Pure-Python fallback: 4x C-bilinear pyramid coarse pass (or stride-3 coarse scan for tiny <20px patches)
    best_ox, best_oy = 0, 0
    fine_radius = 5
    scale = 4
    cpw, cph = patch_w // scale, patch_h // scale
    cw, ch = rw // scale, rh // scale
    if cpw >= 5 and cph >= 5 and cw >= cpw and ch >= cph:
        tpl_img_small = Image.frombytes("L", (patch_w, patch_h), tpl_raw).resize(
            (cpw, cph), Image.Resampling.BILINEAR
        )
        roi_img_small = Image.frombytes("L", (rw, rh), roi_edges).resize(
            (cw, ch), Image.Resampling.BILINEAR
        )
        stpl_raw = tpl_img_small.tobytes()
        s_mean = sum(stpl_raw) / len(stpl_raw)
        stpl_zero = [v - s_mean for v in stpl_raw]
        stpl_norm = math.sqrt(sum(z * z for z in stpl_zero))
        sroi_bytes = roi_img_small.tobytes()
        if stpl_norm > 1e-6:
            c_best = -1.0
            c_ox, c_oy = 0, 0
            for sy in range(0, ch - cph + 1):
                for sx in range(0, cw - cpw + 1):
                    sc = _zncc_at(sroi_bytes, cw, sx, sy, stpl_zero, stpl_norm, cpw, cph)
                    if sc > c_best:
                        c_best = sc
                        c_ox, c_oy = sx, sy
            best_ox = min(max_ox, c_ox * scale)
            best_oy = min(max_oy, c_oy * scale)
    else:
        # Tiny patch (<20px) coarse stride-3 scan across the entire ROI so we never stick at (0, 0)!
        fine_radius = 3
        c_best = -1.0
        for oy in range(0, max_oy + 1, 3):
            for ox in range(0, max_ox + 1, 3):
                sc = _zncc_at(roi_edges, rw, ox, oy, tpl_zero, tpl_norm, patch_w, patch_h)
                if sc > c_best:
                    c_best = sc
                    best_ox, best_oy = ox, oy

    best_score = -1.0
    f_x0 = max(0, best_ox - fine_radius)
    f_x1 = min(max_ox, best_ox + fine_radius)
    f_y0 = max(0, best_oy - fine_radius)
    f_y1 = min(max_oy, best_oy + fine_radius)
    for oy in range(f_y0, f_y1 + 1):
        for ox in range(f_x0, f_x1 + 1):
            sc = _zncc_at(roi_edges, rw, ox, oy, tpl_zero, tpl_norm, patch_w, patch_h)
            if sc > best_score:
                best_score = sc
                best_ox, best_oy = ox, oy

    cx = x0 + best_ox + patch_w * 0.5
    cy = y0 + best_oy + patch_h * 0.5
    return round(best_score, 4), (cx, cy)


def check_risk_sentinel(desk: Any, img: Image.Image) -> tuple[bool, str]:
    """5ms local anti-ban sentinel run before every zero-Token reflex step.

    Returns `(safe_to_act, reason)`. Halts immediately on security titles or unexpected modal darkening.
    """
    if hasattr(desk, "abrupt_overlay_detected") and desk.abrupt_overlay_detected():
        return False, "abrupt_modal_overlay_detected"
    if hasattr(desk, "human_moved") and desk.human_moved():
        return False, "human_pointer_takeover"
    if hasattr(desk, "window_titles"):
        for title in desk.window_titles() or []:
            if _RISK_TITLE_RE.search(title):
                return False, f"risk_window_title:{title[:60]}"

    # Quick border vs center luminance check for dim modal backdrops
    small = img.convert("L").resize((32, 20), Image.Resampling.NEAREST).tobytes()
    border_vals = []
    center_vals = []
    for r in range(20):
        for c in range(32):
            v = small[r * 32 + c]
            if r < 2 or r >= 18 or c < 2 or c >= 30:
                border_vals.append(v)
            elif 6 <= r < 14 and 8 <= c < 24:
                center_vals.append(v)
    if border_vals and center_vals:
        b_mean = sum(border_vals) / len(border_vals)
        c_mean = sum(center_vals) / len(center_vals)
        # Bright dialog card floating over dark backdrop (typical login wall / slider captcha modal)
        if b_mean < 45 and (c_mean - b_mean) > 95:
            return False, "dimmed_backdrop_modal_suspected"
    return True, "ok"


def _templatize_text(text: str, val_to_slot: dict[str, str]) -> str:
    """Replace concrete parameter values with `{slot}` placeholders longest-first in a single pass."""
    if not text or not val_to_slot:
        return text
    ordered = [k for k in sorted(val_to_slot.keys(), key=len, reverse=True) if k]
    if not ordered:
        return text
    pattern = re.compile("|".join(re.escape(v) for v in ordered))
    return pattern.sub(lambda m: val_to_slot[m.group(0)], text)


def distill_semantic_sop(site: str, intent_sig: str, compiled_steps: list[dict[str, Any]]) -> str:
    """Distill a ~200-token `SemanticSOP` from pruned Canary trajectory for fast popup-recovery re-entry."""
    parts: list[str] = []
    for st in compiled_steps[:16]:
        sid = st.get("step_id")
        op = st.get("op")
        if op == "visual_click":
            tag = "input" if st.get("is_text_input") else "click"
            parts.append(f"{sid}.{tag}[{str(st.get('target_template') or 'element')[:44]}]")
        elif op == "type":
            parts.append(f"{sid}.type({str(st.get('text_template') or '')[:32]})")
        elif op == "press":
            parts.append(f"{sid}.press({st.get('key')})")
        elif op == "await_otp":
            parts.append(f"{sid}.await_otp(auto_type={bool(st.get('auto_type', True))})")
        elif op == "scroll":
            parts.append(f"{sid}.scroll({int(st.get('dy', 0))})")
    flow = " -> ".join(parts)
    return (
        f"SEMANTIC SOP ({site or 'generic'} :: {intent_sig[:90]}): {flow}. "
        "RECOVERY RULE: If an unexpected promo/cookie/A-B popup covers the next SOP target, "
        "dismiss ONLY the popup in 1 action so the zero-Token visual playbook can re-align and finish."
    )


def compile_playbook_from_run(
    site: str,
    goal: str,
    history: list[dict],
    step_images: dict[int, Image.Image] | None = None,
    *,
    viewport: tuple[int, int] = (1366, 768),
    version: int = 1,
    explicit_intent_sig: str | None = None,
    explicit_params: dict[str, Any] | None = None,
    dynamic_otps: list[str] | None = None,
) -> dict[str, Any] | None:
    """Compile a verified Canary/explorer run into Dual Artifacts: `SemanticSOP` + viewport-bucketed `VisualPlaybook`."""
    w, h = int(viewport[0]), int(viewport[1])
    vp_bucket = format_viewport_bucket((w, h))

    _, auto_sig, auto_params = extract_intent_and_params(site, goal)
    intent_sig = (explicit_intent_sig or auto_sig).strip()
    merged_params: dict[str, str] = {k: str(v) for k, v in auto_params.items() if v is not None}
    if explicit_params:
        for k, v in explicit_params.items():
            if v is not None and str(v) != "":
                merged_params[str(k)] = str(v)

    playbook_id = make_playbook_id(site, intent_sig, vp_bucket)
    # Prefer named slots over positional `{p0}` when both map the same concrete value!
    val_to_slot: dict[str, str] = {}
    for k, v in merged_params.items():
        if v and k.startswith("p") and k[1:].isdigit():
            val_to_slot[v] = "{" + k + "}"
    for k, v in merged_params.items():
        if v and not (k.startswith("p") and k[1:].isdigit()):
            val_to_slot[v] = "{" + k + "}"
    for otp_val in (dynamic_otps or []):
        if otp_val:
            val_to_slot[str(otp_val)] = "{__last_otp__}"

    step_images = step_images or {}
    compiled_steps: list[dict[str, Any]] = []
    for entry in history:
        act = entry.get("action") or {}
        out = entry.get("outcome") or {}
        kind = act.get("type")
        if kind in ("checkpoint", "reset", "wait", "stopped", "search", "fetch", "human_rescued"):
            continue
        if kind == "done":
            break
        # Skip failed/no-op steps so dead ends are pruned out of the compiled playbook!
        if kind in ("click", "press", "scroll", "await_otp") and not out.get("changed", True):
            continue

        step_no = int(entry.get("step", len(compiled_steps)))
        grounded = entry.get("grounded") or {}

        if kind == "click":
            box = normalize_box_01(grounded.get("box") or act.get("approx_box"))
            gx = grounded.get("x")
            gy = grounded.get("y")
            if box is None and gx is not None and gy is not None:
                cx01, cy01 = float(gx) / max(1, w), float(gy) / max(1, h)
                box = normalize_box_01({"left": cx01 - 0.025, "right": cx01 + 0.025,
                                        "top": cy01 - 0.025, "bottom": cy01 + 0.025})
            if box is None:
                # Unanchored coordinate click cannot be safely replayed -> abort compilation
                return None

            # Always center the Sobel edge template on `box`'s geometric center (not the Gaussian-jittered click point!)
            cx_px = (box["left"] + box["right"]) * 0.5 * w
            cy_px = (box["top"] + box["bottom"]) * 0.5 * h
            # Expand search ROI by +-95px horizontally and +-85px vertically to tolerate layout shifts
            mx, my = 95.0 / max(1, w), 85.0 / max(1, h)
            search_roi = normalize_box_01({
                "left": box["left"] - mx, "right": box["right"] + mx,
                "top": box["top"] - my, "bottom": box["bottom"] + my,
            })

            patch_b64 = None
            if step_no in step_images:
                patch_b64 = extract_edge_patch_b64(step_images[step_no], (cx_px, cy_px))

            target_txt = _templatize_text(str(act.get("target") or ""), val_to_slot)

            compiled_steps.append({
                "step_id": len(compiled_steps) + 1,
                "op": "visual_click",
                "target_template": target_txt,
                "is_text_input": bool(act.get("is_text_input")),
                "locator": {
                    "prior_box": box,
                    "search_roi": search_roi,
                    "edge_patch_b64": patch_b64,
                    "min_ncc_score": 0.78,
                },
            })

        elif kind == "type":
            txt = _templatize_text(str(act.get("text") or ""), val_to_slot)
            compiled_steps.append({
                "step_id": len(compiled_steps) + 1,
                "op": "type",
                "text_template": txt,
            })

        elif kind == "press":
            compiled_steps.append({
                "step_id": len(compiled_steps) + 1,
                "op": "press",
                "key": str(act.get("key") or "Enter"),
            })

        elif kind == "scroll":
            compiled_steps.append({
                "step_id": len(compiled_steps) + 1,
                "op": "scroll",
                "dy": float(act.get("dy", 400)),
            })

        elif kind == "await_otp":
            compiled_steps.append({
                "step_id": len(compiled_steps) + 1,
                "op": "await_otp",
                "sender_hint": str(act.get("sender_hint") or ""),
                "auto_type": bool(act.get("auto_type", True)),
            })
        else:
            # `run_code` or custom steps stay on planner path
            return None

    if not compiled_steps:
        return None

    norm_site = (site or "generic").strip().lower()
    semantic_sop = distill_semantic_sop(norm_site, intent_sig, compiled_steps)
    return {
        "playbook_id": playbook_id,
        "site": norm_site,
        "intent_sig": intent_sig,
        "viewport": [w, h],
        "viewport_bucket": vp_bucket,
        "semantic_sop": semantic_sop,
        "version": int(version),
        "steps": compiled_steps,
        "created_at": time.time(),
    }


def _render_template(tpl: str, params: dict[str, Any]) -> str:
    """Single-pass `{slot}` substitution (supports `{p0}` and named `{email}`, immune to cross-slot injection)."""
    if not tpl or not params:
        return tpl
    return _SLOT_RE.sub(lambda m: str(params[m.group(1)]) if m.group(1) in params else m.group(0), tpl)


class ReflexRunner:
    """Zero-Token pure-visual playbook executor with Partial-Step Re-entry & confidence circuit breakers."""

    def __init__(self, *, min_ncc_score: float = 0.78, should_stop=None):
        self.min_ncc_score = min_ncc_score
        self.should_stop = should_stop

    def _match_visual_click(
        self,
        img: Image.Image,
        st: dict[str, Any],
        params: dict[str, Any],
    ) -> tuple[dict[str, float] | None, str, float, str]:
        loc = st.get("locator") or {}
        roi = normalize_box_01(loc.get("search_roi") or loc.get("prior_box"))
        target_txt = _render_template(str(st.get("target_template") or ""), params)
        min_ncc = float(loc.get("min_ncc_score", self.min_ncc_score))

        # Anchor 1 (Fastest, 0 subprocesses, <4ms): Sobel Edge-ZNCC template matching
        # Only skip straight to OCR when target_template explicitly substituted a dynamic parameter slot!
        has_dynamic_target = "{" in str(st.get("target_template") or "")
        if not has_dynamic_target and loc.get("edge_patch_b64") and roi:
            score, center = match_edge_patch_ncc(img, loc["edge_patch_b64"], roi)
            if center is not None and score >= min_ncc:
                cx, cy = center
                pb = normalize_box_01(loc.get("prior_box")) or roi
                hw = max(0.012, (pb["right"] - pb["left"]) * 0.5)
                hh = max(0.012, (pb["bottom"] - pb["top"]) * 0.5)
                hit_box = normalize_box_01({
                    "left": cx / img.width - hw,
                    "right": cx / img.width + hw,
                    "top": cy / img.height - hh,
                    "bottom": cy / img.height + hh,
                })
                return hit_box, "reflex_edge_ncc", score, target_txt

        # Anchor 2: Local ROI OCR snap (handles dynamic text labels & theme/icon redesigns)
        snapped = local_ocr_snap(img, roi, target_txt)
        if snapped:
            return snapped, "reflex_roi_ocr", 0.92, target_txt

        if has_dynamic_target and loc.get("edge_patch_b64") and roi:
            score, center = match_edge_patch_ncc(img, loc["edge_patch_b64"], roi)
            if center is not None and score >= min_ncc:
                cx, cy = center
                pb = normalize_box_01(loc.get("prior_box")) or roi
                hw = max(0.012, (pb["right"] - pb["left"]) * 0.5)
                hh = max(0.012, (pb["bottom"] - pb["top"]) * 0.5)
                hit_box = normalize_box_01({
                    "left": cx / img.width - hw,
                    "right": cx / img.width + hw,
                    "top": cy / img.height - hh,
                    "bottom": cy / img.height + hh,
                })
                return hit_box, "reflex_edge_ncc", score, target_txt

        return None, "", 0.0, target_txt

    def find_reentry_step(
        self,
        desk: Any,
        playbook: dict[str, Any],
        params: dict[str, Any],
        *,
        from_step: int,
    ) -> int | None:
        """Scan `steps[from_step:]` after a popup dismissal to re-enter zero-Token execution immediately!"""
        img = desk.get_pil_image() if hasattr(desk, "get_pil_image") else None
        if img is None:
            return None
        safe, _ = check_risk_sentinel(desk, img)
        if not safe:
            return None
        steps = playbook.get("steps") or []
        start = max(0, int(from_step))
        for idx in range(start, len(steps)):
            st = steps[idx]
            op = st.get("op")
            if op == "visual_click":
                hit_box, _, _, _ = self._match_visual_click(img, st, params)
                if hit_box is not None:
                    return idx
            elif op in ("type", "await_otp", "file_dialog_pick"):
                # Never leapfrog over an unexecuted input/OTP step to a downstream submit button on the same form!
                break
        return None

    def run(
        self,
        desk: Any,
        playbook: dict[str, Any],
        params: dict[str, Any],
        *,
        start_step: int = 0,
        step_offset: int = 0,
        media_dir: str = "/workspace/media",
        mailbox_fetcher: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    ) -> tuple[str, list[dict], dict[str, Any]]:
        """Execute `playbook` steps locally from `start_step` with 0 LLM calls.

        Returns `(status, executed_history, meta)`:
          - `status == "done"`: remaining playbook succeeded with 0 planning Tokens!
          - `status == "handoff"`: sentinel or anchor mismatch at step `k`; caller seamlessly hands off
            `executed_history` to `DeepSeekPlanner` (`SemanticSOP`) and can re-enter via `find_reentry_step`.
          - `status == "stopped"`: operator stop switch triggered.
        """
        steps = playbook.get("steps") or []
        runtime_params: dict[str, Any] = dict(params or {})
        history: list[dict] = []
        clipboard_history: list[str] = []
        t_start = time.time()

        for idx in range(max(0, int(start_step)), len(steps)):
            st = steps[idx]
            if self.should_stop is not None and self.should_stop():
                return "stopped", history, {"stopped_at": idx, "clipboard_history": clipboard_history}

            img = desk.get_pil_image() if hasattr(desk, "get_pil_image") else None
            if img is None:
                return "handoff", history, {"handoff_step": idx, "reason": "no_pil_frame", "clipboard_history": clipboard_history}

            safe, sentinel_reason = check_risk_sentinel(desk, img)
            if not safe:
                return "handoff", history, {"handoff_step": idx, "reason": sentinel_reason, "clipboard_history": clipboard_history}

            op = st.get("op")
            base_seq = desk.capture_change_seq() if hasattr(desk, "capture_change_seq") else None
            prev_clip = desk.read_clipboard() if hasattr(desk, "read_clipboard") else ""

            if op == "visual_click":
                hit_box, match_source, match_conf, target_txt = self._match_visual_click(img, st, runtime_params)
                # HARD CIRCUIT BREAKER: never click blind fixed coordinates if both anchors miss!
                if hit_box is None:
                    return "handoff", history, {
                        "handoff_step": idx,
                        "reason": f"visual_anchor_miss:{target_txt[:50]}",
                        "clipboard_history": clipboard_history,
                    }

                is_input = bool(st.get("is_text_input"))
                if not is_input and hasattr(desk, "expect_visual_jump"):
                    desk.expect_visual_jump(0.8)
                px, py = desk.click_box(hit_box)
                if (
                    is_input
                    and getattr(desk, "cursor_focus_verify", False)
                    and hasattr(desk, "cursor_shape")
                    and (base_seq is None or desk.capture_change_seq() == base_seq)
                    and desk.cursor_shape() not in ("ibeam", "wait", "")
                ):
                    cx_px = (hit_box["left"] + hit_box["right"]) * 0.5 * desk.width
                    cy_px = (hit_box["top"] + hit_box["bottom"]) * 0.5 * desk.height
                    px = max(2.0, min(desk.width - 3.0, cx_px + 6.0))
                    py = max(2.0, min(desk.height - 3.0, cy_px))
                    desk.click(px, py)
                _, changed, waited = desk.wait_for_change(
                    since=base_seq,
                    fast_focus=is_input,
                    timeout=4.5,
                )
                out_dict: dict[str, Any] = {"changed": changed, "wait_s": round(waited, 2), "reflex": True}
                if hasattr(desk, "read_clipboard"):
                    cur_clip = desk.read_clipboard()
                    if cur_clip and cur_clip != prev_clip:
                        clean_clip = cur_clip.strip()[:500]
                        clipboard_history.append(clean_clip)
                        out_dict["clipboard"] = clean_clip
                        changed = True
                        out_dict["changed"] = True
                history.append({
                    "step": step_offset + len(history),
                    "action": {"type": "click", "target": target_txt, "is_text_input": is_input, "reflex": True},
                    "grounded": {"box": hit_box, "x": round(px, 1), "y": round(py, 1),
                                 "confidence": match_conf, "source": match_source},
                    "outcome": out_dict,
                })
                if not changed and not is_input:
                    return "handoff", history, {
                        "handoff_step": idx + 1,
                        "reason": "post_click_no_change",
                        "clipboard_history": clipboard_history,
                    }

            elif op == "type":
                txt = _render_template(str(st.get("text_template") or ""), runtime_params)
                desk.type_text(txt)
                _, changed, waited = desk.wait_for_change(since=base_seq, fast_focus=True, timeout=0.6)
                history.append({
                    "step": step_offset + len(history),
                    "action": {"type": "type", "text": txt, "reflex": True},
                    "outcome": {"changed": changed, "wait_s": round(waited, 2), "reflex": True},
                })

            elif op == "press":
                key = str(st.get("key") or "Enter")
                is_copy_chord = "c" in key.lower() and ("ctrl" in key.lower() or "control" in key.lower())
                if key.lower() in ("enter", "return") and hasattr(desk, "expect_visual_jump"):
                    desk.expect_visual_jump(1.0)
                desk.press(key)
                _, changed, waited = desk.wait_for_change(since=base_seq, fast_focus=is_copy_chord, timeout=4.5)
                out_p: dict[str, Any] = {"changed": changed, "wait_s": round(waited, 2), "reflex": True}
                if hasattr(desk, "read_clipboard"):
                    cur_clip = desk.read_clipboard()
                    if cur_clip and cur_clip != prev_clip:
                        clean_clip = cur_clip.strip()[:500]
                        clipboard_history.append(clean_clip)
                        out_p["clipboard"] = clean_clip
                        changed = True
                        out_p["changed"] = True
                history.append({
                    "step": step_offset + len(history),
                    "action": {"type": "press", "key": key, "reflex": True},
                    "outcome": out_p,
                })
                if not changed and key.lower() not in ("tab", "escape", "esc"):
                    return "handoff", history, {
                        "handoff_step": idx + 1,
                        "reason": f"post_press_no_change:{key}",
                        "clipboard_history": clipboard_history,
                    }

            elif op == "scroll":
                dy = float(st.get("dy", 400))
                desk.scroll(dy)
                _, changed, waited = desk.wait_for_change(since=base_seq, timeout=2.0)
                history.append({
                    "step": step_offset + len(history),
                    "action": {"type": "scroll", "dy": dy, "reflex": True},
                    "outcome": {"changed": changed, "wait_s": round(waited, 2), "reflex": True},
                })

            elif op == "await_otp":
                if mailbox_fetcher is None:
                    return "handoff", history, {
                        "handoff_step": idx,
                        "reason": "no_mailbox_fetcher",
                        "clipboard_history": clipboard_history,
                    }
                otp_res = mailbox_fetcher({
                    "sender_hint": str(st.get("sender_hint") or ""),
                    "params": runtime_params,
                })
                if not otp_res.get("ok"):
                    return "handoff", history, {
                        "handoff_step": idx,
                        "reason": f"reflex_otp_miss:{otp_res.get('error')}",
                        "clipboard_history": clipboard_history,
                    }
                otp_code = otp_res.get("otp_code")
                auto_t = bool(st.get("auto_type", True))
                if otp_code:
                    runtime_params["__last_otp__"] = str(otp_code)
                    if auto_t:
                        desk.type_text(str(otp_code))
                        desk.wait_for_change(since=base_seq, fast_focus=True, timeout=0.6)
                history.append({
                    "step": step_offset + len(history),
                    "action": {"type": "await_otp", "sender_hint": st.get("sender_hint", ""), "auto_type": auto_t, "reflex": True},
                    "outcome": {
                        "changed": True,
                        "otp_filled": bool(otp_code and auto_t),
                        "verify_url": otp_res.get("verify_url"),
                        "reflex": True,
                    },
                })

            elif op == "file_dialog_pick":
                fname = _render_template(str(st.get("media_slot") or ""), runtime_params)
                full_path = f"{media_dir.rstrip('/')}/{fname.lstrip('/')}"
                desk.press("ctrl+l")
                time.sleep(0.18)
                desk.type_text(full_path)
                desk.press("Enter")
                _, changed, waited = desk.wait_for_change(since=base_seq, timeout=3.5)
                history.append({
                    "step": step_offset + len(history),
                    "action": {"type": "file_dialog_pick", "path": full_path, "reflex": True},
                    "outcome": {"changed": changed, "wait_s": round(waited, 2), "reflex": True},
                })

        # Final post-execution sentinel check so newly triggered CAPTCHA/login modals hand off cleanly
        final_img = desk.get_pil_image() if hasattr(desk, "get_pil_image") else None
        if final_img is not None:
            safe_end, end_reason = check_risk_sentinel(desk, final_img)
            if not safe_end:
                return "handoff", history, {
                    "handoff_step": len(steps),
                    "reason": f"post_run_{end_reason}",
                    "clipboard_history": clipboard_history,
                }

        return "done", history, {
            "playbook_id": playbook.get("playbook_id"),
            "reflex_steps": len(history),
            "elapsed_s": round(time.time() - t_start, 2),
            "clipboard_history": clipboard_history,
        }


def feed_unchanged_fast_check(
    img: Image.Image,
    previous_feed_dhash: str | None,
    *,
    max_hamming: int = 3,
) -> tuple[bool, str]:
    """2-second 0-Token early exit for `pulse_24x7` monitoring when the feed top has no new posts."""
    w, h = img.size
    # Central feed column (excludes top navbar clock & right sidebar ads)
    feed_box = (int(w * 0.16), int(h * 0.14), int(w * 0.74), int(h * 0.86))
    cur_hash = dhash_bytes(img, box=feed_box)
    if previous_feed_dhash and hamming_distance_hex(previous_feed_dhash, cur_hash) <= max_hamming:
        return True, cur_hash
    return False, cur_hash


class ReflexSurfer:
    """Zero-Token Markov human-browsing state machine for `pulse_24x7` account warm-up."""

    def __init__(self, *, seed: int | None = None):
        self.rng = random.Random(seed)

    def surf_pulse(self, desk: Any, *, steps: int = 6, should_stop=None) -> tuple[str, list[dict]]:
        history: list[dict] = []
        for s_idx in range(max(1, min(20, steps))):
            if should_stop is not None and should_stop():
                return "stopped", history
            img = desk.get_pil_image() if hasattr(desk, "get_pil_image") else None
            if img is not None:
                safe, reason = check_risk_sentinel(desk, img)
                if not safe:
                    return "blocked", history

            roll = self.rng.random()
            if roll < 0.72:
                dy = round(self.rng.uniform(260, 640))
            elif roll < 0.88:
                dy = -round(self.rng.uniform(140, 320))
            else:
                # Idle reading pause with subtle pointer drift
                tx = desk.width * self.rng.uniform(0.28, 0.72)
                ty = desk.height * self.rng.uniform(0.25, 0.75)
                desk.move_to(tx, ty)
                time.sleep(self.rng.uniform(0.45, 1.35))
                history.append({"step": s_idx, "action": {"type": "read_pause"}, "outcome": {"reflex": True}})
                continue

            desk.scroll(dy)
            time.sleep(self.rng.uniform(0.35, 1.15))
            history.append({"step": s_idx, "action": {"type": "scroll", "dy": dy, "reflex": True},
                            "outcome": {"changed": True, "reflex": True}})
        return "done", history
