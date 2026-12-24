"""v1.6 Beyond-Muse Growth Operations OS — modular CSS, modals, and JS fragments.

Imported by `src/sky/workspace_ui.py` to emit a single zero-CDN, zero-build HTML document.
Strict invariants:
- Zero emoji glyphs anywhere (1.5px linear SVG icons only).
- Zero native `<select>` elements (all dropdowns use `mountPicker`).
- Zero B2B multi-column data grids; flat 1px hairline `.ops-list` surfaces.
- WCAG 2.2 AA contrast tokens (`--info` light `#1d4ed8` / dark `#60a5fa`).
- Mobile `390x844` zero horizontal overflow across all 5 spaces and sheets.
- Strictly aligned to the frozen REST/SSE contract in `docs/plans/v1.6-growth-ops-os.md` §2.5.
"""
from __future__ import annotations

OPS_CSS = r"""
/* ===== v1.6 Growth Ops Tokens & Structural Primitives ===== */
.space-tab .space-alert-dot {
  width: 6px;
  height: 6px;
  border-radius: 9999px;
  background: var(--warn-dot);
  flex-shrink: 0;
  margin-left: 4px;
}
.space-tab .space-cnt {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}
.space-inner.ops-wide {
  max-width: 920px;
}
#space-view {
  container-type: inline-size;
  container-name: ops;
  overflow-x: hidden;
  max-width: 100%;
}
.space-inner {
  min-width: 0;
  max-width: 100%;
}
.secret-pill {
  flex-wrap: wrap;
}
.ops-subbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 16px;
}
.ops-subbar-l, .ops-subbar-r {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  min-width: 0;
}
.ops-meta-note {
  font-size: 12px;
  color: var(--ink-3);
  white-space: nowrap;
}
.ops-list {
  border-radius: 12px;
  border: 1px solid var(--hairline);
  background: var(--bg-elevated);
  box-shadow: var(--specular);
  overflow: hidden;
  min-width: 0;
}
.ops-day-grp {
  margin-bottom: 18px;
}
.ops-day-hdr {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 0 2px 7px;
  font-size: 12px;
  font-weight: 500;
  color: var(--ink-2);
}
.ops-err-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 9px 13px;
  margin-bottom: 14px;
  border-radius: 10px;
  border: 1px solid var(--err);
  background: var(--err-soft);
  color: var(--err);
  font-size: 12.5px;
}
.ops-skel-row {
  height: 52px;
  padding: 12px 14px;
  display: flex;
  align-items: center;
  gap: 12px;
  border-bottom: 1px solid var(--hairline);
}
.ops-skel-row:last-child { border-bottom: 0; }
.ops-skel-bar {
  height: 11px;
  border-radius: 6px;
  background: var(--bg-subtle);
  animation: skelPulse 1.4s ease-in-out infinite;
}
@keyframes skelPulse {
  0%, 100% { opacity: 0.55; }
  50% { opacity: 1; }
}

/* Status & Metric Pills */
.status-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 22px;
  padding: 0 8px;
  border-radius: 9999px;
  font-size: 11.5px;
  font-weight: 500;
  white-space: nowrap;
  flex-shrink: 0;
  background: var(--bg-subtle);
  color: var(--ink-2);
  border: 1px solid var(--hairline);
}
.status-pill.ok { background: var(--ok-soft); color: var(--ok); border-color: transparent; }
.status-pill.warn { background: var(--warn-soft); color: var(--warn); border-color: transparent; }
.status-pill.err { background: var(--err-soft); color: var(--err); border-color: transparent; }
.status-pill.info { background: var(--info-soft); color: var(--info); border-color: transparent; }
.chip-micro {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 20px;
  padding: 0 6px;
  border-radius: 6px;
  font-size: 11px;
  font-weight: 500;
  color: var(--ink-2);
  background: var(--bg-subtle);
  border: 1px solid var(--hairline);
  white-space: nowrap;
}
.chip-micro.ok { background: var(--ok-soft); color: var(--ok); border-color: transparent; }
.chip-micro.warn { background: var(--warn-soft); color: var(--warn); border-color: transparent; }
.chip-micro.info { background: var(--info-soft); color: var(--info); border-color: transparent; }
.chip-micro.err { background: var(--err-soft); color: var(--err); border-color: transparent; }

.sdot.info { background: var(--info); opacity: 1; }

/* Compact Picker Trigger */
.cp-compact .cp-trigger {
  height: 28px;
  padding: 0 9px;
  font-size: 12px;
  border-radius: 8px;
  background: var(--bg-elevated);
  border-color: var(--hairline-strong);
  min-width: 118px;
}
.cp-compact .cp-menu {
  min-width: 168px;
  right: auto;
}

/* ===== Space 1: Queue River, Week Calendar & Drafts ===== */
.q-row {
  min-height: 56px;
  padding: 10px 14px;
  display: flex;
  align-items: center;
  gap: 12px;
  border-bottom: 1px solid var(--hairline);
  position: relative;
  transition: background 120ms ease-out;
  min-width: 0;
}
.q-row:last-child { border-bottom: 0; }
.q-row:hover { background: var(--bg-hover); }
.q-row.is-selected {
  background: var(--row-selected);
  box-shadow: inset 2px 0 0 var(--row-focus-bar);
}
.q-time-col {
  width: 74px;
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.q-time-line {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
  font-weight: 500;
  color: var(--ink);
}
.q-jitter {
  padding-left: 12px;
  font-size: 10.5px;
  color: var(--ink-3);
}
.q-main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.q-title {
  font-size: 13.5px;
  font-weight: 450;
  color: var(--ink);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.q-sub {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  font-size: 11.5px;
  color: var(--ink-3);
}
.media-micro {
  width: 24px;
  height: 24px;
  border-radius: 5px;
  object-fit: cover;
  border: 1px solid var(--hairline);
  background: var(--bg-subtle);
  flex-shrink: 0;
}
.q-right {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  gap: 8px;
}
.q-acts {
  display: none;
  align-items: center;
  gap: 4px;
}
.q-edit-icon {
  opacity: 0.58;
  transition: opacity 120ms ease-out;
}
.q-row:hover .q-edit-icon { opacity: 1; }
.q-row:hover .q-acts,
.q-row:focus-within .q-acts,
.q-row.is-selected .q-acts {
  display: inline-flex;
}
.q-row:hover .status-pill.hide-hover,
.q-row.is-selected .status-pill.hide-hover,
.q-row:hover .q-edit-icon,
.q-row.is-selected .q-edit-icon {
  display: none;
}
.q-slot-empty {
  min-height: 44px;
  padding: 8px 14px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  border-bottom: 1px dashed var(--slot-dashed);
  color: var(--ink-3);
  font-size: 12.5px;
  transition: background 120ms ease-out, color 120ms ease-out;
}
.q-slot-empty:last-child { border-bottom: 0; }
.q-slot-empty:hover { background: var(--bg-hover); color: var(--ink); }
.q-slot-cta {
  opacity: 0.72;
  transition: opacity 120ms ease-out;
}
.q-slot-empty:hover .q-slot-cta { opacity: 1; }

/* Week Board (Desktop 7-col) & Auto-Collapse Strip */
.week-nav {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 12px;
}
.week-nav-l {
  display: flex;
  align-items: center;
  gap: 6px;
}
.week-range-lbl {
  font-size: 13px;
  font-weight: 500;
  color: var(--ink);
  min-width: 132px;
  text-align: center;
}
.week-board {
  display: grid;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  border-radius: 12px;
  border: 1px solid var(--hairline);
  background: var(--bg-elevated);
  overflow: hidden;
}
.week-col {
  min-height: 300px;
  border-right: 1px solid var(--hairline);
  display: flex;
  flex-direction: column;
  min-width: 0;
  transition: background 120ms ease-out;
}
.week-col:last-child { border-right: 0; }
.week-col.drag-over { background: var(--info-soft); }
.week-col-hdr {
  height: 46px;
  padding: 6px 8px;
  border-bottom: 1px solid var(--hairline);
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 2px;
}
.week-col-wd { font-size: 11px; color: var(--ink-3); }
.week-col-day {
  width: 22px;
  height: 22px;
  border-radius: 9999px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 12px;
  font-weight: 500;
  color: var(--ink);
}
.week-col.is-today .week-col-day {
  background: var(--cta-bg);
  color: var(--cta-fg);
}
.week-col-body {
  flex: 1;
  padding: 6px;
  display: flex;
  flex-direction: column;
  gap: 5px;
  min-width: 0;
}
.week-chip {
  padding: 6px 7px;
  border-radius: 8px;
  border: 1px solid var(--hairline);
  background: var(--bg-subtle);
  cursor: grab;
  display: flex;
  flex-direction: column;
  gap: 2px;
  text-align: left;
  transition: border-color 120ms ease-out, background 120ms ease-out;
}
.week-chip:hover { border-color: var(--hairline-strong); background: var(--bg-hover); }
.week-chip-top {
  display: flex;
  align-items: center;
  gap: 5px;
  font-size: 10.5px;
  color: var(--ink-3);
}
.week-chip-txt {
  font-size: 11.5px;
  line-height: 1.35;
  color: var(--ink);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  word-break: break-word;
}
.week-slot-ghost {
  padding: 4px 6px;
  border-radius: 7px;
  border: 1px dashed var(--slot-dashed);
  font-size: 10.5px;
  color: var(--ink-3);
  text-align: left;
  transition: background 120ms ease-out, color 120ms ease-out;
}
.week-slot-ghost:hover { background: var(--bg-hover); color: var(--ink); }
.week-col-add {
  margin-top: auto;
  height: 24px;
  border-radius: 6px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  color: var(--ink-3);
  opacity: 0;
  transition: opacity 120ms ease-out, background 120ms ease-out;
}
.week-col:hover .week-col-add, .week-col:focus-within .week-col-add { opacity: 1; }
.week-col-add:hover { background: var(--bg-hover); color: var(--ink); }

.week-strip-mobile {
  display: none;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  gap: 4px;
  margin-bottom: 12px;
}
.ws-day-btn {
  padding: 7px 2px;
  border-radius: 10px;
  border: 1px solid var(--hairline);
  background: var(--bg-elevated);
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 3px;
  color: var(--ink-2);
  min-width: 0;
}
.ws-day-btn.active {
  background: var(--cta-bg);
  color: var(--cta-fg);
  border-color: transparent;
}
.ws-day-btn .ws-wd { font-size: 10.5px; opacity: 0.78; }
.ws-day-btn .ws-num { font-size: 13px; font-weight: 500; }
.ws-day-btn .ws-dot-row { display: flex; gap: 2px; height: 5px; align-items: center; }
.ws-dot { width: 4px; height: 4px; border-radius: 9999px; background: var(--info); }
.ws-day-btn.active .ws-dot { background: var(--cta-fg); opacity: 0.85; }
.week-mobile-daylist { display: none; }

@container ops (max-width: 650px) {
  .week-board { display: none; }
  .week-strip-mobile { display: grid; }
  .week-mobile-daylist { display: block; }
}

/* ===== Space 2: Radar Inbox, SitReps & Post Telemetry ===== */
.radar-split {
  display: grid;
  grid-template-columns: minmax(0, 0.92fr) minmax(0, 1.08fr);
  gap: 14px;
  align-items: start;
}
.radar-list-col, .radar-detail-col { min-width: 0; }
.radar-detail-card {
  border-radius: 12px;
  border: 1px solid var(--hairline);
  background: var(--bg-elevated);
  box-shadow: var(--specular);
  padding: 16px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.radar-back-btn { display: none; }
.lead-row {
  min-height: 50px;
  padding: 8px 12px;
  display: flex;
  align-items: center;
  gap: 10px;
  border-bottom: 1px solid var(--hairline);
  cursor: pointer;
  width: 100%;
  text-align: left;
  transition: background 120ms ease-out;
}
.lead-row:last-child { border-bottom: 0; }
.lead-row:hover { background: var(--bg-hover); }
.lead-row.is-selected {
  background: var(--row-selected);
  box-shadow: inset 2px 0 0 var(--row-focus-bar);
}
.lead-main { flex: 1; min-width: 0; }
.lead-top {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  font-weight: 500;
  color: var(--ink);
}
.lead-snip {
  font-size: 12px;
  color: var(--ink-2);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.lead-meta {
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 3px;
}
.score-pill {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 30px;
  height: 20px;
  padding: 0 6px;
  border-radius: 6px;
  font-size: 11.5px;
  font-weight: 600;
  background: var(--bg-subtle);
  color: var(--ink-2);
}
.score-pill.hi { background: var(--ok-soft); color: var(--ok); }
.score-pill.mid { background: var(--warn-soft); color: var(--warn); }
.lead-orig-box {
  padding: 10px 12px;
  border-radius: 9px;
  background: var(--bg-subtle);
  border: 1px solid var(--hairline);
  font-size: 13px;
  line-height: 1.55;
  color: var(--ink);
  word-break: break-word;
}
.lead-reasons {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}
.lead-reply-ta {
  width: 100%;
  min-height: 112px;
  padding: 10px 12px;
  border-radius: 9px;
  border: 1px solid var(--hairline-strong);
  background: var(--bg-subtle);
  font-size: 13px;
  line-height: 1.55;
  color: var(--ink);
  resize: vertical;
}
.lead-reply-ta:focus {
  outline: none;
  border-color: var(--ink);
  background: var(--bg-elevated);
}
.lead-detail-foot {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.lead-detail-acts { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }

@container ops (max-width: 650px) {
  .radar-split { grid-template-columns: 1fr; }
  .radar-split.has-selection .radar-list-col { display: none; }
  .radar-split:not(.has-selection) .radar-detail-col { display: none; }
  .radar-back-btn { display: inline-flex; }
}

/* SitReps & Telemetry */
.sitrep-row {
  padding: 12px 14px;
  border-bottom: 1px solid var(--hairline);
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.sitrep-row:last-child { border-bottom: 0; }
.sitrep-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}
.sitrep-title-wrap {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  flex: 1;
}
.sitrep-title {
  font-size: 13px;
  font-weight: 500;
  color: var(--ink);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.sitrep-reason {
  font-size: 12px;
  color: var(--err);
  padding: 5px 9px;
  border-radius: 7px;
  background: var(--err-soft);
}
.sitrep-reason.warn {
  color: var(--warn);
  background: var(--warn-soft);
}
.sitrep-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 12px;
  color: var(--ink-3);
}
.kpi-strip {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
  margin-bottom: 16px;
}
.kpi-card {
  border-radius: 11px;
  border: 1px solid var(--hairline);
  background: var(--bg-elevated);
  box-shadow: var(--specular);
  padding: 13px 14px;
  min-width: 0;
}
.kpi-lbl { font-size: 11.5px; color: var(--ink-3); margin-bottom: 4px; }
.kpi-val {
  font-size: 21px;
  font-weight: 600;
  letter-spacing: -0.02em;
  color: var(--ink);
  line-height: 1.2;
}
.kpi-sub { font-size: 11px; color: var(--ink-3); margin-top: 3px; }
.tel-row {
  padding: 12px 14px;
  border-bottom: 1px solid var(--hairline);
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.tel-row:last-child { border-bottom: 0; }
.tel-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}
.tel-title {
  font-size: 13.5px;
  font-weight: 450;
  color: var(--ink);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  flex: 1;
  min-width: 0;
}
.winner-pill {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 22px;
  padding: 0 8px;
  border-radius: 9999px;
  background: var(--ok-soft);
  color: var(--ok);
  font-size: 11.5px;
  font-weight: 600;
  white-space: nowrap;
}
.tel-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  font-size: 12px;
  color: var(--ink-2);
}
.tel-metrics {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

/* ===== Space 3: Accounts Cockpit & Pulse Rows ===== */
.acct-risk-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 7px 10px;
  border-radius: 8px;
  background: var(--warn-soft);
  color: var(--warn);
  font-size: 12px;
  font-weight: 500;
}
.acct-risk-bar.ok {
  background: var(--ok-soft);
  color: var(--ok);
}
.acct-risk-bar-l {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  flex: 1;
}
.acct-risk-bar .btn {
  flex-shrink: 0;
}
.quota-wrap {
  display: flex;
  flex-direction: column;
  gap: 5px;
}
.quota-lbl-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 11.5px;
  color: var(--ink-2);
}
.quota-bar {
  height: 4px;
  border-radius: 99px;
  background: var(--meter-track);
  overflow: hidden;
}
.quota-fill {
  height: 100%;
  border-radius: 99px;
  background: var(--ink);
  transition: width 220ms var(--ease);
}
.quota-fill.warn { background: var(--warn-dot); }
.quota-fill.err { background: var(--err); }
.pulse-row {
  padding: 13px 15px;
  border-bottom: 1px solid var(--hairline);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  min-width: 0;
}
.pulse-row:last-child { border-bottom: 0; }
.pulse-row .pulse-main {
  flex: 1 1 0%;
  min-width: 0;
}
.pulse-goal-row {
  display: flex;
  align-items: flex-start;
  gap: 7px;
  flex-wrap: wrap;
  margin-bottom: 4px;
}
.pulse-goal-txt {
  font-size: 13.5px;
  font-weight: 500;
  color: var(--ink);
  line-height: 1.42;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  word-break: break-word;
  min-width: 0;
}
.pulse-row-acts {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
  flex-wrap: wrap;
}
@container ops (max-width: 620px) {
  .pulse-row {
    flex-direction: column;
    align-items: stretch;
    gap: 10px;
  }
  .pulse-row-acts {
    justify-content: flex-end;
    flex-wrap: wrap;
  }
}
@media (max-width: 760px), (pointer: coarse) {
  .kb-hint { display: none !important; }
}
.checkin-qr-box {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
  width: 100%;
  padding: 12px;
  border-radius: 10px;
  background: var(--bg-elevated);
  border: 1px solid var(--hairline);
}
.checkin-qr-svg {
  width: 156px;
  height: 156px;
  border-radius: 8px;
  background: #ffffff;
  border: 1px solid rgba(18, 18, 21, 0.08);
  display: block;
}
.checkin-url-row {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}
.checkin-url-txt {
  flex: 1;
  min-width: 0;
  font-size: 11.5px;
  line-height: 1.45;
  color: var(--ink);
  word-break: break-all;
}
.sec-heading-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin: 26px 0 12px;
  flex-wrap: wrap;
}
.sec-heading-row h3 {
  margin: 0;
  font-size: 14.5px;
  font-weight: 600;
  letter-spacing: -0.01em;
}
.badge-warn-cnt {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 18px;
  height: 18px;
  padding: 0 5px;
  border-radius: 9999px;
  background: var(--warn-soft);
  color: var(--warn);
  font-size: 11px;
  font-weight: 600;
}

/* ===== Space 4: Memory Counter ===== */
.field-label-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 6px;
}
.field-label-row .field-label { margin: 0; }
.char-counter {
  font-size: 11.5px;
  color: var(--ink-3);
}
.char-counter.warn { color: var(--warn); font-weight: 500; }
.char-counter.err { color: var(--err); font-weight: 600; }

/* ===== Live Computer Context Chip ===== */
.lw-url-wrap {
  gap: 6px;
}
.lw-ctx-chip {
  height: 24px;
  max-width: 164px;
  padding: 0 8px;
  border-radius: 9999px;
  background: var(--info-soft);
  color: var(--info);
  font-size: 11.5px;
  font-weight: 500;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  flex-shrink: 0;
}

/* ===== Typefully-Style Thread & +60s Auto-First-Reply Studio Sheet ===== */
.studio-scrim {
  justify-content: flex-end;
  padding: 16px;
}
.studio-sheet {
  width: 100%;
  max-width: 640px;
  height: calc(100dvh - 32px);
  max-height: calc(100dvh - 32px);
  border-radius: 16px;
  background: var(--bg-elevated);
  border: 1px solid var(--hairline-strong);
  box-shadow: var(--shadow-popover);
  display: flex;
  flex-direction: column;
  overflow: hidden;
  padding: 0;
  animation: slideInSheet 220ms var(--ease);
}
@keyframes slideInSheet {
  from { opacity: 0; transform: translateX(18px); }
  to { opacity: 1; transform: translateX(0); }
}
.studio-head {
  flex-shrink: 0;
  padding: 12px 16px;
  border-bottom: 1px solid var(--hairline);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}
.studio-head-l {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
  flex: 1;
}
.studio-head h2 {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
  letter-spacing: -0.015em;
  white-space: nowrap;
}
.studio-body {
  flex: 1 1 auto;
  overflow-y: auto;
  padding: 16px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.studio-chain {
  display: flex;
  flex-direction: column;
  gap: 0;
}
.studio-node-wrap {
  position: relative;
  display: flex;
  flex-direction: column;
}
.studio-connector {
  margin-left: 22px;
  padding: 6px 0 6px 14px;
  border-left: 2px solid var(--thread-rail);
  display: flex;
  align-items: center;
  gap: 8px;
}
.studio-connector.dashed {
  border-left-style: dashed;
}
.studio-card {
  border-radius: 12px;
  border: 1px solid var(--hairline-strong);
  background: var(--bg-subtle);
  padding: 12px 13px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.studio-card.is-reply {
  background: var(--bg-elevated);
  border-style: dashed;
}
.studio-card-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.studio-card-lbl {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  font-size: 12px;
  font-weight: 500;
  color: var(--ink-2);
}
.node-num-badge {
  width: 20px;
  height: 20px;
  border-radius: 9999px;
  background: var(--bg-elevated);
  border: 1px solid var(--hairline-strong);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 11px;
  font-weight: 600;
  color: var(--ink);
}
.studio-ta {
  width: 100%;
  min-height: 92px;
  border: 0;
  outline: none;
  background: transparent;
  resize: none;
  font-size: 14px;
  line-height: 1.58;
  color: var(--ink);
}
.studio-ta::placeholder { color: var(--ink-3); }
.char-ring-wrap {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 11.5px;
  color: var(--ink-3);
}
.char-ring {
  width: 20px;
  height: 20px;
  transform: rotate(-90deg);
  flex-shrink: 0;
}
.char-ring-bg {
  fill: none;
  stroke: var(--ring-track);
  stroke-width: 2.2;
}
.char-ring-fg {
  fill: none;
  stroke: var(--ink-3);
  stroke-width: 2.2;
  stroke-linecap: round;
  transition: stroke-dashoffset 120ms ease-out, stroke 120ms ease-out;
}
.char-ring-wrap.warn .char-ring-fg { stroke: var(--warn-dot); }
.char-ring-wrap.warn { color: var(--warn); }
.char-ring-wrap.err .char-ring-fg { stroke: var(--err); }
.char-ring-wrap.err { color: var(--err); font-weight: 600; }

.guard-bar {
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.guard-pill {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  padding: 8px 10px;
  border-radius: 9px;
  font-size: 12px;
  background: var(--warn-soft);
  color: var(--warn);
}
.guard-pill.err { background: var(--err-soft); color: var(--err); }
.guard-pill.info { background: var(--info-soft); color: var(--info); }
.guard-pill-l {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}
.media-drop {
  border-radius: 9px;
  border: 1px dashed var(--hairline-strong);
  background: var(--bg-elevated);
  padding: 9px 11px;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  position: relative;
  overflow: hidden;
  transition: border-color 140ms ease-out, background 140ms ease-out;
}
.media-drop.is-dragover {
  border-color: var(--info);
  background: var(--info-soft);
}
.media-progress {
  position: absolute;
  top: 0;
  left: 0;
  height: 2px;
  background: var(--info);
  width: 0%;
  transition: width 160ms ease-out;
}
.media-thumb-card {
  position: relative;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 4px 8px 4px 4px;
  border-radius: 8px;
  border: 1px solid var(--hairline);
  background: var(--bg-subtle);
  max-width: 100%;
}
.media-thumb-card img {
  width: 56px;
  height: 42px;
  border-radius: 6px;
  object-fit: cover;
  display: block;
  flex-shrink: 0;
  background: var(--bg-elevated);
  border: 1px solid var(--hairline);
}
.media-thumb-meta {
  font-size: 11px;
  color: var(--ink-2);
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}
.media-drop-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--ink-2);
  padding: 5px 8px;
  border-radius: 7px;
}
.media-drop-btn:hover { background: var(--bg-hover); color: var(--ink); }
.studio-sched-panel {
  padding: 10px 12px;
  border-radius: 10px;
  border: 1px solid var(--hairline);
  background: var(--bg-subtle);
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}
.studio-foot {
  flex-shrink: 0;
  padding: 12px 16px calc(12px + env(safe-area-inset-bottom));
  border-top: 1px solid var(--hairline);
  background: var(--bg-elevated);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}
.studio-foot-r {
  display: flex;
  align-items: center;
  gap: 7px;
  flex-wrap: wrap;
}
.slot-row-item {
  display: grid;
  grid-template-columns: 88px minmax(112px, 1fr) 72px 28px;
  gap: 8px;
  align-items: center;
  padding: 7px 0;
  border-bottom: 1px solid var(--hairline);
}
.slot-row-item > * { min-width: 0; }
.slot-row-item .cp-compact .cp-trigger {
  min-width: 0;
  width: 100%;
  padding: 0 8px;
}
.slot-row-item input[type="time"] {
  min-width: 0;
  width: 100%;
  padding: 0 8px;
}
.slot-row-item:last-child { border-bottom: 0; }
.checkin-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 8px 10px;
  border-radius: 8px;
  border: 1px solid var(--hairline);
  background: var(--bg-subtle);
  margin-top: 6px;
  font-size: 12.5px;
}
.checkin-item label {
  display: flex;
  align-items: center;
  gap: 8px;
  cursor: pointer;
  flex: 1;
  min-width: 0;
}
.wl-row {
  padding: 10px 11px;
  border-radius: 9px;
  border: 1px solid var(--hairline);
  background: var(--bg-subtle);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 7px;
}

@media (max-width: 640px) {
  .kpi-strip { grid-template-columns: 1fr 1fr; gap: 8px; }
  .q-row { flex-wrap: wrap; padding: 10px 12px; gap: 8px; }
  .q-time-col { width: auto; flex-direction: row; align-items: center; gap: 8px; }
  .q-jitter { padding-left: 0; }
  .q-right { width: 100%; justify-content: space-between; padding-top: 4px; }
  .q-acts { display: inline-flex; }
  .q-edit-icon { display: none !important; }
  .q-row:hover .status-pill.hide-hover,
  .q-row.is-selected .status-pill.hide-hover { display: inline-flex; }
  .pulse-row { flex-direction: column; align-items: stretch; gap: 10px; }
  .pulse-row-acts { justify-content: flex-end; flex-wrap: wrap; }
  .studio-scrim { padding: 0; align-items: flex-end; }
  .studio-sheet {
    max-width: 100%;
    height: 100dvh;
    max-height: 100dvh;
    border-radius: 0;
    border: 0;
  }
  .studio-head { flex-wrap: wrap; }
  .studio-foot { padding: 10px 12px calc(12px + env(safe-area-inset-bottom)); flex-direction: column; align-items: stretch; gap: 8px; }
  .studio-foot-r { width: 100%; justify-content: flex-end; }
  .studio-foot-r .btn { min-height: 40px; flex: 1; }
  .slot-row-item { grid-template-columns: 76px minmax(104px, 1fr) 62px 28px; gap: 6px; }
  .ops-subbar .seg-group { width: 100%; }
  .ops-subbar .seg-btn { flex: 1; padding: 0 6px; text-align: center; min-height: 34px; }
  .btn, .seg-btn { min-height: 34px; }
  .lw-ctx-chip { max-width: 96px; font-size: 11px; }
  .acct-risk-bar { flex-wrap: wrap; }
  .studio-card-top { flex-wrap: wrap; }
  .studio-card-lbl { min-width: 0; }
}
@media (max-width: 420px) {
  .ops-wide .space-hdr h2, .space-inner .space-hdr h2 { font-size: 18px; }
  .lw-ctx-chip { display: none; }
}
"""

