"""v1.6.1 Worker B regression suite: Pure-Vision borderless composers, Hi-DPI cost, draft/VSCR gates, video anti-jitter."""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import pytest
from PIL import Image, ImageDraw

from sky.desktop import Desktop
from sky.grounding import (
    _OCR_DESTRUCTIVE_ANTONYMS,
    DeepSeekGrounder,
    is_borderless_social_composer_hint,
)
from sky.orchestrator import (
    _has_editable_input_box_geometry,
    _verify_genuine_editable_ibeam,
    detect_typing_visual_effect,
    run_task,
)
from sky.pixels import grid_diff_metrics
from sky.playbook import ReflexRunner, cleanup_batch_pick_dir, extract_edge_patch_b64, pick_files_in_gtk_dialog


class _MockVisionDesk:
    def __init__(self, width: int = 1366, height: int = 768, *, media_dir: Path | None = None) -> None:
        self.width = width
        self.height = height
        self.media_dir = media_dir
        self._img = Image.new("RGB", (width, height), (255, 255, 255))
        self._seq = 1
        self._clip = ""
        self._win_title = "Home / X"
        self.cursor_focus_verify = False
        self.xd = None
        self.x = 10.0
        self.y = 10.0
        self.clicks: list[tuple[float, float]] = []
        self.typed: list[str] = []
        self.pressed: list[str] = []
        self._cursor_fn = lambda _x, _y: "default"

    def get_pil_image(self) -> Image.Image:
        return self._img.copy()

    def grab(self, fmt: str = "jpeg") -> bytes:
        import io
        buf = io.BytesIO()
        self._img.save(buf, format="PNG" if fmt == "png" else "JPEG")
        return buf.getvalue()

    def get_frame(self, fmt: str = "jpeg", **_kw) -> bytes:
        return self.grab(fmt=fmt)

    def capture_change_seq(self) -> int:
        return self._seq

    def wait_for_change(self, since=None, fast_focus: bool = False, timeout: float = 2.0):
        del since, fast_focus, timeout
        return self.grab("jpeg"), True, 0.05

    def read_clipboard(self) -> str:
        return self._clip

    def window_titles(self) -> list[str]:
        return [self._win_title]

    def active_window_id(self) -> int:
        return 101

    def cursor_shape(self) -> str:
        return self._cursor_fn(self.x, self.y)

    def move_to(self, x: float, y: float, duration: float = 0.0) -> None:
        del duration
        self.x, self.y = float(x), float(y)

    def click(self, x: float, y: float, button: int = 1, clicks: int = 1) -> None:
        del button, clicks
        self.x, self.y = float(x), float(y)
        self.clicks.append((float(x), float(y)))
        self._seq += 1

    def click_box(self, box_01: dict[str, float], button: int = 1, clicks: int = 1) -> tuple[float, float]:
        cx = (box_01["left"] + box_01["right"]) * 0.5 * self.width
        cy = (box_01["top"] + box_01["bottom"]) * 0.5 * self.height
        self.click(cx, cy, button=button, clicks=clicks)
        return cx, cy

    def type_text(self, text: str, **_kw) -> None:
        self.typed.append(str(text))
        self._seq += 1

    def press(self, key: str) -> None:
        self.pressed.append(str(key))
        self._seq += 1

    def scroll(self, dy: float, **_kw) -> None:
        del dy
        self._seq += 1

    def _sleep(self, _s: float) -> None:
        return None


class _SeqPlanner:
    def __init__(self, actions: list[dict[str, Any]]) -> None:
        self._actions = list(actions)
        self.calls = 0
        self.zoom_calls = 0
        self.usage = {
            "input_tokens": 0,
            "uncached_input_tokens": 0,
            "cache_read_input_tokens": 0,
            "output_tokens": 0,
            "calls": 0,
        }

    def plan_batch(self, goal, frame, history, n=3, **_kw):
        del goal, frame, history, n
        self.calls += 1
        if self._actions:
            return [self._actions.pop(0)]
        return [{"type": "done", "result": {"ok": True}}]

    def locate_in_crop(self, _jpg: bytes, _q: str) -> dict[str, float]:
        self.zoom_calls += 1
        return {"gx": 50.0, "gy": 50.0}


