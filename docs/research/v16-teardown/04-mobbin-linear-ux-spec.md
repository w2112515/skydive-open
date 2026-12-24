# Skydive `v1.6` Growth Operations OS — Pixel-Exact UI/UX & Component Architecture Specification

> **Author**: `neon-ux-mobbin` (Principal Product Interaction & Visual Designer)  
> **Date**: 2026-12-23  
> **Scope**: Unified Beyond-Muse Growth Operations OS (`/` & `/app`) in `src/sky/workspace_ui.py` + `src/sky/workspace.py` + `src/sky/gateway.py`  
> **North Star**: **Apple HI × Meta Muse × Linear × Typefully/Buffer × Attio/Superhuman × Raycast × Vercel Analytics**  
> **Hard Baseline**: `src/sky/workspace_ui.py` (5,199 lines, Round-19 `98/98` Beyond-Muse aesthetic), `tests/test_v15_muse_workspace.py` (`156/156` dual-OS baseline), `AGENTS.md` (10 Iron Laws), `docs/direction.md`.

---

## 0. Research Provenance & Benchmark Synthesis

### 0.1 Mobbin Connection & Research Notes
- Read `C:\Users\wpcl1314\.gemini\config\plugins\mobbin\skills\best-practices\SKILL.md` and `C:\Users\wpcl1314\.gemini\config\plugins\mobbin\skills\search\SKILL.md` prior to research.
- **Session tool status**: Mobbin MCP search tools (`search_screens`, `search_flows`, `search_sections`) are not mounted in this worker session (`list_plugin_accounts` reports no connected plugin sign-ins). Per Mobbin skill honesty rules, we report this explicitly rather than fabricating Mobbin URLs, and ground our design synthesis in verified live web benchmarks of shipping Linear, Typefully, Hypefury, Buffer, Attio, Folk, Superhuman, Raycast, Apple Health, and Vercel Analytics interfaces plus a line-by-line audit of Skydive's live `src/sky/workspace_ui.py`, `src/sky/workspace.py`, `src/sky/gateway.py`, `src/sky/tasks.py`, `src/sky/checkin.py`, `src/sky/media_router.py`, and `.agents/skills/x-growth-ops/SKILL.md`.

### 0.2 Six Product Pattern Benchmarks -> Skydive `v1.6` Translations

| Benchmark Product | Real Shipping Pattern Studied | Exact Translation into Skydive `v1.6` | Anti-Pattern Explicitly Rejected |
| :--- | :--- | :--- | :--- |
| **Linear** (Triage Inbox & Cycles) | Fixed-height (`42px–48px`) single-line rows (`status dot` → `platform/handle` → `truncated summary` → right-aligned metadata pills + hover-only action buttons); master-detail split without modal page hops; `J/K` move, `E` dismiss/archive, `H` snooze, `Enter` inspect, `Cmd+Enter` commit; `G`+key space chords. | **Radar Lead Inbox** & **Queue River** rows use flat `1px` hairline-separated single/two-line rows inside a single elevated list surface (zero boxy card-inside-card nesting). Right-aligned tabular metadata (`意图 92` / `ET 12:30`) stays vertically aligned across rows. | Heavy multi-column ERP `<table>` grids with checkbox bulk bars, gray zebra stripes, and wrapped 5-line cell dumps. |
| **Typefully / Hypefury / Buffer** (Thread Studio & Smart Queue) | Distraction-free vertical stacked thread cards with a `2px` vertical connector thread line; dedicated visually distinguished **Auto-Plug / Delayed Self-Reply** child block (`+60s 溯源首评`) with an amber/emerald accent dot; circular SVG character progress ring (`stroke-dasharray/dashoffset`) changing neutral → amber → red; "River" of preset posting time slots with dashed empty-slot `+ 填入草稿` affordances; clean horizontal **Week Strip** (`Mon–Sun`) instead of cramped 35-cell month grid. | **`排期与草稿 (Queue & Studio)`** segmented switcher (`队列流` \| `周历` \| `草稿箱`) + slide-over/inline **Thread & `+60s` Auto-First-Reply Composer** with live SVG char ring (X weighted 280 / XHS title 20 + body 1000), real-time **Main-Post Outlink Guardrail Pill** (preventing the 59 Turbo rejections seen on `@lineitemnotes`), drag/click media dropzone (`4:5` / `16:9` aspect check), `加入下一黄金空档` vs custom time, and 1-click `立即由云浏览器发布`. | Cluttered Ant Design multi-tab publish modals with 14 dropdowns, fake schedule inputs, or forcing manual timestamp picking for every post. |
| **Attio / Folk / Superhuman** (Signal Inbox & Inline Reply) | Inbox *is* the lightweight CRM: split triage queue with compact numerical **Intent Score Pill** (`88`), source snippet + verified external link, and an **always-ready inline editable AI Sniper Reply** inside the focused lead drawer/row; 1-click `批准回复` (enqueues/launches Camoufox) / `延后 (H)` / `忽略 (E)`; optimistic instant removal + undo toast. | **Radar Inbox** inside `线索与战报` combines Linear's single-line triage list with Superhuman's zero-context-switch inline Sniper Reply editor, plus an automatic `去重冷却` indicator (`同作者 7d 冷却`) and direct `Live Computer` handoff when `批准回复` fires. | Legacy CRM lead tables with 18 columns, modal-only reply editors, or blind auto-replying without preview/auditability. |
| **Apple Health / Vercel Analytics** (Restrained Telemetry & SitRep) | Monochrome structural canvas with `1px` hairlines (`--hairline`), `tabular-nums` monospace numeric anchors, and strictly isolated semantic status pills (`optimal` emerald, `warning` amber, `critical` crimson). Zero garish rainbow gradients, zero pie charts, zero 3D bars. | **Published Post Telemetry (`T+2h / T+24h`)** uses a compact 4-metric strip (`浏览 · 收藏 · 回复 · 状态`) per post row with a crisp micro-bar or delta badge and an outlier **`高表现` Winner pill** carrying a 1-click **`按此钩子裂变`** CTA that pre-fills Studio Composer. **Pulse SitRep Stream** shows exact last-run outcome, step count (`15/15 触顶` amber diagnostic), error reason, and 1-click `立即试跑一轮`. | Rainbow ECharts/Chart.js dashboards, vanity "0-token" claims, or silent `9/9` background pulse failures with zero UI trace. |
| **Raycast** (`⌘K` Command Palette & Keycaps) | Crisp `4px–6px` micro-keycaps (`⌘K`, `J`, `K`, `⌘↩`), surface ladder depth via subtle luminance steps + `1px` specular inset highlight, keyboard-navigable universal escape hatch. | Upgrades existing `#cmd-modal` from 12 to **18 fuzzy-searchable commands** covering new spaces (`队列` / `线索与战报`), quick actions (`新建排期内容`, `早间批量扫码`, `立即试跑巡航`), and `G+C/Q/R/A/M` chords. | Buried settings trees or mouse-only toolbar icons without discoverable shortcuts. |
| **Meta Muse** (Calm Entry & Persistent Right Live Stage) | Effortless consumer calm on `/`: time-aware greeting, zero clutter, draggable `38%/62%` right-side **Live Computer** window (`#live-pane`) that stays out of the way until summoned and lets the user watch/intervene seamlessly. | Entry on `/` stays **100% Meta Muse calm** (existing Chat empty state untouched!). Every Growth OS space (`排期与草稿`, `线索与战报`, `账号与巡航`) shares the exact same persistent right-side `#live-pane` (`Camoufox` live stream + recorded keyframe scrubber), turning passive ops lists into a live zero-CDP control room. | Replacing `/` with a noisy B2B dashboard on first paint, or detaching Live Computer so ops jobs run in an invisible black box. |

---

## 1. Existing Codebase Audit (`workspace_ui.py`, `workspace.py`, `test_v15_muse_workspace.py`)

### 1.1 Preserved Invariants & Hard Test Contracts
A strict audit of `tests/test_v15_muse_workspace.py` reveals **exact string, DOM ID, CSS block, and contrast invariants** that `v1.6` MUST preserve (or upgrade without breaking any existing test):

1. **CSS Contrast Assertions (`test_workspace_wcag_aa_contrast_and_mobile_responsive_invariants`, lines 1027–1077)**:
   - Regex extracts hex tokens strictly from `:root { ... }` and `html[data-theme="dark"] { ... }`.
   - Every foreground in `(--ink, --ink-2, --ink-3)` against EVERY background in `(--bg, --surface, --bg-rail, --bg-elevated, --bg-subtle, --bg-pill)` must have contrast **`>= 4.6:1`**.
   - Every semantic token in `(--ok, --warn, --err)` against EVERY background above must have contrast **`>= 4.5:1`**.
   - `--switch-off` against EVERY background above must have contrast **`>= 3.0:1`**.
2. **Exact HTML/DOM Invariants (`test_v15_muse_workspace.py` lines 237–245, 1067–1077)**:
   - **MUST NOT exist** in HTML: `conn-banner`, `sel-channel`, `sel-account`, `matrix-bar`.
   - **MUST exist** in HTML: `gate-screen`, `composer-capsule`, `lw-scrubber`, `sentinel-receipt`, `id="stage-scrim"`, `id="lw-approval-banner"`, `id="turbo-toggle-btn"`, `aria-pressed="false"`, `id="mem-turbo-switch"`, `开启后由独立 AI 自审并自动执行发帖、回复与资料保存；注销与支付仍需本人确认`, `@media (max-width: 600px)`, `grid-2`, `grid-3`.
   - **IMPORTANT Emoji/Glyph Conflict Finding**: `test_v15_muse_workspace.py` lines 1073–1075 currently assert exact literal strings containing the lightning glyph `"⚡ 全自动"`, `"⚡ 自审通过 · 已自动执行"`, and `"⚡ 自审拦截 · 已退回重拟"` (and `workspace_ui.py:2337, 3463, 4230, 4233` render them).
     * **Resolution for `v1.6`**: In all **new `v1.6` UI surfaces**, enforce **100% zero emoji icons (`1.5px` linear SVG only)**. For the 3 legacy `v1.5` Turbo strings, we specify a clean coordinated upgrade in `tests/test_v15_muse_workspace.py` (Option A: replace literal `⚡` with `<svg class="ico ico-xs">...</svg>` bolt icon + `"全自动"` / `"自审通过 · 已自动执行"` / `"自审拦截 · 已退回重拟"` and update those 3 assertions + `step_summaries` assertion on line 1256 in sync) OR preserve the text label while stripping emoji from all icons — **Recommended: Option A** so the `inquisitor` zero-emoji gate passes 100% with zero exceptions!
