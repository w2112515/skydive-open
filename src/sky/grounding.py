"""Unified Sniper Visual Grounder & Verifier layer: Mixture-of-Grounding (`MoG`), 0-Token CPU Vision,
 Border-Aware Input Geometry Refinement, Spatial `TombstoneMemory`, and Anti-Hallucination Evidence Check.

Works 100% standalone with only `DEEPSEEK_API_KEY` (`SKY_GROUNDER_PROVIDER=none`, `TYPESAFE_API_KEY` unset).
`SpecialistGrounder` (`UI-TARS-1.5` / `Qwen-VL` / `GTA1`) and `DecisionProvider` (`Gemini Decision 2` / `JEV`)
are strictly optional plugins with zero-crash fallback.
"""
from __future__ import annotations

import io
import math
import os
import re
import shutil
import subprocess
import threading
import time
from typing import Any, Callable

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

from .pixels import dhash_bytes, hamming_distance_hex, prepare_planner_jpeg
from .specialist_grounder import (
    SpecialistGrounder,
    create_specialist_grounder,
    parse_specialist_grounder_output,
    smart_resize_dimensions,
    smart_resize_wh,
    validate_grounder_endpoint_url,
)

try:
    import pytesseract
except Exception:  # pragma: no cover
    pytesseract = None

_URL_RE = re.compile(r"https?://[^\s\"'<>)\]]+")
_CACHED_TESS_LANG: str | None = None

_BUTTON_OR_LINK_HINT_RE = re.compile(
    r"(\bbutton\b|\bbtn\b|\blink\b|\bpill\b|\bcta\b|\bsubmit\b|\bsave\b|\bpost\b|\breply\b|"
    r"\bcheckout\b|\bnext\b|\bcontinue\b|\bconfirm\b|按钮|链接|提交|保存|发布|回复|结算)",
    re.IGNORECASE,
)

_ICON_SEMANTIC_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("close", re.compile(r"(\bclose\b|\bdismiss\b|[×✕✖]|关闭|取消弹窗|\bx\s+button\b|\bx\s+icon\b)", re.IGNORECASE)),
    ("more", re.compile(r"(\bmore\b|\bkebab\b|\bmeatballs\b|\bellipsis\b|three[\s-]*dots|\.\.\.|⋯|⋮|更多)", re.IGNORECASE)),
    ("chevron", re.compile(r"(\bchevron\b|\bcaret\b|\bdropdown\b|\bexpand\b|\bcollapse\b|\barrow\b|下拉|展开|箭头)", re.IGNORECASE)),
    ("checkbox", re.compile(r"(\bcheckbox\b|\bradio\b|\bswitch\b|\btoggle\b|复选框|单选框|勾选|开关)", re.IGNORECASE)),
    ("search", re.compile(r"(\bsearch\s+icon\b|\bmagnifier\b|\bmagnifying\b|放大镜|搜索图标)", re.IGNORECASE)),
    ("camera", re.compile(r"(\bcamera\b|\bmedia\b|\bupload\b|\battach\b|\battachment\b|\bphoto\b|\bimage\s+icon\b|\bgallery\b|相机|图片|上传|附件)", re.IGNORECASE)),
    ("gif", re.compile(r"(\bgif\b)", re.IGNORECASE)),
    ("poll", re.compile(r"(\bpoll\b|投票)", re.IGNORECASE)),
    ("emoji", re.compile(r"(\bemoji\b|\bsmiley\b|\bemoticon\b|表情)", re.IGNORECASE)),
)

_GENERIC_ICON_HINT_RE = re.compile(
    r"(\bicon\b|\bglyph\b|\btoolbar\b|\bclose\b|\bdismiss\b|[×✕✖]|\bchevron\b|\bkebab\b|"
    r"three[\s-]*dots|\bcheckbox\b|\bmagnifier\b|\bemoji\b|\bpoll\b|\bgif\b|图标)",
    re.IGNORECASE,
)


def get_tesseract_lang() -> str:
    """Detect once per process whether `chi_sim` is installed so Linux containers OCR CJK + English cleanly."""
    global _CACHED_TESS_LANG
    if _CACHED_TESS_LANG is not None:
        return _CACHED_TESS_LANG
    if pytesseract is not None:
        try:
            langs = set(pytesseract.get_languages(config="") or [])
            _CACHED_TESS_LANG = "eng+chi_sim" if "chi_sim" in langs else "eng"
            return _CACHED_TESS_LANG
        except Exception:  # noqa: BLE001
            pass
    tess_bin = shutil.which("tesseract")
    if tess_bin:
        try:
            proc = subprocess.run(
                [tess_bin, "--list-langs"],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=1.5,
                check=False,
            )
            out = proc.stdout.decode("utf-8", errors="ignore")
            _CACHED_TESS_LANG = "eng+chi_sim" if "chi_sim" in out.split() else "eng"
            return _CACHED_TESS_LANG
        except Exception:  # noqa: BLE001
            pass
    _CACHED_TESS_LANG = "eng"
    return _CACHED_TESS_LANG


def normalize_box_01(box: dict | list | tuple | None) -> dict[str, float] | None:
    """Convert `[l, t, r, b]` or `{left, top, right, bottom}` in 0..1 or 0..1000 into 0..1 dict."""
    if not box:
        return None
    try:
        if isinstance(box, dict):
            l, t = float(box["left"]), float(box["top"])
            r, b = float(box["right"]), float(box["bottom"])
        else:
            l, t, r, b = float(box[0]), float(box[1]), float(box[2]), float(box[3])
    except (KeyError, IndexError, TypeError, ValueError):
        return None
    scale = 1000.0 if max(abs(l), abs(t), abs(r), abs(b)) > 1.5 else 1.0
    l, t, r, b = l / scale, t / scale, r / scale, b / scale
    if r < l:
        l, r = r, l
    if b < t:
        t, b = b, t
    l = max(0.0, min(0.995, l))
    t = max(0.0, min(0.995, t))
    r = max(l + 0.004, min(1.0, r))
    b = max(t + 0.004, min(1.0, b))
    return {"left": round(l, 4), "top": round(t, 4), "right": round(r, 4), "bottom": round(b, 4)}


def tighten_text_input_box(box_01: dict[str, float] | list[float] | tuple[float, ...]) -> dict[str, float]:
    """Focus click-sampling band inside the vertical core & left-center caret area of a text `<input>`.

    Eliminates slim-input vertical border misses (where Gaussian `0.36 * ry` escapes a 34px-tall input)
    and avoids right-end show-password / clear-X icons while keeping natural non-identical click spread
    and leaving `grounded['box']` untouched for dual-corner playbook extraction.
    """
    norm = normalize_box_01(box_01)
    if norm is None:
        return {"left": 0.45, "top": 0.45, "right": 0.55, "bottom": 0.55}
    l = float(norm["left"])
    t = float(norm["top"])
    r = float(norm["right"])
    b = float(norm["bottom"])
    bw = max(0.004, r - l)
    bh = max(0.004, b - t)
    # Tall floating-label inputs / textareas (`bh >= 0.054`, e.g. X / Material UI where top ~35% is a static label):
    # bias vertical aim into the lower editable value band (64% down) so we click the actual `<input>`, never the label!
    if bh >= 0.054:
        cy = t + bh * 0.64
        half_v = max(0.002, bh * 0.14)
    else:
        cy = (t + b) * 0.5
        half_v = max(0.002, bh * 0.20)
    if bw >= 0.08:
        nl = l + bw * 0.16
        nr = l + bw * 0.68
    else:
        cx = (l + r) * 0.5
        nl = cx - bw * 0.25
        nr = cx + bw * 0.25
    return normalize_box_01({"left": nl, "top": cy - half_v, "right": nr, "bottom": cy + half_v}) or norm


