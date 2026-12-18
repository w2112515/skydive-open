"""Unit, E2E, and red-team tests for v1.1 Slice 5 (#13): Pluggable `DecisionProvider` (`Gemini Decision 2` & `JEV`)."""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from PIL import Image, ImageDraw

from sky.decision import (
    GeminiDecision2Provider,
    TypeSafeJevProvider,
    compute_axis_centroid,
    create_decision_provider,
)
from sky.grounding import DecisionGrounder, DeepSeekGrounder, create_grounder, render_crop_zoom_grid
from sky.mcp_server import SkyMcpDispatcher
from sky.orchestrator import run_task
from sky.profiles import ProfileStore
from sky.scheduler import SkyServiceEngine
from sky.slot_executor import _MockDesktop as MockDesktop
from sky.tasks import TaskStore


class _MockDecisionsServer:
    """In-process mock of `POST /v1beta/decisions` capturing requests and returning custom answers."""

    def __init__(self, handler_fn):
        self.handler_fn = handler_fn
        self.requests: list[dict[str, Any]] = []
        self._lock = threading.Lock()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # noqa: D401
                pass

            def do_POST(self):  # noqa: N802
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n).decode("utf-8"))
                rec = {
                    "path": self.path,
                    "headers": {k.lower(): v for k, v in self.headers.items()},
                    "body": body,
                }
                with outer._lock:
                    outer.requests.append(rec)
                code, resp_obj = outer.handler_fn(rec)
                raw = json.dumps(resp_obj).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}/v1beta/decisions"
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self) -> "_MockDecisionsServer":
        self._thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


def test_default_zero_paid_dependency_rule(monkeypatch):
    """AGENTS.md Rule #2: default `SKY_DECISION_PROVIDER=none` must never auto-bind paid keys unless opted in."""
    monkeypatch.delenv("SKY_DECISION_PROVIDER", raising=False)
    monkeypatch.delenv("SKY_USE_JEV", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "gem-secret-should-stay-unused-by-default")
    monkeypatch.setenv("TYPESAFE_API_KEY", "jev-secret-should-stay-unused-by-default")

    assert create_decision_provider() is None
    assert create_decision_provider("none") is None

    # Legacy SKY_USE_JEV=1 opt-in still works
    monkeypatch.setenv("SKY_USE_JEV", "1")
    prov_jev = create_decision_provider()
    assert isinstance(prov_jev, TypeSafeJevProvider)

    # Explicit Gemini Decision 2 or `auto` selects GeminiDecision2Provider
    monkeypatch.setenv("SKY_DECISION_PROVIDER", "gemini_decision_2")
    prov_gem = create_decision_provider()
    assert isinstance(prov_gem, GeminiDecision2Provider)

    monkeypatch.setenv("SKY_DECISION_PROVIDER", "auto")
    assert isinstance(create_decision_provider(), GeminiDecision2Provider)

    # Missing keys in non-strict mode degrade gracefully to None (zero crash!)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    assert create_decision_provider("gemini_decision_2") is None
    assert create_decision_provider("auto") is None


