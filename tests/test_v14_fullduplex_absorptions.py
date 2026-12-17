"""Verification suite for the 4 MiniSkydive-inspired zero-multi-image full-duplex enhancements (v1.4 pre-slice)."""
from __future__ import annotations

import io
import json
import sys
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sky.orchestrator import detect_planning_window_drift, run_task
from sky.planner_deepseek import (
    DeepSeekPlanner,
    build_append_only_blocks,
    compact_step_line,
    summarize_archived_dead_ends,
)
from sky.playbook import compile_playbook_from_run
from sky.ptc import run_code
from sky.tasks import TaskStore, compute_mission_idle_backoff_factor


def _png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


class _FakeSpindleDesk:
    def __init__(self, w: int = 1280, h: int = 720):
        self.width = w
        self.height = h
        self._pil = _make_patterned_image(w, h, variant=0)
        self._overlay = False
        self._seq = 1
        self.clicks: list[tuple[float, float]] = []
        self.typed: list[str] = []
        self.pressed: list[str] = []

    def get_pil_image(self) -> Image.Image:
        return self._pil.copy()

    def get_frame(self, *, fmt: str = "jpeg", quality: int = 78, max_width: int | None = None) -> bytes:
        del fmt, quality, max_width
        return _png_bytes(self._pil)

    def abrupt_overlay_detected(self, *, clear: bool = False) -> bool:
        val = self._overlay
        if clear:
            self._overlay = False
        return val

    def human_moved(self) -> bool:
        return False

    def capture_change_seq(self) -> int:
        return self._seq

    def expect_visual_jump(self, grace_seconds: float = 0.85) -> None:
        del grace_seconds

    def click(self, x: float, y: float, button: int = 1, clicks: int = 1) -> None:
        del button, clicks
        self.clicks.append((round(x, 1), round(y, 1)))
        self._seq += 1

    def click_box(self, box: dict[str, float], button: int = 1, clicks: int = 1) -> tuple[float, float]:
        del button, clicks
        cx = (float(box["left"]) + float(box["right"])) * 0.5 * self.width
        cy = (float(box["top"]) + float(box["bottom"])) * 0.5 * self.height
        self.click(cx, cy)
        return cx, cy

    def type_text(self, text: str, allow_typo: bool = True) -> None:
        del allow_typo
        self.typed.append(text)
        self._seq += 1

    def press(self, key: str) -> None:
        self.pressed.append(key)
        self._seq += 1

    def wait_for_change(
        self,
        timeout: float = 1.5,
        since: int | None = None,
        fast_focus: bool = False,
        fmt: str = "jpeg",
    ) -> tuple[bytes, bool, float]:
        del timeout, fmt
        changed = fast_focus or (since is not None and self._seq != since)
        return self.get_frame(), changed, 0.05

    def read_clipboard(self) -> str:
        return ""

    def window_titles(self) -> list[str]:
        return ["Test Browser"]


def _make_patterned_image(w: int, h: int, *, variant: int = 0) -> Image.Image:
    img = Image.new("RGB", (w, h), (242, 244, 248))
    dr = ImageDraw.Draw(img)
    if variant == 0:
        dr.rectangle((60, 60, 420, 140), fill=(35, 95, 210))
        dr.rectangle((60, 200, 620, 260), fill=(255, 255, 255), outline=(120, 130, 145))
    elif variant == 1:
        dr.rectangle((0, 0, w, h), fill=(18, 20, 26))
        dr.rectangle((260, 120, w - 260, h - 100), fill=(252, 252, 255))
        dr.rectangle((320, 360, w - 320, 430), fill=(220, 48, 48))
    else:
        dr.rectangle((40, 400, w - 40, h - 40), fill=(30, 160, 85))
        dr.ellipse((450, 40, 880, 340), fill=(240, 170, 30))
    return img


# ---------------------------------------------------------------------------
# 1. Planning-Window Drift Gate (`expectedFrameGen` equivalent)
# ---------------------------------------------------------------------------