# ---------------------------------------------------------------------------
# 1. Borderless Social Composer (`contenteditable`) Anti-Deadlock
# ---------------------------------------------------------------------------

def test_borderless_social_composer_geometry_ibeam_and_grounder_skip() -> None:
    w, h = 1366, 768
    img = Image.new("RGB", (w, h), (255, 255, 255))
    dr = ImageDraw.Draw(img)
    # Draw unbordered gray placeholder text ("What is happening?!") at x=300..660, y=200..280 (no outer rectangle border!)
    for cx in range(310, 520, 8):
        dr.rectangle((cx, 214, cx + 4, 232), fill=(110, 118, 128))
    composer_box = {"left": 300 / w, "top": 200 / h, "right": 660 / w, "bottom": 280 / h}  # 360x80px
    narrow_box = {"left": 300 / w, "top": 200 / h, "right": 390 / w, "bottom": 230 / h}    # 90x30px (<120px)

    # 2-arg call without `target_hint` MUST remain False (preserves `test_apex_harness.py:1152` `<h2>` invariant!)
    assert _has_editable_input_box_geometry(img, composer_box) is False
    # Explicit heading hint MUST remain False
    assert _has_editable_input_box_geometry(img, composer_box, target_hint="h2 heading text") is False
    assert is_borderless_social_composer_hint("h2 heading composer") is False
    # Explicit borderless social composer hints with reasonable dimensions MUST pass
    assert _has_editable_input_box_geometry(img, composer_box, target_hint="What is happening?! composer") is True
    assert _has_editable_input_box_geometry(img, composer_box, target_hint="Post your reply") is True
    assert _has_editable_input_box_geometry(img, composer_box, target_hint="输入正文") is True
    assert _has_editable_input_box_geometry(img, composer_box, target_hint="写评论") is True
    # Narrow (<120px) unbordered box MUST still be rejected
    assert _has_editable_input_box_geometry(img, narrow_box, target_hint="What is happening?! composer") is False

    # 2-point horizontal `ibeam` verification inside borderless composer
    desk = _MockVisionDesk(w, h)
    desk.cursor_focus_verify = True
    desk._cursor_fn = lambda x, y: "ibeam" if (300 <= x <= 660 and 200 <= y <= 280) else "default"
    assert _verify_genuine_editable_ibeam(
        desk, img, composer_box, composer_box, 350.0, 230.0, 0, target_hint="What is happening?! composer"
    ) is True
    # If right half is NOT ibeam (short static text heading), 2nd-point check MUST reject!
    desk._cursor_fn = lambda x, y: "ibeam" if (300 <= x <= 420 and 200 <= y <= 280) else "default"
    assert _verify_genuine_editable_ibeam(
        desk, img, composer_box, composer_box, 350.0, 230.0, 0, target_hint="What is happening?! composer"
    ) is False

    # DeepSeekGrounder skips unnecessary `locate_in_crop` on first-pass borderless social composer,
    # while STILL zooming on `retry_mode=True` or non-composer `"Email Address input field"`!
    planner = _SeqPlanner([])
    grounder = DeepSeekGrounder(planner)
    res_comp = grounder.locate_target(img, "Post your reply composer", approx_box=composer_box, is_text_input=True)
    assert res_comp["source"] == "planner_approx_box"
    assert planner.zoom_calls == 0

    res_retry = grounder.locate_target(
        img, "Post your reply composer", approx_box=composer_box, is_text_input=True, retry_mode=True
    )
    assert res_retry["source"] == "deepseek_crop_zoom"
    assert planner.zoom_calls == 1

    res_email = grounder.locate_target(img, "Email Address input field", approx_box=composer_box, is_text_input=True)
    assert res_email["source"] == "deepseek_crop_zoom"
    assert planner.zoom_calls == 2


