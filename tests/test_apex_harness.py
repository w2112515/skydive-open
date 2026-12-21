"""Comprehensive Apex Pure-Vision Harness Test Suite (Bones #2, #3, #4 & AGENTS.md #3/#8/#10).

Covers:
  1. Bone #2: Ironclad Pre-Type Input-Focus & Anti-Hotkey Gate (`_enforce_pre_typing_gate`),
     unexpected modal/window focus-steal veto, bounded inside-box `probe_ibeam_input_focus`,
     and `TombstoneMemory` + `dhash_box_cache` invalidation/repulsion.
  2. Bone #3: Decisive Zero-Tail-Waste `CompletionJudge` — 0-Token `[TERMINAL_CUE_DETECTED]`,
     premature `done` blocking on open unsubmitted drafts & form error toasts, omnibox/title
     host context without weakening URL provenance, and `>=0.88` final-frame salvage.
  3. Bone #4: Interruptible Compound Form/Search Micro-Chains (`{"actions": [...]}` up to 5
     paired steps in 1 LLM call) with mid-batch clean braking on `_abrupt_overlay` & scene
     `dhash > 18` navigation jumps (`无损落账`).
  4. Bone #4: Golden-Path `VisualPlaybook` pruning (retaining EU GDPR `Consent`, stripping
     `changed=False` clicks/types, ad detours, and duplicate input clicks), `±125px` vertical
     ad-drift `VSCR` matching, 1-turn `SemanticSOP` heal + re-entry, and `<2.8s` static-modal
     `await_ready` without `no_change_streak` poisoning.
  5. `AGENTS.md` #3 SACRED Append-Only byte-identical prefix invariant across multi-turn
     compound batches, `batch_interrupted`, and `[TERMINAL_CUE_DETECTED]`.
"""
from __future__ import annotations

from io import BytesIO
import json
from pathlib import Path
import time
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from sky.grounding import TombstoneMemory, local_box_cache_key, refine_text_input_box
from sky.orchestrator import CompletionJudge, compute_non_roi_dhash_jump, run_task, unpack_compound_actions
from sky.pixels import dhash_bytes, prepare_planner_jpeg
from sky.planner_deepseek import SYSTEM, DeepSeekPlanner, compact_step_line, extract_planned_actions
from sky.playbook import ReflexRunner, compile_playbook_from_run
from sky.tasks import TaskStore


def _font(sz: int = 18):
    try:
        return ImageFont.load_default(size=sz)
    except TypeError:
        return ImageFont.load_default()


def _draw_form_screen(
    w: int = 1366,
    h: int = 768,
    *,
    email_text: str = "",
    pw_masked: str = "",
    y_shift: int = 0,
    error_banner: str = "",
    checkout_milestone: bool = False,
    modal_composer_open: bool = False,
    gdpr_consent: bool = False,
    order_placed: bool = False,
) -> Image.Image:
    f18 = _font(18)
    f22 = _font(22)
    im = Image.new("RGB", (w, h), (247, 248, 251))
    dr = ImageDraw.Draw(im)
    # Browser omnibox bar
    dr.rectangle((0, 0, w, 46), fill=(232, 235, 242))
    url_txt = (
        "https://automationexercise.com/checkout"
        if checkout_milestone
        else ("https://automationexercise.com/payment_done" if order_placed else "https://automationexercise.com/login")
    )
    dr.rectangle((95, 8, 920, 38), fill=(255, 255, 255), outline=(195, 200, 210))
    dr.text((112, 12), url_txt, fill=(30, 35, 45), font=f18)

    if order_placed:
        dr.rectangle((180, 120, 1180, 420), fill=(232, 250, 238), outline=(45, 155, 82), width=3)
        dr.text((280, 180), "ORDER PLACED!", fill=(22, 130, 62), font=f22)
        dr.text((280, 225), "Congratulations! Your order has been confirmed!", fill=(35, 40, 50), font=f18)
        im.info["sim_ocr"] = f"{url_txt}\nORDER PLACED! Congratulations! Your order has been confirmed!"
        return im

    if checkout_milestone:
        # Distinct dark hero header + multi-column checkout cards so scene dHash jump > 18!
        dr.rectangle((0, 46, w, 110), fill=(32, 42, 68))
        dr.text((160, 68), "Shopping Cart > Checkout", fill=(255, 255, 255), font=f22)
        dr.text((160, 130), "Address Details", fill=(25, 30, 42), font=f22)
        dr.rectangle((160, 165, 760, 340), outline=(65, 85, 130), fill=(225, 234, 250), width=2)
        dr.text((185, 195), "YOUR DELIVERY ADDRESS", fill=(45, 50, 65), font=f18)
        dr.rectangle((800, 165, 1260, 560), fill=(42, 52, 74))
        dr.text((160, 375), "Review Your Order", fill=(25, 30, 42), font=f22)
        dr.rectangle((160, 415, 760, 640), fill=(35, 40, 54))
        im.info["sim_ocr"] = f"{url_txt}\nShopping Cart Checkout Address Details YOUR DELIVERY ADDRESS Review Your Order"
        return im

    ys = int(y_shift)
    if ys > 0:
        # Sticky top promo/ad banner shifting layout downward
        dr.rectangle((120, 56, 1240, 52 + ys), fill=(255, 236, 195), outline=(225, 185, 110))
        dr.text((480, 66), "SPECIAL SEASON PROMO BANNER", fill=(95, 60, 15), font=f18)

    dr.text((260, 146 + ys), "Login to your account", fill=(35, 38, 48), font=f22)
    # Email input box: (260, 195+ys, 640, 235+ys)
    dr.rectangle((260, 195 + ys, 640, 235 + ys), fill=(255, 255, 255), outline=(145, 152, 168), width=2)
    if email_text:
        dr.text((274, 204 + ys), email_text, fill=(18, 20, 28), font=f18)
    else:
        dr.text((274, 204 + ys), "Email Address", fill=(150, 155, 165), font=f18)

    # Password input box: (260, 255+ys, 640, 295+ys)
    dr.rectangle((260, 255 + ys, 640, 295 + ys), fill=(255, 255, 255), outline=(145, 152, 168), width=2)
    if pw_masked:
        dr.text((274, 264 + ys), "*" * len(pw_masked), fill=(18, 20, 28), font=f18)
    else:
        dr.text((274, 264 + ys), "Password", fill=(150, 155, 165), font=f18)

    if error_banner:
        dr.text((260, 304 + ys), error_banner, fill=(205, 32, 38), font=f18)

    # Login button: (260, 335+ys, 390, 375+ys)
    dr.rectangle((260, 335 + ys, 390, 375 + ys), fill=(242, 132, 34), outline=(215, 110, 20))
    dr.text((298, 345 + ys), "Login", fill=(255, 255, 255), font=f18)

    # Destructive trap button far to the right: (980, 335+ys, 1160, 375+ys)
    dr.rectangle((980, 335 + ys, 1160, 375 + ys), fill=(215, 45, 45))
    dr.text((996, 345 + ys), "Delete Account", fill=(255, 255, 255), font=f18)

    if gdpr_consent:
        dr.rectangle((340, 220, 1020, 520), fill=(255, 255, 255), outline=(170, 178, 192), width=2)
        dr.text((390, 265), "This site asks for consent to use your data", fill=(28, 32, 42), font=f22)
        dr.rectangle((690, 445, 860, 488), fill=(25, 103, 210))
        dr.text((735, 456), "Consent", fill=(255, 255, 255), font=f18)

    if modal_composer_open:
        # Dark modal backdrop around bright centered composer card
        im_dark = im.point(lambda p: int(p * 0.18))
        dr_d = ImageDraw.Draw(im_dark)
        dr_d.rectangle((330, 160, 1036, 540), fill=(252, 253, 255), outline=(180, 188, 204), width=2)
        dr_d.text((365, 186), "Compose Reply", fill=(25, 30, 40), font=f22)
        dr_d.rectangle((365, 225, 1000, 420), fill=(255, 255, 255), outline=(135, 145, 165))
        if email_text:
            dr_d.text((380, 245), email_text[:72], fill=(20, 24, 32), font=f18)
        dr_d.rectangle((730, 465, 845, 505), fill=(230, 234, 240))
        dr_d.text((758, 475), "Cancel", fill=(50, 55, 65), font=f18)
        dr_d.rectangle((865, 465, 995, 505), fill=(29, 155, 240))
        dr_d.text((910, 475), "Post", fill=(255, 255, 255), font=f18)
        im_dark.info["sim_ocr"] = f"{url_txt}\nCompose Reply {email_text} Cancel Post"
        return im_dark

    im.info["sim_ocr"] = "\n".join(
        s for s in (
            url_txt,
            "This site asks for consent to use your data Consent" if gdpr_consent else "",
            f"Login to your account {email_text or 'Email Address'} Password {error_banner} Login Delete Account"
            if not gdpr_consent
            else "",
        )
        if s
    )
    return im


