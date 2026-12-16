"""VSCR 100x Engine: Visual Playbook Explorer-Compiler, Zero-Token Reflex Runner, and Hot-Handoff Healer.

Zero DOM, zero CDP. Compiles first successful visual run into parameterized visual locators
(local ROI OCR + zero-mean normalized cross-correlation Sobel edge patches + X11 window assertions)
so accounts 2..1000 execute in 0 planning LLM calls and hot-handoff to DeepSeek only on UI drift.
"""
from __future__ import annotations

import base64
import hashlib
import math
import random
import re
import time
from typing import Any

from PIL import Image, ImageFilter

from .grounding import local_ocr_snap, normalize_box_01
from .pixels import dhash_bytes, hamming_distance_hex

_QUOTE_PARAM_RE = re.compile(r"(['\"`])([^'\"`]{1,120})\1")
_SLOT_RE = re.compile(r"\{(p\d+)\}")
_RISK_TITLE_RE = re.compile(
    r"(just a moment|attention required|verify you are human|security check|captcha|"
    r"challenge|access denied|安全验证|验证码|扫码登录|账号异常)",
    re.IGNORECASE,
)

PATCH_W = 36
PATCH_H = 36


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
    norm_site = (site or "generic").strip().lower()
    digest = hashlib.sha1(f"{norm_site}||{norm_sig}".encode("utf-8")).hexdigest()[:16]
    playbook_id = f"pb_{re.sub(r'[^a-z0-9]+', '_', norm_site).strip('_') or 'any'}_{digest}"
    return playbook_id, norm_sig, params


def _edge_array(img: Image.Image) -> tuple[int, int, bytes]:
    """Border-artifact-free gradient magnitude map (avoids PIL FIND_EDGES painting 255 on crop borders)."""
    gray = img.convert("L")
    w, h = gray.size
    px = gray.tobytes()
    out = bytearray(w * h)
    for y in range(h):
        y_up = max(0, y - 1) * w
        y_dn = min(h - 1, y + 1) * w
        row = y * w
        for x in range(w):
            x_lt = max(0, x - 1)
            x_rt = min(w - 1, x + 1)
            gx = abs(px[row + x_rt] - px[row + x_lt])
            gy = abs(px[y_dn + x] - px[y_up + x])
            out[row + x] = min(255, gx + gy)
    return w, h, bytes(out)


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
    """Two-stage coarse-to-fine Zero-Mean Normalized Cross-Correlation over Sobel edges in `search_roi_01`.

    Immune to light/dark background inversion and layout drift up to the ROI margin (~+-90px).
    Returns `(best_ncc_score, (screen_x, screen_y))`.
    """
    try:
        tpl_raw = base64.b64decode(edge_patch_b64)
    except Exception:  # noqa: BLE001
        return 0.0, None
    if len(tpl_raw) != patch_w * patch_h:
        return 0.0, None

    t_mean = sum(tpl_raw) / len(tpl_raw)
    tpl_zero = [v - t_mean for v in tpl_raw]
    tpl_norm = math.sqrt(sum(z * z for z in tpl_zero))
    if tpl_norm <= 1e-6:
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
    max_ox = rw - patch_w
    max_oy = rh - patch_h

    # Coarse stride (5px) -> fine stride (1px) around peak (~12ms in pure Python!)
    best_score = -1.0
    best_ox, best_oy = 0, 0
    for oy in range(0, max_oy + 1, 5):
        for ox in range(0, max_ox + 1, 5):
            sc = _zncc_at(roi_edges, rw, ox, oy, tpl_zero, tpl_norm, patch_w, patch_h)
            if sc > best_score:
                best_score = sc
                best_ox, best_oy = ox, oy

    f_x0 = max(0, best_ox - 5)
    f_x1 = min(max_ox, best_ox + 5)
    f_y0 = max(0, best_oy - 5)
    f_y1 = min(max_oy, best_oy + 5)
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
    """Replace concrete parameter values with `{pN}` slots longest-first in a single pass."""
    if not text or not val_to_slot:
        return text
    ordered = sorted(val_to_slot.keys(), key=len, reverse=True)
    pattern = re.compile("|".join(re.escape(v) for v in ordered))
    return pattern.sub(lambda m: val_to_slot[m.group(0)], text)


def compile_playbook_from_run(
    site: str,
    goal: str,
    history: list[dict],
    step_images: dict[int, Image.Image] | None = None,
    *,
    viewport: tuple[int, int] = (1366, 768),
    version: int = 1,
) -> dict[str, Any] | None:
    """Compile a verified explorer run into a reusable parameterized `VisualPlaybook`."""
    playbook_id, intent_sig, params = extract_intent_and_params(site, goal)
    val_to_slot = {v: "{" + k + "}" for k, v in params.items() if v}
    w, h = viewport
    step_images = step_images or {}

    compiled_steps: list[dict[str, Any]] = []
    for entry in history:
        act = entry.get("action") or {}
        out = entry.get("outcome") or {}
        kind = act.get("type")
        if kind in ("checkpoint", "reset", "wait", "stopped", "search", "fetch"):
            continue
        if kind == "done":
            break
        # Skip failed/no-op steps so dead ends are pruned out of the compiled playbook!
        if kind in ("click", "press", "scroll") and not out.get("changed", True):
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
        else:
            # `run_code` or custom steps stay on planner path
            return None

    if not compiled_steps:
        return None

    return {
        "playbook_id": playbook_id,
        "site": (site or "generic").strip().lower(),
        "intent_sig": intent_sig,
        "viewport": [int(w), int(h)],
        "version": int(version),
        "steps": compiled_steps,
        "created_at": time.time(),
    }


