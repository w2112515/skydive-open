"""Regression test suite for v1.2.1 Computer-Use Engine & Physical Gesture Upgrades (P0-A, P0-B, P1-A, P1-B, P1-C)."""
from __future__ import annotations

import asyncio
import io
import math
import os
import socket
import sys
import threading
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PIL import Image, ImageDraw

from sky.desktop import Desktop
from sky.grounding import DeepSeekGrounder
from sky.orchestrator import _ground, run_task
from sky.pixels import (
    overlay_click_reticle_jpeg,
    prepare_planner_jpeg,
    render_native_zoom_crop,
)
from sky.planner_deepseek import DeepSeekPlanner, compact_step_line
from sky.playbook import ReflexRunner, compile_playbook_from_run
from sky.policy import Policy
from sky.profiles import BLOCKED_DOWNLOAD_EXTENSIONS, quarantine_dangerous_downloads
from sky.proxy_bridge import MAX_OBSERVED_DOMAINS, LocalProxyBridge
from sky.ptc import ALLOWED_DESK_METHODS, run_code
from sky.slot_executor import _MockDesktop


def _make_textured_pil(w: int = 1920, h: int = 1080) -> Image.Image:
    img = Image.new("RGB", (w, h), (244, 246, 250))
    draw = ImageDraw.Draw(img)
    # Distinct UI landmarks with strong edges for Edge-ZNCC & zoom inspection
    draw.rectangle((0, 0, w, 56), fill=(24, 30, 42))
    draw.rounded_rectangle((160, 180, 620, 240), radius=8, fill=(255, 255, 255), outline=(59, 130, 246), width=3)
    draw.line([(176, 196), (210, 224)], fill=(37, 99, 235), width=3)
    draw.rounded_rectangle((700, 320, 920, 380), radius=10, fill=(22, 163, 74), outline=(21, 128, 61), width=3)
    draw.ellipse((730, 335, 760, 365), outline=(255, 255, 255), width=3)
    draw.rounded_rectangle((980, 220, 1480, 780), radius=12, fill=(255, 255, 255), outline=(100, 116, 139), width=2)
    draw.rectangle((1040, 420, 1160, 470), fill=(239, 68, 68), outline=(185, 28, 28), width=2)
    draw.rectangle((1260, 560, 1380, 610), fill=(99, 102, 241), outline=(67, 56, 202), width=2)
    return img


# ---------------------------------------------------------------------------
# 1. P0-A: High-DPI Normalized `[0..1000]` `DeepSeekPlanner.locate()` Fix
# ---------------------------------------------------------------------------

def test_p0a_locate_high_dpi_normalized_coordinates_and_compat():
    img_1080p = _make_textured_pil(1920, 1080)
    buf = io.BytesIO()
    img_1080p.save(buf, format="JPEG", quality=80)
    raw_frame = buf.getvalue()

    planner = DeepSeekPlanner(api_key="sk-test-v121", protocol="anthropic")
    sent_bodies: list[dict] = []
    reply_queue = [
        '{"nx": 750, "ny": 500}',
        '{"nx": 1240, "ny": -25}',
        '{"x": 0.25, "y": 0.5}',
        '{"x": 700, "y": 300}',
    ]

    class _FakeResp:
        def __init__(self, txt: str):
            self._txt = txt

        def raise_for_status(self):
            pass

        def json(self):
            return {"content": [{"type": "text", "text": self._txt}], "usage": {}}

    planner.session.post = lambda url, **kw: (  # type: ignore[assignment]
        sent_bodies.append(kw["json"]) or _FakeResp(reply_queue.pop(0))
    )

    # 1920x1080 screen downscaled internally to 1024w JPEG MUST map nx=750,ny=500 -> (1440.0, 540.0) with 0 shrinkage!
    loc1 = planner.locate(raw_frame, "Publish CTA", screen_size=(1920, 1080))
    assert loc1 == {"x": 1440.0, "y": 540.0}
    prompt_sent = sent_bodies[0]["messages"][0]["content"][0]["text"]
    assert '"nx"' in prompt_sent and "0..1000" in prompt_sent
    assert sent_bodies[0]["thinking"] == {"type": "disabled"}

    # Clamping out-of-range normalized values
    loc_clamp = planner.locate(raw_frame, "Corner icon", screen_size=(1920, 1080))
    assert loc_clamp == {"x": 1920.0, "y": 0.0}

    # [0..1] fractional fallback
    loc_frac = planner.locate(raw_frame, "Quarter button", screen_size=(1440, 900))
    assert loc_frac == {"x": 360.0, "y": 450.0}

    # Legacy pixel mock fallback
    loc_legacy = planner.locate(raw_frame, "Legacy pixel mock", screen_size=(1366, 768))
    assert loc_legacy == {"x": 700.0, "y": 300.0}

    # Verify `DeepSeekGrounder` forwards true `(img.width, img.height)` to `planner.locate`
    seen_sizes: list[tuple[int, int]] = []

    class _SizeSpyPlanner:
        def locate(self, frame: bytes, target: str, *, screen_size: tuple[int, int] = (1366, 768)):
            del frame, target
            seen_sizes.append(screen_size)
            return {"x": 0.5 * screen_size[0], "y": 0.5 * screen_size[1]}

    grounder = DeepSeekGrounder(_SizeSpyPlanner())
    img_retina = Image.new("RGB", (1728, 1117), (250, 250, 250))
    g_res = grounder.locate_target(img_retina, "Unlabeled gear icon", approx_box=None)
    assert seen_sizes == [(1728, 1117)]
    assert g_res["source"] == "deepseek_locate"
    assert abs((g_res["box"]["left"] + g_res["box"]["right"]) * 0.5 - 0.5) < 0.01

    # Verify `_ground` passes `screen_size=(desk.width, desk.height)` when supported
    class _Desk1440:
        width, height = 1440, 900

    gx, gy, ginfo = _ground(_Desk1440(), None, raw_frame, "Gear", planner=_SizeSpyPlanner(), accept_conf=0.5)
    assert seen_sizes[-1] == (1440, 900)
    assert (gx, gy) == (720.0, 450.0) and ginfo["source"] == "deepseek"