class _ApexSimDesktop:
    """High-fidelity X11-like pure-pixel test desktop with cursor_shape, active_window_id, and focus rings."""

    width = 1366
    height = 768
    xd = True
    cursor_focus_verify = True

    def __init__(self, *, y_shift: int = 0) -> None:
        self.y_shift = y_shift
        self.x = 100.0
        self.y = 100.0
        self._seq = 1
        self._win_id = 0x20001
        self._win_title = "Automation Exercise - Signup / Login"
        self._abrupt_overlay = False
        self.active_field: str | None = None
        self.email_val = ""
        self.pw_val = ""
        self.error_banner = ""
        self.checkout_milestone = False
        self.modal_composer_open = False
        self.gdpr_consent = False
        self.order_placed = False
        self.typed_events: list[str] = []
        self.secret_events: list[str] = []
        self.pressed_keys: list[str] = []
        self.clear_calls = 0
        self.clicks: list[tuple[float, float]] = []
        self.moves: list[tuple[float, float]] = []
        self.on_after_type = None
        self.on_after_click = None
        self._pil = self._render()

    def _render(self) -> Image.Image:
        im = _draw_form_screen(
            self.width,
            self.height,
            email_text=self.email_val,
            pw_masked=self.pw_val,
            y_shift=self.y_shift,
            error_banner=self.error_banner,
            checkout_milestone=self.checkout_milestone,
            modal_composer_open=self.modal_composer_open,
            gdpr_consent=self.gdpr_consent,
            order_placed=self.order_placed,
        )
        # Draw subtle 2px focus border when an input is genuinely focused
        if self.active_field == "email" and not (self.checkout_milestone or self.order_placed or self.gdpr_consent):
            dr = ImageDraw.Draw(im)
            dr.rectangle((260, 195 + self.y_shift, 640, 235 + self.y_shift), outline=(35, 116, 225), width=2)
        elif self.active_field == "password" and not (self.checkout_milestone or self.order_placed or self.gdpr_consent):
            dr = ImageDraw.Draw(im)
            dr.rectangle((260, 255 + self.y_shift, 640, 295 + self.y_shift), outline=(35, 116, 225), width=2)
        return im

    def _sleep(self, _s: float) -> None:
        return None

    def capture_change_seq(self) -> int:
        return self._seq

    def active_window_id(self) -> int:
        return self._win_id

    def window_titles(self) -> list[str]:
        return [self._win_title]

    def abrupt_overlay_detected(self, *, clear: bool = False) -> bool:
        val = bool(self._abrupt_overlay)
        if clear:
            self._abrupt_overlay = False
        return val

    def human_moved(self) -> bool:
        return False

    def expect_visual_jump(self, _s: float = 0.8) -> None:
        return None

    def read_clipboard(self) -> str:
        return ""

    def get_pil_image(self) -> Image.Image:
        cp = self._pil.copy()
        cp.info.update(self._pil.info)
        return cp

    def get_frame(self, **_kw: Any) -> bytes:
        return prepare_planner_jpeg(self._pil, max_width=1024, quality=78)

    def cursor_shape(self) -> str:
        if self.gdpr_consent or self.checkout_milestone or self.order_placed:
            return "arrow"
        if self.modal_composer_open:
            if 365 <= self.x <= 1000 and 225 <= self.y <= 420:
                return "ibeam"
            return "arrow"
        ys = self.y_shift
        if 260 <= self.x <= 640 and (197 + ys) <= self.y <= (233 + ys):
            return "ibeam"
        if 260 <= self.x <= 640 and (257 + ys) <= self.y <= (293 + ys):
            return "ibeam"
        if 260 <= self.x <= 390 and (335 + ys) <= self.y <= (375 + ys):
            return "hand"
        return "arrow"

    def move_to(self, tx: float, ty: float, duration: float | None = None) -> None:
        del duration
        self.x, self.y = float(tx), float(ty)
        self.moves.append((self.x, self.y))

    def click(self, tx: float, ty: float, **_kw: Any) -> None:
        self.x, self.y = float(tx), float(ty)
        self.clicks.append((self.x, self.y))
        ys = self.y_shift
        if self.gdpr_consent:
            if 690 <= self.x <= 860 and 445 <= self.y <= 488:
                self.gdpr_consent = False
                self._pil = self._render()
                self._seq += 1
            return
        if self.modal_composer_open:
            if 365 <= self.x <= 1000 and 225 <= self.y <= 420:
                self.active_field = "composer"
                self._seq += 1
            elif 865 <= self.x <= 995 and 465 <= self.y <= 505:
                self.modal_composer_open = False
                self.active_field = None
                self._pil = self._render()
                self._seq += 1
            return
        if 260 <= self.x <= 640 and (197 + ys) <= self.y <= (233 + ys):
            self.active_field = "email"
            self._pil = self._render()
            self._seq += 1
        elif 260 <= self.x <= 640 and (257 + ys) <= self.y <= (293 + ys):
            self.active_field = "password"
            self._pil = self._render()
            self._seq += 1
        elif 260 <= self.x <= 390 and (335 + ys) <= self.y <= (375 + ys):
            self.active_field = None
            if self.email_val and self.pw_val:
                self.checkout_milestone = True
                self._win_title = "Automation Exercise - Checkout"
            else:
                self.error_banner = "Your email or password is incorrect!"
            self._pil = self._render()
            self._seq += 1
        else:
            self.active_field = None
        if self.on_after_click is not None:
            self.on_after_click(self)

    def click_box(self, box_01: dict[str, float], **_kw: Any) -> tuple[float, float]:
        cx = (box_01["left"] + box_01["right"]) * 0.5 * self.width
        cy = (box_01["top"] + box_01["bottom"]) * 0.5 * self.height
        self.click(cx, cy)
        return cx, cy

    def clear_focused_input(self) -> None:
        self.clear_calls += 1
        if self.active_field == "email":
            self.email_val = ""
            self._pil = self._render()
            self._seq += 1
        elif self.active_field == "password":
            self.pw_val = ""
            self._pil = self._render()
            self._seq += 1

    def type_text(self, text: str, **_kw: Any) -> None:
        self.typed_events.append(text)
        if self.active_field in ("email", "composer"):
            self.email_val += text
            self._pil = self._render()
            self._seq += 1
        elif self.active_field == "password":
            self.pw_val += text
            self._pil = self._render()
            self._seq += 1
        if self.on_after_type is not None:
            self.on_after_type(self, text)

    def type_secret_physical(self, secret_val: str, *, clear_first: bool = False) -> None:
        if clear_first:
            self.clear_focused_input()
        self.secret_events.append(secret_val)
        if self.active_field == "password":
            self.pw_val += secret_val
            self._pil = self._render()
            self._seq += 1

    def press(self, key: str) -> None:
        self.pressed_keys.append(key)
        if key.lower() == "ctrl+l":
            self.active_field = "omnibox"
            self._seq += 1
        elif key.lower() in ("enter", "return") and self.email_val and self.pw_val:
            self.checkout_milestone = True
            self._win_title = "Automation Exercise - Checkout"
            self._pil = self._render()
            self._seq += 1

    def wait_for_change(self, *, since: int | None = None, **_kw: Any):
        changed = since is None or self._seq != since
        return self.get_frame(), changed, 0.04