OPS_MODALS_HTML = r"""
<!-- Modal: Typefully-Style Thread & +60s Auto-First-Reply Studio Sheet -->
<div id="modal-studio" class="modal-scrim studio-scrim hidden" role="dialog" aria-modal="true" aria-label="内容排期工作室">
  <div class="modal-card studio-sheet">
    <div class="studio-head">
      <div class="studio-head-l">
        <h2 id="st-heading">新建发布内容</h2>
        <div class="cp-wrap cp-compact" id="st-acct-picker"></div>
      </div>
      <button type="button" class="icon-btn" data-close="modal-studio" aria-label="关闭">
        <svg class="ico ico-sm" viewBox="0 0 24 24"><path d="M18 6 6 18M6 6l12 12"/></svg>
      </button>
    </div>

    <div class="studio-body">
      <div id="st-platform-meta"></div>
      <div class="guard-bar" id="st-guard-bar"></div>
      <div class="studio-chain" id="st-blocks"></div>

      <div class="studio-connector dashed">
        <button type="button" class="btn btn-quiet btn-sm" id="btn-st-add-part">
          <svg class="ico ico-xs" viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></svg>
          <span>添加串推</span>
        </button>
        <button type="button" class="btn btn-quiet btn-sm" id="btn-st-toggle-reply">
          <svg class="ico ico-xs" viewBox="0 0 24 24"><path d="M9 17 4 12l5-5"/><path d="M20 18v-2a4 4 0 0 0-4-4H4"/></svg>
          <span>溯源首评</span>
        </button>
      </div>

      <div class="studio-card is-reply" id="st-self-reply-card">
        <div class="studio-card-top">
          <span class="studio-card-lbl">
            <svg class="ico ico-xs" viewBox="0 0 24 24"><path d="M9 17 4 12l5-5"/><path d="M20 18v-2a4 4 0 0 0-4-4H4"/></svg>
            <span>溯源首评</span>
          </span>
          <div style="display:flex;align-items:center;gap:8px;">
            <div class="cp-wrap cp-compact" id="st-reply-delay"></div>
            <span class="char-ring-wrap mono num" id="st-reply-ring"></span>
          </div>
        </div>
        <textarea id="st-self-reply" class="studio-ta" style="min-height:70px;" placeholder="主帖验活取真链后自动跟评，可将原始来源链接放在这里…"></textarea>
        <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;">
          <span class="ops-meta-note">主帖发出后自动跟评 · 续跑不重发</span>
        </div>
      </div>

      <div class="studio-sched-panel hidden" id="st-sched-panel">
        <div style="flex:1;min-width:160px;">
          <label class="field-label" for="st-sched-dt">自定义发布时间</label>
          <input id="st-sched-dt" class="input mono" type="datetime-local">
        </div>
        <div>
          <label class="field-label">时区</label>
          <div class="chip-meta mono" id="st-sched-tz">America/New_York</div>
        </div>
      </div>
    </div>

    <div class="studio-foot">
      <div style="display:flex;align-items:center;gap:6px;">
        <button type="button" class="btn btn-quiet btn-sm" id="btn-st-draft">存为草稿</button>
        <button type="button" class="btn btn-quiet btn-sm" id="btn-st-custom-toggle" aria-expanded="false">自定义时间</button>
      </div>
      <div class="studio-foot-r">
        <button type="button" class="btn btn-sm" id="btn-st-now">立即由云浏览器发布</button>
        <button type="button" class="btn btn-ink btn-sm" id="btn-st-queue">加入下一黄金空档</button>
      </div>
    </div>
  </div>
</div>

<!-- Modal: Golden Time Slots Config -->
<div id="modal-slots" class="modal-scrim hidden" role="dialog" aria-modal="true" aria-label="黄金时间槽设置">
  <div class="modal-card" style="max-width:490px;">
    <div class="modal-head">
      <h2>黄金时间槽</h2>
      <button type="button" class="icon-btn" data-close="modal-slots" aria-label="关闭"><svg class="ico ico-sm" viewBox="0 0 24 24"><path d="M18 6 6 18M6 6l12 12"/></svg></button>
    </div>
    <div class="modal-row grid-2">
      <div>
        <label class="field-label">目标账号</label>
        <div class="cp-wrap" id="slots-acct-picker"></div>
      </div>
      <div>
        <label class="field-label">IANA 时区</label>
        <div class="cp-wrap" id="slots-tz-picker"></div>
      </div>
    </div>
    <div id="slots-list" class="modal-row"></div>
    <div class="modal-row" style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
      <button type="button" class="btn btn-sm" id="btn-slots-add">添加时段</button>
      <button type="button" class="btn btn-quiet btn-sm" id="btn-slots-preset-us">套用美东模板</button>
      <button type="button" class="btn btn-quiet btn-sm" id="btn-slots-preset-cn">套用中文晚间模板</button>
    </div>
    <div class="modal-foot">
      <button type="button" class="btn" data-close="modal-slots">取消</button>
      <button type="button" class="btn btn-ink" id="btn-slots-save">保存时段</button>
    </div>
  </div>
</div>

<!-- Modal: Radar Watchlists -->
<div id="modal-watchlists" class="modal-scrim hidden" role="dialog" aria-modal="true" aria-label="三层靶向观察名单">
  <div class="modal-card" style="max-width:540px;">
    <div class="modal-head">
      <h2>观察名单</h2>
      <button type="button" class="icon-btn" data-close="modal-watchlists" aria-label="关闭"><svg class="ico ico-sm" viewBox="0 0 24 24"><path d="M18 6 6 18M6 6l12 12"/></svg></button>
    </div>
    <div id="wl-list" class="modal-row"></div>
    <form id="form-watchlist" style="padding-top:10px;border-top:1px solid var(--hairline);">
      <div class="modal-row grid-2">
        <div>
          <label class="field-label">平台</label>
          <div class="cp-wrap" id="wl-site-picker"></div>
        </div>
        <div>
          <label class="field-label">分层</label>
          <div class="cp-wrap" id="wl-tier-picker"></div>
        </div>
      </div>
      <div class="modal-row">
        <label class="field-label" for="wl-label">名称</label>
        <input id="wl-label" class="input" placeholder="例如：美股财务核心同行列表" required>
      </div>
      <div class="modal-row">
        <label class="field-label" for="wl-url">靶向入口 URL</label>
        <input id="wl-url" class="input mono" placeholder="https://x.com/i/lists/… 或实时搜索 URL">
      </div>
      <div class="modal-row grid-2">
        <div>
          <label class="field-label" for="wl-handles">关注账号（逗号分隔）</label>
          <input id="wl-handles" class="input" placeholder="@acct1, @acct2">
        </div>
        <div>
          <label class="field-label" for="wl-keywords">关键词（逗号分隔）</label>
          <input id="wl-keywords" class="input" placeholder="free cash flow, 10-Q">
        </div>
      </div>
      <div class="modal-foot">
        <button type="button" class="btn" data-close="modal-watchlists">关闭</button>
        <button type="submit" class="btn btn-ink">添加名单</button>
      </div>
    </form>
  </div>
</div>

<!-- Modal: Account Env / Proxy / Timezone / Daily Quotas -->
<div id="modal-acct-env" class="modal-scrim hidden" role="dialog" aria-modal="true" aria-label="配置账号环境与配额">
  <div class="modal-card" style="max-width:460px;">
    <div class="modal-head">
      <h2>环境、代理与配额</h2>
      <button type="button" class="icon-btn" data-close="modal-acct-env" aria-label="关闭"><svg class="ico ico-sm" viewBox="0 0 24 24"><path d="M18 6 6 18M6 6l12 12"/></svg></button>
    </div>
    <form id="form-acct-env">
      <div class="modal-row" id="env-risk-note"></div>
      <div class="modal-row">
        <label class="field-label" for="env-label">备注名称</label>
        <input id="env-label" class="input" placeholder="账号备注">
      </div>
      <div class="modal-row">
        <label class="field-label" for="acct-proxy-in">独立代理地址</label>
        <input id="acct-proxy-in" class="input mono" placeholder="留空保持不变，格式 http://user:pass@host:port">
        <div class="ops-meta-note" id="env-proxy-masked" style="margin-top:4px;"></div>
      </div>
      <div class="modal-row grid-2">
        <div>
          <label class="field-label">目标时区</label>
          <div class="cp-wrap" id="acct-tz-picker"></div>
        </div>
        <div>
          <label class="field-label">发布通道</label>
          <div class="cp-wrap" id="acct-pubmode-picker"></div>
        </div>
      </div>
      <div class="modal-row">
        <label class="field-label">养号阶段</label>
        <div class="seg-group" id="acct-tier-seg" style="width:100%;">
          <button type="button" class="seg-btn active" data-tier="cold_start" style="flex:1;">破冰期</button>
          <button type="button" class="seg-btn" data-tier="warming" style="flex:1;">成长期</button>
          <button type="button" class="seg-btn" data-tier="trusted" style="flex:1;">稳态老号</button>
        </div>
      </div>
      <div class="modal-row grid-3">
        <div>
          <label class="field-label" for="env-post-limit">日发帖上限</label>
          <input id="env-post-limit" class="input num" type="number" min="0" max="50" value="1">
        </div>
        <div>
          <label class="field-label" for="env-reply-limit">日回复上限</label>
          <input id="env-reply-limit" class="input num" type="number" min="0" max="100" value="5">
        </div>
        <div>
          <label class="field-label" for="env-device-label">设备分组</label>
          <input id="env-device-label" class="input" placeholder="主力手机 A">
        </div>
      </div>
      <div class="modal-foot">
        <button type="button" class="btn" data-close="modal-acct-env">取消</button>
        <button type="submit" class="btn btn-ink">保存并检测</button>
      </div>
    </form>
  </div>
</div>

<!-- Modal: Morning Batch Checkin Hub (/checkin) -->
<div id="modal-checkin" class="modal-scrim hidden" role="dialog" aria-modal="true" aria-label="早间连扫保活">
  <div class="modal-card" style="max-width:480px;">
    <div class="modal-head">
      <h2>早间连扫保活</h2>
      <button type="button" class="icon-btn" data-close="modal-checkin" aria-label="关闭"><svg class="ico ico-sm" viewBox="0 0 24 24"><path d="M18 6 6 18M6 6l12 12"/></svg></button>
    </div>
    <div class="modal-row" id="checkin-summary"></div>
    <div id="checkin-created" class="checkin-qr-box hidden"></div>
    <div class="modal-foot">
      <button type="button" class="btn" data-close="modal-checkin">关闭</button>
      <button type="button" class="btn btn-ink" id="btn-checkin-issue">签发批量连扫链接</button>
    </div>
  </div>
</div>
"""

