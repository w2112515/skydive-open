"""Precision industrial operations UI for `/rescue/<token>` and `/console`.

Craft & Web Platform Compliance:
- Tone: Precision Instrument Workbench (cool slate neutral hierarchy, <6% cobalt/amber semantic accents,
  zero purple-neon AI gradients, zero nested-card clutter, zero emoji icons, 1.5px geometric SVGs).
- `dark-mode`: `<meta name="color-scheme" content="light dark">` + `:root { color-scheme: light dark; }`
  with `@media (prefers-color-scheme: dark)` fallback tokens AND `@supports (color: light-dark(...))`.
- `dialog`: Native `<dialog>` opened via `showModal()` (zero redundant `role="dialog"` / `aria-modal`),
  `autofocus` on safe Keep/Stay action, `overscroll-behavior: contain` on `dialog:modal` & `::backdrop`,
  and `dialog.returnValue` reset to `''` on `close`.
- `responsive-table`: Semantic `<table>` inside `tabindex="0" role="region"` `.table-wrapper` with
  `container-type: inline-size`, sticky headers, and `@container (width < 600px)` stacked mobile cards.
- Numerics: `font-variant-numeric: tabular-nums` right-aligned across all counters, tokens, and timers.
"""
from __future__ import annotations

import html
import json
from typing import Any

_SHARED_CSS = """
:root {
  --bg-canvas-light: #f9f8f5;
  --bg-canvas-dark: #0b0b0e;
  --bg-surface-light: #ffffff;
  --bg-surface-dark: #131317;
  --bg-elevated-light: #f2f1ec;
  --bg-elevated-dark: #1a1a20;
  --border-subtle-light: #e5e3dd;
  --border-subtle-dark: #25252d;
  --border-strong-light: #7c7c85;
  --border-strong-dark: #6f6f7a;
  --text-primary-light: #121215;
  --text-primary-dark: #f4f4f7;
  --text-muted-light: #5a5a62;
  --text-muted-dark: #9c9ca6;
  --accent-light: #121215;
  --accent-dark: #f4f4f7;
  --accent-fg-light: #f9f8f5;
  --accent-fg-dark: #0b0b0e;
  --ok-bg-light: #e7f4ec;
  --ok-bg-dark: #10261b;
  --ok-fg-light: #146c3a;
  --ok-fg-dark: #5dd48f;
  --warn-bg-light: #fbf1df;
  --warn-bg-dark: #291e0e;
  --warn-fg-light: #935306;
  --warn-fg-dark: #f0b454;
  --err-bg-light: #fbeaea;
  --err-bg-dark: #2c1316;
  --err-fg-light: #a61e26;
  --err-fg-dark: #f57a82;

  --bg-canvas: var(--bg-canvas-light);
  --bg-surface: var(--bg-surface-light);
  --bg-elevated: var(--bg-elevated-light);
  --border-subtle: var(--border-subtle-light);
  --border-strong: var(--border-strong-light);
  --text-primary: var(--text-primary-light);
  --text-muted: var(--text-muted-light);
  --accent: var(--accent-light);
  --accent-fg: var(--accent-fg-light);
  --ok-bg: var(--ok-bg-light);
  --ok-fg: var(--ok-fg-light);
  --warn-bg: var(--warn-bg-light);
  --warn-fg: var(--warn-fg-light);
  --err-bg: var(--err-bg-light);
  --err-fg: var(--err-fg-light);

  color-scheme: light dark;
  accent-color: var(--accent);
}

@media (prefers-color-scheme: dark) {
  :root {
    --bg-canvas: var(--bg-canvas-dark);
    --bg-surface: var(--bg-surface-dark);
    --bg-elevated: var(--bg-elevated-dark);
    --border-subtle: var(--border-subtle-dark);
    --border-strong: var(--border-strong-dark);
    --text-primary: var(--text-primary-dark);
    --text-muted: var(--text-muted-dark);
    --accent: var(--accent-dark);
    --accent-fg: var(--accent-fg-dark);
    --ok-bg: var(--ok-bg-dark);
    --ok-fg: var(--ok-fg-dark);
    --warn-bg: var(--warn-bg-dark);
    --warn-fg: var(--warn-fg-dark);
    --err-bg: var(--err-bg-dark);
    --err-fg: var(--err-fg-dark);
  }
}

@supports (color: light-dark(white, black)) {
  :root {
    --bg-canvas: light-dark(var(--bg-canvas-light), var(--bg-canvas-dark));
    --bg-surface: light-dark(var(--bg-surface-light), var(--bg-surface-dark));
    --bg-elevated: light-dark(var(--bg-elevated-light), var(--bg-elevated-dark));
    --border-subtle: light-dark(var(--border-subtle-light), var(--border-subtle-dark));
    --border-strong: light-dark(var(--border-strong-light), var(--border-strong-dark));
    --text-primary: light-dark(var(--text-primary-light), var(--text-primary-dark));
    --text-muted: light-dark(var(--text-muted-light), var(--text-muted-dark));
    --accent: light-dark(var(--accent-light), var(--accent-dark));
    --accent-fg: light-dark(var(--accent-fg-light), var(--accent-fg-dark));
    --ok-bg: light-dark(var(--ok-bg-light), var(--ok-bg-dark));
    --ok-fg: light-dark(var(--ok-fg-light), var(--ok-fg-dark));
    --warn-bg: light-dark(var(--warn-bg-light), var(--warn-bg-dark));
    --warn-fg: light-dark(var(--warn-fg-light), var(--warn-fg-dark));
    --err-bg: light-dark(var(--err-bg-light), var(--err-bg-dark));
    --err-fg: light-dark(var(--err-fg-light), var(--err-fg-dark));
  }
}

*, *::before, *::after { box-sizing: border-box; }

body {
  margin: 0;
  background: var(--bg-canvas);
  color: var(--text-primary);
  font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "Inter", "PingFang SC", "Hiragino Sans GB", "Noto Sans CJK SC", "Segoe UI", sans-serif;
  font-size: 14.5px;
  line-height: 1.6;
  -webkit-font-smoothing: antialiased;
}

.back-link {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 32px;
  padding: 0 12px 0 9px;
  border-radius: 999px;
  border: 1px solid var(--border-subtle);
  background: var(--bg-surface);
  color: var(--text-muted);
  font-size: 13px;
  font-weight: 500;
  text-decoration: none;
  white-space: nowrap;
  transition: background 140ms ease, color 140ms ease, border-color 140ms ease;
}
.back-link:hover {
  background: var(--bg-elevated);
  color: var(--text-primary);
  border-color: var(--border-strong);
}

.mono, .num {
  font-family: ui-monospace, "SF Mono", Menlo, Consolas, monospace;
  font-variant-numeric: tabular-nums;
}

.num { text-align: right; }

button, input, select {
  font: inherit;
  color: inherit;
}

.btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  min-height: 44px;
  padding: 0 16px;
  border-radius: 999px;
  border: 1px solid var(--border-strong);
  background: var(--bg-surface);
  color: var(--text-primary);
  font-size: 13.5px;
  font-weight: 500;
  text-decoration: none;
  cursor: pointer;
  white-space: nowrap;
  transition: background 140ms ease, opacity 140ms ease, border-color 140ms ease;
}

.btn-table {
  min-height: 40px;
  padding: 0 14px;
  font-size: 13px;
}

.btn:hover { background: var(--bg-elevated); }
.btn:focus-visible, input:focus-visible, .table-wrapper:focus-visible {
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}

.btn-primary {
  background: var(--accent);
  color: var(--accent-fg);
  border-color: transparent;
}
.btn-primary:hover { filter: brightness(1.07); background: var(--accent); }

.btn-danger {
  background: var(--err-bg);
  color: var(--err-fg);
  border-color: var(--err-fg);
}
.btn-danger:hover { filter: brightness(0.96); background: var(--err-bg); }

.btn:disabled, .btn[aria-disabled="true"] {
  background: var(--bg-elevated);
  color: var(--text-muted);
  border-color: var(--border-subtle);
  cursor: not-allowed;
  opacity: 0.64;
  filter: none;
}
.btn:disabled:hover, .btn[aria-disabled="true"]:hover {
  background: var(--bg-elevated);
  filter: none;
}

.badge {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 2px 9px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 500;
  line-height: 1.5;
  border: 1px solid var(--border-subtle);
  background: var(--bg-elevated);
}
.badge-ok { background: var(--ok-bg); color: var(--ok-fg); border-color: transparent; }
.badge-warn { background: var(--warn-bg); color: var(--warn-fg); border-color: transparent; }
.badge-err { background: var(--err-bg); color: var(--err-fg); border-color: transparent; }

dialog {
  padding: 24px;
  max-width: 440px;
  width: calc(100% - 32px);
  border: 1px solid var(--border-strong);
  border-radius: 18px;
  background: var(--bg-surface);
  color: var(--text-primary);
}
dialog:modal {
  overscroll-behavior: contain;
}
dialog::backdrop {
  background: rgba(8, 12, 18, 0.62);
  overflow: hidden;
  overscroll-behavior: contain;
}
"""


