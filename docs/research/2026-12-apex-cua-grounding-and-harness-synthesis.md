# Skydive Apex Pure-Vision CUA Engine: 2025–2026 SOTA Grounding & Full-Duplex Harness Synthesis

> **Document Scope (Peer-Agent, Builder & Red-Team Reference)**: First-principles architectural synthesis and mathematical specification for the **Skydive Apex Pure-Vision Computer-Use Agent (CUA) Engine**. Dissects 10 frontier 2025–2026 OSWorld / OSWorld-Verified and ScreenSpot-Pro systems (`Agent-S2` & `Agent-S3`, `UI-TARS-1.5`, `Qwen2.5-VL` & `Qwen3-VL`, `GTA1`, `Jedi`, `OpenCUA`, `OmniParser v2`, `trycua`, `ScreenSeekeR / MVP`, and `OpenAI Operator / Claude Computer Use`), diagnoses the empirical failure modes in `skydive-open` (`docs/bench-results.jsonl`), and specifies the four Apex engineering pillars (**Bone #1 Sniper Mixture-of-Grounding & `TombstoneMemory`**, **Bone #2 Hard Pre-Type Input-Focus & Anti-Hotkey Gate**, **Bone #3 Decisive Zero-Tail-Waste `CompletionJudge`**, and **Bone #4 Interruptible Compound Macro Actions & 100%-Hit Hot `VSCR` Reflex**) under strict compliance with all 10 [AGENTS.md](../../AGENTS.md) Iron Laws and [docs/direction.md](../direction.md).

---

## Table of Contents

1. [Empirical Failure Taxonomy in `v1.4` Pure-Vision Long-Horizon Runs](#1-empirical-failure-taxonomy-in-v14-pure-vision-long-horizon-runs)
2. [2025–2026 SOTA CUA & Visual Grounding Systems Teardown (10 Systems)](#2-20252026-sota-cua--visual-grounding-systems-teardown-10-systems)
3. [Bone #1A — Pluggable `SpecialistGrounder`: Exact Wire Contracts, `smart_resize` Algebra & Scale Disambiguation](#3-bone-1a--pluggable-specialistgrounder-exact-wire-contracts-smart_resize-algebra--scale-disambiguation)
4. [Bone #1B — Zero-GPU `<8ms` CPU Vision Operators, Input Geometry & `TombstoneMemory`](#4-bone-1b--zero-gpu-8ms-cpu-vision-operators-input-geometry--tombstonememory)
5. [Bones #2, #3 & #4 — Hard Focus Gate, Decisive Completion Judge & Append-Only Compound Harness](#5-bones-2-3--4--hard-focus-gate-decisive-completion-judge--append-only-compound-harness)
6. [`AGENTS.md` 10-Law Compliance Matrix & Quantitative Acceptance Gates](#6-agentsmd-10-law-compliance-matrix--quantitative-acceptance-gates)

---

## 1. Empirical Failure Taxonomy in `v1.4` Pure-Vision Long-Horizon Runs

Auditing the 47 real-machine Linux trajectories in [docs/bench-results.jsonl](../bench-results.jsonl) alongside the hot paths of [src/sky/grounding.py](../../src/sky/grounding.py), [src/sky/orchestrator.py](../../src/sky/orchestrator.py), [src/sky/planner_deepseek.py](../../src/sky/planner_deepseek.py), [src/sky/playbook.py](../../src/sky/playbook.py), and [src/sky/skills.py](../../src/sky/skills.py) isolates four recurring sources of token bloat, latency, and residual retry variance:

1. **Widescreen Downscale Blur, Dark-Mode Pill Dropouts & Dead-Spot Re-Clicking (`grounding.py`)**:
   - Downscaling `1366×768`, `1440×900`, or `1728×1117` Camoufox widescreen viewports into a `<=1024×600` planner JPEG compresses `18×18px`–`24×24px` toolbar icons (e.g., X composer `[Media, GIF, Poll, Emoji]`, modal dismiss `×`, row `...` menus, dense dropdown chevrons) into `~11px` patches (~`0.03%–0.07%` of screen area).
   - Single-scale `local_ocr_snap` with tight margins (`pad_x=36, pad_y=24`) misses coarse `approx_box` vertical offsets (`60–140px`) on widescreen layouts and drops white-on-saturated/dark CTA pills (`Post`, `Reply`, `Proceed To Checkout`, `Save`) when raw grayscale contrast confuses Tesseract thresholding before inversion triggers.
   - Coarse `approx_box` predictions on modern Material/X floating-label inputs (`bh >= 0.048`) often include the top static label, top border, or right-edge `clear ×` / `show-password eye` affordance; meanwhile, clicks yielding `changed=False` were not recorded in a perceptual scene-indexed spatial repulsion memory, permitting `dhash_box_cache` or consecutive turns to re-sample the same dead region.

2. **Post-Hoc vs. Pre-Flight Input-Focus Verification (`orchestrator.py`)**:
   - In `v1.4`, `detect_typing_visual_effect` caught unfocused blind typing *after* `desk.type_text(...)` or `clear_first` (`Ctrl+A` + `BackSpace`) had already executed on XTEST.
   - On keyboard-shortcut-heavy web apps (X `n` = open composer, `j/k` = scroll feed, `/` = focus search, `?` = shortcut modal; Reddit/GitHub/Linear single-key bindings) or when an asynchronous promo/cookie modal steals focus mid-step, firing keystrokes before hard focus confirmation risks triggering unintended UI transitions or typing text into an unexpected overlay.

3. **20%–35% Post-Completion Tail Wandering & Asymmetric `done` Verification (`bench-results.jsonl` + `orchestrator.py`)**:
   - In [docs/bench-results.jsonl](../bench-results.jsonl) (e.g., `bench-I-0-a9bb`, `bench-G-2-dd87`, `bench-G-0-68bf`, `bench-G-2-f833`, `bench-GT-0-999a`), the browser window had *already* transitioned to `"Automation Exercise - Checkout - Chromium"`, yet the planner spent 4–14 extra tail turns re-scrolling, re-checking milestones, or exhausting `max_steps=45` without salvaging a visibly completed goal.
   - Conversely, naive single-frame completion checks risk **premature `done`** when a user's draft text is visible inside an *unsubmitted* open composer modal or alongside an inline validation toast (`"cannot be empty"`, `"incorrect"`, `"select a flair"`).

4. **Atomic Turn Serialization on Static Forms & Dynamic Ad-Height Drift in `VSCR` (`planner_deepseek.py` + `playbook.py`)**:
   - Executing deterministic static-screen sequences (`click Email -> type email -> click Password -> type password -> click Login`, or `click Search -> type query -> click Search`) as 4–5 separate HTTP planning turns multiplies cold-run latency and input token reads by `3x–4x`.
   - On ad-heavy sites (`automationexercise.com`), dynamic top/bottom ad iframes shift vertical element coordinates by `±60–110px` across runs, causing fixed-margin Sobel-ZNCC templates in `ReflexRunner` to hand off unnecessarily unless backed by a wider `CSSV`-guarded local OCR band and clean golden-path trajectory pruning.

---

## 2. 2025–2026 SOTA CUA & Visual Grounding Systems Teardown (10 Systems)

### 2.1 Comparative Architecture & Leaderboard Matrix

| System / Paper (2025–2026) | Core Architecture & Backbone | OSWorld / ScreenSpot-Pro Benchmarks | Coordinate & Action Wire Contract | Mechanisms Adopted into Skydive Apex | Anti-Patterns Rejected (per `AGENTS.md`) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **1. `Agent-S2` & `Agent-S3`**<br>`simular-ai/Agent-S` (`gui_agents`) | **S2**: Compositional generalist planner + **Mixture-of-Grounding (`MoG`)**.<br>**S3**: **Flat worker loop** (drops heavy manager-worker hierarchy) + structural reflection + `bBoN`. | **OSWorld (100-step)**:<br>• `S2`: `34.5%–48.8%`<br>• `S3` single: **`62.6%`**<br>• `S3 + bBoN`: **`69.9%–72.6%`** *(surpasses 72.36% human baseline)* | Decoupled `Planner` (semantic intent) -> `OSWorldACI` `Grounder` (`UI-TARS` / OCR / structural experts) -> atomic or programmatic execution. | **① 5-tier `MoG` router** (Tombstone gate -> 0-Token OCR/Icon -> Specialist -> Decision -> 3x Reticle Zoom);<br>**② Flat loop** (`auto_sheet=False` default, Slow Strategist only on stuck streaks >=3);<br>**③ Dead-coord tombstone repulsion**. | Rejects `bBoN` $N=10$ parallel rollout cost (`10x` token burn + duplicate social post risk); replaces with `Canary #1 -> 0-Token VSCR #2..N`. Rejects accessibility-tree / DOM reliance (Rule #1). |
| **2. `UI-TARS-1.0` & `UI-TARS-1.5`**<br>`bytedance/UI-TARS` | Native end-to-end GUI VLM (`Qwen2-VL` in 1.0; `Qwen2.5-VL` + Thought-RL in 1.5). | **OSWorld**: `~42.5%` (7B, 100-step).<br>**ScreenSpot-Pro**: `~41.9%` single-pass -> **`56.1%`** w/ MVP zoom. | `click(start_box='<\|box_start\|>(x,y)<\|box_end\|>')`, `point='(x,y)'`, or `<point>x y</point>`. **1.0 uses `0..1000`; 1.5 uses post-`smart_resize` pixels!** | Pluggable `ui_tars` provider in `SpecialistGrounder` with automatic `smart_resize(factor=28)` pre-alignment and self-disambiguating pixel vs `0..1000` rescaling. | Never required as a mandatory GPU dependency (`SKY_GROUNDER_PROVIDER=none` default per Rule #2). |
| **3. `Qwen2.5-VL` & `Qwen3-VL`**<br>Alibaba Qwen Team | Dynamic-resolution ViT (`patch=14, merge=2 -> factor=28`) with 2D M-RoPE spatial embeddings. | Base backbone for `UI-TARS-1.5`, `GTA1`, `Jedi`; strong native GUI & OCR grounding. | JSON `{"bbox_2d": [x1, y1, x2, y2], "point_2d": [x, y]}`. **`Qwen2.5-VL` = resized pixels; `Qwen3-VL` = `0..1000` normalized!** | Pluggable `qwen_vl` provider supporting both `Qwen2.5-VL` pixel space and `Qwen3-VL` `0..1000` normalized space with strict `[x1, y1, x2, y2]` ordering. | Avoids passing un-aligned raw dimensions that desynchronize `smart_resize` aspect rounding. |
| **4. `GTA1` (`GTA1-7B`)**<br>`YanxinYang/GTA1` | `Qwen2.5-VL` trained via **GRPO RL** with direct click-inside-bbox binary rewards (no CoT overhead during grounding). | **ScreenSpot-Pro**: **`50.1%`** standalone (`7B`, beats `UGround-72B`), **`61.7%`** w/ MVP.<br>**OSWorld**: `45.2%`. | Resolution-explicit system prompt (`height {rh} and width {rw}`) -> minimal `(x,y)` output (`max_tokens=32`). | Pluggable `gta1` provider in `SpecialistGrounder` (`max_tokens=48`, sub-300ms inference when self-hosted on vLLM/SGLang). | Rejects GTA1's per-step multi-candidate `o3` judge sampling in production (cost prohibitive). |
| **5. `Jedi` (`Jedi-3B/7B`) & `OSWorld-G`**<br>`xlang-ai/Jedi` (NeurIPS Spotlight) | 4M multi-perspective synthetic grounding dataset (decoupling icon appearance, layout, and functional description). | State-of-the-art open grounding on `OSWorld-G` (564 desktop samples) & `ScreenSpot-Pro`. | XML `<tool_call>` JSON `{"arguments": {"action": "left_click", "coordinate": [x, y]}}` on `1000×1000` grid (or `bbox_2d`). | Regex + `<tool_call>` JSON extraction in `SpecialistGrounder`; functional + visual description pairing in `Crop-and-Zoom` prompts. | — |
| **6. `OpenCUA` (`7B/32B/72B`)**<br>`xlang-ai/OpenCUA` | End-to-end CUA trained on `AgentNet` (200+ apps, 3 OSes) with reflective long Chain-of-Thought. | **OSWorld-Verified**: `OpenCUA-72B` **`45.0%`**, `32B` `34.8%`, `7B` `26.6%`. | Qwen-VL native coordinate actions preceded by multi-level reflective CoT (`Observation -> Reflection -> Thought -> Action`). | Confirms value of **on-demand** reflection when `changed=False` (`effort="low"` escalation in `VSCR_ADAPT`) while keeping routine steps compact. | Rejects long CoT on every routine step AND multi-image history windows (destroys `<30K` billable token gate & single-tail-JPEG Rule #3). |
| **7. `OmniParser v2`**<br>`microsoft/OmniParser` | Fine-tuned YOLOv8 interactive region detector + Florence-2 icon functional captioner -> **Set-of-Marks (SoM)**. | **ScreenSpot-Pro**: lifts raw `GPT-4o` from `0.8%` to **`39.6%`** (`~0.6s` A100 / `~0.8s` RTX 4090). | Overlays numbered boxes `[1]..[N]` across full screen; planner selects mark ID instead of raw `(x, y)`. | Proves **explicit candidate anchors** eliminate VLM micro-icon coordinate regression blur — adapted as **0-GPU `<8ms` CPU ROI candidate boxes `[1]..[K]` ONLY inside `3x Crop-and-Zoom`!** | Rejects full-screen SoM (occludes dense UI labels, breaks clean screenshot KV semantics) and rejects mandatory GPU YOLO/Florence weights (Rule #2). |
| **8. `trycua` (`cua-agent`)**<br>`trycua/cua` | Modular `AgentLoop` abstraction (`UITARS`, `OMNI`, `ANTHROPIC`, `OPENAI`) over isolated OS sandboxes. | Cross-provider harness standardization. | Normalizes heterogeneous VLM grounding outputs into a single `Computer` execution driver. | Validates clean `SpecialistGrounder` adapter boundary decoupled from `Orchestrator` and `Desktop`. | Rejects exposing guest-side control daemons with host credentials (Rule #6 `--network=none` + 0 container secrets). |
| **9. `ScreenSeekeR` / `MVP` / `CoG`**<br>2025 Coarse-to-Fine Grounding | Training-free iterative crop-zoom narrowing & multi-view coordinate clustering for `4K` / Hi-DPI layouts. | Pushes 7B grounders from `~41%` to **`56%–68%`** on `ScreenSpot-Pro` (`0.07%` area icons). | Coarse global box -> `3x` high-res local crop with coordinate ruler -> fine click prediction. | Enhances `render_crop_zoom_grid` (`3x` bicubic crop + `0..100` reticle + CPU salient icon `[1]..[K]` + red `✕` tombstones) at `effort="off"`. | Caps automatic zoom depth at `1` deterministic `off`-thinking pass (`<=200` max_tokens) to prevent runaway multi-zoom loops. |
| **10. `OpenAI Operator` & `Claude Computer Use`** | Proprietary end-to-end CUA loops with virtualized browser/X11 desktops and safety confirmation gates. | **OSWorld**: early `Claude 3.5/3.7` `22%–28%`; `Operator` `32.6%–38.1%` (later frontier + scaffolding `>70%`). | Screenshot-in -> single or batched GUI tool call (`click`, `type`, `scroll`, `key`) + consequence confirmation. | Aligns with `approval_gate` + `check_destructive_click_veto` + `Planning-Window Drift Gate`. | Rejects multi-screenshot sliding windows in prompt context (breaks `0.1x` DeepSeek prefix KV cache, Rule #3). |

---

### 2.2 Four First-Principles Architectural Takeaways from the 2025–2026 Literature

1. **Flat Loop + Specialist `MoG` Beats Heavy Hierarchical Over-Planning (`Agent-S3` vs `Agent-S2`)**:
   - `Agent-S3` proved empirically on OSWorld (`62.6%` vs `S2`'s `48.8%` while cutting LLM calls and latency) that a **flat execution loop** with strong per-step grounding and post-action state reflection outperforms rigid multi-tier manager-worker replanning. This independently validates `skydive-open` Rule #8 (`auto_sheet=False` by default; `Slow Strategist` invoked strictly when `no_change_streak >= 3` or `repeat_streak >= 3`).
2. **Why Full-Screen SoM Fails on Dense Web UIs — and Why ROI-Scoped Crop Marks Win**:
   - Full-screen Set-of-Marks (`OmniParser v2`) draws 60–150 numbered tags over a `1920×1080` screen, obscuring tiny `×` close buttons, shifting visual appearance away from natural pretraining distributions, and requiring `0.6–0.8s` on an A100/4090 GPU. Conversely, running a `<8ms` pure-CPU morphological salient-control detector **only inside the planner's `approx_box` ROI** during a `3x Crop-and-Zoom` overlays at most `K <= 8` clean micro-anchors (`[1]..[K]`) at `300%` magnification—giving `DeepSeek effort="off"` sub-pixel precision on `18×18px` toolbar icons with **0 GPU VRAM**.
3. **Post-Resize Pixel vs. `0..1000` Normalized Coordinate Drift Is the #1 Integration Bug**:
   - Across the Qwen-VL ecosystem, `UI-TARS-1.0` and `Qwen3-VL` emit `[0, 1000]` normalized coordinates, whereas `Qwen2.5-VL`, `UI-TARS-1.5`, and `GTA1-7B` emit **absolute pixels in the `28px`-aligned `smart_resize` canvas**. On a `1366×768` desktop (`smart_resize` -> `1372×756`), treating a `UI-TARS-1.5` prediction `(686, 378)` as `0..1000` lands at `(937, 290)`—a catastrophic **`+251px` horizontal / `-88px` vertical miss**! Pre-resizing locally to `(rw, rh)` and running a self-disambiguating scale resolver eliminates this failure class completely.
4. **Trajectory Efficiency Requires Both Front-Loaded Compounding and Back-Loaded Decisive Termination**:
   - Cold-run step counts are dominated by two symmetric inefficiencies: **front-end serialization** (4–5 turns to fill 2 inputs and click Submit) and **back-end tail wandering** (3–8 turns of redundant scrolling/clicking after the terminal page has already loaded). Solving both simultaneously via **interruptible compound `actions`** and a **0-Token post-step terminal milestone cue + `CompletionJudge`** cuts cold-run billable tokens and wall-clock latency by `30%–45%` without sacrificing safety.

---

## 3. Bone #1A — Pluggable `SpecialistGrounder`: Exact Wire Contracts, `smart_resize` Algebra & Scale Disambiguation

### 3.1 Exact `28px` ViT `smart_resize` Algebra (`qwen_vl_utils` Parity)

All `Qwen2-VL` / `Qwen2.5-VL` / `UI-TARS` / `GTA1` vision encoders partition images into `14×14` ViT patches merged `2×2` (`factor = 28`). To guarantee zero discrepancy between client coordinate math and remote `vLLM` / `SGLang` / OpenAI-compatible servers, `SpecialistGrounder` computes `(rh, rw)` locally **before** encoding the outbound JPEG:

$$
\begin{aligned}
\bar{h} &= \max\!\left(28,\; 28 \cdot \operatorname{round}(H / 28)\right), \quad
\bar{w} = \max\!\left(28,\; 28 \cdot \operatorname{round}(W / 28)\right) \\
\text{If } \bar{h}\cdot\bar{w} > P_{\max}: \quad
\beta &= \sqrt{\frac{H \cdot W}{P_{\max}}}, \quad
\bar{h} = 28 \cdot \left\lfloor \frac{H / \beta}{28} \right\rfloor, \quad
\bar{w} = 28 \cdot \left\lfloor \frac{W / \beta}{28} \right\rfloor \\
\text{Else if } \bar{h}\cdot\bar{w} < P_{\min}: \quad
\beta &= \sqrt{\frac{P_{\min}}{H \cdot W}}, \quad
\bar{h} = 28 \cdot \left\lceil \frac{H \cdot \beta}{28} \right\rceil, \quad
\bar{w} = 28 \cdot \left\lceil \frac{W \cdot \beta}{28} \right\rceil
\end{aligned}
$$

with defaults $P_{\min} = 4 \times 28^2 = 3{,}136$ and $P_{\max} = 16{,}384 \times 28^2 = 12{,}845{,}056$ (configurable down to $2{,}700 \times 28^2 = 2{,}116{,}800$ for low-latency 7B deployments). Because the HTTP request transmits an image already sized $(\bar{w}, \bar{h})$, the remote model's internal `smart_resize` becomes a guaranteed identity transform $(\bar{h}, \bar{w}) \mapsto (\bar{h}, \bar{w})$.

### 3.2 Provider Prompt & Output Wire Specifications

1. **`ui_tars` (`bytedance/UI-TARS-1.5-7B` / `UI-TARS-7B-DPO`)**:
   - **Single-Step Grounding Prompt**:
     ```text
     Output only the coordinate of one point in your response.
     What element matches the following task: {target}
     ```
   - **Accepted Wire Responses**:
     - `Action: click(start_box='<|box_start|>(686,378)<|box_end|>')` or `click(start_box='(686, 378)')`
     - `click(start_box='(620,350,752,406)')` (4-tuple bbox)
     - `click(point='<point>686 378</point>')` or `<point>686 378</point>` or `point='(686, 378)'`
2. **`qwen_vl` (`Qwen/Qwen2.5-VL-7B-Instruct` / `Qwen/Qwen3-VL-8B-Instruct`)**:
   - **Prompt**:
     ```text
     Locate the UI element described as: {target}
     Return ONLY a JSON object: {"bbox_2d": [x1, y1, x2, y2], "point_2d": [x, y]}
     ```
   - **Coordinate Order Invariant**: `bbox_2d` in Qwen2.5-VL and Qwen3-VL is strictly **`[x1, y1, x2, y2]`** (`left, top, right, bottom`), never `[ymin, xmin, ymax, xmax]`.
3. **`gta1` (`HelloKKMe/GTA1-7B` / `YanxinYang/GTA1`) & `jedi` (`xlangai/Jedi-7B`)**:
   - **`gta1` System Prompt**:
     ```text
     You are an expert UI element locator. Given a GUI image and a user's element description, provide the coordinates of the specified element as a single (x,y) point. The image resolution is height {rh} and width {rw}. For elements with area, return the center point.

     Output the coordinate pair exactly: (x,y)
     ```
   - **Accepted Wire Responses**: `(686, 378)`, `[686, 378]`, `[620, 350, 752, 406]`, or `<tool_call>{"name": "computer_use", "arguments": {"action": "left_click", "coordinate": [502, 491]}}</tool_call>`.

### 3.3 Self-Disambiguating Scale Resolver (`0..1` vs `0..1000` vs `smart_resize` Pixels)

Given raw extracted coordinates $(u, v)$ (or $(u_1, v_1, u_2, v_2)$) on a `smart_resize`d canvas $(\bar{w}, \bar{h})$:

1. **Unit-Normalized (`0..1`)**: If $\max(|u|, |v|) \le 1.05$, map directly: $(x_{01}, y_{01}) = (\operatorname{clip}(u, 0, 1), \operatorname{clip}(v, 0, 1))$.
2. **Explicit `0..1000` Family (`qwen3`, `ui-tars-1.0`, `jedi` tool-call)**:
   - Unless $u > 1000.5$ or $v > 1000.5$ (which self-identifies pixel coordinates), normalize via $(x_{01}, y_{01}) = (u / 1000, v / 1000)$.
3. **Post-Resize Pixel Family (`ui_tars` 1.5, `qwen2.5-vl`, `gta1`)**:
   - If $u > \bar{w} + 2$ or $v > \bar{h} + 2$ while $\max(u, v) \le 1000.5$ (e.g., $v = 915$ on a $\bar{h} = 756$ widescreen), self-heal automatically to `0..1000` scale $(u / 1000, v / 1000)$.
   - Otherwise normalize directly against the exact `smart_resize` dimensions: $(x_{01}, y_{01}) = (u / \bar{w}, v / \bar{h})$.

### 3.4 SSRF Endpoint Validation & 5-Tier Mixture-of-Grounding (`MoG`) Cascade

- **SSRF Firewall**: `SpecialistGrounder` enforces the same strict URL policy as `_validate_decision_endpoint_url` in [src/sky/decision.py](../../src/sky/decision.py#L41-L59): rejecting cloud metadata IPs (`169.254.169.254`, `100.100.100.200`, `fd00:ec2::254`, `metadata.google.internal`), IPv4-mapped IPv6 link-local addresses (`::ffff:169.254.x.x`), non-HTTP(S) schemes, and plaintext `http://` to any non-loopback host (`127.0.0.1`, `localhost`, `::1` allowed for local `vLLM`/`SGLang` tunnels).
- **5-Tier `MoG` Execution Order (`Grounder.ground`)**:
  ```mermaid
  flowchart TD
      A["Input: (pil_img, target, approx_box, is_text_input, tombstones)"] --> B{"Step 0: TombstoneMemory Gate"}
      B -->|"Rejects cached_box if overlaps dead zone"| C{"is_text_input == True?"}
      C -->|"Yes (Rule #10: NEVER local_ocr_snap!)"| F["refine_text_input_box (<3ms border + floating-label trim)"]
      C -->|"No"| D["Step 1: 0-Token CPU Fast Snap (<25ms)"]
      D -->|"Multi-scale / dark-mode local_ocr_snap OR unambiguous local_icon_snap"| HIT1["Return 0-Token Box (conf 0.90-0.94)"]
      D -->|"Miss / Ambiguous"| E{"Step 2: SpecialistGrounder enabled?"}
      F -->|"Need reground / Hi-DPI / retry"| E
      F -->|"Clean normal box"| HIT_IN["Return Refined Input Core Box"]
      E -->|"ui_tars / qwen_vl / gta1"| SG["HTTP Specialist Query (8s timeout, SSRF-guarded)"]
      SG -->|"Valid coords (repelled from tombstones)"| HIT2["Return Specialist Box"]
      SG -->|"Timeout / Error / Disabled"| DEC{"Step 3: Decision / JEV enabled?"}
      DEC -->|"Hit"| HIT3["Return Decision Centroid Box"]
      DEC -->|"Disabled / Miss"| DS["Step 4: DeepSeek Sniper 3x Crop-and-Zoom (effort='off')"]
      DS -->|"0..100 Reticle + [1]..[K] CPU Icon Anchors + Red X Tombstones"| HIT4["Return Sniper-Refined Box"]
  ```

---

## 4. Bone #1B — Zero-GPU `<8ms` CPU Vision Operators, Input Geometry & `TombstoneMemory`

When running in default standalone mode (`SKY_GROUNDER_PROVIDER=none`, `TYPESAFE_API_KEY=""`), `skydive-open` achieves specialist-grade localization on pure CPU via four deterministic vision operators:

### 4.1 Widescreen & Dark-Mode Multi-Scale `local_ocr_snap` (`<25ms`, 0 Tokens)

1. **Two-Stage Widescreen Search Window**:
   - Pass 1 scans tight ROI around `approx_box_01` (`pad_x=36px, pad_y=24px`; `pad_y=44px` for dense dropdown options).
   - On widescreens (`W >= 1366`) when Pass 1 misses, Pass 2 automatically expands to a widescreen recovery window (`pad_x = round(0.14 * W)`, `pad_y = round(0.09 * H)`) to absorb `80–160px` coarse full-screen VLM vertical/horizontal estimation drift.
2. **Small-Crop `2x` Lanczos Upscaling & Dark-Background Polarity Inversion**:
   - Crops with `height < 90px` are upscaled `2x` (`Image.Resampling.LANCZOS` / `BILINEAR`) so `11–13px` web UI fonts exceed Tesseract's optimal `22–28px` glyph height.
   - When the primary pass yields zero keyword hits (or `mean_luma < 110` on dark themes / saturated brand pills like `#1D9BF0` or `#0067B8`), a polarity-inverted grayscale pass `ImageOps.invert(gray)` recovers white-on-dark CTA text cleanly.
3. **Composite Candidate Ranking (Preventing Static Heading Hijack)**:
   $$
   S(\mathcal{C}) = 3.0 \cdot |\text{exact\_kws}(\mathcal{C})| + 1.0 \cdot |\text{cjk\_sub\_kws}(\mathcal{C})| - 0.85 \cdot D_{\text{norm}}^2(\mathcal{C}) + B_{\text{pill}}(\mathcal{C}) - P_{\text{heading}}(\mathcal{C})
   $$
   where $B_{\text{pill}}(\mathcal{C}) = +0.45$ when the local crop exhibits enclosed button/pill border contrast or chromatic fill (`chroma_mag >= 12`), and $P_{\text{heading}}(\mathcal{C}) = +1.25$ penalizes tall (`h > 28px`), borderless, neutral-background standalone headings when `target_desc` explicitly requests a `button`, `btn`, `pill`, or `link`.

### 4.2 `<8ms` Salient Micro-Icon & UI Control Detector (`detect_salient_ui_controls_in_roi`)

To localize textless `16×16px`–`40×40px` icons without YOLO/Florence GPU weights:

1. **O(1) Local Contrast Energy**:
   - Convert ROI (`pad_px=72` around `approx_box_01`) to 8-bit luminance $G$.
   - Compute local background $B = \operatorname{BoxBlur}_9(G)$ via Pillow C-ops (`<0.4ms`) and absolute contrast energy $E = |G - B|$.
   - Threshold at $\tau = \max(18,\, \mu_E + 1.8 \sigma_E)$ and apply a `3×3` morphological dilation (`MaxFilter(3)`) so multi-stroke icons (`...`, `×`, `≡`, camera body + lens, hollow checkbox `[ ]`) coalesce into single connected components without merging toolbar neighbors spaced `>=12px` apart.
2. **Connected-Component Filtering & Prose-Line Collinearity Veto**:
   - Extract 8-connected bounding boxes $(x_0, y_0, x_1, y_1)$ satisfying $7 \le w, h \le 54$, aspect ratio $w/h \in [0.35, 2.8]$, and fill density $\rho \in [0.08, 0.88]$.
   - **Prose Veto**: Group horizontally aligned blobs ($|\Delta y_c| \le 6\text{px}$) with inter-blob gap $\le 9\text{px}$; discard chains of $\ge 3$ uniform-height glyphs ($\operatorname{CV}(h) < 0.25$) so ordinary paragraph words are never mistaken for standalone icons.
3. **Structural Icon Semantics & Dual-Mode Usage**:
   - Score surviving islands against geometric priors:
     - `close / × / dismiss`: $w/h \in [0.75, 1.35]$ with main + anti-diagonal stroke energy ratio $> 0.36$.
     - `more / ... / menu`: $3$ pre-dilation sub-peaks collinear horizontally ($w/h > 1.55$) or vertically ($w/h < 0.65$).
     - `chevron / dropdown / arrow`: horizontal mirror symmetry $> 0.70$ paired with top-vs-bottom vertical mass asymmetry.
     - `checkbox / radio`: hollow core ($E_{\text{inner}} < 0.38 \cdot E_{\text{ring}}$) with $w/h \in [0.80, 1.25]$.
     - `upload / camera / search`: high-salience enclosed contour matching target lexical hints.
   - **Mode A (`0-Token` `local_icon_snap`)**: When `target_desc` names an explicit icon class and a single dominant island scores above threshold with margin $\ge 0.25$ over runner-up, snap directly in `0` LLM Tokens.
   - **Mode B (`Crop-and-Zoom` Numbered Micro-Anchors `[1]..[K]`)**: When multiple icons sit side-by-side (e.g., `[Media, GIF, Poll, Emoji]`), draw subtle non-occluding corner tags `[1]..[K]` on the `3x` zoomed crop so `DeepSeek effort="off"` selects exact glyph centroid coordinates on Shot #1.

### 4.3 `<3ms` Zero-OCR Floating-Label Input Geometry Refinement (`refine_text_input_box`)

Strictly enforcing `AGENTS.md` Rule #10 (`is_text_input=True` **never** calls `local_ocr_snap` and **never** steps outside `approx_box_01`):

1. **Horizontal Border Projection**: Inside `approx_box_01`, compute row vertical-gradient energy $R[y] = \frac{1}{0.7W}\sum_{x=0.15W}^{0.85W} |G[y+1,x] - G[y-1,x]|$ alongside row luminance standard deviation $\sigma_x[y]$ to lock onto the true `<input>` top/bottom border pair $(y_{\text{top}}, y_{\text{bot}})$ enclosing a low-variance editable fill band ($\ge 22\text{px}$ tall), stripping any external `<h2>` heading accidentally included in `approx_box_01`.
2. **Upper-38% Floating-Label Avoidance**: On tall Material / X / modern SaaS inputs ($h_{\text{box}} \ge 44\text{px}$ or $\Delta y_{01} \ge 0.048$), measure contrast ink density in the top-left label zone ($x \in [0.03W, 0.50W],\; y \in [y_{\text{top}}+2, y_{\text{top}} + 0.38 H_{\text{in}}]$). When floating-label ink is present ($\rho_{\text{ink}} > 0.025$), clamp the vertical click band strictly into the lower editable value line $[y_{\text{top}} + 0.54 H_{\text{in}},\; y_{\text{bot}} - 0.14 H_{\text{in}}]$.
3. **Right-Edge Affordance Icon Trim**: Scan $x \in [0.76W, 0.97W]$ for compact high-contrast islands (`clear ×`, `password eye`, `search magnifier`); if detected, clamp `right` to $x_{\text{icon\_left}} - 6\text{px}$ so clicks never clear text or toggle visibility instead of focusing the caret.

### 4.4 Perceptual Scene-Indexed `TombstoneMemory`

To break `changed=False` dead-spot loops across turns and prevent poisoned `dhash_box_cache` hits:

- Each failed click (`changed=False`, `input_focus_unverified`, or `destructive_click_veto`) records a tombstone $(h_{\text{scene}}, x_{01}, y_{01}, r_{01}=0.018, \text{reason})$ keyed by the 64-bit perceptual `dHash` of the screen.
- Lookup matches any scene with Hamming distance $d_H(h_{\text{cur}}, h_{\text{scene}}) \le 6$ (invariant to blinking cursors, clock ticks, and minor ad frame changes, while automatically clearing when page navigation alters $d_H > 6$).
- **Repulsion & Visual Feedback**:
  1. `overlaps_box` invalidates `dhash_box_cache` entries overlapping active tombstones.
  2. `repel_point_or_subbox` shifts sampling to the highest-clearance untombstoned sub-region **strictly inside** `box_01` when $box\_01$ spans both dead padding and live control area, or returns `None` to force re-grounding when the entire small box is dead.
  3. `render_crop_zoom_grid` renders crisp red `✕` markers at every active tombstone inside `crop_bounds`, giving the VLM direct visual negative feedback.

---

## 5. Bones #2, #3 & #4 — Hard Focus Gate, Decisive Completion Judge & Append-Only Compound Harness

### 5.1 Bone #2 — Hard Pre-Type Input-Focus & Anti-Hotkey Gate (`unfocused_typing == 0`)

Before executing `clear_first` (`Ctrl+A` + `BackSpace`), `type`, `type_secret`, or `type_totp` in [src/sky/orchestrator.py](../../src/sky/orchestrator.py):

```mermaid
flowchart TD
    T["Incoming Action: type / type_secret / type_totp / clear_first"] --> G1{"Gate 1: Abrupt Modal Overlay or Unexpected X11 Window Switch since Focus Click?"}
    G1 -->|"Yes"| B1["HARD ABORT: blocked='unexpected_overlay_stole_focus' (0 keystrokes sent!)"]
    G1 -->|"No"| G2{"Gate 2: Focus Confirmed? (cursor=='ibeam' OR focus-click ROI diff > 0 OR ctrl+l URL bar armed)"}
    G2 -->|"Yes"| EXEC["Execute clear_first / type / type_secret Safely"]
    G2 -->|"No"| G3{"last_approx_roi available & not URL bar?"}
    G3 -->|"Yes"| PROBE["Run 1 Bounded probe_ibeam_input_focus STRICTLY inside refine_text_input_box (Rule #10)"]
    PROBE -->|"Focus recovered (ibeam or ROI caret diff)"| EXEC
    PROBE -->|"Still unconfirmed"| B2["HARD ABORT: error='input_focus_unverified' + Record Dead Click in TombstoneMemory"]
    G3 -->|"No"| B2
```

- **Why This Eliminates Hotkey Disasters**: Zero printable characters and zero `Ctrl+A` chords ever reach XTEST when focus is unverified. Single-letter shortcuts (`n`, `c`, `r`, `j`, `k`, `/`), `Space` page-downs, `BackSpace` navigations, and credential leaks into surprise popups are mathematically prevented prior to key injection.

### 5.2 Bone #3 — Decisive Zero-Tail-Waste `CompletionJudge`

`CompletionJudge` resolves both premature `done` false positives and post-completion tail wandering in **0 extra LLM calls during normal steps**:

1. **0-Token Post-Step Terminal Milestone Cue (`[TERMINAL_CUE_DETECTED]`)**:
   - At task start, extract target terminal lexical/URL cues from `goal` (e.g., `"proceed to checkout"` -> `{"checkout", "address details", "review your order"}`; `"done when <X>"` -> `<X>`; post/reply goals -> composer modal closure after an outbound submit click).
   - Immediately after step $k$ settles, inspect `window_titles()`, `clipboard_history`, `verified_address_bar_url`, and fast settled-frame OCR: if terminal cues newly transition from absent to present (and no `error_toast` is visible), store `outcome["terminal_cue"] = cue_summary` on `history[k]`.
   - `compact_step_line(history[k])` deterministically renders `[TERMINAL_CUE_DETECTED: ... — if all goal requirements are visibly satisfied, emit {"type":"done",...} now]` on step $k$'s immutable log line, guiding the planner to finish on turn $k+1$ instead of wandering for 3–8 extra steps.
2. **Three-Way `verify_done` Calibration**:
   - **Veto Premature `done`**: Reject `done` immediately in 0 Tokens if ① `inspect_post_action_banners` detects `error_toast` (`"cannot be empty"`, `"is required"`, `"invalid"`, `"incorrect"`, or `"draft saved"` when `goal` did not ask for a draft), OR ② an **unsubmitted outbound draft** remains open (`last_typed_draft` was typed into a composer/form without any subsequent `changed=True` submit click or `Enter` key, or a composer dialog with an active `Post`/`Reply`/`Submit` button is still open).
   - **Eliminate False Rejections on Legitimate `done`**: Augment `verify_result_evidence` `allowed_urls` with `verified_address_bar_url`, `known_urls`, and domain/slug evidence visible in `observed_window_titles` and full-frame OCR, while strictly retaining the anti-hallucination veto against invented `http(s)://` URLs absent from `{goal, clipboard_history, known_urls, ocr_text}` (Rule #5).
   - **`max_steps` / Post-Submit Salvage Judge**: If execution hits `max_steps` (or stalls immediately after a confirmed submit) with `premature_done == 0`, zero CAPTCHA/login wall, zero `error_toast`, and zero unsubmitted draft, execute **one** `planner.verify_goal(goal, final_frame)` check: if `done=True` with `confidence >= 0.88` and `verify_result_evidence` passes, salvage cleanly as `status="done"`.

### 5.3 Bone #4 — Interruptible Compound Macro Actions & 100%-Hit Hot `VSCR` Reflex

1. **Compound Static-Screen Micro-Chains (`{"actions": [act_1, ..., act_m]}`, $m \le 5$)**:
   - `SYSTEM` in [src/sky/planner_deepseek.py](../../src/sky/planner_deepseek.py) remains **100% byte-static** across all turns while allowing the planner to emit `{"actions": [...]}` for deterministic multi-field sequences visible on the *current* static screen (e.g., `[click Email (is_text_input=true), type email, click Password (is_text_input=true), type password, click Login]`).
   - **Full Per-Subaction Gate Parity & `<120ms` Spindle Brake**:
     - Every sub-action $a_j$ passes through `refine_text_input_box`, `TombstoneMemory`, `check_destructive_click_veto`, `approval_gate` (`Turbo Mode` self-review), and the **Hard Pre-Type Input-Focus Gate**.
     - Between $a_j$ and $a_{j+1}$, the `120ms` Spindle checks for ① `_abrupt_overlay`, ② `human_moved`, ③ unexpected full-scene transition (`dHash` Hamming jump $> 18$ outside the active input ROI), or ④ `changed=False` / focus miss on $a_j$.
     - On any trigger, execution **brakes immediately before $a_{j+1}$**, committing $a_1 \dots a_j$ as standard immutable `history` entries followed by `batch_interrupted(reason, dropped_actions)` (`无损落账`).
   - **Strict Append-Only KV Cache Proof (`AGENTS.md` Rule #3)**:
     - Because `SYSTEM` is constant, `anchor_block` is constant, every committed sub-action $a_1 \dots a_j$ and any `outcome["terminal_cue"]` are written once upon execution and never mutated on later turns, and the single `<=1024×600` JPEG is placed strictly as the final block of the last user message, `messages[0..k-1]` text blocks remain **100% byte-for-byte identical** across turns (`>95%` text prefix cache hit at `0.1x` DeepSeek rate).
2. **Golden-Path `VisualPlaybook` Pruning & Drift-Tolerant `VSCR` Re-Entry (`playbook.py`)**:
   - **Causal Golden-Path Pruning**: `compile_playbook_from_run` strips `changed=False` misses, tombstoned clicks, `unfocused_typing` attempts, redundant consecutive focus clicks on the same `<input>` prior to `type`, and transient ad-close detours—compiling only the minimal causal action chain.
   - **Ad-Drift Tolerant Anchor Matching (`±120px` Vertical Band + `CSSV`)**: When sticky ad banners shift vertical layout coordinates by `60–110px` on follower runs, `ReflexRunner` falls back from primary Sobel-ZNCC to a widened `±120px` vertical `local_ocr_snap` band guarded by `CSSV` (CIE-Lab opponent chroma compatibility + lexical antonym veto + `check_destructive_click_veto`). If a genuine A/B modal blocks a step, `ReflexRunner` hands off seamlessly in `0ms` to `DeepSeek` + `SemanticSOP` for 1 obstacle-dismissal step and immediately re-enters 0-Token execution via `find_reentry_step`.

---

## 6. `AGENTS.md` 10-Law Compliance Matrix & Quantitative Acceptance Gates

| Rule / Gate | Architectural Enforcement in Skydive Apex | Verification Method |
| :--- | :--- | :--- |
| **Rule #1: Zero CDP / DOM** | 100% X11 `mss` BGRA pixels, `XFixes` cursor shape, X11 `CLIPBOARD`, PIL/NumPy morphology, Tesseract OCR, and XTEST Minimum-Jerk kinematics. Zero `--remote-debugging-port`, zero Playwright/WebDriver. | AST & grep audit across `src/sky/` + container `ps`/`docker inspect`. |
| **Rule #2: Zero Mandatory External VLM** | `SKY_GROUNDER_PROVIDER=none` and `TYPESAFE_API_KEY=""` default to pure DeepSeek + `<8ms` CPU icon/OCR/border pipeline with zero crash on missing keys or GPU. | Unit & live NL `DS` / `VSCR_ADAPT` runs with all external grounder env vars unset. |
| **Rule #3: Append-Only `>95%` KV Cache & Single Tail JPEG** | Static `SYSTEM`; immutable `anchor_block`; immutable 4-step text chunks (`outcome["terminal_cue"]` & partial compound commits never mutate prior lines); single `<=1024×600` JPEG strictly last block of last user message. | Byte-for-byte SHA256 prefix equality assertion across multi-turn + compound-action trajectories. |
| **Rule #4: Zero PNG in `120ms` Loop** | `Desktop` `120ms` capture thread diffs raw `mss` BGRA buffers directly; `png_encodes_in_loop == 0`. | Runtime counter assertion in `Desktop` & `test_apex_harness.py`. |
| **Rule #5: Dual-Mode CJK Input & Clipboard URL Provenance** | Short ASCII via dynamic X11 keymap; CJK/Emoji/long prose via segmented clipboard paste; `verify_result_evidence` rejects any fabricated URL absent from clipboard/goal/OCR. | Adversarial hallucinated-URL rejection test + live URL extraction check. |
| **Rule #6: Dumb Container Sandbox & AST Whitelist** | `--network=none` + host `asyncio` Unix-socket proxy + 0 secrets in container + `ptc.py` restricted AST interpreter untouched. | Container env/mount audit + `ptc.py` SHA256 check. |
| **Rule #7–#9: Frozen Rescue, `max_tokens=8192`, Egress Preflight** | `cgroup.freeze` / confirm-shell rescue, `max_tokens=8192` whenever `thinking` is enabled (`effort="low"` default on `DS`), HTTPS proxy/timezone preflight & `asyncio` proxy bridge preserved. | Planner payload inspection + unit suite regression (`131+` existing tests). |
| **Rule #10: Input OCR/Out-of-Box Ban, Destructive Veto & Zero PII** | `is_text_input=True` never calls `local_ocr_snap`; `refine_text_input_box` & `probe_ibeam_input_focus` stay strictly inside `box_01`; `check_destructive_click_veto` runs before every XTEST click (including compound sub-actions) and never caches vetoed coords; zero PII in `__public__` & `rescue_motor_telemetry`. | Dedicated adversarial tests in `test_apex_grounding.py` & `test_apex_harness.py`. |
| **Live NL `bench_long.py` (`n >= 5`) Gate** | Consecutive un-cherry-picked runs on `nl-hostdzire-hath`: success rate `>= 80%` (targeting `5/5 = 100%`), billable tokens `<= 30,000` (beating `v1.4` `27.3K` cold / `23.0K` `VSCR` baseline), `unfocused_typing == 0`, and `:8770` / `:8775` production isolation 100% intact. | Independent SSH audit by `redteam-judge` over raw `bench_apex_*.jsonl` & screenshots. |
