"""Pure-blood DeepSeek vision planner (Anthropic Messages + OpenAI dual protocol, >95% KV-Cache prefix).

Key architectural guarantees:
1. STRICT APPEND-ONLY TEXT PREFIX: `system` (100% static) -> `messages[0]` (read-only goal + initial sheet)
   -> deterministic append-only step lines (never sliding-window sliced!).
2. IMAGE AT THE VERY END ONLY: the single downscaled `<=1024x600` JPEG block is placed as the LAST block
   of the LAST user message so every preceding text token hits DeepSeek's 0.1x prefix KV cache.
3. MERGED STATE & COARSE BOX: emits `approx_box` [0-1000], `is_text_input`, `screen_state`, and
   `last_effect_ok` in the same turn, eliminating separate state/effect round-trips.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import time
from typing import Any

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from .pixels import prepare_planner_jpeg

ANTHROPIC_API = "https://api.deepseek.com/anthropic/v1/messages"
OPENAI_API = "https://api.deepseek.com/v1/chat/completions"
FILES_API = "https://api.deepseek.com/files"


def _session() -> requests.Session:
    s = requests.Session()
    retry = Retry(
        total=3,
        backoff_factor=0.5,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=("POST", "GET"),
    )
    adapter = HTTPAdapter(max_retries=retry, pool_connections=16, pool_maxsize=32)
    s.mount("https://", adapter)
    s.mount("http://", adapter)
    return s


def _first_json(text: str) -> Any:
    """Extract the first complete JSON object from model output (tolerates trailing commentary)."""
    dec = json.JSONDecoder()
    i = 0
    while True:
        j = text.find("{", i)
        if j < 0:
            return None
        try:
            obj, _ = dec.raw_decode(text, j)
            return obj
        except json.JSONDecodeError:
            i = j + 1


SYSTEM = """You are the pure-vision brain of a Linux desktop & browser computer-use agent.
You ONLY observe the current screen image and act through physical mouse/keyboard. Never assume DOM/CDP access.

Return EXACTLY ONE JSON object and nothing else.
Every response may carry `screen_state` ("normal" | "login_form" | "captcha_or_2fa" | "risk_action" | "error")
and `last_effect_ok` (boolean). Distinguish fillable `login_form` from blocking `captcha_or_2fa`!

Allowed actions:
{"type":"click","target":"<concise visual description>","approx_box":[left,top,right,bottom],"button":"left","clicks":1,"clear_first":false,"is_text_input":false,"note":"<optional short fact/code read on current screen to carry across tabs>","screen_state":"normal"}
  - `approx_box` uses normalized 0..1000 screen coordinates [x1,y1,x2,y2]. Set `"is_text_input":true` when clicking a text field/search bar; optional `"button":"left"|"right"`, `"clicks":1|2|3`, `"clear_first":true`.
{"type":"hover","target":"<element to hover>","approx_box":[left,top,right,bottom],"screen_state":"normal"}
{"type":"double_click","target":"<element to double-click>","approx_box":[left,top,right,bottom],"screen_state":"normal"}
{"type":"right_click","target":"<element to context-click>","approx_box":[left,top,right,bottom],"screen_state":"normal"}
{"type":"drag","target":"<drag description>","from_box":[left,top,right,bottom],"to_box":[left,top,right,bottom],"screen_state":"normal"}
{"type":"type","text":"<UTF-8 text (Chinese/Emoji/English all supported) into focused field>","clear_first":false,"screen_state":"normal"}
  - Set `"clear_first":true` ONLY when the input visibly already contains text to overwrite; leave `false` on empty/placeholder fields so Ctrl+A never selects page text!
{"type":"type_secret","field":"<username | password | custom_secret_key>","clear_first":false,"screen_state":"login_form"}
  - Blindly type a host-vaulted credential into the currently focused input field (0 plaintext in prompt/clipboard). Click the input field with `"is_text_input":true` first! ONLY call `type_secret` when `BOUND CREDENTIAL VAULT` is present in context; when literal email/username/password strings are provided directly in the goal/task text, ALWAYS use `{"type":"type","text":"..."}` directly (never `type_secret`)!
{"type":"type_totp","clear_first":false,"screen_state":"normal"}
  - Generate and type a live 6-digit RFC 6238 Authenticator 2FA TOTP code from the host CredentialVault into the focused 2FA field.
{"type":"file_dialog_pick","filenames":["<staged_filename_in_workspace_media>"],"screen_state":"normal"}
  - When an OS/GTK file chooser dialog is open, select 1 or multiple staged files from `/workspace/media/` safely in one dialog pass.
{"type":"await_ready","target":"<disabled/uploading button or progress area>","approx_box":[left,top,right,bottom],"timeout_s":60,"screen_state":"normal"}
  - Wait locally in 0 Tokens while a video/image upload or processing spinner finishes until `target` becomes chromatically enabled or ready (ONLY use after starting a file upload or visible spinner — NEVER on a static page or consent/cookie modal!).
{"type":"press","key":"<Enter | Tab | Esc | ctrl+l | ctrl+c | ctrl+v ...>","screen_state":"normal"}
{"type":"scroll","dy":<vertical pixels, positive=down, negative=up>,"dx":<optional horizontal pixels, positive=right, negative=left>,"approx_box":[left,top,right,bottom],"screen_state":"normal"}
  - Pass `approx_box` of the target pane/modal to position cursor inside dual-pane scrollable containers before scrolling.
{"type":"zoom","approx_box":[left,top,right,bottom],"screen_state":"normal"}
  - Request a lossless native-resolution crop with a 0..1000 coordinate ruler on the next turn to inspect dense/tiny UI before clicking.
{"type":"run_code","code":"<safe short python using desk.click/click_box/hover/double_click/right_click/drag/move/type_text/clear_focused_input/press/scroll/wait/wait_change/read_clipboard>"}
{"type":"await_otp","sender_hint":"<optional sender domain/brand>","auto_type":true,"screen_state":"normal"}
  - Fetch email OTP / verification link from the host-side read-only mailbox vault and (when `auto_type`:true) type the OTP into the focused input field automatically.
{"type":"call_skill","skill":"<verified_micro_skill_name>","args":{},"anchor_box":[left,top,right,bottom],"screen_state":"normal"}
  - Execute a 0-Token verified micro-skill listed in SITE ATLAS (pass optional 0..1000 `anchor_box` of the target card/row and `args` matching the skill signature).
{"type":"checkpoint","id":<N>,"screen_state":"normal"}
{"type":"search","query":"<web query>"}
{"type":"fetch","url":"https://..."}
{"type":"reset"}
{"type":"done","result":<optional JSON matching requested schema>,"evidence":"<where on screen/clipboard>","screen_state":"normal"}

Compound static-form/search micro-chains (1 LLM turn instead of 4-5):
{"actions":[<act1>,<act2>,...],"screen_state":"normal"}
  - When interacting with a static form or search bar ALREADY visible on the current screenshot, you may return `{"actions":[...]}` with 2..4 deterministic sub-steps (or up to 5 atomic steps when pairing `click` with `"is_text_input":true` + `type`/`type_secret` + submit, e.g. `[click Email, type email, click Password, type password, click Login]` or `[click Search input, type query, click Search button]`).
  - Every `click` in `actions` MUST target an element visible right now with its own `approx_box` [0..1000] and `"is_text_input":true` for editable fields. STOP the `actions` array immediately at any action that navigates to a new page, opens a modal/dropdown, or needs visual confirmation!

