"""Three-Ring Software Full-Duplex Orchestrator + VSCR Zero-Token Playbook Router.

Rings:
  0. VSCR Reflex Ring (0 planning Tokens): executes compiled `VisualPlaybook` locally via ROI OCR +
     Sobel Edge-NCC; hot-hands off seamlessly to Ring 1/2 on UI drift or sentinel trigger.
  1. Spindle Ring (120ms local raw BGRA diff): variance-masked settle, 300ms fast input-focus pass,
     <200ms mid-batch modal/human-pointer abort, and X11 clipboard capture.
  2. Fast Brain (`DeepSeekPlanner`, Append-Only >95% KV cache): merged `screen_state` + `approx_box`
     + batched/streamed actions + local OCR snap / 3x reticle Crop-and-Zoom (optional JEV plugin).
  3. Slow Strategist (`effort="high"`): invoked ONLY on genuine stuck/loop streaks to repair Task Sheet.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import time
from io import BytesIO
from pathlib import Path
from typing import Any, Callable

from PIL import Image, ImageChops

from . import grounding as _grounding_mod
from .candidates import ocr_text_for_verification
from .desktop import Desktop, sample_box_point
from .grounding import (
    check_destructive_click_veto,
    create_grounder,
    is_borderless_social_composer_hint,
    is_dense_option_target,
    local_box_cache_key,
    normalize_box_01,
    probe_ibeam_input_focus,
    tighten_dense_option_box,
    tighten_text_input_box,
    verify_result_evidence,
)
from .media_router import (
    CN_WALLED_GARDEN_SITES,
    GLOBAL_API_CAPABLE_SITES,
    classify_creator_manage_ocr,
    normalize_site_domain,
    plan_verification_schedule,
)

_SOCIAL_TELEMETRY_SITES: frozenset[str] = (
    CN_WALLED_GARDEN_SITES
    | GLOBAL_API_CAPABLE_SITES
    | frozenset({"reddit.com", "linux.do", "threads.net", "bsky.app"})
)
from .planner_deepseek import compact_step_line, extract_planned_actions
from .pixels import (
    dhash_bytes,
    diff_crop_pair_jpeg,
    hamming_distance_hex,
    montage_jpeg,
    overlay_click_reticle_jpeg,
    prepare_planner_jpeg,
    render_native_zoom_crop,
    shrink_png,
    wait_for_change,
)
from .playbook import (
    ReflexRunner,
    check_risk_sentinel,
    cleanup_batch_pick_dir,
    compile_playbook_from_run,
    extract_intent_and_params,
    format_viewport_bucket,
    pick_files_in_gtk_dialog,
    wait_until_target_ready,
)
from .profiles import BLOCKED_DOWNLOAD_EXTENSIONS, quarantine_dangerous_downloads
from .site_packs import SitePackRegistry
from .skills import (
    PUBLIC_REFLEX_TENANT,
    _run_crop_ocr,
    format_site_atlas_block,
    inspect_post_action_banners,
    inspect_session_health,
    is_duplicate_reply_3gram,
    shuffle_commutative_input_pairs,
)
from .tasks import canonical_interaction_target_key
from .tasksheet import advance as sheet_advance
from .tasksheet import current_checkpoint, new_sheet

STATE_CRITERIA = {
    "normal": "an ordinary usable page or application",
    "login_form": "an ordinary username/password sign-in form that the task may ask the agent to fill in",
    "captcha_or_login": "a CAPTCHA, human-verification challenge, two-factor prompt, or security/blocked screen",
    "error": "an error page, access denied page, or browser crash/error",
}

_INPUT_HINT_RE = re.compile(
    r"(input|field|textbox|textarea|search|email|username|password|title|comment|reply|placeholder|"
    r"输入框|搜索框|邮箱|密码|标题|正文|评论)",
    re.IGNORECASE,
)


def count_spatial_hotspot_clicks(
    recent_clicks: list[tuple[int, float, float]],
    step_no: int,
    xy: tuple[float, float],
    *,
    radius_px: float = 68.0,
    window_steps: int = 6,
) -> int:
    """Count recent clicks within `radius_px` over the last `window_steps` (catches sticky-ad/hover loops)."""
    px, py = float(xy[0]), float(xy[1])
    hits = 0
    for s_idx, qx, qy in recent_clicks:
        if 0 <= (step_no - int(s_idx)) <= window_steps and math.hypot(px - qx, py - qy) <= radius_px:
            hits += 1
    return hits


def detect_semantic_pingpong(
    recent_clicks: list[tuple[int, float, float]],
    step_no: int,
    xy: tuple[float, float],
    *,
    cluster_radius_px: float = 48.0,
    window_steps: int = 8,
    min_clusters: int = 2,
    min_hits_per_cluster: int = 2,
) -> bool:
    """Detect same-page `A <-> B` button ping-pong loops across distant screen coordinates.

    Catches patterns like `Add to cart <-> Top-nav Cart <-> Close Ad <-> Top-nav Cart <-> Add to cart`
    where each click triggers hover/overlay `changed=True` at locations >300px apart (evading single-spot
    `count_spatial_hotspot_clicks` and consecutive `repeat_streak`). Only returns True when >=2 distinct
    spatial clusters each have >=2 clicks within `window_steps` AND the latest click `xy` belongs to one
    of those repeated clusters (so a fresh escape click on a modal CTA immediately clears the warning).
    """
    clusters: list[list[float]] = []  # [mean_x, mean_y, count]
    for s_idx, qx, qy in recent_clicks:
        if not (0 <= (step_no - int(s_idx)) <= window_steps):
            continue
        fx, fy = float(qx), float(qy)
        placed = False
        for c in clusters:
            if math.hypot(fx - c[0], fy - c[1]) <= cluster_radius_px:
                n_old = c[2]
                c[0] = (c[0] * n_old + fx) / (n_old + 1.0)
                c[1] = (c[1] * n_old + fy) / (n_old + 1.0)
                c[2] = n_old + 1.0
                placed = True
                break
        if not placed:
            clusters.append([fx, fy, 1.0])

    repeated = [c for c in clusters if int(c[2]) >= min_hits_per_cluster]
    if len(repeated) < min_clusters:
        return False
    px, py = float(xy[0]), float(xy[1])
    return any(math.hypot(px - c[0], py - c[1]) <= cluster_radius_px for c in repeated)


def detect_typing_visual_effect(
    before_pil: Image.Image | None,
    after_pil: Image.Image | None,
    *,
    roi: tuple[float, float, float, float] | None = None,
    pixel_delta_threshold: int = 18,
    min_changed_pixels: int = 16,
    clear_first: bool = False,
) -> dict[str, Any]:
    """Native-resolution pixel verification for `type` actions (catches unfocused blind typing in <1ms).

    Sparse 64x40 capture grids can miss short 8-char text inside a 34px-tall `<input>`, while
    `fast_focus=True` blindly forces `changed=True` even when typing lands on an unfocused page.
    Comparing native luma pixels via C-speed `ImageChops.difference` + `.histogram()` catches both
    unfocused blind typing (0 visible glyphs) and accidental whole-page `Ctrl+A` selection floods,
    while tolerating background autoplay video outside `roi` when genuine glyphs appear inside `roi`.
    """
    if before_pil is None or after_pil is None:
        return {"typed_visible": True, "roi_changed_px": 0, "whole_page_selected": False}
    try:
        im_a = before_pil.convert("L")
        im_b = after_pil.convert("L")
        if im_a.size != im_b.size:
            im_b = im_b.resize(im_a.size, Image.Resampling.BILINEAR)
        w, h = im_a.size
        if w <= 0 or h <= 0:
            return {"typed_visible": True, "roi_changed_px": 0, "whole_page_selected": False}
        diff_full = ImageChops.difference(im_a, im_b)
        full_hist = diff_full.histogram()
        full_changed_px = sum(full_hist[pixel_delta_threshold + 1:])
        full_changed_ratio = full_changed_px / float(max(1, w * h))
        whole_page_selected = full_changed_ratio >= 0.20

        if roi is not None:
            l, t, r, b = roi
            if max(abs(l), abs(t), abs(r), abs(b)) > 1.5:
                l, t, r, b = l / 1000.0, t / 1000.0, r / 1000.0, b / 1000.0
            x0 = max(0, int(l * w) - 48)
            y0 = max(0, int(t * h) - 32)
            x1 = min(w, int(r * w) + 48)
            y1 = min(h, int(b * h) + 32)
            if x1 - x0 >= 16 and y1 - y0 >= 12:
                roi_hist = diff_full.crop((x0, y0, x1, y1)).histogram()
                roi_changed_px = sum(roi_hist[pixel_delta_threshold + 1:])
                ix0 = max(0, int(l * w))
                iy0 = max(0, int(t * h))
                ix1 = min(w, int(r * w))
                iy1 = min(h, int(b * h))
                if ix1 - ix0 >= 8 and iy1 - iy0 >= 8:
                    inner_hist = diff_full.crop((ix0, iy0, ix1, iy1)).histogram()
                    inner_changed_px = sum(inner_hist[pixel_delta_threshold + 1:])
                    inner_changed_ratio = inner_changed_px / float(max(1, (ix1 - ix0) * (iy1 - iy0)))
                else:
                    inner_changed_ratio = roi_changed_px / float(max(1, (x1 - x0) * (y1 - y0)))
                eff_whole_page_selected = whole_page_selected
                # Background autoplay video can flip >=20% of the viewport outside the input box.
                # When `clear_first` was NOT requested and sparse typed glyphs appeared inside `roi`
                # (NOT a solid Ctrl+A highlight flooding the ROI itself), do not falsely mark blind typing!
                if (
                    not clear_first
                    and roi_changed_px >= min_changed_pixels
                    and inner_changed_ratio < 0.55
                ):
                    eff_whole_page_selected = False
                return {
                    "typed_visible": (roi_changed_px >= min_changed_pixels) and not eff_whole_page_selected,
                    "roi_changed_px": int(roi_changed_px),
                    "whole_page_selected": eff_whole_page_selected,
                }
        return {
            "typed_visible": (full_changed_px >= min_changed_pixels) and not whole_page_selected,
            "roi_changed_px": int(full_changed_px),
            "whole_page_selected": whole_page_selected,
        }
    except Exception:  # noqa: BLE001
        return {"typed_visible": True, "roi_changed_px": 0, "whole_page_selected": False}


def detect_planning_window_drift(
    pre_pil: Image.Image | None,
    post_pil: Image.Image | None,
    *,
    abrupt_overlay: bool = False,
    human_moved: bool = False,
    dhash_threshold: int = 14,
) -> dict[str, Any]:
    """0-Token Planning-Window Drift Gate (`expectedFrameGen` equivalent).

    Checks whether the live screen mutated materially (abrupt popup/modal, human pointer override,
    or major layout/page transition `dHash >= dhash_threshold`) while the planner HTTP call was in flight,
    intercepting stale-coordinate blind clicks before touching XTEST.
    """
    if human_moved:
        return {"drifted": True, "reason": "human_pointer_moved", "hamming": 0}
    if abrupt_overlay:
        return {"drifted": True, "reason": "abrupt_modal_overlay", "hamming": 0}
    if pre_pil is None or post_pil is None:
        return {"drifted": False, "reason": "", "hamming": 0}
    h_dist = hamming_distance_hex(dhash_bytes(pre_pil), dhash_bytes(post_pil))
    if h_dist >= int(dhash_threshold):
        return {"drifted": True, "reason": f"scene_dhash_shift:{h_dist}", "hamming": h_dist}
    return {"drifted": False, "reason": "", "hamming": h_dist}


_PHYSICAL_ACTION_KINDS = frozenset({
    "click", "double_click", "right_click", "hover", "drag",
    "type", "type_secret", "type_totp", "press", "scroll",
    "file_dialog_pick", "run_code", "call_skill",
})


def sanitize_window_class(raw: Any) -> str:
    """Strictly sanitize X11 `WM_CLASS` identifiers (Biba-safe: zero untrusted web page titles)."""
    cleaned = re.sub(r"[^A-Za-z0-9_.\-]", "", str(raw or "").strip())
    return cleaned[:32]


def diff_new_window_classes(
    before_wins: list[dict] | None,
    after_wins: list[dict] | None,
    *,
    limit: int = 3,
) -> list[str]:
    """Return deduplicated Biba-sanitized `WM_CLASS` names for newly opened visible X11 windows."""
    if not after_wins:
        return []
    before_ids = {
        w.get("id") for w in (before_wins or [])
        if isinstance(w, dict) and w.get("id") is not None
    }
    before_cls_counts: dict[str, int] = {}
    for w in (before_wins or []):
        if not isinstance(w, dict):
            continue
        cls = sanitize_window_class(w.get("class") or w.get("instance"))
        if cls:
            before_cls_counts[cls] = before_cls_counts.get(cls, 0) + 1

    seen_after_counts: dict[str, int] = {}
    added: list[str] = []
    added_set: set[str] = set()
    for w in after_wins:
        if not isinstance(w, dict):
            continue
        cls = sanitize_window_class(w.get("class") or w.get("instance"))
        if not cls:
            continue
        wid = w.get("id")
        is_new = False
        if wid is not None and before_ids:
            is_new = wid not in before_ids
        else:
            seen_after_counts[cls] = seen_after_counts.get(cls, 0) + 1
            is_new = seen_after_counts[cls] > before_cls_counts.get(cls, 0)
        if is_new and cls not in added_set:
            added_set.add(cls)
            added.append(cls)
            if len(added) >= max(1, int(limit)):
                break
    return added


def choose_nochange_timeout(
    kind: str,
    change_timeout: float,
    *,
    no_change_streak: int = 0,
) -> float | None:
    """Return safe early-exit wait cap strictly for local non-navigating gestures (`hover`, `scroll`).

    Clicks (`click`/`double_click`/`right_click`) MUST receive the full `change_timeout` (e.g. 5.5s)
    because server-side checkout/login navigations routinely exceed 2.8s before the first painted frame
    (verified by 30-run Linux A/B #24 where 20/21 early-exit checkout clicks had actually navigated).
    """
    del no_change_streak
    ct = max(0.05, float(change_timeout))
    if kind == "hover":
        return min(ct, 0.9)
    if kind == "scroll":
        return min(ct, 1.2)
    return None


def history_from_steps(steps: list[dict], limit: int = 24) -> list[dict]:
    """Rebuild append-only planner history from persisted steps on assignment resume."""
    out: list[dict] = []
    for st in steps[:limit]:
        try:
            action = st.get("action")
            if isinstance(action, str):
                action = json.loads(action)
            outcome = st.get("outcome")
            if isinstance(outcome, str) and outcome:
                outcome = json.loads(outcome)
            else:
                outcome = outcome or {}
        except (ValueError, TypeError):
            continue
        out.append({"step": st.get("step_no"), "action": action, "outcome": outcome, "resumed": True})
    return out


def _center(box: dict, w: int, h: int) -> tuple[float, float]:
    x = (float(box["left"]) + float(box["right"])) / 2.0 * w
    y = (float(box["top"]) + float(box["bottom"])) / 2.0 * h
    return x, y


def _save(shots: Path | None, name: str, data: bytes, privacy: str = "full") -> str | None:
    if privacy == "none":
        return None
    if privacy == "hash":
        return "sha1:" + hashlib.sha1(data).hexdigest()[:16]
    if shots is None:
        return None
    shots.mkdir(parents=True, exist_ok=True)
    p = shots / name
    p.write_bytes(data)
    return str(p)


def _screen_state(jev: Any, frame: bytes) -> dict:
    return jev.choice(frame, "What state is this screen in?", STATE_CRITERIA)


_BOX_MEM: dict[str, dict] = {}


def _box_cache_get(store: Any, key: str) -> dict | None:
    if store is not None and hasattr(store, "get_box_cache"):
        try:
            v = store.get_box_cache(key)
            if v:
                return v
        except Exception:  # noqa: BLE001
            pass
    return _BOX_MEM.get(key)


def _box_cache_put(store: Any, key: str, box: dict | None) -> None:
    if not box:
        return
    if store is not None and hasattr(store, "put_box_cache"):
        try:
            store.put_box_cache(key, box.get("box") or {}, box.get("confidence"))
            return
        except Exception:  # noqa: BLE001
            pass
    if len(_BOX_MEM) > 500:
        _BOX_MEM.clear()
    _BOX_MEM[key] = box


def _box_cache_invalidate(store: Any, key: str) -> None:
    """Purge a stale or tombstoned `dhash_box_cache` entry from both memory and durable SQLite store."""
    if not key:
        return
    _BOX_MEM.pop(key, None)
    if store is None:
        return
    if hasattr(store, "delete_box_cache"):
        try:
            store.delete_box_cache(key)
            return
        except Exception:  # noqa: BLE001
            pass
    conn = getattr(store, "conn", None)
    lock = getattr(store, "_lock", None)
    if conn is not None:
        try:
            if lock is not None:
                with lock:
                    conn.execute("DELETE FROM box_cache WHERE key=?", (key,))
                    conn.commit()
            else:
                conn.execute("DELETE FROM box_cache WHERE key=?", (key,))
                conn.commit()
        except Exception:  # noqa: BLE001
            pass


class _FallbackTombstoneMemory:
    """Compatible fallback spatial dead-zone memory used when `grounding.TombstoneMemory` is not loaded."""

    def __init__(self, max_entries: int = 256):
        self.max_entries = max(16, int(max_entries))
        self.entries: list[dict[str, Any]] = []

    @staticmethod
    def _to_dhash(src: str | Image.Image | bytes) -> str:
        if isinstance(src, str):
            return src
        if isinstance(src, Image.Image):
            return dhash_bytes(src)
        return dhash_bytes(Image.open(BytesIO(src)).convert("RGB"))

    def record_dead_point(
        self,
        dhash_hex: str | Image.Image | bytes,
        x_01: float,
        y_01: float,
        *,
        target: str = "",
        radius_01: float = 0.018,
        reason: str = "no_change",
    ) -> dict[str, Any]:
        dh = self._to_dhash(dhash_hex)
        rec = {
            "dhash": dh,
            "x_01": max(0.0, min(1.0, float(x_01))),
            "y_01": max(0.0, min(1.0, float(y_01))),
            "radius_01": max(0.006, float(radius_01)),
            "target": str(target or "").strip().lower()[:80],
            "reason": str(reason or "no_change")[:48],
        }
        self.entries.append(rec)
        if len(self.entries) > self.max_entries:
            self.entries = self.entries[-self.max_entries:]
        return rec

    def is_tombstoned(
        self,
        dhash_hex: str | Image.Image | bytes,
        x_01: float,
        y_01: float,
        *,
        max_hamming: int = 6,
    ) -> bool:
        if not self.entries:
            return False
        dh = self._to_dhash(dhash_hex)
        fx, fy = float(x_01), float(y_01)
        for e in self.entries:
            if hamming_distance_hex(dh, e["dhash"]) <= max_hamming:
                if math.hypot(fx - e["x_01"], fy - e["y_01"]) <= e["radius_01"]:
                    return True
        return False

    def overlaps_box(
        self,
        dhash_hex: str | Image.Image | bytes,
        box_01: dict | list | tuple | None,
        *,
        max_hamming: int = 6,
    ) -> bool:
        nb = normalize_box_01(box_01)
        if nb is None or not self.entries:
            return False
        cx = (nb["left"] + nb["right"]) * 0.5
        cy = (nb["top"] + nb["bottom"]) * 0.5
        return self.is_tombstoned(dhash_hex, cx, cy, max_hamming=max_hamming)

    def repel_point_or_subbox(
        self,
        dhash_hex: str | Image.Image | bytes,
        box_01: dict | list | tuple,
        *,
        max_hamming: int = 6,
    ) -> tuple[float, float] | None:
        nb = normalize_box_01(box_01)
        if nb is None:
            return None
        l, t, r, b = nb["left"], nb["top"], nb["right"], nb["bottom"]
        cx, cy = (l + r) * 0.5, (t + b) * 0.5
        if not self.is_tombstoned(dhash_hex, cx, cy, max_hamming=max_hamming):
            return cx, cy
        for u in (0.5, 0.30, 0.70, 0.22, 0.78):
            for v in (0.65, 0.35, 0.50, 0.78, 0.22):
                px = l + (r - l) * u
                py = t + (b - t) * v
                if not self.is_tombstoned(dhash_hex, px, py, max_hamming=max_hamming):
                    return round(px, 4), round(py, 4)
        return None

    def repel_subbox(
        self,
        dhash_hex: str | Image.Image | bytes,
        box_01: dict | list | tuple,
        *,
        max_hamming: int = 6,
    ) -> dict[str, float] | None:
        nb = normalize_box_01(box_01)
        pt = self.repel_point_or_subbox(dhash_hex, box_01, max_hamming=max_hamming)
        if nb is None or pt is None:
            return None
        hw = max(0.004, (nb["right"] - nb["left"]) * 0.28)
        hh = max(0.004, (nb["bottom"] - nb["top"]) * 0.28)
        return normalize_box_01({
            "left": max(nb["left"], pt[0] - hw),
            "right": min(nb["right"], pt[0] + hw),
            "top": max(nb["top"], pt[1] - hh),
            "bottom": min(nb["bottom"], pt[1] + hh),
        })


def _make_tombstone_memory() -> Any:
    cls = getattr(_grounding_mod, "TombstoneMemory", None)
    if callable(cls):
        try:
            return cls()
        except Exception:  # noqa: BLE001
            pass
    return _FallbackTombstoneMemory()


def _refine_input_box(frame_or_img: bytes | Image.Image | None, box_01: dict | list | tuple) -> dict[str, float]:
    fn = getattr(_grounding_mod, "refine_text_input_box", None)
    if callable(fn):
        try:
            refined = normalize_box_01(fn(frame_or_img, box_01))
            if refined is not None:
                return refined
        except Exception:  # noqa: BLE001
            pass
    return tighten_text_input_box(box_01)


def _compute_roi_focus_diff_px(
    before_pil: Image.Image | None,
    after_pil: Image.Image | None,
    roi_01: dict[str, float] | tuple[float, float, float, float] | list[float] | None,
    *,
    delta_threshold: int = 14,
) -> int:
    """Measure localized focus-ring / caret pixel change inside `roi_01` (<0.8ms, zero whole-page false positive)."""
    if before_pil is None or after_pil is None or roi_01 is None:
        return 0
    nb = normalize_box_01(roi_01)
    if nb is None:
        return 0
    try:
        im_a = before_pil.convert("L")
        im_b = after_pil.convert("L")
        if im_a.size != im_b.size:
            im_b = im_b.resize(im_a.size, Image.Resampling.BILINEAR)
        w, h = im_a.size
        diff_full = ImageChops.difference(im_a, im_b)
        full_ch = sum(diff_full.histogram()[delta_threshold + 1:])
        if full_ch / float(max(1, w * h)) >= 0.20:
            return 0
        x0 = max(0, int(nb["left"] * w) - 16)
        y0 = max(0, int(nb["top"] * h) - 12)
        x1 = min(w, int(nb["right"] * w) + 16)
        y1 = min(h, int(nb["bottom"] * h) + 12)
        if x1 - x0 < 8 or y1 - y0 < 8:
            return 0
        return int(sum(diff_full.crop((x0, y0, x1, y1)).histogram()[delta_threshold + 1:]))
    except Exception:  # noqa: BLE001
        return 0


def _has_editable_input_box_geometry(
    img: Image.Image | None,
    box_01: dict[str, float] | list[float] | tuple[float, ...] | None,
    *,
    target_hint: str = "",
) -> bool:
    """Reject static `<h2>`/`<p>` text on bare page background that lacks `<input>` border or fill contrast (<0.4ms)."""
    if img is None:
        return True
    nb = normalize_box_01(box_01)
    if nb is None:
        return False
    try:
        from .grounding import has_input_box_border as _has_border_fn
    except Exception:  # noqa: BLE001
        _has_border_fn = None  # type: ignore[assignment]
    if _has_border_fn is not None:
        try:
            if _has_border_fn(img, nb):
                return True
        except Exception:  # noqa: BLE001
            pass
    # `has_input_box_border` returned False: distinguish synthetic blank mock canvases (0 glyph edges -> allow)
    # and explicit borderless social rich-text composers (`contenteditable`, >=120x22px) from static `<h2>`/`<p>` text!
    try:
        w, h = img.size
        bx0 = max(0, int(round(nb["left"] * w)))
        by0 = max(0, int(round(nb["top"] * h)))
        bx1 = min(w, int(round(nb["right"] * w)))
        by1 = min(h, int(round(nb["bottom"] * h)))
        if bx1 - bx0 < 12 or by1 - by0 < 8:
            return False
        if (
            target_hint
            and (bx1 - bx0) >= 120
            and (by1 - by0) >= 22
            and is_borderless_social_composer_hint(target_hint)
        ):
            return True
        inner_g = img.crop((bx0, by0, bx1, by1)).convert("L")
        iw, ih = inner_g.size
        if iw >= 6:
            h_diff = ImageChops.difference(inner_g.crop((0, 0, iw - 2, ih)), inner_g.crop((2, 0, iw, ih)))
            if sum(h_diff.histogram()[20:]) >= 12:
                return False
        return True
    except Exception:  # noqa: BLE001
        return True


def _verify_genuine_editable_ibeam(
    desk: Any,
    img: Image.Image | None,
    outer_box_01: dict[str, float] | list[float] | tuple[float, ...] | None,
    refined_box_01: dict[str, float] | list[float] | tuple[float, ...] | None,
    px: float,
    py: float,
    focus_diff_px: int,
    *,
    target_hint: str = "",
) -> bool:
    """Confirm `cursor_shape == 'ibeam'` is an editable `<input>` rather than static `<h2>`/`<p>` text (`AGENTS.md` #10)."""
    if focus_diff_px >= 6:
        return True
    strict_x11 = bool(getattr(desk, "xd", None) is not None or getattr(desk, "cursor_focus_verify", False))
    if not strict_x11:
        return True
    if not _has_editable_input_box_geometry(img, outer_box_01, target_hint=target_hint):
        return False
    rb = normalize_box_01(refined_box_01 or outer_box_01)
    if rb is None or not hasattr(desk, "move_to") or not hasattr(desk, "cursor_shape"):
        return True
    w_d = max(1, int(getattr(desk, "width", 1366) or 1366))
    h_d = max(1, int(getattr(desk, "height", 768) or 768))
    l_px = rb["left"] * w_d
    r_px = rb["right"] * w_d
    t_px = rb["top"] * h_d
    b_px = rb["bottom"] * h_d
    bw_px = r_px - l_px
    if bw_px < 44.0 and outer_box_01 is not None and is_borderless_social_composer_hint(target_hint):
        ob = normalize_box_01(outer_box_01)
        if ob is not None:
            l_px, r_px = ob["left"] * w_d, ob["right"] * w_d
            t_px, b_px = ob["top"] * h_d, ob["bottom"] * h_d
            bw_px = r_px - l_px
    if bw_px < 44.0:
        return True
    # 2nd-point horizontal `ibeam` check strictly inside `rb` (`~76%` width, or `~24%` if `px` is on right)
    cand_x2 = (l_px + 0.76 * bw_px) if (px < l_px + 0.56 * bw_px) else (l_px + 0.24 * bw_px)
    cand_x2 = max(l_px + 3.0, min(r_px - 3.0, cand_x2))
    cand_y2 = max(t_px + 2.0, min(b_px - 2.0, float(py)))
    if abs(cand_x2 - float(px)) < 8.0:
        return True
    try:
        desk.move_to(cand_x2, cand_y2, duration=0.04)
    except TypeError:
        desk.move_to(cand_x2, cand_y2)
    if hasattr(desk, "_sleep"):
        desk._sleep(0.025)
    sh2 = str(desk.cursor_shape() or "")
    try:
        desk.move_to(float(px), float(py), duration=0.03)
    except TypeError:
        desk.move_to(float(px), float(py))
    return sh2 == "ibeam"


def compute_non_roi_dhash_jump(
    pre_pil: Image.Image | None,
    post_pil: Image.Image | None,
    active_roi_01: tuple[float, float, float, float] | dict[str, float] | None = None,
) -> int:
    """Compute scene `dHash` jump outside `active_roi_01` so compound batches brake on page navigation (>18)."""
    if pre_pil is None or post_pil is None:
        return 0
    try:
        a = pre_pil.copy().convert("RGB")
        b = post_pil.copy().convert("RGB")
        if a.size != b.size:
            b = b.resize(a.size, Image.Resampling.BILINEAR)
        nb = normalize_box_01(active_roi_01) if active_roi_01 is not None else None
        if nb is not None:
            from PIL import ImageDraw as _ImageDraw
            w, h = a.size
            x0 = max(0, int(nb["left"] * w) - 28)
            y0 = max(0, int(nb["top"] * h) - 24)
            x1 = min(w, int(nb["right"] * w) + 28)
            y1 = min(h, int(nb["bottom"] * h) + 24)
            _ImageDraw.Draw(a).rectangle((x0, y0, x1, y1), fill=(128, 128, 128))
            _ImageDraw.Draw(b).rectangle((x0, y0, x1, y1), fill=(128, 128, 128))
        return int(hamming_distance_hex(dhash_bytes(a), dhash_bytes(b)))
    except Exception:  # noqa: BLE001
        return 0


class CompletionJudge:
    """Decisive Zero-Tail-Waste Completion Judge (Bone #3).

    1. Post-Action Terminal Milestone Detector (`0` LLM Tokens): emits `[TERMINAL_CUE_DETECTED: ...]`
       into the step's immutable `outcome["terminal_cue"]` when goal milestones appear on screen.
    2. Smart `verify_done` Calibration: blocks premature `done` on open unsubmitted composer/modals or
       validation error toasts while enriching valid `done` with native omnibox & X11 title provenance.
    3. `max_steps` / Post-Submit Salvage Judge: salvages `status="done"` at `>=0.88` confidence when the
       final screen visibly satisfies the goal with zero open draft, zero CAPTCHA, and zero error banner.
    """

    _DONE_WHEN_RE = re.compile(
        r"(?:\bdone\s+when\b|\bcomplete\s+when\b|\bfinished\s+when\b|\bstop\s+when\b|当\s*(.+?)\s*时(?:任务)?完成)",
        re.IGNORECASE,
    )
    _DONE_CLAUSE_RE = re.compile(
        r"(?:\bdone\s+when\b|\bcomplete\s+when\b|\bfinished\s+when\b|\bstop\s+when\b)\s+(.+?)(?:[.!?\n]|$)",
        re.IGNORECASE,
    )
    _UNSUBMITTED_DRAFT_GOAL_RE = re.compile(
        r"(\bsave\s+(?:as\s+)?draft\b|\bdraft\s+only\b|\bwithout\s+(?:submitting|posting|publishing|sending)\b|"
        r"\bdo\s+not\s+(?:submit|post|publish|send)\b|存草稿|保存草稿|仅草稿|不要(?:发布|发送|提交)|不点击(?:发布|发送|提交))",
        re.IGNORECASE,
    )
    _EXPLICIT_SUBMIT_GOAL_RE = re.compile(
        r"(\bclick\s+['\"`]?(?:post|reply|publish|submit|send|log\s*in|sign\s*in|save|confirm|checkout|proceed\s+to\s+checkout)\b|"
        r"\b(?:publish|post|submit|send)\s+(?:the\s+|a\s+|your\s+)?(?:post|tweet|reply|comment|form|order|message)\b|"
        r"点击\s*[「『'\"`]?(?:发布|发帖|回复|评论|提交|发送|登录|保存)|并(?:发布|提交|发送))",
        re.IGNORECASE,
    )
    _COMPOSER_CONTROLS_RE = re.compile(
        r"(\b(?:discard\s+draft|save\s+draft|post|publish|submit|cancel)\b|发布|提交|取消|存草稿)",
        re.IGNORECASE,
    )
    _SUBMIT_ACTION_TARGET_RE = re.compile(
        r"(\b(?:post|reply|publish|submit|send|log\s*in|sign\s*in|save|confirm|checkout|proceed\s+to\s+checkout|continue|finish)\b|"
        r"发布|发帖|回复|评论|提交|发送|登录|保存|结账|确认)",
        re.IGNORECASE,
    )
    _CUE_STOPWORDS = frozenset({
        "the", "is", "are", "was", "were", "shown", "visible", "displayed", "appears", "appear",
        "page", "screen", "view", "window", "task", "done", "when", "once", "with", "and", "or",
        "on", "in", "to", "of", "for", "a", "an", "that", "has", "been", "loaded", "open", "opened",
    })

    @classmethod
    def extract_terminal_cues(cls, goal: str) -> dict[str, Any]:
        g = str(goal or "").strip()
        g_low = g.lower()
        wants_draft_only = bool(cls._UNSUBMITTED_DRAFT_GOAL_RE.search(g))
        explicit_submit = (not wants_draft_only) and bool(cls._EXPLICIT_SUBMIT_GOAL_RE.search(g))
        all_cues: list[str] = []
        any_cues: list[str] = []
        m = cls._DONE_CLAUSE_RE.search(g)
        if m:
            clause = m.group(1)
            has_or = bool(re.search(r"\bor\b|或者|或", clause, re.IGNORECASE))
            bucket = any_cues if has_or else all_cues
            # Extract parenthetical phrases first (e.g. `(address details)` -> `"address details"`)
            for pm in re.findall(r"\(([^()]{3,48})\)", clause):
                p_clean = re.sub(r"\s+", " ", pm.strip().lower())
                if len(p_clean) >= 3 and p_clean not in cls._CUE_STOPWORDS and p_clean not in bucket:
                    bucket.append(p_clean)
            clause_no_paren = re.sub(r"\([^()]*\)", " ", clause)
            for qm in re.findall(r"['\"`“”]([^'\"`“”]{2,48})['\"`“”]", clause_no_paren):
                q_clean = re.sub(r"\s+", " ", qm.strip().lower())
                if len(q_clean) >= 2 and q_clean not in bucket:
                    bucket.append(q_clean)
            if not bucket or not has_or:
                words = [
                    w.lower()
                    for w in re.findall(r"[\u4e00-\u9fff]{2,}|[A-Za-z0-9]{3,}", clause_no_paren)
                    if w.lower() not in cls._CUE_STOPWORDS
                ]
                for w_tok in words[:4]:
                    if w_tok not in bucket:
                        bucket.append(w_tok)
        elif re.search(r"\bproceed\s+to\s+checkout\b|去结[算账]", g_low):
            any_cues.extend(["address details", "review your order", "shipping address", "order summary"])
        return {
            "done_when_cues": all_cues,
            "done_when_any_cues": any_cues,
            "wants_draft_only": wants_draft_only,
            "explicit_submit": explicit_submit,
        }

    @classmethod
    def extract_omnibox_context(
        cls,
        img: Image.Image | None,
        window_titles: list[str] | None = None,
        *,
        ocr_fn: Callable[[Image.Image], str] | None = None,
    ) -> dict[str, str]:
        titles = [str(t).strip() for t in (window_titles or []) if str(t or "").strip()]
        win_title = titles[0] if titles else ""
        omnibox_txt = ""
        if img is not None:
            top_b = {"left": 0.06, "top": 0.0, "right": 0.88, "bottom": min(0.14, 108.0 / max(1, img.height))}
            try:
                w, h = img.size
                crop = img.crop((int(top_b["left"] * w), 0, int(top_b["right"] * w), max(16, int(top_b["bottom"] * h))))
                up = crop.resize((min(1600, crop.width * 2), crop.height * 2), Image.Resampling.BILINEAR)
                if ocr_fn is not None:
                    omnibox_txt = str(ocr_fn(up) or "").strip()
                else:
                    omnibox_txt = _run_crop_ocr(up, {"left": 0.0, "top": 0.0, "right": 1.0, "bottom": 1.0}, pad_px=0).strip()
            except Exception:  # noqa: BLE001
                omnibox_txt = ""
        return {
            "window_title": win_title,
            "omnibox_text": re.sub(r"\s+", " ", omnibox_txt)[:220],
        }

    @classmethod
    def is_unsubmitted_draft_blocking(
        cls,
        img: Image.Image | None,
        goal: str,
        *,
        unsubmitted_draft_open: bool,
        draft_text: str = "",
        exclude_texts: list[str] | None = None,
        ocr_fn: Callable[[Image.Image], str] | None = None,
    ) -> tuple[bool, str]:
        if not unsubmitted_draft_open:
            return False, ""
        meta = cls.extract_terminal_cues(goal)
        if meta["wants_draft_only"]:
            return False, ""
        if meta["explicit_submit"]:
            return (
                True,
                f"unsubmitted_draft_still_open: text {draft_text[:28]!r} was typed without clicking submit/post/confirm",
            )
        if img is None:
            return False, ""
        # Check whether an active modal backdrop or composer Submit/Post/Discard bar is visibly open on screen
        try:
            small = img.convert("L").resize((32, 20), Image.Resampling.NEAREST).tobytes()
            border_vals = [
                small[r * 32 + c]
                for r in range(20)
                for c in range(32)
                if (r < 2 or r >= 18 or c < 2 or c >= 30)
            ]
            center_vals = [
                small[r * 32 + c]
                for r in range(6, 14)
                for c in range(8, 24)
            ]
            if border_vals and center_vals:
                b_mean = sum(border_vals) / len(border_vals)
                c_mean = sum(center_vals) / len(center_vals)
                if b_mean < 65 and (c_mean - b_mean) > 75:
                    return True, "unsubmitted_draft_modal_open: modal composer is still open on screen"
        except Exception:  # noqa: BLE001
            pass
        center_txt = _run_crop_ocr(
            img, {"left": 0.12, "top": 0.08, "right": 0.88, "bottom": 0.90}, pad_px=0, ocr_fn=ocr_fn
        )
        norm_c = re.sub(r"\s+", " ", center_txt or "").strip()
        for ut in (exclude_texts or []):
            nut = re.sub(r"\s+", " ", str(ut or "")).strip()
            if len(nut) >= 6:
                norm_c = re.sub(re.escape(nut), " ", norm_c, flags=re.IGNORECASE)
        if cls._COMPOSER_CONTROLS_RE.search(norm_c) and re.search(r"\b(?:cancel|discard|draft|取消|草稿)\b", norm_c, re.IGNORECASE):
            return True, "unsubmitted_draft_composer_open: composer controls (Post/Submit + Cancel/Discard) still visible"
        return False, ""

    @classmethod
    def detect_post_step_terminal_cue(
        cls,
        img: Image.Image | None,
        *,
        goal: str,
        action: dict[str, Any],
        changed: bool,
        win_title: str = "",
        win_transition: str = "",
        new_clip: str = "",
        unsubmitted_draft_open: bool = False,
        had_prior_draft: bool = False,
        already_emitted_cues: set[str] | None = None,
        exclude_texts: list[str] | None = None,
        ocr_fn: Callable[[Image.Image], str] | None = None,
    ) -> str:
        """0-Token post-step terminal milestone detector."""
        if not changed or unsubmitted_draft_open:
            return ""
        kind = str(action.get("type") or "")
        if kind in ("type", "type_secret", "type_totp", "hover", "zoom", "scroll"):
            return ""
        if kind == "click" and _is_text_input_click(action):
            return ""

        meta = cls.extract_terminal_cues(goal)
        cues = meta["done_when_cues"]
        any_cues = meta.get("done_when_any_cues") or []
        tgt = str(action.get("target") or action.get("key") or "")
        is_submit_click = (
            (kind in ("click", "double_click") and bool(cls._SUBMIT_ACTION_TARGET_RE.search(tgt)))
            or (kind == "press" and str(action.get("key") or "").lower() in ("enter", "return"))
            or kind == "call_skill"
        )
        has_explicit_cues = bool(cues or any_cues)
        if not has_explicit_cues and not (had_prior_draft and is_submit_click):
            return ""
        if not has_explicit_cues and not (win_transition or is_submit_click or new_clip):
            return ""

        if img is not None:
            banner = inspect_post_action_banners(img, ocr_fn=ocr_fn, exclude_texts=exclude_texts)
            if banner.get("kind") != "ok":
                return ""

        ocr_body = ""
        if img is not None:
            ocr_body = _run_crop_ocr(
                img, {"left": 0.04, "top": 0.0, "right": 0.96, "bottom": 0.72}, pad_px=0, ocr_fn=ocr_fn
            )
        haystack = re.sub(r"\s+", " ", f"{win_title} {new_clip} {ocr_body}".lower()).strip()

        if cues and all(c in haystack for c in cues):
            cue_key = "done_when:" + "|".join(cues)
            if already_emitted_cues is not None and cue_key in already_emitted_cues:
                return ""
            if already_emitted_cues is not None:
                already_emitted_cues.add(cue_key)
            return (
                f"goal milestone ({', '.join(cues[:3])}) visible on screen — "
                'if all requirements are met, emit {"type":"done",...} now without extra clicks'
            )

        if any_cues:
            hit_any = [c for c in any_cues if c in haystack]
            if hit_any:
                cue_key = "done_any:" + "|".join(hit_any[:2])
                if already_emitted_cues is not None and cue_key in already_emitted_cues:
                    return ""
                if already_emitted_cues is not None:
                    already_emitted_cues.add(cue_key)
                return (
                    f"goal milestone ({', '.join(hit_any[:2])}) visible on screen — "
                    'if all requirements are met, emit {"type":"done",...} now without extra clicks'
                )

        if had_prior_draft and is_submit_click and not has_explicit_cues:
            # Verify composer closed cleanly (no Cancel/Discard composer bar left open)
            still_open, _ = cls.is_unsubmitted_draft_blocking(
                img, goal, unsubmitted_draft_open=True, exclude_texts=exclude_texts, ocr_fn=ocr_fn
            )
            if not still_open:
                cue_key = f"submitted:{tgt.lower()[:32]}"
                if already_emitted_cues is None or cue_key not in already_emitted_cues:
                    if already_emitted_cues is not None:
                        already_emitted_cues.add(cue_key)
                    return (
                        "submission settled with zero error banner — "
                        'if all goal requirements are met, emit {"type":"done",...} now without extra clicks'
                    )
        return ""

    @classmethod
    def evaluate_done(
        cls,
        grounder: Any,
        planner: Any,
        img: Image.Image,
        goal: str,
        *,
        result: Any = None,
        clipboard_history: list[str] | None = None,
        allowed_urls: list[str] | None = None,
        window_titles: list[str] | None = None,
        verified_address_bar_url: str = "",
        unsubmitted_draft_open: bool = False,
        draft_text: str = "",
        all_typed_texts: list[str] | None = None,
        verify: bool = True,
        min_confidence: float = 0.78,
        ocr_runner: Callable[[bytes], str] | None = None,
        ocr_fn: Callable[[Image.Image], str] | None = None,
    ) -> dict[str, Any]:
        if verify:
            banner_info = inspect_post_action_banners(img, ocr_fn=ocr_fn, exclude_texts=all_typed_texts)
            if banner_info.get("kind") == "cooldown":
                return {
                    "cooldown": True,
                    "retry_after_s": int(banner_info.get("retry_after_s") or 180),
                    "cooldown_reason": str(banner_info.get("raw_text") or "rate_limited"),
                    "ok": False,
                    "confidence": 0.0,
                    "reason": "cooldown_banner_detected",
                }
            goal_wants_draft = any(w in (goal or "").lower() for w in ("draft", "草稿"))
            toast_reason = str(banner_info.get("reason") or "")
            toast_is_draft = any(w in toast_reason.lower() for w in ("draft", "草稿"))
            if banner_info.get("kind") == "error_toast" and not (goal_wants_draft and toast_is_draft):
                return {
                    "cooldown": False,
                    "ok": False,
                    "confidence": 0.0,
                    "reason": f"error_toast_detected:{toast_reason}",
                }

        # Premature `done` block on unsubmitted draft modal/composer (runs even when `verify=False` if explicit!)
        draft_blocked, draft_reason = cls.is_unsubmitted_draft_blocking(
            img,
            goal,
            unsubmitted_draft_open=unsubmitted_draft_open,
            draft_text=draft_text,
            exclude_texts=all_typed_texts,
            ocr_fn=ocr_fn,
        )
        if draft_blocked:
            return {"cooldown": False, "ok": False, "confidence": 0.0, "reason": draft_reason}

        if not verify:
            return {"cooldown": False, "ok": True, "confidence": 1.0, "reason": "unverified_fast_done"}

        omni = cls.extract_omnibox_context(img, window_titles, ocr_fn=ocr_fn)
        eff_urls = list(allowed_urls or [])
        if verified_address_bar_url and verified_address_bar_url not in eff_urls:
            eff_urls.append(verified_address_bar_url)

        def _augmented_ocr_runner(jpeg_bytes: bytes) -> str:
            base_txt = (ocr_runner(jpeg_bytes) if ocr_runner is not None else "") or ""
            extra = omni.get("omnibox_text") or ""
            return f"{base_txt}\n{extra}".strip()

        host_parts: list[str] = []
        if omni.get("window_title"):
            host_parts.append(f"window_title={omni['window_title']!r}")
        if verified_address_bar_url:
            host_parts.append(f"address_bar_url={verified_address_bar_url!r}")
        elif omni.get("omnibox_text"):
            host_parts.append(f"omnibox_ocr={omni['omnibox_text']!r}")
        if clipboard_history:
            host_parts.append(f"clipboard={clipboard_history[-1][:140]!r}")
        host_ctx = "; ".join(host_parts)

        # Standalone DeepSeek path: pass `host_context` into `planner.verify_goal` while keeping strict URL provenance!
        if getattr(grounder, "name", "") == "deepseek" and hasattr(planner, "verify_goal"):
            ocr_text = ""
            if result is not None and re.search(r"https?://", str(result)):
                buf = BytesIO()
                img.save(buf, format="JPEG", quality=80)
                ocr_text = _augmented_ocr_runner(buf.getvalue())
            ev_ok, ev_reason = verify_result_evidence(
                result,
                clipboard_history=clipboard_history,
                allowed_urls=eff_urls,
                ocr_text=ocr_text,
            )
            if not ev_ok:
                return {"cooldown": False, "ok": False, "confidence": 0.0, "reason": ev_reason}
            if hasattr(grounder, "usage") and isinstance(grounder.usage, dict):
                grounder.usage["verify_calls"] = int(grounder.usage.get("verify_calls", 0)) + 1
            jpeg = prepare_planner_jpeg(img, max_width=1024, quality=78)
            try:
                verdict = planner.verify_goal(goal, jpeg, result=result, host_context=host_ctx)
            except TypeError:
                verdict = planner.verify_goal(goal, jpeg, result=result)
            score = float(verdict.get("confidence", 0.85 if verdict.get("done") else 0.2))
            ok_v = bool(verdict.get("done")) and score >= float(min_confidence)
            return {"cooldown": False, "ok": ok_v, "confidence": score, "reason": str(verdict.get("reason") or "")}

        try:
            ok_done, conf_score, done_reason = grounder.verify_done(
                img,
                goal,
                result=result,
                clipboard_history=clipboard_history,
                allowed_urls=eff_urls,
                ocr_runner=_augmented_ocr_runner,
                min_confidence=min_confidence,
            )
        except TypeError:
            ok_done, conf_score, done_reason = grounder.verify_done(
                img,
                goal,
                result=result,
                clipboard_history=clipboard_history,
                allowed_urls=eff_urls,
                ocr_runner=_augmented_ocr_runner,
            )
        return {"cooldown": False, "ok": ok_done, "confidence": conf_score, "reason": done_reason}

    @classmethod
    def try_salvage_completion(
        cls,
        desk: Any,
        planner: Any,
        goal: str,
        *,
        history: list[dict],
        result_schema: dict | None = None,
        clipboard_history: list[str] | None = None,
        allowed_urls: list[str] | None = None,
        verified_address_bar_url: str = "",
        unsubmitted_draft_open: bool = False,
        draft_text: str = "",
        all_typed_texts: list[str] | None = None,
        premature_done: int = 0,
        changed_since_premature_done: bool = True,
        min_salvage_confidence: float = 0.88,
        planner_jpeg_quality: int = 78,
        ocr_runner: Callable[[bytes], str] | None = None,
        ocr_fn: Callable[[Image.Image], str] | None = None,
    ) -> dict[str, Any]:
        """Final deterministic + single-frame `verify_goal` salvage before returning `max_steps` / stall `blocked`."""
        if not history or not hasattr(planner, "verify_goal"):
            return {"salvaged": False, "reason": "ineligible_no_verifier"}
        if premature_done > 0 and not changed_since_premature_done:
            return {"salvaged": False, "reason": "prior_done_already_rejected"}
        if result_schema and isinstance(result_schema.get("required"), list) and result_schema["required"]:
            return {"salvaged": False, "reason": "structured_schema_requires_explicit_done"}

        # Salvage applies ONLY after a genuine causal UI transition (click/submit/press/skill),
        # NEVER when the agent spent its tail steps looping `scroll`/`hover`/`wait`!
        tail_slice = history[-3:]
        if len(history) >= 3 and all(
            str((e.get("action") or {}).get("type") or "") in ("scroll", "hover", "wait")
            for e in tail_slice
        ):
            return {"salvaged": False, "reason": "exploratory_scroll_loop"}
        has_recent_causal = any(
            str((e.get("action") or {}).get("type") or "") in ("click", "double_click", "press", "call_skill", "await_otp")
            and bool((e.get("outcome") or {}).get("changed"))
            for e in history[-6:]
        )
        if not has_recent_causal:
            return {"salvaged": False, "reason": "no_recent_causal_submit"}

        final_pil = desk.get_pil_image() if hasattr(desk, "get_pil_image") else None
        if final_pil is None:
            return {"salvaged": False, "reason": "no_final_frame"}

        # Strict deterministic pre-gates: zero unsubmitted draft, zero CAPTCHA/risk screen, zero error banner!
        if unsubmitted_draft_open and not cls.extract_terminal_cues(goal)["wants_draft_only"]:
            return {"salvaged": False, "reason": "unsubmitted_draft_open"}
        draft_blk, _ = cls.is_unsubmitted_draft_blocking(
            final_pil,
            goal,
            unsubmitted_draft_open=unsubmitted_draft_open,
            draft_text=draft_text,
            exclude_texts=all_typed_texts,
            ocr_fn=ocr_fn,
        )
        if draft_blk:
            return {"salvaged": False, "reason": "unsubmitted_draft_modal"}
        safe_scr, risk_r = check_risk_sentinel(desk, final_pil, allow_overlay_latch=False)
        if not safe_scr:
            return {"salvaged": False, "reason": f"risk_screen:{risk_r}"}
        win_titles = desk.window_titles() if hasattr(desk, "window_titles") else []
        health = inspect_session_health(final_pil, win_titles, ocr_fn=ocr_fn)
        if health.get("state") != "healthy":
            return {"salvaged": False, "reason": f"session_unhealthy:{health.get('state')}"}
        banner = inspect_post_action_banners(final_pil, ocr_fn=ocr_fn, exclude_texts=all_typed_texts)
        if banner.get("kind") != "ok":
            return {"salvaged": False, "reason": f"banner_{banner.get('kind')}"}

        omni = cls.extract_omnibox_context(final_pil, win_titles, ocr_fn=ocr_fn)
        host_parts: list[str] = []
        if omni.get("window_title"):
            host_parts.append(f"window_title={omni['window_title']!r}")
        if verified_address_bar_url:
            host_parts.append(f"address_bar_url={verified_address_bar_url!r}")
        elif omni.get("omnibox_text"):
            host_parts.append(f"omnibox_ocr={omni['omnibox_text']!r}")
        if clipboard_history:
            host_parts.append(f"clipboard={clipboard_history[-1][:140]!r}")
        host_ctx = "; ".join(host_parts)

        final_jpeg = prepare_planner_jpeg(final_pil, max_width=1024, quality=planner_jpeg_quality)
        try:
            try:
                verdict = planner.verify_goal(goal, final_jpeg, host_context=host_ctx)
            except TypeError:
                verdict = planner.verify_goal(goal, final_jpeg)
        except Exception:  # noqa: BLE001
            return {"salvaged": False, "reason": "verifier_error"}

        conf = float(verdict.get("confidence", 0.0) or 0.0)
        if not bool(verdict.get("done")) or conf < float(min_salvage_confidence):
            return {"salvaged": False, "confidence": conf, "reason": str(verdict.get("reason") or "below_threshold")}

        proposed_res = verdict.get("result")
        if proposed_res is not None:
            eff_urls = list(allowed_urls or [])
            if verified_address_bar_url and verified_address_bar_url not in eff_urls:
                eff_urls.append(verified_address_bar_url)
            ocr_txt = (ocr_runner(final_jpeg) if ocr_runner is not None else "") or ""
            ev_ok, ev_r = verify_result_evidence(
                proposed_res,
                clipboard_history=clipboard_history,
                allowed_urls=eff_urls,
                ocr_text=f"{ocr_txt}\n{omni.get('omnibox_text', '')}",
            )
            if not ev_ok:
                return {"salvaged": False, "confidence": conf, "reason": ev_r}

        return {
            "salvaged": True,
            "confidence": round(conf, 3),
            "reason": str(verdict.get("reason") or "salvaged_final_screen"),
            "result": proposed_res,
        }


def _ground(desk: Any, jev: Any, frame: bytes, target: str, *, planner=None,
            low_conf: float = 0.75, accept_conf: float = 0.5) -> tuple[float, float, dict]:
    """Backward-compatible JEV Box -> crop+zoom -> DeepSeek locate fallback."""
    try:
        best = jev.box(frame, target) if jev is not None else {"box": None, "confidence": 0.0}
    except Exception:  # noqa: BLE001
        best = {"box": None, "confidence": 0.0}
    tries = [{"stage": "full", "confidence": best.get("confidence")}]
    if jev is not None and float(best.get("confidence", 0)) < low_conf and best.get("box"):
        img = Image.open(BytesIO(frame)).convert("RGB")
        W, H = img.size
        b = best["box"]
        bw, bh = b["right"] - b["left"], b["bottom"] - b["top"]
        if bw <= 0.005 or bh <= 0.005:
            cx, cy = (b["left"] + b["right"]) / 2.0, (b["top"] + b["bottom"]) / 2.0
            b = {"left": cx - 0.05, "right": cx + 0.05, "top": cy - 0.05, "bottom": cy + 0.05}
            bw, bh = b["right"] - b["left"], b["bottom"] - b["top"]
        pad_x, pad_y = max(bw * 0.5, 0.05), max(bh * 0.5, 0.05)
        x0 = max(0, int((b["left"] - pad_x) * W))
        x1 = min(W, int((b["right"] + pad_x) * W))
        y0 = max(0, int((b["top"] - pad_y) * H))
        y1 = min(H, int((b["bottom"] + pad_y) * H))
        if x1 - x0 < 48 or y1 - y0 < 48:
            cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
            x0, x1 = max(0, cx - 24), min(W, cx + 24)
            y0, y1 = max(0, cy - 24), min(H, cy + 24)
        if x1 - x0 >= 2 and y1 - y0 >= 2:
            try:
                crop = img.crop((x0, y0, x1, y1))
                crop = crop.resize((max(1, (x1 - x0) * 2), max(1, (y1 - y0) * 2)))
                buf = BytesIO()
                crop.save(buf, "PNG")
                c = jev.box(buf.getvalue(), target)
            except Exception:  # noqa: BLE001
                c = None
            if c and c.get("box"):
                cb = c["box"]
                full = {
                    "left": (x0 + cb["left"] * (x1 - x0)) / W,
                    "right": (x0 + cb["right"] * (x1 - x0)) / W,
                    "top": (y0 + cb["top"] * (y1 - y0)) / H,
                    "bottom": (y0 + cb["bottom"] * (y1 - y0)) / H,
                }
                tries.append({"stage": "crop", "confidence": c.get("confidence"), "box": full})
                if float(c.get("confidence", 0)) > float(best.get("confidence", 0)):
                    best = {"box": full, "confidence": c.get("confidence")}
        try:
            again = jev.box(frame, target)
        except Exception:  # noqa: BLE001
            again = None
        if again and again.get("box"):
            tries.append({"stage": "full2", "confidence": again.get("confidence")})
            if float(again.get("confidence", 0)) > float(best.get("confidence", 0)):
                best = again

    if float(best.get("confidence", 0)) < accept_conf and planner is not None and hasattr(planner, "locate"):
        try:
            loc = planner.locate(frame, target, screen_size=(desk.width, desk.height))
        except TypeError:
            loc = planner.locate(frame, target)
        tries.append({"stage": "deepseek", "result": loc})
        if loc:
            return loc["x"], loc["y"], {
                "target": target, "confidence": best.get("confidence"),
                "tries": tries, "source": "deepseek",
                "x": round(loc["x"]), "y": round(loc["y"]),
            }

    box = best.get("box") or {"left": 0.4, "right": 0.6, "top": 0.45, "bottom": 0.55}
    x, y = _center(box, desk.width, desk.height)
    return x, y, {"target": target, "box": box, "confidence": best.get("confidence"),
                  "x": round(x), "y": round(y), "tries": tries}


def _is_text_input_click(act: dict) -> bool:
    if act.get("is_text_input") is True:
        return True
    target = str(act.get("target") or "")
    return bool(_INPUT_HINT_RE.search(target))


_ORCH_SLOT_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


def _bridge_playbook_params(
    pb_intent_sig: str,
    caller_intent_sig: str,
    params: dict[str, Any],
) -> dict[str, Any]:
    """Bridge positional `{p0}` <-> named `{email}` template parameters across Single & Campaign modes."""
    out = dict(params or {})
    pb_slots = list(dict.fromkeys(_ORCH_SLOT_RE.findall(pb_intent_sig or "")))
    caller_slots = list(dict.fromkeys(_ORCH_SLOT_RE.findall(caller_intent_sig or "")))
    for idx, t_slot in enumerate(pb_slots):
        if t_slot in out:
            continue
        pos_k = f"p{idx}"
        if pos_k in out:
            out[t_slot] = out[pos_k]
        elif idx < len(caller_slots) and caller_slots[idx] in out:
            out[t_slot] = out[caller_slots[idx]]
    return out


def _parse_mouse_button(val: Any) -> int:
    if val in (3, "3") or str(val or "").strip().lower() in ("right", "secondary"):
        return 3
    if val in (2, "2") or str(val or "").strip().lower() == "middle":
        return 2
    return 1


def compute_planner_token_usage(planner: Any) -> dict[str, int]:
    """Compute raw (`input + output`) and billable (`uncached + 0.1*cache_read + output`) token totals."""
    p_usage = getattr(planner, "usage", None) or {}
    in_tok = int(p_usage.get("input_tokens", 0) or 0)
    out_tok = int(p_usage.get("output_tokens", 0) or 0)
    cache_tok = int(p_usage.get("cache_read_input_tokens", 0) or 0)
    uncached_raw = p_usage.get("uncached_input_tokens")
    uncached_tok = int(uncached_raw) if uncached_raw is not None else max(0, in_tok - cache_tok)
    total_tokens = in_tok + out_tok
    billable_tokens = int(round(uncached_tok + 0.1 * cache_tok + out_tok))
    return {
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "cache_read_input_tokens": cache_tok,
        "uncached_input_tokens": uncached_tok,
        "total_tokens": total_tokens,
        "billable_tokens": billable_tokens,
    }


def _action_signature(act: dict) -> str:
    kind = str(act.get("type") or "")
    if kind in ("click", "hover", "double_click", "right_click"):
        return f"{kind}:{str(act.get('target') or '').strip().lower()[:60]}:{act.get('button', '')}:{act.get('clicks', '')}"
    if kind == "drag":
        return f"drag:{json.dumps(act.get('from_box') or [])}->{json.dumps(act.get('to_box') or [])}"
    if kind == "call_skill":
        return f"call_skill:{str(act.get('skill') or '').strip().lower()}:{json.dumps(act.get('anchor_box') or [])}"
    if kind == "type":
        return f"type:{str(act.get('text') or '')[:30]}:{bool(act.get('clear_first'))}"
    if kind == "type_secret":
        return f"type_secret:{str(act.get('field') or 'password').lower()}:{bool(act.get('clear_first'))}"
    if kind == "type_totp":
        return f"type_totp:{bool(act.get('clear_first'))}"
    if kind == "file_dialog_pick":
        return f"file_dialog_pick:{json.dumps(act.get('filenames') or act.get('path') or '')}"
    if kind == "await_ready":
        return f"await_ready:{str(act.get('target') or '')[:40]}"
    if kind == "press":
        return f"press:{str(act.get('key') or '').lower()}"
    if kind == "scroll":
        return f"scroll:{int(float(act.get('dy', 0)) // 100)}:{int(float(act.get('dx', 0)) // 100)}"
    if kind == "zoom":
        return f"zoom:{json.dumps(act.get('approx_box') or act.get('box') or [])}"
    return kind


_SENSITIVE_SKILL_ARG_KEYS = frozenset({
    "password", "passwd", "passcode", "secret", "token", "totp", "otp", "api_key", "apikey",
})


def _sanitize_action_for_log(act: dict) -> dict:
    """Strip any stray plaintext secret values or internal batch wrappers before persistence."""
    clean_base = {
        k: v for k, v in act.items() if k not in ("_compound_tail", "actions", "steps")
    }
    kind = str(clean_base.get("type") or "")
    if kind in ("type_secret", "type_totp"):
        return {
            k: v
            for k, v in clean_base.items()
            if k not in ("text", "value", "secret", "password", "code", "totp")
        }
    if kind == "call_skill" and isinstance(clean_base.get("args"), dict):
        orig_args: dict[str, Any] = clean_base["args"]
        if any(str(k).strip().lower() in _SENSITIVE_SKILL_ARG_KEYS for k in orig_args):
            redacted_args = {
                k: ("<REDACTED>" if str(k).strip().lower() in _SENSITIVE_SKILL_ARG_KEYS else v)
                for k, v in orig_args.items()
            }
            return {**clean_base, "args": redacted_args}
    return clean_base


def unpack_compound_actions(
    raw_acts: list[dict],
    *,
    plan_batch: int = 3,
) -> tuple[list[dict], bool]:
    """Unpack `{\"actions\": [...]}` / `{\"steps\": [...]}` / `_compound_tail` into bounded atomic sub-steps."""
    if not raw_acts:
        return [], False
    if len(raw_acts) == 1 and isinstance(raw_acts[0], dict):
        first = raw_acts[0]
        if isinstance(first.get("actions"), list) or isinstance(first.get("steps"), list) or isinstance(first.get("_compound_tail"), list):
            unpacked = extract_planned_actions(
                first,
                max_general=max(int(plan_batch), 4),
                max_form_pairs=max(int(plan_batch), 5),
            )
            return unpacked, len(unpacked) > 1
    out: list[dict] = []
    for item in raw_acts:
        if not isinstance(item, dict):
            continue
        sub = extract_planned_actions(
            item,
            max_general=max(int(plan_batch), 4),
            max_form_pairs=max(int(plan_batch), 5),
        )
        for a in sub:
            out.append(a)
            if str(a.get("type") or "") in ("done", "reset", "zoom"):
                return out, len(out) > 1
    cap = max(int(plan_batch), 5)
    clipped = out[:cap]
    return clipped, len(clipped) > 1


def _sanitize_substep_for_log(sub_entry: dict, sensitive_val_to_slot: dict[str, str]) -> dict:
    """Redact executed `call_skill` substeps while preserving `{slot}` `text_template` for `VisualPlaybook` compilation."""
    act = sub_entry.get("action")
    if not isinstance(act, dict):
        return sub_entry
    clean_act = _sanitize_action_for_log(act)
    if clean_act.get("type") == "type" and sensitive_val_to_slot:
        txt = str(clean_act.get("text") or "")
        if txt in sensitive_val_to_slot:
            clean_act = {**clean_act, "text": "<REDACTED>"}
            slot_tmpl = sensitive_val_to_slot[txt]
            if slot_tmpl:
                clean_act["text_template"] = slot_tmpl
    if clean_act is act:
        return sub_entry
    return {**sub_entry, "action": clean_act}


def run_task(
    desk: Desktop,
    planner: Any,
    jev: Any = None,
    goal: str = "",
    *,
    max_steps: int = 20,
    shots: Path | None = None,
    store: Any = None,
    task_id: int | None = None,
    assignment_id: int | None = None,
    tenant_id: str = "default",
    profile_name: str = "",
    fleet_dedup: bool = True,
    site: str = "",
    proxy: str | None = None,
    allowed_urls: list[str] | None = None,
    result_schema: dict | None = None,
    result_out: dict | None = None,
    enable_playbooks: bool = True,
    task_params: dict[str, Any] | None = None,
    intent_override: str | None = None,
    tenant_context: str = "",
    mailbox_fetcher: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    secret_resolver: Callable[[str], tuple[str, dict[str, Any]]] | None = None,
    bound_credential_fields: list[str] | None = None,
    on_rescue_needed: Callable[[dict], bool] | None = None,
    verify: bool = True,
    done_confidence: float = 0.78,
    blocked_confidence: float = 0.9,
    no_change_limit: int = 3,
    change_timeout: float = 5.5,
    jev_scale: float = 0.75,
    planner_jpeg_quality: int = 78,
    ground_low_conf: float = 0.75,
    ground_accept_conf: float = 0.5,
    risk_gate: bool = True,
    risk_threshold: float = 0.7,
    should_stop: Callable[[], bool] | None = None,
    plan_batch: int = 3,
    privacy: str = "hash",
    risk_review: Callable[[dict], bool] | None = None,
    initial_history: list | None = None,
    run_code_timeout: float = 20.0,
    verify_effect: bool = False,
    verify_threshold: float = 0.1,
    verify_fail_limit: int = 3,
    parallel_state: bool = False,
    stream_plan: bool = False,
    dry_run: bool = False,
    review_all: bool = False,
    use_sheet: bool = False,
    auto_sheet: bool = False,
    auto_sheet_after: int = 8,
    monitor_sheet: bool = False,
    monitor_interval: int = 3,
    on_demand_sheet: bool = True,
    checkpoint_conf: float = 0.7,
    multi_frame: int = 1,
    diff_crop_on_stall: bool = False,
    max_task_tokens: int | None = None,
    max_task_billable_tokens: int | None = None,
    policy: Any = None,
    media_dir: Path | str | None = None,
    proxy_bridge: Any = None,
    allow_host_web: bool | None = None,
    site_pack_registry: SitePackRegistry | None = None,
    on_step_event: Callable[[dict[str, Any]], None] | None = None,
    drain_steering: Callable[[], list[str]] | None = None,
    approval_gate: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    wait_while_takeover: Callable[[], bool] | None = None,
) -> tuple[list, str]:
    """Execute `goal` on `desk` via VSCR Reflex Playbook -> 3-Ring Full-Duplex DeepSeek Loop.

    Works 100% standalone when `jev=None` (pure DeepSeek single-core).
    If `result_out` dict is passed, populates `result_out["result"]`, `result_out["playbook_hit"]`,
    `result_out["reflex_steps"]`, and `result_out["host_facts"]`.
    """
    del verify_effect, verify_threshold, verify_fail_limit, parallel_state, monitor_sheet, monitor_interval, checkpoint_conf
    if max_task_tokens is not None:
        eff_max_tokens = max(0, int(max_task_tokens))
    elif policy is not None and getattr(policy, "max_task_tokens", None) is not None:
        eff_max_tokens = max(0, int(policy.max_task_tokens))
    else:
        try:
            eff_max_tokens = max(0, int(os.environ.get("SKY_MAX_TASK_TOKENS", "0") or "0"))
        except ValueError:
            eff_max_tokens = 0

    if max_task_billable_tokens is not None:
        eff_max_billable_tokens = max(0, int(max_task_billable_tokens))
    elif policy is not None and getattr(policy, "max_task_billable_tokens", None) is not None:
        eff_max_billable_tokens = max(0, int(policy.max_task_billable_tokens))
    else:
        try:
            eff_max_billable_tokens = max(0, int(os.environ.get("SKY_MAX_TASK_BILLABLE_TOKENS", "0") or "0"))
        except ValueError:
            eff_max_billable_tokens = 0

    desk_mdir = getattr(desk, "media_dir", None)
    eff_media_dir = Path(desk_mdir) if desk_mdir else (Path(media_dir) if media_dir else None)
    cleanup_batch_pick_dir(eff_media_dir)
    if (
        store is not None
        and hasattr(store, "summarize_rescue_motor_telemetry")
        and isinstance(getattr(desk, "persona", None), dict)
    ):
        try:
            from .rescue import calibrate_biometric_persona
            tel_sum = store.summarize_rescue_motor_telemetry(tenant_id=tenant_id)
            if int(tel_sum.get("sample_count", 0)) >= 3:
                desk.persona = calibrate_biometric_persona(desk.persona, tel_sum)
        except Exception:  # noqa: BLE001
            pass
    tombstones = _make_tombstone_memory()
    try:
        grounder = create_grounder(planner, jev, tombstones=tombstones)
    except TypeError:
        grounder = create_grounder(planner, jev)
        if hasattr(grounder, "tombstones"):
            grounder.tombstones = tombstones
    history: list[dict] = list(initial_history or [])
    step_images: dict[int, Image.Image] = {}
    clipboard_history: list[str] = []
    initial_browser_urls: list[str] = [
        str(u).strip() for u in (allowed_urls or []) if str(u or "").strip().startswith(("http://", "https://"))
    ]
    known_urls: list[str] = list(allowed_urls or [])
    for _gu in re.findall(r"https?://[^\s'\"<>)\]},;]+", str(goal or ""), flags=re.IGNORECASE):
        _gu_clean = _gu.rstrip(".,;:!?)")
        if _gu_clean and _gu_clean not in known_urls:
            known_urls.append(_gu_clean)
    fetched_otps: list[str] = []
    observed_window_titles: list[str] = []
    quarantined_downloads: list[str] = []

    def _active_win_title() -> str:
        titles = (desk.window_titles() if hasattr(desk, "window_titles") else None) or []
        for t in titles:
            ts = str(t or "").strip()
            if ts:
                return ts
        return ""

    last_win_title = _active_win_title()
    if last_win_title:
        observed_window_titles.append(last_win_title)

    def _scan_download_firewall() -> list[str]:
        newly = quarantine_dangerous_downloads(eff_media_dir)
        for fn in newly:
            if fn not in quarantined_downloads:
                quarantined_downloads.append(fn)
        return newly

    def _sync_host_facts() -> None:
        _scan_download_firewall()
        cur_w = _active_win_title()
        if cur_w and cur_w not in observed_window_titles:
            observed_window_titles.append(cur_w)
        if result_out is not None:
            hf: dict[str, Any] = {
                "window_titles": list(observed_window_titles),
                "clipboard_captured": bool(clipboard_history),
                "quarantined_downloads": list(quarantined_downloads),
            }
            eff_bridge = proxy_bridge
            if eff_bridge is None:
                bridges = getattr(desk, "_bridges", None)
                if bridges:
                    eff_bridge = bridges[-1]
            if eff_bridge is not None and hasattr(eff_bridge, "get_observed_domains"):
                hf["observed_domains"] = eff_bridge.get_observed_domains()
                hf["proxy_bytes_transferred"] = int(getattr(eff_bridge, "bytes_transferred", 0))
            result_out["host_facts"] = hf

    _scan_download_firewall()
    if result_out is not None:
        result_out.setdefault("playbook_hit", False)
        result_out.setdefault("playbook_reentry", False)
        result_out.setdefault("reflex_steps", 0)
        result_out.setdefault("tombstone_hits", 0)
        result_out.setdefault("tombstones_recorded", 0)
        result_out.setdefault("input_focus_blocks", 0)
        result_out.setdefault("compound_batches", 0)
        result_out.setdefault("completion_salvaged", False)
        result_out.setdefault("result", None)
        _sync_host_facts()

    try:
        return _run_task_inner(
            desk=desk,
            planner=planner,
            jev=jev,
            goal=goal,
            grounder=grounder,
            tombstones=tombstones,
            history=history,
            step_images=step_images,
            clipboard_history=clipboard_history,
            initial_browser_urls=initial_browser_urls,
            known_urls=known_urls,
            fetched_otps=fetched_otps,
            observed_window_titles=observed_window_titles,
            initial_win_title=last_win_title,
            active_win_title_fn=_active_win_title,
            scan_download_firewall_fn=_scan_download_firewall,
            eff_max_tokens=eff_max_tokens,
            eff_max_billable_tokens=eff_max_billable_tokens,
            max_steps=max_steps,
            shots=shots,
            store=store,
            task_id=task_id,
            assignment_id=assignment_id,
            tenant_id=tenant_id,
            profile_name=profile_name,
            fleet_dedup=fleet_dedup,
            site=site,
            eff_media_dir=eff_media_dir,
            proxy=proxy,
            result_schema=result_schema,
            result_out=result_out,
            enable_playbooks=enable_playbooks,
            task_params=task_params,
            intent_override=intent_override,
            tenant_context=tenant_context,
            mailbox_fetcher=mailbox_fetcher,
            secret_resolver=secret_resolver,
            bound_credential_fields=bound_credential_fields,
            on_rescue_needed=on_rescue_needed,
            verify=verify,
            done_confidence=done_confidence,
            blocked_confidence=blocked_confidence,
            no_change_limit=no_change_limit,
            change_timeout=change_timeout,
            jev_scale=jev_scale,
            planner_jpeg_quality=planner_jpeg_quality,
            ground_low_conf=ground_low_conf,
            risk_gate=risk_gate,
            risk_threshold=risk_threshold,
            should_stop=should_stop,
            plan_batch=plan_batch,
            privacy=privacy,
            risk_review=risk_review,
            run_code_timeout=run_code_timeout,
            stream_plan=stream_plan,
            dry_run=dry_run,
            review_all=review_all,
            use_sheet=use_sheet,
            auto_sheet=auto_sheet,
            auto_sheet_after=auto_sheet_after,
            on_demand_sheet=on_demand_sheet,
            multi_frame=multi_frame,
            diff_crop_on_stall=diff_crop_on_stall,
            allow_host_web=allow_host_web,
            site_pack_registry=site_pack_registry,
            on_step_event=on_step_event,
            drain_steering=drain_steering,
            approval_gate=approval_gate,
            wait_while_takeover=wait_while_takeover,
        )
    finally:
        _sync_host_facts()


def _run_task_inner(
    *,
    desk: Desktop,
    planner: Any,
    jev: Any,
    goal: str,
    grounder: Any,
    tombstones: Any = None,
    history: list[dict],
    step_images: dict[int, Image.Image],
    clipboard_history: list[str],
    initial_browser_urls: list[str],
    known_urls: list[str],
    fetched_otps: list[str],
    observed_window_titles: list[str],
    initial_win_title: str,
    active_win_title_fn: Callable[[], str],
    scan_download_firewall_fn: Callable[[], list[str]],
    eff_max_tokens: int,
    eff_max_billable_tokens: int = 0,
    max_steps: int,
    shots: Path | None,
    store: Any,
    task_id: int | None,
    assignment_id: int | None,
    tenant_id: str,
    profile_name: str,
    fleet_dedup: bool,
    site: str,
    eff_media_dir: Path | None,
    proxy: str | None,
    result_schema: dict | None,
    result_out: dict | None,
    enable_playbooks: bool,
    task_params: dict[str, Any] | None,
    intent_override: str | None,
    tenant_context: str,
    mailbox_fetcher: Callable[[dict[str, Any]], dict[str, Any]] | None,
    secret_resolver: Callable[[str], tuple[str, dict[str, Any]]] | None,
    bound_credential_fields: list[str] | None,
    on_rescue_needed: Callable[[dict], bool] | None,
    verify: bool,
    done_confidence: float,
    blocked_confidence: float,
    no_change_limit: int,
    change_timeout: float,
    jev_scale: float,
    planner_jpeg_quality: int,
    ground_low_conf: float,
    risk_gate: bool,
    risk_threshold: float,
    should_stop: Callable[[], bool] | None,
    plan_batch: int,
    privacy: str,
    risk_review: Callable[[dict], bool] | None,
    run_code_timeout: float,
    stream_plan: bool,
    dry_run: bool,
    review_all: bool,
    use_sheet: bool,
    auto_sheet: bool,
    auto_sheet_after: int,
    on_demand_sheet: bool,
    multi_frame: int,
    diff_crop_on_stall: bool,
    allow_host_web: bool | None = None,
    site_pack_registry: SitePackRegistry | None = None,
    on_step_event: Callable[[dict[str, Any]], None] | None = None,
    drain_steering: Callable[[], list[str]] | None = None,
    approval_gate: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    wait_while_takeover: Callable[[], bool] | None = None,
) -> tuple[list, str]:
    last_win_title = initial_win_title

    def _emit_ws(event_payload: dict[str, Any]) -> None:
        if on_step_event is not None:
            try:
                on_step_event(event_payload)
            except Exception:  # noqa: BLE001
                pass

    _BROWSER_CHROME_TARGET_RE = re.compile(
        r"(?:address\s+bar|url\s+bar|omnibox|location\s+bar|search\s+bar|reload|refresh|try\s+again|back\s+button|forward\s+button|new\s+tab|地址栏|搜索栏|刷新|重试)",
        re.IGNORECASE,
    )
    _MENU_CHROME_TARGET_RE = re.compile(
        r"(?:more\s+(?:menu|options)|three[\s-]?dots|⋯|\.\.\.|overflow\s+menu|context\s+menu|"
        r"reply\s+icon|speech[\s-]?bubble|\bshare(?:\s+icon|\s+button|\s+menu)?\b|"
        r"\boptions(?:\s+menu|\s+button)?\b|更多菜单|三个点|分享按钮|选项菜单)",
        re.IGNORECASE,
    )
    _ORCH_REDLINE_TARGET_RE = re.compile(
        r"(?:\bdelete\s+(?:my\s+|your\s+|this\s+)?account\b|\bdelete\b|\bremove\s+(?:my\s+|your\s+|this\s+)?account\b"
        r"|\bclose\s+(?:my\s+|your\s+|this\s+)?account\b|\bdeactivate(?:\s+account)?\b"
        r"|\blog\s*out\b|\bsign\s*out\b|\bcheck\s*out\b|\bplace\s+(?:your\s+)?order\b|\bsubmit\s+order\b"
        r"|\bpay(?:\s+now)?\b|\bconfirm\s+(?:and\s+)?pay(?:ment)?\b|\bpurchase\b|\bbuy\s+now\b"
        r"|\bdisable\s+(?:2fa|two[- ]factor|mfa)\b|\bremove\s+two[- ]factor\b"
        r"|注销|删除账号|删除账户|退出登录|退出账号|登出|确认支付|立即付款|立即支付|确认付款|支付|付款|结账|转账|提交订单|关闭两步验证)",
        re.IGNORECASE,
    )

    def _is_outbound_sensitive_target(label: str) -> bool:
        raw_l = str(label or "")
        # Strip URLs first so paths like `/forms/post` never falsely trigger `\bpost\b`!
        cleaned = re.sub(r"https?://\S+", "", raw_l)
        cleaned = re.sub(r"[a-z0-9.-]+\.[a-z]{2,}/\S*", "", cleaned, flags=re.IGNORECASE)
        if _MENU_CHROME_TARGET_RE.search(cleaned) and not _ORCH_REDLINE_TARGET_RE.search(cleaned):
            return False
        if _BROWSER_CHROME_TARGET_RE.search(cleaned) and not _ORCH_REDLINE_TARGET_RE.search(cleaned) and not re.search(
            r"(?:\bsubmit\b|提交)",
            cleaned,
            re.IGNORECASE,
        ):
            return False
        # Plain input-focus targets (e.g. `E-mail address 输入框`, `Post text input`, `What's happening? text editor placeholder`) are NEVER outbound submit buttons!
        if re.search(
            r"(?:text\s+input|input\s+field|input\s+box|textarea|text\s+area|"
            r"text\s+editor|editor\s+placeholder|placeholder\s+area|composer\s+(?:editor|input|placeholder)|"
            r"what'?s\s+happening|what\s+is\s+happening|输入框|文本框|输入栏)",
            cleaned,
            re.IGNORECASE,
        ) and not (
            _ORCH_REDLINE_TARGET_RE.search(cleaned)
            or re.search(r"(?:\bbutton\b|\bbtn\b|按钮)", cleaned, re.IGNORECASE)
        ):
            return False
        if _ORCH_REDLINE_TARGET_RE.search(cleaned):
            return True
        return bool(
            re.search(
                r"(?:\bpost\b|\bpublish\b|\btweet\b|\breply\b|\bcomment\b|\bsend\b|\bdm\b|\bmessage\b|(?<!e-)\bmail\b|"
                r"\bsave\b|\bsubmit\b|"
                r"发帖|发布|发表|发送|评论|回复|私信|发邮件|保存|提交|群发)",
                cleaned,
                re.IGNORECASE,
            )
        )

    _OUTBOUND_SUBMIT_HOTKEYS = frozenset({
        "ctrl+enter", "control+enter", "ctrl+return", "control+return",
        "meta+enter", "meta+return", "cmd+enter", "cmd+return",
    })
    _NON_OUTBOUND_INPUT_TARGET_RE = re.compile(
        r"(?:\bsearch\b|\bfilter\b|\bquery\b|\bpassword\b|\bpasscode\b|\botp\b|\btotp\b|\bverification\s+code\b|搜索|查找|筛选|密码|验证码)",
        re.IGNORECASE,
    )
    _EXPLICIT_OUTBOUND_INPUT_TARGET_RE = re.compile(
        r"(?:\breply\b|\bcomment\b|\bpost\b|\bcompose\b|\bcomposer\b|\btweet\b|回复|评论|正文|发帖|写评论|私信)",
        re.IGNORECASE,
    )
    _COMPOSER_TOOLBAR_TARGET_RE = re.compile(
        r"(?:\bemoji\b|\bgif\b|\bpoll\b|\bmedia\b|\bimage\b|\bphoto\b|\bvideo\b|\battach\b|\bupload\b|"
        r"\bhashtag\b|\btopic\b|\btag\b|\bflair\b|\bmention\b|\bschedule\b|\blocation\b|"
        r"\bbold\b|\bitalic\b|\bformat\b|\btoolbar\b|"
        r"表情|话题|标签|图片|照片|视频|上传|附件|投票|定位|加粗|斜体|格式|工具栏)",
        re.IGNORECASE,
    )
    _SUBMIT_OR_CANCEL_TARGET_RE = re.compile(
        r"(?:\bpost\b|\bpublish\b|\btweet\b|\breply\b|\bcomment\b|\bsend\b|\bsubmit\b|\bsave\b|"
        r"\bcancel\b|\bdiscard\b|\bclose\b|\bconfirm\b|\bnext\b|\bcontinue\b|\blog\s*in\b|\bsign\s*in\b|"
        r"\bsearch\b|\border\b|\bcheckout\b|\bregister\b|\bsign\s*up\b|\bcreate\b|\badd\s+to\s+cart\b|\bplace\b|\bdelete\b|"
        r"发帖|发布|发表|回复|评论|发送|提交|保存|取消|放弃|关闭|确认|下一步|继续|登录|搜索|下单|结账|注册|创建|删除)",
        re.IGNORECASE,
    )

    def _is_sensitive_action_kind(
        act_dict: dict[str, Any],
        target_lbl: str,
        merged_st: str,
        *,
        draft_open: bool = False,
    ) -> str | None:
        ak = str(act_dict.get("type") or "")
        if merged_st == "risk_action":
            return "risk_action"
        if ak == "call_skill":
            sn = str(act_dict.get("skill") or "").lower()
            if any(k in sn for k in ("post", "publish", "reply", "comment", "send", "dm", "mail")):
                return "social_skill"
        if ak == "press":
            norm_pk = str(act_dict.get("key") or "").lower().replace(" ", "")
            if draft_open and norm_pk in _OUTBOUND_SUBMIT_HOTKEYS:
                return "outbound_submit"
        if ak in ("click", "double_click"):
            if act_dict.get("is_text_input") is True and not (
                _ORCH_REDLINE_TARGET_RE.search(target_lbl)
                or re.search(r"(?:\bbutton\b|\bbtn\b|按钮)", target_lbl, re.IGNORECASE)
            ):
                return None
            if _is_outbound_sensitive_target(target_lbl):
                return "outbound_submit"
        if ak == "type" and (
            bool(re.search(r"(?:\breply\b|\bcomments?\b|\bdm\b|\bmessage\b|\bcomposer\b|评论|回复|私信|发帖|正文|留言)", target_lbl, re.IGNORECASE))
            or (
                bool(re.search(r"(?:评论|回复|私信|发帖|留言|草稿)", goal))
                and bool(re.search(r"(?:textarea|instructions|notes|文本域|备注|说明)", target_lbl, re.IGNORECASE))
                and len(str(act_dict.get("text") or "").strip()) >= 4
            )
        ):
            return "outbound_draft"
        return None

    def _spindle_interrupt() -> bool:
        if should_stop is not None and should_stop():
            return True
        if hasattr(desk, "human_moved") and desk.human_moved():
            return True
        if hasattr(desk, "abrupt_overlay_detected") and desk.abrupt_overlay_detected():
            return True
        return False

    def record(step_no: int, action: dict, *, grounded=None, outcome=None,
               before_path=None, after_path=None, latency_ms=None):
        if store is not None and task_id is not None and hasattr(store, "add_step"):
            store.add_step(
                task_id, step_no, action, assignment_id=assignment_id,
                grounded=grounded, outcome=outcome,
                before_path=before_path, after_path=after_path, latency_ms=latency_ms,
            )

    # ---- Hydrate immutable cross-task `SiteAtlas` prefix once per run ----
    site_skills: list[dict[str, Any]] = []
    if store is not None and hasattr(store, "list_visual_skills") and site:
        try:
            try:
                site_skills = store.list_visual_skills(site, tenant_id=tenant_id, promoted_only=True)
            except TypeError:
                site_skills = store.list_visual_skills(site, tenant_id=tenant_id)
        except Exception:  # noqa: BLE001
            site_skills = []
    site_atlas_str = format_site_atlas_block(site, site_skills) if site else ""
    if site and site_pack_registry is not None:
        try:
            pack_block = site_pack_registry.get_prompt_block(tenant_id, site)
            if pack_block:
                site_atlas_str = f"{site_atlas_str}\n\n{pack_block}".strip() if site_atlas_str else pack_block
        except Exception:  # noqa: BLE001
            pass
    if bound_credential_fields:
        cred_notice = (
            f"BOUND CREDENTIAL VAULT: fields={json.dumps(list(bound_credential_fields))} -> "
            "click input with is_text_input=true then use `type_secret` / `type_totp` "
            "(never request human rescue for 6-digit Authenticator 2FA when `totp` is bound)."
        )
        tenant_context = f"{tenant_context}\n{cred_notice}".strip() if tenant_context else cred_notice

    container_media_dir = str(getattr(desk, "container_media_dir", None) or "/workspace/media")
    if eff_media_dir is not None and eff_media_dir.exists():
        staged_names = sorted(
            f.name
            for f in eff_media_dir.iterdir()
            if f.is_file() and not f.name.startswith(".") and not f.name.endswith((".crdownload", ".part"))
        )[:30]
        if staged_names:
            media_notice = (
                f"STAGED MEDIA IN {container_media_dir}: {json.dumps(staged_names, ensure_ascii=False)} -> "
                "once the OS file chooser opens, call `file_dialog_pick` with `filenames`."
            )
            tenant_context = f"{tenant_context}\n{media_notice}".strip() if tenant_context else media_notice

    sent_replies: list[str] = []
    if store is not None and hasattr(store, "list_recent_interactions"):
        try:
            recent_ints = store.list_recent_interactions(tenant_id, site=site, limit=30)
            for it in recent_ints:
                r_prev = str(it.get("reply_text") or "").strip()
                if len(r_prev) >= 12 and r_prev not in sent_replies:
                    sent_replies.append(r_prev)
        except Exception:  # noqa: BLE001
            pass
    task_session_replies: list[str] = []
    recorded_ledger_this_task = False
    last_clicked_target = ""
    last_input_miss_reground = False
    all_typed_texts: list[str] = []
    last_typed_draft = ""
    last_typed_was_non_outbound = False
    select_all_armed = False

    def _infer_active_thread_key(
        call_args_map: dict[str, Any] | None = None,
        anchor_box_01: dict[str, float] | None = None,
        cur_img: Image.Image | None = None,
    ) -> tuple[str, str]:
        """Return `(target_key, best_url)` for the thread currently being replied to."""
        if call_args_map:
            for uk in ("target_url", "post_url", "thread_url", "url"):
                u_val = str(call_args_map.get(uk) or "").strip()
                if u_val.startswith(("http://", "https://")):
                    return canonical_interaction_target_key(site, u_val), u_val
        if hasattr(desk, "read_clipboard"):
            live_clip = str(desk.read_clipboard() or "").strip()
            if live_clip.startswith(("http://", "https://")):
                return canonical_interaction_target_key(site, live_clip), live_clip
        for clip_u in reversed(clipboard_history):
            cu = str(clip_u or "").strip()
            if cu.startswith(("http://", "https://")):
                return canonical_interaction_target_key(site, cu), cu
        for ku in reversed(known_urls):
            kus = str(ku or "").strip()
            if kus.startswith(("http://", "https://")):
                # Only treat deep thread/post paths (depth >= 2 segments) as specific item targets, never bare homepages!
                from urllib.parse import urlparse as _urlparse
                segs = [sg for sg in (_urlparse(kus).path or "").split("/") if sg]
                if len(segs) >= 2:
                    return canonical_interaction_target_key(site, kus), kus
        if anchor_box_01 is not None and cur_img is not None:
            card_txt = _run_crop_ocr(cur_img, anchor_box_01, pad_px=2).strip()
            for ln in card_txt.splitlines():
                clean_ln = re.sub(r"\s+", " ", ln).strip()
                if len(clean_ln) >= 10:
                    return canonical_interaction_target_key(site, clean_ln), ""
        return "", ""

    def _persist_task_interaction_if_needed(final_res: Any = None, *, cur_pil: Image.Image | None = None) -> None:
        nonlocal recorded_ledger_this_task
        if recorded_ledger_this_task:
            return
        res_url = ""
        if isinstance(final_res, dict):
            for k_u, v_u in final_res.items():
                if isinstance(v_u, str) and v_u.startswith(("http://", "https://")):
                    res_url = v_u
                    break
        t_key, best_u = _infer_active_thread_key({"url": res_url} if res_url else None)
        eff_url = res_url or best_u
        reply_body = task_session_replies[-1] if task_session_replies else (all_typed_texts[-1] if all_typed_texts else "")
        if not eff_url and not reply_body:
            return
        goal_and_target = f"{goal} {last_clicked_target}"
        is_delete_goal = bool(re.search(r"(\bdelete\b|\bremove\b|\bdiscard\b|\bunpost\b|删除|移除|撤回)", goal_and_target, re.IGNORECASE))
        is_reply_goal = bool(re.search(r"(\breply\b|\bcomment\b|回复|评论)", goal_and_target, re.IGNORECASE))
        if is_delete_goal and not task_session_replies:
            act_k = "delete"
        elif task_session_replies or is_reply_goal:
            act_k = "reply"
        elif reply_body:
            act_k = "post"
        else:
            act_k = "share_link"
        tp = task_params if isinstance(task_params, dict) else {}
        pub_gid = str(tp.get("publish_group_id") or "").strip()
        pub_nid = str(tp.get("publish_node_id") or "").strip()
        if act_k == "share_link" and not pub_nid and not pub_gid:
            eff_prof = (profile_name or "").strip()
            eff_dom = normalize_site_domain(site or eff_url or "")
            if eff_prof == "ws-default" or eff_dom not in _SOCIAL_TELEMETRY_SITES:
                return
        lead_id_val = int(tp["lead_id"]) if tp.get("lead_id") is not None else None
        author_h = str(tp.get("author_handle") or "").strip()
        if eff_url and act_k in ("post", "reply"):
            if isinstance(final_res, dict):
                final_res.setdefault("release_url", eff_url)
            if result_out is not None:
                result_out.setdefault("release_url", eff_url)
                result_out.setdefault("armed_at_ts", time.time())
                if isinstance(result_out.get("result"), dict):
                    result_out["result"].setdefault("release_url", eff_url)
        # Publish-group nodes are authoritatively recorded by `publish_engine._record_published_node_telemetry`;
        # skip `store.record_interaction` here so the ledger never gets duplicate rows!
        if pub_nid:
            recorded_ledger_this_task = True
            return
        if store is None or not hasattr(store, "record_interaction"):
            return
        try:
            rec_kwargs: dict[str, Any] = {
                "tenant_id": tenant_id,
                "profile": profile_name or "default",
                "site": site or "generic",
                "action_kind": act_k,
                "target_key": t_key,
                "target_url": eff_url,
                "reply_text": reply_body,
                "task_id": task_id,
            }
            if pub_gid:
                rec_kwargs["publish_group_id"] = pub_gid
                rec_kwargs["post_group_id"] = pub_gid
            if pub_nid:
                rec_kwargs["publish_node_id"] = pub_nid
            if lead_id_val is not None:
                rec_kwargs["lead_id"] = lead_id_val
            if author_h:
                rec_kwargs["author_handle"] = author_h
            iid = store.record_interaction(**rec_kwargs)
            recorded_ledger_this_task = True
            if act_k in ("post", "reply") and iid:
                # Stamp T+0 inline verification if screen frame is available
                if cur_pil is not None and hasattr(store, "update_interaction_verification"):
                    try:
                        t0_ocr = ocr_text_for_verification(cur_pil) or ""
                        t0_cls = classify_creator_manage_ocr(t0_ocr)
                        raw_m = t0_cls.get("metrics") or {}
                        clean_m = {k: v for k, v in raw_m.items() if v is not None}
                        st_map = {
                            "live_confirmed": "published",
                            "shadow_or_rejected": "shadow_or_rejected",
                            "draft_or_failed": "draft_or_failed",
                            "under_review": "under_review",
                        }
                        live_st = st_map.get(str(t0_cls.get("status") or ""), "submitted")
                        if live_st != "submitted" or clean_m:
                            store.update_interaction_verification(
                                int(iid),
                                live_status=live_st,
                                metrics=clean_m or None,
                                target_url=eff_url or None,
                                tenant_id=tenant_id,
                                verify_stage="T+0_inline",
                            )
                    except Exception:  # noqa: BLE001
                        pass
                # Schedule follow-up verification jobs for standalone posts (publish_group nodes schedule in publish_engine)
                if eff_url and not pub_gid and hasattr(store, "enqueue_verification_job"):
                    try:
                        sched = plan_verification_schedule(site or "generic", role="single")
                        for chk in sched.get("checks") or []:
                            store.enqueue_verification_job(
                                tenant_id=tenant_id,
                                interaction_id=int(iid),
                                profile=profile_name or "default",
                                site=site or "generic",
                                target_url=eff_url,
                                stage=str(chk["stage"]),
                                mode=str(chk.get("mode") or "creator_manage_ocr"),
                                due_ts=float(chk["run_at"]),
                            )
                    except Exception:  # noqa: BLE001
                        pass
        except Exception:  # noqa: BLE001
            pass

    # ---- Ring 0: VSCR Zero-Token Dual-Artifact Playbook Reflex Execution --
    vp_bucket = format_viewport_bucket((desk.width, desk.height))
    pb_id, auto_sig, pb_params = extract_intent_and_params(site, goal)
    intent_sig = (intent_override or auto_sig).strip()
    if task_params:
        for k, v in task_params.items():
            if v is not None:
                pb_params[str(k)] = str(v)

    _mission_mode = str((task_params or {}).get("mission_mode") or "").strip().lower()
    eff_enable_playbooks = bool(enable_playbooks) and _mission_mode not in (
        "radar_scout",
        "notifications",
        "verify_metrics",
    )

    existing_pb = None
    active_pb = None
    run_pb_params = dict(pb_params)
    reflex_extract_only = False
    playbook_handoff_step: int | None = None
    did_playbook_reentry = False
    active_sop = ""
    runner = ReflexRunner(should_stop=should_stop)

    if eff_enable_playbooks and not history and not dry_run and store is not None:
        if hasattr(store, "find_compatible_playbook"):
            try:
                existing_pb = store.find_compatible_playbook(
                    site or "generic", intent_sig, tenant_id=tenant_id, viewport_bucket=vp_bucket
                )
            except Exception:  # noqa: BLE001
                existing_pb = None
        elif hasattr(store, "get_playbook"):
            try:
                existing_pb = store.get_playbook(
                    site or "generic", intent_sig, tenant_id=tenant_id, viewport_bucket=vp_bucket
                )
            except TypeError:
                try:
                    existing_pb = store.get_playbook(site or "generic", intent_sig, tenant_id=tenant_id)
                except TypeError:
                    existing_pb = store.get_playbook(site or "generic", intent_sig)
            except Exception:  # noqa: BLE001
                existing_pb = None

    if existing_pb is not None:
        run_pb_params = _bridge_playbook_params(
            str(existing_pb.get("intent_sig") or ""), intent_sig, pb_params
        )
        # Shuffle commutative input pairs AT MOST ONCE per task and pin `active_pb` for initial + re-entry runs!
        active_pb = (
            {
                **existing_pb,
                "steps": shuffle_commutative_input_pairs(
                    list(existing_pb.get("steps") or []), rng=runner.rng
                ),
            }
            if bool(task_params)
            else existing_pb
        )
        pb_status, pb_hist, pb_meta = runner.run(
            desk,
            active_pb,
            run_pb_params,
            media_dir=container_media_dir,
            mailbox_fetcher=mailbox_fetcher,
            secret_resolver=secret_resolver,
            shuffle_inputs=False,
            goal=goal,
            approval_gate=approval_gate,
            site=site or "generic",
            profile_name=profile_name or "default",
        )
        clipboard_history.extend(pb_meta.get("clipboard_history") or [])
        if pb_meta.get("step_images"):
            step_images.update(pb_meta["step_images"])
        for entry in pb_hist:
            e_txt = (entry.get("action") or {}).get("text")
            if e_txt and len(str(e_txt).strip()) >= 8:
                all_typed_texts.append(str(e_txt))
            v_u = (entry.get("outcome") or {}).get("verify_url")
            if v_u:
                known_urls.append(str(v_u))
            history.append(entry)
            record(entry["step"], entry["action"], grounded=entry.get("grounded"), outcome=entry.get("outcome"))
        if result_out is not None:
            result_out["reflex_steps"] = len(pb_hist)
        if pb_status == "done":
            pb_owner_tid = str(existing_pb.get("tenant_id") or tenant_id)
            if store is not None and hasattr(store, "record_playbook_run"):
                try:
                    store.record_playbook_run(existing_pb["playbook_id"], hit=True, tenant_id=pb_owner_tid)
                except TypeError:
                    store.record_playbook_run(existing_pb["playbook_id"], hit=True)
            if result_out is not None:
                result_out["playbook_hit"] = True
                if pb_owner_tid == PUBLIC_REFLEX_TENANT:
                    result_out["public_reflex_hit"] = True
            _emit_ws({
                "phase": "vscr_hit",
                "playbook_hit": True,
                "reflex_steps": len(pb_hist),
                "public_reflex_hit": pb_owner_tid == PUBLIC_REFLEX_TENANT,
                "summary": f"VSCR 条件反射命中：本地零 Token 回放 {len(pb_hist)} 步",
            })
            if not result_schema:
                _persist_task_interaction_if_needed()
                return history, "done"
            # Structured `result_schema` requested: UI steps ran in 0 Tokens; let Fast Brain extract & verify final JSON!
            reflex_extract_only = True
        elif pb_status == "cooldown":
            if result_out is not None:
                result_out["cooldown_retry_s"] = int(pb_meta.get("retry_after_s") or 180)
                result_out["cooldown_reason"] = str(pb_meta.get("reason") or "rate_limited")
            return history, "cooldown"
        elif pb_status == "stopped":
            return history, "blocked"
        else:
            # `handoff` -> fall through to DeepSeek Fast Brain armed with `SemanticSOP` + Partial-Step Re-entry!
            playbook_handoff_step = int(pb_meta.get("handoff_step", len(pb_hist)))
            active_sop = str(existing_pb.get("semantic_sop") or "")
            pb_owner_tid = str(existing_pb.get("tenant_id") or tenant_id)
            # Never allow an external tenant's mismatch to degrade or poison a shared `__public__` playbook!
            if pb_owner_tid == tenant_id:
                existing_pb["runs"] = int(existing_pb.get("runs", 0)) + 1
                existing_pb["fallbacks"] = int(existing_pb.get("fallbacks", 0)) + 1
                if store is not None and hasattr(store, "record_playbook_run"):
                    try:
                        store.record_playbook_run(existing_pb["playbook_id"], hit=False, tenant_id=tenant_id)
                    except TypeError:
                        store.record_playbook_run(existing_pb["playbook_id"], hit=False)

    # ---- Ring 1/2/3: Software Full-Duplex Loop ----------------------------
    pending: list[dict] = []
    no_change_streak = 0
    premature_done = 0
    repeat_streak = 0
    recent_sigs: list[str] = []
    checkpoint_steps_elapsed = 0
    if reflex_extract_only:
        focus_hint = (
            "Visual playbook executed all UI navigation steps; inspect the final screen/clipboard and emit done "
            "with the required result JSON if the goal is complete, or take corrective steps if needed."
        )
    elif playbook_handoff_step is not None and active_pb is not None:
        total_pb = len(active_pb.get("steps") or [])
        focus_hint = (
            f"{active_sop}\n"
            f"Visual playbook paused before step {playbook_handoff_step + 1}/{total_pb}. "
            "If an unexpected popup/banner/overlay blocks the target, dismiss ONLY the obstacle in 1 step."
        ).strip()
    else:
        focus_hint = ""
    last_pil: Image.Image | None = None
    last_frame_jpeg: bytes | None = None
    last_acted_frame_jpeg: bytes | None = None
    last_approx_roi: tuple[float, float, float, float] | None = None
    last_acted_roi: tuple[float, float, float, float] | None = None
    last_click_xy: tuple[float, float] | None = None
    last_input_click_xy: tuple[float, float] | None = None
    last_typed_xy: tuple[float, float] | None = None
    last_approved_outbound_text: str | None = None
    turbo_rej_streak: int = 0
    last_turbo_rej_core: str = ""
    pending_zoom_frame: bytes | None = None
    input_focused: bool = False
    focus_verified: bool = False
    composer_click_focused: bool = False
    tab_focus_armed: bool = False
    focus_win_title: str = ""
    focus_win_id: int | None = None
    last_click_cache_key: str = ""
    last_input_cache_key: str = ""
    address_bar_armed: bool = False
    verified_address_bar_url: str = ""
    unsubmitted_draft_open: bool = False
    changed_since_premature_done: bool = True
    pending_nav_brake_reason: str = ""
    tombstone_escalate_next: bool = False
    emitted_terminal_cues: set[str] = set()
    last_strategist_step: int = -99
    strategist_calls: int = 0
    recent_spatial_clicks: list[tuple[int, float, float]] = []

    def _record_tombstone(
        img_or_dh: Image.Image | str | bytes,
        x_px: float,
        y_px: float,
        *,
        target_str: str = "",
        reason: str = "no_change",
        cache_key: str = "",
    ) -> None:
        nonlocal tombstone_escalate_next
        if tombstones is not None and hasattr(tombstones, "record_dead_point"):
            try:
                tombstones.record_dead_point(
                    img_or_dh,
                    float(x_px) / max(1, int(desk.width)),
                    float(y_px) / max(1, int(desk.height)),
                    target=target_str,
                    reason=reason,
                )
                if result_out is not None:
                    result_out["tombstones_recorded"] = int(result_out.get("tombstones_recorded", 0)) + 1
            except Exception:  # noqa: BLE001
                pass
        tombstone_escalate_next = True
        if cache_key:
            _box_cache_invalidate(store, cache_key)

    def _compile_and_persist_artifacts() -> None:
        pb_is_own = bool(existing_pb and str(existing_pb.get("tenant_id") or tenant_id) == tenant_id)
        pb_degraded = bool(
            pb_is_own
            and int(existing_pb.get("runs", 0)) >= 3
            and (int(existing_pb.get("fallbacks", 0)) / max(1, int(existing_pb.get("runs", 0)))) >= 0.60
        )
        should_compile_pb = (
            eff_enable_playbooks
            and store is not None
            and hasattr(store, "save_playbook")
            and (not did_playbook_reentry or pb_degraded)
            and not reflex_extract_only
        )
        want_skills = bool(
            store is not None
            and hasattr(store, "upsert_visual_skill")
            and not did_playbook_reentry
            and not reflex_extract_only
        )
        if not (should_compile_pb or want_skills):
            return
        try:
            next_ver = (int(existing_pb.get("version", 0)) + 1) if pb_is_own else 1
            pb = compile_playbook_from_run(
                site or "generic",
                goal,
                history,
                step_images=step_images,
                viewport=(desk.width, desk.height),
                version=next_ver,
                explicit_intent_sig=intent_sig,
                explicit_params=pb_params,
                dynamic_otps=fetched_otps,
            )
            if pb is not None:
                # Guard against hybrid `did_playbook_reentry` runs ever overwriting `existing_pb` with a truncated/collapsed step list!
                if should_compile_pb and did_playbook_reentry and existing_pb is not None:
                    old_req = sum(1 for s in (existing_pb.get("steps") or []) if not s.get("optional"))
                    new_req = sum(1 for s in (pb.get("steps") or []) if not s.get("optional"))
                    if new_req < old_req:
                        should_compile_pb = False
                if should_compile_pb:
                    try:
                        store.save_playbook(pb, tenant_id=tenant_id)
                    except TypeError:
                        store.save_playbook(pb)
                if want_skills:
                    for sk_def in pb.get("mined_skills") or []:
                        try:
                            try:
                                store.upsert_visual_skill(
                                    tenant_id,
                                    site or "generic",
                                    sk_def,
                                    viewport=(desk.width, desk.height),
                                    mined=True,
                                )
                            except TypeError:
                                store.upsert_visual_skill(
                                    tenant_id,
                                    site or "generic",
                                    sk_def,
                                    viewport=(desk.width, desk.height),
                                )
                        except Exception:  # noqa: BLE001
                            pass
        except Exception:  # noqa: BLE001
            pass

    def _enforce_pre_typing_gate(
        act_kind: str,
        *,
        pre_pil: Image.Image | None,
        is_clear_first: bool = False,
    ) -> dict[str, Any] | None:
        """Hard Bone #2 Gate before `clear_first` (`Ctrl+A`), `type`, `type_secret`, `type_totp`, or bare hotkeys."""
        nonlocal input_focused, focus_verified, composer_click_focused, tab_focus_armed
        nonlocal address_bar_armed, last_input_miss_reground, last_approx_roi, last_input_click_xy
        nonlocal focus_win_title, focus_win_id, tombstone_escalate_next

        # Check ① Unexpected Modal / Overlay / Window Focus-Steal Veto
        raw_overlay_attr = bool(getattr(desk, "_abrupt_overlay", False))
        overlay_fired = bool(
            (hasattr(desk, "abrupt_overlay_detected") and desk.abrupt_overlay_detected(clear=True))
            or raw_overlay_attr
        )
        if raw_overlay_attr:
            try:
                desk._abrupt_overlay = False
            except Exception:  # noqa: BLE001
                pass
        cur_wt = active_win_title_fn()
        cur_wid = desk.active_window_id() if hasattr(desk, "active_window_id") else None
        win_stole = bool(
            (focus_win_title and cur_wt and cur_wt != focus_win_title)
            or (focus_win_id is not None and cur_wid is not None and cur_wid != focus_win_id)
        )
        if overlay_fired or win_stole:
            input_focused = False
            focus_verified = False
            composer_click_focused = False
            tab_focus_armed = False
            address_bar_armed = False
            tombstone_escalate_next = True
            pending.clear()
            _drain_stream()
            if result_out is not None:
                result_out["overlay_focus_vetoes"] = int(result_out.get("overlay_focus_vetoes", 0)) + 1
            return {
                "ok": False,
                "changed": False,
                "vetoed": True,
                "blocked": "unexpected_overlay_stole_focus",
                "error": "unexpected_overlay_stole_focus",
            }

        # Check ② Verified Input Focus
        if address_bar_armed:
            return None

        has_focus_sensors = bool(
            hasattr(desk, "cursor_shape")
            or getattr(desk, "cursor_focus_verify", False)
            or getattr(desk, "xd", None) is not None
        )
        cur_shape = str(desk.cursor_shape() or "") if hasattr(desk, "cursor_shape") else ""
        if tab_focus_armed:
            if (not has_focus_sensors) or cur_shape in ("ibeam", "wait", "") or focus_verified:
                return None

        if not has_focus_sensors:
            if input_focused or composer_click_focused:
                return None
        else:
            strict_x11_gate = bool(getattr(desk, "xd", None) is not None or getattr(desk, "cursor_focus_verify", False))
            if input_focused and focus_verified:
                return None
            if (
                not strict_x11_gate
                and cur_shape == "ibeam"
                and (input_focused or composer_click_focused or last_approx_roi is not None or act_kind in ("type_secret", "type_totp"))
            ):
                return None

            # One bounded inside-box `probe_ibeam_input_focus` strictly within `refine_text_input_box` (`AGENTS.md` #10)
            if last_approx_roi is not None:
                refined_b01 = _refine_input_box(pre_pil, list(last_approx_roi))
                pcx, pcy = _center(refined_b01, desk.width, desk.height)
                if last_input_click_xy is not None:
                    rl_px = refined_b01["left"] * desk.width
                    rr_px = refined_b01["right"] * desk.width
                    rt_px = refined_b01["top"] * desk.height
                    rb_px = refined_b01["bottom"] * desk.height
                    pcx = max(rl_px + 2.0, min(max(rl_px + 2.0, rr_px - 2.0), last_input_click_xy[0]))
                    pcy = max(rt_px + 2.0, min(max(rt_px + 2.0, rb_px - 2.0), last_input_click_xy[1]))
                pre_probe_pil = desk.get_pil_image() if hasattr(desk, "get_pil_image") else pre_pil
                px_p, py_p, shifted_b, reclicked = probe_ibeam_input_focus(
                    desk, refined_b01, pcx, pcy, base_seq=None
                )
                post_shape = str(desk.cursor_shape() or "") if hasattr(desk, "cursor_shape") else ""
                post_probe_pil = desk.get_pil_image() if hasattr(desk, "get_pil_image") else None
                probe_diff = _compute_roi_focus_diff_px(pre_probe_pil, post_probe_pil, list(last_approx_roi))
                ibeam_ok = post_shape == "ibeam" and _verify_genuine_editable_ibeam(
                    desk,
                    post_probe_pil or pre_probe_pil,
                    list(last_approx_roi),
                    shifted_b,
                    px_p,
                    py_p,
                    probe_diff,
                    target_hint=last_clicked_target,
                )
                if ibeam_ok or (reclicked and probe_diff >= 6):
                    input_focused = True
                    focus_verified = True
                    last_approx_roi = (
                        shifted_b["left"], shifted_b["top"], shifted_b["right"], shifted_b["bottom"]
                    )
                    last_input_click_xy = (float(px_p), float(py_p))
                    focus_win_title = active_win_title_fn()
                    focus_win_id = desk.active_window_id() if hasattr(desk, "active_window_id") else None
                    return None

        # Still unconfirmed -> HARD-BLOCK `Ctrl+A` and printable typing + record tombstone!
        del is_clear_first
        if last_input_click_xy is not None and pre_pil is not None:
            _record_tombstone(
                pre_pil,
                last_input_click_xy[0],
                last_input_click_xy[1],
                target_str=last_clicked_target,
                reason="input_focus_unverified",
                cache_key=last_input_cache_key,
            )
        elif last_approx_roi is not None and pre_pil is not None:
            mcx = (last_approx_roi[0] + last_approx_roi[2]) * 0.5 * desk.width
            mcy = (last_approx_roi[1] + last_approx_roi[3]) * 0.5 * desk.height
            _record_tombstone(
                pre_pil,
                mcx,
                mcy,
                target_str=last_clicked_target,
                reason="input_focus_unverified",
                cache_key=last_input_cache_key,
            )
        input_focused = False
        focus_verified = False
        composer_click_focused = False
        tab_focus_armed = False
        last_input_miss_reground = True
        tombstone_escalate_next = True
        pending.clear()
        _drain_stream()
        if result_out is not None:
            result_out["input_focus_blocks"] = int(result_out.get("input_focus_blocks", 0)) + 1
        if act_kind in ("type_secret", "type_totp") and last_input_click_xy is None:
            return {"ok": False, "changed": False, "error": "unfocused_secret_field_refused"}
        return {
            "ok": False,
            "changed": False,
            "error": "input_focus_unverified: click inside the editable input core with is_text_input=true before typing",
        }

    sheet = None
    if store is not None and task_id is not None and hasattr(store, "get_sheet"):
        try:
            sheet = store.get_sheet(task_id)
        except Exception:  # noqa: BLE001
            sheet = None
    if use_sheet and sheet is None and hasattr(planner, "plan_sheet") and verify:
        try:
            f0 = desk.get_frame(fmt="jpeg", quality=planner_jpeg_quality, max_width=1024) \
                if hasattr(desk, "get_frame") else prepare_planner_jpeg(desk.grab(fmt="jpeg"))
            try:
                cps = planner.plan_sheet(goal, f0, high_effort=False, tenant_context=tenant_context)
            except TypeError:
                cps = planner.plan_sheet(goal, f0, high_effort=False)
            if cps and cps.get("checkpoints"):
                sheet = new_sheet(goal, cps["checkpoints"])
                if store is not None and task_id is not None and hasattr(store, "set_sheet"):
                    store.set_sheet(task_id, sheet)
        except Exception:  # noqa: BLE001
            sheet = None

    stream_q = None
    prev_frames: list[bytes] = []

    def _drain_stream():
        nonlocal stream_q
        if stream_q is not None:
            while True:
                try:
                    it = stream_q.get_nowait()
                except Exception:  # noqa: BLE001
                    break
                if it is None:
                    break
            stream_q = None

    def _handle_human_rescue(reason: str, state_info: Any = None, step_no: int = -1) -> bool:
        """Invoke live frozen rescue handler if attached; returns True if human solved & resumed."""
        if on_rescue_needed is None:
            return False
        pending.clear()
        _drain_stream()
        resumed = bool(on_rescue_needed({"reason": reason, "state": state_info, "goal": goal}))
        if resumed:
            if hasattr(desk, "abrupt_overlay_detected"):
                desk.abrupt_overlay_detected(clear=True)
            rescue_entry = {
                "step": step_no,
                "action": {"type": "human_rescued", "reason": reason},
                "outcome": {"changed": True, "resumed_from_rescue": True},
            }
            history.append(rescue_entry)
            record(step_no, rescue_entry["action"], outcome=rescue_entry["outcome"])
        return resumed

    start_step = len(history)
    effective_max_steps = (
        max(max_steps, start_step + 6)
        if (reflex_extract_only or playbook_handoff_step is not None)
        else max_steps
    )
    planner_iters = 0
    drift_replan_streak = 0
    total_drift_replans = 0
    while len(history) < effective_max_steps and planner_iters < effective_max_steps:
        step = len(history)
        planner_iters += 1
        if should_stop is not None and should_stop():
            outcome = {"reason": "operator stop switch", "stopped": True}
            history.append({"step": step, "action": {"type": "stopped"}, "outcome": outcome})
            record(step, {"type": "stopped"}, outcome=outcome)
            return history, "blocked"

        if wait_while_takeover is not None:
            still_ok = bool(wait_while_takeover())
            if not still_ok or (should_stop is not None and should_stop()):
                outcome = {"reason": "operator stopped during takeover", "stopped": True}
                history.append({"step": step, "action": {"type": "stopped"}, "outcome": outcome})
                record(step, {"type": "stopped"}, outcome=outcome)
                return history, "blocked"
            if hasattr(desk, "abrupt_overlay_detected"):
                desk.abrupt_overlay_detected(clear=True)

        if drain_steering is not None:
            steers = [str(s).strip() for s in (drain_steering() or []) if str(s or "").strip()]
            if steers:
                pending.clear()
                _drain_stream()
                for smsg in steers:
                    st_act = {"type": "operator_steer", "note": smsg[:240]}
                    st_out = {"changed": True, "steered": True}
                    history.append({"step": step, "action": st_act, "outcome": st_out})
                    record(step, st_act, outcome=st_out)
                    _emit_ws({"phase": "steered", "step": step, "summary": f"已收到实时纠偏：{smsg[:120]}"})
                    step = len(history)
                focus_hint = (
                    f"{focus_hint}\nLIVE OPERATOR CORRECTION: {' ; '.join(steers)}"
                    if focus_hint
                    else f"LIVE OPERATOR CORRECTION: {' ; '.join(steers)}"
                )
                effective_max_steps = max(effective_max_steps, step + 6)
                if step >= effective_max_steps:
                    break

        # Mid-batch spindle interrupt check before popping next queued action:
        # Commit an immutable append-only `batch_interrupted` marker so previously executed sub-actions
        # stay 100% prefix-cached while the model knows queued tail actions were cancelled!
        if pending:
            irq_human = bool(hasattr(desk, "human_moved") and desk.human_moved())
            raw_irq_ov = bool(getattr(desk, "_abrupt_overlay", False))
            irq_overlay = bool(
                not irq_human
                and (
                    (hasattr(desk, "abrupt_overlay_detected") and desk.abrupt_overlay_detected(clear=True))
                    or raw_irq_ov
                )
            )
            if raw_irq_ov and not irq_human:
                try:
                    desk._abrupt_overlay = False
                except Exception:  # noqa: BLE001
                    pass
            irq_nav = bool(not irq_human and not irq_overlay and pending_nav_brake_reason)
            if irq_human or irq_overlay or irq_nav:
                irq_reason = (
                    "human_pointer_moved"
                    if irq_human
                    else ("abrupt_modal_overlay" if irq_overlay else pending_nav_brake_reason)
                )
                pending_nav_brake_reason = ""
                dropped_types = [str(a.get("type") or "?") for a in pending[:6] if isinstance(a, dict)]
                pending.clear()
                _drain_stream()
                irq_act = {
                    "type": "batch_interrupted",
                    "reason": irq_reason,
                    "dropped_actions": dropped_types,
                }
                irq_out = {
                    "changed": True,
                    "interrupted": irq_reason,
                    "dropped_count": len(dropped_types),
                }
                history.append({"step": step, "action": irq_act, "outcome": irq_out})
                record(step, irq_act, outcome=irq_out)
                focus_hint = (
                    f"Action batch interrupted ({irq_reason}); prior step(s) already committed, "
                    f"queued {dropped_types} cancelled. Inspect current screen."
                )
                step = len(history)
                if step >= effective_max_steps:
                    break
        else:
            pending_nav_brake_reason = ""

        pil_img = desk.get_pil_image() if hasattr(desk, "get_pil_image") else None
        if pil_img is None:
            raw_f = desk.get_frame() if hasattr(desk, "get_frame") else desk.grab(fmt="jpeg")
            pil_img = Image.open(BytesIO(raw_f)).convert("RGB")
        if not pending and stream_q is None and hasattr(desk, "abrupt_overlay_detected"):
            # Clear pre-planning overlay flag since `pil_img` already captures current screen state;
            # any overlay firing AFTER this point happened while the planner was thinking!
            desk.abrupt_overlay_detected(clear=True)
        clean_frame_jpeg = prepare_planner_jpeg(pil_img, max_width=1024, quality=planner_jpeg_quality)

        step_images[step] = pil_img
        had_click_stall = (
            not pending
            and last_click_xy is not None
            and (no_change_streak >= 1 or "SPATIAL LOOP DETECTED" in focus_hint)
        )
        if had_click_stall and last_click_xy is not None:
            frame_jpeg = overlay_click_reticle_jpeg(
                pil_img,
                last_click_xy,
                radius_px=14,
                max_width=1024,
                quality=planner_jpeg_quality,
            )
        else:
            frame_jpeg = clean_frame_jpeg

        if multi_frame > 1:
            prev_frames.append(frame_jpeg)
            prev_frames = prev_frames[-multi_frame:]

        before_path = _save(shots, f"step-{step:02d}-before.jpg", clean_frame_jpeg, privacy)

        # ---- Per-Task Token Hard Budget Circuit-Breaker (`BudgetManager`)
        if (eff_max_tokens > 0 or eff_max_billable_tokens > 0) and not pending and stream_q is None:
            tok_snap = compute_planner_token_usage(planner)
            total_exceeded = bool(eff_max_tokens > 0 and tok_snap["total_tokens"] >= eff_max_tokens)
            eff_billable = tok_snap["billable_tokens"] if tok_snap["billable_tokens"] > 0 else tok_snap["total_tokens"]
            billable_exceeded = bool(eff_max_billable_tokens > 0 and eff_billable >= eff_max_billable_tokens)
            if total_exceeded or billable_exceeded:
                outcome = {
                    "changed": False,
                    "reason": "task_token_budget_exceeded",
                    "total_tokens": tok_snap["total_tokens"],
                    "billable_tokens": tok_snap["billable_tokens"],
                    "max_task_tokens": eff_max_tokens,
                }
                if eff_max_billable_tokens > 0:
                    outcome["max_task_billable_tokens"] = eff_max_billable_tokens
                budget_act = {"type": "budget_exceeded"}
                history.append({"step": step, "action": budget_act, "outcome": outcome})
                record(step, budget_act, outcome=outcome, before_path=before_path)
                if result_out is not None:
                    result_out["blocked_reason"] = "task_token_budget_exceeded"
                    tb_meta = {
                        "total_tokens": tok_snap["total_tokens"],
                        "billable_tokens": tok_snap["billable_tokens"],
                        "max_task_tokens": eff_max_tokens,
                    }
                    if eff_max_billable_tokens > 0:
                        tb_meta["max_task_billable_tokens"] = eff_max_billable_tokens
                    result_out["token_budget"] = tb_meta
                return history, "blocked"

        # ---- Ring 3: Slow Strategist (ONLY on genuine stuck/loop streaks with cooldown; never wipe streaks!)
        strategist_ready = (step - last_strategist_step) >= 6 and strategist_calls < 3
        need_strategist = (
            on_demand_sheet and strategist_ready and hasattr(planner, "plan_sheet") and (
                no_change_streak >= 3
                or repeat_streak >= 3
                or (sheet is not None and checkpoint_steps_elapsed >= 12)
                or (auto_sheet and sheet is None and step >= auto_sheet_after)
            )
        )
        if need_strategist:
            stuck_why = (
                f"no_change_streak={no_change_streak}, repeat_streak={repeat_streak}, "
                f"checkpoint_steps={checkpoint_steps_elapsed}"
            )
            done_ctx = "; ".join(
                f"{e.get('action', {}).get('type')} {str(e.get('action', {}).get('target') or e.get('action', {}).get('text') or '')[:40]}"
                for e in history[-8:] if e.get("action", {}).get("type")
            )
            try:
                try:
                    cps = planner.plan_sheet(
                        goal, frame_jpeg, done_context=done_ctx,
                        high_effort=(no_change_streak >= 3 or repeat_streak >= 3),
                        stuck_reason=stuck_why,
                        tenant_context=tenant_context,
                    )
                except TypeError:
                    cps = planner.plan_sheet(
                        goal, frame_jpeg, done_context=done_ctx,
                        high_effort=(no_change_streak >= 3 or repeat_streak >= 3),
                        stuck_reason=stuck_why,
                    )
                if cps and cps.get("checkpoints"):
                    sheet = new_sheet(goal, cps["checkpoints"])
                    if store is not None and task_id is not None and hasattr(store, "set_sheet"):
                        store.set_sheet(task_id, sheet)
                    if cps.get("escape_hint"):
                        focus_hint = cps["escape_hint"]
                last_strategist_step = step
                strategist_calls += 1
                checkpoint_steps_elapsed = 0
                pending.clear()
                _drain_stream()
                # Refresh live frame after multi-second Slow Strategist thinking pass so Fast Brain sees current UI!
                if hasattr(desk, "get_pil_image"):
                    fresh_after_strat = desk.get_pil_image()
                    if fresh_after_strat is not None:
                        pil_img = fresh_after_strat
                        step_images[step] = pil_img
                        clean_frame_jpeg = prepare_planner_jpeg(pil_img, max_width=1024, quality=planner_jpeg_quality)
                        frame_jpeg = clean_frame_jpeg
                        if hasattr(desk, "abrupt_overlay_detected"):
                            desk.abrupt_overlay_detected(clear=True)
            except Exception:  # noqa: BLE001
                pass

        if had_click_stall and last_click_xy is not None:
            nx_last = int(round(last_click_xy[0] / max(1, desk.width) * 1000))
            ny_last = int(round(last_click_xy[1] / max(1, desk.height) * 1000))
            reticle_note = (
                f"The red crosshair reticle marks where the previous click landed "
                f"(px=({int(round(last_click_xy[0]))},{int(round(last_click_xy[1]))}), norm=[{nx_last},{ny_last}]) "
                "with no UI change; adjust target/approx_box or use zoom."
            )
            focus_hint = f"{focus_hint}\n{reticle_note}".strip() if focus_hint else reticle_note

        # Re-check token budget after optional Slow Strategist call before Fast Brain call
        if (eff_max_tokens > 0 or eff_max_billable_tokens > 0) and not pending and stream_q is None:
            tok_snap = compute_planner_token_usage(planner)
            total_exceeded = bool(eff_max_tokens > 0 and tok_snap["total_tokens"] >= eff_max_tokens)
            eff_billable = tok_snap["billable_tokens"] if tok_snap["billable_tokens"] > 0 else tok_snap["total_tokens"]
            billable_exceeded = bool(eff_max_billable_tokens > 0 and eff_billable >= eff_max_billable_tokens)
            if total_exceeded or billable_exceeded:
                outcome = {
                    "changed": False,
                    "reason": "task_token_budget_exceeded",
                    "total_tokens": tok_snap["total_tokens"],
                    "billable_tokens": tok_snap["billable_tokens"],
                    "max_task_tokens": eff_max_tokens,
                }
                if eff_max_billable_tokens > 0:
                    outcome["max_task_billable_tokens"] = eff_max_billable_tokens
                budget_act = {"type": "budget_exceeded"}
                history.append({"step": step, "action": budget_act, "outcome": outcome})
                record(step, budget_act, outcome=outcome, before_path=before_path)
                if result_out is not None:
                    result_out["blocked_reason"] = "task_token_budget_exceeded"
                    tb_meta = {
                        "total_tokens": tok_snap["total_tokens"],
                        "billable_tokens": tok_snap["billable_tokens"],
                        "max_task_tokens": eff_max_tokens,
                    }
                    if eff_max_billable_tokens > 0:
                        tb_meta["max_task_billable_tokens"] = eff_max_billable_tokens
                    result_out["token_budget"] = tb_meta
                return history, "blocked"

        # ---- Ring 2: Fast Brain action selection
        planner_input = montage_jpeg(prev_frames, cols=2, scale=0.5, quality=planner_jpeg_quality) \
            if (multi_frame > 1 and len(prev_frames) > 1) else frame_jpeg
        extra_diff_img = None
        if not pending and pending_zoom_frame is not None:
            extra_diff_img = pending_zoom_frame
            pending_zoom_frame = None
        elif diff_crop_on_stall and no_change_streak == 1 and (last_acted_frame_jpeg or last_frame_jpeg) is not None:
            try:
                ref_frame = last_acted_frame_jpeg or last_frame_jpeg
                ref_roi = last_acted_roi if last_acted_frame_jpeg is not None else last_approx_roi
                extra_diff_img = diff_crop_pair_jpeg(ref_frame, clean_frame_jpeg, roi=ref_roi)
            except Exception:  # noqa: BLE001
                extra_diff_img = None

        # Adaptive effort routing (`AGENTS.md` #8):
        # - Cold exploration (`active_pb is None`) keeps `effort="low"` steady across turns so DeepSeek's
        #   prompt KV cache stays >0.72 (zero thinking-toggle invalidation) and 1-shot boxes/chains stay sharp!
        # - Warm post-reflex (`active_pb is not None`) runs `effort="off"` (~1s) unless recovering from an obstacle!
        is_adaptive_planner = str(getattr(planner, "reasoning_effort", "") or "").lower() == "adaptive"
        need_thinking_recovery = bool(
            active_pb is None
            or no_change_streak > 0
            or repeat_streak > 0
            or premature_done > 0
            or last_input_miss_reground
            or tombstone_escalate_next
            or bool(focus_hint)
        )
        tombstone_escalate_next = False
        step_effort: str | None = ("low" if need_thinking_recovery else "off") if is_adaptive_planner else None

        def _call_fast_brain() -> list[dict]:
            acts_out: list[dict] = []
            if plan_batch > 1 and hasattr(planner, "plan_batch"):
                try:
                    if step_effort is not None:
                        acts_out = planner.plan_batch(
                            goal, planner_input, history, plan_batch,
                            sheet=sheet, hint=focus_hint, result_schema=result_schema,
                            tenant_context=tenant_context,
                            site_atlas=site_atlas_str,
                            extra_frame=extra_diff_img,
                            effort=step_effort,
                        )
                    else:
                        acts_out = planner.plan_batch(
                            goal, planner_input, history, plan_batch,
                            sheet=sheet, hint=focus_hint, result_schema=result_schema,
                            tenant_context=tenant_context,
                            site_atlas=site_atlas_str,
                            extra_frame=extra_diff_img,
                        )
                except TypeError:
                    try:
                        acts_out = planner.plan_batch(
                            goal, planner_input, history, plan_batch,
                            sheet=sheet, hint=focus_hint, result_schema=result_schema,
                            tenant_context=tenant_context,
                            site_atlas=site_atlas_str,
                            extra_frame=extra_diff_img,
                        )
                    except TypeError:
                        try:
                            acts_out = planner.plan_batch(
                                goal, planner_input, history, plan_batch,
                                sheet=sheet, hint=focus_hint, result_schema=result_schema,
                                tenant_context=tenant_context,
                                extra_frame=extra_diff_img,
                            )
                        except TypeError:
                            try:
                                acts_out = planner.plan_batch(
                                    goal, planner_input, history, plan_batch,
                                    sheet=sheet, hint=focus_hint, result_schema=result_schema,
                                    extra_frame=extra_diff_img,
                                )
                            except TypeError:
                                acts_out = planner.plan_batch(goal, planner_input, history, plan_batch)
                except Exception:  # noqa: BLE001
                    acts_out = []
            if not acts_out:
                try:
                    if step_effort is not None:
                        acts_out = [planner.plan(
                            goal, planner_input, history,
                            sheet=sheet, hint=focus_hint, result_schema=result_schema,
                            tenant_context=tenant_context,
                            site_atlas=site_atlas_str,
                            extra_frame=extra_diff_img,
                            effort=step_effort,
                        )]
                    else:
                        acts_out = [planner.plan(
                            goal, planner_input, history,
                            sheet=sheet, hint=focus_hint, result_schema=result_schema,
                            tenant_context=tenant_context,
                            site_atlas=site_atlas_str,
                            extra_frame=extra_diff_img,
                        )]
                except TypeError:
                    try:
                        acts_out = [planner.plan(
                            goal, planner_input, history,
                            sheet=sheet, hint=focus_hint, result_schema=result_schema,
                            tenant_context=tenant_context,
                            site_atlas=site_atlas_str,
                            extra_frame=extra_diff_img,
                        )]
                    except TypeError:
                        try:
                            acts_out = [planner.plan(
                                goal, planner_input, history,
                                sheet=sheet, hint=focus_hint, result_schema=result_schema,
                                tenant_context=tenant_context,
                                extra_frame=extra_diff_img,
                            )]
                        except TypeError:
                            try:
                                acts_out = [planner.plan(
                                    goal, planner_input, history,
                                    sheet=sheet, hint=focus_hint, result_schema=result_schema,
                                    extra_frame=extra_diff_img,
                                )]
                            except TypeError:
                                acts_out = [planner.plan(goal, planner_input, history)]
            return acts_out

        freshly_planned = False
        if pending:
            raw_act = pending.pop(0)
        elif stream_plan and hasattr(planner, "plan_stream"):
            if stream_q is None:
                freshly_planned = True
                import queue as _queue
                import threading as _threading
                stream_q = _queue.Queue()

                def _stream_worker(
                    q=stream_q,
                    img=planner_input,
                    hist=list(history),
                    sh=sheet,
                    hi=focus_hint,
                    eff_w=step_effort,
                    ex_img=extra_diff_img,
                ):
                    try:
                        try:
                            if eff_w is not None:
                                it_s = planner.plan_stream(
                                    goal, img, hist, plan_batch, sheet=sh, hint=hi,
                                    result_schema=result_schema, tenant_context=tenant_context,
                                    site_atlas=site_atlas_str, extra_frame=ex_img, effort=eff_w,
                                )
                            else:
                                it_s = planner.plan_stream(
                                    goal, img, hist, plan_batch, sheet=sh, hint=hi,
                                    result_schema=result_schema, tenant_context=tenant_context,
                                    site_atlas=site_atlas_str, extra_frame=ex_img,
                                )
                        except TypeError:
                            try:
                                it_s = planner.plan_stream(
                                    goal, img, hist, plan_batch, sheet=sh, hint=hi,
                                    result_schema=result_schema, tenant_context=tenant_context,
                                    site_atlas=site_atlas_str,
                                )
                            except TypeError:
                                try:
                                    it_s = planner.plan_stream(
                                        goal, img, hist, plan_batch, sheet=sh, hint=hi,
                                        result_schema=result_schema, tenant_context=tenant_context,
                                    )
                                except TypeError:
                                    it_s = planner.plan_stream(
                                        goal, img, hist, plan_batch, sheet=sh, hint=hi,
                                        result_schema=result_schema,
                                    )
                        for a in it_s:
                            q.put(a)
                    except Exception:  # noqa: BLE001
                        pass
                    finally:
                        q.put(None)

                _threading.Thread(target=_stream_worker, daemon=True).start()
            try:
                item = stream_q.get(timeout=30)
            except Exception:  # noqa: BLE001
                item = None
            if item is None:
                stream_q = None
                freshly_planned = True
                raw_acts, was_comp = unpack_compound_actions(_call_fast_brain(), plan_batch=plan_batch)
                if was_comp and result_out is not None:
                    result_out["compound_batches"] = int(result_out.get("compound_batches", 0)) + 1
                raw_act = raw_acts[0]
                pending = list(raw_acts[1:])
            else:
                unpacked_stream, was_comp_s = unpack_compound_actions([item], plan_batch=plan_batch)
                if was_comp_s and result_out is not None:
                    result_out["compound_batches"] = int(result_out.get("compound_batches", 0)) + 1
                raw_act = unpacked_stream[0] if unpacked_stream else item
                if len(unpacked_stream) > 1:
                    pending = list(unpacked_stream[1:]) + pending
        else:
            freshly_planned = True
            raw_acts, was_comp = unpack_compound_actions(_call_fast_brain(), plan_batch=plan_batch)
            if was_comp and result_out is not None:
                result_out["compound_batches"] = int(result_out.get("compound_batches", 0)) + 1
            raw_act = raw_acts[0]
            pending = list(raw_acts[1:])
            if store is not None and task_id is not None and hasattr(store, "add_plan"):
                try:
                    store.add_plan(task_id, [_sanitize_action_for_log(a) for a in raw_acts])
                except Exception:  # noqa: BLE001
                    pass

        act = _sanitize_action_for_log(raw_act)
        focus_hint = ""
        kind = str(act.get("type") or "")
        _emit_ws({
            "phase": "step_start",
            "step": step,
            "action_type": kind,
            "target": str(act.get("target") or act.get("skill") or act.get("key") or "")[:80],
            "type_preview": (str(act.get("text") or "")[:36] if kind == "type" else ""),
            "url": str(act.get("url") or "")[:180],
            "window_title": str(last_win_title or "")[:120],
            "summary": compact_step_line({"step": step, "action": act, "outcome": {}}),
        })

        # ---- 0-Token Planning-Window Drift Gate (`expectedFrameGen`) ------
        # If the live screen shifted materially (delayed modal/login popup or page redirect) WHILE the
        # planner HTTP request was in flight, intercept stale coordinates before clicking and re-ground!
        if (
            freshly_planned
            and not dry_run
            and kind in (
                "click", "double_click", "right_click", "hover", "drag",
                "type", "type_secret", "type_totp", "press", "call_skill", "run_code",
            )
        ):
            post_plan_pil = desk.get_pil_image() if hasattr(desk, "get_pil_image") else None
            drift_info = detect_planning_window_drift(
                pil_img,
                post_plan_pil,
                abrupt_overlay=bool(
                    hasattr(desk, "abrupt_overlay_detected") and desk.abrupt_overlay_detected(clear=True)
                ),
                human_moved=bool(hasattr(desk, "human_moved") and desk.human_moved()),
            )
            if drift_info["drifted"] and drift_replan_streak < 1 and total_drift_replans < 3:
                drift_replan_streak += 1
                total_drift_replans += 1
                pending.clear()
                _drain_stream()
                if result_out is not None:
                    result_out["planning_drift_intercepts"] = int(result_out.get("planning_drift_intercepts", 0)) + 1
                focus_hint = (
                    f"Live screen updated while planning ({drift_info['reason']}); "
                    "re-ground coordinates or adapt action to the latest screen."
                )
                # Give back the planner iteration consumed by the stale-frame preflight (at most 1 per step)
                effective_max_steps = min(max_steps + 6, effective_max_steps + 1)
                continue
            drift_replan_streak = 0
        if kind != "press":
            address_bar_armed = False
        sig = _action_signature(act)
        if recent_sigs and sig == recent_sigs[-1] and kind not in ("scroll", "type"):
            repeat_streak += 1
            pending.clear()
        else:
            repeat_streak = 0
        recent_sigs.append(sig)
        checkpoint_steps_elapsed += 1

        # ---- Merged screen_state gate (zero extra JEV round-trip!) --------
        merged_state = str(act.get("screen_state") or "normal").lower()
        if merged_state in ("captcha_or_2fa", "captcha_or_login"):
            if _handle_human_rescue("captcha_or_2fa", {"choice": merged_state, "source": "deepseek_merged"}, step_no=step):
                continue
            outcome = {"state": {"choice": merged_state}, "reason": "screen requires human verification"}
            history.append({"step": step, "action": act, "outcome": outcome})
            record(step, act, outcome=outcome, before_path=before_path)
            return history, "blocked"

        if approval_gate is not None and not dry_run:
            target_label_chk = (
                str(act.get("target") or "")
                or (last_clicked_target if kind == "type" else "")
                or str(act.get("skill") or "")
            )
            sens_kind = _is_sensitive_action_kind(
                act,
                target_label_chk,
                merged_state,
                draft_open=unsubmitted_draft_open,
            )
            if sens_kind is not None:
                proposed_txt = ""
                if kind == "type":
                    proposed_txt = str(act.get("text") or "")
                elif kind == "call_skill" and isinstance(act.get("args"), dict):
                    for rk in ("reply_text", "comment", "body", "text", "content", "message"):
                        if act["args"].get(rk):
                            proposed_txt = str(act["args"][rk])
                            break
                else:
                    # Exclude menu/chrome triggers and bare navigation URLs from outbound draft fallback
                    is_menu_chrome = bool(_MENU_CHROME_TARGET_RE.search(target_label_chk))
                    is_social_submit = (not is_menu_chrome) and bool(
                        re.search(
                            r"(?:\bpost\b|\bpublish\b|\breply\b|\bcomment\b|\btweet\b|\bsend\b|发帖|发布|发表|回复|评论|发送)",
                            target_label_chk,
                            re.IGNORECASE,
                        )
                    )
                    draft_is_bare_url = bool(
                        last_typed_draft and re.match(r"^https?://\S+$", last_typed_draft.strip(), re.IGNORECASE)
                    )
                    if last_typed_draft and not draft_is_bare_url:
                        proposed_txt = last_typed_draft
                    elif is_social_submit:
                        non_url_typed = [t for t in all_typed_texts if not re.match(r"^https?://\S+$", str(t).strip(), re.IGNORECASE)]
                        proposed_txt = (
                            task_session_replies[-1]
                            if task_session_replies
                            else (non_url_typed[-1] if non_url_typed else "")
                        )
                    else:
                        proposed_txt = ""
                if not proposed_txt and kind == "click" and not (
                    _ORCH_REDLINE_TARGET_RE.search(target_label_chk)
                    or re.search(r"(?:\bsubmit\b|提交)", target_label_chk, re.IGNORECASE)
                ):
                    sens_kind = None
                # Dedup ONLY applies to identical outbound *draft typing* (`kind == "type"`),
                # NEVER waiving confirmation on final `outbound_submit` button clicks!
                if (
                    sens_kind == "outbound_draft"
                    and kind == "type"
                    and last_approved_outbound_text is not None
                    and proposed_txt == last_approved_outbound_text
                ):
                    sens_kind = None
            if sens_kind is not None:
                _emit_ws({
                    "phase": "awaiting_approval",
                    "step": step,
                    "action_kind": sens_kind,
                    "target_label": target_label_chk or kind,
                    "window_title": str(last_win_title or "")[:120],
                    "summary": f"安全门禁挂起：{target_label_chk or kind}",
                })
                dec = approval_gate({
                    "action_kind": sens_kind,
                    "site": site or "generic",
                    "profile": profile_name or "default",
                    "target_label": target_label_chk or kind,
                    "summary": f"即将在 {site or '当前站点'} 执行「{target_label_chk or kind}」",
                    "proposed_text": proposed_txt,
                    "goal": goal,
                    "step": step,
                }) or {}
                d_status = str(dec.get("status") or "rejected").lower()
                is_auto_turbo = bool(dec.get("auto_turbo"))
                if d_status == "rejected" and is_auto_turbo:
                    pending.clear()
                    _drain_stream()
                    rej_reason = str(dec.get("reason") or dec.get("review_note") or "draft failed self-review").strip()
                    rej_core = re.sub(
                        r"^turbo[_\s-]*self[_\s-]*review[_\s-]*rejected\s*[:：]\s*",
                        "",
                        rej_reason,
                        flags=re.IGNORECASE,
                    ).strip() or rej_reason
                    err_str = f"turbo_self_review_rejected: {rej_core}"
                    if rej_core.lower() == last_turbo_rej_core.lower():
                        turbo_rej_streak += 1
                    else:
                        last_turbo_rej_core = rej_core
                        turbo_rej_streak = 1
                    outcome = {
                        "ok": False,
                        "changed": False,
                        "vetoed": True,
                        "auto_turbo": True,
                        "approval_status": "rejected",
                        "error": err_str,
                        "turbo_rej_streak": turbo_rej_streak,
                    }
                    history.append({"step": step, "action": act, "outcome": outcome})
                    record(step, act, outcome=outcome, before_path=before_path)
                    if turbo_rej_streak >= 3:
                        fail_diag = f"turbo_repeated_rejection:{rej_core}"
                        if result_out is not None:
                            result_out["blocked_reason"] = fail_diag
                            result_out["approval_status"] = "rejected"
                        _emit_ws({
                            "phase": "approval_resolved",
                            "step": step,
                            "status": "rejected",
                            "summary": f"连续 {turbo_rej_streak} 次触发同一自审拦截，已熔断停止：{rej_core[:80]}",
                        })
                        return history, "blocked"
                    focus_hint = f"TURBO SELF-REVIEW REJECTED ACTION: {rej_reason}"
                    effective_max_steps = min(max_steps + 6, effective_max_steps + 2)
                    continue
                turbo_rej_streak = 0
                last_turbo_rej_core = ""
                if d_status == "approved" and sens_kind == "outbound_submit":
                    tp_arm = task_params if isinstance(task_params, dict) else {}
                    if tp_arm.get("publish_node_id") and store is not None and hasattr(store, "mark_publish_node_armed"):
                        try:
                            store.mark_publish_node_armed(
                                str(tp_arm["publish_node_id"]),
                                tenant_id=tenant_id,
                                armed_at_ts=time.time(),
                                task_id=task_id,
                                status="publishing",
                            )
                        except Exception:  # noqa: BLE001
                            pass
                    if result_out is not None:
                        result_out["armed_at_ts"] = time.time()
                if d_status in ("rejected", "cancelled"):
                    pending.clear()
                    _drain_stream()
                    outcome = {
                        "changed": False,
                        "vetoed": True,
                        "approval_status": d_status,
                        "reason": f"sentinel_{d_status}",
                    }
                    history.append({"step": step, "action": act, "outcome": outcome})
                    record(step, act, outcome=outcome, before_path=before_path)
                    if result_out is not None:
                        result_out["blocked_reason"] = f"sentinel_{d_status}"
                        result_out["approval_status"] = d_status
                    _emit_ws({
                        "phase": "approval_resolved",
                        "step": step,
                        "status": d_status,
                        "summary": "已按你的指令取消该敏感操作",
                    })
                    return history, "blocked"
                if d_status == "edited_approved" and dec.get("final_text") is not None:
                    edited_txt = str(dec.get("final_text"))
                    last_approved_outbound_text = edited_txt
                    last_typed_draft = edited_txt
                    if kind == "type":
                        act = {**act, "text": edited_txt}
                    elif kind == "call_skill" and isinstance(act.get("args"), dict):
                        new_args = dict(act["args"])
                        for rk in ("reply_text", "comment", "body", "text", "content", "message"):
                            if rk in new_args:
                                new_args[rk] = edited_txt
                                break
                        else:
                            new_args["text"] = edited_txt
                        act = {**act, "args": new_args}
                    elif edited_txt != proposed_txt:
                        if last_typed_xy is not None:
                            try:
                                desk.click(float(last_typed_xy[0]), float(last_typed_xy[1]))
                                time.sleep(0.15)
                            except Exception:  # noqa: BLE001
                                pass
                        if hasattr(desk, "clear_focused_input"):
                            desk.clear_focused_input()
                        else:
                            desk.press("ctrl+a")
                            desk.press("BackSpace")
                        desk.type_text(edited_txt)
                        time.sleep(0.2)
                        if all_typed_texts:
                            all_typed_texts[-1] = edited_txt
                        else:
                            all_typed_texts.append(edited_txt)
                        if task_session_replies:
                            task_session_replies[-1] = edited_txt
                        else:
                            task_session_replies.append(edited_txt)
                    _emit_ws({
                        "phase": "approval_resolved",
                        "step": step,
                        "status": "edited_approved",
                        "summary": "已按你修改后的正文继续执行",
                    })
                else:
                    if not dec.get("skip_dedup"):
                        last_approved_outbound_text = proposed_txt
                    if not is_auto_turbo:
                        _emit_ws({
                            "phase": "approval_resolved",
                            "step": step,
                            "status": "approved",
                            "summary": "已批准，继续执行",
                        })

        if merged_state == "risk_action" and risk_gate:
            if risk_review is not None:
                approved = bool(risk_review({"type": kind, "target": act.get("target"), "risk": 0.9}))
                if not approved:
                    outcome = {"risk": 0.9, "reason": "high-risk action blocked awaiting human approval"}
                    history.append({"step": step, "action": act, "outcome": outcome})
                    record(step, act, outcome=outcome, before_path=before_path)
                    return history, "blocked"
            elif on_rescue_needed is not None:
                if _handle_human_rescue("risk_action", {"action": act}, step_no=step):
                    continue
                outcome = {"risk": 0.9, "reason": "high-risk action blocked awaiting human approval"}
                history.append({"step": step, "action": act, "outcome": outcome})
                record(step, act, outcome=outcome, before_path=before_path)
                return history, "blocked"
            else:
                outcome = {"risk": 0.9, "reason": "high-risk action blocked awaiting human approval"}
                history.append({"step": step, "action": act, "outcome": outcome})
                record(step, act, outcome=outcome, before_path=before_path)
                return history, "blocked"

        # Optional DecisionProvider / JEV gate when an instance is explicitly supplied
        if verify and jev is not None and kind not in ("search", "fetch", "await_otp", "await_ready", "checkpoint", "reset", "done", "wait", "zoom"):
            try:
                if hasattr(jev, "inspect_screen"):
                    risk_desc = ""
                    if risk_gate and kind in ("click", "double_click", "right_click", "drag", "press", "run_code") and merged_state != "risk_action":
                        detail = act.get("target") or act.get("key") or str(act.get("code") or "")[:80]
                        risk_desc = f"{kind} {detail}".strip()
                    traj_ctx = ""
                    if len(history) >= 6:
                        traj_lines = "\n".join(compact_step_line(e) for e in history[-16:])
                        traj_ctx = f"Goal: {goal}\nRecent steps:\n{traj_lines}"
                    try:
                        triage = jev.inspect_screen(
                            frame_jpeg,
                            risk_action_desc=risk_desc,
                            text_context=traj_ctx,
                        )
                    except TypeError:
                        triage = jev.inspect_screen(frame_jpeg, risk_action_desc=risk_desc)
                    loop_note = "DECISION SENTINEL: Trajectory shows repeated dead-end loop; change approach or escalate."
                    if float(triage.get("stuck_in_loop_prob", 0.0) or 0.0) >= 0.85 and loop_note not in (focus_hint or ""):
                        focus_hint = f"{focus_hint}\n{loop_note}".strip() if focus_hint else loop_note
                    st_ans = triage.get("state") or {}
                    if (
                        st_ans
                        and st_ans.get("choice") not in ("normal", "login_form")
                        and float(st_ans.get("confidence", 0)) >= blocked_confidence
                    ):
                        if _handle_human_rescue(st_ans.get("choice", "blocked"), st_ans, step_no=step):
                            continue
                        outcome = {"state": st_ans, "reason": "screen requires a human"}
                        history.append({"step": step, "action": act, "outcome": outcome})
                        record(step, act, outcome=outcome, before_path=before_path)
                        return history, "blocked"

                    risk_prob = float(triage.get("risk_prob", 0.0))
                    if risk_desc and risk_prob >= risk_threshold:
                        if risk_review is not None:
                            approved = bool(
                                risk_review({
                                    "type": kind,
                                    "target": act.get("target") or act.get("key"),
                                    "risk": risk_prob,
                                })
                            )
                            if not approved:
                                outcome = {"risk": round(risk_prob, 4), "reason": "high-risk action blocked by decision gate"}
                                history.append({"step": step, "action": act, "outcome": outcome})
                                record(step, act, outcome=outcome, before_path=before_path)
                                return history, "blocked"
                        elif on_rescue_needed is not None:
                            if _handle_human_rescue(
                                "risk_action",
                                {"action": act, "risk": risk_prob, "source": "decision_inspect"},
                                step_no=step,
                            ):
                                continue
                            outcome = {"risk": round(risk_prob, 4), "reason": "high-risk action blocked by decision gate"}
                            history.append({"step": step, "action": act, "outcome": outcome})
                            record(step, act, outcome=outcome, before_path=before_path)
                            return history, "blocked"
                        else:
                            outcome = {"risk": round(risk_prob, 4), "reason": "high-risk action blocked by decision gate"}
                            history.append({"step": step, "action": act, "outcome": outcome})
                            record(step, act, outcome=outcome, before_path=before_path)
                            return history, "blocked"
                else:
                    st_ans = _screen_state(jev, shrink_png(frame_jpeg, jev_scale))
                    if (st_ans and st_ans.get("choice") not in ("normal", "login_form")
                            and float(st_ans.get("confidence", 0)) >= blocked_confidence):
                        if _handle_human_rescue(st_ans.get("choice", "blocked"), st_ans, step_no=step):
                            continue
                        outcome = {"state": st_ans, "reason": "screen requires a human"}
                        history.append({"step": step, "action": act, "outcome": outcome})
                        record(step, act, outcome=outcome, before_path=before_path)
                        return history, "blocked"
            except Exception:  # noqa: BLE001
                pass

        # ---- Control & Meta Actions ---------------------------------------
        if kind in ("search", "fetch"):
            host_web_blocked = (
                allow_host_web is False
                or (allow_host_web is None and (bool(proxy) or bool(site) or task_id is not None))
            )
            if host_web_blocked:
                pending.clear()
                _drain_stream()
                no_change_streak += 1
                outcome = {
                    "changed": False,
                    "error": "host_web_disabled_in_browser_sandbox",
                }
                focus_hint = (
                    "Host-side search/fetch is disabled inside browser sandboxes to protect proxy JA4 "
                    "and prevent data exfiltration; use the browser window directly."
                )
                history.append({"step": step, "action": act, "outcome": outcome})
                record(step, act, outcome=outcome, before_path=before_path)
                continue
            from .websearch import fetch as _fetch
            from .websearch import search as _search
            try:
                if kind == "search":
                    res = _search(str(act.get("query") or ""), proxy=proxy)
                    items = res.get("results")
                    if isinstance(items, list):
                        brief: Any = []
                        for it in items[:5]:
                            if isinstance(it, dict):
                                if it.get("url"):
                                    known_urls.append(str(it["url"]))
                                brief.append({
                                    "title": it.get("title"),
                                    "url": it.get("url"),
                                    "summary": (it.get("summary") or it.get("snippet") or "")[:360],
                                })
                    else:
                        brief = str(res)[:800]
                    outcome = {"changed": True, "search": str(act.get("query") or "")[:180], "results": brief}
                else:
                    f_url = str(act.get("url") or "")
                    if f_url:
                        known_urls.append(f_url)
                    res = _fetch(f_url, proxy=proxy)
                    outcome = {
                        "changed": True, "fetch": f_url[:260],
                        "title": (res.get("title") or "")[:180],
                        "content": str(res.get("content") or "")[:1400],
                    }
            except Exception as exc:  # noqa: BLE001
                outcome = {"changed": False, "error": f"{type(exc).__name__}: {exc}"}
            history.append({"step": step, "action": act, "outcome": outcome})
            record(step, act, outcome=outcome, before_path=before_path)
            continue

        if kind == "await_otp":
            t_otp = time.time()
            if mailbox_fetcher is None:
                no_change_streak += 1
                pending.clear()
                _drain_stream()
                outcome = {"changed": False, "error": "no_mailbox_bound_to_profile"}
            else:
                otp_res = mailbox_fetcher({
                    "sender_hint": str(act.get("sender_hint") or ""),
                    "site": site,
                    "params": pb_params,
                })
                if otp_res.get("ok"):
                    otp_code = otp_res.get("otp_code")
                    v_url = otp_res.get("verify_url")
                    auto_t = bool(act.get("auto_type", True))
                    if v_url:
                        known_urls.append(str(v_url))
                    if otp_code:
                        fetched_otps.append(str(otp_code))
                        if auto_t and not dry_run:
                            b_seq = desk.capture_change_seq() if hasattr(desk, "capture_change_seq") else None
                            try:
                                desk.type_text(str(otp_code), allow_typo=False)
                            except TypeError:
                                desk.type_text(str(otp_code))
                            input_focused = True
                            if hasattr(desk, "wait_for_change"):
                                try:
                                    desk.wait_for_change(timeout=0.8, since=b_seq, fast_focus=True)
                                except TypeError:
                                    desk.wait_for_change(timeout=0.8, since=b_seq)
                    no_change_streak = 0
                    outcome = {
                        "changed": True,
                        "otp_filled": bool(otp_code and auto_t),
                        "otp_code": (str(otp_code) if (otp_code and not auto_t) else None),
                        "verify_url": v_url,
                        "latency_ms": int((time.time() - t_otp) * 1000),
                    }
                else:
                    no_change_streak += 1
                    pending.clear()
                    _drain_stream()
                    outcome = {"changed": False, "error": str(otp_res.get("error") or "otp_timeout")}
            history.append({"step": step, "action": act, "outcome": outcome})
            record(step, act, outcome=outcome, before_path=before_path)
            continue

        if kind == "checkpoint":
            cid = act.get("id")
            if sheet is not None:
                sheet = sheet_advance(sheet, cid)
                checkpoint_steps_elapsed = 0
                recent_spatial_clicks.clear()
                if store is not None and task_id is not None and hasattr(store, "set_sheet"):
                    try:
                        store.set_sheet(task_id, sheet)
                    except Exception:  # noqa: BLE001
                        pass
                outcome = {"changed": True, "checkpoint": cid, "sheet_status": "advanced"}
            else:
                outcome = {"changed": False, "checkpoint": cid, "sheet_status": "no_sheet"}
            history.append({"step": step, "action": act, "outcome": outcome})
            record(step, act, outcome=outcome, before_path=before_path)
            continue

        if kind == "reset":
            pending.clear()
            _drain_stream()
            no_change_streak = 0
            premature_done = 0
            last_click_xy = None
            outcome = {"changed": False, "reset": True}
            history.append({"step": step, "action": act, "outcome": outcome})
            record(step, act, outcome=outcome, before_path=before_path)
            continue

        if kind == "zoom":
            pending.clear()
            _drain_stream()
            z_box = normalize_box_01(act.get("approx_box") or act.get("box")) or {
                "left": 0.25, "top": 0.25, "right": 0.75, "bottom": 0.75,
            }
            zoom_jpg, crop_px, norm_b = render_native_zoom_crop(pil_img, z_box)
            pending_zoom_frame = zoom_jpg
            # Lossless inspection step does NOT count as a `no_change_streak` failure or consume physical step cap!
            effective_max_steps = min(max_steps + 6, effective_max_steps + 1)
            focus_hint = (
                f"Attached lossless native-resolution zoom crop for 0..1000 region "
                f"[{norm_b['left']},{norm_b['top']},{norm_b['right']},{norm_b['bottom']}] "
                "(border ruler shows full-screen 0..1000 coordinates). Inspect it alongside the full screenshot."
            )
            outcome = {
                "changed": True,
                "zoom_box": [norm_b["left"], norm_b["top"], norm_b["right"], norm_b["bottom"]],
                "crop_px": list(crop_px),
            }
            history.append({"step": step, "action": act, "outcome": outcome})
            record(step, act, outcome=outcome, before_path=before_path)
            continue

        if kind == "done":
            proposed_result = act.get("result")
            win_titles_now = desk.window_titles() if hasattr(desk, "window_titles") else []
            done_eval = CompletionJudge.evaluate_done(
                grounder,
                planner,
                pil_img,
                goal,
                result=proposed_result,
                clipboard_history=clipboard_history,
                allowed_urls=known_urls,
                window_titles=win_titles_now,
                verified_address_bar_url=verified_address_bar_url,
                unsubmitted_draft_open=unsubmitted_draft_open,
                draft_text=last_typed_draft,
                all_typed_texts=all_typed_texts,
                verify=verify,
                min_confidence=done_confidence,
                ocr_runner=ocr_text_for_verification,
            )
            if done_eval.get("cooldown"):
                pending.clear()
                _drain_stream()
                if result_out is not None:
                    result_out["cooldown_retry_s"] = int(done_eval.get("retry_after_s") or 180)
                    result_out["cooldown_reason"] = str(done_eval.get("cooldown_reason") or "rate_limited")
                outcome = {
                    "done_check": 0.0,
                    "done_reason": "cooldown_banner_detected",
                    "cooldown_retry_s": int(done_eval.get("retry_after_s") or 180),
                }
                history.append({"step": step, "action": act, "outcome": outcome})
                record(step, act, outcome=outcome, before_path=before_path)
                return history, "cooldown"

            ok_done = bool(done_eval.get("ok"))
            conf_score = float(done_eval.get("confidence", 0.0))
            done_reason = str(done_eval.get("reason") or "")

            if not ok_done and str(done_reason).startswith("decision_blocked:captcha"):
                pending.clear()
                _drain_stream()
                if _handle_human_rescue(
                    "captcha_or_2fa",
                    {"choice": "captcha_or_login", "source": "decision_verify"},
                    step_no=step,
                ):
                    continue
                outcome = {
                    "done_check": round(conf_score, 3),
                    "done_reason": done_reason,
                    "state": {"choice": "captcha_or_login", "source": "decision_verify"},
                    "reason": "screen requires human verification",
                }
                history.append({"step": step, "action": act, "outcome": outcome})
                record(step, act, outcome=outcome, before_path=before_path)
                return history, "blocked"

            outcome = {"done_check": round(conf_score, 3), "done_reason": done_reason}
            history.append({"step": step, "action": act, "outcome": outcome})
            record(step, act, outcome=outcome, before_path=before_path)

            if ok_done and conf_score >= done_confidence:
                if result_out is not None:
                    result_out["result"] = proposed_result
                _persist_task_interaction_if_needed(proposed_result, cur_pil=pil_img)
                _compile_and_persist_artifacts()
                return history, "done"

            premature_done += 1
            changed_since_premature_done = False
            pending.clear()
            _drain_stream()
            focus_hint = f"Done verification rejected ({done_reason}). Complete missing requirements before done."
            if premature_done >= 3:
                return history, "blocked"
            continue

        if review_all and kind in ("click", "double_click", "right_click", "drag", "press") and risk_review is not None:
            if not bool(risk_review({"type": kind, "target": act.get("target") or act.get("key"), "review": "all"})):
                outcome = {"reason": "review not approved", "review": "all"}
                history.append({"step": step, "action": act, "outcome": outcome})
                record(step, act, outcome=outcome, before_path=before_path)
                return history, "blocked"

        if dry_run:
            outcome = {"dry_run": True, "planned": act}
            history.append({"step": step, "action": act, "outcome": outcome})
            record(step, act, outcome=outcome, before_path=before_path)
            continue

        # ---- Ring 1: Physical Execution + Adaptive Spindle Settle ---------
        t0 = time.time()
        base_seq = desk.capture_change_seq() if hasattr(desk, "capture_change_seq") else None
        prev_clip = desk.read_clipboard() if hasattr(desk, "read_clipboard") else ""
        before_windows: list[dict] = []
        if hasattr(desk, "list_windows"):
            try:
                before_windows = list(desk.list_windows() or [])
            except Exception:  # noqa: BLE001
                before_windows = []
        grounded: dict | None = None
        rc_res: dict | None = None
        fast_focus = False
        clicked_xy: tuple[float, float] | None = None

        if kind == "call_skill":
            skill_name = str(raw_act.get("skill") or "").strip()
            call_args = raw_act.get("args") if isinstance(raw_act.get("args"), dict) else {}
            # Prefer named parameter keys over positional `p0`/`p1` so redacted substeps compile clean `{slot}` playbooks
            ordered_param_items = sorted(
                pb_params.items(),
                key=lambda kv: (bool(re.fullmatch(r"p\d+", str(kv[0]))), str(kv[0])),
            )
            sensitive_val_to_slot: dict[str, str] = {}
            for k, v in call_args.items():
                if str(k).strip().lower() in _SENSITIVE_SKILL_ARG_KEYS and v is not None and str(v) != "":
                    sv = str(v)
                    matched_slot = ""
                    for pk, pv in ordered_param_items:
                        if str(pv) == sv:
                            matched_slot = f"{{{pk}}}"
                            break
                    sensitive_val_to_slot[sv] = matched_slot
            anchor_b = normalize_box_01(act.get("anchor_box"))
            if anchor_b:
                last_approx_roi = (anchor_b["left"], anchor_b["top"], anchor_b["right"], anchor_b["bottom"])
            sk_rec = None
            if store is not None and hasattr(store, "get_visual_skill") and skill_name:
                try:
                    sk_rec = store.get_visual_skill(site or "generic", skill_name, tenant_id=tenant_id)
                except Exception:  # noqa: BLE001
                    sk_rec = None
            if sk_rec is None:
                no_change_streak += 1
                pending.clear()
                _drain_stream()
                outcome = {"changed": False, "error": f"unknown_skill:{skill_name}"}
                focus_hint = (
                    f"Micro-skill '{skill_name}' is not registered for {site or 'generic'}; "
                    "use primitive click/type/press."
                )
                history.append({"step": step, "action": act, "outcome": outcome})
                record(step, act, outcome=outcome, before_path=before_path)
                continue

            is_reply_skill = (
                any(k in skill_name.lower() for k in ("reply", "comment"))
                or any(k in call_args for k in ("reply_text", "comment"))
            )
            skill_target_key, skill_target_url = (
                _infer_active_thread_key(call_args, anchor_b, pil_img) if is_reply_skill else ("", "")
            )
            if (
                is_reply_skill
                and skill_target_key
                and store is not None
                and hasattr(store, "check_target_claimed")
            ):
                claimed = store.check_target_claimed(
                    tenant_id,
                    site or "generic",
                    skill_target_key,
                    profile=profile_name or None,
                    fleet_dedup=fleet_dedup,
                )
                if claimed is not None and (
                    (fleet_dedup and claimed.get("profile") != (profile_name or "default"))
                    or (task_id is None or claimed.get("task_id") != task_id)
                ):
                    pending.clear()
                    _drain_stream()
                    v_reason = f"fleet_target_already_engaged:{claimed.get('profile')}"
                    outcome = {"changed": False, "vetoed": True, "error": v_reason, "reflex_ops": 0}
                    focus_hint = (
                        f"Target item ({skill_target_key}) was already engaged by fleet account "
                        f"'{claimed.get('profile')}'; pick a different organic post to avoid dogpiling."
                    )
                    history.append({"step": step, "action": act, "outcome": outcome})
                    record(step, act, outcome=outcome, before_path=before_path)
                    continue

            sk_st, sk_hist, sk_meta = runner.execute_skill(
                desk,
                sk_rec,
                {**pb_params, **call_args},
                anchor_box_01=anchor_b,
                step_offset=0,
                mailbox_fetcher=mailbox_fetcher,
                secret_resolver=secret_resolver,
                prior_replies=sent_replies,
                shuffle_inputs=True,
            )
            sk_hist = [_sanitize_substep_for_log(se, sensitive_val_to_slot) for se in sk_hist]
            new_clips = list(sk_meta.get("clipboard_history") or [])
            clipboard_history.extend(new_clips)
            for sub_e in sk_hist:
                s_txt = (sub_e.get("action") or {}).get("text")
                if s_txt and s_txt != "<REDACTED>" and len(str(s_txt).strip()) >= 8:
                    all_typed_texts.append(str(s_txt))
                v_u = (sub_e.get("outcome") or {}).get("verify_url")
                if v_u:
                    known_urls.append(str(v_u))
            if result_out is not None:
                result_out["reflex_steps"] = int(result_out.get("reflex_steps", 0)) + len(sk_hist)
            if sk_hist:
                last_acted_frame_jpeg = clean_frame_jpeg
                last_acted_roi = last_approx_roi
            if store is not None and hasattr(store, "record_visual_skill_run") and sk_st in ("done", "handoff"):
                sk_owner_tid = str(sk_rec.get("tenant_id") or tenant_id)
                if sk_st == "done" or sk_owner_tid == tenant_id:
                    try:
                        store.record_visual_skill_run(
                            site or "generic",
                            skill_name,
                            hit=(sk_st == "done"),
                            variant_index=sk_meta.get("variant_index"),
                            tenant_id=sk_owner_tid,
                        )
                    except Exception:  # noqa: BLE001
                        pass

            if sk_st == "stopped":
                return history, "blocked"
            if sk_st == "cooldown":
                if result_out is not None:
                    result_out["cooldown_retry_s"] = int(sk_meta.get("retry_after_s") or 180)
                    result_out["cooldown_reason"] = str(sk_meta.get("reason") or "rate_limited")
                return history, "cooldown"
            if sk_st == "vetoed":
                pending.clear()
                _drain_stream()
                v_reason = str(sk_meta.get("reason") or "skill_guardrail_veto")
                outcome = {"changed": False, "vetoed": True, "error": v_reason, "reflex_ops": 0}
                focus_hint = (
                    f"Skill '{skill_name}' vetoed by local guardrail ({v_reason}); "
                    "select a valid organic item or compose a unique reply."
                )
                history.append({"step": step, "action": act, "outcome": outcome})
                record(step, act, outcome=outcome, before_path=before_path)
                continue
            if sk_st == "done":
                skill_reply_txt = ""
                for rk in ("reply_text", "comment", "body", "text"):
                    if call_args.get(rk):
                        skill_reply_txt = str(call_args[rk])
                        sent_replies.append(skill_reply_txt)
                        task_session_replies.append(skill_reply_txt)
                if is_reply_skill and store is not None and hasattr(store, "record_interaction"):
                    eff_u = skill_target_url or (new_clips[-1] if (new_clips and str(new_clips[-1]).startswith(("http://", "https://"))) else "")
                    eff_k = canonical_interaction_target_key(site, eff_u) if eff_u else skill_target_key
                    if eff_k or skill_reply_txt:
                        try:
                            store.record_interaction(
                                tenant_id=tenant_id,
                                profile=profile_name or "default",
                                site=site or "generic",
                                action_kind="reply",
                                target_key=eff_k,
                                target_url=eff_u,
                                reply_text=skill_reply_txt,
                                task_id=task_id,
                            )
                            recorded_ledger_this_task = True
                        except Exception:  # noqa: BLE001
                            pass
                no_change_streak = 0
                unsubmitted_draft_open = False
                last_typed_draft = ""
                changed_since_premature_done = True
                after_pil = desk.get_pil_image() if hasattr(desk, "get_pil_image") else pil_img
                after_jpg = (
                    prepare_planner_jpeg(after_pil, max_width=1024, quality=planner_jpeg_quality)
                    if after_pil is not None
                    else frame_jpeg
                )
                after_path = _save(shots, f"step-{step:02d}-after.jpg", after_jpg, privacy)
                latency_ms = int((time.time() - t0) * 1000)
                outcome = {
                    "changed": True,
                    "reflex_ops": len(sk_hist),
                    "latency_ms": latency_ms,
                }
                if new_clips:
                    outcome["clipboard"] = new_clips[-1]
                sk_cue = CompletionJudge.detect_post_step_terminal_cue(
                    after_pil,
                    goal=goal,
                    action=act,
                    changed=True,
                    win_title=active_win_title_fn(),
                    new_clip=(new_clips[-1] if new_clips else ""),
                    unsubmitted_draft_open=False,
                    had_prior_draft=bool(skill_reply_txt),
                    already_emitted_cues=emitted_terminal_cues,
                    exclude_texts=all_typed_texts,
                )
                if sk_cue:
                    outcome["terminal_cue"] = sk_cue
                history.append({
                    "step": step,
                    "action": act,
                    "outcome": outcome,
                    "skill_substeps": sk_hist,
                    "_substep_images": dict(sk_meta.get("step_images") or {}),
                })
                record(step, act, outcome=outcome, before_path=before_path, after_path=after_path, latency_ms=latency_ms)
                continue

            # `sk_st == "handoff"` (Bidirectional OSR Side-Exit):
            pending.clear()
            _drain_stream()
            h_reason = str(sk_meta.get("reason") or "skill_handoff")
            if sk_hist:
                no_change_streak = 0
                raw_sub_imgs = sk_meta.get("step_images") or {}
                for sub_i, sub_e in enumerate(sk_hist):
                    new_step_no = len(history)
                    sub_img = raw_sub_imgs.get(sub_e.get("step")) or raw_sub_imgs.get(sub_i)
                    if sub_img is not None:
                        step_images[new_step_no] = sub_img
                    reindexed_sub = {**sub_e, "step": new_step_no}
                    history.append(reindexed_sub)
                    record(
                        new_step_no,
                        reindexed_sub["action"],
                        grounded=reindexed_sub.get("grounded"),
                        outcome=reindexed_sub.get("outcome"),
                    )
            else:
                no_change_streak += 1
                outcome = {"changed": False, "error": h_reason, "reflex_ops": 0}
                history.append({"step": step, "action": act, "outcome": outcome})
                record(step, act, outcome=outcome, before_path=before_path)
            focus_hint = (
                f"Micro-skill '{skill_name}' side-exited ({h_reason}); "
                "inspect current screen and continue with primitive actions."
            )
            continue

        if kind == "run_code":
            from .ptc import run_code as _run_code
            rc_res = _run_code(
                desk, str(act.get("code") or ""),
                timeout=run_code_timeout,
                should_interrupt=_spindle_interrupt,
            )
            if rc_res.get("interrupted"):
                pending.clear()
                _drain_stream()
        elif kind in ("click", "double_click", "right_click", "hover"):
            is_hover = kind == "hover"
            btn_num = 3 if kind == "right_click" else _parse_mouse_button(act.get("button"))
            n_clicks = 2 if kind == "double_click" else max(1, min(3, int(act.get("clicks") or 1)))
            clear_first_click = (not is_hover) and bool(act.get("clear_first", False))
            is_txt_click = _is_text_input_click(act) and btn_num == 1
            pre_click_dhash = dhash_bytes(pil_img)
            last_click_cache_key = ""
            if not is_hover:
                input_focused = is_txt_click
                if not is_txt_click:
                    focus_verified = False
                tab_focus_armed = False
                address_bar_armed = False
                last_clicked_target = str(act.get("target") or "")
            fast_focus = is_hover or is_txt_click
            if not fast_focus and hasattr(desk, "expect_visual_jump"):
                desk.expect_visual_jump(0.85)
            elif fast_focus and is_txt_click and hasattr(desk, "expect_visual_jump"):
                # Focusing an `<input>` can expand a floating label / border ring without being a modal interruption
                desk.expect_visual_jump(0.45)
            target = act.get("target")
            approx_b = normalize_box_01(act.get("approx_box") or act.get("box"))
            if target or approx_b is not None:
                if approx_b:
                    last_approx_roi = (approx_b["left"], approx_b["top"], approx_b["right"], approx_b["bottom"])
                ckey = ""
                fresh_ground_to_cache = False
                if target:
                    wm_t = (desk.window_titles() or [""])[0] if hasattr(desk, "window_titles") else ""
                    ckey = local_box_cache_key(pil_img, str(target), approx_b, window_title=wm_t)
                    last_click_cache_key = ckey
                    if is_txt_click and not is_hover:
                        last_input_cache_key = ckey
                    prior_hotspot = 0
                    if approx_b and not is_hover and not is_txt_click:
                        acx, acy = _center(approx_b, desk.width, desk.height)
                        prior_hotspot = count_spatial_hotspot_clicks(recent_spatial_clicks, step, (acx, acy))
                    had_click_miss = (no_change_streak > 0) and (last_click_xy is not None)
                    force_reground = (
                        had_click_miss
                        or (repeat_streak > 0)
                        or (prior_hotspot >= 2)
                        or (is_txt_click and last_input_miss_reground)
                    )
                    cached = None if force_reground else _box_cache_get(store, ckey)
                    if cached and cached.get("box") and tombstones is not None:
                        if tombstones.overlaps_box(pre_click_dhash, cached["box"]):
                            _box_cache_invalidate(store, ckey)
                            cached = None
                            force_reground = True
                            if result_out is not None:
                                result_out["tombstone_hits"] = int(result_out.get("tombstone_hits", 0)) + 1
                    if cached and cached.get("box"):
                        g_info = {
                            "box": normalize_box_01(cached["box"]),
                            "confidence": cached.get("confidence", 0.9),
                            "source": "dhash_box_cache",
                        }
                    else:
                        if hasattr(grounder, "ground"):
                            try:
                                g_info = grounder.ground(
                                    pil_img,
                                    str(target),
                                    approx_box=approx_b,
                                    cached_box=None,
                                    tombstones=tombstones,
                                    dhash_hex=pre_click_dhash,
                                    retry_mode=force_reground,
                                    is_text_input=is_txt_click,
                                )
                            except TypeError:
                                g_info = grounder.locate_target(
                                    pil_img,
                                    str(target),
                                    approx_box=approx_b,
                                    retry_mode=force_reground,
                                    is_text_input=is_txt_click,
                                )
                        else:
                            try:
                                g_info = grounder.locate_target(
                                    pil_img,
                                    str(target),
                                    approx_box=approx_b,
                                    retry_mode=force_reground,
                                    is_text_input=is_txt_click,
                                    tombstones=tombstones,
                                    dhash_hex=pre_click_dhash,
                                )
                            except TypeError:
                                try:
                                    g_info = grounder.locate_target(
                                        pil_img,
                                        str(target),
                                        approx_box=approx_b,
                                        retry_mode=force_reground,
                                        is_text_input=is_txt_click,
                                    )
                                except TypeError:
                                    g_info = grounder.locate_target(
                                        pil_img,
                                        str(target),
                                        approx_box=approx_b,
                                        retry_mode=force_reground,
                                    )
                        if g_info.get("tombstone_repelled") and result_out is not None:
                            result_out["tombstone_hits"] = int(result_out.get("tombstone_hits", 0)) + 1
                        if (
                            g_info.get("box")
                            and g_info.get("source") != "dhash_box_cache"
                            and float(g_info.get("confidence", 0)) >= ground_low_conf
                        ):
                            fresh_ground_to_cache = True
                else:
                    eff_approx = approx_b
                    if not is_hover and eff_approx is not None and tombstones is not None:
                        if tombstones.overlaps_box(pre_click_dhash, eff_approx):
                            rep_sub = tombstones.repel_subbox(pre_click_dhash, eff_approx)
                            if rep_sub is not None:
                                eff_approx = rep_sub
                                if result_out is not None:
                                    result_out["tombstone_hits"] = int(result_out.get("tombstone_hits", 0)) + 1
                    g_info = {"box": eff_approx, "confidence": 0.85, "source": "planner_approx_box"}

                box_01 = g_info.get("box") or {"left": 0.45, "top": 0.45, "right": 0.55, "bottom": 0.55}
                if (
                    is_txt_click
                    and approx_b is not None
                    and g_info.get("source") == "tombstone_repelled"
                    and not (tombstones is not None and tombstones.overlaps_box(pre_click_dhash, approx_b))
                ):
                    box_01 = approx_b
                is_dense_opt_click = (not is_hover) and (not is_txt_click) and is_dense_option_target(str(target or ""))
                if is_txt_click and not is_hover:
                    sample_b01 = normalize_box_01(g_info.get("input_core_box")) or _refine_input_box(pil_img, box_01)
                elif is_dense_opt_click:
                    sample_b01 = tighten_dense_option_box(box_01)
                else:
                    sample_b01 = box_01
                if not is_hover and g_info.get("source") != "local_ocr_snap":
                    w_cur = max(1, int(getattr(desk, "width", 1366) or 1366))
                    if not is_txt_click and (float(sample_b01["right"]) - float(sample_b01["left"])) * w_cur > 96.0:
                        mid_x01 = (float(sample_b01["left"]) + float(sample_b01["right"])) * 0.5
                        half_42 = 42.0 / float(w_cur)
                        sample_b01 = normalize_box_01({
                            "left": mid_x01 - half_42,
                            "right": mid_x01 + half_42,
                            "top": sample_b01["top"],
                            "bottom": sample_b01["bottom"],
                        }) or sample_b01
                    cand_cx, cand_cy = _center(sample_b01, desk.width, desk.height)
                    ok_spot, veto_err = check_destructive_click_veto(
                        pil_img, cand_cx, cand_cy, str(target or ""), is_text_input=is_txt_click
                    )
                    if not ok_spot:
                        no_change_streak += 1
                        pending.clear()
                        _drain_stream()
                        last_click_xy = (float(cand_cx), float(cand_cy))
                        _record_tombstone(
                            pre_click_dhash,
                            cand_cx,
                            cand_cy,
                            target_str=str(target or ""),
                            reason=veto_err,
                            cache_key=ckey,
                        )
                        outcome = {"changed": False, "vetoed": True, "error": veto_err}
                        focus_hint = (
                            f"SAFETY VETO ({veto_err}): Coordinates for '{target}' landed on an unrequested "
                            "destructive control (e.g. Delete Account / Logout). Re-inspect the screen "
                            "(check whether the expected button is missing, scrolled, or behind a modal) and re-ground."
                        )
                        history.append({"step": step, "action": act, "outcome": outcome})
                        record(step, act, outcome=outcome, before_path=before_path)
                        continue
                if fresh_ground_to_cache and ckey:
                    _box_cache_put(store, ckey, g_info)
                if is_hover:
                    if hasattr(desk, "hover_box"):
                        px, py = desk.hover_box(box_01)
                    else:
                        px, py = sample_box_point(box_01, desk.width, desk.height)
                        if hasattr(desk, "hover"):
                            desk.hover(px, py)
                        else:
                            desk.move_to(px, py)
                elif n_clicks == 2 and btn_num == 1 and hasattr(desk, "double_click_box"):
                    px, py = desk.double_click_box(sample_b01)
                elif btn_num == 3 and n_clicks == 1 and hasattr(desk, "right_click_box"):
                    px, py = desk.right_click_box(sample_b01)
                elif hasattr(desk, "click_box"):
                    if btn_num != 1 or n_clicks != 1:
                        try:
                            px, py = desk.click_box(sample_b01, button=btn_num, clicks=n_clicks)
                        except TypeError:
                            px, py = sample_box_point(sample_b01, desk.width, desk.height)
                            desk.click(px, py, button=btn_num, clicks=n_clicks)
                    else:
                        px, py = desk.click_box(sample_b01)
                else:
                    px, py = sample_box_point(sample_b01, desk.width, desk.height)
                    if btn_num != 1 or n_clicks != 1:
                        desk.click(px, py, button=btn_num, clicks=n_clicks)
                    else:
                        desk.click(px, py)

                if not is_hover:
                    clicked_xy = (float(px), float(py))
                    if is_txt_click:
                        last_input_click_xy = (float(px), float(py))

                if not is_hover and is_txt_click and btn_num == 1:
                    outer_click_box_01 = dict(box_01)
                    px, py, box_01, probed_reclicked = probe_ibeam_input_focus(
                        desk, box_01, px, py, base_seq=base_seq
                    )
                    clicked_xy = (float(px), float(py))
                    last_input_click_xy = (float(px), float(py))
                    if probed_reclicked and target:
                        _box_cache_put(store, ckey, {**g_info, "box": box_01})
                    if getattr(desk, "xd", None) is not None and hasattr(desk, "_sleep"):
                        desk._sleep(0.085)
                    post_click_pil = desk.get_pil_image() if hasattr(desk, "get_pil_image") else None
                    focus_diff_px = _compute_roi_focus_diff_px(pil_img, post_click_pil, outer_click_box_01)
                    cur_sh = str(desk.cursor_shape() or "") if hasattr(desk, "cursor_shape") else ""
                    seq_changed = bool(
                        base_seq is not None
                        and hasattr(desk, "capture_change_seq")
                        and desk.capture_change_seq() != base_seq
                    )
                    has_focus_sensors = bool(
                        hasattr(desk, "cursor_shape")
                        or getattr(desk, "cursor_focus_verify", False)
                        or getattr(desk, "xd", None) is not None
                    )
                    if not has_focus_sensors:
                        focus_verified = True
                    else:
                        genuine_ib = (
                            cur_sh == "ibeam"
                            and _verify_genuine_editable_ibeam(
                                desk,
                                pil_img,
                                outer_click_box_01,
                                sample_b01,
                                px,
                                py,
                                focus_diff_px,
                                target_hint=str(target or ""),
                            )
                        )
                        focus_verified = (
                            genuine_ib
                            or (focus_diff_px >= 6)
                            or (seq_changed and cur_sh in ("wait", ""))
                        )
                    focus_win_title = active_win_title_fn()
                    focus_win_id = desk.active_window_id() if hasattr(desk, "active_window_id") else None
                    last_approx_roi = (box_01["left"], box_01["top"], box_01["right"], box_01["bottom"])
                    # Hard Bone #2: if input click failed editable focus verification (including static `<h2>` `ibeam`!),
                    # record tombstone immediately and drain any queued follow-up `type`!
                    if (
                        (getattr(desk, "cursor_focus_verify", False) or getattr(desk, "xd", None) is not None)
                        and hasattr(desk, "cursor_shape")
                        and not focus_verified
                        and not (seq_changed and cur_sh in ("wait", ""))
                    ):
                        input_focused = False
                        focus_verified = False
                        last_input_miss_reground = True
                        clear_first_click = False
                        miss_reason = "static_text_ibeam_rejected" if cur_sh == "ibeam" else "input_focus_miss"
                        _record_tombstone(
                            pre_click_dhash,
                            px,
                            py,
                            target_str=str(target or ""),
                            reason=miss_reason,
                            cache_key=ckey,
                        )
                        pending.clear()
                        _drain_stream()
                        focus_hint = (
                            f"Previous input click on '{target}' hit static page text (`<h2>`/`<p>`) instead of an editable `<input>` box. "
                            "Click LOWER directly inside the bordered `<input>` rectangle before typing."
                            if cur_sh == "ibeam"
                            else f"Previous input click on '{target}' landed outside an editable field (non-ibeam cursor, 0 focus change). "
                            "Re-inspect the screenshot carefully and click directly inside the input box before typing."
                        )
                    else:
                        last_input_miss_reground = False
                else:
                    last_approx_roi = (box_01["left"], box_01["top"], box_01["right"], box_01["bottom"])

                if clear_first_click:
                    gate_clr = _enforce_pre_typing_gate("click", pre_pil=pil_img, is_clear_first=True)
                    if gate_clr is not None:
                        no_change_streak += 1
                        focus_hint = (
                            "HARD INPUT-FOCUS GATE: Refused Ctrl+A (`clear_first`) because input focus was not verified "
                            f"({gate_clr.get('error')}). Click directly inside the editable input core first."
                        )
                        history.append({"step": step, "action": act, "outcome": gate_clr})
                        record(step, act, outcome=gate_clr, before_path=before_path)
                        continue
                    last_typed_draft = ""
                    unsubmitted_draft_open = False
                    if hasattr(desk, "clear_focused_input"):
                        desk.clear_focused_input()
                    else:
                        desk.press("ctrl+a")
                        desk.press("BackSpace")
                grounded = {
                    "target": str(target or ""),
                    "box": box_01,
                    "confidence": g_info.get("confidence"),
                    "source": g_info.get("source"),
                    "x": round(px, 1),
                    "y": round(py, 1),
                }
            else:
                px, py = float(act["x"]), float(act["y"])
                if not is_hover:
                    ok_spot_xy, veto_err_xy = check_destructive_click_veto(
                        pil_img, px, py, str(target or ""), is_text_input=is_txt_click
                    )
                    if not ok_spot_xy:
                        no_change_streak += 1
                        pending.clear()
                        _drain_stream()
                        last_click_xy = (float(px), float(py))
                        _record_tombstone(
                            pre_click_dhash,
                            px,
                            py,
                            target_str=str(target or ""),
                            reason=veto_err_xy,
                        )
                        outcome = {"changed": False, "vetoed": True, "error": veto_err_xy}
                        focus_hint = (
                            f"SAFETY VETO ({veto_err_xy}): Coordinates ({int(round(px))},{int(round(py))}) landed on "
                            "an unrequested destructive control (e.g. Delete Account / Logout). Re-inspect screen."
                        )
                        history.append({"step": step, "action": act, "outcome": outcome})
                        record(step, act, outcome=outcome, before_path=before_path)
                        continue
                if is_hover:
                    if hasattr(desk, "hover"):
                        desk.hover(px, py)
                    else:
                        desk.move_to(px, py)
                elif n_clicks == 2 and btn_num == 1 and hasattr(desk, "double_click"):
                    desk.double_click(px, py)
                elif btn_num == 3 and n_clicks == 1 and hasattr(desk, "right_click"):
                    desk.right_click(px, py)
                elif btn_num != 1 or n_clicks != 1:
                    desk.click(px, py, button=btn_num, clicks=n_clicks)
                else:
                    desk.click(px, py)
                if not is_hover:
                    clicked_xy = (float(px), float(py))
                    if is_txt_click:
                        last_input_click_xy = (float(px), float(py))
                if not is_hover and is_txt_click and btn_num == 1:
                    w_d = max(1, int(getattr(desk, "width", 1366) or 1366))
                    h_d = max(1, int(getattr(desk, "height", 768) or 768))
                    seed_b = normalize_box_01({
                        "left": (px - 60.0) / w_d,
                        "right": (px + 60.0) / w_d,
                        "top": (py - 18.0) / h_d,
                        "bottom": (py + 18.0) / h_d,
                    })
                    px, py, shifted_b, _ = probe_ibeam_input_focus(desk, seed_b, px, py, base_seq=base_seq)
                    clicked_xy = (float(px), float(py))
                    last_input_click_xy = (float(px), float(py))
                    last_approx_roi = (shifted_b["left"], shifted_b["top"], shifted_b["right"], shifted_b["bottom"])
                    post_xy_pil = desk.get_pil_image() if hasattr(desk, "get_pil_image") else None
                    cur_sh_xy = str(desk.cursor_shape() or "") if hasattr(desk, "cursor_shape") else ""
                    focus_verified = (
                        not hasattr(desk, "cursor_shape")
                        or cur_sh_xy == "ibeam"
                        or _compute_roi_focus_diff_px(pil_img, post_xy_pil, shifted_b) >= 6
                    )
                    focus_win_title = active_win_title_fn()
                    focus_win_id = desk.active_window_id() if hasattr(desk, "active_window_id") else None
                if clear_first_click:
                    gate_clr_xy = _enforce_pre_typing_gate("click", pre_pil=pil_img, is_clear_first=True)
                    if gate_clr_xy is not None:
                        no_change_streak += 1
                        focus_hint = (
                            "HARD INPUT-FOCUS GATE: Refused Ctrl+A (`clear_first`) because input focus was not verified "
                            f"({gate_clr_xy.get('error')}). Click directly inside the editable input core first."
                        )
                        history.append({"step": step, "action": act, "outcome": gate_clr_xy})
                        record(step, act, outcome=gate_clr_xy, before_path=before_path)
                        continue
                    last_typed_draft = ""
                    unsubmitted_draft_open = False
                    if hasattr(desk, "clear_focused_input"):
                        desk.clear_focused_input()
                    else:
                        desk.press("ctrl+a")
                        desk.press("BackSpace")
                grounded = {"x": round(px, 1), "y": round(py, 1), "source": "direct_xy"}
        elif kind == "drag":
            input_focused = False
            focus_verified = False
            composer_click_focused = False
            tab_focus_armed = False
            if hasattr(desk, "expect_visual_jump"):
                desk.expect_visual_jump(0.85)
            fb = normalize_box_01(act.get("from_box") or act.get("start_box"))
            tb = normalize_box_01(act.get("to_box") or act.get("end_box"))
            if fb is not None and tb is not None:
                last_approx_roi = (
                    min(fb["left"], tb["left"]),
                    min(fb["top"], tb["top"]),
                    max(fb["right"], tb["right"]),
                    max(fb["bottom"], tb["bottom"]),
                )
                if hasattr(desk, "drag_box_to_box"):
                    (x1, y1), (x2, y2) = desk.drag_box_to_box(fb, tb)
                else:
                    x1, y1 = sample_box_point(fb, desk.width, desk.height)
                    x2, y2 = sample_box_point(tb, desk.width, desk.height)
                    desk.drag(x1, y1, x2, y2)
                grounded = {
                    "from_box": fb,
                    "to_box": tb,
                    "x1": round(x1, 1),
                    "y1": round(y1, 1),
                    "x2": round(x2, 1),
                    "y2": round(y2, 1),
                    "source": "drag_boxes",
                }
            else:
                x1, y1 = float(act["x1"]), float(act["y1"])
                x2, y2 = float(act["x2"]), float(act["y2"])
                desk.drag(x1, y1, x2, y2)
                grounded = {
                    "x1": round(x1, 1),
                    "y1": round(y1, 1),
                    "x2": round(x2, 1),
                    "y2": round(y2, 1),
                    "source": "direct_drag_xy",
                }
        elif kind == "type":
            typed_str = str(act.get("text") or "")
            gate_type = _enforce_pre_typing_gate(
                "type", pre_pil=pil_img, is_clear_first=bool(act.get("clear_first", False))
            )
            if gate_type is not None:
                no_change_streak += 1
                if gate_type.get("blocked") == "unexpected_overlay_stole_focus":
                    focus_hint = (
                        "HARD INPUT-FOCUS GATE: An unexpected modal/overlay or window change stole focus after your input click. "
                        "Inspect and dismiss the popup first, then re-click the input field before typing."
                    )
                else:
                    focus_hint = (
                        "HARD INPUT-FOCUS GATE: Typing blocked because no editable input field is verified focused "
                        f"({gate_type.get('error')}). Click inside the editable input box with is_text_input=true first."
                    )
                history.append({"step": step, "action": act, "outcome": gate_type})
                record(step, act, outcome=gate_type, before_path=before_path)
                continue
            fast_focus = True
            input_focused = True
            is_reply_field = bool(re.search(r"(\bcomment\b|\breply\b|评论|回复)", last_clicked_target, re.IGNORECASE))
            if is_reply_field and len(typed_str.strip()) >= 12:
                if is_duplicate_reply_3gram(typed_str, sent_replies):
                    pending.clear()
                    _drain_stream()
                    outcome = {"changed": False, "vetoed": True, "error": "duplicate_reply_3gram_veto"}
                    focus_hint = "Reply vetoed by 3-gram duplicate guardrail; compose a fresh, specific reply."
                    history.append({"step": step, "action": act, "outcome": outcome})
                    record(step, act, outcome=outcome, before_path=before_path)
                    continue
                if store is not None and hasattr(store, "check_target_claimed"):
                    t_k_cand, _ = _infer_active_thread_key()
                    if t_k_cand:
                        claimed_t = store.check_target_claimed(
                            tenant_id,
                            site or "generic",
                            t_k_cand,
                            profile=profile_name or None,
                            fleet_dedup=fleet_dedup,
                        )
                        if claimed_t is not None and (
                            (fleet_dedup and claimed_t.get("profile") != (profile_name or "default"))
                            or (task_id is None or claimed_t.get("task_id") != task_id)
                        ):
                            pending.clear()
                            _drain_stream()
                            v_err = f"fleet_target_already_engaged:{claimed_t.get('profile')}"
                            outcome = {"changed": False, "vetoed": True, "error": v_err}
                            focus_hint = (
                                f"Thread ({t_k_cand}) was already replied to by fleet account "
                                f"'{claimed_t.get('profile')}'; navigate to another thread."
                            )
                            history.append({"step": step, "action": act, "outcome": outcome})
                            record(step, act, outcome=outcome, before_path=before_path)
                            continue
            if len(typed_str.strip()) >= 8:
                all_typed_texts.append(typed_str)
                if address_bar_armed and typed_str.strip().lower().startswith(("http://", "https://")):
                    _tu = typed_str.strip().split()[0].rstrip(".,;:!?)")
                    if _tu and _tu not in known_urls:
                        known_urls.append(_tu)
            tgt_for_draft = str(last_clicked_target or "")
            is_non_outbound_input = bool(
                _NON_OUTBOUND_INPUT_TARGET_RE.search(tgt_for_draft)
                and not _EXPLICIT_OUTBOUND_INPUT_TARGET_RE.search(tgt_for_draft)
            )
            last_typed_was_non_outbound = is_non_outbound_input
            if not address_bar_armed and not is_non_outbound_input and typed_str.strip():
                last_typed_draft = typed_str
                unsubmitted_draft_open = True
            select_all_armed = False
            if len(typed_str.strip()) >= 16:
                sent_replies.append(typed_str)
                if is_reply_field:
                    task_session_replies.append(typed_str)
            if bool(act.get("clear_first", False)):
                if hasattr(desk, "clear_focused_input"):
                    desk.clear_focused_input()
                else:
                    desk.press("ctrl+a")
                    desk.press("BackSpace")
            desk.type_text(typed_str)
        elif kind in ("type_secret", "type_totp"):
            req_field = "totp" if kind == "type_totp" else str(act.get("field") or "password")
            clear_first_s = bool(act.get("clear_first", False))
            if secret_resolver is None:
                no_change_streak += 1
                pending.clear()
                _drain_stream()
                outcome = {"changed": False, "error": "no_credential_bound_to_profile"}
                history.append({"step": step, "action": act, "outcome": outcome})
                record(step, act, outcome=outcome, before_path=before_path)
                continue
            gate_sec = _enforce_pre_typing_gate(kind, pre_pil=pil_img, is_clear_first=clear_first_s)
            if gate_sec is not None:
                no_change_streak += 1
                if gate_sec.get("blocked") == "unexpected_overlay_stole_focus":
                    focus_hint = (
                        "HARD INPUT-FOCUS GATE: Secret typing refused because an unexpected popup/window stole focus. "
                        "Dismiss the popup and re-click the credential input field first."
                    )
                else:
                    focus_hint = "Click the target input field with `is_text_input`:true before calling `type_secret` / `type_totp`."
                history.append({"step": step, "action": act, "outcome": gate_sec})
                record(step, act, outcome=gate_sec, before_path=before_path)
                continue
            # NEVER pull `active_url` from `known_urls` (polluted by `search`/`fetch`) or arbitrary share-link clipboards;
            # ONLY trust an explicit `ctrl+l -> ctrl+c` address-bar copy or the browser's initial `start_url`!
            live_act_url = verified_address_bar_url or (initial_browser_urls[-1] if initial_browser_urls else "")
            sec_ctx = {
                "active_url": live_act_url,
                "window_title": active_win_title_fn(),
            }
            try:
                try:
                    secret_val, secret_meta = secret_resolver(req_field, sec_ctx)  # type: ignore[call-arg]
                except TypeError:
                    secret_val, secret_meta = secret_resolver(req_field)
            except (KeyError, PermissionError, ValueError) as exc:
                no_change_streak += 1
                pending.clear()
                _drain_stream()
                outcome = {"changed": False, "error": f"{type(exc).__name__}: {exc}"}
                history.append({"step": step, "action": act, "outcome": outcome})
                record(step, act, outcome=outcome, before_path=before_path)
                continue
            fast_focus = True
            input_focused = True
            unsubmitted_draft_open = True
            if hasattr(desk, "type_secret_physical"):
                desk.type_secret_physical(secret_val, clear_first=clear_first_s)
            else:
                if clear_first_s and hasattr(desk, "clear_focused_input"):
                    desk.clear_focused_input()
                desk.type_text(secret_val, allow_typo=False)
            grounded = {"field": req_field, "kind": secret_meta.get("kind", "secret"), "remaining_s": secret_meta.get("remaining_s")}
        elif kind == "press":
            key = str(act.get("key") or "Enter")
            norm_key = key.lower().replace(" ", "")
            goal_low_k = str(goal or "").lower()
            is_unasked_select_all = (
                norm_key in ("ctrl+a", "control+a", "meta+a")
                and not any(k in goal_low_k for k in ("select all", "ctrl+a", "全选"))
                and not address_bar_armed
            )
            is_bare_web_hotkey = (
                len(norm_key) == 1
                and norm_key in ("j", "k", "l", "c", "r", "n", "/", "?")
                and f"'{norm_key}'" not in goal_low_k
                and f'"{norm_key}"' not in goal_low_k
                and f"press {norm_key}" not in goal_low_k
                and "shortcut" not in goal_low_k
                and "hotkey" not in goal_low_k
            )
            if is_unasked_select_all or is_bare_web_hotkey:
                gate_k = _enforce_pre_typing_gate("press", pre_pil=pil_img, is_clear_first=is_unasked_select_all)
                if gate_k is not None:
                    no_change_streak += 1
                    focus_hint = (
                        f"HARD ANTI-HOTKEY GATE: Blocked unfocused `press({key!r})` ({gate_k.get('error')}) "
                        "to prevent whole-page Ctrl+A selection or accidental single-key web shortcuts."
                    )
                    history.append({"step": step, "action": act, "outcome": gate_k})
                    record(step, act, outcome=gate_k, before_path=before_path)
                    continue
            was_addr_armed = address_bar_armed
            if norm_key in ("ctrl+l", "control+l", "alt+d", "meta+l"):
                address_bar_armed = True
                input_focused = True
                focus_verified = True
                tab_focus_armed = False
                focus_win_title = active_win_title_fn()
                focus_win_id = desk.active_window_id() if hasattr(desk, "active_window_id") else None
                last_approx_roi = (0.0, 0.0, 1.0, 0.12)
                last_input_click_xy = None
            elif norm_key in ("ctrl+c", "control+c", "meta+c") and was_addr_armed:
                address_bar_armed = True
            else:
                address_bar_armed = False
            if norm_key in ("ctrl+a", "control+a", "meta+a"):
                select_all_armed = True
            elif norm_key in ("backspace", "delete") and select_all_armed:
                last_typed_draft = ""
                unsubmitted_draft_open = False
                select_all_armed = False
            else:
                select_all_armed = False
            if key.lower() == "tab":
                input_focused = True
                tab_focus_armed = True
                focus_win_title = active_win_title_fn()
                focus_win_id = desk.active_window_id() if hasattr(desk, "active_window_id") else None
                last_approx_roi = None
                last_input_click_xy = None
            elif key.lower() in ("enter", "return", "escape", "esc"):
                input_focused = False
                focus_verified = False
                tab_focus_armed = False
                if key.lower() in ("enter", "return") and (was_addr_armed or last_typed_was_non_outbound):
                    last_typed_draft = ""
                    last_typed_was_non_outbound = False
            if key.lower() in ("enter", "return") and hasattr(desk, "expect_visual_jump"):
                desk.expect_visual_jump(1.0)
            if "c" in key.lower() and ("ctrl" in key.lower() or "control" in key.lower()):
                fast_focus = True
            desk.press(key)
        elif kind == "scroll":
            input_focused = False
            focus_verified = False
            composer_click_focused = False
            tab_focus_armed = False
            default_dy = 0.0 if ("dx" in act and "dy" not in act) else 400.0
            dy_val = float(act.get("dy", default_dy))
            dx_val = float(act.get("dx", 0.0))
            sc_box = normalize_box_01(act.get("approx_box") or act.get("box"))
            sx_val: float | None = None
            sy_val: float | None = None
            if sc_box is not None:
                last_approx_roi = (sc_box["left"], sc_box["top"], sc_box["right"], sc_box["bottom"])
                sx_val, sy_val = sample_box_point(sc_box, desk.width, desk.height)
                grounded = {"box": sc_box, "x": round(sx_val, 1), "y": round(sy_val, 1), "source": "scroll_container_box"}
            elif act.get("x") is not None and act.get("y") is not None:
                sx_val, sy_val = float(act["x"]), float(act["y"])
            if dx_val != 0.0 or sx_val is not None or sy_val is not None:
                try:
                    desk.scroll(dy_val, dx=dx_val, x=sx_val, y=sy_val)
                except TypeError:
                    desk.scroll(dy_val)
            else:
                desk.scroll(dy_val)
        elif kind == "file_dialog_pick":
            input_focused = False
            focus_verified = False
            tab_focus_armed = False
            raw_fns = act.get("filenames")
            if isinstance(raw_fns, list) and raw_fns:
                pick_list = [str(x) for x in raw_fns if str(x).strip()]
            else:
                single_f = str(act.get("media_slot") or act.get("path") or "").strip()
                pick_list = [single_f] if single_f else []
            try:
                pick_res = pick_files_in_gtk_dialog(
                    desk,
                    pick_list,
                    container_media_dir=container_media_dir,
                    host_media_dir=eff_media_dir,
                )
            except (ValueError, FileNotFoundError) as exc:
                no_change_streak += 1
                pending.clear()
                _drain_stream()
                outcome = {"changed": False, "error": f"{type(exc).__name__}: {exc}"}
                history.append({"step": step, "action": act, "outcome": outcome})
                record(step, act, outcome=outcome, before_path=before_path)
                continue
            grounded = {"picked_files": pick_res["picked_files"], "pick_mode": pick_res["mode"], "dialog_target": pick_res["dialog_target"]}
        elif kind == "await_ready":
            ar_box = normalize_box_01(act.get("approx_box") or act.get("box"))
            ar_timeout = float(act.get("timeout_s") or 60.0)
            r_wait = wait_until_target_ready(
                desk,
                str(act.get("target") or ""),
                ar_box,
                timeout_s=ar_timeout,
                should_stop=should_stop,
                exclude_texts=all_typed_texts,
            )
            if r_wait.get("reason") == "stopped":
                outcome = {"reason": "operator stop switch", "stopped": True}
                history.append({"step": step, "action": {"type": "stopped"}, "outcome": outcome})
                record(step, {"type": "stopped"}, outcome=outcome, before_path=before_path)
                return history, "blocked"
            if (r_wait.get("banner") or {}).get("kind") == "cooldown":
                b_cd = r_wait["banner"]
                if result_out is not None:
                    result_out["cooldown_retry_s"] = int(b_cd.get("retry_after_s") or 180)
                    result_out["cooldown_reason"] = str(b_cd.get("raw_text") or "rate_limited")
                outcome = {
                    "changed": False,
                    "ready": False,
                    "reason": r_wait.get("reason"),
                    "cooldown_retry_s": int(b_cd.get("retry_after_s") or 180),
                }
                history.append({"step": step, "action": act, "outcome": outcome})
                record(step, act, outcome=outcome, before_path=before_path)
                return history, "cooldown"
            is_ready = bool(r_wait.get("ready"))
            # Passive `await_ready` observation must NEVER poison `no_change_streak` into `retry_mode=True`!
            if is_ready:
                no_change_streak = 0
            else:
                pending.clear()
                _drain_stream()
                if r_wait.get("reason") == "static_screen_settled_no_spinner":
                    focus_hint = (
                        "Screen is already static with zero loading spinner; if a cookie/GDPR Consent or promo dialog "
                        "is blocking the target, click its 'Consent' / 'Accept' / 'Close' button directly instead of waiting."
                    )
                else:
                    focus_hint = f"Target did not become ready ({r_wait.get('reason')}); inspect current screen."
            after_pil_ar = desk.get_pil_image() if hasattr(desk, "get_pil_image") else pil_img
            after_jpg_ar = (
                prepare_planner_jpeg(after_pil_ar, max_width=1024, quality=planner_jpeg_quality)
                if after_pil_ar is not None
                else frame_jpeg
            )
            after_path = _save(shots, f"step-{step:02d}-after.jpg", after_jpg_ar, privacy)
            outcome = {
                "changed": is_ready,
                "ready": is_ready,
                "wait_s": r_wait.get("waited_s", 0.0),
                "reason": r_wait.get("reason"),
                "no_change_streak": no_change_streak,
                "latency_ms": int((time.time() - t0) * 1000),
            }
            grounded = {"box": ar_box, "source": "await_ready"}
            history.append({"step": step, "action": act, "grounded": grounded, "outcome": outcome})
            record(step, act, grounded=grounded, outcome=outcome, before_path=before_path, after_path=after_path, latency_ms=outcome["latency_ms"])
            continue
        elif kind == "wait":
            time.sleep(min(2.0, max(0.0, float(act.get("ms", 300)) / 1000.0)))
        else:
            raise ValueError(f"unknown action: {act}")

        # Spindle adaptive settle wait (tri-state: confirmed | animating | no_change)
        wait_status = "no_change"
        if kind == "wait":
            after_jpeg = frame_jpeg
            changed, waited = True, 0.2
            wait_status = "confirmed"
        elif hasattr(desk, "wait_for_change"):
            nc_timeout = (
                None
                if fast_focus
                else choose_nochange_timeout(kind, change_timeout, no_change_streak=no_change_streak)
            )
            try:
                if nc_timeout is not None:
                    after_jpeg, changed, waited = desk.wait_for_change(
                        timeout=change_timeout,
                        since=base_seq,
                        fast_focus=fast_focus,
                        nochange_timeout=nc_timeout,
                        fmt="jpeg",
                    )
                else:
                    after_jpeg, changed, waited = desk.wait_for_change(
                        timeout=change_timeout,
                        since=base_seq,
                        fast_focus=fast_focus,
                        fmt="jpeg",
                    )
            except TypeError:
                try:
                    after_jpeg, changed, waited = desk.wait_for_change(
                        timeout=change_timeout,
                        since=base_seq,
                        fast_focus=fast_focus,
                        fmt="jpeg",
                    )
                except TypeError:
                    after_raw, changed, waited = desk.wait_for_change(timeout=change_timeout, since=base_seq)
                    after_jpeg = prepare_planner_jpeg(after_raw, max_width=1024, quality=planner_jpeg_quality)
                    if fast_focus:
                        changed = True
            if hasattr(desk, "last_wait_status"):
                try:
                    ws = str(desk.last_wait_status() or "").strip().lower()
                    wait_status = ws if ws in ("confirmed", "animating", "no_change") else (
                        "confirmed" if changed else "no_change"
                    )
                except Exception:  # noqa: BLE001
                    wait_status = "confirmed" if changed else "no_change"
            else:
                wait_status = "confirmed" if changed else "no_change"
            if wait_status == "animating" and not fast_focus:
                # UI is still loading/transitioning: abort remaining queued batch tail to avoid blind clicks
                pending.clear()
                _drain_stream()
        else:
            after_raw, changed, waited = wait_for_change(desk, frame_jpeg, timeout=change_timeout)
            after_jpeg = prepare_planner_jpeg(after_raw, max_width=1024, quality=planner_jpeg_quality)
            if fast_focus:
                changed = True
            wait_status = "confirmed" if changed else "no_change"

        # If a text-input click missed focus on a focus-verifying desktop, mark `changed=False` so Golden-Path pruning drops it!
        if kind in ("click", "double_click") and _is_text_input_click(act) and last_input_miss_reground and not input_focused:
            changed = False

        # Capture newly copied X11 clipboard content (zero-CDP exact URL extraction!)
        # Exclude `type` clipboard-paste self-writes from falsely marking unfocused typing as `changed=True`.
        new_clip = ""
        if kind not in ("type", "type_secret", "type_totp") and hasattr(desk, "read_clipboard"):
            cur_clip = desk.read_clipboard()
            if cur_clip and cur_clip != prev_clip:
                new_clip = cur_clip.strip()[:500]
                clipboard_history.append(new_clip)
                changed = True  # Copying a link to clipboard is a successful state transition!
                if (
                    kind == "press"
                    and address_bar_armed
                    and str(act.get("key") or "").lower().replace(" ", "") in ("ctrl+c", "control+c", "meta+c")
                    and new_clip.startswith(("http://", "https://"))
                ):
                    verified_address_bar_url = new_clip
                    address_bar_armed = False

        # Native-resolution typing verification: catch unfocused blind typing & whole-page Ctrl+A floods!
        typing_effect_info: dict[str, Any] | None = None
        if kind == "type" and str(act.get("text") or "").strip() and hasattr(desk, "get_pil_image"):
            spindle_raw_changed = (
                base_seq is not None
                and hasattr(desk, "capture_change_seq")
                and desk.capture_change_seq() != base_seq
            )
            is_real_x11_desk = getattr(desk, "xd", None) is not None
            if is_real_x11_desk or not spindle_raw_changed:
                after_type_pil = desk.get_pil_image()
                typing_effect_info = detect_typing_visual_effect(
                    pil_img,
                    after_type_pil,
                    roi=last_approx_roi,
                    clear_first=bool(act.get("clear_first", False)),
                )
                if not typing_effect_info["typed_visible"]:
                    changed = False
                    input_focused = False
                    focus_verified = False
                    if typing_effect_info["whole_page_selected"]:
                        focus_hint = (
                            "WARNING: Previous typing/clear_first selected page text because the input box was NOT focused. "
                            "Click directly inside the input rectangle (NOT its heading/label), and do NOT set clear_first=true on an empty field."
                        )
                    else:
                        focus_hint = (
                            "Previous typing produced no visible characters inside the input box (field was NOT focused). "
                            "Re-click inside the input rectangle (NOT its label/heading) before typing; leave clear_first=false on empty fields."
                        )

        elif (
            kind in ("click", "double_click")
            and bool(act.get("clear_first"))
            and _is_text_input_click(act)
            and getattr(desk, "xd", None) is not None
            and hasattr(desk, "get_pil_image")
            and last_approx_roi is not None
        ):
            try:
                after_clr_pil = desk.get_pil_image()
                im_a = pil_img.convert("L")
                im_b = after_clr_pil.convert("L")
                if im_a.size != im_b.size:
                    im_b = im_b.resize(im_a.size, Image.Resampling.BILINEAR)
                w_c, h_c = im_a.size
                diff_c = ImageChops.difference(im_a, im_b)
                full_ch = sum(diff_c.histogram()[19:])
                rl, rt, rr, rb = last_approx_roi
                rx0 = max(0, int(rl * w_c) - 48)
                ry0 = max(0, int(rt * h_c) - 32)
                rx1 = min(w_c, int(rr * w_c) + 48)
                ry1 = min(h_c, int(rb * h_c) + 32)
                roi_ch = sum(diff_c.crop((rx0, ry0, rx1, ry1)).histogram()[19:]) if (rx1 > rx0 and ry1 > ry0) else 0
                outside_ratio = max(0, full_ch - roi_ch) / float(max(1, w_c * h_c))
                if outside_ratio >= 0.035:
                    changed = False
                    input_focused = False
                    focus_verified = False
                    last_input_miss_reground = True
                    pending.clear()
                    _drain_stream()
                    typing_effect_info = {"typed_visible": False, "roi_changed_px": int(roi_ch), "whole_page_selected": True}
                    focus_hint = (
                        f"WARNING: click(clear_first=true) on '{act.get('target') or ''}' selected page text outside the input box "
                        "because the click hit the top floating label/border instead of the editable text line. "
                        "Click LOWER directly on the value text inside the input box (below the label) before typing."
                    )
            except Exception:  # noqa: BLE001
                pass

        if rc_res is not None and (rc_res.get("ok") or int(rc_res.get("actions") or 0) > 0):
            changed = True

        # Out-of-Band `HOST_FACTS`: X11 window title transition + Biba-safe new-window diff + download firewall
        after_win_title = active_win_title_fn()
        win_transition = ""
        if after_win_title and after_win_title != last_win_title:
            last_win_title = after_win_title
            if after_win_title not in observed_window_titles:
                observed_window_titles.append(after_win_title)
            win_transition = after_win_title[:48]
            changed = True
            recent_spatial_clicks.clear()
        new_win_classes: list[str] = []
        if hasattr(desk, "list_windows"):
            try:
                after_windows = list(desk.list_windows() or [])
                new_win_classes = diff_new_window_classes(before_windows, after_windows, limit=3)
            except Exception:  # noqa: BLE001
                new_win_classes = []
        if new_win_classes:
            changed = True
            recent_spatial_clicks.clear()
        if not changed:
            wait_status = "no_change"
        elif wait_status == "no_change":
            wait_status = "confirmed"
        newly_quarantined = scan_download_firewall_fn()

        # Hard Bone #2: Record dead click / unfocused typing coordinates into `TombstoneMemory` & invalidate `box_cache`!
        if not changed:
            if clicked_xy is not None and kind in ("click", "double_click", "right_click"):
                _record_tombstone(
                    pil_img,
                    clicked_xy[0],
                    clicked_xy[1],
                    target_str=str(act.get("target") or ""),
                    reason="no_change",
                    cache_key=last_click_cache_key,
                )
            elif kind == "type" and last_input_click_xy is not None:
                _record_tombstone(
                    pil_img,
                    last_input_click_xy[0],
                    last_input_click_xy[1],
                    target_str=last_clicked_target,
                    reason="unfocused_typing",
                    cache_key=last_input_cache_key,
                )

        had_prior_draft = unsubmitted_draft_open
        if changed:
            changed_since_premature_done = True
            if win_transition:
                unsubmitted_draft_open = False
                last_typed_draft = ""
            elif kind in ("click", "double_click") and not _is_text_input_click(act):
                composer_click_focused = True
                focus_win_title = after_win_title or focus_win_title
                focus_win_id = desk.active_window_id() if hasattr(desk, "active_window_id") else None
                clk_tgt = str(act.get("target") or "")
                is_toolbar_clk = bool(_COMPOSER_TOOLBAR_TARGET_RE.search(clk_tgt)) and not bool(
                    _SUBMIT_OR_CANCEL_TARGET_RE.search(clk_tgt)
                )
                is_menu_clk = bool(_MENU_CHROME_TARGET_RE.search(clk_tgt))
                if (not is_toolbar_clk) and (not is_menu_clk) and _SUBMIT_OR_CANCEL_TARGET_RE.search(clk_tgt):
                    unsubmitted_draft_open = False
                    last_typed_draft = ""
            elif kind == "press":
                norm_pk_post = str(act.get("key") or "").lower().replace(" ", "")
                if norm_pk_post in _OUTBOUND_SUBMIT_HOTKEYS:
                    unsubmitted_draft_open = False
                    last_typed_draft = ""
                elif norm_pk_post in ("enter", "return"):
                    unsubmitted_draft_open = False
                    if last_typed_was_non_outbound:
                        last_typed_draft = ""

        after_step_pil: Image.Image | None = None
        if hasattr(desk, "get_pil_image"):
            try:
                after_step_pil = desk.get_pil_image()
            except Exception:  # noqa: BLE001
                after_step_pil = None

        # Hard Bone #4: Mid-batch navigation/scene-jump brake (`dhash > 18` outside active input ROI)!
        if pending and after_step_pil is not None:
            next_queued_kind = str((pending[0] if isinstance(pending[0], dict) else {}).get("type") or "")
            if next_queued_kind not in ("done", "checkpoint"):
                active_input_roi = (
                    last_approx_roi
                    if (kind in ("type", "type_secret", "type_totp") or (kind == "click" and _is_text_input_click(act)))
                    else None
                )
                jump_dh = compute_non_roi_dhash_jump(pil_img, after_step_pil, active_input_roi)
                if jump_dh > 18 or bool(win_transition):
                    pending_nav_brake_reason = (
                        f"window_navigation:{win_transition[:24]}"
                        if win_transition
                        else f"scene_dhash_jump:{jump_dh}"
                    )

        hotspot_hits = 0
        pingpong_hits = False
        if clicked_xy is not None and kind in ("click", "double_click", "right_click") and not _is_text_input_click(act):
            recent_spatial_clicks.append((step, clicked_xy[0], clicked_xy[1]))
            if len(recent_spatial_clicks) > 24:
                recent_spatial_clicks = recent_spatial_clicks[-24:]
            hotspot_hits = count_spatial_hotspot_clicks(recent_spatial_clicks, step, clicked_xy)
            pingpong_hits = detect_semantic_pingpong(recent_spatial_clicks, step, clicked_xy)

        no_change_streak = 0 if changed else (no_change_streak + 1)
        if clicked_xy is not None and (not changed or hotspot_hits >= 3 or pingpong_hits):
            last_click_xy = clicked_xy
        elif kind == "type" and not changed and last_input_click_xy is not None:
            last_click_xy = last_input_click_xy
        else:
            last_click_xy = None
        if not changed and kind != "wait":
            pending.clear()
            _drain_stream()
            if not focus_hint and no_change_streak >= 2 and kind in ("click", "double_click", "right_click"):
                focus_hint = (
                    "Previous clicks produced no screen change. If a promo/ad/cookie modal or confirmation popup "
                    "is visible or intercepting clicks, dismiss or interact with the overlay first (click X/Close/View Cart or press Esc)."
                )
        elif hotspot_hits >= 3:
            pending.clear()
            _drain_stream()
            if not focus_hint:
                hx, hy = int(round(clicked_xy[0])), int(round(clicked_xy[1]))  # type: ignore[index]
                t_low_h = str(act.get("target") or "").lower()
                if any(k in t_low_h for k in ("dropdown", "option", "select", "listbox", "month", "day", "下拉", "选项")):
                    focus_hint = (
                        f"DROPDOWN LOOP DETECTED: You clicked near ({hx},{hy}) {hotspot_hits} times on a dropdown/option "
                        "without selecting the intended value. Instead of clicking adjacent rows repeatedly, click the dropdown "
                        "trigger once (or if open, use keyboard `press` with `'Down'`/`'Up'` and `'Enter'`, or type the option prefix)."
                    )
                else:
                    focus_hint = (
                        f"SPATIAL LOOP DETECTED: You clicked near ({hx},{hy}) {hotspot_hits} times within the last 6 steps "
                        "without advancing (card hover or sticky ad banners can fake pixel changes). If a sticky bottom/floating "
                        "promo banner (e.g. 'BIG SALE') overlaps the target, scroll by dy=280 FIRST to move the target clear of the banner; "
                        "or if the item was already added, open Cart directly."
                    )
        elif pingpong_hits:
            pending.clear()
            _drain_stream()
            if not focus_hint:
                t_low_p = str(act.get("target") or "").lower()
                if any(k in t_low_p for k in ("dropdown", "option", "select", "listbox", "month", "day", "下拉", "选项")):
                    focus_hint = (
                        "DROPDOWN PING-PONG DETECTED: You are repeatedly reopening a dropdown and clicking the adjacent wrong option. "
                        "Do NOT guess vertical row pixels again — open the dropdown once, then use keyboard `press` ('Down'/'Up' + 'Enter') "
                        "or `zoom` on the open list so you land on the exact option in one try."
                    )
                else:
                    focus_hint = (
                        "PING-PONG LOOP DETECTED: You are alternating between buttons on the same page without navigating forward. "
                        "Check for an open confirmation modal (e.g. 'Added!' popup -> click 'View Cart' or 'Continue Shopping' inside the modal), "
                        "dismiss blocking ad/cookie overlays, or scroll targets clear of sticky banners."
                    )
        elif repeat_streak >= 2 and not focus_hint:
            focus_hint = (
                "You repeated the same action without progressing. Check for an open modal/popup/ad overlay "
                "(e.g. 'Added!' modal -> 'View Cart', or a promo banner) and handle or dismiss it before retrying background links."
            )

        last_pil = pil_img
        last_frame_jpeg = clean_frame_jpeg
        if kind in _PHYSICAL_ACTION_KINDS:
            last_acted_frame_jpeg = clean_frame_jpeg
            last_acted_roi = last_approx_roi
        after_path = _save(shots, f"step-{step:02d}-after.jpg", after_jpeg, privacy)
        latency_ms = int((time.time() - t0) * 1000)

        outcome = {
            "changed": changed,
            "wait_status": wait_status,
            "wait_s": round(waited, 2),
            "no_change_streak": no_change_streak,
            "latency_ms": latency_ms,
        }
        if typing_effect_info is not None and not typing_effect_info["typed_visible"]:
            last_input_miss_reground = True
            outcome["error"] = (
                "unfocused_whole_page_select"
                if typing_effect_info.get("whole_page_selected")
                else "unfocused_typing"
            )
            outcome["roi_changed_px"] = int(typing_effect_info.get("roi_changed_px", 0))
        if new_clip:
            outcome["clipboard"] = new_clip
        if win_transition:
            outcome["win"] = win_transition
        if new_win_classes:
            outcome["new_windows"] = new_win_classes
        if newly_quarantined:
            outcome["quarantined_downloads"] = newly_quarantined
        if rc_res is not None:
            outcome["run_code"] = rc_res
            if rc_res.get("interrupted"):
                committed_sub = list(rc_res.get("committed_actions") or [])
                outcome["interrupted"] = "spindle_abort"
                if committed_sub:
                    outcome["committed_subactions"] = committed_sub
                focus_hint = (
                    f"run_code interrupted mid-flight after committing {committed_sub or '0 actions'}; "
                    "inspect current screen before continuing."
                )
        if kind == "type_totp":
            outcome["totp_filled"] = True
            if grounded and grounded.get("remaining_s") is not None:
                outcome["totp_remaining_s"] = int(grounded["remaining_s"])
        elif kind == "type_secret":
            outcome["secret_filled"] = True
            outcome["field"] = str(act.get("field") or "password")
        elif kind == "file_dialog_pick" and grounded:
            outcome["picked_files"] = grounded.get("picked_files")
            outcome["pick_mode"] = grounded.get("pick_mode")

        # Hard Bone #3: 0-Token Post-Action Terminal Milestone Cue (strictly immutable before `history.append`!)
        cue_str = CompletionJudge.detect_post_step_terminal_cue(
            after_step_pil,
            goal=goal,
            action=act,
            changed=changed,
            win_title=after_win_title or last_win_title,
            win_transition=win_transition,
            new_clip=new_clip,
            unsubmitted_draft_open=unsubmitted_draft_open,
            had_prior_draft=had_prior_draft,
            already_emitted_cues=emitted_terminal_cues,
            exclude_texts=all_typed_texts,
        )
        if cue_str:
            outcome["terminal_cue"] = cue_str

        history.append({"step": step, "action": act, "grounded": grounded, "outcome": outcome})
        record(
            step, act, grounded=grounded, outcome=outcome,
            before_path=before_path, after_path=after_path, latency_ms=latency_ms,
        )
        if kind == "type" and last_input_click_xy is not None:
            last_typed_xy = last_input_click_xy
        _emit_ws({
            "phase": "step_done",
            "step": step,
            "action_type": kind,
            "target": str(act.get("target") or act.get("skill") or act.get("key") or "")[:80],
            "type_preview": (str(act.get("text") or "")[:36] if kind == "type" else ""),
            "url": str(act.get("url") or "")[:180],
            "window_title": str(last_win_title or "")[:120],
            "changed": bool(outcome.get("changed")),
            "latency_ms": latency_ms,
            "grounded": grounded,
            "clipboard": new_clip or None,
            "summary": compact_step_line({"step": step, "action": act, "outcome": outcome}),
        })

        # ---- Partial-Step Re-entry: once obstacle/popup is dismissed, snap right back to 0-Token VSCR!
        if (
            changed
            and active_pb is not None
            and playbook_handoff_step is not None
            and kind in ("click", "double_click", "right_click", "hover", "drag", "type", "press", "scroll", "call_skill")
        ):
            r_idx = runner.find_reentry_step(
                desk, active_pb, run_pb_params, from_step=playbook_handoff_step, goal=goal
            )
            if r_idx is not None:
                pending.clear()
                _drain_stream()
                re_status, re_hist, re_meta = runner.run(
                    desk,
                    active_pb,
                    run_pb_params,
                    start_step=r_idx,
                    step_offset=len(history),
                    media_dir=container_media_dir,
                    mailbox_fetcher=mailbox_fetcher,
                    secret_resolver=secret_resolver,
                    shuffle_inputs=False,
                    goal=goal,
                    approval_gate=approval_gate,
                    site=site or "generic",
                    profile_name=profile_name or "default",
                )
                clipboard_history.extend(re_meta.get("clipboard_history") or [])
                if re_meta.get("step_images"):
                    step_images.update(re_meta["step_images"])
                for r_entry in re_hist:
                    re_txt = (r_entry.get("action") or {}).get("text")
                    if re_txt and len(str(re_txt).strip()) >= 8:
                        all_typed_texts.append(str(re_txt))
                    v_u = (r_entry.get("outcome") or {}).get("verify_url")
                    if v_u:
                        known_urls.append(str(v_u))
                    history.append(r_entry)
                    record(
                        r_entry["step"],
                        r_entry["action"],
                        grounded=r_entry.get("grounded"),
                        outcome=r_entry.get("outcome"),
                    )
                if result_out is not None:
                    result_out["reflex_steps"] = int(result_out.get("reflex_steps", 0)) + len(re_hist)
                did_playbook_reentry = True
                if re_status == "done":
                    if result_out is not None:
                        result_out["playbook_hit"] = True
                        result_out["playbook_reentry"] = True
                    if not result_schema:
                        _persist_task_interaction_if_needed()
                        _compile_and_persist_artifacts()
                        return history, "done"
                    reflex_extract_only = True
                    playbook_handoff_step = None
                    effective_max_steps = max(effective_max_steps, len(history) + 4)
                    focus_hint = (
                        "Visual playbook re-entered and completed remaining UI steps; inspect the final "
                        "screen/clipboard and emit done with the required result JSON."
                    )
                    continue
                if re_status == "cooldown":
                    if result_out is not None:
                        result_out["cooldown_retry_s"] = int(re_meta.get("retry_after_s") or 180)
                        result_out["cooldown_reason"] = str(re_meta.get("reason") or "rate_limited")
                    return history, "cooldown"
                if re_status == "stopped":
                    return history, "blocked"
                playbook_handoff_step = int(re_meta.get("handoff_step", r_idx + 1))
                total_pb = len(active_pb.get("steps") or [])
                focus_hint = (
                    f"{active_sop}\n"
                    f"Visual playbook paused before step {playbook_handoff_step + 1}/{total_pb}. "
                    "Dismiss any remaining obstacle or advance toward the goal."
                ).strip()

        if no_change_streak >= max(6, no_change_limit + 3):
            salv_st = CompletionJudge.try_salvage_completion(
                desk,
                planner,
                goal,
                history=history,
                result_schema=result_schema,
                clipboard_history=clipboard_history,
                allowed_urls=known_urls,
                verified_address_bar_url=verified_address_bar_url,
                unsubmitted_draft_open=unsubmitted_draft_open,
                draft_text=last_typed_draft,
                all_typed_texts=all_typed_texts,
                premature_done=premature_done,
                changed_since_premature_done=changed_since_premature_done,
                min_salvage_confidence=max(0.88, float(done_confidence)),
                planner_jpeg_quality=planner_jpeg_quality,
                ocr_runner=ocr_text_for_verification,
            )
            if salv_st.get("salvaged"):
                salv_act = {"type": "done", "result": salv_st.get("result"), "salvaged": True}
                salv_out = {
                    "done_check": salv_st["confidence"],
                    "done_reason": f"salvaged_after_stall:{salv_st['reason']}",
                    "salvaged": True,
                }
                salv_step = len(history)
                history.append({"step": salv_step, "action": salv_act, "outcome": salv_out})
                record(salv_step, salv_act, outcome=salv_out)
                if result_out is not None:
                    result_out["completion_salvaged"] = True
                    result_out["result"] = salv_st.get("result")
                _persist_task_interaction_if_needed(salv_st.get("result"))
                _compile_and_persist_artifacts()
                return history, "done"
            return history, "blocked"

    del last_pil
    salv_end = CompletionJudge.try_salvage_completion(
        desk,
        planner,
        goal,
        history=history,
        result_schema=result_schema,
        clipboard_history=clipboard_history,
        allowed_urls=known_urls,
        verified_address_bar_url=verified_address_bar_url,
        unsubmitted_draft_open=unsubmitted_draft_open,
        draft_text=last_typed_draft,
        all_typed_texts=all_typed_texts,
        premature_done=premature_done,
        changed_since_premature_done=changed_since_premature_done,
        min_salvage_confidence=max(0.88, float(done_confidence)),
        planner_jpeg_quality=planner_jpeg_quality,
        ocr_runner=ocr_text_for_verification,
    )
    if salv_end.get("salvaged"):
        salv_act_e = {"type": "done", "result": salv_end.get("result"), "salvaged": True}
        salv_out_e = {
            "done_check": salv_end["confidence"],
            "done_reason": f"salvaged_at_max_steps:{salv_end['reason']}",
            "salvaged": True,
        }
        salv_step_e = len(history)
        history.append({"step": salv_step_e, "action": salv_act_e, "outcome": salv_out_e})
        record(salv_step_e, salv_act_e, outcome=salv_out_e)
        if result_out is not None:
            result_out["completion_salvaged"] = True
            result_out["result"] = salv_end.get("result")
        _persist_task_interaction_if_needed(salv_end.get("result"))
        _compile_and_persist_artifacts()
        return history, "done"
    return history, "max_steps"