def test_gemini_decision2_protocol_security_and_1205_question_chunking():
    """Verify official `/v1beta/decisions` schema, security guards, 1-option passthrough, and >1,000 Q chunking."""
    # Reject insecure non-HTTPS remote URLs & cloud metadata SSRF
    with pytest.raises(ValueError, match="non-HTTPS"):
        GeminiDecision2Provider(api_key="k", endpoint_url="http://api.example.com/v1beta/decisions")
    with pytest.raises(ValueError, match="metadata"):
        GeminiDecision2Provider(api_key="k", endpoint_url="https://169.254.169.254/v1beta/decisions")

    # Verify evilgoogleapis.com is NOT treated as official googleapis.com domain
    p_evil = GeminiDecision2Provider(api_key="k-test", endpoint_url="https://evilgoogleapis.com/v1beta/decisions")
    assert "Authorization" in p_evil._headers()
    p_official = GeminiDecision2Provider(api_key="k-test")
    assert p_official._headers() == {"Content-Type": "application/json", "x-goog-api-key": "k-test"}

    def _mock_handler(rec: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        qs = rec["body"]["questions"]
        assert len(qs) <= 1000
        ans = {}
        for qid, spec in qs.items():
            if spec["type"] == "noul":
                ans[qid] = {"type": "noul", "noul": 0.82 if qid == "q_1199" else 0.04, "confidence": 0.95}
            elif spec["type"] == "choice":
                first_k = next(iter(spec["criteria"]))
                ans[qid] = {"type": "choice", "choice": first_k, "probabilities": {first_k: 0.9}, "confidence": None}
        return 200, {
            "answers": ans,
            "usageMetadata": {"inputTokenCount": 510, "outputTokenCount": 0},
        }

    img = Image.new("RGB", (320, 200), (245, 247, 250))
    buf_path_bytes = render_crop_zoom_grid(img, {"left": 0.2, "top": 0.2, "right": 0.5, "bottom": 0.5})[0]

    with _MockDecisionsServer(_mock_handler) as srv:
        prov = GeminiDecision2Provider(api_key="gem-key-123", endpoint_url=srv.url)

        # Single-option choice resolves locally in 0 HTTP calls
        one_opt = prov.ask(buf_path_bytes, {"only": {"type": "choice", "instructions": "pick", "criteria": {"a": "A"}}})
        assert one_opt["answers"]["only"]["choice"] == "a"
        assert len(srv.requests) == 0

        # >255 choice options rejected cleanly before network call
        too_many = {str(i): f"opt {i}" for i in range(256)}
        with pytest.raises(ValueError, match="2..255"):
            prov.choice(buf_path_bytes, "too many", too_many)

        # 1,205 questions auto-chunked into 2 calls (1,000 + 205) with 0 output tokens
        big_qs = {f"q_{i}": {"type": "noul", "instructions": f"Signal #{i}?"} for i in range(1205)}
        res = prov.ask(buf_path_bytes, big_qs, text_context="Reddit /r/saas feed")
        assert len(srv.requests) == 2
        assert len(srv.requests[0]["body"]["questions"]) == 1000
        assert len(srv.requests[1]["body"]["questions"]) == 205
        assert srv.requests[0]["headers"]["x-goog-api-key"] == "gem-key-123"
        assert srv.requests[0]["body"]["model"] == "gemini-decision-2"
        assert srv.requests[0]["body"]["input"][0]["mime_type"] == "image/jpeg"
        assert len(res["answers"]) == 1205
        assert res["answers"]["q_1199"]["noul"] == pytest.approx(0.82)
        assert prov.usage == {"input_tokens": 1020, "output_tokens": 0, "calls": 2}

        # Null confidence field handled safely without TypeError
        c_ans = prov.choice(buf_path_bytes, "pick state", {"ok": "healthy", "err": "broken"})
        assert c_ans["choice"] == "ok"
        assert c_ans["confidence"] == pytest.approx(0.9)


def test_dual_axis_subgrid_centroid_grounding_and_fallback():
    """Dual-axis 51-tick `choice` centroid reconstructs sub-tick coordinates within <=1.5px and falls back safely."""
    # Probability split across adjacent 2%-spaced ticks 48 and 50 -> exact centroid 49.0 with confidence 0.92!
    c_val, c_conf = compute_axis_centroid(
        {"type": "choice", "choice": "48", "probabilities": {"48": 0.46, "50": 0.46, "10": 0.08}}
    )
    assert c_val == pytest.approx(49.0, abs=0.01)
    assert c_conf == pytest.approx(0.92, abs=0.01)

    # Create 1280x800 desktop frame with a tiny 16x16 unlabeled bookmark icon at true pixel (915, 142)
    screen = Image.new("RGB", (1280, 800), (248, 249, 252))
    true_x, true_y = 915, 142
    ImageDraw.Draw(screen).rectangle((true_x - 8, true_y - 8, true_x + 8, true_y + 8), fill=(25, 110, 235))

    # Coarse approx_box is offset from true icon center (min dim = 20px <= 28px triggers 3x reticle zoom)
    coarse_box = {
        "left": (true_x - 22) / 1280,
        "right": (true_x - 2) / 1280,
        "top": (true_y - 6) / 800,
        "bottom": (true_y + 14) / 800,
    }
    _, (x0, y0, x1, y1) = render_crop_zoom_grid(screen, coarse_box, zoom=3)
    expected_gx = (true_x - x0) / (x1 - x0) * 100.0
    expected_gy = (true_y - y0) / (y1 - y0) * 100.0

    # Split probability across the two nearest even ticks bracketing expected_gx / expected_gy
    def _split_ticks(val: float) -> dict[str, float]:
        lo = max(0, min(98, int(val // 2) * 2))
        hi = lo + 2
        frac = max(0.0, min(1.0, (val - lo) / 2.0))
        return {str(lo): round(0.94 * (1.0 - frac), 4), str(hi): round(0.94 * frac, 4), "0": 0.06}

    fail_mode = {"fail": False}

    def _handler(rec: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        if fail_mode["fail"]:
            return 500, {"error": "simulated upstream outage"}
        return 200, {
            "answers": {
                "present": {"type": "noul", "noul": 0.97},
                "gx": {"type": "choice", "choice": "50", "probabilities": _split_ticks(expected_gx)},
                "gy": {"type": "choice", "choice": "50", "probabilities": _split_ticks(expected_gy)},
            },
            "usageMetadata": {"inputTokenCount": 640, "outputTokenCount": 0},
        }

    class _FallbackPlanner:
        def __init__(self):
            self.crop_calls = 0

        def locate_in_crop(self, crop_jpeg: bytes, target: str) -> dict[str, float]:
            del crop_jpeg, target
            self.crop_calls += 1
            return {"gx": expected_gx, "gy": expected_gy}

    fb_planner = _FallbackPlanner()
    with _MockDecisionsServer(_handler) as srv:
        prov = GeminiDecision2Provider(api_key="gem-k", endpoint_url=srv.url, timeout=2.0)
        grounder = create_grounder(fb_planner, prov)
        assert isinstance(grounder, DecisionGrounder)

        res = grounder.locate_target(screen, "tiny unlabeled bookmark icon", approx_box=coarse_box)
        assert res["source"] == "decision_crop_zoom"
        assert abs(res["x"] - true_x) <= 1.5
        assert abs(res["y"] - true_y) <= 1.5
        assert fb_planner.crop_calls == 0

        # Simulate Decision API 500 outage -> zero-crash fallback to DeepSeekGrounder!
        fail_mode["fail"] = True
        res_fb = grounder.locate_target(screen, "tiny unlabeled bookmark icon", approx_box=coarse_box)
        assert res_fb["source"] == "deepseek_crop_zoom"
        assert fb_planner.crop_calls == 1


def test_single_pass_inspect_screen_guardrail_and_url_provenance():
    """`DecisionGrounder.verify_done` enforces URL provenance first, and `run_task` blocks high-risk clicks in 1 pass."""
    calls: list[dict[str, Any]] = []

    def _handler(rec: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        calls.append(rec["body"])
        qs = rec["body"]["questions"]
        ans: dict[str, Any] = {
            "screen_state": {"type": "choice", "choice": "normal", "confidence": 0.96, "probabilities": {"normal": 0.96}}
        }
        if "goal_done" in qs:
            ans["goal_done"] = {"type": "noul", "noul": 0.94}
        if "is_high_risk" in qs:
            ans["is_high_risk"] = {"type": "noul", "noul": 0.91}
        return 200, {"answers": ans, "usageMetadata": {"inputTokenCount": 420, "outputTokenCount": 0}}

    img = Image.new("RGB", (800, 600), (255, 255, 255))
    with _MockDecisionsServer(_handler) as srv:
        prov = GeminiDecision2Provider(api_key="gem-k", endpoint_url=srv.url)
        grounder = DecisionGrounder(prov, DeepSeekGrounder(object()))

        # 1. Hallucinated URL is rejected BEFORE hitting Decision API!
        ok_fake, _, reason_fake = grounder.verify_done(
            img,
            "Extract post URL",
            result={"url": "https://reddit.com/r/saas/comments/fake999"},
            clipboard_history=["https://reddit.com/r/saas/comments/real123"],
        )
        assert ok_fake is False
        assert "hallucinated" in reason_fake.lower()
        assert len(calls) == 0

        # 2. Clipboard-verified URL passes and checks screen_state + goal_done in ONE request
        ok_real, score_real, _ = grounder.verify_done(
            img,
            "Extract post URL",
            result={"url": "https://reddit.com/r/saas/comments/real123"},
            clipboard_history=["https://reddit.com/r/saas/comments/real123"],
        )
        assert ok_real is True
        assert score_real == pytest.approx(0.94)
        assert len(calls) == 1
        assert set(calls[0]["questions"]) == {"screen_state", "goal_done"}

        # 3. `run_task` single-pass `inspect_screen` intercepts high-risk destructive click (`risk_prob=0.91`)
        class _RiskyPlanner:
            def plan_batch(self, goal: str, frame: bytes, history: list, n: int = 3, **kwargs) -> list[dict]:
                del goal, frame, history, n, kwargs
                return [{"type": "click", "target": "Permanently Delete Workspace", "approx_box": [300, 300, 500, 360]}]

        desk = MockDesktop(1280, 800)
        reviewed: list[dict] = []
        hist, status = run_task(
            desk,
            _RiskyPlanner(),
            prov,
            "Clean up settings",
            max_steps=4,
            enable_playbooks=False,
            risk_review=lambda info: (reviewed.append(info) or False),
        )
        assert status == "blocked"
        assert len(reviewed) == 1
        assert reviewed[0]["risk"] == pytest.approx(0.91)
        assert hist[-1]["outcome"]["reason"] == "high-risk action blocked by decision gate"


def test_pulse_24x7_120_signal_lead_radar_e2e(tmp_path: Path):
    """`pulse_24x7` 120-signal Lead Radar: 0 DeepSeek tokens on quiet feed, rescue on CAPTCHA, full extract on hit!"""
    store = TaskStore(tmp_path / "radar.db")
    pstore = ProfileStore(tmp_path / "tenants")

    radar_phase = {"mode": "quiet"}  # quiet -> captcha -> hit
    planner_contexts: list[str] = []

    class _CountingPlanner:
        def __init__(self):
            self.usage = {"input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 0}

        def plan_batch(self, goal: str, frame: bytes, history: list, n: int = 3, **kwargs) -> list[dict]:
            del goal, frame, n
            planner_contexts.append(str(kwargs.get("tenant_context") or ""))
            self.usage["input_tokens"] += 1500
            self.usage["output_tokens"] += 95
            if radar_phase["mode"] == "captcha":
                return [{"type": "reset", "screen_state": "captcha_or_login"}]
            if not history:
                return [{"type": "done", "result": {"lead_found": True, "topic": "anti-detect cloud browser"}}]
            return [{"type": "done", "result": {"lead_found": True}}]

        def verify_goal(self, goal: str, frame: bytes, *, result: Any = None) -> dict:
            del goal, frame, result
            return {"done": True, "confidence": 0.96, "reason": "ok"}

    def _decisions_handler(rec: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        qs = rec["body"]["questions"]
        ans: dict[str, Any] = {}
        for qid, spec in qs.items():
            if qid == "__screen_state__" or qid == "screen_state":
                st = "captcha_or_login" if radar_phase["mode"] == "captcha" else "normal"
                ans[qid] = {"type": "choice", "choice": st, "confidence": 0.96, "probabilities": {st: 0.96}}
            elif qid == "goal_done":
                ans[qid] = {"type": "noul", "noul": 0.95}
            elif spec["type"] == "noul":
                if radar_phase["mode"] == "hit" and qid in ("sig_7", "sig_88"):
                    ans[qid] = {"type": "noul", "noul": 0.93 if qid == "sig_7" else 0.87}
                else:
                    ans[qid] = {"type": "noul", "noul": 0.08}
        return 200, {"answers": ans, "usageMetadata": {"inputTokenCount": 780, "outputTokenCount": 0}}

    # Force distinct feed dHash on each new sandbox acquisition so `feed_unchanged_fast_check` sees new posts
    orig_boot = None

    with _MockDecisionsServer(_decisions_handler) as srv:
        engine = SkyServiceEngine(
            store,
            pstore,
            max_active_slots=2,
            backend="mock",
            planner_factory=_CountingPlanner,
            decision_factory=lambda: GeminiDecision2Provider(api_key="gem-k", endpoint_url=srv.url),
        )
        orig_boot = engine.slot_manager._boot_sandbox
        boot_counter = {"n": 0}

        def _varying_boot(lease, profile, *, url=None):
            orig_boot(lease, profile, url=url)
            boot_counter["n"] += 1
            k = boot_counter["n"]
            img = Image.new("RGB", (lease.width, lease.height), (240, 244, 250))
            draw = ImageDraw.Draw(img)
            # Distinct geometric bands ensure dHash changes across pulses
            draw.rectangle(((k * 137) % 700, 40, ((k * 137) % 700) + 320, 260 + (k * 53) % 300), fill=(30, 40, 65))
            draw.rectangle((40, (k * 191) % 420, 560, ((k * 191) % 420) + 180), fill=(190, 75, 45))
            lease.desk._img = img

        engine.slot_manager._boot_sandbox = _varying_boot
        engine.start()
        try:
            mcp = SkyMcpDispatcher(engine)
            signals = [f"Does a visible post ask about topic #{i}?" for i in range(120)]
            signals[7] = "Is someone asking for an anti-detect cloud browser for multi-account SaaS?"
            signals[88] = "Is someone looking for a zero-CDP visual computer-use agent?"

            # --- Pulse 1: Quiet feed (0 of 120 signals match; explicit JSON null threshold/interval tolerated!) ---
            disp = mcp.call_tool(
                "sky_dispatch",
                {
                    "goal": "Monitor Reddit r/saas for high-intent cloud browser leads",
                    "profile": "radar_acc_1",
                    "site": "reddit.com",
                    "mode": "pulse_24x7",
                    "watch_signals": signals,
                    "signal_threshold": None,
                    "interval_min_s": None,
                },
                tenant_id="ten_radar",
            )
            mid = disp["mission_ids"][0]
            tid1 = disp["initial_task_ids"][0]
            t1 = store.wait_for_task(tid1, tenant_id="ten_radar", timeout=8.0)
            assert t1 is not None and t1["status"] == "done"
            assert t1["result"]["triggered"] is False
            assert t1["result"]["evaluated_signals"] == 120
            assert len(planner_contexts) == 0  # DeepSeek planner NEVER invoked!

            u1 = store.summarize_usage("ten_radar")
            assert u1["ds_in_tok"] == 0
            assert u1["jev_calls"] == 1
            assert u1["decision_in_tok"] == 780

            # --- Pulse 2: CAPTCHA wall while 0 lead signals match -> MUST NOT silently skip as radar_clear! ---
            m_before_cap = store.get_mission(mid, tenant_id="ten_radar")
            dhash_after_p1 = m_before_cap["cursor_dhash"]
            radar_phase["mode"] = "captcha"
            with store._lock:
                store.conn.execute("UPDATE missions SET next_wake_at=? WHERE id=?", (time.time() - 1.0, mid))
                store.conn.commit()
            spawned2 = store.trigger_due_missions(tenant_id="ten_radar")
            assert len(spawned2) == 1
            tid2 = spawned2[0]
            t2 = store.wait_for_task(tid2, tenant_id="ten_radar", timeout=8.0, wake_on_rescue=True)
            assert t2 is not None and t2["status"] == "waiting_rescue"
            # Direct host-side rescue from radar: 0 DeepSeek planner invocations & cursor_dhash NOT poisoned!
            assert len(planner_contexts) == 0
            assert store.summarize_usage("ten_radar")["ds_in_tok"] == 0
            assert store.get_mission(mid, tenant_id="ten_radar")["cursor_dhash"] == dhash_after_p1
            # Cancel rescue cleanly so profile lock releases for Pulse 3
            r_url = mcp.format_task_view(t2)["rescue_url"]
            tok = r_url.rstrip("/").split("/")[-1]
            engine.rescue.complete(tok, action="cancel")
            t2_done = store.wait_for_task(tid2, tenant_id="ten_radar", timeout=5.0)
            assert t2_done is not None and t2_done["status"] == "cancelled"
            assert len(planner_contexts) == 0
            assert store.summarize_usage("ten_radar")["ds_in_tok"] == 0

            # --- Pulse 3: High-intent lead appears (sig_7=0.93, sig_88=0.87) -> wakes DeepSeek with matched signals! ---
            radar_phase["mode"] = "hit"
            with store._lock:
                store.conn.execute("UPDATE missions SET next_wake_at=? WHERE id=?", (time.time() - 1.0, mid))
                store.conn.commit()
            spawned3 = store.trigger_due_missions(tenant_id="ten_radar")
            assert len(spawned3) == 1
            tid3 = spawned3[0]
            t3 = store.wait_for_task(tid3, tenant_id="ten_radar", timeout=8.0)
            assert t3 is not None and t3["status"] == "done"
            assert t3["result"]["lead_found"] is True
            assert len(planner_contexts) >= 1
            assert "DECISION RADAR MATCHED SIGNALS ON CURRENT SCREEN:" in planner_contexts[-1]
            assert "anti-detect cloud browser" in planner_contexts[-1]
        finally:
            engine.stop()
            store.close()


def test_supervisor_round1_redteam_regressions():
    """Cover all 6 Round-1 supervisor adversarial probes: inf/nan centroid, JEV chunking+state, done CAPTCHA rescue, min_confidence, and link-local SSRF."""
    # 1. Probe 1 (🟠3): `inf`/`nan` in probabilities must never teleport centroid to (100.0, 1.0)
    c_inf = compute_axis_centroid({"choice": "12", "probabilities": {"12": float("inf"), "14": 0.5}})
    assert c_inf == (14.0, 1.0)
    c_all_nan = compute_axis_centroid({"choice": "12", "probabilities": {"12": float("nan")}})
    assert c_all_nan == (12.0, 0.75)
    assert compute_axis_centroid({"choice": "nan", "probabilities": {}}) is None

    # 2. Probe 6 (🔵2): Reject AWS ECS link-local 169.254.170.2, IPv6 fe80::1, IPv4-mapped IMDS, and fd00:ec2::254
    for bad_url in (
        "https://169.254.170.2/v1beta/decisions",
        "https://[fe80::1]/v1beta/decisions",
        "https://[::ffff:169.254.169.254]/v1beta/decisions",
        "https://[fd00:ec2::254]/v1beta/decisions",
    ):
        with pytest.raises(ValueError):
            GeminiDecision2Provider(api_key="k", endpoint_url=bad_url)

    # 3. Probe 3 (🟠1): TypeSafeJevProvider.evaluate_watch_signals includes `__screen_state__`, chunks >1,000 Qs, tolerates None
    jev_prov = TypeSafeJevProvider(api_key="jev-k")
    jev_batches: list[int] = []

    class _FakeResp:
        def __init__(self, payload: dict[str, Any]):
            self._payload = payload

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return self._payload

    def _fake_jev_post(url, headers=None, files=None, timeout=None):
        del url, headers, timeout
        req_json = json.loads(files["request"][1])
        qs = req_json["questions"]
        jev_batches.append(len(qs))
        ans = {}
        for qid in qs:
            if qid == "__screen_state__":
                ans[qid] = {"choice": "captcha_or_login", "confidence": 0.94}
            elif qid == "sig_1020":
                ans[qid] = {"noul": 0.89}
            else:
                ans[qid] = {"noul": None}
        return _FakeResp({"answers": ans, "usage": {"input_tokens": 310, "output_tokens": 0}})

    jev_prov.session.post = _fake_jev_post  # type: ignore[method-assign]
    sigs_1050 = [f"Lead signal #{i}" for i in range(1050)]
    j_radar = jev_prov.evaluate_watch_signals(b"\xff\xd8\xff\xe0fakejpeg", sigs_1050, threshold=0.7)
    assert jev_batches == [1000, 51]  # 1 `__screen_state__` + 1,050 signals chunked cleanly
    assert j_radar["screen_state"] == {"choice": "captcha_or_login", "confidence": 0.94}
    assert j_radar["triggered"] is True
    assert j_radar["matched_signals"][0]["index"] == 1020
    assert jev_prov.usage["calls"] == 2
    assert jev_prov.usage["input_tokens"] == 620

    # 4. Probe 4 (🟠2) & Probe 5 (🔵1): `done` on CAPTCHA triggers immediate rescue (0 wasted retries) & `done_confidence` respected
    state_flag = {"captcha": True}

    def _decisions_handler(rec: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        qs = rec["body"]["questions"]
        st = "captcha_or_login" if state_flag["captcha"] else "normal"
        ans: dict[str, Any] = {
            "screen_state": {"type": "choice", "choice": st, "confidence": 0.95, "probabilities": {st: 0.95}}
        }
        if "goal_done" in qs:
            ans["goal_done"] = {"type": "noul", "noul": 0.72}
        return 200, {"answers": ans, "usageMetadata": {"inputTokenCount": 390, "outputTokenCount": 0}}

    class _ImmediateDonePlanner:
        def __init__(self):
            self.calls = 0

        def plan_batch(self, goal: str, frame: bytes, history: list, n: int = 3, **kwargs) -> list[dict]:
            del goal, frame, history, n, kwargs
            self.calls += 1
            return [{"type": "done", "result": {"leads": []}}]

    with _MockDecisionsServer(_decisions_handler) as srv:
        prov = GeminiDecision2Provider(api_key="gem-k", endpoint_url=srv.url)
        desk = MockDesktop(1280, 800)

        # When rescue declines/times out: triggers rescue immediately on step 0 without 3 wasted planner calls!
        p_cap = _ImmediateDonePlanner()
        rescues: list[dict[str, Any]] = []
        _, st_blocked = run_task(
            desk,
            p_cap,
            prov,
            "Check feed leads",
            max_steps=5,
            enable_playbooks=False,
            on_rescue_needed=lambda info: (rescues.append(info) or False),
        )
        assert st_blocked == "blocked"
        assert len(rescues) == 1
        assert p_cap.calls == 1

        # When screen is normal and `done_confidence=0.65`, `goal_done=0.72` succeeds immediately!
        state_flag["captcha"] = False
        p_ok = _ImmediateDonePlanner()
        _, st_ok = run_task(
            desk,
            p_ok,
            prov,
            "Check feed leads",
            max_steps=5,
            enable_playbooks=False,
            done_confidence=0.65,
        )
        assert st_ok == "done"
        assert p_ok.calls == 1


def test_typesafe_jev_1_16_ltsafe_long_context_parity_and_batch_scout(monkeypatch):
    """Verify LTSafe `jev-1.16.0` pinning, 262K long-context header, full DecisionProvider parity, and batch scout."""
    from sky.commander import CampaignFlowExecutor, LegionToolbelt, batch_score_buying_intent
    from sky.jev import DEFAULT_JEV_LTS_MODEL as JEV_DEFAULT_2, Jev

    # 1. Default LTSafe model is pinned to `jev-1.16.0`, overridable via `SKY_JEV_MODEL` / `SKY_TYPESAFE_API_URL`, with SSRF checks
    monkeypatch.delenv("SKY_JEV_MODEL", raising=False)
    monkeypatch.delenv("SKY_TYPESAFE_API_URL", raising=False)
    jp = TypeSafeJevProvider(api_key="jev-k")
    jc = Jev(api_key="jev-k")
    assert jp.model == "jev-1.16.0"
    assert jc.model == JEV_DEFAULT_2 == "jev-1.16.0"

    with pytest.raises(ValueError, match="non-HTTPS"):
        TypeSafeJevProvider(api_key="jev-k", endpoint_url="http://api.example.com/v1/systemone")
    with pytest.raises(ValueError, match="metadata"):
        TypeSafeJevProvider(api_key="jev-k", endpoint_url="https://169.254.169.254/v1/systemone")

    monkeypatch.setenv("SKY_JEV_MODEL", "jev-1.16.0-custom")
    monkeypatch.setenv("SKY_TYPESAFE_API_URL", "https://api.us.typesafe.ai/v1/systemone")
    jp_env = TypeSafeJevProvider(api_key="jev-k")
    assert jp_env.model == "jev-1.16.0-custom"
    assert jp_env.endpoint_url == "https://api.us.typesafe.ai/v1/systemone"

    # 2. Capture calls across image+text, 262K auto long-context, `inspect_screen`, `locate_in_reticle_crop`, `score`, `audit_long_trajectory`
    recorded: list[dict[str, Any]] = []

    class _FakeResp:
        def __init__(self, payload: dict[str, Any]):
            self._payload = payload

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return self._payload

    def _mock_post(url, headers=None, files=None, json=None, timeout=None):  # noqa: A002
        del timeout
        import json as _json
        req_payload = json if json is not None else _json.loads(files["request"][1])
        recorded.append({
            "url": url,
            "headers": dict(headers or {}),
            "is_multipart": files is not None,
            "payload": req_payload,
        })
        qs = req_payload["questions"]
        ans: dict[str, Any] = {}
        for qid, spec in qs.items():
            if qid == "screen_state":
                ans[qid] = {"choice": "normal", "confidence": 0.96, "probabilities": {"normal": 0.96, "error": 0.04}}
            elif qid == "stuck_in_loop":
                ans[qid] = {"noul": 0.91}
            elif qid == "milestone_verified":
                ans[qid] = {"noul": 0.12}
            elif qid == "recommended_mode":
                ans[qid] = {"choice": "escalate_strategist", "confidence": 0.89, "probabilities": {"escalate_strategist": 0.89}}
            elif qid == "present":
                ans[qid] = {"noul": 0.95}
            elif qid == "target_box":
                ans[qid] = {"box": {"left": 0.40, "top": 0.20, "right": 0.60, "bottom": 0.40}, "confidence": 0.90}
            elif qid.endswith("_qualified"):
                ans[qid] = {"noul": 0.88}
            elif qid.endswith("_high_urgency"):
                ans[qid] = {"noul": 0.90}
            elif spec.get("type") == "score":
                ans[qid] = {"score": "high", "confidence": 0.87}
            else:
                ans[qid] = {"noul": 0.15}
        return _FakeResp({"answers": ans, "usage": {"input_tokens": 420, "output_tokens": 0}})

    monkeypatch.delenv("SKY_JEV_MODEL", raising=False)
    monkeypatch.delenv("SKY_TYPESAFE_API_URL", raising=False)
    jev = TypeSafeJevProvider(api_key="jev-k")
    jev.session.post = _mock_post  # type: ignore[method-assign]

    # Auto long-context header when text >= 24k chars, image+text inspect_screen
    triage = jev.inspect_screen(
        b"\xff\xd8\xff\xe0jpeg",
        goal="Complete signup",
        check_done=True,
        risk_action_desc="click Submit",
        text_context="step trace " * 2500,
    )
    assert triage["state"]["choice"] == "normal"
    assert triage["stuck_in_loop_prob"] == 0.91
    assert recorded[-1]["is_multipart"] is True
    assert recorded[-1]["headers"].get("TypeSafe-Danger-Zone-Images") == "true"
    assert recorded[-1]["headers"].get("TypeSafe-Danger-Zone-Long-Context") == "true"

    # Reticle crop localization & rubric scoring
    loc = jev.locate_in_reticle_crop(b"\xff\xd8\xff\xe0crop", "Submit")
    assert loc is not None and loc["gx"] == 50.0 and loc["gy"] == 30.0 and loc["confidence"] >= 0.85
    sc = jev.score(b"\xff\xd8\xff\xe0shot", "Quality?", ["low", "medium", "high"])
    assert sc["score"] == "high"

    # Text-only `audit_long_trajectory`: NO image header, YES Long-Context header
    audit = jev.audit_long_trajectory("step 0..40 stuck repeating click", goal="Open drawer")
    assert audit["stuck_in_loop_prob"] == 0.91
    assert audit["recommended_mode"] == "escalate_strategist"
    assert recorded[-1]["is_multipart"] is False
    assert "TypeSafe-Danger-Zone-Images" not in recorded[-1]["headers"]
    assert recorded[-1]["headers"].get("TypeSafe-Danger-Zone-Long-Context") == "true"

    # 3. `batch_score_buying_intent` executes 1 single API call for all surviving posts and skips Stage-1 negatives
    calls_before = jev.usage["calls"]
    posts = [
        {"title": "[Hiring] Senior Python Engineer", "body": "We are hiring for our SaaS team"},
        {"title": "多账号运营总是掉线，求推荐替代工具", "body": "我们团队10个人急需靠谱方案，月底上线"},
        {"title": "Agency struggling with Reddit bans", "body": "What do you use for warm accounts?"},
    ]
    batch_res = batch_score_buying_intent(posts, decision_provider=jev)
    assert jev.usage["calls"] == calls_before + 1
    assert batch_res[0]["filtered_reason"] == "hiring_post" and batch_res[0]["intent_score"] == 0
    assert "p0_qualified" not in recorded[-1]["payload"]["questions"]
    assert batch_res[1]["jev_calibrated"] is True and batch_res[1]["intent_score"] >= 85
    assert batch_res[2]["jev_calibrated"] is True and batch_res[2]["qualified"] is True

    # Offline fallback (`decision_provider=None`) still scores deterministically with 0 API calls
    off_res = batch_score_buying_intent(posts, decision_provider=None)
    assert off_res[0]["intent_score"] == 0 and off_res[1]["qualified"] is True

    # `CampaignFlowExecutor` & `LegionToolbelt` wire `decision_provider` cleanly with Biba provenance
    dag_res = CampaignFlowExecutor(decision_provider=jev).execute({
        "nodes": [{"id": "hs1", "type": "hotspot_scout", "config": {"posts": posts, "min_intent_score": 70}}]
    })
    assert len(dag_res["node_outputs"]["hs1"]["qualified_leads"]) == 2
    tb = LegionToolbelt(decision_provider=jev)
    tb_out = tb.invoke("batch_score_buying_intent", {"posts": posts})
    assert tb_out["origin_class"] == "EXTERNAL_UNTRUSTED" and len(tb_out["results"]) == 3