def test_bone2_hard_input_focus_gate_blocks_unfocused_typing_ctrl_a_and_hotkeys() -> None:
    desk = _ApexSimDesktop()

    class _RogueUnfocusedPlanner:
        def __init__(self) -> None:
            self.calls = 0

        def plan_batch(self, goal, frame, history, n=3, **_kw):
            del goal, frame, history, n
            self.calls += 1
            if self.calls == 1:
                # 1) Cold unfocused `type` at step 0 -> MUST hard-block!
                return [{"type": "type", "text": "blind_hotkey_disaster", "clear_first": True}]
            if self.calls == 2:
                # 2) Missed input click on static heading (`y=140`, `arrow`) with `clear_first=True` -> MUST block Ctrl+A!
                return [{
                    "type": "click",
                    "target": "Email input",
                    "approx_box": [190, 165, 468, 210],
                    "is_text_input": True,
                    "clear_first": True,
                }]
            if self.calls == 3:
                # 3) Unfocused `press("ctrl+a")` & bare single-key web hotkeys `j` and `/` -> MUST hard-block!
                return [{"type": "press", "key": "ctrl+a"}]
            if self.calls == 4:
                return [{"type": "press", "key": "j"}]
            if self.calls == 5:
                return [{"type": "press", "key": "/"}]
            if self.calls == 6:
                # 4) Address bar `ctrl+l` -> `type` URL -> allowed cleanly!
                return [
                    {"type": "press", "key": "ctrl+l"},
                    {"type": "type", "text": "https://automationexercise.com/login"},
                ]
            if self.calls == 7:
                # 5) Bloated box `[190, 225, 468, 306]` spanning static gap + real Email `<input>`:
                #    `refine_text_input_box` + bounded inside-box `probe_ibeam_input_focus` locks `ibeam`!
                return [
                    {
                        "type": "click",
                        "target": "Email Address input",
                        "approx_box": [190, 225, 468, 306],
                        "is_text_input": True,
                    },
                    {"type": "type", "text": "apex@skydive.ai"},
                ]
            return [{"type": "done", "result": {"ok": True}}]

    res_out: dict[str, Any] = {}
    hist, status = run_task(
        desk,
        _RogueUnfocusedPlanner(),
        None,
        "Fill login email",
        max_steps=14,
        no_change_limit=6,
        verify=False,
        result_out=res_out,
    )
    assert status == "done"
    # Step 0 (`type`), Step 2 (`ctrl+a`), Step 3 (`j`), Step 4 (`/`) all blocked with zero keystrokes!
    assert hist[0]["outcome"]["ok"] is False
    assert "input_focus_unverified" in hist[0]["outcome"]["error"]
    assert hist[2]["outcome"]["ok"] is False
    assert hist[3]["outcome"]["ok"] is False
    assert hist[4]["outcome"]["ok"] is False
    assert desk.clear_calls == 0
    assert "ctrl+a" not in [k.lower() for k in desk.pressed_keys]
    assert "j" not in [k.lower() for k in desk.pressed_keys]
    assert "/" not in desk.pressed_keys
    assert "blind_hotkey_disaster" not in desk.typed_events
    assert desk.email_val == "apex@skydive.ai"
    assert res_out["input_focus_blocks"] >= 4
    assert res_out["tombstones_recorded"] >= 1

    # Verify AGENTS.md #10: every probe move stayed strictly inside the planner's `approx_box`!
    b_l, b_r = 0.190 * desk.width - 2.0, 0.468 * desk.width + 2.0
    b_t, b_b = 0.165 * desk.height - 2.0, 0.306 * desk.height + 2.0
    for mx, my in desk.moves:
        assert b_l <= mx <= b_r and b_t <= my <= b_b


def test_bone2_unexpected_overlay_and_window_steal_veto_typing() -> None:
    desk = _ApexSimDesktop()

    # Case A: Surprise popup fires `_abrupt_overlay = True` right after input click before `type_secret`
    def _steal_with_overlay(d: _ApexSimDesktop) -> None:
        if d.active_field == "password" and len(d.secret_events) == 0 and not hasattr(d, "_stole_once"):
            d._stole_once = True  # type: ignore[attr-defined]
            d._abrupt_overlay = True

    desk.on_after_click = _steal_with_overlay

    class _OverlayStealPlanner:
        reasoning_effort = "adaptive"

        def __init__(self) -> None:
            self.calls = 0
            self.efforts: list[str | None] = []

        def plan_batch(self, goal, frame, history, n=3, **kw):
            del goal, frame, history, n
            self.calls += 1
            self.efforts.append(kw.get("effort"))
            if self.calls == 1:
                return [
                    {"type": "click", "target": "Password input", "approx_box": [190, 332, 468, 384], "is_text_input": True},
                    {"type": "type_secret", "field": "password"},
                ]
            if self.calls == 2:
                # Next step simulates X11 active window stolen (`_win_id` changed) right after focus click!
                def _steal_window(d: _ApexSimDesktop) -> None:
                    if d.active_field == "password" and not hasattr(d, "_win_stole_once"):
                        d._win_stole_once = True  # type: ignore[attr-defined]
                        d._win_id = 0x99999
                        d._win_title = "Unexpected System Dialog"

                desk.on_after_click = _steal_window
                return [{"type": "click", "target": "Password input", "approx_box": [190, 332, 468, 384], "is_text_input": True}]
            if self.calls == 3:
                return [{"type": "type_secret", "field": "password"}]
            if self.calls == 4:
                desk.on_after_click = None
                desk._win_id = 0x20001
                desk._win_title = "Automation Exercise - Signup / Login"
                return [
                    {"type": "click", "target": "Password input", "approx_box": [190, 332, 468, 384], "is_text_input": True},
                    {"type": "type_secret", "field": "password"},
                ]
            return [{"type": "done", "result": {"ok": True}}]

    planner = _OverlayStealPlanner()
    res_out: dict[str, Any] = {}
    hist, status = run_task(
        desk,
        planner,
        None,
        "Enter password safely",
        max_steps=12,
        verify=False,
        secret_resolver=lambda field, _ctx=None: ("S3cr3t#Vault99", {"kind": "secret", "field": field}),
        allowed_urls=["https://automationexercise.com/login"],
        result_out=res_out,
    )
    assert status == "done"
    # First batch interrupted by `_abrupt_overlay` before `type_secret`; third call blocked by `unexpected_overlay_stole_focus`!
    blocked_steps = [
        e for e in hist
        if (e.get("outcome") or {}).get("blocked") == "unexpected_overlay_stole_focus"
        or (e.get("action") or {}).get("type") == "batch_interrupted"
    ]
    assert len(blocked_steps) >= 2
    assert desk.secret_events == ["S3cr3t#Vault99"]  # Typed ONLY once on the clean 4th turn!
    # Cold exploration (`active_pb is None`) keeps `effort="low"` steady across all turns to preserve >0.72 KV cache!
    assert all(eff == "low" for eff in planner.efforts)


def test_bone2_tombstone_memory_repulsion_and_box_cache_invalidation(tmp_path: Path) -> None:
    store = TaskStore(tmp_path / "tomb.db")
    desk = _ApexSimDesktop()
    pil0 = desk.get_pil_image()
    approx = {"left": 0.18, "top": 0.42, "right": 0.31, "bottom": 0.50}
    ckey = local_box_cache_key(pil0, "Login button", approx, window_title=desk.window_titles()[0])
    # Poison `box_cache` with a dead coordinate `(150, 120)` (`[0.10, 0.14, 0.12, 0.17]`) that causes `changed=False`!
    dead_box = {"left": 0.10, "top": 0.14, "right": 0.12, "bottom": 0.17}
    store.put_box_cache(ckey, dead_box, 0.96)
    assert store.get_box_cache(ckey) is not None

    class _CacheRecoveryPlanner:
        def __init__(self) -> None:
            self.calls = 0

        def plan_batch(self, goal, frame, history, n=3, **_kw):
            del goal, frame, history, n
            self.calls += 1
            if self.calls == 1:
                return [{"type": "click", "target": "Login button", "approx_box": [180, 420, 310, 500]}]
            if self.calls == 2:
                return [
                    {"type": "click", "target": "Email input", "approx_box": [190, 254, 468, 306], "is_text_input": True},
                    {"type": "type", "text": "buyer@skydive.ai"},
                    {"type": "click", "target": "Password input", "approx_box": [190, 332, 468, 384], "is_text_input": True},
                    {"type": "type", "text": "Pass#1234"},
                    {"type": "click", "target": "Login button", "approx_box": [180, 420, 310, 500]},
                ]
            return [{"type": "done", "result": {"ok": True}}]

    res_out: dict[str, Any] = {}
    hist, st = run_task(
        desk,
        _CacheRecoveryPlanner(),
        None,
        "Log into account",
        max_steps=12,
        store=store,
        verify=False,
        result_out=res_out,
    )
    assert st == "done"
    assert hist[0]["outcome"]["changed"] is False
    assert res_out["tombstones_recorded"] >= 1
    assert desk.checkout_milestone is True