_REASON_LABELS: dict[str, str] = {
    "captcha_or_2fa": "检测到滑块拼图或二次登录验证",
    "captcha_or_login": "检测到登录验证墙或人机校验",
    "risk_action": "检测到敏感操作需人工确认",
    "human_verification_required": "检测到页面安全验证需人工协助",
}

_EXPIRED_STATUS_LABELS: dict[str, str] = {
    "handed_back": "已交还 AI 续跑",
    "cancelled": "人工已终止",
    "expired": "超时已回收",
    "invalid": "链接无效或不存在",
}


def _humanize_reason(raw_reason: str | None) -> str:
    r = (raw_reason or "").strip()
    if not r:
        return "检测到登录二次确认或滑块验证"
    return _REASON_LABELS.get(r.lower(), r)


def _render_status_badge(status: str) -> str:
    st = (status or "queued").lower()
    if st == "done":
        return (
            '<span class="badge badge-ok">'
            '<svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><path d="m3 8.5 3.2 3.2L13 4.8"/></svg>'
            "已完成</span>"
        )
    if st == "running":
        return (
            '<span class="badge badge-warn">'
            '<svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><circle cx="8" cy="8" r="5.2"/><circle cx="8" cy="8" r="2" fill="currentColor" stroke="none"/></svg>'
            "执行中</span>"
        )
    if st == "waiting_rescue":
        return (
            '<span class="badge badge-warn">'
            '<svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><path d="M8 2.2 14.3 13H1.7L8 2.2Z"/><path d="M8 6.4v3.4M8 11.6h.01"/></svg>'
            "待解封</span>"
        )
    if st == "queued":
        return (
            '<span class="badge">'
            '<svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><circle cx="8" cy="8" r="5.5"/><path d="M8 4.8v3.4l2.3 1.4"/></svg>'
            "排队中</span>"
        )
    if st == "awaiting_canary":
        return (
            '<span class="badge">'
            '<svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><path d="M8 2.2 13.4 4.5v3.6c0 3.1-2.2 5.2-5.4 6.1-3.2-.9-5.4-3-5.4-6.1V4.5L8 2.2Z"/></svg>'
            "待先遣跑通</span>"
        )
    if st == "cancelled":
        return (
            '<span class="badge">'
            '<svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><circle cx="8" cy="8" r="5.5"/><path d="m4.4 11.6 7.2-7.2"/></svg>'
            "已终止</span>"
        )
    if st in ("blocked", "denied"):
        label = "策略拒绝" if st == "denied" else "已阻断"
        return (
            '<span class="badge badge-err">'
            '<svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><rect x="2.8" y="2.8" width="10.4" height="10.4" rx="2"/><path d="M5.2 8h5.6"/></svg>'
            f"{label}</span>"
        )
    return (
        '<span class="badge badge-err">'
        '<svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><path d="m4.2 4.2 7.6 7.6M11.8 4.2l-7.6 7.6"/></svg>'
        "已失败</span>"
    )