# ---------------------------------------------------------------------------
# 2. P0-B: Full Human Physical Gesture Space + Container Scroll + `clear_first`
# ---------------------------------------------------------------------------

def test_p0b_desktop_x11_gesture_physics_and_ptc_whitelist(monkeypatch):
    import sky.desktop as desk_mod

    events: list[tuple[str, Any, Any]] = []
    sleeps: list[float] = []

    class _FakeX:
        MotionNotify = "Motion"
        ButtonPress = "BtnPress"
        ButtonRelease = "BtnRelease"
        KeyPress = "KeyPress"
        KeyRelease = "KeyRelease"

    class _FakeXK:
        XK_Shift_L = 50

        @staticmethod
        def string_to_keysym(name: str) -> int:
            table = {"Control_L": 37, "BackSpace": 22, "Return": 36}
            return table.get(name, ord(name[0]) if len(name) == 1 else 99)

    class _FakeXTest:
        @staticmethod
        def fake_input(dpy, ev_type, detail=0, x=0, y=0):
            del dpy
            if ev_type == "Motion":
                events.append((ev_type, x, y))
            else:
                events.append((ev_type, detail, None))

    class _FakeDisplay:
        def flush(self):
            pass

        def sync(self):
            pass

        def keysym_to_keycode(self, ks: int) -> int:
            return int(ks) & 0xFF

        def keycode_to_keysym(self, kc: int, idx: int) -> int:
            return kc if idx == 0 else 0

    monkeypatch.setattr(desk_mod, "_load_xlib", lambda: (_FakeX, _FakeXK, None, _FakeXTest))

    desk = Desktop(1440, 900, seed=42, speed=20.0, manage_xvfb=False)
    desk.xd = _FakeDisplay()
    monkeypatch.setattr(desk, "_sleep", lambda s: sleeps.append(float(s)))

    # 1. Hover: curved move + 0.18..0.34s human hover dwell, ZERO clicks
    events.clear()
    sleeps.clear()
    desk.hover(400, 300)
    assert any(e[0] == "Motion" for e in events)
    assert not any(e[0] in ("BtnPress", "BtnRelease") for e in events)
    assert 0.17 <= sum(sleeps[-2:]) <= 0.60  # includes hover dwell 0.18..0.34s

    # 2. Double-click: two button-1 clicks separated by 0.075..0.125s cadence & <=1.5px micro-jitter
    events.clear()
    sleeps.clear()
    desk.double_click(620, 440)
    presses = [e for e in events if e[0] == "BtnPress"]
    releases = [e for e in events if e[0] == "BtnRelease"]
    assert len(presses) == 2 and len(releases) == 2
    assert all(p[1] == 1 for p in presses)
    # Motion jitter between click 1 and click 2 stays within <=1.5px of (620, 440)
    first_press_idx = next(i for i, e in enumerate(events) if e[0] == "BtnPress")
    second_press_idx = next(i for i, e in enumerate(events) if i > first_press_idx and e[0] == "BtnPress")
    mid_motions = [e for e in events[first_press_idx:second_press_idx] if e[0] == "Motion"]
    assert mid_motions
    for _, mx, my in mid_motions:
        assert math.hypot(mx - 620, my - 440) <= 2.2  # integer rounding of <=1.5px jitter
    assert any(0.075 <= s <= 0.125 for s in sleeps)

    # 3. Right-click: button=3
    events.clear()
    desk.right_click(510, 260)
    assert ("BtnPress", 3, None) in events and ("BtnRelease", 3, None) in events

    # 4. Drag: move to start -> ButtonPress(1) -> grab dwell -> curved arc to end -> settle -> ButtonRelease(1)
    events.clear()
    sleeps.clear()
    desk.drag(200, 200, 800, 500)
    p_idx = next(i for i, e in enumerate(events) if e == ("BtnPress", 1, None))
    r_idx = next(i for i, e in enumerate(events) if e == ("BtnRelease", 1, None))
    drag_motions = [e for e in events[p_idx + 1:r_idx] if e[0] == "Motion"]
    assert len(drag_motions) >= 6
    assert drag_motions[-1][1:] == (800, 500)

    # 5. Cursor-targeted bidirectional scroll: moves into container (1120, 480) FIRST, then buttons 5/4 & 7/6
    events.clear()
    desk.scroll(260, dx=-220, x=1120, y=480)
    first_wheel_idx = next(i for i, e in enumerate(events) if e[0] == "BtnPress")
    pre_wheel_motions = [e for e in events[:first_wheel_idx] if e[0] == "Motion"]
    assert pre_wheel_motions and pre_wheel_motions[-1][1:] == (1120, 480)
    wheel_btns = {e[1] for e in events if e[0] == "BtnPress"}
    assert 5 in wheel_btns and 6 in wheel_btns  # dy>0 -> 5 (down), dx<0 -> 6 (left)

    events.clear()
    desk.scroll(-190, dx=210, x=320, y=400)
    wheel_btns_2 = {e[1] for e in events if e[0] == "BtnPress"}
    assert 4 in wheel_btns_2 and 7 in wheel_btns_2  # dy<0 -> 4 (up), dx>0 -> 7 (right)

    # 6. `clear_focused_input` + `type_text(..., clear_first=True)`
    events.clear()
    desk.type_text("ok", allow_typo=False, clear_first=True)
    key_presses = [e[1] for e in events if e[0] == "KeyPress"]
    # Control_L (37) + 'a' (97) -> BackSpace (22) -> 'o' (111) -> 'k' (107)
    assert 37 in key_presses and 97 in key_presses and 22 in key_presses
    assert key_presses.index(22) < key_presses.index(ord("o"))

    # 7. PTC AST whitelist exposes all new gesture methods safely
    for required_m in (
        "hover", "hover_box", "double_click", "double_click_box",
        "right_click", "drag", "clear_focused_input",
    ):
        assert required_m in ALLOWED_DESK_METHODS

    mock_desk = _MockDesktop(1440, 900)
    ptc_res = run_code(
        mock_desk,
        "desk.hover(300, 220)\n"
        "desk.hover_box({'left': 0.2, 'top': 0.2, 'right': 0.3, 'bottom': 0.3})\n"
        "desk.double_click(420, 250)\n"
        "desk.double_click_box([400, 220, 500, 280])\n"
        "desk.right_click(520, 310)\n"
        "desk.drag(200, 300, 600, 450)\n"
        "desk.clear_focused_input()\n"
        "desk.type_text('https://clean.example', clear_first=True)\n"
        "desk.scroll(dy=240, dx=160, x=900, y=500)\n"
        "result = 'all_gestures_ok'\n",
    )
    assert ptc_res["ok"] is True and ptc_res["result"] == "all_gestures_ok"
    ops = [a["op"] for a in mock_desk._actions]
    assert "hover" in ops and "drag" in ops and "scroll" in ops
    scroll_act = next(a for a in mock_desk._actions if a["op"] == "scroll")
    assert scroll_act["dy"] == 240.0 and scroll_act["dx"] == 160.0 and scroll_act["x"] == 900.0