def test_outer_box_focus_diff_detects_left_edge_caret_blink() -> None:
    w, h = 1366, 768
    desk = _MockVisionDesk(w, h)
    desk.cursor_focus_verify = True
    dr0 = ImageDraw.Draw(desk._img)
    for cx in range(310, 520, 8):
        dr0.rectangle((cx, 214, cx + 4, 232), fill=(110, 118, 128))
    # Simulate cursor shape returning "default" (e.g. pointer moved slightly) while a 2x24px caret appears at
    # the FAR LEFT edge (`x=302..304, y=212..236`) of the unshrunk composer box!
    desk._cursor_fn = lambda _x, _y: "default"
    orig_click_box = desk.click_box

    def _click_with_left_caret(box_01, button=1, clicks=1):
        res = orig_click_box(box_01, button=button, clicks=clicks)
        ImageDraw.Draw(desk._img).rectangle((302, 212, 304, 236), fill=(10, 10, 10))
        return res

    desk.click_box = _click_with_left_caret  # type: ignore[method-assign]
    planner = _SeqPlanner([
        {
            "type": "click",
            "target": "What is happening?! composer",
            "approx_box": [int(300 / w * 1000), int(200 / h * 1000), int(660 / w * 1000), int(280 / h * 1000)],
            "is_text_input": True,
        },
        {"type": "type", "text": "Hello from borderless editor"},
        {"type": "done", "result": {"ok": True}},
    ])
    res_out: dict[str, Any] = {}
    _, st = run_task(desk, planner, None, "Type in composer", max_steps=6, verify=False, result_out=res_out)
    assert st == "done"
    assert desk.typed == ["Hello from borderless editor"]
    assert res_out["input_focus_blocks"] == 0


# ---------------------------------------------------------------------------
# 2. Hi-DPI (`w >= 1500`) Zero-Token Direct Approx + Billable Token Cap
# ---------------------------------------------------------------------------

def test_hidpi_grounding_skips_crop_zoom_for_normal_targets_and_zooms_small_controls() -> None:
    planner = _SeqPlanner([])
    grounder = DeepSeekGrounder(planner)
    img_1080 = Image.new("RGB", (1920, 1080), (250, 250, 252))

    # Wide normal button (`153x54px` -> `bw_px >= 56, bh_px >= 26, min >= 36`) -> 0-Token `planner_approx_box`!
    wide_btn = {"left": 0.40, "top": 0.50, "right": 0.48, "bottom": 0.55}
    res_wide = grounder.locate_target(img_1080, "Publish button", approx_box=wide_btn)
    assert res_wide["source"] == "planner_approx_box"
    assert planner.zoom_calls == 0

    # Small / narrow control (`28x28px` -> `min < 36`) on Hi-DPI -> STILL triggers `deepseek_crop_zoom`!
    small_icon = {"left": 0.40, "top": 0.50, "right": 0.40 + 28 / 1920, "bottom": 0.50 + 28 / 1080}
    res_small = grounder.locate_target(img_1080, "Close icon", approx_box=small_icon)
    assert res_small["source"] == "deepseek_crop_zoom"
    assert planner.zoom_calls == 1


def test_billable_token_budget_circuit_breaker(monkeypatch) -> None:
    class _HighCachePlanner:
        def __init__(self) -> None:
            self.calls = 0
            self.usage = {
                "input_tokens": 0,
                "uncached_input_tokens": 0,
                "cache_read_input_tokens": 0,
                "output_tokens": 0,
                "calls": 0,
            }

        def plan_batch(self, goal, frame, history, n=3, **_kw):
            del goal, frame, history, n
            self.calls += 1
            # Each call: 10000 input (9500 cached, 500 uncached) + 200 output ->
            # total_tokens = 10200, billable_tokens = 500 + 950 + 200 = 1650!
            self.usage["input_tokens"] += 10000
            self.usage["uncached_input_tokens"] += 500
            self.usage["cache_read_input_tokens"] += 9500
            self.usage["output_tokens"] += 200
            self.usage["calls"] = self.calls
            return [{"type": "scroll", "dy": 200}]

    # Via explicit `max_task_billable_tokens=3000`: Call 1 (1650 < 3000), Call 2 (3300 >= 3000) -> trips before Call 3!
    desk1 = _MockVisionDesk()
    p1 = _HighCachePlanner()
    res1: dict[str, Any] = {}
    hist1, st1 = run_task(
        desk1, p1, None, "Scroll feed", max_steps=10, max_task_billable_tokens=3000, result_out=res1, verify=False
    )
    assert st1 == "blocked"
    assert p1.calls == 2
    assert res1["blocked_reason"] == "task_token_budget_exceeded"
    assert hist1[-1]["outcome"]["billable_tokens"] == 3300
    assert hist1[-1]["outcome"]["max_task_billable_tokens"] == 3000

    # Via `SKY_MAX_TASK_BILLABLE_TOKENS` env var
    monkeypatch.setenv("SKY_MAX_TASK_BILLABLE_TOKENS", "1500")
    desk2 = _MockVisionDesk()
    p2 = _HighCachePlanner()
    _, st2 = run_task(desk2, p2, None, "Scroll feed env", max_steps=10, verify=False)
    assert st2 == "blocked"
    assert p2.calls == 1