def test_step1_planning_window_drift_gate_intercepts_stale_click_and_preserves_prefix():
    img_a = _make_patterned_image(1280, 720, variant=0)
    img_b = _make_patterned_image(1280, 720, variant=1)
    assert detect_planning_window_drift(img_a, img_a)["drifted"] is False
    drift_res = detect_planning_window_drift(img_a, img_b)
    assert drift_res["drifted"] is True
    assert drift_res["hamming"] >= 14

    desk = _FakeSpindleDesk(1280, 720)
    seen_hints: list[str] = []
    seen_hist_lens: list[int] = []

    class _SlowDriftingPlanner:
        def __init__(self):
            self.calls = 0

        def plan_batch(self, goal: str, frame: bytes, history: list, n: int = 3, **kw) -> list[dict]:
            del goal, frame, n
            self.calls += 1
            seen_hints.append(str(kw.get("hint") or ""))
            seen_hist_lens.append(len(history))
            if self.calls == 1:
                # Simulate delayed popup arriving WHILE DeepSeek HTTP response was in flight!
                desk._pil = _make_patterned_image(1280, 720, variant=1)
                desk._overlay = True
                return [
                    {"type": "click", "target": "stale underlying button", "approx_box": [80, 80, 200, 140]},
                    {"type": "type", "text": "SHOULD_NEVER_TYPE"},
                ]
            if self.calls == 2:
                return [{"type": "click", "target": "dismiss modal close", "approx_box": [700, 180, 760, 220]}]
            return [{"type": "done", "result": {"ok": True}}]

        def verify_goal(self, goal: str, frame: bytes, *, result: Any = None) -> dict:
            del goal, frame, result
            return {"done": True, "confidence": 0.98, "reason": "ok"}

    res_out: dict[str, Any] = {}
    pl = _SlowDriftingPlanner()
    hist, status = run_task(desk, pl, None, "Click button safely", max_steps=6, verify=False, result_out=res_out)

    assert status == "done"
    assert res_out.get("planning_drift_intercepts") == 1
    # Stale click at (80..200) and queued type MUST have been intercepted before touching XTEST!
    assert desk.typed == []
    assert len(desk.clicks) == 1
    assert desk.clicks[0][0] > 500  # Only the re-grounded modal dismiss click executed!
    # Prefix history length remained 0 on call #2 (zero wasted history pollution!)
    assert seen_hist_lens[:2] == [0, 0]
    assert "Live screen updated while planning" in seen_hints[1]


# ---------------------------------------------------------------------------
# 2. Mid-Batch & Mid-PTC Interrupt Prefix-Preserving Commit
# ---------------------------------------------------------------------------

def test_step2_interrupt_prefix_preserving_commit_for_batch_and_ptc_run_code():
    # Part A: PTC `run_code` interrupted after 2 committed sub-actions, before 3rd action
    desk = _FakeSpindleDesk(1280, 720)
    call_counter = {"n": 0}

    def _irq_on_third() -> bool:
        call_counter["n"] += 1
        # `_tick` + `_DeskProxy` checks: allow first 2 desk calls (`click`, `type_text`), interrupt before `press`
        return len(desk.typed) >= 1 and len(desk.clicks) >= 1 and call_counter["n"] >= 6

    rc = run_code(
        desk,
        'desk.click(120, 240)\ndesk.type_text("hello")\ndesk.press("Enter")\n',
        should_interrupt=_irq_on_third,
    )
    assert rc["interrupted"] is True
    assert rc["actions"] == 2
    assert rc["committed_actions"] == ["click(120,240)", "type_text"]
    assert desk.pressed == []

    # Part B: Multi-action batch interrupted between step 0 (`click`) and queued `[type, press]`
    desk2 = _FakeSpindleDesk(1280, 720)

    class _BatchInterruptPlanner:
        def __init__(self):
            self.calls = 0

        def plan_batch(self, goal: str, frame: bytes, history: list, n: int = 3, **kw) -> list[dict]:
            del goal, frame, n, kw
            self.calls += 1
            if self.calls == 1:
                return [
                    {"type": "click", "target": "search input", "approx_box": [100, 200, 400, 250], "is_text_input": True},
                    {"type": "type", "text": "CANCELLED_BY_MODAL"},
                    {"type": "press", "key": "Enter"},
                ]
            # On call 2, verify step 0 AND `batch_interrupted` are both in append-only history!
            assert len(history) == 2
            assert history[0]["action"]["type"] == "click"
            assert history[1]["action"]["type"] == "batch_interrupted"
            assert history[1]["action"]["dropped_actions"] == ["type", "press"]
            line_1 = compact_step_line(history[1])
            assert "batch_interrupted" in line_1 and 'dropped=["type", "press"]' in line_1
            return [{"type": "done", "result": {"ok": True}}]

    orig_click_box = desk2.click_box

    def _click_triggers_late_modal(box: dict[str, float], button: int = 1, clicks: int = 1):
        xy = orig_click_box(box, button=button, clicks=clicks)
        desk2._overlay = True  # Modal pops up right after step 0 finishes!
        return xy

    desk2.click_box = _click_triggers_late_modal  # type: ignore[method-assign]
    hist2, st2 = run_task(desk2, _BatchInterruptPlanner(), None, "Search topic", max_steps=6, verify=False)
    assert st2 == "done"
    assert desk2.typed == []
    assert desk2.pressed == []

    # Ensure `compile_playbook_from_run` cleanly ignores `batch_interrupted` without returning None
    pb = compile_playbook_from_run(
        "reddit.com",
        'Search "skydive"',
        hist2,
        viewport=(1280, 720),
    )
    assert pb is not None
    assert all(s.get("op") != "batch_interrupted" for s in pb["steps"])