OPS_JS = r"""
  // ===== v1.6 Growth Ops State & Constants =====
  const TZ_OPTIONS = [
    { value: 'America/New_York', label: 'America/New_York (ET)' },
    { value: 'America/Los_Angeles', label: 'America/Los_Angeles (PT)' },
    { value: 'America/Chicago', label: 'America/Chicago (CT)' },
    { value: 'Asia/Shanghai', label: 'Asia/Shanghai (CST)' },
    { value: 'Asia/Tokyo', label: 'Asia/Tokyo (JST)' },
    { value: 'Europe/London', label: 'Europe/London (GMT/BST)' },
    { value: 'Europe/Amsterdam', label: 'Europe/Amsterdam (CET)' },
    { value: 'UTC', label: 'UTC' },
  ];
  const DELAY_OPTIONS = [
    { value: '30', label: '延迟 +30s' },
    { value: '60', label: '延迟 +60s' },
    { value: '180', label: '延迟 +3m' },
    { value: '300', label: '延迟 +5m' },
    { value: '0', label: '关闭首评' },
  ];
  const MISSION_MODES = [
    { value: 'radar_scout', label: '雷达发现与草拟' },
    { value: 'notifications', label: '互动通知回流' },
    { value: 'verify_metrics', label: '已发帖验活回采' },
    { value: 'warmup', label: '日常轻度预热' },
  ];
  const WL_TIERS = [
    { value: 'tier1_sniper', label: 'Tier-1 核心快狙 (<20m)' },
    { value: 'tier2_peer', label: 'Tier-2 同行互关 (<2h)' },
    { value: 'tier3_keyword', label: 'Tier-3 关键词长尾 (<24h)' },
  ];
  const CN_SITES = new Set(['xiaohongshu.com', 'douyin.com', 'channels.weixin.qq.com', 'bilibili.com', 'kuaishou.com']);

  const OPS_SVG = {
    alert: '<svg class="ico ico-xs" viewBox="0 0 24 24"><path d="M12 3 2.5 20h19L12 3Z"/><path d="M12 9v5M12 17h.01"/></svg>',
    shieldOk: '<svg class="ico ico-xs" viewBox="0 0 24 24"><path d="M12 2.5 5 5.5v6.2c0 4.6 3.1 8.4 7 9.8 3.9-1.4 7-5.2 7-9.8V5.5l-7-3Z"/><path d="m9 12 2 2 4-4"/></svg>',
    reply: '<svg class="ico ico-xs" viewBox="0 0 24 24"><path d="M9 17 4 12l5-5"/><path d="M20 18v-2a4 4 0 0 0-4-4H4"/></svg>',
    ext: '<svg class="ico ico-xs" viewBox="0 0 24 24"><path d="M7 17 17 7M8 7h9v9"/></svg>',
    img: '<svg class="ico ico-xs" viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="8.5" cy="9.5" r="1.5"/><path d="m21 15-5-5L5 20"/></svg>',
    plus: '<svg class="ico ico-xs" viewBox="0 0 24 24"><path d="M12 5v14M5 12h14"/></svg>',
    close: '<svg class="ico ico-xs" viewBox="0 0 24 24"><path d="M18 6 6 18M6 6l12 12"/></svg>',
    play: '<svg class="ico ico-xs" viewBox="0 0 24 24"><polygon points="6 4 20 12 6 20 6 4"/></svg>',
    edit: '<svg class="ico ico-xs" viewBox="0 0 24 24"><path d="M12 20h9M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/></svg>',
    trash: '<svg class="ico ico-xs" viewBox="0 0 24 24"><path d="M3 6h18M8 6V4h8v2M6 6l1 14h10l1-14"/></svg>',
    bolt: '<svg class="ico ico-xs" viewBox="0 0 24 24"><path d="M13 2 3 14h7l-1 8 10-12h-7l1-8Z"/></svg>',
    qr: '<svg class="ico ico-xs" viewBox="0 0 24 24"><rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><path d="M14 14h3v3h-3zM18 18h3v3h-3zM14 20h2M20 14v2"/></svg>',
    eye: '<svg class="ico ico-xs" viewBox="0 0 24 24"><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/></svg>',
    refresh: '<svg class="ico ico-xs" viewBox="0 0 24 24"><path d="M21 12a9 9 0 1 1-2.64-6.36L21 8"/><path d="M21 3v5h-5"/></svg>',
    left: '<svg class="ico ico-xs" viewBox="0 0 24 24"><path d="m15 18-6-6 6-6"/></svg>',
    right: '<svg class="ico ico-xs" viewBox="0 0 24 24"><path d="m9 18 6-6-6-6"/></svg>',
    globe: '<svg class="ico ico-xs" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M3 12h18"/></svg>',
    spark: '<svg class="ico ico-xs" viewBox="0 0 24 24"><path d="M12 3l2.2 6.8L21 12l-6.8 2.2L12 21l-2.2-6.8L3 12l6.8-2.2Z"/></svg>',
    check: '<svg class="ico ico-xs" viewBox="0 0 24 24"><path d="m5 12 5 5L20 7"/></svg>',
  };

  Object.assign(S, {
    opsCounts: { queue_scheduled: 0, leads_pending: 0, pulses_failed: 0, accounts_attention: 0 },
    queueTab: 'river', // 'river' | 'week' | 'drafts'
    queueAccountFilter: '',
    queueGroups: [],
    queueSlots: [],
    queueNextSlot: null,
    queueLoading: false,
    queueError: '',
    queueSelId: '',
    weekAnchorTs: Date.now() / 1000,
    weekMobileDayKey: '',
    radarTab: 'leads', // 'leads' | 'sitreps' | 'telemetry'
    radarAccountFilter: '',
    leadStageFilter: 'pending', // 'pending' | 'replied' | 'snoozed' | 'all'
    leads: [],
    leadsLoading: false,
    leadsError: '',
    selectedLeadId: null,
    watchlists: [],
    wlSite: 'x.com',
    wlTier: 'tier1_sniper',
    pulseRuns: [],
    pulseRunsLoading: false,
    pulseRunsError: '',
    telemetry: { kpis: {}, posts: [] },
    telemetryLoading: false,
    telemetryError: '',
    stageTaskId: null,
    stageContextLabel: '',
    opsSse: null,
    opsSseRetryTimer: null,
    opsSseBackoff: 1500,
    gChordTs: 0,
    studio: {
      editGroupId: null,
      profile: '',
      site: 'x.com',
      title: '',
      subreddit: '',
      tags: '',
      blocks: [{ text: '', media: [] }],
      replyEnabled: true,
      replyDelayS: 60,
      replyText: '',
      customSchedule: false,
      scheduledAtIso: '',
      preflight: null,
      preflightTimer: null,
      uploading: false,
      touched: false,
    },
    studioMediaPreviews: {},
    slotsDraft: { profile: '', timezone_id: 'America/New_York', rules: [] },
    envEditProfile: '',
    envEditTz: 'America/New_York',
    envEditTier: 'cold_start',
    envEditPubMode: 'browser',
    pulseEditId: null,
    pulseAccount: '',
    pulseTz: 'America/New_York',
    pulseMode: 'radar_scout',
    pulseWatchlistId: '',
    pulseMaxSteps: 28,
    checkinData: null,
    checkinSelected: new Set(),
    undoTimer: null,
    lastUndoFn: null,
  });

  function acctIdOf(a) { return String((a && (a.id || a.profile)) || ''); }
  function fmtHandle(label, id) {
    const raw = String(label || id || '').trim();
    if (!raw) return '未指定';
    const stripped = raw.replace(/^@+/, '');
    if (!stripped) return '未指定';
    if (/^[A-Za-z0-9_.-]+$/.test(stripped)) return '@' + stripped;
    return stripped;
  }
  function acctLabelOf(profile) {
    const a = (S.accounts || []).find((x) => acctIdOf(x) === profile);
    return a ? (a.label || a.profile || a.id) : (profile || '未指定');
  }
  const PENDING_LEAD_STAGES = new Set(['new', 'captured', 'reply_drafted', 'drafted']);
  function isPendingLead(l) {
    return PENDING_LEAD_STAGES.has(String((l && (l.stage || l.status)) || 'captured').toLowerCase());
  }
  const _FAILURE_REASON_ZH = {
    proxy_timeout_or_login_wall: '代理超时或触发登录验证',
    hourly_rate_cap_reached: '已达单小时安全频控上限',
    daily_quota_capped: '已达今日安全配额上限',
    await_ready_timeout: '页面加载等待超时',
    login_wall: '触发登录验证',
    rate_limited: '触发平台限流',
    max_steps: '已达单轮步数上限',
    step_cap: '已达单轮步数上限',
    captcha_rescue: '触发人机验证，等待接管',
    timeout_unconfirmed: '提交超时，待只读核验',
  };
  function humanizeFailureReason(raw) {
    const s = String(raw || '').trim();
    if (!s) return '';
    const cleaned = s.replace(/^terminal_status:/i, '').trim();
    const low = cleaned.toLowerCase();
    if (_FAILURE_REASON_ZH[low]) return _FAILURE_REASON_ZH[low];
    for (const [k, zh] of Object.entries(_FAILURE_REASON_ZH)) {
      if (low.includes(k)) return zh;
    }
    if (/^[a-z0-9_:-]+$/.test(cleaned) && cleaned.includes('_')) {
      return cleaned.replace(/[_-]+/g, ' ').trim();
    }
    return cleaned;
  }
  const _SCORE_REASON_ZH = {
    high_intent_question: '高意向提问',
    fresh_under_15m: '15分钟内新帖',
    fresh_under_30m: '30分钟内新帖',
    tier1_vip: 'Tier-1 核心大V',
    tier1_sniper: 'Tier-1 快狙池',
    tier2_peer: '同行互关池',
    tier3_keyword: '关键词发现',
    promo_allowed: '允许专业回复',
    promo_blocked: '严禁硬广',
    buying_signal: '含采购信号',
    pain_point: '含明确痛点',
  };
  function humanizeScoreReason(raw) {
    const s = String(raw || '').trim();
    if (!s) return '';
    const low = s.toLowerCase();
    if (_SCORE_REASON_ZH[low]) return _SCORE_REASON_ZH[low];
    if (low.startsWith('keyword:')) return '命中关键词：' + s.slice(8);
    if (low.startsWith('tier:')) return s.slice(5);
    if (/^[a-z0-9_]+$/.test(s) && s.includes('_')) return s.replace(/_/g, ' ');
    return s;
  }
  function wordTrunc(raw, maxLen) {
    const s = String(raw || '').replace(/\s+/g, ' ').trim();
    if (s.length <= maxLen) return s;
    const cut = s.slice(0, maxLen);
    if (/^[ -~\u2000-\u206f]+$/.test(cut)) {
      const sp = cut.lastIndexOf(' ');
      if (sp >= Math.floor(maxLen * 0.55)) return cut.slice(0, sp).trimEnd() + '…';
    }
    return cut.trimEnd() + '…';
  }
  const WL_TIER_LABELS = {
    tier1_vip: 'Tier-1 核心快狙',
    tier1_sniper: 'Tier-1 核心快狙',
    tier2_peer: 'Tier-2 同行互关',
    tier3_keyword: 'Tier-3 关键词长尾',
  };
  function wlTierLabel(tier) {
    const k = String(tier || '').toLowerCase();
    return WL_TIER_LABELS[k] || tier || '默认分层';
  }
  function normalizeWarmupTier(tier) {
    const k = String(tier || 'cold_start').toLowerCase();
    if (k === 'growing' || k === 'warming') return 'warming';
    if (k === 'trusted') return 'trusted';
    return 'cold_start';
  }
  function egressRiskMsg(a) {
    const er = (a && a.egress_risk) || {};
    const site = String((a && a.site) || '').toLowerCase();
    return er.summary || er.message || (site ? `直连机房 IP 访问高风控站点 (${site})，建议绑静态家宽` : '直连机房 IP，建议绑静态家宽');
  }
  function cleanSlotLabel(raw, hhmm, tzId) {
    const s = String(raw || '').trim();
    const isDupTime = !s || (hhmm && s.includes(hhmm)) || /^\d{1,2}\/\d{1,2}\s+\d{1,2}:\d{2}/.test(s) || /^\d{4}-\d{2}-\d{2}/.test(s);
    if (!isDupTime) return s;
    return String(tzId || '').startsWith('America/') ? '美东黄金空档' : (String(tzId || '') === 'Asia/Shanghai' ? '中文黄金空档' : '黄金发布空档');
  }
  // Zero-CDN pure-JS ISO/IEC 18004 QR Code SVG encoder (Byte mode, Versions 1-6, EC Level L)
  const _QR_CAP_L = [0, 17, 32, 53, 78, 106, 134];
  const _QR_EC_L = [0, 7, 10, 15, 20, 26, 18];
  const _QR_BLK_L = [0, 1, 1, 1, 1, 1, 2];
  const _QR_ALIGN = [[], [], [6, 18], [6, 22], [6, 26], [6, 30], [6, 34]];
  function _qrGfMul(a, b) {
    let p = 0;
    for (let i = 0; i < 8; i++) {
      if (b & 1) p ^= a;
      const hi = a & 0x80;
      a = (a << 1) & 0xff;
      if (hi) a ^= 0x11d;
      b >>= 1;
    }
    return p;
  }
  function _qrRsGen(deg) {
    let poly = [1];
    let root = 1;
    for (let i = 0; i < deg; i++) {
      const next = new Array(poly.length + 1).fill(0);
      for (let j = 0; j < poly.length; j++) {
        next[j] ^= poly[j];
        next[j + 1] ^= _qrGfMul(poly[j], root);
      }
      poly = next;
      root = _qrGfMul(root, 2);
    }
    return poly;
  }
  function _qrRsRem(data, deg) {
    const gen = _qrRsGen(deg);
    const res = data.concat(new Array(deg).fill(0));
    for (let i = 0; i < data.length; i++) {
      const coef = res[i];
      if (!coef) continue;
      for (let j = 0; j < gen.length; j++) res[i + j] ^= _qrGfMul(gen[j], coef);
    }
    return res.slice(data.length);
  }
  function renderQrSvg(text) {
    try {
      const bytes = Array.from(new TextEncoder().encode(String(text || '')));
      let ver = 0;
      for (let v = 1; v <= 6; v++) { if (bytes.length <= _QR_CAP_L[v]) { ver = v; break; } }
      if (!ver) return '';
      const ecLen = _QR_EC_L[ver];
      const numBlk = _QR_BLK_L[ver];
      const size = 17 + ver * 4;
      const totalData = ((ver === 1 ? 19 : ver === 2 ? 34 : ver === 3 ? 55 : ver === 4 ? 80 : ver === 5 ? 108 : 136));
      const bits = [];
      const pushBits = (val, n) => { for (let i = n - 1; i >= 0; i--) bits.push((val >> i) & 1); };
      pushBits(4, 4); // byte mode
      pushBits(bytes.length, 8);
      bytes.forEach((b) => pushBits(b, 8));
      const maxBits = totalData * 8;
      pushBits(0, Math.min(4, maxBits - bits.length));
      while (bits.length % 8) bits.push(0);
      const cw = [];
      for (let i = 0; i < bits.length; i += 8) {
        let v = 0;
        for (let j = 0; j < 8; j++) v = (v << 1) | bits[i + j];
        cw.push(v);
      }
      const pads = [0xec, 0x11];
      let pi = 0;
      while (cw.length < totalData) { cw.push(pads[pi % 2]); pi++; }
      const blkSize = totalData / numBlk;
      const dataBlocks = [], ecBlocks = [];
      for (let b = 0; b < numBlk; b++) {
        const sl = cw.slice(b * blkSize, (b + 1) * blkSize);
        dataBlocks.push(sl);
        ecBlocks.push(_qrRsRem(sl, ecLen));
      }
      const stream = [];
      for (let i = 0; i < blkSize; i++) for (let b = 0; b < numBlk; b++) stream.push(dataBlocks[b][i]);
      for (let i = 0; i < ecLen; i++) for (let b = 0; b < numBlk; b++) stream.push(ecBlocks[b][i]);

      const grid = Array.from({ length: size }, () => new Array(size).fill(-1));
      const isFn = Array.from({ length: size }, () => new Array(size).fill(false));
      const setMod = (r, c, v, fn) => {
        if (r < 0 || c < 0 || r >= size || c >= size) return;
        grid[r][c] = v ? 1 : 0;
        if (fn) isFn[r][c] = true;
      };
      const finder = (r0, c0) => {
        for (let dr = -1; dr <= 7; dr++) for (let dc = -1; dc <= 7; dc++) {
          const inB = dr >= 0 && dr <= 6 && dc >= 0 && dc <= 6;
          const dark = inB && (dr === 0 || dr === 6 || dc === 0 || dc === 6 || (dr >= 2 && dr <= 4 && dc >= 2 && dc <= 4));
          setMod(r0 + dr, c0 + dc, dark, true);
        }
      };
      finder(0, 0); finder(0, size - 7); finder(size - 7, 0);
      for (let i = 8; i < size - 8; i++) { setMod(6, i, i % 2 === 0, true); setMod(i, 6, i % 2 === 0, true); }
      const ap = _QR_ALIGN[ver];
      for (const ar of ap) for (const ac of ap) {
        if ((ar < 9 && ac < 9) || (ar < 9 && ac > size - 10) || (ar > size - 10 && ac < 9)) continue;
        for (let dr = -2; dr <= 2; dr++) for (let dc = -2; dc <= 2; dc++) {
          const dark = Math.max(Math.abs(dr), Math.abs(dc)) !== 1;
          setMod(ar + dr, ac + dc, dark, true);
        }
      }
      setMod(size - 8, 8, true, true);
      for (let i = 0; i <= 8; i++) { if (!isFn[8][i]) setMod(8, i, false, true); if (!isFn[i][8]) setMod(i, 8, false, true); }
      for (let i = 0; i < 8; i++) { setMod(8, size - 1 - i, false, true); if (i < 7) setMod(size - 1 - i, 8, false, true); }

      const allBits = [];
      stream.forEach((b) => { for (let i = 7; i >= 0; i--) allBits.push((b >> i) & 1); });
      let bi = 0;
      for (let right = size - 1; right >= 1; right -= 2) {
        if (right === 6) right = 5;
        for (let vert = 0; vert < size; vert++) {
          for (let j = 0; j < 2; j++) {
            const c = right - j;
            const up = ((right + 1) & 2) === 0;
            const r = up ? size - 1 - vert : vert;
            if (isFn[r][c]) continue;
            let bit = bi < allBits.length ? allBits[bi++] : 0;
            if ((r + c) % 2 === 0) bit ^= 1; // mask 0
            grid[r][c] = bit;
          }
        }
      }
      const fmt = 0x77c4; // EC-L + mask 0 (ISO/IEC 18004 §7.9, MSB=14 -> LSB=0)
      const fb = (i) => (fmt >> (14 - i)) & 1;
      for (let i = 0; i <= 5; i++) setMod(8, i, fb(i), true);
      setMod(8, 7, fb(6), true); setMod(8, 8, fb(7), true); setMod(7, 8, fb(8), true);
      for (let i = 9; i < 15; i++) setMod(14 - i, 8, fb(i), true);
      for (let i = 0; i <= 6; i++) setMod(size - 1 - i, 8, fb(i), true);
      for (let i = 7; i < 15; i++) setMod(8, size - 15 + i, fb(i), true);

      const q = 4;
      const tot = size + q * 2;
      let d = '';
      for (let r = 0; r < size; r++) for (let c = 0; c < size; c++) {
        if (grid[r][c] === 1) d += `M${c + q},${r + q}h1v1h-1z`;
      }
      return `<svg class="checkin-qr-svg" viewBox="0 0 ${tot} ${tot}" role="img" aria-label="扫码保活二维码" shape-rendering="crispEdges"><rect width="${tot}" height="${tot}" fill="#ffffff"/><path d="${d}" fill="#121215"/></svg>`;
    } catch (_e) { return ''; }
  }
  function defaultTzForSite(site) {
    const s = String(site || '').toLowerCase();
    return CN_SITES.has(s) ? 'Asia/Shanghai' : 'America/New_York';
  }
  function acctTzOf(profile, site) {
    const a = (S.accounts || []).find((x) => acctIdOf(x) === profile);
    if (a && a.timezone_id) return a.timezone_id;
    return defaultTzForSite(site || (a && a.site) || 'x.com');
  }
  function platformMetaOf(site) {
    const s = String(site || '').toLowerCase();
    return (S.platforms || []).find((p) => String(p.site || '').toLowerCase() === s) || { site: s || 'x.com', label: s || 'X' };
  }
  function groupIdOf(g) { return String((g && (g.group_id || g.id)) || ''); }

  function formatCompactNum(n) {
    const v = Number(n || 0);
    if (!Number.isFinite(v)) return '0';
    if (v >= 1000000) return (v / 1000000).toFixed(1).replace(/\.0$/, '') + 'M';
    if (v >= 10000) return (v / 1000).toFixed(1).replace(/\.0$/, '') + 'K';
    if (v >= 1000) return (v / 1000).toFixed(1).replace(/\.0$/, '') + 'K';
    return String(Math.round(v));
  }
  function formatRelAge(tsVal) {
    const sec = toEpochSec(tsVal);
    if (!sec) return '';
    const diff = Math.max(0, Math.round(Date.now() / 1000 - sec));
    if (diff < 60) return '刚刚';
    if (diff < 3600) return Math.floor(diff / 60) + 'm';
    if (diff < 86400) return Math.floor(diff / 3600) + 'h';
    return Math.floor(diff / 86400) + 'd';
  }
  function fmtInTz(tsSec, tzId, opts) {
    try {
      return new Intl.DateTimeFormat('zh-CN', Object.assign({ timeZone: tzId || 'UTC' }, opts)).format(new Date(tsSec * 1000));
    } catch (_e) {
      return new Date(tsSec * 1000).toLocaleString('zh-CN', opts);
    }
  }
  function dateKeyInTz(tsSec, tzId) {
    try {
      const parts = new Intl.DateTimeFormat('en-CA', { timeZone: tzId || 'UTC', year: 'numeric', month: '2-digit', day: '2-digit' }).formatToParts(new Date(tsSec * 1000));
      const m = Object.fromEntries(parts.map((p) => [p.type, p.value]));
      return `${m.year}-${m.month}-${m.day}`;
    } catch (_e) {
      const d = new Date(tsSec * 1000);
      return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
    }
  }
  function dayHeadingLabel(key, tzId) {
    const nowSec = Date.now() / 1000;
    const todayK = dateKeyInTz(nowSec, tzId);
    const tmrK = dateKeyInTz(nowSec + 86400, tzId);
    const [y, mo, da] = key.split('-').map(Number);
    const ref = new Date(Date.UTC(y, mo - 1, da, 12, 0, 0));
    const wd = ['周日', '周一', '周二', '周三', '周四', '周五', '周六'][ref.getUTCDay()];
    if (key === todayK) return `今天 · ${wd} ${mo}/${da}`;
    if (key === tmrK) return `明天 · ${wd} ${mo}/${da}`;
    return `${wd} ${mo}/${da}`;
  }

  // X Weighted Length v3 (URL = 23, CJK/Fullwidth/Emoji = 2, else 1)
  function xWeightedLen(text) {
    const s = String(text || '');
    const urlRe = /https?:\/\/\S+/gi;
    let total = 0;
    let last = 0;
    let m;
    while ((m = urlRe.exec(s)) !== null) {
      total += _nonUrlWeight(s.slice(last, m.index));
      total += 23;
      last = m.index + m[0].length;
    }
    total += _nonUrlWeight(s.slice(last));
    return total;
  }
  function _nonUrlWeight(seg) {
    let w = 0;
    for (const ch of seg) {
      const cp = ch.codePointAt(0) || 0;
      if (cp <= 0x10ff || (cp >= 0x2000 && cp <= 0x200d) || (cp >= 0x2010 && cp <= 0x201f) || (cp >= 0x2032 && cp <= 0x2037)) {
        w += 1;
      } else {
        w += 2;
      }
    }
    return w;
  }
  function charLimitForSite(site) {
    const pm = platformMetaOf(site);
    const dyn = Number((pm && (pm.max_chars || pm.char_limit)) || 0);
    if (dyn > 0) return dyn;
    const s = String(site || '').toLowerCase();
    if (s === 'xiaohongshu.com' || s === 'douyin.com') return 1000;
    if (s === 'linkedin.com') return 3000;
    if (s === 'reddit.com') return 40000;
    if (s === 'bilibili.com' || s === 'youtube.com') return 5000;
    if (s === 'tiktok.com') return 2200;
    return 280;
  }
  function charCountForSite(text, site) {
    const s = String(site || '').toLowerCase();
    return (s === 'x.com' || s === 'twitter.com') ? xWeightedLen(text) : Array.from(String(text || '')).length;
  }
  function renderCharRingHtml(used, limit) {
    const r = 7.5;
    const circ = 2 * Math.PI * r;
    const pct = Math.min(1, Math.max(0, used / Math.max(1, limit)));
    const off = (circ * (1 - pct)).toFixed(2);
    const cls = used > limit ? 'err' : (pct >= 0.85 ? 'warn' : '');
    const rem = limit - used;
    const txt = (pct >= 0.85 || used > limit) ? String(rem) : `${used}/${limit}`;
    return `<span class="char-ring-wrap mono num ${cls}">
      <svg class="char-ring" viewBox="0 0 20 20" aria-hidden="true">
        <circle class="char-ring-bg" cx="10" cy="10" r="${r}"/>
        <circle class="char-ring-fg" cx="10" cy="10" r="${r}" stroke-dasharray="${circ.toFixed(2)}" stroke-dashoffset="${off}"/>
      </svg>
      <span>${esc(txt)}</span>
    </span>`;
  }

  function toastWithUndo(msg, undoFn) {
    const w = $('toast-wrap');
    while (w.children.length >= 1) w.firstElementChild.remove();
    const el = document.createElement('div');
    el.className = 'toast';
    el.style.pointerEvents = 'auto';
    el.style.display = 'inline-flex';
    el.style.alignItems = 'center';
    el.style.gap = '10px';
    el.innerHTML = `<span>${esc(msg)}</span><button type="button" style="text-decoration:underline;font-weight:600;color:inherit;">撤销</button>`;
    el.querySelector('button').addEventListener('click', () => {
      if (typeof undoFn === 'function') undoFn();
      el.remove();
    });
    w.appendChild(el);
    if (S.undoTimer) clearTimeout(S.undoTimer);
    S.undoTimer = setTimeout(() => { el.remove(); }, 3600);
  }

  function syncOpsCounts() {
    const qCnt = Number(S.opsCounts.queue_scheduled || 0) || S.queueGroups.filter((g) => ['scheduled', 'queued', 'publishing', 'waiting_child'].includes(g.status)).length;
    const rCnt = Number(S.opsCounts.leads_pending || 0);
    const pFail = Number(S.opsCounts.pulses_failed || 0);
    const aAtt = Number(S.opsCounts.accounts_attention || 0) || S.accounts.filter((a) => isAccountAtRisk(a) || isCookieExpiring(a)).length;

    const cq = $('cnt-queue');
    if (cq) cq.textContent = qCnt > 0 ? String(qCnt) : '';
    const cr = $('cnt-radar');
    if (cr) {
      cr.innerHTML = (rCnt > 0 ? esc(String(rCnt)) : '') + (pFail > 0 ? '<span class="space-alert-dot" title="有巡航异常"></span>' : '');
    }
    const ca = $('cnt-accts');
    if (ca) {
      ca.innerHTML = (S.accounts.length ? esc(String(S.accounts.length)) : '') + (aAtt > 0 ? '<span class="space-alert-dot" title="账号需关注"></span>' : '');
    }
  }

  function isAccountAtRisk(a) {
    if (!a) return false;
    const er = a.egress_risk || {};
    if (er.level === 'high' || er.level === 'warn') return true;
    if (a.proxy_risk === 'direct_overseas_warn') return true;
    const site = String(a.site || '').toLowerCase();
    const overseas = ['x.com', 'twitter.com', 'reddit.com', 'tiktok.com', 'linkedin.com', 'youtube.com'].includes(site);
    return overseas && a.has_proxy === false;
  }
  function isCookieExpiring(a) {
    if (!a) return false;
    if (a.cookie_status === 'expired' || a.cookie_status === 'expiring') return true;
    if (typeof a.cookie_remaining_h === 'number' && a.cookie_remaining_h <= 36) return true;
    return false;
  }

  // ===== Global SSE Event Bus (`/api/v1/workspace/events`) =====
  function closeOpsSSE() {
    if (S.opsSse) { try { S.opsSse.close(); } catch (_e) {} S.opsSse = null; }
    if (S.opsSseRetryTimer) { clearTimeout(S.opsSseRetryTimer); S.opsSseRetryTimer = null; }
  }
  function connectOpsSSE() {
    if (!S.auth || typeof EventSource === 'undefined') return;
    closeOpsSSE();
    try {
      const es = new EventSource('/api/v1/workspace/events');
      S.opsSse = es;
      es.onopen = () => { S.opsSseBackoff = 1500; };
      es.addEventListener('publish_updated', (e) => {
        try {
          const d = JSON.parse(e.data);
          if (d.counts && typeof d.counts.queue_scheduled === 'number') S.opsCounts.queue_scheduled = d.counts.queue_scheduled;
          const g = d.group || d.item;
          if (g) {
            const gid = groupIdOf(g);
            const idx = S.queueGroups.findIndex((x) => groupIdOf(x) === gid);
            if (idx >= 0) S.queueGroups[idx] = g;
            else S.queueGroups.unshift(g);
          }
          syncOpsCounts();
          if (S.space === 'queue') renderQueueSpace();
        } catch (_err) {}
      });
      es.addEventListener('leads_updated', (e) => {
        try {
          const d = JSON.parse(e.data);
          if (d.counts && typeof d.counts.leads_pending === 'number') S.opsCounts.leads_pending = d.counts.leads_pending;
          if (d.lead) {
            const lid = d.lead.id;
            const idx = S.leads.findIndex((x) => x.id === lid);
            if (idx >= 0) S.leads[idx] = d.lead;
            else S.leads.unshift(d.lead);
          }
          syncOpsCounts();
          if (S.space === 'radar' && S.radarTab === 'leads') renderRadarSpace();
        } catch (_err) {}
      });
      es.addEventListener('pulse_run_updated', (e) => {
        try {
          const d = JSON.parse(e.data);
          if (d.counts && typeof d.counts.pulses_failed === 'number') S.opsCounts.pulses_failed = d.counts.pulses_failed;
          const run = d.run || d.sitrep;
          if (run) {
            const idx = S.pulseRuns.findIndex((x) => x.id === run.id);
            if (idx >= 0) S.pulseRuns[idx] = run;
            else S.pulseRuns.unshift(run);
            const m = S.pulses.find((p) => p.id === run.mission_id);
            if (m) {
              m.last_status = run.status;
              m.last_error = run.failure_reason || '';
              m.last_run = run;
            }
          }
          syncOpsCounts();
          if (S.space === 'radar' && S.radarTab === 'sitreps') renderRadarSpace();
          if (S.space === 'accounts') renderAccountsCockpitSpace();
        } catch (_err) {}
      });
      es.addEventListener('telemetry_updated', (e) => {
        try {
          const d = JSON.parse(e.data);
          if (d.post) {
            const posts = S.telemetry.posts || [];
            const idx = posts.findIndex((x) => x.id === d.post.id);
            if (idx >= 0) posts[idx] = d.post;
            else posts.unshift(d.post);
            S.telemetry.posts = posts;
          }
          if (S.space === 'radar' && S.radarTab === 'telemetry') renderRadarSpace();
        } catch (_err) {}
      });
      es.onerror = () => {
        // Silent reconnect, zero disconnect banners
        try { es.close(); } catch (_e) {}
        S.opsSse = null;
        if (!S.auth) return;
        const wait = Math.min(30000, S.opsSseBackoff);
        S.opsSseBackoff = Math.min(30000, Math.round(S.opsSseBackoff * 1.8));
        S.opsSseRetryTimer = setTimeout(connectOpsSSE, wait);
      };
    } catch (_e) {}
  }

  // ===== Live Computer Stage Coupling (`#lw-context-chip` + `stage/attach` + task keyframes) =====
  function syncStageContextChip() {
    const chip = $('lw-context-chip');
    if (!chip) return;
    let lbl = S.stageContextLabel || '';
    if (!lbl && S.splitOpen) {
      const st = S.stage || {};
      if (st.mode === 'observing') lbl = '实况执行中';
      else if (st.domain) lbl = `云电脑 · ${st.domain}`;
      else if (st.mode === 'interactive' || st.has_live_frame) lbl = '云电脑';
    }
    if (lbl) {
      chip.textContent = lbl;
      chip.classList.remove('hidden');
    } else {
      chip.textContent = '';
      chip.classList.add('hidden');
    }
  }
  async function openStageForTask({ taskId, label, live }) {
    S.stageContextLabel = label || (taskId ? `任务 #${taskId}` : '');
    S.stageTaskId = taskId ? Number(taskId) : null;
    S.splitOpen = true;
    S.railOpen = false;
    S.replayIdx = null;
    S.frameSeq = 0;
    syncStageContextChip();
    syncLayout();
    if (!taskId) return;
    if (live) {
      try {
        const res = await api('/api/v1/workspace/stage/attach', { method: 'POST', body: { task_id: Number(taskId) } });
        if (res.stage) S.stage = res.stage;
        if (Array.isArray(res.keyframes)) S.keyframes = res.keyframes;
        syncLayout();
        pullFrameOnce(0);
        return;
      } catch (_err) {}
    }
    try {
      const kfRes = await api(`/api/v1/workspace/tasks/${Number(taskId)}/keyframes`);
      S.keyframes = kfRes.keyframes || [];
      if (S.keyframes.length) {
        const last = S.keyframes[S.keyframes.length - 1];
        S.replayIdx = last.index;
        syncLiveWindow();
        const r = await fetch(`/api/v1/workspace/tasks/${Number(taskId)}/keyframes/${last.index}`, { credentials: 'same-origin' });
        if (r.ok) {
          const myGen = ++S.blobGen;
          await setStageBlobDecoded(await r.blob(), myGen);
        }
      } else {
        toast('暂无关键帧回放记录');
      }
    } catch (err) {
      toast(err.message || '加载回放失败');
    }
  }
  function keyframeFetchUrl(kfIdx) {
    if (S.stageTaskId) return `/api/v1/workspace/tasks/${S.stageTaskId}/keyframes/${kfIdx}`;
    return `/api/v1/workspace/threads/${S.activeThreadId}/keyframes/${kfIdx}`;
  }

  // ===== Space 1: 排期与草稿 (Queue & Studio) =====
  const QUEUE_STATUS_META = {
    draft: { label: '草稿', cls: '' },
    scheduled: { label: '已排期', cls: 'info' },
    queued: { label: '排队中', cls: 'info' },
    publishing: { label: '发布中', cls: 'ok' },
    waiting_child: { label: '等待首评', cls: 'warn' },
    awaiting_rescue: { label: '待人工验证', cls: 'err' },
    platform_scheduled: { label: '平台定时', cls: 'info' },
    partial: { label: '部分完成', cls: 'warn' },
    published: { label: '已发布', cls: 'ok' },
    unconfirmed: { label: '待核验', cls: 'warn' },
    missed: { label: '已错过', cls: 'err' },
    failed: { label: '发布失败', cls: 'err' },
    cancelled: { label: '已取消', cls: '' },
  };
  function rootNodeOf(g) {
    const nodes = Array.isArray(g && g.nodes) ? g.nodes : [];
    return nodes.find((n) => n.node_kind === 'root' || n.seq_index === 0) || nodes[0] || { content_text: g.title || '', media_paths: [] };
  }
  function selfReplyNodeOf(g) {
    const nodes = Array.isArray(g && g.nodes) ? g.nodes : [];
    return nodes.find((n) => n.node_kind === 'delayed_self_reply' || n.node_kind === 'self_reply') || null;
  }
  function threadPartsCountOf(g) {
    const nodes = Array.isArray(g && g.nodes) ? g.nodes : [];
    return nodes.filter((n) => n.node_kind === 'root' || n.node_kind === 'thread_part').length;
  }

  async function loadQueueData() {
    S.queueLoading = true;
    S.queueError = '';
    if (S.space === 'queue') renderQueueSpace();
    try {
      const q = new URLSearchParams();
      if (S.queueAccountFilter) q.set('profile', S.queueAccountFilter);
      const qSlots = new URLSearchParams(q);
      qSlots.set('count', '12');
      const [gRes, sRes] = await Promise.all([
        api('/api/v1/workspace/publish/groups' + (q.toString() ? '?' + q.toString() : '')),
        api('/api/v1/workspace/publish/slots?' + qSlots.toString()).catch(() => ({ slots: [], next_slots: [] })),
      ]);
      S.queueGroups = gRes.groups || gRes.items || [];
      S.queueSlots = sRes.open_slots || sRes.next_slots || sRes.slots || [];
      S.queueNextSlot = sRes.next_slot || S.queueSlots[0] || null;
      syncOpsCounts();
    } catch (err) {
      S.queueError = err.message || '无法加载排期队列';
    } finally {
      S.queueLoading = false;
      if (S.space === 'queue') renderQueueSpace();
    }
  }

  function renderQueueSkeleton() {
    return '<div class="ops-list">' + [82, 66, 74].map((w) =>
      `<div class="ops-skel-row"><div class="ops-skel-bar" style="width:52px;"></div><div class="ops-skel-bar" style="flex:1;max-width:${w}%;"></div><div class="ops-skel-bar" style="width:58px;"></div></div>`
    ).join('') + '</div>';
  }

  function renderQueueRow(g, tzFallback) {
    const gid = groupIdOf(g);
    const root = rootNodeOf(g);
    const reply = selfReplyNodeOf(g);
    const partsCnt = threadPartsCountOf(g);
    const media = Array.isArray(root.media_paths) ? root.media_paths : (Array.isArray(root.media) ? root.media : []);
    const st = String(g.status || 'draft');
    const sm = QUEUE_STATUS_META[st] || { label: st, cls: '' };
    const tz = g.timezone_id || tzFallback || acctTzOf(g.profile, g.site);
    const schedTs = toEpochSec(g.scheduled_at_ts || g.scheduled_at);
    const hhmm = schedTs ? fmtInTz(schedTs, tz, { hour: '2-digit', minute: '2-digit', hour12: false }) : '—';
    const dotCls = (st === 'publishing' || st === 'published') ? ('ok' + (st === 'publishing' ? ' pulse' : ''))
      : ((st === 'waiting_child' || st === 'partial' || st === 'unconfirmed') ? 'warn'
      : ((st === 'failed' || st === 'missed' || st === 'awaiting_rescue') ? 'err'
      : ((st === 'scheduled' || st === 'queued' || st === 'platform_scheduled') ? 'info' : '')));
    const preview = String(root.content_text || g.title || '（无正文）').replace(/\s+/g, ' ').trim();
    const firstImg = media[0];
    const thumbHtml = firstImg && (firstImg.url || firstImg.media_id)
      ? `<img class="media-micro" src="${esc(firstImg.url || (`/api/v1/workspace/media/${firstImg.media_id}`))}" alt="">`
      : '';
    const replyBadge = reply
      ? `<span class="chip-micro ${reply.status === 'published' ? 'ok' : ((st === 'partial' || st === 'waiting_child') ? 'warn' : '')}">${OPS_SVG.reply}+${reply.delay_s || 60}s 首评</span>`
      : '';
    const activeTaskId = (reply && reply.task_id && st === 'waiting_child') ? reply.task_id : (root.task_id || g.task_id || null);
    let actBtns = '';
    let restEditHtml = '';
    if (st === 'draft' || st === 'scheduled') {
      restEditHtml = `<button type="button" class="icon-btn q-edit-icon" data-q-edit="${esc(gid)}" title="编辑" aria-label="编辑">${OPS_SVG.edit}</button>`;
      actBtns = `<button type="button" class="btn btn-ink btn-sm" data-q-run="publish_now" data-gid="${esc(gid)}">立即发布</button>`
        + `<button type="button" class="btn btn-sm" data-q-edit="${esc(gid)}">编辑</button>`
        + `<button type="button" class="icon-btn" data-q-del="${esc(gid)}" title="取消" aria-label="取消">${OPS_SVG.close}</button>`;
    } else if (st === 'publishing' || st === 'waiting_child' || st === 'queued' || st === 'awaiting_rescue') {
      if (st === 'waiting_child' && !activeTaskId) {
        actBtns = `<button type="button" class="btn btn-ink btn-sm" data-q-run="resume_failed" data-gid="${esc(gid)}">继续首评</button>`
          + `<button type="button" class="btn btn-sm" data-q-edit="${esc(gid)}">查看</button>`;
      } else {
        actBtns = activeTaskId
          ? `<button type="button" class="btn btn-sm" data-watch-task="${activeTaskId}" data-watch-lbl="${esc(`队列 · ${sm.label}`)}" data-watch-live="1">观看实况</button>`
          : `<button type="button" class="btn btn-sm" data-q-edit="${esc(gid)}">查看</button>`;
      }
    } else if (st === 'partial') {
      actBtns = `<button type="button" class="btn btn-ink btn-sm" data-q-run="resume_failed" data-gid="${esc(gid)}">继续首评</button>`
        + (activeTaskId ? `<button type="button" class="btn btn-sm" data-watch-task="${activeTaskId}" data-watch-lbl="队列 · 部分完成" data-watch-live="0">回看</button>` : '');
    } else if (st === 'unconfirmed') {
      actBtns = `<button type="button" class="btn btn-sm" data-q-run="mark_confirmed_published" data-gid="${esc(gid)}">标记已发</button>`
        + `<button type="button" class="btn btn-sm" data-q-run="force_republish_after_check" data-gid="${esc(gid)}">确认重发</button>`;
    } else if (st === 'published') {
      actBtns = (activeTaskId ? `<button type="button" class="btn btn-sm" data-watch-task="${activeTaskId}" data-watch-lbl="队列 · 已发布" data-watch-live="0">回看</button>` : '')
        + (root.release_url ? `<a class="icon-btn" href="${esc(root.release_url)}" target="_blank" rel="noopener" title="查看原帖" aria-label="查看原帖">${OPS_SVG.ext}</a>` : '');
    } else {
      actBtns = `<button type="button" class="btn btn-sm" data-q-edit="${esc(gid)}">编辑</button>`
        + (activeTaskId ? `<button type="button" class="btn btn-sm" data-watch-task="${activeTaskId}" data-watch-lbl="队列 · ${esc(sm.label)}" data-watch-live="0">回看</button>` : '');
    }
    const selCls = S.queueSelId === gid ? 'is-selected' : '';
    return `<div class="q-row ${selCls}" data-q-row="${esc(gid)}">
      <div class="q-time-col">
        <div class="q-time-line"><span class="sdot ${dotCls}"></span><span class="mono num">${esc(hhmm)}</span></div>
        ${g.jitter_minutes ? `<span class="q-jitter mono">±${g.jitter_minutes}m</span>` : ''}
      </div>
      <div class="q-main">
        <div class="q-title">${esc(preview)}</div>
        <div class="q-sub">
          <span class="chip-micro">${esc(acctLabelOf(g.profile))} · ${esc(platformMetaOf(g.site).label)}</span>
          ${partsCnt > 1 ? `<span class="chip-micro">${partsCnt} 帖串</span>` : ''}
          ${media.length ? `<span class="chip-micro">${thumbHtml}${media.length} 媒体</span>` : ''}
          ${replyBadge}
          ${g.last_error ? `<span class="chip-micro err">${esc(String(g.last_error).slice(0, 32))}</span>` : ''}
        </div>
      </div>
      <div class="q-right">
        <span class="status-pill ${sm.cls} hide-hover">${esc(sm.label)}</span>
        ${restEditHtml}
        <div class="q-acts">${actBtns}</div>
      </div>
    </div>`;
  }

  function renderQueueRiverHtml() {
    const filtered = S.queueGroups.filter((g) => g.status !== 'draft' && g.status !== 'cancelled');
    const tz = S.queueAccountFilter ? acctTzOf(S.queueAccountFilter) : (S.accounts[0] ? acctTzOf(acctIdOf(S.accounts[0]), S.accounts[0].site) : 'America/New_York');
    const openSlots = (S.queueSlots || []).filter((sl) => {
      const ts = toEpochSec(sl.ts || sl.scheduled_at_ts || sl.iso);
      return ts > (Date.now() / 1000 - 300);
    }).slice(0, 6);
    if (!filtered.length && !openSlots.length) {
      return `<div class="space-empty">
        <p>还没有排期内容。</p>
        <div style="display:flex;justify-content:center;gap:8px;flex-wrap:wrap;">
          <button type="button" class="btn btn-ink" id="q-empty-new">新建第一条内容</button>
          <button type="button" class="btn" id="q-empty-slots">配置黄金时段</button>
        </div>
      </div>`;
    }
    const dayMap = new Map();
    const pushDay = (key, item) => {
      if (!dayMap.has(key)) dayMap.set(key, []);
      dayMap.get(key).push(item);
    };
    filtered.forEach((g) => {
      const ts = toEpochSec(g.scheduled_at_ts || g.scheduled_at || g.created_at) || (Date.now() / 1000);
      const dk = dateKeyInTz(ts, g.timezone_id || tz);
      pushDay(dk, { kind: 'group', ts, data: g });
    });
    openSlots.forEach((sl) => {
      const ts = toEpochSec(sl.ts || sl.scheduled_at_ts || sl.iso);
      if (!ts) return;
      const slTz = sl.timezone_id || tz;
      const dk = dateKeyInTz(ts, slTz);
      const occupied = filtered.some((g) => Math.abs((toEpochSec(g.scheduled_at_ts || g.scheduled_at) || 0) - ts) < 900);
      if (!occupied) pushDay(dk, { kind: 'slot', ts, data: sl, tz: slTz });
    });
    const keys = Array.from(dayMap.keys()).sort();
    return keys.map((dk) => {
      const entries = dayMap.get(dk).sort((a, b) => a.ts - b.ts);
      const rows = entries.map((e) => {
        if (e.kind === 'group') return renderQueueRow(e.data, tz);
        const hhmm = fmtInTz(e.ts, e.tz || tz, { hour: '2-digit', minute: '2-digit', hour12: false });
        const slotLbl = cleanSlotLabel(e.data.label, hhmm, e.tz || tz);
        return `<div class="q-slot-empty">
          <div style="display:flex;align-items:center;gap:10px;min-width:0;">
            <span class="mono num" style="width:46px;flex-shrink:0;">${esc(hhmm)}</span>
            <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${esc(slotLbl)}</span>
          </div>
          <button type="button" class="btn btn-sm q-slot-cta" data-fill-slot="${Math.round(e.ts)}">${OPS_SVG.plus}<span>填入此空档</span></button>
        </div>`;
      }).join('');
      return `<div class="ops-day-grp">
        <div class="ops-day-hdr"><span>${esc(dayHeadingLabel(dk, tz))}</span><span class="mono">${esc(tz)}</span></div>
        <div class="ops-list">${rows}</div>
      </div>`;
    }).join('');
  }

  function renderQueueWeekHtml() {
    const tz = S.queueAccountFilter ? acctTzOf(S.queueAccountFilter) : (S.accounts[0] ? acctTzOf(acctIdOf(S.accounts[0]), S.accounts[0].site) : 'America/New_York');
    const anchor = new Date((S.weekAnchorTs || Date.now() / 1000) * 1000);
    const utcDay = anchor.getUTCDay();
    const diffMon = utcDay === 0 ? -6 : (1 - utcDay);
    const monTs = Date.UTC(anchor.getUTCFullYear(), anchor.getUTCMonth(), anchor.getUTCDate() + diffMon, 12, 0, 0) / 1000;
    const days = Array.from({ length: 7 }, (_, i) => {
      const ts = monTs + i * 86400;
      const key = dateKeyInTz(ts, tz);
      const [y, mo, da] = key.split('-').map(Number);
      const wd = ['一', '二', '三', '四', '五', '六', '日'][i];
      const items = S.queueGroups.filter((g) => g.status !== 'draft' && g.status !== 'cancelled' && dateKeyInTz(toEpochSec(g.scheduled_at_ts || g.scheduled_at) || 0, g.timezone_id || tz) === key);
      return { key, ts, mo, da, wd, items, isToday: key === dateKeyInTz(Date.now() / 1000, tz) };
    });
    if (!S.weekMobileDayKey || !days.some((d) => d.key === S.weekMobileDayKey)) {
      S.weekMobileDayKey = (days.find((d) => d.isToday) || days[0]).key;
    }
    const rangeLbl = `${days[0].mo}月${days[0].da}日 – ${days[6].mo}月${days[6].da}日`;
    const hhmmToMin = (s) => { const [h, m] = String(s || '00:00').split(':').map(Number); return (Number.isFinite(h) ? h : 0) * 60 + (Number.isFinite(m) ? m : 0); };
    const slotHints = ['08:45', '12:30', '19:15'];
    const deskCols = days.map((d) => {
      const sortedItems = d.items.slice().sort((a, b) => (toEpochSec(a.scheduled_at_ts || a.scheduled_at) || 0) - (toEpochSec(b.scheduled_at_ts || b.scheduled_at) || 0));
      const itemEntries = sortedItems.map((g) => {
        const ts = toEpochSec(g.scheduled_at_ts || g.scheduled_at) || d.ts;
        const hhmm = fmtInTz(ts, g.timezone_id || tz, { hour: '2-digit', minute: '2-digit', hour12: false });
        return { kind: 'item', min: hhmmToMin(hhmm), hhmm, data: g };
      });
      const openEntries = slotHints.map((sh) => ({ kind: 'slot', min: hhmmToMin(sh), hhmm: sh })).filter((sl) =>
        !itemEntries.some((it) => Math.abs(it.min - sl.min) <= 45)
      );
      const merged = itemEntries.concat(openEntries).sort((a, b) => a.min - b.min);
      const bodyNodes = merged.map((ent) => {
        if (ent.kind === 'slot') {
          return `<button type="button" class="week-slot-ghost mono" data-fill-day="${esc(d.key)}" data-fill-hhmm="${ent.hhmm}">${ent.hhmm} 空档</button>`;
        }
        const g = ent.data;
        const gid = groupIdOf(g);
        const root = rootNodeOf(g);
        const sm = QUEUE_STATUS_META[g.status] || { cls: '' };
        return `<button type="button" class="week-chip" draggable="true" data-drag-gid="${esc(gid)}" data-q-edit="${esc(gid)}">
          <div class="week-chip-top"><span class="sdot ${sm.cls || 'info'}"></span><span class="mono num">${esc(ent.hhmm)}</span>${selfReplyNodeOf(g) ? '<span>+首评</span>' : ''}</div>
          <div class="week-chip-txt">${esc(String(root.content_text || g.title || '').slice(0, 68))}</div>
        </button>`;
      }).join('');
      return `<div class="week-col ${d.isToday ? 'is-today' : ''}" data-drop-day="${esc(d.key)}">
        <div class="week-col-hdr"><span class="week-col-wd">周${d.wd}</span><span class="week-col-day mono num">${d.da}</span></div>
        <div class="week-col-body">
          ${bodyNodes}
          <button type="button" class="week-col-add" data-fill-day="${esc(d.key)}" data-fill-hhmm="12:30" title="在此日新建" aria-label="在此日新建">${OPS_SVG.plus}</button>
        </div>
      </div>`;
    }).join('');

    const mobStrip = days.map((d) => `<button type="button" class="ws-day-btn ${d.key === S.weekMobileDayKey ? 'active' : ''}" data-mob-day="${esc(d.key)}">
      <span class="ws-wd">${d.wd}</span>
      <span class="ws-num mono num">${d.da}</span>
      <span class="ws-dot-row">${d.items.slice(0, 3).map(() => '<span class="ws-dot"></span>').join('')}</span>
    </button>`).join('');
    const selDay = days.find((d) => d.key === S.weekMobileDayKey) || days[0];
    const selSorted = selDay.items.slice().sort((a, b) => (toEpochSec(a.scheduled_at_ts || a.scheduled_at) || 0) - (toEpochSec(b.scheduled_at_ts || b.scheduled_at) || 0));
    const selItemsEnt = selSorted.map((g) => {
      const ts = toEpochSec(g.scheduled_at_ts || g.scheduled_at) || selDay.ts;
      const hhmm = fmtInTz(ts, g.timezone_id || tz, { hour: '2-digit', minute: '2-digit', hour12: false });
      return { kind: 'item', min: hhmmToMin(hhmm), hhmm, data: g };
    });
    const selOpenEnt = slotHints.map((sh) => ({ kind: 'slot', min: hhmmToMin(sh), hhmm: sh })).filter((sl) =>
      !selItemsEnt.some((it) => Math.abs(it.min - sl.min) <= 45)
    );
    const selMerged = selItemsEnt.concat(selOpenEnt).sort((a, b) => a.min - b.min);
    const mobList = `<div class="ops-list">${selMerged.map((ent) => ent.kind === 'item'
      ? renderQueueRow(ent.data, tz)
      : `<div class="q-slot-empty"><span class="mono num">${ent.hhmm} 黄金空档</span><button type="button" class="btn btn-sm" data-fill-day="${esc(selDay.key)}" data-fill-hhmm="${ent.hhmm}">${OPS_SVG.plus}<span>填入</span></button></div>`
    ).join('')}</div>`;

    return `<div class="week-nav">
      <div class="week-nav-l">
        <button type="button" class="icon-btn" id="btn-wk-prev" aria-label="上一周">${OPS_SVG.left}</button>
        <span class="week-range-lbl mono num">${esc(rangeLbl)}</span>
        <button type="button" class="icon-btn" id="btn-wk-next" aria-label="下一周">${OPS_SVG.right}</button>
        <button type="button" class="btn btn-sm" id="btn-wk-today">今天</button>
      </div>
      <span class="ops-meta-note mono">${esc(tz)}</span>
    </div>
    <div class="week-board" id="queue-week">${deskCols}</div>
    <div class="week-strip-mobile">${mobStrip}</div>
    <div class="week-mobile-daylist">${mobList}</div>`;
  }

  function renderQueueDraftsHtml() {
    const drafts = S.queueGroups.filter((g) => g.status === 'draft');
    if (!drafts.length) {
      return `<div class="space-empty"><p>草稿箱为空。</p><button type="button" class="btn btn-ink" id="q-draft-new">起草内容</button></div>`;
    }
    return `<div class="ops-list">${drafts.map((g) => {
      const gid = groupIdOf(g);
      const root = rootNodeOf(g);
      const reply = selfReplyNodeOf(g);
      const preview = String(root.content_text || g.title || '（未填写正文）').replace(/\s+/g, ' ').trim();
      return `<div class="q-row" data-q-row="${esc(gid)}">
        <div class="q-main">
          <div class="q-title">${esc(preview)}</div>
          <div class="q-sub">
            <span class="chip-micro">${esc(acctLabelOf(g.profile))} · ${esc(platformMetaOf(g.site).label)}</span>
            ${g.source === 'remake' ? '<span class="chip-micro ok">高表现裂变</span>' : (g.source === 'chat' ? '<span class="chip-micro info">对话转入</span>' : '')}
            ${reply ? `<span class="chip-micro">${OPS_SVG.reply}+${reply.delay_s || 60}s 首评</span>` : ''}
          </div>
        </div>
        <div class="q-right">
          <button type="button" class="btn btn-sm" data-q-edit="${esc(gid)}">编辑</button>
          <button type="button" class="btn btn-ink btn-sm" data-q-enqueue="${esc(gid)}">加入空档</button>
          <button type="button" class="icon-btn" data-q-del="${esc(gid)}" title="删除" aria-label="删除">${OPS_SVG.trash}</button>
        </div>
      </div>`;
    }).join('')}</div>`;
  }

  function renderQueueSpace() {
    const sv = $('space-view');
    const schedCount = S.queueGroups.filter((g) => g.status !== 'draft' && g.status !== 'cancelled').length;
    const draftCount = S.queueGroups.filter((g) => g.status === 'draft').length;
    let bodyHtml = '';
    if (S.queueLoading && !S.queueGroups.length) bodyHtml = renderQueueSkeleton();
    else if (S.queueTab === 'week') bodyHtml = renderQueueWeekHtml();
    else if (S.queueTab === 'drafts') bodyHtml = renderQueueDraftsHtml();
    else bodyHtml = renderQueueRiverHtml();

    const errBar = S.queueError
      ? `<div class="ops-err-bar"><span>${esc(S.queueError)}</span><button type="button" class="btn btn-sm" id="btn-q-retry">重试</button></div>`
      : '';
    const nextLbl = S.queueNextSlot ? (S.queueNextSlot.label || '') : '';
    const acctPickerHtml = S.accounts.length >= 2 ? '<div class="cp-wrap cp-compact" id="q-acct-filter"></div>' : '';

    sv.innerHTML = `<div class="space-inner ops-wide">
      <div class="space-hdr">
        <h2>排期与草稿</h2>
        <div style="display:flex;align-items:center;gap:8px;">
          <button type="button" class="btn btn-sm" id="btn-slot-config">黄金时段</button>
          <button type="button" class="btn btn-ink btn-sm" id="btn-new-post">${OPS_SVG.plus}<span>新建内容</span></button>
        </div>
      </div>
      <div class="ops-subbar">
        <div class="ops-subbar-l">
          <div class="seg-group" id="queue-seg">
            <button type="button" class="seg-btn ${S.queueTab === 'river' ? 'active' : ''}" data-qtab="river">队列流 (${schedCount})</button>
            <button type="button" class="seg-btn ${S.queueTab === 'week' ? 'active' : ''}" data-qtab="week">周历</button>
            <button type="button" class="seg-btn ${S.queueTab === 'drafts' ? 'active' : ''}" data-qtab="drafts">草稿箱 (${draftCount})</button>
          </div>
          ${acctPickerHtml}
        </div>
        <div class="ops-subbar-r">
          ${nextLbl ? `<span class="ops-meta-note mono num">下一空档 ${esc(nextLbl)}</span>` : ''}
        </div>
      </div>
      ${errBar}
      <div id="queue-${S.queueTab}">${bodyHtml}</div>
    </div>`;

    if (S.accounts.length >= 2) {
      const opts = [{ value: '', label: '全部账号' }].concat(S.accounts.map((a) => ({ value: acctIdOf(a), label: fmtHandle(a.label, acctIdOf(a)) })));
      mountPicker('q-acct-filter', opts, S.queueAccountFilter, (v) => { S.queueAccountFilter = v; loadQueueData(); });
    }
    sv.querySelectorAll('[data-qtab]').forEach((b) => b.addEventListener('click', () => { S.queueTab = b.dataset.qtab; renderQueueSpace(); }));
    if ($('btn-q-retry')) $('btn-q-retry').addEventListener('click', loadQueueData);
    if ($('btn-new-post')) $('btn-new-post').addEventListener('click', () => openStudio());
    if ($('q-empty-new')) $('q-empty-new').addEventListener('click', () => openStudio());
    if ($('q-draft-new')) $('q-draft-new').addEventListener('click', () => openStudio());
    if ($('btn-slot-config')) $('btn-slot-config').addEventListener('click', openSlotsModal);
    if ($('q-empty-slots')) $('q-empty-slots').addEventListener('click', openSlotsModal);

    sv.querySelectorAll('[data-fill-slot]').forEach((b) => b.addEventListener('click', () => {
      openStudio({ scheduledAtTs: Number(b.dataset.fillSlot) });
    }));
    sv.querySelectorAll('[data-fill-day]').forEach((b) => b.addEventListener('click', () => {
      openStudio({ scheduledIsoLocal: `${b.dataset.fillDay}T${b.dataset.fillHhmm || '12:30'}` });
    }));
    sv.querySelectorAll('[data-mob-day]').forEach((b) => b.addEventListener('click', () => {
      S.weekMobileDayKey = b.dataset.mobDay;
      renderQueueSpace();
    }));
    if ($('btn-wk-prev')) $('btn-wk-prev').addEventListener('click', () => { S.weekAnchorTs -= 7 * 86400; renderQueueSpace(); });
    if ($('btn-wk-next')) $('btn-wk-next').addEventListener('click', () => { S.weekAnchorTs += 7 * 86400; renderQueueSpace(); });
    if ($('btn-wk-today')) $('btn-wk-today').addEventListener('click', () => { S.weekAnchorTs = Date.now() / 1000; S.weekMobileDayKey = ''; renderQueueSpace(); });

    sv.querySelectorAll('[data-q-edit]').forEach((b) => b.addEventListener('click', (e) => {
      e.stopPropagation();
      const g = S.queueGroups.find((x) => groupIdOf(x) === b.dataset.qEdit);
      if (g) openStudio({ group: g });
    }));
    sv.querySelectorAll('[data-q-del]').forEach((b) => b.addEventListener('click', async (e) => {
      e.stopPropagation();
      const gid = b.dataset.qDel;
      try {
        await api(`/api/v1/workspace/publish/groups/${encodeURIComponent(gid)}`, { method: 'DELETE' });
        S.queueGroups = S.queueGroups.filter((x) => groupIdOf(x) !== gid);
        syncOpsCounts(); renderQueueSpace(); toast('已取消排期');
      } catch (err) { toast(err.message); }
    }));
    sv.querySelectorAll('[data-q-enqueue]').forEach((b) => b.addEventListener('click', async (e) => {
      e.stopPropagation();
      const gid = b.dataset.qEnqueue;
      try {
        await api(`/api/v1/workspace/publish/groups/${encodeURIComponent(gid)}/run`, { method: 'POST', body: { action: 'reschedule', mode: 'next_slot' } });
        toast('已加入下一黄金空档');
        await loadQueueData();
      } catch (err) { toast(err.message); }
    }));
    sv.querySelectorAll('[data-q-run]').forEach((b) => b.addEventListener('click', async (e) => {
      e.stopPropagation();
      const gid = b.dataset.gid;
      const act = b.dataset.qRun;
      try {
        const res = await api(`/api/v1/workspace/publish/groups/${encodeURIComponent(gid)}/run`, { method: 'POST', body: { action: act } });
        if (act === 'publish_now' || act === 'resume_failed') {
          const tid = res.task_id || (res.node && res.node.task_id);
          await openStageForTask({ taskId: tid, label: act === 'resume_failed' ? '队列 · 续发首评' : '队列 · 发布中', live: true });
        }
        toast(act === 'mark_confirmed_published' ? '已标记为已发布' : '已提交执行');
        await loadQueueData();
      } catch (err) { toast(err.message); }
    }));
    sv.querySelectorAll('[data-watch-task]').forEach((b) => b.addEventListener('click', (e) => {
      e.stopPropagation();
      openStageForTask({ taskId: Number(b.dataset.watchTask), label: b.dataset.watchLbl || '任务实况', live: b.dataset.watchLive === '1' });
    }));

    // HTML5 Week Drag & Drop Reschedule with Optimistic Rollback
    sv.querySelectorAll('[data-drag-gid]').forEach((chip) => {
      chip.addEventListener('dragstart', (e) => {
        if (e.dataTransfer) e.dataTransfer.setData('text/plain', chip.dataset.dragGid);
      });
    });
    sv.querySelectorAll('[data-drop-day]').forEach((col) => {
      col.addEventListener('dragover', (e) => { e.preventDefault(); col.classList.add('drag-over'); });
      col.addEventListener('dragleave', () => col.classList.remove('drag-over'));
      col.addEventListener('drop', async (e) => {
        e.preventDefault();
        col.classList.remove('drag-over');
        const gid = e.dataTransfer ? e.dataTransfer.getData('text/plain') : '';
        const targetDay = col.dataset.dropDay;
        const g = S.queueGroups.find((x) => groupIdOf(x) === gid);
        if (!g || !targetDay) return;
        const oldTs = toEpochSec(g.scheduled_at_ts || g.scheduled_at) || (Date.now() / 1000);
        const tz = g.timezone_id || 'America/New_York';
        const oldDayKey = dateKeyInTz(oldTs, tz);
        const hhmm = fmtInTz(oldTs, tz, { hour: '2-digit', minute: '2-digit', hour12: false });
        const [oy, omo, oda] = oldDayKey.split('-').map(Number);
        const [y, mo, da] = targetDay.split('-').map(Number);
        const dayDelta = Math.round((Date.UTC(y, mo - 1, da) - Date.UTC(oy, omo - 1, oda)) / 86400000);
        const newIso = `${targetDay}T${hhmm}:00`;
        const prevSnap = g.scheduled_at_ts;
        g.scheduled_at_ts = oldTs + dayDelta * 86400;
        renderQueueSpace();
        try {
          await api(`/api/v1/workspace/publish/groups/${encodeURIComponent(gid)}`, {
            method: 'PATCH',
            body: { scheduled_at: newIso, timezone_id: tz },
          });
          toast(`已移至 ${targetDay} ${hhmm}`);
          await loadQueueData();
        } catch (err) {
          g.scheduled_at_ts = prevSnap;
          renderQueueSpace();
          toast('改期失败，已还原');
        }
      });
    });
  }

  // ===== Typefully-Style Studio Composer =====
  function openStudio(opts = {}) {
    const g = opts.group || null;
    const defaultAcct = g ? g.profile : (S.queueAccountFilter || (S.accounts[0] ? acctIdOf(S.accounts[0]) : ''));
    const acctObj = S.accounts.find((a) => acctIdOf(a) === defaultAcct);
    const site = g ? g.site : ((acctObj && acctObj.site) || (S.platforms[0] && S.platforms[0].site) || 'x.com');
    const st = S.studio;
    st.editGroupId = g ? groupIdOf(g) : null;
    st.profile = defaultAcct;
    st.site = site;
    st.title = g ? String(g.title || '') : '';
    const ps = (g && g.platform_settings) || {};
    st.subreddit = String(ps.subreddit || '');
    st.tags = Array.isArray(g && g.topics) ? g.topics.join(', ') : '';
    if (g && Array.isArray(g.nodes) && g.nodes.length) {
      st.blocks = g.nodes.filter((n) => n.node_kind === 'root' || n.node_kind === 'thread_part').map((n) => ({
        text: String(n.content_text || ''),
        media: Array.isArray(n.media_paths) ? n.media_paths.slice() : [],
      }));
      const rep = selfReplyNodeOf(g);
      st.replyEnabled = Boolean(rep);
      st.replyDelayS = rep ? Number(rep.delay_s || 60) : 60;
      st.replyText = rep ? String(rep.content_text || '') : '';
    } else if (opts.prefillText) {
      st.blocks = [{ text: String(opts.prefillText), media: [] }];
      st.replyEnabled = (site === 'x.com' || Boolean(opts.prefillReply));
      st.replyDelayS = 60;
      st.replyText = String(opts.prefillReply || '');
    } else {
      st.blocks = [{ text: '', media: [] }];
      st.replyEnabled = (site === 'x.com' || site === 'twitter.com');
      st.replyDelayS = 60;
      st.replyText = '';
    }
    st.preflight = null;
    st.touched = Boolean(st.editGroupId || opts.prefillText);
    st.customSchedule = Boolean(opts.scheduledAtTs || opts.scheduledIsoLocal);
    if (opts.scheduledIsoLocal) {
      st.scheduledAtIso = opts.scheduledIsoLocal;
    } else if (opts.scheduledAtTs) {
      const d = new Date(opts.scheduledAtTs * 1000);
      st.scheduledAtIso = new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
    } else {
      const d = new Date(Date.now() + 3600 * 1000);
      st.scheduledAtIso = new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
    }
    $('st-heading').textContent = st.editGroupId ? '编辑发布内容' : '新建发布内容';
    renderStudio();
    openModal('modal-studio');
    scheduleStudioPreflight();
  }

  function renderStudio() {
    const st = S.studio;
    const acctItems = S.accounts.length
      ? S.accounts.map((a) => ({ value: acctIdOf(a), label: `${fmtHandle(a.label, acctIdOf(a))} · ${platformMetaOf(a.site).label}` }))
      : (S.platforms.length ? S.platforms : [{ site: 'x.com', label: 'X' }]).map((p) => ({ value: `site:${p.site}`, label: p.label }));
    const curVal = st.profile || `site:${st.site}`;
    mountPicker('st-acct-picker', acctItems, curVal, (v) => {
      if (v.startsWith('site:')) { st.profile = ''; st.site = v.slice(5); }
      else {
        st.profile = v;
        const a = S.accounts.find((x) => acctIdOf(x) === v);
        if (a) st.site = a.site;
      }
      renderStudio();
      scheduleStudioPreflight();
    });

    const tz = acctTzOf(st.profile, st.site);
    $('st-sched-tz').textContent = tz;
    $('st-sched-dt').value = st.scheduledAtIso;
    $('st-sched-panel').classList.toggle('hidden', !st.customSchedule);
    $('btn-st-custom-toggle').setAttribute('aria-expanded', st.customSchedule ? 'true' : 'false');

    // Platform dynamic metadata inputs
    let metaHtml = '';
    const site = String(st.site || '').toLowerCase();
    if (site === 'xiaohongshu.com' || site === 'douyin.com' || site === 'channels.weixin.qq.com' || site === 'bilibili.com' || site === 'youtube.com') {
      const lbl = site === 'channels.weixin.qq.com' ? '短标题（6–16 字）' : (site === 'xiaohongshu.com' ? '笔记标题（1–20 字）' : '标题');
      metaHtml += `<div class="modal-row"><label class="field-label" for="st-title">${lbl}</label><input id="st-title" class="input" value="${esc(st.title)}" placeholder="填写标题…"></div>`;
    }
    if (site === 'reddit.com') {
      metaHtml += `<div class="grid-2"><div class="modal-row"><label class="field-label" for="st-subreddit">板块 r/subreddit</label><input id="st-subreddit" class="input mono" value="${esc(st.subreddit)}" placeholder="r/SaaS"></div><div class="modal-row"><label class="field-label" for="st-title">标题</label><input id="st-title" class="input" value="${esc(st.title)}" placeholder="帖子标题"></div></div>`;
    }
    if (site === 'bilibili.com' || site === 'youtube.com') {
      metaHtml += `<div class="modal-row"><label class="field-label" for="st-tags">标签（逗号分隔）</label><input id="st-tags" class="input" value="${esc(st.tags)}" placeholder="ai, workflow"></div>`;
    }
    if (site === 'youtube.com') {
      metaHtml += `<div class="guard-pill info" style="margin-bottom:4px;"><span class="guard-pill-l">${OPS_SVG.shieldOk}<span>未审计 YouTube API 默认走云浏览器发布，避免视频被锁为私密。</span></span></div>`;
    }
    $('st-platform-meta').innerHTML = metaHtml;
    if ($('st-title')) $('st-title').addEventListener('input', (e) => { st.touched = true; st.title = e.target.value; scheduleStudioPreflight(); });
    if ($('st-subreddit')) $('st-subreddit').addEventListener('input', (e) => { st.touched = true; st.subreddit = e.target.value; scheduleStudioPreflight(); });
    if ($('st-tags')) $('st-tags').addEventListener('input', (e) => { st.touched = true; st.tags = e.target.value; scheduleStudioPreflight(); });

    // Vertical Thread Blocks
    const limit = charLimitForSite(site);
    $('st-blocks').innerHTML = st.blocks.map((blk, i) => {
      const used = charCountForSite(blk.text, site);
      const thumbs = (blk.media || []).map((m, mi) => {
        const cleanUrl = (m.url && !String(m.url).startsWith('data:')) ? m.url : '';
        const src = cleanUrl || (m.media_id ? `/api/v1/workspace/media/${m.media_id}` : '') || (m.media_id && S.studioMediaPreviews[m.media_id]) || '';
        const fb = (m.media_id && S.studioMediaPreviews[m.media_id]) || '';
        const onErr = (fb && fb !== src) ? `onerror="this.onerror=null;this.src='${esc(fb)}'"` : '';
        const dim = (m.width && m.height) ? `${m.width}×${m.height}` : '';
        const ratioOk = (m.width && m.height) ? ((m.width / m.height) >= 0.72 && (m.width / m.height) <= 2.05) : true;
        return `<div class="media-thumb-card">
          ${src ? `<img src="${esc(src)}" ${onErr} alt="${esc(m.filename || '媒体缩略图')}">` : ''}
          <div class="media-thumb-meta">
            <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:120px;">${esc(m.filename || '媒体')}</span>
            <span class="mono">${esc(dim)} ${dim ? (ratioOk ? '· 比例合适' : '· 建议调整比例') : ''}</span>
          </div>
          <button type="button" class="icon-btn" style="width:22px;height:22px;" data-rm-media="${i}:${mi}" aria-label="移除媒体">${OPS_SVG.close}</button>
        </div>`;
      }).join('');
      const conn = i > 0 ? '<div class="studio-connector"></div>' : '';
      return `<div class="studio-node-wrap">
        ${conn}
        <div class="studio-card">
          <div class="studio-card-top">
            <span class="studio-card-lbl"><span class="node-num-badge mono num">${i + 1}</span><span>${i === 0 ? '主帖正文' : `续帖 #${i + 1}`}</span></span>
            <div style="display:flex;align-items:center;gap:6px;">
              <span id="st-ring-${i}">${renderCharRingHtml(used, limit)}</span>
              ${i > 0 ? `<button type="button" class="icon-btn" style="width:22px;height:22px;" data-rm-part="${i}" title="删除续帖" aria-label="删除续帖">${OPS_SVG.close}</button>` : ''}
            </div>
          </div>
          <textarea class="studio-ta" data-st-ta="${i}" placeholder="${i === 0 ? '写下核心观点或钩子…（支持粘贴图片）' : '补充论证、对比或下一步…'}">${esc(blk.text)}</textarea>
          <div class="media-drop" data-drop-idx="${i}" ${i === 0 ? 'id="st-media-drop"' : ''}>
            <div class="media-progress" id="st-mp-${i}"></div>
            ${thumbs}
            <button type="button" class="media-drop-btn" data-pick-media="${i}">${OPS_SVG.img}<span>上传图片/视频</span></button>
            <input type="file" accept="image/*,video/*" multiple class="hidden" data-file-media="${i}">
          </div>
        </div>
      </div>`;
    }).join('');

    $('st-blocks').querySelectorAll('[data-st-ta]').forEach((ta) => {
      const idx = Number(ta.dataset.stTa);
      ta.addEventListener('input', (e) => {
        st.touched = true;
        st.blocks[idx].text = e.target.value;
        if (st.preflight && Array.isArray(st.preflight.hard_blockers) && st.blocks[idx].text.trim()) {
          st.preflight.hard_blockers = st.preflight.hard_blockers.filter((b) => {
            const msg = typeof b === 'string' ? b : (b.message || b.code || '');
            return !(msg.includes(`#${idx}`) && /空|empty/i.test(msg));
          });
        }
        const ringEl = $('st-ring-' + idx);
        if (ringEl) ringEl.innerHTML = renderCharRingHtml(charCountForSite(st.blocks[idx].text, st.site), charLimitForSite(st.site));
        renderStudioGuardBar();
        scheduleStudioPreflight();
      });
      ta.addEventListener('paste', (e) => {
        const items = e.clipboardData && e.clipboardData.items;
        if (!items) return;
        for (const it of items) {
          if (it.type && it.type.startsWith('image/')) {
            const f = it.getAsFile();
            if (f) { e.preventDefault(); uploadStudioFile(idx, f); }
          }
        }
      });
    });
    $('st-blocks').querySelectorAll('[data-rm-part]').forEach((b) => b.addEventListener('click', () => {
      st.blocks.splice(Number(b.dataset.rmPart), 1);
      renderStudio();
      scheduleStudioPreflight();
    }));
    $('st-blocks').querySelectorAll('[data-rm-media]').forEach((b) => b.addEventListener('click', () => {
      const [bi, mi] = b.dataset.rmMedia.split(':').map(Number);
      st.blocks[bi].media.splice(mi, 1);
      renderStudio();
      scheduleStudioPreflight();
    }));
    $('st-blocks').querySelectorAll('[data-pick-media]').forEach((b) => b.addEventListener('click', () => {
      const inp = $('st-blocks').querySelector(`[data-file-media="${b.dataset.pickMedia}"]`);
      if (inp) inp.click();
    }));
    $('st-blocks').querySelectorAll('[data-file-media]').forEach((inp) => inp.addEventListener('change', () => {
      const bi = Number(inp.dataset.fileMedia);
      Array.from(inp.files || []).forEach((f) => uploadStudioFile(bi, f));
      inp.value = '';
    }));
    $('st-blocks').querySelectorAll('[data-drop-idx]').forEach((dz) => {
      const bi = Number(dz.dataset.dropIdx);
      dz.addEventListener('dragover', (e) => { e.preventDefault(); dz.classList.add('is-dragover'); });
      dz.addEventListener('dragleave', () => dz.classList.remove('is-dragover'));
      dz.addEventListener('drop', (e) => {
        e.preventDefault(); dz.classList.remove('is-dragover');
        Array.from((e.dataTransfer && e.dataTransfer.files) || []).forEach((f) => uploadStudioFile(bi, f));
      });
    });

    // Self-reply block
    $('st-self-reply-card').classList.toggle('hidden', !st.replyEnabled);
    $('st-self-reply').value = st.replyText;
    $('st-reply-ring').innerHTML = renderCharRingHtml(charCountForSite(st.replyText, site), limit);
    mountPicker('st-reply-delay', DELAY_OPTIONS, String(st.replyEnabled ? st.replyDelayS : 0), (v) => {
      const n = Number(v);
      if (n <= 0) { st.replyEnabled = false; st.replyDelayS = 0; }
      else { st.replyEnabled = true; st.replyDelayS = n; }
      renderStudio();
      scheduleStudioPreflight();
    });

    renderStudioGuardBar();
  }

  function renderStudioGuardBar() {
    const st = S.studio;
    const site = String(st.site || '').toLowerCase();
    const rootText = String((st.blocks[0] && st.blocks[0].text) || '');
    const pills = [];

    const hasMainUrl = (site === 'x.com' || site === 'twitter.com') && /https?:\/\/\S+/i.test(rootText);
    if (hasMainUrl) {
      pills.push(`<div class="guard-pill">
        <span class="guard-pill-l">${OPS_SVG.alert}<span>检测到主帖含外部链接 · 建议移至溯源首评以防限流</span></span>
        <button type="button" class="btn btn-sm" id="btn-st-move-url">一键移至溯源首评</button>
      </div>`);
    }
    const engRule = /(100%\s*english|zero\s*chinese|idiomatic\s*us\s*english)/i.test(String(S.memory.rules_md || ''));
    if (engRule && /[\u4e00-\u9fff]/.test(rootText)) {
      pills.push(`<div class="guard-pill"><span class="guard-pill-l">${OPS_SVG.alert}<span>当前常驻规则要求纯英文表达</span></span></div>`);
    }
    if ((site === 'x.com' || site === 'twitter.com') && ((rootText.match(/#\w+/g) || []).length >= 2 || /\u{1F9F5}/u.test(rootText))) {
      pills.push(`<div class="guard-pill info"><span class="guard-pill-l">${OPS_SVG.alert}<span>主帖话题标签过多或含串推符号，建议精简</span></span></div>`);
    }
    const pf = st.preflight;
    if (pf) {
      (pf.hard_blockers || []).forEach((b) => {
        const msg = typeof b === 'string' ? b : (b.message || b.code || '发布阻断项');
        if (!st.touched && /正文与媒体不能同时为空|不能为空|empty/i.test(msg)) return;
        pills.push(`<div class="guard-pill err"><span class="guard-pill-l">${OPS_SVG.alert}<span>${esc(msg)}</span></span></div>`);
      });
      (pf.warnings || []).forEach((w) => {
        const msg = typeof w === 'string' ? w : (w.message || w.code || '');
        if (!msg || (hasMainUrl && /url|link|外链/i.test(msg))) return;
        const fixBtn = (w && w.auto_fix_action === 'move_url_to_delayed_self_reply')
          ? `<button type="button" class="btn btn-sm" id="btn-st-move-url-srv">一键移至溯源首评</button>` : '';
        pills.push(`<div class="guard-pill"><span class="guard-pill-l">${OPS_SVG.alert}<span>${esc(msg)}</span></span>${fixBtn}</div>`);
      });
    }
    $('st-guard-bar').innerHTML = pills.join('');
    ['btn-st-move-url', 'btn-st-move-url-srv'].forEach((id) => {
      if ($(id)) $(id).addEventListener('click', moveRootUrlsToSelfReply);
    });
  }

  function moveRootUrlsToSelfReply() {
    const st = S.studio;
    const rootText = String((st.blocks[0] && st.blocks[0].text) || '');
    const urls = rootText.match(/https?:\/\/\S+/gi) || [];
    if (!urls.length) return;
    st.blocks[0].text = rootText.replace(/\s*https?:\/\/\S+/gi, '').replace(/[ \t]{2,}/g, ' ').trim();
    st.replyEnabled = true;
    if (!st.replyDelayS || st.replyDelayS <= 0) st.replyDelayS = 60;
    const existing = st.replyText.trim();
    const toAppend = urls.filter((u) => !existing.includes(u)).join('\n');
    st.replyText = existing ? `${existing}\n${toAppend}` : `Source: ${toAppend}`;
    renderStudio();
    scheduleStudioPreflight();
    toast('已将外链移至 +60s 溯源首评');
  }

  async function uploadStudioFile(blockIdx, file) {
    if (!file) return;
    const prog = $('st-mp-' + blockIdx);
    if (prog) prog.style.width = '32%';
    try {
      const dims = await new Promise((resolve) => {
        if (!file.type.startsWith('image/')) { resolve({ width: 0, height: 0 }); return; }
        const img = new Image();
        const tmp = URL.createObjectURL(file);
        img.onload = () => { URL.revokeObjectURL(tmp); resolve({ width: img.naturalWidth, height: img.naturalHeight }); };
        img.onerror = () => { URL.revokeObjectURL(tmp); resolve({ width: 0, height: 0 }); };
        img.src = tmp;
      });
      const dataB64 = await new Promise((resolve, reject) => {
        const rd = new FileReader();
        rd.onload = () => resolve(String(rd.result || '').split(',')[1] || '');
        rd.onerror = () => reject(new Error('读取文件失败'));
        rd.readAsDataURL(file);
      });
      if (prog) prog.style.width = '72%';
      const res = await api('/api/v1/workspace/media', {
        method: 'POST',
        body: {
          filename: file.name || 'media.png',
          mime_type: file.type || 'image/png',
          data_b64: dataB64,
          profile: S.studio.profile,
          width: dims.width,
          height: dims.height,
        },
      });
      const asset = res.media || res;
      if (asset.media_id && file.type.startsWith('image/')) {
        S.studioMediaPreviews[asset.media_id] = `data:${file.type};base64,${dataB64}`;
      }
      S.studio.touched = true;
      const srvUrl = (asset.url || asset.preview_url || (asset.media_id ? `/api/v1/workspace/media/${asset.media_id}` : ''));
      S.studio.blocks[blockIdx].media.push({
        media_id: asset.media_id,
        url: String(srvUrl || '').startsWith('data:') ? (asset.media_id ? `/api/v1/workspace/media/${asset.media_id}` : '') : srvUrl,
        rel_path: asset.rel_path || '',
        filename: asset.filename || file.name,
        mime: asset.mime_type || file.type,
        width: asset.width || dims.width,
        height: asset.height || dims.height,
        sha256: asset.sha256 || '',
      });
      if (prog) prog.style.width = '100%';
      renderStudio();
      scheduleStudioPreflight();
    } catch (err) {
      if (prog) prog.style.width = '0%';
      toast(err.message || '上传失败');
    }
  }

  function sanitizeMediaForPayload(list) {
    const allow = ['media_id', 'url', 'rel_path', 'filename', 'mime', 'mime_type', 'width', 'height', 'duration_s', 'sha256', 'size_bytes'];
    return (Array.isArray(list) ? list : []).map((m) => {
      if (!m || typeof m !== 'object') return null;
      const out = {};
      allow.forEach((k) => {
        const v = m[k];
        if (v === undefined || v === null) return;
        if (typeof v === 'string' && v.trim().toLowerCase().startsWith('data:')) return;
        out[k] = v;
      });
      return out;
    }).filter(Boolean);
  }
  function buildStudioNodesPayload() {
    const st = S.studio;
    const nodes = st.blocks.map((b, i) => ({
      seq_index: i,
      node_kind: i === 0 ? 'root' : 'thread_part',
      reply_anchor: i === 0 ? 'none' : 'prev',
      delay_s: 0,
      content_text: b.text,
      media_paths: sanitizeMediaForPayload(b.media),
    }));
    if (st.replyEnabled && st.replyText.trim()) {
      nodes.push({
        seq_index: nodes.length,
        node_kind: 'delayed_self_reply',
        reply_anchor: 'root',
        delay_s: Number(st.replyDelayS || 60),
        content_text: st.replyText.trim(),
        media_paths: [],
      });
    }
    return nodes;
  }

  function scheduleStudioPreflight() {
    if (S.studio.preflightTimer) clearTimeout(S.studio.preflightTimer);
    S.studio.preflightTimer = setTimeout(async () => {
      if ($('modal-studio').classList.contains('hidden')) return;
      try {
        const res = await api('/api/v1/workspace/publish/preflight', {
          method: 'POST',
          body: {
            profile: S.studio.profile,
            site: S.studio.site,
            title: S.studio.title,
            nodes: buildStudioNodesPayload(),
            platform_settings: S.studio.subreddit ? { subreddit: S.studio.subreddit } : {},
            auto_split_outlinks: true,
          },
        });
        S.studio.preflight = res.report || res;
        renderStudioGuardBar();
      } catch (_e) {}
    }, 320);
  }

  async function submitStudio(mode) {
    const st = S.studio;
    st.touched = true;
    const nodes = buildStudioNodesPayload();
    if (!nodes[0] || !nodes[0].content_text.trim()) {
      renderStudioGuardBar();
      toast('请先填写主帖内容');
      return;
    }
    const tz = acctTzOf(st.profile, st.site);
    const payload = {
      profile: st.profile || (S.accounts[0] ? acctIdOf(S.accounts[0]) : ''),
      site: st.site,
      title: st.title || wordTrunc(nodes[0].content_text, 48),
      topics: st.tags ? st.tags.split(/[,，]/).map((x) => x.trim()).filter(Boolean) : [],
      platform_settings: st.subreddit ? { subreddit: st.subreddit } : {},
      mode,
      timezone_id: tz,
      auto_split_outlinks: true,
      nodes,
    };
    if (mode === 'schedule_at') {
      const val = $('st-sched-dt').value;
      if (!val) { toast('请选择发布时间'); return; }
      payload.scheduled_at = val;
    }
    try {
      let res = {};
      if (st.editGroupId) {
        const patchRes = await api(`/api/v1/workspace/publish/groups/${encodeURIComponent(st.editGroupId)}`, { method: 'PATCH', body: payload });
        if (mode === 'publish_now') {
          res = await api(`/api/v1/workspace/publish/groups/${encodeURIComponent(st.editGroupId)}/run`, { method: 'POST', body: { action: 'publish_now' } });
        } else if (mode === 'draft') {
          res = patchRes;
        } else {
          res = await api(`/api/v1/workspace/publish/groups/${encodeURIComponent(st.editGroupId)}/run`, { method: 'POST', body: { action: 'reschedule', mode } }).catch(() => patchRes);
        }
      } else {
        res = await api('/api/v1/workspace/publish/groups', { method: 'POST', body: payload });
      }
      closeModal('modal-studio');
      if (mode === 'publish_now') {
        const tid = res.task_id || (res.group && res.group.task_id) || (res.node && res.node.task_id);
        if (tid) await openStageForTask({ taskId: tid, label: '队列 · 发布中', live: true });
        toast('已交由云浏览器发布');
      } else if (mode === 'draft') {
        toast('已存为草稿');
      } else {
        toast(mode === 'next_slot' ? '已加入下一黄金空档' : '已排期');
      }
      if (S.space === 'queue') await loadQueueData();
      else loadQueueData();
    } catch (err) {
      toast(err.message || '保存失败');
    }
  }

  $('btn-st-add-part').addEventListener('click', () => { S.studio.blocks.push({ text: '', media: [] }); renderStudio(); });
  $('btn-st-toggle-reply').addEventListener('click', () => { S.studio.replyEnabled = !S.studio.replyEnabled; renderStudio(); });
  $('st-self-reply').addEventListener('input', (e) => {
    S.studio.replyText = e.target.value;
    $('st-reply-ring').innerHTML = renderCharRingHtml(charCountForSite(S.studio.replyText, S.studio.site), charLimitForSite(S.studio.site));
    scheduleStudioPreflight();
  });
  $('btn-st-custom-toggle').addEventListener('click', () => {
    S.studio.customSchedule = !S.studio.customSchedule;
    $('st-sched-panel').classList.toggle('hidden', !S.studio.customSchedule);
    $('btn-st-custom-toggle').setAttribute('aria-expanded', S.studio.customSchedule ? 'true' : 'false');
    $('btn-st-queue').textContent = S.studio.customSchedule ? '按所选时间排期' : '加入下一黄金空档';
  });
  $('st-sched-dt').addEventListener('input', (e) => { S.studio.scheduledAtIso = e.target.value; });
  $('btn-st-draft').addEventListener('click', () => submitStudio('draft'));
  $('btn-st-now').addEventListener('click', () => submitStudio('publish_now'));
  $('btn-st-queue').addEventListener('click', () => submitStudio(S.studio.customSchedule ? 'schedule_at' : 'next_slot'));

  // ===== Golden Slots Modal =====
  async function openSlotsModal() {
    const prof = S.queueAccountFilter || (S.accounts[0] ? acctIdOf(S.accounts[0]) : '');
    S.slotsDraft.profile = prof;
    S.slotsDraft.timezone_id = acctTzOf(prof);
    try {
      const res = await api('/api/v1/workspace/publish/slots' + (prof ? `?profile=${encodeURIComponent(prof)}` : ''));
      S.slotsDraft.rules = (res.rules || []).map((r) => ({ weekday: r.weekday, hour: r.hour, minute: r.minute, jitter_minutes: r.jitter_minutes || 12 }));
      if (res.timezone_id) S.slotsDraft.timezone_id = res.timezone_id;
    } catch (_e) { S.slotsDraft.rules = []; }
    if (!S.slotsDraft.rules.length) {
      S.slotsDraft.rules = [
        { weekday: 1, hour: 8, minute: 45, jitter_minutes: 12 },
        { weekday: 1, hour: 12, minute: 30, jitter_minutes: 12 },
        { weekday: 1, hour: 19, minute: 15, jitter_minutes: 12 },
      ];
    }
    renderSlotsModal();
    openModal('modal-slots');
  }
  function renderSlotsModal() {
    const aOpts = S.accounts.length ? S.accounts.map((a) => ({ value: acctIdOf(a), label: fmtHandle(a.label, acctIdOf(a)) })) : [{ value: '', label: '默认租户' }];
    mountPicker('slots-acct-picker', aOpts, S.slotsDraft.profile, (v) => { S.slotsDraft.profile = v; S.slotsDraft.timezone_id = acctTzOf(v); renderSlotsModal(); });
    mountPicker('slots-tz-picker', TZ_OPTIONS, S.slotsDraft.timezone_id, (v) => { S.slotsDraft.timezone_id = v; });
    const wdNames = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'];
    $('slots-list').innerHTML = S.slotsDraft.rules.map((r, i) => `<div class="slot-row-item">
      <div class="cp-wrap cp-compact" id="sl-wd-${i}"></div>
      <input type="time" class="input mono" style="height:30px;" data-sl-time="${i}" value="${String(r.hour).padStart(2, '0')}:${String(r.minute).padStart(2, '0')}">
      <input type="number" class="input num" style="height:30px;" min="0" max="30" data-sl-jit="${i}" value="${r.jitter_minutes || 12}" title="随机抖动（分）">
      <button type="button" class="icon-btn" style="width:26px;height:26px;" data-sl-rm="${i}" aria-label="删除">${OPS_SVG.close}</button>
    </div>`).join('');
    S.slotsDraft.rules.forEach((r, i) => {
      mountPicker(`sl-wd-${i}`, wdNames.map((l, wi) => ({ value: String(wi), label: l })), String(r.weekday), (v) => { S.slotsDraft.rules[i].weekday = Number(v); });
    });
    $('slots-list').querySelectorAll('[data-sl-time]').forEach((inp) => inp.addEventListener('input', () => {
      const [h, m] = inp.value.split(':').map(Number);
      const i = Number(inp.dataset.slTime);
      S.slotsDraft.rules[i].hour = Number.isFinite(h) ? h : 12;
      S.slotsDraft.rules[i].minute = Number.isFinite(m) ? m : 0;
    }));
    $('slots-list').querySelectorAll('[data-sl-jit]').forEach((inp) => inp.addEventListener('input', () => {
      S.slotsDraft.rules[Number(inp.dataset.slJit)].jitter_minutes = Number(inp.value || 0);
    }));
    $('slots-list').querySelectorAll('[data-sl-rm]').forEach((b) => b.addEventListener('click', () => {
      S.slotsDraft.rules.splice(Number(b.dataset.slRm), 1);
      renderSlotsModal();
    }));
  }
  $('btn-slots-add').addEventListener('click', () => { S.slotsDraft.rules.push({ weekday: 2, hour: 12, minute: 30, jitter_minutes: 12 }); renderSlotsModal(); });
  $('btn-slots-preset-us').addEventListener('click', () => {
    S.slotsDraft.timezone_id = 'America/New_York';
    S.slotsDraft.rules = [0, 1, 2, 3, 4].flatMap((wd) => [{ weekday: wd, hour: 12, minute: 30, jitter_minutes: 12 }, { weekday: wd, hour: 19, minute: 15, jitter_minutes: 12 }]);
    renderSlotsModal();
  });
  $('btn-slots-preset-cn').addEventListener('click', () => {
    S.slotsDraft.timezone_id = 'Asia/Shanghai';
    S.slotsDraft.rules = [0, 1, 2, 3, 4, 5, 6].flatMap((wd) => [{ weekday: wd, hour: 12, minute: 15, jitter_minutes: 10 }, { weekday: wd, hour: 18, minute: 30, jitter_minutes: 12 }, { weekday: wd, hour: 21, minute: 0, jitter_minutes: 10 }]);
    renderSlotsModal();
  });
  $('btn-slots-save').addEventListener('click', async () => {
    try {
      await api('/api/v1/workspace/publish/slots', {
        method: 'PUT',
        body: { profile: S.slotsDraft.profile, timezone_id: S.slotsDraft.timezone_id, rules: S.slotsDraft.rules },
      });
      closeModal('modal-slots');
      toast('黄金时段已保存');
      await loadQueueData();
    } catch (err) { toast(err.message); }
  });

  // ===== Space 2: 线索与战报 (Radar Inbox, Pulse SitReps, Telemetry) =====
  async function loadRadarData(forceTab) {
    const tab = forceTab || S.radarTab;
    const acctQ = S.radarAccountFilter ? `&account=${encodeURIComponent(S.radarAccountFilter)}` : '';
    if (tab === 'leads') {
      S.leadsLoading = true; S.leadsError = '';
      if (S.space === 'radar') renderRadarSpace();
      try {
        const res = await api(`/api/v1/workspace/leads?stage=all${acctQ}`);
        S.leads = res.leads || [];
        if (res.counts && typeof res.counts.pending === 'number') S.opsCounts.leads_pending = res.counts.pending;
        syncOpsCounts();
      } catch (err) { S.leadsError = err.message || '无法加载线索'; }
      finally { S.leadsLoading = false; if (S.space === 'radar') renderRadarSpace(); }
    } else if (tab === 'sitreps') {
      S.pulseRunsLoading = true; S.pulseRunsError = '';
      if (S.space === 'radar') renderRadarSpace();
      try {
        const res = await api(`/api/v1/workspace/pulses/runs${S.radarAccountFilter ? `?profile=${encodeURIComponent(S.radarAccountFilter)}` : ''}`);
        S.pulseRuns = res.runs || res.sitreps || [];
        if (res.counts && typeof res.counts.failed === 'number') S.opsCounts.pulses_failed = res.counts.failed;
        syncOpsCounts();
      } catch (err) { S.pulseRunsError = err.message || '无法加载巡航战报'; }
      finally { S.pulseRunsLoading = false; if (S.space === 'radar') renderRadarSpace(); }
    } else {
      S.telemetryLoading = true; S.telemetryError = '';
      if (S.space === 'radar') renderRadarSpace();
      try {
        const res = await api(`/api/v1/workspace/telemetry${S.radarAccountFilter ? `?profile=${encodeURIComponent(S.radarAccountFilter)}` : ''}`);
        S.telemetry = { kpis: res.kpis || res.summary || {}, posts: res.posts || res.rows || [] };
      } catch (err) { S.telemetryError = err.message || '无法加载数据回流'; }
      finally { S.telemetryLoading = false; if (S.space === 'radar') renderRadarSpace(); }
    }
  }

  function filteredLeads() {
    return S.leads.filter((l) => {
      const st = String(l.stage || l.status || 'captured').toLowerCase();
      if (S.leadStageFilter === 'pending') return isPendingLead(l);
      if (S.leadStageFilter === 'replied') return ['replied', 'mutual_or_engaged', 'dm_opened', 'won'].includes(st);
      if (S.leadStageFilter === 'snoozed') return st === 'snoozed';
      return st !== 'dismissed';
    });
  }

  function renderRadarLeadsHtml() {
    if (S.leadsLoading && !S.leads.length) return renderQueueSkeleton();
    const list = filteredLeads();
    const pendingCnt = S.leads.filter(isPendingLead).length;
    const filterBar = `<div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:10px;flex-wrap:wrap;">
      <div class="seg-group">
        <button type="button" class="seg-btn ${S.leadStageFilter === 'pending' ? 'active' : ''}" data-lf="pending">待处理 (${pendingCnt})</button>
        <button type="button" class="seg-btn ${S.leadStageFilter === 'replied' ? 'active' : ''}" data-lf="replied">已回复</button>
        <button type="button" class="seg-btn ${S.leadStageFilter === 'snoozed' ? 'active' : ''}" data-lf="snoozed">稍后</button>
        <button type="button" class="seg-btn ${S.leadStageFilter === 'all' ? 'active' : ''}" data-lf="all">全部</button>
      </div>
      <span class="ops-meta-note mono kb-hint">J/K 切换 · E 忽略 · H 稍后 · ⌘↩ 批准</span>
    </div>`;

    if (!list.length) {
      return filterBar + `<div class="space-empty"><p>待处理线索已清空。</p><button type="button" class="btn" id="radar-empty-wl">管理观察名单</button></div>`;
    }
    const selLead = list.find((l) => l.id === S.selectedLeadId) || (window.innerWidth > 650 ? list[0] : null);
    const rowsHtml = list.map((l) => {
      const sc = Number(l.intent_score || 0);
      const scCls = sc >= 85 ? 'hi' : (sc >= 65 ? 'mid' : '');
      const dotCls = sc >= 85 ? 'ok' : (sc >= 65 ? 'warn' : '');
      const active = selLead && selLead.id === l.id;
      const author = l.author_handle || l.author || l.handle || l.site || '线索';
      return `<button type="button" class="lead-row ${active ? 'is-selected' : ''}" data-lead-id="${l.id}">
        <span class="sdot ${dotCls}"></span>
        <div class="lead-main">
          <div class="lead-top"><span>${esc(author)}</span><span class="chip-micro">${esc(platformMetaOf(l.site).label)}</span></div>
          <div class="lead-snip">${esc(String(l.snippet || l.source_text || l.title || l.summary || '').replace(/\s+/g, ' '))}</div>
        </div>
        <div class="lead-meta">
          <span class="score-pill mono num ${scCls}">${sc}</span>
          <span class="mono" style="font-size:10.5px;color:var(--ink-3);">${esc(formatRelAge(l.updated_at || l.created_at))}</span>
        </div>
      </button>`;
    }).join('');

    let detailHtml = '';
    if (selLead) {
      const reasons = (() => {
        if (Array.isArray(selLead.score_reasons)) return selLead.score_reasons;
        try { return JSON.parse(selLead.score_reasons_json || '[]'); } catch (_e) { return []; }
      })();
      const replyDraft = String(selLead.reply_draft || selLead.draft_reply || '');
      const lim = charLimitForSite(selLead.site || 'x.com');
      const sc = Number(selLead.intent_score || 0);
      detailHtml = `<div class="radar-detail-card" id="radar-detail">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;">
          <div style="display:flex;align-items:center;gap:8px;">
            <button type="button" class="btn btn-quiet btn-sm radar-back-btn" id="btn-radar-back">${OPS_SVG.left}<span>返回</span></button>
            <strong style="font-size:14px;">${esc(selLead.author_handle || selLead.author || selLead.site)}</strong>
            <span class="chip-micro">${esc(platformMetaOf(selLead.site).label)}</span>
          </div>
          <span class="score-pill mono num ${sc >= 85 ? 'hi' : (sc >= 65 ? 'mid' : '')}">意图 ${sc}</span>
        </div>
        <div class="lead-orig-box">${esc(selLead.snippet || selLead.source_text || selLead.title || '')}</div>
        ${(selLead.source_url || selLead.url) ? `<a class="btn btn-quiet btn-sm" style="align-self:flex-start;" href="${esc(selLead.source_url || selLead.url)}" target="_blank" rel="noopener">${OPS_SVG.ext}<span>查看原帖</span></a>` : ''}
        ${reasons.length ? `<div class="lead-reasons">${reasons.map((r) => `<span class="chip-micro">${esc(humanizeScoreReason(r))}</span>`).join('')}</div>` : ''}
        <div>
          <div class="field-label-row">
            <label class="field-label" for="lead-reply-ed">狙击回复草稿</label>
            <div style="display:flex;align-items:center;gap:8px;">
              <button type="button" class="btn btn-quiet btn-sm" id="btn-lead-regen">${OPS_SVG.refresh}<span>重拟</span></button>
              <span id="lead-reply-ring">${renderCharRingHtml(charCountForSite(replyDraft, selLead.site || 'x.com'), lim)}</span>
            </div>
          </div>
          <textarea id="lead-reply-ed" class="lead-reply-ta" data-lead-site="${esc(selLead.site || 'x.com')}" placeholder="编写克制、有信息增量的专业回复…">${esc(replyDraft)}</textarea>
        </div>
        <div class="lead-detail-foot">
          <div class="lead-detail-acts">
            <button type="button" class="btn btn-quiet btn-sm" id="btn-lead-dismiss">忽略<span class="kb-hint"> (E)</span></button>
            <button type="button" class="btn btn-sm" id="btn-lead-snooze">稍后<span class="kb-hint"> (H)</span></button>
          </div>
          <div class="lead-detail-acts">
            <button type="button" class="btn btn-sm" id="btn-lead-queue">排队回复</button>
            <button type="button" class="btn btn-ink btn-sm" id="btn-lead-approve">批准回复</button>
          </div>
        </div>
      </div>`;
    }
    return filterBar + `<div class="radar-split ${S.selectedLeadId ? 'has-selection' : ''}" id="radar-inbox">
      <div class="radar-list-col"><div class="ops-list">${rowsHtml}</div></div>
      <div class="radar-detail-col">${detailHtml || '<div class="space-empty"><p>选择左侧线索审阅并回复。</p></div>'}</div>
    </div>`;
  }

  const RUN_STATUS_META = {
    ok: { label: '已完成', cls: 'ok' },
    done: { label: '已完成', cls: 'ok' },
    partial: { label: '部分完成', cls: 'warn' },
    running: { label: '运行中', cls: 'info' },
    idle_skip: { label: '无新内容跳过', cls: '' },
    failed: { label: '失败', cls: 'err' },
    blocked: { label: '自动暂停', cls: 'warn' },
    rate_limited: { label: '触发限流', cls: 'warn' },
    quota_capped: { label: '配额封顶', cls: 'warn' },
  };
  function renderRadarSitrepsHtml() {
    if (S.pulseRunsLoading && !S.pulseRuns.length) return renderQueueSkeleton();
    if (!S.pulseRuns.length) {
      return `<div class="space-empty"><p>尚未产生巡航战报记录。</p><button type="button" class="btn" id="sr-go-pulses">前往配置自动巡航</button></div>`;
    }
    const rows = S.pulseRuns.map((r) => {
      const m = S.pulses.find((p) => p.id === r.mission_id);
      const maxSteps = Number((m && (m.max_steps_per_pulse || m.max_steps)) || r.max_steps || 28);
      const steps = Number(r.steps || 0);
      const rawReason = String(r.failure_reason || '');
      const hitCap = (r.status === 'failed' && (/step|步数|limit/i.test(rawReason) || (maxSteps <= 15 && steps >= maxSteps)));
      const rmBase = RUN_STATUS_META[String(r.status || '').toLowerCase()] || { label: humanizeFailureReason(r.status) || '未知', cls: '' };
      const rm = Object.assign({}, rmBase);
      if (hitCap) rm.label = '步数耗尽';
      const dispReason = humanizeFailureReason(rawReason);
      const title = (m && m.goal) || `巡航 #${r.mission_id}`;
      return `<div class="sitrep-row">
        <div class="sitrep-top">
          <div class="sitrep-title-wrap">
            <span class="status-pill ${rm.cls}">${esc(rm.label)}</span>
            <span class="sitrep-title" title="${esc(title)}">${esc(title)}</span>
          </div>
          <span class="ops-meta-note mono num">${esc(acctLabelOf(r.profile))} · ${esc(formatRelAge(r.finished_at || r.started_at))}</span>
        </div>
        ${dispReason ? `<div class="sitrep-reason ${(r.status === 'blocked' || r.status === 'rate_limited' || r.status === 'partial' || r.status === 'quota_capped') ? 'warn' : ''}">${esc(dispReason)}</div>` : ''}
        <div class="sitrep-foot">
          <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;" class="mono num">
            <span>步数 ${steps}/${maxSteps}</span>
            <span>扫描 ${Number(r.posts_scanned || 0)}</span>
            <span>线索 ${Number(r.leads_captured || 0)}</span>
            ${r.billed_tokens ? `<span>${formatCompactNum(r.billed_tokens)} tok</span>` : ''}
          </div>
          <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
            ${(hitCap || maxSteps < 28) ? `<button type="button" class="btn btn-sm" data-bump-pulse="${r.mission_id}">调至 28 步</button>` : ''}
            <button type="button" class="btn btn-sm" data-run-pulse="${r.mission_id}">${OPS_SVG.play}<span>立即试跑一轮</span></button>
            ${r.task_id ? `<button type="button" class="btn btn-quiet btn-sm" data-watch-task="${r.task_id}" data-watch-lbl="巡航 #${r.mission_id}" data-watch-live="${r.status === 'running' ? '1' : '0'}">${r.status === 'running' ? '观看实况' : '回看画面'}</button>` : ''}
          </div>
        </div>
      </div>`;
    }).join('');
    return `<div class="ops-list" id="radar-sitreps">${rows}</div>`;
  }

  const LIVE_STATUS_META = {
    live: { l: '已存活', c: 'ok' },
    verified_live: { l: '已存活', c: 'ok' },
    published: { l: '已发布', c: 'ok' },
    submitted: { l: '待复检', c: 'info' },
    under_review: { l: '审核中', c: 'info' },
    shadow_limited: { l: '疑似限流', c: 'err' },
    deleted: { l: '已删除', c: 'err' },
    failed: { l: '异常', c: 'err' },
  };
  function renderRadarTelemetryHtml() {
    if (S.telemetryLoading && !(S.telemetry.posts || []).length) return renderQueueSkeleton();
    const k = S.telemetry.kpis || {};
    const posts = S.telemetry.posts || [];
    const pub7d = k.published_7d ?? k.posts_7d ?? posts.length;
    const survival = (k.survival_rate !== undefined && k.survival_rate !== null)
      ? `${Math.round(Number(k.survival_rate) * (Number(k.survival_rate) <= 1 ? 100 : 1))}%`
      : '—';
    const views = formatCompactNum(k.total_views ?? k.views_total ?? posts.reduce((s, p) => s + Number(p.views_count || p.views || 0), 0));
    const winners = k.winner_count ?? posts.filter((p) => p.winner_flag).length;
    const bookmarks = formatCompactNum(k.total_bookmarks ?? posts.reduce((s, p) => s + Number(p.bookmarks_count || p.bookmarks || 0), 0));
    const kpiHtml = `<div class="kpi-strip" id="kpi-strip">
      <div class="kpi-card"><div class="kpi-lbl">7日发布</div><div class="kpi-val mono num">${esc(String(pub7d))}</div><div class="kpi-sub">近 7 天主帖</div></div>
      <div class="kpi-card"><div class="kpi-lbl">存活率</div><div class="kpi-val mono num">${esc(survival)}</div><div class="kpi-sub">T+2h / T+24h 验活</div></div>
      <div class="kpi-card"><div class="kpi-lbl">累计浏览</div><div class="kpi-val mono num">${esc(views)}</div><div class="kpi-sub">已回采口径</div></div>
      <div class="kpi-card"><div class="kpi-lbl">收藏 / 高表现</div><div class="kpi-val mono num">${esc(bookmarks)} · ${esc(String(winners))}</div><div class="kpi-sub">高表现可一键裂变</div></div>
    </div>`;
    if (!posts.length) {
      return kpiHtml + `<div class="space-empty"><p>发布内容后，系统将在 T+2h 与 T+24h 自动回采存活状态与互动数据。</p></div>`;
    }
    const rows = posts.map((p) => {
      const ls = String(p.live_status || 'submitted').toLowerCase();
      const lsMeta = LIVE_STATUS_META[ls] || { l: '待核验', c: '' };
      const stageLbl = p.verify_stage || 'T+0';
      const titleFull = String(p.content_preview || p.text || p.summary || p.target_url || '已发布内容');
      return `<div class="tel-row">
        <div class="tel-top">
          <div style="display:flex;align-items:center;gap:8px;min-width:0;flex:1;">
            <span class="status-pill ${lsMeta.c}">${esc(lsMeta.l)}</span>
            <span class="tel-title" title="${esc(titleFull)}">${esc(titleFull)}</span>
          </div>
          ${p.winner_flag ? `<span class="winner-pill">${OPS_SVG.spark}<span>高表现</span></span>` : ''}
        </div>
        <div class="tel-foot">
          <div class="tel-metrics mono num">
            <span class="chip-micro">${esc(acctLabelOf(p.profile))} · ${esc(stageLbl)}</span>
            <span>浏览 ${formatCompactNum(p.views_count || p.views || 0)}</span>
            <span>点赞 ${formatCompactNum(p.likes_count || p.likes || 0)}</span>
            <span>收藏 ${formatCompactNum(p.bookmarks_count || p.bookmarks || 0)}</span>
            <span>回复 ${formatCompactNum(p.replies_count || p.replies || 0)}</span>
          </div>
          <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
            ${p.winner_flag ? `<button type="button" class="btn btn-ink btn-sm" data-tel-remake="${p.id}">按此钩子裂变</button>` : ''}
            <button type="button" class="btn btn-sm" data-tel-verify="${p.id}">立即验活</button>
            ${p.target_url ? `<a class="icon-btn" href="${esc(p.target_url)}" target="_blank" rel="noopener" aria-label="打开原帖">${OPS_SVG.ext}</a>` : ''}
          </div>
        </div>
      </div>`;
    }).join('');
    return kpiHtml + `<div class="ops-list" id="radar-telemetry">${rows}</div>`;
  }

  function renderRadarSpace() {
    const sv = $('space-view');
    const pendingCnt = S.leads.filter(isPendingLead).length;
    const failCnt = S.pulseRuns.filter((r) => r.status === 'failed' || r.status === 'blocked').length;
    const errMsg = S.radarTab === 'leads' ? S.leadsError : (S.radarTab === 'sitreps' ? S.pulseRunsError : S.telemetryError);
    const errBar = errMsg ? `<div class="ops-err-bar"><span>${esc(errMsg)}</span><button type="button" class="btn btn-sm" id="btn-radar-retry">重试</button></div>` : '';
    const body = S.radarTab === 'sitreps' ? renderRadarSitrepsHtml()
      : (S.radarTab === 'telemetry' ? renderRadarTelemetryHtml() : renderRadarLeadsHtml());

    sv.innerHTML = `<div class="space-inner ops-wide">
      <div class="space-hdr">
        <h2>线索与战报</h2>
        <button type="button" class="btn btn-sm" id="btn-open-watchlists">观察名单</button>
      </div>
      <div class="ops-subbar">
        <div class="ops-subbar-l">
          <div class="seg-group" id="radar-seg">
            <button type="button" class="seg-btn ${S.radarTab === 'leads' ? 'active' : ''}" data-rtab="leads">线索收件箱${pendingCnt ? ` (${pendingCnt})` : ''}</button>
            <button type="button" class="seg-btn ${S.radarTab === 'sitreps' ? 'active' : ''}" data-rtab="sitreps">巡航战报${failCnt ? ` (${failCnt})` : ''}</button>
            <button type="button" class="seg-btn ${S.radarTab === 'telemetry' ? 'active' : ''}" data-rtab="telemetry">已发帖数据</button>
          </div>
          ${S.accounts.length >= 2 ? '<div class="cp-wrap cp-compact" id="radar-acct-filter"></div>' : ''}
        </div>
      </div>
      ${errBar}
      ${body}
    </div>`;

    if (S.accounts.length >= 2) {
      const opts = [{ value: '', label: '全部账号' }].concat(S.accounts.map((a) => ({ value: acctIdOf(a), label: fmtHandle(a.label, acctIdOf(a)) })));
      mountPicker('radar-acct-filter', opts, S.radarAccountFilter, (v) => { S.radarAccountFilter = v; loadRadarData(); });
    }
    sv.querySelectorAll('[data-rtab]').forEach((b) => b.addEventListener('click', () => {
      S.radarTab = b.dataset.rtab;
      S.selectedLeadId = null;
      loadRadarData(S.radarTab);
    }));
    if ($('btn-radar-retry')) $('btn-radar-retry').addEventListener('click', () => loadRadarData());
    if ($('btn-open-watchlists')) $('btn-open-watchlists').addEventListener('click', openWatchlistsModal);
    if ($('radar-empty-wl')) $('radar-empty-wl').addEventListener('click', openWatchlistsModal);
    if ($('sr-go-pulses')) $('sr-go-pulses').addEventListener('click', () => switchSpace('autopilot'));

    sv.querySelectorAll('[data-lf]').forEach((b) => b.addEventListener('click', () => {
      S.leadStageFilter = b.dataset.lf;
      S.selectedLeadId = null;
      renderRadarSpace();
    }));
    sv.querySelectorAll('[data-lead-id]').forEach((b) => b.addEventListener('click', () => {
      S.selectedLeadId = Number(b.dataset.leadId);
      renderRadarSpace();
    }));
    if ($('btn-radar-back')) $('btn-radar-back').addEventListener('click', () => { S.selectedLeadId = null; renderRadarSpace(); });
    if ($('lead-reply-ed')) $('lead-reply-ed').addEventListener('input', (e) => {
      const site = e.target.dataset.leadSite || 'x.com';
      const ring = $('lead-reply-ring');
      if (ring) ring.innerHTML = renderCharRingHtml(charCountForSite(e.target.value, site), charLimitForSite(site));
      const l = S.leads.find((x) => x.id === (S.selectedLeadId || (filteredLeads()[0] && filteredLeads()[0].id)));
      if (l) l.reply_draft = e.target.value;
    });
    const actOnCurrentLead = async (action, extra = {}) => {
      const list = filteredLeads();
      const lead = list.find((x) => x.id === S.selectedLeadId) || list[0];
      if (!lead) return;
      const prevStage = lead.stage;
      const replyText = $('lead-reply-ed') ? $('lead-reply-ed').value : (lead.reply_draft || '');
      try {
        const res = await api(`/api/v1/workspace/leads/${lead.id}/action`, {
          method: 'POST',
          body: Object.assign({ action, reply_text: replyText, account: S.radarAccountFilter || lead.profile || '' }, extra),
        });
        if (res.lead) {
          const idx = S.leads.findIndex((x) => x.id === lead.id);
          if (idx >= 0) S.leads[idx] = res.lead;
        }
        if (action === 'approve_reply' && extra.mode !== 'queue' && res.task_id) {
          await openStageForTask({ taskId: res.task_id, label: `线索 #${lead.id} · 狙击回复`, live: true });
        }
        if (action === 'dismiss') {
          const nextList = filteredLeads();
          S.selectedLeadId = nextList[0] ? nextList[0].id : null;
          toastWithUndo('已忽略线索', async () => {
            try {
              await api(`/api/v1/workspace/leads/${lead.id}/action`, { method: 'POST', body: { action: 'restore', stage: prevStage } });
              await loadRadarData('leads');
            } catch (_e) {}
          });
        } else if (action === 'snooze') {
          toast('已延后 4 小时');
        } else if (action === 'approve_reply') {
          toast(extra.mode === 'queue' ? '已加入回复队列' : '已由云浏览器执行回复');
        } else if (action === 'regenerate_draft') {
          toast('已重新生成回复草稿');
        }
        syncOpsCounts();
        renderRadarSpace();
      } catch (err) { toast(err.message); }
    };
    if ($('btn-lead-approve')) $('btn-lead-approve').addEventListener('click', () => actOnCurrentLead('approve_reply', { mode: 'now' }));
    if ($('btn-lead-queue')) $('btn-lead-queue').addEventListener('click', () => actOnCurrentLead('approve_reply', { mode: 'queue' }));
    if ($('btn-lead-snooze')) $('btn-lead-snooze').addEventListener('click', () => actOnCurrentLead('snooze', { snooze_hours: 4 }));
    if ($('btn-lead-dismiss')) $('btn-lead-dismiss').addEventListener('click', () => actOnCurrentLead('dismiss'));
    if ($('btn-lead-regen')) $('btn-lead-regen').addEventListener('click', () => actOnCurrentLead('regenerate_draft'));

    sv.querySelectorAll('[data-bump-pulse]').forEach((b) => b.addEventListener('click', async () => {
      try {
        const res = await api('/api/v1/workspace/pulses', { method: 'POST', body: { action: 'update', id: Number(b.dataset.bumpPulse), max_steps_per_pulse: 28 } });
        S.pulses = res.pulses || S.pulses;
        toast('已将单轮上限调至 28 步');
        await loadRadarData('sitreps');
      } catch (err) { toast(err.message); }
    }));
    sv.querySelectorAll('[data-run-pulse]').forEach((b) => b.addEventListener('click', async () => {
      await runPulseNow(Number(b.dataset.runPulse));
    }));
    sv.querySelectorAll('[data-watch-task]').forEach((b) => b.addEventListener('click', () => {
      openStageForTask({ taskId: Number(b.dataset.watchTask), label: b.dataset.watchLbl || '巡航回看', live: b.dataset.watchLive === '1' });
    }));
    sv.querySelectorAll('[data-tel-verify]').forEach((b) => b.addEventListener('click', async () => {
      try {
        await api(`/api/v1/workspace/telemetry/${Number(b.dataset.telVerify)}/verify`, { method: 'POST', body: {} });
        toast('已触发验活');
        await loadRadarData('telemetry');
      } catch (err) { toast(err.message); }
    }));
    sv.querySelectorAll('[data-tel-remake]').forEach((b) => b.addEventListener('click', async () => {
      try {
        const res = await api(`/api/v1/workspace/telemetry/${Number(b.dataset.telRemake)}/remake`, { method: 'POST', body: {} });
        openStudio({ prefillText: res.draft_text || (res.draft_posts && res.draft_posts[0]) || '', prefillReply: res.self_reply_hint || '' });
        toast('已按高表现钩子生成裂变草稿');
      } catch (err) { toast(err.message); }
    }));
  }

  async function runPulseNow(pulseId) {
    try {
      const res = await api(`/api/v1/workspace/pulses/${pulseId}/run`, { method: 'POST', body: {} });
      if (res.task_id) await openStageForTask({ taskId: res.task_id, label: `巡航 #${pulseId} · 实时监控`, live: true });
      toast('已启动单轮试跑');
      if (S.space === 'radar' && S.radarTab === 'sitreps') loadRadarData('sitreps');
    } catch (err) { toast(err.message); }
  }

  // ===== Watchlists Modal =====
  async function openWatchlistsModal() {
    try {
      const res = await api('/api/v1/workspace/watchlists');
      S.watchlists = res.watchlists || [];
    } catch (_e) {}
    renderWatchlistsModal();
    openModal('modal-watchlists');
  }
  function renderWatchlistsModal() {
    const pItems = (S.platforms.length ? S.platforms : [{ site: 'x.com', label: 'X' }]).map((p) => ({ value: p.site, label: p.label }));
    mountPicker('wl-site-picker', pItems, S.wlSite, (v) => { S.wlSite = v; });
    mountPicker('wl-tier-picker', WL_TIERS, S.wlTier, (v) => { S.wlTier = v; });
    $('wl-list').innerHTML = S.watchlists.length
      ? S.watchlists.map((w) => `<div class="wl-row">
          <div style="min-width:0;flex:1;">
            <div style="font-size:13px;font-weight:500;">${esc(w.label || w.target_url)}</div>
            <div style="font-size:11.5px;color:var(--ink-3);">${esc(platformMetaOf(w.site).label)} · ${esc(wlTierLabel(w.tier))}</div>
          </div>
          <button type="button" class="btn btn-quiet btn-sm" data-wl-del="${w.id}">移除</button>
        </div>`).join('')
      : '<div class="ops-meta-note" style="padding:8px 0;">暂无观察名单，可在下方添加。</div>';
    $('wl-list').querySelectorAll('[data-wl-del]').forEach((b) => b.addEventListener('click', async () => {
      try {
        const res = await api('/api/v1/workspace/watchlists', { method: 'POST', body: { action: 'delete', id: Number(b.dataset.wlDel) } });
        S.watchlists = res.watchlists || S.watchlists.filter((x) => x.id !== Number(b.dataset.wlDel));
        renderWatchlistsModal();
      } catch (err) { toast(err.message); }
    }));
  }
  $('form-watchlist').addEventListener('submit', async (e) => {
    e.preventDefault();
    try {
      const res = await api('/api/v1/workspace/watchlists', {
        method: 'POST',
        body: {
          action: 'create',
          site: S.wlSite,
          tier: S.wlTier,
          label: $('wl-label').value.trim(),
          target_url: $('wl-url').value.trim(),
          handles: $('wl-handles').value.split(/[,，]/).map((x) => x.trim()).filter(Boolean),
          keywords: $('wl-keywords').value.split(/[,，]/).map((x) => x.trim()).filter(Boolean),
        },
      });
      S.watchlists = res.watchlists || S.watchlists;
      $('wl-label').value = ''; $('wl-url').value = ''; $('wl-handles').value = ''; $('wl-keywords').value = '';
      renderWatchlistsModal();
      toast('已添加观察名单');
    } catch (err) { toast(err.message); }
  });

  // ===== Space 3: 账号与巡航 (Accounts & Autopilot Cockpit) =====
  function renderAccountsCockpitSpace() {
    const sv = $('space-view');
    const cookieExpCnt = S.accounts.filter(isCookieExpiring).length;
    const cards = S.accounts.map((a) => {
      const aid = acctIdOf(a);
      const osLbl = (a.os_fingerprint || 'macos').toLowerCase() === 'windows' ? 'Windows' : 'macOS';
      const dotCls = a.health === 'ready' ? 'ok' : (a.health === 'attention' ? 'warn' : '');
      const risk = isAccountAtRisk(a);
      const riskMsg = risk ? egressRiskMsg(a) : '独立代理 · 时区已对齐';
      const tz = a.timezone_id || defaultTzForSite(a.site);
      const qPostUsed = Number((a.daily_quota && a.daily_quota.post_used) ?? a.daily_post_used ?? 0);
      const qPostLim = Number((a.daily_quota && a.daily_quota.post_limit) ?? a.daily_post_limit ?? 1);
      const qRepUsed = Number((a.daily_quota && a.daily_quota.reply_used) ?? a.daily_reply_used ?? 0);
      const qRepLim = Number((a.daily_quota && a.daily_quota.reply_limit) ?? a.daily_reply_limit ?? 5);
      const totLim = Math.max(1, qPostLim + qRepLim);
      const totPct = Math.min(100, Math.round(((qPostUsed + qRepUsed) / totLim) * 100));
      const fillCls = totPct >= 100 ? 'err' : (totPct >= 80 ? 'warn' : '');
      const ttlH = a.cookie_remaining_h;
      let ttlHtml = '';
      if (typeof ttlH === 'number') {
        if (ttlH <= 0) ttlHtml = '<span class="chip-micro err">登录态已过期</span>';
        else if (ttlH <= 36) ttlHtml = `<span class="chip-micro warn mono num">Cookie ${Math.round(ttlH)}h · 建议续期</span>`;
        else ttlHtml = `<span class="chip-micro mono num">Cookie ${Math.round(ttlH / 24)}d</span>`;
      }
      const normTier = normalizeWarmupTier(a.warmup_tier);
      const tierLbl = normTier === 'trusted' ? '稳态老号' : (normTier === 'warming' ? '成长期' : '破冰期');
      return `<article class="id-card">
        <div class="id-card-top">
          <div class="monogram">${esc(monogramText(a.label, a.site))}</div>
          <div style="min-width:0;flex:1;">
            <div class="id-name">${esc(a.label || aid)}</div>
            <div class="id-meta"><span class="sdot ${dotCls}"></span><span>${esc(a.health_label || (a.health === 'ready' ? '已就绪' : '待验证'))}</span></div>
          </div>
          <button type="button" class="btn btn-sm" data-open-acct="${esc(aid)}" data-site="${esc(a.site)}">打开云浏览器</button>
        </div>
        <div class="id-badges">
          <span class="chip-meta">${esc(platformMetaOf(a.site).label)}</span>
          <span class="chip-meta">${esc(osLbl)}</span>
          <span class="chip-meta mono">${esc(tz)}</span>
          <span class="chip-meta">${esc(tierLbl)}</span>
          ${ttlHtml}
        </div>
        <div class="acct-risk-bar ${risk ? '' : 'ok'}">
          <span class="acct-risk-bar-l">${risk ? OPS_SVG.alert : OPS_SVG.shieldOk}<span>${esc(riskMsg)}</span></span>
          <button type="button" class="btn btn-quiet btn-sm" style="height:22px;padding:0 6px;color:inherit;" data-cfg-acct="${esc(aid)}">配置</button>
        </div>
        <div class="quota-wrap">
          <div class="quota-lbl-row"><span>今日配额</span><span class="mono num">发帖 ${qPostUsed}/${qPostLim} · 回复 ${qRepUsed}/${qRepLim}</span></div>
          <div class="quota-bar"><div class="quota-fill ${fillCls}" style="width:${totPct}%;"></div></div>
        </div>
        <div class="id-card-foot">
          <div style="display:flex;align-items:center;gap:6px;">
            <button type="button" class="btn btn-sm" data-cfg-acct="${esc(aid)}">环境与配额</button>
            <button type="button" class="btn btn-quiet btn-sm" data-open-checkin="1">扫码保活</button>
          </div>
          <button type="button" class="btn btn-sm btn-danger-quiet" data-del-acct="${esc(aid)}">移除</button>
        </div>
      </article>`;
    }).join('');

    const pulseRows = S.pulses.map((p) => {
      const active = p.status === 'active';
      const maxS = Number(p.max_steps_per_pulse || p.max_steps || 28);
      const cf = Number(p.consecutive_failures || 0);
      const lastErr = humanizeFailureReason(p.last_error || (p.last_run && p.last_run.failure_reason) || '');
      const lastSt = String(p.last_status || (p.last_run && p.last_run.status) || '').toLowerCase();
      return `<div class="pulse-row">
        <div class="pulse-main">
          <div class="pulse-goal-row">
            <span class="pulse-goal-txt" title="${esc(p.goal)}">${esc(p.goal)}</span>
            ${cf >= 5 ? '<span class="chip-micro err">连败已自动暂停</span>' : (cf >= 3 ? `<span class="chip-micro warn">退避中 (${cf})</span>` : '')}
            ${(lastSt === 'done' || lastSt === 'ok') ? '<span class="chip-micro ok">上次成功</span>' : (lastSt === 'failed' ? '<span class="chip-micro err">上次失败</span>' : (lastSt === 'partial' ? '<span class="chip-micro warn">部分完成</span>' : ''))}
          </div>
          <div class="pulse-sub">
            <span class="chip-meta">${esc(acctLabelOf(p.profile))} · ${esc(platformMetaOf(p.site).label)}</span>
            <span class="mono">${esc(p.window_label || '')} ${esc(p.timezone_id || '')}</span>
            <span class="mono num">每 ${p.interval_min || 30}m · 上限 ${maxS} 步</span>
          </div>
          ${lastErr ? `<div style="font-size:11.5px;color:var(--warn);margin-top:4px;">${esc(lastErr)}</div>` : ''}
        </div>
        <div class="pulse-row-acts">
          ${maxS < 28 ? `<button type="button" class="btn btn-sm" data-acct-bump-pulse="${p.id}">调至 28 步</button>` : ''}
          <button type="button" class="btn btn-sm" data-pulse-run="${p.id}">${OPS_SVG.play}<span>立即试跑</span></button>
          <button type="button" class="btn btn-quiet btn-sm" data-pulse-edit="${p.id}">编辑</button>
          <button type="button" class="ios-switch" role="switch" aria-checked="${active ? 'true' : 'false'}" aria-label="切换巡航开关" data-pulse-id="${p.id}" data-pulse-next="${active ? 'pause' : 'resume'}"></button>
          <button type="button" class="icon-btn" data-pulse-del="${p.id}" title="停止" aria-label="停止">${OPS_SVG.close}</button>
        </div>
      </div>`;
    }).join('');

    sv.innerHTML = `<div class="space-inner ops-wide">
      <div class="space-hdr">
        <h2>账号与巡航</h2>
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
          <button type="button" class="btn btn-sm" id="btn-checkin-batch" title="临期或已过期账号数">${OPS_SVG.qr}<span>早间连扫保活</span>${cookieExpCnt ? `<span class="badge-warn-cnt mono num">${cookieExpCnt}</span>` : ''}</button>
          <button type="button" class="btn btn-ink btn-sm" id="sp-btn-connect">${OPS_SVG.plus}<span>连接新账号</span></button>
        </div>
      </div>

      <section id="sec-accounts">
        ${cards ? `<div class="space-cards">${cards}</div>` : `<div class="space-empty"><p>尚未连接任何托管账号，登录后会话将加密持久化保存。</p><button type="button" class="btn" id="sp-btn-connect-empty">连接第一个账号</button></div>`}
      </section>

      <section id="sec-pulses">
        <div class="sec-heading-row">
          <h3>7×24 自动巡航</h3>
          <button type="button" class="btn btn-sm" id="sp-btn-pulse">${OPS_SVG.plus}<span>新建巡航</span></button>
        </div>
        ${pulseRows ? `<div class="ops-list">${pulseRows}</div>` : `<div class="space-empty"><p>还没有定时巡航任务。</p><button type="button" class="btn" id="sp-btn-pulse-empty">创建定时巡航</button></div>`}
      </section>
    </div>`;

    if ($('sp-btn-connect')) $('sp-btn-connect').addEventListener('click', () => openModal('modal-account'));
    if ($('sp-btn-connect-empty')) $('sp-btn-connect-empty').addEventListener('click', () => openModal('modal-account'));
    if ($('btn-checkin-batch')) $('btn-checkin-batch').addEventListener('click', openCheckinModal);
    sv.querySelectorAll('[data-open-checkin]').forEach((b) => b.addEventListener('click', openCheckinModal));
    if ($('sp-btn-pulse')) $('sp-btn-pulse').addEventListener('click', () => openPulseModal(null));
    if ($('sp-btn-pulse-empty')) $('sp-btn-pulse-empty').addEventListener('click', () => openPulseModal(null));

    sv.querySelectorAll('[data-open-acct]').forEach((b) => b.addEventListener('click', async () => {
      try {
        const res = await api('/api/v1/workspace/stage/open', { method: 'POST', body: { account_id: b.dataset.openAcct, site: b.dataset.site } });
        S.stage = res.stage; S.stageContextLabel = `${acctLabelOf(b.dataset.openAcct)} · 云浏览器`; S.stageTaskId = null;
        S.splitOpen = true; S.replayIdx = null; S.frameSeq = 0;
        syncStageContextChip(); syncLayout();
      } catch (err) { toast(err.message); }
    }));
    sv.querySelectorAll('[data-cfg-acct]').forEach((b) => b.addEventListener('click', () => openAcctEnvModal(b.dataset.cfgAcct)));
    sv.querySelectorAll('[data-del-acct]').forEach((b) => b.addEventListener('click', async () => {
      try {
        const res = await api('/api/v1/workspace/accounts/delete', { method: 'POST', body: { account_id: b.dataset.delAcct } });
        S.accounts = res.accounts || [];
        if (S.selectedAccount === b.dataset.delAcct) S.selectedAccount = '';
        refreshScopePicker(); renderRail(); syncOpsCounts(); renderAccountsCockpitSpace();
        toast('已移除账号');
      } catch (err) { toast(err.message); }
    }));
    sv.querySelectorAll('[data-acct-bump-pulse]').forEach((b) => b.addEventListener('click', async () => {
      try {
        const res = await api('/api/v1/workspace/pulses', { method: 'POST', body: { action: 'update', id: Number(b.dataset.acctBumpPulse), max_steps_per_pulse: 28 } });
        S.pulses = res.pulses || S.pulses;
        renderAccountsCockpitSpace();
        toast('已将单轮上限调至 28 步');
      } catch (err) { toast(err.message); }
    }));
    sv.querySelectorAll('[data-pulse-run]').forEach((b) => b.addEventListener('click', () => runPulseNow(Number(b.dataset.pulseRun))));
    sv.querySelectorAll('[data-pulse-edit]').forEach((b) => b.addEventListener('click', () => {
      const p = S.pulses.find((x) => x.id === Number(b.dataset.pulseEdit));
      if (p) openPulseModal(p);
    }));
    sv.querySelectorAll('[data-pulse-id]').forEach((sw) => sw.addEventListener('click', async () => {
      try {
        const res = await api('/api/v1/workspace/pulses', { method: 'POST', body: { action: sw.dataset.pulseNext, id: Number(sw.dataset.pulseId) } });
        S.pulses = res.pulses || [];
        renderRail(); syncOpsCounts(); renderAccountsCockpitSpace();
      } catch (err) { toast(err.message); }
    }));
    sv.querySelectorAll('[data-pulse-del]').forEach((btn) => btn.addEventListener('click', async () => {
      try {
        const res = await api('/api/v1/workspace/pulses', { method: 'POST', body: { action: 'stop', id: Number(btn.dataset.pulseDel) } });
        S.pulses = res.pulses || [];
        renderRail(); syncOpsCounts(); renderAccountsCockpitSpace();
        toast('已停止巡航');
      } catch (err) { toast(err.message); }
    }));
  }

  function openAcctEnvModal(profile) {
    const a = S.accounts.find((x) => acctIdOf(x) === profile);
    if (!a) return;
    S.envEditProfile = profile;
    S.envEditTz = a.timezone_id || defaultTzForSite(a.site);
    S.envEditTier = normalizeWarmupTier(a.warmup_tier);
    S.envEditPubMode = a.publisher_mode || 'browser';
    $('env-label').value = a.label || '';
    $('acct-proxy-in').value = '';
    $('env-proxy-masked').textContent = a.proxy_masked ? `当前：${a.proxy_masked}` : '当前：未绑定独立代理（直连出口）';
    $('env-post-limit').value = String(a.daily_post_limit ?? (a.daily_quota ? a.daily_quota.post_limit : 1));
    $('env-reply-limit').value = String(a.daily_reply_limit ?? (a.daily_quota ? a.daily_quota.reply_limit : 5));
    $('env-device-label').value = a.device_label || '';
    const risk = isAccountAtRisk(a);
    $('env-risk-note').innerHTML = risk
      ? `<div class="acct-risk-bar"><span class="acct-risk-bar-l">${OPS_SVG.alert}<span>${esc(egressRiskMsg(a))}</span></span></div>`
      : '';
    mountPicker('acct-tz-picker', TZ_OPTIONS, S.envEditTz, (v) => { S.envEditTz = v; });
    mountPicker('acct-pubmode-picker', [
      { value: 'browser', label: '云浏览器执行（推荐）' },
      { value: 'direct_api', label: '官方 API 直连' },
    ], S.envEditPubMode, (v) => { S.envEditPubMode = v; });
    document.querySelectorAll('#acct-tier-seg [data-tier]').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.tier === S.envEditTier);
    });
    openModal('modal-acct-env');
  }
  document.querySelectorAll('#acct-tier-seg [data-tier]').forEach((btn) => btn.addEventListener('click', () => {
    S.envEditTier = btn.dataset.tier;
    document.querySelectorAll('#acct-tier-seg [data-tier]').forEach((x) => x.classList.toggle('active', x === btn));
  }));
  $('form-acct-env').addEventListener('submit', async (e) => {
    e.preventDefault();
    const body = {
      label: $('env-label').value.trim(),
      timezone_id: S.envEditTz,
      warmup_tier: S.envEditTier,
      publisher_mode: S.envEditPubMode,
      daily_post_limit: Number($('env-post-limit').value || 1),
      daily_reply_limit: Number($('env-reply-limit').value || 5),
      device_label: $('env-device-label').value.trim(),
    };
    const px = $('acct-proxy-in').value.trim();
    if (px) body.proxy = px;
    try {
      const res = await api(`/api/v1/workspace/accounts/${encodeURIComponent(S.envEditProfile)}/config`, { method: 'POST', body });
      if (Array.isArray(res.accounts)) S.accounts = res.accounts;
      closeModal('modal-acct-env');
      syncOpsCounts(); refreshScopePicker(); renderRail();
      if (S.space === 'accounts') renderAccountsCockpitSpace();
      toast('账号环境与配额已更新');
    } catch (err) { toast(err.message); }
  });

  // ===== Morning Batch Checkin Hub =====
  async function openCheckinModal() {
    $('checkin-created').classList.add('hidden');
    $('checkin-created').innerHTML = '';
    if ($('btn-checkin-issue')) $('btn-checkin-issue').textContent = '签发批量连扫链接';
    $('checkin-summary').innerHTML = '<div class="ops-meta-note">正在汇总待续期账号…</div>';
    openModal('modal-checkin');
    try {
      const res = await api('/api/v1/workspace/checkin/batch');
      S.checkinData = res;
      const items = res.accounts || res.pending || S.accounts.filter((a) => isCookieExpiring(a));
      S.checkinSelected = new Set(items.map((x) => x.profile || x.id));
      if (!items.length) {
        $('checkin-summary').innerHTML = '<div class="ops-meta-note">所有账号登录态充足，仍可点击下方签发常规巡检链接。</div>';
      } else {
        $('checkin-summary').innerHTML = items.map((a) => {
          const p = a.profile || a.id;
          const ttl = typeof a.cookie_remaining_h === 'number' ? `剩余 ${Math.max(0, Math.round(a.cookie_remaining_h))}h` : '待验活';
          return `<div class="checkin-item">
            <label><input type="checkbox" checked data-ck-prof="${esc(p)}"><span>${esc(a.label || p)}</span></label>
            <span class="chip-micro">${esc(a.device_label || '默认设备')}</span>
            <span class="mono ops-meta-note">${esc(ttl)}</span>
          </div>`;
        }).join('');
        $('checkin-summary').querySelectorAll('[data-ck-prof]').forEach((cb) => cb.addEventListener('change', () => {
          if (cb.checked) S.checkinSelected.add(cb.dataset.ckProf);
          else S.checkinSelected.delete(cb.dataset.ckProf);
        }));
      }
    } catch (err) {
      $('checkin-summary').innerHTML = `<div class="ops-err-bar">${esc(err.message)}</div>`;
    }
  }
  $('btn-checkin-issue').addEventListener('click', async () => {
    try {
      const profiles = Array.from(S.checkinSelected);
      const res = await api('/api/v1/workspace/checkin/batch', { method: 'POST', body: { profiles } });
      const url = res.checkin_url || (res.batch_token ? `/checkin/${res.batch_token}` : '');
      const fullUrl = url.startsWith('http') ? url : (location.origin + url);
      const bx = $('checkin-created');
      const qrSvg = renderQrSvg(fullUrl);
      bx.classList.remove('hidden');
      bx.innerHTML = `${qrSvg}<div class="checkin-url-row"><span class="checkin-url-txt mono">${esc(fullUrl)}</span><div style="display:flex;gap:6px;flex-shrink:0;"><button type="button" class="btn btn-sm" id="btn-ck-copy">复制</button>${url ? `<a class="btn btn-ink btn-sm" href="${esc(url)}" target="_blank" rel="noopener">打开</a>` : ''}</div></div>`;
      if ($('btn-checkin-issue')) $('btn-checkin-issue').textContent = '重新签发';
      $('btn-ck-copy').addEventListener('click', () => {
        navigator.clipboard.writeText(fullUrl).then(() => {
          const cb = $('btn-ck-copy');
          if (cb) { cb.textContent = '已复制'; setTimeout(() => { if (cb) cb.textContent = '复制'; }, 1800); }
          toast('已复制连扫链接');
        });
      });
    } catch (err) { toast(err.message); }
  });

  // ===== Upgraded Pulse Modal (Account + Auto TZ + max_steps=28 default + Mission Mode + Watchlist) =====
  function openPulseModal(pulseObj) {
    S.pulseEditId = pulseObj ? pulseObj.id : null;
    S.pulseAccount = pulseObj ? (pulseObj.profile || '') : (S.accounts[0] ? acctIdOf(S.accounts[0]) : '');
    S.pulseSite = pulseObj ? (pulseObj.site || 'x.com') : ((S.accounts[0] && S.accounts[0].site) || S.pulseSite || 'x.com');
    S.pulseTz = pulseObj ? (pulseObj.timezone_id || defaultTzForSite(S.pulseSite)) : acctTzOf(S.pulseAccount, S.pulseSite);
    S.pulseMode = pulseObj ? (pulseObj.mission_mode || 'radar_scout') : 'radar_scout';
    S.pulseWatchlistId = pulseObj && pulseObj.watchlist_id ? String(pulseObj.watchlist_id) : '';
    S.pulseMaxSteps = pulseObj ? Number(pulseObj.max_steps_per_pulse || pulseObj.max_steps || 28) : 28;
    $('pulse-goal').value = pulseObj ? (pulseObj.goal || '') : '';
    $('pulse-iv').value = String(pulseObj ? (pulseObj.interval_min || 30) : 45);
    $('pulse-h0').value = String(pulseObj && pulseObj.active_hour_start !== undefined ? pulseObj.active_hour_start : 8);
    $('pulse-h1').value = String(pulseObj && pulseObj.active_hour_end !== undefined ? pulseObj.active_hour_end : 21);
    if ($('pulse-max-steps')) $('pulse-max-steps').value = String(S.pulseMaxSteps);
    if ($('pulse-modal-title')) $('pulse-modal-title').textContent = S.pulseEditId ? '编辑定时巡航' : '新建定时巡航';
    refreshPulseModalPickers();
    openModal('modal-pulse');
    api('/api/v1/workspace/watchlists').then((wr) => {
      S.watchlists = wr.watchlists || [];
      refreshPulseModalPickers();
    }).catch(() => {});
  }
  function refreshPulseModalPickers() {
    const aOpts = S.accounts.length ? S.accounts.map((a) => ({ value: acctIdOf(a), label: `${fmtHandle(a.label, acctIdOf(a))} · ${platformMetaOf(a.site).label}` })) : [{ value: '', label: '默认账号' }];
    if ($('cp-pulse-acct')) mountPicker('cp-pulse-acct', aOpts, S.pulseAccount, (v) => {
      S.pulseAccount = v;
      const a = S.accounts.find((x) => acctIdOf(x) === v);
      if (a) { S.pulseSite = a.site; S.pulseTz = a.timezone_id || defaultTzForSite(a.site); }
      refreshPulseModalPickers();
    });
    const pItems = (S.platforms.length ? S.platforms : [{ site: 'x.com', label: 'X' }]).map((p) => ({ value: p.site, label: p.label }));
    mountPicker('cp-pulse-site', pItems, S.pulseSite, (v) => { S.pulseSite = v; if (!S.pulseAccount) S.pulseTz = defaultTzForSite(v); refreshPulseModalPickers(); });
    if ($('cp-pulse-tz')) mountPicker('cp-pulse-tz', TZ_OPTIONS, S.pulseTz, (v) => { S.pulseTz = v; });
    if ($('cp-pulse-mode')) mountPicker('cp-pulse-mode', MISSION_MODES, S.pulseMode, (v) => { S.pulseMode = v; });
    if ($('cp-pulse-wl')) {
      const wOpts = [{ value: '', label: '不绑定名单' }].concat(S.watchlists.map((w) => ({ value: String(w.id), label: w.label || w.target_url })));
      mountPicker('cp-pulse-wl', wOpts, S.pulseWatchlistId, (v) => { S.pulseWatchlistId = v; });
    }
  }

  // ===== Live `rules_md` 16,000-Char Counter =====
  function syncRulesCounter() {
    const ta = $('mem-rules');
    const ctr = $('mem-rules-counter');
    if (!ta || !ctr) return;
    const len = Array.from(ta.value || '').length;
    ctr.textContent = `${len.toLocaleString('en-US')} / 16,000`;
    ctr.className = 'char-counter mono num' + (len >= 15800 ? ' err' : (len >= 14500 ? ' warn' : ''));
  }

  // ===== Keyboard Chords (`G C/Q/R/A/M`) & Space Hotkeys =====
  function handleOpsKeydown(e) {
    const tag = ((document.activeElement && document.activeElement.tagName) || '').toLowerCase();
    const inField = tag === 'input' || tag === 'textarea' || (document.activeElement && document.activeElement.isContentEditable);
    if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
      if (!$('modal-studio').classList.contains('hidden')) {
        e.preventDefault();
        $('btn-st-queue').click();
        return true;
      }
      if (S.space === 'radar' && S.radarTab === 'leads' && $('btn-lead-approve')) {
        e.preventDefault();
        $('btn-lead-approve').click();
        return true;
      }
      return false;
    }
    if (inField || e.metaKey || e.ctrlKey || e.altKey) return false;
    const k = e.key.toLowerCase();
    if (Date.now() - S.gChordTs < 900) {
      S.gChordTs = 0;
      const map = { c: 'chat', q: 'queue', r: 'radar', a: 'accounts', m: 'memory' };
      if (map[k]) { e.preventDefault(); switchSpace(map[k]); return true; }
    }
    if (k === 'g') { S.gChordTs = Date.now(); return false; }
    if (k === 'c' && (S.space === 'queue' || S.space === 'radar')) { e.preventDefault(); openStudio(); return true; }
    if (k === 't' && S.space === 'queue' && S.queueTab === 'week') { e.preventDefault(); S.weekAnchorTs = Date.now() / 1000; S.weekMobileDayKey = ''; renderQueueSpace(); return true; }
    if (S.space === 'radar' && S.radarTab === 'leads') {
      const list = filteredLeads();
      if (!list.length) return false;
      const curIdx = Math.max(0, list.findIndex((x) => x.id === S.selectedLeadId));
      if (k === 'j' || e.key === 'ArrowDown') { e.preventDefault(); S.selectedLeadId = list[Math.min(list.length - 1, curIdx + 1)].id; renderRadarSpace(); return true; }
      if (k === 'k' || e.key === 'ArrowUp') { e.preventDefault(); S.selectedLeadId = list[Math.max(0, curIdx - 1)].id; renderRadarSpace(); return true; }
      if (k === 'e' && $('btn-lead-dismiss')) { e.preventDefault(); $('btn-lead-dismiss').click(); return true; }
      if (k === 'h' && $('btn-lead-snooze')) { e.preventDefault(); $('btn-lead-snooze').click(); return true; }
      if (e.key === 'Enter' && $('lead-reply-ed')) { e.preventDefault(); $('lead-reply-ed').focus(); return true; }
    }
    if (S.space === 'queue' && S.queueTab !== 'week') {
      const items = S.queueGroups.filter((g) => S.queueTab === 'drafts' ? g.status === 'draft' : (g.status !== 'draft' && g.status !== 'cancelled'));
      if (!items.length) return false;
      const curIdx = Math.max(0, items.findIndex((g) => groupIdOf(g) === S.queueSelId));
      if (k === 'j' || e.key === 'ArrowDown') { e.preventDefault(); S.queueSelId = groupIdOf(items[Math.min(items.length - 1, curIdx + 1)]); renderQueueSpace(); return true; }
      if (k === 'k' || e.key === 'ArrowUp') { e.preventDefault(); S.queueSelId = groupIdOf(items[Math.max(0, curIdx - 1)]); renderQueueSpace(); return true; }
      if (e.key === 'Enter' && S.queueSelId) {
        const g = items.find((x) => groupIdOf(x) === S.queueSelId);
        if (g) { e.preventDefault(); openStudio({ group: g }); return true; }
      }
    }
    return false;
  }
"""
