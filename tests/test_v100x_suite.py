"""Comprehensive verification suite covering all 18 v1.0 acceptance items and 100x architecture invariants."""
from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import random
import socket
import struct
import sys
import threading
import time
from pathlib import Path
from urllib import error as urlerror
from urllib import request as urlrequest

import pytest
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sky.desktop import Desktop, plan_mouse_trajectory, sample_box_point
from sky.egress import EgressMeltdownError, preflight_egress_gate
from sky.gateway import create_gateway_server
from sky.grounding import (
    DeepSeekGrounder,
    map_crop_point_to_screen,
    render_crop_zoom_grid,
    verify_result_evidence,
)
from sky.orchestrator import run_task
from sky.planner_deepseek import DeepSeekPlanner
from sky.profiles import Profile, ProfileStore
from sky.proxy import LocalProxyBridge
from sky.ptc import run_code
from sky.rescue import is_forbidden_rescue_key
from sky.tasks import TaskStore


# ---------------------------------------------------------------------------
# 1. Zero-CDP / Zero-Playwright & Physical Kinematics / Chinese Input
# ---------------------------------------------------------------------------

def test_zero_playwright_and_cdp_guard(tmp_path: Path):
    for req_file in ("requirements.txt", "requirements-worker.txt"):
        txt = (ROOT / req_file).read_text(encoding="utf-8").lower()
        assert "playwright" not in txt

    for py in (ROOT / "src" / "sky").rglob("*.py"):
        src = py.read_text(encoding="utf-8")
        assert "from playwright" not in src
        assert "import playwright" not in src

    d = Desktop(1366, 768, manage_xvfb=False)
    with pytest.raises(PermissionError, match="Zero-CDP"):
        d.launch_browser(str(tmp_path / "b"), extra_args=["--remote-debugging-port=9222"], binary="/bin/true")


def test_minimum_jerk_kinematics_and_gaussian_box_sampling():
    rng = random.Random(42)
    pts = plan_mouse_trajectory(100, 120, 860, 540, rng=rng)
    assert len(pts) >= 10
    # Verify genuine lateral curvature (non-zero perpendicular deviation from chord)
    sx, sy = 100.0, 120.0
    dx, dy = 760.0, 420.0
    length = (dx * dx + dy * dy) ** 0.5
    max_perp = max(abs((px - sx) * dy - (py - sy) * dx) / length for px, py, _ in pts)
    assert max_perp >= 2.5, f"Expected curved path, got collinear deviation {max_perp}"

    # Verify Gaussian sampling inside box never repeats identical dead-center coordinates
    samples = {sample_box_point([200, 300, 400, 380], 1440, 900, rng=rng) for _ in range(15)}
    assert len(samples) >= 12
    for px, py in samples:
        assert 0.20 * 1440 <= px <= 0.40 * 1440
        assert 0.30 * 900 <= py <= 0.38 * 900


def test_chinese_emoji_input_and_zero_png_spindle():
    d = Desktop(640, 400, manage_xvfb=False)
    # Must never raise ValueError on CJK, full-width punctuation, or Emoji
    d.type_text("小红书与 linux.do 零崩溃中文输入测试 🚀🔥，标点全通！")
    assert "小红书" in d.read_clipboard()
    assert Desktop._unicode_keysym("中") == (0x01000000 | ord("中"))

    # Feed 12 raw BGRX frames with a localized blinking ad corner + 1 abrupt dark modal overlay
    w, h = 640, 400
    base_img = Image.new("RGB", (w, h), (235, 238, 242))
    for tick in range(10):
        fr = base_img.copy()
        draw = ImageDraw.Draw(fr)
        col = (250, 40, 40) if tick % 2 == 0 else (20, 220, 90)
        draw.rectangle((560, 10, 635, 65), fill=col)  # Persistent flickering corner ad
        bgra = fr.convert("RGBA").tobytes()
        d._ingest_raw_frame(bgra, (w, h), min_ratio=0.001)

    stats = d.capture_stats()
    assert stats["png_encodes_in_loop"] == 0
    assert stats["masked_cells"] >= 1  # Corner ad automatically variance-masked!

    # Sudden dimmed modal backdrop triggers abrupt_overlay_detected (<200ms batch interrupt signal)
    modal_fr = Image.new("RGB", (w, h), (18, 20, 25))
    ImageDraw.Draw(modal_fr).rectangle((180, 110, 460, 290), fill=(250, 250, 252))
    d._ingest_raw_frame(modal_fr.convert("RGBA").tobytes(), (w, h), min_ratio=0.001)
    assert d.abrupt_overlay_detected(clear=True) is True


# ---------------------------------------------------------------------------
# 2. Append-Only >95% KV-Cache Prefix Stability, Crop-and-Zoom & AST Sandbox
# ---------------------------------------------------------------------------

def test_append_only_kv_cache_prefix_byte_invariance():
    buf = io.BytesIO()
    Image.new("RGB", (1366, 768), (240, 240, 240)).save(buf, format="PNG")
    raw_png = buf.getvalue()

    sheet_s1 = {
        "goal": "Post thread",
        "current": 1,
        "checkpoints": [
            {"id": 1, "title": "Open composer", "done_when": "editor visible", "status": "in_progress"},
            {"id": 2, "title": "Publish", "done_when": "toast shown", "status": "pending"},
        ],
    }
    sheet_s2 = {
        "goal": "Post thread",
        "current": 2,
        "checkpoints": [
            {"id": 1, "title": "Open composer", "done_when": "editor visible", "status": "done"},
            {"id": 2, "title": "Publish", "done_when": "toast shown", "status": "in_progress"},
        ],
    }

    planner = DeepSeekPlanner(api_key="sk-test-dummy", protocol="anthropic")
    hist = [
        {"step": i, "action": {"type": "click", "target": f"btn-{i}"}, "outcome": {"changed": True}}
        for i in range(4)
    ]
    msgs_step4 = planner.build_messages_payload("Post thread", raw_png, hist, sheet=sheet_s1)
    content_4 = msgs_step4[0]["content"]
    # Image block MUST be strictly LAST!
    assert content_4[-1]["type"] == "image"
    assert all(b["type"] == "text" for b in content_4[:-1])

    # Advance milestone (1->2) and append 3 more steps: leading anchor + first 4-step chunk MUST remain byte-identical!
    hist_step7 = hist + [
        {"step": i, "action": {"type": "type", "text": f"line-{i}"}, "outcome": {"changed": True}}
        for i in range(4, 7)
    ]
    msgs_step7 = planner.build_messages_payload("Post thread", raw_png, hist_step7, sheet=sheet_s2)
    content_7 = msgs_step7[0]["content"]
    assert content_7[-1]["type"] == "image"
    assert content_4[0]["text"] == content_7[0]["text"]  # Anchor unaffected by `[x]` milestone mutation!
    assert content_4[1]["text"] == content_7[1]["text"]  # First 4-step chunk 100% byte-identical!

    # OpenAI protocol compatibility check
    p_oai = DeepSeekPlanner(api_key="sk-test-dummy", protocol="openai")
    m_oai = p_oai.build_messages_payload("Post thread", raw_png, hist_step7, sheet=sheet_s2)
    assert m_oai[0]["role"] == "system"
    assert m_oai[1]["content"][-1]["type"] == "image_url"