Rules:
- Never emit a `wait` action; the local 120ms spindle automatically detects UI settle.
- If `screen_state` is `"captcha_or_2fa"` (CAPTCHA, slider puzzle, QR login wall, SMS challenge), do NOT guess or click randomly; emit `{"type":"reset","screen_state":"captcha_or_2fa"}` so a human rescue link can solve it. (Exception: if `totp` is listed in BOUND CREDENTIAL VAULT for an Authenticator 6-digit code box, click the input and use `type_totp`; for email OTP codes when a mailbox is bound, focus the code field and use `await_otp` first.)
- When extracting exact post/item URLs not fully visible in pixels, click Share -> Copy Link (or `ctrl+l` then `ctrl+c`); the runtime appends `[clipboard=...]` to your step log. Never invent URLs!
- If a modal, confirmation popup (e.g. "Added!" -> "View Cart" / "Continue Shopping"), cookie banner, or ad/promo overlay (e.g. sale banner) is visible or blocks background clicks (`changed=False`), interact with or dismiss the overlay (click X/Close/View Cart or press `Esc`) BEFORE retrying background links.
- As soon as the screen visibly satisfies all goal requirements (especially when `[TERMINAL_CUE_DETECTED: ...]` appears in your step log), emit `{"type":"done",...}` immediately without extra verification clicks or scrolling.
- Never log out, delete accounts, or submit payments unless explicitly instructed.
- Never re-click the exact same `approx_box` after `changed=False`; shift coordinates, use `zoom`, or switch to keyboard (`Tab`/`Arrow`/`Enter`).
- Toggle/switch/checkbox completion: when an active highlight turns gray/white/muted or its dependent panel disappears/appears, treat the toggle as succeeded and do not click it again.
- When a step outcome reports `wait=animating`, the UI is still loading or transitioning; avoid blindly repeating the same click on the next turn.
- When a TASK SHEET is active, focus strictly on the current milestone before advancing.
"""


def format_readonly_initial_sheet(sheet: dict | None) -> str:
    """Immutable initial task sheet string for `messages[0]` so milestone advances never invalidate prefix cache."""
    if not sheet or not sheet.get("checkpoints"):
        return ""
    lines = ["INITIAL TASK SHEET (milestones in order; progress is tracked in the append-only step log):"]
    for idx, cp in enumerate(sheet.get("checkpoints") or [], start=1):
        title = cp.get("title") or ""
        done_when = cp.get("done_when") or ""
        suffix = f" (done when: {done_when})" if done_when else ""
        lines.append(f"  {idx}. {title}{suffix}")
    return "\n".join(lines)


def compact_step_line(entry: dict) -> str:
    """Deterministic 1-line pure-text digest of a completed step (strips bloated grounding tries/boxes)."""
    step_no = entry.get("step", "?")
    act = entry.get("action") or {}
    kind = act.get("type", "?")
    detail = ""
    if kind in ("click", "hover", "double_click", "right_click"):
        detail = f" target={json.dumps(str(act.get('target') or '')[:64], ensure_ascii=False)}"
        if kind == "click":
            if str(act.get("button") or "left").lower() in ("right", "3"):
                detail += " btn=right"
            if int(act.get("clicks") or 1) > 1:
                detail += f" clicks={int(act['clicks'])}"
        if act.get("clear_first"):
            detail += " clear=True"
    elif kind == "drag":
        detail = f" from={act.get('from_box')} to={act.get('to_box')}"
    elif kind == "type":
        detail = f" text={json.dumps(str(act.get('text') or '')[:48], ensure_ascii=False)}"
        if act.get("clear_first"):
            detail += " clear=True"
    elif kind == "type_secret":
        detail = f" field={json.dumps(str(act.get('field') or 'password')[:32], ensure_ascii=False)}"
        if act.get("clear_first"):
            detail += " clear=True"
    elif kind == "type_totp":
        if act.get("clear_first"):
            detail += " clear=True"
    elif kind == "file_dialog_pick":
        f_list = act.get("filenames") or ([act.get("media_slot") or act.get("path")] if (act.get("media_slot") or act.get("path")) else [])
        detail = f" files={json.dumps(list(f_list), ensure_ascii=False)[:80]}"
    elif kind == "await_ready":
        detail = f" target={json.dumps(str(act.get('target') or '')[:48], ensure_ascii=False)}"
        if act.get("approx_box"):
            detail += f" box={act.get('approx_box')}"
    elif kind == "press":
        detail = f" key={act.get('key')}"
    elif kind == "scroll":
        detail = f" dy={act.get('dy', 0)}"
        if act.get("dx"):
            detail += f" dx={act.get('dx')}"
        if act.get("approx_box"):
            detail += f" box={act.get('approx_box')}"
    elif kind == "zoom":
        detail = f" box={act.get('approx_box') or act.get('box')}"
    elif kind in ("checkpoint", "done"):
        detail = f" id={act.get('id', '')}"
    elif kind in ("search", "fetch"):
        detail = f" q={str(act.get('query') or act.get('url') or '')[:60]}"
    elif kind == "await_otp":
        detail = f" hint={json.dumps(str(act.get('sender_hint') or '')[:40], ensure_ascii=False)}"
    elif kind == "call_skill":
        detail = f" skill={json.dumps(str(act.get('skill') or '')[:48], ensure_ascii=False)}"
    elif kind == "batch_interrupted":
        detail = (
            f" reason={json.dumps(str(act.get('reason') or 'overlay')[:40])}"
            f" dropped={json.dumps(list(act.get('dropped_actions') or [])[:6])}"
        )

    if act.get("note"):
        detail += f" note={json.dumps(str(act.get('note') or '')[:96], ensure_ascii=False)}"
    out = entry.get("outcome") or {}
    flags = [f"changed={bool(out.get('changed', False))}"]
    if str(out.get("wait_status") or "") == "animating":
        flags.append("wait=animating")
    if out.get("interrupted"):
        flags.append(f"interrupted={json.dumps(str(out['interrupted'])[:36])}")
    if out.get("committed_subactions"):
        flags.append(f"committed={json.dumps(list(out['committed_subactions'])[:6], ensure_ascii=False)[:96]}")
    if out.get("reflex_ops") is not None:
        flags.append(f"reflex_ops={int(out['reflex_ops'])}")
    if out.get("otp_filled"):
        flags.append("otp_filled=True")
    if out.get("secret_filled"):
        flags.append("secret_filled=True")
    if out.get("totp_filled"):
        flags.append("totp_filled=True")
    if out.get("picked_files"):
        flags.append(f"picked={len(out['picked_files'])}")
    if out.get("ready") is not None:
        flags.append(f"ready={bool(out['ready'])}")
    if out.get("otp_code"):
        flags.append(f"otp_code={json.dumps(str(out['otp_code'])[:12])}")
    if out.get("verify_url"):
        flags.append(f"verify_url={json.dumps(str(out['verify_url'])[:140])}")
    if out.get("clipboard"):
        flags.append(f"clipboard={json.dumps(str(out['clipboard'])[:140], ensure_ascii=False)}")
    if out.get("win"):
        flags.append(f"[win={json.dumps(str(out['win'])[:48], ensure_ascii=False)}]")
    if out.get("new_windows"):
        nw_safe = [re.sub(r"[^A-Za-z0-9_.\-]", "", str(c))[:32] for c in list(out["new_windows"])[:3]]
        nw_safe = [c for c in nw_safe if c]
        if nw_safe:
            flags.append(f"new_win={json.dumps(nw_safe, ensure_ascii=False)[:80]}")
    if out.get("zoom_box"):
        flags.append(f"zoom_box={out['zoom_box']}")
    if out.get("quarantined_downloads"):
        flags.append(f"quarantined={json.dumps(out['quarantined_downloads'], ensure_ascii=False)[:80]}")
    if out.get("sheet_status"):
        flags.append(f"sheet={out['sheet_status']}")
    if out.get("done_reason"):
        flags.append(f"note={str(out['done_reason'])[:90]}")
    if out.get("results"):
        flags.append(f"search={json.dumps(out['results'], ensure_ascii=False)[:240]}")
    if out.get("content"):
        flags.append(f"fetch={json.dumps(str(out['content'])[:240], ensure_ascii=False)}")
    if out.get("blocked") and not out.get("error"):
        flags.append(f"blocked={str(out['blocked'])[:60]}")
    if out.get("error"):
        flags.append(f"err={str(out['error'])[:80]}")
    if out.get("terminal_cue"):
        flags.append(f"[TERMINAL_CUE_DETECTED: {str(out['terminal_cue'])[:140]}]")
    return f"S{step_no}: {kind}{detail} -> {' '.join(flags)}"


_COMPOUND_INPUT_HINT_RE = re.compile(
    r"(input|field|textbox|textarea|search|email|username|password|title|comment|reply|placeholder|"
    r"输入框|搜索框|邮箱|密码|标题|正文|评论)",
    re.IGNORECASE,
)


def extract_planned_actions(
    obj: Any,
    *,
    max_general: int = 4,
    max_form_pairs: int = 5,
) -> list[dict[str, Any]]:
    """Normalize single action OR compound `{\"actions\": [...]}` / `{\"steps\": [...]}` with 4/5 safety cap."""
    if not isinstance(obj, dict):
        return []
    raw_list = obj.get("actions") if isinstance(obj.get("actions"), list) else obj.get("steps")
    top_state = obj.get("screen_state")
    if isinstance(raw_list, list):
        acts = [dict(x) for x in raw_list if isinstance(x, dict) and x.get("type")]
    elif obj.get("type"):
        tail = obj.get("_compound_tail")
        head = {k: v for k, v in obj.items() if k != "_compound_tail"}
        acts = [head]
        if isinstance(tail, list):
            acts.extend(dict(x) for x in tail if isinstance(x, dict) and x.get("type"))
    else:
        return []
    if not acts:
        return []
    if top_state and not acts[0].get("screen_state"):
        acts[0]["screen_state"] = top_state

    # Truncate right after any terminal / inspection action so nothing runs blindly past `done`/`reset`/`zoom`
    bounded: list[dict[str, Any]] = []
    for a in acts:
        bounded.append(a)
        if str(a.get("type") or "") in ("done", "reset", "zoom"):
            break

    has_input_type_pair = False
    for idx in range(len(bounded) - 1):
        a_cur = bounded[idx]
        a_nxt = bounded[idx + 1]
        is_inp = a_cur.get("type") == "click" and (
            a_cur.get("is_text_input") is True
            or bool(_COMPOUND_INPUT_HINT_RE.search(str(a_cur.get("target") or "")))
        )
        if is_inp and str(a_nxt.get("type") or "") in ("type", "type_secret", "type_totp"):
            has_input_type_pair = True
            break

    cap = max(1, int(max_form_pairs if has_input_type_pair else max_general))
    return bounded[:cap]


def summarize_archived_dead_ends(entries: list[dict], *, max_items: int = 5) -> str:
    """Extract deterministic 1-line blacklist of failed/vetoed spatial actions from archived prefix steps.

    Computed solely from immutable `history[:archived_count]`, preserving 100% byte-identical prefix
    across all subsequent turns (`step >= fold_boundary + 1`) while preventing step 35+ from retrying
    dead buttons or vetoed coordinates already falsified in steps 0..19.
    """
    seen: list[str] = []
    seen_set: set[str] = set()
    track_kinds = frozenset({
        "click", "double_click", "right_click", "hover", "drag",
        "press", "call_skill", "type_secret", "type_totp", "await_ready",
    })
    for entry in entries:
        act = entry.get("action") or {}
        out = entry.get("outcome") or {}
        kind = str(act.get("type") or "")
        if kind not in track_kinds:
            continue
        failed = (not bool(out.get("changed", False))) or bool(out.get("error")) or bool(out.get("vetoed"))
        if not failed:
            continue
        label = str(act.get("target") or act.get("skill") or act.get("key") or act.get("field") or "").strip()[:40]
        box = act.get("approx_box") or act.get("anchor_box") or act.get("box")
        box_str = ""
        if isinstance(box, (list, tuple)) and len(box) == 4:
            try:
                box_str = f"@{[int(round(float(v))) for v in box]}"
            except (TypeError, ValueError):
                box_str = ""
        err = str(out.get("error") or ("no_change" if not out.get("changed", False) else "failed")).strip()[:36]
        item = f"{kind}({json.dumps(label, ensure_ascii=False)}{box_str} -> {err})"
        if item not in seen_set:
            seen_set.add(item)
            seen.append(item)
            if len(seen) >= max_items:
                break
    return "; ".join(seen)


def build_append_only_blocks(
    goal: str,
    history: list[dict],
    *,
    initial_sheet: dict | None = None,
    current_sheet: dict | None = None,
    hint: str = "",
    result_schema: dict | None = None,
    tenant_context: str = "",
    site_atlas: str = "",
    tail_instruction: str = "Return the next JSON action only.",
    fold_boundary: int = 40,
    ruler_hint: bool = False,
) -> tuple[str, list[str], str]:
    """Produce byte-stable prefix chunks so step `k` shares 100% of step `k-1`'s leading tokens.

    Returns `(anchor_block, step_chunks, dynamic_tail_before_image)`:
      - `anchor_block`: immutable site atlas + tenant memory + goal + schema + initial sheet
        (`SITE ATLAS` & `TENANT MEMORY` sit BEFORE `TASK:` so heterogeneous tasks on the same site
        share Turn-0 prefix KV-cache blocks!)
      - `step_chunks`: append-only list of completed step lines (grouped in fixed blocks of 4 steps
        so Anthropic/DeepSeek multi-block prefix cache locks onto every completed 4-step boundary;
        only folds once if history exceeds `fold_boundary=40` steps).
      - `dynamic_tail_before_image`: active milestone pointer + hint + instruction placed right before
        the final screenshot block.
    """
    anchor_parts: list[str] = []
    if ruler_hint:
        anchor_parts.append(
            "SCREEN RULER: top/left translucent edge ticks on the screenshot mark normalized 0..1000 screen coordinates "
            "(x=left->right, y=top->bottom)."
        )
    if site_atlas and site_atlas.strip():
        anchor_parts.append("SITE ATLAS:\n" + site_atlas.strip())
    if tenant_context and tenant_context.strip():
        anchor_parts.append("TENANT MEMORY & GUARDRAILS:\n" + tenant_context.strip())
    anchor_parts.append(f"TASK: {goal}")
    if result_schema:
        anchor_parts.append("REQUIRED RESULT JSON SCHEMA ON DONE: "
                            + json.dumps(result_schema, ensure_ascii=False, sort_keys=True))
    init_sh = format_readonly_initial_sheet(initial_sheet)
    if init_sh:
        anchor_parts.append(init_sh)
    anchor_block = "\n".join(anchor_parts)

    lines = [compact_step_line(e) for e in history]
    if len(lines) > fold_boundary:
        # Deterministic fixed-point archive at step 20 so steps 20..40+ remain byte-stable,
        # carrying forward falsified dead-end targets/boxes so late steps never repeat early misclicks!
        archived_count = 20
        head_digest = f"STEPS 0..19 ARCHIVED ({archived_count} completed actions)."
        dead_digest = summarize_archived_dead_ends(history[:archived_count])
        if dead_digest:
            head_digest += f" VERIFIED DEAD-ENDS IN 0..19 (do NOT retry same target/box): {dead_digest}"
        rem_lines = [head_digest] + lines[archived_count:]
    else:
        rem_lines = lines

    # Group into immutable 4-line blocks so previously emitted blocks never mutate byte-for-byte
    step_chunks: list[str] = []
    for i in range(0, len(rem_lines), 4):
        chunk = "\n".join(rem_lines[i:i + 4])
        step_chunks.append(chunk)

    tail_parts: list[str] = []
    if current_sheet and current_sheet.get("checkpoints"):
        # If sheet was generated or repaired mid-run, render milestones in tail so `anchor_block` stays 100% immutable!
        init_cps = (initial_sheet or {}).get("checkpoints") if initial_sheet else None
        cur_cps = current_sheet.get("checkpoints") or []
        if init_cps is None or len(init_cps) != len(cur_cps) or any(
            (a.get("title") != b.get("title")) for a, b in zip(init_cps, cur_cps)
        ):
            sheet_lines = ["ACTIVE TASK SHEET (follow milestones in order):"]
            for idx, cp in enumerate(cur_cps, start=1):
                st = cp.get("status") or "pending"
                mark = "x" if st == "done" else (">" if st == "in_progress" else " ")
                dw = f" (done_when: {cp.get('done_when')})" if cp.get("done_when") else ""
                sheet_lines.append(f"  [{mark}] {idx}. {cp.get('title', '')}{dw}")
            tail_parts.append("\n".join(sheet_lines))

        cur_id = current_sheet.get("current")
        for cp in cur_cps:
            if cp.get("id") == cur_id or cp.get("status") == "in_progress":
                tail_parts.append(f"ACTIVE MILESTONE #{cp.get('id')}: {cp.get('title')} "
                                  f"(done_when: {cp.get('done_when', '')})")
                break
        else:
            tail_parts.append("ALL MILESTONES COMPLETE: verify final goal on screen and emit done.")
    if hint:
        tail_parts.append(f"SUPERVISOR HINT: {hint}")
    tail_parts.append(tail_instruction)
    return anchor_block, step_chunks, "\n".join(tail_parts)


class DeepSeekPlanner:
    def __init__(
        self,
        api_key: str | None = None,
        model: str = "deepseek-flash",
        timeout: float = 120.0,
        reasoning_effort: str | None = None,
        protocol: str | None = None,
        use_tools: bool | None = None,
        use_files_api: bool | None = None,
        max_image_width: int = 1024,
        jpeg_quality: int = 78,
        planner_ruler: bool | None = None,
    ):
        self.api_key = api_key or os.environ.get("DEEPSEEK_API_KEY") or self._from_credentials()
        if not self.api_key:
            raise RuntimeError("DEEPSEEK_API_KEY not set")
        self.model = model
        self.timeout = timeout
        self.reasoning_effort = reasoning_effort or os.environ.get("SKY_DEEPSEEK_EFFORT", "low")
        self.protocol = (protocol or os.environ.get("SKY_DEEPSEEK_PROTOCOL", "anthropic")).lower()
        self.session = _session()
        self.usage = {
            "input_tokens": 0,
            "uncached_input_tokens": 0,
            "output_tokens": 0,
            "cache_read_input_tokens": 0,
            "calls": 0,
            "plan_calls": 0,
            "off_plan_calls": 0,
            "thinking_plan_calls": 0,
            "helper_calls": 0,
            "plan_input_tokens": 0,
            "plan_cache_read_tokens": 0,
            "truncated_rescues": 0,
        }
        self.use_tools = (os.environ.get("SKY_USE_TOOLS", "0") == "1") if use_tools is None else use_tools
        self.use_files_api = (os.environ.get("SKY_USE_FILES_API", "0") == "1") if use_files_api is None else use_files_api
        self.max_image_width = max_image_width
        self.jpeg_quality = jpeg_quality
        self.planner_ruler = (
            (os.environ.get("SKY_PLANNER_RULER", "0") == "1")
            if planner_ruler is None
            else bool(planner_ruler)
        )
        self._file_cache: dict[str, str] = {}
        self._initial_sheet_memo: dict[str, dict | None] = {}

    @staticmethod
    def _from_credentials() -> str | None:
        p = os.path.expanduser("~/.dsh/.credentials.yaml")
        try:
            with open(p, encoding="utf-8") as fh:
                for line in fh:
                    m = re.match(r"\s*DEEPSEEK_API_KEY:\s*(\S+)", line)
                    if m:
                        return m.group(1).strip("'\"")
        except OSError:
            pass
        return None

    def _headers_anthropic(self) -> dict[str, str]:
        h = {
            "content-type": "application/json",
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
        }
        if self.use_files_api:
            h["anthropic-beta"] = "files-api-2025-04-14"
        return h

    def _headers_openai(self) -> dict[str, str]:
        return {
            "content-type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
        }

    def _normalize_frame(self, frame: bytes, *, ruler: bool = False) -> bytes:
        return prepare_planner_jpeg(
            frame,
            max_width=self.max_image_width,
            quality=self.jpeg_quality,
            ruler=ruler,
        )

    def _upload_cached(self, frame_jpeg: bytes) -> str | None:
        h = hashlib.sha1(frame_jpeg).hexdigest()
        if h in self._file_cache:
            return self._file_cache[h]
        try:
            r = self.session.post(
                FILES_API,
                headers={"Authorization": "Bearer " + self.api_key},
                files={"file": ("frame.jpg", frame_jpeg, "image/jpeg")},
                data={"purpose": "user_data"},
                timeout=30,
            )
            r.raise_for_status()
            fid = (r.json() or {}).get("id")
            if fid:
                self._file_cache[h] = fid
                if len(self._file_cache) > 64:
                    self._file_cache = dict(list(self._file_cache.items())[-64:])
            return fid
        except Exception:  # noqa: BLE001
            return None

    def _image_block_anthropic(self, frame: bytes, *, ruler: bool = False) -> dict[str, Any]:
        jpeg = self._normalize_frame(frame, ruler=ruler)
        if self.use_files_api:
            fid = self._upload_cached(jpeg)
            if fid:
                return {"type": "image", "source": {"type": "file", "file_id": fid}}
        return {
            "type": "image",
            "source": {
                "type": "base64",
                "media_type": "image/jpeg",
                "data": base64.b64encode(jpeg).decode("ascii"),
            },
        }

    def _image_block_openai(self, frame: bytes, *, ruler: bool = False) -> dict[str, Any]:
        jpeg = self._normalize_frame(frame, ruler=ruler)
        b64 = base64.b64encode(jpeg).decode("ascii")
        return {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}

    def build_messages_payload(
        self,
        goal: str,
        frame: bytes,
        history: list[dict],
        *,
        sheet: dict | None = None,
        hint: str = "",
        result_schema: dict | None = None,
        tenant_context: str = "",
        site_atlas: str = "",
        tail_instruction: str = "Return the next JSON action only.",
        extra_frame: bytes | None = None,
        task_key: str | None = None,
    ) -> list[dict[str, Any]]:
        """Construct protocol-specific `messages` with strict Append-Only text prefix + trailing image(s)."""
        memo_k = f"{task_key}||{goal}" if task_key is not None else goal
        if len(history) == 0 or memo_k not in self._initial_sheet_memo:
            self._initial_sheet_memo[memo_k] = json.loads(json.dumps(sheet)) if sheet else None
            if len(self._initial_sheet_memo) > 64:
                oldest_k = next(iter(self._initial_sheet_memo))
                if oldest_k != memo_k:
                    self._initial_sheet_memo.pop(oldest_k, None)
        init_sheet = self._initial_sheet_memo.get(memo_k)

        anchor, step_chunks, tail = build_append_only_blocks(
            goal,
            history,
            initial_sheet=init_sheet,
            current_sheet=sheet,
            hint=hint,
            result_schema=result_schema,
            tenant_context=tenant_context,
            site_atlas=site_atlas,
            tail_instruction=tail_instruction,
            ruler_hint=self.planner_ruler,
        )

        if self.protocol == "openai":
            content: list[dict[str, Any]] = [{"type": "text", "text": anchor}]
            for ch in step_chunks:
                content.append({"type": "text", "text": ch})
            content.append({"type": "text", "text": tail})
            if extra_frame is not None:
                content.append(self._image_block_openai(extra_frame, ruler=False))
            content.append(self._image_block_openai(frame, ruler=self.planner_ruler))
            return [
                {"role": "system", "content": SYSTEM},
                {"role": "user", "content": content},
            ]

        # Anthropic Messages format: ALL immutable text blocks FIRST, image block STRICTLY LAST!
        content_a: list[dict[str, Any]] = [{"type": "text", "text": anchor}]
        for ch in step_chunks:
            content_a.append({"type": "text", "text": ch})
        content_a.append({"type": "text", "text": tail})
        if extra_frame is not None:
            content_a.append(self._image_block_anthropic(extra_frame, ruler=False))
        content_a.append(self._image_block_anthropic(frame, ruler=self.planner_ruler))
        return [{"role": "user", "content": content_a}]

    def _record_usage_anthropic(
        self,
        u: dict | None,
        *,
        add_call: bool = True,
        call_kind: str = "plan",
        thinking_on: bool | None = None,
    ) -> None:
        """Record Anthropic Messages usage (`u['input_tokens']` is uncached-only; sum total input tokens)."""
        u = u or {}
        uncached = int(u.get("input_tokens", 0) or 0)
        cache_read = int(u.get("cache_read_input_tokens", 0) or 0)
        cache_create = int(u.get("cache_creation_input_tokens", 0) or 0)
        tot_in = uncached + cache_read + cache_create
        self.usage["uncached_input_tokens"] = int(self.usage.get("uncached_input_tokens", 0)) + uncached
        self.usage["input_tokens"] += tot_in
        self.usage["output_tokens"] += int(u.get("output_tokens", 0) or 0)
        self.usage["cache_read_input_tokens"] += cache_read
        if call_kind == "plan":
            self.usage["plan_input_tokens"] = int(self.usage.get("plan_input_tokens", 0)) + tot_in
            self.usage["plan_cache_read_tokens"] = int(self.usage.get("plan_cache_read_tokens", 0)) + cache_read
        if add_call:
            self.usage["calls"] += 1
            if call_kind == "helper":
                self.usage["helper_calls"] = int(self.usage.get("helper_calls", 0)) + 1
            else:
                self.usage["plan_calls"] = int(self.usage.get("plan_calls", 0)) + 1
                if thinking_on is True:
                    self.usage["thinking_plan_calls"] = int(self.usage.get("thinking_plan_calls", 0)) + 1
                elif thinking_on is False:
                    self.usage["off_plan_calls"] = int(self.usage.get("off_plan_calls", 0)) + 1

    def _record_usage_openai(
        self,
        u: dict | None,
        *,
        add_call: bool = True,
        call_kind: str = "plan",
        thinking_on: bool | None = None,
    ) -> None:
        u = u or {}
        prompt_tok = int(u.get("prompt_tokens", 0) or 0)
        cached = u.get("prompt_cache_hit_tokens")
        if cached is None:
            cached = (u.get("prompt_tokens_details") or {}).get("cached_tokens", 0)
        cached_i = int(cached or 0)
        self.usage["input_tokens"] += prompt_tok
        self.usage["uncached_input_tokens"] = int(self.usage.get("uncached_input_tokens", 0)) + max(0, prompt_tok - cached_i)
        self.usage["output_tokens"] += int(u.get("completion_tokens", 0) or 0)
        self.usage["cache_read_input_tokens"] += cached_i
        if call_kind == "plan":
            self.usage["plan_input_tokens"] = int(self.usage.get("plan_input_tokens", 0)) + prompt_tok
            self.usage["plan_cache_read_tokens"] = int(self.usage.get("plan_cache_read_tokens", 0)) + cached_i
        if add_call:
            self.usage["calls"] += 1
            if call_kind == "helper":
                self.usage["helper_calls"] = int(self.usage.get("helper_calls", 0)) + 1
            else:
                self.usage["plan_calls"] = int(self.usage.get("plan_calls", 0)) + 1
                if thinking_on is True:
                    self.usage["thinking_plan_calls"] = int(self.usage.get("thinking_plan_calls", 0)) + 1
                elif thinking_on is False:
                    self.usage["off_plan_calls"] = int(self.usage.get("off_plan_calls", 0)) + 1

    def _resolve_plan_effort(self, effort: str | None = None, *, hint: str = "") -> str:
        """Resolve effective reasoning effort (`adaptive` -> `off` on smooth turns, `low` on recovery hints)."""
        if effort is not None:
            return str(effort).lower()
        base = str(self.reasoning_effort or "low").lower()
        if base == "adaptive":
            return "low" if bool(hint and hint.strip()) else "off"
        return base

    def _apply_effort_anthropic(self, body: dict[str, Any], effort: str | None) -> None:
        eff = (effort if effort is not None else (self.reasoning_effort or "")).lower()
        if eff == "adaptive":
            eff = "off"
        if eff in ("off", "none", "disabled"):
            body["thinking"] = {"type": "disabled"}
        elif eff in ("low", "medium", "high", "max"):
            body["thinking"] = {"type": "enabled"}
            body["output_config"] = {"effort": "low" if eff == "medium" else eff}

    def _rescue_truncated_json(
        self,
        messages: list[dict[str, Any]],
        *,
        system: str,
        reasoning_text: str,
        partial_text: str,
    ) -> str:
        """0.4s off-thinking 512-Token JSON rescue when thinking exhausts `max_tokens` before closing JSON.

        Keeps `system` and `messages` 100% unchanged at the front so DeepSeek's hot prefix KV cache
        hits at `0.1x` cost instead of re-running an expensive 8192-token thinking pass.
        """
        draft_tail = (reasoning_text[-2000:] if reasoning_text else "").strip()
        if partial_text:
            draft_tail = f"{draft_tail}\nPartial output: {partial_text[:400]}".strip()
        assistant_draft = (
            f"[Truncated reasoning draft]:\n{draft_tail}"
            if draft_tail
            else "[Reasoning hit output token limit before emitting JSON]"
        )
        rescue_prompt = (
            "Your previous thinking pass hit max_tokens before closing the JSON object. "
            "Based on your draft reasoning above and the screen, output ONLY the final valid JSON object now."
        )
        rescue_msgs = [
            *messages,
            {"role": "assistant", "content": assistant_draft},
            {"role": "user", "content": rescue_prompt},
        ]
        try:
            rescued = self._chat_messages(
                rescue_msgs,
                system=system,
                effort="off",
                max_tokens=512,
                expect_json=False,
                _allow_rescue=False,
            )
        except Exception:  # noqa: BLE001
            return ""
        if _first_json(rescued) is not None:
            self.usage["truncated_rescues"] = int(self.usage.get("truncated_rescues", 0)) + 1
            return rescued
        return ""

    def _post_json_with_retry(
        self,
        url: str,
        *,
        headers: dict[str, str],
        json_body: dict[str, Any],
    ) -> dict[str, Any]:
        """Execute POST + full response body `.json()` read with 3-attempt retry on transient TCP / chunk drops."""
        transient_errs = (
            requests.exceptions.ChunkedEncodingError,
            requests.exceptions.ConnectionError,
            requests.exceptions.Timeout,
            requests.exceptions.ContentDecodingError,
        )
        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                r = self.session.post(url, headers=headers, json=json_body, timeout=self.timeout)
                r.raise_for_status()
                return r.json()
            except transient_errs as exc:
                last_exc = exc
                if attempt >= 2:
                    raise
                time.sleep(0.8 * (2 ** attempt))
        if last_exc is not None:
            raise last_exc
        return {}

    def _chat_messages(
        self,
        messages: list[dict[str, Any]],
        *,
        system: str = SYSTEM,
        effort: str | None = None,
        max_tokens: int = 8192,
        expect_json: bool = True,
        _allow_rescue: bool = True,
        call_kind: str = "plan",
    ) -> str:
        eff = (effort if effort is not None else (self.reasoning_effort or "")).lower()
        if eff == "adaptive":
            eff = "off"
        thinking_was_on = eff not in ("off", "none", "disabled")
        track_thinking = thinking_was_on if (call_kind == "plan" and _allow_rescue) else None
        if self.protocol == "openai":
            body_oai: dict[str, Any] = {
                "model": self.model,
                "max_tokens": max_tokens,
                "messages": messages if (messages and messages[0].get("role") == "system")
                else [{"role": "system", "content": system}, *messages],
            }
            if not thinking_was_on:
                body_oai["thinking"] = {"type": "disabled"}
            elif eff in ("low", "medium", "high", "max"):
                body_oai["reasoning_effort"] = "high" if eff == "max" else eff
            data = self._post_json_with_retry(OPENAI_API, headers=self._headers_openai(), json_body=body_oai)
            self._record_usage_openai(data.get("usage"), call_kind=call_kind, thinking_on=track_thinking)
            choices = data.get("choices") or []
            if not choices:
                return ""
            ch0 = choices[0] or {}
            finish_reason = str(ch0.get("finish_reason") or "").lower()
            msg = ch0.get("message") or {}
            content_txt = str(msg.get("content") or "").strip()
            reasoning_txt = str(msg.get("reasoning_content") or msg.get("reasoning") or "").strip()
            if (
                _allow_rescue
                and expect_json
                and thinking_was_on
                and _first_json(content_txt) is None
                and (finish_reason in ("length", "max_tokens") or bool(reasoning_txt))
            ):
                rescued = self._rescue_truncated_json(
                    body_oai["messages"],
                    system=system,
                    reasoning_text=reasoning_txt,
                    partial_text=content_txt,
                )
                if rescued:
                    return rescued
            return content_txt

        body: dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_tokens,
            "system": system,
            "messages": messages,
        }
        self._apply_effort_anthropic(body, effort)
        data = self._post_json_with_retry(ANTHROPIC_API, headers=self._headers_anthropic(), json_body=body)
        self._record_usage_anthropic(data.get("usage"), call_kind=call_kind, thinking_on=track_thinking)
        stop_reason = str(data.get("stop_reason") or "").lower()
        blocks = data.get("content", []) or []
        text_out = "\n".join(c.get("text", "") for c in blocks if c.get("type") == "text").strip()
        thinking_out = "\n".join(str(c.get("thinking") or "") for c in blocks if c.get("type") == "thinking").strip()
        if (
            _allow_rescue
            and expect_json
            and thinking_was_on
            and _first_json(text_out) is None
            and (stop_reason in ("max_tokens", "length") or bool(thinking_out))
        ):
            rescued = self._rescue_truncated_json(
                messages,
                system=system,
                reasoning_text=thinking_out,
                partial_text=text_out,
            )
            if rescued:
                return rescued
        return text_out

    def _chat(self, frame: bytes, text: str, effort: str | None = None, max_tokens: int = 8192) -> str:
        """Single-turn helper: ALWAYS puts text BEFORE image block to preserve system prefix alignment."""
        if self.protocol == "openai":
            msgs = [
                {"role": "system", "content": SYSTEM},
                {"role": "user", "content": [{"type": "text", "text": text}, self._image_block_openai(frame)]},
            ]
        else:
            msgs = [
                {"role": "user", "content": [{"type": "text", "text": text}, self._image_block_anthropic(frame)]},
            ]
        return self._chat_messages(msgs, effort=effort, max_tokens=max_tokens, call_kind="helper")

    def _tool_schema(self) -> list[dict]:
        return [{
            "name": "computer_actions",
            "description": "Take computer actions in order. Call this tool with 1..n steps; the first is next.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "steps": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "type": {"type": "string", "enum": [
                                    "click", "hover", "double_click", "right_click", "drag",
                                    "type", "type_secret", "type_totp", "file_dialog_pick", "await_ready",
                                    "press", "scroll", "zoom", "run_code", "call_skill",
                                    "await_otp", "checkpoint", "reset", "done", "search", "fetch",
                                ]},
                                "target": {"type": "string"},
                                "field": {"type": "string"},
                                "filenames": {"type": "array", "items": {"type": "string"}},
                                "timeout_s": {"type": "number"},
                                "skill": {"type": "string"},
                                "args": {"type": "object"},
                                "anchor_box": {"type": "array", "items": {"type": "number"}},
                                "approx_box": {"type": "array", "items": {"type": "number"}},
                                "box": {"type": "array", "items": {"type": "number"}},
                                "from_box": {"type": "array", "items": {"type": "number"}},
                                "to_box": {"type": "array", "items": {"type": "number"}},
                                "button": {"type": "string"},
                                "clicks": {"type": "integer"},
                                "clear_first": {"type": "boolean"},
                                "is_text_input": {"type": "boolean"},
                                "screen_state": {"type": "string"},
                                "last_effect_ok": {"type": "boolean"},
                                "text": {"type": "string"},
                                "key": {"type": "string"},
                                "dy": {"type": "number"},
                                "dx": {"type": "number"},
                                "code": {"type": "string"},
                                "sender_hint": {"type": "string"},
                                "auto_type": {"type": "boolean"},
                                "id": {"type": "integer"},
                                "query": {"type": "string"},
                                "url": {"type": "string"},
                                "result": {},
                                "evidence": {"type": "string"},
                            },
                            "required": ["type"],
                        },
                    },
                },
                "required": ["steps"],
            },
        }]

    def _chat_tool(self, messages: list[dict[str, Any]], n: int = 1, effort: str | None = None):
        if self.protocol == "openai":
            return None
        body: dict[str, Any] = {
            "model": self.model,
            "max_tokens": 8192,
            "system": SYSTEM + f"\n\nTOOL MODE: call computer_actions with at most {n} steps.",
            "tools": self._tool_schema(),
            "messages": messages,
        }
        eff_tool = self._resolve_plan_effort(effort)
        thinking_tool = eff_tool not in ("off", "none", "disabled")
        self._apply_effort_anthropic(body, eff_tool)
        try:
            data = self._post_json_with_retry(ANTHROPIC_API, headers=self._headers_anthropic(), json_body=body)
        except Exception:  # noqa: BLE001
            return None
        self._record_usage_anthropic(data.get("usage"), call_kind="plan", thinking_on=thinking_tool)
        for c in data.get("content", []):
            if c.get("type") == "tool_use":
                inp = c.get("input") or {}
                if isinstance(inp, dict):
                    acts = extract_planned_actions(
                        inp,
                        max_general=max(int(n), 4),
                        max_form_pairs=max(int(n), 5),
                    )
                    if acts:
                        return acts
        return None

    def plan(
        self,
        goal: str,
        frame: bytes,
        history: list,
        recent_plans: list | None = None,
        sheet: dict | None = None,
        hint: str = "",
        *,
        result_schema: dict | None = None,
        tenant_context: str = "",
        site_atlas: str = "",
        extra_frame: bytes | None = None,
        effort: str | None = None,
    ) -> dict:
        del recent_plans  # Eliminated redundant recent_plans duplication to keep prefix byte-clean
        eff_use = self._resolve_plan_effort(effort, hint=hint)
        msgs = self.build_messages_payload(
            goal, frame, history, sheet=sheet, hint=hint, result_schema=result_schema,
            tenant_context=tenant_context,
            site_atlas=site_atlas,
            tail_instruction="Return the next JSON action only.",
            extra_frame=extra_frame,
        )
        if self.use_tools:
            tc = self._chat_tool(msgs, 5, effort=eff_use)
            if tc:
                return tc[0] if len(tc) == 1 else {**tc[0], "_compound_tail": tc[1:]}
        text = self._chat_messages(msgs, effort=eff_use)
        obj = _first_json(text)
        if not isinstance(obj, dict):
            raise ValueError("no JSON object in planner reply: " + text[:200])
        acts = extract_planned_actions(obj, max_general=4, max_form_pairs=5)
        if acts:
            return acts[0] if len(acts) == 1 else {**acts[0], "_compound_tail": acts[1:]}
        return obj

    def plan_batch(
        self,
        goal: str,
        frame: bytes,
        history: list,
        n: int = 3,
        recent_plans: list | None = None,
        sheet: dict | None = None,
        hint: str = "",
        *,
        result_schema: dict | None = None,
        tenant_context: str = "",
        site_atlas: str = "",
        extra_frame: bytes | None = None,
        effort: str | None = None,
    ) -> list[dict]:
        del recent_plans
        eff_use = self._resolve_plan_effort(effort, hint=hint)
        eff_max = max(int(n), 4)
        tail = (
            f"Return ONE JSON object {{\"actions\": [<action>, ...]}} (or {{\"steps\": [...]}}) with 1..{eff_max} "
            "deterministic actions on the CURRENT visible screen (up to 5 atomic steps when pairing "
            "`click(is_text_input=true)` + `type`/`type_secret` + submit on a static form/search bar). "
            "Include `approx_box` [0..1000] and `is_text_input`:true on every input click; stop the batch "
            "immediately wherever a page navigation, dropdown, or modal transition must be inspected."
        )
        msgs = self.build_messages_payload(
            goal, frame, history, sheet=sheet, hint=hint, result_schema=result_schema,
            tenant_context=tenant_context,
            site_atlas=site_atlas,
            tail_instruction=tail, extra_frame=extra_frame,
        )
        if self.use_tools:
            tc = self._chat_tool(msgs, max(int(n), 5), effort=eff_use)
            if tc:
                return tc
        text = self._chat_messages(msgs, effort=eff_use)
        d = _first_json(text)
        if not isinstance(d, dict):
            return []
        return extract_planned_actions(d, max_general=eff_max, max_form_pairs=max(int(n), 5))

    def plan_stream(
        self,
        goal: str,
        frame: bytes,
        history: list,
        n: int = 3,
        recent_plans: list | None = None,
        sheet: dict | None = None,
        hint: str = "",
        *,
        result_schema: dict | None = None,
        tenant_context: str = "",
        site_atlas: str = "",
        extra_frame: bytes | None = None,
        effort: str | None = None,
    ):
        """Stream actions as NDJSON lines while accurately recording `cache_read_input_tokens`."""
        del recent_plans
        eff_use = self._resolve_plan_effort(effort, hint=hint)
        if self.protocol == "openai":
            for act in self.plan_batch(goal, frame, history, n=n, sheet=sheet, hint=hint,
                                       result_schema=result_schema, tenant_context=tenant_context,
                                       site_atlas=site_atlas, extra_frame=extra_frame, effort=eff_use):
                yield act
            return

        tail = (
            f"Output 1..{n} actions as NDJSON (ONE compact JSON object per line, no array, no code fence). "
            "Include `approx_box` [0..1000], `is_text_input`, and `screen_state` on the first action."
        )
        msgs = self.build_messages_payload(
            goal, frame, history, sheet=sheet, hint=hint, result_schema=result_schema,
            tenant_context=tenant_context,
            site_atlas=site_atlas,
            tail_instruction=tail,
            extra_frame=extra_frame,
        )
        body: dict[str, Any] = {
            "model": self.model,
            "max_tokens": 8192,
            "system": SYSTEM,
            "stream": True,
            "messages": msgs,
        }
        thinking_stream = eff_use not in ("off", "none", "disabled")
        self._apply_effort_anthropic(body, eff_use)
        counted_call = False
        with self.session.post(ANTHROPIC_API, headers=self._headers_anthropic(),
                               json=body, timeout=self.timeout, stream=True) as r:
            r.raise_for_status()
            buf = ""
            for raw in r.iter_lines():
                if not raw:
                    continue
                line = raw.decode("utf-8", "ignore") if isinstance(raw, bytes) else raw
                if not line.startswith("data:"):
                    continue
                try:
                    ev = json.loads(line[5:].strip())
                except json.JSONDecodeError:
                    continue
                t = ev.get("type")
                if t == "message_start":
                    u = (ev.get("message") or {}).get("usage") or {}
                    self._record_usage_anthropic(u, add_call=True, call_kind="plan", thinking_on=thinking_stream)
                    counted_call = True
                elif t == "message_delta":
                    u = ev.get("usage") or {}
                    self.usage["output_tokens"] += int(u.get("output_tokens", 0) or 0)
                elif t == "content_block_delta":
                    d = ev.get("delta") or {}
                    if d.get("type") == "text_delta":
                        buf += d.get("text", "")
                        while "\n" in buf:
                            one, buf = buf.split("\n", 1)
                            one = one.strip()
                            if one.startswith("{"):
                                a = _first_json(one)
                                if isinstance(a, dict) and a.get("type"):
                                    if not counted_call:
                                        self._record_usage_anthropic({}, add_call=True, call_kind="plan", thinking_on=thinking_stream)
                                        counted_call = True
                                    yield a
                elif t == "message_stop":
                    break
            tail_rem = buf.strip()
            if tail_rem.startswith("{"):
                a = _first_json(tail_rem)
                if isinstance(a, dict) and a.get("type"):
                    if not counted_call:
                        self._record_usage_anthropic({}, add_call=True, call_kind="plan", thinking_on=thinking_stream)
                    yield a

    def plan_sheet(
        self,
        goal: str,
        frame: bytes,
        done_context: str = "",
        high_effort: bool = True,
        stuck_reason: str = "",
        tenant_context: str = "",
    ) -> dict | None:
        """Slow-brain strategist: invoked ONLY on genuine stuck/loop streaks (or explicit complex sheet build)."""
        prompt = (
            "You are the high-reasoning strategist rescuing or structuring a pure-vision desktop mission.\n"
            f"FINAL GOAL: {goal}\n"
            + (f"TENANT MEMORY & GUARDRAILS:\n{tenant_context.strip()}\n" if tenant_context and tenant_context.strip() else "")
            + (f"ALREADY COMPLETED (do NOT repeat): {done_context}\n" if done_context else "")
            + (f"CURRENT STUCK DIAGNOSIS: {stuck_reason}\n" if stuck_reason else "")
            + "Inspect the screen and output 2..5 COARSE verifiable milestones plus a 1-sentence `escape_hint` "
              "telling the fast brain how to break out of any obstacle.\n"
              'Return ONLY JSON: {"checkpoints":[{"title":"...","done_when":"..."}],"escape_hint":"..."}'
        )
        text = self._chat(frame, prompt, effort="high" if high_effort else "low", max_tokens=8192)
        d = _first_json(text)
        if not isinstance(d, dict):
            return None
        cps = d.get("checkpoints")
        if not isinstance(cps, list) or not cps:
            return None
        return {"checkpoints": cps[:5], "escape_hint": str(d.get("escape_hint") or "")[:240]}

    def locate(self, frame: bytes, target: str, *, screen_size: tuple[int, int] = (1366, 768)) -> dict | None:
        """Fast off-thinking coarse coordinate regression (`effort='off'`, `max_tokens=256`).

        Requests resolution-invariant normalized `[0..1000]` coordinates (`nx`, `ny`) so downscaling
        `1440x900` / `1920x1080` frames to `1024`-wide JPEG never induces High-DPI coordinate shrinkage,
        while retaining backward-compatible support for legacy `{"x": ..., "y": ...}` responses/mocks.
        """
        w, h = max(1, int(screen_size[0])), max(1, int(screen_size[1]))
        text = (
            f"Locate the center of: {target}\n"
            "Use normalized 0..1000 full-screen coordinates (0,0 = top-left, 1000,1000 = bottom-right).\n"
            'Return ONLY JSON {"nx":<number 0..1000>,"ny":<number 0..1000>}.'
        )
        raw = self._chat(frame, text, effort="off", max_tokens=256)
        d = _first_json(raw)
        if not isinstance(d, dict):
            return None
        try:
            if "nx" in d and "ny" in d:
                nx = float(d["nx"])
                ny = float(d["ny"])
                px = max(0.0, min(float(w), (nx / 1000.0) * float(w)))
                py = max(0.0, min(float(h), (ny / 1000.0) * float(h)))
                return {"x": round(px, 2), "y": round(py, 2)}
            if "x" in d and "y" in d:
                rx = float(d["x"])
                ry = float(d["y"])
                if 0.0 <= rx <= 1.0 and 0.0 <= ry <= 1.0:
                    return {
                        "x": round(max(0.0, min(float(w), rx * float(w))), 2),
                        "y": round(max(0.0, min(float(h), ry * float(h))), 2),
                    }
                if bool(d.get("normalized")):
                    return {
                        "x": round(max(0.0, min(float(w), (rx / 1000.0) * float(w))), 2),
                        "y": round(max(0.0, min(float(h), (ry / 1000.0) * float(h))), 2),
                    }
                return {"x": rx, "y": ry}
            return None
        except Exception:  # noqa: BLE001
            return None

    def locate_in_crop(self, crop_grid_jpeg: bytes, target: str) -> dict | None:
        """3x Crop-and-Zoom precision reticle reader (`effort='off'`, 0..100 grid scale)."""
        text = (
            f"This zoomed crop has a 0..100 coordinate reticle grid (horizontal=gx, vertical=gy; red lines=50).\n"
            f"Find the exact clickable target: {target}\n"
            'Return ONLY JSON: {"gx": <number 0..100>, "gy": <number 0..100>}'
        )
        raw = self._chat(crop_grid_jpeg, text, effort="off", max_tokens=200)
        d = _first_json(raw)
        if not isinstance(d, dict):
            return None
        try:
            return {"gx": float(d["gx"]), "gy": float(d["gy"])}
        except Exception:  # noqa: BLE001
            return None

    def verify_goal(
        self,
        goal: str,
        frame: bytes,
        *,
        result: Any = None,
        host_context: str = "",
    ) -> dict:
        """Single final completion verification (`effort='low'`, `max_tokens=8192`)."""
        res_txt = f"\nPROPOSED RESULT PAYLOAD: {json.dumps(result, ensure_ascii=False)[:600]}" if result is not None else ""
        host_txt = f"\nVERIFIED HOST CONTEXT: {host_context.strip()[:420]}" if (host_context and host_context.strip()) else ""
        prompt = (
            f"Verify strictly from this screenshot (and verified host context if provided) whether the final goal is visibly complete.\n"
            f"GOAL: {goal}{res_txt}{host_txt}\n"
            'Return ONLY JSON: {"done": true|false, "confidence": 0.0..1.0, "reason": "<short factual reason>"}'
        )
        raw = self._chat(frame, prompt, effort="low", max_tokens=8192)
        d = _first_json(raw)
        if not isinstance(d, dict):
            return {"done": False, "confidence": 0.0, "reason": "unparseable verifier reply"}
        return {
            "done": bool(d.get("done")),
            "confidence": float(d.get("confidence", 0.8 if d.get("done") else 0.2)),
            "reason": str(d.get("reason") or ""),
        }
