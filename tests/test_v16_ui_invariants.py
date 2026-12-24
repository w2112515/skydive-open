"""UI structural, WCAG 2.2 AA contrast, zero-emoji, responsive & REST/SSE contract tests for v1.6 Growth Ops OS."""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sky.workspace_ui import render_workspace_html


def _html() -> str:
    return render_workspace_html({"authenticated": True, "gate": {"mode": "owner_only"}})


def _extract_vars(html_src: str, block_selector: str) -> dict[str, str]:
    m = re.search(rf"{re.escape(block_selector)}\s*\{{([^}}]+)\}}", html_src)
    assert m is not None, f"Missing CSS block {block_selector}"
    return dict(re.findall(r"(--[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{6})", m.group(1)))


def _lum(hex_c: str) -> float:
    h = hex_c.lstrip("#")

    def _c(v: int) -> float:
        s = v / 255.0
        return s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4

    return 0.2126 * _c(int(h[0:2], 16)) + 0.7152 * _c(int(h[2:4], 16)) + 0.0722 * _c(int(h[4:6], 16))


def _cr(fg: str, bg: str) -> float:
    l1, l2 = _lum(fg), _lum(bg)
    if l1 < l2:
        l1, l2 = l2, l1
    return (l1 + 0.05) / (l2 + 0.05)


def test_v16_zero_emojis_zero_native_select_zero_cdn_and_zero_legacy_clutter() -> None:
    html = _html()
    emoji_re = re.compile(
        r"[\U0001F300-\U0001FAFF\U0001F1E0-\U0001F1FF\u2600-\u26FF\u2700-\u27BF\u231A-\u231B\u2B50-\u2B55\uFE0F]"
    )
    found_emojis = emoji_re.findall(html)
    assert found_emojis == [], f"Unexpected emoji glyphs found in rendered HTML: {found_emojis}"
    assert "<select" not in html.lower()
    assert not re.search(r'<(?:script|link)\b[^>]+(?:src|href)\s*=\s*["\']https?://', html, re.I)
    for forbidden in ("conn-banner", "sel-channel", "sel-account", "matrix-bar"):
        assert forbidden not in html, f"Legacy clutter marker {forbidden!r} leaked into HTML"


def test_v16_wcag_aa_contrast_light_and_dark_including_info_token() -> None:
    html = _html()
    light = _extract_vars(html, ":root")
    dark = _extract_vars(html, 'html[data-theme="dark"]')
    assert light["--info"].lower() == "#1d4ed8"
    assert dark["--info"].lower() == "#60a5fa"

    for name, tok in (("light", light), ("dark", dark)):
        bgs = [tok["--bg"], tok["--surface"], tok["--bg-rail"], tok["--bg-elevated"], tok["--bg-subtle"], tok["--bg-pill"]]
        for fg_k in ("--ink", "--ink-2", "--ink-3"):
            for bg_v in bgs:
                ratio = _cr(tok[fg_k], bg_v)
                assert ratio >= 4.6, f"{name} {fg_k}={tok[fg_k]} on {bg_v} contrast={ratio:.2f} < 4.6"
        for sem_k in ("--ok", "--warn", "--err", "--info"):
            for bg_v in bgs:
                ratio = _cr(tok[sem_k], bg_v)
                assert ratio >= 4.5, f"{name} {sem_k}={tok[sem_k]} on {bg_v} contrast={ratio:.2f} < 4.5"
        for bg_v in bgs:
            sw_ratio = _cr(tok["--switch-off"], bg_v)
            assert sw_ratio >= 3.0, f"{name} --switch-off={tok['--switch-off']} on {bg_v} contrast={sw_ratio:.2f} < 3.0"


def test_v16_five_spaces_legacy_aliases_and_command_palette() -> None:
    html = _html()
    for space in ("chat", "queue", "radar", "accounts", "memory"):
        assert f'data-space="{space}"' in html, f"Missing left-rail space {space}"
    for cid in ("cnt-queue", "cnt-radar", "cnt-accts"):
        assert f'id="{cid}"' in html, f"Missing rail counter #{cid}"
    assert "rawSpace === 'identities'" in html
    assert "rawSpace === 'autopilot'" in html
    assert "space = 'accounts'" in html
    assert "c: 'chat', q: 'queue', r: 'radar', a: 'accounts', m: 'memory'" in html

    m = re.search(r"const CMDS = \[(.*?)\n  \];", html, re.S)
    assert m is not None
    cmd_ids = re.findall(r"\{\s*id:\s*'([^']+)'", m.group(1))
    assert len(cmd_ids) == 18, f"Expected 18 command palette items, got {len(cmd_ids)}: {cmd_ids}"


def test_v16_ops_modals_studio_radar_cockpit_live_chip_and_memory_counter() -> None:
    html = _html()
    required_ids = (
        "lw-context-chip",
        "modal-studio",
        "st-acct-picker",
        "st-blocks",
        "st-guard-bar",
        "st-self-reply-card",
        "st-self-reply",
        "st-reply-delay",
        "btn-st-draft",
        "btn-st-now",
        "btn-st-queue",
        "btn-st-custom-toggle",
        "modal-slots",
        "modal-watchlists",
        "modal-acct-env",
        "acct-proxy-in",
        "acct-tz-picker",
        "acct-tier-seg",
        "modal-checkin",
        "btn-checkin-issue",
        "pulse-max-steps",
        "mem-rules-counter",
        "turbo-toggle-btn",
        "mem-turbo-switch",
    )
    for dom_id in required_ids:
        assert f'id="{dom_id}"' in html, f"Missing required DOM element #{dom_id}"

    for marker in (
        "排期与草稿",
        "线索与战报",
        "账号与巡航",
        "记忆与门禁",
        "一键移至溯源首评",
        "直连机房 IP 访问高风控站点",
        "早间连扫保活",
        "按此钩子裂变",
        "立即验活",
        "调至 28 步",
        "立即试跑一轮",
        'maxlength="16000"',
        "16,000",
        'id="pulse-max-steps" class="input num" type="number" min="8" max="60" value="28"',
        "xWeightedLen",
        "char-ring",
        "M13 2 3 14h7l-1 8 10-12h-7l1-8Z",
        "自审通过 · 已自动执行",
        "自审拦截 · 已退回重拟",
        "存入排期",
    ):
        assert marker in html, f"Missing expected v1.6 marker: {marker!r}"