def test_crop_and_zoom_precision_and_anti_hallucination_evidence(monkeypatch):
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    w, h = 1440, 900
    img = Image.new("RGB", (w, h), (248, 249, 251))
    # Draw a tiny 16x16 icon centered at (1120, 84)
    true_x, true_y = 1120, 84
    ImageDraw.Draw(img).rectangle((true_x - 8, true_y - 8, true_x + 8, true_y + 8), fill=(220, 38, 38))

    approx = {"left": (true_x - 10) / w, "top": (true_y - 10) / h,
              "right": (true_x + 10) / w, "bottom": (true_y + 10) / h}
    crop_jpg, bounds = render_crop_zoom_grid(img, approx, zoom=3)
    assert len(crop_jpg) > 1000
    x0, y0, x1, y1 = bounds
    expected_gx = (true_x - x0) / (x1 - x0) * 100.0
    expected_gy = (true_y - y0) / (y1 - y0) * 100.0

    class StubCropPlanner:
        def __init__(self):
            self.crop_calls = 0

        def locate_in_crop(self, jpg: bytes, target: str):
            self.crop_calls += 1
            return {"gx": round(expected_gx, 1), "gy": round(expected_gy, 1)}

        def verify_goal(self, goal: str, frame: bytes, *, result=None):
            return {"done": True, "confidence": 0.95, "reason": "ok"}

    sp = StubCropPlanner()
    g = DeepSeekGrounder(sp, small_icon_px=28)
    res = g.locate_target(img, "tiny 16px kebab menu icon", approx_box=approx)
    assert sp.crop_calls == 1
    assert res["source"] == "deepseek_crop_zoom"
    assert abs(res["x"] - true_x) <= 1.5 and abs(res["y"] - true_y) <= 1.5

    # Anti-hallucination URL check
    ok_fake, reason_fake = verify_result_evidence(
        {"post_url": "https://x.com/user/status/999999999"},
        clipboard_history=["https://x.com/user/status/123456789"],
    )
    assert ok_fake is False and "hallucinated" in reason_fake.lower()

    ok_real, _ = verify_result_evidence(
        {"post_url": "https://x.com/user/status/123456789"},
        clipboard_history=["https://x.com/user/status/123456789"],
    )
    assert ok_real is True


def test_ptc_ast_sandbox_blocks_prompt_injection_escapes():
    class DummyDesk:
        width, height = 1280, 720

        def __init__(self):
            self._secret = "TOP_SECRET_KEY"
            self.clicks = []

        def click(self, x, y, button=1):
            self.clicks.append((x, y))

        def wait(self, ms):
            pass

    desk = DummyDesk()
    good = run_code(desk, "for i in range(3):\n    desk.click(100 + i * 20, 200)\nresult = len([1, 2, 3])")
    assert good["ok"] is True and good["result"] == 3 and len(desk.clicks) == 3

    # Every RCE / attribute-traversal vector MUST fail safely
    attacks = [
        "desk._secret",
        "desk._d.launch(['sh', '-c', 'id'])",
        "desk.__class__.__mro__",
        "import os\nos.system('id')",
        "__import__('os').environ",
        "open('/etc/passwd').read()",
        "(lambda: 1)()",
    ]
    for payload in attacks:
        out = run_code(desk, payload)
        assert out["ok"] is False, f"Attack unexpectedly succeeded: {payload}"
        assert "SecurityError" in (out["error"] or ""), f"Wrong error for {payload}: {out}"


# ---------------------------------------------------------------------------
# 3. VSCR 100x Playbook Compilation, Drift-Tolerant 0-Token Replay & Self-Heal
# ---------------------------------------------------------------------------

def _draw_synthetic_post_page(button_xy: tuple[int, int], *, show_button: bool = True) -> Image.Image:
    img = Image.new("RGB", (1366, 768), (246, 247, 250))
    d = ImageDraw.Draw(img)
    d.rectangle((0, 0, 1366, 52), fill=(22, 27, 34))
    if show_button:
        bx, by = button_xy
        # Distinct high-contrast patterned icon button so Sobel Edge-NCC uniquely locks onto it
        d.rounded_rectangle((bx - 22, by - 16, bx + 22, by + 16), radius=5, fill=(15, 86, 179), outline=(10, 40, 95), width=2)
        d.line((bx - 11, by, bx + 11, by), fill=(255, 255, 255), width=3)
        d.line((bx, by - 9, bx, by + 9), fill=(255, 255, 255), width=3)
        d.ellipse((bx - 6, by - 6, bx + 6, by + 6), outline=(255, 230, 120), width=2)
    return img


class _SyntheticDesk:
    def __init__(self, img: Image.Image):
        self.width, self.height = img.size
        self._img = img
        self._seq = 1
        self.clicked: list[tuple[float, float]] = []
        self.typed: list[str] = []

    def capture_change_seq(self):
        return self._seq

    def get_pil_image(self):
        return self._img.copy()

    def get_frame(self, **kw):
        buf = io.BytesIO()
        self._img.save(buf, format="JPEG")
        return buf.getvalue()

    def window_titles(self):
        return ["Linux.do Forum - Compose"]

    def human_moved(self):
        return False

    def abrupt_overlay_detected(self, clear=False):
        return False

    def expect_visual_jump(self, s=0.8):
        pass

    def read_clipboard(self):
        return ""

    def click_box(self, box):
        px, py = sample_box_point(box, self.width, self.height)
        self.clicked.append((px, py))
        self._seq += 1
        return px, py

    def click(self, x, y, **kw):
        self.clicked.append((x, y))
        self._seq += 1

    def type_text(self, text):
        self.typed.append(text)
        self._seq += 1

    def press(self, key):
        self._seq += 1

    def wait_for_change(self, **kw):
        return self.get_frame(), True, 0.02


