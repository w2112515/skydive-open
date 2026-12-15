"""Human-like input: bezier mouse paths, jittered timing, per-key typing delays."""
from __future__ import annotations

import math
import random
import time

from playwright.sync_api import Page


class Humanizer:
    def __init__(self, page: Page, *, seed: int | None = None, speed: float = 1.0):
        self.page = page
        self.rng = random.Random(seed)
        self.speed = max(0.05, float(speed))
        self.x = self.rng.uniform(120, 700)
        self.y = self.rng.uniform(120, 500)

    # -- timing -------------------------------------------------------------
    def _sleep(self, seconds: float) -> None:
        time.sleep(max(0.0, seconds) / self.speed)

    # -- pointer ------------------------------------------------------------
    def move_to(self, x: float, y: float, duration: float | None = None) -> None:
        sx, sy = self.x, self.y
        dx, dy = x - sx, y - sy
        dist = math.hypot(dx, dy)
        if duration is None:
            duration = min(1.6, max(0.12, dist / 1100.0))
        steps = max(6, int(dist / 22))
        # 三次贝塞尔,控制点加少量抖动 —— 避开直线的机械感
        cx1 = sx + dx * 0.30 + self.rng.uniform(-0.15, 0.15) * max(abs(dy), 30.0)
        cy1 = sy + dy * 0.30 + self.rng.uniform(-0.15, 0.15) * max(abs(dx), 30.0)
        cx2 = sx + dx * 0.72 + self.rng.uniform(-0.10, 0.10) * max(abs(dy), 20.0)
        cy2 = sy + dy * 0.72 + self.rng.uniform(-0.10, 0.10) * max(abs(dx), 20.0)
        per = duration / steps
        for i in range(1, steps + 1):
            t = i / steps
            mt = 1.0 - t
            bx = mt**3 * sx + 3 * mt**2 * t * cx1 + 3 * mt * t**2 * cx2 + t**3 * x
            by = mt**3 * sy + 3 * mt**2 * t * cy1 + 3 * mt * t**2 * cy2 + t**3 * y
            self.page.mouse.move(bx, by)
            self._sleep(per * self.rng.uniform(0.7, 1.35))
        self.x, self.y = float(x), float(y)

    def click(self, x: float, y: float) -> None:
        self.move_to(x, y)
        self._sleep(self.rng.uniform(0.03, 0.16))
        self.page.mouse.down()
        self._sleep(self.rng.uniform(0.04, 0.11))
        self.page.mouse.up()

    def click_selector(self, selector: str) -> None:
        loc = self.page.locator(selector).first
        loc.scroll_into_view_if_needed()
        box = loc.bounding_box()
        if not box:
            raise RuntimeError(f"element has no box: {selector}")
        x = box["x"] + box["width"] * self.rng.uniform(0.35, 0.65)
        y = box["y"] + box["height"] * self.rng.uniform(0.35, 0.65)
        self.click(x, y)

    # -- keyboard -----------------------------------------------------------
    def type_text(self, text: str) -> None:
        for ch in text:
            self.page.keyboard.type(ch)
            self._sleep(self.rng.uniform(0.045, 0.16))
            if ch in " .,!?\n":
                self._sleep(self.rng.uniform(0.07, 0.22))
            if self.rng.random() < 0.02:
                self._sleep(self.rng.uniform(0.25, 0.8))

    def press(self, key: str) -> None:
        self.page.keyboard.press(key)
        self._sleep(self.rng.uniform(0.06, 0.2))

    # -- scroll -------------------------------------------------------------
    def scroll(self, dy: float, x: float | None = None, y: float | None = None) -> None:
        x = self.rng.uniform(250, 900) if x is None else x
        y = self.rng.uniform(200, 600) if y is None else y
        self.move_to(x, y)
        sign = 1.0 if dy >= 0 else -1.0
        remaining = float(dy)
        while abs(remaining) > 1:
            step = sign * min(abs(remaining), self.rng.uniform(80, 210))
            self.page.mouse.wheel(0, step)
            remaining -= step
            self._sleep(self.rng.uniform(0.10, 0.45))