# ---------------------------------------------------------------------------
# 3. Draft Hygiene, Ctrl+Enter Approval Gate, Ledger Dedup & VSCR Gates
# ---------------------------------------------------------------------------

def test_draft_hygiene_toolbar_persistence_and_ctrl_enter_approval_gate() -> None:
    desk = _MockVisionDesk()
    desk._cursor_fn = lambda _x, _y: "ibeam"
    gate_reqs: list[dict[str, Any]] = []

    def _gate(req: dict[str, Any]) -> dict[str, Any]:
        gate_reqs.append(dict(req))
        if req.get("action_kind") == "outbound_submit":
            return {"status": "rejected"}
        return {"status": "approved"}

    # Step 1-2: Search input + Enter MUST NOT pollute `last_typed_draft` or fire outbound approval
    # Step 3-4: Type real reply into Post composer
    # Step 5: Click Emoji toolbar button -> MUST NOT clear `unsubmitted_draft_open`!
    # Step 6: Press `ctrl+Enter` -> MUST fire `approval_gate` as `outbound_submit` with reply text and block!
    planner = _SeqPlanner([
        {"type": "click", "target": "Search box", "approx_box": [100, 40, 300, 80], "is_text_input": True},
        {"type": "type", "text": "python async search query"},
        {"type": "press", "key": "Enter"},
        {"type": "click", "target": "Post composer", "approx_box": [200, 200, 600, 280], "is_text_input": True},
        {"type": "type", "text": "Real outbound reply draft body"},
        {"type": "click", "target": "Emoji icon in toolbar", "approx_box": [220, 300, 250, 330]},
        {"type": "press", "key": "ctrl+Enter"},
    ])
    _, st = run_task(
        desk, planner, None, "Search and reply on X", max_steps=10, site="x.com", verify=False, approval_gate=_gate
    )
    assert st == "blocked"
    assert "ctrl+Enter" not in desk.pressed
    submit_reqs = [r for r in gate_reqs if r.get("action_kind") == "outbound_submit"]
    assert len(submit_reqs) == 1
    assert submit_reqs[0]["proposed_text"] == "Real outbound reply draft body"


