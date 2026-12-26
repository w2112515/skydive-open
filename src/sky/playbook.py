"""VSCR 100x Dual-Artifact Engine: `SemanticSOP` + Viewport-Bucketed Vectorized `VisualPlaybook` & Partial-Step Re-entry.

Zero DOM, zero CDP. Compiles a verified Canary explorer run into TWO synchronized artifacts:
  1. `VisualPlaybook`: viewport-bucketed parameterized visual locators (local ROI OCR + C-speed Sobel
     Edge-ZNCC + X11 window assertions + host `await_otp` bridge) executing accounts 2..1000 in 0 LLM Tokens.
  2. `SemanticSOP`: ~200-token distilled recovery SOP passed ONLY when a step's visual anchor misses
     (e.g. unexpected A/B promo popup), enabling `DS Low` to dismiss the obstacle in 1 step and
     immediately re-enter (`find_reentry_step`) the 0-Token `ReflexRunner` for all remaining steps!
"""
from __future__ import annotations

import base64
import hashlib
import math
import os
import random
import re
import shutil
import time
from pathlib import Path
from typing import Any, Callable

from PIL import Image, ImageChops, ImageFilter

from . import grounding as _grounding_mod
from .desktop import sample_box_point
from .grounding import (
    check_destructive_click_veto,
    extract_label_keywords,
    local_ocr_snap,
    normalize_box_01,
    probe_ibeam_input_focus,
    tighten_text_input_box,
)
from .pixels import dhash_bytes, hamming_distance_hex
from .skills import (
    _run_crop_ocr,
    check_chroma_compatible,
    check_lexical_antonym_and_label,
    compute_lab_chroma_signature,
    encode_landmark_anchor,
    inspect_post_action_banners,
    is_duplicate_reply_3gram,
    mine_micro_skills_from_compiled_steps,
    project_landmark_roi,
    shuffle_commutative_input_pairs,
    veto_promoted_ad_card,
)

try:
    import numpy as _np  # type: ignore[import-not-found]
    _HAS_NUMPY = True
except Exception:  # noqa: BLE001
    _np = None  # type: ignore[assignment]
    _HAS_NUMPY = False

_QUOTE_PARAM_RE = re.compile(r"(['\"`])([^'\"`]{1,2000})\1|“([^”]{1,2000})”")
_SLOT_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
_QUOTED_SLOT_RE = re.compile(r"['\"`“](\{[A-Za-z_][A-Za-z0-9_]*\})['\"`”]")
_CHROME_PASSWORD_BUBBLE_RE = re.compile(
    r"(\bsave\s+password\b|\bpassword\s+popup\b|\bnever\b.*\bpassword\b|\bupdate\s+password\b|保存密码|密码弹窗)",
    re.IGNORECASE,
)
_TRANSIENT_AD_DETOUR_RE = re.compile(
    r"(\b(?:close|dismiss|skip)\b.*\b(?:ad|ads|advertisement|vignette|promo\s+banner|ad\s+banner|ad\s+overlay|promo\s+popup)\b|"
    r"\b(?:ad|vignette|promo\s+banner)\s*(?:close|dismiss|×|\bx\b)\b|\bgoogle_vignette\b|\bgrippy\b|"
    r"关闭广告|跳过广告|关闭推广|广告关闭)",
    re.IGNORECASE,
)
_OPTIONAL_POPUP_DISMISS_RE = re.compile(
    r"(\bconsent\b|\baccept\s+(?:all\s+)?cookies?\b|\bcookie\s+banner\b|\bnot\s+now\b|\bgot\s+it\b|"
    r"\bno\s+thanks\b|\bmaybe\s+later\b|\b(?:close|dismiss)\b.*\b(?:popup|modal|banner|dialog|overlay)\b|"
    r"同意|接受\s*cookie|稍后再说|知道了|以后再说|跳过引导|关闭弹窗|关闭浮层)",
    re.IGNORECASE,
)
_DONE_WHEN_CLAUSE_RE = re.compile(
    r"(?:\bdone\s+when\b|\bcomplete\s+when\b|\bfinished\s+when\b)\s+(.+?)(?:[.!?\n]|$)",
    re.IGNORECASE,
)


def _refine_input_box_pb(img: Image.Image | None, box_01: dict[str, float]) -> dict[str, float]:
    fn = getattr(_grounding_mod, "refine_text_input_box", None)
    if callable(fn):
        try:
            res = normalize_box_01(fn(img, box_01))
            if res is not None:
                return res
        except Exception:  # noqa: BLE001
            pass
    return tighten_text_input_box(box_01)
_AUTH_HINT_RE = re.compile(
    r"(\bpassword\b|\bpasscode\b|\bsign\s*in\b|\blog\s*in\b|\b2fa\b|\btotp\b|\bauthenticator\b|"
    r"\bverification\s*code\b|密码|口令|登录|两步验证|动态码|验证码)",
    re.IGNORECASE,
)
_AUTH_CREDENTIAL_INPUT_RE = re.compile(
    r"(\bpassword\b|\bpasscode\b|\bpasswd\b|\bemail\b|\busername\b|\buser\s*id\b|\bphone\b|\botp\b|\bverification\s*code\b|"
    r"密码|口令|邮箱|用户名|账号|手机号|验证码)",
    re.IGNORECASE,
)
_AUTH_SUBMIT_CTA_RE = re.compile(
    r"(\blog\s*in\b|\bsign\s*in\b|\bcontinue\b|\bnext\b|\bsubmit\b|\bverify\b|登录|继续|下一步|提交|验证)",
    re.IGNORECASE,
)
_RISK_TITLE_RE = re.compile(
    r"(just a moment|attention required|verify you are human|security check|captcha|"
    r"challenge|access denied|安全验证|验证码|扫码登录|账号异常)",
    re.IGNORECASE,
)

_READY_BADGE_RE = re.compile(
    r"(\b100\s*%|\buploaded\b|\bupload\s+complete\b|\bprocessing\s+complete\b|"
    r"\bready\s+to\s+(?:post|publish)\b|\bchecks?\s+complete\b|\bno\s+issues?\s+found\b|"
    r"上传完成|上传成功|处理完成|转码完成|检测通过|可发布)",
    re.IGNORECASE,
)


_REFLEX_OUTBOUND_SUBMIT_HOTKEYS = frozenset({
    "ctrl+enter", "control+enter", "ctrl+return", "control+return",
    "meta+enter", "meta+return", "cmd+enter", "cmd+return",
})
_REFLEX_MENU_CHROME_RE = re.compile(
    r"(?:more\s+(?:menu|options)|three[\s-]?dots|⋯|\.\.\.|overflow\s+menu|context\s+menu|"
    r"reply\s+icon|speech[\s-]?bubble|\bshare(?:\s+icon|\s+button|\s+menu)?\b|"
    r"\boptions(?:\s+menu|\s+button)?\b|address\s+bar|url\s+bar|omnibox|search\s+bar|"
    r"reload|refresh|back\s+button|forward\s+button|new\s+tab|更多菜单|三个点|分享按钮|选项菜单|地址栏|搜索栏|刷新)",
    re.IGNORECASE,
)
_REFLEX_REDLINE_TARGET_RE = re.compile(
    r"(?:\bdelete\s+(?:my\s+|your\s+|this\s+)?account\b|\bdelete\b|\bdeactivate(?:\s+account)?\b|"
    r"\blog\s*out\b|\bsign\s*out\b|\bcheck\s*out\b|\bplace\s+(?:your\s+)?order\b|\bsubmit\s+order\b|"
    r"\bpay(?:\s+now)?\b|\bconfirm\s+(?:and\s+)?pay(?:ment)?\b|\bpurchase\b|\bbuy\s+now\b|"
    r"注销|删除账号|退出登录|登出|确认支付|立即付款|付款|结账|转账|提交订单)",
    re.IGNORECASE,
)
_REFLEX_OUTBOUND_TARGET_RE = re.compile(
    r"(?:\bpost\b|\bpublish\b|\btweet\b|\breply\b|\bcomment\b|\bsend\b|\bdm\b|\bmessage\b|"
    r"(?<!e-)\bmail\b|\bsave\b|\bsubmit\b|"
    r"发帖|发布|发表|发送|评论|回复|私信|发邮件|保存|提交|群发)",
    re.IGNORECASE,
)


def _is_reflex_outbound_submit_step(
    op: str,
    *,
    target_txt: str = "",
    key: str = "",
    is_input: bool = False,
    gesture: str = "click",
    has_typed: bool = False,
) -> bool:
    """True when a VSCR reflex step would perform an irreversible outbound submit or redline action."""
    if op == "visual_click":
        if is_input or gesture == "hover":
            return False
        cleaned = re.sub(r"https?://\S+", "", str(target_txt or ""))
        cleaned = re.sub(r"[a-z0-9.-]+\.[a-z]{2,}/\S*", "", cleaned, flags=re.IGNORECASE)
        if _REFLEX_REDLINE_TARGET_RE.search(cleaned):
            return True
        if _REFLEX_MENU_CHROME_RE.search(cleaned):
            return False
        if re.search(
            r"(?:text\s+input|input\s+field|input\s+box|textarea|text\s+editor|placeholder|输入框|文本框|输入栏)",
            cleaned,
            re.IGNORECASE,
        ) and not re.search(r"(?:\bbutton\b|\bbtn\b|按钮)", cleaned, re.IGNORECASE):
            return False
        return bool(_REFLEX_OUTBOUND_TARGET_RE.search(cleaned))
    if op == "press":
        norm_k = str(key or "").lower().replace(" ", "")
        return bool(has_typed and norm_k in _REFLEX_OUTBOUND_SUBMIT_HOTKEYS)
    return False


def cleanup_batch_pick_dir(host_media_dir: Path | str | None) -> bool:
    """Remove any leftover `_batch_pick` staging directory inside `host_media_dir`."""
    if not host_media_dir:
        return False
    batch_dir = Path(host_media_dir) / "_batch_pick"
    if not batch_dir.exists():
        return False
    try:
        shutil.rmtree(batch_dir, ignore_errors=True)
        return not batch_dir.exists()
    except Exception:  # noqa: BLE001
        return False


def pick_files_in_gtk_dialog(
    desk: Any,
    filenames: list[str],
    *,
    container_media_dir: str = "/workspace/media",
    host_media_dir: Path | str | None = None,
    cleanup_after: bool = False,
) -> dict[str, Any]:
    """Select 1 or N staged files in a single GTK3/OS file-chooser session without leaking `Ctrl+L` to the browser.

    - Single file (`N == 1`): `Ctrl+L` -> `<container_media_dir>/<name>` -> `Enter`.
    - Multi-file (`N >= 2`, e.g. carousel images): stages ordered links/copies `01_<name>`, `02_<name>`, ...
      into `<host_media_dir>/_batch_pick/`, then in ONE dialog session navigates into
      `<container_media_dir>/_batch_pick/` (`Enter` enters directory without closing dialog) -> `Ctrl+A` -> `Enter`.
    """
    clean_files: list[str] = []
    for raw in filenames or []:
        s = str(raw or "").strip()
        if not s:
            continue
        base = Path(s).name.strip()
        if not base or base in (".", "..") or ".." in base or "/" in base or "\\" in base:
            raise ValueError(f"unsafe media filename: {raw!r}")
        if base not in clean_files:
            clean_files.append(base)
    if not clean_files:
        raise ValueError("file_dialog_pick requires at least one filename")

    c_dir = (container_media_dir or getattr(desk, "container_media_dir", None) or "/workspace/media").rstrip("/")
    h_dir = Path(host_media_dir) if host_media_dir else getattr(desk, "media_dir", None)

    if h_dir is not None and Path(h_dir).exists():
        existing_regular = [
            f.name for f in Path(h_dir).iterdir()
            if f.is_file() and not f.name.startswith(".")
        ]
        for fn in clean_files:
            if not (Path(h_dir) / fn).is_file():
                raise FileNotFoundError(
                    f"staged media file not found: {fn!r} (available: {sorted(existing_regular)[:10]})"
                )

    def _type_path_clean(p_str: str) -> None:
        try:
            desk.type_text(p_str, allow_typo=False, clear_first=True)
        except TypeError:
            try:
                desk.type_text(p_str, allow_typo=False)
            except TypeError:
                desk.type_text(p_str)

    # Guard on real X11 desktops: NEVER send `Ctrl+L` unless an OS file chooser dialog is actually open,
    # otherwise Firefox/Camoufox focuses the browser URL bar and navigates away to `file:///workspace/media/...`!
    if getattr(desk, "xd", None) is not None and hasattr(desk, "window_titles"):
        dialog_re = re.compile(
            r"(file\s*upload|open\s*file|choose\s*(a\s*)?file|select\s*(a\s*)?file|"
            r"upload\s*file|all\s*files|打开|选择文件|上传|文件上传|^open$|^choose$)",
            re.IGNORECASE,
        )
        browser_re = re.compile(
            r"(mozilla\s+firefox|camoufox|camoucat|chromium|google\s+chrome|\s+/\s+x$|^x$)",
            re.IGNORECASE,
        )
        dialog_open = False
        last_titles: list[str] = []
        deadline = time.time() + 1.5
        while time.time() < deadline:
            try:
                last_titles = [str(t or "").strip() for t in (desk.window_titles() or []) if str(t or "").strip()]
            except Exception:  # noqa: BLE001
                last_titles = []
            top_t = last_titles[0] if last_titles else ""
            if any(dialog_re.search(t) for t in last_titles):
                dialog_open = True
                break
            if len(last_titles) >= 2 and top_t and not browser_re.search(top_t):
                dialog_open = True
                break
            time.sleep(0.15)
        if not dialog_open:
            raise ValueError(
                f"OS file chooser dialog is not open (active windows: {last_titles[:3]}). "
                "Click the actual camera/upload icon first — do NOT call file_dialog_pick before the file dialog appears."
            )

    if hasattr(desk, "expect_visual_jump"):
        desk.expect_visual_jump(1.2)

    if len(clean_files) == 1:
        cleanup_batch_pick_dir(h_dir)
        full_path = f"{c_dir}/{clean_files[0]}"
        desk.press("ctrl+l")
        time.sleep(0.18)
        _type_path_clean(full_path)
        desk.press("Enter")
        return {"mode": "single", "picked_files": clean_files, "dialog_target": full_path}

    batch_dir: Path | None = None
    if h_dir is not None and Path(h_dir).exists():
        batch_dir = Path(h_dir) / "_batch_pick"
        shutil.rmtree(batch_dir, ignore_errors=True)
        batch_dir.mkdir(parents=True, exist_ok=True)
        for idx, fn in enumerate(clean_files, start=1):
            src_f = Path(h_dir) / fn
            if src_f.is_file():
                dst_f = batch_dir / f"{idx:02d}_{fn}"
                try:
                    os.link(src_f, dst_f)
                except OSError:
                    shutil.copy2(src_f, dst_f)

    batch_target = f"{c_dir}/_batch_pick/"
    try:
        desk.press("ctrl+l")
        time.sleep(0.18)
        _type_path_clean(batch_target)
        desk.press("Enter")
        time.sleep(0.28)
        desk.press("ctrl+a")
        time.sleep(0.12)
        desk.press("Enter")
    except Exception:
        cleanup_batch_pick_dir(h_dir)
        raise
    if cleanup_after:
        cleanup_batch_pick_dir(h_dir)
    return {"mode": "batch_dir", "picked_files": clean_files, "dialog_target": batch_target}