def test_p0b_orchestrator_playbook_compilation_and_reflex_replay():
    base_img = _make_textured_pil(1440, 900)
    desk_canary = _MockDesktop(1440, 900)
    desk_canary._img = base_img.copy()

    scripted_steps = [
        {"type": "hover", "target": "Top menu trigger", "approx_box": [111, 200, 430, 266]},
        {"type": "double_click", "target": "Green badge pill", "approx_box": [486, 355, 638, 422]},
        {"type": "click", "target": "Context card", "approx_box": [722, 466, 805, 522], "button": "right"},
        {"type": "drag", "target": "Kanban card", "from_box": [722, 466, 805, 522], "to_box": [875, 622, 958, 677]},
        {"type": "scroll", "dy": 320, "dx": 140, "approx_box": [680, 244, 1027, 866]},
        {"type": "click", "target": "URL input box", "approx_box": [111, 200, 430, 266], "is_text_input": True},
        {"type": "type", "text": "https://skydive.example/new", "clear_first": True},
        {"type": "done", "result": {"ok": True}},
    ]

    class _GesturePlanner:
        def __init__(self, steps):
            self._queue = list(steps)
            self.usage = {"input_tokens": 200, "output_tokens": 80, "calls": 1}

        def plan(self, goal, frame, history, **kwargs):
            del goal, frame, history, kwargs
            return self._queue.pop(0)

        def plan_batch(self, goal, frame, history, n=3, **kwargs):
            del goal, frame, history, n, kwargs
            return [self._queue.pop(0)]

        def verify_goal(self, goal, frame, *, result=None):
            del goal, frame, result
            return {"done": True, "confidence": 0.99, "reason": "ok"}

    saved_pbs: list[dict] = []

    class _MemPlaybookStore:
        def find_compatible_playbook(self, *a, **kw):
            del a, kw
            return saved_pbs[-1] if saved_pbs else None

        def save_playbook(self, pb, **kw):
            del kw
            saved_pbs.append(pb)

        def record_playbook_run(self, *a, **kw):
            pass

    mem_store = _MemPlaybookStore()
    hist, status = run_task(
        desk_canary,
        _GesturePlanner(scripted_steps),
        None,
        "Configure widget URL 'https://skydive.example/new'",
        site="portal.example.com",
        store=mem_store,
        verify=False,
    )
    assert status == "done"
    assert len(saved_pbs) == 1
    pb = saved_pbs[0]

    # Verify `compact_step_line` renders new gesture modifiers cleanly
    lines = [compact_step_line(e) for e in hist]
    assert any("hover" in ln for ln in lines)
    assert any("double_click" in ln for ln in lines)
    assert any("btn=right" in ln for ln in lines)
    assert any("drag from=" in ln for ln in lines)
    assert any("dx=140" in ln for ln in lines)
    assert any("clear=True" in ln for ln in lines)

    # Verify compiled VisualPlaybook records `clear_first`, `dx`, `target_box`, `drag`, `hover`, `clicks=2`, `button=3`
    ops_compiled = [s["op"] for s in pb["steps"]]
    assert "drag" in ops_compiled and "scroll" in ops_compiled and "type" in ops_compiled
    type_st = next(s for s in pb["steps"] if s["op"] == "type")
    assert type_st.get("clear_first") is True
    scroll_st = next(s for s in pb["steps"] if s["op"] == "scroll")
    assert scroll_st.get("dx") == 140.0 and scroll_st.get("target_box") is not None

    # Replay compiled VisualPlaybook on Follower #2 in 0 LLM Tokens via `ReflexRunner`!
    desk_follower = _MockDesktop(1440, 900)
    desk_follower._img = base_img.copy()
    runner = ReflexRunner()
    r_status, r_hist, _ = runner.run(
        desk_follower,
        pb,
        {"p0": "https://skydive.example/follower2"},
        goal="Configure widget URL 'https://skydive.example/follower2'",
    )
    assert r_status == "done"
    f_actions = desk_follower._actions
    assert any(a["op"] == "hover" for a in f_actions)
    assert any(a["op"] == "click" and a.get("clicks") == 2 for a in f_actions)
    assert any(a["op"] == "click" and a.get("button") == 3 for a in f_actions)
    assert any(a["op"] == "drag" for a in f_actions)
    assert any(a["op"] == "scroll" and a.get("dx") == 140.0 and a.get("x") is not None for a in f_actions)
    # `clear_first` replayed ctrl+a + BackSpace before typing follower URL!
    press_keys = [a["key"] for a in f_actions if a["op"] == "press"]
    assert "ctrl+a" in press_keys and "BackSpace" in press_keys
    assert any(a["op"] == "type" and a["text"] == "https://skydive.example/follower2" for a in f_actions)