def test_publish_node_id_skips_duplicate_ledger_but_exports_release_url() -> None:
    recorded_calls: list[dict[str, Any]] = []

    class _FakeStore:
        def record_interaction(self, **kw):
            recorded_calls.append(dict(kw))
            return len(recorded_calls)

    desk = _MockVisionDesk()
    desk._cursor_fn = lambda _x, _y: "ibeam"
    desk._clip = "https://x.com/alice/status/999888777"
    planner = _SeqPlanner([
        {"type": "click", "target": "Post composer", "approx_box": [200, 200, 600, 280], "is_text_input": True},
        {"type": "type", "text": "Publishing main thread node text"},
        {"type": "click", "target": "Post button", "approx_box": [620, 300, 700, 340]},
        {"type": "done", "result": {"status": "posted", "url": "https://x.com/alice/status/999888777"}},
    ])
    res_pub: dict[str, Any] = {}
    _, st = run_task(
        desk,
        planner,
        None,
        "Publish X post",
        max_steps=8,
        store=_FakeStore(),
        site="x.com",
        verify=False,
        enable_playbooks=False,
        task_params={"publish_node_id": "node-abc", "publish_group_id": "grp-1"},
        result_out=res_pub,
    )
    assert st == "done"
    assert res_pub["release_url"] == "https://x.com/alice/status/999888777"
    assert res_pub["result"]["release_url"] == "https://x.com/alice/status/999888777"
    assert recorded_calls == []  # Authoritative ledger write belongs to publish_engine!

    # Without `publish_node_id`, standalone run STILL records once
    desk2 = _MockVisionDesk()
    desk2._cursor_fn = lambda _x, _y: "ibeam"
    planner2 = _SeqPlanner([
        {"type": "click", "target": "Post composer", "approx_box": [200, 200, 600, 280], "is_text_input": True},
        {"type": "type", "text": "Standalone post text body"},
        {"type": "click", "target": "Post button", "approx_box": [620, 300, 700, 340]},
        {"type": "done", "result": {"url": "https://x.com/alice/status/111222333"}},
    ])
    res_single: dict[str, Any] = {}
    _, st2 = run_task(
        desk2,
        planner2,
        None,
        "Standalone X post",
        max_steps=8,
        store=_FakeStore(),
        site="x.com",
        verify=False,
        enable_playbooks=False,
        result_out=res_single,
    )
    assert st2 == "done"
    assert len(recorded_calls) == 1
    assert res_single["release_url"] == "https://x.com/alice/status/111222333"


def test_mission_mode_disables_playbooks_and_vscr_enforces_approval_gate(tmp_path: Path) -> None:
    pb_lookups = {"n": 0}
    pb_saves = {"n": 0}

    class _PBStore:
        def find_compatible_playbook(self, *_a, **_kw):
            pb_lookups["n"] += 1
            return {"playbook_id": "pb1", "steps": []}

        def save_playbook(self, *_a, **_kw):
            pb_saves["n"] += 1

    for mm in ("radar_scout", "notifications", "verify_metrics"):
        desk = _MockVisionDesk()
        planner = _SeqPlanner([
            {"type": "scroll", "dy": 300},
            {"type": "done", "result": {"ok": True}},
        ])
        _, st = run_task(
            desk,
            planner,
            None,
            f"Run {mm}",
            max_steps=6,
            store=_PBStore(),
            site="x.com",
            verify=False,
            enable_playbooks=True,
            task_params={"mission_mode": mm},
        )
        assert st == "done"
    assert pb_lookups["n"] == 0
    assert pb_saves["n"] == 0

    # ReflexRunner.run MUST invoke `approval_gate` before outbound submit click or `ctrl+Enter`
    desk_r = _MockVisionDesk(1366, 768)
    ImageDraw.Draw(desk_r._img).rectangle((600, 300, 720, 348), fill=(29, 155, 240), outline=(20, 120, 200), width=2)
    for lx in range(618, 702, 10):
        ImageDraw.Draw(desk_r._img).rectangle((lx, 314, lx + 5, 334), fill=(255, 255, 255))
    patch_b64 = extract_edge_patch_b64(desk_r._img, (660, 324))
    assert patch_b64 is not None
    runner = ReflexRunner()
    pb_click = {
        "site": "x.com",
        "viewport": [1366, 768],
        "steps": [
            {"op": "type", "text_template": "Reflex outbound reply body"},
            {
                "op": "visual_click",
                "target_template": "Post button",
                "is_text_input": False,
                "locator": {
                    "prior_box": {"left": 600 / 1366, "top": 300 / 768, "right": 720 / 1366, "bottom": 348 / 768},
                    "edge_patch_b64": patch_b64,
                },
            },
        ],
    }
    seen_gate: list[dict[str, Any]] = []
    st_r, hist_r, meta_r = runner.run(
        desk_r,
        pb_click,
        {},
        approval_gate=lambda req: (seen_gate.append(req) or {"status": "rejected"}),
    )
    assert st_r == "handoff"
    assert "approval_gate_rejected" in meta_r["reason"]
    assert len(seen_gate) == 1
    assert seen_gate[0]["action_kind"] == "outbound_submit"
    assert seen_gate[0]["proposed_text"] == "Reflex outbound reply body"
    assert desk_r.clicks == []  # Never clicked Post!
    assert len(hist_r) == 1     # Only the `type` ran

    # ReflexRunner.run MUST also gate `press("ctrl+Enter")` after typing!
    desk_p = _MockVisionDesk(1366, 768)
    pb_press = {
        "site": "x.com",
        "viewport": [1366, 768],
        "steps": [
            {"op": "type", "text_template": "Reflex ctrl-enter body"},
            {"op": "press", "key": "ctrl+Enter"},
        ],
    }
    st_p, _, meta_p = runner.run(
        desk_p, pb_press, {}, approval_gate=lambda _req: {"status": "rejected"}
    )
    assert st_p == "handoff"
    assert "approval_gate_rejected" in meta_p["reason"]
    assert "ctrl+Enter" not in desk_p.pressed

    # `_batch_pick` cleanup on single-file pick, `cleanup_after=True`, and `run_task` finally!
    mdir = tmp_path / "media"
    mdir.mkdir()
    (mdir / "a.jpg").write_bytes(b"A")
    (mdir / "b.jpg").write_bytes(b"B")
    desk_f = _MockVisionDesk(media_dir=mdir)
    pick_files_in_gtk_dialog(desk_f, ["a.jpg", "b.jpg"], host_media_dir=mdir, cleanup_after=True)
    assert not (mdir / "_batch_pick").exists()
    # Stale `_batch_pick` cleaned on next single-file pick
    (mdir / "_batch_pick").mkdir()
    (mdir / "_batch_pick" / "01_a.jpg").write_bytes(b"A")
    pick_files_in_gtk_dialog(desk_f, ["a.jpg"], host_media_dir=mdir)
    assert not (mdir / "_batch_pick").exists()
    assert cleanup_batch_pick_dir(mdir) is False