def _render_campaign_badge(status: str) -> str:
    st = (status or "canary_exploring").lower()
    if st == "completed":
        return (
            '<span class="badge badge-ok">'
            '<svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><path d="m3 8.5 3.2 3.2L13 4.8"/></svg>'
            "全波次完成</span>"
        )
    if st == "canary_exploring":
        return (
            '<span class="badge badge-warn">'
            '<svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><circle cx="8" cy="8" r="5.2"/><path d="M8 5v3l2 1.5"/></svg>'
            "1 号先遣探路</span>"
        )
    if st == "wave_running":
        return (
            '<span class="badge badge-warn">'
            '<svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><path d="M2.5 8h3l2-4.2 2.4 8.4 1.8-4.2h1.8"/></svg>'
            "错峰波次执行</span>"
        )
    if st == "partial":
        return (
            '<span class="badge badge-warn">'
            '<svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><circle cx="8" cy="8" r="5.4"/><path d="M8 5.2v3.6M8 11.2h.01"/></svg>'
            "部分完成</span>"
        )
    return (
        '<span class="badge badge-err">'
        '<svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><path d="M8 2.2 14.3 13H1.7L8 2.2Z"/><path d="M8 6.4v3.4M8 11.6h.01"/></svg>'
        "先遣熔断止损</span>"
    )


def render_rescue_html(raw_token: str, info: dict[str, Any] | None) -> str:
    """Render link-preview-safe `/rescue/<token>` workbench."""
    if not info or not info.get("usable"):
        raw_st = str((info or {}).get("status") or "invalid").lower()
        status_label = html.escape(_EXPIRED_STATUS_LABELS.get(raw_st, raw_st))
        return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="light dark">
  <link rel="icon" type="image/svg+xml" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'%3E%3Crect width='24' height='24' rx='6' fill='%23121215'/%3E%3Cpath d='M12 5 6 9.5l6 4.5 6-4.5L12 5Zm-6 9.5 6 4.5 6-4.5' fill='none' stroke='%23f9f8f5' stroke-width='1.7' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E">
  <title>一次性救急会话已结束 · skydive-open</title>
  <style>{_SHARED_CSS}
    .expired-wrap {{ max-width: 520px; margin: 12vh auto; padding: 32px 24px; border: 1px solid var(--border-subtle); border-radius: 8px; background: var(--bg-surface); }}
    h1 {{ margin: 12px 0 8px; font-size: 20px; line-height: 1.35; text-wrap: balance; }}
    p {{ margin: 0; color: var(--text-muted); }}
  </style>
</head>
<body>
  <main class="expired-wrap">
    <span class="badge">
      <svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><circle cx="8" cy="8" r="5.5"/><path d="M5.2 8h5.6"/></svg>
      令牌已结束 · {status_label}
    </span>
    <h1>该一次性救急链接已处理完毕或已过期</h1>
    <p>桌面槽位已安全交还调度器并关闭远程画面通道。如需继续查看任务结果，请返回工作台或使用后台状态查询。</p>
    <p style="margin-top:18px;"><a href="/" class="back-link"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m15 18-6-6 6-6"/></svg>返回工作台</a></p>
  </main>