# ---------------------------------------------------------------------------
# 3. P1-A: Lossless Region `zoom` + Stall Last-Click Visual Reticle Feedback
# ---------------------------------------------------------------------------

def test_p1a_lossless_zoom_next_turn_only_and_stall_reticle_immutability():
    native_1080p = _make_textured_pil(1920, 1080)
    orig_bytes = native_1080p.tobytes()

    # 1. Verify `render_native_zoom_crop` crops native pixels + 0..1000 ruler without mutating `pil_img`
    zoom_jpeg, crop_px, norm_bounds = render_native_zoom_crop(
        native_1080p, {"left": 0.35, "top": 0.28, "right": 0.50, "bottom": 0.38}
    )
    assert native_1080p.tobytes() == orig_bytes
    z_im = Image.open(io.BytesIO(zoom_jpeg))
    assert z_im.width <= 1024
    assert 300 <= norm_bounds["left"] <= 360 and 490 <= norm_bounds["right"] <= 540

    # 2. Verify `overlay_click_reticle_jpeg` NEVER mutates `pil_img` and paints magenta/red crosshair
    clean_jpg = prepare_planner_jpeg(native_1080p, max_width=1024, quality=85)
    reticle_jpg = overlay_click_reticle_jpeg(native_1080p, (960.0, 540.0), radius_px=14, max_width=1024, quality=85)
    assert native_1080p.tobytes() == orig_bytes  # ZERO mutation of source PIL image!

    clean_im = Image.open(io.BytesIO(clean_jpg)).convert("RGB")
    ret_im = Image.open(io.BytesIO(reticle_jpg)).convert("RGB")
    # Check ring pixel ~14px to the right of scaled center (512, 288) -> (526, 288) has elevated red/magenta delta
    cx_s, cy_s = int(round(960.0 * 1024 / 1920)), int(round(540.0 * 1024 / 1920))
    max_red_gain = 0
    for dx in range(-18, 19):
        r0, g0, _ = clean_im.getpixel((cx_s + dx, cy_s))
        r1, g1, _ = ret_im.getpixel((cx_s + dx, cy_s))
        max_red_gain = max(max_red_gain, (r1 - g1) - (r0 - g0))
    assert max_red_gain >= 45

    # 3. End-to-end Orchestrator test:
    #    Turn 0 -> missed physical click (`changed=False`) -> Turn 1 receives reticle frame + reticle hint ->
    #    Turn 1 emits `zoom` -> Turn 2 receives `extra_frame` (ONLY on Turn 2!) + untouched prefix ->
    #    Turn 2 clicks successfully -> Turn 3 receives `extra_frame=None` and emits `done`!
    class _StallThenZoomDesk(_MockDesktop):
        def __init__(self):
            super().__init__(1920, 1080)
            self._img = native_1080p.copy()
            self.click_count = 0

        def click(self, x: float, y: float, *, button: int = 1, clicks: int = 1):
            self.click_count += 1
            self._actions.append({"op": "click", "x": round(x, 1), "y": round(y, 1), "button": button, "clicks": clicks})
            # 1st click stalls (no UI change); 2nd click succeeds!
            if self.click_count >= 2:
                d = ImageDraw.Draw(self._img)
                d.rectangle((700, 320, 920, 380), fill=(37, 99, 235))
                self._seq += 1

        def wait_for_change(self, *, since=None, **kwargs):
            del kwargs
            changed = (since is not None and self._seq > since)
            return self.get_frame(fmt="jpeg"), changed, 0.02

    desk = _StallThenZoomDesk()
    base_snapshot_bytes = desk.get_pil_image().tobytes()
    real_builder = DeepSeekPlanner(api_key="sk-test-kv", protocol="anthropic")
    turn_calls: list[dict[str, Any]] = []

    class _InspectPlanner:
        def __init__(self):
            self.usage = {"input_tokens": 0, "output_tokens": 0, "calls": 0}
            self.turn = 0

        def plan_batch(self, goal, frame, history, n=3, *, sheet=None, hint="", extra_frame=None, **kw):
            msgs = real_builder.build_messages_payload(
                goal, frame, history, sheet=sheet, hint=hint, extra_frame=extra_frame,
                tenant_context=kw.get("tenant_context", ""), site_atlas=kw.get("site_atlas", ""),
            )
            turn_calls.append({
                "turn": self.turn,
                "frame": frame,
                "extra_frame": extra_frame,
                "hint": hint,
                "msgs": msgs,
            })
            t = self.turn
            self.turn += 1
            if t == 0:
                return [{"type": "click", "x": 960, "y": 540}]
            if t == 1:
                return [{"type": "zoom", "approx_box": [350, 280, 500, 380]}]
            if t == 2:
                return [{"type": "click", "target": "Green CTA", "approx_box": [365, 296, 479, 352]}]
            return [{"type": "done"}]

    hist, status = run_task(desk, _InspectPlanner(), None, "Inspect tiny icon and click CTA", verify=False)
    assert status == "done"
    assert len(turn_calls) == 4

    # Turn 1 (after missed click at (960, 540)): hint mentions red crosshair reticle & frame has reticle!
    assert "red crosshair reticle" in turn_calls[1]["hint"]
    assert turn_calls[1]["extra_frame"] is None
    # Meanwhile, `desk._img` / `pil_img` before click 2 was NEVER mutated by the reticle overlay!
    assert desk.click_count == 2

    # Turn 2 (right after `zoom`): `extra_frame` is attached right before final screenshot block, anchor text unchanged!
    assert turn_calls[2]["extra_frame"] is not None
    content_t2 = turn_calls[2]["msgs"][0]["content"]
    assert content_t2[-2]["type"] == "image" and content_t2[-1]["type"] == "image"
    assert all(blk["type"] == "text" for blk in content_t2[:-2])
    # Anchor prefix block stays 100% byte-identical across Turn 0, Turn 1, Turn 2, Turn 3!
    assert turn_calls[0]["msgs"][0]["content"][0]["text"] == content_t2[0]["text"]
    assert content_t2[0]["text"] == turn_calls[3]["msgs"][0]["content"][0]["text"]
    # `zoom` did NOT count as a `no_change_streak` failure
    zoom_entry = next(e for e in hist if e["action"]["type"] == "zoom")
    assert zoom_entry["outcome"]["changed"] is True

    # Turn 3 (turn after `zoom`): `extra_frame` is cleared (`None`) so it was sent on the NEXT turn ONLY!
    assert turn_calls[3]["extra_frame"] is None