# ---------------------------------------------------------------------------
# 4. Video Anti-Jitter, Typing Effect Immunity, CN Logout Antonyms & socks5h
# ---------------------------------------------------------------------------

def test_video_jitter_ignore_mask_drift_replan_cap_and_typing_effect() -> None:
    # A. `grid_diff_metrics` skips `ignore_mask` cells when computing `darkened_border_ratio`
    cols, rows = 64, 40
    n = cols * rows
    prev = bytes([200] * n)
    cur_list = [200] * n
    mask = [False] * n
    # Darken top 3 border rows (animated video header banner) and mark them in `ignore_mask`
    for idx in range(3 * cols):
        cur_list[idx] = 50  # delta = -150 < -28
        mask[idx] = True
    cur = bytes(cur_list)
    m_unmasked = grid_diff_metrics(prev, cur, cols=cols, rows=rows)
    m_masked = grid_diff_metrics(prev, cur, cols=cols, rows=rows, ignore_mask=mask)
    assert m_unmasked["darkened_border_ratio"] > 0.25
    assert m_masked["darkened_border_ratio"] == 0.0

    # B. `run_task` caps total planning-window drift replans at 3 even on nonstop video flicker!
    class _FlickerDesk(_MockVisionDesk):
        def __init__(self) -> None:
            super().__init__()
            self._tick = 0

        def get_pil_image(self) -> Image.Image:
            self._tick += 1
            im = Image.new("RGB", (self.width, self.height), (255, 255, 255))
            dr = ImageDraw.Draw(im)
            # Alternate radically different patterns every grab so dHash jumps >= 20 every time!
            if self._tick % 2 == 0:
                for y in range(0, self.height, 40):
                    dr.rectangle((0, y, self.width, y + 20), fill=(20, 20, 20))
            else:
                for x in range(0, self.width, 40):
                    dr.rectangle((x, 0, x + 20, self.height), fill=(20, 20, 20))
            return im

    flicker_desk = _FlickerDesk()
    flicker_planner = _SeqPlanner([
        {"type": "scroll", "dy": 100},
        {"type": "scroll", "dy": 100},
        {"type": "scroll", "dy": 100},
        {"type": "scroll", "dy": 100},
        {"type": "scroll", "dy": 100},
        {"type": "done", "result": {"ok": True}},
    ])
    res_drift: dict[str, Any] = {}
    # Note: drift gate checks click/press/type/drag/hover/call_skill/run_code; use `press("Down")` to trigger it
    flicker_planner._actions = [
        {"type": "press", "key": "Down"},
        {"type": "press", "key": "Down"},
        {"type": "press", "key": "Down"},
        {"type": "press", "key": "Down"},
        {"type": "press", "key": "Down"},
        {"type": "done", "result": {"ok": True}},
    ]
    _, st_dr = run_task(flicker_desk, flicker_planner, None, "Scroll video feed", max_steps=12, verify=False, result_out=res_drift)
    assert st_dr == "done"
    assert res_drift["planning_drift_intercepts"] <= 3

    # C. `detect_typing_visual_effect`: background video changing >=25% outside ROI MUST NOT veto genuine typing inside ROI!
    w, h = 1366, 768
    before = Image.new("RGB", (w, h), (250, 250, 250))
    after_video_and_typed = before.copy()
    dr_v = ImageDraw.Draw(after_video_and_typed)
    # Huge background video frame change on the right half (`x=680..1366, y=0..768` -> ~50% of screen!)
    dr_v.rectangle((680, 0, 1366, 768), fill=(30, 40, 55))
    # Genuine typed glyphs inside left composer ROI `(140..460, 276..316)`
    roi = (140 / w, 276 / h, 460 / w, 316 / h)
    for cx in range(155, 290, 7):
        dr_v.rectangle((cx, 286, cx + 4, 304), fill=(20, 20, 20))
    res_ok = detect_typing_visual_effect(before, after_video_and_typed, roi=roi, clear_first=False)
    assert res_ok["typed_visible"] is True
    assert res_ok["whole_page_selected"] is False
    # If `clear_first=True`, whole-page flood still flags `whole_page_selected=True`
    res_cf = detect_typing_visual_effect(before, after_video_and_typed, roi=roi, clear_first=True)
    assert res_cf["whole_page_selected"] is True
    assert res_cf["typed_visible"] is False
    # If unfocused (0 glyphs in ROI) while video plays -> still `typed_visible=False`!
    after_video_only = before.copy()
    ImageDraw.Draw(after_video_only).rectangle((680, 0, 1366, 768), fill=(30, 40, 55))
    res_unfocused = detect_typing_visual_effect(before, after_video_only, roi=roi, clear_first=False)
    assert res_unfocused["typed_visible"] is False