</body>
</html>"""

    profile = html.escape(str(info.get("profile") or ""))
    reason = html.escape(_humanize_reason(info.get("reason")))
    task_id = int(info.get("task_id") or 0)
    rem_s = int(info.get("remaining_seconds") or 0)
    desk_w = int(info.get("width") or 1366)
    desk_h = int(info.get("height") or 768)

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="light dark">
  <link rel="icon" type="image/svg+xml" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'%3E%3Crect width='24' height='24' rx='6' fill='%23121215'/%3E%3Cpath d='M12 5 6 9.5l6 4.5 6-4.5L12 5Zm-6 9.5 6 4.5 6-4.5' fill='none' stroke='%23f9f8f5' stroke-width='1.7' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E">
  <title>远程解封台 #{task_id} ({profile}) · skydive-open</title>
  <style>{_SHARED_CSS}
    .topbar {{
      display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
      gap: 12px 20px; padding: 12px 20px; background: var(--bg-surface);
      border-bottom: 1px solid var(--border-subtle);
    }}
    .meta-group {{ display: flex; flex-wrap: wrap; align-items: center; gap: 10px 16px; min-width: 0; }}
    .title {{ font-size: 16px; font-weight: 700; margin: 0; }}
    .reason {{ color: var(--text-muted); font-size: 13px; }}
    .actions {{ display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }}
    .timer {{
      padding: 6px 10px; border-radius: 6px; background: var(--bg-elevated);
      border: 1px solid var(--border-subtle); font-size: 13px; font-weight: 600;
    }}
    .stage-wrap {{
      max-width: 1360px; margin: 8px auto 0; padding: 0 16px 6px;
    }}
    .gate-box {{
      max-width: 560px; margin: 8vh auto; padding: 28px 24px;
      background: var(--bg-surface); border: 1px solid var(--border-subtle); border-radius: 8px;
    }}
    .gate-box h2 {{ margin: 12px 0 8px; font-size: 19px; text-wrap: balance; }}
    .gate-box p {{ margin: 0 0 20px; color: var(--text-muted); }}
    .viewport-shell {{
      display: none; flex-direction: column; gap: 10px;
    }}
    .viewport-shell.active {{ display: flex; }}
    .canvas-frame {{
      position: relative; width: auto; max-width: 100%; max-height: calc(100dvh - 210px);
      aspect-ratio: {desk_w} / {desk_h}; margin: 0 auto;
      background: #0b0e13; border: 1px solid var(--border-strong); border-radius: 6px;
      overflow: hidden; touch-action: none; user-select: none;
    }}
    #screen {{
      width: 100%; height: 100%; display: block; object-fit: contain; cursor: crosshair;
    }}
    .input-bar {{
      display: flex; flex-wrap: wrap; gap: 8px; align-items: center;
      padding: 10px 12px; background: var(--bg-surface); border: 1px solid var(--border-subtle); border-radius: 6px;
    }}
    .input-bar input {{
      flex: 1 1 220px; min-height: 40px; padding: 0 12px;
      border: 1px solid var(--border-strong); border-radius: 6px; background: var(--bg-canvas);
    }}
    .status-strip {{
      font-size: 13px; color: var(--text-muted); min-height: 22px;
    }}
    .dialog-actions {{ display: flex; justify-content: flex-end; gap: 10px; margin-top: 20px; }}
  </style>
</head>
<body>
  <header class="topbar">
    <div class="meta-group">
      <span class="badge badge-warn">
        <svg width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><path d="M8 2.2 14.3 13H1.7L8 2.2Z"/><path d="M8 6.4v3.4M8 11.6h.01"/></svg>
        待人工解封
      </span>
      <h1 class="title">任务 <span class="mono">#{task_id}</span> · 身份 <span class="mono">{profile}</span></h1>
      <span class="reason">{reason}</span>
    </div>
    <div class="actions">
      <div class="timer" aria-live="off">保活剩余 <span id="ttl" class="mono">{rem_s}</span>s</div>
      <button type="button" id="btn-resume" class="btn btn-primary" disabled>
        <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.75" aria-hidden="true"><path d="m3 8.5 3.2 3.2L13 4.8"/></svg>
        已完成验证，交还 AI 继续
      </button>
      <button type="button" id="btn-cancel-open" class="btn btn-danger">终止本次任务</button>
    </div>
  </header>

  <main class="stage-wrap">
    <section id="gate" class="gate-box">
      <span class="badge">零空转冰封保护中 · 分辨率 <span class="mono">{desk_w}×{desk_h}</span></span>
      <h2>解冻该桌面并接管鼠标与键盘</h2>
      <p>为防止聊天软件链接预览误消耗一次性令牌，桌面当前处于已安全挂起的低功耗态。点击下方按钮将立即恢复画面，支持鼠标点击、连续平滑拖动验证码滑块与输入短信验证码。</p>
      <button type="button" id="btn-activate" class="btn btn-primary">启动实时远程解封画面</button>
    </section>

    <section id="workbench" class="viewport-shell" aria-label="远程桌面操作区">
      <div class="canvas-frame" id="frame-box">
        <img id="screen" alt="隔离云桌面实时画面" draggable="false">
      </div>
      <div class="input-bar">
        <label for="txt-send" style="color:var(--text-muted);font-size:13px;">发送验证码 / 中文文本：</label>
        <input id="txt-send" type="text" autocomplete="off" placeholder="输入文本或验证码后点发送（支持中文与粘贴）">
        <button type="button" id="btn-send-txt" class="btn">填入焦点框</button>
        <button type="button" data-key="Enter" class="btn">回车 Enter</button>
        <button type="button" data-key="Tab" class="btn">切换 Tab</button>
        <button type="button" data-key="BackSpace" class="btn">退格</button>
      </div>
      <div id="live-msg" class="status-strip" role="status" aria-live="polite">准备就绪：在上方画面直接点击或按住拖动滑块即可操作远程浏览器。</div>
    </section>
  </main>

  <dialog id="confirm-abort" aria-labelledby="abort-title">
    <h2 id="abort-title" style="margin:0 0 8px;font-size:18px;">确认终止任务 #{task_id}？</h2>
    <p style="margin:0;color:var(--text-muted);font-size:14px;">系统将安全保存该账号当前的 Cookie 登录态、销毁沙箱容器释放槽位，并使本条救急链接立即作废。</p>
    <form method="dialog" class="dialog-actions">
      <button value="keep" class="btn" autofocus>继续留在解封台</button>
      <button value="abort" class="btn btn-danger">确认终止并退出</button>
    </form>
  </dialog>

  <script>
  (() => {{
    const TOKEN = {json.dumps(raw_token)};
    const DESK_W = {desk_w};
    const DESK_H = {desk_h};
    let rem = {rem_s};
    let nonce = null;
    let frameTimer = null;
    let frameInFlight = false;
    let trace = [];
    let hoverTrail = [];
    let dragging = false;
    let lastTs = 0;
    let downTs = 0;
    let lastHoverTs = 0;

    const ttlEl = document.getElementById('ttl');
    const msgEl = document.getElementById('live-msg');
    const imgEl = document.getElementById('screen');
    const gateEl = document.getElementById('gate');
    const wbEl = document.getElementById('workbench');
    const btnResume = document.getElementById('btn-resume');
    const abortDialog = document.getElementById('confirm-abort');
    const txtInput = document.getElementById('txt-send');

    const ttlTimer = setInterval(() => {{
      rem = Math.max(0, rem - 1);
      ttlEl.textContent = String(rem);
      if (rem === 0) {{
        clearInterval(ttlTimer);
        if (frameTimer) clearInterval(frameTimer);
        location.reload();
      }}
    }}, 1000);

    function setStatus(txt) {{ msgEl.textContent = txt; }}

    async function pullFrame() {{
      if (!nonce || frameInFlight) return;
      frameInFlight = true;
      try {{
        const r = await fetch(`/api/rescue/${{encodeURIComponent(TOKEN)}}/frame?nonce=${{encodeURIComponent(nonce)}}&t=${{Date.now()}}`);
        if (!r.ok) return;
        const blob = await r.blob();
        const url = URL.createObjectURL(blob);
        const prev = imgEl.dataset.blobUrl;
        imgEl.src = url;
        imgEl.dataset.blobUrl = url;
        if (prev) URL.revokeObjectURL(prev);
      }} catch (_e) {{}}
      finally {{ frameInFlight = false; }}
    }}

    async function sendInput(payload) {{
      if (!nonce) return;
      const r = await fetch(`/api/rescue/${{encodeURIComponent(TOKEN)}}/input`, {{
        method: 'POST',
        headers: {{ 'Content-Type': 'application/json' }},
        body: JSON.stringify({{ nonce, ...payload }}),
      }});
      const data = await r.json().catch(() => ({{}}));
      if (!r.ok) {{
        setStatus('安全策略拦截：' + (data.error || r.statusText));
      }} else {{
        setTimeout(pullFrame, 90);
      }}
    }}

    document.getElementById('btn-activate').addEventListener('click', async () => {{
      setStatus('正在解冻云桌面并建立加密画面流…');
      const r = await fetch(`/api/rescue/${{encodeURIComponent(TOKEN)}}/activate`, {{ method: 'POST' }});
      const data = await r.json().catch(() => ({{}}));
      if (!r.ok || !data.stream_nonce) {{
        setStatus('无法激活会话：' + (data.error || '令牌已失效'));
        return;
      }}
      nonce = data.stream_nonce;
      gateEl.style.display = 'none';
      wbEl.classList.add('active');
      btnResume.disabled = false;
      await pullFrame();
      frameTimer = setInterval(pullFrame, 320);
      setStatus('远程画面已接通：支持直接点击或按住平滑拖动滑块。');
    }});

    function toDeskCoords(e) {{
      const rect = imgEl.getBoundingClientRect();
      const u = Math.max(0, Math.min(1, (e.clientX - rect.left) / Math.max(1, rect.width)));
      const v = Math.max(0, Math.min(1, (e.clientY - rect.top) / Math.max(1, rect.height)));
      return {{ x: Math.round(u * DESK_W), y: Math.round(v * DESK_H) }};
    }}

    imgEl.addEventListener('pointerdown', (e) => {{
      if (!nonce) return;
      e.preventDefault();
      imgEl.setPointerCapture(e.pointerId);
      dragging = true;
      downTs = performance.now();
      if (lastHoverTs > 0 && (downTs - lastHoverTs) > 1200) {{
        hoverTrail = [];
      }}
      lastTs = downTs;
      const p = toDeskCoords(e);
      trace = [{{ x: p.x, y: p.y, dt_ms: 8, ev: 'down' }}];
    }});

    imgEl.addEventListener('pointermove', (e) => {{
      const now = performance.now();
      if (!dragging) {{
        if (!nonce) return;
        const hdt = Math.round(now - lastHoverTs);
        if (lastHoverTs > 0 && hdt < 14) return;
        if (lastHoverTs > 0 && hdt > 1200) hoverTrail = [];
        const hp = toDeskCoords(e);
        hoverTrail.push({{ x: hp.x, y: hp.y, dt_ms: (lastHoverTs > 0 && hdt <= 1200) ? Math.min(800, Math.max(4, hdt)) : 14, ev: 'move' }});
        if (hoverTrail.length > 12) hoverTrail.shift();
        lastHoverTs = now;
        return;
      }}
      const dt = Math.max(4, Math.round(now - lastTs));
      if (dt < 10 && trace.length > 1) return;
      lastTs = now;
      const p = toDeskCoords(e);
      trace.push({{ x: p.x, y: p.y, dt_ms: dt, ev: 'move' }});
    }});

    imgEl.addEventListener('pointerup', async (e) => {{
      if (!dragging) return;
      dragging = false;
      const now = performance.now();
      const p = toDeskCoords(e);
      const dt = Math.max(6, Math.round(now - lastTs));
      const dwellMs = Math.max(10, Math.round(now - downTs));
      const dpr = Number(window.devicePixelRatio || 1);
      const pointerType = String(e.pointerType || 'mouse');
      trace.push({{ x: p.x, y: p.y, dt_ms: dt, ev: 'up' }});
      const moved = Math.hypot(p.x - trace[0].x, p.y - trace[0].y);
      if (moved < 6 && trace.length <= 4) {{
        const tailDt = Math.min(800, Math.max(8, Math.round(downTs - (lastHoverTs || downTs)) + dwellMs));
        const approach = hoverTrail.length > 0 ? hoverTrail.concat([{{ x: p.x, y: p.y, dt_ms: tailDt, ev: 'up' }}]).slice(-12) : [];
        hoverTrail = [];
        lastHoverTs = 0;
        setStatus(`已点击坐标 (${{p.x}}, ${{p.y}})`);
        await sendInput({{ kind: 'click', x: p.x, y: p.y, dwell_ms: dwellMs, dpr, pointer_type: pointerType, approach }});
      }} else {{
        hoverTrail = [];
        lastHoverTs = 0;
        setStatus(`已平滑回放滑块轨迹 (${{trace.length}} 采样点)`);
        await sendInput({{ kind: 'trace', points: trace, dwell_ms: dwellMs, dpr, pointer_type: pointerType }});
      }}
      trace = [];
    }});

    imgEl.addEventListener('wheel', (e) => {{
      if (!nonce) return;
      e.preventDefault();
      const p = toDeskCoords(e);
      sendInput({{ kind: 'scroll', dy: e.deltaY, x: p.x, y: p.y, dpr: Number(window.devicePixelRatio || 1) }});
    }}, {{ passive: false }});

    async function submitTextInput() {{
      if (!txtInput.value) return;
      const val = txtInput.value;
      txtInput.value = '';
      await sendInput({{ kind: 'text', text: val }});
      setStatus('已注入文本输入');
    }}

    document.getElementById('btn-send-txt').addEventListener('click', submitTextInput);
    txtInput.addEventListener('keydown', (e) => {{
      if (e.key === 'Enter' && !e.isComposing) {{
        e.preventDefault();
        submitTextInput();
      }}
    }});

    for (const btn of document.querySelectorAll('[data-key]')) {{
      btn.addEventListener('click', () => sendInput({{ kind: 'key', key: btn.dataset.key }}));
    }}

    btnResume.addEventListener('click', async () => {{
      btnResume.disabled = true;
      if (frameTimer) clearInterval(frameTimer);
      await fetch(`/api/rescue/${{encodeURIComponent(TOKEN)}}/complete`, {{
        method: 'POST',
        headers: {{ 'Content-Type': 'application/json' }},
        body: JSON.stringify({{ action: 'resume' }}),
      }});
      location.reload();
    }});

    document.getElementById('btn-cancel-open').addEventListener('click', () => abortDialog.showModal());
    abortDialog.addEventListener('close', async () => {{
      const choice = abortDialog.returnValue;
      abortDialog.returnValue = '';
      if (choice === 'abort') {{
        if (frameTimer) clearInterval(frameTimer);
        await fetch(`/api/rescue/${{encodeURIComponent(TOKEN)}}/complete`, {{
          method: 'POST',
          headers: {{ 'Content-Type': 'application/json' }},
          body: JSON.stringify({{ action: 'cancel' }}),
        }});
        location.reload();
      }}
    }});
  }})();
  </script>
</body>
</html>"""