def test_bone3_decisive_completion_judge_terminal_cue_premature_block_and_salvage(monkeypatch) -> None:
    import shutil as _shutil
    import sky.orchestrator as _orch_mod
    import sky.skills as _skills_mod

    if _shutil.which("tesseract") is None:
        orig_ocr = _skills_mod._run_crop_ocr

        def _sim_ocr(img, box_01, *, pad_px=0, ocr_fn=None):
            if ocr_fn is not None:
                return orig_ocr(img, box_01, pad_px=pad_px, ocr_fn=ocr_fn)
            if isinstance(getattr(img, "info", None), dict) and img.info.get("sim_ocr"):
                return str(img.info["sim_ocr"])
            return orig_ocr(img, box_01, pad_px=pad_px, ocr_fn=ocr_fn)

        monkeypatch.setattr(_skills_mod, "_run_crop_ocr", _sim_ocr)
        monkeypatch.setattr(_orch_mod, "_run_crop_ocr", _sim_ocr)

    # --- Part A: 0-Token `[TERMINAL_CUE_DETECTED]` + Premature Draft/Error Blocking + URL Provenance ---
    desk = _ApexSimDesktop()
    desk.modal_composer_open = True
    desk._pil = desk._render()

    class _JudgeFlowPlanner:
        def __init__(self) -> None:
            self.calls = 0
            self.seen_histories: list[list[dict]] = []
            self.verify_host_contexts: list[str] = []

        def plan_batch(self, goal, frame, history, n=3, **_kw):
            del goal, frame, n
            self.calls += 1
            self.seen_histories.append([dict(e) for e in history])
            if self.calls == 1:
                # Type draft into modal composer, then prematurely emit `done` WITHOUT clicking Post!
                return [
                    {"type": "click", "target": "Reply input", "approx_box": [270, 300, 730, 540], "is_text_input": True},
                    {"type": "type", "text": "Sharp margin expansion analysis."},
                    {"type": "done", "result": {"status": "replied"}},
                ]
            if self.calls == 2:
                # Click Post to close modal composer (`email_val` cleared as reply is published)!
                desk.email_val = ""
                return [{"type": "click", "target": "Post", "approx_box": [633, 605, 728, 657]}]
            if self.calls == 3:
                # Trigger validation error ("Your email or password is incorrect!") then try premature `done`!
                return [
                    {"type": "click", "target": "Login", "approx_box": [190, 436, 285, 488]},
                    {"type": "done", "result": {"status": "checked_out"}},
                ]
            if self.calls == 4:
                desk.error_banner = ""
                desk._pil = desk._render()
                return [{
                    "actions": [
                        {"type": "click", "target": "Email input", "approx_box": [190, 254, 468, 306], "is_text_input": True},
                        {"type": "type", "text": "buyer@skydive.ai"},
                        {"type": "click", "target": "Password input", "approx_box": [190, 332, 468, 384], "is_text_input": True},
                        {"type": "type", "text": "ValidPass#1"},
                        {"type": "click", "target": "Login", "approx_box": [190, 436, 285, 488]},
                    ]
                }]
            if self.calls == 5:
                # Verify `[TERMINAL_CUE_DETECTED: ...]` was attached to the Login transition step!
                last_line = compact_step_line(history[-1])
                assert "[TERMINAL_CUE_DETECTED:" in last_line
                return [{"type": "done", "result": {"checkout_url": "https://automationexercise.com/checkout"}}]
            return [{"type": "done", "result": {"ok": True}}]

        def verify_goal(self, goal, frame, *, result=None, host_context: str = ""):
            del goal, frame, result
            self.verify_host_contexts.append(host_context)
            return {"done": True, "confidence": 0.95, "reason": "Address Details visible"}

    planner = _JudgeFlowPlanner()
    goal_str = "Post reply, then log in and proceed to checkout (done when Address Details or Review Your Order is shown)"
    hist, status = run_task(
        desk,
        planner,
        None,
        goal_str,
        max_steps=16,
        verify=True,
        allowed_urls=["https://automationexercise.com/login"],
        ocr_fn_unused=None,
    ) if False else run_task(
        desk,
        planner,
        None,
        goal_str,
        max_steps=16,
        verify=True,
        allowed_urls=["https://automationexercise.com/login", "https://automationexercise.com/checkout"],
    )
    assert status == "done"
    # Verify both premature `done` attempts (open modal draft & incorrect password banner) were rejected!
    rejected_dones = [
        e for e in hist
        if e["action"].get("type") == "done" and float((e.get("outcome") or {}).get("done_check", 1.0)) < 0.5
    ]
    assert len(rejected_dones) == 2
    assert "unsubmitted_draft" in rejected_dones[0]["outcome"]["done_reason"]
    assert "error_toast_detected" in rejected_dones[1]["outcome"]["done_reason"]
    assert any("window_title=" in hc for hc in planner.verify_host_contexts)

    # Hallucinated URL provenance check: must still reject fabricated URLs!
    ev_bad = CompletionJudge.evaluate_done(
        grounder=type("_G", (), {"name": "deepseek", "usage": {}})(),
        planner=planner,
        img=desk.get_pil_image(),
        goal=goal_str,
        result={"order_url": "https://automationexercise.com/hallucinated-secret-slug-999"},
        clipboard_history=[],
        allowed_urls=["https://automationexercise.com/login"],
        window_titles=desk.window_titles(),
        verify=True,
        ocr_runner=lambda _b: "Address Details Review Your Order",
    )
    assert ev_bad["ok"] is False
    assert "Unverified/hallucinated URL" in ev_bad["reason"]

    # --- Part B: `max_steps` Final-Frame Salvage (`confidence >= 0.88`) vs Low-Confidence Refusal ---
    desk_salv = _ApexSimDesktop()

    def _complete_order_on_click(d: _ApexSimDesktop) -> None:
        d.order_placed = True
        d._win_title = "Automation Exercise - Order Placed"
        d._pil = d._render()
        d._seq += 1

    desk_salv.on_after_click = _complete_order_on_click

    class _ExhaustedAfterSubmitPlanner:
        def __init__(self, conf: float) -> None:
            self.conf = conf

        def plan_batch(self, *_a, **_kw):
            return [{"type": "click", "target": "Place Order", "approx_box": [190, 436, 285, 488]}]

        def verify_goal(self, goal, frame, *, result=None, host_context: str = ""):
            del goal, frame, result
            assert "Order Placed" in host_context
            return {"done": True, "confidence": self.conf, "reason": "ORDER PLACED visible", "result": {"placed": True}}

    res_salv: dict[str, Any] = {}
    hist_s, st_s = run_task(
        desk_salv,
        _ExhaustedAfterSubmitPlanner(0.94),
        None,
        "Place the order",
        max_steps=1,
        verify=True,
        result_out=res_salv,
    )
    assert st_s == "done"
    assert res_salv["completion_salvaged"] is True
    assert res_salv["result"] == {"placed": True}
    assert hist_s[-1]["outcome"].get("salvaged") is True

    # Below 0.88 threshold (`0.81`) -> must NOT false-salvage!
    desk_low = _ApexSimDesktop()
    desk_low.on_after_click = _complete_order_on_click
    res_low: dict[str, Any] = {}
    _, st_low = run_task(
        desk_low,
        _ExhaustedAfterSubmitPlanner(0.81),
        None,
        "Place the order",
        max_steps=1,
        verify=True,
        result_out=res_low,
    )
    assert st_low == "max_steps"
    assert res_low["completion_salvaged"] is False