def test_v16_frozen_rest_sse_contract_and_mobile_responsive_css() -> None:
    html = _html()
    for endpoint in (
        "/api/v1/workspace/publish/preflight",
        "/api/v1/workspace/publish/slots",
        "/api/v1/workspace/publish/groups",
        "/api/v1/workspace/media",
        "/api/v1/workspace/leads",
        "/api/v1/workspace/watchlists",
        "/api/v1/workspace/pulses/runs",
        "/api/v1/workspace/telemetry",
        "/api/v1/workspace/checkin/batch",
        "/api/v1/workspace/stage/attach",
        "/api/v1/workspace/events",
        "/api/v1/workspace/tasks/",
        "/config",
    ):
        assert endpoint in html, f"Missing frozen API endpoint {endpoint!r}"

    for sse_ev in ("publish_updated", "leads_updated", "pulse_run_updated", "telemetry_updated"):
        assert sse_ev in html, f"Missing SSE event handler {sse_ev!r}"

    for css_rule in (
        "@media (max-width: 600px)",
        "@media (max-width: 640px)",
        "@container ops (max-width: 650px)",
        ".week-strip-mobile",
        "overflow-x: hidden;",
        "env(safe-area-inset-bottom)",
        ".kpi-strip { grid-template-columns: 1fr 1fr;",
        "height: 100dvh;",
    ):
        assert css_rule in html, f"Missing responsive mobile CSS rule: {css_rule!r}"


def test_v16_rendered_script_passes_node_syntax_check(tmp_path: Path) -> None:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available in PATH")
    html = _html()
    m = re.search(r"<script>(.*)</script>", html, re.S)
    assert m is not None
    js_file = tmp_path / "workspace_ui_bundle.js"
    js_file.write_text(m.group(1), encoding="utf-8")
    proc = subprocess.run([node, "--check", str(js_file)], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, f"JS syntax check failed:\n{proc.stderr}"


def test_v16_round2_inquisitor_polish_regressions() -> None:
    html = _html()
    for marker in (
        ".pulse-row .pulse-main {",
        "@container ops (max-width: 620px)",
        "PENDING_LEAD_STAGES = new Set(['new', 'captured', 'reply_drafted', 'drafted'])",
        "n.node_kind === 'delayed_self_reply' || n.node_kind === 'self_reply'",
        "function fmtHandle(",
        "proxy_timeout_or_login_wall: '代理超时或触发登录验证'",
        "hourly_rate_cap_reached: '已达单小时安全频控上限'",
        "await_ready_timeout: '页面加载等待超时'",
        "partial: { label: '部分完成', cls: 'warn' }",
        "live: { l: '已存活', c: 'ok' }",
        "high_intent_question: '高意向提问'",
        "function renderQrSvg(",
        "class=\"checkin-qr-box hidden\"",
        "@media (max-width: 760px), (pointer: coarse)",
        ".kb-hint",
        "data-acct-bump-pulse=",
        "html[data-theme=\"dark\"] textarea, html[data-theme=\"dark\"] input { color-scheme: dark; }",
        "#mem-rules { min-height: 220px; }",
        "#mem-voice { min-height: 110px; }",
        "window.innerWidth <= 980 || S.splitOpen",
        "主帖发出后自动跟评 · 续跑不重发",
        "重新签发",
        "已复制",
        "egressRiskMsg(",
    ):
        assert marker in html, f"Missing Round 2 fix marker: {marker!r}"
    # Verify stale template jargon and helper prose were removed
    assert "{{root.release_url}}" not in html
    assert "默认单轮上限 28 步，自动适配账号区域时区。" not in html


def test_v16_round3_inquisitor_polish_regressions() -> None:
    html = _html()
    for marker in (
        "function sanitizeMediaForPayload(",
        "studioMediaPreviews",
        "grid-template-columns: 88px minmax(112px, 1fr) 72px 28px;",
        ".slot-row-item .cp-compact .cp-trigger {",
        ".q-edit-icon { display: none !important; }",
        "S.railOpen = false;\n      syncRailState();",
        "touched: false,",
        "if (!st.touched && /正文与媒体不能同时为空|不能为空|empty/i.test(msg)) return;",
        ".studio-ta {",
        "resize: none;",
        '忽略<span class="kb-hint"> (E)</span>',
        '稍后<span class="kb-hint"> (H)</span>',
        "min-height: 112px;",
        "WL_TIER_LABELS",
        "tier1_vip: 'Tier-1 核心快狙'",
        "function normalizeWarmupTier(",
        "k === 'growing' || k === 'warming'",
        "function wordTrunc(",
        "wordTrunc(nodes[0].content_text, 48)",
    ):
        assert marker in html, f"Missing Round 3 fix marker: {marker!r}"
    # Ensure `local_preview` is NEVER attached to node objects inside `buildStudioNodesPayload`
    assert "local_preview:" not in html

