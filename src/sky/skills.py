"""TR-CSA (Teleo-Reactive Cortico-Striatal Architecture) Pure-Visual Skill & Guard Engine.

Replaces fragile whole-task linear macros with 3 composable layers (100% Zero-CDP, Zero-DOM):
  1. `SiteAtlas` (Hippocampus): byte-immutable site phase-gate rules + verified micro-skill manifest
     placed at the very front of `anchor_block` so heterogeneous tasks on the same site share >95%
     prefix KV-cache right from Turn 0.
  2. `GuardedVisualSkill` (Basal Ganglia): 1..6 step reusable motor primitives with Polymorphic Inline
     Caches (PIC, up to K=4 layout variants), 5 CSS Landmark-Relative coordinate frames, Tri-Modal
     Chromatic-Semantic-Structural Verification (`CSSV`), and Teleo-Reactive postcondition skip-ahead.
  3. `CooldownSentinel` & `ErrorToastSentinel`: 0-Token rate-limit auto-rescheduling and anti-false-done
     error/draft banner detection.
"""
from __future__ import annotations

import hashlib
import io
import json
import math
import random
import re
import shutil
import subprocess
import time
from typing import Any, Callable

from PIL import Image

from .grounding import extract_label_keywords, get_tesseract_lang, normalize_box_01

try:
    import pytesseract
except Exception:  # pragma: no cover
    pytesseract = None

_SAFE_SKILL_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{1,63}$")
_SLOT_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")

DESTRUCTIVE_ANTONYMS = frozenset({
    "cancel", "discard", "delete", "remove", "deactivate", "logout", "signout",
    "reject", "decline", "manage",
    "promoted", "sponsored", "取消", "放弃", "删除", "注销", "广告", "退出", "拒绝",
})

_BUTTON_CONTEXT_STOPWORDS = frozenset({
    "blue", "orange", "green", "red", "dark", "light", "white", "black", "gray", "grey", "yellow", "purple",
    "button", "btn", "link", "icon", "pill", "cta", "tab", "card", "item", "row",
    "cookie", "cookies", "dialog", "modal", "popup", "banner", "overlay", "window", "box", "section", "panel",
    "top", "bottom", "left", "right", "center", "nav", "navbar", "navigation", "header", "footer", "sidebar", "bar", "menu",
    "in", "on", "at", "by", "to", "of", "for", "from", "with", "the", "a", "an",
    "under", "inside", "within", "above", "below", "near", "beside", "next", "first", "second", "primary",
})

PUBLIC_REFLEX_TENANT = "__public__"

CANONICAL_PUBLIC_SKILLS: dict[str, dict[str, Any]] = {
    "share_copy_permalink": {"params": [], "postcondition_kind": "clipboard_url"},
    "search_submit": {"params": ["query"], "postcondition_kind": "screen_changed"},
    "verify_email_otp": {"params": [], "postcondition_kind": "otp_filled"},
    "submit_reply": {"params": ["reply_text"], "postcondition_kind": "screen_changed"},
    "login_form_vault": {"params": [], "postcondition_kind": "screen_changed"},
    "login_form_user_vault": {"params": ["username"], "postcondition_kind": "screen_changed"},
    "login_form_pass_vault": {"params": ["password"], "postcondition_kind": "screen_changed"},
    "login_form_submit": {"params": ["username", "password"], "postcondition_kind": "screen_changed"},
}

_PURE_PLACEHOLDER_RE = re.compile(r"^\s*\{[A-Za-z_][A-Za-z0-9_]*\}\s*$")
_CLEAN_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,31}$")
_PUBLIC_PII_RE = re.compile(
    r"([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"
    r"|https?://\S+"
    r"|\b[a-z0-9-]+(?:\.[a-z0-9-]+)+\.(?:com|io|org|net|cn|co|ai|dev|app|edu|gov|me|xyz|tv|cc)\b"
    r"|@[A-Za-z0-9_.-]{2,}"
    r"|\b[ur]/[A-Za-z0-9_.-]{2,}\b"
    r"|\b\d{5,}\b"
    r"|(?:\+?\d{1,3}[\s.-]?)?\(?\d{3}\)?[\s.-]\d{3,4}[\s.-]\d{4}\b"
    r"|\b1[3-9]\d[\s.-]?\d{4}[\s.-]?\d{4}\b"
    r"|\b\S+\.(?:mp4|mov|avi|mkv|png|jpe?g|webp|gif|pdf|csv|xlsx?|docx?|zip|tar|gz|json|txt)\b"
    r"|\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"
    r"|\bAKIA[0-9A-Z]{16}\b"
    r"|\bglpat-[A-Za-z0-9_-]{10,}\b"
    r"|\bBearer\s+\S+"
    r"|\b[0-9a-fA-F]{24,}\b"
    r"|\b(?:sk|tk|rk|pk|ghp|xox[baprs])[-_][A-Za-z0-9_-]{8,})",
    re.IGNORECASE,
)

_ALLOWED_PUBLIC_OPS: dict[str, frozenset[str]] = {
    "visual_click": frozenset({
        "step_id", "op", "target_template", "is_text_input", "optional", "non_commutative",
        "locator", "gesture", "button", "clicks", "clear_first", "block",
    }),
    "drag": frozenset({"step_id", "op", "target_template", "from_box", "to_box", "duration", "block"}),
    "type": frozenset({"step_id", "op", "text_template", "clear_first", "block"}),
    "type_secret": frozenset({"step_id", "op", "field", "clear_first", "block"}),
    "type_totp": frozenset({"step_id", "op", "clear_first", "block"}),
    "press": frozenset({"step_id", "op", "key", "block"}),
    "scroll": frozenset({"step_id", "op", "dy", "dx", "target_box", "box", "approx_box", "block"}),
    "await_otp": frozenset({"step_id", "op", "sender_hint", "auto_type", "block"}),
    "file_dialog_pick": frozenset({"step_id", "op", "filenames", "media_slot", "loop_param", "block"}),
    "await_ready": frozenset({"step_id", "op", "target_template", "target_box", "box", "approx_box", "timeout_s", "block"}),
}

_SAFE_LOCATOR_BINARY_KEYS = frozenset({"edge_patch_b64", "corner2_patch_b64"})


