"""Regression tests for real-Linux v1.4 benchmark failures (input focus hijack, blind typing, stall loops, cache split)."""
from __future__ import annotations

import io
import sys
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import sky.grounding as grounding_mod
from sky.grounding import DeepSeekGrounder, local_ocr_snap
from sky.orchestrator import detect_typing_visual_effect, run_task
from sky.planner_deepseek import DeepSeekPlanner


def _png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_login_page(w: int = 1366, h: int = 768) -> Image.Image:
    img = Image.new("RGB", (w, h), (255, 255, 255))
    dr = ImageDraw.Draw(img)
    # Heading area at y=220..246, Email input at y=276..316, Password input at y=332..372
    dr.rectangle((140, 220, 420, 246), fill=(245, 245, 245))
    dr.rectangle((140, 276, 460, 316), fill=(250, 250, 250), outline=(180, 180, 180), width=2)
    dr.rectangle((140, 332, 460, 372), fill=(250, 250, 250), outline=(180, 180, 180), width=2)
    dr.rectangle((140, 392, 240, 428), fill=(254, 152, 15))
    return img


# ---------------------------------------------------------------------------
# 1. Input Grounding & Phrase-Proximity OCR Snap (Fixes Login Heading Hijack)
# ---------------------------------------------------------------------------

def test_text_input_click_skips_local_ocr_snap_and_never_hijacks_heading(monkeypatch):
    img = _make_login_page(1366, 768)
    ocr_called = {"n": 0}

    class _FakeOutput:
        DICT = "dict"

    class _FakeTess:
        Output = _FakeOutput

        @staticmethod
        def image_to_data(roi, lang="eng", output_type=None):
            del roi, lang, output_type
            ocr_called["n"] += 1
            # Heading "Login" sits near top of ROI; previously hijacked Email input click!
            return {
                "text": ["Login", "to", "your", "account"],
                "conf": ["95", "95", "95", "95"],
                "left": [10, 70, 95, 140],
                "top": [4, 4, 4, 4],
                "width": [50, 18, 38, 66],
                "height": [22, 22, 22, 22],
                "block_num": [1, 1, 1, 1],
                "par_num": [1, 1, 1, 1],
                "line_num": [1, 1, 1, 1],
            }

    monkeypatch.setattr(grounding_mod, "pytesseract", _FakeTess)
    monkeypatch.setattr(grounding_mod, "get_tesseract_lang", lambda: "eng")

    class _DummyPlanner:
        def locate_in_crop(self, crop_jpeg: bytes, target: str):
            del crop_jpeg, target
            return {"gx": 50.0, "gy": 50.0}

    grounder = DeepSeekGrounder(_DummyPlanner())
    input_approx = [102, 360, 337, 412]  # normalized 0..1000 around Email `<input>`
    res = grounder.locate_target(
        img,
        "Email Address input under Login to your account",
        approx_box=input_approx,
        retry_mode=False,
        is_text_input=True,
    )
    assert ocr_called["n"] == 0, "Text input click MUST bypass local_ocr_snap so headings cannot hijack focus"
    assert res["source"] == "planner_approx_box"
    assert abs(res["box"]["top"] - 0.360) < 0.005