def test_vscr_playbook_compile_zero_token_drift_replay_and_hot_handoff(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    store = TaskStore(tmp_path / "vscr.db")

    class CountingExplorerPlanner:
        def __init__(self, target_xy: tuple[int, int]):
            self.calls = 0
            self.tx, self.ty = target_xy

        def plan_batch(self, goal, frame, history, n=3, **kw):
            self.calls += 1
            if not history:
                l = int((self.tx - 22) / 1366 * 1000)
                t = int((self.ty - 16) / 768 * 1000)
                r = int((self.tx + 22) / 1366 * 1000)
                b = int((self.ty + 16) / 768 * 1000)
                return [
                    {"type": "click", "target": "plus compose icon", "approx_box": [l, t, r, b]},
                    {"type": "type", "text": "Hello Account 1"},
                    {"type": "press", "key": "Enter"},
                ]
            return [{"type": "done"}]

        def verify_goal(self, goal, frame, *, result=None):
            return {"done": True, "confidence": 0.96, "reason": "posted"}

    # Run 1 (Account 1): Explorer runs DeepSeek planner and auto-compiles VisualPlaybook
    desk1 = _SyntheticDesk(_draw_synthetic_post_page((480, 240)))
    p1 = CountingExplorerPlanner((480, 240))
    t1 = store.enqueue("Create post with title 'Hello Account 1'", "acc1", site="linux.do")
    _, st1 = run_task(desk1, p1, None, "Create post with title 'Hello Account 1'",
                      store=store, task_id=t1, site="linux.do")
    assert st1 == "done"
    assert p1.calls == 2
    assert len(store.list_playbooks()) == 1

    # Run 2 (Account 2): Page layout shifted DOWN by +52px and RIGHT by +30px + DIFFERENT parameter!
    # Must complete in ZERO planner calls via Sobel Edge-NCC reflex!
    desk2 = _SyntheticDesk(_draw_synthetic_post_page((510, 292)))
    p2 = CountingExplorerPlanner((510, 292))
    t2 = store.enqueue("Create post with title '第二号中文动态 🚀'", "acc2", site="linux.do")
    res_out2: dict = {}
    _, st2 = run_task(desk2, p2, None, "Create post with title '第二号中文动态 🚀'",
                      store=store, task_id=t2, site="linux.do", result_out=res_out2)
    assert st2 == "done"
    assert p2.calls == 0, f"Expected 0 LLM calls on VSCR reflex replay, got {p2.calls}"
    assert res_out2["playbook_hit"] is True
    assert desk2.typed == ["第二号中文动态 🚀"]
    cx, cy = desk2.clicked[0]
    assert abs(cx - 510) <= 24 and abs(cy - 292) <= 20

    # Run 3 (Site Redesign): Button removed -> Reflex circuit-breaker fires at 0ms -> Hot-handoff to Planner!
    desk3 = _SyntheticDesk(_draw_synthetic_post_page((700, 500), show_button=False))
    p3 = CountingExplorerPlanner((700, 500))
    t3 = store.enqueue("Create post with title 'Redesigned UI'", "acc3", site="linux.do")
    _, st3 = run_task(desk3, p3, None, "Create post with title 'Redesigned UI'",
                      store=store, task_id=t3, site="linux.do")
    assert st3 == "done"
    assert len(desk3.clicked) == 1  # Never blind-clicked old coordinates before planner took over!
    assert p3.calls >= 1
    assert store.list_playbooks()[0]["version"] == 2
    store.close()


# ---------------------------------------------------------------------------
# 4. Asyncio Epoll Proxy Bridge (HTTP Auth & SOCKS5 Auth Concurrency)
# ---------------------------------------------------------------------------

def test_asyncio_proxy_bridge_socks5_auth_concurrency():
    """Spin up an in-process SOCKS5 auth server + HTTP origin, and push 20 concurrent requests through LocalProxyBridge."""
    loop = asyncio.new_event_loop()
    ready = threading.Event()
    ports = {}

    async def origin_handler(r: asyncio.StreamReader, w: asyncio.StreamWriter):
        await r.readuntil(b"\r\n\r\n")
        body = b'{"origin":"ok"}'
        w.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 15\r\nConnection: close\r\n\r\n" + body)
        await w.drain()
        w.close()

    async def socks5_handler(r: asyncio.StreamReader, w: asyncio.StreamWriter):
        try:
            hdr = await r.readexactly(2)
            methods = await r.readexactly(hdr[1])
            assert 0x02 in methods
            w.write(b"\x05\x02")
            await w.drain()
            ver = (await r.readexactly(1))[0]
            assert ver == 1
            ulen = (await r.readexactly(1))[0]
            user = (await r.readexactly(ulen)).decode()
            plen = (await r.readexactly(1))[0]
            pw = (await r.readexactly(plen)).decode()
            if (user, pw) != ("skyuser", "skypass"):
                w.write(b"\x01\x01")
                await w.drain()
                w.close()
                return
            w.write(b"\x01\x00")
            await w.drain()
            req = await r.readexactly(4)
            assert req[1] == 0x01 and req[3] in (0x01, 0x03, 0x04)
            if req[3] == 0x01:
                host = socket.inet_ntoa(await r.readexactly(4))
            elif req[3] == 0x04:
                host = socket.inet_ntop(socket.AF_INET6, await r.readexactly(16))
            else:
                hlen = (await r.readexactly(1))[0]
                host = (await r.readexactly(hlen)).decode()
            port = struct.unpack("!H", await r.readexactly(2))[0]
            ur, uw = await asyncio.open_connection(host, port)
            w.write(b"\x05\x00\x00\x01\x7f\x00\x00\x01\x00\x00")
            await w.drain()

            async def cp(a, b):
                try:
                    while True:
                        d = await a.read(16384)
                        if not d:
                            break
                        b.write(d)
                        await b.drain()
                except Exception:
                    pass
                finally:
                    b.close()

            await asyncio.gather(cp(r, uw), cp(ur, w))
        except Exception:
            w.close()

    def run_servers():
        asyncio.set_event_loop(loop)
        orig_srv = loop.run_until_complete(asyncio.start_server(origin_handler, "127.0.0.1", 0))
        s5_srv = loop.run_until_complete(asyncio.start_server(socks5_handler, "127.0.0.1", 0))
        ports["origin"] = orig_srv.sockets[0].getsockname()[1]
        ports["socks5"] = s5_srv.sockets[0].getsockname()[1]
        ready.set()
        loop.run_forever()

    th = threading.Thread(target=run_servers, daemon=True)
    th.start()
    ready.wait(timeout=3.0)

    try:
        with LocalProxyBridge(f"socks5://skyuser:skypass@127.0.0.1:{ports['socks5']}") as bridge:
            def fetch_one(_i: int) -> str:
                ph = urlrequest.ProxyHandler({"http": bridge.url})
                opener = urlrequest.build_opener(ph)
                with opener.open(f"http://127.0.0.1:{ports['origin']}/ping", timeout=5) as resp:
                    return resp.read().decode("utf-8")

            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=10) as pool:
                results = list(pool.map(fetch_one, range(20)))
            assert all(json.loads(r)["origin"] == "ok" for r in results)
    finally:
        loop.call_soon_threadsafe(loop.stop)


def test_preflight_egress_meltdown_blocks_broken_proxy():
    p = Profile(name="acc-us", proxy="http://127.0.0.1:1", timezone_id="Asia/Shanghai")
    with pytest.raises(EgressMeltdownError):
        preflight_egress_gate(p, checker=lambda _px: (_ for _ in ()).throw(EgressMeltdownError("dead proxy")))

    # Auto-aligns profile timezone & locale to residential exit IP before opening browser
    eg = preflight_egress_gate(
        p,
        checker=lambda _px: {"ip": "198.51.100.7", "country_code": "US", "timezone": "America/Los_Angeles"},
    )
    assert p.timezone_id == "America/Los_Angeles"
    assert p.locale == "en-US"
    assert eg["auto_aligned"] is True


# ---------------------------------------------------------------------------
# 5. End-to-End Multi-Tenant Gateway, Frozen Rescue Non-Deadlock & Zero-Poll MCP
# ---------------------------------------------------------------------------

def _http_json(url: str, *, method: str = "GET", body: dict | None = None,
               api_key: str | None = None) -> tuple[int, dict]:
    headers = {"Accept": "application/json"}
    data = None
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urlrequest.Request(url, data=data, headers=headers, method=method)
    try:
        with urlrequest.urlopen(req, timeout=15) as r:
            raw = r.read().decode("utf-8")
            return r.status, (json.loads(raw) if raw else {})
    except urlerror.HTTPError as e:
        raw = e.read().decode("utf-8", "ignore")
        try:
            payload = json.loads(raw)
        except ValueError:
            payload = {"raw": raw}
        return e.code, payload


