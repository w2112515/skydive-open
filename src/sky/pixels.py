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
