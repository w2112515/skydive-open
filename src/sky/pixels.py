"""High-speed pixel utilities: zero-PNG grid sampling, perceptual dHash, and JPEG downscaling."""
from __future__ import annotations

import io
import time
from typing import Sequence

from PIL import Image, ImageDraw, ImageFilter


def sample_bgra_grid(bgra: bytes | memoryview, width: int, height: int,
                     cols: int = 64, rows: int = 40) -> bytes:
    """Zero-Pillow-allocation luminance grid sampled directly from raw BGRX/BGRA buffer.

    Takes <0.15ms in pure Python for a 64x40=2560 grid on 1366x800 or 1920x1080 frames,
    completely eliminating full-frame PNG zlib compression in the 120ms capture thread.
    """
    mv = memoryview(bgra)
    stride = width * 4
    total = len(mv)
    out = bytearray(cols * rows)
    idx = 0
    for r in range(rows):
        y = min(height - 1, (r * height + height // 2) // rows)
        row_off = y * stride
        for c in range(cols):
            x = min(width - 1, (c * width + width // 2) // cols)
            off = row_off + x * 4
            if off + 2 < total:
                # BGRX byte layout -> fast integer luma approximation
                b = mv[off]
                g = mv[off + 1]
                r_ch = mv[off + 2]
                out[idx] = (r_ch * 77 + g * 150 + b * 29) >> 8
            idx += 1
    return bytes(out)


def grid_diff_metrics(
    prev_grid: bytes,
    cur_grid: bytes,
    *,
    cols: int = 64,
    rows: int = 40,
    threshold: int = 12,
    ignore_mask: Sequence[bool] | None = None,
    roi: tuple[float, float, float, float] | None = None,
) -> dict:
    """Compare two sampled luma grids with optional dynamic-ad mask and normalized ROI [l,t,r,b].

    Returns:
      - ratio: changed fraction over unmasked cells (or ROI cells if roi is given)
      - raw_ratio: changed fraction over the entire screen
      - darkened_border_ratio: fraction of border cells that darkened by >28 (modal overlay signal)
      - changed_cells: list of cell indices that flipped
    """
    n = min(len(prev_grid), len(cur_grid), cols * rows)
    if n <= 0:
        return {"ratio": 0.0, "raw_ratio": 0.0, "darkened_border_ratio": 0.0, "changed_cells": []}

    c0, r0, c1, r1 = 0, 0, cols, rows
    if roi is not None:
        l, t, r, b = roi
        if max(abs(l), abs(t), abs(r), abs(b)) > 1.5:
            l, t, r, b = l / 1000.0, t / 1000.0, r / 1000.0, b / 1000.0
        c0 = max(0, min(cols - 1, int(l * cols)))
        r0 = max(0, min(rows - 1, int(t * rows)))
        c1 = max(c0 + 1, min(cols, int(r * cols) + 1))
        r1 = max(r0 + 1, min(rows, int(b * rows) + 1))

    raw_changed = 0
    eff_changed = 0
    eff_total = 0
    border_dark = 0
    border_total = 0
    flipped: list[int] = []

    for idx in range(n):
        p = prev_grid[idx]
        q = cur_grid[idx]
        d = q - p
        ad = -d if d < 0 else d
        rr = idx // cols
        cc = idx % cols

        is_ignored = bool(ignore_mask is not None and idx < len(ignore_mask) and ignore_mask[idx])
        is_border = (rr < 3 or rr >= rows - 3 or cc < 4 or cc >= cols - 4)
        if is_border and not is_ignored:
            border_total += 1
            if d < -28:
                border_dark += 1

        if ad > threshold:
            raw_changed += 1
            flipped.append(idx)

        if c0 <= cc < c1 and r0 <= rr < r1:
            if is_ignored:
                continue
            eff_total += 1
            if ad > threshold:
                eff_changed += 1

    return {
        "ratio": eff_changed / max(1, eff_total),
        "raw_ratio": raw_changed / max(1, n),
        "darkened_border_ratio": border_dark / max(1, border_total),
        "changed_cells": flipped,
    }


def dhash_bytes(img_or_bytes: Image.Image | bytes, *, box: tuple[int, int, int, int] | None = None,
                hash_size: int = 8) -> str:
    """64-bit perceptual difference hash (immune to clock ticks outside `box` and minor compression)."""
    img = Image.open(io.BytesIO(img_or_bytes)) if isinstance(img_or_bytes, (bytes, bytearray)) else img_or_bytes
    if box is not None:
        w, h = img.size
        x0 = max(0, min(w - 2, int(box[0])))
        y0 = max(0, min(h - 2, int(box[1])))
        x1 = max(x0 + 2, min(w, int(box[2])))
        y1 = max(y0 + 2, min(h, int(box[3])))
        img = img.crop((x0, y0, x1, y1))
    small = img.convert("L").resize((hash_size + 1, hash_size), Image.Resampling.BILINEAR)
    px = small.tobytes()
    bits = 0
    stride = hash_size + 1
    for r in range(hash_size):
        base = r * stride
        for c in range(hash_size):
            bits = (bits << 1) | (1 if px[base + c + 1] > px[base + c] else 0)
    return f"{bits:016x}"


def hamming_distance_hex(h1: str, h2: str) -> int:
    try:
        xor_val = int(h1, 16) ^ int(h2, 16)
        return xor_val.bit_count() if hasattr(xor_val, "bit_count") else bin(xor_val).count("1")
    except ValueError:
        return 64


def draw_edge_ruler(img: Image.Image) -> Image.Image:
    """Return a NEW RGB image with subtle translucent top/left `0..1000` normalized edge ticks.

    NEVER mutates `img`. Canvas dimensions remain unchanged so `0..1000` coordinates map identically
    onto the screenshot while giving vision planners direct visual scale anchors along both axes.
    """
    base = img.convert("RGBA")
    w, h = base.size
    if w < 96 or h < 64:
        return img.convert("RGB")

    top_h = 20
    left_w = 34
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    plate = (18, 22, 30, 148)
    tick_major = (255, 255, 255, 245)
    tick_minor = (226, 232, 240, 185)

    # Top and left translucent backing strips (avoid double-darkening the corner overlap)
    draw.rectangle((0, 0, w - 1, top_h - 1), fill=plate)
    draw.rectangle((0, top_h, left_w - 1, h - 1), fill=plate)

    # Subtle axis guide lines separating ruler strip from page content
    draw.line([(left_w, top_h), (w - 1, top_h)], fill=(226, 232, 240, 105), width=1)
    draw.line([(left_w, top_h), (left_w, h - 1)], fill=(226, 232, 240, 105), width=1)
    draw.text((4, 3), "0", fill=tick_major)

    # Horizontal 0..1000 ticks along top edge (3px breathing gap between label and tick)
    for n in range(50, 1001, 50):
        px = min(w - 1, max(0, int(round((n / 1000.0) * (w - 1)))))
        is_major = (n % 100 == 0)
        tick_len = 5 if is_major else 3
        draw.line([(px, top_h - tick_len), (px, top_h)], fill=tick_major if is_major else tick_minor, width=1)
        if is_major and px > left_w + 6:
            lbl = str(n)
            est_w = 6 * len(lbl)
            lx = min(w - est_w - 3, max(left_w + 2, px - est_w // 2))
            draw.text((lx, 2), lbl, fill=tick_major)

    # Vertical 0..1000 ticks along left edge (leaves clean gap even for 4-digit "1000")
    for n in range(50, 1001, 50):
        py = min(h - 1, max(0, int(round((n / 1000.0) * (h - 1)))))
        is_major = (n % 100 == 0)
        tick_len = 5 if is_major else 3
        draw.line([(left_w - tick_len, py), (left_w, py)], fill=tick_major if is_major else tick_minor, width=1)
        if is_major and py > top_h + 6:
            lbl = str(n)
            ly = min(h - 12, max(top_h + 2, py - 5))
            draw.text((2, ly), lbl, fill=tick_major)

    return Image.alpha_composite(base, overlay).convert("RGB")


def prepare_planner_jpeg(data_or_img: bytes | Image.Image, *, max_width: int = 1024,
                         quality: int = 78, ruler: bool = False) -> bytes:
    """Single-pass resize + JPEG encode for LLM input (~45% fewer image tokens than 1366x800 PNG)."""
    if isinstance(data_or_img, (bytes, bytearray)):
        # Fast path: if already JPEG and small enough (and no ruler requested), pass through untouched
        img = Image.open(io.BytesIO(data_or_img))
        if not ruler and img.format == "JPEG" and img.width <= max_width:
            return bytes(data_or_img)
    else:
        img = data_or_img
    rgb = img.convert("RGB")
    if rgb.width > max_width:
        scale = max_width / float(rgb.width)
        new_h = max(1, int(round(rgb.height * scale)))
        rgb = rgb.resize((max_width, new_h), Image.Resampling.BILINEAR)
    if ruler:
        rgb = draw_edge_ruler(rgb)
    buf = io.BytesIO()
    rgb.save(buf, format="JPEG", quality=quality, optimize=False)
    return buf.getvalue()


def diff_crop_pair_jpeg(prev_frame: bytes, cur_frame: bytes,
                        roi: tuple[float, float, float, float] | None = None,
                        *, quality: int = 78) -> bytes:
    """Side-by-side local before/after crop comparison (used ONLY when an action's effect is ambiguous)."""
    im_a = Image.open(io.BytesIO(prev_frame)).convert("RGB")
    im_b = Image.open(io.BytesIO(cur_frame)).convert("RGB")
    w, h = im_b.size
    if im_a.size != (w, h):
        im_a = im_a.resize((w, h), Image.Resampling.BILINEAR)
    if roi is not None:
        l, t, r, b = roi
        if max(abs(l), abs(t), abs(r), abs(b)) > 1.5:
            l, t, r, b = l / 1000.0, t / 1000.0, r / 1000.0, b / 1000.0
        x0 = max(0, int(l * w) - 40)
        y0 = max(0, int(t * h) - 40)
        x1 = min(w, int(r * w) + 40)
        y1 = min(h, int(b * h) + 40)
        if x1 - x0 >= 64 and y1 - y0 >= 64:
            im_a = im_a.crop((x0, y0, x1, y1))
            im_b = im_b.crop((x0, y0, x1, y1))
    cw, ch = im_b.size
    if cw > 512:
        sc = 512.0 / cw
        cw, ch = 512, max(1, int(ch * sc))
        im_a = im_a.resize((cw, ch), Image.Resampling.BILINEAR)
        im_b = im_b.resize((cw, ch), Image.Resampling.BILINEAR)
    canvas = Image.new("RGB", (cw * 2 + 8, ch), (32, 34, 38))
    canvas.paste(im_a, (0, 0))
    canvas.paste(im_b, (cw + 8, 0))
    buf = io.BytesIO()
    canvas.save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


def diff_ratio(a: bytes, b: bytes, *, size: int = 64, threshold: int = 12) -> float:
    """Fraction of downscaled pixels whose luminance changed by more than `threshold`."""
    pa = Image.open(io.BytesIO(a)).convert("L").resize((size, size)).tobytes()
    pb = Image.open(io.BytesIO(b)).convert("L").resize((size, size)).tobytes()
    if len(pa) != len(pb):
        return 1.0
    changed = sum(1 for x, y in zip(pa, pb) if abs(x - y) > threshold)
    return changed / max(1, len(pa))


def wait_for_change(desk, before: bytes, *, timeout: float = 6.0, interval: float = 0.20,
                    min_ratio: float = 0.001, fmt: str = "jpeg"):
    """Fallback polling waiter when continuous capture thread is disabled."""
    t0 = time.time()
    last = before
    while time.time() - t0 < timeout:
        time.sleep(interval)
        cur = desk.grab(fmt=fmt)
        last = cur
        if diff_ratio(before, cur) >= min_ratio:
            return cur, True, time.time() - t0
    return last, False, time.time() - t0


def to_jpeg(data: bytes, quality: int = 80, max_width: int = 1024) -> bytes:
    """Convert/downscale screenshot bytes to JPEG without redundant re-encoding."""
    return prepare_planner_jpeg(data, max_width=max_width, quality=quality)


def montage_jpeg(frames: list[bytes], cols: int = 2, scale: float = 0.5, quality: int = 78) -> bytes:
    """Compose recent frames (oldest first, last = current) into one JPEG grid."""
    imgs = [Image.open(io.BytesIO(f)).convert("RGB") for f in frames]
    if not imgs:
        raise ValueError("no frames")
    w, h = imgs[0].size
    tw, th = max(1, int(w * scale)), max(1, int(h * scale))
    rows = (len(imgs) + cols - 1) // cols
    canvas = Image.new("RGB", (tw * cols, th * rows), (245, 245, 245))
    for i, im in enumerate(imgs):
        canvas.paste(im.resize((tw, th)), ((i % cols) * tw, (i // cols) * th))
    buf = io.BytesIO()
    canvas.save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


def shrink_png(data: bytes, scale: float = 0.75) -> bytes:
    """Downscale screenshot for optional JEV plugin (uses JPEG payload when accepted or compact PNG)."""
    if scale >= 1.0:
        return data
    img = Image.open(io.BytesIO(data))
    w = max(1, int(img.width * scale))
    h = max(1, int(img.height * scale))
    img = img.resize((w, h), Image.Resampling.BILINEAR)
    buf = io.BytesIO()
    img.save(buf, format="PNG", compress_level=1)
    return buf.getvalue()


def sobel_edge_bytes(img: Image.Image, size: tuple[int, int] = (48, 48)) -> bytes:
    """Extract normalized Sobel/edge map for theme-invariant template matching in VisualPlaybook."""
    gray = img.convert("L").resize(size, Image.Resampling.BILINEAR)
    edges = gray.filter(ImageFilter.FIND_EDGES)
    return edges.tobytes()


def draw_click_reticle(
    img: Image.Image,
    click_xy: tuple[float, float],
    *,
    radius_px: int = 14,
) -> Image.Image:
    """Return a NEW RGB image with a hotspot-clear magenta/red target reticle + offset pointer at `click_xy`.

    Leaves a transparent inner clearance (`gap=6px`) around `click_xy` so text/icons directly beneath
    the click hotspot remain unobstructed, and NEVER mutates `img` (safe for `step_images`, Edge-ZNCC,
    and dHash).
    """
    base_rgba = img.convert("RGBA")
    overlay = Image.new("RGBA", base_rgba.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    w, h = base_rgba.size
    cx = max(0.0, min(float(w - 1), float(click_xy[0])))
    cy = max(0.0, min(float(h - 1), float(click_xy[1])))
    r = max(6, int(radius_px))
    arm = r + 5
    gap = min(6, max(3, r - 2))

    # Subtle outer white contrast halo so the magenta/red reticle stands out on dark UI too
    halo = (255, 255, 255, 155)
    reticle_col = (235, 24, 92, 210)
    draw.ellipse((cx - r - 1, cy - r - 1, cx + r + 1, cy + r + 1), outline=halo, width=3)
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), outline=reticle_col, width=2)

    for seg in (
        [(cx - arm, cy), (cx - gap, cy)],
        [(cx + gap, cy), (cx + arm, cy)],
        [(cx, cy - arm), (cx, cy - gap)],
        [(cx, cy + gap), (cx, cy + arm)],
    ):
        draw.line(seg, fill=halo, width=3)
        draw.line(seg, fill=reticle_col, width=2)

    # Compact down-right offset pointer outside the hotspot clearance pointing toward `(cx, cy)`
    tip_x = min(float(w - 1), cx + gap + 2.0)
    tip_y = min(float(h - 1), cy + gap + 2.0)
    arrow = [
        (tip_x, tip_y),
        (min(float(w - 1), tip_x + 2.0), min(float(h - 1), tip_y + 13.0)),
        (min(float(w - 1), tip_x + 6.0), min(float(h - 1), tip_y + 9.0)),
        (min(float(w - 1), tip_x + 12.0), min(float(h - 1), tip_y + 8.0)),
    ]
    draw.polygon(arrow, fill=(255, 255, 255, 230), outline=(15, 23, 42, 235))

    return Image.alpha_composite(base_rgba, overlay).convert("RGB")


def overlay_click_reticle_jpeg(
    img: Image.Image,
    click_xy: tuple[float, float],
    *,
    radius_px: int = 14,
    max_width: int = 1024,
    quality: int = 78,
    ruler: bool = False,
) -> bytes:
    """Downscale a copy of `img` for the planner and overlay a crisp hotspot-clear click reticle.

    NEVER mutates `img` in place.
    """
    src_w, src_h = img.size
    rgb = img.convert("RGB")
    scale_x = 1.0
    scale_y = 1.0
    if rgb.width > max_width:
        scale_x = max_width / float(max(1, src_w))
        new_h = max(1, int(round(src_h * scale_x)))
        scale_y = new_h / float(max(1, src_h))
        rgb = rgb.resize((max_width, new_h), Image.Resampling.BILINEAR)
    if ruler:
        rgb = draw_edge_ruler(rgb)
    scaled_xy = (float(click_xy[0]) * scale_x, float(click_xy[1]) * scale_y)
    annotated = draw_click_reticle(rgb, scaled_xy, radius_px=radius_px)
    buf = io.BytesIO()
    annotated.save(buf, format="JPEG", quality=quality, optimize=False)
    return buf.getvalue()


def render_native_zoom_crop(
    img: Image.Image,
    box_01: dict[str, float],
    *,
    pad_px: int = 36,
    max_width: int = 1024,
    quality: int = 92,
) -> tuple[bytes, tuple[int, int, int, int], dict[str, int]]:
    """Crop the native unscaled `img` around `box_01` with a crisp `0..1000` full-screen coordinate ruler.

    Preserves native 1:1 High-DPI pixels (or 2x upscales tiny <320px crops) while fitting within `max_width`
    so `_normalize_frame` passes the JPEG through untouched without re-compression.
    Returns `(jpeg_bytes, (x0, y0, x1, y1), {"left": nx0, "top": ny0, "right": nx1, "bottom": ny1})`.
    """
    w, h = img.size
    bx0 = int(round(float(box_01["left"]) * w))
    by0 = int(round(float(box_01["top"]) * h))
    bx1 = int(round(float(box_01["right"]) * w))
    by1 = int(round(float(box_01["bottom"]) * h))

    cx, cy = (bx0 + bx1) // 2, (by0 + by1) // 2
    half_w = max(64, (bx1 - bx0) // 2 + pad_px)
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
    ruler_left = 40
    ruler_top = 24
    avail_w = max(128, max_width - ruler_left)

    cw, ch = crop.size
    if cw < 320 and cw * 2 <= avail_w:
        crop = crop.resize((cw * 2, ch * 2), Image.Resampling.BICUBIC)
    elif cw > avail_w:
        sc = avail_w / float(cw)
        crop = crop.resize((avail_w, max(32, int(round(ch * sc)))), Image.Resampling.BICUBIC)

    dw, dh = crop.size
    canvas = Image.new("RGB", (ruler_left + dw, ruler_top + dh), (20, 23, 30))
    canvas.paste(crop, (ruler_left, ruler_top))
    draw = ImageDraw.Draw(canvas)

    nx0 = int(round(x0 / max(1, w) * 1000))
    ny0 = int(round(y0 / max(1, h) * 1000))
    nx1 = int(round(x1 / max(1, w) * 1000))
    ny1 = int(round(y1 / max(1, h) * 1000))

    # Border frame + 0..1000 full-screen coordinate ruler ticks (0%, 25%, 50%, 75%, 100%)
    draw.rectangle((ruler_left, ruler_top, ruler_left + dw - 1, ruler_top + dh - 1), outline=(75, 85, 99), width=1)
    for idx, frac in enumerate((0.0, 0.25, 0.5, 0.75, 1.0)):
        px_x = ruler_left + int(round((dw - 1) * frac))
        px_y = ruler_top + int(round((dh - 1) * frac))
        val_nx = int(round(nx0 + (nx1 - nx0) * frac))
        val_ny = int(round(ny0 + (ny1 - ny0) * frac))

        tick_col = (235, 48, 84) if idx == 2 else (96, 165, 250)
        draw.line([(px_x, ruler_top - 5), (px_x, ruler_top + 4)], fill=tick_col, width=1)
        draw.line([(ruler_left - 5, px_y), (ruler_left + 4, px_y)], fill=tick_col, width=1)
        if 0 < idx < 4:
            # Subtle interior crosshair ticks for precision visual alignment
            for step_t in range(ruler_top + 12, ruler_top + dh, 24):
                draw.point((px_x, step_t), fill=tick_col)
            for step_l in range(ruler_left + 12, ruler_left + dw, 24):
                draw.point((step_l, px_y), fill=tick_col)

        lx = max(ruler_left, min(ruler_left + dw - 26, px_x - 10))
        ly = max(ruler_top, min(ruler_top + dh - 12, px_y - 6))
        draw.text((lx, 4), str(val_nx), fill=(241, 245, 249))
        draw.text((4, ly), str(val_ny), fill=(241, 245, 249))

    buf = io.BytesIO()
    canvas.save(buf, format="JPEG", quality=quality, optimize=False)
    return buf.getvalue(), (x0, y0, x1, y1), {"left": nx0, "top": ny0, "right": nx1, "bottom": ny1}