def wait_until_target_ready(
    desk: Any,
    target: str,
    approx_box_01: dict[str, float] | None,
    *,
    timeout_s: float = 60.0,
    poll_s: float = 0.45,
    min_enabled_chroma: float = 13.5,
    should_stop: Callable[[], bool] | None = None,
    ocr_fn: Callable[[Image.Image], str] | None = None,
    exclude_texts: list[str] | None = None,
) -> dict[str, Any]:
    """Zero-Token local rendezvous waiter for long video/media uploads & transcoding progress.

    Polls CIE-Lab opponent chroma saturation (gray disabled CTA -> bright active CTA) and ROI completion OCR,
    while aborting immediately on operator stop, CAPTCHA window titles, rate-limit banners, or error toasts.
    """
    roi = normalize_box_01(approx_box_01) or {"left": 0.25, "top": 0.25, "right": 0.75, "bottom": 0.75}
    eff_timeout = max(0.5, min(180.0, float(timeout_s)))
    eff_poll = max(0.05, min(2.0, float(poll_s)))
    t0 = time.time()
    deadline = t0 + eff_timeout

    img0 = desk.get_pil_image() if hasattr(desk, "get_pil_image") else None
    base_mag = float(compute_lab_chroma_signature(img0, roi).get("chroma_mag", 0.0)) if img0 is not None else 0.0
    base_dhash = dhash_bytes(img0) if img0 is not None else ""
    base_titles = tuple(desk.window_titles()) if hasattr(desk, "window_titles") else ()
    base_seq = desk.capture_change_seq() if hasattr(desk, "capture_change_seq") else None
    t_low = str(target or "").lower()
    is_spinner_wait = any(k in t_low for k in ("spinner", "loading", "signing", "redirect", "after ", "转圈", "加载"))
    is_generic_page_wait = (
        approx_box_01 is None
        or ((roi["right"] - roi["left"]) >= 0.45 and (roi["bottom"] - roi["top"]) >= 0.35)
        or any(k in t_low for k in ("page content", "login form", "page load", "website", "screen load"))
    )
    polls = 0

    while True:
        if should_stop is not None and should_stop():
            return {"ready": False, "reason": "stopped", "waited_s": round(time.time() - t0, 2)}

        img = desk.get_pil_image() if hasattr(desk, "get_pil_image") else None
        if img is not None:
            polls += 1
            safe, s_reason = check_risk_sentinel(desk, img, allow_overlay_latch=False)
            if not safe and s_reason.startswith(("risk_window_title", "human_pointer")):
                return {"ready": False, "reason": s_reason, "waited_s": round(time.time() - t0, 2)}

            # Full-page navigation or title transition during a loading/spinner wait means the awaited transition completed!
            cur_titles = tuple(desk.window_titles()) if hasattr(desk, "window_titles") else ()
            if base_titles and cur_titles and cur_titles != base_titles and polls >= 2:
                return {"ready": True, "reason": "window_title_changed", "waited_s": round(time.time() - t0, 2)}
            if is_spinner_wait and base_dhash and polls >= 2:
                if hamming_distance_hex(base_dhash, dhash_bytes(img)) >= 12:
                    return {"ready": True, "reason": "page_transition_settled", "waited_s": round(time.time() - t0, 2)}

            sig = compute_lab_chroma_signature(img, roi)
            cur_mag = float(sig.get("chroma_mag", 0.0))
            if (not is_spinner_wait) and cur_mag >= min_enabled_chroma and (base_mag >= min_enabled_chroma or cur_mag >= base_mag + 6.0):
                return {
                    "ready": True,
                    "reason": f"chroma_enabled({base_mag:.1f}->{cur_mag:.1f})",
                    "chroma_mag": round(cur_mag, 2),
                    "waited_s": round(time.time() - t0, 2),
                }

            roi_txt = _run_crop_ocr(img, roi, pad_px=12, ocr_fn=ocr_fn).strip()
            if roi_txt and _READY_BADGE_RE.search(roi_txt):
                return {
                    "ready": True,
                    "reason": "ready_badge_ocr",
                    "waited_s": round(time.time() - t0, 2),
                }

            if polls % 2 == 0:
                banner = inspect_post_action_banners(img, ocr_fn=ocr_fn, exclude_texts=exclude_texts)
                if banner.get("kind") in ("error_toast", "cooldown"):
                    return {
                        "ready": False,
                        "reason": f"banner_{banner['kind']}:{banner.get('reason') or banner.get('raw_text', '')[:60]}",
                        "banner": banner,
                        "waited_s": round(time.time() - t0, 2),
                    }

            # Anti-30s-hang guard: if waiting generically for page/form load on an ALREADY static screen
            # (e.g. EU GDPR 'Consent' modal sitting motionless with 0 spindle changes for >=1.8s), return immediately!
            if (
                (is_generic_page_wait or is_spinner_wait)
                and polls >= 4
                and (time.time() - t0) >= 1.8
                and (base_seq is None or (hasattr(desk, "capture_change_seq") and desk.capture_change_seq() == base_seq))
                and base_dhash
                and hamming_distance_hex(base_dhash, dhash_bytes(img)) == 0
            ):
                return {
                    "ready": False,
                    "reason": "static_screen_settled_no_spinner",
                    "waited_s": round(time.time() - t0, 2),
                }

        now = time.time()
        if now >= deadline:
            break
        time.sleep(min(eff_poll, max(0.02, deadline - now)))

    return {"ready": False, "reason": "await_ready_timeout", "waited_s": round(time.time() - t0, 2)}

PATCH_W = 36
PATCH_H = 36


def format_viewport_bucket(viewport: tuple[int, int] | list[int] | None) -> str:
    """Canonical resolution bucket key (e.g. `'1366x768'`) preventing cross-resolution template mismatch."""
    if not viewport or len(viewport) < 2:
        return "any"
    w, h = int(viewport[0]), int(viewport[1])
    if w <= 0 or h <= 0:
        return "any"
    return f"{w}x{h}"


def make_playbook_id(site: str, intent_sig: str, viewport_bucket: str = "any") -> str:
    norm_site = (site or "generic").strip().lower()
    norm_sig = re.sub(r"\s+", " ", (intent_sig or "").lower()).strip()
    vb = (viewport_bucket or "any").strip().lower()
    seed = f"{norm_site}||{norm_sig}" if vb == "any" else f"{norm_site}||{norm_sig}||{vb}"
    digest = hashlib.sha1(seed.encode("utf-8")).hexdigest()[:16]
    return f"pb_{re.sub(r'[^a-z0-9]+', '_', norm_site).strip('_') or 'any'}_{digest}"


def canonicalize_goal_template(site: str, goal_template: str) -> tuple[str, str, list[str]]:
    """Normalize a Campaign `goal_template` (supporting `{email}` or `'{email}'`) into `(pb_id, intent_sig, slots)`."""
    unquoted = _QUOTED_SLOT_RE.sub(r"\1", (goal_template or "").strip())
    slots: list[str] = []
    for m in _SLOT_RE.finditer(unquoted):
        nm = m.group(1)
        if nm not in slots:
            slots.append(nm)
    norm_sig = re.sub(r"\s+", " ", unquoted.lower()).strip()
    slot_map_lc = {s.lower(): "{" + s + "}" for s in slots}
    if slot_map_lc:
        norm_sig = re.sub(
            r"\{([a-z_][a-z0-9_]*)\}",
            lambda m: slot_map_lc.get(m.group(1), m.group(0)),
            norm_sig,
        )
    pb_id = make_playbook_id(site, norm_sig)
    return pb_id, norm_sig, slots


def canonical_positional_intent_sig(intent_sig: str) -> str:
    """Map named template slots (`{email}`, `{handle}`) to canonical `{p0}`, `{p1}` so Campaign & single dispatch share playbooks."""
    norm = re.sub(r"\s+", " ", (intent_sig or "").lower()).strip()
    seen: dict[str, str] = {}

    def _to_pos(m: re.Match) -> str:
        nm = m.group(1).lower()
        if nm not in seen:
            seen[nm] = f"{{p{len(seen)}}}"
        return seen[nm]

    return _SLOT_RE.sub(_to_pos, norm)


def extract_intent_and_params(site: str, goal: str) -> tuple[str, str, dict[str, str]]:
    """Decompose a concrete goal into a reusable intent signature + `{p0}`, `{p1}` parameter map (supports <=2000-char & CJK quotes)."""
    params: dict[str, str] = {}
    idx = 0

    def _repl(m: re.Match) -> str:
        nonlocal idx
        val = m.group(2) if m.group(2) is not None else (m.group(3) or "")
        key = f"p{idx}"
        params[key] = val
        idx += 1
        return "{" + key + "}"

    templated = _QUOTE_PARAM_RE.sub(_repl, goal.strip())
    norm_sig = re.sub(r"\s+", " ", templated.lower()).strip()
    playbook_id = make_playbook_id(site, norm_sig)
    return playbook_id, norm_sig, params


def _edge_array(img: Image.Image) -> tuple[int, int, bytes]:
    """C-accelerated border-artifact-free Sobel-style central gradient map (<0.1ms via Pillow `ImageChops`)."""
    gray = img.convert("L")
    w, h = gray.size
    if w <= 1 or h <= 1:
        return w, h, bytes(w * h)
    padded = Image.new("L", (w + 2, h + 2))
    padded.paste(gray, (1, 1))
    padded.paste(gray.crop((0, 0, 1, h)), (0, 1))
    padded.paste(gray.crop((w - 1, 0, w, h)), (w + 1, 1))
    padded.paste(padded.crop((0, 1, w + 2, 2)), (0, 0))
    padded.paste(padded.crop((0, h, w + 2, h + 1)), (0, h + 1))

    left = padded.crop((0, 1, w, h + 1))
    right = padded.crop((2, 1, w + 2, h + 1))
    up = padded.crop((1, 0, w + 1, h))
    down = padded.crop((1, 2, w + 1, h + 2))

    gx = ImageChops.difference(right, left)
    gy = ImageChops.difference(down, up)
    # 1px C-level BoxBlur widens 1.5px SVG stroke ridges into smooth 5px basins so coarse stride never misses thin icons!
    edges = ImageChops.add(gx, gy).filter(ImageFilter.BoxBlur(1))
    return w, h, edges.tobytes()