# ---------------------------------------------------------------------------
# 3. Truncated-Reasoning 512-Token Off-Thinking JSON Rescue (Anthropic & OpenAI)
# ---------------------------------------------------------------------------

def test_step3_truncated_reasoning_512_token_off_thinking_json_rescue_both_protocols():
    raw_png = _png_bytes(_make_patterned_image(800, 600, variant=0))

    class _MockResp:
        def __init__(self, payload: dict[str, Any]):
            self._payload = payload

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return self._payload

    # 3A. Anthropic Messages protocol: first call hits `stop_reason="max_tokens"` inside thinking block
    sent_bodies_anth: list[dict[str, Any]] = []
    pl_anth = DeepSeekPlanner(api_key="sk-dummy", protocol="anthropic", reasoning_effort="high")

    def _post_anth(url: str, headers: dict, json: dict, timeout: float):  # noqa: A002
        del url, headers, timeout
        sent_bodies_anth.append(json)
        if len(sent_bodies_anth) == 1:
            return _MockResp({
                "stop_reason": "max_tokens",
                "content": [
                    {"type": "thinking", "thinking": "Target Publish CTA is at normalized box [780, 45, 910, 95]..."},
                    {"type": "text", "text": '{"type": "cli'},  # Truncated mid-JSON!
                ],
                "usage": {"input_tokens": 900, "cache_read_input_tokens": 2100, "output_tokens": 8192},
            })
        return _MockResp({
            "stop_reason": "end_turn",
            "content": [
                {"type": "text", "text": '{"type":"click","target":"Publish","approx_box":[780,45,910,95],"screen_state":"normal"}'},
            ],
            "usage": {"input_tokens": 60, "cache_read_input_tokens": 3000, "output_tokens": 34},
        })

    pl_anth.session.post = _post_anth  # type: ignore[method-assign]
    act_a = pl_anth.plan("Click Publish", raw_png, [])
    assert act_a["type"] == "click" and act_a["approx_box"] == [780, 45, 910, 95]
    assert pl_anth.usage["truncated_rescues"] == 1
    assert len(sent_bodies_anth) == 2
    # Rescue call MUST disable thinking, cap `max_tokens=512`, and preserve 100% identical leading user message!
    assert sent_bodies_anth[1]["thinking"] == {"type": "disabled"}
    assert sent_bodies_anth[1]["max_tokens"] == 512
    assert sent_bodies_anth[1]["messages"][0] == sent_bodies_anth[0]["messages"][0]

    # 3B. OpenAI Chat Completions protocol: `finish_reason="length"` with `reasoning_content` and empty `content`
    sent_bodies_oai: list[dict[str, Any]] = []
    pl_oai = DeepSeekPlanner(api_key="sk-dummy", protocol="openai", reasoning_effort="low")

    def _post_oai(url: str, headers: dict, json: dict, timeout: float):  # noqa: A002
        del url, headers, timeout
        sent_bodies_oai.append(json)
        if len(sent_bodies_oai) == 1:
            return _MockResp({
                "choices": [{
                    "finish_reason": "length",
                    "message": {
                        "content": "",
                        "reasoning_content": "We should emit 2 steps: click search bar [200,100,500,150] then type query.",
                    },
                }],
                "usage": {"prompt_tokens": 1800, "prompt_cache_hit_tokens": 1200, "completion_tokens": 8192},
            })
        return _MockResp({
            "choices": [{
                "finish_reason": "stop",
                "message": {
                    "content": '{"steps":[{"type":"click","target":"search","approx_box":[200,100,500,150],"is_text_input":true},{"type":"type","text":"deepseek"}]}',
                },
            }],
            "usage": {"prompt_tokens": 1950, "prompt_cache_hit_tokens": 1800, "completion_tokens": 48},
        })

    pl_oai.session.post = _post_oai  # type: ignore[method-assign]
    acts_b = pl_oai.plan_batch("Search deepseek", raw_png, [], n=3)
    assert [a["type"] for a in acts_b] == ["click", "type"]
    assert pl_oai.usage["truncated_rescues"] == 1
    assert sent_bodies_oai[1]["thinking"] == {"type": "disabled"}
    assert sent_bodies_oai[1]["max_tokens"] == 512
    assert sent_bodies_oai[1]["messages"][:2] == sent_bodies_oai[0]["messages"][:2]