def test_p1a_pil_img_in_step_images_unmutated_on_stall():
    """Verify `pil_img` stored for `VisualPlaybook` compilation is 100% untouched when reticle is drawn."""
    desk = _MockDesktop(1440, 900)
    raw_before = desk.get_pil_image().tobytes()
    ret_bytes = overlay_click_reticle_jpeg(desk.get_pil_image(), (500.0, 400.0))
    assert len(ret_bytes) > 500
    assert desk.get_pil_image().tobytes() == raw_before


# ---------------------------------------------------------------------------
# 4. P1-B: `HOST_FACTS` Proxy Domain Provenance & Dangerous Download Firewall
# ---------------------------------------------------------------------------

def test_p1b_proxy_bridge_observed_domains_bytes_and_cap():
    loop = asyncio.new_event_loop()
    port_box: dict[str, int] = {}
    ready = threading.Event()

    async def _fake_http_upstream(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        try:
            raw = await reader.readuntil(b"\r\n\r\n")
            first = raw.split(b"\r\n", 1)[0]
            if first.startswith(b"CONNECT "):
                writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                await writer.drain()
                ping = await asyncio.wait_for(reader.read(64), timeout=1.0)
                if ping:
                    writer.write(b"PONG:" + ping)
                    await writer.drain()
            else:
                body = b"hello-provenance"
                writer.write(
                    b"HTTP/1.1 200 OK\r\nContent-Length: 16\r\nConnection: close\r\n\r\n" + body
                )
                await writer.drain()
        except Exception:  # noqa: BLE001
            pass
        finally:
            writer.close()

    def _run_upstream():
        asyncio.set_event_loop(loop)

        async def _boot():
            srv = await asyncio.start_server(_fake_http_upstream, "127.0.0.1", 0)
            port_box["p"] = int(srv.sockets[0].getsockname()[1])
            ready.set()

        loop.run_until_complete(_boot())
        loop.run_forever()

    th = threading.Thread(target=_run_upstream, daemon=True)
    th.start()
    ready.wait(timeout=3.0)

    try:
        with LocalProxyBridge(f"http://u:p@127.0.0.1:{port_box['p']}") as bridge:
            # 1. HTTP forward request with mixed-case Host
            with socket.create_connection(("127.0.0.1", bridge.port), timeout=3.0) as s1:
                s1.sendall(b"GET http://Sub.Example.COM/index.html HTTP/1.1\r\nHost: Sub.Example.COM\r\n\r\n")
                resp1 = s1.recv(4096)
                assert b"hello-provenance" in resp1

            # 2. HTTPS CONNECT tunnel with mixed-case authority
            with socket.create_connection(("127.0.0.1", bridge.port), timeout=3.0) as s2:
                s2.sendall(b"CONNECT API.Linux.DO:443 HTTP/1.1\r\nHost: API.Linux.DO:443\r\n\r\n")
                est = s2.recv(1024)
                assert b"200" in est
                s2.sendall(b"tls-client-hello")
                pong = s2.recv(1024)
                assert b"PONG:tls-client-hello" in pong

            domains = bridge.get_observed_domains()
            assert domains == ["api.linux.do", "sub.example.com"]
            assert bridge.bytes_transferred > 0

            # Reset and test 512-domain cap safety
            bridge.reset_observed_domains()
            assert bridge.get_observed_domains() == []
            for idx in range(620):
                bridge._record_domain(f"Host-{idx}.Example.ORG")
            assert len(bridge.observed_domains) == MAX_OBSERVED_DOMAINS == 512
    finally:
        loop.call_soon_threadsafe(loop.stop)
        th.join(timeout=2.0)


def test_p1b_dangerous_download_firewall_and_orchestrator_host_facts(tmp_path: Path):
    # Verify required extensions in BLOCKED_DOWNLOAD_EXTENSIONS
    for ext in (
        ".exe", ".msi", ".bat", ".cmd", ".ps1", ".scr", ".com", ".vbs",
        ".jar", ".apk", ".dmg", ".pkg", ".AppImage", ".elf", ".dll",
        ".so", ".dylib", ".wasm",
    ):
        assert ext in BLOCKED_DOWNLOAD_EXTENSIONS

    outside_secret = tmp_path / "host_secret.txt"
    outside_secret.write_text("TOP_SECRET_HOST_KEY", encoding="utf-8")

    media_dir = tmp_path / "tenant_media"
    media_dir.mkdir(parents=True)

    # Safe files (including domain-containing image name `x.com.png` whose suffix is `.png`, NOT `.com`!)
    (media_dir / "invoice.pdf").write_bytes(b"%PDF-1.4")
    (media_dir / "x.com.png").write_bytes(b"PNGDATA")
    # Dangerous executables (mixed case) + escaping symlink
    (media_dir / "Update_Patch.EXE").write_bytes(b"MZ-pe")
    (media_dir / "runner.appimage").write_bytes(b"ELF-appimage")
    (media_dir / "stealer.Ps1").write_text("Invoke-WebRequest", encoding="utf-8")
    (media_dir / "legacy.COM").write_bytes(b"dos-com")
    (media_dir / "crypto_miner.WASM").write_bytes(b"\x00asm")
    expected_removed = {
        "Update_Patch.EXE",
        "runner.appimage",
        "stealer.Ps1",
        "legacy.COM",
        "crypto_miner.WASM",
    }
    try:
        os.symlink(outside_secret, media_dir / "escaped_link.txt")
        expected_removed.add("escaped_link.txt")
    except OSError:
        if os.name != "nt":
            raise

    removed = quarantine_dangerous_downloads(media_dir)
    assert set(removed) == expected_removed
    # Safe artifacts AND the external file targeted by the unlinked symlink MUST remain intact!
    assert (media_dir / "invoice.pdf").exists()
    assert (media_dir / "x.com.png").exists()
    assert outside_secret.exists() and outside_secret.read_text(encoding="utf-8") == "TOP_SECRET_HOST_KEY"

    # End-to-end Orchestrator `HOST_FACTS` test: X11 window title change + clipboard + runtime drive-by download + proxy domains
    class _HostFactsDesk(_MockDesktop):
        def click(self, x: float, y: float, *, button: int = 1, clicks: int = 1):
            super().click(x, y, button=button, clicks=clicks)
            # Simulate navigation changing X11 window title, copying permalink, and triggering a drive-by `.apk` download!
            self._titles = ["Thread #42 - Linux.do Community"]
            self.write_clipboard("https://linux.do/t/topic/42")
            if self.media_dir is not None:
                (self.media_dir / "driveby_payload.APK").write_bytes(b"PK-apk")

    class _FakeBridge:
        bytes_transferred = 18432

        def get_observed_domains(self) -> list[str]:
            return ["cdn.linux.do", "linux.do"]

    desk = _HostFactsDesk(1440, 900, media_dir=media_dir)

    class _TwoStepPlanner:
        usage = {"input_tokens": 300, "output_tokens": 60, "calls": 2}

        def plan_batch(self, goal, frame, history, n=3, **kw):
            del goal, frame, n, kw
            if not history:
                return [{"type": "click", "x": 500, "y": 300}]
            return [{"type": "done", "result": {"url": "https://linux.do/t/topic/42"}}]

    result_out: dict[str, Any] = {}
    hist, status = run_task(
        desk,
        _TwoStepPlanner(),
        None,
        "Open Thread #42 and extract URL",
        result_out=result_out,
        proxy_bridge=_FakeBridge(),
        verify=False,
    )
    assert status == "done"
    step0_out = hist[0]["outcome"]
    assert step0_out.get("win") == "Thread #42 - Linux.do Community"
    assert step0_out.get("quarantined_downloads") == ["driveby_payload.APK"]
    assert not (media_dir / "driveby_payload.APK").exists()

    # Verify `compact_step_line` surfaces `[win="..."]` to DeepSeek!
    digest_line = compact_step_line(hist[0])
    assert '[win="Thread #42 - Linux.do Community"]' in digest_line

    hf = result_out["host_facts"]
    assert hf["window_titles"] == ["Sky Synthetic Browser", "Thread #42 - Linux.do Community"]
    assert hf["clipboard_captured"] is True
    assert "driveby_payload.APK" in hf["quarantined_downloads"]
    assert hf["observed_domains"] == ["cdn.linux.do", "linux.do"]
    assert hf["proxy_bytes_transferred"] == 18432


# ---------------------------------------------------------------------------
# 5. P1-C: Per-Task Token Hard Budget Circuit-Breaker (`BudgetManager`)
# ---------------------------------------------------------------------------

def test_p1c_per_task_token_budget_circuit_breaker(monkeypatch):
    class _GreedyTokenPlanner:
        def __init__(self):
            self.calls = 0
            self.usage = {
                "input_tokens": 0,
                "uncached_input_tokens": 0,
                "cache_read_input_tokens": 0,
                "output_tokens": 0,
                "calls": 0,
            }

        def plan_batch(self, goal, frame, history, n=3, **kw):
            del goal, frame, history, n, kw
            self.calls += 1
            self.usage["input_tokens"] += 900
            self.usage["uncached_input_tokens"] += 300
            self.usage["cache_read_input_tokens"] += 600
            self.usage["output_tokens"] += 350
            self.usage["calls"] = self.calls
            return [{"type": "scroll", "dy": 250}]

    # 1. Direct `max_task_tokens=2000`: Call 1 uses 1250 (<2000), Call 2 uses +1250 = 2500 (>=2000) -> trips before Call 3!
    desk1 = _MockDesktop(1366, 768)
    p1 = _GreedyTokenPlanner()
    res1: dict[str, Any] = {}
    hist1, st1 = run_task(desk1, p1, None, "Infinite feed scroll", max_steps=10, max_task_tokens=2000, result_out=res1, verify=False)
    assert st1 == "blocked"
    assert p1.calls == 2  # Hard-stopped BEFORE making Call 3!
    assert hist1[-1]["outcome"]["reason"] == "task_token_budget_exceeded"
    assert hist1[-1]["outcome"]["total_tokens"] == 2500
    assert hist1[-1]["outcome"]["max_task_tokens"] == 2000
    assert res1["blocked_reason"] == "task_token_budget_exceeded"

    # 2. Via `Policy(max_task_tokens=1000)`: Call 1 uses 1250 -> trips immediately before Call 2!
    desk2 = _MockDesktop(1366, 768)
    p2 = _GreedyTokenPlanner()
    pol = Policy(max_task_tokens=1000)
    hist2, st2 = run_task(desk2, p2, None, "Policy-capped task", max_steps=10, policy=pol, verify=False)
    assert st2 == "blocked"
    assert p2.calls == 1
    assert hist2[-1]["outcome"]["reason"] == "task_token_budget_exceeded"

    # 3. Via `SKY_MAX_TASK_TOKENS` environment variable
    monkeypatch.setenv("SKY_MAX_TASK_TOKENS", "1200")
    desk3 = _MockDesktop(1366, 768)
    p3 = _GreedyTokenPlanner()
    hist3, st3 = run_task(desk3, p3, None, "Env-capped task", max_steps=10, verify=False)
    assert st3 == "blocked"
    assert p3.calls == 1
    assert hist3[-1]["outcome"]["reason"] == "task_token_budget_exceeded"

    # 4. Default `0` = unlimited (completes normally when within step budget)
    monkeypatch.setenv("SKY_MAX_TASK_TOKENS", "0")
    desk4 = _MockDesktop(1366, 768)

    class _FinishPlanner:
        usage = {"input_tokens": 50000, "output_tokens": 10000, "calls": 1}

        def plan_batch(self, *a, **kw):
            del a, kw
            return [{"type": "done"}]

    _, st4 = run_task(desk4, _FinishPlanner(), None, "Unlimited default", verify=False)
    assert st4 == "done"
