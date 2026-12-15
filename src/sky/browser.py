"""Launch isolated persistent Chromium profiles (headful on private Xvfb by default)."""
from __future__ import annotations

import os
from dataclasses import dataclass

from playwright.sync_api import BrowserContext, Page, Playwright

from .display import Xvfb
from .profiles import Profile, ProfileStore

# 常用参数:关掉首次运行向导 / 默认浏览器检查 / 自动化标记
DEFAULT_ARGS = [
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-blink-features=AutomationControlled",
    "--disable-features=Translate,MediaRouter",
    "--hide-crash-restore-bubble",
]


@dataclass
class BrowserSession:
    profile: Profile
    context: BrowserContext
    page: Page
    display: Xvfb | None = None

    def close(self) -> None:
        try:
            self.context.close()
        finally:
            if self.display is not None:
                self.display.stop()
                self.display = None

    def __enter__(self) -> "BrowserSession":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def launch(pw: Playwright, profile: Profile, store: ProfileStore, *, url: str | None = None) -> BrowserSession:
    """Start one persistent browser profile. Headful unless profile.headless=True."""
    profile.validate()
    display: Xvfb | None = None
    env: dict[str, str] | None = None

    if not profile.headless:
        display = Xvfb(width=profile.window[0], height=profile.window[1]).start()
        env = dict(os.environ)
        env["DISPLAY"] = display.display

    args = list(DEFAULT_ARGS) + [f"--window-size={profile.window[0]},{profile.window[1]}"] + list(profile.args)

    kwargs = {
        "user_data_dir": str(store.dir_for(profile.name)),
        "headless": profile.headless,
        "args": args,
        "locale": profile.locale,
        "viewport": {"width": profile.viewport[0], "height": profile.viewport[1]},
    }
    if profile.timezone_id:
        kwargs["timezone_id"] = profile.timezone_id
    if profile.proxy:
        kwargs["proxy"] = {"server": profile.proxy}
    if profile.user_agent:
        kwargs["user_agent"] = profile.user_agent
    if env is not None:
        kwargs["env"] = env

    try:
        context = pw.chromium.launch_persistent_context(**kwargs)
    except Exception:
        if display is not None:
            display.stop()
        raise

    page = context.pages[0] if context.pages else context.new_page()
    page.set_default_timeout(30_000)
    if url:
        page.goto(url, wait_until="domcontentloaded")
    return BrowserSession(profile=profile, context=context, page=page, display=display)