3. **API & Security Invariants**:
   - All mutating workspace cookie requests require `X-Sky-Workspace: 1` CSRF header (`gateway.py:179-182`).
   - Internal `tenant_id` MUST NEVER leak in any JSON response (`test_v15_muse_workspace.py:291, 654, 1137`).
   - All HTML responses keep `X-Frame-Options: SAMEORIGIN` and `Referrer-Policy: no-referrer` (`gateway.py:118-120`).
   - Internal workspace profiles (`ws-default`, `_ws_*`, `acc_*`) MUST remain hidden from user-facing account lists (`workspace.py:1425`, `test_v15_muse_workspace.py:714`).
   - Existing `data-space` identifiers (`chat`, `identities`, `autopilot`, `memory`) — see §3.1 for backward-compatible space routing!

### 1.2 Real Pain Points Exposed on Live `nl-hostdzire-hath:8775` (`v15_muse.db`)
Directly from the live `@lineitemnotes` operational audit (`#7`):
1. **No Content Queue or Thread + `+60s` Auto-First-Reply UI**: Posting 1 chart post + 1 source-link self-reply required opening 21 chat threads and triggered 59 Turbo rejections.
2. **Silent `9/9` Pulse Failures**: Missions `#5/#6/#7` failed 9/9 times (hitting default `max_steps_per_pulse=15` and lacking SitRep rows), yet `自动巡航` only showed a toggle switch with zero run telemetry, zero failure reason, and no "Run 1 test pulse now" button.
3. **Unwired Dark Tables (`leads = 0`, `interaction_ledger.metrics_json = {}`)**: Both tables already exist in `src/sky/tasks.py:311-350`, and `GET/POST /api/v1/leads` already exists in `src/sky/gateway.py:564-584, 994-995`, yet `/` has zero UI for Radar leads or `T+2h/T+24h` post performance.
4. **Invisible Account Risk (`proxy_group='direct'` on `x.com` US-East, `trust_score=15.0`, no Cookie TTL, no `/checkin` trigger)**: `renderIdentitiesSpace()` (`workspace_ui.py:3280-3336`) only shows platform + OS chips — completely hiding that `@lineitemnotes` is running on a datacenter IP (`has_proxy: false`), hiding `timezone_id`, hiding daily action quota usage, and hiding the existing `/checkin/<batch_token>` QR renewal hub (`src/sky/checkin.py`).
5. **Silent `4,000`-char `rules_md` Truncation**: `workspace.py:3765` silently clips `rules_md[:4000]` with no live counter in `记忆与偏好`. (`v1.6` upgrades backend limit to `16,000` chars and adds a subtle tabular char counter on the textarea.)

---

## 2. Design Token System & WCAG 2.2 AA Verification

We extend `src/sky/workspace_ui.py`'s existing **Alabaster (`#F9F8F5`) / Obsidian (`#0B0B0E`)** surface ladder with **zero visual break**, adding only 1 restrained semantic accent (`--info` for scheduled/active queue slots) and structural micro-tokens for dense Linear/Typefully lists.

### 2.1 Complete Token Ladder (Exact Hex & Verified Contrast)

All ratios below were mathematically verified via WCAG 2.2 relative luminance formula against **all** surface backgrounds (`--bg`, `--surface`, `--bg-rail`, `--bg-elevated`, `--bg-subtle`, `--bg-pill`) AND composited `--*-soft` pill backgrounds:

```css
:root {
  /* Existing v1.5 Surface Ladder (UNCHANGED — 100% preserved) */
  --bg: #f9f8f5;
  --surface: #ffffff;
  --bg-rail: #f4f3ef;
  --bg-canvas: #f4f3ef;
  --bg-elevated: #ffffff;
  --bg-subtle: #f2f1ec;
  --bg-pill: #eeede7;
  --bg-hover: rgba(18, 18, 21, 0.045);
  --bg-active: rgba(18, 18, 21, 0.065);
  --hairline: rgba(18, 18, 21, 0.075);
  --hairline-strong: rgba(18, 18, 21, 0.14);

  /* Existing v1.5 Typography & Semantic Tokens (WCAG AA >= 5.52:1 across all surfaces!) */
  --ink: #121215;          /* min 15.94:1 */
  --ink-2: #494952;        /* min  7.59:1 */
  --ink-3: #5d5d67;        /* min  5.55:1 */
  --switch-off: #7b7b85;   /* min  3.57:1 (>= 3.0 UI non-text) */
  --ok: #166534;           /* min  6.08:1 | on --ok-soft:   5.61–6.33:1 */
  --ok-soft: rgba(22, 101, 52, 0.08);
  --warn: #92400e;         /* min  6.04:1 | on --warn-soft: 5.57–6.28:1 */
  --warn-dot: #d97706;
  --warn-soft: rgba(146, 64, 14, 0.08);
  --err: #b91c1c;          /* min  5.52:1 | on --err-soft:  5.02–5.66:1 */
  --err-soft: rgba(185, 28, 28, 0.08);

  /* v1.6 Additive Tokens */
  --info: #1d4ed8;         /* min  5.71:1 | on --info-soft: 5.26–5.93:1 */
  --info-soft: rgba(29, 78, 216, 0.08);
  --row-selected: rgba(18, 18, 21, 0.055);
  --row-focus-bar: #121215;
  --slot-dashed: rgba(18, 18, 21, 0.16);
  --thread-rail: rgba(18, 18, 21, 0.14);
  --meter-track: rgba(18, 18, 21, 0.09);
  --ring-track: rgba(18, 18, 21, 0.12);
}

html[data-theme="dark"] {
  /* Existing v1.5 Surface Ladder (UNCHANGED) */
  --bg: #0b0b0e;
  --surface: #131317;
  --bg-rail: #0f0f13;
  --bg-canvas: #0f0f13;
  --bg-elevated: #131317;
  --bg-subtle: #1a1a20;
  --bg-pill: #1a1a20;
  --bg-hover: rgba(255, 255, 255, 0.055);
  --bg-active: rgba(255, 255, 255, 0.075);
  --hairline: rgba(255, 255, 255, 0.08);
  --hairline-strong: rgba(255, 255, 255, 0.14);

  /* Existing v1.5 Typography & Semantic Tokens (WCAG AA >= 5.63:1 across all surfaces!) */
  --ink: #f4f4f7;          /* min 15.78:1 */
  --ink-2: #b4b4be;        /* min  8.42:1 */
  --ink-3: #92929e;        /* min  5.63:1 */
  --switch-off: #71717e;   /* min  3.60:1 (>= 3.0 UI non-text) */
  --ok: #34d399;           /* min  9.01:1 | on --ok-soft:   7.38–7.99:1 */
  --ok-soft: rgba(52, 211, 153, 0.11);
  --warn: #fbbf24;         /* min 10.37:1 | on --warn-soft: 8.51–9.22:1 */
  --warn-dot: #f59e0b;
  --warn-soft: rgba(251, 191, 36, 0.10);
  --err: #f87171;          /* min  6.26:1 | on --err-soft:  5.35–5.82:1 */
  --err-soft: rgba(248, 113, 113, 0.11);

  /* v1.6 Additive Tokens */
  --info: #60a5fa;         /* min  6.81:1 | on --info-soft: 5.73–6.21:1 */
  --info-soft: rgba(96, 165, 250, 0.11);
  --row-selected: rgba(255, 255, 255, 0.065);
  --row-focus-bar: #f4f4f7;
  --slot-dashed: rgba(255, 255, 255, 0.16);
  --thread-rail: rgba(255, 255, 255, 0.16);
  --meter-track: rgba(255, 255, 255, 0.10);
  --ring-track: rgba(255, 255, 255, 0.14);
}
```

### 2.2 Strict Craft & Restraint Rules
1. **Zero Emoji Icons**: 100% custom `1.5px` stroke, `stroke-linecap="round"`, `stroke-linejoin="round"`, `viewBox="0 0 24 24"` linear SVG icons (`svg.ico` `15px`, `svg.ico-sm` `13.5px`, `svg.ico-xs` `12px`).
2. **Zero Boxy Card Nesting**: Inside list views (`队列流`, `线索收件箱`, `巡航战报`, `已发帖数据`), items are **flat `1px --hairline` rows** inside a single `.ops-list` container (`border-radius: 12px; border: 1px solid var(--hairline); background: var(--bg-elevated)`). Never stack rounded cards inside rounded cards.
3. **Zero Explanatory Helper Paragraphs**: No prose paragraphs explaining "什么是智能队列" or "提示：系统会在主帖发布后自动发送首评". Labels are self-evident micro-copy (`+60s 溯源首评`, `ET 12:30 空档`, `今日 2/8`), and guardrails surface *only* when triggered (e.g., an inline amber pill when a URL is typed into an X main post).
4. **Zero B2B Multi-Column ERP Grids**: No `<thead>` 8-column admin tables. Every row follows Linear's `Left Anchor (status + primary content) -> Right Aligned Tabular Metadata -> Hover Action Strip` anatomy.
5. **Zero Native `<select>`**: All dropdowns (account picker, platform picker, timezone picker, slot preset picker) reuse `mountPicker()` (`.cp-wrap` / `.cp-trigger` / `.cp-menu`).
6. **Zero Dead Buttons**: Every button, pill, slot, and row click maps 1-to-1 to a real backend endpoint or live stage action (§8 API Contract Map).
7. **Monospace Tabular Alignment**: Every timestamp, quota (`2/8`), intent score (`92`), view/bookmark/reply count (`12.4K`), character count (`214/280`), and TTL (`31h`) uses `.mono.num`.