def _contains_pii_recursive(obj: Any, *, parent_key: str = "") -> bool:
    if parent_key in _SAFE_LOCATOR_BINARY_KEYS:
        return False
    if isinstance(obj, str):
        if _PURE_PLACEHOLDER_RE.match(obj):
            return False
        return bool(_PUBLIC_PII_RE.search(obj))
    if isinstance(obj, dict):
        return any(_contains_pii_recursive(v, parent_key=str(k)) for k, v in obj.items())
    if isinstance(obj, (list, tuple)):
        return any(_contains_pii_recursive(it, parent_key=parent_key) for it in obj)
    return False


def sanitize_steps_for_public_pool(
    steps: list[dict[str, Any]],
    *,
    extra_texts: list[str] | None = None,
) -> tuple[bool, str, list[dict[str, Any]]]:
    """Strict allowlist + recursive zero-PII firewall before promoting any reflex into `__public__`."""
    if not isinstance(steps, list) or not steps:
        return False, "empty_steps", []

    for txt in (extra_texts or []):
        s = str(txt or "")
        if _PUBLIC_PII_RE.search(s):
            return False, "pii_in_metadata", []

    cleaned: list[dict[str, Any]] = []
    for raw_st in steps:
        if not isinstance(raw_st, dict):
            return False, "invalid_step", []
        op = str(raw_st.get("op") or "")
        allowed_keys = _ALLOWED_PUBLIC_OPS.get(op)
        if allowed_keys is None:
            return False, f"disallowed_public_op:{op}", []

        st = {k: json.loads(json.dumps(v)) for k, v in raw_st.items() if k in allowed_keys}
        if op == "type":
            tmpl = str(raw_st.get("text_template") if raw_st.get("text_template") is not None else (raw_st.get("text") or ""))
            if not _PURE_PLACEHOLDER_RE.match(tmpl):
                return False, "unparameterized_literal_type_blocked", []
            st["text_template"] = tmpl.strip()
        elif op == "file_dialog_pick":
            fns = raw_st.get("filenames")
            mslot = raw_st.get("media_slot")
            lparam = raw_st.get("loop_param")
            has_valid_source = False
            if isinstance(fns, list) and fns:
                if not all(_PURE_PLACEHOLDER_RE.match(str(x or "")) for x in fns):
                    return False, "literal_filename_blocked", []
                st["filenames"] = [str(x).strip() for x in fns]
                has_valid_source = True
            else:
                st.pop("filenames", None)
            if mslot is not None and str(mslot).strip() != "":
                if not _PURE_PLACEHOLDER_RE.match(str(mslot)):
                    return False, "literal_filename_blocked", []
                st["media_slot"] = str(mslot).strip()
                has_valid_source = True
            else:
                st.pop("media_slot", None)
            if lparam is not None and str(lparam).strip() != "":
                if not _CLEAN_IDENT_RE.match(str(lparam).strip()):
                    return False, "invalid_loop_param", []
                st["loop_param"] = str(lparam).strip()
                has_valid_source = True
            else:
                st.pop("loop_param", None)
            if not has_valid_source:
                return False, "literal_filename_blocked", []
        elif op == "await_otp":
            # Strip org/domain SSO hints so internal enterprise names never enter `__public__`
            st["sender_hint"] = ""
        elif op == "type_secret":
            fld = str(st.get("field") or "password").strip()
            if not _CLEAN_IDENT_RE.match(fld) or _PUBLIC_PII_RE.search(fld):
                return False, "pii_in_field", []
            st["field"] = fld

        if _contains_pii_recursive(st):
            return False, "pii_in_step", []
        cleaned.append(st)

    return True, "clean", cleaned

_AD_CARD_RE = re.compile(
    r"(\bpromoted\b|\bsponsored\b|\badvertisement\b|广告|赞助|置顶公告|版规公告)",
    re.IGNORECASE,
)

_COOLDOWN_RE = re.compile(
    r"(?:try\s+again(?:\s+in)?|wait(?:\s+for)?|slow\s+down|doing\s+that\s+too\s+much|"
    r"rate[\s-]*limit(?:ed)?|too\s+many\s+requests|稍后(?:再试)?|操作太频繁|发帖过于频繁|请等待)"
    r"[^\d\n]{0,36}?(\d{1,4})\s*"
    r"(?:(s|sec|secs|second|seconds|m|min|mins|minute|minutes|h|hr|hrs|hour|hours)\b|(秒|分钟|分|小时))",
    re.IGNORECASE,
)

_GENERIC_COOLDOWN_RE = re.compile(
    r"(\bdoing\s+that\s+too\s+much\b|\brate[\s-]*limited\b|\btoo\s+many\s+requests\b|操作太频繁|发帖过于频繁)",
    re.IGNORECASE,
)

_ERROR_TOAST_RE = re.compile(
    r"(\bcannot\s+be\s+empty\b|\bis\s+required\b|\brequired\s+fields?\b|\bfield\s+is\s+required\b|"
    r"\bplease\s+fill\s+(?:out|in)\s+(?:this|all(?:\s+required)?)\s+fields?\b|"
    r"\b(?:your\s+)?(?:email|username|password|credentials?|code|account)(?:\s+or\s+(?:email|username|password))?\s+(?:is|are)\s+(?:incorrect|invalid|wrong)\b|"
    r"\b(?:incorrect|invalid|wrong)\s+(?:email|username|password|credentials?|verification\s+code|otp|totp|input)\b|"
    r"\bselect\s+a\s+flair\b|\bchoose\s+a\s+flair\b|"
    r"\bdraft\s+saved\b|\bsaved\s+as\s+draft\b|\bfailed\s+to\s+(?:post|submit|publish|save|login|sign\s+in)\b|"
    r"\bsomething\s+went\s+wrong\b|不能为空|请先选择|必填|请填写必填项|邮箱或密码错误|账号或密码错误|密码错误|验证码错误|输入无效|提交失败|发布失败|已存草稿)",
    re.IGNORECASE,
)

_ACCOUNT_SUSPENDED_RE = re.compile(
    r"(\baccount\s+suspended\b|\byour\s+account\s+(?:has\s+been\s+|is\s+)?(?:suspended|locked|banned|disabled|terminated|deactivated)\b|"
    r"\bpermanently\s+banned\b|\bsuspended\s+from\s+(?:reddit|x|linkedin|tiktok)\b|"
    r"账号已(?:被)?(?:封禁|冻结|停用|永久封禁)|该账号已被封禁|账户已(?:被)?冻结)",
    re.IGNORECASE,
)