def test_e2e_frozen_rescue_prevents_slot_deadlock_and_mcp_isolation(tmp_path: Path):
    assert is_forbidden_rescue_key("F12") is True
    assert is_forbidden_rescue_key("ctrl+l") is True
    assert is_forbidden_rescue_key("ctrl+o") is True
    assert is_forbidden_rescue_key("Enter") is False

    srv, engine, store = create_gateway_server(
        tmp_path / "saas.db",
        tmp_path / "tenants",
        host="127.0.0.1",
        port=0,
        max_active_slots=2,          # Tiny 2-slot server!
        max_frozen_rescue_slots=6,
        admin_token="adm_secret",
        backend="mock",
    )
    port = srv.server_address[1]
    base = f"http://127.0.0.1:{port}"
    srv_thread = threading.Thread(target=srv.serve_forever, daemon=True)
    srv_thread.start()

    try:
        # 1. Create two isolated SaaS tenants
        c1, t_a = _http_json(f"{base}/api/admin/tenants", method="POST",
                             body={"name": "IndieDevA", "tenant_id": "tenant_a"}, api_key="adm_secret")
        c2, t_b = _http_json(f"{base}/api/admin/tenants", method="POST",
                             body={"name": "IndieDevB", "tenant_id": "tenant_b"}, api_key="adm_secret")
        assert c1 == 201 and c2 == 201
        key_a, key_b = t_a["api_key"], t_b["api_key"]

        # 2. MCP JSON-RPC initialize & stage video upload via `POST /mcp`
        _, init_res = _http_json(f"{base}/mcp", method="POST",
                                 body={"jsonrpc": "2.0", "id": 1, "method": "initialize"}, api_key=key_a)
        assert init_res["result"]["serverInfo"]["name"] == "skydive-open"

        video_b64 = base64.b64encode(b"FAKE_MP4_STREAM_PAYLOAD").decode("ascii")
        _, media_res = _http_json(
            f"{base}/mcp", method="POST", api_key=key_a,
            body={
                "jsonrpc": "2.0", "id": 2, "method": "tools/call",
                "params": {"name": "sky_media_stage",
                           "arguments": {"profile": "x-acct-1", "filename": "demo.mp4", "content_base64": video_b64}},
            },
        )
        assert media_res["result"]["structuredContent"]["container_path"] == "/workspace/media/demo.mp4"

        # 3. CRITICAL DEADLOCK TEST:
        # Tenant A dispatches TWO tasks that both hit CAPTCHA (`need_rescue`) on a 2-slot machine!
        _, disp_r1 = _http_json(
            f"{base}/mcp", method="POST", api_key=key_a,
            body={
                "jsonrpc": "2.0", "id": 3, "method": "tools/call",
                "params": {"name": "sky_dispatch",
                           "arguments": {"profile": "x-acct-1", "goal": "login need_rescue 1",
                                         "planner": "scripted", "wait_seconds": 5}},
            },
        )
        _, disp_r2 = _http_json(
            f"{base}/mcp", method="POST", api_key=key_a,
            body={
                "jsonrpc": "2.0", "id": 4, "method": "tools/call",
                "params": {"name": "sky_dispatch",
                           "arguments": {"profile": "x-acct-2", "goal": "login need_rescue 2",
                                         "planner": "scripted", "wait_seconds": 5}},
            },
        )
        t1_view = disp_r1["result"]["structuredContent"]["task"]
        t2_view = disp_r2["result"]["structuredContent"]["task"]
        assert t1_view["status"] == "waiting_rescue" and t1_view.get("rescue_url")
        assert t2_view["status"] == "waiting_rescue" and t2_view.get("rescue_url")

        # Verify BOTH blocked slots moved to `frozen_rescue_slots` and `active_slots` dropped to 0!
        snap = engine.slot_manager.snapshot_stats()
        assert snap["frozen_rescue_slots"] == 2
        assert snap["active_slots"] == 0

        # Now Tenant B dispatches 2 healthy tasks: MUST NOT DEADLOCK behind Tenant A's 15-min rescues!
        _, disp_b = _http_json(
            f"{base}/mcp", method="POST", api_key=key_b,
            body={
                "jsonrpc": "2.0", "id": 5, "method": "tools/call",
                "params": {"name": "sky_dispatch",
                           "arguments": {"profiles": ["reddit-b1", "reddit-b2"], "goal": "post update",
                                         "planner": "scripted", "wait_seconds": 8}},
            },
        )
        b_tasks = disp_b["result"]["structuredContent"]["tasks"]
        assert len(b_tasks) == 2 and all(t["status"] == "done" for t in b_tasks)

        # 4. Cross-tenant isolation check: Tenant B CANNOT inspect Tenant A's task!
        code_cross, _ = _http_json(f"{base}/api/v1/tasks/{t1_view['task_id']}", api_key=key_b)
        assert code_cross == 404

        # 5. IM Link-Preview Bot Safety + Smooth Slider Replay + Escape Key Firewall + AI Handoff
        rescue_url = t1_view["rescue_url"]
        raw_tok = rescue_url.rsplit("/rescue/", 1)[1]
        for _ in range(3):
            with urlrequest.urlopen(rescue_url, timeout=5) as r:
                html_txt = r.read().decode("utf-8")
                assert r.status == 200 and "启动实时远程解封画面" in html_txt

        # Activate live stream -> test forbidden key blocked -> replay slider drag -> hand back to AI
        c_act, act_data = _http_json(f"{base}/api/rescue/{raw_tok}/activate", method="POST", body={})
        assert c_act == 200 and act_data["stream_nonce"]
        nonce = act_data["stream_nonce"]

        c_bad, _ = _http_json(f"{base}/api/rescue/{raw_tok}/input", method="POST",
                              body={"nonce": nonce, "kind": "key", "key": "ctrl+l"})
        assert c_bad == 403  # Sandbox escape blocked!

        c_drag, drag_res = _http_json(
            f"{base}/api/rescue/{raw_tok}/input", method="POST",
            body={
                "nonce": nonce, "kind": "trace",
                "points": [
                    {"x": 200, "y": 360, "dt_ms": 10, "ev": "down"},
                    {"x": 290, "y": 362, "dt_ms": 16, "ev": "move"},
                    {"x": 410, "y": 359, "dt_ms": 16, "ev": "up"},
                ],
            },
        )
        assert c_drag == 200 and drag_res["replayed"] == 3

        c_done, _ = _http_json(f"{base}/api/rescue/{raw_tok}/complete", method="POST", body={"action": "resume"})
        assert c_done == 200

        # Old rescue link is immediately burned (`410 Gone`)
        try:
            urlrequest.urlopen(rescue_url, timeout=5)
            pytest.fail("Expected 410 Gone on consumed rescue URL")
        except urlerror.HTTPError as e:
            assert e.code == 410

        # `sky_task_wait` zero-poll confirms AI resumed and finished Task #1!
        _, wait_res = _http_json(
            f"{base}/mcp", method="POST", api_key=key_a,
            body={
                "jsonrpc": "2.0", "id": 6, "method": "tools/call",
                "params": {"name": "sky_task_wait", "arguments": {"task_id": t1_view["task_id"], "timeout_seconds": 10}},
            },
        )
        assert wait_res["result"]["structuredContent"]["task"]["status"] == "done"

        # Cleanup remaining frozen task #2 via cancel
        tok2 = t2_view["rescue_url"].rsplit("/rescue/", 1)[1]
        _http_json(f"{base}/api/rescue/{tok2}/complete", method="POST", body={"action": "cancel"})

        # Verify console HTML renders cleanly for Tenant A
        with urlrequest.urlopen(f"{base}/console?api_key={key_a}", timeout=5) as r:
            console_html = r.read().decode("utf-8")
            assert r.status == 200 and "tenant_a" in console_html
    finally:
        srv.shutdown()
        srv.server_close()
        engine.stop()
        store.close()


# ---------------------------------------------------------------------------
# 6. Loop Round 1 Red-Team Audit Regression Suite
# ---------------------------------------------------------------------------

