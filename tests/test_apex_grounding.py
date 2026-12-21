"""Comprehensive Sniper Grounding & Pluggable SpecialistGrounder Test Suite (`Bone #1`).

Covers:
  1. `SpecialistGrounder` (`UI-TARS-1.5` 28px `smart_resize` + `0..1000` + `<point>`, `Qwen2.5/3-VL` `bbox_2d`/`point_2d`,
     `GTA1`/`Jedi`), strict SSRF endpoint validation, and zero-crash MoG fallback to pure DeepSeek.
  2. Multi-scale dark-mode, EU-GDPR royal-blue CTA pill (`2x` Lanczos white-glyph binary pass), prose-line hijack
     penalty (`line_words >= 5`), and widescreen (`>=1366px`) `0-Token` `local_ocr_snap`.
  3. `<8ms` 0-GPU CPU micro-icon detector (`detect_salient_ui_controls_in_roi`), single-icon `local_icon_snap`
     (`×` close, `⌄` chevron, `☐` checkbox, `⋯` kebab), and multi-icon toolbar `[1]..[K]` disambiguation.
  4. `<3ms` zero-OCR `refine_text_input_box` (horizontal border scan + upper-38% floating-label avoidance + right
     eye/clear icon trim, strictly inside `approx_box_01`).
  5. `TombstoneMemory` (`dHash <= 6` matching, `dhash_box_cache` invalidation, interior repulsion, red `✕` crop markers).
  6. `AGENTS.md` Rule #10 invariants (`is_text_input` never calls `local_ocr_snap`, `probe_ibeam_input_focus` never
     steps outside `box_01`, `check_destructive_click_veto` blocks `Delete Account`/`Logout`/`注销账号` while allowing
     `Remove from cart`).
"""
from __future__ import annotations

import io
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

import pytest
from PIL import Image, ImageDraw

import sky.grounding as grounding_mod
from sky.grounding import (
    DeepSeekGrounder,
    SpecialistGrounder,
    TombstoneMemory,
    check_destructive_click_veto,
    create_grounder,
    create_specialist_grounder,
    detect_salient_ui_controls_in_roi,
    ground,
    local_icon_snap,
    local_ocr_snap,
    parse_specialist_grounder_output,
    probe_ibeam_input_focus,
    refine_text_input_box,
    render_crop_zoom_grid,
    smart_resize_dimensions,
    smart_resize_wh,
    validate_grounder_endpoint_url,
)
from sky.pixels import dhash_bytes


class _MockOpenAIGrounderServer:
    def __init__(self, handler_fn):
        self._handler_fn = handler_fn
        self.requests: list[dict[str, Any]] = []
        outer = self

        class _H(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                n = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(n)
                body = json.loads(raw.decode("utf-8"))
                outer.requests.append({"path": self.path, "headers": dict(self.headers), "body": body})
                status, payload = outer._handler_fn(body)
                resp_bytes = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(resp_bytes)))
                self.end_headers()
                self.wfile.write(resp_bytes)

            def log_message(self, *_args):
                return

        self._httpd = HTTPServer(("127.0.0.1", 0), _H)
        self.port = self._httpd.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}/v1"
        self._thr = threading.Thread(target=self._httpd.serve_forever, daemon=True)

    def __enter__(self):
        self._thr.start()
        return self

    def __exit__(self, *_exc):
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thr.join(timeout=2.0)


# ---------------------------------------------------------------------------
# 1. SpecialistGrounder Parsers, SSRF Defense & Zero-Crash MoG Fallback
# ---------------------------------------------------------------------------

def test_specialist_grounder_parsers_across_ui_tars_qwen_vl_and_gta1():
    # Exact 28px smart_resize check (`1920x1080` -> `1092x1932` in HxW, `1932x1092` in WxH)
    rh, rw = smart_resize_dimensions(1080, 1920)
    assert (rw, rh) == (1932, 1092)
    assert rw % 28 == 0 and rh % 28 == 0
    assert smart_resize_wh(1366, 768) == (1372, 756)

    # A1. UI-TARS-1.5 `start_box` in 28px `smart_resize` pixel dimensions (`1932x1092`)
    p_tars_sr = parse_specialist_grounder_output(
        "Thought: Click the Post button at bottom right.\nAction: click(start_box='(1449, 819)')",
        provider="ui_tars",
        model="ByteDance-Seed/UI-TARS-1.5-7B",
        image_size=(1920, 1080),
    )
    assert p_tars_sr is not None
    assert p_tars_sr["coord_scale"] == "smart_resize"
    assert p_tars_sr["point_01"] == pytest.approx((0.75, 0.75), abs=0.002)

    # A2. UI-TARS `0..1000` scale (`click(start_box='(500, 250)')`, `point='(x,y)'`, `<point>x y</point>`, `[x1,y1,x2,y2]`)
    p_tars_1k = parse_specialist_grounder_output(
        "Action: click(start_box='(500, 250)')",
        provider="ui_tars",
        model="UI-TARS-1.0-7B",
        image_size=(1920, 1080),
    )
    assert p_tars_1k is not None and p_tars_1k["point_01"] == pytest.approx((0.50, 0.25), abs=0.002)

    p_tars_pt = parse_specialist_grounder_output(
        "click(point='<point>620 410</point>')",
        provider="ui_tars",
        coord_scale="1000",
        image_size=(1366, 768),
    )
    assert p_tars_pt is not None and p_tars_pt["point_01"] == pytest.approx((0.62, 0.41), abs=0.002)

    p_tars_box = parse_specialist_grounder_output(
        "click(start_box='[100, 200, 300, 400]')",
        provider="ui_tars",
        coord_scale="1000",
        image_size=(1366, 768),
    )
    assert p_tars_box is not None
    assert p_tars_box["box"] == pytest.approx({"left": 0.1, "top": 0.2, "right": 0.3, "bottom": 0.4}, abs=0.002)

    # Self-disambiguation: if `smart_resized_size=(1372, 756)` is active, `y=920 > 756` self-identifies `0..1000`!
    p_self_1k = parse_specialist_grounder_output(
        "<point>500 920</point>",
        provider="ui_tars",
        smart_resized_size=(1372, 756),
        image_size=(1366, 768),
    )
    assert p_self_1k is not None and p_self_1k["point_01"] == pytest.approx((0.50, 0.92), abs=0.002)

    # B. Qwen2.5-VL (pixel / smart_resize) and Qwen3-VL (`0..1000`) `bbox_2d` / `point_2d`
    p_qwen3 = parse_specialist_grounder_output(
        '```json\n[{"bbox_2d": [200, 300, 400, 500], "point_2d": [300, 400]}]\n```',
        provider="qwen_vl",
        model="Qwen3-VL-8B-Instruct",
        image_size=(1920, 1080),
    )
    assert p_qwen3 is not None
    assert p_qwen3["point_01"] == pytest.approx((0.30, 0.40), abs=0.002)
    assert p_qwen3["box"]["left"] == pytest.approx(0.20, abs=0.002)

    p_qwen25_px = parse_specialist_grounder_output(
        '{"bbox_2d": [960, 540, 1440, 810]}',
        provider="qwen_vl",
        coord_scale="pixels",
        image_size=(1920, 1080),
    )
    assert p_qwen25_px is not None
    assert p_qwen25_px["box"] == pytest.approx({"left": 0.50, "top": 0.50, "right": 0.75, "bottom": 0.75}, abs=0.002)

    # C. GTA1 / Jedi / OS-Atlas (`smart_resize` auto, `0..1`, `0..1000`, image pixels, and `<tool_call>` JSON)
    p_gta_sr_auto = parse_specialist_grounder_output(
        "(686, 378)",
        provider="gta1",
        model="HelloKKMe/GTA1-7B",
        image_size=(1366, 768),
    )
    assert p_gta_sr_auto is not None
    assert p_gta_sr_auto["coord_scale"] == "smart_resize"
    assert p_gta_sr_auto["point_01"] == pytest.approx((0.50, 0.50), abs=0.002)

    p_tars_default_sr = parse_specialist_grounder_output(
        "click(start_box='(686, 378)')",
        provider="ui_tars",
        image_size=(1366, 768),
    )
    assert p_tars_default_sr is not None
    assert p_tars_default_sr["coord_scale"] == "smart_resize"
    assert p_tars_default_sr["point_01"] == pytest.approx((0.50, 0.50), abs=0.002)

    p_gta_01 = parse_specialist_grounder_output("(0.325, 0.675)", provider="gta1", image_size=(1440, 900))
    assert p_gta_01 is not None and p_gta_01["point_01"] == pytest.approx((0.325, 0.675), abs=0.002)

    p_gta_px = parse_specialist_grounder_output("(1080, 450)", provider="gta1", coord_scale="pixels", image_size=(1440, 900))
    assert p_gta_px is not None and p_gta_px["point_01"] == pytest.approx((0.75, 0.50), abs=0.002)

    p_jedi = parse_specialist_grounder_output(
        '<tool_call>{"name": "computer_use", "arguments": {"action": "left_click", "coordinate": [800, 250]}}</tool_call>',
        provider="gta1",
        model="jedi-7b",
        image_size=(1920, 1080),
    )
    assert p_jedi is not None and p_jedi["point_01"] == pytest.approx((0.80, 0.25), abs=0.002)