def test_bone4_interruptible_compound_actions_5step_login_and_midbatch_brake() -> None:
    # 1) 5-step `[click, type, click, type_secret, click]` static form login in 1 planner call!
    raw_5 = {
        "actions": [
            {"type": "click", "target": "Email input", "approx_box": [190, 254, 468, 306], "is_text_input": True},
            {"type": "type", "text": "fast@skydive.ai"},
            {"type": "click", "target": "Password input", "approx_box": [190, 332, 468, 384], "is_text_input": True},
            {"type": "type_secret", "field": "password"},
            {"type": "click", "target": "Login", "approx_box": [190, 436, 285, 488]},
        ]
    }
    extracted = extract_planned_actions(raw_5)
    assert len(extracted) == 5
    unpacked, was_comp = unpack_compound_actions([raw_5], plan_batch=3)
    assert was_comp is True and len(unpacked) == 5

    desk_fast = _ApexSimDesktop()
    approval_events: list[str] = []

    class _OneShotCompoundPlanner:
        def __init__(self) -> None:
            self.calls = 0

        def plan(self, *_a, **_kw):
            self.calls += 1
            if self.calls == 1:
                return raw_5
            return {"type": "done", "result": {"logged_in": True}}

    planner_1 = _OneShotCompoundPlanner()
    res_fast: dict[str, Any] = {}
    hist_f, st_f = run_task(
        desk_fast,
        planner_1,
        None,
        "Log into Automation Exercise",
        max_steps=10,
        plan_batch=1,
        verify=False,
        secret_resolver=lambda f, _c=None: ("FastPass#9", {"kind": "secret", "field": f}),
        approval_gate=lambda req: (approval_events.append(req["action_kind"]) or {"status": "approved"}),
        result_out=res_fast,
    )
    assert st_f == "done"
    assert planner_1.calls == 2  # 1 compound call for all 5 form steps + 1 call for `done`!
    assert res_fast["compound_batches"] == 1
    assert desk_fast.checkout_milestone is True
    assert [h["action"]["type"] for h in hist_f[:5]] == ["click", "type", "click", "type_secret", "click"]

    # 2) Mid-batch clean brake on `_abrupt_overlay` popup with exact partial ledger commit (`无损落账`)!
    desk_irq = _ApexSimDesktop()

    def _popup_after_email(d: _ApexSimDesktop, txt: str) -> None:
        if "irq@" in txt:
            d._abrupt_overlay = True

    desk_irq.on_after_type = _popup_after_email

    class _InterruptedCompoundPlanner:
        def __init__(self) -> None:
            self.calls = 0

        def plan(self, goal, frame, history, **_kw):
            del goal, frame
            self.calls += 1
            if self.calls == 1:
                return {
                    "actions": [
                        {"type": "click", "target": "Email input", "approx_box": [190, 254, 468, 306], "is_text_input": True},
                        {"type": "type", "text": "irq@skydive.ai"},
                        {"type": "click", "target": "Password input", "approx_box": [190, 332, 468, 384], "is_text_input": True},
                        {"type": "type", "text": "MUST_NEVER_TYPE_THIS"},
                    ]
                }
            # Verify partial ledger: steps 0 & 1 committed + step 2 `batch_interrupted`!
            assert [e["action"]["type"] for e in history] == ["click", "type", "batch_interrupted"]
            assert history[2]["action"]["reason"] == "abrupt_modal_overlay"
            assert history[2]["action"]["dropped_actions"] == ["click", "type"]
            return {"type": "done", "result": {"braked_cleanly": True}}

    hist_i, st_i = run_task(desk_irq, _InterruptedCompoundPlanner(), None, "Test mid-batch popup brake", max_steps=8, plan_batch=1, verify=False)
    assert st_i == "done"
    assert "MUST_NEVER_TYPE_THIS" not in desk_irq.typed_events
    assert desk_irq.pw_val == ""
    assert hist_i[2]["action"]["type"] == "batch_interrupted"

    # 3) Mid-batch clean brake on `dhash > 18` full-scene navigation jump!
    desk_nav = _ApexSimDesktop()
    desk_nav.email_val = "ready@skydive.ai"
    desk_nav.pw_val = "Ready#1"
    desk_nav._pil = desk_nav._render()

    class _NavJumpBatchPlanner:
        def __init__(self) -> None:
            self.calls = 0

        def plan(self, goal, frame, history, **_kw):
            del goal, frame
            self.calls += 1
            if self.calls == 1:
                return {
                    "actions": [
                        {"type": "click", "target": "Login", "approx_box": [190, 436, 285, 488]},
                        {"type": "click", "target": "Stale Post-Nav Button", "approx_box": [500, 500, 620, 550]},
                    ]
                }
            assert any(e["action"].get("type") == "batch_interrupted" for e in history)
            return {"type": "done", "result": {"ok": True}}

    hist_n, st_n = run_task(desk_nav, _NavJumpBatchPlanner(), None, "Navigate safely", max_steps=6, plan_batch=1, verify=False)
    assert st_n == "done"
    assert len(desk_nav.clicks) == 1  # Stale 2nd click was cancelled before firing!
    assert any(e["action"].get("type") == "batch_interrupted" for e in hist_n)
    assert compute_non_roi_dhash_jump(_draw_form_screen(), _draw_form_screen(checkout_milestone=True)) > 18