def extract_edge_patch_b64(
    img: Image.Image,
    center_xy: tuple[float, float],
    *,
    patch_w: int = PATCH_W,
    patch_h: int = PATCH_H,
) -> str | None:
    """Crop a `patch_w x patch_h` Sobel edge template around `(cx, cy)` and encode as base64."""
    w, h = img.size
    cx, cy = int(round(center_xy[0])), int(round(center_xy[1]))
    x0 = max(0, min(w - patch_w, cx - patch_w // 2))
    y0 = max(0, min(h - patch_h, cy - patch_h // 2))
    if x0 < 0 or y0 < 0 or x0 + patch_w > w or y0 + patch_h > h:
        return None
    crop = img.crop((x0, y0, x0 + patch_w, y0 + patch_h))
    _, _, raw = _edge_array(crop)
    # Require non-flat texture so blank background clicks don't produce false template matches
    mean = sum(raw) / len(raw)
    var = sum((v - mean) ** 2 for v in raw) / len(raw)
    if var < 16.0:
        return None
    return base64.b64encode(raw).decode("ascii")


def _zncc_at(
    roi_bytes: bytes,
    roi_w: int,
    ox: int,
    oy: int,
    tpl: list[float],
    tpl_norm: float,
    pw: int,
    ph: int,
) -> float:
    n = pw * ph
    s = 0
    sq = 0
    dot = 0.0
    t_idx = 0
    for r in range(ph):
        row_base = (oy + r) * roi_w + ox
        for c in range(pw):
            v = roi_bytes[row_base + c]
            s += v
            sq += v * v
            dot += v * tpl[t_idx]
            t_idx += 1
    mean = s / n
    # Since sum(tpl) == 0, sum((v - mean) * tpl_i) == sum(v * tpl_i)
    var_sum = sq - s * mean
    if var_sum <= 1e-6:
        return 0.0
    return dot / (math.sqrt(var_sum) * tpl_norm)


def match_edge_patch_ncc(
    img: Image.Image,
    edge_patch_b64: str,
    search_roi_01: dict[str, float],
    *,
    patch_w: int = PATCH_W,
    patch_h: int = PATCH_H,
) -> tuple[float, tuple[float, float] | None]:
    """Vectorized (`numpy` <1.5ms) or C-edge coarse-to-fine (<8ms) Zero-Mean Normalized Cross-Correlation.

    Immune to light/dark background inversion and layout drift up to the ROI margin (~+-90px).
    Returns `(best_ncc_score, (screen_x, screen_y))`.
    """
    try:
        tpl_raw = base64.b64decode(edge_patch_b64)
    except Exception:  # noqa: BLE001
        return 0.0, None
    if len(tpl_raw) != patch_w * patch_h:
        return 0.0, None

    w, h = img.size
    x0 = max(0, int(search_roi_01["left"] * w))
    y0 = max(0, int(search_roi_01["top"] * h))
    x1 = min(w, int(search_roi_01["right"] * w))
    y1 = min(h, int(search_roi_01["bottom"] * h))
    if x1 - x0 < patch_w or y1 - y0 < patch_h:
        return 0.0, None

    roi_crop = img.crop((x0, y0, x1, y1))
    rw, rh, roi_edges = _edge_array(roi_crop)

    if _HAS_NUMPY and _np is not None:
        tpl_arr = _np.frombuffer(tpl_raw, dtype=_np.uint8).astype(_np.float64).reshape((patch_h, patch_w))
        tpl_zero_np = tpl_arr - float(tpl_arr.mean())
        tpl_norm_np = float(_np.linalg.norm(tpl_zero_np))
        if tpl_norm_np <= 1e-6:
            return 0.0, None
        roi_arr = _np.frombuffer(roi_edges, dtype=_np.uint8).astype(_np.float64).reshape((rh, rw))
        oh = rh - patch_h + 1
        ow = rw - patch_w + 1
        # 2D integral-image local variance + 2D FFT cross-correlation (<0.8ms, zero 230MB sliding-window copy!)
        pad_r = _np.zeros((rh + 1, rw + 1), dtype=_np.float64)
        pad_sq = _np.zeros((rh + 1, rw + 1), dtype=_np.float64)
        pad_r[1:, 1:] = _np.cumsum(_np.cumsum(roi_arr, axis=0), axis=1)
        pad_sq[1:, 1:] = _np.cumsum(_np.cumsum(roi_arr * roi_arr, axis=0), axis=1)
        win_sum = (
            pad_r[patch_h:patch_h + oh, patch_w:patch_w + ow]
            - pad_r[:oh, patch_w:patch_w + ow]
            - pad_r[patch_h:patch_h + oh, :ow]
            + pad_r[:oh, :ow]
        )
        win_sq = (
            pad_sq[patch_h:patch_h + oh, patch_w:patch_w + ow]
            - pad_sq[:oh, patch_w:patch_w + ow]
            - pad_sq[patch_h:patch_h + oh, :ow]
            + pad_sq[:oh, :ow]
        )
        n = float(patch_w * patch_h)
        var_sum = win_sq - (win_sum * win_sum) / n
        # Pad FFT dimensions to 2/3/5-smooth radix lengths (3x faster than prime-factor dimensions like 170x190!)
        def _fast_len(m: int) -> int:
            k = max(1, int(m))
            while True:
                t = k
                for p in (2, 3, 5):
                    while t % p == 0:
                        t //= p
                if t == 1:
                    return k
                k += 1

        fft_shape = (_fast_len(rh), _fast_len(rw))
        dots_2d = _np.fft.irfft2(
            _np.fft.rfft2(roi_arr, s=fft_shape) * _np.conj(_np.fft.rfft2(tpl_zero_np, s=fft_shape)),
            s=fft_shape,
        )[:oh, :ow]
        denom = _np.sqrt(_np.maximum(var_sum, 0.0)) * tpl_norm_np
        scores = _np.where(var_sum > 1e-6, dots_2d / _np.maximum(denom, 1e-9), -1.0)
        flat_idx = int(_np.argmax(scores))
        best_oy, best_ox = divmod(flat_idx, ow)
        best_score = float(scores[best_oy, best_ox])
        cx = x0 + best_ox + patch_w * 0.5
        cy = y0 + best_oy + patch_h * 0.5
        return round(best_score, 4), (cx, cy)

    t_mean = sum(tpl_raw) / len(tpl_raw)
    tpl_zero = [v - t_mean for v in tpl_raw]
    tpl_norm = math.sqrt(sum(z * z for z in tpl_zero))
    if tpl_norm <= 1e-6:
        return 0.0, None

    max_ox = rw - patch_w
    max_oy = rh - patch_h

    # Pure-Python fallback: 4x C-bilinear pyramid coarse pass (or stride-3 coarse scan for tiny <20px patches)
    best_ox, best_oy = 0, 0
    fine_radius = 5
    scale = 4
    cpw, cph = patch_w // scale, patch_h // scale
    cw, ch = rw // scale, rh // scale
    if cpw >= 5 and cph >= 5 and cw >= cpw and ch >= cph:
        tpl_img_small = Image.frombytes("L", (patch_w, patch_h), tpl_raw).resize(
            (cpw, cph), Image.Resampling.BILINEAR
        )
        roi_img_small = Image.frombytes("L", (rw, rh), roi_edges).resize(
            (cw, ch), Image.Resampling.BILINEAR
        )
        stpl_raw = tpl_img_small.tobytes()
        s_mean = sum(stpl_raw) / len(stpl_raw)
        stpl_zero = [v - s_mean for v in stpl_raw]
        stpl_norm = math.sqrt(sum(z * z for z in stpl_zero))
        sroi_bytes = roi_img_small.tobytes()
        if stpl_norm > 1e-6:
            c_best = -1.0
            c_ox, c_oy = 0, 0
            for sy in range(0, ch - cph + 1):
                for sx in range(0, cw - cpw + 1):
                    sc = _zncc_at(sroi_bytes, cw, sx, sy, stpl_zero, stpl_norm, cpw, cph)
                    if sc > c_best:
                        c_best = sc
                        c_ox, c_oy = sx, sy
            best_ox = min(max_ox, c_ox * scale)
            best_oy = min(max_oy, c_oy * scale)
    else:
        # Tiny patch (<20px) coarse stride-3 scan across the entire ROI so we never stick at (0, 0)!
        fine_radius = 3
        c_best = -1.0
        for oy in range(0, max_oy + 1, 3):
            for ox in range(0, max_ox + 1, 3):
                sc = _zncc_at(roi_edges, rw, ox, oy, tpl_zero, tpl_norm, patch_w, patch_h)
                if sc > c_best:
                    c_best = sc
                    best_ox, best_oy = ox, oy

    best_score = -1.0
    f_x0 = max(0, best_ox - fine_radius)
    f_x1 = min(max_ox, best_ox + fine_radius)
    f_y0 = max(0, best_oy - fine_radius)
    f_y1 = min(max_oy, best_oy + fine_radius)
    for oy in range(f_y0, f_y1 + 1):
        for ox in range(f_x0, f_x1 + 1):
            sc = _zncc_at(roi_edges, rw, ox, oy, tpl_zero, tpl_norm, patch_w, patch_h)
            if sc > best_score:
                best_score = sc
                best_ox, best_oy = ox, oy

    cx = x0 + best_ox + patch_w * 0.5
    cy = y0 + best_oy + patch_h * 0.5
    return round(best_score, 4), (cx, cy)


def check_risk_sentinel(desk: Any, img: Image.Image, *, allow_overlay_latch: bool = True) -> tuple[bool, str]:
    """5ms local anti-ban sentinel run before every zero-Token reflex step.

    Returns `(safe_to_act, reason)`. Halts immediately on security titles or unexpected modal darkening.
    When `allow_overlay_latch=False` (initial frame right after browser boot), clears any leftover startup
    black-to-white paint latch so Follower #2 never aborts before Anchor #1!
    """
    if hasattr(desk, "abrupt_overlay_detected"):
        if not allow_overlay_latch:
            desk.abrupt_overlay_detected(clear=True)
        elif desk.abrupt_overlay_detected(clear=True):
            return False, "abrupt_modal_overlay_detected"
    if hasattr(desk, "human_moved") and desk.human_moved():
        return False, "human_pointer_takeover"
    if hasattr(desk, "window_titles"):
        for title in desk.window_titles() or []:
            if _RISK_TITLE_RE.search(title):
                return False, f"risk_window_title:{title[:60]}"

    # Quick border vs center luminance check for dim modal backdrops
    small = img.convert("L").resize((32, 20), Image.Resampling.NEAREST).tobytes()
    border_vals = []
    center_vals = []
    for r in range(20):
        for c in range(32):
            v = small[r * 32 + c]
            if r < 2 or r >= 18 or c < 2 or c >= 30:
                border_vals.append(v)
            elif 6 <= r < 14 and 8 <= c < 24:
                center_vals.append(v)
    if border_vals and center_vals:
        b_mean = sum(border_vals) / len(border_vals)
        c_mean = sum(center_vals) / len(center_vals)
        # Bright dialog card floating over dark backdrop (typical login wall / slider captcha modal)
        if b_mean < 45 and (c_mean - b_mean) > 95:
            return False, "dimmed_backdrop_modal_suspected"
    return True, "ok"


def _templatize_text(text: str, val_to_slot: dict[str, str]) -> str:
    """Replace concrete parameter values with `{slot}` placeholders longest-first in a single pass."""
    if not text or not val_to_slot:
        return text
    ordered = [k for k in sorted(val_to_slot.keys(), key=len, reverse=True) if k]
    if not ordered:
        return text
    pattern = re.compile("|".join(re.escape(v) for v in ordered))
    return pattern.sub(lambda m: val_to_slot[m.group(0)], text)


def distill_semantic_sop(site: str, intent_sig: str, compiled_steps: list[dict[str, Any]]) -> str:
    """Distill a ~200-token `SemanticSOP` from pruned Canary trajectory for fast popup-recovery re-entry."""
    parts: list[str] = []
    for st in compiled_steps[:16]:
        sid = st.get("step_id")
        op = st.get("op")
        if op == "visual_click":
            gesture = str(st.get("gesture") or "click")
            if gesture == "hover":
                tag = "hover"
            elif int(st.get("button") or 1) == 3:
                tag = "right_click"
            elif int(st.get("clicks") or 1) >= 2:
                tag = "double_click"
            else:
                tag = "input" if st.get("is_text_input") else "click"
            parts.append(f"{sid}.{tag}[{str(st.get('target_template') or 'element')[:44]}]")
        elif op == "drag":
            parts.append(f"{sid}.drag")
        elif op == "type":
            parts.append(f"{sid}.type({str(st.get('text_template') or '')[:32]})")
        elif op == "type_secret":
            parts.append(f"{sid}.type_secret({str(st.get('field') or 'password')[:24]})")
        elif op == "type_totp":
            parts.append(f"{sid}.type_totp")
        elif op == "press":
            parts.append(f"{sid}.press({st.get('key')})")
        elif op == "await_otp":
            parts.append(f"{sid}.await_otp(auto_type={bool(st.get('auto_type', True))})")
        elif op == "file_dialog_pick":
            parts.append(f"{sid}.file_dialog_pick({st.get('filenames') or st.get('media_slot')})")
        elif op == "await_ready":
            parts.append(f"{sid}.await_ready[{str(st.get('target_template') or 'cta')[:32]}]")
        elif op == "scroll":
            parts.append(f"{sid}.scroll(dy={int(st.get('dy', 0))},dx={int(st.get('dx', 0))})")
    flow = " -> ".join(parts)
    return (
        f"SEMANTIC SOP ({site or 'generic'} :: {intent_sig[:90]}): {flow}. "
        "RECOVERY RULE: If an unexpected promo/cookie/A-B popup covers the next SOP target, "
        "dismiss ONLY the popup in 1 action so the zero-Token visual playbook can re-align and finish."
    )


def _entry_input_flag(act: dict[str, Any]) -> bool:
    if act.get("is_text_input") is True:
        return True
    tgt = str(act.get("target") or "")
    return bool(
        re.search(
            r"(input|field|textbox|textarea|search|email|username|password|title|comment|reply|placeholder|"
            r"输入框|搜索框|邮箱|密码|标题|正文|评论)",
            tgt,
            re.IGNORECASE,
        )
    )


def _entry_center_01(entry: dict[str, Any]) -> tuple[float, float] | None:
    grounded = entry.get("grounded") or {}
    act = entry.get("action") or {}
    b = normalize_box_01(grounded.get("box") or act.get("approx_box") or act.get("box"))
    if b is not None:
        return (float(b["left"]) + float(b["right"])) * 0.5, (float(b["top"]) + float(b["bottom"])) * 0.5
    return None


def _same_semantic_button_click(prev_entry: dict[str, Any], cur_entry: dict[str, Any]) -> bool:
    prev_act = prev_entry.get("action") or {}
    cur_act = cur_entry.get("action") or {}
    # Never collapse a Planner recovery click into an adjacent `reflex=True` playbook step (`#153` anti-corruption)!
    if bool(prev_act.get("reflex")) != bool(cur_act.get("reflex")):
        return False
    t_prev = re.sub(r"\s+", " ", str(prev_act.get("target") or "").strip().lower())
    t_cur = re.sub(r"\s+", " ", str(cur_act.get("target") or "").strip().lower())
    if t_prev and t_prev == t_cur:
        return True
    kw_p = set(extract_label_keywords(t_prev))
    kw_c = set(extract_label_keywords(t_cur))
    if not kw_p or not kw_c or not (kw_p & kw_c):
        return False
    overlap_ratio = len(kw_p & kw_c) / float(max(1, min(len(kw_p), len(kw_c))))
    if overlap_ratio < 0.65:
        return False
    cp = _entry_center_01(prev_entry)
    cc = _entry_center_01(cur_entry)
    if cp is not None and cc is not None:
        return math.hypot(cp[0] - cc[0], cp[1] - cc[1]) <= 0.065
    return False


def _prune_canary_entries(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Golden-Path causal trajectory pruning: strip dead/tombstoned clicks, duplicate input/button re-clicks, and ad detours."""
    # Pre-pass: mark any `is_text_input` click that achieved ZERO successful typing before being superseded
    # by a later `is_text_input` click (or task end) — e.g. clicking a static `<h2>` heading (`changed=True`)
    # followed by `unfocused_typing` (`changed=False`) and then a corrected `<input>` click!
    dead_input_click_indices: set[int] = set()
    n_raw = len(history)
    for idx_h, entry_h in enumerate(history):
        act_h = entry_h.get("action") or {}
        if act_h.get("type") not in ("click", "double_click") or not _entry_input_flag(act_h) or act_h.get("clear_first"):
            continue
        saw_failed_type = False
        for j_h in range(idx_h + 1, n_raw):
            nxt_e = history[j_h]
            nxt_a = nxt_e.get("action") or {}
            nxt_o = nxt_e.get("outcome") or {}
            nxt_k = str(nxt_a.get("type") or "")
            if nxt_k in ("wait", "zoom", "checkpoint", "batch_interrupted"):
                continue
            if nxt_k in ("type", "type_secret", "type_totp", "await_otp"):
                is_failed_t = (
                    not nxt_o.get("changed", True)
                    or bool(nxt_o.get("error"))
                    or bool(nxt_o.get("vetoed"))
                    or bool(nxt_o.get("blocked"))
                    or nxt_o.get("ok") is False
                )
                if is_failed_t:
                    saw_failed_type = True
                    continue
                # Reached a genuine `changed=True` typing step -> `idx_h` IS the causal focus click!
                saw_failed_type = False
                break
            if nxt_k in ("click", "double_click") and _entry_input_flag(nxt_a):
                # Superseded by a newer text-input click with zero successful typing after `idx_h`!
                dead_input_click_indices.add(idx_h)
                saw_failed_type = False
                break
            break
        if saw_failed_type:
            dead_input_click_indices.add(idx_h)

    filtered: list[dict[str, Any]] = []
    for raw_i, entry in enumerate(history):
        if raw_i in dead_input_click_indices:
            continue
        act = entry.get("action") or {}
        out = entry.get("outcome") or {}
        kind = act.get("type")
        if kind in (
            "checkpoint", "reset", "wait", "stopped", "search", "fetch",
            "human_rescued", "zoom", "budget_exceeded", "batch_interrupted", "operator_steer",
        ):
            continue
        if kind == "done":
            break
        # Strip tombstoned misses, safety vetoes, focus-gate blocks, and any `changed=False` step (including `type`!)
        if bool(out.get("vetoed")) or bool(out.get("blocked")) or bool(out.get("error")) or out.get("ok") is False:
            continue
        if (
            kind in (
                "click", "double_click", "right_click", "drag", "type",
                "press", "scroll", "await_otp", "await_ready", "type_secret", "type_totp",
            )
            and not out.get("changed", True)
        ):
            continue
        if kind in ("click", "double_click", "right_click"):
            tgt_raw = str(act.get("target") or "")
            # Strip browser-chrome Save Password bubble clicks & transient ad-dismiss detours
            if _CHROME_PASSWORD_BUBBLE_RE.search(tgt_raw) or _TRANSIENT_AD_DETOUR_RE.search(tgt_raw):
                continue
        filtered.append(entry)

    # Prune `click X -> immediate Alt+Left / Back` navigation detours & collapse consecutive identical/input clicks
    pruned: list[dict[str, Any]] = []
    i = 0
    while i < len(filtered):
        cur = filtered[i]
        cur_act = cur.get("action") or {}
        cur_is_input = _entry_input_flag(cur_act)
        if i + 1 < len(filtered):
            nxt_act = filtered[i + 1].get("action") or {}
            is_back_press = (
                nxt_act.get("type") == "press"
                and str(nxt_act.get("key") or "").lower().replace(" ", "") in ("alt+left", "xf86back")
            )
            is_back_click = (
                nxt_act.get("type") == "click"
                and str(nxt_act.get("target") or "").strip().lower() in ("back", "back button", "go back", "返回")
            )
            if cur_act.get("type") == "click" and not cur_is_input and (is_back_press or is_back_click):
                i += 2
                continue

        if (
            cur_act.get("type") == "press"
            and str(cur_act.get("key") or "").lower().replace(" ", "") in ("alt+left", "xf86back")
        ):
            # Orphan browser-back after popup stripping or misclick recovery: never bake into clean template!
            i += 1
            continue

        if pruned and cur_act.get("type") == "click":
            prev = pruned[-1]
            prev_act = prev.get("action") or {}
            prev_is_input = _entry_input_flag(prev_act)
            if prev_act.get("type") == "click":
                t_cur = re.sub(r"\s+", " ", str(cur_act.get("target") or "").strip().lower())
                t_prev = re.sub(r"\s+", " ", str(prev_act.get("target") or "").strip().lower())
                if not cur_is_input and not prev_is_input and _same_semantic_button_click(prev, cur):
                    # Collapse repeated clicks on the same CTA (`Login` x3, `Add to cart` x3, `View Cart` x2, `Proceed To Checkout` x3)
                    pruned[-1] = cur
                    i += 1
                    continue
                if cur_is_input and prev_is_input and not prev_act.get("clear_first"):
                    # Collapse duplicate focus re-clicks on the same `<input>` right before `type`!
                    kw_c = set(extract_label_keywords(t_cur))
                    kw_p = set(extract_label_keywords(t_prev))
                    same_input = bool((t_cur and t_cur == t_prev) or (kw_c and kw_p and (kw_c & kw_p)))
                    if not same_input:
                        c_cur = _entry_center_01(cur)
                        c_prev = _entry_center_01(prev)
                        if c_cur is not None and c_prev is not None:
                            same_input = math.hypot(c_cur[0] - c_prev[0], c_cur[1] - c_prev[1]) <= 0.14
                    if same_input:
                        pruned[-1] = cur
                        i += 1
                        continue

        pruned.append(cur)
        i += 1
    return pruned


def _tag_auth_login_prefix(compiled_steps: list[dict[str, Any]]) -> None:
    """Tag leading login steps (`block='auth_login'`) so already-logged-in followers skip them in 0 Tokens.

    Handles:
      - Direct login forms (`Email -> Password -> Log in`)
      - Top-bar modal openers (`[Cookie accept] -> Click 'Log in' -> Email -> Password -> Sign in`)
      - Two-stage login (`Click 'Sign in' -> Email -> Next -> Password -> Log in`)
      while never mis-tagging registration/signup flows that lack login/password markers.
    """
    if len(compiled_steps) < 3:
        return
    scan_limit = min(len(compiled_steps) - 1, 12)
    saw_auth_marker = False
    saw_credential_fill = False
    auth_end = -1
    for idx in range(scan_limit):
        st = compiled_steps[idx]
        op = st.get("op")
        tgt = str(st.get("target_template") or "")
        if _AUTH_HINT_RE.search(tgt) or op in ("type_secret", "type_totp"):
            saw_auth_marker = True
        if (
            op in ("type", "await_otp", "type_secret", "type_totp")
            and idx >= 1
            and compiled_steps[idx - 1].get("op") == "visual_click"
            and bool(compiled_steps[idx - 1].get("is_text_input"))
        ):
            prev_tgt = str(compiled_steps[idx - 1].get("target_template") or "")
            if saw_auth_marker or op in ("type_secret", "type_totp") or _AUTH_CREDENTIAL_INPUT_RE.search(prev_tgt):
                saw_credential_fill = True
            continue
        if saw_auth_marker and saw_credential_fill:
            is_submit_click = (
                op == "visual_click"
                and not bool(st.get("is_text_input"))
                and bool(_AUTH_SUBMIT_CTA_RE.search(tgt))
            )
            is_enter_press = op == "press" and str(st.get("key") or "").lower() in ("enter", "return")
            if is_submit_click or is_enter_press:
                # Look ahead for 2nd-stage password/OTP/TOTP prompt (`Email -> Next -> Password -> Log in -> 2FA`)
                has_stage2 = (
                    idx + 2 < len(compiled_steps)
                    and compiled_steps[idx + 1].get("op") == "visual_click"
                    and bool(compiled_steps[idx + 1].get("is_text_input"))
                    and (
                        bool(_AUTH_HINT_RE.search(str(compiled_steps[idx + 1].get("target_template") or "")))
                        or compiled_steps[idx + 2].get("op") in ("type_secret", "type_totp", "await_otp")
                    )
                )
                if not has_stage2:
                    auth_end = idx
                    break
    if saw_auth_marker and saw_credential_fill and 0 < auth_end < len(compiled_steps) - 1:
        for j in range(auth_end + 1):
            compiled_steps[j]["block"] = "auth_login"


def compile_playbook_from_run(
    site: str,
    goal: str,
    history: list[dict],
    step_images: dict[int, Image.Image] | None = None,
    *,
    viewport: tuple[int, int] = (1366, 768),
    version: int = 1,
    explicit_intent_sig: str | None = None,
    explicit_params: dict[str, Any] | None = None,
    dynamic_otps: list[str] | None = None,
) -> dict[str, Any] | None:
    """Compile a verified Canary/explorer run into Dual Artifacts + CSSV/Landmark-Guarded Teleo-Reactive Steps."""
    w, h = int(viewport[0]), int(viewport[1])
    vp_bucket = format_viewport_bucket((w, h))

    _, auto_sig, auto_params = extract_intent_and_params(site, goal)
    intent_sig = (explicit_intent_sig or auto_sig).strip()
    merged_params: dict[str, str] = {k: str(v) for k, v in auto_params.items() if v is not None}
    if explicit_params:
        for k, v in explicit_params.items():
            if v is not None and str(v) != "":
                merged_params[str(k)] = str(v)

    playbook_id = make_playbook_id(site, intent_sig, vp_bucket)
    # Prefer named slots over positional `{p0}` when both map the same concrete value!
    val_to_slot: dict[str, str] = {}
    for k, v in merged_params.items():
        if v and k.startswith("p") and k[1:].isdigit():
            val_to_slot[v] = "{" + k + "}"
    for k, v in merged_params.items():
        if v and not (k.startswith("p") and k[1:].isdigit()):
            val_to_slot[v] = "{" + k + "}"
    for otp_val in (dynamic_otps or []):
        if otp_val:
            val_to_slot[str(otp_val)] = "{__last_otp__}"

    raw_images = step_images or {}
    # Flatten any `call_skill` raw sub-steps (`skill_substeps`) into contiguous trajectory entries + frame map
    flat_history: list[dict[str, Any]] = []
    flat_images: dict[int, Image.Image] = {}
    for entry in history:
        orig_step = int(entry.get("step", len(flat_history)))
        act_e = entry.get("action") or {}
        if (
            act_e.get("type") == "call_skill"
            and isinstance(entry.get("skill_substeps"), list)
            and entry["skill_substeps"]
        ):
            sub_imgs = entry.get("_substep_images") or {}
            for sub_i, sub_e in enumerate(entry["skill_substeps"]):
                flat_idx = len(flat_history)
                flat_history.append({**sub_e, "step": flat_idx})
                sub_pil = (
                    sub_imgs.get(sub_e.get("step"))
                    or sub_imgs.get(sub_i)
                    or raw_images.get(orig_step)
                )
                if sub_pil is not None:
                    flat_images[flat_idx] = sub_pil
        else:
            flat_idx = len(flat_history)
            flat_history.append({**entry, "step": flat_idx})
            if orig_step in raw_images:
                flat_images[flat_idx] = raw_images[orig_step]

    pruned_entries = _prune_canary_entries(flat_history)
    compiled_steps: list[dict[str, Any]] = []
    for entry in pruned_entries:
        act = entry.get("action") or {}
        out = entry.get("outcome") or {}
        kind = act.get("type")
        step_no = int(entry.get("step", len(compiled_steps)))
        grounded = entry.get("grounded") or {}

        if kind == "call_skill":
            # Support pre-compiled `{"op": ...}` substeps when passed explicitly via `outcome["compiled_substeps"]`
            sub_steps = out.get("compiled_substeps")
            if isinstance(sub_steps, list) and sub_steps and all(isinstance(s, dict) and s.get("op") for s in sub_steps):
                for sub_st in sub_steps:
                    cp_st = dict(sub_st)
                    cp_st["step_id"] = len(compiled_steps) + 1
                    compiled_steps.append(cp_st)
                continue
            return None

        if kind in ("click", "double_click", "right_click", "hover"):
            box = normalize_box_01(grounded.get("box") or act.get("approx_box") or act.get("box"))
            gx = grounded.get("x")
            gy = grounded.get("y")
            if box is None and gx is not None and gy is not None:
                cx01, cy01 = float(gx) / max(1, w), float(gy) / max(1, h)
                box = normalize_box_01({"left": cx01 - 0.025, "right": cx01 + 0.025,
                                        "top": cy01 - 0.025, "bottom": cy01 + 0.025})
            if box is None:
                return None

            cx_px = (box["left"] + box["right"]) * 0.5 * w
            cy_px = (box["top"] + box["bottom"]) * 0.5 * h
            bw_px = (box["right"] - box["left"]) * w
            bh_px = (box["bottom"] - box["top"]) * h
            # Adaptive full-pill aspect ratio template (`28..112 x 24..56`) distinguishes wide vs narrow buttons!
            pw = max(28, min(112, int(round(bw_px)) + 10))
            ph = max(24, min(56, int(round(bh_px)) + 8))

            patch_b64 = None
            corner2_b64 = None
            corner2_delta_px = None
            chroma_sig = None
            anchor_xy = (cx_px, cy_px)
            anchor_offset_px = [0.0, 0.0]
            if step_no in flat_images:
                s_img = flat_images[step_no]
                is_input_ctrl = bool(act.get("is_text_input"))
                # Wide text inputs (>128x64) have empty interior / 1D rails at center -> use 2D dual-corner caliper;
                # wide buttons ("Proceed To Checkout") keep their textured center glyph patch first!
                need_caliper = is_input_ctrl and (bw_px > 128.0 or bh_px > 64.0)
                if not need_caliper:
                    patch_b64 = extract_edge_patch_b64(s_img, (cx_px, cy_px), patch_w=pw, patch_h=ph)
                    if patch_b64 is None and (pw != PATCH_W or ph != PATCH_H):
                        pw, ph = PATCH_W, PATCH_H
                        patch_b64 = extract_edge_patch_b64(s_img, (cx_px, cy_px), patch_w=pw, patch_h=ph)
                if patch_b64 is None:
                    # Wide/tall controls (>128x64, e.g. 600x46 input or 600x180 textarea): 2D dual-corner caliper (`┌` + `┘`)!
                    pw, ph = PATCH_W, PATCH_H
                    bx0_px = box["left"] * w
                    by0_px = box["top"] * h
                    bx1_px = box["right"] * w
                    by1_px = box["bottom"] * h
                    c2_x, c2_y = bx1_px - 6.0, by1_px - 6.0
                    for cand_ax, cand_ay in (
                        (bx0_px + 6.0, by0_px + 6.0),
                        (bx0_px + 6.0, cy_px),
                        (bx1_px - 6.0, by0_px + 6.0),
                    ):
                        patch_b64 = extract_edge_patch_b64(s_img, (cand_ax, cand_ay), patch_w=pw, patch_h=ph)
                        if patch_b64 is not None:
                            anchor_xy = (cand_ax, cand_ay)
                            anchor_offset_px = [round(cx_px - cand_ax, 1), round(cy_px - cand_ay, 1)]
                            c2_cand = extract_edge_patch_b64(s_img, (c2_x, c2_y), patch_w=pw, patch_h=ph)
                            if c2_cand is not None and math.hypot(c2_x - cand_ax, c2_y - cand_ay) >= 24.0:
                                corner2_b64 = c2_cand
                                corner2_delta_px = [round(c2_x - cand_ax, 1), round(c2_y - cand_ay, 1)]
                            break
                if patch_b64 is None:
                    outer_b = normalize_box_01(act.get("approx_box") or act.get("box"))
                    if outer_b is not None and outer_b != box:
                        pw, ph = PATCH_W, PATCH_H
                        obx0 = outer_b["left"] * w
                        oby0 = outer_b["top"] * h
                        obx1 = outer_b["right"] * w
                        oby1 = outer_b["bottom"] * h
                        oc2_x, oc2_y = obx1 - 6.0, oby1 - 6.0
                        for cand_ax, cand_ay in (
                            (obx0 + 6.0, oby0 + 6.0),
                            (obx0 + 6.0, cy_px),
                            (obx1 - 6.0, oby0 + 6.0),
                        ):
                            patch_b64 = extract_edge_patch_b64(s_img, (cand_ax, cand_ay), patch_w=pw, patch_h=ph)
                            if patch_b64 is not None:
                                box = outer_b
                                anchor_xy = (cand_ax, cand_ay)
                                anchor_offset_px = [round(cx_px - cand_ax, 1), round(cy_px - cand_ay, 1)]
                                c2_cand = extract_edge_patch_b64(s_img, (oc2_x, oc2_y), patch_w=pw, patch_h=ph)
                                if c2_cand is not None and math.hypot(oc2_x - cand_ax, oc2_y - cand_ay) >= 24.0:
                                    corner2_b64 = c2_cand
                                    corner2_delta_px = [round(oc2_x - cand_ax, 1), round(oc2_y - cand_ay, 1)]
                                break
                chroma_sig = compute_lab_chroma_signature(s_img, box)

            # `search_roi` ALWAYS covers the full control `box ± (mx, my)` so `local_ocr_snap` never clips centered labels!
            mx, my = 95.0 / max(1, w), 85.0 / max(1, h)
            search_roi = normalize_box_01({
                "left": box["left"] - mx, "right": box["right"] + mx,
                "top": box["top"] - my, "bottom": box["bottom"] + my,
            })

            raw_target = str(act.get("target") or "")
            target_txt = _templatize_text(raw_target, val_to_slot)
            is_opt = bool(act.get("optional")) or bool(_OPTIONAL_POPUP_DISMISS_RE.search(raw_target))
            raw_btn = act.get("button")
            btn_num = (
                3
                if (kind == "right_click" or str(raw_btn or "").lower() in ("right", "3", "secondary"))
                else (2 if str(raw_btn or "").lower() in ("middle", "2") else 1)
            )
            n_clicks = 2 if kind == "double_click" else max(1, min(3, int(act.get("clicks") or 1)))
            vc_step: dict[str, Any] = {
                "step_id": len(compiled_steps) + 1,
                "op": "visual_click",
                "target_template": target_txt,
                "is_text_input": bool(act.get("is_text_input")) and kind != "hover",
                "optional": is_opt,
                "locator": {
                    "prior_box": box,
                    "search_roi": search_roi,
                    "edge_patch_b64": patch_b64,
                    "patch_w": pw,
                    "patch_h": ph,
                    "anchor_offset_px": anchor_offset_px,
                    "corner2_patch_b64": corner2_b64,
                    "corner2_delta_px": corner2_delta_px,
                    "chroma": chroma_sig,
                    "landmark": encode_landmark_anchor(box, w, h),
                    "min_ncc_score": 0.78,
                },
            }
            if kind == "hover":
                vc_step["gesture"] = "hover"
            if btn_num != 1:
                vc_step["button"] = btn_num
            if n_clicks != 1:
                vc_step["clicks"] = n_clicks
            if act.get("clear_first"):
                vc_step["clear_first"] = True
            compiled_steps.append(vc_step)

        elif kind == "drag":
            fb = normalize_box_01(grounded.get("from_box") or act.get("from_box") or act.get("start_box"))
            tb = normalize_box_01(grounded.get("to_box") or act.get("to_box") or act.get("end_box"))
            if fb is None and grounded.get("x1") is not None and grounded.get("y1") is not None:
                x1n, y1n = float(grounded["x1"]) / max(1, w), float(grounded["y1"]) / max(1, h)
                fb = normalize_box_01({"left": x1n - 0.02, "right": x1n + 0.02, "top": y1n - 0.02, "bottom": y1n + 0.02})
            if tb is None and grounded.get("x2") is not None and grounded.get("y2") is not None:
                x2n, y2n = float(grounded["x2"]) / max(1, w), float(grounded["y2"]) / max(1, h)
                tb = normalize_box_01({"left": x2n - 0.02, "right": x2n + 0.02, "top": y2n - 0.02, "bottom": y2n + 0.02})
            if fb is None or tb is None:
                return None
            compiled_steps.append({
                "step_id": len(compiled_steps) + 1,
                "op": "drag",
                "target_template": _templatize_text(str(act.get("target") or ""), val_to_slot),
                "from_box": fb,
                "to_box": tb,
            })

        elif kind == "type":
            pre_tmpl = str(act.get("text_template") or "").strip()
            if _QUOTED_SLOT_RE.fullmatch(f"'{pre_tmpl}'") or (
                pre_tmpl.startswith("{") and pre_tmpl.endswith("}") and _SLOT_RE.fullmatch(pre_tmpl)
            ):
                txt = pre_tmpl
            else:
                raw_txt = str(act.get("text") or "")
                if raw_txt == "<REDACTED>":
                    return None
                txt = _templatize_text(raw_txt, val_to_slot)
            t_step: dict[str, Any] = {
                "step_id": len(compiled_steps) + 1,
                "op": "type",
                "text_template": txt,
            }
            if act.get("clear_first"):
                t_step["clear_first"] = True
            compiled_steps.append(t_step)

        elif kind == "type_secret":
            ts_step: dict[str, Any] = {
                "step_id": len(compiled_steps) + 1,
                "op": "type_secret",
                "field": str(act.get("field") or "password"),
            }
            if act.get("clear_first"):
                ts_step["clear_first"] = True
            compiled_steps.append(ts_step)

        elif kind == "type_totp":
            tt_step: dict[str, Any] = {
                "step_id": len(compiled_steps) + 1,
                "op": "type_totp",
            }
            if act.get("clear_first"):
                tt_step["clear_first"] = True
            compiled_steps.append(tt_step)

        elif kind == "press":
            compiled_steps.append({
                "step_id": len(compiled_steps) + 1,
                "op": "press",
                "key": str(act.get("key") or "Enter"),
            })

        elif kind == "scroll":
            default_dy = 0.0 if ("dx" in act and "dy" not in act) else 400.0
            sc_step: dict[str, Any] = {
                "step_id": len(compiled_steps) + 1,
                "op": "scroll",
                "dy": float(act.get("dy", default_dy)),
            }
            if float(act.get("dx", 0.0)) != 0.0:
                sc_step["dx"] = float(act.get("dx", 0.0))
            sc_box = normalize_box_01(grounded.get("box") or act.get("approx_box") or act.get("box"))
            if sc_box is not None:
                sc_step["target_box"] = sc_box
            compiled_steps.append(sc_step)

        elif kind == "await_otp":
            compiled_steps.append({
                "step_id": len(compiled_steps) + 1,
                "op": "await_otp",
                "sender_hint": str(act.get("sender_hint") or ""),
                "auto_type": bool(act.get("auto_type", True)),
            })

        elif kind == "file_dialog_pick":
            raw_fns = act.get("filenames")
            if isinstance(raw_fns, list) and raw_fns:
                fn_templates = [_templatize_text(Path(str(x)).name, val_to_slot) for x in raw_fns if str(x).strip()]
            else:
                single_s = str(act.get("media_slot") or act.get("path") or "").strip()
                fn_templates = [_templatize_text(Path(single_s).name, val_to_slot)] if single_s else []
            compiled_steps.append({
                "step_id": len(compiled_steps) + 1,
                "op": "file_dialog_pick",
                "filenames": fn_templates,
                "media_slot": fn_templates[0] if fn_templates else "",
                "loop_param": act.get("loop_param"),
            })

        elif kind == "await_ready":
            ar_box = normalize_box_01(grounded.get("box") or act.get("approx_box") or act.get("box"))
            compiled_steps.append({
                "step_id": len(compiled_steps) + 1,
                "op": "await_ready",
                "target_template": _templatize_text(str(act.get("target") or ""), val_to_slot),
                "target_box": ar_box,
                "timeout_s": float(act.get("timeout_s") or 60.0),
            })
        else:
            return None

    if not compiled_steps:
        return None

    _tag_auth_login_prefix(compiled_steps)
    norm_site = (site or "generic").strip().lower()
    semantic_sop = distill_semantic_sop(norm_site, intent_sig, compiled_steps)
    mined_skills = mine_micro_skills_from_compiled_steps(norm_site, compiled_steps)
    return {
        "playbook_id": playbook_id,
        "site": norm_site,
        "intent_sig": intent_sig,
        "canonical_sig": canonical_positional_intent_sig(intent_sig),
        "viewport": [w, h],
        "viewport_bucket": vp_bucket,
        "semantic_sop": semantic_sop,
        "version": int(version),
        "steps": compiled_steps,
        "mined_skills": mined_skills,
        "created_at": time.time(),
    }


def _render_template(tpl: str, params: dict[str, Any]) -> str:
    """Single-pass `{slot}` substitution (supports `{p0}` and named `{email}`, immune to cross-slot injection)."""
    if not tpl or not params:
        return tpl
    return _SLOT_RE.sub(lambda m: str(params[m.group(1)]) if m.group(1) in params else m.group(0), tpl)


class ReflexRunner:
    """Zero-Token pure-visual executor with CSSV Tri-Modal verification, Teleo-Reactive skip-ahead & PIC micro-skills."""

    def __init__(
        self,
        *,
        min_ncc_score: float = 0.78,
        should_stop=None,
        ocr_fn: Callable[[Image.Image], str] | None = None,
        rng: random.Random | None = None,
    ):
        self.min_ncc_score = min_ncc_score
        self.should_stop = should_stop
        self.ocr_fn = ocr_fn
        self.rng = rng or random.Random()

    def _match_visual_click(
        self,
        img: Image.Image,
        st: dict[str, Any],
        params: dict[str, Any],
        *,
        recorded_viewport: list[int] | tuple[int, int] | None = None,
        container_box_01: dict[str, float] | None = None,
        layout_drift_01: tuple[float, float] = (0.0, 0.0),
    ) -> tuple[dict[str, float] | None, str, float, str]:
        ldx, ldy = float(layout_drift_01[0]), float(layout_drift_01[1])
        has_carried_drift = container_box_01 is None and (abs(ldx) >= 0.015 or abs(ldy) >= 0.015)
        if has_carried_drift:
            loc_orig = st.get("locator") or {}
            pb_orig = normalize_box_01(loc_orig.get("prior_box"))
            if pb_orig is not None:
                shifted_pb = normalize_box_01({
                    "left": pb_orig["left"] + ldx,
                    "right": pb_orig["right"] + ldx,
                    "top": pb_orig["top"] + ldy,
                    "bottom": pb_orig["bottom"] + ldy,
                })
                if shifted_pb is not None:
                    tx_d = 42.0 / max(1, img.width)
                    ty_d = 36.0 / max(1, img.height)
                    tight_shifted_roi = normalize_box_01({
                        "left": shifted_pb["left"] - tx_d,
                        "right": shifted_pb["right"] + tx_d,
                        "top": shifted_pb["top"] - ty_d,
                        "bottom": shifted_pb["bottom"] + ty_d,
                    })
                    shifted_st = {
                        **st,
                        "locator": {
                            **loc_orig,
                            "prior_box": shifted_pb,
                            "search_roi": tight_shifted_roi or shifted_pb,
                        },
                        "_tight_drift_probe": True,
                    }
                    hb_s, src_s, conf_s, txt_s = self._match_visual_click(
                        img,
                        shifted_st,
                        params,
                        recorded_viewport=recorded_viewport,
                        container_box_01=container_box_01,
                        layout_drift_01=(0.0, 0.0),
                    )
                    if hb_s is not None:
                        return hb_s, src_s, conf_s, txt_s

        loc = st.get("locator") or {}
        target_txt = _render_template(str(st.get("target_template") or ""), params)
        min_ncc = float(loc.get("min_ncc_score", self.min_ncc_score))
        is_input = bool(st.get("is_text_input"))
        pw = int(loc.get("patch_w") or PATCH_W)
        ph = int(loc.get("patch_h") or PATCH_H)
        tpl_chroma = loc.get("chroma")

        vp_mismatch = (
            recorded_viewport is not None
            and len(recorded_viewport) >= 2
            and (int(recorded_viewport[0]) != img.width or int(recorded_viewport[1]) != img.height)
        )
        if container_box_01 is not None or (vp_mismatch and loc.get("landmark")):
            pb, roi = project_landmark_roi(
                loc.get("landmark"),
                loc.get("prior_box"),
                img.width,
                img.height,
                container_box_01=container_box_01,
            )
        else:
            pb = normalize_box_01(loc.get("prior_box"))
            roi = normalize_box_01(loc.get("search_roi") or pb)

        def _cssv_accept(cand_box: dict[str, float] | None, *, already_ocr_matched: bool = False) -> bool:
            if not cand_box:
                return False
            cand_chroma = compute_lab_chroma_signature(img, cand_box)
            c_ok, _ = check_chroma_compatible(tpl_chroma, cand_chroma)
            if not c_ok:
                return False
            # When `local_ocr_snap` already matched `target_txt` (`already_ocr_matched=True`), skip redundant 2nd OCR
            # on the tight word box unless a custom test `self.ocr_fn` hook was explicitly injected!
            if not already_ocr_matched or self.ocr_fn is not None:
                l_ok, _ = check_lexical_antonym_and_label(
                    img, cand_box, target_txt, is_text_input=is_input, ocr_fn=self.ocr_fn
                )
                if not l_ok:
                    return False
            if str(st.get("gesture") or "click") != "hover":
                cx_c = (float(cand_box["left"]) + float(cand_box["right"])) * 0.5 * img.width
                cy_c = (float(cand_box["top"]) + float(cand_box["bottom"])) * 0.5 * img.height
                d_ok, _ = check_destructive_click_veto(
                    img, cx_c, cy_c, target_txt, is_text_input=is_input, ocr_fn=self.ocr_fn
                )
                if not d_ok:
                    return False
            return True

        raw_off = loc.get("anchor_offset_px") or [0.0, 0.0]
        off_x = float(raw_off[0]) if len(raw_off) >= 2 else 0.0
        off_y = float(raw_off[1]) if len(raw_off) >= 2 else 0.0
        orig_prior = normalize_box_01(loc.get("prior_box"))
        sx = (
            img.width / max(1.0, float(recorded_viewport[0]))
            if (vp_mismatch and recorded_viewport and len(recorded_viewport) >= 2)
            else 1.0
        )
        sy = (
            img.height / max(1.0, float(recorded_viewport[1]))
            if (vp_mismatch and recorded_viewport and len(recorded_viewport) >= 2)
            else 1.0
        )

        edge_roi = roi
        if (off_x != 0.0 or off_y != 0.0) and pb is not None and container_box_01 is None:
            fixed_ax = ((pb["left"] + pb["right"]) * 0.5 * img.width - off_x) / max(1, img.width)
            fixed_ay = ((pb["top"] + pb["bottom"]) * 0.5 * img.height - off_y) / max(1, img.height)
            if st.get("_tight_drift_probe"):
                mx_a, my_a = 42.0 / max(1, img.width), 34.0 / max(1, img.height)
            else:
                mx_a, my_a = 105.0 / max(1, img.width), 92.0 / max(1, img.height)
            if vp_mismatch and orig_prior is not None:
                # Span BOTH fixed-column corner and responsive percentage-width corner (`1440->1920` fluid layouts)!
                prop_ax = ((orig_prior["left"] + orig_prior["right"]) * 0.5 * img.width - off_x * sx) / max(1, img.width)
                prop_ay = ((orig_prior["top"] + orig_prior["bottom"]) * 0.5 * img.height - off_y * sy) / max(1, img.height)
                edge_roi = normalize_box_01({
                    "left": min(fixed_ax, prop_ax) - mx_a,
                    "right": max(fixed_ax, prop_ax) + mx_a,
                    "top": min(fixed_ay, prop_ay) - my_a,
                    "bottom": max(fixed_ay, prop_ay) + my_a,
                }) or roi
            else:
                edge_roi = normalize_box_01({
                    "left": fixed_ax - mx_a,
                    "right": fixed_ax + mx_a,
                    "top": fixed_ay - my_a,
                    "bottom": fixed_ay + my_a,
                }) or roi

        def _resolve_caliper_center(found_xy: tuple[float, float]) -> tuple[bool, float, float]:
            c2_b64 = loc.get("corner2_patch_b64")
            c2_delta = loc.get("corner2_delta_px")
            if not c2_b64 or not c2_delta or len(c2_delta) < 2:
                return (
                    True,
                    max(2.0, min(img.width - 3.0, found_xy[0] + off_x)),
                    max(2.0, min(img.height - 3.0, found_xy[1] + off_y)),
                )
            dx0, dy0 = float(c2_delta[0]), float(c2_delta[1])
            scale_modes: list[tuple[float, float, float, float]] = [(dx0, dy0, off_x, off_y)]
            if vp_mismatch and abs(sx - 1.0) > 0.02:
                scale_modes.append((dx0 * sx, dy0, off_x * sx, off_y))
            if vp_mismatch and (abs(sx - 1.0) > 0.02 or abs(sy - 1.0) > 0.02):
                scale_modes.append((dx0 * sx, dy0 * sy, off_x * sx, off_y * sy))

            tol_x, tol_y = (pw * 0.5 + 16.0) / img.width, (ph * 0.5 + 16.0) / img.height
            for cand_dx, cand_dy, cand_ox, cand_oy in scale_modes:
                exp_c2x = found_xy[0] + cand_dx
                exp_c2y = found_xy[1] + cand_dy
                if not (4.0 <= exp_c2x <= img.width - 4.0 and 4.0 <= exp_c2y <= img.height - 4.0):
                    continue
                c2_roi = normalize_box_01({
                    "left": exp_c2x / img.width - tol_x,
                    "right": exp_c2x / img.width + tol_x,
                    "top": exp_c2y / img.height - tol_y,
                    "bottom": exp_c2y / img.height + tol_y,
                })
                if not c2_roi:
                    continue
                c2_score, _ = match_edge_patch_ncc(img, c2_b64, c2_roi, patch_w=pw, patch_h=ph)
                if c2_score >= 0.68:
                    return (
                        True,
                        max(2.0, min(img.width - 3.0, found_xy[0] + cand_ox)),
                        max(2.0, min(img.height - 3.0, found_xy[1] + cand_oy)),
                    )
            return False, 0.0, 0.0

        # Anchor 1 (Fastest, <4ms): Adaptive Full-Pill / Dual-Corner Sobel Edge-ZNCC + CSSV Gate
        has_dynamic_target = "{" in str(st.get("target_template") or "")
        if not has_dynamic_target and loc.get("edge_patch_b64") and edge_roi:
            score, center = match_edge_patch_ncc(img, loc["edge_patch_b64"], edge_roi, patch_w=pw, patch_h=ph)
            if center is not None and score >= min_ncc:
                cal_ok, cx, cy = _resolve_caliper_center(center)
                if cal_ok:
                    ref_b = pb or roi
                    hw = max(0.012, (ref_b["right"] - ref_b["left"]) * 0.5)
                    hh = max(0.012, (ref_b["bottom"] - ref_b["top"]) * 0.5)
                    hit_box = normalize_box_01({
                        "left": cx / img.width - hw,
                        "right": cx / img.width + hw,
                        "top": cy / img.height - hh,
                        "bottom": cy / img.height + hh,
                    })
                    if _cssv_accept(hit_box):
                        return hit_box, "reflex_edge_ncc", score, target_txt

        # Anchor 2: Local ROI OCR snap + CSSV Chroma/Disabled Gate (skip for text inputs so headings never hijack focus)
        if not bool(st.get("is_text_input")):
            snapped = local_ocr_snap(img, roi, target_txt, pad_x=48, pad_y=48)
            if snapped and _cssv_accept(snapped, already_ocr_matched=True):
                return snapped, "reflex_roi_ocr", 0.92, target_txt

        if has_dynamic_target and loc.get("edge_patch_b64") and edge_roi:
            score, center = match_edge_patch_ncc(img, loc["edge_patch_b64"], edge_roi, patch_w=pw, patch_h=ph)
            if center is not None and score >= min_ncc:
                cal_ok, cx, cy = _resolve_caliper_center(center)
                if cal_ok:
                    ref_b = pb or roi
                    hw = max(0.012, (ref_b["right"] - ref_b["left"]) * 0.5)
                    hh = max(0.012, (ref_b["bottom"] - ref_b["top"]) * 0.5)
                    hit_box = normalize_box_01({
                        "left": cx / img.width - hw,
                        "right": cx / img.width + hw,
                        "top": cy / img.height - hh,
                        "bottom": cy / img.height + hh,
                    })
                    if _cssv_accept(hit_box):
                        return hit_box, "reflex_edge_ncc", score, target_txt

        # Anchor 3: Drift-Tolerant Vertical Band (`±125px` Y, `±85px` X) for sticky/inline ad layout shifts + CSSV!
        base_b = pb or roi
        if base_b is not None and not st.get("_tight_drift_probe"):
            if not is_input:
                drift_snapped = local_ocr_snap(img, base_b, target_txt, pad_x=115, pad_y=140)
                if drift_snapped and _cssv_accept(drift_snapped, already_ocr_matched=True):
                    return drift_snapped, "reflex_drift_ocr", 0.90, target_txt
            if loc.get("edge_patch_b64"):
                dx_01 = 85.0 / max(1, img.width)
                dy_01 = 125.0 / max(1, img.height)
                if (off_x != 0.0 or off_y != 0.0) and pb is not None and container_box_01 is None:
                    ax_c = ((pb["left"] + pb["right"]) * 0.5 * img.width - off_x) / max(1, img.width)
                    ay_c = ((pb["top"] + pb["bottom"]) * 0.5 * img.height - off_y) / max(1, img.height)
                    drift_edge_roi = normalize_box_01({
                        "left": ax_c - dx_01,
                        "right": ax_c + dx_01,
                        "top": ay_c - dy_01,
                        "bottom": ay_c + dy_01,
                    })
                else:
                    drift_edge_roi = normalize_box_01({
                        "left": base_b["left"] - dx_01,
                        "right": base_b["right"] + dx_01,
                        "top": base_b["top"] - dy_01,
                        "bottom": base_b["bottom"] + dy_01,
                    })
                if drift_edge_roi is not None:
                    d_score, d_center = match_edge_patch_ncc(
                        img, loc["edge_patch_b64"], drift_edge_roi, patch_w=pw, patch_h=ph
                    )
                    if d_center is not None and d_score >= max(min_ncc, 0.80):
                        cal_ok_d, cx_d, cy_d = _resolve_caliper_center(d_center)
                        if cal_ok_d:
                            hw_d = max(0.012, (base_b["right"] - base_b["left"]) * 0.5)
                            hh_d = max(0.012, (base_b["bottom"] - base_b["top"]) * 0.5)
                            hit_box_d = normalize_box_01({
                                "left": cx_d / img.width - hw_d,
                                "right": cx_d / img.width + hw_d,
                                "top": cy_d / img.height - hh_d,
                                "bottom": cy_d / img.height + hh_d,
                            })
                            if _cssv_accept(hit_box_d):
                                return hit_box_d, "reflex_drift_edge_ncc", d_score, target_txt

        return None, "", 0.0, target_txt

    def _find_post_auth_skip_step(
        self,
        img: Image.Image,
        steps: list[dict[str, Any]],
        params: dict[str, Any],
        *,
        recorded_viewport: list[int] | None = None,
        goal: str = "",
    ) -> int | None:
        """If steps `0..k` are `block='auth_login'` and Follower is ALREADY logged in, jump to `k+1` in 0 Tokens!

        NEVER skips `auth_login` when:
          1. `goal` explicitly instructs logging/signing in, OR
          2. Any required `auth_login` input/submit step is still visible on screen, OR
          3. `steps[post_idx]` is a persistent global top-navbar link (`top < 0.14`, e.g. `'Products'`) visible while logged out!
        """
        if not steps or steps[0].get("block") != "auth_login":
            return None
        if goal and re.search(r"(\blog\s*in\b|\bsign\s*in\b|登录)", goal, re.IGNORECASE):
            return None
        post_idx = None
        for idx, st in enumerate(steps):
            if st.get("block") != "auth_login":
                post_idx = idx
                break
            if st.get("op") == "visual_click" and not st.get("optional"):
                auth_hit, _, _, _ = self._match_visual_click(
                    img, st, params, recorded_viewport=recorded_viewport
                )
                if auth_hit is not None:
                    # Login form is visibly present on screen -> account is NOT logged in!
                    return None
        if post_idx is None or post_idx >= len(steps):
            return None
        cand = steps[post_idx]
        if cand.get("op") == "visual_click":
            hit_box, _, _, _ = self._match_visual_click(
                img, cand, params, recorded_viewport=recorded_viewport
            )
            if hit_box is not None:
                return post_idx
        return None

    def find_reentry_step(
        self,
        desk: Any,
        playbook: dict[str, Any],
        params: dict[str, Any],
        *,
        from_step: int,
        goal: str = "",
    ) -> int | None:
        """Scan `steps[from_step:]` after obstacle recovery to re-enter zero-Token execution safely.

        Strictly bounded `<= first_unexecuted_data_step` so re-entry NEVER leapfrogs unexecuted
        `type` / `type_secret` / `type_totp` / `await_otp` / `file_dialog_pick` steps onto a global navbar link!
        """
        img = desk.get_pil_image() if hasattr(desk, "get_pil_image") else None
        if img is None:
            return None
        safe, _ = check_risk_sentinel(desk, img, allow_overlay_latch=False)
        if not safe:
            return None
        steps = playbook.get("steps") or []
        rec_vp = playbook.get("viewport")
        start = max(0, int(from_step))

        # Hard upper bound: NEVER skip past any unexecuted data-entry / file-pick step!
        first_data_step = len(steps)
        for idx_d in range(start, len(steps)):
            if steps[idx_d].get("op") in ("type", "type_secret", "type_totp", "await_otp", "file_dialog_pick"):
                first_data_step = idx_d
                break

        skipped_required_click = False
        for idx in range(start, first_data_step):
            st = steps[idx]
            op = st.get("op")
            if op == "visual_click":
                tgt_low = str(st.get("target_template") or "").lower()
                is_terminal_submit = any(
                    w in tgt_low for w in ("submit", "publish", "post", "complete signup", "发布", "提交")
                )
                # Anti-leapfrog guard: never skip over an unexecuted required click straight onto a persistent Submit CTA!
                if skipped_required_click and is_terminal_submit:
                    break
                hit_box, _, _, _ = self._match_visual_click(img, st, params, recorded_viewport=rec_vp)
                if hit_box is not None:
                    return idx
                if not st.get("optional"):
                    skipped_required_click = True

        if start == 0:
            skip_auth = self._find_post_auth_skip_step(
                img, steps, params, recorded_viewport=rec_vp, goal=goal
            )
            if skip_auth is not None:
                return skip_auth
        return None

    def run(
        self,
        desk: Any,
        playbook: dict[str, Any],
        params: dict[str, Any],
        *,
        start_step: int = 0,
        step_offset: int = 0,
        media_dir: str = "/workspace/media",
        mailbox_fetcher: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        secret_resolver: Callable[[str], tuple[str, dict[str, Any]]] | None = None,
        container_box_01: dict[str, float] | None = None,
        shuffle_inputs: bool = False,
        goal: str = "",
        approval_gate: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        site: str = "",
        profile_name: str = "",
    ) -> tuple[str, list[dict], dict[str, Any]]:
        """Execute `playbook` (or micro-skill steps) locally with 0 LLM calls.

        Returns `(status, executed_history, meta)` where `status` is `"done" | "handoff" | "cooldown" | "stopped"`.
        """
        raw_steps = list(playbook.get("steps") or [])
        # Never re-shuffle mid-run (`start_step > 0`) on partial-step re-entry!
        steps = (
            shuffle_commutative_input_pairs(raw_steps, rng=self.rng)
            if (shuffle_inputs and int(start_step) == 0)
            else raw_steps
        )
        rec_vp = playbook.get("viewport")
        runtime_params: dict[str, Any] = dict(params or {})
        history: list[dict] = []
        clipboard_history: list[str] = []
        reflex_step_images: dict[int, Image.Image] = {}
        typed_texts: list[str] = []
        t_start = time.time()

        idx = max(0, int(start_step))
        first_frame_guard = True
        input_focused = False
        recent_file_upload = False
        address_bar_armed = False
        verified_address_bar_url = ""
        layout_drift_01: tuple[float, float] = (0.0, 0.0)
        last_drift_wt = ((desk.window_titles() or [""])[0] if hasattr(desk, "window_titles") else "")
        while idx < len(steps):
            st = steps[idx]
            if self.should_stop is not None and self.should_stop():
                return "stopped", history, {
                    "stopped_at": idx,
                    "clipboard_history": clipboard_history,
                    "step_images": reflex_step_images,
                }

            img = desk.get_pil_image() if hasattr(desk, "get_pil_image") else None
            if img is None:
                return "handoff", history, {
                    "handoff_step": idx,
                    "reason": "no_pil_frame",
                    "clipboard_history": clipboard_history,
                    "step_images": reflex_step_images,
                }

            safe, sentinel_reason = check_risk_sentinel(
                desk, img, allow_overlay_latch=(not first_frame_guard)
            )
            first_frame_guard = False
            if not safe:
                return "handoff", history, {
                    "handoff_step": idx,
                    "reason": sentinel_reason,
                    "clipboard_history": clipboard_history,
                    "step_images": reflex_step_images,
                }

            op = st.get("op")
            if op != "press":
                address_bar_armed = False
            base_seq = desk.capture_change_seq() if hasattr(desk, "capture_change_seq") else None
            prev_clip = desk.read_clipboard() if hasattr(desk, "read_clipboard") else ""

            if op == "visual_click":
                cur_wt_pb = ((desk.window_titles() or [""])[0] if hasattr(desk, "window_titles") else "")
                if cur_wt_pb != last_drift_wt:
                    layout_drift_01 = (0.0, 0.0)
                    last_drift_wt = cur_wt_pb
                hit_box, match_source, match_conf, target_txt = self._match_visual_click(
                    img,
                    st,
                    runtime_params,
                    recorded_viewport=rec_vp,
                    container_box_01=container_box_01,
                    layout_drift_01=layout_drift_01,
                )
                if hit_box is None and recent_file_upload and not bool(st.get("is_text_input")):
                    # Post-upload CTA may still be gray/disabled while video transcodes -> wait locally in 0 Tokens!
                    loc_pb = normalize_box_01((st.get("locator") or {}).get("prior_box"))
                    r_wait = wait_until_target_ready(
                        desk,
                        target_txt,
                        loc_pb,
                        timeout_s=float(os.environ.get("SKY_UPLOAD_READY_TIMEOUT", "45.0")),
                        should_stop=self.should_stop,
                        ocr_fn=self.ocr_fn,
                        exclude_texts=typed_texts,
                    )
                    if (r_wait.get("banner") or {}).get("kind") == "cooldown":
                        b_cd = r_wait["banner"]
                        return "cooldown", history, {
                            "retry_after_s": int(b_cd.get("retry_after_s") or 180),
                            "reason": str(b_cd.get("raw_text") or "rate_limited"),
                            "clipboard_history": clipboard_history,
                            "step_images": reflex_step_images,
                        }
                    if r_wait.get("ready"):
                        img = desk.get_pil_image() if hasattr(desk, "get_pil_image") else img
                        if img is not None:
                            hit_box, match_source, match_conf, target_txt = self._match_visual_click(
                                img,
                                st,
                                runtime_params,
                                recorded_viewport=rec_vp,
                                container_box_01=container_box_01,
                            )
                if (
                    hit_box is None
                    and not st.get("optional")
                    and (len(history) > 0 or int(start_step) > 0)
                ):
                    # Short post-navigation / modal fade-in render poll (`4 x 0.35s = 1.4s` max) so `/view_cart`
                    # (`Proceed To Checkout`) and `Added!` modals (`View Cart`) settle without exiting `ReflexRunner`!
                    is_live_x11 = getattr(desk, "xd", None) is not None
                    for poll_i in range(4):
                        if self.should_stop is not None and self.should_stop():
                            break
                        if hasattr(desk, "_sleep"):
                            desk._sleep(0.35)
                        elif is_live_x11:
                            time.sleep(0.35)
                        else:
                            break
                        polled_img = desk.get_pil_image() if hasattr(desk, "get_pil_image") else None
                        if polled_img is None:
                            break
                        if not is_live_x11 and poll_i == 0 and dhash_bytes(polled_img) == dhash_bytes(img):
                            break
                        img = polled_img
                        cur_wt_poll = ((desk.window_titles() or [""])[0] if hasattr(desk, "window_titles") else "")
                        if cur_wt_poll != last_drift_wt:
                            layout_drift_01 = (0.0, 0.0)
                            last_drift_wt = cur_wt_poll
                        hit_box, match_source, match_conf, target_txt = self._match_visual_click(
                            img,
                            st,
                            runtime_params,
                            recorded_viewport=rec_vp,
                            container_box_01=container_box_01,
                            layout_drift_01=layout_drift_01,
                        )
                        if hit_box is not None:
                            break
                if hit_box is None:
                    # Teleo-Reactive Skip 1: Optional transient popup / GDPR Consent / Flair pill absent -> skip in 0 Tokens!
                    if st.get("optional"):
                        idx += 1
                        continue
                    # Teleo-Reactive Skip 2: Already logged-in account skips `auth_login` prefix in 0 Tokens!
                    if idx == 0 and st.get("block") == "auth_login":
                        skip_to = self._find_post_auth_skip_step(
                            img, steps, runtime_params, recorded_viewport=rec_vp, goal=goal
                        )
                        if skip_to is not None:
                            idx = skip_to
                            continue
                    return "handoff", history, {
                        "handoff_step": idx,
                        "reason": f"visual_anchor_miss:{target_txt[:50]}",
                        "clipboard_history": clipboard_history,
                        "step_images": reflex_step_images,
                    }

                is_input = bool(st.get("is_text_input"))
                orig_pb_step = normalize_box_01((st.get("locator") or {}).get("prior_box"))
                if orig_pb_step is not None and container_box_01 is None and not st.get("optional"):
                    obs_dx = ((hit_box["left"] + hit_box["right"]) - (orig_pb_step["left"] + orig_pb_step["right"])) * 0.5
                    obs_dy = ((hit_box["top"] + hit_box["bottom"]) - (orig_pb_step["top"] + orig_pb_step["bottom"])) * 0.5
                    if abs(obs_dx) <= 0.14 and abs(obs_dy) <= 0.24:
                        layout_drift_01 = (obs_dx, obs_dy)
                gesture = str(st.get("gesture") or "click")
                btn_num = int(st.get("button") or 1)
                n_clicks = max(1, int(st.get("clicks") or 1))
                clear_first_click = bool(st.get("clear_first", False))

                if approval_gate is not None and _is_reflex_outbound_submit_step(
                    "visual_click",
                    target_txt=target_txt,
                    is_input=is_input,
                    gesture=gesture,
                    has_typed=bool(typed_texts),
                ):
                    eff_site = site or str(playbook.get("site") or "generic")
                    dec = approval_gate({
                        "action_kind": "outbound_submit",
                        "site": eff_site,
                        "profile": profile_name or "default",
                        "target_label": target_txt or "submit",
                        "summary": f"VSCR 即将在 {eff_site} 执行「{target_txt or 'submit'}」",
                        "proposed_text": typed_texts[-1] if typed_texts else "",
                        "goal": goal,
                        "step": step_offset + len(history),
                        "reflex": True,
                    }) or {}
                    d_status = str(dec.get("status") or "rejected").lower()
                    if d_status != "approved":
                        return "handoff", history, {
                            "handoff_step": idx,
                            "reason": f"approval_gate_{d_status}:{target_txt[:50]}",
                            "approval_decision": dec,
                            "clipboard_history": clipboard_history,
                            "step_images": reflex_step_images,
                        }

                if gesture != "hover":
                    input_focused = bool(is_input and btn_num == 1)
                    address_bar_armed = False

                if gesture == "hover":
                    if hasattr(desk, "hover_box"):
                        px, py = desk.hover_box(hit_box)
                    else:
                        px, py = sample_box_point(hit_box, desk.width, desk.height, rng=self.rng)
                        if hasattr(desk, "hover"):
                            desk.hover(px, py)
                        else:
                            desk.move_to(px, py)
                    _, changed, waited = desk.wait_for_change(since=base_seq, fast_focus=True, timeout=0.8)
                    step_no_cur = step_offset + len(history)
                    reflex_step_images[step_no_cur] = img
                    history.append({
                        "step": step_no_cur,
                        "action": {"type": "hover", "target": target_txt, "reflex": True},
                        "grounded": {"box": hit_box, "x": round(px, 1), "y": round(py, 1),
                                     "confidence": match_conf, "source": match_source},
                        "outcome": {"changed": changed, "wait_s": round(waited, 2), "reflex": True},
                    })
                    idx += 1
                    continue

                if not is_input:
                    recent_file_upload = False
                if not is_input and hasattr(desk, "expect_visual_jump"):
                    desk.expect_visual_jump(0.8)
                elif is_input and hasattr(desk, "expect_visual_jump"):
                    desk.expect_visual_jump(0.45)
                sample_hit_box = _refine_input_box_pb(img, hit_box) if is_input else hit_box
                if n_clicks == 2 and btn_num == 1 and hasattr(desk, "double_click_box"):
                    px, py = desk.double_click_box(sample_hit_box)
                elif btn_num == 3 and n_clicks == 1 and hasattr(desk, "right_click_box"):
                    px, py = desk.right_click_box(sample_hit_box)
                elif btn_num != 1 or n_clicks != 1:
                    try:
                        px, py = desk.click_box(sample_hit_box, button=btn_num, clicks=n_clicks)
                    except TypeError:
                        px, py = desk.click_box(sample_hit_box)
                else:
                    px, py = desk.click_box(sample_hit_box)
                if is_input and btn_num == 1:
                    px, py, hit_box, _ = probe_ibeam_input_focus(desk, hit_box, px, py, base_seq=base_seq)
                if clear_first_click:
                    if hasattr(desk, "clear_focused_input"):
                        desk.clear_focused_input()
                    else:
                        desk.press("ctrl+a")
                        desk.press("BackSpace")
                _, changed, waited = desk.wait_for_change(
                    since=base_seq,
                    fast_focus=is_input,
                    timeout=4.5,
                )
                out_dict: dict[str, Any] = {"changed": changed, "wait_s": round(waited, 2), "reflex": True}
                if hasattr(desk, "read_clipboard"):
                    cur_clip = desk.read_clipboard()
                    if cur_clip and cur_clip != prev_clip:
                        clean_clip = cur_clip.strip()[:500]
                        clipboard_history.append(clean_clip)
                        out_dict["clipboard"] = clean_clip
                        changed = True
                        out_dict["changed"] = True
                step_no_cur = step_offset + len(history)
                reflex_step_images[step_no_cur] = img
                rec_act_type = (
                    "right_click"
                    if (btn_num == 3 and n_clicks == 1)
                    else ("double_click" if (n_clicks == 2 and btn_num == 1) else "click")
                )
                rec_act: dict[str, Any] = {
                    "type": rec_act_type,
                    "target": target_txt,
                    "is_text_input": is_input,
                    "reflex": True,
                }
                if rec_act_type == "click" and btn_num != 1:
                    rec_act["button"] = "right" if btn_num == 3 else btn_num
                if rec_act_type == "click" and n_clicks != 1:
                    rec_act["clicks"] = n_clicks
                if clear_first_click:
                    rec_act["clear_first"] = True
                history.append({
                    "step": step_no_cur,
                    "action": rec_act,
                    "grounded": {"box": hit_box, "x": round(px, 1), "y": round(py, 1),
                                 "confidence": match_conf, "source": match_source},
                    "outcome": out_dict,
                })
                if not changed and not is_input:
                    if st.get("optional"):
                        idx += 1
                        continue
                    return "handoff", history, {
                        "handoff_step": idx + 1,
                        "reason": "post_click_no_change",
                        "clipboard_history": clipboard_history,
                        "step_images": reflex_step_images,
                    }

            elif op == "drag":
                input_focused = False
                fb = normalize_box_01(st.get("from_box"))
                tb = normalize_box_01(st.get("to_box"))
                if fb is None or tb is None:
                    return "handoff", history, {
                        "handoff_step": idx,
                        "reason": "invalid_drag_boxes",
                        "clipboard_history": clipboard_history,
                        "step_images": reflex_step_images,
                    }
                if hasattr(desk, "drag_box_to_box"):
                    (x1, y1), (x2, y2) = desk.drag_box_to_box(fb, tb)
                else:
                    x1, y1 = sample_box_point(fb, desk.width, desk.height, rng=self.rng)
                    x2, y2 = sample_box_point(tb, desk.width, desk.height, rng=self.rng)
                    desk.drag(x1, y1, x2, y2)
                _, changed, waited = desk.wait_for_change(since=base_seq, timeout=3.5)
                step_no_cur = step_offset + len(history)
                reflex_step_images[step_no_cur] = img
                history.append({
                    "step": step_no_cur,
                    "action": {"type": "drag", "from_box": fb, "to_box": tb, "reflex": True},
                    "grounded": {"from_box": fb, "to_box": tb,
                                 "x1": round(x1, 1), "y1": round(y1, 1),
                                 "x2": round(x2, 1), "y2": round(y2, 1),
                                 "source": "reflex_drag"},
                    "outcome": {"changed": changed, "wait_s": round(waited, 2), "reflex": True},
                })

            elif op == "type":
                input_focused = True
                txt = _render_template(str(st.get("text_template") or ""), runtime_params)
                clear_first_t = bool(st.get("clear_first", False))
                if len(txt.strip()) >= 8:
                    typed_texts.append(txt)
                if clear_first_t:
                    if hasattr(desk, "clear_focused_input"):
                        desk.clear_focused_input()
                    else:
                        desk.press("ctrl+a")
                        desk.press("BackSpace")
                desk.type_text(txt)
                _, changed, waited = desk.wait_for_change(since=base_seq, fast_focus=True, timeout=0.6)
                t_act: dict[str, Any] = {"type": "type", "text": txt, "reflex": True}
                if clear_first_t:
                    t_act["clear_first"] = True
                history.append({
                    "step": step_offset + len(history),
                    "action": t_act,
                    "outcome": {"changed": changed, "wait_s": round(waited, 2), "reflex": True},
                })

            elif op in ("type_secret", "type_totp"):
                if secret_resolver is None:
                    return "handoff", history, {
                        "handoff_step": idx,
                        "reason": "no_secret_resolver",
                        "clipboard_history": clipboard_history,
                        "step_images": reflex_step_images,
                    }
                focus_ok = (
                    desk.cursor_shape() in ("ibeam", "wait", "")
                    if (getattr(desk, "cursor_focus_verify", False) and hasattr(desk, "cursor_shape"))
                    else (bool(input_focused) or (hasattr(desk, "cursor_shape") and desk.cursor_shape() == "ibeam"))
                )
                if not focus_ok:
                    return "handoff", history, {
                        "handoff_step": idx,
                        "reason": "unfocused_secret_field_refused",
                        "clipboard_history": clipboard_history,
                        "step_images": reflex_step_images,
                    }
                req_field = "totp" if op == "type_totp" else str(st.get("field") or "password")
                clear_first_s = bool(st.get("clear_first", False))
                cur_win_t = ""
                if hasattr(desk, "window_titles"):
                    wt_list = desk.window_titles() or []
                    cur_win_t = str(wt_list[0]) if wt_list else ""
                # Only pass `active_url` when explicitly captured from the browser address bar (`ctrl+l -> ctrl+c`),
                # never from arbitrary share-link clipboard contents!
                sec_ctx = {"active_url": verified_address_bar_url, "window_title": cur_win_t}
                try:
                    try:
                        secret_val, secret_meta = secret_resolver(req_field, sec_ctx)  # type: ignore[call-arg]
                    except TypeError:
                        secret_val, secret_meta = secret_resolver(req_field)
                except (KeyError, PermissionError, ValueError) as exc:
                    return "handoff", history, {
                        "handoff_step": idx,
                        "reason": f"reflex_secret_error:{type(exc).__name__}:{exc}",
                        "clipboard_history": clipboard_history,
                        "step_images": reflex_step_images,
                    }
                if hasattr(desk, "type_secret_physical"):
                    desk.type_secret_physical(secret_val, clear_first=clear_first_s)
                else:
                    if clear_first_s and hasattr(desk, "clear_focused_input"):
                        desk.clear_focused_input()
                    desk.type_text(secret_val, allow_typo=False)
                input_focused = True
                _, changed, waited = desk.wait_for_change(since=base_seq, fast_focus=True, timeout=0.6)
                s_act: dict[str, Any] = {"type": op, "reflex": True}
                if op == "type_secret":
                    s_act["field"] = req_field
                if clear_first_s:
                    s_act["clear_first"] = True
                s_out: dict[str, Any] = {"changed": changed, "wait_s": round(waited, 2), "reflex": True}
                if op == "type_totp":
                    s_out["totp_filled"] = True
                    if secret_meta.get("remaining_s") is not None:
                        s_out["totp_remaining_s"] = int(secret_meta["remaining_s"])
                else:
                    s_out["secret_filled"] = True
                    s_out["field"] = req_field
                history.append({
                    "step": step_offset + len(history),
                    "action": s_act,
                    "outcome": s_out,
                })

            elif op == "press":
                key = str(st.get("key") or "Enter")
                norm_k = key.lower().replace(" ", "")
                if approval_gate is not None and _is_reflex_outbound_submit_step(
                    "press",
                    key=key,
                    has_typed=bool(typed_texts),
                ):
                    eff_site = site or str(playbook.get("site") or "generic")
                    dec = approval_gate({
                        "action_kind": "outbound_submit",
                        "site": eff_site,
                        "profile": profile_name or "default",
                        "target_label": f"press:{key}",
                        "summary": f"VSCR 即将在 {eff_site} 执行快捷键「{key}」提交",
                        "proposed_text": typed_texts[-1] if typed_texts else "",
                        "goal": goal,
                        "step": step_offset + len(history),
                        "reflex": True,
                    }) or {}
                    d_status = str(dec.get("status") or "rejected").lower()
                    if d_status != "approved":
                        return "handoff", history, {
                            "handoff_step": idx,
                            "reason": f"approval_gate_{d_status}:press:{key}",
                            "approval_decision": dec,
                            "clipboard_history": clipboard_history,
                            "step_images": reflex_step_images,
                        }
                was_armed = address_bar_armed
                if norm_k in ("ctrl+l", "control+l", "alt+d", "meta+l"):
                    address_bar_armed = True
                elif norm_k in ("ctrl+c", "control+c", "meta+c") and was_armed:
                    address_bar_armed = True
                else:
                    address_bar_armed = False
                if key.lower() == "tab":
                    input_focused = True
                elif key.lower() in ("enter", "return", "escape", "esc"):
                    input_focused = False
                is_copy_chord = "c" in key.lower() and ("ctrl" in key.lower() or "control" in key.lower())
                if key.lower() in ("enter", "return") and hasattr(desk, "expect_visual_jump"):
                    desk.expect_visual_jump(1.0)
                desk.press(key)
                _, changed, waited = desk.wait_for_change(since=base_seq, fast_focus=is_copy_chord, timeout=4.5)
                out_p: dict[str, Any] = {"changed": changed, "wait_s": round(waited, 2), "reflex": True}
                if hasattr(desk, "read_clipboard"):
                    cur_clip = desk.read_clipboard()
                    if cur_clip and cur_clip != prev_clip:
                        clean_clip = cur_clip.strip()[:500]
                        clipboard_history.append(clean_clip)
                        out_p["clipboard"] = clean_clip
                        changed = True
                        out_p["changed"] = True
                        if address_bar_armed and is_copy_chord and clean_clip.startswith(("http://", "https://")):
                            verified_address_bar_url = clean_clip
                            address_bar_armed = False
                history.append({
                    "step": step_offset + len(history),
                    "action": {"type": "press", "key": key, "reflex": True},
                    "outcome": out_p,
                })
                if not changed and key.lower() not in ("tab", "escape", "esc"):
                    return "handoff", history, {
                        "handoff_step": idx + 1,
                        "reason": f"post_press_no_change:{key}",
                        "clipboard_history": clipboard_history,
                        "step_images": reflex_step_images,
                    }

            elif op == "scroll":
                input_focused = False
                dy = float(st.get("dy", 0.0))
                dx = float(st.get("dx", 0.0))
                tb = normalize_box_01(st.get("target_box"))
                sx, sy = (sample_box_point(tb, desk.width, desk.height, rng=self.rng) if tb else (None, None))
                try:
                    desk.scroll(dy, dx=dx, x=sx, y=sy)
                except TypeError:
                    desk.scroll(dy)
                _, changed, waited = desk.wait_for_change(since=base_seq, timeout=2.0)
                sc_act: dict[str, Any] = {"type": "scroll", "dy": dy, "reflex": True}
                if dx != 0.0:
                    sc_act["dx"] = dx
                if tb is not None:
                    sc_act["approx_box"] = [
                        round(tb["left"] * 1000, 1),
                        round(tb["top"] * 1000, 1),
                        round(tb["right"] * 1000, 1),
                        round(tb["bottom"] * 1000, 1),
                    ]
                history.append({
                    "step": step_offset + len(history),
                    "action": sc_act,
                    "outcome": {"changed": changed, "wait_s": round(waited, 2), "reflex": True},
                })

            elif op == "await_otp":
                if mailbox_fetcher is None:
                    return "handoff", history, {
                        "handoff_step": idx,
                        "reason": "no_mailbox_fetcher",
                        "clipboard_history": clipboard_history,
                        "step_images": reflex_step_images,
                    }
                otp_res = mailbox_fetcher({
                    "sender_hint": str(st.get("sender_hint") or ""),
                    "params": runtime_params,
                })
                if not otp_res.get("ok"):
                    return "handoff", history, {
                        "handoff_step": idx,
                        "reason": f"reflex_otp_miss:{otp_res.get('error')}",
                        "clipboard_history": clipboard_history,
                        "step_images": reflex_step_images,
                    }
                otp_code = otp_res.get("otp_code")
                auto_t = bool(st.get("auto_type", True))
                if otp_code:
                    runtime_params["__last_otp__"] = str(otp_code)
                    if auto_t:
                        try:
                            desk.type_text(str(otp_code), allow_typo=False)
                        except TypeError:
                            desk.type_text(str(otp_code))
                        desk.wait_for_change(since=base_seq, fast_focus=True, timeout=0.6)
                history.append({
                    "step": step_offset + len(history),
                    "action": {"type": "await_otp", "sender_hint": st.get("sender_hint", ""), "auto_type": auto_t, "reflex": True},
                    "outcome": {
                        "changed": True,
                        "otp_filled": bool(otp_code and auto_t),
                        "verify_url": otp_res.get("verify_url"),
                        "reflex": True,
                    },
                })

            elif op == "file_dialog_pick":
                input_focused = False
                loop_key = st.get("loop_param")
                if loop_key:
                    raw_files = runtime_params.get(loop_key)
                    if isinstance(raw_files, (list, tuple)):
                        file_list = [str(x) for x in raw_files if str(x).strip()]
                    elif isinstance(raw_files, str) and "," in raw_files:
                        file_list = [p.strip() for p in raw_files.split(",") if p.strip()]
                    else:
                        file_list = [str(raw_files)] if raw_files else []
                elif isinstance(st.get("filenames"), list) and st["filenames"]:
                    file_list = [
                        _render_template(str(fn_tpl), runtime_params)
                        for fn_tpl in st["filenames"]
                        if str(fn_tpl).strip()
                    ]
                else:
                    fname_single = _render_template(str(st.get("media_slot") or ""), runtime_params)
                    file_list = [fname_single] if fname_single else []

                try:
                    pick_res = pick_files_in_gtk_dialog(
                        desk,
                        file_list,
                        container_media_dir=media_dir,
                        host_media_dir=getattr(desk, "media_dir", None),
                    )
                except (ValueError, FileNotFoundError) as exc:
                    return "handoff", history, {
                        "handoff_step": idx,
                        "reason": f"reflex_file_pick_error:{exc}",
                        "clipboard_history": clipboard_history,
                        "step_images": reflex_step_images,
                    }
                recent_file_upload = True
                _, changed, waited = desk.wait_for_change(since=base_seq, timeout=3.5)
                history.append({
                    "step": step_offset + len(history),
                    "action": {
                        "type": "file_dialog_pick",
                        "filenames": pick_res["picked_files"],
                        "path": pick_res["dialog_target"],
                        "reflex": True,
                    },
                    "outcome": {
                        "changed": changed,
                        "wait_s": round(waited, 2),
                        "picked_files": pick_res["picked_files"],
                        "pick_mode": pick_res["mode"],
                        "reflex": True,
                    },
                })

            elif op == "await_ready":
                ar_target = _render_template(str(st.get("target_template") or ""), runtime_params)
                ar_box = normalize_box_01(st.get("target_box"))
                ar_timeout = float(st.get("timeout_s") or 60.0)
                r_wait = wait_until_target_ready(
                    desk,
                    ar_target,
                    ar_box,
                    timeout_s=ar_timeout,
                    should_stop=self.should_stop,
                    ocr_fn=self.ocr_fn,
                    exclude_texts=typed_texts,
                )
                if r_wait.get("reason") == "stopped":
                    return "stopped", history, {
                        "stopped_at": idx,
                        "clipboard_history": clipboard_history,
                        "step_images": reflex_step_images,
                    }
                if (r_wait.get("banner") or {}).get("kind") == "cooldown":
                    b_cd = r_wait["banner"]
                    return "cooldown", history, {
                        "retry_after_s": int(b_cd.get("retry_after_s") or 180),
                        "reason": str(b_cd.get("raw_text") or "rate_limited"),
                        "clipboard_history": clipboard_history,
                        "step_images": reflex_step_images,
                    }
                history.append({
                    "step": step_offset + len(history),
                    "action": {
                        "type": "await_ready",
                        "target": ar_target,
                        "timeout_s": ar_timeout,
                        "reflex": True,
                    },
                    "grounded": {"box": ar_box, "source": "reflex_await_ready"},
                    "outcome": {
                        "changed": bool(r_wait.get("ready")),
                        "ready": bool(r_wait.get("ready")),
                        "wait_s": r_wait.get("waited_s", 0.0),
                        "reason": r_wait.get("reason"),
                        "reflex": True,
                    },
                })
                if not r_wait.get("ready"):
                    return "handoff", history, {
                        "handoff_step": idx,
                        "reason": f"await_ready_failed:{r_wait.get('reason')}",
                        "clipboard_history": clipboard_history,
                        "step_images": reflex_step_images,
                    }
                recent_file_upload = False

            idx += 1

        # Final post-execution sentinel + CooldownSentinel + ErrorToastSentinel (blocks false `done`!)
        final_img = desk.get_pil_image() if hasattr(desk, "get_pil_image") else None
        if final_img is not None:
            safe_end, end_reason = check_risk_sentinel(desk, final_img, allow_overlay_latch=False)
            if not safe_end:
                return "handoff", history, {
                    "handoff_step": len(steps),
                    "reason": f"post_run_{end_reason}",
                    "clipboard_history": clipboard_history,
                    "step_images": reflex_step_images,
                }
            banner = inspect_post_action_banners(
                final_img, ocr_fn=self.ocr_fn, exclude_texts=typed_texts
            )
            if banner.get("kind") == "cooldown":
                return "cooldown", history, {
                    "retry_after_s": int(banner.get("retry_after_s") or 180),
                    "reason": str(banner.get("raw_text") or "rate_limited"),
                    "clipboard_history": clipboard_history,
                    "step_images": reflex_step_images,
                }
            if banner.get("kind") == "error_toast":
                goal_wants_draft = any(w in (goal or "").lower() for w in ("draft", "草稿"))
                toast_reason = str(banner.get("reason") or "")
                toast_is_draft = any(w in toast_reason.lower() for w in ("draft", "草稿"))
                if not (goal_wants_draft and toast_is_draft):
                    return "handoff", history, {
                        "handoff_step": max(0, len(steps) - 1),
                        "reason": f"post_run_error_toast:{toast_reason}",
                        "clipboard_history": clipboard_history,
                        "step_images": reflex_step_images,
                    }
            # On real X11 browsers, if `goal` specifies an explicit `done when <milestone>` clause,
            # verify the terminal milestone is visible (catches A/B vignette ads intercepting the final click!)
            if getattr(desk, "xd", None) is not None and goal:
                m_dw = _DONE_WHEN_CLAUSE_RE.search(goal)
                if m_dw:
                    clause = m_dw.group(1).lower()
                    has_or = bool(re.search(r"\bor\b|或者|或", clause, re.IGNORECASE))
                    stop_dw = {
                        "the", "is", "are", "shown", "visible", "displayed", "page", "screen",
                        "task", "done", "when", "with", "and", "or", "on", "in", "to", "of",
                    }
                    cues = [
                        t for t in re.findall(r"[\u4e00-\u9fff]{2,}|[a-z0-9]{3,}", clause)
                        if t not in stop_dw
                    ]
                    if cues:
                        wt_blob = " ".join(str(t or "") for t in (desk.window_titles() or [])).lower()
                        ocr_blob = _run_crop_ocr(
                            final_img,
                            {"left": 0.04, "top": 0.0, "right": 0.96, "bottom": 0.72},
                            pad_px=0,
                            ocr_fn=self.ocr_fn,
                        ).lower()
                        combined_end = f"{wt_blob}\n{ocr_blob}"
                        cue_ok = any(c in combined_end for c in cues[:4]) if has_or else all(c in combined_end for c in cues[:3])
                        if not cue_ok:
                            return "handoff", history, {
                                "handoff_step": max(0, len(steps) - 1),
                                "reason": "post_run_terminal_milestone_missing",
                                "clipboard_history": clipboard_history,
                                "step_images": reflex_step_images,
                            }

        return "done", history, {
            "playbook_id": playbook.get("playbook_id"),
            "reflex_steps": len(history),
            "elapsed_s": round(time.time() - t_start, 2),
            "clipboard_history": clipboard_history,
            "step_images": reflex_step_images,
        }

    def execute_skill(
        self,
        desk: Any,
        skill_record: dict[str, Any],
        args: dict[str, Any] | None = None,
        *,
        anchor_box_01: dict[str, float] | None = None,
        step_offset: int = 0,
        mailbox_fetcher: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        secret_resolver: Callable[[str], tuple[str, dict[str, Any]]] | None = None,
        prior_replies: list[str] | None = None,
        shuffle_inputs: bool = False,
    ) -> tuple[str, list[dict], dict[str, Any]]:
        """Execute a polymorphic (`K<=4` PIC variants) `GuardedVisualSkill` in 0 LLM Tokens."""
        call_args = dict(args or {})
        img = desk.get_pil_image() if hasattr(desk, "get_pil_image") else None
        if img is None:
            return "handoff", [], {"reason": "no_pil_frame"}

        # Guardrail A1: Veto promoted/sponsored ad cards before interacting inside `anchor_box_01`
        if anchor_box_01 is not None:
            ok_card, card_reason = veto_promoted_ad_card(img, anchor_box_01, ocr_fn=self.ocr_fn)
            if not ok_card:
                return "vetoed", [], {"reason": card_reason}

        # Guardrail A3: 3-gram Jaccard anti-spam duplicate reply check
        for reply_k in ("reply_text", "comment", "body", "text"):
            if reply_k in call_args and prior_replies:
                if is_duplicate_reply_3gram(str(call_args[reply_k]), prior_replies):
                    return "vetoed", [], {"reason": f"duplicate_reply_3gram_veto:{reply_k}"}

        variants = list(skill_record.get("variants") or [])
        if not variants and skill_record.get("steps"):
            variants = [{"variant_id": "v0", "steps": skill_record["steps"], "viewport": skill_record.get("viewport")}]

        # Sort PIC variants by empirical hit probability `(hits + 1) / (runs + 2)`
        variants_sorted = sorted(
            enumerate(variants),
            key=lambda item: (float(item[1].get("hits", 0)) + 1.0) / (float(item[1].get("runs", 0)) + 2.0),
            reverse=True,
        )

        chosen_idx = None
        chosen_var = None
        for v_idx, var in variants_sorted[:4]:
            v_steps = var.get("steps") or []
            if not v_steps:
                continue
            first_click = next((s for s in v_steps if s.get("op") == "visual_click"), None)
            if first_click is None:
                chosen_idx, chosen_var = v_idx, var
                break
            hit_b, _, _, _ = self._match_visual_click(
                img,
                first_click,
                call_args,
                recorded_viewport=var.get("viewport"),
                container_box_01=anchor_box_01,
            )
            if hit_b is not None:
                chosen_idx, chosen_var = v_idx, var
                break

        if chosen_var is None:
            return "handoff", [], {"reason": f"skill_pic_guard_miss:{skill_record.get('skill_name')}"}

        sub_pb = {
            "playbook_id": f"skill:{skill_record.get('skill_name')}",
            "viewport": chosen_var.get("viewport"),
            "steps": chosen_var.get("steps") or [],
        }
        st_out, hist, meta = self.run(
            desk,
            sub_pb,
            call_args,
            step_offset=step_offset,
            mailbox_fetcher=mailbox_fetcher,
            secret_resolver=secret_resolver,
            container_box_01=anchor_box_01,
            shuffle_inputs=shuffle_inputs,
        )
        meta["variant_index"] = chosen_idx
        post_kind = str(skill_record.get("postcondition_kind") or "screen_changed")
        if st_out == "done" and post_kind == "clipboard_url":
            clips = meta.get("clipboard_history") or []
            if not any(str(c).startswith(("http://", "https://")) for c in clips):
                return "handoff", hist, {**meta, "reason": "postcondition_failed:clipboard_url_missing"}
        return st_out, hist, meta


def feed_unchanged_fast_check(
    img: Image.Image,
    previous_feed_dhash: str | None,
    *,
    max_hamming: int = 3,
) -> tuple[bool, str]:
    """2-second 0-Token early exit for `pulse_24x7` monitoring when the feed top has no new posts."""
    w, h = img.size
    # Central feed column (excludes top navbar clock & right sidebar ads)
    feed_box = (int(w * 0.16), int(h * 0.14), int(w * 0.74), int(h * 0.86))
    cur_hash = dhash_bytes(img, box=feed_box)
    if previous_feed_dhash and hamming_distance_hex(previous_feed_dhash, cur_hash) <= max_hamming:
        return True, cur_hash
    return False, cur_hash


class ReflexSurfer:
    """Zero-Token Markov human-browsing state machine for `pulse_24x7` account warm-up."""

    def __init__(self, *, seed: int | None = None):
        self.rng = random.Random(seed)

    def surf_pulse(self, desk: Any, *, steps: int = 6, should_stop=None) -> tuple[str, list[dict]]:
        history: list[dict] = []
        for s_idx in range(max(1, min(20, steps))):
            if should_stop is not None and should_stop():
                return "stopped", history
            img = desk.get_pil_image() if hasattr(desk, "get_pil_image") else None
            if img is not None:
                safe, reason = check_risk_sentinel(desk, img)
                if not safe:
                    return "blocked", history

            roll = self.rng.random()
            if roll < 0.72:
                dy = round(self.rng.uniform(260, 640))
            elif roll < 0.88:
                dy = -round(self.rng.uniform(140, 320))
            else:
                # Idle reading pause with subtle pointer drift
                tx = desk.width * self.rng.uniform(0.28, 0.72)
                ty = desk.height * self.rng.uniform(0.25, 0.75)
                desk.move_to(tx, ty)
                time.sleep(self.rng.uniform(0.45, 1.35))
                history.append({"step": s_idx, "action": {"type": "read_pause"}, "outcome": {"reflex": True}})
                continue

            desk.scroll(dy)
            time.sleep(self.rng.uniform(0.35, 1.15))
            history.append({"step": s_idx, "action": {"type": "scroll", "dy": dy, "reflex": True},
                            "outcome": {"changed": True, "reflex": True}})
        return "done", history