def test_specialist_grounder_ssrf_guard_and_mog_live_fallback(monkeypatch):
    # Default standalone Rule #2 check: SKY_GROUNDER_PROVIDER unset/none & TYPESAFE_API_KEY unset
    monkeypatch.delenv("SKY_GROUNDER_PROVIDER", raising=False)
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    assert create_specialist_grounder() is None

    # Strict SSRF endpoint rejection across metadata IPs, IPv4-mapped IPv6, integer IP, and remote plain HTTP
    ssrf_urls = [
        "http://169.254.169.254/latest/meta-data/",
        "https://169.254.169.254/v1",
        "https://metadata.google.internal/v1",
        "https://100.100.100.200/v1",
        "https://[fd00:ec2::254]/v1",
        "https://[::ffff:169.254.169.254]/v1",
        "http://0.0.0.0:8000/v1",
        "https://2852039166/v1",
        "http://grounder.external-example.com/v1",
        "https://user:secret@api.example.com/v1",
    ]
    for bad_url in ssrf_urls:
        with pytest.raises(ValueError):
            validate_grounder_endpoint_url(bad_url)

    assert validate_grounder_endpoint_url("http://127.0.0.1:8000/v1") == "http://127.0.0.1:8000/v1"
    assert validate_grounder_endpoint_url("https://grounder.example.com/v1") == "https://grounder.example.com/v1"

    # Live loopback MoG test: SpecialistGrounder succeeds -> then 503 outage falls back cleanly to pure DeepSeek!
    server_state = {"fail": False}
    screen = Image.new("RGB", (1366, 768), (245, 247, 250))
    # 1366x768 smart_resize -> 1372x756; target pixel (683, 384) -> (686, 378) in smart_resize
    true_x, true_y = 683.0, 384.0

    def _mock_vllm(body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        if server_state["fail"]:
            return 503, {"error": "vllm overloaded"}
        return 200, {
            "choices": [{"message": {"content": "Action: click(start_box='(686, 378)')"}}],
            "usage": {"prompt_tokens": 520, "completion_tokens": 14},
        }

    class _FallbackPlanner:
        def __init__(self):
            self.zoom_calls = 0

        def locate_in_crop(self, crop_jpeg: bytes, target: str) -> dict[str, float]:
            del crop_jpeg, target
            self.zoom_calls += 1
            return {"gx": 50.0, "gy": 50.0}

    fb = _FallbackPlanner()
    approx = {"left": (true_x - 10) / 1366, "right": (true_x + 10) / 1366, "top": (true_y - 10) / 768, "bottom": (true_y + 10) / 768}

    with _MockOpenAIGrounderServer(_mock_vllm) as srv:
        spec = SpecialistGrounder("ui_tars", base_url=srv.base_url, api_key="local-tok", timeout=2.0)
        g = create_grounder(fb, specialist=spec)
        monkeypatch.setattr(grounding_mod, "pytesseract", None)

        res_ok = g.ground(screen, "custom unlabeled canvas widget", approx_box=approx)
        assert res_ok["source"] == "specialist_ui_tars"
        assert abs(res_ok["x"] - true_x) <= 2.0
        assert abs(res_ok["y"] - true_y) <= 2.0
        assert fb.zoom_calls == 0

        # Outage -> zero-crash fallback to pure-DeepSeek 3x Crop-and-Zoom!
        server_state["fail"] = True
        res_fb = g.ground(screen, "custom unlabeled canvas widget", approx_box=approx)
        assert res_fb["source"] == "deepseek_crop_zoom"
        assert fb.zoom_calls == 1

    # HTTP 307/302 Redirect SSRF guard: must NEVER follow `Location: http://169.254.169.254/...`!
    redirect_hits = {"n": 0}

    class _RedirectHandler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            n_b = int(self.headers.get("Content-Length", "0"))
            _ = self.rfile.read(n_b)
            redirect_hits["n"] += 1
            self.send_response(307)
            self.send_header("Location", "http://169.254.169.254/latest/meta-data/")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *_a):
            return

    redir_httpd = HTTPServer(("127.0.0.1", 0), _RedirectHandler)
    redir_thr = threading.Thread(target=redir_httpd.serve_forever, daemon=True)
    redir_thr.start()
    try:
        spec_redir = SpecialistGrounder(
            "ui_tars",
            base_url=f"http://127.0.0.1:{redir_httpd.server_address[1]}/v1",
            api_key="secret-token",
            timeout=2.0,
        )
        assert spec_redir.locate_target(screen, "Submit") is None
        assert redirect_hits["n"] == 1
        assert spec_redir.usage["errors"] == 1

        fb_redir = _FallbackPlanner()
        g_redir = create_grounder(fb_redir, specialist=spec_redir)
        res_redir_fb = g_redir.ground(screen, "custom unlabeled canvas widget", approx_box=approx)
        assert res_redir_fb["source"] == "deepseek_crop_zoom"
        assert fb_redir.zoom_calls == 1
    finally:
        redir_httpd.shutdown()
        redir_httpd.server_close()
        redir_thr.join(timeout=2.0)