def _render_template(tpl: str, params: dict[str, str]) -> str:
    """Single-pass `{pN}` substitution (immune to cross-slot injection when values contain `{pM}`)."""
    if not tpl or not params:
        return tpl
    return _SLOT_RE.sub(lambda m: str(params[m.group(1)]) if m.group(1) in params else m.group(0), tpl)


class ReflexRunner:
    """Zero-Token pure-visual playbook executor with strict confidence circuit breakers."""

    def __init__(self, *, min_ncc_score: float = 0.78, should_stop=None):
        self.min_ncc_score = min_ncc_score
        self.should_stop = should_stop

    def run(
        self,
        desk: Any,
        playbook: dict[str, Any],
        params: dict[str, str],
        *,
        media_dir: str = "/workspace/media",
    ) -> tuple[str, list[dict], dict[str, Any]]:
        """Execute `playbook` steps locally with 0 LLM calls.

        Returns `(status, executed_history, meta)`:
          - `status == "done"`: entire playbook succeeded with 0 planning Tokens!
          - `status == "handoff"`: sentinel or anchor mismatch at step `k`; caller seamlessly hands off
            `executed_history` to `DeepSeekPlanner` from the live screen without losing progress.
          - `status == "stopped"`: operator stop switch triggered.
        """
        steps = playbook.get("steps") or []
        history: list[dict] = []
        clipboard_history: list[str] = []
        t_start = time.time()

        for idx, st in enumerate(steps):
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
                loc = st.get("locator") or {}
                roi = normalize_box_01(loc.get("search_roi") or loc.get("prior_box"))
                target_txt = _render_template(str(st.get("target_template") or ""), params)
                min_ncc = float(loc.get("min_ncc_score", self.min_ncc_score))

                hit_box = None
                match_source = ""
                match_conf = 0.0

                # Anchor 1: Local ROI OCR snap (~15ms)
                snapped = local_ocr_snap(img, roi, target_txt)
                if snapped:
                    hit_box = snapped
                    match_source = "reflex_roi_ocr"
                    match_conf = 0.92

                # Anchor 2: Sobel Edge-NCC template matching (~12ms)
                if hit_box is None and loc.get("edge_patch_b64") and roi:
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
                        match_source = "reflex_edge_ncc"
                        match_conf = score

                # HARD CIRCUIT BREAKER: never click blind fixed coordinates if both anchors miss!
                if hit_box is None:
                    return "handoff", history, {
                        "handoff_step": idx,
                        "reason": f"visual_anchor_miss:{target_txt[:50]}",
                    }

                if not st.get("is_text_input") and hasattr(desk, "expect_visual_jump"):
                    desk.expect_visual_jump(0.8)
                px, py = desk.click_box(hit_box)
                _, changed, waited = desk.wait_for_change(
                    since=base_seq,
                    fast_focus=bool(st.get("is_text_input")),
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
                    "step": len(history),
                    "action": {"type": "click", "target": target_txt, "reflex": True},
                    "grounded": {"box": hit_box, "x": round(px, 1), "y": round(py, 1),
                                 "confidence": match_conf, "source": match_source},
                    "outcome": out_dict,
                })
                if not changed and not st.get("is_text_input"):
                    return "handoff", history, {
                        "handoff_step": idx + 1,
                        "reason": "post_click_no_change",
                        "clipboard_history": clipboard_history,
                    }

            elif op == "type":
                txt = _render_template(str(st.get("text_template") or ""), params)
                desk.type_text(txt)
                _, changed, waited = desk.wait_for_change(since=base_seq, fast_focus=True, timeout=0.6)
                history.append({
                    "step": len(history),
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
                    "step": len(history),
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
                    "step": len(history),
                    "action": {"type": "scroll", "dy": dy, "reflex": True},
                    "outcome": {"changed": changed, "wait_s": round(waited, 2), "reflex": True},
                })

            elif op == "file_dialog_pick":
                fname = _render_template(str(st.get("media_slot") or ""), params)
                full_path = f"{media_dir.rstrip('/')}/{fname.lstrip('/')}"
                desk.press("ctrl+l")
                time.sleep(0.18)
                desk.type_text(full_path)
                desk.press("Enter")
                _, changed, waited = desk.wait_for_change(since=base_seq, timeout=3.5)
                history.append({
                    "step": len(history),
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
