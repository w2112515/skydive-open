"""Unified visual Grounder & Verifier layer: pure-DeepSeek Crop-and-Zoom + anti-hallucination evidence check.

Works 100% standalone with only `DEEPSEEK_API_KEY`. TypeSafe JEV is strictly an optional plugin.
"""
from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
import time
from typing import Any, Callable

from PIL import Image, ImageDraw

from .pixels import dhash_bytes, prepare_planner_jpeg

try:
    import pytesseract
except Exception:  # pragma: no cover
    pytesseract = None

_URL_RE = re.compile(r"https?://[^\s\"'<>)\]]+")
_CACHED_TESS_LANG: str | None = None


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
            cy_new = max(bh * 0.5, min(1.0 - bh * 0.5, cand_y / float(h)))
            shifted = normalize_box_01({
                "left": float(norm["left"]),
                "right": float(norm["right"]),
                "top": cy_new - bh * 0.5,
                "bottom": cy_new + bh * 0.5,
            }) or norm
            return cur_x, cand_y, shifted, True
        _glide(cur_x, cur_y, 0.015)
        return cur_x, cur_y, norm, False

    # Standard slim `<input>` box (`<48px`): dead-center micro-offset refocus strictly inside `box_01`
    max_inner_x = max(box_l_px + 1.0, box_r_px - 2.0)
    rx = max(2.0, min(float(w) - 3.0, min(max_inner_x, cx_px + 6.0)))
    ry = max(2.0, min(float(h) - 3.0, cy_px))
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
            texts = data.get("text") or []
            words_on_row: list[tuple[float, float, str]] = []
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
                    words_on_row.append((wl, wl + ww, clean_w))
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


