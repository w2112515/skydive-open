# skydive-open — Zero-CDP Pure-Vision Cloud Desktop Agent Platform (Powered by DeepSeek)

**Linux-first, zero-CDP, multi-account cloud desktop & browser agent platform** exposed via **task-level MCP & multi-tenant REST API**.

Canonical documentation (read before making changes):
- **Product Direction**: [docs/direction.md](docs/direction.md)
- **PRD & Architecture**: [docs/prd.md](docs/prd.md)
- **v1.0 Active Plan**: [docs/plans/v1.0-saas-foundation.md](docs/plans/v1.0-saas-foundation.md)
- **Multi-Agent Collaboration Rules**: [docs/collaboration.md](docs/collaboration.md)
- **Agent Memory & Guardrails**: [AGENTS.md](AGENTS.md)

## Core Capabilities

1. **Zero CDP / Zero DOM Injection**: Native headful `Chromium` or anti-fingerprint `Camoufox` inside isolated `--network=none` X11 sandboxes (`Xvfb + openbox`), driven strictly through physical `XTEST` minimum-jerk kinematics and truncated 2D Gaussian hit points.
2. **Pure-Blood DeepSeek Full-Duplex Loop (>95% Prefix KV Cache)**:
   - **120ms Zero-PNG Spindle**: Raw BGRA grid sampling with dynamic carousel/video variance masking, fast 300ms input-focus pass-through, and <200ms mid-batch modal/human-pointer interrupt.
   - **Fast Brain (`deepseek-flash`)**: Strict Append-Only multi-turn text prefix with a single trailing `<=1024x600` JPEG block, Anthropic Messages & OpenAI dual protocol, local ROI OCR snap + 3x reticle `Crop-and-Zoom` for tiny icons, and zero-`exec` AST-whitelisted `run_code`.
   - **Slow Strategist (`effort="high"`)**: Persistent coarse Task Sheet recitation and stuck/loop self-healing.
3. **VSCR 100x Visual Playbook Engine (`playbook.py`)**:
   - First explorer run automatically compiles a parameterized `VisualPlaybook` (local ROI text anchors + Sobel Edge-NCC icon templates + X11 window assertions).
   - Subsequent hundreds of accounts execute in **0 planning Tokens** (~8–12s per post; 2s zero-Token exit when feeds have no new items), hot-handing off to DeepSeek on UI drift.
4. **Dual-Tier Active & `cgroup.freeze` Rescue Slots**:
   - Accounts hitting QR/CAPTCHA walls enter zero-CPU `cgroup.freeze` / `SIGSTOP` rescue slots so active compute slots are immediately freed for queued accounts (no head-of-line deadlock).
   - Link-preview-safe one-time `/rescue/<token>` web console streams frames on demand and replays smooth `(x, y, dt)` slider drags.
5. **Task-Level Zero-Polling MCP & Multi-Tenant SaaS Gateway**:
   - `sky_dispatch` (25s inline fast-return) + `sky_task_wait` (server-side zero-Token blocking long-poll) + clipboard/OCR provenance verification against hallucinated URLs + per-tenant `usage_ledger`.

## Quick Start

```bash
export DEEPSEEK_API_KEY="sk-..."

# Run unit & integration verification suite
PYTHONPATH=src pytest -q

# Start Multi-Tenant SaaS API + Rescue Console + Streamable MCP Gateway
PYTHONPATH=src python3 -m sky.gateway --host 127.0.0.1 --port 8770

# Or attach as an MCP stdio server in Claude Code / DSH / Cursor
PYTHONPATH=src python3 -m sky.mcp_server
```
