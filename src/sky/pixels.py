"""High-speed pixel utilities: zero-PNG grid sampling, perceptual dHash, and JPEG downscaling."""
from __future__ import annotations

import io
import time
from typing import Sequence

from PIL import Image, ImageFilter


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

        is_border = (rr < 3 or rr >= rows - 3 or cc < 4 or cc >= cols - 4)
        if is_border:
            border_total += 1
            if d < -28:
                border_dark += 1

        if ad > threshold:
            raw_changed += 1
            flipped.append(idx)

        if c0 <= cc < c1 and r0 <= rr < r1:
            if ignore_mask is not None and idx < len(ignore_mask) and ignore_mask[idx]:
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


def prepare_planner_jpeg(data_or_img: bytes | Image.Image, *, max_width: int = 1024,
                         quality: int = 78) -> bytes:
    """Single-pass resize + JPEG encode for LLM input (~45% fewer image tokens than 1366x800 PNG)."""
    if isinstance(data_or_img, (bytes, bytearray)):
        # Fast path: if already JPEG and small enough, check dimensions lazily
        img = Image.open(io.BytesIO(data_or_img))
        if img.format == "JPEG" and img.width <= max_width:
            return bytes(data_or_img)
    else:
        img = data_or_img
    rgb = img.convert("RGB")
    if rgb.width > max_width:
        scale = max_width / float(rgb.width)
        new_h = max(1, int(round(rgb.height * scale)))
        rgb = rgb.resize((max_width, new_h), Image.Resampling.BILINEAR)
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