---

## 3. Navigation Architecture & Global App Shell (`/` & `/app`)

### 3.1 Left Collapsible Rail (`240px`) — Upgraded to 5 Precision Spaces

The existing `#nav-rail` (`240px`, collapsible via `⌘.`, auto-overlay when `width < 1180` or `splitOpen`) evolves cleanly from 4 to **5 top-level spaces** while preserving full backward compatibility for `switchSpace()` callers:

| Order | Label | `data-space` | Shortcut (`G` chord) | Right Counter Badge ID | Scope & Legacy Alias |
| :---: | :--- | :--- | :---: | :--- | :--- |
| 1 | **对话** | `chat` | `G C` | *(none — thread list below)* | Default entry on `/` (100% Meta Muse calm preserved!) |
| 2 | **排期与草稿** | `queue` | `G Q` | `#cnt-queue` (scheduled count) | Segmented: `队列流` \| `周历` \| `草稿箱` + Thread Studio Composer |
| 3 | **线索与战报** | `radar` | `G R` | `#cnt-radar` (unreviewed leads; amber dot if any failed pulse) | Segmented: `线索收件箱` \| `巡航战报` \| `已发帖数据` |
| 4 | **账号与巡航** | `accounts` | `G A` | `#cnt-accts` (account count; amber dot if any risk/expired) | Unified cockpit: **账号健康矩阵** + **7×24 巡航调度** (merges legacy `identities` + `autopilot` cleanly!) |
| 5 | **记忆与门禁** | `memory` | `G M` | *(none)* | Brand voice, `16,000`-char `rules_md` with live counter, `Turbo Mode` switch, Webhook, Owner/Invite Access Gate |

> **Backward Compatibility Guarantee**: `switchSpace(space)` accepts legacy keys `'identities'` and `'autopilot'` and routes both to `'accounts'` (scrolling smoothly to `#sec-accounts` or `#sec-pulses`), keeping `CMDS` search queries (`账号空间`, `自动巡航`) and any existing scripts 100% intact.

### 3.2 Spatial Proportions Across Viewports

```
Desktop Full (1440×900, Live Computer Closed):
┌──────────────┬───────────────────────────────────────────────────────────────┐
│ #nav-rail    │ #conv-pane (100% remaining = 1200px)                          │
│ 240px        │  ├── .topbar (48px) [rail-btn? | Space/Thread Title | Turbo | 云浏览器 | + | Theme]
│              │  └── #space-view (max-width: 920px centered; 24px 32px pad)   │
│  [Skydive]   │      OR #chat-scroll + #composer-region (when space === chat) │
│  [+ 新对话][⌘K]│                                                              │
│  ──────────  │                                                               │
│  对话        │                                                               │
│  排期与草稿 3│                                                               │
│  线索与战报 7│                                                               │
│  账号与巡航 2│                                                               │
│  记忆与门禁  │                                                               │
│  ──────────  │                                                               │
│  [Recent     │                                                               │
│   Threads]   │                                                               │
│  ──────────  │                                                               │
│  画布 概览 ☀ │                                                               │
└──────────────┴───────────────────────────────────────────────────────────────┘

Desktop Split (1440×900, Live Computer Open — rail auto-collapses to overlay!):
┌─────────────────────────────────────────┬──┬─────────────────────────────────┐
│ #conv-pane (--split-pct: 38%..44%)      │8p│ #live-pane (56%..62%, >=440px)  │
│  min-width: 360px (420px in ops spaces) │x │  .live-window (16px radius)     │
│  ├── .topbar (48px)                     │h │   ├── .lw-bar (40px unified)    │
│  └── Active Space (Chat / Queue / Radar │a │   ├── .lw-stage (zero-letterbox)│
│      / Accounts) adapts to 1-col stream │n │   │    + #lw-context-chip       │
│      without horizontal overflow!       │d │   │    (e.g. "队列 #14 · 主帖") │
│                                         │l │   └── .lw-scrubber (44px)       │
│                                         │e │        (live or recorded steps) │
└─────────────────────────────────────────┴──┴─────────────────────────────────┘
```

### 3.3 Topbar (`48px`) Behavior Per Space
Keep the topbar featherlight — **never exceed 4 controls on the right**:
- **Left**: `#btn-rail-toggle` (when rail collapsed/overlay) + contextual title `#tb-title` (empty on blank Chat; thread title on active Chat; space title on narrow viewports) + optional subtle **Global Account Filter Pill** (`#tb-acct-filter`, visible only in `queue` and `radar` when `accounts.length >= 2`, reusing `mountPicker` compact pill: `全部账号` / `@lineitemnotes`).
- **Right**:
  1. `#turbo-toggle-btn` (`aria-pressed`, `1.5px` bolt SVG + `全自动`, emerald tint when active);
  2. `#btn-reopen-live` (visible whenever `hasStageContent() && !splitOpen`, shows pulsing dot when a Camoufox job is live);
  3. `#btn-new-top` (in `chat`: 新对话; in `queue`: 新建内容 — opens Studio Composer);
  4. `#btn-theme` (only when rail is hidden/overlay).

---

## 4. Space 1: `排期与草稿 (Queue & Studio)` (`data-space="queue"`)

Designed as **Typefully's writing calm × Buffer's slot river × Linear's row precision**, directly eliminating ad-hoc chat posting and the 59 main-post-URL rejections seen in production.

### 4.1 Header & Segmented View Bar (`#space-queue`)

```
┌──────────────────────────────────────────────────────────────────────────────┐
│ 排期与草稿                                                                   │
│ [ 队列流 (4) | 周历 | 草稿箱 (2) ]        [ 黄金时段设置 ]  [ + 新建内容 ]   │
└──────────────────────────────────────────────────────────────────────────────┘
```
- **Header layout**: Single horizontal flex bar (`margin-bottom: 18px`), title `20px / 500 / -0.02em` on top-left or inline with segmented control `.seg-group` (`#queue-seg`), right side has 1 quiet button (`#btn-slot-config`: `时段设置`) and 1 primary ink CTA (`#btn-new-post`: `+ 新建内容`, shortcut `C`).
- **Account Filter Bar** (only rendered if `accounts.length >= 1`): Compact single-line pill strip right under header if `>= 2` accounts (`全部` · `@lineitemnotes` · `@xhs_lab`), plus right-aligned timezone & next-slot indicator (`美东 ET · 下一空档 今日 12:30`, `.mono.num`, `--ink-3`).

### 4.2 Sub-View A: `队列流` (Smart Slot River — Default)

Grouped by day (`今天 · 周三 12/23`, `明天 · 周四 12/24`, `周五 12/25`…). Each day section contains a single flat `.ops-list` container mixing **scheduled items** and **dashed open golden slots** in chronological order (Buffer/Typefully river pattern):

```
今天 · 周三 12/23                                              美东 ET (UTC-5)
┌──────────────────────────────────────────────────────────────────────────────┐
│ ●  08:45  @lineitemnotes  Amazon trailing 12M FCF swung by -$80.6B…          │
│                           [1 图] [+60s 首评]    已发布 · 12.4K   [回看] [↗] │
├──────────────────────────────────────────────────────────────────────────────┤
│ ◉  12:30  @lineitemnotes  AWS silent API quota cut: 2025 vs 2026 Wayback…    │
│           ±8m 抖动         [2 帖串] [1 图] [+60s 首评]  待发布  [立即发][编辑]│
├──────────────────────────────────────────────────────────────────────────────┤
│ ◌  19:15  空档 · 晚间轻巡航窗口                              [ + 填入此空档 ] │
└──────────────────────────────────────────────────────────────────────────────┘
```

**Pixel-exact row anatomy (`.q-row`)**:
- **Height**: `min-height: 54px; padding: 10px 14px; display: flex; align-items: center; gap: 12px; border-bottom: 1px solid var(--hairline)`.
- **Left Time & Status Column (`width: 78px; flex-shrink: 0`)**:
  - `.sdot` (`6px`):
    * `queued` / `scheduled`: neutral/info dot (`--info`)
    * `publishing` / `waiting_self_reply`: pulsing emerald dot (`ok pulse`) + live phase micro-label (`发布中` / `等待首评 42s`)
    * `published`: solid emerald (`ok`)
    * `partial_reply_failed` (main post live, self-reply failed!): solid amber (`warn`)
    * `failed`: solid crimson (`err`)
  - Scheduled local time (`12:30`, `13px`, `.mono.num`, `font-weight: 500`), optional `±8m` jitter sub-label (`10.5px`, `--ink-3`).
- **Center Content Preview (`flex: 1; min-width: 0`)**:
  - Line 1 (`13.5px`, `font-weight: 450`, `--ink`, single-line ellipsis): Main post first line (never raw JSON).
  - Line 2 (`11.5px`, `--ink-3`, flex row `gap: 6px`):
    * Account pill (`@lineitemnotes` + tiny `12px` platform SVG glyph)
    * Optional media micro-thumb (`18×18px`, `border-radius: 4px`, `object-fit: cover`, `1px --hairline`) + count (`1 图` / `视频`)
    * Optional thread count chip (`3 帖串`, `.chip-micro`)
    * Optional **`+60s 溯源首评`** chip (`1.5px` link-reply SVG + `+60s 首评` — colored `--ok` once self-reply is live, `--warn` if main post live & self-reply pending/failed!)