def test_cn_logout_antonyms_and_socks5h_proxy_bridge(monkeypatch, tmp_path: Path) -> None:
    for word in ("退出", "登出", "退出登录", "注销", "注销账号"):
        assert word in _OCR_DESTRUCTIVE_ANTONYMS

    # `Desktop.launch_browser` MUST start `LocalProxyBridge` for `socks5h://` even without `@`!
    started_proxies: list[str] = []

    class _FakeBridge:
        def __init__(self, upstream: str) -> None:
            started_proxies.append(upstream)
            self.url = "http://127.0.0.1:49999"

        def start(self):
            return self

    launched_args: list[list[str]] = []
    d = Desktop(1280, 720, manage_xvfb=False)
    monkeypatch.setattr("sky.proxy.LocalProxyBridge", _FakeBridge)
    monkeypatch.setattr("sky.desktop.find_browser", lambda _eng: "/usr/bin/chromium")
    monkeypatch.setattr(d, "launch", lambda args, **_kw: (launched_args.append(list(args)) or object()))

    d.launch_browser(str(tmp_path / "prof"), proxy="socks5h://127.0.0.1:1080")
    assert started_proxies == ["socks5h://127.0.0.1:1080"]
    assert any("--proxy-server=http://127.0.0.1:49999" in a for a in launched_args[0])