def test_local_ocr_snap_prefers_full_phrase_and_center_proximity(monkeypatch):
    img = Image.new("RGB", (1366, 768), (255, 255, 255))

    class _FakeOutput:
        DICT = "dict"

    class _FakeTess:
        Output = _FakeOutput

        @staticmethod
        def image_to_data(roi, lang="eng", output_type=None):
            del lang, output_type
            rw, rh = roi.size
            # Line 1 near top edge of ROI: unrelated single word "Add"
            # Line 2 near center of ROI: full phrase "Add to cart"
            return {
                "text": ["Add", "Add", "to", "cart"],
                "conf": ["94", "93", "93", "94"],
                "left": [10, rw // 2 - 42, rw // 2 - 10, rw // 2 + 12],
                "top": [2, rh // 2 - 8, rh // 2 - 8, rh // 2 - 8],
                "width": [26, 28, 16, 32],
                "height": [16, 16, 16, 16],
                "block_num": [1, 1, 1, 1],
                "par_num": [1, 1, 1, 1],
                "line_num": [1, 2, 2, 2],
            }

    monkeypatch.setattr(grounding_mod, "pytesseract", _FakeTess)
    monkeypatch.setattr(grounding_mod, "get_tesseract_lang", lambda: "eng")

    approx = {"left": 0.40, "top": 0.50, "right": 0.52, "bottom": 0.55}
    snapped = local_ocr_snap(img, approx, "Add to cart button")
    assert snapped is not None
    # Center must land near approx vertical center (~0.525), NOT on the upper stray "Add" line!
    cy = (snapped["top"] + snapped["bottom"]) * 0.5
    assert abs(cy - 0.525) < 0.025
    # Bounding box spans the full phrase ("Add".."cart"), wider than a single 26px token
    assert (snapped["right"] - snapped["left"]) * 1366 >= 60


# ---------------------------------------------------------------------------
# 2. Native-Resolution Typing Effect Verification & Unfocused Abort
# ---------------------------------------------------------------------------

def test_detect_typing_visual_effect_distinguishes_focused_unfocused_and_ctrl_a_flood():
    before = _make_login_page(1366, 768)
    roi = (140 / 1366, 276 / 768, 460 / 1366, 316 / 768)

    # Case A: Unfocused typing -> identical frame -> typed_visible=False
    res_unfocused = detect_typing_visual_effect(before, before.copy(), roi=roi)
    assert res_unfocused["typed_visible"] is False
    assert res_unfocused["whole_page_selected"] is False

    # Case B: Focused short text typed inside input ROI -> typed_visible=True
    after_typed = before.copy()
    dr = ImageDraw.Draw(after_typed)
    dr.text((152, 290), "Blue Top", fill=(20, 20, 20))
    res_focused = detect_typing_visual_effect(before, after_typed, roi=roi)
    assert res_focused["typed_visible"] is True
    assert res_focused["whole_page_selected"] is False
    assert res_focused["roi_changed_px"] >= 16

    # Case C: Accidental Ctrl+A whole-page selection highlight -> whole_page_selected=True, typed_visible=False
    after_ctrl_a = before.copy()
    dr_a = ImageDraw.Draw(after_ctrl_a)
    dr_a.rectangle((0, 0, 1366, 500), fill=(51, 144, 255))
    res_flood = detect_typing_visual_effect(before, after_ctrl_a, roi=roi)
    assert res_flood["whole_page_selected"] is True
    assert res_flood["typed_visible"] is False


def test_orchestrator_catches_unfocused_typing_and_clipboard_paste_and_aborts_pending_batch():
    class _UnfocusedDesk:
        width, height = 1366, 768
        xd = None

        def __init__(self):
            self._pil = _make_login_page(1366, 768)
            self._seq = 1
            self._clip = ""
            self.clicks: list[tuple[float, float]] = []
            self.typed: list[str] = []

        def get_pil_image(self):
            return self._pil.copy()

        def get_frame(self, **kw):
            del kw
            return _png_bytes(self._pil)

        def capture_change_seq(self):
            return self._seq

        def click_box(self, box, button=1, clicks=1):
            del button, clicks
            cx = (box["left"] + box["right"]) * 0.5 * self.width
            cy = (box["top"] + box["bottom"]) * 0.5 * self.height
            self.clicks.append((round(cx, 1), round(cy, 1)))
            return cx, cy

        def type_text(self, text: str, allow_typo: bool = True):
            del allow_typo
            self.typed.append(text)
            # Simulate clipboard-mode paste modifying X11 clipboard while target input is NOT focused!
            self._clip = text
            # Deliberately DO NOT draw pixels or bump `_seq` on first attempt!
            if len(self.typed) >= 2:
                dr = ImageDraw.Draw(self._pil)
                dr.rectangle((150, 286, 360, 306), fill=(30, 30, 30))
                self._seq += 1

        def wait_for_change(self, timeout=1.0, since=None, fast_focus=False, fmt="jpeg"):
            del timeout, fmt
            changed = fast_focus or (since is not None and self._seq != since)
            return self.get_frame(), changed, 0.05

        def read_clipboard(self):
            return self._clip

        def window_titles(self):
            return ["Automation Exercise - Signup / Login"]

    seen_hints: list[str] = []
    seen_retry_history: list[dict] = []

    class _LoginPlanner:
        def __init__(self):
            self.calls = 0

        def plan_batch(self, goal, frame, history, n=3, **kw):
            del goal, frame, n
            self.calls += 1
            seen_hints.append(str(kw.get("hint") or ""))
            if self.calls == 1:
                return [
                    {"type": "click", "target": "Email Address input", "approx_box": [102, 360, 337, 412], "is_text_input": True},
                    {"type": "type", "text": "skydive.tester.978450@mailinator.com"},
                    {"type": "click", "target": "Login button", "approx_box": [102, 510, 175, 555]},
                ]
            if self.calls == 2:
                seen_retry_history.extend(history)
                return [
                    {"type": "click", "target": "Email Address input", "approx_box": [102, 360, 337, 412], "is_text_input": True},
                    {"type": "type", "text": "skydive.tester.978450@mailinator.com"},
                ]
            return [{"type": "done", "result": {"ok": True}}]

        def locate_in_crop(self, crop_jpeg: bytes, target: str):
            del crop_jpeg, target
            return {"gx": 50.0, "gy": 50.0}

    desk = _UnfocusedDesk()
    hist, status = run_task(desk, _LoginPlanner(), None, "Log in", max_steps=10, verify=False, auto_sheet=False)
    assert status == "done"
    # Queued `Login button` click from call #1 MUST have been aborted after unfocused typing!
    assert len(desk.clicks) == 2  # initial Email click + re-grounded Email click only; never blind Login click
    assert seen_retry_history[-1]["action"]["type"] == "type"
    assert seen_retry_history[-1]["outcome"]["changed"] is False
    assert seen_retry_history[-1]["outcome"]["error"] == "unfocused_typing"
    assert "NOT focused" in seen_hints[1]


# ---------------------------------------------------------------------------
# 3. Strategist Cooldown, Streak Preservation & Repeat-Click Cache Bypass
# ---------------------------------------------------------------------------

def test_strategist_cooldown_preserves_streak_and_repeat_click_bypasses_cache():
    class _StallDesk:
        width, height = 1366, 768
        xd = None

        def __init__(self):
            self._pil = _make_login_page(1366, 768)
            self._seq = 1

        def get_pil_image(self):
            return self._pil.copy()

        def get_frame(self, **kw):
            del kw
            return _png_bytes(self._pil)

        def capture_change_seq(self):
            return self._seq

        def click_box(self, box, button=1, clicks=1):
            del button, clicks
            return (box["left"] + box["right"]) * 0.5 * self.width, (box["top"] + box["bottom"]) * 0.5 * self.height

        def wait_for_change(self, timeout=1.0, since=None, fast_focus=False, fmt="jpeg"):
            del timeout, since, fast_focus, fmt
            # Always unchanged (simulating an ad overlay blocking top-bar Cart clicks)
            return self.get_frame(), False, 0.05

        def read_clipboard(self):
            return ""

        def window_titles(self):
            return ["Products"]

    plan_sheet_calls: list[int] = []
    seen_hints: list[str] = []

    class _StubbornPlanner:
        def __init__(self):
            self.n = 0

        def plan_batch(self, goal, frame, history, n=3, **kw):
            del goal, frame, n
            self.n += 1
            seen_hints.append(str(kw.get("hint") or ""))
            return [{"type": "click", "target": "Cart", "approx_box": [650, 20, 710, 60]}]

        def plan_sheet(self, goal, frame, done_context="", high_effort=True, stuck_reason="", tenant_context=""):
            del goal, frame, done_context, high_effort, stuck_reason, tenant_context
            plan_sheet_calls.append(self.n)
            return {
                "checkpoints": [{"title": "Dismiss promo overlay", "done_when": "overlay gone"}],
                "escape_hint": "Close the promo overlay first.",
            }

        def locate_in_crop(self, crop_jpeg: bytes, target: str):
            del crop_jpeg, target
            return {"gx": 50.0, "gy": 50.0}

    hist, status = run_task(
        _StallDesk(),
        _StubbornPlanner(),
        None,
        "Open Cart",
        max_steps=12,
        verify=False,
        auto_sheet=False,
        on_demand_sheet=True,
        no_change_limit=3,
    )
    # Strategist fires ONLY ONCE (at streak >= 3) instead of spamming every 2 steps;
    # and because `no_change_streak` is NOT wiped to 0, early block triggers cleanly at step 6!
    assert status == "blocked"
    assert len(plan_sheet_calls) == 1
    assert plan_sheet_calls[0] == 3
    assert len(hist) == 6
    assert any("overlay" in h.lower() for h in seen_hints)


# ---------------------------------------------------------------------------
# 4. Planner Usage Split (`plan_calls` vs `helper_calls`) & System Rules
# ---------------------------------------------------------------------------

def test_deepseek_planner_splits_plan_and_helper_usage_and_includes_overlay_and_clear_rules():
    frame = _png_bytes(_make_login_page(800, 600))
    pl = DeepSeekPlanner(api_key="sk-dummy", protocol="anthropic", reasoning_effort="low")

    responses = [
        {
            "content": [{"type": "text", "text": '{"steps":[{"type":"click","target":"Login","approx_box":[100,500,200,550]}]}'}],
            "usage": {"input_tokens": 900, "cache_read_input_tokens": 2100, "output_tokens": 40},
        },
        {
            "content": [{"type": "text", "text": '{"done": true, "confidence": 0.96, "reason": "checkout visible"}'}],
            "usage": {"input_tokens": 1400, "cache_read_input_tokens": 0, "output_tokens": 30},
        },
    ]

    class _Resp:
        def __init__(self, body):
            self._body = body

        def raise_for_status(self):
            return None

        def json(self):
            return self._body

    pl.session.post = lambda url, **kw: _Resp(responses.pop(0))  # type: ignore[method-assign]
    acts = pl.plan_batch("Checkout", frame, [])
    assert len(acts) == 1
    verdict = pl.verify_goal("Checkout", frame)
    assert verdict["done"] is True

    assert pl.usage["calls"] == 2
    assert pl.usage["plan_calls"] == 1
    assert pl.usage["helper_calls"] == 1
    assert pl.usage["plan_input_tokens"] == 3000
    assert pl.usage["plan_cache_read_tokens"] == 2100
    assert pl.usage["input_tokens"] == 4400
    # Verify static SYSTEM carries both clear_first safety & modal/overlay dismissal guidance
    from sky.planner_deepseek import SYSTEM
    assert "empty/placeholder" in SYSTEM
    assert "overlay" in SYSTEM.lower()
