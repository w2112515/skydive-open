"""Frame comparison helpers: wait until the screen visibly changes after an action."""
from __future__ import annotations

import io
import time

from PIL import Image


def diff_ratio(a: bytes, b: bytes, *, size: int = 64, threshold: int = 12) -> float:
    """Fraction of downscaled pixels whose luminance changed by more than `threshold`."""
    pa = Image.open(io.BytesIO(a)).convert("L").resize((size, size)).tobytes()
    pb = Image.open(io.BytesIO(b)).convert("L").resize((size, size)).tobytes()
    if len(pa) != len(pb):
        return 1.0
    changed = sum(1 for x, y in zip(pa, pb) if abs(x - y) > threshold)
    return changed / max(1, len(pa))


def wait_for_change(desk, before: bytes, *, timeout: float = 6.0, interval: float = 0.25,
                    min_ratio: float = 0.001, fmt: str = "png"):
    """Poll screenshots until the screen differs from `before`; returns (frame, changed, waited_s)."""
    t0 = time.time()
    last = before
    while time.time() - t0 < timeout:
        time.sleep(interval)
        cur = desk.grab(fmt=fmt)
        last = cur
        if diff_ratio(before, cur) >= min_ratio:
            return cur, True, time.time() - t0
    return last, False, time.time() - t0


def to_jpeg(data: bytes, quality: int = 80) -> bytes:
    """Re-encode a screenshot as JPEG (smaller upload, same pixel dimensions)."""
    img = Image.open(io.BytesIO(data)).convert("RGB")
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


def montage_jpeg(frames: list[bytes], cols: int = 2, scale: float = 0.5, quality: int = 80) -> bytes:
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
    """Downscale a screenshot (JEV returns normalised boxes, so coordinates stay valid)."""
    if scale >= 1.0:
        return data
    img = Image.open(io.BytesIO(data))
    w = max(1, int(img.width * scale))
    h = max(1, int(img.height * scale))
    img = img.resize((w, h))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