def test_bone4_golden_path_playbook_pruning_drift_vscr_reentry_and_static_await_ready(tmp_path: Path) -> None:
    # --- Part A: Static modal `await_ready` exits in `<2.8s` with `no_change_streak == 0` (#141) ---
    desk_gdpr = _ApexSimDesktop()
    desk_gdpr.gdpr_consent = True
    desk_gdpr._pil = desk_gdpr._render()

    class _GdprPlanner:
        def __init__(self) -> None:
            self.calls = 0

        def plan_batch(self, goal, frame, history, n=3, **_kw):
            del goal, frame, n
            self.calls += 1
            if self.calls == 1:
                return [{"type": "await_ready", "target": "login form fields", "timeout_s": 25}]
            if self.calls == 2:
                assert history[0]["outcome"]["reason"] == "static_screen_settled_no_spinner"
                assert history[0]["outcome"]["no_change_streak"] == 0
                return [{"type": "click", "target": "Consent", "approx_box": [505, 579, 630, 635]}]
            return [{"type": "done", "result": {"ok": True}}]

    t0 = time.time()
    hist_g, st_g = run_task(desk_gdpr, _GdprPlanner(), None, "Dismiss GDPR consent", max_steps=6, verify=False)
    elapsed_g = time.time() - t0
    assert st_g == "done"
    assert elapsed_g < 3.2
    assert hist_g[0]["outcome"]["no_change_streak"] == 0
    assert desk_gdpr.gdpr_consent is False

    # --- Part B: Golden-Path Playbook Pruning (`compile_playbook_from_run`) ---
    img_consent = _draw_form_screen(gdpr_consent=True)
    img_login = _draw_form_screen()
    img_typed = _draw_form_screen(email_text="alice@acme.com")
    messy_history = [
        {"step": 0, "action": {"type": "await_ready", "target": "login form"}, "outcome": {"changed": False, "ready": False, "reason": "static_screen_settled_no_spinner"}},
        {"step": 1, "action": {"type": "click", "target": "Consent"}, "grounded": {"box": {"left": 0.505, "top": 0.579, "right": 0.630, "bottom": 0.635}, "x": 775.0, "y": 466.0}, "outcome": {"changed": True}},
        {"step": 2, "action": {"type": "click", "target": "Dead whitespace"}, "grounded": {"box": {"left": 0.05, "top": 0.15, "right": 0.10, "bottom": 0.20}, "x": 90.0, "y": 130.0}, "outcome": {"changed": False}},
        {"step": 3, "action": {"type": "click", "target": "Submit"}, "grounded": {"box": {"left": 0.71, "top": 0.43, "right": 0.85, "bottom": 0.49}, "x": 1070.0, "y": 355.0}, "outcome": {"changed": False, "vetoed": True, "error": "destructive_click_veto:delete_account"}},
        {"step": 4, "action": {"type": "click", "target": "Close Ad vignette"}, "grounded": {"box": {"left": 0.90, "top": 0.08, "right": 0.94, "bottom": 0.12}, "x": 1250.0, "y": 76.0}, "outcome": {"changed": True}},
        {"step": 5, "action": {"type": "click", "target": "Email Address input", "is_text_input": True}, "grounded": {"box": {"left": 0.190, "top": 0.254, "right": 0.468, "bottom": 0.306}, "x": 420.0, "y": 215.0}, "outcome": {"changed": True}},
        {"step": 6, "action": {"type": "click", "target": "Email Address input", "is_text_input": True}, "grounded": {"box": {"left": 0.190, "top": 0.254, "right": 0.468, "bottom": 0.306}, "x": 430.0, "y": 216.0}, "outcome": {"changed": True}},
        {"step": 7, "action": {"type": "type", "text": "alice@acme.com"}, "outcome": {"changed": False, "error": "unfocused_typing"}},
        {"step": 8, "action": {"type": "type", "text": "alice@acme.com"}, "outcome": {"changed": True}},
        {"step": 9, "action": {"type": "click", "target": "Password input", "is_text_input": True}, "grounded": {"box": {"left": 0.190, "top": 0.332, "right": 0.468, "bottom": 0.384}, "x": 420.0, "y": 275.0}, "outcome": {"changed": True}},
        {"step": 10, "action": {"type": "type", "text": "Pass#7788"}, "outcome": {"changed": True}},
        {"step": 11, "action": {"type": "click", "target": "Login"}, "grounded": {"box": {"left": 0.190, "top": 0.436, "right": 0.285, "bottom": 0.488}, "x": 325.0, "y": 355.0}, "outcome": {"changed": True}},
        {"step": 12, "action": {"type": "done", "result": {"ok": True}}, "outcome": {"done_check": 0.96}},
    ]
    step_imgs = {
        1: img_consent,
        5: img_login,
        6: img_login,
        9: img_typed,
        11: img_typed,
    }
    pb = compile_playbook_from_run(
        "automationexercise.com",
        "Log in as 'alice@acme.com' with 'Pass#7788'",
        messy_history,
        step_images=step_imgs,
        viewport=(1366, 768),
    )
    assert pb is not None
    compiled_ops = [(s["op"], s.get("target_template", ""), bool(s.get("optional"))) for s in pb["steps"]]
    # Failed `await_ready`, dead click, vetoed click, Close Ad detour, duplicate input re-click, and unfocused `type`
    # are ALL pruned, while EU GDPR `Consent` (`optional=True`) + clean causal steps remain!
    assert compiled_ops == [
        ("visual_click", "Consent", True),
        ("visual_click", "Email Address input", False),
        ("type", "", False),
        ("visual_click", "Password input", False),
        ("type", "", False),
        ("visual_click", "Login", False),
    ]

    # --- Part C: `+90px` Sticky Ad Vertical Drift `VSCR` Hit + 1-Turn Modal Heal & Re-Entry ---
    store = TaskStore(tmp_path / "vscr_drift.db")
    store.save_playbook(pb, tenant_id="default")

    # 1) Pure 0-Token VSCR hit despite `+90px` sticky ad vertical shift (and GDPR Consent absent -> skipped cleanly!)
    desk_shifted = _ApexSimDesktop(y_shift=90)
    res_vscr: dict[str, Any] = {}

    class _ZeroCallPlanner:
        def plan(self, *_a, **_kw):
            raise AssertionError("Planner must NOT be called on 0-Token drift-tolerant VSCR hit!")

    hist_v, st_v = run_task(
        desk_shifted,
        _ZeroCallPlanner(),
        None,
        "Log in as 'bob@acme.com' with 'Secret#42'",
        site="automationexercise.com",
        store=store,
        verify=False,
        result_out=res_vscr,
    )
    assert st_v == "done"
    assert res_vscr["playbook_hit"] is True
    assert desk_shifted.email_val == "bob@acme.com"
    assert desk_shifted.checkout_milestone is True
    assert len(hist_v) == 5

    # 2) Genuine A/B modal blocks initial VSCR -> 1-step DeepSeek heal (`SemanticSOP`) -> instant `find_reentry_step`!
    desk_heal = _ApexSimDesktop(y_shift=0)
    # Put an unexpected blocking modal (dark backdrop composer) on frame 0 that `Consent` doesn't match and `Email` misses
    desk_heal.modal_composer_open = True
    desk_heal._pil = desk_heal._render()

    class _OneTurnModalHealPlanner:
        def __init__(self) -> None:
            self.calls = 0

        def plan_batch(self, goal, frame, history, n=3, **kw):
            del goal, frame, history, n
            self.calls += 1
            assert "Visual playbook paused" in str(kw.get("hint") or "")
            # Click `Post` (`865..995, 465..505`) to close the blocking modal in 1 step -> VSCR re-enters immediately!
            return [{"type": "click", "target": "Close modal", "approx_box": [633, 605, 728, 657]}]

    heal_planner = _OneTurnModalHealPlanner()
    res_re: dict[str, Any] = {}
    _, st_re = run_task(
        desk_heal,
        heal_planner,
        None,
        "Log in as 'carol@acme.com' with 'HealPass#7'",
        site="automationexercise.com",
        store=store,
        verify=False,
        result_out=res_re,
    )
    assert st_re == "done"
    assert heal_planner.calls == 1  # ONLY 1 recovery LLM call; remaining 5 form steps ran via 0-Token VSCR re-entry!
    assert res_re["playbook_reentry"] is True
    assert desk_heal.email_val == "carol@acme.com"
    assert desk_heal.checkout_milestone is True


