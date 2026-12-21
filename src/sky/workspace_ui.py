"""v1.5 Beyond Meta Muse Super-Agent Web Workspace (`/` & `/app`).

Design north star: Apple HI × Meta Muse × Linear × Dia.
- Light (Alabaster `#F9F8F5`) / Dark (Obsidian `#0B0B0E`) with specular hairlines; zero neon gradients.
- Zero emoji icons (100% crisp 1.5px linear SVG), zero native select elements, zero bottom TV-remote bar.
- Whisper collapsible 240px navigation rail with 4 Spaces: 对话, 账号空间, 自动巡航, 记忆与偏好.
- Three-layer editorial stream: compact Activity Capsule (shimmer + zero ms), inline Sentinel Card (0ms receipt),
  clean Prose + structured Deliverable Cards (`kv_card`, `url`, `draft`).
- Draggable 38%/62% split Live Cloud Browser with zero-letterbox studio frame, unified 40px topbar,
  direct hidden physical keyboard & CJK IME proxy, decode-before-swap long-poll, AI pointer halo, and keyframe scrubber.
"""
from __future__ import annotations

import json
from typing import Any


def _safe_json_for_script(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False).replace("</", "<\\/")


def render_workspace_html(initial_state: dict[str, Any] | None = None) -> str:
    """Render the self-contained Beyond Meta Muse Super-Agent Web Workspace."""
    init_js = _safe_json_for_script(initial_state or {"authenticated": False, "gate": {"mode": "owner_only"}})
    return f"""<!doctype html>
<html lang="zh-CN" data-theme="light">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="color-scheme" content="light dark">
<link rel="icon" type="image/svg+xml" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24'%3E%3Crect width='24' height='24' rx='6' fill='%23121215'/%3E%3Cpath d='M12 5 6 9.5l6 4.5 6-4.5L12 5Zm-6 9.5 6 4.5 6-4.5' fill='none' stroke='%23f9f8f5' stroke-width='1.7' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E">
<title>Skydive</title>
<style>
/* ===== Surface Ladder & Design Tokens (Alabaster / Obsidian) ===== */
:root {{
  --bg: #f9f8f5;
  --surface: #ffffff;
  --bg-rail: #f4f3ef;
  --bg-canvas: #f4f3ef;
  --bg-elevated: #ffffff;
  --bg-subtle: #f2f1ec;
  --bg-pill: #eeede7;
  --bg-hover: rgba(18, 18, 21, 0.045);
  --bg-active: rgba(18, 18, 21, 0.06);
  --glass: rgba(249, 248, 245, 0.86);
  --glass-elev: rgba(255, 255, 255, 0.90);
  --hairline: rgba(18, 18, 21, 0.075);
  --hairline-strong: rgba(18, 18, 21, 0.14);
  --specular: inset 0 1px 0 rgba(255, 255, 255, 0.85);
  --ink: #121215;
  --ink-2: #494952;
  --ink-3: #5d5d67;
  --switch-off: #7b7b85;
  --cta-bg: #121215;
  --cta-fg: #f9f8f5;
  --cta-hover: #28282e;
  --ok: #166534;
  --ok-soft: rgba(22, 101, 52, 0.08);
  --ok-ring: rgba(22, 101, 52, 0.55);
  --warn: #92400e;
  --warn-dot: #d97706;
  --warn-soft: rgba(146, 64, 14, 0.08);
  --err: #b91c1c;
  --err-soft: rgba(185, 28, 28, 0.08);
  --shimmer-hi: #121215;
  --shimmer-lo: #767680;
  --shadow-float: 0 0 0 1px rgba(18, 18, 21, 0.06), 0 8px 28px rgba(18, 18, 21, 0.06);
  --shadow-composer: 0 0 0 1px rgba(18, 18, 21, 0.065), 0 2px 6px rgba(18, 18, 21, 0.03), 0 14px 36px rgba(18, 18, 21, 0.055);
  --shadow-card: 0 1px 2px rgba(18, 18, 21, 0.04), 0 8px 24px rgba(18, 18, 21, 0.045);
  --shadow-popover: 0 0 0 1px rgba(18, 18, 21, 0.07), 0 12px 34px rgba(18, 18, 21, 0.10);
  --shadow-stage: 0 1px 3px rgba(18, 18, 21, 0.05), 0 12px 32px rgba(18, 18, 21, 0.07);
  --ease: cubic-bezier(0.16, 1, 0.3, 1);
  --ease-micro: cubic-bezier(0.22, 1, 0.36, 1);
  --split-pct: 38%;
  --rail-w: 240px;
  --font: "Inter", -apple-system, BlinkMacSystemFont, "SF Pro Text", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei UI", "Segoe UI", sans-serif;
  --mono: "Geist Mono", "SF Mono", ui-monospace, "JetBrains Mono", Menlo, Consolas, monospace;
  color-scheme: light;
}}

html[data-theme="dark"] {{
  --bg: #0b0b0e;
  --surface: #131317;
  --bg-rail: #0f0f13;
  --bg-canvas: #0f0f13;
  --bg-elevated: #131317;
  --bg-subtle: #1a1a20;
  --bg-pill: #1a1a20;
  --bg-hover: rgba(255, 255, 255, 0.055);
  --bg-active: rgba(255, 255, 255, 0.07);
  --glass: rgba(15, 15, 19, 0.86);
  --glass-elev: rgba(19, 19, 23, 0.90);
  --hairline: rgba(255, 255, 255, 0.08);
  --hairline-strong: rgba(255, 255, 255, 0.14);
  --specular: inset 0 1px 0 rgba(255, 255, 255, 0.055);
  --ink: #f4f4f7;
  --ink-2: #b4b4be;
  --ink-3: #92929e;
  --switch-off: #71717e;
  --cta-bg: #f4f4f7;
  --cta-fg: #0b0b0e;
  --cta-hover: #e2e2e8;
  --ok: #34d399;
  --ok-soft: rgba(52, 211, 153, 0.11);
  --ok-ring: rgba(52, 211, 153, 0.50);
  --warn: #fbbf24;
  --warn-dot: #f59e0b;
  --warn-soft: rgba(251, 191, 36, 0.10);
  --err: #f87171;
  --err-soft: rgba(248, 113, 113, 0.11);
  --shimmer-hi: #f4f4f7;
  --shimmer-lo: #82828f;
  --shadow-float: 0 0 0 1px rgba(255, 255, 255, 0.09), 0 12px 32px rgba(0, 0, 0, 0.45);
  --shadow-composer: inset 0 1px 0 rgba(255, 255, 255, 0.06), 0 0 0 1px rgba(255, 255, 255, 0.08), 0 16px 40px rgba(0, 0, 0, 0.45);
  --shadow-card: inset 0 1px 0 rgba(255, 255, 255, 0.05), 0 0 0 1px rgba(255, 255, 255, 0.08), 0 10px 28px rgba(0, 0, 0, 0.36);
  --shadow-popover: inset 0 1px 0 rgba(255, 255, 255, 0.06), 0 0 0 1px rgba(255, 255, 255, 0.09), 0 16px 40px rgba(0, 0, 0, 0.58);
  --shadow-stage: inset 0 1px 0 rgba(255, 255, 255, 0.05), 0 0 0 1px rgba(255, 255, 255, 0.08), 0 18px 44px rgba(0, 0, 0, 0.52);
  color-scheme: dark;
}}

html.theme-switching, html.theme-switching * {{ transition: none !important; }}
body.is-resizing {{ user-select: none !important; cursor: col-resize !important; }}
body.is-resizing #conv-pane, body.is-resizing #live-pane {{ transition: none !important; }}

*, *::before, *::after {{ box-sizing: border-box; }}
html, body {{
  margin: 0;
  padding: 0;
  height: 100%;
  background: var(--bg);
  color: var(--ink);
  font-family: var(--font);
  font-size: 14px;
  line-height: 1.6;
  -webkit-font-smoothing: antialiased;
  -moz-osx-font-smoothing: grayscale;
  overflow: hidden;
}}

button, input, textarea {{ font: inherit; color: inherit; }}
button {{ background: none; border: 0; padding: 0; cursor: pointer; }}
a {{ color: inherit; text-decoration: none; }}
button:focus-visible, input:focus-visible, textarea:focus-visible, a:focus-visible {{
  outline: 1.5px solid var(--ink);
  outline-offset: 2px;
}}
.hidden {{ display: none !important; }}
.num {{ font-variant-numeric: tabular-nums; }}
.mono {{ font-family: var(--mono); font-variant-numeric: tabular-nums; }}

svg.ico {{
  width: 15px;
  height: 15px;
  flex-shrink: 0;
  fill: none;
  stroke: currentColor;
  stroke-width: 1.5;
  stroke-linecap: round;
  stroke-linejoin: round;
}}
svg.ico-sm {{ width: 13.5px; height: 13.5px; }}
svg.ico-xs {{ width: 12px; height: 12px; }}

::-webkit-scrollbar {{ width: 5px; height: 5px; }}
::-webkit-scrollbar-track {{ background: transparent; }}
::-webkit-scrollbar-thumb {{ background: rgba(128, 128, 138, 0.22); border-radius: 99px; }}
::-webkit-scrollbar-thumb:hover {{ background: rgba(128, 128, 138, 0.40); }}

/* ===== Shared Controls ===== */
.icon-btn {{
  width: 28px;
  height: 28px;
  border-radius: 8px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  color: var(--ink-2);
  transition: background 140ms ease-out, color 140ms ease-out, transform 120ms ease-out;
}}
.icon-btn:hover {{ background: var(--bg-hover); color: var(--ink); }}
.icon-btn:active {{ transform: scale(0.95); }}
.icon-btn:disabled {{ opacity: 0.34; cursor: not-allowed; }}

.btn {{
  height: 32px;
  padding: 0 12px;
  border-radius: 8px;
  border: 1px solid var(--hairline-strong);
  background: var(--bg-elevated);
  box-shadow: var(--specular);
  color: var(--ink);
  font-size: 12.5px;
  font-weight: 500;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  white-space: nowrap;
  transition: background 140ms ease-out, border-color 140ms ease-out, opacity 140ms ease-out, transform 120ms ease-out;
}}
.btn:hover:not(:disabled) {{ background: var(--bg-subtle); }}
.btn:active:not(:disabled) {{ transform: scale(0.98); }}
.btn:disabled {{ opacity: 0.42; cursor: not-allowed; }}
.btn-ink {{
  background: var(--cta-bg);
  color: var(--cta-fg);
  border-color: transparent;
  box-shadow: none;
}}
.btn-ink:hover:not(:disabled) {{ background: var(--cta-hover); }}
.btn-quiet {{
  border-color: transparent;
  background: transparent;
  box-shadow: none;
  color: var(--ink-2);
}}
.btn-quiet:hover:not(:disabled) {{ background: var(--bg-hover); color: var(--ink); }}
.btn-sm {{ height: 28px; padding: 0 10px; font-size: 12px; border-radius: 8px; }}
.btn-pill {{ border-radius: 9999px; }}
.btn-danger-quiet {{ color: var(--err); border-color: transparent; background: transparent; box-shadow: none; }}
.btn-danger-quiet:hover:not(:disabled) {{ background: var(--err-soft); }}

/* Keycap Hint */
.kbd {{
  font-family: var(--mono);
  font-size: 10.5px;
  line-height: 1;
  padding: 3px 5px;
  border-radius: 5px;
  border: 1px solid var(--hairline);
  background: var(--bg-subtle);
  color: var(--ink-3);
}}

/* Status Dots */
.sdot {{
  width: 6px;
  height: 6px;
  border-radius: 9999px;
  background: var(--ink-3);
  flex-shrink: 0;
  opacity: 0.65;
}}
.sdot.ok {{ background: var(--ok); opacity: 1; }}
.sdot.warn {{ background: var(--warn-dot); opacity: 1; }}
.sdot.err {{ background: var(--err); opacity: 1; }}
.sdot.pulse {{ animation: pulseDot 1.6s ease-in-out infinite; }}
@keyframes pulseDot {{
  0%, 100% {{ opacity: 1; transform: scale(1); }}
  50% {{ opacity: 0.42; transform: scale(0.82); }}
}}

/* iOS Switch Toggle */
.ios-switch {{
  position: relative;
  width: 36px;
  height: 20px;
  border-radius: 9999px;
  background: var(--switch-off);
  transition: background 180ms ease-out;
  flex-shrink: 0;
}}
.ios-switch::after {{
  content: '';
  position: absolute;
  top: 2px;
  left: 2px;
  width: 16px;
  height: 16px;
  border-radius: 9999px;
  background: #ffffff;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.22);
  transition: transform 180ms var(--ease);
}}
.ios-switch[aria-checked="true"] {{ background: var(--cta-bg); }}
.ios-switch[aria-checked="true"]::after {{
  transform: translateX(16px);
  background: var(--cta-fg);
}}

/* ===== Access Gate Screen ===== */
#gate-screen {{
  position: fixed;
  inset: 0;
  z-index: 900;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  background: var(--bg);
}}
.gate-card {{
  width: 100%;
  max-width: 360px;
  padding: 36px 30px 28px;
  border-radius: 16px;
  background: var(--bg-elevated);
  border: 1px solid var(--hairline);
  box-shadow: var(--shadow-float);
  text-align: center;
}}
.gate-mark {{
  width: 36px;
  height: 36px;
  margin: 0 auto 14px;
  border-radius: 10px;
  background: var(--cta-bg);
  color: var(--cta-fg);
  display: flex;
  align-items: center;
  justify-content: center;
}}
.gate-card h1 {{
  margin: 0 0 6px;
  font-size: 20px;
  font-weight: 500;
  letter-spacing: -0.025em;
}}
.gate-sub {{
  margin: 0 0 22px;
  font-size: 13px;
  color: var(--ink-2);
}}
.field-label {{
  display: block;
  text-align: left;
  font-size: 12px;
  font-weight: 500;
  color: var(--ink-2);
  margin: 0 0 6px;
}}
.input {{
  width: 100%;
  height: 36px;
  padding: 0 11px;
  border-radius: 8px;
  border: 1px solid var(--hairline-strong);
  background: var(--bg-subtle);
  font-size: 13px;
  color: var(--ink);
  transition: border-color 140ms ease-out, background 140ms ease-out;
}}
.input:focus {{
  outline: none;
  border-color: var(--ink);
  background: var(--bg-elevated);
}}
textarea.input, #mem-voice, #mem-rules {{
  height: auto;
  min-height: 76px;
  padding: 9px 11px;
  line-height: 1.55;
  resize: vertical;
}}
.gate-err {{
  min-height: 18px;
  margin: 8px 0 4px;
  font-size: 12px;
  color: var(--err);
  text-align: left;
}}

/* ===== App Shell: Whisper Rail + Main + Resizable Divider + Live Stage ===== */
#app-shell {{
  height: 100dvh;
  width: 100vw;
  display: flex;
  background: var(--bg);
  position: relative;
  overflow: hidden;
}}

/* Whisper Collapsible Navigation Rail (240px) */
#rail-scrim {{
  position: fixed;
  inset: 0;
  z-index: 590;
  background: rgba(0, 0, 0, 0.24);
  backdrop-filter: blur(2px);
  animation: fadeIn 180ms ease-out;
}}
@keyframes fadeIn {{ from {{ opacity: 0; }} to {{ opacity: 1; }} }}

#nav-rail {{
  flex: 0 0 var(--rail-w);
  width: var(--rail-w);
  height: 100%;
  background: var(--bg-rail);
  border-right: 1px solid var(--hairline);
  display: flex;
  flex-direction: column;
  overflow: hidden;
  z-index: 600;
  transition: width 260ms var(--ease), flex-basis 260ms var(--ease), transform 260ms var(--ease), border-color 220ms ease-out;
}}
#app-shell.rail-collapsed #nav-rail {{
  flex: 0 0 0;
  width: 0;
  border-right-color: transparent;
}}
#app-shell.rail-overlay #nav-rail {{
  position: fixed;
  top: 0;
  left: 0;
  bottom: 0;
  width: var(--rail-w);
  background: var(--glass);
  backdrop-filter: blur(20px);
  border-right: 1px solid var(--hairline-strong);
  box-shadow: var(--shadow-popover);
  transform: translateX(-102%);
}}
#app-shell.rail-overlay.rail-open #nav-rail {{
  transform: translateX(0);
}}

.rail-head {{
  height: 48px;
  flex-shrink: 0;
  padding: 0 10px 0 14px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}}
.brand-link {{
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 13.5px;
  font-weight: 600;
  letter-spacing: -0.02em;
  color: var(--ink);
  white-space: nowrap;
}}
.brand-badge {{
  width: 20px;
  height: 20px;
  border-radius: 6px;
  background: var(--cta-bg);
  color: var(--cta-fg);
  display: inline-flex;
  align-items: center;
  justify-content: center;
}}
.rail-quick-row {{
  margin: 2px 10px 8px;
  display: flex;
  align-items: center;
  gap: 6px;
}}
.rail-new-btn {{
  flex: 1;
  min-width: 0;
  height: 32px;
  padding: 0 10px;
  border-radius: 8px;
  border: 1px solid var(--hairline);
  background: var(--bg-elevated);
  box-shadow: var(--specular);
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: 12.5px;
  font-weight: 500;
  color: var(--ink);
  white-space: nowrap;
  transition: background 140ms ease-out, border-color 140ms ease-out;
}}
.rail-new-btn:hover {{ background: var(--bg-subtle); border-color: var(--hairline-strong); }}
.rail-cmd-btn {{
  height: 32px;
  padding: 0 8px;
  border-radius: 8px;
  border: 1px solid var(--hairline);
  background: var(--bg-elevated);
  box-shadow: var(--specular);
  display: inline-flex;
  align-items: center;
  gap: 5px;
  color: var(--ink-2);
  font-size: 11px;
  white-space: nowrap;
  flex-shrink: 0;
  transition: background 140ms ease-out, border-color 140ms ease-out, color 140ms ease-out;
}}
.rail-cmd-btn:hover {{ background: var(--bg-subtle); border-color: var(--hairline-strong); color: var(--ink); }}

.rail-spaces {{
  padding: 0 8px 8px;
  display: flex;
  flex-direction: column;
  gap: 1px;
  border-bottom: 1px solid var(--hairline);
}}
.space-tab {{
  width: 100%;
  height: 30px;
  padding: 0 9px;
  border-radius: 8px;
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12.5px;
  font-weight: 500;
  color: var(--ink-2);
  white-space: nowrap;
  text-align: left;
  transition: background 140ms ease-out, color 140ms ease-out;
}}
.space-tab:hover {{ background: var(--bg-hover); color: var(--ink); }}
.space-tab.active {{ background: var(--bg-active); color: var(--ink); }}
.space-tab .space-cnt {{
  margin-left: auto;
  font-size: 11px;
  color: var(--ink-3);
  font-variant-numeric: tabular-nums;
}}

.rail-scroll {{
  flex: 1 1 auto;
  overflow-y: auto;
  padding: 10px 8px 12px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}}
.thr-group-lbl {{
  padding: 2px 9px 4px;
  font-size: 11px;
  font-weight: 500;
  color: var(--ink-3);
  letter-spacing: 0.01em;
}}
.thr-row {{
  display: flex;
  align-items: center;
  border-radius: 8px;
  padding-right: 3px;
  min-height: 30px;
  transition: background 120ms ease-out;
}}
.thr-row:hover {{ background: var(--bg-hover); }}
.thr-row.active {{ background: var(--bg-active); }}
.thr-row-main {{
  flex: 1;
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 5px 8px;
  text-align: left;
  font-size: 12.5px;
  color: var(--ink-2);
}}
.thr-row.active .thr-row-main, .thr-row:hover .thr-row-main {{ color: var(--ink); }}
.thr-row-title {{
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  flex: 1;
}}
.thr-rename-in {{
  flex: 1;
  min-width: 0;
  height: 24px;
  margin: 2px 4px;
  padding: 0 7px;
  border-radius: 6px;
  border: 1px solid var(--hairline-strong);
  background: var(--bg-elevated);
  font-size: 12.5px;
  color: var(--ink);
}}
.thr-actions {{
  display: none;
  align-items: center;
  gap: 1px;
  flex-shrink: 0;
}}
.thr-row:hover .thr-actions, .thr-row:focus-within .thr-actions {{ display: flex; }}
.thr-act-btn {{
  width: 22px;
  height: 22px;
  border-radius: 6px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  color: var(--ink-3);
}}
.thr-act-btn:hover {{ background: var(--bg-hover); color: var(--ink); }}
.thr-act-btn.del:hover {{ background: var(--err-soft); color: var(--err); }}
.rail-empty {{
  padding: 6px 9px;
  font-size: 12px;
  color: var(--ink-3);
}}

.rail-foot {{
  flex-shrink: 0;
  border-top: 1px solid var(--hairline);
  padding: 8px 10px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 4px;
}}
.rail-foot-links {{
  display: flex;
  align-items: center;
  gap: 2px;
}}
.rail-foot-link {{
  height: 28px;
  padding: 0 8px;
  border-radius: 7px;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
  color: var(--ink-2);
  white-space: nowrap;
  transition: background 140ms ease-out, color 140ms ease-out;
}}
.rail-foot-link:hover {{ background: var(--bg-hover); color: var(--ink); }}

/* ===== Workspace Main Area (Chat / Spaces + Split Handle + Live Stage) ===== */
#work-area {{
  flex: 1 1 auto;
  min-width: 0;
  height: 100%;
  display: flex;
  position: relative;
  overflow: hidden;
}}

/* Left Conversation / Space Pane */
#conv-pane {{
  flex: 1 1 100%;
  min-width: 0;
  height: 100%;
  display: flex;
  flex-direction: column;
  position: relative;
  background: var(--bg);
  transition: flex-basis 280ms var(--ease), max-width 280ms var(--ease);
}}
#app-shell.split #conv-pane {{
  flex: 0 0 var(--split-pct);
  max-width: var(--split-pct);
  min-width: 340px;
}}

/* Topbar (48px Featherlight Chrome) */
.topbar {{
  height: 48px;
  flex-shrink: 0;
  padding: 0 14px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  z-index: 20;
}}
.tb-left, .tb-right {{
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}}
.tb-title {{
  font-size: 13px;
  font-weight: 500;
  color: var(--ink-2);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 280px;
}}
.reopen-live-btn {{
  height: 28px;
  padding: 0 10px;
  border-radius: 9999px;
  border: 1px solid var(--hairline-strong);
  background: var(--bg-elevated);
  box-shadow: var(--specular);
  font-size: 12px;
  font-weight: 500;
  color: var(--ink-2);
  display: inline-flex;
  align-items: center;
  gap: 6px;
  white-space: nowrap;
  transition: background 140ms ease-out, color 140ms ease-out;
}}
.reopen-live-btn:hover {{ background: var(--bg-subtle); color: var(--ink); }}
.turbo-toggle-pill {{
  height: 28px;
  padding: 0 10px;
  border-radius: 9999px;
  border: 1px solid var(--hairline-strong);
  background: var(--bg-elevated);
  box-shadow: var(--specular);
  font-size: 12px;
  font-weight: 500;
  color: var(--ink-2);
  display: inline-flex;
  align-items: center;
  gap: 6px;
  white-space: nowrap;
  transition: background 150ms ease-out, border-color 150ms ease-out, color 150ms ease-out, transform 120ms ease-out;
}}
.turbo-toggle-pill:hover {{ background: var(--bg-subtle); color: var(--ink); }}
.turbo-toggle-pill:active {{ transform: scale(0.97); }}
.turbo-toggle-pill[aria-pressed="true"], .turbo-toggle-pill.active {{
  background: var(--ok-soft);
  border-color: var(--ok-ring);
  color: var(--ok);
  box-shadow: none;
}}

/* ===== Empty State (Serene Time-Aware Greeting, Zero Subtitle Clutter) ===== */
#conv-pane.is-empty #chat-scroll {{ display: none; }}
#conv-pane.is-empty .empty-hero {{ display: flex; }}
#conv-pane.is-empty #composer-region {{
  margin: auto 0;
  padding-bottom: 10vh;
}}
#conv-pane.is-empty .suggestions {{ display: flex; }}

.empty-hero {{
  display: none;
  flex-direction: column;
  align-items: center;
  text-align: center;
  margin-bottom: 24px;
  padding: 0 24px;
  animation: fadeUp 280ms var(--ease);
}}
.empty-hero h1 {{
  margin: 0;
  font-size: clamp(24px, 2.8vw, 28px);
  font-weight: 500;
  letter-spacing: -0.025em;
  line-height: 1.2;
  color: var(--ink);
}}

/* Conversation Stream */
#chat-scroll {{
  flex: 1 1 auto;
  overflow-y: auto;
  padding: 12px 24px 28px;
  scroll-behavior: smooth;
}}
.chat-col {{
  width: 100%;
  max-width: 660px;
  margin: 0 auto;
  display: flex;
  flex-direction: column;
  gap: 22px;
}}
#app-shell.split .chat-col {{ max-width: 580px; }}

.msg-user {{ display: flex; justify-content: flex-end; }}
.msg-user-bubble {{
  max-width: 82%;
  padding: 9.5px 14px;
  border-radius: 16px 16px 4px 16px;
  background: var(--bg-pill);
  color: var(--ink);
  font-size: 14px;
  line-height: 1.55;
  white-space: pre-wrap;
  word-break: break-word;
}}
.msg-asst {{
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 10px;
  width: 100%;
}}
.msg-enter {{ animation: fadeUp 220ms var(--ease); }}
@keyframes fadeUp {{
  from {{ opacity: 0; transform: translateY(5px); }}
  to {{ opacity: 1; transform: translateY(0); }}
}}

/* ===== Layer 1: Compact Activity Capsule (NEVER stretched full-width, ZERO ms!) ===== */
.activity-wrap {{
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 6px;
  max-width: 100%;
}}
.activity-pill {{
  display: inline-flex;
  align-items: center;
  gap: 7px;
  width: auto;
  max-width: 100%;
  height: 28px;
  padding: 0 10px;
  border-radius: 9999px;
  border: 1px solid var(--hairline);
  background: var(--bg-elevated);
  color: var(--ink-2);
  font-size: 12px;
  font-weight: 500;
  white-space: nowrap;
  transition: background 140ms ease-out, border-color 140ms ease-out, color 140ms ease-out;
}}
.activity-pill:hover {{
  background: var(--bg-subtle);
  border-color: var(--hairline-strong);
  color: var(--ink);
}}
.activity-pill-txt {{
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 340px;
}}
.activity-pill.is-live .activity-pill-txt {{
  background: linear-gradient(90deg, var(--shimmer-lo) 0%, var(--shimmer-hi) 48%, var(--shimmer-lo) 100%);
  background-size: 220% 100%;
  -webkit-background-clip: text;
  background-clip: text;
  color: transparent;
  animation: textShimmer 1.8s linear infinite;
}}
@keyframes textShimmer {{
  0% {{ background-position: 120% 0; }}
  100% {{ background-position: -120% 0; }}
}}
.vscr-tag {{
  display: inline-flex;
  align-items: center;
  gap: 3px;
  padding: 1px 6px;
  border-radius: 9999px;
  background: var(--ok-soft);
  color: var(--ok);
  font-size: 11px;
  font-weight: 500;
}}
.activity-chev {{
  color: var(--ink-3);
  transition: transform 180ms var(--ease);
}}
.activity-pill.open .activity-chev {{ transform: rotate(90deg); }}
.activity-drawer {{
  margin-left: 10px;
  padding: 4px 0 2px 12px;
  border-left: 1px solid var(--hairline-strong);
  display: flex;
  flex-direction: column;
  gap: 1px;
  max-width: 100%;
  animation: fadeUp 160ms var(--ease);
}}
.act-step-btn {{
  display: flex;
  align-items: center;
  gap: 8px;
  text-align: left;
  padding: 4px 8px;
  border-radius: 7px;
  font-size: 12px;
  color: var(--ink-2);
  transition: background 120ms ease-out, color 120ms ease-out;
}}
.act-step-btn:hover {{ background: var(--bg-hover); color: var(--ink); }}
.act-step-txt {{
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 420px;
}}
.act-think-pre {{
  margin: 4px 6px 6px;
  padding: 8px 10px;
  border-radius: 8px;
  background: var(--bg-subtle);
  color: var(--ink-2);
  font-size: 12px;
  line-height: 1.55;
  white-space: pre-wrap;
  max-width: 520px;
}}

/* ===== Layer 2: Inline Sentinel Card (2px Amber Left Bar -> 0ms Receipt) ===== */
.sentinel-card {{
  width: 100%;
  border-radius: 12px;
  background: var(--bg-elevated);
  border: 1px solid var(--hairline-strong);
  border-left: 2px solid var(--warn-dot);
  box-shadow: var(--shadow-card);
  padding: 14px 16px;
  display: flex;
  flex-direction: column;
  gap: 10px;
  animation: fadeUp 220ms var(--ease);
}}
.sentinel-head {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}}
.sentinel-title {{
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: 13px;
  font-weight: 500;
  color: var(--ink);
}}
.sentinel-shield {{
  color: var(--warn);
  display: inline-flex;
  align-items: center;
}}
.sentinel-site {{
  font-size: 11.5px;
  color: var(--ink-3);
  font-family: var(--mono);
  padding: 2px 7px;
  border-radius: 6px;
  background: var(--bg-subtle);
  border: 1px solid var(--hairline);
}}
.sentinel-desc {{
  margin: 0;
  font-size: 13px;
  color: var(--ink-2);
  line-height: 1.5;
}}
.sentinel-editor {{
  width: 100%;
  min-height: 64px;
  padding: 9px 11px;
  border-radius: 8px;
  border: 1px solid var(--hairline-strong);
  background: var(--bg-subtle);
  color: var(--ink);
  font-size: 13px;
  line-height: 1.55;
  resize: vertical;
  transition: border-color 140ms ease-out, background 140ms ease-out;
}}
.sentinel-editor:focus {{
  outline: none;
  border-color: var(--ink);
  background: var(--bg-elevated);
}}
.sentinel-foot {{
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 6px;
}}
.sentinel-receipt {{
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 28px;
  padding: 0 2px;
  font-size: 12px;
  color: var(--ink-3);
  max-width: 100%;
  line-height: 1.3;
}}
.sentinel-receipt .ico {{ width: 12.5px; height: 12.5px; flex-shrink: 0; }}
.sentinel-receipt.ok {{ color: var(--ink-2); }}
.sentinel-receipt.ok .ico {{ color: var(--ok); }}
.sentinel-receipt.warn {{ color: var(--warn); }}
.sentinel-receipt-txt {{
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}}

/* ===== Layer 3: Editorial Prose & Structured Deliverable Cards ===== */
.prose {{
  width: 100%;
  max-width: 100%;
  font-size: 14px;
  line-height: 1.62;
  color: var(--ink);
  word-break: break-word;
}}
.prose p {{ margin: 0 0 10px; }}
.prose p:last-child {{ margin-bottom: 0; }}
.prose h3, .prose h4 {{
  margin: 14px 0 6px;
  font-size: 14.5px;
  font-weight: 600;
  letter-spacing: -0.015em;
}}
.prose ul, .prose ol {{ margin: 6px 0 10px; padding-left: 19px; }}
.prose li {{ margin-bottom: 4px; }}
.prose blockquote {{
  margin: 8px 0;
  padding: 7px 12px;
  border-left: 2px solid var(--hairline-strong);
  color: var(--ink-2);
  background: var(--bg-subtle);
  border-radius: 0 8px 8px 0;
}}
.prose code {{
  padding: 1.5px 5px;
  border-radius: 5px;
  background: var(--bg-subtle);
  font-family: var(--mono);
  font-size: 12.5px;
}}
.prose table {{
  width: 100%;
  border-collapse: collapse;
  margin: 10px 0;
  font-size: 13px;
}}
.prose th, .prose td {{
  text-align: left;
  padding: 7px 10px;
  border-bottom: 1px solid var(--hairline);
}}
.prose th {{ font-weight: 500; color: var(--ink-2); font-size: 12px; }}
.code-blk {{
  margin: 10px 0;
  border-radius: 10px;
  overflow: hidden;
  border: 1px solid var(--hairline);
  background: var(--bg-subtle);
}}
.code-blk-head {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 5px 10px;
  border-bottom: 1px solid var(--hairline);
  font-size: 11.5px;
  color: var(--ink-3);
}}
.code-blk pre {{
  margin: 0;
  padding: 10px 12px;
  overflow-x: auto;
  font-family: var(--mono);
  font-size: 12.5px;
  line-height: 1.55;
}}
.stream-caret {{
  display: inline-block;
  width: 5px;
  height: 13px;
  border-radius: 2px;
  background: var(--ink);
  vertical-align: -2px;
  margin-left: 2px;
  animation: caretBlink 0.9s steps(2, end) infinite;
}}
@keyframes caretBlink {{ 50% {{ opacity: 0; }} }}

.deliv-stack {{
  width: 100%;
  max-width: 100%;
  display: flex;
  flex-direction: column;
  gap: 8px;
}}
.deliv-card {{
  border-radius: 12px;
  border: 1px solid var(--hairline);
  background: var(--bg-elevated);
  box-shadow: var(--specular);
  overflow: hidden;
}}
.deliv-head {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 12px;
  border-bottom: 1px solid var(--hairline);
  font-size: 12px;
  font-weight: 500;
  color: var(--ink-2);
}}
.deliv-head-l {{ display: inline-flex; align-items: center; gap: 6px; }}
.deliv-kv {{
  width: 100%;
  border-collapse: collapse;
  font-size: 12.5px;
}}
.deliv-kv tr:not(:last-child) td, .deliv-kv tr:not(:last-child) th {{
  border-bottom: 1px solid var(--hairline);
}}
.deliv-kv th {{
  width: 34%;
  padding: 8px 12px;
  text-align: left;
  font-weight: 500;
  color: var(--ink-2);
  vertical-align: top;
}}
.deliv-kv td {{
  padding: 8px 12px;
  color: var(--ink);
  word-break: break-word;
}}
.deliv-url-row {{
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 12px;
  transition: background 120ms ease-out;
}}
.deliv-url-row:hover {{ background: var(--bg-subtle); }}
.deliv-mono-ico {{
  width: 28px;
  height: 28px;
  border-radius: 7px;
  background: var(--bg-subtle);
  border: 1px solid var(--hairline);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--ink-2);
  flex-shrink: 0;
  text-transform: uppercase;
}}
.deliv-url-meta {{ flex: 1; min-width: 0; }}
.deliv-url-title {{
  font-size: 13px;
  font-weight: 500;
  color: var(--ink);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}}
.deliv-url-dom {{
  font-size: 11.5px;
  color: var(--ink-3);
  font-family: var(--mono);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}}
.deliv-draft-body {{
  padding: 10px 12px;
  font-size: 13px;
  line-height: 1.6;
  color: var(--ink);
  white-space: pre-wrap;
}}

/* ===== Sculpted Command Composer ===== */
#composer-region {{
  flex-shrink: 0;
  padding: 8px 24px 20px;
  width: 100%;
}}
#app-shell.split #composer-region {{ padding: 8px 16px 16px; }}
.composer-shell {{
  width: 100%;
  max-width: 680px;
  margin: 0 auto;
  position: relative;
}}
#app-shell.split .composer-shell {{ max-width: 580px; }}
.composer-capsule {{
  border-radius: 16px;
  background: var(--bg-elevated);
  border: 1px solid var(--hairline-strong);
  box-shadow: var(--shadow-composer);
  padding: 12px 12px 9px 14px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  transition: border-color 140ms ease-out;
}}
.composer-capsule:focus-within {{ border-color: var(--ink-3); }}
#composer-input {{
  width: 100%;
  min-height: 24px;
  max-height: 156px;
  border: 0;
  outline: none;
  resize: none;
  overflow-y: hidden;
  background: transparent;
  font-size: 14px;
  line-height: 1.55;
  color: var(--ink);
  padding: 1px 4px 0 2px;
}}
#composer-input::placeholder {{ color: var(--ink-3); }}
.composer-bar {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}}
.cb-left {{
  display: flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
}}
.cap-plus {{
  width: 28px;
  height: 28px;
  border-radius: 9999px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  color: var(--ink-2);
  border: 1px solid var(--hairline);
  background: var(--bg-subtle);
  transition: background 140ms ease-out, color 140ms ease-out;
}}
.cap-plus:hover {{ background: var(--bg-hover); color: var(--ink); }}
.acct-chip-btn {{
  height: 28px;
  max-width: 200px;
  padding: 0 10px 0 8px;
  border-radius: 9999px;
  border: 1px solid transparent;
  background: transparent;
  color: var(--ink-2);
  font-size: 12px;
  font-weight: 500;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  transition: background 140ms ease-out, color 140ms ease-out, border-color 140ms ease-out;
}}
.acct-chip-btn:hover {{ background: var(--bg-hover); color: var(--ink); }}
.acct-chip-btn span {{
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}}
.send-circle {{
  width: 30px;
  height: 30px;
  border-radius: 9999px;
  background: var(--cta-bg);
  color: var(--cta-fg);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  transition: transform 120ms ease-out, background 140ms ease-out, opacity 140ms ease-out;
}}
.send-circle:hover:not(:disabled) {{ background: var(--cta-hover); transform: scale(1.03); }}
.send-circle:active:not(:disabled) {{ transform: scale(0.95); }}
.send-circle:disabled {{ opacity: 0.3; cursor: not-allowed; }}

/* 4 Refined Starter Chips (Empty State Only) */
.suggestions {{
  display: none;
  flex-wrap: wrap;
  justify-content: center;
  gap: 7px;
  margin-top: 14px;
  max-width: 680px;
  margin-left: auto;
  margin-right: auto;
  animation: fadeUp 320ms var(--ease);
}}
.sug-pill {{
  height: 32px;
  padding: 0 12px;
  border-radius: 9999px;
  border: 1px solid var(--hairline);
  background: var(--bg-elevated);
  box-shadow: var(--specular);
  color: var(--ink-2);
  font-size: 12.5px;
  font-weight: 500;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  transition: border-color 140ms ease-out, background 140ms ease-out, color 140ms ease-out, transform 120ms ease-out;
}}
.sug-pill:hover {{
  border-color: var(--hairline-strong);
  background: var(--bg-subtle);
  color: var(--ink);
  transform: translateY(-1px);
}}

/* Floating Popover Menus */
.popover {{
  position: absolute;
  bottom: calc(100% + 8px);
  left: 0;
  min-width: 224px;
  padding: 5px;
  border-radius: 12px;
  background: var(--bg-elevated);
  border: 1px solid var(--hairline-strong);
  box-shadow: var(--shadow-popover);
  z-index: 60;
  animation: fadeUp 160ms var(--ease);
}}
.pop-item {{
  width: 100%;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 7px 9px;
  border-radius: 8px;
  font-size: 12.5px;
  color: var(--ink);
  text-align: left;
  transition: background 120ms ease-out;
}}
.pop-item:hover {{ background: var(--bg-hover); }}
.pop-item small {{ color: var(--ink-3); font-size: 11px; margin-left: auto; }}
.pop-sep {{ height: 1px; background: var(--hairline); margin: 4px 6px; }}

/* ===== Full Spaces Canvas Views (Identities / Autopilot / Memory) ===== */
#space-view {{
  flex: 1 1 auto;
  overflow-y: auto;
  padding: 20px 32px 48px;
}}
.space-inner {{
  max-width: 820px;
  margin: 0 auto;
}}
.space-hdr {{
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 22px;
}}
.space-hdr h2 {{
  margin: 0;
  font-size: 20px;
  font-weight: 500;
  letter-spacing: -0.02em;
}}
.space-cards {{
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(252px, 1fr));
  gap: 12px;
}}
.id-card {{
  border-radius: 12px;
  border: 1px solid var(--hairline);
  background: var(--bg-elevated);
  box-shadow: var(--specular);
  padding: 15px 16px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  transition: border-color 140ms ease-out;
}}
.id-card:hover {{ border-color: var(--hairline-strong); }}
.id-card-top {{
  display: flex;
  align-items: center;
  gap: 11px;
}}
.monogram {{
  width: 36px;
  height: 36px;
  border-radius: 9999px;
  background: var(--bg-subtle);
  border: 1px solid var(--hairline);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 12px;
  font-weight: 600;
  color: var(--ink);
  flex-shrink: 0;
  letter-spacing: -0.02em;
}}
.id-name {{
  font-size: 13.5px;
  font-weight: 500;
  color: var(--ink);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}}
.id-meta {{
  font-size: 12px;
  color: var(--ink-3);
  display: flex;
  align-items: center;
  gap: 6px;
}}
.id-badges {{
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}}
.chip-meta {{
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 22px;
  padding: 0 8px;
  border-radius: 6px;
  background: var(--bg-subtle);
  border: 1px solid var(--hairline);
  font-size: 11.5px;
  color: var(--ink-2);
}}
.id-card-foot {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding-top: 10px;
  border-top: 1px solid var(--hairline);
}}

.pulse-list {{
  display: flex;
  flex-direction: column;
  gap: 10px;
}}
.pulse-card {{
  border-radius: 12px;
  border: 1px solid var(--hairline);
  background: var(--bg-elevated);
  box-shadow: var(--specular);
  padding: 14px 16px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
}}
.pulse-main {{ min-width: 0; flex: 1; }}
.pulse-goal {{ font-size: 13.5px; font-weight: 500; color: var(--ink); margin-bottom: 4px; }}
.pulse-sub {{ font-size: 12px; color: var(--ink-3); display: flex; flex-wrap: wrap; align-items: center; gap: 8px; font-variant-numeric: tabular-nums; }}
.pulse-ctrl {{ display: flex; align-items: center; gap: 10px; flex-shrink: 0; }}

.space-section {{
  border-radius: 12px;
  border: 1px solid var(--hairline);
  background: var(--bg-elevated);
  box-shadow: var(--specular);
  padding: 18px 20px;
  margin-bottom: 16px;
}}
.space-section h3 {{
  margin: 0 0 14px;
  font-size: 14px;
  font-weight: 600;
  letter-spacing: -0.01em;
}}
.space-empty {{
  border-radius: 12px;
  border: 1px dashed var(--hairline-strong);
  padding: 36px 20px;
  text-align: center;
  color: var(--ink-2);
}}
.space-empty p {{ margin: 0 0 14px; font-size: 13px; color: var(--ink-3); }}

.seg-group {{
  display: inline-flex;
  padding: 3px;
  border-radius: 8px;
  background: var(--bg-subtle);
  border: 1px solid var(--hairline);
  gap: 2px;
}}
.seg-btn {{
  height: 26px;
  padding: 0 11px;
  border-radius: 6px;
  font-size: 12px;
  font-weight: 500;
  color: var(--ink-2);
  transition: background 140ms ease-out, color 140ms ease-out;
}}
.seg-btn.active {{
  background: var(--bg-elevated);
  color: var(--ink);
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.08);
}}

/* ===== Draggable Vertical Split Handle (8px hit target, 3x36px hover pill) ===== */
#split-handle {{
  display: none;
  flex: 0 0 8px;
  width: 8px;
  height: 100%;
  cursor: col-resize;
  position: relative;
  z-index: 40;
  background: var(--bg-canvas);
  align-items: center;
  justify-content: center;
  touch-action: none;
}}
#app-shell.split #split-handle {{ display: flex; }}
#split-handle::before {{
  content: '';
  width: 1px;
  height: 100%;
  background: var(--hairline);
  transition: opacity 140ms ease-out;
}}
#split-handle::after {{
  content: '';
  position: absolute;
  width: 3px;
  height: 36px;
  border-radius: 9999px;
  background: var(--ink);
  opacity: 0;
  transition: opacity 140ms ease-out;
}}
#split-handle:hover::after, body.is-resizing #split-handle::after {{ opacity: 0.28; }}
#split-handle:hover::before, body.is-resizing #split-handle::before {{ opacity: 0; }}

/* ===== Right Live Cloud Browser Studio (Zero-Letterbox) ===== */
#live-pane {{
  flex: 0 0 0%;
  width: 0;
  height: 100%;
  padding: 0;
  overflow: hidden;
  opacity: 0;
  pointer-events: none;
  background: var(--bg-canvas);
  transition: flex-basis 280ms var(--ease), opacity 200ms ease-out;
}}
#app-shell.split #live-pane {{
  flex: 1 1 0%;
  width: auto;
  min-width: 440px;
  padding: 10px 12px 12px 4px;
  opacity: 1;
  pointer-events: auto;
}}
#live-pane.fullscreen {{
  position: fixed !important;
  inset: 0 !important;
  width: 100vw !important;
  height: 100dvh !important;
  min-width: 0 !important;
  padding: 10px !important;
  z-index: 700;
  opacity: 1 !important;
  pointer-events: auto !important;
}}

.live-window {{
  width: 100%;
  height: 100%;
  border-radius: 16px;
  background: var(--bg-elevated);
  border: 1px solid var(--hairline);
  box-shadow: var(--shadow-stage);
  display: flex;
  flex-direction: column;
  overflow: hidden;
}}

/* Unified 40px Studio Topbar */
.lw-bar {{
  height: 40px;
  flex-shrink: 0;
  padding: 0 8px;
  display: flex;
  align-items: center;
  gap: 6px;
  border-bottom: 1px solid var(--hairline);
  background: var(--bg-elevated);
}}
.lw-nav-btns {{
  display: flex;
  align-items: center;
  gap: 1px;
  flex-shrink: 0;
}}
.lw-url-wrap {{
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  align-items: center;
  justify-content: center;
}}
.domain-pill {{
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  width: 100%;
  max-width: 420px;
  height: 28px;
  padding: 0 10px;
  border-radius: 8px;
  background: var(--bg-subtle);
  border: 1px solid var(--hairline);
  font-size: 12px;
  color: var(--ink-2);
  cursor: text;
  transition: border-color 140ms ease-out, background 140ms ease-out, color 140ms ease-out;
}}
.domain-pill:hover {{ border-color: var(--hairline-strong); color: var(--ink); }}
.domain-pill-txt {{
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}}
.lw-url-in {{
  width: 100%;
  max-width: 420px;
  height: 28px;
  padding: 0 10px;
  border-radius: 8px;
  border: 1px solid var(--ink-3);
  background: var(--bg-elevated);
  font-family: var(--mono);
  font-size: 12px;
  color: var(--ink);
  outline: none;
}}
.lw-right {{
  display: flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}}
.mode-chip {{
  height: 26px;
  padding: 0 9px;
  border-radius: 9999px;
  font-size: 12px;
  font-weight: 500;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  white-space: nowrap;
  color: var(--ink-2);
  background: transparent;
}}
.mode-chip.interactive {{ color: var(--ink-2); }}
.takeover-btn {{
  height: 26px;
  padding: 0 10px;
  border-radius: 9999px;
  font-size: 12px;
  font-weight: 500;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  white-space: nowrap;
  border: 1px solid var(--hairline-strong);
  background: var(--bg-elevated);
  color: var(--ink);
  transition: background 140ms ease-out, border-color 140ms ease-out;
}}
.takeover-btn:hover {{ background: var(--bg-subtle); }}
.takeover-btn.active {{
  background: var(--cta-bg);
  color: var(--cta-fg);
  border-color: transparent;
}}

/* Zero-Letterbox Studio Stage */
.lw-stage {{
  flex: 1 1 auto;
  min-height: 0;
  position: relative;
  display: flex;
  align-items: center;
  justify-content: center;
  background: var(--bg-canvas);
  overflow: hidden;
  padding: 10px 12px 12px;
}}
.lw-frame-shell {{
  position: relative;
  display: flex;
  align-items: center;
  justify-content: center;
  border-radius: 12px;
  overflow: hidden;
  background: var(--bg-elevated);
  border: 1px solid var(--hairline);
  box-shadow: var(--shadow-card);
  transition: border-color 140ms ease-out, box-shadow 140ms ease-out;
}}
.lw-frame-shell.is-empty {{
  width: 100%;
  height: 100%;
  border-color: transparent;
  box-shadow: none;
  background: transparent;
}}
.lw-frame-shell.is-direct:hover #lw-img {{ cursor: pointer; }}
.lw-frame-shell.is-focused {{
  border-color: var(--ok-ring);
  box-shadow: 0 0 0 1px var(--ok-ring);
}}
.lw-frame-shell.is-takeover {{
  border-color: var(--warn-dot);
  box-shadow: 0 0 0 1px var(--warn-dot);
}}
#lw-img {{
  position: absolute;
  left: 0;
  top: 0;
  width: 100%;
  height: 100%;
  object-fit: fill;
  display: block;
  user-select: none;
  touch-action: none;
}}

/* Hidden 1x1px Physical Keyboard & CJK IME Proxy */
#lw-kbd-proxy {{
  position: absolute;
  left: 0;
  top: 0;
  width: 1px;
  height: 1px;
  opacity: 0;
  border: 0;
  padding: 0;
  margin: 0;
  resize: none;
  overflow: hidden;
  pointer-events: none;
  color: transparent;
  background: transparent;
}}

/* Smooth AI Pointer Halo (visible only during `observing`) */
#lw-cursor-halo {{
  position: absolute;
  top: 0;
  left: 0;
  width: 20px;
  height: 20px;
  margin: -10px 0 0 -10px;
  border-radius: 9999px;
  background: rgba(18, 18, 21, 0.14);
  border: 1.5px solid rgba(255, 255, 255, 0.85);
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.22);
  pointer-events: none;
  z-index: 12;
  transition: transform 90ms linear, opacity 160ms ease-out;
  display: flex;
  align-items: center;
  justify-content: center;
}}
#lw-cursor-halo svg {{
  width: 12px;
  height: 12px;
  transform: translate(5px, 5px);
  filter: drop-shadow(0 1px 2px rgba(0,0,0,0.35));
}}

/* Tiny unobtrusive touch-fallback paste chip */
.lw-paste-fab {{
  position: absolute;
  right: 10px;
  bottom: 10px;
  width: 28px;
  height: 28px;
  border-radius: 8px;
  background: var(--glass-elev);
  backdrop-filter: blur(12px);
  border: 1px solid var(--hairline-strong);
  color: var(--ink-2);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  opacity: 0.65;
  z-index: 16;
  transition: opacity 140ms ease-out, color 140ms ease-out, background 140ms ease-out;
}}
.lw-paste-fab:hover {{ opacity: 1; color: var(--ink); background: var(--bg-elevated); }}
.lw-paste-pop {{
  position: absolute;
  right: 10px;
  bottom: 44px;
  width: min(290px, calc(100% - 20px));
  padding: 6px;
  border-radius: 10px;
  background: var(--glass-elev);
  backdrop-filter: blur(16px);
  border: 1px solid var(--hairline-strong);
  box-shadow: var(--shadow-popover);
  display: flex;
  align-items: center;
  gap: 6px;
  z-index: 18;
}}
.lw-paste-pop input {{
  flex: 1;
  min-width: 0;
  height: 28px;
  padding: 0 8px;
  border-radius: 7px;
  border: 1px solid var(--hairline);
  background: var(--bg-subtle);
  font-size: 12px;
  color: var(--ink);
  outline: none;
}}

.lw-empty {{
  text-align: center;
  max-width: 260px;
  padding: 20px;
  color: var(--ink-2);
}}
.lw-empty-ico {{
  width: 40px;
  height: 40px;
  margin: 0 auto 10px;
  border-radius: 10px;
  border: 1px solid var(--hairline);
  background: var(--bg-elevated);
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--ink-3);
}}
.lw-empty h3 {{ margin: 0 0 4px; font-size: 13.5px; font-weight: 500; color: var(--ink); }}
.lw-empty p {{ margin: 0; font-size: 12px; color: var(--ink-3); }}

.lw-replay-banner {{
  position: absolute;
  top: 12px;
  left: 50%;
  transform: translateX(-50%);
  height: 26px;
  padding: 0 11px;
  border-radius: 9999px;
  background: var(--glass-elev);
  backdrop-filter: blur(14px);
  border: 1px solid var(--hairline-strong);
  box-shadow: var(--shadow-popover);
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 11.5px;
  font-weight: 500;
  color: var(--ink);
  z-index: 15;
  white-space: nowrap;
}}

/* Bottom Timeline Scrubber (hidden cleanly when keyframes === 0) */
.lw-scrubber {{
  height: 44px;
  flex-shrink: 0;
  padding: 0 12px;
  border-top: 1px solid var(--hairline);
  background: var(--bg-elevated);
  display: flex;
  align-items: center;
  gap: 10px;
}}
.sc-btns {{ display: flex; align-items: center; gap: 1px; flex-shrink: 0; }}
.sc-btn {{
  width: 24px;
  height: 24px;
  border-radius: 6px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  color: var(--ink-2);
  transition: background 120ms ease-out, color 120ms ease-out;
}}
.sc-btn:hover:not(:disabled) {{ background: var(--bg-hover); color: var(--ink); }}
.sc-btn:disabled {{ opacity: 0.3; cursor: not-allowed; }}
.sc-track-wrap {{
  flex: 1;
  min-width: 80px;
  display: flex;
  flex-direction: column;
  gap: 3px;
}}
.sc-track-meta {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 11px;
  color: var(--ink-3);
  line-height: 1;
}}
.sc-track-meta .num {{
  white-space: nowrap;
  flex-shrink: 0;
}}
.sc-label {{
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--ink-2);
  font-weight: 500;
}}
.sc-rail {{
  position: relative;
  height: 12px;
  display: flex;
  align-items: center;
  cursor: pointer;
}}
.sc-rail-bg {{
  position: absolute;
  left: 0;
  right: 0;
  height: 2.5px;
  border-radius: 99px;
  background: var(--switch-off);
  opacity: 0.65;
}}
.sc-rail-fill {{
  position: absolute;
  left: 0;
  height: 2.5px;
  border-radius: 99px;
  background: var(--ink);
  transition: width 120ms ease-out;
}}
.sc-dots {{
  position: absolute;
  left: 0;
  right: 0;
  height: 14px;
  pointer-events: none;
}}
.sc-tick {{
  position: absolute;
  top: 50%;
  transform: translate(-50%, -50%);
  width: 3.5px;
  height: 8px;
  border-radius: 2px;
  background: var(--warn-dot);
  pointer-events: auto;
  cursor: pointer;
}}
.sc-thumb {{
  position: absolute;
  top: 50%;
  transform: translate(-50%, -50%);
  width: 10px;
  height: 10px;
  border-radius: 9999px;
  background: var(--ink);
  border: 2px solid var(--bg-elevated);
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.25);
  pointer-events: none;
  transition: left 120ms ease-out, transform 120ms ease-out;
}}
.sc-rail:hover .sc-thumb {{ transform: translate(-50%, -50%) scale(1.22); }}
.sc-anchor {{
  height: 24px;
  padding: 0 9px;
  border-radius: 9999px;
  font-size: 11.5px;
  font-weight: 500;
  color: var(--ink-2);
  background: var(--bg-subtle);
  border: 1px solid var(--hairline);
  display: inline-flex;
  align-items: center;
  gap: 5px;
  flex-shrink: 0;
  white-space: nowrap;
  transition: background 140ms ease-out, color 140ms ease-out;
}}
.sc-anchor:hover {{ background: var(--bg-hover); color: var(--ink); }}

/* ===== Custom Picker ===== */
.cp-wrap {{ position: relative; }}
.cp-trigger {{
  width: 100%;
  height: 36px;
  padding: 0 11px;
  border-radius: 8px;
  border: 1px solid var(--hairline-strong);
  background: var(--bg-subtle);
  color: var(--ink);
  font-size: 13px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  text-align: left;
  transition: border-color 140ms ease-out, background 140ms ease-out;
}}
.cp-trigger:hover {{ background: var(--bg-elevated); }}
.cp-menu {{
  position: absolute;
  top: calc(100% + 4px);
  left: 0;
  right: 0;
  max-height: 210px;
  overflow-y: auto;
  padding: 4px;
  border-radius: 10px;
  background: var(--bg-elevated);
  border: 1px solid var(--hairline-strong);
  box-shadow: var(--shadow-popover);
  z-index: 860;
}}
.cp-opt {{
  width: 100%;
  padding: 7px 9px;
  border-radius: 7px;
  font-size: 12.5px;
  color: var(--ink);
  display: flex;
  align-items: center;
  justify-content: space-between;
  text-align: left;
}}
.cp-opt:hover, .cp-opt.sel {{ background: var(--bg-hover); }}

/* ===== Modals & Command Palette ===== */
.modal-scrim {{
  position: fixed;
  inset: 0;
  z-index: 820;
  background: rgba(0, 0, 0, 0.32);
  backdrop-filter: blur(4px);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 20px;
  animation: fadeIn 160ms ease-out;
}}
.modal-card {{
  width: 100%;
  max-width: 428px;
  max-height: calc(100dvh - 48px);
  overflow-y: auto;
  border-radius: 14px;
  background: var(--bg-elevated);
  border: 1px solid var(--hairline-strong);
  box-shadow: var(--shadow-popover);
  padding: 20px 20px 16px;
  animation: fadeUp 220ms var(--ease);
}}
.modal-head {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 14px;
}}
.modal-head h2 {{ margin: 0; font-size: 15px; font-weight: 600; letter-spacing: -0.015em; }}
.modal-row {{ margin-bottom: 12px; }}
.modal-foot {{
  display: flex;
  justify-content: flex-end;
  gap: 7px;
  margin-top: 16px;
  padding-top: 12px;
  border-top: 1px solid var(--hairline);
}}
.inv-row {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 10px;
  border-radius: 8px;
  border: 1px solid var(--hairline);
  background: var(--bg-subtle);
  font-size: 12.5px;
  margin-top: 6px;
}}
.secret-pill {{
  margin-top: 8px;
  padding: 8px 11px;
  border-radius: 8px;
  background: var(--ok-soft);
  color: var(--ok);
  font-size: 12px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  word-break: break-all;
}}

#cmd-modal {{ align-items: flex-start; padding-top: 14vh; }}
.cmd-card {{ max-width: 468px; padding: 0; overflow: hidden; }}
.cmd-top {{
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 11px 14px;
  border-bottom: 1px solid var(--hairline);
}}
#cmd-in {{ flex: 1; border: 0; outline: none; background: transparent; font-size: 13.5px; color: var(--ink); }}
.cmd-list {{ padding: 5px; max-height: 440px; overflow-y: auto; }}
.cmd-item {{
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 10px;
  border-radius: 8px;
  font-size: 13px;
  text-align: left;
  color: var(--ink);
}}
.cmd-item:hover, .cmd-item.sel {{ background: var(--bg-hover); }}

/* Transient Toast */
#toast-wrap {{
  position: fixed;
  top: 56px;
  left: 50%;
  transform: translateX(-50%);
  z-index: 950;
  pointer-events: none;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
}}
.toast {{
  padding: 6px 13px;
  border-radius: 9999px;
  background: var(--cta-bg);
  color: var(--cta-fg);
  font-size: 12px;
  font-weight: 500;
  box-shadow: var(--shadow-float);
  animation: fadeUp 160ms var(--ease);
}}

.grid-2 {{ display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }}
.grid-3 {{ display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 8px; }}
#stage-scrim {{
  position: fixed;
  inset: 0;
  z-index: 635;
  background: rgba(0, 0, 0, 0.28);
  backdrop-filter: blur(2px);
  animation: fadeIn 180ms ease-out;
}}
.lw-apr-banner {{
  position: absolute;
  top: 12px;
  left: 50%;
  transform: translateX(-50%);
  height: 32px;
  padding: 0 13px;
  border-radius: 9999px;
  background: var(--bg-elevated);
  border: 1px solid var(--warn-dot);
  box-shadow: var(--shadow-popover);
  display: inline-flex;
  align-items: center;
  gap: 7px;
  font-size: 12px;
  font-weight: 500;
  color: var(--ink);
  z-index: 19;
  white-space: nowrap;
  cursor: pointer;
}}
.lw-apr-banner:hover {{ background: var(--bg-subtle); }}

/* Responsive (<980px drawer Live Stage) */
@media (max-width: 980px) {{
  #app-shell.split #conv-pane {{ flex: 1 1 100%; max-width: 100%; min-width: 0; }}
  #split-handle {{ display: none !important; }}
  #live-pane {{
    position: fixed;
    right: 0;
    top: 0;
    bottom: 0;
    width: min(560px, 96vw) !important;
    min-width: 0 !important;
    padding: 8px !important;
    z-index: 640;
    transform: translateX(104%);
    transition: transform 260ms var(--ease), opacity 200ms ease-out;
  }}
  #app-shell.split #live-pane {{ transform: translateX(0); opacity: 1; }}
  #space-view {{ padding: 16px 18px 40px; }}
}}
@media (max-width: 600px) {{
  #live-pane {{ width: 100vw !important; padding: 6px !important; }}
  #btn-lw-full {{ display: none !important; }}
  .lw-bar {{ padding: 0 6px; gap: 4px; }}
  .mode-chip.interactive {{ padding: 0 6px; font-size: 11.5px; }}
  .mode-chip.interactive > span:last-child {{ display: none; }}
  #chat-scroll {{ padding: 10px 14px 20px; }}
  #composer-region {{ padding: 6px 12px calc(12px + env(safe-area-inset-bottom)); }}
  .tb-title {{ max-width: 165px; }}
  .grid-2 {{ grid-template-columns: 1fr; }}
  .pulse-card {{ flex-wrap: wrap; }}
  .space-section {{ padding: 15px 14px; }}
  .modal-scrim {{ padding: 12px; }}
  .modal-card {{ padding: 16px 15px 14px; }}
  .thr-row.active .thr-actions {{ display: flex; }}
}}
@media (pointer: coarse), (max-width: 640px) {{
  .icon-btn {{ width: 34px; height: 34px; }}
  .send-circle {{ width: 36px; height: 36px; }}
  .cap-plus {{ width: 32px; height: 32px; }}
  .space-tab {{ height: 36px; }}
  .thr-row {{ min-height: 36px; }}
  .thr-act-btn {{ width: 28px; height: 28px; }}
}}
</style>
</head>
<body>

<!-- Access Gate -->
<div id="gate-screen" class="hidden" aria-label="工作台门禁">
  <div class="gate-card">
    <div class="gate-mark" aria-hidden="true">
      <svg class="ico" viewBox="0 0 24 24"><path d="M12 3 4 9l8 6 8-6-8-6Z"/><path d="M4 15l8 6 8-6"/></svg>
    </div>
    <h1>Skydive</h1>
    <p class="gate-sub" id="gate-desc">请输入访问口令进入工作台</p>
    <form id="gate-form">
      <label class="field-label" for="gate-secret">访问口令或邀请令牌</label>
      <input id="gate-secret" class="input" type="password" placeholder="输入口令或令牌" autocomplete="current-password">
      <div class="gate-err" id="gate-err" role="alert"></div>
      <button type="submit" class="btn btn-ink" style="width:100%;height:36px;margin-top:6px;">进入</button>
    </form>
  </div>
</div>

<!-- Main Workspace Shell -->
<div id="app-shell" class="hidden">
  <div id="rail-scrim" class="hidden"></div>

  <!-- Whisper Collapsible Navigation Rail (240px) -->
  <aside id="nav-rail" aria-label="工作区导航">
    <div class="rail-head">
      <div class="brand-link">
        <span class="brand-badge" aria-hidden="true">
          <svg class="ico ico-xs" viewBox="0 0 24 24"><path d="M12 3 4 9l8 6 8-6-8-6Z"/><path d="M4 15l8 6 8-6"/></svg>
        </span>
        <span>Skydive</span>
      </div>
      <button type="button" class="icon-btn" id="btn-rail-hide" title="收起侧栏 (⌘.)" aria-label="收起侧栏">
        <svg class="ico ico-sm" viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M9 4v16"/></svg>
      </button>
    </div>

    <div class="rail-quick-row">
      <button type="button" class="rail-new-btn" id="btn-rail-new">
        <svg class="ico ico-sm" viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></svg>
        <span>新对话</span>
      </button>
      <button type="button" class="rail-cmd-btn" id="btn-rail-cmd" title="搜索命令 (⌘K)" aria-label="搜索命令">
        <svg class="ico ico-xs" viewBox="0 0 24 24"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg>
        <span class="kbd" style="border:0;background:transparent;padding:0;font-size:10.5px;">⌘K</span>
      </button>
    </div>

    <nav class="rail-spaces" aria-label="空间切换">
      <button type="button" class="space-tab active" data-space="chat">
        <svg class="ico ico-sm" viewBox="0 0 24 24"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>
        <span>对话</span>
      </button>
      <button type="button" class="space-tab" data-space="identities">
        <svg class="ico ico-sm" viewBox="0 0 24 24"><path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/></svg>
        <span>账号空间</span>
        <span class="space-cnt" id="cnt-accts"></span>
      </button>
      <button type="button" class="space-tab" data-space="autopilot">
        <svg class="ico ico-sm" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>
        <span>自动巡航</span>
        <span class="space-cnt" id="cnt-pulses"></span>
      </button>
      <button type="button" class="space-tab" data-space="memory">
        <svg class="ico ico-sm" viewBox="0 0 24 24"><path d="M12 3a6 6 0 0 0-4 10.5V16a2 2 0 0 0 2 2h4a2 2 0 0 0 2-2v-2.5A6 6 0 0 0 12 3Z"/><path d="M9 21h6"/></svg>
        <span>记忆与偏好</span>
      </button>
    </nav>

    <div class="rail-scroll" id="rail-threads"></div>

    <div class="rail-foot">
      <div class="rail-foot-links">
        <a class="rail-foot-link" href="/canvas">
          <svg class="ico ico-xs" viewBox="0 0 24 24"><rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/><path d="M10 6.5h4a2 2 0 0 1 2 2V14"/></svg>
          <span>无限画布</span>
        </a>
        <a class="rail-foot-link" href="/console">
          <svg class="ico ico-xs" viewBox="0 0 24 24"><path d="M4 18V6M4 18h16M8 14v-3M12 14V8M16 14v-5"/></svg>
          <span>运行概览</span>
        </a>
      </div>
      <button type="button" class="icon-btn" id="btn-rail-theme" title="切换外观" aria-label="切换外观">
        <svg class="ico ico-sm" id="ico-theme-rail" viewBox="0 0 24 24"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>
      </button>
    </div>
  </aside>

  <!-- Main Workspace Area -->
  <div id="work-area">
    <div id="stage-scrim" class="hidden"></div>
    <section id="conv-pane" class="is-empty">
      <header class="topbar">
        <div class="tb-left">
          <button type="button" class="icon-btn" id="btn-rail-toggle" title="展开侧栏 (⌘.)" aria-label="展开侧栏">
            <svg class="ico ico-sm" viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M9 4v16"/></svg>
          </button>
          <span class="tb-title" id="tb-title"></span>
        </div>
        <div class="tb-right">
          <button type="button" class="turbo-toggle-pill" id="turbo-toggle-btn" aria-pressed="false" title="开启后由独立 AI 自审并自动执行发帖、回复与资料保存；注销与支付仍需本人确认" aria-label="开启后由独立 AI 自审并自动执行发帖、回复与资料保存；注销与支付仍需本人确认">
            <span class="sdot" id="turbo-dot"></span>
            <span>⚡ 全自动</span>
          </button>
          <button type="button" class="reopen-live-btn hidden" id="btn-reopen-live" title="展开云浏览器">
            <span class="sdot" id="reopen-dot"></span>
            <span>云浏览器</span>
          </button>
          <button type="button" class="icon-btn" id="btn-new-top" title="新对话" aria-label="新对话">
            <svg class="ico ico-sm" viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></svg>
          </button>
          <button type="button" class="icon-btn" id="btn-theme" title="切换外观" aria-label="切换外观">
            <svg class="ico ico-sm" id="ico-theme" viewBox="0 0 24 24"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>
          </button>
        </div>
      </header>

      <!-- Space View (Identities / Autopilot / Memory) -->
      <div id="space-view" class="hidden"></div>

      <!-- Chat Stream View -->
      <div id="chat-scroll">
        <div class="chat-col" id="chat-col"></div>
      </div>

      <!-- Composer Region -->
      <div id="composer-region">
        <div class="empty-hero">
          <h1 id="hero-greeting">今天想推进哪件事？</h1>
        </div>

        <div class="composer-shell">
          <div class="popover hidden" id="pop-plus" role="menu">
            <button type="button" class="pop-item" id="pi-connect">
              <svg class="ico ico-sm" viewBox="0 0 24 24"><path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M19 8v6M16 11h6"/></svg>
              <span>连接新账号</span>
            </button>
            <button type="button" class="pop-item" id="pi-open-live">
              <svg class="ico ico-sm" viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="14" rx="2"/><path d="M8 21h8M12 18v3"/></svg>
              <span>打开实时浏览器</span>
            </button>
            <button type="button" class="pop-item" id="pi-pulse">
              <svg class="ico ico-sm" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>
              <span>新建定时巡航</span>
            </button>
            <div class="pop-sep"></div>
            <button type="button" class="pop-item" id="pi-memory">
              <svg class="ico ico-sm" viewBox="0 0 24 24"><path d="M12 3a6 6 0 0 0-4 10.5V16a2 2 0 0 0 2 2h4a2 2 0 0 0 2-2v-2.5A6 6 0 0 0 12 3Z"/><path d="M9 21h6"/></svg>
              <span>记忆设定</span>
            </button>
          </div>

          <div class="popover hidden" id="pop-acct" role="menu" style="left:34px;"></div>

          <div class="composer-capsule">
            <textarea id="composer-input" rows="1" placeholder="描述你想推进的事，或直接输入网页任务…"></textarea>
            <div class="composer-bar">
              <div class="cb-left">
                <button type="button" class="cap-plus" id="btn-plus" title="更多操作" aria-label="更多操作">
                  <svg class="ico ico-sm" viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></svg>
                </button>
                <button type="button" class="acct-chip-btn" id="btn-acct-chip" title="选择执行范围">
                  <svg class="ico ico-sm" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/></svg>
                  <span id="acct-chip-lbl">默认浏览器</span>
                </button>
              </div>
              <button type="button" class="send-circle" id="btn-send-stop" title="发送" aria-label="发送">
                <svg class="ico ico-sm" id="ico-send-stop" viewBox="0 0 24 24"><path d="M12 19V5M6 11l6-6 6 6"/></svg>
              </button>
            </div>
          </div>
        </div>

        <div class="suggestions" id="suggestions">
          <button type="button" class="sug-pill" data-sug="打开 https://news.ycombinator.com 提炼今日最值得关注的 5 条技术动向">
            <svg class="ico ico-sm" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/></svg>
            实时深度调研
          </button>
          <button type="button" class="sug-pill" data-sug="打开 https://news.ycombinator.com 筛选今日与 AI Agent 相关的讨论并整理要点">
            <svg class="ico ico-sm" viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18M8 14h8"/></svg>
            跨站点信息整理
          </button>
          <button type="button" class="sug-pill" data-sug="帮我写 3 组克制真诚、有实操感的小红书标题和开篇钩子">
            <svg class="ico ico-sm" viewBox="0 0 24 24"><path d="M12 20h9M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4L16.5 3.5Z"/></svg>
            多平台内容打磨
          </button>
          <button type="button" class="sug-pill" data-sug-act="connect">
            <svg class="ico ico-sm" viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></svg>
            连接托管账号
          </button>
        </div>
      </div>
    </section>

    <!-- Draggable Split Divider -->
    <div id="split-handle" role="separator" aria-orientation="vertical" aria-label="调整对话与云浏览器比例" title="拖拽调整宽度，双击重置"></div>

    <!-- Right Persistent Live Cloud Browser Stage -->
    <aside id="live-pane" aria-label="云浏览器">
      <div class="live-window">
        <header class="lw-bar">
          <div class="lw-nav-btns">
            <button type="button" class="icon-btn" id="btn-nav-back" title="后退" aria-label="后退">
              <svg class="ico ico-sm" viewBox="0 0 24 24"><path d="m15 18-6-6 6-6"/></svg>
            </button>
            <button type="button" class="icon-btn" id="btn-nav-fwd" title="前进" aria-label="前进">
              <svg class="ico ico-sm" viewBox="0 0 24 24"><path d="m9 18 6-6-6-6"/></svg>
            </button>
            <button type="button" class="icon-btn" id="btn-nav-reload" title="刷新" aria-label="刷新">
              <svg class="ico ico-sm" viewBox="0 0 24 24"><path d="M21 12a9 9 0 1 1-2.64-6.36L21 8"/><path d="M21 3v5h-5"/></svg>
            </button>
          </div>

          <div class="lw-url-wrap">
            <button type="button" class="domain-pill" id="lw-url-btn" title="点击输入网址并回车访问">
              <span class="sdot" id="lw-dot"></span>
              <span class="domain-pill-txt" id="lw-domain">云浏览器</span>
            </button>
            <input type="text" class="lw-url-in hidden" id="lw-url-in" placeholder="输入 https:// 网址后回车" autocomplete="off" spellcheck="false">
          </div>

          <div class="lw-right">
            <span class="mode-chip interactive hidden" id="lw-interactive-chip">
              <span class="sdot ok"></span>
              <span>可直接操作</span>
            </span>
            <button type="button" class="takeover-btn hidden" id="btn-takeover">接管控制</button>
            <button type="button" class="icon-btn hidden" id="btn-lw-chrome" title="显示/隐藏原生标签栏" aria-label="显示或隐藏原生标签栏">
              <svg class="ico ico-sm" viewBox="0 0 24 24"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 10h18M8 5v5"/></svg>
            </button>
            <button type="button" class="icon-btn" id="btn-lw-full" title="全屏" aria-label="全屏">
              <svg class="ico ico-sm" viewBox="0 0 24 24"><path d="M15 3h6v6M9 21H3v-6M21 3l-7 7M3 21l7-7"/></svg>
            </button>
            <button type="button" class="icon-btn" id="btn-lw-close" title="收起" aria-label="收起">
              <svg class="ico ico-sm" viewBox="0 0 24 24"><path d="M18 6 6 18M6 6l12 12"/></svg>
            </button>
          </div>
        </header>

        <div class="lw-stage" id="lw-stage">
          <div class="lw-frame-shell is-empty" id="lw-frame-shell">
            <div class="lw-empty" id="lw-empty">
              <div class="lw-empty-ico">
                <svg class="ico" viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="14" rx="2"/><path d="M8 21h8M12 18v3"/></svg>
              </div>
              <h3>云浏览器就绪</h3>
              <p>发送网页任务或点击连接账号，这里将实时呈现画面。</p>
            </div>
            <img id="lw-img" class="hidden" alt="云浏览器实时画面" draggable="false">
            <textarea id="lw-kbd-proxy" aria-label="云浏览器键盘输入代理" autocapitalize="off" autocomplete="off" autocorrect="off" spellcheck="false"></textarea>
            <div id="lw-cursor-halo" class="hidden" aria-hidden="true">
              <svg viewBox="0 0 16 16" fill="none"><path d="M3 2l10 5.5-4.4 1.1L7.2 13 3 2Z" fill="#121215" stroke="#ffffff" stroke-width="1.1" stroke-linejoin="round"/></svg>
            </div>
          </div>

          <div class="lw-replay-banner hidden" id="lw-replay-banner">
            <span id="lw-replay-txt">回看第 1 步</span>
          </div>
          <button type="button" class="lw-apr-banner hidden" id="lw-approval-banner">
            <span class="sdot warn pulse"></span>
            <span>等待你的安全确认 · 返回对话处理</span>
          </button>

          <!-- Tiny unobtrusive touch-fallback paste popover icon -->
          <button type="button" class="lw-paste-fab hidden" id="btn-lw-paste-fab" title="粘贴文本" aria-label="粘贴文本">
            <svg class="ico ico-xs" viewBox="0 0 24 24"><rect x="8" y="2" width="8" height="4" rx="1"/><path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"/></svg>
          </button>
          <div class="lw-paste-pop hidden" id="lw-paste-pop">
            <input id="lw-paste-in" type="text" placeholder="粘贴或输入文本后回车" autocomplete="off">
            <button type="button" class="btn btn-ink btn-sm" id="btn-lw-paste-send">输入</button>
          </div>
        </div>

        <footer class="lw-scrubber hidden" id="lw-scrubber">
          <div class="sc-btns">
            <button type="button" class="sc-btn" id="btn-sc-prev" title="上一步" aria-label="上一步">
              <svg class="ico ico-sm" viewBox="0 0 24 24"><path d="m15 6-6 6 6 6"/></svg>
            </button>
            <button type="button" class="sc-btn" id="btn-sc-next" title="下一步" aria-label="下一步">
              <svg class="ico ico-sm" viewBox="0 0 24 24"><path d="m9 6 6 6-6 6"/></svg>
            </button>
          </div>
          <div class="sc-track-wrap">
            <div class="sc-track-meta">
              <span class="sc-label" id="sc-label">画面快照</span>
              <span class="num" id="sc-counter">0 / 0</span>
            </div>
            <div class="sc-rail" id="sc-rail">
              <div class="sc-rail-bg"></div>
              <div class="sc-rail-fill" id="sc-fill" style="width:0%;"></div>
              <div class="sc-dots" id="sc-dots"></div>
            </div>
          </div>
          <button type="button" class="sc-anchor" id="btn-sc-anchor">
            <span class="sdot" id="sc-anchor-dot"></span>
            <span id="sc-anchor-txt">最新</span>
          </button>
        </footer>
      </div>
    </aside>
  </div>
</div>

<!-- Modal: Connect Account (custom picker) -->
<div id="modal-account" class="modal-scrim hidden" role="dialog" aria-modal="true">
  <div class="modal-card">
    <div class="modal-head">
      <h2>连接新账号</h2>
      <button type="button" class="icon-btn" data-close="modal-account" aria-label="关闭"><svg class="ico ico-sm" viewBox="0 0 24 24"><path d="M18 6 6 18M6 6l12 12"/></svg></button>
    </div>
    <form id="form-account">
      <div class="modal-row">
        <label class="field-label">目标平台</label>
        <div class="cp-wrap" id="cp-acc-site"></div>
      </div>
      <div class="modal-row">
        <label class="field-label" for="acc-label">账号备注</label>
        <input id="acc-label" class="input" placeholder="例如：品牌主号">
      </div>
      <div class="modal-row grid-2">
        <div>
          <label class="field-label">桌面环境</label>
          <div class="seg-group" id="seg-acc-os" style="width:100%;">
            <button type="button" class="seg-btn active" data-os="macos" style="flex:1;">macOS</button>
            <button type="button" class="seg-btn" data-os="windows" style="flex:1;">Windows</button>
          </div>
        </div>
        <div>
          <label class="field-label" for="acc-proxy">独立代理（选填）</label>
          <input id="acc-proxy" class="input" placeholder="http://user:pass@ip:port">
        </div>
      </div>
      <div class="modal-row">
        <label class="field-label" for="acc-user">可选凭据（仅存本机密库）</label>
        <div class="grid-2" style="gap:8px;">
          <input id="acc-user" class="input" placeholder="用户名 / 邮箱" autocomplete="off">
          <input id="acc-pass" class="input" type="password" placeholder="留空则扫码登录" autocomplete="new-password">
        </div>
      </div>
      <div class="modal-foot">
        <button type="button" class="btn" data-close="modal-account">取消</button>
        <button type="submit" class="btn btn-ink">打开登录视窗</button>
      </div>
    </form>
  </div>
</div>

<!-- Modal: Create Autopilot Pulse (custom picker) -->
<div id="modal-pulse" class="modal-scrim hidden" role="dialog" aria-modal="true">
  <div class="modal-card">
    <div class="modal-head">
      <h2>新建定时巡航</h2>
      <button type="button" class="icon-btn" data-close="modal-pulse" aria-label="关闭"><svg class="ico ico-sm" viewBox="0 0 24 24"><path d="M18 6 6 18M6 6l12 12"/></svg></button>
    </div>
    <form id="form-pulse">
      <div class="modal-row">
        <label class="field-label">目标平台</label>
        <div class="cp-wrap" id="cp-pulse-site"></div>
      </div>
      <div class="modal-row">
        <label class="field-label" for="pulse-goal">巡航目标</label>
        <input id="pulse-goal" class="input" placeholder="例如：巡检最新评论与私信" required>
      </div>
      <div class="modal-row grid-3">
        <div>
          <label class="field-label" for="pulse-iv">间隔（分）</label>
          <input id="pulse-iv" class="input num" type="number" min="5" value="30">
        </div>
        <div>
          <label class="field-label" for="pulse-h0">开始（时）</label>
          <input id="pulse-h0" class="input num" type="number" min="0" max="23" value="9">
        </div>
        <div>
          <label class="field-label" for="pulse-h1">结束（时）</label>
          <input id="pulse-h1" class="input num" type="number" min="1" max="24" value="22">
        </div>
      </div>
      <div class="modal-foot">
        <button type="button" class="btn" data-close="modal-pulse">取消</button>
        <button type="submit" class="btn btn-ink">创建</button>
      </div>
    </form>
  </div>
</div>

<!-- Command Palette (Cmd/Ctrl+K) -->
<div id="cmd-modal" class="modal-scrim hidden" role="dialog" aria-modal="true">
  <div class="modal-card cmd-card">
    <div class="cmd-top">
      <svg class="ico ico-sm" viewBox="0 0 24 24" style="color:var(--ink-3);"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg>
      <input id="cmd-in" type="text" placeholder="搜索命令或空间…" autocomplete="off">
      <span class="kbd">ESC</span>
    </div>
    <div class="cmd-list" id="cmd-list"></div>
  </div>
</div>

<div id="toast-wrap" aria-live="polite"></div>

<script>
(() => {{
  const INITIAL = {init_js};
  const CSRF = {{ 'X-Sky-Workspace': '1' }};

  const savedSplit = (() => {{
    try {{
      const v = Number(localStorage.getItem('sky_split_pct'));
      return (v >= 32 && v <= 64) ? v : 38;
    }} catch (_e) {{ return 38; }}
  }})();

  const savedRailPref = (() => {{
    try {{ return localStorage.getItem('sky_rail_open'); }} catch (_e) {{ return null; }}
  }})();

  const S = {{
    auth: Boolean(INITIAL.authenticated),
    user: null,
    gate: INITIAL.gate || {{ mode: 'owner_only' }},
    turboMode: Boolean(INITIAL.turbo_mode),
    memory: {{ brand_voice: '', rules_md: '', webhook_url: '', turbo_mode: Boolean(INITIAL.turbo_mode) }},
    memoryLoaded: false,
    space: 'chat', // 'chat' | 'identities' | 'autopilot' | 'memory'
    threads: [],
    activeThreadId: null,
    renamingTid: null,
    messages: [],
    approvals: [],
    keyframes: [],
    accounts: [],
    pulses: [],
    platforms: [],
    scopeMode: 'single', // 'single' | 'matrix'
    selectedAccount: '',
    threadStatus: 'idle',
    stage: {{ open: false, mode: 'idle', current_url: '', domain: '', title: '', width: 1152, height: 920, chrome_top_px: 0, has_live_frame: false }},
    showBrowserChrome: false,
    splitOpen: false,
    splitPct: savedSplit,
    railOpen: savedRailPref !== null ? (savedRailPref === '1') : (window.innerWidth >= 1180),
    stageFull: false,
    replayIdx: null,
    editingUrl: false,
    kbdFocused: false,
    imeComposing: false,
    expandedActivity: new Set(),
    seenMsgIds: new Set(),
    liveActivityText: '',
    sse: null,
    pollToken: 0,
    pollRunning: false,
    pollAbort: null,
    inputQueue: Promise.resolve(),
    inputRefreshTimer: null,
    pendingTextBuf: '',
    pendingTextTimer: null,
    frameSeq: 0,
    lastBlobUrl: null,
    hasDecodedFrame: false,
    blobGen: 0,
    cmdIdx: 0,
    accSite: '',
    accOs: 'macos',
    pulseSite: '',
    pointer: {{ down: false, trace: [], hover: [], downTs: 0, lastTs: 0, lastHover: 0 }},
    cursor: {{ x: null, y: null, shape: 'default' }},
    modalTrigger: null,
  }};

  const $ = (id) => document.getElementById(id);
  const KEY_MAP = {{
    Enter: 'Enter',
    Backspace: 'BackSpace',
    Tab: 'Tab',
    Escape: 'Escape',
    ArrowUp: 'Up',
    ArrowDown: 'Down',
    ArrowLeft: 'Left',
    ArrowRight: 'Right',
    Delete: 'Delete',
    Home: 'Home',
    End: 'End',
    PageUp: 'Page_Up',
    PageDown: 'Page_Down',
  }};

  function esc(v) {{
    return String(v ?? '').replace(/[&<>"']/g, (c) => ({{ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }}[c]));
  }}

  function timeGreeting() {{
    const h = new Date().getHours();
    if (h >= 5 && h < 12) return '早上好';
    if (h >= 12 && h < 18) return '下午好';
    return '晚上好';
  }}

  function toast(msg) {{
    const w = $('toast-wrap');
    while (w.children.length >= 1) w.firstElementChild.remove();
    const el = document.createElement('div');
    el.className = 'toast';
    el.textContent = msg;
    w.appendChild(el);
    setTimeout(() => {{
      el.style.opacity = '0';
      el.style.transition = 'opacity 180ms';
      setTimeout(() => el.remove(), 190);
    }}, 1700);
  }}

  async function api(url, opts = {{}}) {{
    const method = (opts.method || 'GET').toUpperCase();
    const headers = Object.assign({{}}, opts.headers || {{}});
    if (method !== 'GET' && method !== 'HEAD') {{
      headers['Content-Type'] = 'application/json';
      Object.assign(headers, CSRF);
    }}
    const r = await fetch(url, {{
      method,
      headers,
      body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
      credentials: 'same-origin',
    }});
    const txt = await r.text();
    let data = {{}};
    try {{ data = txt ? JSON.parse(txt) : {{}}; }} catch (_e) {{ data = {{ raw: txt }}; }}
    if (!r.ok) {{
      if (r.status === 401) {{
        S.auth = false;
        showGate();
      }}
      throw new Error(data.error || r.statusText || '请求失败');
    }}
    return data;
  }}

  function monogramText(label, site) {{
    const src = String(label || site || 'S').trim();
    const ascii = src.replace(/[^a-zA-Z0-9]/g, '');
    if (ascii.length >= 2) return ascii.slice(0, 2).toUpperCase();
    return src.slice(0, 1).toUpperCase() || 'S';
  }}

  function hostOf(url) {{
    try {{ return new URL(url).hostname.replace(/^www\\./, ''); }}
    catch (_e) {{ return String(url || '').replace(/^https?:\\/\\//, '').split('/')[0]; }}
  }}

  const _CLIENT_KV_ZH = {{
    status: '状态', state: '状态', name: '姓名', customer_name: '姓名', 'customer name': '姓名',
    phone: '电话', telephone: '电话', email: '邮箱', 'e-mail': '邮箱', 'email address': '邮箱',
    size: '规格', 'pizza size': '规格', notes: '备注', note: '备注', comments: '备注',
    'delivery instructions': '配送备注', url: '链接', title: '标题', summary: '摘要',
  }};
  const _CLIENT_VAL_ZH = {{
    true: '是', false: '否', yes: '是', no: '否', none: '无', null: '无', 'n/a': '无',
    small: '小号', medium: '中号', large: '大号',
    submitted: '已提交', completed: '已完成', done: '已完成', pending: '等待中',
    ready_for_confirmation: '待确认', blocked: '已拦截', failed: '未完成',
  }};
  function formatHumanValue(v) {{
    if (v === true) return '是';
    if (v === false) return '否';
    if (v === null || v === undefined || v === '') return '—';
    if (Array.isArray(v)) return v.map(formatHumanValue).filter((x) => x && x !== '—').join('、') || '—';
    if (typeof v === 'object') {{
      const parts = [];
      Object.entries(v).forEach(([k, val]) => {{
        const low = String(k || '').toLowerCase().replace(/_/g, ' ').trim();
        const fv = formatHumanValue(val);
        if (!fv || fv === '—') return;
        const zh = _CLIENT_KV_ZH[low] || (!/[a-z]/i.test(k) ? k : '');
        parts.push(zh ? `${{zh}}：${{fv}}` : fv);
      }});
      return parts.join('；') || '—';
    }}
    const s = String(v).trim();
    const mapped = _CLIENT_VAL_ZH[s.toLowerCase()];
    return mapped || s;
  }}

  // Safe Markdown Renderer
  function renderMd(raw) {{
    const src = String(raw || '');
    if (!src.trim()) return '';
    const blocks = src.split(/(```[a-zA-Z0-9_-]*\\n[\\s\\S]*?```)/g);
    return blocks.map((blk) => {{
      const mc = blk.match(/^```([a-zA-Z0-9_-]*)\\n([\\s\\S]*?)```$/);
      if (mc) {{
        return `<div class="code-blk"><div class="code-blk-head"><span>${{esc(mc[1] || 'code')}}</span><button type="button" class="btn btn-quiet btn-sm" style="height:22px;padding:0 7px;font-size:11px;" data-copy-code="${{encodeURIComponent(mc[2])}}">复制</button></div><pre><code>${{esc(mc[2].replace(/\\n$/, ''))}}</code></pre></div>`;
      }}
      const lines = blk.split('\\n');
      let h = '', inUl = false, inOl = false, inTbl = false;
      const close = () => {{
        if (inUl) {{ h += '</ul>'; inUl = false; }}
        if (inOl) {{ h += '</ol>'; inOl = false; }}
        if (inTbl) {{ h += '</tbody></table>'; inTbl = false; }}
      }};
      const inl = (s) => esc(s)
        .replace(/`([^`]+)`/g, '<code>$1</code>')
        .replace(/\\*\\*([^*]+)\\*\\*/g, '<strong>$1</strong>')
        .replace(/(https?:\\/\\/[^\\s<]+)/g, '<a href="$1" target="_blank" rel="noopener" style="text-decoration:underline;text-underline-offset:2px;">$1</a>');
      for (const rl of lines) {{
        const ln = rl.trimEnd();
        if (!ln.trim()) {{ close(); continue; }}
        if (/^\\|.*\\|$/.test(ln.trim())) {{
          if (/^\\|[\\s:\\-|]+\\|$/.test(ln.trim())) continue;
          const cells = ln.trim().slice(1, -1).split('|').map((c) => c.trim());
          if (!inTbl) {{
            close();
            h += '<table><thead><tr>' + cells.map((c) => `<th>${{inl(c)}}</th>`).join('') + '</tr></thead><tbody>';
            inTbl = true;
          }} else {{
            h += '<tr>' + cells.map((c) => `<td>${{inl(c)}}</td>`).join('') + '</tr>';
          }}
          continue;
        }}
        if (/^###\\s+/.test(ln)) {{ close(); h += `<h4>${{inl(ln.replace(/^###\\s+/, ''))}}</h4>`; continue; }}
        if (/^##?\\s+/.test(ln)) {{ close(); h += `<h3>${{inl(ln.replace(/^##?\\s+/, ''))}}</h3>`; continue; }}
        if (/^>\\s?/.test(ln)) {{ close(); h += `<blockquote>${{inl(ln.replace(/^>\\s?/, ''))}}</blockquote>`; continue; }}
        if (/^[-*]\\s+/.test(ln)) {{
          if (inOl) {{ h += '</ol>'; inOl = false; }}
          if (inTbl) {{ h += '</tbody></table>'; inTbl = false; }}
          if (!inUl) {{ h += '<ul>'; inUl = true; }}
          h += `<li>${{inl(ln.replace(/^[-*]\\s+/, ''))}}</li>`;
          continue;
        }}
        const mo = ln.match(/^(\\d+)\\.\\s+(.*)$/);
        if (mo) {{
          if (inUl) {{ h += '</ul>'; inUl = false; }}
          if (inTbl) {{ h += '</tbody></table>'; inTbl = false; }}
          if (!inOl) {{
            const startAttr = Number(mo[1]) > 1 ? ` start="${{Number(mo[1])}}"` : '';
            h += `<ol${{startAttr}}>`;
            inOl = true;
          }}
          h += `<li>${{inl(mo[2])}}</li>`;
          continue;
        }}
        close();
        h += `<p>${{inl(ln)}}</p>`;
      }}
      close();
      return h;
    }}).join('');
  }}

  // ===== Theme (Instant Zero-Flicker Swap) =====
  function setTheme(t) {{
    const eff = t === 'dark' ? 'dark' : 'light';
    const root = document.documentElement;
    root.classList.add('theme-switching');
    root.setAttribute('data-theme', eff);
    void root.offsetHeight;
    requestAnimationFrame(() => root.classList.remove('theme-switching'));
    const sun = '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>';
    const moon = '<path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8Z"/>';
    if ($('ico-theme')) $('ico-theme').innerHTML = eff === 'dark' ? moon : sun;
    if ($('ico-theme-rail')) $('ico-theme-rail').innerHTML = eff === 'dark' ? moon : sun;
    try {{ localStorage.setItem('sky_muse_theme', eff); }} catch (_e) {{}}
  }}
  (function initTheme() {{
    let saved = 'light';
    try {{ saved = localStorage.getItem('sky_muse_theme') || 'light'; }} catch (_e) {{}}
    setTheme(saved);
  }})();
  function toggleTheme() {{
    const cur = document.documentElement.getAttribute('data-theme') || 'light';
    setTheme(cur === 'dark' ? 'light' : 'dark');
  }}

  // ===== Custom Picker Component =====
  function mountPicker(containerId, items, currentVal, onSelect) {{
    const wrap = $(containerId);
    if (!wrap) return;
    const list = Array.isArray(items) && items.length ? items : [{{ value: 'xiaohongshu.com', label: '小红书' }}];
    const picked = list.find((x) => x.value === currentVal) || list[0];
    wrap.innerHTML = `<button type="button" class="cp-trigger" aria-haspopup="listbox" aria-expanded="false">
      <span>${{esc(picked.label)}}</span>
      <svg class="ico ico-xs" viewBox="0 0 24 24" style="color:var(--ink-3);"><path d="m6 9 6 6 6-6"/></svg>
    </button>
    <div class="cp-menu hidden" role="listbox">
      ${{list.map((it) => `<button type="button" class="cp-opt ${{it.value === picked.value ? 'sel' : ''}}" role="option" data-val="${{esc(it.value)}}">
        <span>${{esc(it.label)}}</span>
        ${{it.value === picked.value ? '<svg class="ico ico-xs" viewBox="0 0 24 24"><path d="m5 12 5 5L20 7"/></svg>' : ''}}
      </button>`).join('')}}
    </div>`;
    const btn = wrap.querySelector('.cp-trigger');
    const menu = wrap.querySelector('.cp-menu');
    btn.addEventListener('click', (e) => {{
      e.stopPropagation();
      const willOpen = menu.classList.contains('hidden');
      document.querySelectorAll('.cp-menu').forEach((m) => m.classList.add('hidden'));
      menu.classList.toggle('hidden', !willOpen);
      btn.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
    }});
    menu.querySelectorAll('.cp-opt').forEach((opt) => {{
      opt.addEventListener('click', (e) => {{
        e.stopPropagation();
        const v = opt.dataset.val;
        menu.classList.add('hidden');
        onSelect(v);
        mountPicker(containerId, list, v, onSelect);
      }});
    }});
  }}

  // ===== Gate =====
  function showGate() {{
    stopPolling();
    closeSSE();
    $('app-shell').classList.add('hidden');
    $('gate-screen').classList.remove('hidden');
    $('gate-desc').textContent = (S.gate && S.gate.mode === 'invite_only')
      ? '请输入主人口令或受邀令牌'
      : '请输入访问口令进入工作台';
    setTimeout(() => $('gate-secret').focus(), 40);
  }}
  $('gate-form').addEventListener('submit', async (e) => {{
    e.preventDefault();
    $('gate-err').textContent = '';
    try {{
      await api('/api/v1/workspace/auth/login', {{ method: 'POST', body: {{ secret: $('gate-secret').value.trim() }} }});
      $('gate-secret').value = '';
      S.auth = true;
      if (location.pathname === '/console' || location.pathname === '/canvas') {{
        location.reload();
        return;
      }}
      await bootstrap();
    }} catch (err) {{
      $('gate-err').textContent = err.message || '口令无效';
    }}
  }});

  // ===== Bootstrap =====
  async function bootstrap() {{
    const d = await api('/api/v1/workspace/bootstrap');
    if (!d.authenticated) {{
      S.gate = d.gate || {{ mode: 'owner_only' }};
      showGate();
      return;
    }}
    S.auth = true;
    S.user = d.user;
    S.gate = d.gate || {{ mode: 'owner_only' }};
    S.turboMode = Boolean(d.turbo_mode || (d.memory && d.memory.turbo_mode));
    if (d.memory) {{
      S.memory = {{
        brand_voice: String(d.memory.brand_voice || ''),
        rules_md: String(d.memory.rules_md || ''),
        webhook_url: String(d.memory.webhook_url || ''),
        turbo_mode: Boolean(S.turboMode),
      }};
    }}
    syncTurboUI();
    S.threads = d.threads || [];
    S.accounts = d.accounts || [];
    S.pulses = d.pulses || [];
    S.platforms = d.platforms || [];
    S.stage = d.stage || {{ open: false, mode: 'idle' }};
    if (!S.accSite && S.platforms.length) S.accSite = S.platforms[0].site;
    if (!S.pulseSite && S.platforms.length) S.pulseSite = S.platforms[0].site;

    $('gate-screen').classList.add('hidden');
    $('app-shell').classList.remove('hidden');
    $('hero-greeting').textContent = `${{timeGreeting()}}，今天想推进哪件事？`;

    document.documentElement.style.setProperty('--split-pct', `${{S.splitPct}}%`);
    refreshScopePicker();
    refreshModalPickers();
    renderRail();
    if (!S.activeThreadId || !S.threads.some((t) => t.id === S.activeThreadId)) {{
      S.activeThreadId = S.threads[0] ? S.threads[0].id : null;
    }}
    if (S.activeThreadId) {{
      await loadThread(S.activeThreadId);
    }} else {{
      syncLayout();
      renderChat();
    }}
  }}

  function refreshModalPickers() {{
    const pItems = S.platforms.map((p) => ({{ value: p.site, label: p.label }}));
    mountPicker('cp-acc-site', pItems, S.accSite, (v) => {{ S.accSite = v; }});
    mountPicker('cp-pulse-site', pItems, S.pulseSite, (v) => {{ S.pulseSite = v; }});
  }}

  function activeThreadProfile() {{
    if (S.scopeMode === 'matrix') return '';
    if (S.selectedAccount) return S.selectedAccount;
    const t = S.threads.find((x) => x.id === S.activeThreadId);
    return (t && t.active_profile) ? t.active_profile : '';
  }}

  function cleanTitleFallback(raw) {{
    const s = String(raw || '').replace(/https?:\\/\\/(?:www\\.)?/gi, '').replace(/\\s+/g, ' ').trim();
    return s.length <= 24 ? s : (s.slice(0, 23).trimEnd() + '…');
  }}

  function refreshScopePicker() {{
    const validAccts = S.accounts || [];
    if (S.scopeMode === 'matrix' && validAccts.length < 2) {{
      S.scopeMode = 'single';
    }}
    const effAcct = activeThreadProfile();
    const chipLbl = S.scopeMode === 'matrix'
      ? `多账号矩阵 (${{validAccts.length}})`
      : (validAccts.find((a) => a.id === effAcct)?.label ? `@${{validAccts.find((a) => a.id === effAcct).label}}` : '默认浏览器');
    $('acct-chip-lbl').textContent = chipLbl;

    const pop = $('pop-acct');
    let html = `<button type="button" class="pop-item" data-pick-scope="single" data-pick-acct="">
      <svg class="ico ico-sm" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M3 12h18"/></svg>
      <span>默认浏览器</span>
      ${{S.scopeMode === 'single' && !S.selectedAccount ? '<small>当前</small>' : ''}}
    </button>`;
    if (validAccts.length) {{
      html += '<div class="pop-sep"></div>';
      html += validAccts.map((a) => `<button type="button" class="pop-item" data-pick-scope="single" data-pick-acct="${{esc(a.id)}}">
        <span class="sdot ${{a.health === 'ready' ? 'ok' : (a.health === 'attention' ? 'warn' : '')}}"></span>
        <span>@${{esc(a.label)}}</span>
        <small>${{S.scopeMode === 'single' && S.selectedAccount === a.id ? '当前' : esc(a.platform_label)}}</small>
      </button>`).join('');
    }}
    if (validAccts.length >= 2) {{
      html += `<div class="pop-sep"></div>
      <button type="button" class="pop-item" data-pick-scope="matrix" data-pick-acct="">
        <svg class="ico ico-sm" viewBox="0 0 24 24"><rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/></svg>
        <span>多账号矩阵 (${{validAccts.length}})</span>
        ${{S.scopeMode === 'matrix' ? '<small>当前</small>' : ''}}
      </button>`;
    }}
    html += '<div class="pop-sep"></div><button type="button" class="pop-item" id="pi-acct-add"><svg class="ico ico-sm" viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></svg><span>连接新账号</span></button>';
    pop.innerHTML = html;
    pop.querySelectorAll('[data-pick-scope]').forEach((b) => {{
      b.addEventListener('click', () => {{
        S.scopeMode = b.dataset.pickScope;
        S.selectedAccount = b.dataset.pickAcct || '';
        pop.classList.add('hidden');
        refreshScopePicker();
      }});
    }});
    const addBtn = $('pi-acct-add');
    if (addBtn) addBtn.addEventListener('click', () => {{ pop.classList.add('hidden'); openModal('modal-account'); }});
  }}

  // ===== Whisper Collapsible Rail & Spaces =====
  function isOverlayMode() {{
    return window.innerWidth < 1180 || S.splitOpen;
  }}

  function syncRailState() {{
    const shell = $('app-shell');
    const overlay = isOverlayMode();
    shell.classList.toggle('rail-overlay', overlay);
    if (overlay) {{
      shell.classList.toggle('rail-open', S.railOpen);
      shell.classList.toggle('rail-collapsed', false);
      $('rail-scrim').classList.toggle('hidden', !S.railOpen);
    }} else {{
      shell.classList.toggle('rail-open', false);
      shell.classList.toggle('rail-collapsed', !S.railOpen);
      $('rail-scrim').classList.add('hidden');
    }}
    $('btn-rail-toggle').classList.toggle('hidden', !overlay && S.railOpen);
    $('btn-theme').classList.toggle('hidden', !overlay && S.railOpen);
    $('btn-new-top').classList.toggle('hidden', S.space !== 'chat' || (!overlay && S.railOpen));
  }}

  function toggleRail(force) {{
    S.railOpen = force !== undefined ? Boolean(force) : !S.railOpen;
    if (!isOverlayMode()) {{
      try {{ localStorage.setItem('sky_rail_open', S.railOpen ? '1' : '0'); }} catch (_e) {{}}
    }}
    syncRailState();
  }}

  async function switchSpace(space) {{
    S.space = space;
    if (isOverlayMode()) S.railOpen = false;
    document.querySelectorAll('.space-tab').forEach((b) => b.classList.toggle('active', b.dataset.space === space));
    const inChat = space === 'chat';
    $('chat-scroll').classList.toggle('hidden', !inChat);
    $('composer-region').classList.toggle('hidden', !inChat);
    $('space-view').classList.toggle('hidden', inChat);
    if (inChat) {{
      syncLayout();
      renderChat();
    }} else if (space === 'identities') {{
      renderIdentitiesSpace();
    }} else if (space === 'autopilot') {{
      renderAutopilotSpace();
    }} else if (space === 'memory') {{
      await loadAndRenderMemorySpace();
    }}
    syncRailState();
    syncTopbarTitle();
  }}

  function syncTopbarTitle() {{
    if (S.space !== 'chat') {{ $('tb-title').textContent = ''; return; }}
    const t = S.threads.find((x) => x.id === S.activeThreadId);
    const hasMsgs = S.messages.length > 0;
    $('tb-title').textContent = (hasMsgs && t && t.title && t.title !== '新对话') ? t.title : '';
  }}

  function toEpochSec(v) {{
    if (v === null || v === undefined || v === '') return 0;
    if (typeof v === 'number' && !Number.isNaN(v)) return v > 1e12 ? v / 1000 : v;
    const s = String(v).trim();
    const num = Number(s);
    if (!Number.isNaN(num) && num > 0) return num > 1e12 ? num / 1000 : num;
    const iso = /^\\d{{4}}-\\d{{2}}-\\d{{2}} \\d{{2}}:\\d{{2}}/.test(s) ? (s.replace(' ', 'T') + 'Z') : s;
    const parsed = Date.parse(iso);
    return Number.isNaN(parsed) ? 0 : parsed / 1000;
  }}

  function cleanWindowTitle(raw) {{
    let t = String(raw || '').trim();
    if (!t) return '';
    t = t.replace(/\\s*[\\-—–|·]\\s*(?:camoucat|camoufox|mozilla firefox|firefox|google chrome|chromium)\\s*$/i, '').trim();
    if (/^(?:camoucat|camoufox|mozilla firefox|firefox|google chrome|chromium|chrome|new tab|about:blank|无标题|新标签页)$/i.test(t)) return '';
    return t;
  }}

  function groupThreads(list) {{
    const now = Date.now() / 1000;
    const pinned = [], today = [], earlier = [];
    list.forEach((t) => {{
      if (t.pinned) {{ pinned.push(t); return; }}
      const ts = toEpochSec(t.updated_at || t.created_at);
      if (!ts || (now - ts) < 86400) today.push(t);
      else earlier.push(t);
    }});
    return [
      {{ label: '置顶', items: pinned }},
      {{ label: '今天', items: today }},
      {{ label: '较早', items: earlier }},
    ].filter((g) => g.items.length > 0);
  }}

  function renderRail() {{
    $('cnt-accts').textContent = S.accounts.length ? String(S.accounts.length) : '';
    $('cnt-pulses').textContent = S.pulses.filter((p) => p.status === 'active').length ? String(S.pulses.filter((p) => p.status === 'active').length) : '';
    const box = $('rail-threads');
    const groups = groupThreads(S.threads);
    if (!groups.length) {{
      box.innerHTML = '<div class="rail-empty">暂无对话</div>';
      return;
    }}
    box.innerHTML = groups.map((g) => `<div>
      <div class="thr-group-lbl">${{esc(g.label)}}</div>
      ${{g.items.map((t) => {{
        const act = (S.space === 'chat' && t.id === S.activeThreadId) ? 'active' : '';
        const dotCls = (t.status === 'running' || t.status === 'streaming') ? 'ok pulse'
          : (t.status === 'awaiting_approval' ? 'warn pulse'
          : (t.status === 'done' ? 'ok'
          : (t.status === 'error' ? 'err' : (t.status === 'blocked' ? 'warn' : ''))));
        if (S.renamingTid === t.id) {{
          return `<div class="thr-row ${{act}}">
            <input type="text" class="thr-rename-in" id="thr-rn-${{t.id}}" value="${{esc(t.title || '')}}" aria-label="重命名对话">
          </div>`;
        }}
        return `<div class="thr-row ${{act}}">
          <button type="button" class="thr-row-main" data-tid="${{t.id}}">
            <span class="sdot ${{dotCls}}"></span>
            <span class="thr-row-title">${{esc(t.title || '新对话')}}</span>
          </button>
          <span class="thr-actions">
            <button type="button" class="thr-act-btn" data-ren-tid="${{t.id}}" title="重命名" aria-label="重命名">
              <svg class="ico ico-xs" viewBox="0 0 24 24"><path d="M12 20h9M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/></svg>
            </button>
            <button type="button" class="thr-act-btn del" data-del-tid="${{t.id}}" title="删除" aria-label="删除">
              <svg class="ico ico-xs" viewBox="0 0 24 24"><path d="M18 6 6 18M6 6l12 12"/></svg>
            </button>
          </span>
        </div>`;
      }}).join('')}}
    </div>`).join('');

    box.querySelectorAll('[data-tid]').forEach((b) => {{
      b.addEventListener('click', async () => {{
        const tid = Number(b.dataset.tid);
        if (isOverlayMode()) S.railOpen = false;
        S.space = 'chat';
        document.querySelectorAll('.space-tab').forEach((x) => x.classList.toggle('active', x.dataset.space === 'chat'));
        $('chat-scroll').classList.remove('hidden');
        $('composer-region').classList.remove('hidden');
        $('space-view').classList.add('hidden');
        await loadThread(tid);
      }});
    }});
    box.querySelectorAll('[data-ren-tid]').forEach((b) => {{
      b.addEventListener('click', (e) => {{
        e.stopPropagation();
        S.renamingTid = Number(b.dataset.renTid);
        renderRail();
        const inp = $('thr-rn-' + S.renamingTid);
        if (inp) {{
          inp.focus();
          inp.select();
          const commit = async () => {{
            const nextTitle = inp.value.trim();
            const targetId = S.renamingTid;
            S.renamingTid = null;
            if (nextTitle) {{
              try {{
                await api('/api/v1/workspace/threads', {{ method: 'POST', body: {{ action: 'rename', id: targetId, title: nextTitle }} }});
                const thr = S.threads.find((x) => x.id === targetId);
                if (thr) thr.title = nextTitle;
                syncTopbarTitle();
              }} catch (err) {{ toast(err.message); }}
            }}
            renderRail();
          }};
          inp.addEventListener('keydown', (ke) => {{
            if (ke.key === 'Enter') {{ ke.preventDefault(); commit(); }}
            else if (ke.key === 'Escape') {{ S.renamingTid = null; renderRail(); }}
          }});
          inp.addEventListener('blur', commit);
        }}
      }});
    }});
    box.querySelectorAll('[data-del-tid]').forEach((b) => {{
      b.addEventListener('click', async (e) => {{
        e.stopPropagation();
        const tid = Number(b.dataset.delTid);
        try {{
          await api('/api/v1/workspace/threads', {{ method: 'POST', body: {{ action: 'delete', id: tid }} }});
          S.threads = S.threads.filter((x) => x.id !== tid);
          if (S.activeThreadId === tid) {{
            if (!S.threads.length) {{
              const c = await api('/api/v1/workspace/threads', {{ method: 'POST', body: {{ action: 'create' }} }});
              S.threads = [c.thread];
            }}
            await loadThread(S.threads[0].id);
          }} else renderRail();
        }} catch (err) {{ toast(err.message); }}
      }});
    }});
  }}

  function renderIdentitiesSpace() {{
    const sv = $('space-view');
    const cards = S.accounts.map((a) => {{
      const osLbl = (a.os_fingerprint || 'macos').toLowerCase() === 'windows' ? 'Windows' : 'macOS';
      const dotCls = a.health === 'ready' ? 'ok' : (a.health === 'attention' ? 'warn' : '');
      const osIco = osLbl === 'Windows'
        ? '<svg class="ico ico-xs" viewBox="0 0 24 24"><rect x="3" y="3" width="8" height="8"/><rect x="13" y="3" width="8" height="8"/><rect x="3" y="13" width="8" height="8"/><rect x="13" y="13" width="8" height="8"/></svg>'
        : '<svg class="ico ico-xs" viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="12" rx="2"/><path d="M2 20h20"/></svg>';
      return `<article class="id-card">
        <div class="id-card-top">
          <div class="monogram">${{esc(monogramText(a.label, a.site))}}</div>
          <div style="min-width:0;flex:1;">
            <div class="id-name">${{esc(a.label)}}</div>
            <div class="id-meta"><span class="sdot ${{dotCls}}"></span><span>${{esc(a.health_label || (a.health === 'ready' ? '已就绪' : '待验证'))}}</span></div>
          </div>
        </div>
        <div class="id-badges">
          <span class="chip-meta">${{esc(a.platform_label || a.site)}}</span>
          <span class="chip-meta">${{osIco}}<span>${{osLbl}}</span></span>
        </div>
        <div class="id-card-foot">
          <button type="button" class="btn btn-sm" data-open-acct="${{esc(a.id)}}" data-site="${{esc(a.site)}}">打开云浏览器</button>
          <button type="button" class="btn btn-sm btn-danger-quiet" data-del-acct="${{esc(a.id)}}">移除</button>
        </div>
      </article>`;
    }}).join('');
    sv.innerHTML = `<div class="space-inner">
      <div class="space-hdr">
        <h2>账号空间</h2>
        ${{cards ? '<button type="button" class="btn btn-ink" id="sp-btn-connect">连接新账号</button>' : ''}}
      </div>
      ${{cards ? `<div class="space-cards">${{cards}}</div>` : `<div class="space-empty"><p>尚未连接任何托管账号，登录后会话将加密持久化保存。</p><button type="button" class="btn" id="sp-btn-connect-empty">连接第一个账号</button></div>`}}
    </div>`;
    const openAdd = () => openModal('modal-account');
    if ($('sp-btn-connect')) $('sp-btn-connect').addEventListener('click', openAdd);
    if ($('sp-btn-connect-empty')) $('sp-btn-connect-empty').addEventListener('click', openAdd);
    sv.querySelectorAll('[data-open-acct]').forEach((b) => {{
      b.addEventListener('click', async () => {{
        try {{
          const res = await api('/api/v1/workspace/stage/open', {{ method: 'POST', body: {{ account_id: b.dataset.openAcct, site: b.dataset.site }} }});
          S.stage = res.stage; S.splitOpen = true; S.replayIdx = null; S.frameSeq = 0;
          syncLayout();
        }} catch (err) {{ toast(err.message); }}
      }});
    }});
    sv.querySelectorAll('[data-del-acct]').forEach((b) => {{
      b.addEventListener('click', async () => {{
        try {{
          const res = await api('/api/v1/workspace/accounts/delete', {{ method: 'POST', body: {{ account_id: b.dataset.delAcct }} }});
          S.accounts = res.accounts || [];
          if (S.selectedAccount === b.dataset.delAcct) S.selectedAccount = '';
          refreshScopePicker(); renderRail(); renderIdentitiesSpace();
          toast('已移除账号');
        }} catch (err) {{ toast(err.message); }}
      }});
    }});
  }}

  function renderAutopilotSpace() {{
    const sv = $('space-view');
    const rows = S.pulses.map((p) => {{
      const active = p.status === 'active';
      return `<article class="pulse-card">
        <div class="pulse-main">
          <div class="pulse-goal">${{esc(p.goal)}}</div>
          <div class="pulse-sub">
            <span class="chip-meta">${{esc(p.platform_label || p.site)}}</span>
            <span>${{esc(p.window_label)}}</span>
            <span>每 ${{p.interval_min}} 分钟</span>
          </div>
        </div>
        <div class="pulse-ctrl">
          <button type="button" class="ios-switch" role="switch" aria-checked="${{active ? 'true' : 'false'}}" aria-label="切换巡航开关" data-pulse-id="${{p.id}}" data-pulse-next="${{active ? 'pause' : 'resume'}}"></button>
          <button type="button" class="icon-btn" data-pulse-del="${{p.id}}" title="停止" aria-label="停止">
            <svg class="ico ico-sm" viewBox="0 0 24 24"><path d="M18 6 6 18M6 6l12 12"/></svg>
          </button>
        </div>
      </article>`;
    }}).join('');
    sv.innerHTML = `<div class="space-inner">
      <div class="space-hdr">
        <h2>自动巡航</h2>
        ${{rows ? '<button type="button" class="btn btn-ink" id="sp-btn-pulse">新建巡航</button>' : ''}}
      </div>
      ${{rows ? `<div class="pulse-list">${{rows}}</div>` : `<div class="space-empty"><p>还没有定时巡航任务。可按活跃时段低打扰巡检动态、评论与线索。</p><button type="button" class="btn" id="sp-btn-pulse-empty">创建定时巡航</button></div>`}}
    </div>`;
    const openNew = () => openModal('modal-pulse');
    if ($('sp-btn-pulse')) $('sp-btn-pulse').addEventListener('click', openNew);
    if ($('sp-btn-pulse-empty')) $('sp-btn-pulse-empty').addEventListener('click', openNew);
    sv.querySelectorAll('[data-pulse-id]').forEach((sw) => {{
      sw.addEventListener('click', async () => {{
        try {{
          const res = await api('/api/v1/workspace/pulses', {{ method: 'POST', body: {{ action: sw.dataset.pulseNext, id: Number(sw.dataset.pulseId) }} }});
          S.pulses = res.pulses || [];
          renderRail(); renderAutopilotSpace();
        }} catch (err) {{ toast(err.message); }}
      }});
    }});
    sv.querySelectorAll('[data-pulse-del]').forEach((btn) => {{
      btn.addEventListener('click', async () => {{
        try {{
          const res = await api('/api/v1/workspace/pulses', {{ method: 'POST', body: {{ action: 'stop', id: Number(btn.dataset.pulseDel) }} }});
          S.pulses = res.pulses || [];
          renderRail(); renderAutopilotSpace();
          toast('已停止巡航');
        }} catch (err) {{ toast(err.message); }}
      }});
    }});
  }}

  async function loadAndRenderMemorySpace() {{
    const sv = $('space-view');
    try {{
      const memRes = await api('/api/v1/workspace/memory');
      const m = memRes.memory || memRes;
      S.memory = {{
        brand_voice: String(m.brand_voice || ''),
        rules_md: String(m.rules_md || ''),
        webhook_url: String(m.webhook_url || ''),
        turbo_mode: Boolean(m.turbo_mode),
      }};
      S.turboMode = Boolean(m.turbo_mode);
      syncTurboUI();
      S.memoryLoaded = true;
    }} catch (_e) {{
      S.memoryLoaded = false;
    }}
    const isOwner = !S.user || S.user.is_owner;
    if (isOwner) {{
      try {{
        const gRes = await api('/api/v1/workspace/gate');
        if (gRes.gate) S.gate = gRes.gate;
      }} catch (_e) {{}}
    }}
    renderMemorySpace();
  }}

  function renderMemorySpace() {{
    const sv = $('space-view');
    const isOwner = !S.user || S.user.is_owner;
    const isInv = (S.gate && S.gate.mode === 'invite_only');
    const invs = (S.gate && S.gate.invites) || [];
    const gateHtml = isOwner ? `<section class="space-section">
      <h3>访问门禁与邀请令牌</h3>
      <div class="modal-row">
        <label class="field-label">访问模式</label>
        <div class="seg-group">
          <button type="button" class="seg-btn ${{!isInv ? 'active' : ''}}" id="mem-gate-owner">仅主人自用</button>
          <button type="button" class="seg-btn ${{isInv ? 'active' : ''}}" id="mem-gate-invite">定向邀请</button>
        </div>
      </div>
      <div class="modal-row">
        <label class="field-label" for="mem-new-pw">更新主人口令</label>
        <div style="display:flex;gap:8px;">
          <input id="mem-new-pw" class="input" type="password" placeholder="至少 4 位">
          <button type="button" class="btn" id="mem-save-pw">更新</button>
        </div>
      </div>
      <div class="modal-row">
        <label class="field-label" for="mem-inv-label">签发邀请令牌</label>
        <div style="display:flex;gap:8px;">
          <input id="mem-inv-label" class="input" placeholder="成员备注">
          <button type="button" class="btn btn-ink" id="mem-create-inv">生成</button>
        </div>
        <div id="mem-inv-created" class="secret-pill hidden"></div>
        <div id="mem-inv-list" style="margin-top:8px;">
          ${{invs.map((i) => `<div class="inv-row">
            <span><strong>${{esc(i.label)}}</strong> <span class="mono" style="color:var(--ink-3);">${{esc(i.token_prefix)}}…</span></span>
            ${{i.revoked ? '<span style="color:var(--ink-3);">已撤销</span>' : `<button type="button" class="btn btn-quiet btn-sm" data-rev="${{esc(i.invite_id)}}">撤销</button>`}}
          </div>`).join('')}}
        </div>
      </div>
      <div style="display:flex;justify-content:flex-end;padding-top:8px;border-top:1px solid var(--hairline);">
        <button type="button" class="btn btn-danger-quiet btn-sm" id="mem-logout">退出登录</button>
      </div>
    </section>` : '';

    sv.innerHTML = `<div class="space-inner">
      <div class="space-hdr"><h2>记忆与偏好</h2></div>
      <section class="space-section">
        <h3>长期记忆与表达风格</h3>
        <div class="modal-row" style="display:flex;align-items:center;justify-content:space-between;gap:14px;padding-bottom:14px;margin-bottom:14px;border-bottom:1px solid var(--hairline);">
          <div style="min-width:0;">
            <div style="font-size:13px;font-weight:500;color:var(--ink);">⚡ 全自动执行与独立 AI 自审</div>
            <div style="font-size:12px;color:var(--ink-3);margin-top:2px;">开启后由独立 AI 自审并自动执行发帖、回复与资料保存；注销与支付仍需本人确认</div>
          </div>
          <button type="button" class="ios-switch" id="mem-turbo-switch" role="switch" aria-checked="${{S.turboMode ? 'true' : 'false'}}" aria-label="开启后由独立 AI 自审并自动执行发帖、回复与资料保存；注销与支付仍需本人确认"></button>
        </div>
        <form id="form-memory">
          <div class="modal-row">
            <label class="field-label" for="mem-voice">品牌口吻</label>
            <textarea id="mem-voice" class="input" placeholder="例如：克制、真诚、有实操细节，避免营销感与感叹号堆砌…">${{esc(S.memory.brand_voice)}}</textarea>
          </div>
          <div class="modal-row">
            <label class="field-label" for="mem-rules">常驻规则</label>
            <textarea id="mem-rules" class="input" style="min-height:92px;" placeholder="例如：所有外发内容先交由我确认；汇总数据时保留原始链接…">${{esc(S.memory.rules_md)}}</textarea>
          </div>
          <div class="modal-row">
            <label class="field-label" for="mem-webhook">Webhook 通知地址（选填）</label>
            <input id="mem-webhook" class="input mono" type="url" placeholder="https://…" value="${{esc(S.memory.webhook_url)}}">
          </div>
          <div style="display:flex;justify-content:flex-end;padding-top:4px;">
            <button type="submit" class="btn btn-ink">保存设定</button>
          </div>
        </form>
      </section>
      ${{gateHtml}}
    </div>`;

    if ($('mem-turbo-switch')) {{
      $('mem-turbo-switch').addEventListener('click', () => toggleTurboMode());
    }}

    $('form-memory').addEventListener('submit', async (e) => {{
      e.preventDefault();
      const payload = {{
        brand_voice: $('mem-voice').value.trim(),
        rules_md: $('mem-rules').value.trim(),
        webhook_url: $('mem-webhook').value.trim(),
        turbo_mode: S.turboMode,
      }};
      try {{
        const res = await api('/api/v1/workspace/memory', {{ method: 'POST', body: payload }});
        S.memory = res.memory || res || payload;
        if (typeof S.memory.turbo_mode === 'boolean') S.turboMode = S.memory.turbo_mode;
        syncTurboUI();
        toast('已保存记忆设定');
      }} catch (err) {{ toast(err.message); }}
    }});

    if (isOwner) {{
      $('mem-gate-owner').addEventListener('click', async () => {{
        const res = await api('/api/v1/workspace/gate', {{ method: 'POST', body: {{ mode: 'owner_only' }} }});
        S.gate = res.gate; renderMemorySpace();
      }});
      $('mem-gate-invite').addEventListener('click', async () => {{
        const res = await api('/api/v1/workspace/gate', {{ method: 'POST', body: {{ mode: 'invite_only' }} }});
        S.gate = res.gate; renderMemorySpace();
      }});
      $('mem-save-pw').addEventListener('click', async () => {{
        const pw = $('mem-new-pw').value.trim();
        if (pw.length < 4) {{ toast('至少 4 位'); return; }}
        try {{
          const res = await api('/api/v1/workspace/gate', {{ method: 'POST', body: {{ new_passcode: pw }} }});
          S.gate = res.gate; $('mem-new-pw').value = ''; toast('口令已更新');
        }} catch (err) {{ toast(err.message); }}
      }});
      $('mem-create-inv').addEventListener('click', async () => {{
        try {{
          const res = await api('/api/v1/workspace/gate', {{ method: 'POST', body: {{ action: 'create_invite', label: $('mem-inv-label').value.trim() || '受邀成员', max_uses: 3 }} }});
          S.gate = res.gate; $('mem-inv-label').value = '';
          renderMemorySpace();
          const bx = $('mem-inv-created');
          if (bx) {{
            bx.classList.remove('hidden');
            bx.innerHTML = `<span class="mono">${{esc(res.invite.token)}}</span><button type="button" class="btn btn-sm" id="btn-copy-inv">复制</button>`;
            $('btn-copy-inv').addEventListener('click', () => navigator.clipboard.writeText(res.invite.token).then(() => toast('已复制')));
          }}
        }} catch (err) {{ toast(err.message); }}
      }});
      sv.querySelectorAll('[data-rev]').forEach((b) => {{
        b.addEventListener('click', async () => {{
          const res = await api('/api/v1/workspace/gate', {{ method: 'POST', body: {{ action: 'revoke_invite', invite_id: b.dataset.rev }} }});
          S.gate = res.gate; renderMemorySpace();
        }});
      }});
      $('mem-logout').addEventListener('click', async () => {{
        await api('/api/v1/workspace/auth/logout', {{ method: 'POST', body: {{}} }});
        S.auth = false;
        showGate();
      }});
    }}
  }}

  // ===== Layout & Zero-Letterbox Studio Frame Sizing (with Safe Chrome-Top Trim) =====
  function activeCropTop() {{
    if (S.showBrowserChrome) return 0;
    const raw = Number((S.stage && S.stage.chrome_top_px) || 0);
    const natH = Number((S.stage && S.stage.height) || 920);
    if (!Number.isFinite(raw) || raw <= 0 || raw >= natH - 180) return 0;
    return Math.round(raw);
  }}

  function fitStageFrame() {{
    const stageEl = $('lw-stage');
    const shell = $('lw-frame-shell');
    const imgEl = $('lw-img');
    if (!stageEl || !shell) return;
    if (shell.classList.contains('is-empty')) {{
      shell.style.width = '';
      shell.style.height = '';
      return;
    }}
    const cs = getComputedStyle(stageEl);
    const padX = parseFloat(cs.paddingLeft) + parseFloat(cs.paddingRight);
    const padY = parseFloat(cs.paddingTop) + parseFloat(cs.paddingBottom);
    const availW = Math.max(120, stageEl.clientWidth - padX);
    const availH = Math.max(100, stageEl.clientHeight - padY);
    const natW = Number((S.stage && S.stage.width) || 1152);
    const natH = Number((S.stage && S.stage.height) || 920);
    const cropTop = activeCropTop();
    const visH = Math.max(100, natH - cropTop);
    const scale = Math.min(availW / natW, availH / visH);
    const shW = Math.floor(natW * scale);
    const shH = Math.floor(visH * scale);
    shell.style.width = shW + 'px';
    shell.style.height = shH + 'px';
    if (imgEl) {{
      if (cropTop > 0) {{
        imgEl.style.width = '100%';
        imgEl.style.height = (natH * scale).toFixed(2) + 'px';
        imgEl.style.top = (-cropTop * scale).toFixed(2) + 'px';
      }} else {{
        imgEl.style.width = '100%';
        imgEl.style.height = '100%';
        imgEl.style.top = '0px';
      }}
    }}
    updateCursorHalo();
  }}
  if (typeof ResizeObserver !== 'undefined') {{
    const ro = new ResizeObserver(() => fitStageFrame());
    ro.observe($('lw-stage'));
  }}

  function hasStageContent() {{
    const st = S.stage || {{}};
    return Boolean(st.open || st.has_live_frame || (S.keyframes && S.keyframes.length > 0));
  }}

  function isDirectInputAllowed() {{
    const mode = (S.stage && S.stage.mode) || 'idle';
    return S.replayIdx === null && (mode === 'interactive' || mode === 'takeover' || mode === 'onboarding' || mode === 'rescue');
  }}

  let _prevSplitOpen = false;
  function syncLayout() {{
    const empty = S.messages.length === 0;
    if (S.splitOpen && !_prevSplitOpen && isOverlayMode()) {{
      S.railOpen = false;
    }}
    _prevSplitOpen = S.splitOpen;
    $('conv-pane').classList.toggle('is-empty', empty && S.space === 'chat');
    $('app-shell').classList.toggle('split', S.splitOpen);
    $('live-pane').classList.toggle('fullscreen', S.stageFull);
    if ($('stage-scrim')) {{
      $('stage-scrim').classList.toggle('hidden', !(window.innerWidth <= 980 && S.splitOpen && !S.stageFull));
    }}
    syncRailState();
    syncTopbarTitle();

    const hasContent = hasStageContent();
    $('btn-reopen-live').classList.toggle('hidden', S.splitOpen || !hasContent);
    const rDot = $('reopen-dot');
    const st = S.stage || {{ mode: 'idle' }};
    const isActive = st.mode === 'observing' || st.mode === 'takeover' || st.mode === 'onboarding' || st.mode === 'rescue';
    rDot.className = 'sdot ' + (isActive ? 'ok pulse' : (st.mode === 'interactive' || st.mode === 'completed' ? 'ok' : ''));

    // Morph Send/Stop & Mid-Flight Steering Placeholder
    const busy = (S.threadStatus === 'running' || S.threadStatus === 'streaming' || S.threadStatus === 'awaiting_approval' || S.threadStatus === 'takeover');
    const compIn = $('composer-input');
    compIn.placeholder = (busy && (S.threadStatus === 'running' || S.threadStatus === 'awaiting_approval'))
      ? '补充指令，实时纠偏当前操作…'
      : '描述你想推进的事，或直接输入网页任务…';
    const ssBtn = $('btn-send-stop');
    const ssIco = $('ico-send-stop');
    if (busy && !compIn.value.trim()) {{
      ssBtn.title = '停止';
      ssBtn.setAttribute('aria-label', '停止');
      ssBtn.dataset.mode = 'stop';
      ssIco.innerHTML = '<rect x="7" y="7" width="10" height="10" rx="2" fill="currentColor" stroke="none"/>';
    }} else {{
      ssBtn.title = '发送';
      ssBtn.setAttribute('aria-label', '发送');
      ssBtn.dataset.mode = 'send';
      ssIco.innerHTML = '<path d="M12 19V5M6 11l6-6 6 6"/>';
    }}

    syncLiveWindow();
    requestAnimationFrame(fitStageFrame);
  }}

  function updateCursorHalo() {{
    const halo = $('lw-cursor-halo');
    const shell = $('lw-frame-shell');
    const mode = (S.stage && S.stage.mode) || 'idle';
    const awaiting = S.threadStatus === 'awaiting_approval' || (Array.isArray(S.approvals) && S.approvals.some((a) => a.status === 'pending'));
    if (mode !== 'observing' || awaiting || S.replayIdx !== null || S.cursor.x === null || S.cursor.y === null || shell.classList.contains('is-empty')) {{
      halo.classList.add('hidden');
      return;
    }}
    const natW = Number((S.stage && S.stage.width) || 1152);
    const natH = Number((S.stage && S.stage.height) || 920);
    const cropTop = activeCropTop();
    const visH = Math.max(100, natH - cropTop);
    const relY = (S.cursor.y - cropTop) / visH;
    if (relY < 0 || relY > 1) {{
      halo.classList.add('hidden');
      return;
    }}
    const px = Math.max(0, Math.min(1, S.cursor.x / Math.max(1, natW))) * shell.clientWidth;
    const py = relY * shell.clientHeight;
    halo.classList.remove('hidden');
    halo.style.transform = `translate3d(${{px.toFixed(1)}}px, ${{py.toFixed(1)}}px, 0)`;
  }}

  function currentStageDisplayLabel() {{
    const st = S.stage || {{}};
    if (S.replayIdx !== null) {{
      const kf = S.keyframes.find((k) => k.index === S.replayIdx);
      if (kf && kf.url) return kf.url.replace(/^https?:\\/\\/(?:www\\.)?/i, '').replace(/\\/$/, '').slice(0, 56);
      if (kf && kf.domain) return kf.domain;
    }}
    if (st.current_url) {{
      const cleanUrl = st.current_url.replace(/^https?:\\/\\/(?:www\\.)?/i, '').replace(/\\/$/, '');
      if (cleanUrl) return cleanUrl.slice(0, 56);
    }}
    const winT = cleanWindowTitle(st.title || st.window_title || '');
    return winT || st.domain || '云浏览器';
  }}

  function syncLiveWindow() {{
    const st = S.stage || {{ mode: 'idle' }};
    const isHuman = (st.mode === 'takeover' || st.mode === 'onboarding');
    const isInteractive = (st.mode === 'interactive');
    const wantsLive = Boolean(st.has_live_frame || (S.keyframes && S.keyframes.length > 0));
    const showImg = Boolean(S.hasDecodedFrame && $('lw-img').getAttribute('src'));
    const directOk = isDirectInputAllowed() && showImg;

    $('lw-empty').classList.toggle('hidden', showImg);
    $('lw-img').classList.toggle('hidden', !showImg);
    $('lw-frame-shell').classList.toggle('is-empty', !showImg);
    $('lw-frame-shell').classList.toggle('is-direct', directOk);
    $('lw-frame-shell').classList.toggle('is-takeover', isHuman && S.replayIdx === null);
    $('lw-frame-shell').classList.toggle('is-focused', S.kbdFocused && directOk && !isHuman);
    $('btn-lw-paste-fab').classList.toggle('hidden', !directOk);
    if (!directOk) $('lw-paste-pop').classList.add('hidden');
    const chrBtn = $('btn-lw-chrome');
    if (chrBtn) {{
      const hasChrome = Number(st.chrome_top_px || 0) > 0 && showImg;
      chrBtn.classList.toggle('hidden', !hasChrome);
      chrBtn.style.color = S.showBrowserChrome ? 'var(--ink)' : '';
    }}

    const lwDot = $('lw-dot');
    const outc = String(st.outcome || S.threadStatus || '');
    if (isHuman) lwDot.className = 'sdot warn pulse';
    else if (st.mode === 'observing') lwDot.className = 'sdot ok pulse';
    else if (st.mode === 'rescue') lwDot.className = 'sdot err pulse';
    else if (isInteractive) lwDot.className = 'sdot ok';
    else if (st.mode === 'completed') {{
      lwDot.className = 'sdot ' + (outc === 'error' ? 'err' : (outc === 'blocked' ? 'warn' : (outc === 'stopped' ? '' : 'ok')));
    }} else if (showImg) lwDot.className = 'sdot ok';
    else lwDot.className = 'sdot';

    if (!S.editingUrl) {{
      $('lw-domain').textContent = currentStageDisplayLabel();
    }}

    // Contextual right mode control
    const chip = $('lw-interactive-chip');
    const toBtn = $('btn-takeover');
    if (st.mode === 'interactive' && S.replayIdx === null) {{
      chip.classList.remove('hidden');
      toBtn.classList.add('hidden');
    }} else if (st.mode === 'onboarding') {{
      chip.classList.add('hidden');
      toBtn.classList.remove('hidden');
      toBtn.textContent = '完成登录';
      toBtn.classList.add('active');
    }} else if (st.mode === 'takeover') {{
      chip.classList.add('hidden');
      toBtn.classList.remove('hidden');
      toBtn.textContent = '交还继续';
      toBtn.classList.add('active');
    }} else if (st.mode === 'observing' || st.mode === 'rescue') {{
      chip.classList.add('hidden');
      toBtn.classList.remove('hidden');
      toBtn.textContent = '接管控制';
      toBtn.classList.remove('active');
    }} else {{
      chip.classList.add('hidden');
      toBtn.classList.add('hidden');
    }}

    if (S.replayIdx !== null) {{
      const kfPos = S.keyframes.findIndex((k) => k.index === S.replayIdx);
      const disp = kfPos >= 0 ? (kfPos + 1) : (S.replayIdx + 1);
      $('lw-replay-txt').textContent = `回看第 ${{disp}} / ${{S.keyframes.length}} 步`;
      $('lw-replay-banner').classList.remove('hidden');
    }} else {{
      $('lw-replay-banner').classList.add('hidden');
    }}
    const hasPendingApr = Array.isArray(S.approvals) && S.approvals.some((a) => a.status === 'pending');
    if ($('lw-approval-banner')) {{
      $('lw-approval-banner').classList.toggle('hidden', !(hasPendingApr && S.replayIdx === null && window.innerWidth <= 980));
    }}

    updateCursorHalo();
    renderScrubber();
    fitStageFrame();

    if (S.splitOpen && S.replayIdx === null && wantsLive) {{
      startPolling();
    }} else {{
      stopPolling();
    }}
  }}

  function renderScrubber() {{
    const kfs = S.keyframes || [];
    const total = kfs.length;
    const sc = $('lw-scrubber');
    if (total === 0) {{
      sc.classList.add('hidden');
      return;
    }}
    sc.classList.remove('hidden');

    const prevBtn = $('btn-sc-prev');
    const nextBtn = $('btn-sc-next');
    const ancTxt = $('sc-anchor-txt');
    const ancDot = $('sc-anchor-dot');
    const st = S.stage || {{}};
    const isRunning = (st.mode === 'observing' || st.mode === 'takeover' || st.mode === 'onboarding');

    const activePos = S.replayIdx !== null
      ? Math.max(0, kfs.findIndex((k) => k.index === S.replayIdx))
      : (total - 1);
    const curKf = kfs[activePos];
    const pct = total <= 1 ? 100 : (activePos / (total - 1)) * 100;

    $('sc-label').textContent = curKf ? curKf.label : '画面快照';
    $('sc-counter').textContent = `${{activePos + 1}} / ${{total}}`;
    $('sc-fill').style.width = `${{pct}}%`;
    prevBtn.disabled = activePos <= 0;
    nextBtn.disabled = activePos >= total - 1;

    const seenAprTick = new Set();
    const ticks = kfs.map((k, idx) => {{
      if (k.phase !== 'awaiting_approval') return '';
      const key = String(k.approval_id || k.label || '').trim();
      if (key && seenAprTick.has(key)) return '';
      if (key) seenAprTick.add(key);
      const left = total <= 1 ? 100 : (idx / (total - 1)) * 100;
      return `<button type="button" class="sc-tick" style="left:${{left}}%;" data-kf="${{k.index}}" title="${{esc(`确认点 · 第 ${{idx + 1}} 步`)}}" aria-label="确认点"></button>`;
    }}).join('');
    $('sc-dots').innerHTML = ticks + `<div class="sc-thumb" style="left:${{pct}}%;"></div>`;
    $('sc-dots').querySelectorAll('[data-kf]').forEach((tick) => {{
      tick.addEventListener('click', (e) => {{
        e.stopPropagation();
        scrubToKeyframe(Number(tick.dataset.kf));
      }});
    }});

    if (S.replayIdx === null) {{
      if (isRunning) {{ ancTxt.textContent = '实时'; ancDot.className = 'sdot ok pulse'; }}
      else if (st.mode === 'interactive') {{ ancTxt.textContent = '在线'; ancDot.className = 'sdot ok'; }}
      else {{ ancTxt.textContent = '最新'; ancDot.className = 'sdot ok'; }}
    }} else {{
      ancTxt.textContent = isRunning ? '回到实时' : (st.mode === 'interactive' ? '回到在线' : '回到最新');
      ancDot.className = 'sdot';
    }}
  }}

  async function setStageBlobDecoded(blob, gen, opts = {{}}) {{
    if (opts.live && S.replayIdx !== null) return;
    if (gen !== undefined && gen < S.blobGen) return;
    const url = URL.createObjectURL(blob);
    try {{
      const pre = new Image();
      pre.src = url;
      if (typeof pre.decode === 'function') await pre.decode();
    }} catch (_e) {{}}
    if ((gen !== undefined && gen < S.blobGen) || (opts.live && S.replayIdx !== null)) {{
      URL.revokeObjectURL(url);
      return;
    }}
    const imgEl = $('lw-img');
    const prevUrl = S.lastBlobUrl;
    imgEl.src = url;
    S.hasDecodedFrame = true;
    imgEl.classList.remove('hidden');
    $('lw-empty').classList.add('hidden');
    $('lw-frame-shell').classList.remove('is-empty');
    fitStageFrame();
    S.lastBlobUrl = url;
    if (prevUrl && prevUrl !== url) URL.revokeObjectURL(prevUrl);
  }}

  async function scrubToKeyframe(kfIdx) {{
    if (!S.activeThreadId) return;
    S.replayIdx = kfIdx;
    const myGen = ++S.blobGen;
    stopPolling();
    syncLiveWindow();
    try {{
      const r = await fetch(`/api/v1/workspace/threads/${{S.activeThreadId}}/keyframes/${{kfIdx}}`, {{ credentials: 'same-origin' }});
      if (!r.ok || S.replayIdx !== kfIdx || myGen < S.blobGen) return;
      await setStageBlobDecoded(await r.blob(), myGen);
    }} catch (_e) {{}}
  }}

  function jumpToLiveTail() {{
    S.replayIdx = null;
    S.frameSeq = 0;
    const myGen = ++S.blobGen;
    syncLiveWindow();
    if (S.stage && S.stage.has_live_frame) {{
      pullFrameOnce(0);
    }} else if (S.keyframes.length) {{
      const last = S.keyframes[S.keyframes.length - 1];
      fetch(`/api/v1/workspace/threads/${{S.activeThreadId}}/keyframes/${{last.index}}`, {{ credentials: 'same-origin' }})
        .then((r) => (r.ok ? r.blob() : null))
        .then((b) => {{ if (b && S.replayIdx === null) setStageBlobDecoded(b, myGen); }})
        .catch(() => {{}});
    }}
  }}

  // ===== Zero-Flicker Decode-Before-Swap Long-Poll =====
  function startPolling() {{
    if (S.pollRunning) return;
    S.pollRunning = true;
    const myTok = ++S.pollToken;
    (async () => {{
      while (S.pollRunning && myTok === S.pollToken && S.auth && S.splitOpen && S.replayIdx === null) {{
        const waitMs = (S.stage && (S.stage.mode === 'observing' || S.stage.mode === 'takeover' || S.stage.mode === 'onboarding' || S.stage.mode === 'interactive')) ? 950 : 600;
        const ok = await pullFrameOnce(waitMs);
        if (!S.pollRunning || myTok !== S.pollToken) break;
        if (!ok) await new Promise((r) => setTimeout(r, 380));
      }}
    }})();
  }}
  function stopPolling() {{
    S.pollRunning = false;
    S.pollToken++;
    if (S.pollAbort) {{
      try {{ S.pollAbort.abort(); }} catch (_e) {{}}
      S.pollAbort = null;
    }}
  }}

  async function pullFrameOnce(waitMs = 0) {{
    if (!S.auth || !S.splitOpen || S.replayIdx !== null) return false;
    const ctrl = (typeof AbortController !== 'undefined') ? new AbortController() : null;
    if (ctrl && waitMs > 0) S.pollAbort = ctrl;
    try {{
      const seqQ = S.frameSeq > 0 ? S.frameSeq : 0;
      const r = await fetch(
        `/api/v1/workspace/stage/frame?seq=${{seqQ}}&wait_ms=${{waitMs}}&unchanged=json`,
        {{ credentials: 'same-origin', cache: 'no-store', signal: ctrl ? ctrl.signal : undefined }},
      );
      if (!S.auth || !S.splitOpen || S.replayIdx !== null) return false;
      if (r.status === 204 || r.status === 304) {{
        if (S.keyframes.length && !S.hasDecodedFrame) {{
          const last = S.keyframes[S.keyframes.length - 1];
          const kr = await fetch(`/api/v1/workspace/threads/${{S.activeThreadId}}/keyframes/${{last.index}}`, {{ credentials: 'same-origin' }});
          if (kr.ok && S.replayIdx === null) {{
            const myGen = ++S.blobGen;
            await setStageBlobDecoded(await kr.blob(), myGen, {{ live: true }});
          }}
        }}
        return true;
      }}
      if (!r.ok) return false;
      applyFrameHeaders(r.headers);
      if (r.headers.get('X-Unchanged') === '1' || (r.headers.get('Content-Type') || '').includes('application/json')) {{
        await r.text();
        return true;
      }}
      const nextSeq = Number(r.headers.get('X-Frame-Seq') || '0');
      if (!Number.isNaN(nextSeq) && nextSeq > 0) S.frameSeq = nextSeq;
      const blob = await r.blob();
      if (!S.auth || !S.splitOpen || S.replayIdx !== null) return false;
      const myGen = ++S.blobGen;
      await setStageBlobDecoded(blob, myGen, {{ live: true }});
      return true;
    }} catch (_e) {{ return false; }}
    finally {{
      if (ctrl && S.pollAbort === ctrl) S.pollAbort = null;
    }}
  }}

  function applyFrameHeaders(hdrs) {{
    const wH = Number(hdrs.get('X-Stage-Width') || '0');
    const hH = Number(hdrs.get('X-Stage-Height') || '0');
    let dimChanged = false;
    if (wH > 0 && hH > 0 && (S.stage.width !== wH || S.stage.height !== hH)) {{
      S.stage.width = wH; S.stage.height = hH; dimChanged = true;
    }}
    const ctRaw = hdrs.get('X-Chrome-Top');
    if (ctRaw !== null && ctRaw !== '') {{
      const ct = Number(ctRaw);
      if (!Number.isNaN(ct) && ct >= 0 && Number(S.stage.chrome_top_px || 0) !== ct) {{
        S.stage.chrome_top_px = ct; dimChanged = true;
        syncLiveWindow();
      }}
    }}
    const modeH = hdrs.get('X-Stage-Mode');
    if (modeH && S.stage.mode !== modeH) {{
      S.stage.mode = modeH;
      syncLiveWindow();
    }}
    const rawTitle = hdrs.get('X-Window-Title');
    if (rawTitle) {{
      try {{
        const dec = cleanWindowTitle(decodeURIComponent(rawTitle));
        if (dec !== S.stage.title) {{
          S.stage.title = dec;
          if (!S.editingUrl && S.replayIdx === null) $('lw-domain').textContent = currentStageDisplayLabel();
        }}
      }} catch (_e) {{}}
    }}
    const cxRaw = hdrs.get('X-Cursor-X');
    const cyRaw = hdrs.get('X-Cursor-Y');
    if (cxRaw !== null && cyRaw !== null && cxRaw !== '' && cyRaw !== '') {{
      const cx = Number(cxRaw), cy = Number(cyRaw);
      if (!Number.isNaN(cx) && !Number.isNaN(cy)) {{
        S.cursor.x = cx; S.cursor.y = cy;
        updateCursorHalo();
      }}
    }}
    if (dimChanged) fitStageFrame();
  }}

  // ===== Thread & SSE =====
  async function loadThread(tid) {{
    const prevTid = S.activeThreadId;
    S.activeThreadId = tid;
    closeSSE();
    stopPolling();
    S.replayIdx = null;
    S.frameSeq = 0;
    const det = await api(`/api/v1/workspace/threads/${{tid}}`);
    S.messages = det.messages || [];
    S.approvals = det.approvals || [];
    S.keyframes = det.keyframes || [];
    S.threadStatus = det.thread.status || 'idle';
    S.liveActivityText = '';
    if (det.stage) S.stage = det.stage;
    if (typeof det.turbo_mode === 'boolean') {{
      S.turboMode = det.turbo_mode;
      syncTurboUI();
    }}
    if (prevTid !== tid && (!S.stage || S.stage.thread_id !== tid)) {{
      S.hasDecodedFrame = false;
      $('lw-img').removeAttribute('src');
    }}
    const thRec = S.threads.find((x) => x.id === tid);
    if (thRec && det.thread) Object.assign(thRec, det.thread);
    refreshScopePicker();

    const shouldSplit = Boolean(
      (S.stage && S.stage.thread_id === tid && (S.stage.open || S.stage.has_live_frame))
      || S.keyframes.length > 0
      || (S.stage && S.stage.mode === 'onboarding')
    );
    S.splitOpen = (window.innerWidth <= 980) ? false : shouldSplit;

    renderRail();
    renderChat();
    syncLayout();
    if (S.splitOpen) {{
      if (S.stage && S.stage.has_live_frame) pullFrameOnce(0);
      else if (S.keyframes.length) {{
        const last = S.keyframes[S.keyframes.length - 1];
        fetch(`/api/v1/workspace/threads/${{S.activeThreadId}}/keyframes/${{last.index}}`, {{ credentials: 'same-origin' }})
          .then((r) => (r.ok ? r.blob() : null))
          .then((b) => {{ if (b) setStageBlobDecoded(b); }})
          .catch(() => {{}});
      }}
    }}
    connectSSE(tid);
  }}

  function sortMessages() {{
    S.messages.sort((a, b) => {{
      const ai = Number(a.id || 0);
      const bi = Number(b.id || 0);
      if (Number.isFinite(ai) && Number.isFinite(bi) && ai !== bi) return ai - bi;
      return String(a.id || '').localeCompare(String(b.id || ''));
    }});
  }}

  function closeSSE() {{
    if (S.sse) {{ S.sse.close(); S.sse = null; }}
  }}
  function connectSSE(tid) {{
    closeSSE();
    const es = new EventSource(`/api/v1/workspace/threads/${{tid}}/stream`);
    S.sse = es;
    const ensureAsst = (id) => {{
      if (id === undefined || id === null) return null;
      let m = S.messages.find((x) => x.id === id);
      if (!m) {{
        m = {{ id, role: 'assistant', channel: 'browser', content: '', thinking: '', meta: {{ status: 'running' }}, _early: true }};
        S.messages.push(m);
        sortMessages();
      }}
      return m;
    }};

    es.addEventListener('status', (e) => {{
      const d = JSON.parse(e.data);
      S.threadStatus = d.status || 'idle';
      const t = S.threads.find((x) => x.id === tid);
      if (t) t.status = S.threadStatus;
      renderRail(); syncLayout(); renderChat();
    }});

    es.addEventListener('activity', (e) => {{
      const d = JSON.parse(e.data);
      S.liveActivityText = d.text || '';
      const m = ensureAsst(d.message_id);
      if (m) {{
        m.meta = m.meta || {{}};
        m.meta.live_activity = S.liveActivityText;
        if (d.task_id) m.meta.task_id = d.task_id;
      }}
      const actEl = $('act-txt-' + d.message_id);
      if (actEl) actEl.textContent = S.liveActivityText;
      else renderChat();
    }});

    es.addEventListener('thinking_delta', (e) => {{
      const d = JSON.parse(e.data);
      const m = ensureAsst(d.message_id);
      if (m) m.thinking = (m.thinking || '') + (d.delta || '');
    }});

    es.addEventListener('text_delta', (e) => {{
      const d = JSON.parse(e.data);
      const m = ensureAsst(d.message_id);
      if (!m) return;
      m.content = (m.content || '') + (d.delta || '');
      const pr = $('prose-' + m.id);
      if (pr) {{
        pr.innerHTML = renderMd(m.content) + (S.threadStatus === 'streaming' ? '<span class="stream-caret"></span>' : '');
        scrollBottom();
      }} else renderChat();
    }});

    es.addEventListener('browser_step', (e) => {{
      const d = JSON.parse(e.data);
      const m = ensureAsst(d.message_id);
      if (!m) return;
      m.meta = m.meta || {{}};
      m.meta.steps = (m.meta.steps || []).concat([d.event]).slice(-36);
      renderChat(); scrollBottom();
    }});

    es.addEventListener('deliverable', (e) => {{
      const d = JSON.parse(e.data);
      const m = ensureAsst(d.message_id);
      if (!m || !d.item) return;
      m.meta = m.meta || {{}};
      m.meta.deliverables = (m.meta.deliverables || []).concat([d.item]);
      renderChat(); scrollBottom();
    }});

    es.addEventListener('keyframe', (e) => {{
      const d = JSON.parse(e.data);
      const kf = d.keyframe;
      if (kf && !S.keyframes.some((x) => x.index === kf.index)) {{
        S.keyframes.push(kf);
        S.keyframes.sort((a, b) => a.index - b.index);
      }}
      renderScrubber();
    }});

    es.addEventListener('accounts_updated', (e) => {{
      const d = JSON.parse(e.data);
      if (Array.isArray(d.accounts)) {{
        S.accounts = d.accounts;
        refreshScopePicker(); renderRail();
        if (S.space === 'identities') renderIdentitiesSpace();
      }}
    }});

    es.addEventListener('approval_required', (e) => {{
      const d = JSON.parse(e.data);
      if (!S.approvals.some((a) => a.approval_id === d.approval.approval_id)) S.approvals.push(d.approval);
      const m = ensureAsst(d.message_id);
      if (m) {{
        m.meta = m.meta || {{}};
        if (d.approval && d.approval.task_id) m.meta.task_id = d.approval.task_id;
      }}
      S.threadStatus = 'awaiting_approval';
      const t = S.threads.find((x) => x.id === tid);
      if (t) t.status = 'awaiting_approval';
      if (window.innerWidth <= 980 && S.splitOpen && !S.stageFull) S.splitOpen = false;
      renderRail(); syncLayout(); renderChat(); scrollBottom(true);
      S.frameSeq = 0; pullFrameOnce(0);
    }});

    es.addEventListener('approval_updated', (e) => {{
      const d = JSON.parse(e.data);
      const idx = S.approvals.findIndex((a) => a.approval_id === d.approval.approval_id);
      if (idx >= 0) S.approvals[idx] = d.approval;
      else S.approvals.push(d.approval);
      updateCursorHalo();
      renderChat();
    }});

    es.addEventListener('stage_open', (e) => {{
      S.stage = JSON.parse(e.data);
      S.splitOpen = true; S.railOpen = false; S.replayIdx = null; S.frameSeq = 0;
      syncLayout();
    }});

    es.addEventListener('stage_state', (e) => {{
      S.stage = JSON.parse(e.data);
      syncLayout();
    }});

    es.addEventListener('done', (e) => {{
      const d = JSON.parse(e.data);
      const m = ensureAsst(d.message_id);
      if (m) {{
        if (d.content !== undefined) m.content = d.content;
        if (d.thinking !== undefined) m.thinking = d.thinking;
        if (d.meta) {{
          m.meta = d.meta;
          if (Array.isArray(d.meta.keyframes) && d.meta.keyframes.length >= S.keyframes.length) S.keyframes = d.meta.keyframes;
        }}
        m._doneReceived = true;
      }}
      S.threadStatus = d.status || 'done';
      S.liveActivityText = '';
      const t = S.threads.find((x) => x.id === tid);
      if (t) {{
        t.status = S.threadStatus;
        if (d.thread_title) t.title = d.thread_title;
      }}
      renderRail(); refreshScopePicker(); syncLayout(); renderChat(); scrollBottom();
      if (S.splitOpen && S.replayIdx === null) {{
        S.frameSeq = 0;
        pullFrameOnce(0);
      }}
    }});
  }}

  // ===== Render Three-Layer Stream =====
  function renderSentinel(a) {{
    const siteLbl = (a.site && a.site !== 'generic') ? a.site : (a.platform_label || '当前站点');
    const targetLbl = a.target_label || '外发操作';
    const isAutoTurbo = Boolean(a.auto_turbo || (a.meta && a.meta.auto_turbo));
    if (isAutoTurbo) {{
      const ok = (a.status === 'approved' || a.status === 'edited_approved');
      if (ok) {{
        return `<div class="sentinel-receipt ok turbo-receipt"><span class="sentinel-receipt-txt">⚡ 自审通过 · 已自动执行「${{esc(targetLbl)}}」</span></div>`;
      }}
      const rawNote = String(a.ui_note || (a.meta && a.meta.ui_note) || a.review_note || (a.meta && a.meta.review_note) || '内容需重拟').trim();
      return `<div class="sentinel-receipt warn turbo-receipt"><span class="sentinel-receipt-txt">⚡ 自审拦截 · 已退回重拟（${{esc(rawNote)}}）</span></div>`;
    }}
    if (a.status !== 'pending') {{
      const ok = (a.status === 'approved' || a.status === 'edited_approved');
      const verb = a.status === 'edited_approved' ? '已按修改执行' : (a.status === 'approved' ? '已确认' : '已取消');
      const ico = ok
        ? '<svg class="ico" viewBox="0 0 24 24"><path d="m5 12 5 5L20 7"/></svg>'
        : '<svg class="ico" viewBox="0 0 24 24"><path d="M18 6 6 18M6 6l12 12"/></svg>';
      return `<div class="sentinel-receipt ${{ok ? 'ok' : ''}}">${{ico}}<span class="sentinel-receipt-txt">${{verb}} · ${{esc(targetLbl)}}（${{esc(siteLbl)}}）</span></div>`;
    }}
    const propRaw = String(a.proposed_text || '').trim();
    const isEditableDraft = Boolean(propRaw && !/^https?:\\/\\/\\S+$/i.test(propRaw));
    return `<div class="sentinel-card" data-apr="${{esc(a.approval_id)}}">
      <div class="sentinel-head">
        <span class="sentinel-title">
          <span class="sentinel-shield"><svg class="ico ico-sm" viewBox="0 0 24 24"><path d="M12 2.5 5 5.5v6.2c0 4.6 3.1 8.4 7 9.8 3.9-1.4 7-5.2 7-9.8V5.5l-7-3Z"/></svg></span>
          <span>等待确认 · ${{esc(targetLbl)}}</span>
        </span>
        <span class="sentinel-site">${{esc(siteLbl)}}</span>
      </div>
      <p class="sentinel-desc">${{esc(a.summary || `即将在 ${{siteLbl}} 执行「${{targetLbl}}」`)}}</p>
      ${{isEditableDraft ? `<textarea class="sentinel-editor" id="apr-ed-${{esc(a.approval_id)}}" data-orig="${{esc(a.proposed_text || '')}}" aria-label="确认内容">${{esc(a.proposed_text || '')}}</textarea>` : ''}}
      <div class="sentinel-foot">
        <button type="button" class="btn btn-sm btn-quiet" data-apr-act="reject" data-apr="${{esc(a.approval_id)}}">取消</button>
        <button type="button" class="btn btn-sm btn-ink" id="apr-ok-${{esc(a.approval_id)}}" data-apr-act="approve" data-apr="${{esc(a.approval_id)}}">允许执行</button>
      </div>
    </div>`;
  }}

  function renderDeliverables(list) {{
    if (!Array.isArray(list) || !list.length) return '';
    const cards = list.map((d) => {{
      const kind = String(d.kind || '');
      if (kind === 'kv_card') {{
        const rows = Array.isArray(d.rows) ? d.rows : [];
        if (!rows.length) return '';
        return `<div class="deliv-card">
          <div class="deliv-head"><span class="deliv-head-l"><svg class="ico ico-xs" viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 10h18M9 10v10"/></svg><span>${{esc(d.title || '执行结果')}}</span></span></div>
          <table class="deliv-kv"><tbody>${{rows.map((r) => `<tr><th>${{esc(r.label || '')}}</th><td>${{esc(formatHumanValue(r.value))}}</td></tr>`).join('')}}</tbody></table>
        </div>`;
      }}
      if (kind === 'url') {{
        const href = String(d.url || d.value || '').trim();
        if (!href) return '';
        const safeHref = /^https?:\\/\\//i.test(href) ? href : ('https://' + href);
        const domPath = safeHref.replace(/^https?:\\/\\/(?:www\\.)?/i, '').replace(/\\/$/, '') || hostOf(safeHref);
        const lbl = d.title || d.label || domPath;
        return `<a class="deliv-card deliv-url-row" href="${{esc(safeHref)}}" target="_blank" rel="noopener">
          <span class="deliv-mono-ico"><svg class="ico ico-sm" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/></svg></span>
          <div class="deliv-url-meta">
            <div class="deliv-url-title">${{esc(lbl)}}</div>
            <div class="deliv-url-dom">${{esc(domPath)}}</div>
          </div>
          <svg class="ico ico-sm" viewBox="0 0 24 24" style="color:var(--ink-3);"><path d="M7 17 17 7M8 7h9v9"/></svg>
        </a>`;
      }}
      if (kind === 'draft') {{
        const txt = String(d.text || d.content || d.value || '');
        if (!txt) return '';
        return `<div class="deliv-card">
          <div class="deliv-head">
            <span class="deliv-head-l"><svg class="ico ico-xs" viewBox="0 0 24 24"><path d="m5 12 5 5L20 7"/></svg><span>${{esc(d.title || d.label || '已确认文稿')}}</span></span>
            <button type="button" class="btn btn-quiet btn-sm" style="height:22px;padding:0 7px;font-size:11px;" data-copy-code="${{encodeURIComponent(txt)}}">复制</button>
          </div>
          <div class="deliv-draft-body">${{esc(txt)}}</div>
        </div>`;
      }}
      return '';
    }}).filter(Boolean).join('');
    return cards ? `<div class="deliv-stack">${{cards}}</div>` : '';
  }}

  function renderChat() {{
    const box = $('chat-col');
    const draftSnap = {{}};
    let focusId = '', selA = null, selB = null;
    box.querySelectorAll('.sentinel-editor').forEach((ta) => {{
      draftSnap[ta.id] = ta.value;
      if (document.activeElement === ta) {{ focusId = ta.id; selA = ta.selectionStart; selB = ta.selectionEnd; }}
    }});

    if (!S.messages.length) {{
      box.innerHTML = '';
      syncLayout();
      return;
    }}

    sortMessages();
    const lastAsst = [...S.messages].reverse().find((x) => x.role === 'assistant');
    const wantedIds = new Set(S.messages.map((m) => String(m.id)));
    Array.from(box.children).forEach((ch) => {{
      if (!wantedIds.has(ch.dataset.msgId)) ch.remove();
    }});

    S.messages.forEach((m, idx) => {{
      const mKey = String(m.id);
      wantedIds.add(mKey);
      const isNew = !S.seenMsgIds.has(mKey);
      let node = box.querySelector(`[data-msg-id="${{mKey}}"]`);
      let html = '';

      if (m.role === 'user') {{
        html = `<div class="msg-user-bubble">${{esc(m.content)}}</div>`;
        if (!node) {{
          node = document.createElement('div');
          node.className = 'msg-user' + (isNew ? ' msg-enter' : '');
          node.dataset.msgId = mKey;
          node.innerHTML = html;
          S.seenMsgIds.add(mKey);
        }} else if (node._lastHtml !== html) node.innerHTML = html;
        node._lastHtml = html;
        const ref = box.children[idx] || null;
        if (node !== ref) box.insertBefore(node, ref);
        return;
      }}

      const meta = m.meta || {{}};
      const steps = Array.isArray(meta.steps) ? meta.steps : [];
      const execSteps = steps.filter((s) => !['awaiting_approval', 'approval_resolved', 'turbo_approved', 'turbo_rejected', 'steered', 'rescue'].includes(String(s.phase || '')));
      const stepCountDisp = Number(meta.task_steps_count || 0) > 0
        ? Number(meta.task_steps_count)
        : (execSteps.length || steps.length);
      const isLast = m === lastAsst;
      const busyHere = isLast && (S.threadStatus === 'running' || S.threadStatus === 'streaming' || S.threadStatus === 'awaiting_approval' || S.threadStatus === 'takeover');
      const mStatus = String(meta.status || (isLast ? S.threadStatus : 'done'));
      const hasContent = Boolean((m.content || '').trim());
      const hasThink = Boolean((m.thinking || '').trim());
      const vscrHit = Boolean((meta.vscr && meta.vscr.hit) || meta.playbook_hit || Number(meta.reflex_steps || 0) > 0);

      // Layer 1: Compact Activity Capsule (NO ms latency numbers!)
      let actHtml = '';
      if (steps.length > 0 || (busyHere && m.channel !== 'fast') || hasThink) {{
        const open = S.expandedActivity.has(m.id);
        let pillLabel = '';
        let dotCls = '';
        let isLiveShm = false;
        if (busyHere && S.threadStatus === 'awaiting_approval') {{
          pillLabel = '等待你的确认…'; dotCls = 'warn';
        }} else if (busyHere && S.threadStatus === 'takeover') {{
          pillLabel = '人工接管中…'; dotCls = 'warn pulse';
        }} else if (busyHere) {{
          pillLabel = (meta && meta.live_activity) || S.liveActivityText || (steps.length ? steps[steps.length - 1].summary : '正在打开页面…');
          dotCls = 'ok pulse';
          isLiveShm = true;
        }} else if (stepCountDisp > 0) {{
          if (mStatus === 'error') {{ pillLabel = `未完成 · ${{stepCountDisp}} 步`; dotCls = 'err'; }}
          else if (mStatus === 'blocked') {{ pillLabel = `已拦截 · ${{stepCountDisp}} 步`; dotCls = 'warn'; }}
          else if (mStatus === 'stopped') {{ pillLabel = `已停止 · ${{stepCountDisp}} 步`; dotCls = ''; }}
          else {{ pillLabel = `已完成 ${{stepCountDisp}} 步`; dotCls = 'ok'; }}
        }} else {{
          pillLabel = '思考过程';
        }}

        const vscrBadge = (!busyHere && vscrHit)
          ? '<span class="vscr-tag"><svg class="ico ico-xs" style="width:10.5px;height:10.5px;" viewBox="0 0 24 24"><path d="M13 2 3 14h7l-1 8 10-12h-7l1-8Z"/></svg>闪电复用</span>'
          : '';
        const detailRows = steps.map((st, idx) => {{
          const kfMatch = S.keyframes.find((k) => k.step === st.step && k.phase === st.phase) || S.keyframes[idx + 1];
          const kfAttr = kfMatch ? `data-jump-kf="${{kfMatch.index}}"` : '';
          return `<button type="button" class="act-step-btn" ${{kfAttr}}>
            <span class="sdot ${{(st.phase === 'awaiting_approval' || st.phase === 'turbo_rejected') ? 'warn' : ((st.phase === 'vscr_hit' || st.phase === 'turbo_approved') ? 'ok' : '')}}"></span>
            <span class="act-step-txt">${{esc(st.summary || '执行动作')}}</span>
          </button>`;
        }}).join('');
        const thinkBlock = hasThink ? `<div class="act-think-pre">${{esc(m.thinking)}}</div>` : '';

        actHtml = `<div class="activity-wrap">
          <button type="button" class="activity-pill ${{open ? 'open' : ''}} ${{isLiveShm ? 'is-live' : ''}}" data-toggle-act="${{m.id}}">
            <span class="sdot ${{dotCls}}"></span>
            <span class="activity-pill-txt" id="act-txt-${{m.id}}">${{esc(pillLabel)}}</span>
            ${{vscrBadge}}
            <svg class="ico ico-xs activity-chev" viewBox="0 0 24 24"><path d="m9 6 6 6-6 6"/></svg>
          </button>
          <div class="activity-drawer ${{open ? '' : 'hidden'}}" id="act-dr-${{m.id}}">
            ${{thinkBlock}}
            ${{detailRows || '<div class="rail-empty">正在执行…</div>'}}
          </div>
        </div>`;
      }}

      // Layer 2: Sentinel Cards
      const matchedAprs = S.approvals.filter((a) => {{
        if (meta.task_id && a.task_id === meta.task_id) return true;
        if (isLast && a.thread_id === S.activeThreadId && !S.messages.some((x) => (x.meta || {{}}).task_id === a.task_id)) return true;
        return false;
      }});
      const aprHtml = matchedAprs.map(renderSentinel).join('');

      // Layer 3: Editorial Prose + Structured Deliverables
      const caret = (busyHere && m.channel === 'fast' && S.threadStatus === 'streaming') ? '<span class="stream-caret"></span>' : '';
      const proseHtml = (hasContent || caret) ? `<div class="prose" id="prose-${{m.id}}">${{renderMd(m.content)}}${{caret}}</div>` : '';
      const delivHtml = renderDeliverables(meta.deliverables);
      html = `${{actHtml}}${{aprHtml}}${{proseHtml}}${{delivHtml}}`;

      if (!node) {{
        node = document.createElement('div');
        node.className = 'msg-asst' + (isNew ? ' msg-enter' : '');
        node.dataset.msgId = mKey;
        node.innerHTML = html;
        S.seenMsgIds.add(mKey);
        node._lastHtml = html;
        bindMsgEvents(node);
      }} else if (node._lastHtml !== html) {{
        node.innerHTML = html;
        node._lastHtml = html;
        bindMsgEvents(node);
      }}
      const ref = box.children[idx] || null;
      if (node !== ref) box.insertBefore(node, ref);
    }});

    Object.keys(draftSnap).forEach((id) => {{
      const ta = $(id);
      if (ta) {{
        ta.value = draftSnap[id];
        ta.dispatchEvent(new Event('input'));
        if (id === focusId) {{
          ta.focus();
          try {{ if (selA !== null && selB !== null) ta.setSelectionRange(selA, selB); }} catch (_e) {{}}
        }}
      }}
    }});
  }}

  function bindMsgEvents(node) {{
    node.querySelectorAll('[data-toggle-act]').forEach((btn) => {{
      btn.addEventListener('click', () => {{
        const id = Number(btn.dataset.toggleAct);
        if (S.expandedActivity.has(id)) S.expandedActivity.delete(id);
        else S.expandedActivity.add(id);
        btn.classList.toggle('open');
        const dr = $('act-dr-' + id);
        if (dr) dr.classList.toggle('hidden');
      }});
    }});
    node.querySelectorAll('[data-jump-kf]').forEach((btn) => {{
      btn.addEventListener('click', () => {{
        S.splitOpen = true;
        syncLayout();
        scrubToKeyframe(Number(btn.dataset.jumpKf));
      }});
    }});
    node.querySelectorAll('[data-copy-code]').forEach((btn) => {{
      btn.addEventListener('click', (e) => {{
        e.preventDefault();
        navigator.clipboard.writeText(decodeURIComponent(btn.dataset.copyCode)).then(() => toast('已复制'));
      }});
    }});
    node.querySelectorAll('.sentinel-editor').forEach((ta) => {{
      const aid = ta.id.replace('apr-ed-', '');
      const okBtn = $('apr-ok-' + aid);
      ta.addEventListener('input', () => {{
        if (!okBtn) return;
        const edited = ta.value !== ta.dataset.orig;
        okBtn.textContent = edited ? '按修改执行' : '允许执行';
        okBtn.dataset.aprAct = edited ? 'edit_approve' : 'approve';
      }});
    }});
    node.querySelectorAll('[data-apr-act]').forEach((btn) => {{
      btn.addEventListener('click', async () => {{
        const aid = btn.dataset.apr;
        const act = btn.dataset.aprAct;
        const ed = $('apr-ed-' + aid);
        const edited_text = ed ? ed.value : undefined;
        const idx0 = S.approvals.findIndex((x) => x.approval_id === aid);
        const prevApr = idx0 >= 0 ? Object.assign({{}}, S.approvals[idx0]) : null;
        if (idx0 >= 0) {{
          S.approvals[idx0] = Object.assign({{}}, S.approvals[idx0], {{
            status: act === 'reject' ? 'rejected' : (act === 'edit_approve' ? 'edited_approved' : 'approved'),
            final_text: edited_text !== undefined ? edited_text : S.approvals[idx0].proposed_text,
          }});
          renderChat();
        }}
        try {{
          const res = await api(`/api/v1/workspace/approvals/${{encodeURIComponent(aid)}}/resolve`, {{
            method: 'POST',
            body: {{ action: act, edited_text }},
          }});
          const idx = S.approvals.findIndex((x) => x.approval_id === aid);
          if (idx >= 0 && res.approval) S.approvals[idx] = res.approval;
          renderChat();
        }} catch (err) {{
          if (prevApr && idx0 >= 0) S.approvals[idx0] = prevApr;
          renderChat();
          toast(err.message);
        }}
      }});
    }});
  }}

  function scrollBottom(force = false) {{
    const sc = $('chat-scroll');
    if (!sc) return;
    if (force || (sc.scrollHeight - sc.scrollTop - sc.clientHeight) < 140) {{
      sc.scrollTop = sc.scrollHeight;
    }}
  }}

  // ===== Send / Steer / Stop =====
  async function submitComposer() {{
    const input = $('composer-input');
    const text = input.value.trim();
    if (!text || !S.activeThreadId) return;
    input.value = '';
    input.style.height = 'auto';
    input.style.overflowY = 'hidden';

    if (S.threadStatus === 'running' || S.threadStatus === 'awaiting_approval') {{
      try {{
        await api(`/api/v1/workspace/threads/${{S.activeThreadId}}/steer`, {{ method: 'POST', body: {{ text }} }});
        S.messages.push({{ id: Date.now(), role: 'user', channel: 'browser', content: text, meta: {{ steer: true }} }});
        renderChat(); scrollBottom();
        return;
      }} catch (_e) {{}}
    }}

    try {{
      const isMatrix = S.scopeMode === 'matrix' && S.accounts.length >= 2;
      const bodyPayload = isMatrix
        ? {{ text, mode: 'matrix', channel: 'auto', profiles: S.accounts.map((a) => a.id) }}
        : {{ text, mode: 'single', channel: 'auto', profile: S.selectedAccount }};
      const res = await api(`/api/v1/workspace/threads/${{S.activeThreadId}}/messages`, {{
        method: 'POST',
        body: bodyPayload,
      }});
      const um = res.user_message;
      const am = res.assistant_message;
      if (!S.messages.some((x) => x.id === um.id)) {{
        S.messages.push(um);
      }}
      const cur = S.messages.find((x) => x.id === am.id);
      let doneAlready = false;
      if (cur) {{
        doneAlready = Boolean(cur._doneReceived);
        const merged = Object.assign({{}}, am.meta || {{}}, cur.meta || {{}});
        if (cur.meta && cur.meta.steps && cur.meta.steps.length) merged.steps = cur.meta.steps;
        cur.role = 'assistant';
        cur.channel = am.channel || cur.channel;
        if ((am.content || '').length > (cur.content || '').length) cur.content = am.content;
        cur.meta = merged;
        delete cur._early;
      }} else S.messages.push(am);
      sortMessages();

      const t = S.threads.find((x) => x.id === S.activeThreadId);
      if (t) {{
        if (res.thread_title) t.title = res.thread_title;
        else if (!t.title || t.title === '新对话') t.title = cleanTitleFallback(text);
      }}
      if (!doneAlready && S.threadStatus !== 'awaiting_approval' && S.threadStatus !== 'takeover' && !S.approvals.some((a) => a.status === 'pending')) {{
        S.threadStatus = res.route.channel === 'fast' ? 'streaming' : 'running';
      }}
      if (res.route.channel !== 'fast') {{
        S.splitOpen = true;
        S.railOpen = false;
        S.replayIdx = null;
      }}
      renderRail(); syncLayout(); renderChat(); scrollBottom(true);
    }} catch (err) {{
      toast(err.message);
    }}
  }}

  async function stopRun() {{
    if (!S.activeThreadId) return;
    try {{ await api(`/api/v1/workspace/threads/${{S.activeThreadId}}/stop`, {{ method: 'POST', body: {{}} }}); }}
    catch (err) {{ toast(err.message); }}
  }}

  // ===== Live Stage Navigation, Direct Physical Keyboard & CJK IME Proxy =====
  function flushPendingText() {{
    if (S.pendingTextTimer) {{ clearTimeout(S.pendingTextTimer); S.pendingTextTimer = null; }}
    const batch = S.pendingTextBuf;
    if (!batch) return;
    S.pendingTextBuf = '';
    sendStageInput({{ kind: 'text', text: batch }});
  }}
  function enqueueStageText(txt) {{
    if (!txt || !isDirectInputAllowed()) return;
    S.pendingTextBuf += txt;
    if (S.pendingTextBuf.length >= 24) {{ flushPendingText(); return; }}
    if (S.pendingTextTimer) clearTimeout(S.pendingTextTimer);
    S.pendingTextTimer = setTimeout(flushPendingText, 75);
  }}
  function sendStageInput(payload) {{
    if (payload && payload.kind !== 'text' && S.pendingTextBuf) flushPendingText();
    const task = S.inputQueue.then(async () => {{
      try {{
        const res = await api('/api/v1/workspace/stage/input', {{ method: 'POST', body: payload }});
        if (res && res.current_url) {{
          S.stage.current_url = res.current_url;
          if (!S.editingUrl && S.replayIdx === null) $('lw-domain').textContent = currentStageDisplayLabel();
        }}
        if (S.inputRefreshTimer) clearTimeout(S.inputRefreshTimer);
        S.inputRefreshTimer = setTimeout(() => {{ S.frameSeq = 0; pullFrameOnce(0); }}, 60);
        return true;
      }} catch (err) {{
        toast(err.message);
        return false;
      }}
    }});
    S.inputQueue = task.then(() => undefined, () => undefined);
    return task;
  }}

  $('btn-nav-back').addEventListener('click', () => sendStageInput({{ kind: 'navigate', op: 'back' }}));
  $('btn-nav-fwd').addEventListener('click', () => sendStageInput({{ kind: 'navigate', op: 'forward' }}));
  $('btn-nav-reload').addEventListener('click', () => sendStageInput({{ kind: 'navigate', op: 'reload' }}));

  $('lw-url-btn').addEventListener('click', () => {{
    S.editingUrl = true;
    $('lw-url-btn').classList.add('hidden');
    const inp = $('lw-url-in');
    inp.classList.remove('hidden');
    inp.value = (S.stage && S.stage.current_url) || '';
    inp.focus();
    inp.select();
  }});
  function exitUrlEdit() {{
    S.editingUrl = false;
    $('lw-url-in').classList.add('hidden');
    $('lw-url-btn').classList.remove('hidden');
    $('lw-domain').textContent = currentStageDisplayLabel();
  }}
  $('lw-url-in').addEventListener('blur', exitUrlEdit);
  $('lw-url-in').addEventListener('keydown', async (e) => {{
    if (e.key === 'Escape') {{ e.preventDefault(); exitUrlEdit(); return; }}
    if (e.key === 'Enter') {{
      e.preventDefault();
      let raw = $('lw-url-in').value.trim();
      exitUrlEdit();
      if (!raw) return;
      if (!/^https?:\\/\\//i.test(raw)) raw = 'https://' + raw;
      await sendStageInput({{ kind: 'navigate', op: 'goto', url: raw }});
      S.stage.current_url = raw;
      $('lw-domain').textContent = currentStageDisplayLabel();
    }}
  }});

  // Hidden physical keyboard & CJK IME proxy
  const kbdProxy = $('lw-kbd-proxy');
  const frameShell = $('lw-frame-shell');
  $('lw-img').addEventListener('error', () => {{
    S.hasDecodedFrame = false;
    $('lw-img').removeAttribute('src');
    syncLiveWindow();
  }});
  function focusKbdProxy() {{
    if (!isDirectInputAllowed()) return;
    try {{ kbdProxy.focus({{ preventScroll: true }}); }} catch (_e) {{ kbdProxy.focus(); }}
  }}
  kbdProxy.addEventListener('focus', () => {{ S.kbdFocused = true; syncLiveWindow(); }});
  kbdProxy.addEventListener('blur', () => {{ flushPendingText(); S.kbdFocused = false; syncLiveWindow(); }});
  kbdProxy.addEventListener('compositionstart', () => {{ S.imeComposing = true; }});
  kbdProxy.addEventListener('compositionend', (e) => {{
    S.imeComposing = false;
    const txt = e.data || kbdProxy.value || '';
    kbdProxy.value = '';
    if (txt && isDirectInputAllowed()) {{
      if (S.pendingTextBuf) flushPendingText();
      sendStageInput({{ kind: 'text', text: txt }});
    }}
  }});
  kbdProxy.addEventListener('input', (e) => {{
    if (S.imeComposing || e.isComposing || (e && e.inputType === 'insertFromComposition')) return;
    const txt = kbdProxy.value;
    if (!txt) return;
    kbdProxy.value = '';
    enqueueStageText(txt);
  }});
  kbdProxy.addEventListener('paste', (e) => {{
    e.preventDefault();
    const txt = (e.clipboardData && e.clipboardData.getData('text')) || '';
    if (txt && isDirectInputAllowed()) {{
      if (S.pendingTextBuf) flushPendingText();
      sendStageInput({{ kind: 'text', text: txt }});
    }}
  }});
  kbdProxy.addEventListener('keydown', (e) => {{
    if (e.isComposing || S.imeComposing || !isDirectInputAllowed()) return;
    const mapped = KEY_MAP[e.key];
    if (mapped) {{
      e.preventDefault();
      e.stopPropagation();
      sendStageInput({{ kind: 'key', key: mapped }});
    }}
  }});

  // Touch-fallback tiny paste popover
  $('btn-lw-paste-fab').addEventListener('click', (e) => {{
    e.stopPropagation();
    const pop = $('lw-paste-pop');
    pop.classList.toggle('hidden');
    if (!pop.classList.contains('hidden')) $('lw-paste-in').focus();
  }});
  $('btn-lw-paste-send').addEventListener('click', async () => {{
    const v = $('lw-paste-in').value;
    if (!v) return;
    $('lw-paste-in').value = '';
    $('lw-paste-pop').classList.add('hidden');
    await sendStageInput({{ kind: 'text', text: v }});
  }});
  $('lw-paste-in').addEventListener('keydown', (e) => {{
    if (e.key === 'Enter' && !e.isComposing) {{ e.preventDefault(); $('btn-lw-paste-send').click(); }}
    else if (e.key === 'Escape') $('lw-paste-pop').classList.add('hidden');
  }});

  // Direct pointer interaction on cloud browser frame (chrome-top-aware pixel-exact mapping)
  const lwImg = $('lw-img');
  function deskXY(e) {{
    const r = frameShell.getBoundingClientRect();
    const w = (S.stage && S.stage.width) || 1152;
    const h = (S.stage && S.stage.height) || 920;
    const cropTop = activeCropTop();
    const visH = Math.max(100, h - cropTop);
    const u = Math.max(0, Math.min(1, (e.clientX - r.left) / Math.max(1, r.width)));
    const v = Math.max(0, Math.min(1, (e.clientY - r.top) / Math.max(1, r.height)));
    return {{ x: Math.round(u * w), y: Math.round(cropTop + v * visH) }};
  }}
  lwImg.addEventListener('pointerdown', (e) => {{
    if (!isDirectInputAllowed()) return;
    e.preventDefault();
    focusKbdProxy();
    lwImg.setPointerCapture(e.pointerId);
    const p = deskXY(e);
    S.pointer.down = true;
    S.pointer.downTs = performance.now();
    S.pointer.lastTs = S.pointer.downTs;
    S.pointer.trace = [{{ x: p.x, y: p.y, dt_ms: 8, ev: 'down' }}];
  }});
  lwImg.addEventListener('pointermove', (e) => {{
    const now = performance.now();
    if (!S.pointer.down) {{
      if (isDirectInputAllowed() && now - S.pointer.lastHover > 18) {{
        const hp = deskXY(e);
        S.pointer.hover.push({{ x: hp.x, y: hp.y, dt_ms: 18, ev: 'move' }});
        if (S.pointer.hover.length > 10) S.pointer.hover.shift();
        S.pointer.lastHover = now;
      }}
      return;
    }}
    const dt = Math.max(4, Math.round(now - S.pointer.lastTs));
    if (dt < 12) return;
    S.pointer.lastTs = now;
    const p = deskXY(e);
    S.pointer.trace.push({{ x: p.x, y: p.y, dt_ms: dt, ev: 'move' }});
  }});
  lwImg.addEventListener('pointerup', async (e) => {{
    if (!S.pointer.down) return;
    S.pointer.down = false;
    const p = deskXY(e);
    const dwell = Math.max(12, Math.round(performance.now() - S.pointer.downTs));
    S.pointer.trace.push({{ x: p.x, y: p.y, dt_ms: Math.max(8, Math.round(performance.now() - S.pointer.lastTs)), ev: 'up' }});
    const moved = Math.hypot(p.x - S.pointer.trace[0].x, p.y - S.pointer.trace[0].y);
    if (moved < 6 && S.pointer.trace.length <= 4) {{
      const app = S.pointer.hover.slice(-10);
      S.pointer.hover = [];
      await sendStageInput({{ kind: 'click', x: p.x, y: p.y, dwell_ms: dwell, dpr: window.devicePixelRatio || 1, approach: app }});
    }} else {{
      await sendStageInput({{ kind: 'trace', points: S.pointer.trace, dwell_ms: dwell, dpr: window.devicePixelRatio || 1 }});
    }}
    S.pointer.trace = [];
  }});
  lwImg.addEventListener('wheel', (e) => {{
    if (!isDirectInputAllowed()) return;
    e.preventDefault();
    const p = deskXY(e);
    sendStageInput({{ kind: 'scroll', dy: e.deltaY, x: p.x, y: p.y }});
  }}, {{ passive: false }});

  // ===== Draggable Split Handle (32%..64%, double-click resets 38%) =====
  const splitHandle = $('split-handle');
  let resizing = false;
  splitHandle.addEventListener('pointerdown', (e) => {{
    resizing = true;
    document.body.classList.add('is-resizing');
    splitHandle.setPointerCapture(e.pointerId);
  }});
  splitHandle.addEventListener('pointermove', (e) => {{
    if (!resizing) return;
    const areaRect = $('work-area').getBoundingClientRect();
    const rel = ((e.clientX - areaRect.left) / Math.max(1, areaRect.width)) * 100;
    const clamped = Math.max(32, Math.min(64, Math.round(rel * 10) / 10));
    S.splitPct = clamped;
    document.documentElement.style.setProperty('--split-pct', `${{clamped}}%`);
    fitStageFrame();
  }});
  const stopResize = () => {{
    if (!resizing) return;
    resizing = false;
    document.body.classList.remove('is-resizing');
    try {{ localStorage.setItem('sky_split_pct', String(S.splitPct)); }} catch (_e) {{}}
    fitStageFrame();
  }};
  splitHandle.addEventListener('pointerup', stopResize);
  splitHandle.addEventListener('pointercancel', stopResize);
  splitHandle.addEventListener('dblclick', () => {{
    S.splitPct = 38;
    document.documentElement.style.setProperty('--split-pct', '38%');
    try {{ localStorage.setItem('sky_split_pct', '38'); }} catch (_e) {{}}
    fitStageFrame();
  }});

  // Scrubber Navigation
  $('btn-sc-prev').addEventListener('click', () => {{
    if (!S.keyframes.length) return;
    const pos = S.replayIdx !== null ? S.keyframes.findIndex((k) => k.index === S.replayIdx) : S.keyframes.length - 1;
    if (pos > 0) scrubToKeyframe(S.keyframes[pos - 1].index);
  }});
  $('btn-sc-next').addEventListener('click', () => {{
    if (!S.keyframes.length) return;
    const pos = S.replayIdx !== null ? S.keyframes.findIndex((k) => k.index === S.replayIdx) : S.keyframes.length - 1;
    if (pos >= 0 && pos < S.keyframes.length - 1) {{
      if (pos + 1 === S.keyframes.length - 1) jumpToLiveTail();
      else scrubToKeyframe(S.keyframes[pos + 1].index);
    }}
  }});
  let scDrag = false;
  function scrubAtPointer(e) {{
    if (!S.keyframes.length) return;
    const r = $('sc-rail').getBoundingClientRect();
    const frac = Math.max(0, Math.min(1, (e.clientX - r.left) / Math.max(1, r.width)));
    const idx = Math.round(frac * (S.keyframes.length - 1));
    if (idx === S.keyframes.length - 1) jumpToLiveTail();
    else scrubToKeyframe(S.keyframes[idx].index);
  }}
  $('sc-rail').addEventListener('pointerdown', (e) => {{
    if (!S.keyframes.length || e.target.closest('.sc-tick')) return;
    scDrag = true;
    $('sc-rail').setPointerCapture(e.pointerId);
    scrubAtPointer(e);
  }});
  $('sc-rail').addEventListener('pointermove', (e) => {{ if (scDrag) scrubAtPointer(e); }});
  $('sc-rail').addEventListener('pointerup', () => {{ scDrag = false; }});
  $('btn-sc-anchor').addEventListener('click', jumpToLiveTail);

  // ===== Modals, Popovers, Rail Controls =====
  function openModal(id) {{
    closeAllPops();
    const el = $(id);
    if (!el) return;
    S.modalTrigger = document.activeElement;
    el.classList.remove('hidden');
    refreshModalPickers();
    requestAnimationFrame(() => {{
      const f = el.querySelector('input:not([type="hidden"]), textarea, button.cp-trigger, button:not([data-close])');
      if (f && typeof f.focus === 'function') f.focus();
    }});
  }}
  function closeModal(id) {{
    const el = $(id);
    if (!el) return;
    el.classList.add('hidden');
    if (S.modalTrigger && document.contains(S.modalTrigger) && typeof S.modalTrigger.focus === 'function') {{
      try {{ S.modalTrigger.focus(); }} catch (_e) {{}}
    }}
    S.modalTrigger = null;
  }}
  function closeAllPops() {{
    $('pop-plus').classList.add('hidden');
    $('pop-acct').classList.add('hidden');
    document.querySelectorAll('.cp-menu').forEach((m) => m.classList.add('hidden'));
  }}

  function syncTurboUI() {{
    const btn = $('turbo-toggle-btn');
    const dot = $('turbo-dot');
    const sw = $('mem-turbo-switch');
    const on = Boolean(S.turboMode);
    if (btn) {{
      btn.setAttribute('aria-pressed', on ? 'true' : 'false');
      btn.classList.toggle('active', on);
    }}
    if (dot) {{
      dot.className = 'sdot ' + (on ? 'ok' : '');
    }}
    if (sw) {{
      sw.setAttribute('aria-checked', on ? 'true' : 'false');
    }}
  }}

  async function toggleTurboMode(forceVal) {{
    const next = forceVal !== undefined ? Boolean(forceVal) : !S.turboMode;
    const prev = S.turboMode;
    S.turboMode = next;
    S.memory.turbo_mode = next;
    syncTurboUI();
    try {{
      const res = await api('/api/v1/workspace/turbo', {{ method: 'POST', body: {{ enabled: next }} }});
      S.turboMode = Boolean(res.turbo_mode);
      S.memory.turbo_mode = S.turboMode;
      syncTurboUI();
      if (Array.isArray(res.resolved_approvals) && res.resolved_approvals.length) {{
        res.resolved_approvals.forEach((ra) => {{
          const idx = S.approvals.findIndex((a) => a.approval_id === ra.approval_id);
          if (idx >= 0) S.approvals[idx] = ra;
          else S.approvals.push(ra);
        }});
        if (!S.approvals.some((a) => a.status === 'pending') && S.threadStatus === 'awaiting_approval') {{
          S.threadStatus = 'running';
          const thr = S.threads.find((x) => x.id === S.activeThreadId);
          if (thr) thr.status = 'running';
        }}
        renderRail(); syncLayout(); renderChat();
      }}
      toast(S.turboMode
        ? (res.resolved_count ? `已开启全自动模式 · 已自动自审处理 ${{res.resolved_count}} 项操作` : '已开启全自动自审模式')
        : '已切回人工确认模式');
    }} catch (err) {{
      S.turboMode = prev;
      S.memory.turbo_mode = prev;
      syncTurboUI();
      toast(err.message);
    }}
  }}

  if ($('turbo-toggle-btn')) $('turbo-toggle-btn').addEventListener('click', () => toggleTurboMode());
  syncTurboUI();
  $('btn-rail-toggle').addEventListener('click', () => toggleRail());
  $('btn-rail-hide').addEventListener('click', () => toggleRail(false));
  $('rail-scrim').addEventListener('click', () => toggleRail(false));
  if ($('stage-scrim')) $('stage-scrim').addEventListener('click', () => {{ S.splitOpen = false; syncLayout(); }});
  if ($('lw-approval-banner')) $('lw-approval-banner').addEventListener('click', () => {{ S.splitOpen = false; syncLayout(); requestAnimationFrame(() => scrollBottom(true)); }});
  $('btn-theme').addEventListener('click', toggleTheme);
  $('btn-rail-theme').addEventListener('click', toggleTheme);
  $('btn-reopen-live').addEventListener('click', () => {{ S.splitOpen = true; syncLayout(); pullFrameOnce(0); }});

  document.querySelectorAll('.space-tab').forEach((tab) => {{
    tab.addEventListener('click', () => switchSpace(tab.dataset.space));
  }});

  async function newThread() {{
    if (isOverlayMode()) S.railOpen = false;
    const c = await api('/api/v1/workspace/threads', {{ method: 'POST', body: {{ action: 'create', mode: 'single' }} }});
    S.threads.unshift(c.thread);
    S.keyframes = [];
    S.splitOpen = false;
    S.replayIdx = null;
    S.space = 'chat';
    document.querySelectorAll('.space-tab').forEach((x) => x.classList.toggle('active', x.dataset.space === 'chat'));
    $('chat-scroll').classList.remove('hidden');
    $('composer-region').classList.remove('hidden');
    $('space-view').classList.add('hidden');
    await loadThread(c.thread.id);
    $('composer-input').focus();
  }}
  $('btn-new-top').addEventListener('click', newThread);
  $('btn-rail-new').addEventListener('click', newThread);
  $('btn-rail-cmd').addEventListener('click', () => {{
    $('cmd-in').value = ''; S.cmdIdx = 0; renderCmds(); openModal('cmd-modal');
    setTimeout(() => $('cmd-in').focus(), 20);
  }});

  $('btn-plus').addEventListener('click', (e) => {{
    e.stopPropagation();
    $('pop-acct').classList.add('hidden');
    $('pop-plus').classList.toggle('hidden');
  }});
  $('btn-acct-chip').addEventListener('click', (e) => {{
    e.stopPropagation();
    $('pop-plus').classList.add('hidden');
    $('pop-acct').classList.toggle('hidden');
  }});
  document.addEventListener('click', (e) => {{
    if (!e.target.closest('.composer-shell') && !e.target.closest('.cp-wrap')) closeAllPops();
    if (!e.target.closest('#lw-paste-pop') && !e.target.closest('#btn-lw-paste-fab')) $('lw-paste-pop').classList.add('hidden');
  }});

  $('pi-connect').addEventListener('click', () => openModal('modal-account'));
  $('pi-pulse').addEventListener('click', () => openModal('modal-pulse'));
  $('pi-memory').addEventListener('click', () => {{ closeAllPops(); switchSpace('memory'); }});
  $('pi-open-live').addEventListener('click', async () => {{
    closeAllPops();
    try {{
      const res = await api('/api/v1/workspace/stage/open', {{ method: 'POST', body: {{ site: 'news.ycombinator.com' }} }});
      S.stage = res.stage; S.splitOpen = true; S.replayIdx = null; S.frameSeq = 0; syncLayout();
    }} catch (err) {{ toast(err.message); }}
  }});

  document.querySelectorAll('[data-close]').forEach((b) => b.addEventListener('click', () => closeModal(b.dataset.close)));
  document.querySelectorAll('.modal-scrim').forEach((m) => m.addEventListener('click', (e) => {{ if (e.target === m) closeModal(m.id); }}));

  document.querySelectorAll('#seg-acc-os [data-os]').forEach((btn) => {{
    btn.addEventListener('click', () => {{
      S.accOs = btn.dataset.os;
      document.querySelectorAll('#seg-acc-os [data-os]').forEach((x) => x.classList.toggle('active', x === btn));
    }});
  }});

  document.querySelectorAll('.sug-pill').forEach((b) => {{
    b.addEventListener('click', () => {{
      if (b.dataset.sugAct === 'connect') {{ openModal('modal-account'); return; }}
      $('composer-input').value = b.dataset.sug || '';
      submitComposer();
    }});
  }});

  $('btn-send-stop').addEventListener('click', () => {{
    if ($('btn-send-stop').dataset.mode === 'stop') stopRun();
    else submitComposer();
  }});
  $('composer-input').addEventListener('input', (e) => {{
    e.target.style.height = 'auto';
    const nextH = Math.min(156, e.target.scrollHeight);
    e.target.style.height = nextH + 'px';
    e.target.style.overflowY = e.target.scrollHeight > 156 ? 'auto' : 'hidden';
    syncLayout();
  }});
  $('composer-input').addEventListener('keydown', (e) => {{
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {{
      e.preventDefault();
      submitComposer();
    }}
  }});

  // Stage header buttons
  $('btn-lw-close').addEventListener('click', () => {{ S.stageFull = false; S.splitOpen = false; syncLayout(); }});
  $('btn-lw-full').addEventListener('click', () => {{ S.stageFull = !S.stageFull; syncLayout(); }});
  $('btn-lw-chrome').addEventListener('click', () => {{ S.showBrowserChrome = !S.showBrowserChrome; syncLiveWindow(); }});
  $('btn-takeover').addEventListener('click', async () => {{
    const st = S.stage || {{ mode: 'idle' }};
    const isHuman = (st.mode === 'takeover' || st.mode === 'onboarding');
    try {{
      if (isHuman) {{
        const res = await api('/api/v1/workspace/stage/handback', {{ method: 'POST', body: {{}} }});
        S.stage = res.stage;
        if (res.accounts) {{ S.accounts = res.accounts; refreshScopePicker(); renderRail(); }}
        if (st.mode === 'onboarding') S.splitOpen = false;
        syncLayout();
      }} else {{
        S.replayIdx = null;
        const res = await api('/api/v1/workspace/stage/takeover', {{ method: 'POST', body: {{}} }});
        S.stage = res.stage; S.frameSeq = 0; syncLayout(); pullFrameOnce(0);
      }}
    }} catch (err) {{ toast(err.message); }}
  }});

  // Connect account modal submit
  $('form-account').addEventListener('submit', async (e) => {{
    e.preventDefault();
    try {{
      const res = await api('/api/v1/workspace/accounts/connect', {{
        method: 'POST',
        body: {{
          site: S.accSite || (S.platforms[0]?.site || 'xiaohongshu.com'),
          label: $('acc-label').value.trim(),
          os_fingerprint: S.accOs,
          proxy: $('acc-proxy').value.trim(),
          username: $('acc-user').value.trim(),
          password: $('acc-pass').value,
        }},
      }});
      S.accounts = res.accounts || [];
      S.stage = res.stage; S.splitOpen = true; S.replayIdx = null; S.frameSeq = 0;
      $('acc-label').value = ''; $('acc-pass').value = ''; $('acc-user').value = '';
      closeModal('modal-account');
      refreshScopePicker(); renderRail();
      if (S.space === 'identities') renderIdentitiesSpace();
      syncLayout();
      toast('已打开登录视窗');
    }} catch (err) {{ toast(err.message); }}
  }});

  // Create pulse modal submit
  $('form-pulse').addEventListener('submit', async (e) => {{
    e.preventDefault();
    try {{
      const res = await api('/api/v1/workspace/pulses', {{
        method: 'POST',
        body: {{
          action: 'create',
          site: S.pulseSite || (S.platforms[0]?.site || 'xiaohongshu.com'),
          goal: $('pulse-goal').value.trim(),
          interval_min: Number($('pulse-iv').value || 30),
          hour_start: Number($('pulse-h0').value || 9),
          hour_end: Number($('pulse-h1').value || 22),
        }},
      }});
      S.pulses = res.pulses || [];
      if (res.accounts) {{ S.accounts = res.accounts; refreshScopePicker(); }}
      $('pulse-goal').value = '';
      closeModal('modal-pulse');
      renderRail();
      if (S.space === 'autopilot') renderAutopilotSpace();
      toast('已创建定时巡航');
    }} catch (err) {{ toast(err.message); }}
  }});

  // Command Palette (`⌘K`) & Rail Toggle (`⌘.`)
  const CMDS = [
    {{ id: 'new', label: '新建对话', kbd: '', run: newThread }},
    {{ id: 'turbo', label: '开启 / 关闭全自动自审模式', kbd: '', run: () => toggleTurboMode() }},
    {{ id: 'rail', label: '展开 / 收起侧栏', kbd: '⌘.', run: () => toggleRail() }},
    {{ id: 'chat', label: '前往：对话', kbd: '', run: () => switchSpace('chat') }},
    {{ id: 'identities', label: '前往：账号空间', kbd: '', run: () => switchSpace('identities') }},
    {{ id: 'autopilot', label: '前往：自动巡航', kbd: '', run: () => switchSpace('autopilot') }},
    {{ id: 'memory', label: '前往：记忆与偏好', kbd: '', run: () => switchSpace('memory') }},
    {{ id: 'connect', label: '连接新账号', kbd: '', run: () => openModal('modal-account') }},
    {{ id: 'pulse', label: '新建定时巡航', kbd: '', run: () => openModal('modal-pulse') }},
    {{ id: 'theme', label: '切换亮色 / 暗色', kbd: '', run: toggleTheme }},
    {{ id: 'canvas', label: '打开无限画布', kbd: '', run: () => {{ location.href = '/canvas'; }} }},
    {{ id: 'console', label: '打开运行概览', kbd: '', run: () => {{ location.href = '/console'; }} }},
  ];
  function renderCmds() {{
    const q = $('cmd-in').value.trim().toLowerCase();
    const list = CMDS.filter((c) => !q || c.label.toLowerCase().includes(q));
    if (S.cmdIdx >= list.length) S.cmdIdx = 0;
    $('cmd-list').innerHTML = list.map((c, i) => `<button type="button" class="cmd-item ${{i === S.cmdIdx ? 'sel' : ''}}" data-cmd="${{c.id}}">
      <span>${{esc(c.label)}}</span>
      ${{c.kbd ? `<span class="kbd">${{esc(c.kbd)}}</span>` : ''}}
    </button>`).join('');
    $('cmd-list').querySelectorAll('[data-cmd]').forEach((b) => {{
      b.addEventListener('click', () => {{
        const it = CMDS.find((x) => x.id === b.dataset.cmd);
        closeModal('cmd-modal');
        if (it) it.run();
      }});
    }});
  }}
  window.addEventListener('resize', () => {{ syncRailState(); fitStageFrame(); }});
  window.addEventListener('keydown', (e) => {{
    if ((e.metaKey || e.ctrlKey) && e.key === '.') {{
      e.preventDefault();
      toggleRail();
      return;
    }}
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {{
      e.preventDefault();
      if ($('cmd-modal').classList.contains('hidden')) {{
        $('cmd-in').value = ''; S.cmdIdx = 0; renderCmds(); openModal('cmd-modal');
        setTimeout(() => $('cmd-in').focus(), 20);
      }} else closeModal('cmd-modal');
      return;
    }}
    if (e.key === 'Tab') {{
      const openM = ['cmd-modal', 'modal-account', 'modal-pulse'].map((id) => $(id)).find((el) => el && !el.classList.contains('hidden'));
      if (openM) {{
        const focusables = Array.from(openM.querySelectorAll('button:not(:disabled), input:not(:disabled), textarea:not(:disabled), [tabindex]:not([tabindex="-1"])')).filter((el) => el.offsetParent !== null);
        if (focusables.length) {{
          const first = focusables[0], last = focusables[focusables.length - 1];
          if (e.shiftKey && document.activeElement === first) {{ e.preventDefault(); last.focus(); }}
          else if (!e.shiftKey && document.activeElement === last) {{ e.preventDefault(); first.focus(); }}
        }}
      }}
    }}
    if (e.key === 'Escape') {{
      const openM = ['cmd-modal', 'modal-account', 'modal-pulse'].filter((id) => !$(id).classList.contains('hidden'));
      if (openM.length) {{ openM.forEach(closeModal); return; }}
      if (isOverlayMode() && S.railOpen) {{ toggleRail(false); return; }}
      if (S.stageFull) {{ S.stageFull = false; syncLayout(); return; }}
      if (S.threadStatus === 'running' || S.threadStatus === 'streaming' || S.threadStatus === 'awaiting_approval') stopRun();
    }}
  }});
  $('cmd-in').addEventListener('input', () => {{ S.cmdIdx = 0; renderCmds(); }});
  $('cmd-in').addEventListener('keydown', (e) => {{
    const items = Array.from($('cmd-list').querySelectorAll('.cmd-item'));
    if (e.key === 'ArrowDown') {{ e.preventDefault(); S.cmdIdx = (S.cmdIdx + 1) % Math.max(1, items.length); renderCmds(); }}
    if (e.key === 'ArrowUp') {{ e.preventDefault(); S.cmdIdx = (S.cmdIdx - 1 + Math.max(1, items.length)) % Math.max(1, items.length); renderCmds(); }}
    if (e.key === 'Enter' && items[S.cmdIdx]) {{ e.preventDefault(); items[S.cmdIdx].click(); }}
  }});

  if (S.auth) bootstrap();
  else showGate();
}})();
</script>
</body>
</html>"""
