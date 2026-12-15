"""Pure-vision observation: the model only ever sees screenshots (no DOM/ARIA/HTML reads)."""

from __future__ import annotations

import base64

from playwright.sync_api import Page


def capture(page: Page, *, fmt: str = "jpeg", quality: int = 80, full_page: bool = False,
            retries: int = 3) -> bytes:
    """Grab the current viewport as an image (bytes).

    headful Chromium on Xvfb occasionally rejects the very first capture after navigation
    ("Unable to capture screenshot"); retry with a short settle delay.
    """
    kwargs = {"type": fmt, "full_page": full_page}
    if fmt in ("jpeg", "webp"):
        kwargs["quality"] = quality
    last: Exception | None = None
    for attempt in range(retries + 1):
        try:
            return page.screenshot(**kwargs)
        except Exception as exc:  # noqa: BLE001
            last = exc
            try:
                page.bring_to_front()
            except Exception:  # noqa: BLE001
                pass
            page.wait_for_timeout(150 * (attempt + 1))
    assert last is not None
    raise last


def capture_data_url(page: Page, *, fmt: str = "jpeg", quality: int = 80) -> str:
    """Screenshot as a data URL ready for a vision model's image input."""
    raw = capture(page, fmt=fmt, quality=quality)
    return f"data:image/{fmt};base64," + base64.b64encode(raw).decode("ascii")


def viewport(page: Page) -> dict:
    """Viewport size for mapping image pixels -> input coordinates (no DOM access)."""
    v = page.viewport_size or {}
    return {"width": int(v.get("width", 0)), "height": int(v.get("height", 0))}