- **Right Metadata & Actions (`flex-shrink: 0; display: flex; align-items: center; gap: 8px`)**:
  - Default resting state: Compact status pill (`待发布` / `发布中` / `已发布` / `仅主帖成功` / `发布失败`, height `22px`, `11.5px`, `.status-pill`).
  - Hover / Keyboard-focus (`.q-row.is-selected` or `:hover`, always visible on coarse touch): Inline action strip slides in cleanly (`opacity: 1`):
    * If `scheduled` / `draft`: **`立即发布`** (`#btn-q-now-{id}` — triggers `POST /api/v1/workspace/queue/{id}/publish-now` & opens right-pane **Live Computer**!), **`编辑`** (opens Studio Drawer), **`取消`** (icon-btn `×`).
    * If `publishing` / `waiting_self_reply`: **`观看实况`** (focuses right-pane **Live Computer** live stream!).
    * If `published` / `failed` / `partial_reply_failed`: **`回看录屏`** (opens right-pane **Live Computer** scrubber at that job's keyframes!), and for `partial_reply_failed` a direct amber **`补发首评`** button (idempotent — NEVER re-posts main post!).
- **Open Golden Slot Row (`.q-slot-empty`)**:
  - `min-height: 44px; padding: 8px 14px; border-bottom: 1px dashed var(--slot-dashed); color: var(--ink-3);`
  - Hover lifts background to `--bg-hover` and reveals crisp **`+ 填入此空档`** pill (`--ink`). Clicking opens Studio Composer pre-bound to that exact `scheduled_at` timestamp and account!

### 4.3 Sub-View B: `周历` (Clean 7-Day Horizontal Week Strip)

No bloated 35-day Outlook month grid. Inspired by **Typefully's Week Strip** adapted to both full width (`920px`) and split width (`420px`):
- **Top Week Navigator**: `<` `12月21日 – 12月27日` `>` + `今天 (T)` button.
- **Desktop (`>720px` & `!splitOpen`)**: 7 equal columns (`grid-template-columns: repeat(7, minmax(0, 1fr))`, `1px --hairline` dividers inside a single `12px`-radius `.week-board`).
  - Day Header (`height: 44px`): Weekday (`周三`) + date pill (`23`, solid `--cta-bg` circle on today).
  - Compact Post Chips inside each day column: Time (`.mono.num` `12:30`) + status dot + 2-line clamped title + tiny `+首评` / media indicator. Supports **HTML5 Drag & Drop** across day columns (updating `scheduled_at` date while preserving time slot, with dashed drop-target highlight + optimistic toast `已移至 周四 12:30`).
  - Bottom of each column: Subtle `+` ghost button revealed on column hover to schedule directly into that day.
- **Split Mode or Mobile (`<=720px` or `splitOpen`)**: Automatically collapses into a **7-day horizontal date strip** (`一 21 | 二 22 | [三 23] | 四 24 ...`) with dot indicators underneath, showing the selected day's compact vertical river below — **zero horizontal scroll overflow!**

### 4.4 Sub-View C: `草稿箱` (Drafts Shelf)
- Flat `.ops-list` of unscheduled drafts (`status === 'draft'`), showing origin tag (`对话转入` / `高表现裂变` / `手动起草`), body preview, media thumb, and 1-click **`加入下一空档`** (`#btn-draft-queue-{id}`), **`编辑`**, **`删除`**.
- Also includes a clean bridge from Space 0 (`对话`): every `draft` deliverable card in Chat (`workspace_ui.py:4289-4299`) gains a quiet **`存入排期`** button next to `复制`, transferring the AI-written draft straight into Studio Composer!

### 4.5 Distraction-Free Thread & `+60s` Auto-First-Reply Studio Composer (`#modal-studio` / Slide-Over Sheet)

When clicking **`+ 新建内容`**, **`填入此空档`**, or editing any item, a calm **right-anchored or centered Studio Sheet** (`max-width: 640px`, full-height `calc(100dvh - 32px)` on desktop, full-screen sheet on `390×844` mobile) opens with **Typefully's exact vertical thread-card anatomy**:

```
┌──────────────────────────────────────────────────────────────────────────────┐
│ 新建发布内容                         [@lineitemnotes · X ▾]         [ × ]    │
├──────────────────────────────────────────────────────────────────────────────┤
│  ┌─ 1 ────────────────────────────────────────────────────────────────────┐  │
│  │ 主帖正文                                            [ ◯ 184 / 280 ]   │  │
│  │ Amazon's trailing 12-month free cash flow swung by -$80.6B in seven    │  │
│  │ quarters:                                                              │  │
│  │ • FY2024: +$38.2B                                                      │  │
│  │ • Q3 2026 TTM: -$42.4B                                                 │  │
│  │                                                                        │  │
│  │ [ ⚠ 检测到主帖含外部链接 · X 会限流 50-90% ]  [ 一键移至溯源首评 → ]    │  │
│  │                                                                        │  │
│  │ ┌──────────┐                                                           │  │
│  │ │ [Chart]× │  [ + 上传图片/视频 (拖放或粘贴 · 建议 4:5 或 16:9) ]       │  │
│  │ │ 1200×1500│                                                           │  │
│  │ └──────────┘                                                           │  │
│  └────────────────────────────────────────────────────────────────────────┘  │
│    │   (2px vertical --thread-rail connector)                                │
│    ├  [ + 添加续帖 (#2) ]                                                    │
│    │                                                                         │
│  ┌─ ↳ 溯源首评（Auto First-Reply）─────────────────────── [ 延迟 +60s ▾ ] ┐  │
│  │ Primary source — SEC EDGAR (Amazon.com, Inc. Form 10-Q Q3 2026):       │  │
│  │ https://www.sec.gov/ix?doc=/Archives/edgar/data/1018724                │  │
│  │                                                    [ ◯ 118 / 280 ]     │  │
│  └────────────────────────────────────────────────────────────────────────┘  │
├──────────────────────────────────────────────────────────────────────────────┤
│ [ 存草稿 ]             [ 立即由云浏览器发布 ]   [ 加入下一空档 (12:30) ▾ ]   │
└──────────────────────────────────────────────────────────────────────────────┘
```

**Pixel-exact interactive mechanics inside Studio Composer**:
1. **Account & Platform Header Picker (`#st-acct-picker`)**: Custom `mountPicker` showing connected accounts (`@lineitemnotes · X`, `@brand · 小红书`). Switching platform dynamically updates character rules & media guidance:
   - **`x.com`**: Weighted char counter (ASCII=1, CJK/Emoji=2, URL=23; limit `280`, expandable to `4000` if account tagged X Premium); enables **Main-Post Outlink Guardrail**; enables **`+60s` Auto First-Reply** block by default.
   - **`xiaohongshu.com`**: Reveals crisp single-line **笔记标题 (`#st-title`, limit `20` chars)** above正文 (`limit 1000` chars) + `#标签` strip; media upload marked required (`至少 1 张封面图`).
   - **`reddit.com`**: Reveals `r/subreddit` + Title (`300` chars) + Body/Link fields.
   - **`channels.weixin.qq.com` / `douyin.com`**: Short title (`7–15` / `30` chars) + media dropzone (`EphemeralBrowserPipe` zero-retention upload badge: `上传后自动清理`).
2. **SVG Character Progress Ring (`.char-ring`, `20×20px`)**:
   - `r="7.5"`, circumference `47.12`. `stroke-dashoffset = 47.12 * (1 - min(1, used/limit))`.
   - Color thresholds: `< 85%` -> `var(--ink-3)`, `85%..100%` -> `var(--warn-dot)` + exact remaining number shown, `> 100%` -> `var(--err)` + negative overflow `-14` + primary publish CTA shows `超出字数限制` warning state.
3. **Live Outlink & Rule Guardrail Strip (`#st-guard-bar`)** — **Client-Side Zero-Latency Pre-Check**:
   - **Rule A (X Main-Post URL)**: Instant regex `/https?:\/\/\S+/i` on Block `#1` when platform is `x.com`. Renders an inline `--warn-soft` bar with a **1-click `[ 一键移至溯源首评 → ]`** button that strips the URL cleanly from Block `#1`, appends it into the Auto-First-Reply block, and opens/enables Auto-First-Reply!
   - **Rule B (Language Purity)**: If `S.memory.rules_md` matches English-only (`100% English` / `zero Chinese`) and Block `#1` contains CJK characters, shows an inline `--warn-soft` pill: `当前工作区规则要求纯英文`.
   - **Rule C (AI-Slop / Hashtag Warning)**: Soft neutral hint if `>= 2` `#hashtags` or `🧵` detected on `x.com`.
   - **Rule D (Media Aspect Ratio Check)**: When an image is uploaded (`POST /api/v1/workspace/media`), reads natural `w×h` client-side and shows dimension badge (`1200×1500 · 4:5 黄金比例` in `--ok`, or amber `比例偏窄 · 建议 3:4 至 2:1` if outside safe X crop ratio).
4. **Real Media Upload Dropzone (`#st-media-drop`)**:
   - Supports click-to-browse, drag-and-drop, and `Cmd/Ctrl+V` clipboard image paste directly inside any thread textarea!
   - Uploads via `POST /api/v1/workspace/media` (multipart/binary or base64 JSON with `X-Sky-Workspace: 1`), shows inline upload progress hairline (`2px` top edge bar), thumbnail preview (`64×64px` rounded `8px`), file size, aspect badge, and 1-click `×` remove. Up to `4` images per X post or `1` video (`<=150MB`).
5. **Auto-First-Reply (`#st-self-reply-card`)**:
   - Connected visually to the last thread card via a `2px` dashed `--thread-rail` spine with a subtle `↳` curved branch SVG.
   - Delay picker (`+30s` / **`+60s` (default)** / `+180s` / `+5m` / `关闭`).
   - Idempotency clarity: Micro-badge shows `主帖验活取真链后自动跟评` (never double-posts main post on retry).
6. **Three Clear Footer CTAs (Keyboard-First)**:
   - Left quiet button: **`存草稿`** (`status='draft'`).
   - Right secondary button: **`立即由云浏览器发布`** (`POST /api/v1/workspace/queue/{id}/publish-now`) — closes Studio Sheet, **immediately slides open the right-side `Live Computer` (`#live-pane`)**, and streams `Camoufox` publishing live!
   - Right primary ink split-CTA: **`加入下一空档 (ET 12:30)`** (`Cmd/Ctrl+Enter`) with a tiny chevron menu allowing **`自定义时间`** (inline date + hour/min picker respecting the account's `timezone_id`).

### 4.6 Golden Time Slots Config Popover (`#modal-slots`)
- Triggered from `时段设置` in Space 1 header.
- Shows selected account's timezone (`America/New_York · 美东`) and editable preset slots (e.g., `08:45`, `12:30`, `19:15`, weekday mask `周一–周五` vs `每天`, human jitter `±10 分钟`).
- Adding/removing a slot takes 1 click (`+ 添加时段`) and immediately updates the dashed empty slots in `队列流`.

---

## 5. Space 2: `线索与战报 (Radar Inbox & Analytics)` (`data-space="radar"`)

Directly solves the two biggest dark-table & silent-failure gaps discovered on `nl-hostdzire-hath`: **unwired `leads` (`0` rows surfaced)**, **invisible `9/9` failed pulses**, and **empty `interaction_ledger.metrics_json` (`T+2h/T+24h`)**.

### 5.1 Header & Segmented Sub-Views (`#space-radar`)

```
┌──────────────────────────────────────────────────────────────────────────────┐
│ 线索与战报                                                                   │
│ [ 线索收件箱 (5) | 巡航战报 (3) | 已发帖数据 (12) ]     [ 全部账号 ▾ ]       │
└──────────────────────────────────────────────────────────────────────────────┘
```

### 5.2 Sub-View A: `线索收件箱` (Linear × Attio × Superhuman Sniper Triage)

A **Master-Detail Split** (when `Live Computer` is closed and viewport `>= 980px`: `46%` single-line list / `54%` inline Sniper Reply inspector; when `Live Computer` opens or viewport `< 980px`: single-column accordion where the selected row expands inline smoothly so `Live Computer` keeps `56%–62%` width!).

```
┌─ 线索列表 (J/K 切换 · E 忽略 · H 延后) ────┬─ 详情与狙击回复 ─────────────────────────┐
│ Filter: [ 待处理 5 | 已回复 8 | 全部 ]      │ @sarah_cloud · X · 12 分钟前     [意图 94]│
│ ───────────────────────────────────────────│                                          │
│ ▌● @sarah_cloud  X   AWS NAT Gateway bill… │ "Our AWS NAT Gateway bill jumped 3.4x    │
│                 [Tier-2 互关]   [94] 12m   │  after moving AI inference workers..."   │
│ ───────────────────────────────────────────│ [ ↗ 查看原帖 x.com/sarah_cloud/status/… ]│
│  ● @fin_notes    X   Anyone tracked Q3 Cap…│                                          │
│                 [Tier-1 <15m]   [88]  9m   │ ─── AI 狙击回复草稿 (已过防广与语种校验) ──│
│ ───────────────────────────────────────────│ ┌──────────────────────────────────────┐ │
│  ○ r/SaaS        RD  Looking for zero-CDP… │ │ Worth checking Footnote 7 in Q3's    │ │
│                 [高意向提问]     [85] 38m   │ │ 10-Q: egress line-item grew 2.1x...  │ │
│ ───────────────────────────────────────────│ └──────────────────────────────────────┘ │
│  ○ @dev_ops_k    LD  多账号防关联容器方案求… │ 142 / 280 · 0 外链 · 纯英文 · 冷却正常     │
│                 [评论线索]       [79]  1h   │                                          │
│                                            │ [ 忽略 (E) ] [ 延后 (H) ]                │
│                                            │           [ 批准并由云浏览器回复 (⌘↩) ]  │
└────────────────────────────────────────────┴──────────────────────────────────────────┘
```

**Pixel-exact components & interactions**:
1. **Single-Line Triage Row (`.lead-row`)**:
   - Fixed compact height (`48px`), `1px --hairline` bottom border, `2px` left `--row-focus-bar` when focused (`J/K`).
   - Left: Intent status dot (`ok` if `intent_score >= 85`, `warn` if `65..84`, muted if `< 65`) + Author handle (`@sarah_cloud`, `13px / 500`) + 1-line truncated post snippet (`--ink-2`).
   - Right-aligned metadata (tabular): Tier/Source micro-tag (`Tier-1 <15m` / `Tier-2 互关` / `高意向`), **Intent Score Pill** (`.score-pill`: `94` in `--ok-soft`/`--ok` when `>= 85`, `--warn-soft`/`--warn` when `65..84`, `--bg-subtle`/`--ink-2` otherwise), relative age (`12m`, `.mono.num`).
2. **Inspector / Inline Sniper Reply Panel (`#radar-detail`)**:
   - **Original Post Context Block**: Verified clickable external link card (opens in new tab) + full captured post snippet + **Intent Breakdown Pill Strip** (hover/inline tags from `score_buying_intent`: `含痛点对比`, `允许专业回复` / `严禁硬广` from `evaluate_promo_policy`, `同作者 7d 未触达`).
   - **Editable AI Sniper Reply Textarea (`#lead-reply-ed`)**: Pre-populated by backend `draft_reply` (generated during pulse or on-demand via `POST /api/v1/workspace/leads/{id}/draft` `重新生成`). Includes live char ring + Turbo guardrail check (0 links / language check).
   - **3 Crisp Actions**:
     * **`批准回复` (`Cmd+Enter`)**: Calls `POST /api/v1/workspace/leads/{id}/approve-reply` with the (possibly edited) text + target account. Dispatches a real Camoufox reply task (`status -> 'replying'`) and **immediately opens right-pane `Live Computer`** so the operator can watch or take over! Once done, row transitions cleanly to `已回复` with verified reply URL.
     * **`延后` (`H`)**: Snoozes lead (`stage = 'snoozed'`, reappears in 4h / tomorrow morning).
     * **`忽略` (`E`)**: Optimistically removes from `待处理` (`stage = 'dismissed'`), advances selection to next row automatically (Superhuman velocity!), and shows 3-second toast `已忽略 · 撤销`.

### 5.3 Sub-View B: `巡航战报` (Pulse SitRep Stream — Killing Silent `9/9` Failures!)

Replaces invisible background failures with a scannable **Apple Health × Linear Activity SitRep Stream**:

```
┌──────────────────────────────────────────────────────────────────────────────┐
│ ● 失败   #6 Midday Primary-Source Flagship   @lineitemnotes · X     14:02 ET │
│          原因：达到单轮步数上限 (15/15 步) · 建议调高至 28 步                  │
│          捕获 0 条线索 · 耗时 94s                   [ 调至 28 步 ] [ 立即试跑 ] [ 回看 ]│
├──────────────────────────────────────────────────────────────────────────────┤
│ ● 成功   #5 Morning Scout & Mutuals          @lineitemnotes · X     09:18 ET │
│          扫描 12 条动态 · 捕获 3 条高意向线索 · 复用条件反射 4 步              │
│          消耗 11.2K tok · 耗时 48s                       [ 查看线索 ] [ 回看 ]│
├──────────────────────────────────────────────────────────────────────────────┤
│ ◉ 运行中 #7 Evening Signal Harvest           @lineitemnotes · X     刚刚     │
│          正在查看通知流并核验昨日主帖数据 (第 6 / 28 步)…          [ 观看实况 ]│
└──────────────────────────────────────────────────────────────────────────────┘
```

- **Zero silent failures**: Any pulse whose latest run ended in `failed` / `blocked` / `waiting_rescue` renders a subtle crimson/amber dot on the **`线索与战报`** left-rail tab (`#cnt-radar`) and surfaces the exact human-readable failure reason (`达到单轮步数上限 15/15`, `代理连接超时`, `触发登录验证`) with a **1-click remediation action** right on the row:
  - Hit `max_steps` ceiling -> **`一键调至 28 步`** (`POST /api/v1/workspace/pulses` `action="update"`)
  - Hit `waiting_rescue` -> **`打开接管验证`** (loads rescue live stage in right pane!)
  - Any pulse -> **`立即试跑一轮`** (`POST /api/v1/workspace/pulses/{id}/run-now`) — enqueues an immediate pulse run and opens **`Live Computer`** on the right!
  - Completed/failed run -> **`回看`** — loads the pulse task's recorded keyframes into `#live-pane` scrubber!

### 5.4 Sub-View C: `已发帖数据` (`T+2h / T+24h` Post Telemetry — Vercel Analytics × Apple Health)

1. **Restrained 4-Metric Summary Strip (`.kpi-strip`)**:
   4 minimal hairline cards (`grid-template-columns: repeat(4, minmax(0, 1fr))`, 2×2 on mobile) — monochrome numbers (`22px / 600 / .mono.num`), zero rainbow charts:
   - `7日已发布` (e.g. `14` · `100% 存活`)
   - `累计浏览` (e.g. `48.2K` · `中位 2.1K`)
   - `收藏 / 互动` (e.g. `312` · `收藏率 0.65%`)
   - `高表现爆款` (e.g. `3 篇` · `>= 3× 中位`)
2. **Published Post Telemetry List (`.ops-list`)**:
   Each row represents an `interaction_ledger` publish record (`action_kind IN ('post', 'publish', 'thread')`), updated by `T+0 / T+2h / T+24h` verification (`media_router.plan_verification_schedule` + `update_interaction_verification`):

```
┌──────────────────────────────────────────────────────────────────────────────┐
│ ● 已发布  Amazon's trailing 12M FCF swung by -$80.6B…     [ 高表现 4.8× ]    │
│           @lineitemnotes · X · T+24h 已验活 · 首评已挂                        │
│           浏览 14.2K · 收藏 128 · 回复 19 · 点赞 204    [ 按此钩子裂变 ] [ ↗ ]│
├──────────────────────────────────────────────────────────────────────────────┤
│ ● 审核中  零 CDP 云浏览器实测成本拆解                      T+2h 待复检       │
│           @xhs_main · 小红书 · 42 分钟前                                     │
│           浏览 186 · 收藏 9 · 回复 2 · 点赞 14                 [ 立即验活 ]   │
├──────────────────────────────────────────────────────────────────────────────┤
│ ● 异常    SaaS pricing diff Q4 summary                    [ 疑似限流/不可见 ] │
│           @lineitemnotes · X · T+2h 验活未检出                               │
│           浏览 18 · 收藏 0 · 回复 0 · 点赞 1            [ 回看 ] [ 立即复检 ] │
└──────────────────────────────────────────────────────────────────────────────┘
```

- **Status Pills (`live_status`)**:
  - `verified_live` / `published`: `--ok-soft` / `--ok` (`已发布`)
  - `under_review` / `submitted`: `--info-soft` / `--info` (`审核中`)
  - `shadow_limited` / `deleted` / `failed`: `--warn-soft` or `--err-soft` (`疑似限流` / `异常`)
- **Outlier `高表现` Winner Pill**: Automatically computed when `views >= max(500, 2.5 * median_views)` or `bookmarks >= 15` (pure monochrome emerald badge `高表现 4.8×`). Clicking **`按此钩子裂变`** opens **Studio Composer** pre-populated with an AI-generated orthogonal angle draft (`POST /api/v1/workspace/queue/remake-from-winner`, or fast-channel rewrite) referencing the winning hook structure!
- **Manual Re-Check (`立即验活`)**: Calls `POST /api/v1/workspace/telemetry/{id}/verify-now` to trigger a lightweight verification read without waiting for the next `T+24h` window.

---

## 6. Space 3: `账号与巡航 (Accounts & Autopilot Cockpit)` (`data-space="accounts"`)

Merges the previously fragmented `账号空间` and `自动巡航` into one cohesive operational cockpit (while keeping `#sec-accounts` and `#sec-pulses` clearly separated by `28px` vertical breathing room) and surfaces **every hidden operational risk** found in our live audit.

### 6.1 Section A: `账号健康矩阵` (`#sec-accounts`)

Top bar right actions:
- **`早间批量扫码 (/checkin)`** (`#btn-checkin-batch`, quiet button with QR linear SVG + amber count badge when `>= 1` account has `cookie_remaining_h <= 36` or `needs_checkin`!) — opens `#modal-checkin` calling `POST /api/v1/checkin` (`action="create_batch"`) and renders device-grouped `/checkin/<batch_token>` QR/link card + 1-click **`立即打开连扫工作台`**!
- **`+ 连接新账号`** (`#sp-btn-connect`, primary ink CTA, preserves existing `#modal-account` upgraded with `timezone_id` picker & proxy recommendation hint).

**Upgraded Account Health Card (`.id-card` — Clean, High-Signal, Zero Jargon)**:

```
┌──────────────────────────────────────────────────────────────────────────────┐
│ (LI)  Line Item (@lineitemnotes)               ● 已登录可用    [ 打开云浏览器 ]│
│       X · macOS · America/New_York (ET)        信任分 15 · 新号期             │
│ ──────────────────────────────────────────────────────────────────────────── │
│ [ ⚠ 直连机房 IP · 建议绑美国家宽 ]   [ ✎ 配置代理与时区 ]                      │
│ 今日配额  ██████░░░░  2 / 8 动作      Cookie 剩余 11 天     最近验活 2h 前    │
│ ──────────────────────────────────────────────────────────────────────────── │
│ [ 绑定代理 / 时区 ]  [ 定时巡航 (3) ]  [ 早间扫码保活 ]               [ 移除 ] │
└──────────────────────────────────────────────────────────────────────────────┘
```

**Exact Account Cockpit Elements**:
1. **Proxy & Timezone Risk Bar (`.acct-risk-bar`)**:
   - **High-Risk State (`!has_proxy` on `x.com` / `reddit.com` / `tiktok.com` / `linkedin.com`)**: Inline `--warn-soft` bar with `1.5px` shield-alert SVG: **`直连机房 IP · 建议绑美国家宽`** + 1-click **`配置代理`** button opening the inline/modal proxy+timezone editor!
   - **Mismatch State (e.g. `x.com` English account with `timezone_id === 'Asia/Shanghai'`)**: Inline `--warn-soft` chip: **`时区未对齐 (Asia/Shanghai)`**.
   - **Healthy State (`has_proxy === true`)**: Compact neutral/ok metadata chip: `独立住宅代理 · 已验通` (never exposes raw proxy password in UI — masks as `http://***@ip:port`).
2. **Inline Proxy & Timezone Editor (`#modal-acct-env`)**:
   - Triggered by **`配置代理`** / **`绑定代理 / 时区`**.
   - Fields: `独立代理地址` (`http://user:pass@host:port` or `socks5://...`), **`目标时区`** (custom picker: `America/New_York (美东 ET)`, `America/Los_Angeles (美西 PT)`, `Asia/Shanghai (北京时间)`, `Europe/London (伦敦)`, `UTC`), **`成长阶段 / 速率挡位`** (`新号破冰 8/天` | `成长期 20/天` | `稳态老号 40/天`), **`扫码设备分组`** (`主力手机 A` for `/checkin` grouping).
   - Submit calls `POST /api/v1/workspace/accounts/update` (persists to `Profile` + `account_roster`, runs optional proxy egress pre-check, never echoes secret password back).
3. **Daily Action Quota Micro-Meter (`.quota-bar`)**:
   - Thin `4px` monochrome progress track (`--meter-track` + fill `--ink` `< 80%`, `--warn-dot` `80%..99%`, `--err` `100%`).
   - Tabular readout: `今日配额 2 / 8` (hover tooltip breaks down `发帖 1/2 · 回复 1/6`). When `>= 100%`, new manual queue dispatches show a clear amber warning instead of silently getting rate-limited.
4. **Cookie TTL Indicator**:
   - Derived from `scan_profile_cookie_expiry()` (`checkin.py:160-243`):
     * `> 36h`: `Cookie 剩余 11 天` (`--ink-3`)
     * `<= 36h`: Amber pill `Cookie 剩余 28h · 建议早间续期` (`--warn`) + 1-click `扫码续期`
     * `<= 0h` or `logged_out`: Crimson pill `登录态已过期` (`--err`) + 1-click `立即重登` (opens `#live-pane` onboarding!).

### 6.2 Section B: `7×24 自动巡航` (`#sec-pulses`)

Upgrades existing `.pulse-list` (`workspace_ui.py:3338-3388`) into compact, diagnostic-aware rows inside a single `.ops-list` container:

```
┌──────────────────────────────────────────────────────────────────────────────┐
│ ●  Morning Scout & Mutuals                     @lineitemnotes · X            │
│    ET 08:00–12:00 · 每 45m · 上限 28 步 · 上次：成功 (捕获 3 线索 · 09:18)     │
│                                     [ 立即试跑 ] [ 编辑 ] [ ◯━━ ] [ × ]      │
├──────────────────────────────────────────────────────────────────────────────┤
│ ●  Midday Primary-Source Flagship              @lineitemnotes · X            │
│    ET 12:00–18:00 · 每 60m · 上限 15 步 · 上次：失败 (15/15 步数触顶 · 14:02)  │
│                                     [ 立即试跑 ] [ 编辑 ] [ ◯━━ ] [ × ]      │
└──────────────────────────────────────────────────────────────────────────────┘
```

- **Upgraded Create/Edit Pulse Modal (`#modal-pulse`)**:
  - Adds **Account selector** (`cp-pulse-acct` — fixes the bug where `manage_pulse` created stray `acc_*` profiles or defaulted to `Asia/Shanghai`!), **Timezone auto-inherited from selected account** (`America/New_York` instead of hardcoded `Asia/Shanghai`), and **`单轮最大步数 (max_steps)`** slider/segmented preset (`18 轻巡` | **`28 标准` (default)** | `40 深度` — directly fixing the `15`-step ceiling failure!).
- **1-Click `立即试跑` (`#btn-pulse-run-{id}`)**: Triggers `POST /api/v1/workspace/pulses/{id}/run-now`, immediately switches `#live-pane` open on the right so the user watches the pulse execute step by step!

---

## 7. Seamless Right-Pane `Live Computer` Coupling (Cross-Space Unification)

This is Skydive's **unfair advantage** over Typefully, Buffer, Postiz, and AiToEarn: **every background operations object connects directly to a real, zero-CDP `Camoufox` cloud browser viewport on the right (`#live-pane`)**.

### 7.1 Context-Aware Live Stage Header (`#lw-context-chip`)
Inside `.lw-bar` (`40px`, right next to `#lw-domain`), when `#live-pane` is opened from an Operations Space (not Chat), render a compact neutral context pill (`max-width: 160px`, ellipsis):
- From Queue `立即发布` / `观看实况`: **`队列 #14 · 发布主帖`** (transitions smoothly to **`队列 #14 · 等待首评 48s`** -> **`队列 #14 · 发布首评`**)
- From Radar `批准回复`: **`线索 #29 · 狙击回复`**
- From Pulse `立即试跑` / `回看`: **`巡航 #6 · 第 8/28 步`**
- From Account `打开云浏览器` / `重登`: **`@lineitemnotes · 接管登录`**

### 7.2 Live Stream vs. Recorded Keyframe Scrubber Routing
Clicking any row's **`观看实况`** or **`回看`** action calls a unified client controller `openStageForTask({ taskId, threadId, label, live })`:
1. **If `taskId` is currently active (`running` / `waiting_rescue` / `interactive`)**:
   - Calls `POST /api/v1/workspace/stage/attach` (`{ task_id }`) -> binds `#live-pane` to that running `Camoufox` container (`S.splitOpen = true; S.replayIdx = null; startPolling()`).
   - User can click **`接管控制`** at any moment to solve a captcha/2FA or adjust the draft manually, then click **`交还继续`**.
2. **If `taskId` is completed / failed (`done` / `failed` / `blocked`)**:
   - Calls `GET /api/v1/workspace/tasks/{task_id}/keyframes` (generalizing existing `threads/{tid}/keyframes` so background Queue/Lead/Pulse tasks also expose their step keyframes!) -> opens `#live-pane` directly in **Timeline Scrubber mode** showing every step thumbnail, approval tick mark, and final verification screen!
3. **Resizing & Rail Harmony**:
   - Opening `#live-pane` from any Space automatically collapses `#nav-rail` to overlay mode (`isOverlayMode()` already handles `S.splitOpen === true` at `workspace_ui.py:3086`!).
   - Draggable `#split-handle` (`32%..64%`, default `42%` when in `queue`/`radar` spaces, `38%` in `chat`) adapts cleanly; left ops pane switches automatically from master-detail 2-col to 1-col stacked layout when its width `< 640px` via CSS Container Query (`container-type: inline-size` on `#space-view`).

---

## 8. Complete State Matrix (Empty, Loading, Error, Offline & `390×844` Mobile)

### 8.1 Empty / Loading / Error / Degraded States

| Surface | Loading State | Empty State (Zero Clutter) | Error / Degraded State |
| :--- | :--- | :--- | :--- |
| **Queue River (`队列流`)** | 3 hairline shimmer skeleton rows (`height: 54px`, `--bg-subtle` pulse, zero spinner bounce). | Dashed `.space-empty` box: `"还没有排期内容。"` + 1 primary CTA **`新建第一条内容`** + 1 quiet link **`配置黄金时段`**. | Inline top banner (`--err-soft`, `1px --err`, single line): `"无法加载排期队列"` + **`重试`** button. Individual failed post shows crimson `发布失败` pill + failure snippet + **`重试`** / **`补发首评`**. |
| **Week Strip (`周历`)** | 7-col faint hairline grid with muted header placeholders. | Clean 7-day board where empty days show a subtle `+` hover target — never 7 repeated "暂无内容" boxes! | Same single-line retry banner; failed drag-reschedule snaps item back smoothly with toast `"调整失败，已还原"`. |
| **Radar Inbox (`线索收件箱`)** | 4 single-line `48px` skeleton rows + blank detail shimmer. | `"待处理线索已清空"` (Inbox Zero calm!) + **`立即巡航抓取`** button (triggers active scout pulse or opens `#modal-pulse`). | If `DEEPSEEK_API_KEY` unset during `重新生成回复`, falls back cleanly to local template draft + subtle toast `"离线模板已生成"`. |
| **Pulse SitReps (`巡航战报`)** | 3 hairline skeleton rows. | `"尚未产生巡航运行记录。"` + **`前往配置自动巡航`** (or **`立即试跑一轮`** if pulses exist). | Highlighted crimson/amber row with exact `reason` (e.g. `15/15 步数触顶`), zero swallowed stack traces, 1-click fix CTA (`调至 28 步` / `接管验证`). |
| **Post Telemetry (`已发帖数据`)** | 4 KPI value shimmer pills (`—`) + 3 row skeletons. | KPI strip shows `0` in clean tabular numerals + `"发布内容后，系统将在 T+2h 与 T+24h 自动回采存活与互动数据。"`. | Posts whose verification hit login-wall/429 show neutral **`待复检`** pill (honest `inconclusive` per `media_router.py:16`, never faked numbers) + **`立即验活`**. |
| **Account Cockpit (`账号与巡航`)** | 2 skeleton cards. | Existing clean `.space-empty`: `"尚未连接任何托管账号，登录后会话将加密持久化保存。"` + **`连接第一个账号`**. | Missing proxy on overseas platform shows inline amber **`直连机房 IP · 建议绑美国家宽`** bar; proxy check error shows specific reason inside `#modal-acct-env`. |

### 8.2 Mobile Responsive Specification (`390×844` Portrait — `scrollWidth === 390` Hard Invariant!)

Extending Round-19's verified `@media (max-width: 980px)` and `@media (max-width: 600px)` rules (`workspace_ui.py:2191-2232`):
1. **Zero Horizontal Overflow**: Every new container (`.ops-list`, `.q-row`, `.lead-row`, `.kpi-strip`, `.week-strip-mobile`, `#modal-studio`) enforces `min-width: 0; max-width: 100%; overflow-x: hidden`.
2. **Touch Target Floor (`>= 36px` compact / `>= 44px` primary)**: All coarse-pointer buttons (`@media (pointer: coarse), (max-width: 640px)`) enforce `min-height: 36px` (pills/tabs) and `44px` (primary submit/approve actions).
3. **Space-by-Space Mobile Layout (`390×844`)**:
   - **Header & Segmented Tabs**: Stack cleanly into 2 rows (Row 1: Title + Primary CTA; Row 2: full-width `.seg-group` with `flex: 1` equal tabs).
   - **Queue Rows**: Compact 2-row card stack inside `.ops-list` (Row 1: status dot + time + account + status pill; Row 2: 2-line preview + visible touch action strip `[立即发] [编辑]`).
   - **Week Calendar**: Always uses the **7-day horizontal pill strip (`一..日`) + single-day vertical list** — never renders a squished 7-column grid on `390px`.
   - **Studio Composer**: Full-viewport bottom-anchored sheet (`inset: 0; border-radius: 0; padding-bottom: env(safe-area-inset-bottom)`), sticky top header + sticky bottom CTA bar (`存草稿` | `加入空档` / `立即发布`).
   - **Radar Inbox**: Single-column list; tapping a lead opens an inline slide-down drawer or full-screen detail sheet with `< 返回列表` back button, full editable Sniper Reply, and bottom sticky `[ 忽略 ] [ 批准回复 ]` bar.
   - **Post Telemetry KPI Strip**: `2×2` grid (`grid-template-columns: 1fr 1fr; gap: 8px`).
   - **Live Computer (`#live-pane`)**: Reuses existing `<=980px` slide-over drawer + `#stage-scrim` + `#lw-approval-banner` without conflict.

---

## 9. Keyboard Shortcuts & `⌘K` Command Palette Map

### 9.1 Global & Space-Scoped Shortcuts (Never Intercept When Typing in `<input>` / `<textarea>`)

| Shortcut | Scope | Action |
| :--- | :--- | :--- |
| `⌘K` / `Ctrl+K` | Global | Toggle `#cmd-modal` Command Palette (18 searchable actions) |
| `⌘.` / `Ctrl+.` | Global | Toggle Left Navigation Rail |
| `G` then `C` | Global | Switch to Space 0: `对话` (`chat`) |
| `G` then `Q` | Global | Switch to Space 1: `排期与草稿` (`queue`) |
| `G` then `R` | Global | Switch to Space 2: `线索与战报` (`radar`) |
| `G` then `A` | Global | Switch to Space 3: `账号与巡航` (`accounts`) |
| `G` then `M` | Global | Switch to Space 4: `记忆与门禁` (`memory`) |
| `C` | `queue` / `radar` | Open **Studio Composer** (`新建发布内容`) |
| `J` / `↓` & `K` / `↑` | `queue` / `radar` | Move selection focus to next / previous row (Linear-style `2px` bar) |
| `Enter` | `queue` / `radar` | Open selected item in Studio Composer (`queue`) or focus Sniper Reply editor (`radar`) |
| `E` | `radar` | Dismiss selected lead (optimistic + undo toast) |
| `H` | `radar` | Snooze selected lead (`+4h`) |
| `T` | `queue` (`周历`) | Jump week strip back to Today |
| `⌘↩` / `Ctrl+Enter` | Studio / Radar Reply | Primary commit (`加入下一空档` in Studio; `批准回复` in Radar Inspector) |
| `Esc` | Global | Close topmost modal/sheet -> close overlay rail -> exit stage fullscreen -> stop active chat run |

### 9.2 Updated `CMDS` Palette Entries (`#cmd-modal`)
Preserve all 12 existing entries (`workspace_ui.py:5122-5135`) and add 6 high-frequency `v1.6` operations commands:
1. `新建发布内容 (排期 / 串推 / 首评)` (`C`) -> opens `#modal-studio`
2. `前往：排期与草稿` (`G Q`) -> `switchSpace('queue')`
3. `前往：线索与战报` (`G R`) -> `switchSpace('radar')`
4. `前往：账号与巡航` (`G A`) -> `switchSpace('accounts')` *(also matches search for `账号空间` and `自动巡航`!)*
5. `打开早间批量扫码 (/checkin)` -> opens `#modal-checkin`
6. `立即试跑活跃巡航` -> runs due scout pulse & opens `#live-pane`

---

## 10. DOM ID, Event Bus & Backend API Contract Map

Zero dead buttons, zero schema guesswork. Every UI control maps cleanly to existing or additive `v1.6` endpoints under `/api/v1/workspace/*` (all Cookie + `X-Sky-Workspace: 1` CSRF protected, zero `tenant_id` leakage):

### 10.1 Stable DOM IDs & Selectors

| Region | DOM ID / Selector | Purpose & Test Hook |
| :--- | :--- | :--- |
| Left Rail Tabs | `.space-tab[data-space="chat\|queue\|radar\|accounts\|memory"]` | 5 navigation spaces + `#cnt-queue`, `#cnt-radar`, `#cnt-accts` |
| Space 1 Queue | `#queue-seg`, `#queue-river`, `#queue-week`, `#queue-drafts`, `#btn-new-post`, `#btn-slot-config` | Sub-view switcher, slot river, week board, drafts list |
| Studio Composer | `#modal-studio`, `#st-acct-picker`, `#st-title`, `#st-blocks`, `#st-guard-bar`, `#st-media-drop`, `#st-self-reply`, `#st-reply-delay`, `#btn-st-draft`, `#btn-st-now`, `#btn-st-queue` | Thread + `+60s` Auto-First-Reply + real media upload + live guardrails |
| Space 2 Radar | `#radar-seg`, `#radar-inbox`, `#radar-detail`, `#lead-reply-ed`, `#btn-lead-approve`, `#btn-lead-snooze`, `#btn-lead-dismiss`, `#radar-sitreps`, `#radar-telemetry`, `#kpi-strip` | Triage inbox, inline Sniper Reply, pulse SitReps, `T+2h/T+24h` telemetry |
| Space 3 Cockpit | `#sec-accounts`, `#sec-pulses`, `#btn-checkin-batch`, `#modal-checkin`, `#modal-acct-env`, `#acct-proxy-in`, `#acct-tz-picker`, `#acct-tier-seg`, `#pulse-max-steps` | Proxy/timezone risk bar, inline env editor, quota bar, `/checkin` modal, pulse `max_steps` |
| Live Stage Link | `#lw-context-chip`, `#live-pane`, `#lw-scrubber` | Context pill showing linked Queue/Lead/Pulse job + live/replay coupling |
| Legacy Preserved | `#gate-screen`, `.composer-capsule`, `#lw-scrubber`, `.sentinel-receipt`, `#stage-scrim`, `#lw-approval-banner`, `#turbo-toggle-btn`, `#mem-turbo-switch` | 100% preserved for `test_v15_muse_workspace.py` compatibility |

### 10.2 Backend API Contract Table (Existing + Additive `v1.6` Routes)

| Method & Endpoint | Payload / Query | Response Contract (Zero `tenant_id`!) | UI Trigger |
| :--- | :--- | :--- | :--- |
| `GET /api/v1/workspace/bootstrap` | *(existing, extended)* | Adds lightweight badge counts: `counts: { queue_scheduled, leads_pending, pulses_failed, accounts_attention }`, enriches `accounts[]` with `has_proxy`, `proxy_masked`, `proxy_risk` (`"ok"\|"direct_overseas_warn"`), `timezone_id`, `daily_used`, `daily_limit`, `cookie_remaining_h`, `cookie_status`, `device_label`; enriches `pulses[]` with `max_steps`, `timezone_id`, `last_run: { task_id, status, steps, max_steps, summary, error, leads_found, finished_at }`. | Initial hydration & periodic refresh |
| `GET /api/v1/workspace/queue` | `?status=all\|scheduled\|draft\|published\|failed&account=&from=&to=` | `{ ok, items: [...], slots: [...], next_slot: { ts, label, tz } }` — each item includes `id, account, site, status, posts[], self_reply_text, self_reply_delay_s, media[], scheduled_at, jitter_min, task_id, published_url, reply_url, error`. | Space 1 `队列流` / `周历` / `草稿箱` |
| `POST /api/v1/workspace/queue` | `{ action: "create"\|"update"\|"delete"\|"reschedule"\|"enqueue_next_slot", ... }` | `{ ok, item, items, next_slot }` | Studio Composer `存草稿` / `加入空档` / Week drag-drop |
| `POST /api/v1/workspace/queue/<id>/publish-now` | `{ retry_reply_only?: bool }` | `{ ok, item, task_id, stage }` (opens/attaches `Camoufox` stage immediately!) | `立即由云浏览器发布` / `补发首评` |
| `POST /api/v1/workspace/queue/slots` | `{ account, timezone_id, slots: [{ hhmm, days, jitter_min }] }` | `{ ok, slots, next_slot }` | `#modal-slots` save |
| `POST /api/v1/workspace/media` | Multipart or `{ filename, mime_type, data_b64, account }` (`<=15MB` image / binary PUT `<=150MB` via existing `PUT /api/v1/profiles/<p>/media/<f>`) | `{ ok, media_id, filename, mime_type, width, height, size_bytes, preview_url }` | Studio Composer `#st-media-drop` / paste |
| `GET /api/v1/workspace/media/<media_id>` | *(authenticated cookie)* | Binary image bytes (`Cache-Control: private, max-age=3600`) | Thumbnail preview in Studio & Queue |
| `GET /api/v1/workspace/radar` | `?tab=leads\|sitreps\|telemetry&stage=new&account=&limit=50` | `{ ok, leads: [...], sitreps: [...], telemetry: { kpis, posts: [...] } }` | Space 2 `线索与战报` |
| `POST /api/v1/workspace/leads/<id>/approve-reply` | `{ reply_text, account, mode?: "now"\|"queue" }` | `{ ok, lead, task_id, stage }` | Radar `批准回复` (`⌘↩`) |
| `POST /api/v1/workspace/leads/<id>/triage` | `{ action: "snooze"\|"dismiss"\|"restore"\|"regenerate_draft", snooze_hours?: 4 }` | `{ ok, lead }` | Radar `延后 (H)` / `忽略 (E)` / `重新生成` |
| `POST /api/v1/workspace/pulses/<id>/run-now` | `{}` | `{ ok, task_id, stage, pulse }` | SitRep / Cockpit `立即试跑一轮` |
| `POST /api/v1/workspace/pulses` | *(existing, extended)* Adds `action: "update"`, `account`, `timezone_id`, `max_steps` | `{ ok, pulses, accounts }` | `#modal-pulse` & SitRep `调至 28 步` |
| `POST /api/v1/workspace/telemetry/<id>/verify-now` | `{}` | `{ ok, task_id, post }` | Telemetry `立即验活` |
| `POST /api/v1/workspace/queue/remake-from-winner` | `{ ledger_id, account }` | `{ ok, draft_posts[], self_reply_hint, source_hook }` | Telemetry `高表现` -> `按此钩子裂变` |
| `POST /api/v1/workspace/accounts/update` | `{ account_id, proxy?, timezone_id?, stage_tier?, device_label?, label? }` | `{ ok, accounts, proxy_check?: { ok, egress_ip?, error? } }` | Account Cockpit `#modal-acct-env` |
| `POST /api/v1/workspace/checkin/create` | `{ device_label?, profiles?: [...] }` | `{ ok, batch_token, checkin_url, accounts_count, expires_at }` (wraps `engine.checkin`) | Account Cockpit `早间批量扫码` |
| `POST /api/v1/workspace/stage/attach` | `{ task_id }` | `{ ok, stage, keyframes }` | Clicking `观看实况` / `回看` from Queue, Radar, or Pulse |
| `GET /api/v1/workspace/tasks/<task_id>/keyframes` & `.../<idx>` | *(authenticated cookie)* | `{ ok, keyframes }` / JPEG bytes | Recorded step scrubber for non-chat background ops tasks |

### 10.3 Real-Time SSE Events Extension (Zero Polling Waste)
Add a lightweight workspace-wide SSE channel (`GET /api/v1/workspace/events`, or multiplex onto active thread stream + periodic 15s fallback when viewing `queue`/`radar`) emitting 4 small JSON events:
- `queue_updated`: `{ item }` -> updates row status pill (`待发布 -> 发布中 -> 等待首评 58s -> 已发布`) live without page reload.
- `lead_captured`: `{ lead, pending_count }` -> increments `#cnt-radar` badge and prepends new lead row smoothly.
- `pulse_sitrep`: `{ sitrep, failed_count }` -> updates Pulse SitRep list & rail alert dot immediately when a background pulse finishes or fails.
- `telemetry_updated`: `{ post }` -> updates `views / bookmarks / replies / live_status` in-place with tabular numerals.

---

## 11. Implementation Sequencing & Verification Checklist for `v1.6` Engineers

To land cleanly in `src/sky/workspace_ui.py` without exceeding maintainability or breaking Round-19 `98/98` polish:
1. **Modular CSS & JS Organization**: Keep the zero-build single-file Python output (`render_workspace_html`) OR split clean Python string modules (`src/sky/workspace_ui_ops.py` imported by `src/sky/workspace_ui.py`) so `workspace_ui.py` stays clean and readable while still serving a single zero-CDN HTML document.
2. **Test Compatibility Gate**:
   - Run `pytest tests/test_v15_muse_workspace.py -q` first after updating the 3 legacy `⚡` assertions (if migrating Turbo pill to `1.5px` SVG bolt) — verify **all** WCAG 2.2 AA contrast assertions (`>=4.6:1` text, `>=4.5:1` semantic, `>=3.0:1` switch) pass automatically on `:root` and `html[data-theme="dark"]`.
   - Add `tests/test_v16_growth_ops_os.py` covering every endpoint in §10.2 plus HTML structural invariants (`#modal-studio`, `#queue-seg`, `#radar-seg`, zero emoji scan across all rendered icons, zero native `<select>`, zero `tenant_id` in bootstrap/queue/radar JSON).
3. **Real Browser Visual Inspection Matrix (for `inquisitor` Round 1+)**:
   - Capture Light + Dark screenshots at `1440×900` AND `390×844` (`scrollWidth === 390`) for:
     1. `/` Entry Chat (confirm Meta Muse calm untouched)
     2. Space 1: `队列流` (populated + open golden slots + active publishing item coupled to right-pane `Live Computer`), `周历` (7-day desktop + mobile strip), Studio Composer (Thread + `+60s` Auto-First-Reply + Main-Post URL amber guardrail + uploaded image thumb)
     3. Space 2: `线索收件箱` (split triage + inline Sniper Reply + `批准回复` Live Computer coupling), `巡航战报` (showing both `15/15` failure diagnostic with 1-click fix AND healthy run), `已发帖数据` (KPI strip + `T+24h` metrics + `高表现` Winner pill)
     4. Space 3: `账号与巡航` (showing `直连机房 IP · 建议绑美国家宽` amber risk bar, daily quota bar `2/8`, Cookie TTL, inline proxy/timezone modal, `/checkin` QR modal, and pulse `max_steps=28`)
   - Verify `0` console errors, `0` page errors, `0` HTTP 4xx/5xx responses across all flows.