# ---------------------------------------------------------------------------
# 4. Step-40 Fold Dead-End Blacklist & `pulse_24x7` 3-Tier Adaptive Idle Backoff
# ---------------------------------------------------------------------------

def test_step4_archived_dead_ends_fold_invariance_and_pulse_3tier_idle_backoff(tmp_path: Path):
    # Part A: 40-step fold carries forward falsified dead-ends from 0..19 with 100% byte-stable prefix chunks
    history_46: list[dict[str, Any]] = []
    for i in range(46):
        if i == 3:
            history_46.append({
                "step": i,
                "action": {"type": "click", "target": "Fake Gray Submit", "approx_box": [810, 40, 920, 82]},
                "outcome": {"changed": False},
            })
        elif i == 11:
            history_46.append({
                "step": i,
                "action": {"type": "call_skill", "skill": "reply_thread", "anchor_box": [100, 300, 600, 480]},
                "outcome": {"changed": False, "vetoed": True, "error": "fleet_target_already_engaged:acc2"},
            })
        else:
            history_46.append({
                "step": i,
                "action": {"type": "click", "target": f"valid-item-{i}", "approx_box": [100, 100, 200, 140]},
                "outcome": {"changed": True},
            })

    dead_txt = summarize_archived_dead_ends(history_46[:20])
    assert '"Fake Gray Submit"@[810, 40, 920, 82] -> no_change' in dead_txt
    assert '"reply_thread"@[100, 300, 600, 480] -> fleet_target_already_engaged:acc2' in dead_txt
    assert "valid-item" not in dead_txt

    _, chunks_41, _ = build_append_only_blocks("Long harvest task", history_46[:41])
    _, chunks_46, _ = build_append_only_blocks("Long harvest task", history_46)
    assert "VERIFIED DEAD-ENDS IN 0..19" in chunks_41[0]
    # Leading archived chunks MUST remain 100% byte-for-byte identical as history grows from 41 -> 46!
    assert chunks_41[:5] == chunks_46[:5]

    # Part B: `pulse_24x7` 3-Tier Adaptive Idle Backoff (`1x` -> `2x` at 3 noops -> `4x` at 6 noops -> instant `1x` reset)
    assert compute_mission_idle_backoff_factor(0) == 1.0
    assert compute_mission_idle_backoff_factor(2) == 1.0
    assert compute_mission_idle_backoff_factor(3) == 2.0
    assert compute_mission_idle_backoff_factor(5) == 2.0
    assert compute_mission_idle_backoff_factor(6) == 4.0

    store = TaskStore(tmp_path / "pulse_backoff.db")
    mid = store.create_mission(
        tenant_id="t1",
        profile="p1",
        goal="Monitor creator comments",
        site="xiaohongshu.com",
        interval_min_s=600,
        interval_max_s=600,
        active_hour_start=0,
        active_hour_end=24,
        wake_immediately=True,
    )
    t_now = 1_800_000_000.0

    # Streaks 1 and 2 stay at Tier 0 (1x = 600s)
    store.update_mission_cursor(mid, cursor_dhash="aaaa1111aaaa1111", idle_pulse=True, now_ts=t_now)
    store.update_mission_cursor(mid, cursor_dhash="aaaa1111aaaa1111", idle_pulse=True, now_ts=t_now)
    m2 = store.get_mission(mid)
    assert m2 is not None and m2["idle_streak"] == 2

    # Streak 3 crosses into Tier 1 (2x = 1200s)
    store.update_mission_cursor(mid, cursor_dhash="aaaa1111aaaa1111", idle_pulse=True, now_ts=t_now)
    m3 = store.get_mission(mid)
    assert m3 is not None and m3["idle_streak"] == 3
    assert abs(float(m3["next_wake_at"]) - (t_now + 1200.0)) < 1.0

    # Streaks 4, 5, 6 -> Streak 6 crosses into Tier 2 (4x = 2400s)
    for _ in range(3):
        store.update_mission_cursor(mid, cursor_dhash="aaaa1111aaaa1111", idle_pulse=True, now_ts=t_now)
    m6 = store.get_mission(mid)
    assert m6 is not None and m6["idle_streak"] == 6
    assert abs(float(m6["next_wake_at"]) - (t_now + 2400.0)) < 1.0

    # Instant wake-up recovery: 1 real active pulse (`idle_pulse=False`) resets `idle_streak=0` & `1x` (600s)!
    store.update_mission_cursor(mid, cursor_dhash="bbbb2222bbbb2222", cursor_summary="hit", idle_pulse=False, now_ts=t_now)
    m_active = store.get_mission(mid)
    assert m_active is not None and m_active["idle_streak"] == 0
    assert abs(float(m_active["next_wake_at"]) - (t_now + 600.0)) < 1.0