def test_planner_dynamic_midrun_sheet_preserves_anchor_and_max_tokens_8192():
    img = Image.new("RGB", (640, 360), (240, 242, 246))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=75)
    frame = buf.getvalue()

    p = DeepSeekPlanner(api_key="sk-test-dummy", protocol="anthropic", reasoning_effort="low")
    goal = "Monitor linux.do latest AI thread"

    # Step 0 & Step 1 have NO sheet (`use_sheet=False` default)
    m0 = p.build_messages_payload(goal, frame, [], sheet=None)
    h1 = [{"step": 0, "action": {"type": "click", "target": "Latest"}, "outcome": {"changed": True}}]
    m1 = p.build_messages_payload(goal, frame, h1, sheet=None)

    # Step 2: Slow strategist dynamically creates a sheet mid-run!
    dyn_sheet = {
        "goal": goal,
        "current": 1,
        "checkpoints": [
            {"id": 1, "title": "Open first AI thread", "done_when": "thread visible", "status": "in_progress"},
            {"id": 2, "title": "Copy canonical link", "done_when": "clipboard set", "status": "pending"},
        ],
    }
    h2 = h1 + [{"step": 1, "action": {"type": "scroll", "dy": 400}, "outcome": {"changed": False}}]
    m2 = p.build_messages_payload(goal, frame, h2, sheet=dyn_sheet)

    # CRITICAL KV-CACHE INVARIANT: `content[0]` (anchor) MUST stay 100% byte-identical!
    assert m0[0]["content"][0]["text"] == m1[0]["content"][0]["text"]
    assert m1[0]["content"][0]["text"] == m2[0]["content"][0]["text"]
    assert "ACTIVE TASK SHEET" in m2[0]["content"][-2]["text"]

    # Re-running a fresh task (`history=[]`, `sheet=None`) with the SAME goal must not leak old sheet
    m_fresh = p.build_messages_payload(goal, frame, [], sheet=None)
    assert "TASK SHEET" not in m_fresh[0]["content"][0]["text"]

    # Verify `max_tokens == 8192` on `plan_sheet` & `verify_goal` (`AGENTS.md` Rule 8) + OpenAI `effort="off"`
    captured_bodies: list[dict] = []

    class _FakeResp:
        def raise_for_status(self):
            pass

        def json(self):
            return {
                "content": [{"type": "text", "text": '{"checkpoints":[{"title":"A","done_when":"B"}],"done":true,"confidence":0.95}'}],
                "choices": [{"message": {"content": '{"x":120,"y":240}'}}],
                "usage": {},
            }

    p.session.post = lambda url, **kw: (captured_bodies.append(kw["json"]) or _FakeResp())  # type: ignore[assignment]
    p.plan_sheet(goal, frame, high_effort=True)
    p.verify_goal(goal, frame)
    assert captured_bodies[0]["max_tokens"] == 8192
    assert captured_bodies[1]["max_tokens"] == 8192

    p_oai = DeepSeekPlanner(api_key="sk-test-dummy", protocol="openai", reasoning_effort="low")
    oai_bodies: list[dict] = []
    p_oai.session.post = lambda url, **kw: (oai_bodies.append(kw["json"]) or _FakeResp())  # type: ignore[assignment]
    loc = p_oai.locate(frame, "Search icon")
    assert loc == {"x": 120.0, "y": 240.0}
    assert oai_bodies[0]["thinking"] == {"type": "disabled"}


def test_ptc_memory_amplification_defense_kwargs_and_clipboard():
    from sky.slot_executor import _MockDesktop

    desk = _MockDesktop(800, 600)

    # 1. Single-step string & list multiplication bombs blocked pre-allocation
    r_str_bomb = run_code(desk, "x = 'a' * 100000")
    assert r_str_bomb["ok"] is False and "SecurityError" in r_str_bomb["error"]

    r_list_bomb = run_code(desk, "x = [1, 2] * 500")
    assert r_list_bomb["ok"] is False and "SecurityError" in r_list_bomb["error"]

    # 2. Iterative loop doubling bomb (`2^30` in 30 steps) blocked immediately on cap breach
    r_loop_bomb = run_code(desk, "s = 'abcd'\nfor _ in range(30):\n    s = s + s")
    assert r_loop_bomb["ok"] is False and "SecurityError" in r_loop_bomb["error"]

    # 3. Keyword arguments + `desk.clipboard()` read/write alias work cleanly
    r_ok = run_code(
        desk,
        "desk.click(x=180, y=220)\n"
        "desk.type_text(text='hello kwarg')\n"
        "desk.scroll(dy=320)\n"
        "desk.clipboard('https://linux.do/t/topic/8888')\n"
        "result = desk.clipboard()",
    )
    assert r_ok["ok"] is True
    assert r_ok["result"] == "https://linux.do/t/topic/8888"