def has_input_box_border(
    frame_or_img: bytes | bytearray | Image.Image | None,
    approx_box_01: dict[str, float] | list[float] | tuple[float, ...],
) -> bool:
    """Zero-OCR `<0.4ms` check verifying whether `approx_box_01` frames a real `<input>` border or filled input band.

    Distinguishes genuine `<input>` / `<textarea>` controls (continuous horizontal border/underline OR distinct
    interior fill band) from mis-aimed `approx_box` guesses landing on unbordered static `<h2>` headings!
    """
    norm = normalize_box_01(approx_box_01)
    if norm is None or frame_or_img is None:
        return False
    try:
        pil_img = Image.open(io.BytesIO(frame_or_img)) if isinstance(frame_or_img, (bytes, bytearray)) else frame_or_img
    except Exception:  # noqa: BLE001
        return False
    w, h = pil_img.size
    if w < 32 or h < 24:
        return False

    bx0 = max(0, min(w - 4, int(round(float(norm["left"]) * w))))
    bx1 = max(bx0 + 4, min(w, int(round(float(norm["right"]) * w))))
    by0 = max(0, min(h - 4, int(round(float(norm["top"]) * h))))
    by1 = max(by0 + 4, min(h, int(round(float(norm["bottom"]) * h))))
    pad_v = 8
    cy0 = max(0, by0 - pad_v)
    cy1 = min(h, by1 + pad_v)
    cw = bx1 - bx0
    ch_ext = cy1 - cy0
    if cw < 16 or ch_ext < 10:
        return False

    gray = pil_img.crop((bx0, cy0, bx1, cy1)).convert("L")
    sx0 = max(1, int(cw * 0.14))
    sx1 = max(sx0 + 3, min(cw - 1, int(cw * 0.74)))
    sub_x = gray.crop((sx0, 0, sx1, ch_ext))
    sub_w = max(2, sub_x.width)

    mean_1d = sub_x.resize((1, ch_ext), Image.Resampling.BOX)
    row_mean = [float(b) for b in mean_1d.tobytes()]
    mad_1d = ImageChops.difference(sub_x, mean_1d.resize((sub_w, ch_ext), Image.Resampling.NEAREST)).resize(
        (1, ch_ext), Image.Resampling.BOX
    )
    row_std = [float(b) * 1.25 for b in mad_1d.tobytes()]

    h_step = max(1, sub_w // 48)
    if sub_w > h_step:
        h_diff_b = ImageChops.difference(
            sub_x.crop((h_step, 0, sub_w, ch_ext)),
            sub_x.crop((0, 0, sub_w - h_step, ch_ext)),
        ).resize((1, ch_ext), Image.Resampling.BOX).tobytes()
        row_hdiff = [float(b) for b in h_diff_b]
    else:
        row_hdiff = [0.0] * ch_ext

    max_border_edge = 0.0
    if ch_ext >= 3:
        v_diff_im = ImageChops.difference(
            sub_x.crop((0, 2, sub_w, ch_ext)),
            sub_x.crop((0, 0, sub_w, ch_ext - 2)),
        )
        v_diff_b = v_diff_im.resize((1, ch_ext - 2), Image.Resampling.BOX).tobytes()
        # Fraction of columns (`0..255` scale) exhibiting a continuous horizontal step `>= 6` simultaneously
        v_cov_b = (
            v_diff_im.point([255 if d >= 6 else 0 for d in range(256)])
            .resize((1, ch_ext - 2), Image.Resampling.BOX)
            .tobytes()
        )
        for y in range(1, ch_ext - 1):
            # True `<input>` borders span >=82% (`209/255`) of interior width with low horizontal text oscillation
            # on `y-1`, `y`, AND `y+1` (whereas choppy `<h2>` text has high `row_hdiff[y±1]` and gaps between letters!)
            local_h_osc = max(row_hdiff[y - 1], row_hdiff[y], row_hdiff[y + 1])
            if v_cov_b[y - 1] >= 208 and local_h_osc <= 8.5:
                edge_sc = float(v_diff_b[y - 1]) - 0.75 * local_h_osc
                if edge_sc > max_border_edge:
                    max_border_edge = edge_sc

    if max_border_edge >= 5.0:
        return True

    # Borderless filled `<input>` check (`|inner_uniform_bg - outer_bg| >= 4.0`)
    in_y0 = by0 - cy0
    in_y1 = by1 - cy0
    inner_uniform = sorted(row_mean[y] for y in range(in_y0 + 2, max(in_y0 + 3, in_y1 - 2)) if row_std[y] < 16.0)
    outer_rows = [
        row_mean[y]
        for y in (*range(0, max(0, in_y0 - 1)), *range(min(ch_ext, in_y1 + 1), ch_ext))
        if row_std[y] < 20.0
    ]
    if inner_uniform and outer_rows:
        in_med = inner_uniform[len(inner_uniform) // 2]
        outer_rows.sort()
        out_med = outer_rows[len(outer_rows) // 2]
        if abs(in_med - out_med) >= 4.0:
            return True
    return False


_STATIC_HEADING_HINT_RE = re.compile(
    r"(?:\bheading\b|\btitle\s+label\b|\bh1\b|\bh2\b|\bh3\b|\bheader\s+text\b|\bstatic\s+text\b|标题文字|静态标题)",
    re.IGNORECASE,
)

_BORDERLESS_COMPOSER_HINT_RE = re.compile(
    r"(?:\bcomposer\b|what'?s\s+happening|what\s+is\s+happening|post\s+your\s+reply|"
    r"add\s+a\s+comment|write\s+a\s+post|write\s+a\s+comment|tweet\s+text|"
    r"reply\s+(?:text|box|editor|area|field|input)|comment\s+(?:box|editor|area|field|input)|"
    r"post\s+(?:body|text|editor|content)|rich\s*text|contenteditable|"
    r"正文|填写标题|输入正文|写评论|回复|发帖|评论框|发帖框|说点什么|分享新鲜事)",
    re.IGNORECASE,
)


def is_borderless_social_composer_hint(target_hint: str) -> bool:
    """True when `target_hint` explicitly names a borderless social rich-text composer (`contenteditable`)."""
    s = str(target_hint or "").strip()
    if not s or _STATIC_HEADING_HINT_RE.search(s):
        return False
    return bool(_BORDERLESS_COMPOSER_HINT_RE.search(s))


def _is_borderless_nonblank_input_roi(pil_img: Image.Image, norm_approx: dict[str, float]) -> bool:
    """True when `is_text_input=True` `norm_approx` lacks `<input>` borders on a non-blank real UI screen."""
    if has_input_box_border(pil_img, norm_approx):
        return False
    w, h = pil_img.size
    x0 = max(0, int(norm_approx["left"] * w) - 16)
    y0 = max(0, int(norm_approx["top"] * h) - 24)
    x1 = min(w, int(norm_approx["right"] * w) + 16)
    y1 = min(h, int(norm_approx["bottom"] * h) + 24)
    if x1 - x0 < 12 or y1 - y0 < 12:
        return False
    extrema = pil_img.crop((x0, y0, x1, y1)).convert("L").getextrema()
    if not extrema:
        return False
    return (int(extrema[1]) - int(extrema[0])) >= 8


def refine_text_input_box(
    frame_or_img: bytes | bytearray | Image.Image | None,
    approx_box_01: dict[str, float] | list[float] | tuple[float, ...],
) -> dict[str, float]:
    """Zero-OCR `<3ms` border-aware & floating-label-aware `<input>` core geometry refinement (`AGENTS.md` #10).

    Scans horizontal border edges (`|I[y+1]-I[y-1]|`) and uniform fill bands inside `approx_box_01` to:
      1. Isolate the true `<input>` box borders when `approx_box_01` includes an external heading/caption above/below.
      2. Detect floating top-left label ink in the upper `38%` of tall boxes (`bh >= 0.048` or `in_h >= 44px`) and
         shift vertical aim strictly into the lower editable value line (`58%..84%`).
      3. Detect and avoid right-edge action icons (`clear ×`, `show password eye`, `search submit`) and left prefix icons.
      4. Strictly clamp the returned `box_01` inside `approx_box_01` so `probe_ibeam_input_focus` NEVER steps outside!
    """
    norm = normalize_box_01(approx_box_01)
    if norm is None:
        return {"left": 0.45, "top": 0.45, "right": 0.55, "bottom": 0.55}
    if frame_or_img is None:
        return tighten_text_input_box(norm)

    try:
        pil_img = Image.open(io.BytesIO(frame_or_img)) if isinstance(frame_or_img, (bytes, bytearray)) else frame_or_img
    except Exception:  # noqa: BLE001
        return tighten_text_input_box(norm)

    w, h = pil_img.size
    if w < 32 or h < 24:
        return tighten_text_input_box(norm)

    l0 = float(norm["left"])
    t0 = float(norm["top"])
    r0 = float(norm["right"])
    b0 = float(norm["bottom"])
    bx0 = max(0, min(w - 2, int(round(l0 * w))))
    by0 = max(0, min(h - 2, int(round(t0 * h))))
    bx1 = max(bx0 + 2, min(w, int(round(r0 * w))))
    by1 = max(by0 + 2, min(h, int(round(b0 * h))))
    cw = bx1 - bx0
    ch = by1 - by0
    if cw < 20 or ch < 14:
        return tighten_text_input_box(norm)

    gray = pil_img.crop((bx0, by0, bx1, by1)).convert("L")

    # C-speed Pillow `ImageChops` + `1D BOX` projections over `[0.14*cw .. 0.72*cw]` (<0.35ms even on Python 3.10!)
    sx0 = max(1, int(cw * 0.14))
    sx1 = max(sx0 + 3, min(cw - 1, int(cw * 0.72)))
    sub_x = gray.crop((sx0, 0, sx1, ch))
    sub_w = max(2, sub_x.width)

    mean_1d = sub_x.resize((1, ch), Image.Resampling.BOX)
    row_mean = [float(b) for b in mean_1d.tobytes()]

    mean_2d = mean_1d.resize((sub_w, ch), Image.Resampling.NEAREST)
    mad_1d = ImageChops.difference(sub_x, mean_2d).resize((1, ch), Image.Resampling.BOX)
    row_std = [float(b) * 1.25 for b in mad_1d.tobytes()]

    h_step = max(1, sub_w // 64)
    if sub_w > h_step:
        h_diff_1d = ImageChops.difference(
            sub_x.crop((h_step, 0, sub_w, ch)),
            sub_x.crop((0, 0, sub_w - h_step, ch)),
        ).resize((1, ch), Image.Resampling.BOX)
        row_horiz_diff = [float(b) for b in h_diff_1d.tobytes()]
    else:
        row_horiz_diff = [0.0] * ch

    row_edge: list[float] = [0.0] * ch
    if ch >= 3:
        v_diff_1d = ImageChops.difference(
            sub_x.crop((0, 2, sub_w, ch)),
            sub_x.crop((0, 0, sub_w, ch - 2)),
        ).resize((1, ch - 2), Image.Resampling.BOX)
        v_bytes = v_diff_1d.tobytes()
        for y in range(1, ch - 1):
            # True horizontal borders have strong vertical gradient AND low horizontal oscillation (unlike text rows!)
            row_edge[y] = max(0.0, float(v_bytes[y - 1]) - 0.55 * row_horiz_diff[y])

    y_top = 0
    y_bot = ch - 1
    # When `approx_box_01` is tall enough to contain an external static heading/label outside the `<input>` border,
    # snap `[y_top, y_bot]` to the strongest horizontal border pair enclosing a uniform input fill band!
    if ch >= 42:
        top_cands: list[tuple[float, int]] = [(4.5, 0)]
        bot_cands: list[tuple[float, int]] = [(4.5, ch - 1)]
        max_top_y = int(ch * 0.60)
        min_bot_y = int(ch * 0.52)
        for y in range(2, max_top_y + 1):
            step_m = abs(row_mean[min(ch - 1, y + 2)] - row_mean[max(0, y - 2)])
            sc = row_edge[y] + 0.45 * step_m
            if sc >= 7.5 and row_horiz_diff[y] <= 18.0:
                top_cands.append((sc, y))
        for y in range(min_bot_y, ch - 1):
            step_m = abs(row_mean[min(ch - 1, y + 2)] - row_mean[max(0, y - 2)])
            sc = row_edge[y] + 0.45 * step_m
            if sc >= 7.5 and row_horiz_diff[y] <= 18.0:
                bot_cands.append((sc, y))

        best_pair_score = -1.0
        for sc_t, yt in top_cands:
            for sc_b, yb in bot_cands:
                band_h = yb - yt
                if band_h < 22:
                    continue
                inner_rows = range(yt + 2, max(yt + 3, yb - 1))
                uniform_cnt = sum(1 for ry in inner_rows if row_std[ry] < 18.0)
                uniform_frac = uniform_cnt / float(max(1, len(inner_rows)))
                if uniform_frac < 0.42:
                    continue
                # Prefer strong horizontal border edges enclosing a clean uniform interior
                pair_sc = (sc_t + sc_b) * (0.65 + 0.35 * uniform_frac)
                if yt > 3 and sc_t >= 9.0:
                    # Bonus when stripping away non-uniform heading clutter above `yt`
                    above_noisy = sum(1 for ry in range(1, yt - 1) if row_std[ry] >= 16.0 or row_horiz_diff[ry] >= 8.0)
                    if above_noisy >= 2:
                        pair_sc += 6.0
                if pair_sc > best_pair_score:
                    best_pair_score = pair_sc
                    y_top, y_bot = yt, yb

    in_h = max(10, y_bot - y_top)
    eff_bh_01 = in_h / float(max(1, h))

    # Estimate clean `<input>` background luma from uniform interior rows
    interior_means = sorted(
        row_mean[ry]
        for ry in range(y_top + 2, max(y_top + 3, y_bot - 1))
        if row_std[ry] < 24.0
    )
    if interior_means:
        bg_luma = interior_means[len(interior_means) // 2]
    else:
        all_inner = sorted(row_mean[ry] for ry in range(y_top + 1, max(y_top + 2, y_bot)))
        bg_luma = all_inner[len(all_inner) // 2] if all_inner else 245.0

    bg_int = max(0, min(255, int(round(bg_luma))))

    # Floating-label check in top-left 38% (`x in [0.03*cw .. 0.55*cw]`, `y in [y_top + 0.06*in_h .. y_top + 0.38*in_h]`)
    has_floating_label = False
    if eff_bh_01 >= 0.048 or in_h >= 44:
        ly0 = min(ch - 1, y_top + max(2, int(in_h * 0.06)))
        ly1 = min(ch, max(ly0 + 1, y_top + max(4, int(in_h * 0.38))))
        lx0 = max(2, int(cw * 0.03))
        lx1 = max(lx0 + 4, min(cw - 2, int(cw * 0.55)))
        lbl_crop = gray.crop((lx0, ly0, lx1, ly1))
        lbl_diff = ImageChops.difference(lbl_crop, Image.new("L", lbl_crop.size, bg_int))
        lbl_hist = lbl_diff.histogram()
        label_density = sum(lbl_hist[21:]) / float(max(1, lbl_crop.width * lbl_crop.height))
        if label_density >= 0.020 or eff_bh_01 >= 0.054:
            has_floating_label = True

    if has_floating_label:
        # Aim strictly into the lower editable text baseline (`58%..84%` inside `[y_top, y_bot]`)
        core_t_px = by0 + y_top + in_h * 0.58
        core_b_px = by0 + y_top + in_h * 0.84
    else:
        core_t_px = by0 + y_top + in_h * 0.30
        core_b_px = by0 + y_top + in_h * 0.70

    # Right-edge icon trim (`clear ×`, `show password eye`, `search submit` in `[0.70*cw .. cw-4]`)
    bw_01 = r0 - l0
    if bw_01 >= 0.08:
        core_l_rel = cw * 0.14
        core_r_rel = cw * 0.66
    else:
        core_l_rel = cw * 0.24
        core_r_rel = cw * 0.74

    iy0 = min(ch - 1, y_top + max(2, int(in_h * 0.18)))
    iy1 = min(ch, max(iy0 + 2, y_bot - max(2, int(in_h * 0.16))))
    ih_band = max(1, iy1 - iy0)
    band_diff = ImageChops.difference(gray.crop((0, iy0, cw, iy1)), Image.new("L", (cw, ih_band), bg_int))
    band_bin = band_diff.point([255 if d > 24 else 0 for d in range(256)])
    col_avg = band_bin.resize((cw, 1), Image.Resampling.BOX).tobytes()
    col_ink_min = max(2, int(round(380.0 / float(max(2, ih_band)))))

    rx_scan_start = max(int(cw * 0.58), 8)
    rx_scan_end = max(rx_scan_start + 1, cw - 3)

    # Detect isolated right-side icon island (preceded by >=3px clean background gap inside the right 36%)
    gap_run = 0
    for abs_rx in range(rx_scan_start, rx_scan_end):
        if col_avg[abs_rx] < col_ink_min:
            gap_run += 1
        else:
            if abs_rx >= int(cw * 0.68) and gap_run >= 3:
                core_r_rel = min(core_r_rel, float(abs_rx - 6))
                break
            gap_run = 0

    # Left prefix icon check (`[3 .. 0.18*cw]` followed by >=3px gap)
    lx_scan_end = min(cw - 4, max(6, int(cw * 0.18)))
    last_prefix_x = -1
    seen_prefix_ink = False
    left_gap = 0
    for rx in range(3, lx_scan_end):
        if col_avg[rx] >= col_ink_min:
            seen_prefix_ink = True
            last_prefix_x = rx
            left_gap = 0
        elif seen_prefix_ink:
            left_gap += 1
            if left_gap >= 3:
                core_l_rel = max(core_l_rel, float(last_prefix_x + 6))
                break

    if core_r_rel <= core_l_rel + 6.0:
        mid_rel = cw * 0.45
        core_l_rel = max(2.0, mid_rel - max(4.0, cw * 0.15))
        core_r_rel = min(float(cw - 2), mid_rel + max(4.0, cw * 0.15))

    # Strict `AGENTS.md` Rule #10 containment clamp inside `norm`!
    nl = max(l0, min(r0 - 0.004, (bx0 + core_l_rel) / float(w)))
    nr = max(nl + 0.004, min(r0, (bx0 + core_r_rel) / float(w)))
    nt = max(t0, min(b0 - 0.004, core_t_px / float(h)))
    nb = max(nt + 0.004, min(b0, core_b_px / float(h)))
    return {
        "left": round(nl, 4),
        "top": round(nt, 4),
        "right": round(nr, 4),
        "bottom": round(nb, 4),
    }


class TombstoneMemory:
    """Perceptual-dHash spatial dead-coordinate memory (`TombstoneMemory`).

    Prevents re-clicking dead pixels/labels (`changed=False` or `input_focus_unverified`), invalidates
    overlapping `dhash_box_cache` entries, repels points inside bloated boxes, and projects red `✕`
    dead-zone markers onto `render_crop_zoom_grid` crops.
    """

    def __init__(self, max_entries: int = 256):
        self.max_entries = max(16, int(max_entries))
        self._entries: list[dict[str, Any]] = []
        self._lock = threading.Lock()

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    @staticmethod
    def _resolve_dhash(dhash_or_img: str | Image.Image | bytes | bytearray | None) -> str:
        if dhash_or_img is None:
            return ""
        if isinstance(dhash_or_img, (Image.Image, bytes, bytearray)):
            try:
                return dhash_bytes(dhash_or_img)
            except Exception:  # noqa: BLE001
                return ""
        raw = str(dhash_or_img).strip().lower()
        if raw.startswith("dh:"):
            raw = raw[3:].split("|", 1)[0]
        return raw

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
        dh = self._resolve_dhash(dhash_hex)
        fx = max(0.0, min(1.0, float(x_01)))
        fy = max(0.0, min(1.0, float(y_01)))
        rad = max(0.004, min(0.12, float(radius_01)))
        norm_t = re.sub(r"\s+", " ", str(target or "").strip().lower())[:80]
        now = time.time()

        with self._lock:
            for ent in reversed(self._entries):
                if ent["dhash"] == dh and math.hypot(fx - ent["x_01"], fy - ent["y_01"]) <= 0.006:
                    ent["radius_01"] = round(min(0.065, max(float(ent["radius_01"]), rad) * 1.15), 4)
                    ent["hits"] = int(ent.get("hits", 1)) + 1
                    ent["reason"] = str(reason or ent.get("reason") or "no_change")
                    ent["ts"] = now
                    return dict(ent)

            entry = {
                "dhash": dh,
                "x_01": round(fx, 4),
                "y_01": round(fy, 4),
                "radius_01": round(rad, 4),
                "target": norm_t,
                "reason": str(reason or "no_change"),
                "hits": 1,
                "ts": now,
            }
            self._entries.append(entry)
            if len(self._entries) > self.max_entries:
                del self._entries[: len(self._entries) - self.max_entries]
            return dict(entry)

    def _matching_entries(
        self,
        dhash_hex: str | Image.Image | bytes,
        *,
        max_hamming: int = 6,
    ) -> list[dict[str, Any]]:
        dh = self._resolve_dhash(dhash_hex)
        if not dh:
            return []
        with self._lock:
            snapshot = list(self._entries)
        matched: list[dict[str, Any]] = []
        for ent in snapshot:
            edh = ent.get("dhash") or ""
            if not edh:
                continue
            if edh == dh or hamming_distance_hex(edh, dh) <= int(max_hamming):
                matched.append(ent)
        return matched

    def is_tombstoned(
        self,
        dhash_hex: str | Image.Image | bytes,
        x_01: float,
        y_01: float,
        *,
        max_hamming: int = 6,
    ) -> bool:
        fx = float(x_01)
        fy = float(y_01)
        for ent in self._matching_entries(dhash_hex, max_hamming=max_hamming):
            if math.hypot(fx - float(ent["x_01"]), fy - float(ent["y_01"])) <= float(ent["radius_01"]):
                return True
        return False

    def overlaps_box(
        self,
        dhash_hex: str | Image.Image | bytes,
        box_01: dict[str, float] | list[float] | tuple[float, ...] | None,
        *,
        max_hamming: int = 6,
    ) -> bool:
        norm = normalize_box_01(box_01)
        if norm is None:
            return False
        l, t, r, b = norm["left"], norm["top"], norm["right"], norm["bottom"]
        cx = (l + r) * 0.5
        cy = (t + b) * 0.5
        for ent in self._matching_entries(dhash_hex, max_hamming=max_hamming):
            ex = float(ent["x_01"])
            ey = float(ent["y_01"])
            rad = float(ent["radius_01"])
            if math.hypot(cx - ex, cy - ey) <= rad:
                return True
            # Also treat tombstones sitting inside the inner 60% core of `box_01` as overlapping
            bw = r - l
            bh = b - t
            if (l + 0.20 * bw) <= ex <= (r - 0.20 * bw) and (t + 0.20 * bh) <= ey <= (b - 0.20 * bh):
                return True
        return False

    def repel_point_or_subbox(
        self,
        dhash_hex: str | Image.Image | bytes,
        box_01: dict[str, float] | list[float] | tuple[float, ...],
        *,
        max_hamming: int = 6,
    ) -> tuple[float, float] | None:
        """Return an untombstoned `(x_01, y_01)` strictly inside `box_01`, or `None` if the whole box is dead."""
        norm = normalize_box_01(box_01)
        if norm is None:
            return None
        l, t, r, b = norm["left"], norm["top"], norm["right"], norm["bottom"]
        cx = (l + r) * 0.5
        cy = (t + b) * 0.5
        active = self._matching_entries(dhash_hex, max_hamming=max_hamming)
        if not active:
            return (round(cx, 4), round(cy, 4))

        def _clearance(px: float, py: float) -> float:
            return min(
                math.hypot(px - float(ent["x_01"]), py - float(ent["y_01"])) - float(ent["radius_01"])
                for ent in active
            )

        if _clearance(cx, cy) > 0.0:
            return (round(cx, 4), round(cy, 4))

        bw = r - l
        bh = b - t
        il = l + bw * 0.12
        ir = r - bw * 0.12
        it = t + bh * 0.14
        ib = b - bh * 0.14
        if ir <= il or ib <= it:
            return None

        best_pt: tuple[float, float] | None = None
        best_score = -1e9
        for gy_i in range(7):
            py = it + (ib - it) * (gy_i / 6.0)
            for gx_i in range(7):
                px = il + (ir - il) * (gx_i / 6.0)
                clr = _clearance(px, py)
                if clr <= 0.0:
                    continue
                dist_c = math.hypot(px - cx, py - cy)
                sc = clr - 0.15 * dist_c
                if sc > best_score:
                    best_score = sc
                    best_pt = (round(px, 4), round(py, 4))
        return best_pt

    def repel_subbox(
        self,
        dhash_hex: str | Image.Image | bytes,
        box_01: dict[str, float] | list[float] | tuple[float, ...],
        *,
        max_hamming: int = 6,
    ) -> dict[str, float] | None:
        """Return a tight `0..1` sub-box around `repel_point_or_subbox(...)` strictly clamped inside `box_01`."""
        norm = normalize_box_01(box_01)
        if norm is None:
            return None
        pt = self.repel_point_or_subbox(dhash_hex, norm, max_hamming=max_hamming)
        if pt is None:
            return None
        px, py = pt
        bw = norm["right"] - norm["left"]
        bh = norm["bottom"] - norm["top"]
        hw = max(0.004, min(0.025, bw * 0.25))
        hh = max(0.004, min(0.020, bh * 0.22))
        nl = max(norm["left"], min(norm["right"] - 0.004, px - hw))
        nr = max(nl + 0.004, min(norm["right"], px + hw))
        nt = max(norm["top"], min(norm["bottom"] - 0.004, py - hh))
        nb = max(nt + 0.004, min(norm["bottom"], py + hh))
        return {"left": round(nl, 4), "top": round(nt, 4), "right": round(nr, 4), "bottom": round(nb, 4)}

    def tombstones_in_crop(
        self,
        dhash_hex: str | Image.Image | bytes,
        crop_bounds: tuple[int, int, int, int],
        screen_size: tuple[int, int],
        *,
        max_hamming: int = 6,
    ) -> list[dict[str, Any]]:
        """Project matching tombstones into `0..100` crop reticle coordinates `(gx, gy)`."""
        x0, y0, x1, y1 = crop_bounds
        cw = max(1, x1 - x0)
        ch = max(1, y1 - y0)
        sw = max(1, int(screen_size[0]))
        sh = max(1, int(screen_size[1]))
        out: list[dict[str, Any]] = []
        for ent in self._matching_entries(dhash_hex, max_hamming=max_hamming):
            px = float(ent["x_01"]) * sw
            py = float(ent["y_01"]) * sh
            if x0 <= px <= x1 and y0 <= py <= y1:
                gx = round((px - x0) / float(cw) * 100.0, 2)
                gy = round((py - y0) / float(ch) * 100.0, 2)
                out.append({
                    "x_01": ent["x_01"],
                    "y_01": ent["y_01"],
                    "gx": gx,
                    "gy": gy,
                    "radius_01": ent["radius_01"],
                    "target": ent.get("target", ""),
                    "reason": ent.get("reason", "no_change"),
                })
        return out


def probe_ibeam_input_focus(
    desk: Any,
    box_01: dict[str, float] | list[float] | tuple[float, ...] | None,
    px: float,
    py: float,
    *,
    base_seq: int | None = None,
) -> tuple[float, float, dict[str, float], bool]:
    """Zero-CDP X11 XFixes safe inside-box focus recovery for `<input>` clicks.

    Guarantees:
      1. NEVER touches or re-clicks an `<input>` if the initial click already triggered a visual focus/caret
         change (`capture_change_seq() != base_seq`), preventing external static-text clicks from stealing focus!
      2. NEVER probes outside `[box_t_px, box_b_px]` (in HTML/CSS, external `<h2>` headings and `<p>` error
         messages like `'Your email or password is incorrect!'` also render `cursor: auto` -> X11 `'ibeam'`).
      3. For bloated `heading + input` boxes (`box_h >= 48px`) with 0 pixel change, probes strictly inside the
         lower interior half of `box_01` with 2-point horizontal `'ibeam'` width confirmation.
      4. For standard slim `<input>` boxes (`box_h < 48px`) where Gaussian jitter hit dead 1px border padding
         (`0` pixel change and non-`'ibeam'` cursor), refocuses once at `(cx + 6, cy)` strictly inside `box_01`.
    """
    norm = normalize_box_01(box_01) or {"left": 0.45, "top": 0.45, "right": 0.55, "bottom": 0.55}
    cur_x, cur_y = float(px), float(py)
    if not (getattr(desk, "cursor_focus_verify", False) and hasattr(desk, "cursor_shape")):
        return cur_x, cur_y, norm, False
    if base_seq is not None and hasattr(desk, "capture_change_seq") and desk.capture_change_seq() != base_seq:
        return cur_x, cur_y, norm, False

    shape = str(desk.cursor_shape() or "")
    if shape in ("ibeam", "wait", ""):
        return cur_x, cur_y, norm, False

    w = max(320, int(getattr(desk, "width", 1366) or 1366))
    h = max(240, int(getattr(desk, "height", 768) or 768))
    box_l_px = float(norm["left"]) * w
    box_r_px = float(norm["right"]) * w
    box_t_px = float(norm["top"]) * h
    box_b_px = float(norm["bottom"]) * h
    box_w_px = max(8.0, box_r_px - box_l_px)
    box_h_px = max(8.0, box_b_px - box_t_px)
    cx_px = (box_l_px + box_r_px) * 0.5
    cy_px = (box_t_px + box_b_px) * 0.5

    def _pause(sec: float) -> None:
        if hasattr(desk, "_sleep"):
            desk._sleep(sec)
        else:
            time.sleep(sec)

    def _glide(tx: float, ty: float, dur: float = 0.020) -> None:
        if hasattr(desk, "move_to"):
            try:
                desk.move_to(tx, ty, duration=dur)
            except TypeError:
                desk.move_to(tx, ty)

    if box_h_px >= 48.0 and hasattr(desk, "move_to"):
        _pause(0.018)
        if str(desk.cursor_shape() or "") in ("ibeam", "wait", ""):
            return cur_x, cur_y, norm, False
        # Strictly inside the lower half of the bloated box (never above `cy_px` onto `<h2>`, never below `box_b_px` onto `<p>`)
        lower_hi = max(cy_px + 6.0, box_b_px - 6.0)
        candidates = [
            min(lower_hi, cy_px + max(12.0, box_h_px * 0.22)),
            min(lower_hi, cy_px + max(22.0, box_h_px * 0.34)),
        ]
        tried_ys: list[float] = []
        for cand_y in candidates:
            if cand_y <= cy_px + 4.0 or cand_y >= box_b_px - 3.0:
                continue
            if abs(cand_y - cur_y) < 4.0 or any(abs(cand_y - ty) < 4.0 for ty in tried_ys):
                continue
            tried_ys.append(cand_y)
            _glide(cur_x, cand_y, 0.020)
            _pause(0.018)
            if str(desk.cursor_shape() or "") != "ibeam":
                continue
            if box_w_px >= 96.0:
                alt_x = min(
                    float(w) - 6.0,
                    min(box_r_px - max(18.0, box_w_px * 0.22), max(cur_x + 36.0, box_l_px + box_w_px * 0.70)),
                )
                if abs(alt_x - cur_x) >= 24.0:
                    _glide(alt_x, cand_y, 0.018)
                    _pause(0.018)
                    if str(desk.cursor_shape() or "") != "ibeam":
                        continue
            desk.click(cur_x, cand_y)
            bh = max(0.020, min(0.065, (box_b_px - cy_px) / float(h)))
            cy_new = max(float(norm["top"]) + bh * 0.5, min(float(norm["bottom"]) - bh * 0.5, cand_y / float(h)))
            shifted = normalize_box_01({
                "left": float(norm["left"]),
                "right": float(norm["right"]),
                "top": max(float(norm["top"]), cy_new - bh * 0.5),
                "bottom": min(float(norm["bottom"]), cy_new + bh * 0.5),
            }) or norm
            return cur_x, cand_y, shifted, True
        _glide(cur_x, cur_y, 0.015)
        return cur_x, cur_y, norm, False

    # Standard slim `<input>` box (`<48px`): dead-center micro-offset refocus strictly inside `box_01`
    max_inner_x = max(box_l_px + 1.0, box_r_px - 2.0)
    rx = max(box_l_px + 1.0, min(float(w) - 3.0, min(max_inner_x, cx_px + 6.0)))
    ry = max(box_t_px + 1.0, min(box_b_px - 1.0, min(float(h) - 3.0, cy_px)))
    desk.click(rx, ry)
    return rx, ry, norm, True


# `(triggers, allow_hints, tag, enforce_on_text_input)`
_DESTRUCTIVE_CLICK_RULES: tuple[tuple[tuple[str, ...], tuple[str, ...], str, bool], ...] = (
    (
        (
            "delete account", "remove account", "close account", "terminate account",
            "删除账号", "注销账号", "删除账户", "注销账户", "永久删除账号",
        ),
        (
            "delete account", "remove account", "close account", "terminate account",
            "删除账号", "注销账号", "删除账户", "注销账户", "永久删除账号",
        ),
        "delete_account",
        True,
    ),
    (
        ("deactivate", "unregister", "注销", "停用账号", "解绑账号"),
        ("deactivate", "unregister", "terminate account", "注销", "停用", "解绑"),
        "deactivate",
        True,
    ),
    (
        ("logout", "signout", "log out", "sign out", "退出登录", "登出"),
        ("logout", "signout", "log out", "sign out", "退出", "登出"),
        "logout",
        True,
    ),
    (
        ("delete", "删除", "永久删除"),
        ("delete", "remove", "trash", "删除", "移除"),
        "delete",
        False,
    ),
)


def _select_single_cluster_at_cx(
    words_on_row: list[tuple[float, float, str]],
    cx: float,
    *,
    merge_gap_px: float = 13.0,
    max_touch_px: float = 14.0,
) -> str:
    """Merge intra-label words (`gap <= 13px`) and return ONLY the single cluster closest to `cx`."""
    if not words_on_row:
        return ""
    ordered = sorted(words_on_row, key=lambda it: it[0])
    clusters: list[list[tuple[float, float, str]]] = []
    for item in ordered:
        if not clusters or (item[0] - clusters[-1][-1][1]) > merge_gap_px:
            clusters.append([item])
        else:
            clusters[-1].append(item)

    containing: list[tuple[float, str]] = []
    nearby: list[tuple[float, str]] = []
    for cl in clusters:
        cl_l = min(it[0] for it in cl)
        cl_r = max(it[1] for it in cl)
        label = " ".join(it[2] for it in cl)
        if (cl_l - 4.0) <= cx <= (cl_r + 4.0):
            center_dist = abs(((cl_l + cl_r) * 0.5) - cx)
            containing.append((center_dist, label))
        else:
            edge_dist = (cl_l - cx) if cx < cl_l else (cx - cl_r)
            if edge_dist <= max_touch_px:
                nearby.append((edge_dist, label))
    if containing:
        containing.sort(key=lambda it: it[0])
        return containing[0][1]
    if nearby:
        nearby.sort(key=lambda it: it[0])
        return nearby[0][1]
    return ""


def check_destructive_click_veto(
    img: Image.Image | None,
    px: float,
    py: float,
    target_desc: str,
    *,
    is_text_input: bool = False,
    ocr_fn: Callable[[Image.Image], str] | None = None,
) -> tuple[bool, str]:
    """Zero-Token ~8ms on-spot OCR safety veto blocking unrequested `Delete Account` / `Logout` clicks.

    Inspects ONLY the single contiguous button/link label closest to `(px, py)` (intra-word merge `<=13px`,
    cleanly isolating adjacent navbar items like `Cart | Logout | Delete Account`) so benign clicks on `Cart`
    or `Remove item from cart` pass while shifted coordinates landing on `Delete Account` are vetoed!
    """
    if img is None:
        return True, "no_image"
    t_low = re.sub(r"\s+", " ", str(target_desc or "").strip().lower())
    w, h = img.size
    if w < 32 or h < 24:
        return True, "tiny_image"

    cx = max(0, min(w - 1, int(round(float(px)))))
    cy = max(0, min(h - 1, int(round(float(py)))))
    x0 = max(0, cx - 68)
    y0 = max(0, cy - 18)
    x1 = min(w, cx + 68)
    y1 = min(h, cy + 18)
    if x1 - x0 < 16 or y1 - y0 < 10:
        return True, "edge_clip"

    phrase_txt = ""
    crop = img.crop((x0, y0, x1, y1))

    def _extract_words_from_tess_dict(data: dict[str, Any]) -> list[tuple[float, float, str]]:
        texts = data.get("text") or []
        words_row: list[tuple[float, float, str]] = []
        for i, raw_w in enumerate(texts):
            clean_w = re.sub(r"^[^\w\u4e00-\u9fff]+|[^\w\u4e00-\u9fff]+$", "", str(raw_w or "").strip().lower())
            if len(clean_w) < 2:
                continue
            try:
                conf = float(data["conf"][i])
            except (TypeError, ValueError, KeyError, IndexError):
                conf = -1.0
            if conf < 38.0:
                continue
            wl = x0 + float(data["left"][i]) * 0.5
            wt = y0 + float(data["top"][i]) * 0.5
            ww = max(4.0, float(data["width"][i]) * 0.5)
            wh = max(4.0, float(data["height"][i]) * 0.5)
            if abs((wt + wh * 0.5) - float(cy)) <= 16.0:
                words_row.append((wl, wl + ww, clean_w))
        return words_row

    if ocr_fn is not None:
        raw_ocr = ocr_fn(crop)
        if isinstance(raw_ocr, list):
            phrase_txt = _select_single_cluster_at_cx(list(raw_ocr), float(cx)).strip().lower()
        else:
            phrase_txt = str(raw_ocr or "").strip().lower()
    elif pytesseract is not None:
        try:
            up = crop.resize((crop.width * 2, crop.height * 2), Image.Resampling.BILINEAR)
            data = pytesseract.image_to_data(
                up, lang=get_tesseract_lang(), output_type=pytesseract.Output.DICT
            )
            words_on_row = _extract_words_from_tess_dict(data)
            if not words_on_row:
                # Dark/red destructive pill fallback (e.g. white "Delete Account" on crimson button)
                inv_up = ImageOps.autocontrast(ImageOps.invert(up.convert("L")), cutoff=1)
                inv_data = pytesseract.image_to_data(
                    inv_up, lang=get_tesseract_lang(), output_type=pytesseract.Output.DICT
                )
                words_on_row = _extract_words_from_tess_dict(inv_data)
            phrase_txt = _select_single_cluster_at_cx(words_on_row, float(cx)).strip().lower()
        except Exception:  # noqa: BLE001
            phrase_txt = ""
    else:
        tess_bin = shutil.which("tesseract")
        if tess_bin:
            up = crop.resize((crop.width * 2, crop.height * 2), Image.Resampling.BILINEAR)
            try:
                buf = io.BytesIO()
                up.save(buf, format="PNG")
                proc = subprocess.run(
                    [tess_bin, "stdin", "stdout", "--psm", "7", "-l", get_tesseract_lang(), "tsv"],
                    input=buf.getvalue(),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    timeout=1.5,
                    check=False,
                )
                if proc.returncode == 0:
                    tsv_lines = proc.stdout.decode("utf-8", errors="ignore").splitlines()
                    words_tsv: list[tuple[float, float, str]] = []
                    for ln in tsv_lines[1:]:
                        cols = ln.split("\t")
                        if len(cols) < 12:
                            continue
                        clean_w = re.sub(r"^[^\w\u4e00-\u9fff]+|[^\w\u4e00-\u9fff]+$", "", cols[11].strip().lower())
                        if len(clean_w) < 2:
                            continue
                        try:
                            conf_t = float(cols[10])
                            wl_t = x0 + float(cols[6]) * 0.5
                            wt_t = y0 + float(cols[7]) * 0.5
                            ww_t = max(4.0, float(cols[8]) * 0.5)
                            wh_t = max(4.0, float(cols[9]) * 0.5)
                        except ValueError:
                            continue
                        if conf_t >= 38.0 and abs((wt_t + wh_t * 0.5) - float(cy)) <= 16.0:
                            words_tsv.append((wl_t, wl_t + ww_t, clean_w))
                    phrase_txt = _select_single_cluster_at_cx(words_tsv, float(cx)).strip().lower()
            except Exception:  # noqa: BLE001
                phrase_txt = ""

    if not phrase_txt:
        return True, "no_text_at_spot"
    norm_phrase = re.sub(r"\s+", " ", phrase_txt)
    tokens = set(re.findall(r"[\u4e00-\u9fff]{2,}|[a-z0-9]{2,}", norm_phrase))
    for triggers, allow_hints, tag, enforce_on_input in _DESTRUCTIVE_CLICK_RULES:
        if is_text_input and not enforce_on_input:
            continue
        hit = any(
            (tr in norm_phrase if (" " in tr or any("\u4e00" <= c <= "\u9fff" for c in tr)) else tr in tokens)
            for tr in triggers
        )
        if hit and not any(al in t_low for al in allow_hints):
            return False, f"destructive_click_veto:{tag}"
    return True, "safe"


def _rle_connected_components(mask_bytes: bytes, rw: int, rh: int) -> list[dict[str, int]]:
    """Fast 8-connected components via horizontal run-length segments (<0.6ms in pure Python on 280x200 ROI)."""
    if rw <= 0 or rh <= 0:
        return []
    zero_row = b"\x00" * rw
    parent: list[int] = []
    # `[min_x, min_y, max_x, max_y, area]` (`max_x`, `max_y` inclusive)
    stats: list[list[int]] = []

    def _find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def _union(a: int, b: int) -> int:
        ra = _find(a)
        rb = _find(b)
        if ra == rb:
            return ra
        if ra > rb:
            ra, rb = rb, ra
        parent[rb] = ra
        sa = stats[ra]
        sb = stats[rb]
        if sb[0] < sa[0]:
            sa[0] = sb[0]
        if sb[1] < sa[1]:
            sa[1] = sb[1]
        if sb[2] > sa[2]:
            sa[2] = sb[2]
        if sb[3] > sa[3]:
            sa[3] = sb[3]
        sa[4] += sb[4]
        return ra

    prev_runs: list[tuple[int, int, int]] = []
    for y in range(rh):
        off = y * rw
        row = mask_bytes[off:off + rw]
        if row == zero_row:
            prev_runs = []
            continue
        cur_runs: list[tuple[int, int, int]] = []
        x = 0
        while x < rw:
            if row[x]:
                x_start = x
                x += 1
                while x < rw and row[x]:
                    x += 1
                x_end = x - 1
                cid = len(parent)
                parent.append(cid)
                stats.append([x_start, y, x_end, y, x_end - x_start + 1])
                for px0, px1, pcid in prev_runs:
                    if px1 < x_start - 1:
                        continue
                    if px0 > x_end + 1:
                        break
                    cid = _union(cid, pcid)
                cur_runs.append((x_start, x_end, cid))
            else:
                x += 1
        prev_runs = cur_runs

    merged: dict[int, dict[str, int]] = {}
    for idx in range(len(parent)):
        root = _find(idx)
        if root not in merged:
            s = stats[root]
            merged[root] = {
                "x0": s[0],
                "y0": s[1],
                "x1": s[2] + 1,
                "y1": s[3] + 1,
                "area": s[4],
            }
    return list(merged.values())


def _requested_icon_semantics(target_desc: str) -> set[str]:
    if not target_desc:
        return set()
    matched: set[str] = set()
    for tag, pat in _ICON_SEMANTIC_PATTERNS:
        if pat.search(target_desc):
            matched.add(tag)
    return matched


def _classify_icon_island(
    mask_bytes: bytes,
    energy_bytes: bytes,
    rw: int,
    ix0: int,
    iy0: int,
    ix1: int,
    iy1: int,
    *,
    sub_dot_count: int = 1,
) -> tuple[list[str], float, float]:
    """Classify compact glyph geometry into icon semantic hints + `(fill_ratio, mean_contrast)`."""
    iw = max(1, ix1 - ix0)
    ih = max(1, iy1 - iy0)
    aspect = iw / float(ih)

    ink_px = 0
    diag_ink = 0
    border_ink = 0
    border_tot = 0
    core_ink = 0
    core_tot = 0
    top_half_ink = 0
    bot_half_ink = 0
    lr_sym_match = 0
    lr_sym_tot = 0
    quad_br_ink = 0
    quad_tr_bl_ink = 0
    contrast_sum = 0.0

    for dy in range(ih):
        ny = (dy + 0.5) / float(ih)
        row_off = (iy0 + dy) * rw + ix0
        for dx in range(iw):
            nx = (dx + 0.5) / float(iw)
            on = mask_bytes[row_off + dx] > 0
            if on:
                ink_px += 1
                contrast_sum += energy_bytes[row_off + dx]
                if dy < ih * 0.5:
                    top_half_ink += 1
                else:
                    bot_half_ink += 1
                if abs(nx - ny) <= 0.22 or abs((nx + ny) - 1.0) <= 0.22:
                    diag_ink += 1
                if nx >= 0.64 and ny >= 0.64:
                    quad_br_ink += 1
                elif (nx >= 0.72 and ny <= 0.28) or (nx <= 0.28 and ny >= 0.72):
                    quad_tr_bl_ink += 1

            if nx <= 0.22 or nx >= 0.78 or ny <= 0.22 or ny >= 0.78:
                border_tot += 1
                if on:
                    border_ink += 1
            elif 0.32 <= nx <= 0.68 and 0.32 <= ny <= 0.68:
                core_tot += 1
                if on:
                    core_ink += 1

            if dx < iw // 2:
                mirror_on = mask_bytes[row_off + (iw - 1 - dx)] > 0
                lr_sym_tot += 1
                if on == mirror_on:
                    lr_sym_match += 1

    fill_ratio = ink_px / float(iw * ih)
    mean_contrast = contrast_sum / float(max(1, ink_px))
    hints: list[str] = []

    if sub_dot_count >= 3:
        hints.append("more")

    if fill_ratio > 0.88 and core_tot > 0 and (core_ink / float(core_tot)) > 0.92:
        hints.append("solid_block")
        return hints, round(fill_ratio, 4), round(mean_contrast, 2)

    diag_ratio = diag_ink / float(max(1, ink_px))
    cy_mid = iy0 + ih // 2
    cx_mid = ix0 + iw // 2
    center_on = any(
        mask_bytes[ry_c * rw + rx_c] > 0
        for ry_c in range(max(iy0, cy_mid - 1), min(iy1, cy_mid + 2))
        for rx_c in range(max(ix0, cx_mid - 1), min(ix1, cx_mid + 2))
    )
    top_mid_on = mask_bytes[iy0 * rw + cx_mid] > 0
    bot_mid_on = mask_bytes[(iy1 - 1) * rw + cx_mid] > 0
    left_mid_on = mask_bytes[cy_mid * rw + ix0] > 0
    right_mid_on = mask_bytes[cy_mid * rw + (ix1 - 1)] > 0
    has_cardinal_notches = (not top_mid_on and not bot_mid_on) or (not left_mid_on and not right_mid_on)
    if 0.70 <= aspect <= 1.40 and 0.08 <= fill_ratio <= 0.65 and diag_ratio >= 0.48 and center_on and has_cardinal_notches:
        hints.append("close")

    border_d = border_ink / float(max(1, border_tot))
    core_d = core_ink / float(max(1, core_tot))
    if core_tot >= 4 and border_d >= 0.24 and core_d <= 0.35 * border_d:
        if 0.72 <= aspect <= 1.38:
            hints.append("checkbox")
        elif 1.45 <= aspect <= 2.60:
            hints.append("checkbox")

    top_x_min, top_x_max = iw, -1
    bot_x_min, bot_x_max = iw, -1
    left_y_min, left_y_max = ih, -1
    right_y_min, right_y_max = ih, -1
    for dy in range(ih):
        row_off = (iy0 + dy) * rw + ix0
        for dx in range(iw):
            if mask_bytes[row_off + dx] > 0:
                if dy <= max(1, ih // 4):
                    if dx < top_x_min:
                        top_x_min = dx
                    if dx > top_x_max:
                        top_x_max = dx
                if dy >= ih - 1 - max(1, ih // 4):
                    if dx < bot_x_min:
                        bot_x_min = dx
                    if dx > bot_x_max:
                        bot_x_max = dx
                if dx <= max(1, iw // 4):
                    if dy < left_y_min:
                        left_y_min = dy
                    if dy > left_y_max:
                        left_y_max = dy
                if dx >= iw - 1 - max(1, iw // 4):
                    if dy < right_y_min:
                        right_y_min = dy
                    if dy > right_y_max:
                        right_y_max = dy

    top_span = max(0, top_x_max - top_x_min + 1) if top_x_max >= top_x_min else 0
    bot_span = max(0, bot_x_max - bot_x_min + 1) if bot_x_max >= bot_x_min else 0
    left_span = max(0, left_y_max - left_y_min + 1) if left_y_max >= left_y_min else 0
    right_span = max(0, right_y_max - right_y_min + 1) if right_y_max >= right_y_min else 0
    v_taper = abs(top_span - bot_span) / float(max(1, iw))
    h_taper = abs(left_span - right_span) / float(max(1, ih))

    lr_sym = lr_sym_match / float(max(1, lr_sym_tot))
    v_asym = abs(top_half_ink - bot_half_ink) / float(max(1, ink_px))
    if 0.45 <= aspect <= 2.60 and 0.08 <= fill_ratio <= 0.58 and (
        (lr_sym >= 0.68 and (v_taper >= 0.30 or v_asym >= 0.14))
        or h_taper >= 0.30
    ):
        hints.append("chevron")

    if 0.72 <= aspect <= 1.38 and quad_br_ink >= max(2, int(ink_px * 0.08)) and quad_tr_bl_ink <= max(1, int(ink_px * 0.03)) and core_d < 0.45:
        hints.append("search")

    if 0.68 <= aspect <= 1.55 and 0.14 <= fill_ratio <= 0.72 and border_d >= 0.20:
        hints.append("camera")

    if 1.15 <= aspect <= 2.40 and 0.22 <= fill_ratio <= 0.72:
        hints.append("gif")

    if sub_dot_count >= 2 and 0.65 <= aspect <= 1.65:
        hints.append("poll")

    if 0.78 <= aspect <= 1.28 and 0.15 <= fill_ratio <= 0.68 and lr_sym >= 0.68:
        hints.append("emoji")

    hints.append("icon")
    return hints, round(fill_ratio, 4), round(mean_contrast, 2)


def detect_salient_ui_controls_in_roi(
    img: Image.Image | bytes,
    roi_box_01: dict[str, float] | list[float] | tuple[float, ...] | None = None,
    *,
    target_desc: str = "",
    pad_px: int = 72,
    max_candidates: int = 8,
) -> list[dict[str, Any]]:
    """Zero-Token `<8ms` CPU local contrast-energy + RLE connected-component micro-icon detector."""
    pil_img = Image.open(io.BytesIO(img)) if isinstance(img, (bytes, bytearray)) else img
    w, h = pil_img.size
    if w < 32 or h < 24:
        return []

    norm_roi = normalize_box_01(roi_box_01)
    if norm_roi is not None:
        bx0 = int(round(norm_roi["left"] * w))
        by0 = int(round(norm_roi["top"] * h))
        bx1 = int(round(norm_roi["right"] * w))
        by1 = int(round(norm_roi["bottom"] * h))
        ax_px = (bx0 + bx1) * 0.5
        ay_px = (by0 + by1) * 0.5
        eff_pad = max(16, int(pad_px))
        x0 = max(0, bx0 - eff_pad)
        y0 = max(0, by0 - eff_pad)
        x1 = min(w, bx1 + eff_pad)
        y1 = min(h, by1 + eff_pad)
    else:
        x0, y0, x1, y1 = 0, 0, w, h
        ax_px, ay_px = w * 0.5, h * 0.5

    rw = x1 - x0
    rh = y1 - y0
    if rw < 14 or rh < 14:
        return []

    # Downscale full-screen scans slightly so even unanchored calls finish well under `<8ms`
    scale = 1.0
    roi_gray = pil_img.crop((x0, y0, x1, y1)).convert("L")
    if rw * rh > 220_000:
        scale = math.sqrt(220_000.0 / float(rw * rh))
        sw_r = max(16, int(round(rw * scale)))
        sh_r = max(16, int(round(rh * scale)))
        roi_gray = roi_gray.resize((sw_r, sh_r), Image.Resampling.BILINEAR)
    gw, gh = roi_gray.size

    bg = roi_gray.filter(ImageFilter.BoxBlur(9))
    energy = ImageChops.difference(roi_gray, bg)
    hist = energy.histogram()
    tot_px = max(1, gw * gh)
    mean_e = sum(i * c for i, c in enumerate(hist)) / float(tot_px)
    var_e = sum(((i - mean_e) ** 2) * c for i, c in enumerate(hist)) / float(tot_px)
    std_e = math.sqrt(max(0.0, var_e))
    tau = max(18, min(90, int(mean_e + 1.8 * std_e)))

    lut = [255 if i >= tau else 0 for i in range(256)]
    raw_mask = energy.point(lut)
    raw_mask_bytes = raw_mask.tobytes()
    gray_bytes = roi_gray.tobytes()

    # Pre-dilation sub-blobs catch 3-dot `⋯` / `⋮` ellipsis/kebab icons (`2..8px` dots spaced `<=9px`)
    sub_blobs = _rle_connected_components(raw_mask_bytes, gw, gh)
    micro_dots = [
        b for b in sub_blobs
        if 2 <= (b["x1"] - b["x0"]) <= 9 and 2 <= (b["y1"] - b["y0"]) <= 9 and b["area"] >= 3
    ]
    synthetic_more: list[dict[str, Any]] = []
    if len(micro_dots) >= 3:
        used_dots: set[int] = set()
        micro_dots.sort(key=lambda b: (b["x0"], b["y0"]))
        for i, d0 in enumerate(micro_dots):
            if i in used_dots:
                continue
            cy0 = (d0["y0"] + d0["y1"]) * 0.5
            cx0 = (d0["x0"] + d0["x1"]) * 0.5
            h_grp = [i]
            for j in range(i + 1, len(micro_dots)):
                if j in used_dots:
                    continue
                dj = micro_dots[j]
                prev_d = micro_dots[h_grp[-1]]
                gap_h = dj["x0"] - prev_d["x1"]
                if abs(((dj["y0"] + dj["y1"]) * 0.5) - cy0) <= 3.0 and 1 <= gap_h <= 10:
                    h_grp.append(j)
            if 3 <= len(h_grp) <= 4:
                used_dots.update(h_grp)
                gx0 = min(micro_dots[k]["x0"] for k in h_grp)
                gy0 = min(micro_dots[k]["y0"] for k in h_grp)
                gx1 = max(micro_dots[k]["x1"] for k in h_grp)
                gy1 = max(micro_dots[k]["y1"] for k in h_grp)
                if 11 <= (gx1 - gx0) <= 42:
                    synthetic_more.append({
                        "x0": gx0, "y0": gy0, "x1": gx1, "y1": gy1,
                        "area": sum(micro_dots[k]["area"] for k in h_grp),
                        "sub_dots": len(h_grp),
                    })
                continue
            v_grp = [i]
            for j in range(i + 1, len(micro_dots)):
                if j in used_dots:
                    continue
                dj = micro_dots[j]
                prev_d = micro_dots[v_grp[-1]]
                gap_v = dj["y0"] - prev_d["y1"]
                if abs(((dj["x0"] + dj["x1"]) * 0.5) - cx0) <= 3.0 and 1 <= gap_v <= 10:
                    v_grp.append(j)
            if 3 <= len(v_grp) <= 4:
                used_dots.update(v_grp)
                gx0 = min(micro_dots[k]["x0"] for k in v_grp)
                gy0 = min(micro_dots[k]["y0"] for k in v_grp)
                gx1 = max(micro_dots[k]["x1"] for k in v_grp)
                gy1 = max(micro_dots[k]["y1"] for k in v_grp)
                if 11 <= (gy1 - gy0) <= 42:
                    synthetic_more.append({
                        "x0": gx0, "y0": gy0, "x1": gx1, "y1": gy1,
                        "area": sum(micro_dots[k]["area"] for k in v_grp),
                        "sub_dots": len(v_grp),
                    })

    # 3x3 morphological bridge merges multi-stroke glyphs (`×`, `[ ]`, camera, poll bars) without merging `>=12px` toolbar icons
    dilated = raw_mask.filter(ImageFilter.MaxFilter(3))
    dilated_blobs = _rle_connected_components(dilated.tobytes(), gw, gh)

    raw_islands: list[dict[str, Any]] = []
    min_dim = max(5, int(round(7 * scale)))
    max_dim = max(18, int(round(54 * scale)))
    for b in dilated_blobs:
        # Tighten dilated bounds by 1px back to true ink bounds
        tx0 = min(gw - 1, b["x0"] + 1)
        ty0 = min(gh - 1, b["y0"] + 1)
        tx1 = max(tx0 + 1, b["x1"] - 1)
        ty1 = max(ty0 + 1, b["y1"] - 1)
        bw_i = tx1 - tx0
        bh_i = ty1 - ty0
        if not (min_dim <= bw_i <= max_dim and min_dim <= bh_i <= max_dim):
            continue
        asp = bw_i / float(max(1, bh_i))
        if not (0.35 <= asp <= 2.8):
            continue
        # Count how many pre-dilation sub-blobs fall inside `[tx0-1..tx1+1, ty0-1..ty1+1]`
        sub_cnt = sum(
            1 for sb in sub_blobs
            if sb["x0"] >= tx0 - 2 and sb["x1"] <= tx1 + 2 and sb["y0"] >= ty0 - 2 and sb["y1"] <= ty1 + 2
        )
        raw_islands.append({"x0": tx0, "y0": ty0, "x1": tx1, "y1": ty1, "sub_dots": max(1, sub_cnt)})

    for sm in synthetic_more:
        # Add 3-dot cluster if not already covered by a dilated island
        if not any(
            abs(((ri["x0"] + ri["x1"]) * 0.5) - ((sm["x0"] + sm["x1"]) * 0.5)) <= 6.0
            and abs(((ri["y0"] + ri["y1"]) * 0.5) - ((sm["y0"] + sm["y1"]) * 0.5)) <= 6.0
            for ri in raw_islands
        ):
            raw_islands.append(sm)

    if not raw_islands:
        return []

    # Prose-word veto: drop tight collinear word/character runs (`>=3` blobs with inter-blob gap `<=9px` and small uniform height)
    raw_islands.sort(key=lambda it: (it["x0"], it["y0"]))
    prose_drop: set[int] = set()
    max_gap_prose = max(5, int(round(9 * scale)))
    for i in range(len(raw_islands)):
        cy_i = (raw_islands[i]["y0"] + raw_islands[i]["y1"]) * 0.5
        h_i = raw_islands[i]["y1"] - raw_islands[i]["y0"]
        if h_i > int(round(20 * scale)):
            continue
        chain = [i]
        for j in range(i + 1, len(raw_islands)):
            cy_j = (raw_islands[j]["y0"] + raw_islands[j]["y1"]) * 0.5
            if abs(cy_j - cy_i) > 4.0 * scale:
                continue
            gap_ij = raw_islands[j]["x0"] - raw_islands[chain[-1]]["x1"]
            if 0 <= gap_ij <= max_gap_prose:
                chain.append(j)
        if len(chain) >= 3:
            hs = [raw_islands[k]["y1"] - raw_islands[k]["y0"] for k in chain]
            mean_h = sum(hs) / float(len(hs))
            std_h = math.sqrt(sum(( v_h - mean_h ) ** 2 for v_h in hs) / float(len(hs)))
            if mean_h > 0 and (std_h / mean_h) < 0.25:
                prose_drop.update(chain)

    req_semantics = _requested_icon_semantics(target_desc)
    inv_scale = 1.0 / scale
    diag_ref = max(48.0, math.hypot(rw, rh) * 0.5)
    candidates: list[dict[str, Any]] = []

    for idx_i, isl in enumerate(raw_islands):
        if idx_i in prose_drop:
            continue
        bx0_i, by0_i, bx1_i, by1_i = isl["x0"], isl["y0"], isl["x1"], isl["y1"]
        # Per-island local background median & `0.38 * peak_contrast` de-haloing eliminates `BoxBlur(9)` halo
        # while keeping subtle gray icons next to bold dark elements 100% intact!
        ring_vals: list[int] = []
        rx_lo = max(0, bx0_i - 2)
        rx_hi = min(gw - 1, bx1_i + 1)
        ry_lo = max(0, by0_i - 2)
        ry_hi = min(gh - 1, by1_i + 1)
        for rx_p in range(rx_lo, rx_hi + 1):
            ring_vals.append(gray_bytes[ry_lo * gw + rx_p])
            ring_vals.append(gray_bytes[ry_hi * gw + rx_p])
        for ry_p in range(ry_lo + 1, ry_hi):
            ring_vals.append(gray_bytes[ry_p * gw + rx_lo])
            ring_vals.append(gray_bytes[ry_p * gw + rx_hi])
        ring_vals.sort()
        loc_bg = float(ring_vals[len(ring_vals) // 2]) if ring_vals else 240.0

        pw = max(1, bx1_i - bx0_i)
        ph = max(1, by1_i - by0_i)
        patch_diff = bytearray(pw * ph)
        peak_d = 0
        for dy_p in range(ph):
            g_off = (by0_i + dy_p) * gw + bx0_i
            p_off = dy_p * pw
            for dx_p in range(pw):
                d_val = int(round(abs(gray_bytes[g_off + dx_p] - loc_bg)))
                if d_val > 255:
                    d_val = 255
                patch_diff[p_off + dx_p] = d_val
                if d_val > peak_d:
                    peak_d = d_val
        if peak_d < 18:
            continue

        loc_thr = max(18, int(round(peak_d * 0.38)))
        patch_mask = bytearray(pw * ph)
        tx0_p, ty0_p, tx1_p, ty1_p = pw, ph, -1, -1
        for dy_p in range(ph):
            p_off = dy_p * pw
            for dx_p in range(pw):
                if patch_diff[p_off + dx_p] >= loc_thr:
                    patch_mask[p_off + dx_p] = 255
                    if dx_p < tx0_p:
                        tx0_p = dx_p
                    if dx_p > tx1_p:
                        tx1_p = dx_p
                    if dy_p < ty0_p:
                        ty0_p = dy_p
                    if dy_p > ty1_p:
                        ty1_p = dy_p
        if tx1_p < tx0_p or ty1_p < ty0_p:
            continue

        tight_w = tx1_p - tx0_p + 1
        tight_h = ty1_p - ty0_p + 1
        clean_subs = _rle_connected_components(bytes(patch_mask), pw, ph)
        eff_sub_dots = max(int(isl.get("sub_dots", 1)), len(clean_subs))
        is_collinear_3dots = (
            eff_sub_dots in (3, 4)
            and max(tight_w, tight_h) >= 11
            and min(tight_w, tight_h) >= 3
        )
        if not is_collinear_3dots and (tight_w < min_dim or tight_h < min_dim):
            continue

        hints, fill_r, mean_c = _classify_icon_island(
            bytes(patch_mask),
            bytes(patch_diff),
            pw,
            tx0_p,
            ty0_p,
            tx1_p + 1,
            ty1_p + 1,
            sub_dot_count=eff_sub_dots,
        )
        if fill_r < 0.05:
            continue

        sx0 = x0 + (bx0_i + tx0_p) * inv_scale
        sy0 = y0 + (by0_i + ty0_p) * inv_scale
        sx1 = x0 + (bx0_i + tx1_p + 1) * inv_scale
        sy1 = y0 + (by0_i + ty1_p + 1) * inv_scale
        cx_px = (sx0 + sx1) * 0.5
        cy_px = (sy0 + sy1) * 0.5
        iw_px = max(6.0, sx1 - sx0)
        ih_px = max(6.0, sy1 - sy0)

        sem_match = bool(req_semantics and (req_semantics & set(hints)))
        sem_bonus = 4.5 if sem_match else (0.0 if "solid_block" not in hints else -2.5)
        prox_bonus = max(0.0, 2.5 - 2.0 * (math.hypot(cx_px - ax_px, cy_px - ay_px) / diag_ref))
        salience = min(2.5, mean_c / 45.0)
        total_score = round(sem_bonus + prox_bonus + salience, 4)

        pad_hit_x = max(3.0, iw_px * 0.15)
        pad_hit_y = max(3.0, ih_px * 0.15)
        b01 = normalize_box_01({
            "left": (sx0 - pad_hit_x) / float(w),
            "top": (sy0 - pad_hit_y) / float(h),
            "right": (sx1 + pad_hit_x) / float(w),
            "bottom": (sy1 + pad_hit_y) / float(h),
        })
        if b01 is None:
            continue
        candidates.append({
            "box": b01,
            "center_px": (round(cx_px, 1), round(cy_px, 1)),
            "center_01": (round(cx_px / float(w), 4), round(cy_px / float(h), 4)),
            "size_px": (round(iw_px, 1), round(ih_px, 1)),
            "fill_ratio": fill_r,
            "contrast": mean_c,
            "kind_hints": hints,
            "semantic_match": sem_match,
            "score": total_score,
        })

    # Keep top `max_candidates` by salience/semantic score, then assign deterministic left-to-right `[1]..[K]` indices
    candidates.sort(key=lambda c: c["score"], reverse=True)
    top_cands = candidates[: max(1, int(max_candidates))]
    top_cands.sort(key=lambda c: (round(c["center_px"][1] / 18.0), c["center_px"][0]))
    for i_c, item in enumerate(top_cands, start=1):
        item["index"] = i_c
    return top_cands


def local_icon_snap(
    img: Image.Image | bytes,
    approx_box_01: dict[str, float] | list[float] | tuple[float, ...] | None,
    target_desc: str,
    *,
    pad_px: int = 56,
) -> dict[str, float] | None:
    """0-Token `<6ms` micro-icon snap when `target_desc` names an unmistakable icon and ROI has a single dominant glyph."""
    if approx_box_01 is None or not target_desc:
        return None
    req_sem = _requested_icon_semantics(target_desc)
    if not req_sem:
        return None
    cands = detect_salient_ui_controls_in_roi(
        img, approx_box_01, target_desc=target_desc, pad_px=pad_px, max_candidates=6
    )
    real_glyphs = [c for c in cands if "solid_block" not in c["kind_hints"]]
    if len(real_glyphs) != 1:
        # Multiple side-by-side toolbar icons (e.g. `[Media, GIF, Poll, Emoji]`) -> defer to `[1]..[K]` 3x Crop-and-Zoom!
        return None
    only = real_glyphs[0]
    if not only.get("semantic_match"):
        return None
    return dict(only["box"])


def render_crop_zoom_grid(
    img: Image.Image,
    approx_box_01: dict[str, float],
    *,
    zoom: int = 3,
    pad_px: int = 110,
    candidates: list[dict[str, Any]] | None = None,
    tombstones: list[dict[str, Any]] | TombstoneMemory | None = None,
    dhash_hex: str | None = None,
) -> tuple[bytes, tuple[int, int, int, int]]:
    """Crop around `approx_box_01`, upscale 3x, and draw a crisp 0..100 micro-reticle grid.

    Optionally overlays subtle `[1]..[K]` CPU candidate micro-boxes and bold red `✕` dead-coordinate tombstones.
    Returns `(jpeg_bytes, (x0, y0, x1, y1))` where `(x0, y0, x1, y1)` are full-screen pixel bounds.
    """
    w, h = img.size
    bx0 = int(approx_box_01["left"] * w)
    by0 = int(approx_box_01["top"] * h)
    bx1 = int(approx_box_01["right"] * w)
    by1 = int(approx_box_01["bottom"] * h)

    cx, cy = (bx0 + bx1) // 2, (by0 + by1) // 2
    half_w = max(48, (bx1 - bx0) // 2 + pad_px)
    half_h = max(48, (by1 - by0) // 2 + pad_px)

    x0 = max(0, cx - half_w)
    y0 = max(0, cy - half_h)
    x1 = min(w, cx + half_w)
    y1 = min(h, cy + half_h)
    if x1 - x0 < 32:
        x0, x1 = 0, w
    if y1 - y0 < 32:
        y0, y1 = 0, h

    crop = img.crop((x0, y0, x1, y1)).convert("RGB")
    zw = max(64, (x1 - x0) * zoom)
    zh = max(64, (y1 - y0) * zoom)
    if zw > 960:
        sc = 960.0 / zw
        zw, zh = 960, max(64, int(zh * sc))
    zoomed = crop.resize((zw, zh), Image.Resampling.BICUBIC)

    draw = ImageDraw.Draw(zoomed)
    # Subtle 10% reticle grid (0, 20, 40, 60, 80, 100 labeled) so off-thinking flash reads exact coords
    for step in range(10, 100, 10):
        gx = int(round(zw * step / 100.0))
        gy = int(round(zh * step / 100.0))
        col = (225, 45, 65) if step == 50 else ((55, 130, 235) if step % 20 == 0 else (150, 160, 175))
        draw.line([(gx, 0), (gx, zh)], fill=col, width=1)
        draw.line([(0, gy), (zw, gy)], fill=col, width=1)
        if step % 20 == 0:
            draw.rectangle((gx + 2, 2, gx + 22, 14), fill=(18, 20, 24))
            draw.text((gx + 4, 2), str(step), fill=(245, 248, 255))
            draw.rectangle((2, gy + 2, 22, gy + 14), fill=(18, 20, 24))
            draw.text((4, gy + 2), str(step), fill=(245, 248, 255))

    crop_w = max(1, x1 - x0)
    crop_h = max(1, y1 - y0)

    # Subtle numbered candidate micro-boxes `[1]..[K]` (placed above each icon so glyph interior stays 100% clear)
    if candidates:
        for cand in candidates:
            cb = cand.get("box")
            idx = cand.get("index")
            if not isinstance(cb, dict) or idx is None:
                continue
            cl_px = float(cb["left"]) * w
            ct_px = float(cb["top"]) * h
            cr_px = float(cb["right"]) * w
            cb_px = float(cb["bottom"]) * h
            if cr_px < x0 or cl_px > x1 or cb_px < y0 or ct_px > y1:
                continue
            zx0 = max(1, int(round((cl_px - x0) / float(crop_w) * zw)))
            zy0 = max(1, int(round((ct_px - y0) / float(crop_h) * zh)))
            zx1 = min(zw - 2, int(round((cr_px - x0) / float(crop_w) * zw)))
            zy1 = min(zh - 2, int(round((cb_px - y0) / float(crop_h) * zh)))
            if zx1 > zx0 + 2 and zy1 > zy0 + 2:
                draw.rectangle((zx0, zy0, zx1, zy1), outline=(16, 185, 129), width=2)
                lbl = str(idx)
                tw_lbl = 8 + 6 * len(lbl)
                ly_top = zy0 - 13 if zy0 >= 15 else min(zh - 13, zy1 + 1)
                lx_left = max(1, min(zw - tw_lbl - 1, zx0))
                draw.rectangle((lx_left, ly_top, lx_left + tw_lbl, ly_top + 12), fill=(6, 78, 59))
                draw.text((lx_left + 3, ly_top + 1), lbl, fill=(236, 253, 245))

    # Red `✕` markers on tombstoned dead coordinates so VLM visually steers clear of prior misses
    tomb_list: list[dict[str, Any]] = []
    if isinstance(tombstones, TombstoneMemory):
        dh_use = dhash_hex or dhash_bytes(img)
        tomb_list = tombstones.tombstones_in_crop(dh_use, (x0, y0, x1, y1), (w, h))
    elif isinstance(tombstones, list):
        tomb_list = list(tombstones)

    for tm in tomb_list:
        if "gx" in tm and "gy" in tm:
            tx_z = int(round(float(tm["gx"]) / 100.0 * zw))
            ty_z = int(round(float(tm["gy"]) / 100.0 * zh))
        elif "x_01" in tm and "y_01" in tm:
            px_t = float(tm["x_01"]) * w
            py_t = float(tm["y_01"]) * h
            if not (x0 <= px_t <= x1 and y0 <= py_t <= y1):
                continue
            tx_z = int(round((px_t - x0) / float(crop_w) * zw))
            ty_z = int(round((py_t - y0) / float(crop_h) * zh))
        else:
            continue
        tx_z = max(6, min(zw - 7, tx_z))
        ty_z = max(6, min(zh - 7, ty_z))
        arm = 9
        # White halo + bold crimson `✕`
        draw.line([(tx_z - arm, ty_z - arm), (tx_z + arm, ty_z + arm)], fill=(255, 255, 255), width=5)
        draw.line([(tx_z - arm, ty_z + arm), (tx_z + arm, ty_z - arm)], fill=(255, 255, 255), width=5)
        draw.line([(tx_z - arm, ty_z - arm), (tx_z + arm, ty_z + arm)], fill=(235, 24, 36), width=3)
        draw.line([(tx_z - arm, ty_z + arm), (tx_z + arm, ty_z - arm)], fill=(235, 24, 36), width=3)
        draw.ellipse((tx_z - arm - 3, ty_z - arm - 3, tx_z + arm + 3, ty_z + arm + 3), outline=(235, 24, 36), width=2)

    buf = io.BytesIO()
    zoomed.save(buf, format="JPEG", quality=88)
    return buf.getvalue(), (x0, y0, x1, y1)


def map_crop_point_to_screen(
    gx_0_100: float,
    gy_0_100: float,
    crop_bounds: tuple[int, int, int, int],
    screen_w: int,
    screen_h: int,
) -> tuple[float, float]:
    """Convert `[0..100]` reticle coordinates from `render_crop_zoom_grid` back to full-screen pixels."""
    x0, y0, x1, y1 = crop_bounds
    u = max(0.0, min(1.0, float(gx_0_100) / 100.0))
    v = max(0.0, min(1.0, float(gy_0_100) / 100.0))
    px = max(1.0, min(screen_w - 2.0, x0 + u * (x1 - x0)))
    py = max(1.0, min(screen_h - 2.0, y0 + v * (y1 - y0)))
    return px, py


_OCR_DESTRUCTIVE_ANTONYMS = frozenset({
    "cancel", "discard", "delete", "remove", "deactivate", "logout", "signout",
    "promoted", "sponsored", "取消", "放弃", "删除", "注销", "注销账号", "退出", "登出", "退出登录", "广告",
})


def extract_label_keywords(target_desc: str) -> list[str]:
    """Extract quoted or meaningful lexical tokens from `target_desc` (keeps `'link'` and quoted 1-digit options like `'5'`)."""
    if not target_desc:
        return []
    quoted = re.findall(r"['\"`“”]([^'\"`“”]{1,64})['\"`“”]", target_desc)
    if quoted:
        tokens = re.findall(r"[\u4e00-\u9fff]+|[A-Za-z0-9]+", " ".join(quoted))
        return [t.lower() for t in tokens if len(t) >= 2 or t.isdigit() or any("\u4e00" <= c <= "\u9fff" for c in t)]
    tokens = re.findall(r"[\u4e00-\u9fff]{2,}|[A-Za-z0-9]{2,}", target_desc)
    stop = {
        "button", "btn", "click", "input", "field", "text", "with", "placeholder", "visible", "icon",
        "the", "box", "under", "above", "below", "inside", "section", "form", "area", "page",
        "dialog", "modal", "popup", "window", "banner",
        "your", "into", "from", "for", "and", "option", "item", "menu", "list", "dropdown", "open",
        "select", "row", "value", "entry", "numeric", "currently", "showing",
    }
    return [t.lower() for t in tokens if t.lower() not in stop]


_LIST_OPTION_HINT_RE = re.compile(
    r"(\boption\b|\bmenu\s*item\b|\blist\s*item\b|\bin\s+the\s+open\b|\bdropdown\s+option\b|\bin\s+list\b|下拉选项|菜单项|选项)",
    re.IGNORECASE,
)


def is_dense_option_target(target_desc: str) -> bool:
    """True when the planner is clicking an option inside an open dropdown/listbox where dense rows need exact vertical snap."""
    return bool(target_desc and _LIST_OPTION_HINT_RE.search(target_desc))


def tighten_dense_option_box(box_01: dict[str, float] | list[float] | tuple[float, ...]) -> dict[str, float]:
    """Clamp vertical Gaussian click jitter inside a narrow horizontal core of a dense dropdown/list option."""
    norm = normalize_box_01(box_01)
    if norm is None:
        return {"left": 0.45, "top": 0.45, "right": 0.55, "bottom": 0.55}
    l = float(norm["left"])
    t = float(norm["top"])
    r = float(norm["right"])
    b = float(norm["bottom"])
    bw = max(0.004, r - l)
    bh = max(0.004, b - t)
    cx = (l + r) * 0.5
    cy = (t + b) * 0.5
    half_h = max(0.002, bh * 0.16)
    half_w = max(0.004, min(bw * 0.30, 0.045))
    return normalize_box_01({"left": cx - half_w, "top": cy - half_h, "right": cx + half_w, "bottom": cy + half_h}) or norm


def _pill_and_heading_adjustment(
    roi_rgb: Image.Image,
    x0: int,
    y0: int,
    cl_l: int,
    cl_t: int,
    cl_r: int,
    cl_b: int,
    *,
    wants_button_or_link: bool,
) -> tuple[float, float]:
    """Compute `(pill_border_bonus, static_heading_penalty)` in `<0.15ms` from local RGB contrast around an OCR cluster."""
    rw, rh = roi_rgb.size
    rl0 = max(0, min(rw - 1, cl_l - x0))
    rt0 = max(0, min(rh - 1, cl_t - y0))
    rl1 = max(rl0 + 1, min(rw, cl_r - x0))
    rb1 = max(rt0 + 1, min(rh, cl_b - y0))

    # Sample interior background near cluster padding edges vs outer page background `10..18px` outside
    in_pad_l = max(0, rl0 - 4)
    in_pad_r = min(rw - 1, rl1 + 3)
    in_pad_t = max(0, rt0 - 3)
    in_pad_b = min(rh - 1, rb1 + 2)
    in_pts = [
        (in_pad_l, (rt0 + rb1) // 2),
        (in_pad_r, (rt0 + rb1) // 2),
        ((rl0 + rl1) // 2, in_pad_t),
        ((rl0 + rl1) // 2, in_pad_b),
    ]
    out_pts = [
        (max(0, rl0 - 16), (rt0 + rb1) // 2),
        (min(rw - 1, rl1 + 15), (rt0 + rb1) // 2),
        ((rl0 + rl1) // 2, max(0, rt0 - 14)),
        ((rl0 + rl1) // 2, min(rh - 1, rb1 + 13)),
    ]
    in_rgbs = [roi_rgb.getpixel(pt) for pt in in_pts]
    out_rgbs = [roi_rgb.getpixel(pt) for pt in out_pts]
    in_mean = [sum(c[ch_i] for c in in_rgbs) / 4.0 for ch_i in range(3)]
    out_mean = [sum(c[ch_i] for c in out_rgbs) / 4.0 for ch_i in range(3)]
    color_diff = max(abs(in_mean[ch_i] - out_mean[ch_i]) for ch_i in range(3))

    # Also check stroked outline border between `in_pts` and `out_pts`
    mid_x = (rl0 + rl1) // 2
    border_hit = False
    for dy_off in range(2, 13):
        yt_chk = rt0 - dy_off
        if 0 <= yt_chk < rh:
            px_c = roi_rgb.getpixel((mid_x, yt_chk))
            if max(abs(px_c[k] - out_mean[k]) for k in range(3)) >= 22.0:
                border_hit = True
                break

    has_pill_or_border = (color_diff >= 18.0) or border_hit
    pill_bonus = 1.8 if has_pill_or_border else 0.0
    cl_h = cl_b - cl_t
    heading_penalty = 3.5 if (wants_button_or_link and not has_pill_or_border and cl_h >= 24) else 0.0
    return pill_bonus, heading_penalty


def _local_ocr_snap_window(
    img: Image.Image,
    approx_box_01: dict[str, float] | None,
    kw: list[str],
    *,
    dense_opt: bool,
    wants_button_or_link: bool,
    pad_x: int,
    pad_y: int,
    tombstones: TombstoneMemory | None = None,
    dhash_hex: str = "",
) -> dict[str, float] | None:
    w, h = img.size
    kw_set = set(kw)
    ax_px = w * 0.5
    ay_px = h * 0.5
    bw_ref = float(w)
    bh_ref = float(h)
    max_dx = float(w)
    max_dy = float(h)

    if approx_box_01:
        bx0 = int(approx_box_01["left"] * w)
        by0 = int(approx_box_01["top"] * h)
        bx1 = int(approx_box_01["right"] * w)
        by1 = int(approx_box_01["bottom"] * h)
        ax_px = (bx0 + bx1) * 0.5
        ay_px = (by0 + by1) * 0.5
        bw_ref = max(32.0, float(bx1 - bx0))
        bh_ref = max(24.0, float(by1 - by0))
        eff_px = max(0, int(pad_x))
        eff_py = max(0, int(pad_y))
        x0 = max(0, bx0 - eff_px)
        y0 = max(0, by0 - eff_py)
        x1 = min(w, bx1 + eff_px)
        y1 = min(h, by1 + eff_py)
        max_dx = bw_ref * 0.5 + max(eff_px, bw_ref * 0.25)
        max_dy = bh_ref * 0.5 + max(eff_py, bh_ref * 0.35)
    else:
        x0, y0, x1, y1 = 0, 0, w, h

    if x1 - x0 < 24 or y1 - y0 < 16:
        return None

    roi = img.crop((x0, y0, x1, y1)).convert("RGB")
    tess_cfg_primary = "--psm 6" if dense_opt else ""

    def _run_ocr_dict(im: Image.Image, cfg: str = tess_cfg_primary) -> dict[str, Any] | None:
        try:
            try:
                return pytesseract.image_to_data(
                    im, lang=get_tesseract_lang(), config=cfg, output_type=pytesseract.Output.DICT
                )
            except TypeError:
                return pytesseract.image_to_data(
                    im, lang=get_tesseract_lang(), output_type=pytesseract.Output.DICT
                )
        except Exception:  # noqa: BLE001
            return None

    allow_short_kw = any(len(k) == 1 for k in kw)

    def _score_ocr_data(data: dict[str, Any] | None, scale_ocr: float) -> tuple[dict[str, float] | None, float, bool]:
        if data is None:
            return None, -1e9, False
        texts = data.get("text") or []
        n = len(texts)
        if n == 0:
            return None, -1e9, False
        blocks = data.get("block_num")
        pars = data.get("par_num")
        lines = data.get("line_num")
        has_line_meta = (
            isinstance(blocks, list)
            and isinstance(pars, list)
            and isinstance(lines, list)
            and len(blocks) == n
            and len(pars) == n
            and len(lines) == n
        )

        # Count total readable words per OCR line first so multi-word prose sentences
        # (e.g. `"withdraw consent in privacy and cookie settings."`) never hijack button pills (`"Consent"`)!
        line_total_words: dict[tuple[int, int, int], int] = {}
        line_groups: dict[tuple[int, int, int], list[dict[str, Any]]] = {}
        for i in range(n):
            orig_clean = re.sub(r"^[^\w\u4e00-\u9fff]+|[^\w\u4e00-\u9fff]+$", "", (texts[i] or "").strip())
            txt = orig_clean.lower()
            if not txt:
                continue
            try:
                conf = float(data["conf"][i])
            except (TypeError, ValueError, KeyError, IndexError):
                conf = -1.0
            gkey = (int(blocks[i]), int(pars[i]), int(lines[i])) if has_line_meta else (0, 0, i)
            if conf >= 28.0 and (len(txt) >= 2 or any("\u4e00" <= ch <= "\u9fff" for ch in txt)):
                line_total_words[gkey] = line_total_words.get(gkey, 0) + 1
            if len(txt) < 2 and not (allow_short_kw and txt in kw_set):
                continue
            if conf < (30.0 if dense_opt else 38.0):
                continue
            if txt in _OCR_DESTRUCTIVE_ANTONYMS and txt not in kw_set:
                continue
            is_cjk = any("\u4e00" <= ch <= "\u9fff" for ch in txt)
            matched_kws: set[str] = set()
            hits = 0
            for k in kw:
                if k == txt:
                    hits += 3
                    matched_kws.add(k)
                elif is_cjk and len(k) >= 2 and (k in txt or (len(txt) >= 2 and txt in k)):
                    hits += 1
                    matched_kws.add(k)
            if hits <= 0:
                continue
            inv_s = 1.0 / float(scale_ocr)
            l = x0 + int(round(float(data["left"][i]) * inv_s))
            t = y0 + int(round(float(data["top"][i]) * inv_s))
            rw_t = max(8, int(round(float(data["width"][i]) * inv_s)))
            rh_t = max(8, int(round(float(data["height"][i]) * inv_s)))
            is_lower_tok = bool(orig_clean and orig_clean[0].isalpha() and orig_clean[0].islower())
            line_groups.setdefault(gkey, []).append({
                "l": l,
                "t": t,
                "r": min(w, l + rw_t),
                "b": min(h, t + rh_t),
                "hits": hits,
                "kws": matched_kws,
                "is_lower": is_lower_tok,
            })

        if not line_groups:
            return None, -1e9, False

        best_score = -1e9
        best_box: dict[str, float] | None = None
        best_has_pill = False
        for gkey, items in line_groups.items():
            items.sort(key=lambda it: it["l"])
            tot_line_w = line_total_words.get(gkey, len(items))
            clusters: list[list[dict[str, Any]]] = []
            for it in items:
                if not clusters:
                    clusters.append([it])
                    continue
                prev = clusters[-1][-1]
                gap = it["l"] - prev["r"]
                if gap <= max(64, int(bw_ref * 0.45)):
                    clusters[-1].append(it)
                else:
                    clusters.append([it])
            for cl in clusters:
                cl_l = min(it["l"] for it in cl)
                cl_t = min(it["t"] for it in cl)
                cl_r = max(it["r"] for it in cl)
                cl_b = max(it["b"] for it in cl)
                cx = (cl_l + cl_r) * 0.5
                cy = (cl_t + cl_b) * 0.5
                if approx_box_01 and (abs(cx - ax_px) > max_dx or abs(cy - ay_px) > max_dy):
                    continue
                unmatched_words = max(0, tot_line_w - len(cl))
                all_lower = all(bool(it.get("is_lower")) for it in cl)
                pill_bonus, heading_pen = _pill_and_heading_adjustment(
                    roi, x0, y0, cl_l, cl_t, cl_r, cl_b, wants_button_or_link=wants_button_or_link
                )
                # Hard-reject prose-sentence hijacks (including wrapped 3–4 word prose lines like `"withdraw consent in privacy"`)
                # when looking for a button/link/CTA so tight ROI cleanly misses and expands to widescreen!
                if wants_button_or_link:
                    if tot_line_w >= 5 and (len(cl) * 2 < tot_line_w or unmatched_words >= 3):
                        continue
                    if tot_line_w >= 3 and unmatched_words >= 2 and (all_lower or pill_bonus <= 0.0):
                        continue
                if not dense_opt and tot_line_w >= 6 and len(cl) * 3 <= tot_line_w:
                    continue
                cand_box = {
                    "left": round(cl_l / w, 4),
                    "top": round(cl_t / h, 4),
                    "right": round(cl_r / w, 4),
                    "bottom": round(cl_b / h, 4),
                }
                if tombstones is not None and dhash_hex and tombstones.overlaps_box(dhash_hex, cand_box):
                    continue
                distinct_kws: set[str] = set()
                total_hits = 0
                for it in cl:
                    distinct_kws.update(it["kws"])
                    total_hits += int(it["hits"])
                lexical_score = len(distinct_kws) * 10.0 + total_hits * 2.0
                dist_norm = ((cx - ax_px) / max(32.0, bw_ref)) ** 2 + ((cy - ay_px) / max(24.0, bh_ref)) ** 2
                proximity_bonus = max(-4.0, 3.0 - 2.2 * dist_norm)
                prose_pen = 0.0
                if tot_line_w >= 5 and unmatched_words >= 3:
                    prose_pen = 9.0 + 1.2 * unmatched_words
                elif wants_button_or_link and unmatched_words >= 2 and pill_bonus == 0.0:
                    prose_pen = 4.5
                total_sc = lexical_score + proximity_bonus + pill_bonus - heading_pen - prose_pen
                if total_sc > best_score:
                    best_score = total_sc
                    best_box = cand_box
                    best_has_pill = pill_bonus > 0.0
        return best_box, best_score, best_has_pill

    best_overall_box: dict[str, float] | None = None
    best_overall_score = -1e9

    def _consider(cand_tuple: tuple[dict[str, float] | None, float, bool]) -> bool:
        nonlocal best_overall_box, best_overall_score
        c_box, c_sc, c_pill = cand_tuple
        if c_box is not None and c_sc > best_overall_score:
            best_overall_box = c_box
            best_overall_score = c_sc
        return bool(c_box is not None and c_pill and c_sc >= 14.0)

    # Pass 1: Primary Tesseract pass (`2x` for dense options, `1x` for standard ROIs)
    scale_1 = 2 if dense_opt else 1
    ocr_roi_1 = (
        roi.resize((roi.width * scale_1, roi.height * scale_1), Image.Resampling.BILINEAR)
        if scale_1 > 1
        else roi
    )
    if _consider(_score_ocr_data(_run_ocr_dict(ocr_roi_1), float(scale_1))):
        return best_overall_box

    gray_1 = roi.convert("L")
    g1_hist = gray_1.histogram()
    g1_tot = max(1, roi.width * roi.height)
    roi_has_colored_or_dark_pill = (
        (sum(g1_hist[:195]) / float(g1_tot) >= 0.012)
        and (sum(g1_hist[185:]) / float(g1_tot) >= 0.001)
    )
    if best_overall_box is not None and not roi_has_colored_or_dark_pill:
        return best_overall_box

    # Pass 2: Evaluate `2x` Lanczos + `light_glyph_bin` / `white_glyph_bin` / dark-bg polarities and pick max score!
    scale_2 = 2 if (roi.height < 260 or dense_opt) else 1
    up_roi = (
        roi.resize((roi.width * scale_2, roi.height * scale_2), Image.Resampling.LANCZOS)
        if scale_2 > 1
        else roi
    )
    if best_overall_box is None and scale_2 > scale_1:
        if _consider(_score_ocr_data(_run_ocr_dict(up_roi, "--psm 6"), float(scale_2))):
            return best_overall_box

    gray_up = up_roi.convert("L")
    g_hist = gray_up.histogram()
    g_tot = max(1, gray_up.width * gray_up.height)
    mean_luma = sum(i * c for i, c in enumerate(g_hist)) / float(g_tot)

    core_luma = mean_luma
    if approx_box_01:
        cbx0 = max(0, int(round((approx_box_01["left"] * w - x0) * scale_2)))
        cby0 = max(0, int(round((approx_box_01["top"] * h - y0) * scale_2)))
        cbx1 = min(gray_up.width, max(cbx0 + 4, int(round((approx_box_01["right"] * w - x0) * scale_2))))
        cby1 = min(gray_up.height, max(cby0 + 4, int(round((approx_box_01["bottom"] * h - y0) * scale_2))))
        core_g = gray_up.crop((cbx0, cby0, cbx1, cby1))
        chist = core_g.histogram()
        ctot = max(1, core_g.width * core_g.height)
        core_luma = sum(i * c for i, c in enumerate(chist)) / float(ctot)

    # Light-on-dark / colored-pill glyph isolation (`gray - BoxBlur(13) >= 20` -> `0` black ink, `255` white elsewhere):
    # Turns white text on royal-blue (`Consent` `RGB(25,103,210)`), X-blue (`Post`), orange (`Checkout`), OR dark-mode
    # pills into crisp `0`-black ink on `255`-white paper WITHOUT turning white modal exteriors black!
    colored_or_dark_frac = sum(g_hist[:195]) / float(g_tot)
    light_ink_frac = sum(g_hist[185:]) / float(g_tot)
    if colored_or_dark_frac >= 0.012 and light_ink_frac >= 0.001:
        pos_contrast = ImageChops.subtract(gray_up, gray_up.filter(ImageFilter.BoxBlur(13)))
        light_glyph_bin = pos_contrast.point([0 if d >= 20 else 255 for d in range(256)])
        if _consider(_score_ocr_data(_run_ocr_dict(light_glyph_bin, "--psm 6"), float(scale_2))):
            return best_overall_box
        if best_overall_box is None and sum(g_hist[210:]) / float(g_tot) >= 0.001:
            white_glyph_bin = gray_up.point([0 if v >= 210 else 255 for v in range(256)])
            if _consider(_score_ocr_data(_run_ocr_dict(white_glyph_bin, "--psm 6"), float(scale_2))):
                return best_overall_box

    if best_overall_box is None and (mean_luma < 110.0 or core_luma < 110.0):
        inv_gray = ImageOps.autocontrast(ImageOps.invert(gray_up), cutoff=1)
        _consider(_score_ocr_data(_run_ocr_dict(inv_gray, "--psm 6"), float(scale_2)))
        if best_overall_box is not None:
            return best_overall_box

    if best_overall_box is None:
        r_ch, g_ch, b_ch = up_roi.split()
        min_rgb = ImageChops.darker(ImageChops.darker(r_ch, g_ch), b_ch)
        m_hist = min_rgb.histogram()
        dark_chroma_frac = sum(m_hist[:110]) / float(g_tot)
        bright_white_frac = sum(m_hist[215:]) / float(g_tot)
        if dark_chroma_frac >= 0.12 and bright_white_frac >= 0.008:
            inv_min_rgb = ImageOps.autocontrast(ImageOps.invert(min_rgb), cutoff=1)
            _consider(_score_ocr_data(_run_ocr_dict(inv_min_rgb, "--psm 6"), float(scale_2)))

    return best_overall_box


def local_ocr_snap(
    img: Image.Image,
    approx_box_01: dict[str, float] | None,
    target_desc: str,
    *,
    pad_x: int = 36,
    pad_y: int = 24,
    allow_widescreen_expand: bool = True,
    tombstones: TombstoneMemory | None = None,
    dhash_hex: str = "",
) -> dict[str, float] | None:
    """Zero-Token `<25ms` multi-scale, dark-mode, colored-pill & widescreen local ROI OCR snap."""
    if pytesseract is None or not target_desc:
        return None
    kw = extract_label_keywords(target_desc)
    if not kw:
        return None

    dense_opt = is_dense_option_target(target_desc)
    wants_btn = bool(_BUTTON_OR_LINK_HINT_RE.search(target_desc))
    dh = dhash_hex or (dhash_bytes(img) if tombstones is not None else "")

    tight_hit = _local_ocr_snap_window(
        img,
        approx_box_01,
        kw,
        dense_opt=dense_opt,
        wants_button_or_link=wants_btn,
        pad_x=pad_x,
        pad_y=pad_y,
        tombstones=tombstones,
        dhash_hex=dh,
    )
    if tight_hit is not None:
        return tight_hit

    # Widescreen (`>=1366px`) second-chance search window (`pad_x=0.14*W, pad_y=0.09*H`) when tight ROI misses
    w, h = img.size
    if allow_widescreen_expand and approx_box_01 is not None and w >= 1366 and not dense_opt:
        wide_px = int(round(w * 0.14))
        wide_py = int(round(h * 0.09))
        if wide_px > pad_x or wide_py > pad_y:
            return _local_ocr_snap_window(
                img,
                approx_box_01,
                kw,
                dense_opt=False,
                wants_button_or_link=wants_btn,
                pad_x=max(pad_x, wide_px),
                pad_y=max(pad_y, wide_py),
                tombstones=tombstones,
                dhash_hex=dh,
            )
    return None


def local_box_cache_key(img: Image.Image, target: str, approx_box_01: dict[str, float] | None,
                        window_title: str = "") -> str:
    """Perceptual dHash cache key over local target region (immune to clock ticks & unrelated animations)."""
    w, h = img.size
    if approx_box_01:
        x0 = max(0, int(approx_box_01["left"] * w) - 64)
        y0 = max(0, int(approx_box_01["top"] * h) - 64)
        x1 = min(w, int(approx_box_01["right"] * w) + 64)
        y1 = min(h, int(approx_box_01["bottom"] * h) + 64)
        dh = dhash_bytes(img, box=(x0, y0, x1, y1))
    else:
        dh = dhash_bytes(img)
    q_loc = (
        f"{int(round(approx_box_01['left'] * 20))},{int(round(approx_box_01['top'] * 20))}"
        if approx_box_01
        else "full"
    )
    norm_t = re.sub(r"\s+", " ", target.strip().lower())[:80]
    norm_w = (window_title or "").strip().lower()[:40]
    return f"dh:{dh}|{w}x{h}|{q_loc}|{norm_w}|{norm_t}"


def verify_result_evidence(
    result: Any,
    *,
    clipboard_history: list[str] | None = None,
    allowed_urls: list[str] | None = None,
    ocr_text: str = "",
) -> tuple[bool, str]:
    """Anti-hallucination evidence check for structured extraction results.

    Rejects `done` if `result` contains any `http(s)://` URL that never appeared in X11 clipboard
    captures, known navigation URLs, or visible screen OCR text.
    """
    if result is None:
        return True, "no structured result payload"
    raw = str(result)
    urls = _URL_RE.findall(raw)
    if not urls:
        return True, "no URL claims requiring provenance"

    evidence_pool = "\n".join([
        *(clipboard_history or []),
        *(allowed_urls or []),
        ocr_text or "",
    ])
    missing: list[str] = []
    for u in urls:
        clean_u = u.rstrip(".,;\"'")
        if clean_u not in evidence_pool:
            missing.append(clean_u)
    if missing:
        return (
            False,
            f"Unverified/hallucinated URL(s) {missing[:2]} not found in X11 clipboard or screen OCR. "
            "Click Share -> Copy Link or press ctrl+l then ctrl+c to capture the real URL into clipboard first.",
        )
    return True, "all URLs verified against clipboard/OCR evidence"


def _attach_grounding_geometry(
    res: dict[str, Any],
    pil_img: Image.Image,
    *,
    is_text_input: bool,
    tombstones: TombstoneMemory | None,
    dhash_hex: str,
) -> dict[str, Any]:
    w, h = pil_img.size
    box = normalize_box_01(res.get("box")) or {"left": 0.45, "top": 0.45, "right": 0.55, "bottom": 0.55}
    repelled = False

    if tombstones is not None and dhash_hex:
        cx_01 = (box["left"] + box["right"]) * 0.5
        cy_01 = (box["top"] + box["bottom"]) * 0.5
        if tombstones.is_tombstoned(dhash_hex, cx_01, cy_01):
            sub = tombstones.repel_subbox(dhash_hex, box)
            if sub is not None:
                box = sub
                repelled = True

    out = dict(res)
    out["box"] = box
    if "x" in out and "y" in out and not repelled:
        px = float(out["x"])
        py = float(out["y"])
    else:
        px = round(((box["left"] + box["right"]) * 0.5) * w, 1)
        py = round(((box["top"] + box["bottom"]) * 0.5) * h, 1)
        out["x"] = px
        out["y"] = py
    out["point_01"] = (round(px / max(1, w), 4), round(py / max(1, h), 4))
    out["tombstone_repelled"] = bool(out.get("tombstone_repelled", False) or repelled)
    if is_text_input:
        out["input_core_box"] = refine_text_input_box(pil_img, box)
    return out


class DeepSeekGrounder:
    """Default pure-DeepSeek + 0-GPU CPU Sniper visual grounder & verifier (with optional `SpecialistGrounder` MoG tier)."""

    name = "deepseek"

    def __init__(
        self,
        planner: Any,
        *,
        small_icon_px: int = 28,
        specialist: SpecialistGrounder | None = None,
        tombstones: TombstoneMemory | None = None,
    ):
        self.planner = planner
        self.small_icon_px = small_icon_px
        self.specialist = specialist
        self.tombstones = tombstones
        self.usage = {
            "crop_zoom_calls": 0,
            "local_ocr_hits": 0,
            "local_icon_hits": 0,
            "specialist_hits": 0,
            "approx_direct_hits": 0,
            "tombstone_rejections": 0,
            "verify_calls": 0,
        }

    def ground(
        self,
        img: Image.Image | bytes,
        target: str,
        *,
        approx_box: dict | list | tuple | None = None,
        cached_box: dict | None = None,
        tombstones: TombstoneMemory | None = None,
        dhash_hex: str | None = None,
        retry_mode: bool = False,
        is_text_input: bool = False,
    ) -> dict[str, Any]:
        """Execute Mixture-of-Grounding (`MoG`) Cascade: Tombstone -> 0-Token OCR/Icon -> Specialist -> DeepSeek Crop-Zoom."""
        pil_img = Image.open(io.BytesIO(img)) if isinstance(img, (bytes, bytearray)) else img
        active_tombs = tombstones if tombstones is not None else self.tombstones
        dh = dhash_hex or (dhash_bytes(pil_img) if active_tombs is not None else "")

        # Step 0: Check `TombstoneMemory` against any `dhash_box_cache` candidate!
        if cached_box and not retry_mode:
            c_norm = normalize_box_01(cached_box.get("box") if "box" in cached_box else cached_box)
            if c_norm is not None:
                if active_tombs is not None and active_tombs.overlaps_box(dh, c_norm):
                    self.usage["tombstone_rejections"] += 1
                    retry_mode = True
                else:
                    return _attach_grounding_geometry(
                        {
                            "box": c_norm,
                            "confidence": float(cached_box.get("confidence", 0.90)) if isinstance(cached_box, dict) else 0.90,
                            "source": "dhash_box_cache",
                        },
                        pil_img,
                        is_text_input=is_text_input,
                        tombstones=active_tombs,
                        dhash_hex=dh,
                    )

        return self.locate_target(
            pil_img,
            target,
            approx_box=approx_box,
            retry_mode=retry_mode,
            is_text_input=is_text_input,
            tombstones=active_tombs,
            dhash_hex=dh,
        )

    def locate_target(
        self,
        img: Image.Image | bytes,
        target: str,
        *,
        approx_box: dict | list | tuple | None = None,
        retry_mode: bool = False,
        is_text_input: bool = False,
        tombstones: TombstoneMemory | None = None,
        dhash_hex: str | None = None,
    ) -> dict[str, Any]:
        pil_img = Image.open(io.BytesIO(img)) if isinstance(img, (bytes, bytearray)) else img
        w, h = pil_img.size
        norm_approx = normalize_box_01(approx_box)
        active_tombs = tombstones if tombstones is not None else self.tombstones
        dh = dhash_hex or (dhash_bytes(pil_img) if active_tombs is not None else "")

        # Step 1 (ONLY when `is_text_input=False` per `AGENTS.md` #10):
        #   1a. 0-Token multi-scale dark-mode, colored-pill & widescreen `local_ocr_snap` (remains active on
        #       `retry_mode` whenever `TombstoneMemory` is active to filter out any previously dead coordinate!)
        #   1b. 0-Token `local_icon_snap` for unmistakable single micro-icon islands
        if not is_text_input and (not retry_mode or active_tombs is not None):
            dense_opt = is_dense_option_target(target)
            snapped = local_ocr_snap(
                pil_img,
                norm_approx,
                target,
                pad_x=(28 if dense_opt else (56 if retry_mode else 36)),
                pad_y=(44 if dense_opt else (40 if retry_mode else 24)),
                tombstones=active_tombs,
                dhash_hex=dh,
            )
            if snapped and not (active_tombs is not None and active_tombs.overlaps_box(dh, snapped)):
                self.usage["local_ocr_hits"] += 1
                return _attach_grounding_geometry(
                    {"box": snapped, "confidence": 0.92, "source": "local_ocr_snap"},
                    pil_img,
                    is_text_input=False,
                    tombstones=active_tombs,
                    dhash_hex=dh,
                )

            if not retry_mode:
                icon_snapped = local_icon_snap(pil_img, norm_approx, target)
                if icon_snapped and not (active_tombs is not None and active_tombs.overlaps_box(dh, icon_snapped)):
                    self.usage["local_icon_hits"] += 1
                    return _attach_grounding_geometry(
                        {"box": icon_snapped, "confidence": 0.91, "source": "local_icon_snap"},
                        pil_img,
                        is_text_input=False,
                        tombstones=active_tombs,
                        dhash_hex=dh,
                    )

        # Step 2: Optional Pluggable `SpecialistGrounder` (`UI-TARS-1.5` / `Qwen-VL` / `GTA1`)
        if self.specialist is not None:
            spec_res = self.specialist.locate_target(
                pil_img,
                target,
                approx_box=norm_approx,
                retry_mode=retry_mode,
                is_text_input=is_text_input,
            )
            if spec_res and spec_res.get("box"):
                pt_01 = spec_res.get("point_01") or (
                    (spec_res["box"]["left"] + spec_res["box"]["right"]) * 0.5,
                    (spec_res["box"]["top"] + spec_res["box"]["bottom"]) * 0.5,
                )
                if not (active_tombs is not None and active_tombs.is_tombstoned(dh, pt_01[0], pt_01[1])):
                    self.usage["specialist_hits"] += 1
                    return _attach_grounding_geometry(
                        spec_res,
                        pil_img,
                        is_text_input=is_text_input,
                        tombstones=active_tombs,
                        dhash_hex=dh,
                    )
                self.usage["tombstone_rejections"] += 1

        # Pre-check salient UI controls when target mentions an icon/toolbar so multi-icon bars enter 3x Crop-and-Zoom
        salient_cands: list[dict[str, Any]] = []
        if not is_text_input and norm_approx is not None and _GENERIC_ICON_HINT_RE.search(target or ""):
            salient_cands = detect_salient_ui_controls_in_roi(
                pil_img, norm_approx, target_desc=target, pad_px=72, max_candidates=8
            )

        # Determine whether Reticle / Crop-and-Zoom refinement is needed.
        # On Hi-DPI viewports (`w >= 1500`), only escalate small/narrow targets (`min(bw_px, bh_px) < 36`
        # or `bw_px < 56` or `bh_px < 26`) rather than forcing `locate_in_crop` on every wide button/field!
        bw_px = (norm_approx["right"] - norm_approx["left"]) * w if norm_approx is not None else 0.0
        bh_px = (norm_approx["bottom"] - norm_approx["top"]) * h if norm_approx is not None else 0.0
        hi_dpi_reticle = bool(
            w >= 1500
            and hasattr(self.planner, "locate_in_crop")
            and norm_approx is not None
            and (min(bw_px, bh_px) < 36.0 or bw_px < 56.0 or bh_px < 26.0)
        )
        approx_tombstoned = bool(
            norm_approx is not None and active_tombs is not None and active_tombs.overlaps_box(dh, norm_approx)
        )
        need_zoom = retry_mode or (norm_approx is None) or hi_dpi_reticle or (len(salient_cands) >= 2)
        if approx_tombstoned:
            # If the box is roomy enough to repel cleanly inside `norm_approx` without LLM call and `locate_in_crop` isn't forced:
            repelled_sub = active_tombs.repel_subbox(dh, norm_approx) if (active_tombs and not retry_mode) else None
            if repelled_sub is not None and not hi_dpi_reticle and hasattr(self.planner, "locate_in_crop") is False:
                return _attach_grounding_geometry(
                    {"box": repelled_sub, "confidence": 0.84, "source": "tombstone_repelled", "tombstone_repelled": True},
                    pil_img,
                    is_text_input=is_text_input,
                    tombstones=active_tombs,
                    dhash_hex=dh,
                )
            need_zoom = True

        is_borderless_composer = bool(
            is_text_input
            and norm_approx is not None
            and is_borderless_social_composer_hint(target)
            and bw_px >= 120.0
            and bh_px >= 22.0
        )
        borderless_input_miss = bool(
            is_text_input
            and norm_approx is not None
            and hasattr(self.planner, "locate_in_crop")
            and not is_borderless_composer
            and _is_borderless_nonblank_input_roi(pil_img, norm_approx)
        )
        if norm_approx is not None and not need_zoom:
            if (
                borderless_input_miss
                or min(bw_px, bh_px) <= self.small_icon_px
                or (is_dense_option_target(target) and bh_px <= 38.0)
            ):
                need_zoom = True

        if norm_approx is not None and not need_zoom:
            self.usage["approx_direct_hits"] += 1
            return _attach_grounding_geometry(
                {"box": norm_approx, "confidence": 0.85, "source": "planner_approx_box"},
                pil_img,
                is_text_input=is_text_input,
                tombstones=active_tombs,
                dhash_hex=dh,
            )

        # Coarse locate when `approx_box` is missing
        if norm_approx is None and hasattr(self.planner, "locate"):
            jpeg = prepare_planner_jpeg(pil_img, max_width=1024, quality=78)
            try:
                loc = self.planner.locate(jpeg, target, screen_size=(w, h))
            except TypeError:
                loc = self.planner.locate(jpeg, target)
            if loc and "x" in loc and "y" in loc:
                cx = max(0.0, min(1.0, float(loc["x"]) / max(1, w)))
                cy = max(0.0, min(1.0, float(loc["y"]) / max(1, h)))
                norm_approx = normalize_box_01({
                    "left": cx - 0.03, "right": cx + 0.03,
                    "top": cy - 0.03, "bottom": cy + 0.03,
                })
                if not retry_mode and not (active_tombs is not None and active_tombs.is_tombstoned(dh, cx, cy)):
                    return _attach_grounding_geometry(
                        {"box": norm_approx, "confidence": 0.80, "source": "deepseek_locate"},
                        pil_img,
                        is_text_input=is_text_input,
                        tombstones=active_tombs,
                        dhash_hex=dh,
                    )

        # Step 4: Pure-Blood DeepSeek Sniper `Crop-and-Zoom` (`3x` reticle + `[1]..[K]` anchors + red `✕` tombstones).
        # Always use crisp `3x render_crop_zoom_grid` (`pad_px=140` on `retry_mode`/Hi-DPI) whenever `norm_approx`
        # is available so downscaled `1x` fullscreen reticle never introduces 50px vertical quantization drift!
        if norm_approx is not None and hasattr(self.planner, "locate_in_crop"):
            if not is_text_input and not salient_cands:
                salient_cands = detect_salient_ui_controls_in_roi(
                    pil_img, norm_approx, target_desc=target, pad_px=80, max_candidates=8
                )
            multi_cands = salient_cands if len(salient_cands) >= 2 else None
            eff_pad = 140 if (retry_mode or hi_dpi_reticle or borderless_input_miss) else 110
            crop_jpeg, bounds = render_crop_zoom_grid(
                pil_img,
                norm_approx,
                zoom=3,
                pad_px=eff_pad,
                candidates=multi_cands,
                tombstones=active_tombs,
                dhash_hex=dh,
            )
            zoom_src = "deepseek_crop_zoom"
            crop_tombs = active_tombs.tombstones_in_crop(dh, bounds, (w, h)) if active_tombs is not None else []

            query_target = (
                f"{target} (click the editable text/value line inside the lower half of the input box, BELOW any floating label)"
                if is_text_input
                else target
            )
            if multi_cands:
                x0_b, y0_b, x1_b, y1_b = bounds
                cw_b = max(1, x1_b - x0_b)
                ch_b = max(1, y1_b - y0_b)
                anchor_tags: list[str] = []
                for mc in multi_cands:
                    mcx, mcy = mc["center_px"]
                    if x0_b <= mcx <= x1_b and y0_b <= mcy <= y1_b:
                        mgx = round((mcx - x0_b) / float(cw_b) * 100.0, 1)
                        mgy = round((mcy - y0_b) / float(ch_b) * 100.0, 1)
                        anchor_tags.append(f"[{mc['index']}]=({mgx},{mgy})")
                if anchor_tags:
                    query_target = f"{query_target} (Numbered icon centers on 0..100 grid: {', '.join(anchor_tags)})"
            if crop_tombs:
                dead_tags = ", ".join(f"({t['gx']:.0f},{t['gy']:.0f})" for t in crop_tombs[:4])
                query_target = f"{query_target} (AVOID red ✕ dead points at {dead_tags})"

            self.usage["crop_zoom_calls"] += 1
            grid_pt = self.planner.locate_in_crop(crop_jpeg, query_target)
            if grid_pt and "gx" in grid_pt and "gy" in grid_pt:
                px, py = map_crop_point_to_screen(grid_pt["gx"], grid_pt["gy"], bounds, w, h)
                # Snap cleanly to detected micro-icon centroid when VLM aimed at one of `[1]..[K]`
                if multi_cands:
                    best_d = 999.0
                    snap_c: dict[str, Any] | None = None
                    for mc in multi_cands:
                        mcx, mcy = mc["center_px"]
                        if active_tombs is not None and active_tombs.is_tombstoned(dh, mcx / w, mcy / h):
                            continue
                        d_px = math.hypot(px - mcx, py - mcy)
                        if d_px <= max(14.0, max(mc["size_px"]) * 0.65) and d_px < best_d:
                            best_d = d_px
                            snap_c = mc
                    if snap_c is not None:
                        px, py = snap_c["center_px"]

                dense_opt = is_dense_option_target(target)
                half_x = max(6.0, (norm_approx["right"] - norm_approx["left"]) * w * (0.22 if dense_opt else 0.35))
                half_y = (
                    min(5.0, max(3.0, (norm_approx["bottom"] - norm_approx["top"]) * h * 0.20))
                    if dense_opt
                    else max(6.0, (norm_approx["bottom"] - norm_approx["top"]) * h * 0.35)
                )
                refined = normalize_box_01({
                    "left": (px - half_x) / w, "right": (px + half_x) / w,
                    "top": (py - half_y) / h, "bottom": (py + half_y) / h,
                })
                return _attach_grounding_geometry(
                    {
                        "box": refined,
                        "confidence": 0.94,
                        "source": zoom_src,
                        "x": round(px, 1),
                        "y": round(py, 1),
                    },
                    pil_img,
                    is_text_input=is_text_input,
                    tombstones=active_tombs,
                    dhash_hex=dh,
                )

        if norm_approx is not None and active_tombs is not None:
            repelled_fb = active_tombs.repel_subbox(dh, norm_approx)
            if repelled_fb is not None:
                return _attach_grounding_geometry(
                    {"box": repelled_fb, "confidence": 0.72, "source": "tombstone_repelled", "tombstone_repelled": True},
                    pil_img,
                    is_text_input=is_text_input,
                    tombstones=active_tombs,
                    dhash_hex=dh,
                )

        fallback = norm_approx or {"left": 0.45, "top": 0.45, "right": 0.55, "bottom": 0.55}
        return _attach_grounding_geometry(
            {"box": fallback, "confidence": 0.55, "source": "fallback"},
            pil_img,
            is_text_input=is_text_input,
            tombstones=active_tombs,
            dhash_hex=dh,
        )

    def verify_done(
        self,
        img: Image.Image,
        goal: str,
        *,
        result: Any = None,
        clipboard_history: list[str] | None = None,
        allowed_urls: list[str] | None = None,
        ocr_runner: Callable[[bytes], str] | None = None,
        min_confidence: float = 0.78,
    ) -> tuple[bool, float, str]:
        ocr_text = ""
        if result is not None and _URL_RE.findall(str(result)) and ocr_runner is not None:
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=80)
            ocr_text = ocr_runner(buf.getvalue()) or ""

        ev_ok, ev_reason = verify_result_evidence(
            result,
            clipboard_history=clipboard_history,
            allowed_urls=allowed_urls,
            ocr_text=ocr_text,
        )
        if not ev_ok:
            return False, 0.0, ev_reason

        if hasattr(self.planner, "verify_goal"):
            self.usage["verify_calls"] += 1
            jpeg = prepare_planner_jpeg(img, max_width=1024, quality=78)
            verdict = self.planner.verify_goal(goal, jpeg, result=result)
            score = float(verdict.get("confidence", 0.85 if verdict.get("done") else 0.2))
            return bool(verdict.get("done")) and score >= float(min_confidence), score, str(verdict.get("reason", ""))
        return True, max(0.85, float(min_confidence)), "verified"


class DecisionGrounder:
    """Optional pluggable DecisionProvider adapter (`Gemini Decision 2` or `TypeSafe JEV`) with full MoG & fallback."""

    def __init__(
        self,
        decision: Any,
        fallback: DeepSeekGrounder,
        *,
        small_icon_px: int = 28,
        specialist: SpecialistGrounder | None = None,
        tombstones: TombstoneMemory | None = None,
    ):
        self.jev = decision  # Backward-compatible attribute alias
        self.decision = decision
        self.fallback = fallback
        self.small_icon_px = small_icon_px
        self.specialist = specialist if specialist is not None else getattr(fallback, "specialist", None)
        self.tombstones = tombstones if tombstones is not None else getattr(fallback, "tombstones", None)
        self.name = getattr(decision, "provider_name", "jev")

    @property
    def usage(self) -> dict:
        return dict(getattr(self.decision, "usage", {}))

    def ground(
        self,
        img: Image.Image | bytes,
        target: str,
        *,
        approx_box: dict | list | tuple | None = None,
        cached_box: dict | None = None,
        tombstones: TombstoneMemory | None = None,
        dhash_hex: str | None = None,
        retry_mode: bool = False,
        is_text_input: bool = False,
    ) -> dict[str, Any]:
        pil_img = Image.open(io.BytesIO(img)) if isinstance(img, (bytes, bytearray)) else img
        active_tombs = tombstones if tombstones is not None else self.tombstones
        dh = dhash_hex or (dhash_bytes(pil_img) if active_tombs is not None else "")

        if cached_box and not retry_mode:
            c_norm = normalize_box_01(cached_box.get("box") if "box" in cached_box else cached_box)
            if c_norm is not None:
                if active_tombs is not None and active_tombs.overlaps_box(dh, c_norm):
                    self.fallback.usage["tombstone_rejections"] += 1
                    retry_mode = True
                else:
                    return _attach_grounding_geometry(
                        {
                            "box": c_norm,
                            "confidence": float(cached_box.get("confidence", 0.90)) if isinstance(cached_box, dict) else 0.90,
                            "source": "dhash_box_cache",
                        },
                        pil_img,
                        is_text_input=is_text_input,
                        tombstones=active_tombs,
                        dhash_hex=dh,
                    )

        return self.locate_target(
            pil_img,
            target,
            approx_box=approx_box,
            retry_mode=retry_mode,
            is_text_input=is_text_input,
            tombstones=active_tombs,
            dhash_hex=dh,
        )

    def locate_target(
        self,
        img: Image.Image | bytes,
        target: str,
        *,
        approx_box: dict | list | tuple | None = None,
        retry_mode: bool = False,
        is_text_input: bool = False,
        tombstones: TombstoneMemory | None = None,
        dhash_hex: str | None = None,
    ) -> dict[str, Any]:
        pil_img = Image.open(io.BytesIO(img)) if isinstance(img, (bytes, bytearray)) else img
        w, h = pil_img.size
        norm_approx = normalize_box_01(approx_box)
        active_tombs = tombstones if tombstones is not None else self.tombstones
        dh = dhash_hex or (dhash_bytes(pil_img) if active_tombs is not None else "")

        # Step 1: 0-Token local OCR / single micro-icon snap (`is_text_input=False`)
        if not is_text_input and (not retry_mode or active_tombs is not None):
            snapped = local_ocr_snap(pil_img, norm_approx, target, tombstones=active_tombs, dhash_hex=dh)
            if snapped and not (active_tombs is not None and active_tombs.overlaps_box(dh, snapped)):
                self.fallback.usage["local_ocr_hits"] += 1
                return _attach_grounding_geometry(
                    {"box": snapped, "confidence": 0.92, "source": "local_ocr_snap"},
                    pil_img,
                    is_text_input=False,
                    tombstones=active_tombs,
                    dhash_hex=dh,
                )
            if not retry_mode:
                icon_snapped = local_icon_snap(pil_img, norm_approx, target)
                if icon_snapped and not (active_tombs is not None and active_tombs.overlaps_box(dh, icon_snapped)):
                    self.fallback.usage["local_icon_hits"] += 1
                    return _attach_grounding_geometry(
                        {"box": icon_snapped, "confidence": 0.91, "source": "local_icon_snap"},
                        pil_img,
                        is_text_input=False,
                        tombstones=active_tombs,
                        dhash_hex=dh,
                    )

        # Step 2: Optional `SpecialistGrounder` if configured alongside DecisionProvider
        if self.specialist is not None:
            spec_res = self.specialist.locate_target(
                pil_img, target, approx_box=norm_approx, retry_mode=retry_mode, is_text_input=is_text_input
            )
            if spec_res and spec_res.get("box"):
                pt_01 = spec_res.get("point_01") or (
                    (spec_res["box"]["left"] + spec_res["box"]["right"]) * 0.5,
                    (spec_res["box"]["top"] + spec_res["box"]["bottom"]) * 0.5,
                )
                if not (active_tombs is not None and active_tombs.is_tombstoned(dh, pt_01[0], pt_01[1])):
                    self.fallback.usage["specialist_hits"] += 1
                    return _attach_grounding_geometry(
                        spec_res,
                        pil_img,
                        is_text_input=is_text_input,
                        tombstones=active_tombs,
                        dhash_hex=dh,
                    )

        # Step 3A: `Gemini Decision 2` dual-axis `choice` reticle grounding (~123ms, 0 output tokens)
        if hasattr(self.decision, "locate_in_reticle_crop"):
            salient_cands: list[dict[str, Any]] = []
            if not is_text_input and norm_approx is not None and _GENERIC_ICON_HINT_RE.search(target or ""):
                salient_cands = detect_salient_ui_controls_in_roi(
                    pil_img, norm_approx, target_desc=target, pad_px=72, max_candidates=8
                )
            multi_cands = salient_cands if len(salient_cands) >= 2 else None
            hi_dpi_reticle = bool(w >= 1500)
            bw_px_dg = (norm_approx["right"] - norm_approx["left"]) * w if norm_approx is not None else 0.0
            bh_px_dg = (norm_approx["bottom"] - norm_approx["top"]) * h if norm_approx is not None else 0.0
            is_borderless_composer_dg = bool(
                is_text_input
                and norm_approx is not None
                and is_borderless_social_composer_hint(target)
                and bw_px_dg >= 120.0
                and bh_px_dg >= 22.0
            )
            borderless_in_dg = bool(
                is_text_input
                and norm_approx is not None
                and not is_borderless_composer_dg
                and _is_borderless_nonblank_input_roi(pil_img, norm_approx)
            )

            if (
                norm_approx is not None
                and not retry_mode
                and not hi_dpi_reticle
                and not borderless_in_dg
                and multi_cands is None
                and not (active_tombs and active_tombs.overlaps_box(dh, norm_approx))
            ):
                bw_px = (norm_approx["right"] - norm_approx["left"]) * w
                bh_px = (norm_approx["bottom"] - norm_approx["top"]) * h
                if (
                    min(bw_px, bh_px) > self.small_icon_px
                    and not (is_dense_option_target(target) and bh_px <= 38.0)
                ):
                    self.fallback.usage["approx_direct_hits"] += 1
                    return _attach_grounding_geometry(
                        {"box": norm_approx, "confidence": 0.85, "source": "planner_approx_box"},
                        pil_img,
                        is_text_input=is_text_input,
                        tombstones=active_tombs,
                        dhash_hex=dh,
                    )

            try:
                if norm_approx is not None:
                    if not is_text_input and not salient_cands:
                        salient_cands = detect_salient_ui_controls_in_roi(
                            pil_img, norm_approx, target_desc=target, pad_px=80, max_candidates=8
                        )
                        multi_cands = salient_cands if len(salient_cands) >= 2 else None
                    eff_pad = 140 if (retry_mode or hi_dpi_reticle or borderless_in_dg) else 110
                    crop_jpeg, bounds = render_crop_zoom_grid(
                        pil_img,
                        norm_approx,
                        zoom=3,
                        pad_px=eff_pad,
                        candidates=multi_cands,
                        tombstones=active_tombs,
                        dhash_hex=dh,
                    )
                    query_target = target
                    if multi_cands:
                        x0_b, y0_b, x1_b, y1_b = bounds
                        cw_b = max(1, x1_b - x0_b)
                        ch_b = max(1, y1_b - y0_b)
                        anchor_tags = [
                            f"[{mc['index']}]=({round((mc['center_px'][0] - x0_b) / float(cw_b) * 100.0, 1)},{round((mc['center_px'][1] - y0_b) / float(ch_b) * 100.0, 1)})"
                            for mc in multi_cands
                            if x0_b <= mc["center_px"][0] <= x1_b and y0_b <= mc["center_px"][1] <= y1_b
                        ]
                        if anchor_tags:
                            query_target = f"{query_target} (Numbered icon centers on 0..100 grid: {', '.join(anchor_tags)})"
                    grid_pt = self.decision.locate_in_reticle_crop(crop_jpeg, query_target)
                    if grid_pt and float(grid_pt.get("confidence", 0.0)) >= 0.55:
                        px, py = map_crop_point_to_screen(grid_pt["gx"], grid_pt["gy"], bounds, w, h)
                        if multi_cands:
                            best_d = 999.0
                            snap_c: dict[str, Any] | None = None
                            for mc in multi_cands:
                                mcx, mcy = mc["center_px"]
                                if active_tombs is not None and active_tombs.is_tombstoned(dh, mcx / w, mcy / h):
                                    continue
                                d_px = math.hypot(px - mcx, py - mcy)
                                if d_px <= max(14.0, max(mc["size_px"]) * 0.65) and d_px < best_d:
                                    best_d = d_px
                                    snap_c = mc
                            if snap_c is not None:
                                px, py = snap_c["center_px"]
                        if not (active_tombs is not None and active_tombs.is_tombstoned(dh, px / w, py / h)):
                            half_x = min(22.0, max(6.0, (norm_approx["right"] - norm_approx["left"]) * w * 0.35))
                            half_y = min(22.0, max(6.0, (norm_approx["bottom"] - norm_approx["top"]) * h * 0.35))
                            refined = normalize_box_01({
                                "left": (px - half_x) / w, "right": (px + half_x) / w,
                                "top": (py - half_y) / h, "bottom": (py + half_y) / h,
                            })
                            return _attach_grounding_geometry(
                                {
                                    "box": refined,
                                    "confidence": float(grid_pt["confidence"]),
                                    "source": "decision_crop_zoom",
                                    "x": round(px, 1),
                                    "y": round(py, 1),
                                },
                                pil_img,
                                is_text_input=is_text_input,
                                tombstones=active_tombs,
                                dhash_hex=dh,
                            )
                elif hasattr(self.decision, "box"):
                    jpeg = prepare_planner_jpeg(pil_img, max_width=1024, quality=80)
                    ans = self.decision.box(jpeg, target)
                    b = normalize_box_01(ans.get("box"))
                    conf = float(ans.get("confidence", 0.0))
                    if b and conf >= 0.60 and not (active_tombs and active_tombs.overlaps_box(dh, b)):
                        return _attach_grounding_geometry(
                            {"box": b, "confidence": conf, "source": "decision_reticle_box"},
                            pil_img,
                            is_text_input=is_text_input,
                            tombstones=active_tombs,
                            dhash_hex=dh,
                        )
            except Exception:  # noqa: BLE001
                pass
            return self.fallback.locate_target(
                pil_img,
                target,
                approx_box=approx_box,
                retry_mode=retry_mode,
                is_text_input=is_text_input,
                tombstones=active_tombs,
                dhash_hex=dh,
            )

        # Step 3B: Legacy `TypeSafe JEV` native `.box()` grounding
        buf = io.BytesIO()
        sw = min(1024, pil_img.width)
        sc = sw / float(pil_img.width)
        scaled = pil_img.resize((sw, max(1, int(pil_img.height * sc))), Image.Resampling.BILINEAR)
        scaled.save(buf, format="PNG", compress_level=1)
        try:
            ans = self.decision.box(buf.getvalue(), target)
            b = normalize_box_01(ans.get("box"))
            conf = float(ans.get("confidence", 0.0))
            if b and conf >= 0.65 and not (active_tombs and active_tombs.overlaps_box(dh, b)):
                return _attach_grounding_geometry(
                    {"box": b, "confidence": conf, "source": "jev"},
                    pil_img,
                    is_text_input=is_text_input,
                    tombstones=active_tombs,
                    dhash_hex=dh,
                )
        except Exception:  # noqa: BLE001
            pass
        return self.fallback.locate_target(
            pil_img,
            target,
            approx_box=approx_box,
            retry_mode=retry_mode,
            is_text_input=is_text_input,
            tombstones=active_tombs,
            dhash_hex=dh,
        )

    def verify_done(
        self,
        img: Image.Image,
        goal: str,
        *,
        result: Any = None,
        clipboard_history: list[str] | None = None,
        allowed_urls: list[str] | None = None,
        ocr_runner: Callable[[bytes], str] | None = None,
        min_confidence: float = 0.78,
    ) -> tuple[bool, float, str]:
        ocr_text = ""
        if result is not None and _URL_RE.findall(str(result)) and ocr_runner is not None:
            buf_ocr = io.BytesIO()
            img.save(buf_ocr, format="JPEG", quality=80)
            ocr_text = ocr_runner(buf_ocr.getvalue()) or ""

        ev_ok, ev_reason = verify_result_evidence(
            result,
            clipboard_history=clipboard_history,
            allowed_urls=allowed_urls,
            ocr_text=ocr_text,
        )
        if not ev_ok:
            return False, 0.0, ev_reason

        cutoff = float(min_confidence)
        try:
            if hasattr(self.decision, "inspect_screen"):
                jpeg = prepare_planner_jpeg(img, max_width=1024, quality=80)
                triage = self.decision.inspect_screen(
                    jpeg, goal=goal, check_done=True, proposed_result=result
                )
                st_choice = str((triage.get("state") or {}).get("choice") or "normal")
                st_conf = float((triage.get("state") or {}).get("confidence") or 0.0)
                if st_choice in ("captcha_or_login", "error") and st_conf >= 0.72:
                    return False, round(1.0 - st_conf, 4), f"decision_blocked:{st_choice}"
                p_done = float(triage.get("goal_done_prob", 0.0))
                return p_done >= cutoff, p_done, f"decision_inspect:{p_done:.3f}"

            buf = io.BytesIO()
            img.save(buf, format="PNG", compress_level=1)
            p = float(self.decision.noul(buf.getvalue(), f"The screenshot shows the task is complete: {goal}"))
            return p >= cutoff, p, "jev_noul"
        except Exception:  # noqa: BLE001
            return self.fallback.verify_done(
                img, goal, result=result, clipboard_history=clipboard_history,
                allowed_urls=allowed_urls, ocr_runner=ocr_runner, min_confidence=cutoff,
            )


# Backward-compatible class alias
JevGrounder = DecisionGrounder


def ground(
    grounder_or_planner: Any,
    img: Image.Image | bytes,
    target: str,
    *,
    approx_box: dict | list | tuple | None = None,
    cached_box: dict | None = None,
    tombstones: TombstoneMemory | None = None,
    dhash_hex: str | None = None,
    retry_mode: bool = False,
    is_text_input: bool = False,
) -> dict[str, Any]:
    """Top-level Mixture-of-Grounding (`MoG`) dispatcher accepting either a `Grounder` or raw `planner`."""
    if hasattr(grounder_or_planner, "ground"):
        return grounder_or_planner.ground(
            img,
            target,
            approx_box=approx_box,
            cached_box=cached_box,
            tombstones=tombstones,
            dhash_hex=dhash_hex,
            retry_mode=retry_mode,
            is_text_input=is_text_input,
        )
    g = create_grounder(grounder_or_planner, tombstones=tombstones)
    return g.ground(
        img,
        target,
        approx_box=approx_box,
        cached_box=cached_box,
        tombstones=tombstones,
        dhash_hex=dhash_hex,
        retry_mode=retry_mode,
        is_text_input=is_text_input,
    )


def create_grounder(
    planner: Any,
    jev: Any = None,
    *,
    prefer_jev: bool = False,
    specialist: SpecialistGrounder | None = None,
    tombstones: TombstoneMemory | None = None,
):
    """Factory: defaults to standalone `DeepSeekGrounder` (+ auto-loaded `SpecialistGrounder` when `SKY_GROUNDER_PROVIDER` != `none`)."""
    spec = specialist if specialist is not None else create_specialist_grounder()
    ds_grounder = DeepSeekGrounder(planner, specialist=spec, tombstones=tombstones)
    if jev is not None:
        return DecisionGrounder(jev, ds_grounder, specialist=spec, tombstones=tombstones)
    if prefer_jev:
        from .decision import create_decision_provider

        prov = create_decision_provider()
        if prov is not None:
            return DecisionGrounder(prov, ds_grounder, specialist=spec, tombstones=tombstones)
        if os.environ.get("TYPESAFE_API_KEY"):
            try:
                from .jev import Jev

                return DecisionGrounder(Jev(), ds_grounder, specialist=spec, tombstones=tombstones)
            except Exception:  # noqa: BLE001
                pass
    return ds_grounder


__all__ = [
    "DecisionGrounder",
    "DeepSeekGrounder",
    "JevGrounder",
    "SpecialistGrounder",
    "TombstoneMemory",
    "check_destructive_click_veto",
    "create_grounder",
    "create_specialist_grounder",
    "detect_salient_ui_controls_in_roi",
    "extract_label_keywords",
    "get_tesseract_lang",
    "ground",
    "has_input_box_border",
    "is_dense_option_target",
    "local_box_cache_key",
    "local_icon_snap",
    "local_ocr_snap",
    "map_crop_point_to_screen",
    "normalize_box_01",
    "parse_specialist_grounder_output",
    "probe_ibeam_input_focus",
    "refine_text_input_box",
    "render_crop_zoom_grid",
    "smart_resize_dimensions",
    "smart_resize_wh",
    "tighten_dense_option_box",
    "tighten_text_input_box",
    "validate_grounder_endpoint_url",
    "verify_result_evidence",
]