_LOGGED_OUT_WALL_RE = re.compile(
    r"(\blog\s*in\s+to\s+(?:x|twitter|reddit|linkedin|tiktok|continue|view|your\s+account)\b|"
    r"\bsign\s*in\s+to\s+(?:x|twitter|reddit|linkedin|tiktok|continue|view|your\s+account)\b|"
    r"\b(?:don'?t\s+miss|see)\s+what'?s\s+happening\b|\bjoin\s+x\s+today\b|\bcreate\s+account\b|"
    r"登录后(?:查看|继续|使用)|请先登录|扫码登录|立即登录以继续)",
    re.IGNORECASE,
)

BASE_SITE_PHASE_GATES: dict[str, str] = {
    "reddit.com": (
        "PHASE-GATE [reddit.com]: (1) Skip cards labeled 'Promoted'/'Sponsored' or pinned mod rules; "
        "(2) Before clicking 'Post', verify required Flair pill is selected and 'Post' CTA is chromatically enabled (not gray); "
        "(3) Extract comment/post URLs strictly via 'Share -> Copy link' under target item (never guess URLs or copy modal parent feed bar)."
    ),
    "xiaohongshu.com": (
        "PHASE-GATE [xiaohongshu.com]: (1) Select correct '上传图文' vs '上传视频' tab before file dialog; "
        "(2) After typing '#话题', wait for dropdown suggestion and click item #1 to bind tag; "
        "(3) Waterfall cards open either 2-column Image modal or fullscreen Video view — check comment input location."
    ),
    "x.com": (
        "PHASE-GATE [x.com]: (1) Skip 'Ad' labeled tweets; (2) Verify composer 'Post'/'Reply' button is bright active state before clicking; "
        "(3) Extract exact tweet status URL via Share icon -> 'Copy link'."
    ),
    "linkedin.com": (
        "PHASE-GATE [linkedin.com]: (1) Skip 'Promoted' feed cards; (2) If 'Message' is locked by InMail wall, use 'Connect -> Add a note'; "
        "(3) Copy permalink via '...' menu -> 'Copy link to post'."
    ),
    "linux.do": (
        "PHASE-GATE [linux.do]: (1) Ensure category & required tags are set in Discourse composer before 'Create Topic'; "
        "(2) Use chain-link Share icon under specific post floor to copy exact permalink."
    ),
    "tiktok.com": (
        "PHASE-GATE [tiktok.com]: (1) Wait for video upload progress & copyright check badge before clicking 'Post'; "
        "(2) Bind '#hashtag' from popup suggestion list."
    ),
    "automationexercise.com": (
        "PHASE-GATE [automationexercise.com]: (1) If an EU GDPR 'Consent' / cookie modal is shown on startup, click 'Consent' immediately (NEVER call await_ready on a static page or modal); "
        "(2) On static Login or Search forms, batch click(is_text_input=true)+type+submit in one {\"actions\":[...]} turn; "
        "(3) After clicking 'Add to cart', click 'View Cart' directly inside the 'Added!' modal (if a Google Vignette or promo ad overlay blocks clicks, click Close/X first); "
        "(4) Once the Checkout page showing 'Address Details' is visible, emit {\"type\":\"done\"} immediately."
    ),
}


def sanitize_skill_name(raw: str) -> str:
    cleaned = re.sub(r"[^a-z0-9_.-]+", "_", (raw or "").strip().lower()).strip("_.-")
    if len(cleaned) < 2:
        cleaned = "skill_op"
    return cleaned[:64]


def wilson_lower_bound(hits: int, runs: int, *, z: float = 1.645) -> float:
    """90% lower confidence bound (`z=1.645`) preventing 1/1 lucky flukes from outranking 18/20 proven skills."""
    n = max(0, int(runs))
    if n == 0:
        return 0.0
    phat = max(0.0, min(1.0, float(hits) / n))
    z2 = z * z
    denom = 1.0 + z2 / n
    center = phat + z2 / (2.0 * n)
    rad = z * math.sqrt((phat * (1.0 - phat) + z2 / (4.0 * n)) / n)
    return round(max(0.0, (center - rad) / denom), 4)


# ---------------------------------------------------------------------------
# 1. CSSV Tri-Modal Verifier: CIE-Lab Opponent Chroma + Lexical Antonym Veto
# ---------------------------------------------------------------------------

def _rgb_to_lab_ab(r: float, g: float, b: float) -> tuple[float, float]:
    """Fast sRGB [0..255] -> CIE-Lab `(a*, b*)` opponent chromaticity."""
    def _lin(c: float) -> float:
        u = c / 255.0
        return u / 12.92 if u <= 0.04045 else ((u + 0.055) / 1.055) ** 2.4

    rl, gl, bl = _lin(r), _lin(g), _lin(b)
    x = (0.4124564 * rl + 0.3575761 * gl + 0.1804375 * bl) / 0.95047
    y = 0.2126729 * rl + 0.7151522 * gl + 0.0721750 * bl
    z = (0.0193339 * rl + 0.1191920 * gl + 0.9503041 * bl) / 1.08883

    def _f(t: float) -> float:
        return t ** (1.0 / 3.0) if t > 0.008856 else (7.787 * t + 16.0 / 116.0)

    fx, fy, fz = _f(x), _f(y), _f(z)
    a_star = 500.0 * (fx - fy)
    b_star = 200.0 * (fy - fz)
    return a_star, b_star