def test_socks5_egress_preflight_and_ipv6_proxy_parsing():
    from sky.egress import check_egress
    from sky.proxy import LocalProxyBridge

    # IPv6 literal target parsing with and without explicit port
    assert LocalProxyBridge._extract_target_host_port(
        b"CONNECT [2001:db8::1] HTTP/1.1",
        b"CONNECT [2001:db8::1] HTTP/1.1\r\nHost: [2001:db8::1]\r\n\r\n",
    ) == ("CONNECT", "2001:db8::1", 443)
    assert LocalProxyBridge._extract_target_host_port(
        b"CONNECT [2001:db8::1]:8443 HTTP/1.1",
        b"CONNECT [2001:db8::1]:8443 HTTP/1.1\r\n\r\n",
    ) == ("CONNECT", "2001:db8::1", 8443)
    assert LocalProxyBridge._extract_target_host_port(
        b"GET /ip HTTP/1.1",
        b"GET /ip HTTP/1.1\r\nHost: [2001:db8::1]\r\n\r\n",
    ) == ("GET", "2001:db8::1", 80)
    assert LocalProxyBridge._extract_target_host_port(
        b"GET /ip HTTP/1.1",
        b"GET /ip HTTP/1.1\r\nHost: [2001:db8::1]:9090\r\n\r\n",
    ) == ("GET", "2001:db8::1", 9090)

    # Full end-to-end `check_egress("socks5://user:pass@...")` without PySocks!
    loop = asyncio.new_event_loop()
    ports: dict[str, int] = {}
    ready = threading.Event()

    async def origin_handler(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        await reader.readuntil(b"\r\n\r\n")
        payload = b'{"ip":"203.0.113.88","country":"JP","timezone":"Asia/Tokyo"}'
        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
            + f"Content-Length: {len(payload)}\r\nConnection: close\r\n\r\n".encode()
            + payload
        )
        await writer.drain()
        writer.close()

    async def socks5_handler(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        ver, nm = struct.unpack("!BB", await reader.readexactly(2))
        await reader.readexactly(nm)
        writer.write(b"\x05\x02")
        await writer.drain()
        _, ulen = struct.unpack("!BB", await reader.readexactly(2))
        user = await reader.readexactly(ulen)
        plen = (await reader.readexactly(1))[0]
        pw = await reader.readexactly(plen)
        assert user == b"skyuser" and pw == b"skypass"
        writer.write(b"\x01\x00")
        await writer.drain()
        _, cmd, _, atyp = struct.unpack("!BBBB", await reader.readexactly(4))
        assert cmd == 1 and atyp == 1  # RFC 1928 IPv4 literal ATYP=0x01!
        dst_ip = socket.inet_ntoa(await reader.readexactly(4))
        dst_port = struct.unpack("!H", await reader.readexactly(2))[0]
        up_r, up_w = await asyncio.open_connection(dst_ip, dst_port)
        writer.write(b"\x05\x00\x00\x01\x7f\x00\x00\x01" + struct.pack("!H", dst_port))
        await writer.drain()

        async def pipe(r, w):
            try:
                while chunk := await r.read(16384):
                    w.write(chunk)
                    await w.drain()
            except Exception:
                pass
            finally:
                w.close()

        await asyncio.gather(pipe(reader, up_w), pipe(up_r, writer))

    def run_servers():
        asyncio.set_event_loop(loop)
        o_srv = loop.run_until_complete(asyncio.start_server(origin_handler, "127.0.0.1", 0))
        s_srv = loop.run_until_complete(asyncio.start_server(socks5_handler, "127.0.0.1", 0))
        ports["origin"] = o_srv.sockets[0].getsockname()[1]
        ports["socks5"] = s_srv.sockets[0].getsockname()[1]
        ready.set()
        loop.run_forever()

    threading.Thread(target=run_servers, daemon=True).start()
    ready.wait(timeout=3.0)
    try:
        eg = check_egress(
            f"socks5://skyuser:skypass@127.0.0.1:{ports['socks5']}",
            url=f"http://127.0.0.1:{ports['origin']}/json",
            timeout=5.0,
        )
        assert eg["query"] == "203.0.113.88"
        assert eg["timezone"] == "Asia/Tokyo"
    finally:
        loop.call_soon_threadsafe(loop.stop)


def test_playbook_param_overlap_injection_immunity_and_result_schema_extraction(tmp_path: Path):
    from sky.playbook import _render_template, compile_playbook_from_run
    from sky.slot_executor import _MockDesktop

    # 1. Longest-first parameter compilation ('blue top' must NOT become 'blue {p0}')
    pb = compile_playbook_from_run(
        "shop.example",
        "Filter 'top' and search 'blue top'",
        [
            {
                "step": 0,
                "action": {"type": "click", "target": "Category top", "approx_box": [100, 100, 220, 150]},
                "grounded": {"box": {"left": 0.1, "top": 0.1, "right": 0.22, "bottom": 0.15}, "x": 160, "y": 125},
                "outcome": {"changed": True},
            },
            {
                "step": 1,
                "action": {"type": "type", "text": "blue top"},
                "outcome": {"changed": True},
            },
        ],
    )
    assert pb is not None
    assert pb["steps"][0]["target_template"] == "Category {p0}"
    assert pb["steps"][1]["text_template"] == "{p1}"

    # 2. Cross-slot `{p1}` injection immunity during template rendering
    rendered = _render_template("First={p0}; Second={p1}", {"p0": "literal {p1} payload", "p1": "SECRET_TOKEN"})
    assert rendered == "First=literal {p1} payload; Second=SECRET_TOKEN"

    # 3. Playbook hit WITH `result_schema` still populates & verifies `result_out["result"]`!
    store = TaskStore(tmp_path / "pb_schema.db")
    schema = {"type": "object", "properties": {"post_url": {"type": "string"}}}

    class _CopyLinkDesk(_MockDesktop):
        def __init__(self, target_slug: str):
            super().__init__(800, 600)
            self.target_slug = target_slug
            d = ImageDraw.Draw(self._img)
            # Crisp high-contrast share icon at (400, 300) for Sobel Edge-ZNCC matching
            d.rectangle((386, 286, 414, 314), outline=(15, 23, 42), width=3)
            d.line((390, 300, 410, 290), fill=(15, 23, 42), width=2)
            d.line((390, 300, 410, 310), fill=(15, 23, 42), width=2)

        def click(self, x: float, y: float, *, button: int = 1, clicks: int = 1):
            super().click(x, y, button=button, clicks=clicks)
            if 360 <= x <= 440 and 260 <= y <= 340:
                self._clip = f"https://x.com/nate/status/{self.target_slug}"

    class _SchemaExplorerPlanner:
        def __init__(self):
            self.plan_calls = 0

        def plan_batch(self, goal: str, frame: bytes, history: list, n: int = 3, **kw) -> list[dict]:
            del frame, n, kw
            self.plan_calls += 1
            slug = "222" if "'222'" in goal else "111"
            if not history:
                return [{"type": "click", "target": "Share Copy Link Icon", "approx_box": [470, 460, 530, 540]}]
            return [{"type": "done", "result": {"post_url": f"https://x.com/nate/status/{slug}"}}]

        def plan(self, goal: str, frame: bytes, history: list, **kw) -> dict:
            return self.plan_batch(goal, frame, history, 1, **kw)[0]

        def verify_goal(self, goal: str, frame: bytes, *, result=None) -> dict:
            del goal, frame, result
            return {"done": True, "confidence": 0.96, "reason": "verified"}

    try:
        # Run 1 (Explorer): 2 planning turns -> compiles playbook + returns verified URL
        p1 = _SchemaExplorerPlanner()
        out1: dict = {}
        _, st1 = run_task(
            _CopyLinkDesk("111"), p1, None,
            "Copy post link for '111'",
            store=store, tenant_id="tenant_alpha", site="x.com",
            result_schema=schema, result_out=out1,
        )
        assert st1 == "done"
        assert out1["result"] == {"post_url": "https://x.com/nate/status/111"}
        assert p1.plan_calls == 2

        # Run 2 (Playbook hit with `result_schema`): UI click runs via 0-Token Reflex, final 1 turn extracts verified JSON!
        p2 = _SchemaExplorerPlanner()
        out2: dict = {}
        _, st2 = run_task(
            _CopyLinkDesk("222"), p2, None,
            "Copy post link for '222'",
            store=store, tenant_id="tenant_alpha", site="x.com",
            result_schema=schema, result_out=out2,
        )
        assert st2 == "done"
        assert out2["playbook_hit"] is True
        assert out2["reflex_steps"] == 1
        assert out2["result"] == {"post_url": "https://x.com/nate/status/222"}
        assert p2.plan_calls == 1

        # Multi-tenant playbook isolation: `tenant_beta` sees ZERO playbooks from `tenant_alpha`!
        assert len(store.list_playbooks(tenant_id="tenant_alpha")) == 1
        assert len(store.list_playbooks(tenant_id="tenant_beta")) == 0
        assert store.get_playbook("x.com", "copy post link for {p0}", tenant_id="tenant_beta") is None
    finally:
        store.close()


def test_gateway_health_redaction_jsonrpc_hardening_cancel_status_and_pulse_fast_exit(tmp_path: Path):
    srv, engine, store = create_gateway_server(
        tmp_path / "hardening.db",
        tmp_path / "tenants",
        host="127.0.0.1",
        port=0,
        max_active_slots=2,
        max_frozen_rescue_slots=4,
        admin_token="adm_tok",
        backend="mock",
    )
    port = srv.server_address[1]
    base = f"http://127.0.0.1:{port}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    try:
        _, ta = _http_json(f"{base}/api/admin/tenants", method="POST",
                           body={"name": "A", "tenant_id": "ta"}, api_key="adm_tok")
        _, tb = _http_json(f"{base}/api/admin/tenants", method="POST",
                           body={"name": "B", "tenant_id": "tb"}, api_key="adm_tok")
        ka, kb = ta["api_key"], tb["api_key"]

        # 1. Malformed JSON on `/api/admin/tenants` returns clean 400 (no crash)
        req_bad = urlrequest.Request(
            f"{base}/api/admin/tenants",
            data=b'["not_an_object"]',
            headers={"Authorization": "Bearer adm_tok", "Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urlerror.HTTPError) as exc_adm:
            urlrequest.urlopen(req_bad, timeout=5)
        assert exc_adm.value.code == 400

        # 2. JSON-RPC 2.0 hardening: non-dict request (-32600), non-dict params (-32602), unknown tool (-32602)
        c_arr, r_arr = _http_json(f"{base}/mcp", method="POST", body=[1, 2, 3], api_key=ka)  # type: ignore[arg-type]
        assert c_arr == 400 and r_arr["error"]["code"] == -32600

        _, r_bad_p = _http_json(
            f"{base}/mcp", method="POST", api_key=ka,
            body={"jsonrpc": "2.0", "id": 11, "method": "tools/call", "params": "bad_string"},
        )
        assert r_bad_p["error"]["code"] == -32602

        _, r_unk_t = _http_json(
            f"{base}/mcp", method="POST", api_key=ka,
            body={"jsonrpc": "2.0", "id": 12, "method": "tools/call", "params": {"name": "no_such_tool"}},
        )
        assert r_unk_t["error"]["code"] == -32602

        _, r_bad_a = _http_json(
            f"{base}/mcp", method="POST", api_key=ka,
            body={"jsonrpc": "2.0", "id": 13, "method": "tools/call",
                  "params": {"name": "sky_task_status", "arguments": "not_a_dict"}},
        )
        assert r_bad_a["error"]["code"] == -32602

        # 3. Public `/api/health` redacts `leased_profiles`; cancelling a rescue keeps status == 'cancelled'!
        _, disp_res = _http_json(
            f"{base}/mcp", method="POST", api_key=ka,
            body={
                "jsonrpc": "2.0", "id": 14, "method": "tools/call",
                "params": {"name": "sky_dispatch",
                           "arguments": {"profile": "vip-secret-acct", "goal": "login need_rescue",
                                         "planner": "scripted", "wait_seconds": 5}},
            },
        )
        t_view = disp_res["result"]["structuredContent"]["task"]
        assert t_view["status"] == "waiting_rescue"

        c_hlth, hlth = _http_json(f"{base}/api/health")
        assert c_hlth == 200
        assert "leased_profiles" not in hlth["slots"]

        # Tenant B's `sky_mission_control` must NOT see Tenant A's `vip-secret-acct` in `leased_profiles`
        _, mc_b = _http_json(
            f"{base}/mcp", method="POST", api_key=kb,
            body={"jsonrpc": "2.0", "id": 15, "method": "tools/call",
                  "params": {"name": "sky_mission_control", "arguments": {"action": "overview"}}},
        )
        assert "vip-secret-acct" not in mc_b["result"]["structuredContent"]["slots"]["leased_profiles"]

        # Cancel rescue -> final task status MUST stay `cancelled` (not overwritten with `blocked`!)
        raw_tok = t_view["rescue_url"].rsplit("/rescue/", 1)[1]
        _http_json(f"{base}/api/rescue/{raw_tok}/complete", method="POST", body={"action": "cancel"})
        time.sleep(0.25)
        t_after = store.get(t_view["task_id"], tenant_id="ta")
        assert t_after is not None and t_after["status"] == "cancelled"

        # 4. Cross-midnight circadian window + `pulse_24x7` 0-Token `feed_unchanged_fast_check` & `ReflexSurfer`
        # 2026-12-15 10:00:00 UTC is inside quiet hours [6, 22) for overnight active window 22..6 -> wakes at 22:xx UTC
        ts_10am = 1797328800.0  # 2026-12-15T10:00:00Z
        wake_ts = store._compute_next_wake(ts_10am, 60, 120, 22, 6, "UTC")
        from datetime import datetime, timezone
        assert datetime.fromtimestamp(wake_ts, tz=timezone.utc).hour == 22

        # Warm-up surf mission runs `ReflexSurfer` in 0 DeepSeek calls (works even without DEEPSEEK_API_KEY!)
        _, surf_res = _http_json(
            f"{base}/mcp", method="POST", api_key=tb["api_key"],
            body={
                "jsonrpc": "2.0", "id": 16, "method": "tools/call",
                "params": {"name": "sky_dispatch",
                           "arguments": {"profile": "warmup-1", "goal": "模拟真人浏览养号 5 分钟",
                                         "mode": "pulse_24x7"}},
            },
        )
        surf_tid = surf_res["result"]["structuredContent"]["initial_task_ids"][0]
        surf_done = store.wait_for_task(surf_tid, tenant_id="tb", timeout=12.0)
        assert surf_done is not None and surf_done["status"] == "done"
        assert json.loads(surf_done["report"])["pulse_mode"] == "reflex_surfer"

        # Monitoring mission: pre-seed `cursor_dhash` matching `_MockDesktop` -> exits in <2s with 0 planner calls!
        from sky.playbook import feed_unchanged_fast_check
        from sky.slot_executor import _MockDesktop
        mon_prof = engine.profile_store.load("mon-acct", tenant_id="ta")
        engine.profile_store.save(mon_prof, tenant_id="ta")
        _, mock_dh = feed_unchanged_fast_check(_MockDesktop(*mon_prof.window).get_pil_image(), None)
        mid_mon = store.create_mission(
            tenant_id="ta", profile="mon-acct", goal="Monitor top post updates",
            site="linux.do", wake_immediately=True,
        )
        store.update_mission_cursor(mid_mon, cursor_dhash=mock_dh)
        mon_tids = store.trigger_due_missions(tenant_id="ta")
        assert len(mon_tids) == 1
        mon_done = store.wait_for_task(mon_tids[0], tenant_id="ta", timeout=8.0)
        assert mon_done is not None and mon_done["status"] == "done"
        assert json.loads(mon_done["report"])["pulse_fast_exit"] == "feed_unchanged"

        # 5. Orphaned `waiting_rescue` recovery unlocks stuck profile after simulated crash
        stuck_tid = store.enqueue("orphan rescue", "orphan-prof", tenant_id="ta")
        claimed = store.claim_next("dead-worker")
        assert claimed and claimed["id"] == stuck_tid
        store.set_task_status(stuck_tid, "waiting_rescue")
        assert store.recover_orphaned_rescues() == 1
        assert store.get(stuck_tid)["status"] == "blocked"
        # Profile `orphan-prof` is immediately claimable again!
        next_tid = store.enqueue("healthy follow-up", "orphan-prof", planner="scripted", tenant_id="ta")
        follow_done = store.wait_for_task(next_tid, tenant_id="ta", timeout=8.0)
        assert follow_done is not None and follow_done["status"] == "done"
    finally:
        srv.shutdown()
        srv.server_close()
        engine.stop()
        store.close()


def test_docker_x11_display_warm_pool_camoufox_flags_and_wcag_contrast(tmp_path: Path, monkeypatch):
    from sky.slot_executor import DualTierSlotManager
    import sky.slot_executor as se_mod

    pstore = ProfileStore(tmp_path / "tenants")
    host_x11 = tmp_path / "host_x11_unix"
    host_x11.mkdir(parents=True, exist_ok=True)

    # 1. Forbidden CDP/automation flags rejected in Docker `_container_browser_cmd` for both engines
    bad_prof = Profile(name="bad", browser_engine="camoufox", args=["--remote-debugging-port=9222"])
    with pytest.raises(ValueError, match="zero-CDP"):
        DualTierSlotManager._container_browser_cmd(bad_prof, "http://127.0.0.1:31280", "https://example.com")

    # Camoufox proxy `user.js` managed prefs written cleanly
    cam_prof = Profile(name="cam1", tenant_id="t1", browser_engine="camoufox", args=["--private-window"])
    cam_cmd = DualTierSlotManager._container_browser_cmd(cam_prof, "http://127.0.0.1:31280", "https://x.com")
    assert "--private-window" in cam_cmd
    bdir = pstore.browser_data_dir("cam1", tenant_id="t1")
    DualTierSlotManager._prepare_camoufox_prefs(bdir, cam_prof, "http://127.0.0.1:31280")
    ujs = (bdir / "user.js").read_text(encoding="utf-8")
    assert 'user_pref("network.proxy.http_port", 31280);' in ujs

    # 2. Mock `subprocess.run` + `Desktop` to verify Docker warm standby pool & standard `:<num>` DISPLAY!
    docker_calls: list[list[str]] = []
    desktop_displays: list[str] = []

    def fake_run(cmd, **kwargs):
        del kwargs
        docker_calls.append(list(cmd))
        # Simulate Xvfb creating `/tmp/.X11-unix/X<num>` inside the private bind-mounted `x11_dir`
        if len(cmd) >= 3 and cmd[0] == "docker" and cmd[1] == "run":
            disp_num = None
            x11_host_dir = None
            for idx, tok in enumerate(cmd):
                if tok.startswith("SKY_DISPLAY_NUM="):
                    disp_num = tok.split("=", 1)[1]
                elif tok.endswith(":/tmp/.X11-unix:rw"):
                    x11_host_dir = Path(tok.rsplit(":/tmp/.X11-unix:rw", 1)[0])
            if disp_num and x11_host_dir:
                x11_host_dir.mkdir(parents=True, exist_ok=True)
                (x11_host_dir / f"X{disp_num}").write_text("sock")
        class _R:
            returncode = 0
        return _R()

    class _FakeConnectedDesktop( se_mod._MockDesktop ):
        def __init__(self, width, height, display=None, **kw):
            super().__init__(width, height)
            desktop_displays.append(str(display))
            self._disp = display

        def start(self):
            return self

        def wait_until_ready(self, timeout=4.0):
            del timeout

    monkeypatch.setattr(se_mod.subprocess, "run", fake_run)
    monkeypatch.setattr(se_mod, "Desktop", _FakeConnectedDesktop)

    sm = DualTierSlotManager(
        pstore,
        max_active_slots=1,
        warm_pool_size=1,
        backend="docker",
        host_x11_dir=host_x11,
    )
    try:
        # Wait briefly for background warm standby container to pre-boot
        for _ in range(40):
            if sm.snapshot_stats()["warm_standby_slots"] == 1:
                break
            time.sleep(0.03)
        assert sm.snapshot_stats()["warm_standby_slots"] == 1

        # Seed persistent cookie file to verify warm-standby stage-in & sync-back
        prof_d = Profile(name="warm-user", tenant_id="t1", window=(1366, 768))
        pstore.save(prof_d, tenant_id="t1")
        (pstore.browser_data_dir("warm-user", tenant_id="t1") / "Cookies").write_bytes(b"COOKIE_V1")

        lease = sm.acquire(prof_d, url="https://linux.do")
        assert lease.warm_claimed is True
        # Display MUST be standard `:<num>` (never `unix:/path/...`) and symlinked inside `host_x11`!
        assert desktop_displays[-1] == f":{lease.display_num}"
        if os.name != "nt":
            assert (host_x11 / f"X{lease.display_num}").is_symlink()
        else:
            assert (host_x11 / f"X{lease.display_num}").exists()
        assert any(c[:3] == ["docker", "exec", "-d"] for c in docker_calls)
        if hasattr(os, "getuid") and hasattr(os, "getgid"):
            expected_ug = "10001:10001" if os.getuid() == 0 else f"{os.getuid()}:{os.getgid()}"
        else:
            expected_ug = "10001:10001"
        assert f"--user={expected_ug}" in " ".join(docker_calls[0]) or expected_ug in docker_calls[0]

        # Simulate browser updating Cookies inside warm workspace, then release -> synced back to persistent dir!
        assert lease.staged_workspace is not None
        (lease.staged_workspace / "browser_data" / "Cookies").write_bytes(b"COOKIE_V2_UPDATED")
        sm.release(lease)
        assert (pstore.browser_data_dir("warm-user", tenant_id="t1") / "Cookies").read_bytes() == b"COOKIE_V2_UPDATED"
    finally:
        sm.shutdown()

    # 3. Programmatic WCAG 2.2 1.4.11 >= 3.0:1 UI boundary contrast check on `src/sky/ui.py`
    from sky.ui import _SHARED_CSS, render_console_html, render_rescue_html
    import re as _re

    def _rel_lum(hex_c: str) -> float:
        h = hex_c.lstrip("#")
        rgb = [int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]
        lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

    def _contrast(c1: str, c2: str) -> float:
        l1, l2 = _rel_lum(c1), _rel_lum(c2)
        hi, lo = max(l1, l2), min(l1, l2)
        return (hi + 0.05) / (lo + 0.05)

    tokens = dict(_re.findall(r"(--[a-z-]+):\s*(#[0-9a-fA-F]{6});", _SHARED_CSS))
    assert _contrast(tokens["--border-strong-light"], tokens["--bg-surface-light"]) >= 3.0
    assert _contrast(tokens["--border-strong-light"], tokens["--bg-canvas-light"]) >= 3.0
    assert _contrast(tokens["--border-strong-dark"], tokens["--bg-surface-dark"]) >= 3.0
    assert _contrast(tokens["--border-strong-dark"], tokens["--bg-canvas-dark"]) >= 3.0

    # Verify UI polish markers: `.btn:disabled`, `text-decoration: none`, localized SVG status badges & terminal action labels
    assert ".btn:disabled" in _SHARED_CSS and "text-decoration: none" in _SHARED_CSS
    c_html = render_console_html({
        "tenant_id": "t1",
        "slots": {"backend": "docker", "active_slots": 1, "max_active_slots": 2},
        "usage": {"ds_in_tok": 1000, "ds_cache_tok": 960},
        "profiles": [],
        "playbooks": [],
        "tasks": [
            {"id": 1, "profile": "p1", "status": "done", "site": "x.com", "goal": "post", "steps_count": 3},
            {"id": 2, "profile": "p2", "status": "failed", "site": "x.com", "goal": "err", "steps_count": 1},
        ],
    })
    assert "自动自治中" not in c_html
    assert "已核验归档" in c_html and "已停止 · 无需接管" in c_html
    r_html = render_rescue_html("tk_test", {"usable": True, "profile": "p1", "reason": "captcha_or_2fa", "task_id": 7, "remaining_seconds": 600})
    assert "检测到滑块拼图或二次登录验证" in r_html
    assert "frameInFlight" in r_html


def test_priority_rescue_reclaim_beats_queued_acquire_and_sweeps_memory(tmp_path: Path):
    from sky.rescue import RescueCoordinator
    from sky.slot_executor import DualTierSlotManager

    pstore = ProfileStore(tmp_path / "tenants_prio")
    sm = DualTierSlotManager(pstore, max_active_slots=1, max_frozen_rescue_slots=4, backend="mock")
    rc = RescueCoordinator(default_ttl_seconds=10.0)

    p_rescued = Profile(name="rescued-acct", tenant_id="t1")
    p_running = Profile(name="running-acct", tenant_id="t1")
    p_queued = Profile(name="queued-acct", tenant_id="t1")

    # 1. `rescued-acct` acquires the sole active slot, then freezes for rescue -> releases active slot!
    lease_rescued = sm.acquire(p_rescued, timeout=2.0)
    meta = rc.create_rescue(
        task_id=101, tenant_id="t1", profile_name="rescued-acct",
        reason="captcha_or_2fa", lease=lease_rescued, slot_manager=sm,
    )
    assert sm.snapshot_stats()["active_slots"] == 0
    assert sm.snapshot_stats()["frozen_rescue_slots"] == 1

    # 2. `running-acct` claims the sole active slot
    lease_running = sm.acquire(p_running, timeout=2.0)
    assert sm.snapshot_stats()["active_slots"] == 1

    # 3. Both `rescued-acct` (via `resume_to_active`) AND `queued-acct` (via `acquire`) wait concurrently!
    claim_order: list[str] = []

    def resume_worker():
        sm.resume_to_active(lease_rescued, timeout=5.0)
        claim_order.append("rescued")
        time.sleep(0.08)
        sm.release(lease_rescued)

    def queued_worker():
        time.sleep(0.03)  # ensure `resume_to_active` has registered `_resuming_waiters == 1`
        assert sm.has_resuming_waiters() is True
        l_q = sm.acquire(p_queued, timeout=5.0)
        claim_order.append("queued")
        sm.release(l_q)

    t_res = threading.Thread(target=resume_worker, daemon=True)
    t_que = threading.Thread(target=queued_worker, daemon=True)
    t_res.start()
    t_que.start()
    time.sleep(0.08)

    # Release `running-acct`: `rescued-acct` MUST beat `queued-acct` strictly!
    sm.release(lease_running)
    t_res.join(timeout=4.0)
    t_que.join(timeout=4.0)
    assert claim_order == ["rescued", "queued"]

    # 4. Complete rescue & verify `sweep_expired(retention_seconds=0)` prunes `_by_hash` memory cleanly
    rc.complete(meta["token"], action="resume")
    rc._by_hash[next(iter(rc._by_hash))].expires_at = time.time() - 10.0
    rc.sweep_expired(retention_seconds=0.0)
    assert len(rc._by_hash) == 0