# ---------------------------------------------------------------------------
# 2. Dark-Mode, Colored/Blue EU-GDPR CTA Pill, Prose Penalty & Widescreen OCR
# ---------------------------------------------------------------------------

def test_dark_mode_colored_cta_pill_prose_veto_and_widescreen_local_ocr_snap(monkeypatch):
    calls_seen: list[dict[str, Any]] = []

    class _SyntheticTess:
        class Output:
            DICT = "dict"

        @staticmethod
        def image_to_data(im: Image.Image, lang: str = "eng", config: str = "", output_type: str = "dict") -> dict[str, Any]:
            del lang, output_type
            gray = im.convert("L")
            hist = gray.histogram()
            tot = max(1, gray.width * gray.height)
            mean_l = sum(i * c for i, c in enumerate(hist)) / float(tot)
            calls_seen.append({"size": im.size, "mode": im.mode, "mean_luma": mean_l, "config": config})

            # Simulate real Tesseract behavior verified on NL (`#141`):
            #   - Raw RGB / raw grayscale misses white text on dark/royal-blue pills, returning ONLY gray prose text!
            #   - `2x` Lanczos inverted / white-glyph binary (`mean_luma > 180`, `--psm 6`) reads crisp black-on-white pill text!
            if im.mode == "L" and mean_l >= 175.0 and "--psm 6" in config:
                # Both the prose line AND the standalone royal-blue "Consent" pill are decoded on `2x` binary pass
                return {
                    "text": ["withdraw", "consent", "in", "privacy", "and", "cookie", "settings", "Consent"],
                    "conf": ["89", "90", "88", "91", "88", "90", "89", "96"],
                    "left": [20, 110, 190, 220, 290, 330, 400, im.width // 2 - 44],
                    "top": [18, 18, 18, 18, 18, 18, 18, int(im.height * 0.68)],
                    "width": [82, 72, 22, 62, 34, 62, 72, 88],
                    "height": [24, 24, 24, 24, 24, 24, 24, 30],
                    "block_num": [1, 1, 1, 1, 1, 1, 1, 2],
                    "par_num": [1, 1, 1, 1, 1, 1, 1, 1],
                    "line_num": [1, 1, 1, 1, 1, 1, 1, 1],
                }
            return {"text": [], "conf": [], "left": [], "top": [], "width": [], "height": []}

    monkeypatch.setattr(grounding_mod, "pytesseract", _SyntheticTess)
    monkeypatch.setattr(grounding_mod, "get_tesseract_lang", lambda: "eng")

    # Case A: EU GDPR white modal (`255`) with gray prose above and royal-blue `Consent` pill (`RGB(25,103,210)`) + white glyph ink
    modal = Image.new("RGB", (1366, 768), (255, 255, 255))
    dr = ImageDraw.Draw(modal)
    # Royal-blue Consent pill at (710..840, 600..638) -> center y = 619 (0.806)
    dr.rounded_rectangle((710, 600, 840, 638), radius=16, fill=(25, 103, 210))
    dr.rectangle((742, 612, 808, 626), fill=(250, 252, 255))  # high-luma white glyph strokes inside pill

    approx_consent = {"left": 0.49, "top": 0.74, "right": 0.66, "bottom": 0.85}
    t0 = time.perf_counter()
    snapped_consent = local_ocr_snap(modal, approx_consent, "Consent button")
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert snapped_consent is not None
    assert elapsed_ms < 50.0
    # Must snap to the lower standalone royal-blue "Consent" pill (~0.80), NEVER the upper 7-word prose "consent"!
    snap_cy = (snapped_consent["top"] + snapped_consent["bottom"]) * 0.5
    assert snap_cy > 0.78, f"Expected royal-blue Consent pill (>0.78), got {snap_cy}"

    # Case B: Dark-mode screen (`#0F1419`, `mean_luma < 110`) small `<90px` crop `2x` Lanczos inversion
    dark_screen = Image.new("RGB", (1366, 768), (15, 20, 25))
    dr_d = ImageDraw.Draw(dark_screen)
    dr_d.rounded_rectangle((1080, 610, 1180, 646), radius=18, fill=(29, 155, 240))
    dr_d.rectangle((1108, 622, 1152, 634), fill=(255, 255, 255))
    approx_dark = {"left": 1075 / 1366, "top": 606 / 768, "right": 1185 / 1366, "bottom": 650 / 768}
    snapped_dark = local_ocr_snap(dark_screen, approx_dark, "Consent button")
    assert snapped_dark is not None

    # Case C: Widescreen (`1600x900`) shifted `approx_box` where tight `36px` ROI misses, expanded `0.14*W` window hits!
    wide_img = Image.new("RGB", (1600, 900), (248, 250, 252))
    dr_w = ImageDraw.Draw(wide_img)
    # True button sits 150px to the right of planner's `approx_box` (`x = 960..1090, y = 440..480`)
    dr_w.rounded_rectangle((960, 440, 1090, 480), radius=8, fill=(254, 152, 15))
    dr_w.rectangle((985, 454, 1065, 466), fill=(255, 255, 255))

    class _WidescreenTess:
        class Output:
            DICT = "dict"

        @staticmethod
        def image_to_data(im: Image.Image, lang: str = "eng", config: str = "", output_type: str = "dict") -> dict[str, Any]:
            del lang, config, output_type
            # Only present when the widescreen-expanded ROI actually includes the orange pill `(254, 152, 15)`!
            rgb_im = im.convert("RGB")
            r_c, g_c, b_c = rgb_im.getpixel((max(0, rgb_im.width - 60), max(0, rgb_im.height // 2 - 14)))
            if r_c > 220 and 120 <= g_c <= 180 and b_c < 50:
                return {
                    "text": ["Proceed", "To", "Checkout"],
                    "conf": ["95", "94", "96"],
                    "left": [im.width - 130, im.width - 75, im.width - 52],
                    "top": [im.height // 2 - 8, im.height // 2 - 8, im.height // 2 - 8],
                    "width": [50, 18, 48],
                    "height": [18, 18, 18],
                    "block_num": [1, 1, 1],
                    "par_num": [1, 1, 1],
                    "line_num": [1, 1, 1],
                }
            return {"text": [], "conf": [], "left": [], "top": [], "width": [], "height": []}

    monkeypatch.setattr(grounding_mod, "pytesseract", _WidescreenTess)
    shifted_approx = {"left": 740 / 1600, "top": 440 / 900, "right": 830 / 1600, "bottom": 480 / 900}
    snapped_wide = local_ocr_snap(wide_img, shifted_approx, "Proceed To Checkout button")
    assert snapped_wide is not None
    assert snapped_wide["left"] * 1600 > 900

    # Case D: Static large `<h1>Sign in</h1>` heading vs bordered `<button>Sign in</button>` pill
    login_card = Image.new("RGB", (1366, 768), (255, 255, 255))
    dr_l = ImageDraw.Draw(login_card)
    # Filled blue button at y = 415..452 (`x = 580..720`), while static `<h1>Sign in</h1>` sits at y = 350..382
    dr_l.rounded_rectangle((580, 415, 720, 452), radius=8, fill=(25, 103, 210))

    class _HeadingVsButtonTess:
        class Output:
            DICT = "dict"

        @staticmethod
        def image_to_data(im: Image.Image, lang: str = "eng", config: str = "", output_type: str = "dict") -> dict[str, Any]:
            del im, lang, config, output_type
            return {
                "text": ["Sign", "in", "Sign", "in"],
                "conf": ["95", "95", "95", "95"],
                "left": [40, 102, 56, 104],
                "top": [14, 14, 84, 84],
                "width": [56, 30, 42, 24],
                "height": [30, 30, 18, 18],
                "block_num": [1, 1, 2, 2],
                "par_num": [1, 1, 1, 1],
                "line_num": [1, 1, 1, 1],
            }

    monkeypatch.setattr(grounding_mod, "pytesseract", _HeadingVsButtonTess)
    # Even if `approx_box` sits halfway between `<h1>` (y=365) and `<button>` (y=433):
    mid_approx = {"left": 560 / 1366, "top": 360 / 768, "right": 740 / 1366, "bottom": 445 / 768}
    snapped_btn = local_ocr_snap(login_card, mid_approx, "Sign in button")
    assert snapped_btn is not None
    assert ((snapped_btn["top"] + snapped_btn["bottom"]) * 0.5) * 768 > 410.0


# ---------------------------------------------------------------------------
# 3. 0-Token `<8ms` CPU Micro-Icon Detector & Multi-Icon Toolbar `[1]..[K]`
# ---------------------------------------------------------------------------

def test_cpu_micro_icon_detector_close_x_and_composer_toolbar_disambiguation(monkeypatch):
    monkeypatch.setattr(grounding_mod, "pytesseract", None)

    # A. Modal `×` close button (`0-Token` `local_icon_snap` in `<8ms`, zero LLM calls!)
    modal_img = Image.new("RGB", (1366, 768), (248, 249, 251))
    dr = ImageDraw.Draw(modal_img)
    close_cx, close_cy = 980, 160
    dr.line([(close_cx - 7, close_cy - 7), (close_cx + 7, close_cy + 7)], fill=(30, 35, 42), width=2)
    dr.line([(close_cx - 7, close_cy + 7), (close_cx + 7, close_cy - 7)], fill=(30, 35, 42), width=2)

    approx_close = {
        "left": (close_cx - 24) / 1366,
        "top": (close_cy - 20) / 768,
        "right": (close_cx + 18) / 1366,
        "bottom": (close_cy + 22) / 768,
    }
    t0 = time.perf_counter()
    cands_close = detect_salient_ui_controls_in_roi(modal_img, approx_close, target_desc="Modal close × button")
    dt_ms = (time.perf_counter() - t0) * 1000.0
    assert dt_ms < 15.0  # `<8ms` typical (~1.5ms on desktop CPU)
    assert len(cands_close) == 1
    assert "close" in cands_close[0]["kind_hints"]

    snap_x = local_icon_snap(modal_img, approx_close, "Close × icon")
    assert snap_x is not None

    class _ZeroCallPlanner:
        def locate_in_crop(self, *_a, **_kw):
            raise AssertionError("Single unmistakable close × icon should snap at 0 LLM tokens!")

    g_zero = DeepSeekGrounder(_ZeroCallPlanner())
    res_close = g_zero.ground(modal_img, "Close × icon on modal", approx_box=approx_close)
    assert res_close["source"] == "local_icon_snap"
    assert abs(res_close["x"] - close_cx) <= 2.5
    assert abs(res_close["y"] - close_cy) <= 2.5

    # B. Multi-icon composer toolbar `[Media, GIF, Poll, Emoji]` (`20x20px` icons spaced 36px apart)
    toolbar_img = Image.new("RGB", (1366, 768), (15, 20, 25))  # Dark-mode X composer!
    dr_t = ImageDraw.Draw(toolbar_img)
    ty = 520
    centers_x = [420, 462, 504, 546]  # [1]=Media, [2]=GIF, [3]=Poll, [4]=Emoji
    blue = (29, 155, 240)
    # [1] Media frame icon
    dr_t.rectangle((centers_x[0] - 9, ty - 8, centers_x[0] + 9, ty + 8), outline=blue, width=2)
    dr_t.ellipse((centers_x[0] - 4, ty - 4, centers_x[0] - 1, ty - 1), fill=blue)
    # [2] GIF badge icon
    dr_t.rectangle((centers_x[1] - 10, ty - 8, centers_x[1] + 10, ty + 8), outline=blue, width=2)
    dr_t.line([(centers_x[1] - 5, ty), (centers_x[1] + 5, ty)], fill=blue, width=2)
    # [3] Poll 3-bar icon (our target!)
    dr_t.line([(centers_x[2] - 8, ty - 6), (centers_x[2] + 4, ty - 6)], fill=blue, width=2)
    dr_t.line([(centers_x[2] - 8, ty), (centers_x[2] + 9, ty)], fill=blue, width=2)
    dr_t.line([(centers_x[2] - 8, ty + 6), (centers_x[2] + 1, ty + 6)], fill=blue, width=2)
    # [4] Emoji smiley icon
    dr_t.ellipse((centers_x[3] - 9, ty - 9, centers_x[3] + 9, ty + 9), outline=blue, width=2)
    dr_t.point([(centers_x[3] - 3, ty - 2), (centers_x[3] + 3, ty - 2)], fill=blue)

    approx_toolbar = {
        "left": 400 / 1366,
        "top": (ty - 18) / 768,
        "right": 566 / 1366,
        "bottom": (ty + 18) / 768,
    }
    cands_tb = detect_salient_ui_controls_in_roi(toolbar_img, approx_toolbar, target_desc="Poll icon in composer toolbar")
    assert len(cands_tb) == 4
    assert [c["index"] for c in cands_tb] == [1, 2, 3, 4]
    # Because 4 icons sit side-by-side, `local_icon_snap` MUST NOT guess blindly — it defers to `[1]..[4]` 3x Crop-Zoom!
    assert local_icon_snap(toolbar_img, approx_toolbar, "Poll icon in composer toolbar") is None

    seen_prompts: list[str] = []

    class _ToolbarSniperPlanner:
        def locate_in_crop(self, crop_jpeg: bytes, query_target: str) -> dict[str, float]:
            assert len(crop_jpeg) > 1000
            seen_prompts.append(query_target)
            # Parse `[3]=(gx,gy)` directly from the injected candidate anchor legend!
            import re as _re

            m = _re.search(r"\[3\]=\(([0-9.]+),([0-9.]+)\)", query_target)
            assert m is not None, f"Expected [3]=(gx,gy) anchor in prompt, got: {query_target}"
            return {"gx": float(m.group(1)), "gy": float(m.group(2))}

    g_tb = DeepSeekGrounder(_ToolbarSniperPlanner())
    res_poll = g_tb.ground(toolbar_img, "Poll icon in composer toolbar", approx_box=approx_toolbar)
    assert res_poll["source"] == "deepseek_crop_zoom"
    assert abs(res_poll["x"] - centers_x[2]) <= 1.5
    assert abs(res_poll["y"] - ty) <= 1.5

    # C. Checkbox `☐` and Three-Dots `⋯` kebab icons snap cleanly at 0 LLM tokens (`local_icon_snap`)
    cb_img = Image.new("RGB", (1366, 768), (255, 255, 255))
    dr_cb = ImageDraw.Draw(cb_img)
    dr_cb.rectangle((310, 410, 328, 428), outline=(40, 48, 60), width=2)
    approx_cb = {"left": 296 / 1366, "top": 396 / 768, "right": 342 / 1366, "bottom": 442 / 768}
    res_cb = g_zero.ground(cb_img, "Agree to terms checkbox", approx_box=approx_cb)
    assert res_cb["source"] == "local_icon_snap"
    assert abs(res_cb["x"] - 319.0) <= 2.5

    dots_img = Image.new("RGB", (1366, 768), (255, 255, 255))
    dr_dt = ImageDraw.Draw(dots_img)
    for dx_dot in (-7, 0, 7):
        dr_dt.ellipse((800 + dx_dot - 2, 220 - 2, 800 + dx_dot + 2, 220 + 2), fill=(55, 65, 81))
    approx_dots = {"left": 780 / 1366, "top": 204 / 768, "right": 820 / 1366, "bottom": 236 / 768}
    res_dots = top_res = ground(g_zero, dots_img, "More three-dots menu icon", approx_box=approx_dots)
    assert res_dots["source"] == "local_icon_snap"
    assert abs(top_res["x"] - 800.0) <= 2.5


# ---------------------------------------------------------------------------
# 4. Border-Aware Floating-Label `<input>` Refinement (`<3ms`, Zero OCR)
# ---------------------------------------------------------------------------

def test_refine_text_input_box_avoids_heading_floating_label_and_right_eye_icon(monkeypatch):
    # Guarantee ZERO OCR calls (`AGENTS.md` #10)
    class _ForbiddenTess:
        @staticmethod
        def image_to_data(*_a, **_kw):
            raise AssertionError("refine_text_input_box MUST NEVER invoke OCR!")

    monkeypatch.setattr(grounding_mod, "pytesseract", _ForbiddenTess)

    w, h = 1366, 768
    page = Image.new("RGB", (w, h), (255, 255, 255))
    dr = ImageDraw.Draw(page)

    # External static heading at y = 262..282 (`"Sign in to your account"`)
    for hx in range(410, 620, 8):
        dr.rectangle((hx, 266, hx + 5, 280), fill=(25, 28, 32))

    # Actual bordered floating-label `<input>` box at x = 400..820, y = 294..356 (`height = 62px`, `bh = 0.081 >= 0.048`)
    dr.rectangle((400, 294, 820, 356), fill=(250, 251, 253), outline=(110, 120, 135), width=2)

    # Top-left floating label `"Password"` inside upper 38% (`y = 300..314`, `x = 414..505`)
    for lx in range(414, 505, 6):
        dr.rectangle((lx, 302, lx + 4, 313), fill=(95, 105, 120))

    # Right-edge `"show password"` eye icon at `x = 780..806, y = 318..338`
    dr.ellipse((780, 318, 806, 338), outline=(60, 68, 80), width=2)
    dr.ellipse((790, 325, 796, 331), fill=(60, 68, 80))

    # Bloated planner `approx_box` spanning external heading + `<input>` (`y = 260..360`)
    bloated_approx = {"left": 398 / w, "top": 260 / h, "right": 822 / w, "bottom": 360 / h}
    buf = io.BytesIO()
    page.save(buf, format="JPEG", quality=88)
    frame_bytes = buf.getvalue()

    t0 = time.perf_counter()
    refined = refine_text_input_box(frame_bytes, bloated_approx)
    dt_ms = (time.perf_counter() - t0) * 1000.0
    assert dt_ms < 15.0  # `<3ms` on PIL Image (`~0.7ms`), `<15ms` including full JPEG decode

    # Also verify `<3ms` directly on `PIL.Image`
    t1 = time.perf_counter()
    refined_pil = refine_text_input_box(page, bloated_approx)
    assert (time.perf_counter() - t1) * 1000.0 < 5.0
    assert refined_pil == refined

    # Strict `AGENTS.md` #10 containment invariant: refined box NEVER steps outside `bloated_approx`!
    assert refined["left"] >= round(bloated_approx["left"], 4)
    assert refined["right"] <= round(bloated_approx["right"], 4)
    assert refined["top"] >= round(bloated_approx["top"], 4)
    assert refined["bottom"] <= round(bloated_approx["bottom"], 4)

    # Must click strictly inside the lower editable line (`y = 326..350`), below top border (294) & floating label (314)!
    top_px = refined["top"] * h
    bot_px = refined["bottom"] * h
    cy_px = (top_px + bot_px) * 0.5
    assert top_px >= 322.0, f"Refined top {top_px:.1f}px failed to clear floating label (y<=314px)!"
    assert 328.0 <= cy_px <= 350.0
    assert bot_px <= 356.0

    # Must stop strictly left of the right-edge show-password eye icon (`x = 780`)!
    assert refined["right"] * w <= 774.0


# ---------------------------------------------------------------------------
# 5. Spatial `TombstoneMemory` Repulsion, Cache Invalidation & Red `✕` Markers
# ---------------------------------------------------------------------------

def test_tombstone_memory_repulsion_cache_invalidation_and_red_x_rendering(monkeypatch):
    monkeypatch.setattr(grounding_mod, "pytesseract", None)
    w, h = 1280, 800
    img = Image.new("RGB", (w, h), (242, 244, 248))
    dh = dhash_bytes(img)

    tm = TombstoneMemory()
    dead_x01, dead_y01 = 0.50, 0.50
    tm.record_dead_point(dh, dead_x01, dead_y01, target="Submit button", radius_01=0.020, reason="no_change")
    assert tm.is_tombstoned(dh, 0.505, 0.495) is True
    assert tm.is_tombstoned(dh, 0.60, 0.60) is False

    # Minor clock/caret change (`hamming <= 6`) still matches tombstone
    img_minor = img.copy()
    ImageDraw.Draw(img_minor).rectangle((10, 10, 24, 18), fill=(20, 20, 20))
    assert tm.is_tombstoned(img_minor, 0.50, 0.50) is True

    # Roomy box repulsion: shifts aim inside `box_01` away from dead center `(0.50, 0.50)` while staying strictly inside
    roomy_box = {"left": 0.42, "top": 0.44, "right": 0.58, "bottom": 0.56}
    repelled_pt = tm.repel_point_or_subbox(dh, roomy_box)
    assert repelled_pt is not None
    assert tm.is_tombstoned(dh, repelled_pt[0], repelled_pt[1]) is False
    assert roomy_box["left"] < repelled_pt[0] < roomy_box["right"]
    assert roomy_box["top"] < repelled_pt[1] < roomy_box["bottom"]

    # Tiny box completely covered by dead radius -> returns `None`
    tiny_dead_box = {"left": 0.492, "top": 0.492, "right": 0.508, "bottom": 0.508}
    assert tm.repel_point_or_subbox(dh, tiny_dead_box) is None

    # `ground(..., cached_box=...)` MUST reject `dhash_box_cache` hit overlapping tombstone and re-ground with red `✕`!
    seen_zoom_prompts: list[str] = []
    seen_zoom_jpegs: list[bytes] = []

    class _TombstoneAwarePlanner:
        def locate_in_crop(self, crop_jpeg: bytes, query_target: str) -> dict[str, float]:
            seen_zoom_jpegs.append(crop_jpeg)
            seen_zoom_prompts.append(query_target)
            return {"gx": 68.0, "gy": 50.0}

    g = DeepSeekGrounder(_TombstoneAwarePlanner(), tombstones=tm)
    stale_cache = {"box": {"left": 0.48, "top": 0.48, "right": 0.52, "bottom": 0.52}, "confidence": 0.95}
    res = g.ground(img, "Submit button", approx_box=stale_cache["box"], cached_box=stale_cache)
    assert res["source"] == "deepseek_crop_zoom"
    assert g.usage["tombstone_rejections"] == 1
    assert seen_zoom_prompts and "AVOID red ✕ dead points" in seen_zoom_prompts[0]

    # Verify red `✕` marker pixels (`R > 190, G < 70, B < 70`) were rendered at crop center `(50%, 50%)`
    zoom_im = Image.open(io.BytesIO(seen_zoom_jpegs[0])).convert("RGB")
    zw, zh = zoom_im.size
    red_pixels = 0
    for py_z in range(zh // 2 - 8, zh // 2 + 9):
        for px_z in range(zw // 2 - 8, zw // 2 + 9):
            r_c, g_c, b_c = zoom_im.getpixel((px_z, py_z))
            if r_c > 190 and g_c < 75 and b_c < 75:
                red_pixels += 1
    assert red_pixels >= 12, f"Expected bold crimson ✕ pixels at dead point, found {red_pixels}"


# ---------------------------------------------------------------------------
# 6. `AGENTS.md` #10 Invariants: Input OCR Ban, Bounded Ibeam, Destructive Veto
# ---------------------------------------------------------------------------

def test_agents_md_rule10_invariants(monkeypatch):
    # 1. `is_text_input=True` MUST NEVER call `local_ocr_snap` (even when `retry_mode=True`!)
    ocr_invocations = {"count": 0}

    def _spy_ocr_snap(*_a, **_kw):
        ocr_invocations["count"] += 1
        return {"left": 0.1, "top": 0.1, "right": 0.2, "bottom": 0.15}

    monkeypatch.setattr(grounding_mod, "local_ocr_snap", _spy_ocr_snap)

    class _StubPlanner:
        def locate_in_crop(self, _jpg: bytes, _target: str) -> dict[str, float]:
            return {"gx": 50.0, "gy": 65.0}

    img = Image.new("RGB", (1366, 768), (255, 255, 255))
    g = DeepSeekGrounder(_StubPlanner())
    r1 = g.ground(img, "Email input field", approx_box=[0.25, 0.35, 0.55, 0.42], is_text_input=True, retry_mode=False)
    r2 = g.ground(img, "Email input field", approx_box=[0.25, 0.35, 0.55, 0.42], is_text_input=True, retry_mode=True)
    assert ocr_invocations["count"] == 0
    assert "input_core_box" in r1 and "input_core_box" in r2

    # 2. `probe_ibeam_input_focus` MUST NEVER step outside `box_01` even when external headings/errors show `ibeam`!
    probed_coords: list[tuple[float, float]] = []

    class _TrapDesk:
        width, height = 1366, 768
        cursor_focus_verify = True

        def __init__(self):
            self._pos = (400.0, 300.0)

        def capture_change_seq(self):
            return 7

        def move_to(self, x: float, y: float, duration: float = 0.0):
            del duration
            probed_coords.append((float(x), float(y)))
            self._pos = (float(x), float(y))

        def click(self, x: float, y: float):
            probed_coords.append((float(x), float(y)))
            self._pos = (float(x), float(y))

        def _sleep(self, _s: float):
            return

        def cursor_shape(self) -> str:
            # External `<h2>` above `y < 280` and `<p>` below `y > 350` falsely report `'ibeam'`; inside box is `'arrow'`!
            _, py = self._pos
            if py < 280.0 or py > 350.0:
                return "ibeam"
            return "left_ptr"

    box_01 = {"left": 300 / 1366, "top": 280 / 768, "right": 600 / 1366, "bottom": 348 / 768}
    _, _, out_box, _ = probe_ibeam_input_focus(_TrapDesk(), box_01, 420.0, 295.0, base_seq=7)
    for px_p, py_p in probed_coords:
        assert 300.0 <= px_p <= 600.0
        assert 280.0 <= py_p <= 348.0
    assert out_box["top"] >= box_01["top"] - 0.0005
    assert out_box["bottom"] <= box_01["bottom"] + 0.0005

    # 3. `check_destructive_click_veto`: blocks `Delete Account`, `Deactivate`, `Logout`, `注销账号`;
    #    allows benign `Remove from cart` & explicit `Delete` reply!
    nav_img = Image.new("RGB", (1366, 768), (255, 255, 255))
    # Adjacent navbar clusters: `Cart` (x=610..646) | `Logout` (x=675..730) | `Delete Account` (x=760..875)
    row_clusters = [
        (610.0, 646.0, "cart"),
        (675.0, 730.0, "logout"),
        (760.0, 812.0, "delete"),
        (818.0, 878.0, "account"),
    ]
    ok_cart, _ = check_destructive_click_veto(nav_img, 628.0, 40.0, "View Cart link", ocr_fn=lambda _c: row_clusters)
    assert ok_cart is True

    ok_del_acc, err_del_acc = check_destructive_click_veto(
        nav_img, 815.0, 40.0, "Remove item from cart", ocr_fn=lambda _c: row_clusters
    )
    assert ok_del_acc is False and err_del_acc == "destructive_click_veto:delete_account"

    ok_logout, err_logout = check_destructive_click_veto(
        nav_img, 700.0, 40.0, "Continue button", ocr_fn=lambda _c: row_clusters
    )
    assert ok_logout is False and err_logout == "destructive_click_veto:logout"

    ok_cn, err_cn = check_destructive_click_veto(
        nav_img, 500.0, 400.0, "保存设置", ocr_fn=lambda _c: "注销账号"
    )
    assert ok_cn is False and err_cn == "destructive_click_veto:delete_account"

    ok_deact, err_deact = check_destructive_click_veto(
        nav_img, 500.0, 400.0, "Save profile", ocr_fn=lambda _c: "Deactivate my account"
    )
    assert ok_deact is False and err_deact == "destructive_click_veto:deactivate"

    # Benign item removal (`Remove from cart` / `Delete` cart row when target says `Remove item from cart`) MUST pass!
    ok_rm_cart, _ = check_destructive_click_veto(
        nav_img, 500.0, 400.0, "Remove item from cart", ocr_fn=lambda _c: "Delete"
    )
    assert ok_rm_cart is True


# ---------------------------------------------------------------------------
# 7. Adversarial MoG Cascade (`DecisionGrounder`), Prose-Word Icon Veto & AST Audit
# ---------------------------------------------------------------------------

def test_decision_grounder_mog_cascade_prose_icon_veto_and_iron_laws_ast(monkeypatch):
    import ast
    from pathlib import Path

    import sky.candidates as candidates_mod
    from sky.grounding import DecisionGrounder

    # 1. Static AST & source audit of our modules (`AGENTS.md` #1 & #3)
    repo_root = Path(__file__).resolve().parents[1]
    for rel in ("src/sky/specialist_grounder.py", "src/sky/grounding.py", "src/sky/candidates.py"):
        src_txt = (repo_root / rel).read_text(encoding="utf-8")
        tree = ast.parse(src_txt, filename=rel)
        assert tree is not None
        low_txt = src_txt.lower()
        for forbidden in ("remote-debugging-port", "playwright", "selenium", "webdriver", "puppeteer"):
            assert forbidden not in low_txt, f"Forbidden token {forbidden!r} in {rel}"

    # 2. Hex/octal/shortened IP SSRF rejection + image block strictly LAST in `SpecialistGrounder`
    for tricky_ssrf in ("https://0xa9.0xfe.0xa9.0xfe/v1", "https://0251.0376.0251.0376/v1", "https://127.1/v1"):
        with pytest.raises(ValueError):
            validate_grounder_endpoint_url(tricky_ssrf)

    for prov in ("ui_tars", "qwen_vl", "gta1", "openai_compat"):
        sg = SpecialistGrounder(prov, base_url="http://127.0.0.1:8080/v1")
        msgs = sg._build_messages("data:image/jpeg;base64,AAAA", "Submit", send_size=(1372, 756))
        user_content = msgs[-1]["content"]
        assert user_content[-1]["type"] == "image_url", f"{prov} MUST place image_url as final block!"
        assert all(b["type"] == "text" for b in user_content[:-1])

    # 3. Prose-word collinearity veto inside `detect_salient_ui_controls_in_roi` + chevron icon detection
    ui = Image.new("RGB", (1366, 768), (255, 255, 255))
    dr = ImageDraw.Draw(ui)
    # 4 tight collinear word-like 10px-tall blocks (`gap = 5px <= 9px`) simulating a prose phrase -> vetoed!
    px_cursor = 300
    for w_len in (18, 14, 22, 16):
        dr.rectangle((px_cursor, 200, px_cursor + w_len, 211), fill=(60, 60, 60))
        px_cursor += w_len + 5
    # Standalone dropdown chevron `⌄` at `(470, 206)` -> survives and matches `"chevron"`!
    dr.line([(463, 202), (470, 210)], fill=(30, 35, 42), width=2)
    dr.line([(470, 210), (477, 202)], fill=(30, 35, 42), width=2)

    roi_chev = {"left": 290 / 1366, "top": 188 / 768, "right": 495 / 1366, "bottom": 224 / 768}
    cands = detect_salient_ui_controls_in_roi(ui, roi_chev, target_desc="Country dropdown chevron")
    assert len(cands) == 1
    assert "chevron" in cands[0]["kind_hints"]
    assert abs(cands[0]["center_px"][0] - 470.0) <= 2.5

    # 4. `DecisionGrounder.ground(...)` rejects tombstoned cache hit and falls through cleanly
    monkeypatch.setattr(grounding_mod, "pytesseract", None)
    tm = TombstoneMemory()
    dh = dhash_bytes(ui)
    tm.record_dead_point(dh, 0.50, 0.50, target="Action btn")

    class _FakeDecision:
        provider_name = "gemini_decision_2"
        usage = {"calls": 1}

        def locate_in_reticle_crop(self, _jpg: bytes, _target: str):
            return {"gx": 70.0, "gy": 50.0, "confidence": 0.91}

    class _DummyDSPlanner:
        def locate_in_crop(self, _jpg: bytes, _target: str):
            return {"gx": 70.0, "gy": 50.0}

    dg = DecisionGrounder(_FakeDecision(), DeepSeekGrounder(_DummyDSPlanner(), tombstones=tm), tombstones=tm)
    dead_cached = {"box": {"left": 0.49, "top": 0.49, "right": 0.51, "bottom": 0.51}, "confidence": 0.95}
    res_dg = dg.ground(ui, "Action btn", approx_box=dead_cached["box"], cached_box=dead_cached)
    assert res_dg["source"] == "decision_crop_zoom"
    assert dg.fallback.usage["tombstone_rejections"] == 1

    # `DecisionGrounder` MUST also trigger `decision_crop_zoom` (NOT `planner_approx_box`) on multi-icon toolbars & >=1500px Hi-DPI!
    tb_img = Image.new("RGB", (1366, 768), (15, 20, 25))
    dr_tb = ImageDraw.Draw(tb_img)
    for cx_i in (420, 462, 504, 546):
        dr_tb.rectangle((cx_i - 8, 512, cx_i + 8, 528), outline=(29, 155, 240), width=2)
    wide_tb_box = {"left": 400 / 1366, "top": 502 / 768, "right": 566 / 1366, "bottom": 538 / 768}  # 166x36px (>28px!)
    dg_clean = DecisionGrounder(_FakeDecision(), DeepSeekGrounder(_DummyDSPlanner()))
    res_dg_tb = dg_clean.locate_target(tb_img, "Poll icon in composer toolbar", approx_box=wide_tb_box)
    assert res_dg_tb["source"] == "decision_crop_zoom"

    hidpi_img = Image.new("RGB", (1600, 1000), (250, 250, 252))
    res_dg_hidpi = dg_clean.locate_target(
        hidpi_img, "Confirm button", approx_box={"left": 0.40, "top": 0.50, "right": 0.48, "bottom": 0.55}
    )
    assert res_dg_hidpi["source"] == "decision_crop_zoom"

    # 5. Dark-mode `candidates.ocr_lines` auto-inverts when raw pass misses white-on-black text
    dark_im = Image.new("RGB", (640, 360), (12, 16, 22))
    buf_dark = io.BytesIO()
    dark_im.save(buf_dark, format="JPEG", quality=85)

    class _DarkCandTess:
        class Output:
            DICT = "dict"

        @staticmethod
        def image_to_data(im: Image.Image, lang: str = "eng", output_type: str = "dict"):
            del lang, output_type
            g_im = im.convert("L")
            h_im = g_im.histogram()
            mean_v = sum(i * c for i, c in enumerate(h_im)) / float(max(1, g_im.width * g_im.height))
            if mean_v > 180.0:
                return {
                    "text": ["Order", "Confirmed"],
                    "conf": ["95", "96"],
                    "left": [40, 110],
                    "top": [50, 50],
                    "width": [60, 96],
                    "height": [22, 22],
                    "block_num": [1, 1],
                    "par_num": [1, 1],
                    "line_num": [1, 1],
                }
            return {"text": [], "conf": [], "left": [], "top": [], "width": [], "height": [], "block_num": [], "par_num": [], "line_num": []}

    monkeypatch.setattr(candidates_mod, "pytesseract", _DarkCandTess)
    lines_dark = candidates_mod.ocr_lines(buf_dark.getvalue())
    assert len(lines_dark) == 1 and lines_dark[0]["text"] == "Order Confirmed"


def test_nl_calibration_tight_prose_veto_expands_to_blue_consent_and_borderless_h2_input_zooms(monkeypatch):
    from sky.grounding import has_input_box_border

    # 1. Exact NL trace #148: `approx=[510, 708, 652, 760]` (`y=544..584` on `1366x768`) where tight window (`pad_y=24`)
    #    ONLY sees the 7-word gray prose line `"withdraw consent in privacy and cookie settings"` at `y=558`, while the
    #    royal-blue `Consent` pill sits below at `y=614..632` (`(790, 622)`).
    w, h = 1366, 768
    modal = Image.new("RGB", (w, h), (255, 255, 255))
    dr = ImageDraw.Draw(modal)
    dr.rounded_rectangle((730, 608, 850, 636), radius=14, fill=(25, 103, 210))
    dr.rectangle((756, 616, 824, 628), fill=(252, 253, 255))

    class _NLModalTess:
        class Output:
            DICT = "dict"

        @staticmethod
        def image_to_data(im: Image.Image, lang: str = "eng", config: str = "", output_type: str = "dict"):
            del lang, output_type
            # Tight window (`height < 120px` at 1x, `< 240px` at 2x) only contains the prose line (no blue pill in crop!)
            is_expanded_crop = (im.height >= 165 and "--psm 6" not in config) or (im.height >= 330)
            if not is_expanded_crop:
                # Wrapped 4-word prose line `"withdraw consent in privacy"` (`tot_line_w == 4`, `unmatched_words == 2` even with `"in"`!)
                return {
                    "text": ["withdraw", "consent", "in", "privacy"],
                    "conf": ["91", "92", "90", "91"],
                    "left": [12, 86, 152, 174],
                    "top": [28, 28, 28, 28],
                    "width": [68, 60, 18, 52],
                    "height": [16, 16, 16, 16],
                    "block_num": [1] * 4,
                    "par_num": [1] * 4,
                    "line_num": [1] * 4,
                }
            # Expanded widescreen crop: raw RGB sees ONLY the gray prose, while binary light-glyph pass (`mode=='L'`) sees `Consent`!
            if im.mode == "L" and "--psm 6" in config:
                # `up_roi` is 1x (`im.height >= 165`), blue pill sits near `y_crop = 622 - y0`
                return {
                    "text": ["Consent"],
                    "conf": ["96"],
                    "left": [int(im.width * 0.56)],
                    "top": [int(im.height * 0.80)],
                    "width": [72],
                    "height": [18],
                    "block_num": [2],
                    "par_num": [1],
                    "line_num": [1],
                }
            return {
                "text": ["withdraw", "consent", "in", "privacy", "and", "cookie", "settings"],
                "conf": ["91", "92", "90", "91", "89", "91", "90"],
                "left": [40, 114, 180, 202, 260, 292, 348],
                "top": [70, 70, 70, 70, 70, 70, 70],
                "width": [68, 60, 18, 52, 28, 50, 58],
                "height": [16, 16, 16, 16, 16, 16, 16],
                "block_num": [1] * 7,
                "par_num": [1] * 7,
                "line_num": [1] * 7,
            }

    monkeypatch.setattr(grounding_mod, "pytesseract", _NLModalTess)
    monkeypatch.setattr(grounding_mod, "get_tesseract_lang", lambda: "eng")
    snapped = local_ocr_snap(
        modal,
        {"left": 0.510, "top": 0.712, "right": 0.652, "bottom": 0.765},
        "blue Consent button in the cookie consent dialog",
    )
    assert snapped is not None
    assert ((snapped["top"] + snapped["bottom"]) * 0.5) > 0.785

    # 2. Exact NL trace #148: `is_text_input=True` with `approx=[152, 440, 420, 485]` landing on static `<h2>` heading
    #    (`65px` above real `<input>` at `y=402..438`) -> `has_input_box_border` is False -> escalates to `3x` Crop-Zoom!
    login_im = Image.new("RGB", (w, h), (255, 255, 255))
    dr_lg = ImageDraw.Draw(login_im)
    # Choppy static `<h2>Login to your account</h2>` characters at y = 344..364 (NO `<input>` border!)
    for cx_ch in range(215, 435, 9):
        dr_lg.rectangle((cx_ch, 346, cx_ch + 5, 362), fill=(45, 48, 55))
    # Real bordered `<input>` 65px below at y = 402..438 (`x = 205..520`)
    dr_lg.rectangle((205, 402, 520, 438), fill=(248, 249, 252), outline=(155, 162, 175), width=2)

    misaimed_h2_box = {"left": 0.152, "top": 0.440, "right": 0.420, "bottom": 0.485}
    true_input_box = {"left": 205 / w, "top": 402 / h, "right": 520 / w, "bottom": 438 / h}
    assert has_input_box_border(login_im, misaimed_h2_box) is False
    assert has_input_box_border(login_im, true_input_box) is True

    _, (cx0, cy0, cx1, cy1) = render_crop_zoom_grid(login_im, misaimed_h2_box, zoom=3, pad_px=140)
    assert cy1 >= 438, "pad_px=140 crop MUST cover the real <input> 65px below the mis-aimed <h2>!"
    target_gx = (320.0 - cx0) / (cx1 - cx0) * 100.0
    target_gy = (420.0 - cy0) / (cy1 - cy0) * 100.0

    class _InputZoomPlanner:
        def __init__(self):
            self.calls = 0

        def locate_in_crop(self, _jpg: bytes, _q: str) -> dict[str, float]:
            self.calls += 1
            return {"gx": target_gx, "gy": target_gy}

    izp = _InputZoomPlanner()
    g_in = DeepSeekGrounder(izp)
    res_h2 = g_in.locate_target(login_im, "Email Address input field", approx_box=misaimed_h2_box, is_text_input=True)
    assert res_h2["source"] == "deepseek_crop_zoom"
    assert izp.calls == 1
    assert abs(res_h2["y"] - 420.0) <= 2.0

    # When `approx_box` ALREADY frames the bordered `<input>`, `locate_target` keeps `0-call` `planner_approx_box`!
    res_ok_in = g_in.locate_target(login_im, "Email Address input field", approx_box=true_input_box, is_text_input=True)
    assert res_ok_in["source"] == "planner_approx_box"
    assert izp.calls == 1