def compute_lab_chroma_signature(img: Image.Image, box_01: dict[str, float]) -> dict[str, float]:
    """Compute opponent-color `(mean_a, mean_b, chroma_mag)` over the inner core of `box_01` (<0.3ms)."""
    w, h = img.size
    bw = (box_01["right"] - box_01["left"]) * w
    bh = (box_01["bottom"] - box_01["top"]) * h
    pad_x = bw * 0.15
    pad_y = bh * 0.15
    x0 = max(0, int(round(box_01["left"] * w + pad_x)))
    y0 = max(0, int(round(box_01["top"] * h + pad_y)))
    x1 = min(w, max(x0 + 2, int(round(box_01["right"] * w - pad_x))))
    y1 = min(h, max(y0 + 2, int(round(box_01["bottom"] * h - pad_y))))

    crop = img.crop((x0, y0, x1, y1)).convert("RGB").resize((12, 6), Image.Resampling.BILINEAR)
    raw = crop.tobytes()
    n_px = len(raw) // 3
    if n_px <= 0:
        return {"mean_a": 0.0, "mean_b": 0.0, "chroma_mag": 0.0}

    sum_a = 0.0
    sum_b = 0.0
    max_c = 0.0
    for i in range(0, len(raw), 3):
        a_s, b_s = _rgb_to_lab_ab(raw[i], raw[i + 1], raw[i + 2])
        sum_a += a_s
        sum_b += b_s
        c = math.hypot(a_s, b_s)
        if c > max_c:
            max_c = c
    ma = sum_a / n_px
    mb = sum_b / n_px
    mag = math.hypot(ma, mb)
    return {
        "mean_a": round(ma, 3),
        "mean_b": round(mb, 3),
        "chroma_mag": round(mag, 3),
        "peak_chroma": round(max_c, 3),
    }


def check_chroma_compatible(
    tpl_chroma: dict[str, float] | None,
    cand_chroma: dict[str, float] | None,
) -> tuple[bool, str]:
    """Reject grayed-out disabled CTAs or opposite-hue warning buttons (e.g. blue `Post` vs gray/red `Discard`)."""
    if not tpl_chroma or not cand_chroma:
        return True, "no_chroma_prior"
    tpl_mag = float(tpl_chroma.get("chroma_mag", 0.0))
    # Neutral gray/black/white buttons stay theme-agnostic across light/dark mode
    if tpl_mag < 11.0:
        return True, "neutral_button_agnostic"

    cand_mag = float(cand_chroma.get("chroma_mag", 0.0))
    if cand_mag < max(4.8, tpl_mag * 0.28):
        return False, f"disabled_desaturated_cta(tpl={tpl_mag:.1f},cand={cand_mag:.1f})"

    ta, tb = float(tpl_chroma.get("mean_a", 0.0)), float(tpl_chroma.get("mean_b", 0.0))
    ca, cb = float(cand_chroma.get("mean_a", 0.0)), float(cand_chroma.get("mean_b", 0.0))
    denom = math.hypot(ta, tb) * math.hypot(ca, cb)
    if denom > 1e-6:
        cos_sim = (ta * ca + tb * cb) / denom
        if cos_sim < 0.35:
            return False, f"opposite_hue_veto(cos={cos_sim:.2f})"
    return True, "chroma_ok"


def _run_crop_ocr(img: Image.Image, box_01: dict[str, float], *, pad_px: int = 8,
                  ocr_fn: Callable[[Image.Image], str] | None = None) -> str:
    w, h = img.size
    x0 = max(0, int(box_01["left"] * w) - pad_px)
    y0 = max(0, int(box_01["top"] * h) - pad_px)
    x1 = min(w, int(box_01["right"] * w) + pad_px)
    y1 = min(h, int(box_01["bottom"] * h) + pad_px)
    if x1 - x0 < 12 or y1 - y0 < 10:
        return ""
    crop = img.crop((x0, y0, x1, y1))
    if crop.width > 960:
        sc = 960.0 / float(crop.width)
        crop = crop.resize((960, max(12, int(round(crop.height * sc)))), Image.Resampling.BILINEAR)
    if ocr_fn is not None:
        return str(ocr_fn(crop) or "")
    tess_lang = get_tesseract_lang()
    if pytesseract is not None:
        try:
            out_s = str(pytesseract.image_to_string(crop, lang=tess_lang) or "")
            if crop.height <= 96 and crop.width <= 460:
                # Always evaluate white-glyph (`v >= 210`) & halo-free (`gray - BoxBlur(13) >= 20`) binary passes
                # on compact CTA pills (`height <= 96`) because raw Tesseract on royal-blue/orange pills often
                # misreads white glyphs as short 2..4 char noise (`"ag feat"`) instead of empty string!
                from PIL import ImageChops, ImageFilter
                up_gray = crop.convert("L").resize((crop.width * 2, crop.height * 2), Image.Resampling.LANCZOS)
                g_hist = up_gray.histogram()
                g_tot = max(1, up_gray.width * up_gray.height)
                if sum(g_hist[:195]) / float(g_tot) >= 0.04 and sum(g_hist[185:]) / float(g_tot) >= 0.003:
                    pos_c = ImageChops.subtract(up_gray, up_gray.filter(ImageFilter.BoxBlur(13)))
                    lg_bin = pos_c.point([0 if d >= 20 else 255 for d in range(256)])
                    wb_bin = up_gray.point([0 if v >= 210 else 255 for v in range(256)])
                    parts_out: list[str] = [out_s] if out_s.strip() else []
                    for bin_cand in (wb_bin, lg_bin):
                        try:
                            w_s = str(pytesseract.image_to_string(bin_cand, lang=tess_lang, config="--psm 6") or "")
                        except TypeError:
                            w_s = str(pytesseract.image_to_string(bin_cand, lang=tess_lang) or "")
                        if re.search(r"[\u4e00-\u9fffA-Za-z0-9]{2,}", w_s):
                            parts_out.append(w_s)
                    if parts_out:
                        return "\n".join(parts_out)
            return out_s
        except Exception:  # noqa: BLE001
            return ""
    tess_bin = shutil.which("tesseract")
    if tess_bin:
        try:
            buf = io.BytesIO()
            crop.save(buf, format="PNG")
            proc = subprocess.run(
                [tess_bin, "stdin", "stdout", "--psm", "6", "-l", tess_lang],
                input=buf.getvalue(),
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=2.0,
                check=False,
            )
            if proc.returncode == 0:
                return proc.stdout.decode("utf-8", errors="ignore")
        except Exception:  # noqa: BLE001
            return ""
    return ""