def _display_profile_name(raw_name: Any) -> str:
    n = str(raw_name or "").strip()
    if not n or n == "ws-default" or n.startswith("_ws_"):
        return "默认浏览器"
    return n


def render_console_html(snapshot: dict[str, Any]) -> str:
    """Render single-page operator & tenant telemetry workbench (`/console`)."""
    slots = snapshot.get("slots") or {}
    usage = snapshot.get("usage") or {}
    profiles = snapshot.get("profiles") or []
    tasks = snapshot.get("tasks") or []
    campaigns = snapshot.get("campaigns") or []
    playbooks = snapshot.get("playbooks") or []
    mailboxes = snapshot.get("mailboxes") or []
    raw_tid = str(snapshot.get("tenant_id") or "default")
    tenant_id = html.escape(raw_tid)
    workspace_badge = "默认工作区" if raw_tid == "default" else f"租户 {tenant_id}"

    leased_set = {str(x) for x in (slots.get("leased_profiles") or [])}
    active_cnt = int(slots.get("active_slots") or 0)
    has_running_task = any(str(t.get("status") or "").lower() == "running" for t in tasks)
    slot_sub = " · 在线预览" if (active_cnt > 0 and not has_running_task) else ""
    dormant_cnt = max(
        0,
        sum(
            1
            for p in profiles
            if str(p.get("name") or "") not in leased_set
            and not str(p.get("name") or "").startswith(("_ws_", "ws-default"))
        ),
    )

    in_tok = int(usage.get("ds_in_tok") or 0)
    cache_tok = int(usage.get("ds_cache_tok") or 0)
    cache_pct = f"{(cache_tok / in_tok * 100.0):.1f}%" if in_tok > 0 else "—"
    hib_slots = int(slots.get("hibernated_rescue_slots") or 0)

    camp_rows = []
    for c in campaigns[:12]:
        cnts = c.get("counts") or {}
        total_t = int(c.get("total_targets") or 0)
        done_t = int(cnts.get("done") or 0)
        wait_c = int(cnts.get("awaiting_canary") or 0)
        run_t = int(cnts.get("running") or 0) + int(cnts.get("queued") or 0)
        canc_t = int(cnts.get("cancelled") or 0)
        pb_tag = "SOP + 视觉剧本已固化" if c.get("playbook_compiled") else "等 1 号真跑后提炼"
        stagger_txt = f'{int(round(float(c.get("stagger_min_s") or 0)))}–{int(round(float(c.get("stagger_max_s") or 0)))}s'
        suffix = (
            f" (待放行 {wait_c})" if wait_c > 0
            else (f" (在途 {run_t})" if run_t > 0 else (f" (已止损 {canc_t})" if canc_t > 0 else ""))
        )
        prog_note = f"{done_t} / {total_t}{suffix}"
        camp_rows.append(
            f"<tr>"
            f'<th scope="row" class="mono">C#{int(c["id"])} · {html.escape(str(c.get("name") or "")[:36])}</th>'
            f'<td>{_render_campaign_badge(str(c.get("status") or ""))}</td>'
            f'<td class="mono">{html.escape(str(c.get("site") or "generic"))} · {html.escape(str(c.get("viewport_bucket") or "any"))}</td>'
            f'<td>{html.escape(pb_tag)}</td>'
            f'<td class="num mono">{html.escape(stagger_txt)}</td>'
            f'<td class="num mono">{html.escape(prog_note)}</td>'
            f"</tr>"
        )
    if not camp_rows:
        camp_rows.append(
            '<tr><th scope="row">暂无战役</th>'
            '<td colspan="5" class="reason">支持从工作台或外部助手下发多账号错峰任务。</td></tr>'
        )

    task_rows = []
    for t in tasks[:25]:
        st = str(t.get("status") or "queued").lower()
        rescue_link = t.get("rescue_url")
        if rescue_link and st == "waiting_rescue":
            act_cell = f'<a href="{html.escape(rescue_link)}" class="btn btn-primary btn-table">打开一次性解封页</a>'
        elif st == "running":
            act_cell = '<span class="reason">后台自动执行中</span>'
        elif st == "queued":
            act_cell = '<span class="reason">等待空闲槽位 / 错峰发车点</span>'
        elif st == "awaiting_canary":
            act_cell = '<span class="reason">零槽位待命 · 等 1 号固化攻略</span>'
        elif st == "done":
            act_cell = '<span class="reason">已核验归档 · 无需接管</span>'
        elif st == "cancelled":
            act_cell = '<span class="reason">人工已终止</span>'
        else:
            act_cell = '<span class="reason">已停止 · 无需接管</span>'
        task_rows.append(
            f"<tr>"
            f'<th scope="row" class="mono">#{int(t["id"])} · {html.escape(_display_profile_name(t.get("profile")))}</th>'
            f"<td>{_render_status_badge(st)}</td>"
            f'<td>{html.escape(str(t.get("site") or "—"))}</td>'
            f'<td class="goal-cell" title="{html.escape(str(t.get("goal") or ""))}">{html.escape(str(t.get("goal") or ""))}</td>'
            f'<td class="num mono">{int(t.get("steps_count") or 0)}</td>'
            f"<td>{act_cell}</td>"
            f"</tr>"
        )
    if not task_rows:
        task_rows.append('<tr><th scope="row">暂无任务</th><td colspan="5" class="reason">从工作台发送任务后将在此实时显示。</td></tr>')

    _ENG_MAP = {"camoufox": "Camoufox", "chromium": "Chromium", "firefox": "Firefox", "chrome": "Chrome"}
    _OS_MAP = {"macos": "macOS", "windows": "Windows", "linux": "Linux"}
    prof_rows = []
    for p in profiles[:30]:
        win = p.get("window") or [1366, 768]
        eng_raw = str(p.get("browser_engine") or "chromium").strip().lower()
        os_raw = str(p.get("os_fingerprint") or "macos").strip().lower()
        eng_str = f"{_ENG_MAP.get(eng_raw, eng_raw.capitalize())} · {_OS_MAP.get(os_raw, os_raw)}"
        net_str = ("已绑独立代理" if p.get("proxy") else "直连") + (f' · 收码:{p.get("mailbox_ref")}' if p.get("mailbox_ref") else "")
        prof_rows.append(
            f"<tr>"
            f'<th scope="row" class="mono">{html.escape(_display_profile_name(p.get("name")))}</th>'
            f'<td class="mono">{html.escape(eng_str)}</td>'
            f'<td class="mono">{int(win[0])}×{int(win[1])}</td>'
            f'<td class="mono">{html.escape(str(p.get("timezone_id") or "UTC"))}</td>'
            f'<td>{html.escape(net_str)}</td>'
            f'<td class="num mono">{int(p.get("media_files") or 0)} 个文件</td>'
            f"</tr>"
        )
    if not prof_rows:
        prof_rows.append('<tr><th scope="row">暂无账号</th><td colspan="5" class="reason">在工作台的「账号空间」连接托管账号后将在此显示（休眠占 0 MB 内存）。</td></tr>')

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="color-scheme" content="light dark">
  <link rel="icon" type="image/svg+xml" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'%3E%3Crect width='24' height='24' rx='6' fill='%23121215'/%3E%3Cpath d='M12 5 6 9.5l6 4.5 6-4.5L12 5Zm-6 9.5 6 4.5 6-4.5' fill='none' stroke='%23f9f8f5' stroke-width='1.7' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E">
  <title>Skydive 运行概览 · {workspace_badge}</title>
  <style>{_SHARED_CSS}
    .shell {{ max-width: 1320px; margin: 0 auto; padding: 24px 20px 56px; }}
    .hdr {{
      display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
      gap: 12px; padding-bottom: 16px; border-bottom: 1px solid var(--border-subtle);
    }}
    html[data-theme="light"] {{
      --bg-canvas: var(--bg-canvas-light); --bg-surface: var(--bg-surface-light); --bg-elevated: var(--bg-elevated-light);
      --border-subtle: var(--border-subtle-light); --border-strong: var(--border-strong-light);
      --text-primary: var(--text-primary-light); --text-muted: var(--text-muted-light);
      --accent: var(--accent-light); --accent-fg: var(--accent-fg-light);
      --ok-bg: var(--ok-bg-light); --ok-fg: var(--ok-fg-light);
      --warn-bg: var(--warn-bg-light); --warn-fg: var(--warn-fg-light);
      --err-bg: var(--err-bg-light); --err-fg: var(--err-fg-light);
      color-scheme: light;
    }}
    html[data-theme="dark"] {{
      --bg-canvas: var(--bg-canvas-dark); --bg-surface: var(--bg-surface-dark); --bg-elevated: var(--bg-elevated-dark);
      --border-subtle: var(--border-subtle-dark); --border-strong: var(--border-strong-dark);
      --text-primary: var(--text-primary-dark); --text-muted: var(--text-muted-dark);
      --accent: var(--accent-dark); --accent-fg: var(--accent-fg-dark);
      --ok-bg: var(--ok-bg-dark); --ok-fg: var(--ok-fg-dark);
      --warn-bg: var(--warn-bg-dark); --warn-fg: var(--warn-fg-dark);
      --err-bg: var(--err-bg-dark); --err-fg: var(--err-fg-dark);
      color-scheme: dark;
    }}
    .hdr h1 {{ margin: 0; font-size: 20px; letter-spacing: -0.01em; }}
    .strip {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(156px, 1fr));
      gap: 16px 24px;
      padding: 16px 0;
      border-bottom: 1px solid var(--border-subtle);
      margin-bottom: 28px;
    }}
    .metric {{ display: flex; flex-direction: column; gap: 2px; }}
    .metric-label {{ font-size: 12px; color: var(--text-muted); }}
    .metric-val {{ font-size: 20px; font-weight: 700; }}
    section {{ margin-bottom: 32px; }}
    h2 {{ font-size: 16px; margin: 0 0 12px; }}

    .table-wrapper {{
      overflow: auto;
      max-inline-size: 100%;
      max-block-size: min(460px, 72vh);
      container-type: inline-size;
      border: 1px solid var(--border-subtle);
      border-radius: 14px;
      background: var(--bg-surface);
    }}
    table {{
      width: 100%;
      border-collapse: separate;
      border-spacing: 0;
      font-size: 13.5px;
    }}
    caption {{
      position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0);
    }}
    thead {{
      position: sticky;
      inset-block-start: 0;
      z-index: 2;
      background: var(--bg-elevated);
    }}
    th, td {{
      padding: 10px 14px;
      text-align: left;
      border-bottom: 1px solid var(--border-subtle);
    }}
    th {{
      white-space: nowrap;
    }}
    .goal-cell {{
      max-width: 340px;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }}
    tbody th {{
      position: sticky;
      inset-inline-start: 0;
      z-index: 1;
      background: var(--bg-surface);
      font-weight: 600;
    }}
    @container (width < 720px) {{
      table, thead, tbody, tr, th, td {{ display: block; }}
      thead {{ display: none; }}
      tr {{ border-bottom: 2px solid var(--border-strong); padding-bottom: 6px; }}
      tbody th {{
        position: sticky; inset-block-start: 0; z-index: 2;
        background: var(--bg-elevated);
        white-space: normal;
      }}
      td {{ border-bottom: none; padding: 6px 14px; text-align: left !important; }}
      .goal-cell {{
        max-width: none;
        overflow: visible;
        text-overflow: clip;
        white-space: normal;
        overflow-wrap: anywhere;
      }}
      .camp-tbl {{ --c2: "战役阶段"; --c3: "站点与分桶"; --c4: "双层攻略"; --c5: "错峰间隔"; --c6: "核验进度"; }}
      .camp-tbl td:nth-child(2)::before {{ content: var(--c2) "："; color: var(--text-muted); }}
      .camp-tbl td:nth-child(3)::before {{ content: var(--c3) "："; color: var(--text-muted); }}
      .camp-tbl td:nth-child(4)::before {{ content: var(--c4) "："; color: var(--text-muted); }}
      .camp-tbl td:nth-child(5)::before {{ content: var(--c5) "："; color: var(--text-muted); }}
      .camp-tbl td:nth-child(6)::before {{ content: var(--c6) "："; color: var(--text-muted); }}
      .tasks-tbl {{ --l2: "状态"; --l3: "目标站"; --l4: "任务目标"; --l5: "已走步数"; --l6: "接管动作"; }}
      .tasks-tbl td:nth-child(2)::before {{ content: var(--l2) "："; color: var(--text-muted); }}
      .tasks-tbl td:nth-child(3)::before {{ content: var(--l3) "："; color: var(--text-muted); }}
      .tasks-tbl td:nth-child(4)::before {{ content: var(--l4) "："; color: var(--text-muted); }}
      .tasks-tbl td:nth-child(5)::before {{ content: var(--l5) "："; color: var(--text-muted); }}
      .tasks-tbl td:nth-child(6)::before {{ content: var(--l6) "："; color: var(--text-muted); }}
      .prof-tbl {{ --p2: "内核"; --p3: "固化视口"; --p4: "对齐时区"; --p5: "网络出口"; --p6: "暂存媒体"; }}
      .prof-tbl td:nth-child(2)::before {{ content: var(--p2) "："; color: var(--text-muted); }}
      .prof-tbl td:nth-child(3)::before {{ content: var(--p3) "："; color: var(--text-muted); }}
      .prof-tbl td:nth-child(4)::before {{ content: var(--p4) "："; color: var(--text-muted); }}
      .prof-tbl td:nth-child(5)::before {{ content: var(--p5) "："; color: var(--text-muted); }}
      .prof-tbl td:nth-child(6)::before {{ content: var(--p6) "："; color: var(--text-muted); }}
    }}
  </style>
  <script>try{{const t=localStorage.getItem('sky_muse_theme');if(t==='dark'||t==='light')document.documentElement.setAttribute('data-theme',t);}}catch(_e){{}}</script>