def test_agents_md_rule3_append_only_byte_identical_prefix_across_compound_and_cues(monkeypatch) -> None:
    """Verify `AGENTS.md` #3 SACRED Append-Only prefix invariant across compound batches, interrupts & terminal cues."""
    captured_payloads: list[dict[str, Any]] = []
    scripted_json_replies: list[dict[str, Any]] = [
        # Turn 1: Compound 4-step batch (gets interrupted after step 1 by `_abrupt_overlay`!)
        {
            "actions": [
                {"type": "click", "target": "Email input", "approx_box": [190, 254, 468, 306], "is_text_input": True},
                {"type": "type", "text": "cache@skydive.ai"},
                {"type": "click", "target": "Password input", "approx_box": [190, 332, 468, 384], "is_text_input": True},
                {"type": "type", "text": "CancelledTail"},
            ]
        },
        # Turn 2: Fill password & click Login -> triggers `[TERMINAL_CUE_DETECTED: ...]`!
        {
            "actions": [
                {"type": "click", "target": "Password input", "approx_box": [190, 332, 468, 384], "is_text_input": True},
                {"type": "type", "text": "CachePass#1"},
                {"type": "click", "target": "Login", "approx_box": [190, 436, 285, 488]},
            ]
        },
        # Turn 3: Inspect via `zoom` crop (`extra_frame` attached on next turn)
        {"type": "zoom", "approx_box": [100, 100, 600, 400]},
        # Turn 4: Emit `done` after seeing `[TERMINAL_CUE_DETECTED: ...]`
        {"type": "done", "result": {"ok": True}},
    ]

    class _FakeResp:
        status_code = 200

        def __init__(self, reply_obj: dict[str, Any]) -> None:
            self._reply_obj = reply_obj

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return {
                "choices": [{
                    "finish_reason": "stop",
                    "message": {
                        "role": "assistant",
                        "content": json.dumps(self._reply_obj),
                    },
                }],
                "usage": {
                    "prompt_tokens": 1200,
                    "completion_tokens": 45,
                    "prompt_cache_hit_tokens": 1140,
                    "prompt_cache_miss_tokens": 60,
                },
            }

    planner = DeepSeekPlanner(api_key="test-key", protocol="openai", reasoning_effort="low")

    def _fake_post(_url: str, *, headers: dict, json: dict, timeout: float):
        del headers, timeout
        captured_payloads.append(__import__("json").loads(__import__("json").dumps(json)))
        return _FakeResp(scripted_json_replies.pop(0))

    monkeypatch.setattr(planner.session, "post", _fake_post)

    desk = _ApexSimDesktop()

    def _fire_once(d: _ApexSimDesktop, txt: str) -> None:
        if txt == "cache@skydive.ai" and not hasattr(d, "_fired_cache_ov"):
            d._fired_cache_ov = True  # type: ignore[attr-defined]
            d._abrupt_overlay = True

    desk.on_after_type = _fire_once

    hist, status = run_task(
        desk,
        planner,
        None,
        "Log in and proceed to checkout (done when Checkout is shown)",
        max_steps=14,
        plan_batch=1,
        verify=False,
    )
    assert status == "done"
    assert len(captured_payloads) == 4
    assert any((e.get("outcome") or {}).get("terminal_cue") for e in hist)

    for idx, payload in enumerate(captured_payloads):
        msgs = payload["messages"]
        # 1) `max_tokens=8192` & `effort="low"` preserved when thinking is enabled (`AGENTS.md` #8)
        assert payload["max_tokens"] == 8192
        assert payload["reasoning_effort"] == "low"
        # 2) `SYSTEM` (`msgs[0]`) is 100% static across every turn!
        assert msgs[0] == {"role": "system", "content": SYSTEM}
        assert len(msgs) == 2 and msgs[1]["role"] == "user"
        user_blocks = msgs[1]["content"]
        assert isinstance(user_blocks, list) and len(user_blocks) >= 3

        # 3) First block (`anchor`: Goal + static task header) is pure text and 100% immutable across all turns!
        assert user_blocks[0]["type"] == "text"
        assert user_blocks[0] == captured_payloads[0]["messages"][1]["content"][0]

        # 4) ALL text blocks come strictly BEFORE `image_url`, and `<=1024x600` JPEG `image_url` is strictly LAST!
        first_img_i = next(i for i, b in enumerate(user_blocks) if b.get("type") == "image_url")
        text_blocks = user_blocks[:first_img_i]
        img_blocks = user_blocks[first_img_i:]
        assert all(b.get("type") == "text" for b in text_blocks)
        assert all(b.get("type") == "image_url" for b in img_blocks)
        assert len(img_blocks) in (1, 2)  # 2 only on Turn 4 when `zoom` crop is attached alongside screenshot
        for ib in img_blocks:
            b64 = ib["image_url"]["url"].split(",", 1)[1]
            im_dec = Image.open(BytesIO(__import__("base64").b64decode(b64)))
            assert im_dec.width <= 1024 and im_dec.height <= 600

        # 5) Strict Append-Only byte-identical prefix invariant (`AGENTS.md` #3):
        #    Every completed 4-step chunk stays 100% block-identical AND the serialized `anchor + step_chunks`
        #    UTF-8 byte stream on Turn `idx` strictly starts with Turn `idx-1`'s byte-for-byte!
        if idx > 0:
            prev_blocks = captured_payloads[idx - 1]["messages"][1]["content"]
            prev_first_img = next(i for i, b in enumerate(prev_blocks) if b.get("type") == "image_url")
            prev_frozen_prefix = prev_blocks[: prev_first_img - 1]
            cur_frozen_prefix = text_blocks[:-1]
            if len(prev_frozen_prefix) > 1:
                assert cur_frozen_prefix[: len(prev_frozen_prefix) - 1] == prev_frozen_prefix[:-1]
            prev_bytes = "\n".join(b["text"] for b in prev_frozen_prefix).encode("utf-8")
            cur_bytes = "\n".join(b["text"] for b in cur_frozen_prefix).encode("utf-8")
            assert len(cur_bytes) > len(prev_bytes)
            assert cur_bytes.startswith(prev_bytes)

            joined_text = "\n".join(b["text"] for b in text_blocks)
            assert "batch_interrupted" in joined_text
            if idx >= 2:
                assert "[TERMINAL_CUE_DETECTED:" in joined_text


def test_live_nl_calibration_h2_ibeam_veto_reentry_guard_and_steady_low_cache() -> None:
    """Regression suite for #148 live NL benchmark calibration findings."""
    from sky.orchestrator import _has_editable_input_box_geometry

    # 1) Static `<h2>Login to your account</h2>` emitting X11 `cursor_shape() == 'ibeam'` with 0 focus-ring diff
    #    MUST be rejected (`unfocused_typing == 0`) with zero blind keystrokes!
    class _H2IbeamTrapDesk(_ApexSimDesktop):
        def cursor_shape(self) -> str:
            # Browsers emit `ibeam` (`cursor: text`) over static `<h2>Login to your account</h2>` (`y=142..176`)!
            if 255 <= self.x <= 520 and 142 <= self.y <= 176:
                return "ibeam"
            return super().cursor_shape()

    desk_h2 = _H2IbeamTrapDesk()
    h2_box = [255 / 1366.0, 142 / 768.0, 520 / 1366.0, 176 / 768.0]
    email_box = [260 / 1366.0, 195 / 768.0, 640 / 768.0 if False else 640 / 1366.0, 235 / 768.0]
    assert _has_editable_input_box_geometry(desk_h2.get_pil_image(), h2_box) is False
    assert _has_editable_input_box_geometry(desk_h2.get_pil_image(), email_box) is True

    class _H2MisaimPlanner:
        def __init__(self) -> None:
            self.calls = 0

        def plan_batch(self, goal, frame, history, n=3, **_kw):
            del goal, frame, history, n
            self.calls += 1
            if self.calls == 1:
                # Batch aims at static `<h2>Login to your account</h2>` (`[187, 185, 380, 229]`) + `type`!
                return [
                    {"type": "click", "target": "Email input", "approx_box": [187, 185, 380, 229], "is_text_input": True},
                    {"type": "type", "text": "NEVER_BLIND_TYPE_INTO_H2"},
                ]
            if self.calls == 2:
                # Separate follow-up `type` while cursor still sits on `<h2>` (`ibeam`) -> MUST also hard-block!
                return [{"type": "type", "text": "STILL_BLOCKED_ON_H2"}]
            if self.calls == 3:
                # Now aim at real bordered `<input>` (`[190, 254, 468, 306]`) -> succeeds!
                return [
                    {"type": "click", "target": "Email input", "approx_box": [190, 254, 468, 306], "is_text_input": True},
                    {"type": "type", "text": "real@skydive.ai"},
                ]
            return [{"type": "done", "result": {"ok": True}}]

    res_h2: dict[str, Any] = {}
    hist_h2, st_h2 = run_task(desk_h2, _H2MisaimPlanner(), None, "Type email", max_steps=10, verify=False, result_out=res_h2)
    assert st_h2 == "done"
    assert desk_h2.typed_events == ["real@skydive.ai"]  # ZERO blind keystrokes on `<h2>`!
    assert res_h2["tombstones_recorded"] >= 1
    assert res_h2["input_focus_blocks"] >= 1
    assert not any((e.get("outcome") or {}).get("error") == "unfocused_typing" for e in hist_h2)

    # 2) `find_reentry_step` MUST NEVER jump over unexecuted `Email -> Password -> Login` straight to global navbar `Products`!
    nav_login_img = _draw_form_screen()
    dr_nav = ImageDraw.Draw(nav_login_img)
    dr_nav.rectangle((560, 52, 690, 88), fill=(255, 255, 255), outline=(90, 100, 120), width=2)
    dr_nav.text((582, 60), "Products", fill=(20, 25, 35), font=_font(18))

    img_consent = _draw_form_screen(gdpr_consent=True)
    pb_hist = [
        {"step": 0, "action": {"type": "click", "target": "Consent"}, "grounded": {"box": {"left": 0.505, "top": 0.579, "right": 0.630, "bottom": 0.635}, "x": 775.0, "y": 466.0}, "outcome": {"changed": True}},
        # Mis-aimed input click followed by `unfocused_typing` + repeated `Login` clicks -> MUST be pruned!
        {"step": 1, "action": {"type": "click", "target": "Email input", "is_text_input": True}, "grounded": {"box": {"left": 0.187, "top": 0.185, "right": 0.380, "bottom": 0.229}, "x": 368.0, "y": 158.0}, "outcome": {"changed": True}},
        {"step": 2, "action": {"type": "type", "text": "u@test.com"}, "outcome": {"changed": False, "error": "unfocused_typing"}},
        {"step": 3, "action": {"type": "click", "target": "Email input", "is_text_input": True}, "grounded": {"box": {"left": 0.190, "top": 0.254, "right": 0.468, "bottom": 0.306}, "x": 420.0, "y": 215.0}, "outcome": {"changed": True}},
        {"step": 4, "action": {"type": "type", "text": "u@test.com"}, "outcome": {"changed": True}},
        {"step": 5, "action": {"type": "click", "target": "Password input", "is_text_input": True}, "grounded": {"box": {"left": 0.190, "top": 0.332, "right": 0.468, "bottom": 0.384}, "x": 420.0, "y": 275.0}, "outcome": {"changed": True}},
        {"step": 6, "action": {"type": "type", "text": "Pass#1"}, "outcome": {"changed": True}},
        {"step": 7, "action": {"type": "click", "target": "Login button"}, "grounded": {"box": {"left": 0.190, "top": 0.436, "right": 0.285, "bottom": 0.488}, "x": 322.0, "y": 354.0}, "outcome": {"changed": True}},
        {"step": 8, "action": {"type": "click", "target": "orange Login button"}, "grounded": {"box": {"left": 0.190, "top": 0.436, "right": 0.285, "bottom": 0.488}, "x": 325.0, "y": 355.0}, "outcome": {"changed": True}},
        {"step": 9, "action": {"type": "click", "target": "Products top nav link"}, "grounded": {"box": {"left": 0.410, "top": 0.068, "right": 0.505, "bottom": 0.115}, "x": 625.0, "y": 70.0}, "outcome": {"changed": True}},
    ]
    pb_nav = compile_playbook_from_run(
        "automationexercise.com",
        "Log in as 'u@test.com' with 'Pass#1' and open Products",
        pb_hist,
        step_images={0: img_consent, 3: nav_login_img, 5: nav_login_img, 8: nav_login_img, 9: nav_login_img},
        viewport=(1366, 768),
    )
    assert pb_nav is not None
    # Verify Step 1 (`<h2>` click before `unfocused_typing`) and duplicate `Login button` click were BOTH pruned!
    nav_targets = [s.get("target_template", s["op"]) for s in pb_nav["steps"]]
    assert nav_targets == ["Consent", "Email input", "type", "Password input", "type", "orange Login button", "Products top nav link"]

    desk_re = _ApexSimDesktop()
    desk_re._pil = nav_login_img
    re_idx = ReflexRunner().find_reentry_step(
        desk_re,
        pb_nav,
        {"p0": "u@test.com", "p1": "Pass#1"},
        from_step=0,
        goal="Log in as 'u@test.com' with 'Pass#1' and open Products",
    )
    # Must re-enter at `PB[1]` (`Email input`), NEVER skipping login to `PB[6]` (`Products top nav link`)!
    assert re_idx == 1
    assert "never `type_secret`" in SYSTEM