def check_lexical_antonym_and_label(
    img: Image.Image,
    cand_box_01: dict[str, float],
    target_desc: str,
    *,
    is_text_input: bool = False,
    ocr_fn: Callable[[Image.Image], str] | None = None,
) -> tuple[bool, str]:
    """Veto destructive/ad antonyms (`Discard`, `Cancel`, `Delete`, `Manage`, `Reject`) inside candidate button crop."""
    if is_text_input:
        return True, "input_field_skip_label_veto"
    bh_px = (float(cand_box_01["bottom"]) - float(cand_box_01["top"])) * max(1, img.height)
    eff_pad = 10 if bh_px < 26.0 else 6
    txt = _run_crop_ocr(img, cand_box_01, pad_px=eff_pad, ocr_fn=ocr_fn).strip().lower()
    if not txt:
        return True, "ocr_unavailable_or_icon"

    raw_allowed = set(extract_label_keywords(target_desc))
    for tok_t in re.findall(r"[\u4e00-\u9fff]{2,}|[a-z0-9]{2,}", (target_desc or "").lower()):
        raw_allowed.add(tok_t)
    core_allowed = {k for k in raw_allowed if k not in _BUTTON_CONTEXT_STOPWORDS} or raw_allowed

    words = set(re.findall(r"[\u4e00-\u9fff]{2,}|[a-z0-9]{2,}", txt))
    for bad in DESTRUCTIVE_ANTONYMS:
        if bad in raw_allowed:
            continue
        if bad in words or (any("\u4e00" <= c <= "\u9fff" for c in bad) and bad in txt):
            return False, f"destructive_antonym_veto:{bad}"

    if core_allowed and words:
        matched = any(
            (k in words) or (any("\u4e00" <= c <= "\u9fff" for c in k) and k in txt)
            for k in core_allowed
        )
        if not matched:
            # Never self-veto on short/garbled 2..4 char OCR fragments (e.g. `['ag', 'feat']` on tight colored pills);
            # only veto non-antonym mismatch when OCR read a clear >=6-char alphabetic word or CJK >=2-char label!
            has_confident_other_label = any(
                (any("\u4e00" <= c <= "\u9fff" for c in w_tok) and len(w_tok) >= 2)
                or (w_tok.isalpha() and len(w_tok) >= 6)
                for w_tok in words
            )
            if has_confident_other_label:
                return False, f"lexical_mismatch_veto(read={list(words)[:3]},expected={list(core_allowed)[:3]})"
    return True, "lexical_ok"


def veto_promoted_ad_card(
    img: Image.Image,
    card_box_01: dict[str, float],
    *,
    target_desc: str = "",
    ocr_fn: Callable[[Image.Image], str] | None = None,
) -> tuple[bool, str]:
    """Guardrail A1: reject accidental clicks on `Promoted / Sponsored / 广告` feed cards."""
    if any(k in (target_desc or "").lower() for k in ("promoted", "sponsored", "广告")):
        return True, "explicitly_targeted"
    expanded = normalize_box_01({
        "left": card_box_01["left"] - 0.02,
        "top": card_box_01["top"] - 0.03,
        "right": card_box_01["right"] + 0.02,
        "bottom": card_box_01["bottom"] + 0.025,
    }) or card_box_01
    txt = _run_crop_ocr(img, expanded, pad_px=4, ocr_fn=ocr_fn)
    m = _AD_CARD_RE.search(txt or "")
    if m:
        return False, f"vetoed_promoted_card:{m.group(1)}"
    return True, "organic_card"


def is_duplicate_reply_3gram(
    candidate_text: str,
    prior_texts: list[str],
    *,
    max_jaccard: float = 0.35,
) -> bool:
    """Guardrail A3: prevent repetitive spam replies across posts in the same mission/session."""
    def _shingles(s: str) -> set[str]:
        norm = re.sub(r"\s+", " ", (s or "").strip().lower())
        if len(norm) < 12:
            return set()
        words = re.findall(r"[\u4e00-\u9fff]|[a-z0-9]+", norm)
        if len(words) < 4:
            return {norm}
        k = 3
        return {" ".join(words[i:i + k]) for i in range(len(words) - k + 1)}

    cand_s = _shingles(candidate_text)
    if not cand_s:
        return False
    for prev in prior_texts or []:
        prev_s = _shingles(prev)
        if not prev_s:
            continue
        inter = len(cand_s & prev_s)
        union = len(cand_s | prev_s) or 1
        if (inter / union) >= max_jaccard:
            return True
    return False


# ---------------------------------------------------------------------------
# 2. CSS Landmark-Relative Reference Frames (Cross-Viewport & Container-Relative)
# ---------------------------------------------------------------------------