</head>
<body>
  <div class="shell">
    <header class="hdr">
      <div style="display:flex;flex-wrap:wrap;align-items:center;gap:12px;">
        <a href="/" class="back-link">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m15 18-6-6 6-6"/></svg>
          返回工作台
        </a>
        <h1>Skydive 运行概览 <span class="badge">{workspace_badge}</span></h1>
      </div>
      <div style="display:flex;flex-wrap:wrap;align-items:center;gap:10px;">
        <span class="reason" style="font-size:12.5px;color:var(--text-muted);">隔离云浏览器 · 已学技巧 <span class="mono">{len(playbooks)}</span> · 验证码邮箱 <span class="mono">{len(mailboxes)}</span></span>
        <a href="/canvas" class="back-link">无限画布</a>
        <button type="button" id="con-theme-btn" onclick="toggleConsoleTheme()" class="back-link" style="padding:0;width:32px;justify-content:center;cursor:pointer;" title="切换外观" aria-label="切换外观">
          <svg id="con-theme-ico" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>
        </button>
      </div>
    </header>

    <div class="strip" role="region" aria-label="关键运行与成本读数">
      <div class="metric">
        <span class="metric-label">活跃计算槽位</span>
        <span class="metric-val mono">{active_cnt} / {int(slots.get("max_active_slots") or 2)}<span style="font-size:12px;font-weight:400;color:var(--text-muted);">{slot_sub}</span></span>
      </div>
      <div class="metric">
        <span class="metric-label">待恢复会话</span>
        <span class="metric-val mono">{int(slots.get("frozen_rescue_slots") or 0)} / {int(slots.get("max_frozen_rescue_slots") or 8)}{f" (休眠 {hib_slots})" if hib_slots else ""}</span>
      </div>
      <div class="metric">
        <span class="metric-label">休眠保权账号</span>
        <span class="metric-val mono">{dormant_cnt}</span>
      </div>
      <div class="metric">
        <span class="metric-label">本地快步复用</span>
        <span class="metric-val mono">{int(usage.get("reflex_steps") or 0)}</span>
      </div>
      <div class="metric">
        <span class="metric-label">上下文缓存命中</span>
        <span class="metric-val mono">{cache_pct}</span>
      </div>
      <div class="metric">
        <span class="metric-label">累计活跃桌面时长</span>
        <span class="metric-val mono">{float(usage.get("desktop_seconds") or 0.0):.1f}s</span>
      </div>
    </div>

    <section>
      <h2>批量任务编排</h2>
      <div tabindex="0" role="region" aria-labelledby="cap-camps" class="table-wrapper">
        <table class="camp-tbl">
          <caption id="cap-camps">客户专属总管战役波次与先遣双层攻略进度</caption>
          <thead>
            <tr>
              <th scope="col">战役编号与名称</th>
              <th scope="col">阶段</th>
              <th scope="col">站点与分辨率</th>
              <th scope="col">技巧状态</th>
              <th scope="col" class="num">错峰间隔</th>
              <th scope="col" class="num">完成进度</th>
            </tr>
          </thead>
          <tbody>{"".join(camp_rows)}</tbody>
        </table>
      </div>
    </section>

    <section>
      <h2>队列与运行任务（需要人工解封时右侧直接生成一次性链接）</h2>
      <div tabindex="0" role="region" aria-labelledby="cap-tasks" class="table-wrapper">
        <table class="tasks-tbl">
          <caption id="cap-tasks">当前租户任务状态与一次性救急入口</caption>
          <thead>
            <tr>
              <th scope="col">任务与身份</th>
              <th scope="col">状态</th>
              <th scope="col">站点</th>
              <th scope="col">委托目标</th>
              <th scope="col" class="num">步数</th>
              <th scope="col">人工兜底</th>
            </tr>
          </thead>
          <tbody>{"".join(task_rows)}</tbody>
        </table>
      </div>
    </section>

    <section>
      <h2>已连接浏览器环境</h2>
      <div tabindex="0" role="region" aria-labelledby="cap-profs" class="table-wrapper">
        <table class="prof-tbl">
          <caption id="cap-profs">隔离浏览器身份与媒体暂存盘列表</caption>
          <thead>
            <tr>
              <th scope="col">身份标识</th>
              <th scope="col">浏览器内核</th>
              <th scope="col">固化屏幕尺寸</th>
              <th scope="col">出口对齐时区</th>
              <th scope="col">代理绑定</th>
              <th scope="col" class="num">专属媒体盘</th>
            </tr>
          </thead>
          <tbody>{"".join(prof_rows)}</tbody>
        </table>
      </div>
    </section>
  </div>
  <script>
    function syncConThemeIco(eff) {{
      const ico = document.getElementById('con-theme-ico');
      if (!ico) return;
      ico.innerHTML = eff === 'dark'
        ? '<path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8Z"/>'
        : '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>';
    }}
    function toggleConsoleTheme() {{
      const root = document.documentElement;
      const cur = root.getAttribute('data-theme') || (window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
      const next = cur === 'dark' ? 'light' : 'dark';
      root.setAttribute('data-theme', next);
      try {{ localStorage.setItem('sky_muse_theme', next); }} catch (_e) {{}}
      syncConThemeIco(next);
    }}
    syncConThemeIco(document.documentElement.getAttribute('data-theme') || (window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'));
  </script>
</body>
</html>"""