def render_crop_zoom_grid(
    img: Image.Image,
    approx_box_01: dict[str, float],
    *,
    zoom: int = 3,
    pad_px: int = 56,
) -> tuple[bytes, tuple[int, int, int, int]]:
    """Crop around `approx_box_01`, upscale 3x, and draw a crisp 0..100 micro-reticle grid.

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

    buf = io.BytesIO()
    zoomed.save(buf, format="JPEG", quality=85)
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
    "promoted", "sponsored", "取消", "放弃", "删除", "注销", "广告",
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


def local_ocr_snap(
    img: Image.Image,
    approx_box_01: dict[str, float] | None,
    target_desc: str,
    *,
    pad_x: int = 36,
    pad_y: int = 24,
) -> dict[str, float] | None:
    """Zero-Token ~15ms local ROI OCR snap with phrase-level scoring, center-proximity ranking, and antonym veto."""
    if pytesseract is None or not target_desc:
        return None
    kw = extract_label_keywords(target_desc)
    if not kw:
        return None
    kw_set = set(kw)

    w, h = img.size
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
        # Hard drift ceiling prevents an OCR snap from jumping onto headings/cards outside the planner's target area
        max_dx = bw_ref * 0.5 + max(eff_px, bw_ref * 0.25)
        max_dy = bh_ref * 0.5 + max(eff_py, bh_ref * 0.35)
    else:
        x0, y0, x1, y1 = 0, 0, w, h
    if x1 - x0 < 24 or y1 - y0 < 16:
        return None

    roi = img.crop((x0, y0, x1, y1))
    dense_opt = is_dense_option_target(target_desc)
    scale_ocr = 2 if dense_opt else 1
    ocr_roi = (
        roi.resize((roi.width * scale_ocr, roi.height * scale_ocr), Image.Resampling.BILINEAR)
        if scale_ocr > 1
        else roi
    )
    tess_cfg = "--psm 6" if dense_opt else ""

    def _run_ocr_dict(im: Image.Image) -> dict[str, Any] | None:
        try:
            try:
                return pytesseract.image_to_data(
                    im, lang=get_tesseract_lang(), config=tess_cfg, output_type=pytesseract.Output.DICT
                )
            except TypeError:
                return pytesseract.image_to_data(
                    im, lang=get_tesseract_lang(), output_type=pytesseract.Output.DICT
                )
        except Exception:  # noqa: BLE001
            return None

    data = _run_ocr_dict(ocr_roi)
    if data is None:
        return None
    # Dark/colored primary buttons (e.g. white "Next" on blue `#0067B8`) often drop out in raw Tesseract;
    # fall back to inverted grayscale once if the raw ROI returned no readable text tokens!
    if not any((t or "").strip() for t in (data.get("text") or [])):
        try:
            from PIL import ImageOps
            inv_data = _run_ocr_dict(ImageOps.invert(ocr_roi.convert("L")))
            if inv_data and any((t or "").strip() for t in (inv_data.get("text") or [])):
                data = inv_data
        except Exception:  # noqa: BLE001
            pass

    texts = data.get("text") or []
    n = len(texts)
    if n == 0:
        return None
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

    line_groups: dict[tuple[int, int, int], list[dict[str, Any]]] = {}
    allow_short_kw = any(len(k) == 1 for k in kw)
    for i in range(n):
        raw_txt = (texts[i] or "").strip().lower()
        txt = re.sub(r"^[^\w\u4e00-\u9fff]+|[^\w\u4e00-\u9fff]+$", "", raw_txt)
        if not txt or (len(txt) < 2 and not (allow_short_kw and txt in kw_set)):
            continue
        try:
            conf = float(data["conf"][i])
        except (TypeError, ValueError, KeyError, IndexError):
            conf = -1.0
        if conf < (30.0 if dense_opt else 40.0):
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
        rw = max(8, int(round(float(data["width"][i]) * inv_s)))
        rh = max(8, int(round(float(data["height"][i]) * inv_s)))
        gkey = (int(blocks[i]), int(pars[i]), int(lines[i])) if has_line_meta else (0, 0, i)
        line_groups.setdefault(gkey, []).append({
            "l": l,
            "t": t,
            "r": min(w, l + rw),
            "b": min(h, t + rh),
            "hits": hits,
            "kws": matched_kws,
        })

    best_rank: tuple[int, int, float] | None = None
    best_box: dict[str, float] | None = None
    for items in line_groups.values():
        items.sort(key=lambda it: it["l"])
        # Cluster horizontally nearby matched tokens on the same OCR line into a phrase bounding box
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
            distinct_kws: set[str] = set()
            total_hits = 0
            for it in cl:
                distinct_kws.update(it["kws"])
                total_hits += int(it["hits"])
            dist_norm = ((cx - ax_px) / bw_ref) ** 2 + ((cy - ay_px) / bh_ref) ** 2
            rank = (len(distinct_kws), total_hits, -dist_norm)
            if best_rank is None or rank > best_rank:
                best_rank = rank
                best_box = {
                    "left": round(cl_l / w, 4),
                    "top": round(cl_t / h, 4),
                    "right": round(cl_r / w, 4),
                    "bottom": round(cl_b / h, 4),
                }
    return best_box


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


class DeepSeekGrounder:
    """Default pure-DeepSeek visual grounder & verifier (zero TypeSafe JEV dependency)."""

    name = "deepseek"

    def __init__(self, planner: Any, *, small_icon_px: int = 28):
        self.planner = planner
        self.small_icon_px = small_icon_px
        self.usage = {"crop_zoom_calls": 0, "local_ocr_hits": 0, "approx_direct_hits": 0, "verify_calls": 0}

    def locate_target(
        self,
        img: Image.Image,
        target: str,
        *,
        approx_box: dict | list | None = None,
        retry_mode: bool = False,
        is_text_input: bool = False,
    ) -> dict[str, Any]:
        w, h = img.size
        norm_approx = normalize_box_01(approx_box)

        # Tier 1: 0-Token ~15ms local ROI OCR snap for labeled buttons/links.
        # NEVER OCR-snap text inputs (`is_text_input=True`): placeholders are faint gray while nearby
        # headings/labels (`<h2>Login to your account</h2>`) are high-contrast and hijack focus outside `<input>`!
        if not is_text_input and not retry_mode:
            dense_opt = is_dense_option_target(target)
            snapped = local_ocr_snap(
                img,
                norm_approx,
                target,
                pad_x=(28 if dense_opt else 36),
                pad_y=(44 if dense_opt else 24),
            )
            if snapped:
                self.usage["local_ocr_hits"] += 1
                return {"box": snapped, "confidence": 0.92, "source": "local_ocr_snap"}

        # Determine whether Crop-and-Zoom 3x micro-grid refinement is needed
        need_zoom = retry_mode or (norm_approx is None)
        if norm_approx is not None and not need_zoom:
            bw_px = (norm_approx["right"] - norm_approx["left"]) * w
            bh_px = (norm_approx["bottom"] - norm_approx["top"]) * h
            # Trigger 3x micro-grid zoom for tiny icons (<=28px) OR dense dropdown options (<=38px tall) when OCR missed!
            if min(bw_px, bh_px) <= self.small_icon_px or (is_dense_option_target(target) and bh_px <= 38.0):
                need_zoom = True

        if norm_approx is not None and not need_zoom:
            self.usage["approx_direct_hits"] += 1
            return {"box": norm_approx, "confidence": 0.85, "source": "planner_approx_box"}

        # Tier 2: If no approx_box at all, ask off-thinking planner for coarse location first
        if norm_approx is None and hasattr(self.planner, "locate"):
            jpeg = prepare_planner_jpeg(img, max_width=1024, quality=78)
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
                if not retry_mode:
                    return {"box": norm_approx, "confidence": 0.80, "source": "deepseek_locate"}

        # Tier 3: 3x Crop-and-Zoom with 0..100 reticle grid (effort="off", tiny fast image)
        if norm_approx is not None and hasattr(self.planner, "locate_in_crop"):
            crop_jpeg, bounds = render_crop_zoom_grid(img, norm_approx, zoom=3)
            self.usage["crop_zoom_calls"] += 1
            grid_pt = self.planner.locate_in_crop(crop_jpeg, target)
            if grid_pt and "gx" in grid_pt and "gy" in grid_pt:
                px, py = map_crop_point_to_screen(grid_pt["gx"], grid_pt["gy"], bounds, w, h)
                dense_opt = is_dense_option_target(target)
                half_x = max(6.0, (norm_approx["right"] - norm_approx["left"]) * w * (0.22 if dense_opt else 0.35))
                half_y = min(5.0, max(3.0, (norm_approx["bottom"] - norm_approx["top"]) * h * 0.20)) if dense_opt else max(6.0, (norm_approx["bottom"] - norm_approx["top"]) * h * 0.35)
                refined = normalize_box_01({
                    "left": (px - half_x) / w, "right": (px + half_x) / w,
                    "top": (py - half_y) / h, "bottom": (py + half_y) / h,
                })
                return {"box": refined, "confidence": 0.94, "source": "deepseek_crop_zoom",
                        "x": round(px, 1), "y": round(py, 1)}

        fallback = norm_approx or {"left": 0.45, "top": 0.45, "right": 0.55, "bottom": 0.55}
        return {"box": fallback, "confidence": 0.55, "source": "fallback"}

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
    """Optional pluggable DecisionProvider adapter (`Gemini Decision 2` or `TypeSafe JEV`) with zero-crash fallback."""

    def __init__(self, decision: Any, fallback: DeepSeekGrounder, *, small_icon_px: int = 28):
        self.jev = decision  # Backward-compatible attribute alias
        self.decision = decision
        self.fallback = fallback
        self.small_icon_px = small_icon_px
        self.name = getattr(decision, "provider_name", "jev")

    @property
    def usage(self) -> dict:
        return dict(getattr(self.decision, "usage", {}))

    def locate_target(
        self,
        img: Image.Image,
        target: str,
        *,
        approx_box: dict | list | None = None,
        retry_mode: bool = False,
        is_text_input: bool = False,
    ) -> dict[str, Any]:
        w, h = img.size
        norm_approx = normalize_box_01(approx_box)

        # Path A: `Gemini Decision 2` dual-axis `choice` reticle grounding (~123ms, 0 output tokens!)
        if hasattr(self.decision, "locate_in_reticle_crop"):
            if not is_text_input and not retry_mode:
                snapped = local_ocr_snap(img, norm_approx, target)
                if snapped:
                    self.fallback.usage["local_ocr_hits"] += 1
                    return {"box": snapped, "confidence": 0.92, "source": "local_ocr_snap"}

            if norm_approx is not None and not retry_mode:
                bw_px = (norm_approx["right"] - norm_approx["left"]) * w
                bh_px = (norm_approx["bottom"] - norm_approx["top"]) * h
                if min(bw_px, bh_px) > self.small_icon_px:
                    self.fallback.usage["approx_direct_hits"] += 1
                    return {"box": norm_approx, "confidence": 0.85, "source": "planner_approx_box"}

            try:
                if norm_approx is not None:
                    crop_jpeg, bounds = render_crop_zoom_grid(img, norm_approx, zoom=3)
                    grid_pt = self.decision.locate_in_reticle_crop(crop_jpeg, target)
                    if grid_pt and float(grid_pt.get("confidence", 0.0)) >= 0.55:
                        px, py = map_crop_point_to_screen(grid_pt["gx"], grid_pt["gy"], bounds, w, h)
                        half_x = min(22.0, max(6.0, (norm_approx["right"] - norm_approx["left"]) * w * 0.35))
                        half_y = min(22.0, max(6.0, (norm_approx["bottom"] - norm_approx["top"]) * h * 0.35))
                        refined = normalize_box_01({
                            "left": (px - half_x) / w, "right": (px + half_x) / w,
                            "top": (py - half_y) / h, "bottom": (py + half_y) / h,
                        })
                        return {
                            "box": refined,
                            "confidence": float(grid_pt["confidence"]),
                            "source": "decision_crop_zoom",
                            "x": round(px, 1),
                            "y": round(py, 1),
                        }
                elif hasattr(self.decision, "box"):
                    jpeg = prepare_planner_jpeg(img, max_width=1024, quality=80)
                    ans = self.decision.box(jpeg, target)
                    b = normalize_box_01(ans.get("box"))
                    conf = float(ans.get("confidence", 0.0))
                    if b and conf >= 0.60:
                        return {"box": b, "confidence": conf, "source": "decision_reticle_box"}
            except Exception:  # noqa: BLE001
                pass
            return self.fallback.locate_target(
                img, target, approx_box=approx_box, retry_mode=retry_mode, is_text_input=is_text_input
            )

        # Path B: Legacy `TypeSafe JEV` native `.box()` grounding
        buf = io.BytesIO()
        sw = min(1024, img.width)
        sc = sw / float(img.width)
        scaled = img.resize((sw, max(1, int(img.height * sc))), Image.Resampling.BILINEAR)
        scaled.save(buf, format="PNG", compress_level=1)
        try:
            ans = self.decision.box(buf.getvalue(), target)
            b = normalize_box_01(ans.get("box"))
            conf = float(ans.get("confidence", 0.0))
            if b and conf >= 0.65:
                return {"box": b, "confidence": conf, "source": "jev"}
        except Exception:  # noqa: BLE001
            pass
        return self.fallback.locate_target(
            img, target, approx_box=approx_box, retry_mode=retry_mode, is_text_input=is_text_input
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


def create_grounder(planner: Any, jev: Any = None, *, prefer_jev: bool = False):
    """Factory: defaults to standalone `DeepSeekGrounder`; wraps `DecisionGrounder` when an optional provider is active."""
    ds_grounder = DeepSeekGrounder(planner)
    if jev is not None:
        return DecisionGrounder(jev, ds_grounder)
    if prefer_jev:
        from .decision import create_decision_provider
        prov = create_decision_provider()
        if prov is not None:
            return DecisionGrounder(prov, ds_grounder)
        if os.environ.get("TYPESAFE_API_KEY"):
            try:
                from .jev import Jev
                return DecisionGrounder(Jev(), ds_grounder)
            except Exception:  # noqa: BLE001
                pass
    return ds_grounder