def encode_landmark_anchor(
    box_01: dict[str, float],
    screen_w: int,
    screen_h: int,
    *,
    container_box_01: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Encode `box_01` in a CSS-aligned landmark frame so `1440x900` skills project cleanly onto `1920x1080`."""
    w, h = max(1, int(screen_w)), max(1, int(screen_h))
    cx_px = (box_01["left"] + box_01["right"]) * 0.5 * w
    cy_px = (box_01["top"] + box_01["bottom"]) * 0.5 * h
    bw_px = max(8.0, (box_01["right"] - box_01["left"]) * w)
    bh_px = max(8.0, (box_01["bottom"] - box_01["top"]) * h)

    if container_box_01 is not None:
        cw = max(16.0, (container_box_01["right"] - container_box_01["left"]) * w)
        ch = max(16.0, (container_box_01["bottom"] - container_box_01["top"]) * h)
        u = (cx_px - container_box_01["left"] * w) / cw
        v = (cy_px - container_box_01["top"] * h) / ch
        return {
            "frame": "CONTAINER_BOX",
            "u": round(u, 4),
            "v": round(v, 4),
            "bw_px": round(bw_px, 1),
            "bh_px": round(bh_px, 1),
        }

    if cy_px <= 112.0 and cx_px >= w * 0.66:
        frame = "TOP_RIGHT"
        dx, dy = round(w - cx_px, 1), round(cy_px, 1)
    elif cy_px <= 112.0 and cx_px <= w * 0.34:
        frame = "TOP_LEFT"
        dx, dy = round(cx_px, 1), round(cy_px, 1)
    elif cy_px >= h - 96.0:
        frame = "BOTTOM_BAR"
        dx, dy = round(cx_px - w * 0.5, 1), round(h - cy_px, 1)
    elif w * 0.18 <= cx_px <= w * 0.82:
        frame = "CENTER_COL"
        dx, dy = round(cx_px - w * 0.5, 1), round(cy_px, 1)
    else:
        frame = "PROP_01"
        dx, dy = round(cx_px / w, 4), round(cy_px / h, 4)

    return {
        "frame": frame,
        "dx": dx,
        "dy": dy,
        "bw_px": round(bw_px, 1),
        "bh_px": round(bh_px, 1),
        "recorded_viewport": [w, h],
    }


def project_landmark_roi(
    anchor: dict[str, Any] | None,
    prior_box_01: dict[str, float] | None,
    screen_w: int,
    screen_h: int,
    *,
    container_box_01: dict[str, float] | None = None,
    margin_px: tuple[float, float] = (105.0, 92.0),
) -> tuple[dict[str, float], dict[str, float]]:
    """Project `(projected_prior_box_01, search_roi_01)` onto target `(screen_w, screen_h)`."""
    w, h = max(1, int(screen_w)), max(1, int(screen_h))
    if container_box_01 is not None and (not anchor or anchor.get("frame") != "CONTAINER_BOX"):
        # Dynamic feed card `anchor_box` passed at runtime: restrict search ROI inside card (+64px bottom dropdown margin)
        # while preserving the button's true `(bw_px, bh_px)` so CSSV & click sampling target the button, not the whole card!
        c_norm = normalize_box_01(container_box_01) or {"left": 0.1, "top": 0.1, "right": 0.9, "bottom": 0.9}
        orig_pb = normalize_box_01(prior_box_01)
        if anchor and isinstance(anchor, dict) and anchor.get("bw_px") and anchor.get("bh_px"):
            hw_01 = max(0.012, float(anchor["bw_px"]) * 0.5 / w)
            hh_01 = max(0.012, float(anchor["bh_px"]) * 0.5 / h)
        elif orig_pb is not None:
            hw_01 = max(0.012, (orig_pb["right"] - orig_pb["left"]) * 0.5)
            hh_01 = max(0.012, (orig_pb["bottom"] - orig_pb["top"]) * 0.5)
        else:
            hw_01, hh_01 = 36.0 / w, 18.0 / h
        ccx = (c_norm["left"] + c_norm["right"]) * 0.5
        ccy = (c_norm["top"] + c_norm["bottom"]) * 0.5
        btn_pb = normalize_box_01({
            "left": ccx - hw_01,
            "right": ccx + hw_01,
            "top": ccy - hh_01,
            "bottom": ccy + hh_01,
        }) or c_norm
        roi = normalize_box_01({
            "left": c_norm["left"] - 24.0 / w,
            "top": c_norm["top"] - 16.0 / h,
            "right": c_norm["right"] + 24.0 / w,
            "bottom": c_norm["bottom"] + 64.0 / h,
        }) or c_norm
        return btn_pb, roi

    if not anchor or not isinstance(anchor, dict):
        pb = normalize_box_01(prior_box_01) or {"left": 0.4, "top": 0.4, "right": 0.6, "bottom": 0.6}
        mx, my = margin_px[0] / w, margin_px[1] / h
        roi = normalize_box_01({
            "left": pb["left"] - mx, "right": pb["right"] + mx,
            "top": pb["top"] - my, "bottom": pb["bottom"] + my,
        }) or pb
        return pb, roi

    frame = str(anchor.get("frame") or "PROP_01")
    bw_px = float(anchor.get("bw_px") or 48.0)
    bh_px = float(anchor.get("bh_px") or 32.0)

    if frame == "CONTAINER_BOX" and container_box_01 is not None:
        cw = (container_box_01["right"] - container_box_01["left"]) * w
        ch = (container_box_01["bottom"] - container_box_01["top"]) * h
        cx_px = container_box_01["left"] * w + float(anchor.get("u", 0.5)) * cw
        cy_px = container_box_01["top"] * h + float(anchor.get("v", 0.5)) * ch
    elif frame == "TOP_RIGHT":
        cx_px = w - float(anchor.get("dx", 80.0))
        cy_px = float(anchor.get("dy", 40.0))
    elif frame == "TOP_LEFT":
        cx_px = float(anchor.get("dx", 80.0))
        cy_px = float(anchor.get("dy", 40.0))
    elif frame == "BOTTOM_BAR":
        cx_px = w * 0.5 + float(anchor.get("dx", 0.0))
        cy_px = h - float(anchor.get("dy", 48.0))
    elif frame == "CENTER_COL":
        rec_vp = anchor.get("recorded_viewport") or [w, h]
        rec_h = max(1.0, float(rec_vp[1]))
        cx_px = w * 0.5 + float(anchor.get("dx", 0.0))
        # Vertical flow in centered web layouts stays pixel-stable near top and scales mildly below fold
        raw_dy = float(anchor.get("dy", h * 0.5))
        cy_px = raw_dy if raw_dy <= 420.0 else raw_dy * (0.5 + 0.5 * (h / rec_h))
    else:
        cx_px = float(anchor.get("dx", 0.5)) * w
        cy_px = float(anchor.get("dy", 0.5)) * h

    cx_px = max(8.0, min(w - 8.0, cx_px))
    cy_px = max(8.0, min(h - 8.0, cy_px))
    proj_box = normalize_box_01({
        "left": (cx_px - bw_px * 0.5) / w,
        "right": (cx_px + bw_px * 0.5) / w,
        "top": (cy_px - bh_px * 0.5) / h,
        "bottom": (cy_px + bh_px * 0.5) / h,
    }) or {"left": 0.45, "top": 0.45, "right": 0.55, "bottom": 0.55}
    mx, my = margin_px[0] / w, margin_px[1] / h
    search_roi = normalize_box_01({
        "left": proj_box["left"] - mx,
        "right": proj_box["right"] + mx,
        "top": proj_box["top"] - my,
        "bottom": proj_box["bottom"] + my,
    }) or proj_box
    return proj_box, search_roi


# ---------------------------------------------------------------------------
# 3. Zero-Token Rate-Limit (`CooldownSentinel`) & Error-Toast Sentinels
# ---------------------------------------------------------------------------

def detect_cooldown_seconds(text: str) -> int | None:
    """Parse platform rate-limit / slow-down messages into `retry_after_s` (`15..7200s`)."""
    if not text:
        return None
    m = _COOLDOWN_RE.search(text)
    if m:
        val = int(m.group(1))
        unit = (m.group(2) or m.group(3) or "s").lower()
        if unit.startswith(("h", "小时")):
            sec = val * 3600
        elif unit.startswith(("m", "分")):
            sec = val * 60
        else:
            sec = val
        return max(15, min(7200, sec))
    if _GENERIC_COOLDOWN_RE.search(text):
        return 180
    return None


def detect_error_toast_reason(text: str) -> str | None:
    """Detect form validation errors or `'Draft saved'` false-publish traps."""
    if not text:
        return None
    m = _ERROR_TOAST_RE.search(text)
    return m.group(1) if m else None


def inspect_post_action_banners(
    img: Image.Image,
    *,
    ocr_fn: Callable[[Image.Image], str] | None = None,
    exclude_texts: list[str] | None = None,
) -> dict[str, Any]:
    """Single-pass full-height (`y=0.0..1.0`) banner/inline-alert scan in 0 Tokens (zero mid-viewport blindspot)."""
    full_col = {"left": 0.08, "top": 0.0, "right": 0.92, "bottom": 1.0}
    combined = _run_crop_ocr(img, full_col, pad_px=0, ocr_fn=ocr_fn).strip()
    if not combined:
        return {"kind": "ok"}

    norm_combined = re.sub(r"\s+", " ", combined).strip()
    # Strip user-typed prose substrings (after folding line-wraps!) so posts discussing "something went wrong" never self-trigger!
    if exclude_texts:
        for ut in exclude_texts:
            norm_ut = re.sub(r"\s+", " ", (ut or "")).strip()
            if len(norm_ut) >= 8:
                norm_combined = re.sub(re.escape(norm_ut), " ", norm_combined, flags=re.IGNORECASE)
            for line_ut in (ut or "").splitlines():
                norm_ln = re.sub(r"\s+", " ", line_ut).strip()
                if len(norm_ln) >= 8:
                    norm_combined = re.sub(re.escape(norm_ln), " ", norm_combined, flags=re.IGNORECASE)

    cd = detect_cooldown_seconds(norm_combined)
    if cd is not None:
        return {"kind": "cooldown", "retry_after_s": cd, "raw_text": norm_combined[:180]}
    err = detect_error_toast_reason(norm_combined)
    if err is not None:
        return {"kind": "error_toast", "reason": err, "raw_text": norm_combined[:180]}
    return {"kind": "ok"}


def inspect_session_health(
    img: Image.Image | None,
    window_titles: list[str] | None = None,
    *,
    ocr_fn: Callable[[Image.Image], str] | None = None,
) -> dict[str, str]:
    """`SessionHealthSentinel`: pre-gate `pulse_24x7` missions against dead/suspended or logged-out accounts.

    Prevents static 'Account Suspended' or logged-out walls from fooling `feed_unchanged_fast_check`
    or `ReflexSurfer` into reporting zombie `done` pulses forever.
    """
    title_blob = " | ".join(str(t or "") for t in (window_titles or []) if t).strip()
    if title_blob:
        m_sus_t = _ACCOUNT_SUSPENDED_RE.search(title_blob)
        if m_sus_t:
            return {"state": "suspended", "reason": m_sus_t.group(1), "source": "window_title"}
        m_out_t = _LOGGED_OUT_WALL_RE.search(title_blob)
        if m_out_t:
            return {"state": "logged_out", "reason": m_out_t.group(1), "source": "window_title"}

    if img is None:
        return {"state": "healthy", "reason": "ok"}

    center_col = {"left": 0.08, "top": 0.04, "right": 0.92, "bottom": 0.92}
    raw_txt = _run_crop_ocr(img, center_col, pad_px=0, ocr_fn=ocr_fn).strip()
    if not raw_txt:
        return {"state": "healthy", "reason": "ok"}
    norm_txt = re.sub(r"\s+", " ", raw_txt).strip()

    m_sus = _ACCOUNT_SUSPENDED_RE.search(norm_txt)
    if m_sus:
        return {"state": "suspended", "reason": m_sus.group(1), "source": "screen_ocr", "excerpt": norm_txt[:180]}
    m_out = _LOGGED_OUT_WALL_RE.search(norm_txt)
    if m_out:
        return {"state": "logged_out", "reason": m_out.group(1), "source": "screen_ocr", "excerpt": norm_txt[:180]}
    return {"state": "healthy", "reason": "ok"}


# ---------------------------------------------------------------------------
# 4. Commutative Form-Field Shuffling & SiteAtlas Manifest Builder
# ---------------------------------------------------------------------------

def shuffle_commutative_input_pairs(
    steps: list[dict[str, Any]],
    *,
    rng: random.Random | None = None,
) -> list[dict[str, Any]]:
    """Permute adjacent independent `(visual_click[is_text_input=True] -> type)` pairs across accounts.

    Breaks cross-account behavioral N-gram isomorphism (e.g. Account A fills Title then Body;
    Account B fills Body then Title) while NEVER reordering submit buttons, OTP steps, or Enter presses!
    """
    r = rng or random.Random()
    out: list[dict[str, Any]] = []
    i = 0
    n = len(steps)
    while i < n:
        run_pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
        j = i
        while j + 1 < n:
            s_click = steps[j]
            s_type = steps[j + 1]
            if (
                s_click.get("op") == "visual_click"
                and bool(s_click.get("is_text_input"))
                and not bool(s_click.get("non_commutative"))
                and s_type.get("op") == "type"
            ):
                run_pairs.append((s_click, s_type))
                j += 2
            else:
                break
        if len(run_pairs) >= 2:
            shuffled = list(run_pairs)
            r.shuffle(shuffled)
            for c_st, t_st in shuffled:
                out.append(c_st)
                out.append(t_st)
            i = j
        else:
            out.append(steps[i])
            i += 1
    return out


def format_site_atlas_block(site: str, skills: list[dict[str, Any]] | None = None) -> str:
    """Build byte-deterministic `SITE ATLAS` block placed BEFORE `TASK:` for cross-task KV-cache sharing."""
    norm_site = (site or "").strip().lower()
    parts: list[str] = []
    gate = BASE_SITE_PHASE_GATES.get(norm_site)
    if not gate:
        for dom, g_txt in BASE_SITE_PHASE_GATES.items():
            if norm_site.endswith("." + dom):
                gate = g_txt
                break
    if gate:
        parts.append(gate)

    if skills:
        # Sort deterministically by skill_name so `anchor_block` prefix bytes stay 100% stable across tasks!
        ordered = sorted(skills, key=lambda s: str(s.get("skill_name") or ""))
        lines = ["VERIFIED 0-TOKEN MICRO-SKILLS (invoke via `call_skill` with `skill`, `args`, optional `anchor_box`):"]
        for sk in ordered[:16]:
            sname = sanitize_skill_name(str(sk.get("skill_name") or ""))
            params = [sanitize_skill_name(str(p)) for p in (sk.get("params") or [])[:6]]
            post = sanitize_skill_name(str(sk.get("postcondition_kind") or "ui_transition"))
            sig = f"{sname}({', '.join(params)}) -> {post}"
            lines.append(f"  - {sig}")
        parts.append("\n".join(lines))

    return "\n".join(parts).strip()


# ---------------------------------------------------------------------------
# 5. Post-Run Sub-Trajectory Micro-Skill Miner (Zero Manual Authoring)
# ---------------------------------------------------------------------------

def mine_micro_skills_from_compiled_steps(
    site: str,
    compiled_steps: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Segment a verified trajectory's pruned steps into reusable 2..5 op `GuardedVisualSkill` definitions."""
    norm_site = (site or "generic").strip().lower()
    if not norm_site or norm_site == "generic" or not compiled_steps:
        return []

    mined: list[dict[str, Any]] = []
    n = len(compiled_steps)
    i = 0
    while i < n:
        st = compiled_steps[i]
        op = st.get("op")
        tgt = str(st.get("target_template") or "").lower()

        # Pattern 1: `Share -> Copy link` permalink extraction triad (2 steps)
        if (
            op == "visual_click"
            and ("share" in tgt or "分享" in tgt)
            and i + 1 < n
            and compiled_steps[i + 1].get("op") == "visual_click"
            and any(k in str(compiled_steps[i + 1].get("target_template") or "").lower() for k in ("copy", "link", "复制", "链接"))
        ):
            chunk = [dict(compiled_steps[i]), dict(compiled_steps[i + 1])]
            mined.append({
                "site": norm_site,
                "skill_name": "share_copy_permalink",
                "params": [],
                "postcondition_kind": "clipboard_url",
                "steps": chunk,
            })
            i += 2
            continue

        # Pattern 2: `Search input -> type {query} -> press Enter / click Search` (3 steps)
        if (
            op == "visual_click"
            and bool(st.get("is_text_input"))
            and ("search" in tgt or "搜索" in tgt or "query" in tgt)
            and i + 2 < n
            and compiled_steps[i + 1].get("op") == "type"
            and compiled_steps[i + 2].get("op") in ("press", "visual_click")
        ):
            t_step = dict(compiled_steps[i + 1])
            t_step["text_template"] = "{query}"
            chunk = [dict(compiled_steps[i]), t_step, dict(compiled_steps[i + 2])]
            mined.append({
                "site": norm_site,
                "skill_name": "search_submit",
                "params": ["query"],
                "postcondition_kind": "screen_changed",
                "steps": chunk,
            })
            i += 3
            continue

        # Pattern 3: `OTP input -> await_otp` (2 steps)
        if (
            op == "visual_click"
            and bool(st.get("is_text_input"))
            and i + 1 < n
            and compiled_steps[i + 1].get("op") == "await_otp"
        ):
            chunk = [dict(compiled_steps[i]), dict(compiled_steps[i + 1])]
            mined.append({
                "site": norm_site,
                "skill_name": "verify_email_otp",
                "params": [],
                "postcondition_kind": "otp_filled",
                "steps": chunk,
            })
            i += 2
            continue

        # Pattern 4: `Comment/Reply input -> type {text} -> click Reply/Comment/Submit` (3 steps)
        if (
            op == "visual_click"
            and bool(st.get("is_text_input"))
            and any(k in tgt for k in ("comment", "reply", "评论", "回复"))
            and i + 2 < n
            and compiled_steps[i + 1].get("op") == "type"
            and compiled_steps[i + 2].get("op") == "visual_click"
            and not bool(compiled_steps[i + 2].get("is_text_input"))
        ):
            t_step = dict(compiled_steps[i + 1])
            t_step["text_template"] = "{reply_text}"
            chunk = [dict(compiled_steps[i]), t_step, dict(compiled_steps[i + 2])]
            mined.append({
                "site": norm_site,
                "skill_name": "submit_reply",
                "params": ["reply_text"],
                "postcondition_kind": "screen_changed",
                "steps": chunk,
            })
            i += 3
            continue

        # Pattern 5: Mechanical `Login form` (`Email/Username input -> type/type_secret -> Password input/Tab -> type/type_secret -> Login/Enter`)
        if (
            op == "visual_click"
            and bool(st.get("is_text_input"))
            and any(k in tgt for k in ("email", "user", "account", "login", "phone", "邮箱", "账号", "用户名", "手机"))
            and i + 4 < n
            and compiled_steps[i + 1].get("op") in ("type", "type_secret")
            and (
                (
                    compiled_steps[i + 2].get("op") == "visual_click"
                    and bool(compiled_steps[i + 2].get("is_text_input"))
                    and any(k in str(compiled_steps[i + 2].get("target_template") or "").lower() for k in ("pass", "密码", "口令"))
                )
                or (
                    compiled_steps[i + 2].get("op") == "press"
                    and str(compiled_steps[i + 2].get("key") or "").lower() == "tab"
                )
            )
            and compiled_steps[i + 3].get("op") in ("type", "type_secret")
            and compiled_steps[i + 4].get("op") in ("visual_click", "press")
        ):
            c0 = {**dict(compiled_steps[i]), "non_commutative": True}
            c2 = dict(compiled_steps[i + 2])
            if c2.get("op") == "visual_click":
                c2["non_commutative"] = True
            u_step = dict(compiled_steps[i + 1])
            p_step = dict(compiled_steps[i + 3])
            login_params: list[str] = []
            if u_step.get("op") == "type":
                u_step["text_template"] = "{username}"
                u_step.pop("text", None)
                login_params.append("username")
            if p_step.get("op") == "type":
                p_step["text_template"] = "{password}"
                p_step.pop("text", None)
                login_params.append("password")
            if login_params == ["username", "password"]:
                login_sname = "login_form_submit"
            elif login_params == ["username"]:
                login_sname = "login_form_user_vault"
            elif login_params == ["password"]:
                login_sname = "login_form_pass_vault"
            else:
                login_sname = "login_form_vault"
            chunk = [c0, u_step, c2, p_step, dict(compiled_steps[i + 4])]
            mined.append({
                "site": norm_site,
                "skill_name": login_sname,
                "params": login_params,
                "postcondition_kind": "screen_changed",
                "steps": chunk,
            })
            i += 5
            continue

        i += 1
    return mined