def test_round2_nl_cssv_pill_stopwords_hybrid_anticorruption_poll_and_tcp_retry(monkeypatch) -> None:
    """Regression suite for #153 NL n=5 Round-1 micro-fixes."""
    import requests
    from sky.playbook import _same_semantic_button_click
    from sky.skills import check_lexical_antonym_and_label

    img_consent = _draw_form_screen(gdpr_consent=True)
    tight_pill_box = {"left": 0.5615, "top": 0.8034, "right": 0.6010, "bottom": 0.8164}

    # 1a) Noisy 2..4 char OCR (`"ag feat"`) on a tight 10px colored pill MUST NOT self-veto `Consent`!
    ok_noise, _ = check_lexical_antonym_and_label(
        img_consent,
        tight_pill_box,
        "blue Consent button in the cookie consent dialog",
        ocr_fn=lambda _c: "ag feat",
    )
    assert ok_noise is True

    # 1b) Explicit antonym (`"Manage options"` / `"Reject"`) next to `Consent` MUST still be hard-vetoed!
    ok_manage, reason_manage = check_lexical_antonym_and_label(
        img_consent,
        tight_pill_box,
        "blue Consent button in the cookie consent dialog",
        ocr_fn=lambda _c: "Manage options",
    )
    assert ok_manage is False and "destructive_antonym_veto:manage" in reason_manage

    # 2a) Planner recovery click (`reflex` absent) + adjacent `reflex=True` step MUST NEVER collapse!
    e_planner = {
        "step": 8,
        "action": {"type": "click", "target": "View Cart link inside Added! modal"},
        "grounded": {"box": {"left": 0.44, "top": 0.50, "right": 0.54, "bottom": 0.54}},
        "outcome": {"changed": True},
    }
    e_reflex = {
        "step": 9,
        "action": {"type": "click", "target": "View Cart link inside Added! modal", "reflex": True},
        "grounded": {"box": {"left": 0.44, "top": 0.53, "right": 0.54, "bottom": 0.57}},
        "outcome": {"changed": True, "reflex": True},
    }
    assert _same_semantic_button_click(e_planner, e_reflex) is False

    # 2b) Short `0.35s x 4` render poll in `ReflexRunner.run` catches delayed `Proceed To Checkout` without handoff!
    img_step1 = _draw_form_screen(email_text="buyer@acme.com", pw_masked="Pass1")
    img_blank_load = Image.new("RGB", (1366, 768), (249, 250, 252))
    pb_two = compile_playbook_from_run(
        "automationexercise.com",
        "Submit login",
        [
            {"step": 0, "action": {"type": "click", "target": "Email input", "is_text_input": True}, "grounded": {"box": {"left": 0.190, "top": 0.254, "right": 0.468, "bottom": 0.306}, "x": 420.0, "y": 215.0}, "outcome": {"changed": True}},
            {"step": 1, "action": {"type": "click", "target": "Login"}, "grounded": {"box": {"left": 0.190, "top": 0.436, "right": 0.285, "bottom": 0.488}, "x": 325.0, "y": 355.0}, "outcome": {"changed": True}},
        ],
        step_images={0: img_step1, 1: img_step1},
        viewport=(1366, 768),
    )
    assert pb_two is not None

    class _DelayedRenderDesk(_ApexSimDesktop):
        def __init__(self) -> None:
            super().__init__()
            self.email_val = "buyer@acme.com"
            self.pw_val = "Pass1"
            self._pil = self._render()
            self._sleeps = 0
            self._after_first_click = False

        def click(self, tx: float, ty: float, **_kw: Any) -> None:
            super().click(tx, ty, **_kw)
            if len(self.clicks) == 1:
                self._after_first_click = True

        def _sleep(self, _s: float) -> None:
            self._sleeps += 1
            if self._sleeps >= 2:
                self._after_first_click = False

        def get_pil_image(self) -> Image.Image:
            if self._after_first_click:
                return img_blank_load.copy()
            return super().get_pil_image()

    d_poll = _DelayedRenderDesk()
    st_p, hist_p, _ = ReflexRunner().run(d_poll, pb_two, {})
    assert st_p == "done" and len(hist_p) == 2

    # 3) `DeepSeekPlanner._post_json_with_retry` recovers cleanly from `ChunkedEncodingError`!
    monkeypatch.setattr("sky.planner_deepseek.time.sleep", lambda _s: None)
    pl_retry = DeepSeekPlanner(api_key="test-key", protocol="openai", reasoning_effort="low")
    post_attempts = {"n": 0}

    class _OkResp:
        status_code = 200

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return {
                "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": '{"type":"done"}'}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 10},
            }

    def _flaky_post(*_a, **_kw):
        post_attempts["n"] += 1
        if post_attempts["n"] == 1:
            raise requests.exceptions.ChunkedEncodingError("Response ended prematurely")
        return _OkResp()

    monkeypatch.setattr(pl_retry.session, "post", _flaky_post)
    act_out = pl_retry.plan("Check done", prepare_planner_jpeg(img_step1, max_width=1024, quality=78), [])
    assert act_out["type"] == "done"
    assert post_attempts["n"] == 2
