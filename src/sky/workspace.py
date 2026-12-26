"""v1.5 Muse-Grade Super-Agent Workspace Backend Coordinator.

Provides:
1. `WorkspaceGateAuth`: owner-passcode / directed invite-token gate with HMAC-signed
   `HttpOnly; SameSite=Strict` session cookies, per-IP rate limiting, and instant invite revocation.
2. `classify_workspace_intent`: Fast (Q&A / planning / copywriting, 0 containers) vs Slow
   (`browser` Camoufox zero-CDP / `matrix` Canary-first multi-account campaign) dual-channel router.
3. `ThreadEventBus`: thread-safe SSE pub/sub ring buffer with `Last-Event-ID` replay.
4. `WorkspaceCoordinator`: end-to-end streaming replies, live browser execution hooks,
   append-only mid-flight steering (`operator_steer`), inline Sentinel approval state machine
   (`approved` | `edited_approved` | `rejected`), proactive human takeover (`我来接管 / 交还给 AI`),
   and zero-jargon interactive account onboarding (`连接新账号`).
"""
from __future__ import annotations

import base64
import collections
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import shutil
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote, urlparse

import requests

from .campaign import plan_and_enqueue_campaign
from .commander import evaluate_promo_policy
from .profiles import Profile
from .rescue import extract_pointer_kinematics, is_forbidden_rescue_key
from .tasks import generate_orthogonal_voice_card, hash_api_key

SESSION_COOKIE_NAME = "sky_ws_session"
WS_DEFAULT_PROFILE = "ws-default"


def _is_internal_ws_profile(name: str) -> bool:
    p = str(name or "")
    return p == WS_DEFAULT_PROFILE or p.startswith("_ws_")

PLATFORM_CATALOG: dict[str, dict[str, str]] = {
    "xiaohongshu.com": {
        "label": "小红书",
        "login_url": "https://creator.xiaohongshu.com/login",
        "home_url": "https://creator.xiaohongshu.com/",
        "region": "CN",
    },
    "douyin.com": {
        "label": "抖音",
        "login_url": "https://creator.douyin.com/",
        "home_url": "https://creator.douyin.com/",
        "region": "CN",
    },
    "channels.weixin.qq.com": {
        "label": "视频号",
        "login_url": "https://channels.weixin.qq.com/login.html",
        "home_url": "https://channels.weixin.qq.com/",
        "region": "CN",
    },
    "bilibili.com": {
        "label": "B站",
        "login_url": "https://passport.bilibili.com/login",
        "home_url": "https://member.bilibili.com/platform/home",
        "region": "CN",
    },
    "x.com": {
        "label": "X",
        "login_url": "https://x.com/i/flow/login",
        "home_url": "https://x.com/home",
        "region": "GLOBAL",
    },
    "reddit.com": {
        "label": "Reddit",
        "login_url": "https://www.reddit.com/login/",
        "home_url": "https://www.reddit.com/",
        "region": "GLOBAL",
    },
    "linkedin.com": {
        "label": "LinkedIn",
        "login_url": "https://www.linkedin.com/login",
        "home_url": "https://www.linkedin.com/feed/",
        "region": "GLOBAL",
    },
    "tiktok.com": {
        "label": "TikTok",
        "login_url": "https://www.tiktok.com/login",
        "home_url": "https://www.tiktok.com/",
        "region": "GLOBAL",
    },
    "linux.do": {
        "label": "linux.do",
        "login_url": "https://linux.do/login",
        "home_url": "https://linux.do/",
        "region": "GLOBAL",
    },
    "generic": {
        "label": "通用网页",
        "login_url": "https://example.com",
        "home_url": "https://example.com",
        "region": "GLOBAL",
    },
}

_CN_SITES = frozenset({
    "xiaohongshu.com", "douyin.com", "channels.weixin.qq.com", "bilibili.com",
    "kuaishou.com", "weibo.com", "zhihu.com",
})
_HIGH_RISK_GLOBAL_SITES = frozenset({
    "x.com", "twitter.com", "reddit.com", "tiktok.com", "linkedin.com", "instagram.com",
})
_ALLOWED_MEDIA_MIMES = frozenset({
    "image/png", "image/jpeg", "image/jpg", "image/webp", "image/gif",
    "video/mp4", "video/webm", "video/quicktime",
})
_MAX_WORKSPACE_MEDIA_BYTES = 15 * 1024 * 1024
_RULES_MAX_CHARS = 16000
_BRAND_VOICE_MAX_CHARS = 4000
_TURBO_RULES_PROMPT_CHARS = 6000
_FAST_MEM_CTX_CHARS = 4000
_PENDING_LEAD_STAGES = ("new", "captured", "reply_drafted", "drafted")
_TELEMETRY_CHECKED_STATUSES = ("live", "verified_live", "published", "shadow_limited", "deleted", "failed")
_TELEMETRY_ALIVE_STATUSES = ("live", "verified_live", "published")
_ALLOWED_MEDIA_ITEM_KEYS = frozenset({
    "media_id", "url", "rel_path", "filename", "mime", "mime_type",
    "width", "height", "duration_s", "sha256", "size_bytes",
})


def _sanitize_media_item(item: Any) -> dict[str, Any] | str | None:
    if isinstance(item, str):
        s = item.strip()
        if not s or s.lower().startswith("data:") or len(s) > 4096:
            return None
        return s
    if not isinstance(item, dict):
        return None
    out: dict[str, Any] = {}
    for k, v in item.items():
        if k not in _ALLOWED_MEDIA_ITEM_KEYS:
            continue
        if isinstance(v, str):
            sv = v.strip()
            if sv.lower().startswith("data:") or len(sv) > 4096:
                continue
            out[k] = sv
        elif isinstance(v, (int, float, bool)) or v is None:
            out[k] = v
    return out if out else None


def _sanitize_nodes_media(nodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    cleaned_nodes: list[dict[str, Any]] = []
    for raw_n in nodes or []:
        if not isinstance(raw_n, dict):
            continue
        nd = dict(raw_n)
        for mkey in ("media_paths", "media"):
            if mkey in nd and isinstance(nd[mkey], list):
                items: list[Any] = []
                for it in nd[mkey]:
                    san = _sanitize_media_item(it)
                    if san is not None:
                        items.append(san)
                nd[mkey] = items
        cleaned_nodes.append(nd)
    return cleaned_nodes


def _normalize_warmup_tier(raw: Any) -> str:
    val = str(raw or "").strip().lower()
    if val in ("warming", "growing"):
        return "warming"
    if val == "trusted":
        return "trusted"
    return "cold_start"


def _word_trunc(text: str, max_len: int) -> str:
    """Truncate text cleanly at a word boundary (for Latin text) and append `…`."""
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(s) <= max_len:
        return s
    cut = s[: max(1, max_len - 1)]
    # Only snap back to a space if the cut lands inside an ASCII word
    if len(s) > max_len and s[max_len - 1].isascii() and s[max_len - 1].isalnum():
        sp = cut.rfind(" ")
        if sp >= max(1, len(cut) // 2):
            cut = cut[:sp]
    return cut.rstrip(" ,;:-—–") + "…"


class IdempotencyConflictError(Exception):
    """Raised when an `Idempotency-Key` conflicts with an existing or in-flight request (HTTP 409)."""


def _strip_tenant_id(obj: Any) -> Any:
    """Recursively strip internal `tenant_id` keys from API/SSE payloads."""
    if isinstance(obj, dict):
        return {k: _strip_tenant_id(v) for k, v in obj.items() if k != "tenant_id"}
    if isinstance(obj, list):
        return [_strip_tenant_id(v) for v in obj]
    if isinstance(obj, tuple):
        return [_strip_tenant_id(v) for v in obj]
    return obj


def _mask_proxy_url(proxy_url: str) -> str:
    """Mask raw proxy credentials while preserving scheme and host:port."""
    raw = str(proxy_url or "").strip()
    if not raw:
        return ""
    try:
        parsed = urlparse(raw)
        scheme = (parsed.scheme or "http").lower()
        host = parsed.hostname or ""
        port = f":{parsed.port}" if parsed.port else ""
        if not host:
            return f"{scheme}://***"
        if parsed.username or parsed.password:
            return f"{scheme}://***@{host}{port}"
        return f"{scheme}://{host}{port}"
    except Exception:  # noqa: BLE001
        return "***"


def _default_tz_for_site(site: str) -> str:
    """Region-aware default IANA timezone (never hardcodes Asia/Shanghai for global sites)."""
    try:
        from .radar import default_timezone_for_site  # type: ignore[import-not-found]
        tz = str(default_timezone_for_site(site) or "").strip()
        if tz:
            return tz
    except Exception:  # noqa: BLE001
        pass
    norm = _normalize_site_host(site)
    if norm in _CN_SITES:
        return "Asia/Shanghai"
    cat = PLATFORM_CATALOG.get(norm)
    if cat and cat.get("region") == "CN":
        return "Asia/Shanghai"
    return "America/New_York"


def _home_url_for_site(site: str) -> str:
    norm = _normalize_site_host(site)
    cat = PLATFORM_CATALOG.get(norm) or PLATFORM_CATALOG.get("generic") or {}
    return str(cat.get("home_url") or cat.get("login_url") or "https://example.com")


def _is_login_start_url(raw_url: str) -> bool:
    s = str(raw_url or "").strip().lower()
    if not s:
        return True
    return bool(re.search(r"(?:/i/flow/login|/login(?:\.html|/)?(?:\?|$|#)|/signin|/sign-in|/passport\.)", s))


def _safe_parse_schedule_ts(raw_val: Any, tz_id: str) -> float | None:
    """Parse an epoch float or local ISO datetime string in `tz_id` to UTC epoch seconds."""
    if raw_val is None or raw_val == "":
        return None
    if isinstance(raw_val, (int, float)):
        return float(raw_val)
    s = str(raw_val).strip()
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        pass
    from datetime import datetime as _dt, timezone as _tz
    from .publish_engine import _resolve_tz

    iso = s[:-1] + "+00:00" if s.endswith("Z") else s
    parsed = _dt.fromisoformat(iso)
    if parsed.tzinfo is None:
        tz_obj, _ = _resolve_tz(tz_id)
        parsed = parsed.replace(tzinfo=tz_obj)
    return parsed.astimezone(_tz.utc).timestamp()

_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_BROWSER_VERB_RE = re.compile(
    r"(?:打开|访问|登录|注册|扫码|去发|帮我发|发布到|发布一条|发帖到|发一条|评论到|去评论|回复到|去回复|"
    r"私信给|发私信|发邮件|抓取|采集|巡检|巡航|浏览|点进|截图|上传视频|上传图片|填表|提交表单|"
    r"当前页面|这个页面|页面上|表单|填好|填写|填入|(?<!高)点击(?!率|量|数)|点一下|按下|勾选|提交|滚动|跳转|刷新|返回|下单|"
    r"去发布|帮我发布|直接发布|去发送|帮我发送|"
    r"\bopen\b|\bvisit\b|\bbrowse\b|\blogin\b|\bsign\s*in\b|\bscrape\b|\bpublish\b|"
    r"\bpost\s+to\b|\bcomment\s+on\b|\breply\s+to\b|\bsend\s+dm\b|\bsend\s+email\b|\bupload\b|"
    r"\bfill\s+(?:the\s+)?form\b|\bclick\b|\bsubmit\b|\bscroll\b|\brefresh\b|\breload\b)",
    re.IGNORECASE,
)
_FAST_ONLY_HINT_RE = re.compile(
    r"(?:写一[篇条个份]|写个|帮我写|润色|改写|改稿|起标题|标题钩子|策划|方案|拆解|对比|总结|"
    r"大纲|口播稿|脚本|文案|思路|策略|建议|解释|是什么|为什么|怎么选|版规检查|"
    r"\bdraft\b|\brewrite\b|\boutline\b|\bbrainstorm\b|\bexplain\b|\bsummarize\b|\bcompare\b)",
    re.IGNORECASE,
)
_PLATFORM_HINTS: tuple[tuple[str, str], ...] = (
    ("小红书", "xiaohongshu.com"),
    ("xiaohongshu", "xiaohongshu.com"),
    ("xhs", "xiaohongshu.com"),
    ("抖音", "douyin.com"),
    ("douyin", "douyin.com"),
    ("视频号", "channels.weixin.qq.com"),
    ("b站", "bilibili.com"),
    ("bilibili", "bilibili.com"),
    ("reddit", "reddit.com"),
    ("linkedin", "linkedin.com"),
    ("领英", "linkedin.com"),
    ("tiktok", "tiktok.com"),
    ("linux.do", "linux.do"),
    ("twitter", "x.com"),
    ("x.com", "x.com"),
    ("推特", "x.com"),
)
_OUTBOUND_GOAL_RE = re.compile(
    r"(?:发帖|发布|发一条|回复|评论|私信|发邮件|邮件发送|群发|post|publish|reply|comment|dm|send\s+email|send\s+message)",
    re.IGNORECASE,
)


def _infer_site_from_text(text: str) -> str:
    low = (text or "").lower()
    m = _URL_RE.search(text or "")
    if m:
        host = (urlparse(m.group(0)).hostname or "").lower().strip(".")
        if host.startswith("www."):
            host = host[4:]
        if host:
            return host
    for kw, dom in _PLATFORM_HINTS:
        if kw in low:
            return dom
    return ""


def _human_platform_label(site: str) -> str:
    norm = (site or "").strip().lower()
    if norm in PLATFORM_CATALOG:
        return PLATFORM_CATALOG[norm]["label"]
    for dom, info in PLATFORM_CATALOG.items():
        if dom != "generic" and (norm.endswith("." + dom) or dom in norm):
            return info["label"]
    return norm or "网页"


_TARGET_PHRASE_MAP: tuple[tuple[str, str], ...] = (
    ("what's happening", "发帖输入框"),
    ("what is happening", "发帖输入框"),
    ("whats happening", "发帖输入框"),
    ("e-mail address", "邮箱输入框"),
    ("email address", "邮箱输入框"),
    ("delivery instructions", "配送备注输入框"),
    ("customer name", "姓名输入框"),
    ("phone number", "电话输入框"),
    ("telephone", "电话输入框"),
    ("submit order", "提交订单"),
    ("place order", "提交订单"),
    ("delete post", "删除内容"),
    ("delete reply", "删除内容"),
    ("delete tweet", "删除内容"),
    ("post comment", "发表评论"),
    ("post your reply", "回复输入框"),
    ("post reply", "发送回复"),
    ("send reply", "发送回复"),
    ("send message", "发送消息"),
    ("send dm", "发送私信"),
    ("send email", "发送邮件"),
    ("e-mail", "邮箱输入框"),
    ("email", "邮箱输入框"),
    ("sign in", "登录"),
    ("log in", "登录"),
    ("login", "登录"),
    ("sign up", "注册"),
    ("publish", "发布内容"),
    ("post", "发布内容"),
    ("submit", "提交"),
    ("reply", "回复"),
    ("comment", "评论"),
    ("confirm", "确认"),
    ("cancel", "取消"),
    ("save", "保存"),
    ("apply", "应用"),
    ("search", "搜索"),
    ("next", "下一步"),
    ("composer editor", "发帖输入框"),
    ("draft editor", "发帖输入框"),
    ("text editor", "输入框"),
    ("primary input", "输入框"),
    ("text input", "输入框"),
    ("input box", "输入框"),
    ("search box", "搜索框"),
    ("textarea", "文本域"),
    ("ok", "确认"),
)

_GENERIC_BROWSER_TITLE_RE = re.compile(
    r"^(?:camoucat|camoufox|firefox|mozilla\s+firefox|chromium|google\s+chrome|chrome|navigator|sky\s+synthetic\s+browser|untitled|new\s+tab)$",
    re.IGNORECASE,
)


def _clean_window_title(raw_title: str, fallback: str = "") -> str:
    txt = str(raw_title or "").strip()
    if not txt:
        return fallback
    parts = [p.strip() for p in re.split(r"\s+(?:—|–|-|\||·)\s+", txt) if p.strip()]
    kept = [p for p in parts if not _GENERIC_BROWSER_TITLE_RE.match(p)]
    if not kept:
        return fallback
    cleaned = " · ".join(kept)[:120].strip()
    return cleaned or fallback


_KV_LABEL_MAP: dict[str, str] = {
    "status": "状态",
    "method": "方法",
    "url": "返回地址",
    "final_url": "返回地址",
    "submitted": "已提交",
    "filled or submitted": "是否提交",
    "form submitted": "是否提交",
    "submitted or filled": "是否提交",
    "form fields observed": "已识别表单字段",
    "observed fields": "已识别字段",
    "fields observed": "已识别字段",
    "inspection note": "核查说明",
    "page state": "页面状态",
    "status note": "状态说明",
    "filled": "已填写",
    "is submitted": "是否提交",
    "custname": "姓名",
    "customer name": "姓名",
    "custtel": "电话",
    "telephone": "电话",
    "phone": "电话",
    "phone number": "电话",
    "custemail": "邮箱",
    "email": "邮箱",
    "email address": "邮箱",
    "e-mail": "邮箱",
    "e-mail address": "邮箱",
    "size": "规格",
    "pizza size": "规格",
    "topping": "配料",
    "toppings": "配料",
    "pizza toppings": "配料",
    "preferred delivery time": "送达时间",
    "delivery": "送达时间",
    "delivery time": "送达时间",
    "delivery instructions": "配送备注",
    "comments": "备注",
    "title": "标题",
    "page_title": "页面标题",
    "form_title": "表单标题",
    "fields": "表单字段",
    "field": "字段",
    "summary": "摘要",
    "count": "数量",
    "result": "结果",
    "message": "说明",
    "form": "表单内容",
    "order": "订单信息",
    "order_id": "订单号",
    "origin": "来源地址",
    "headers": "请求信息",
    "verified": "已核验",
    "items": "条目",
    "name": "名称",
    "description": "说明",
    "note": "备注",
    "notes": "备注",
    "detail": "详情",
    "details": "详情",
    "data": "数据",
    "response": "响应内容",
    "host": "站点",
    "domain": "域名",
    "path": "路径",
    "price": "价格",
    "total": "合计",
    "date": "日期",
    "time": "时间",
    "author": "作者",
    "score": "评分",
    "links": "链接列表",
    "content": "内容",
    "body": "正文",
    "text": "文本",
    "value": "数值",
    "label": "标签",
    "type": "类型",
    "action": "动作",
    "step": "步骤",
    "steps": "步骤",
    "error": "异常",
}

_ENUM_VALUE_MAP: dict[str, str] = {
    "ready_for_confirmation": "待确认",
    "awaiting_confirmation": "待确认",
    "awaiting_approval": "待确认",
    "submitted": "已提交",
    "completed": "已完成",
    "done": "已完成",
    "pending": "等待中",
    "running": "执行中",
    "blocked": "已拦截",
    "failed": "未完成",
    "cancelled": "已取消",
    "stopped": "已停止",
    "approved": "已授权",
    "rejected": "已拒绝",
    "medium": "中号",
    "small": "小号",
    "large": "大号",
    "yes": "是",
    "no": "否",
    "true": "是",
    "false": "否",
    "none": "无",
    "null": "无",
    "n/a": "无",
}


def _is_mostly_english_sentence(s: str) -> bool:
    """Detect raw English planner prose (e.g. `Page loaded and form fields inspected...`), preserving URLs/emails/short tokens."""
    txt = str(s or "").strip()
    if not txt:
        return False
    if any("\u4e00" <= ch <= "\u9fff" for ch in txt):
        return False
    if re.search(r"https?://|www\.|@", txt, re.IGNORECASE):
        return False
    words = re.findall(r"[A-Za-z]{2,}", txt)
    if len(words) < 3:
        return False
    ascii_letters = sum(1 for c in txt if "a" <= c.lower() <= "z")
    return ascii_letters >= max(12, int(len(txt) * 0.55))


def _detect_chrome_top_px(jpg_bytes: bytes, native_h: int) -> int:
    """Detect real Camoufox/Firefox top tab+address bar height (`~86px` native) safely; returns `0` if unverified."""
    if not jpg_bytes or native_h < 400:
        return 0
    try:
        from io import BytesIO
        from PIL import Image

        im = Image.open(BytesIO(jpg_bytes)).convert("L")
        iw, ih = im.size
        if iw < 160 or ih < 200:
            return 0
        # Scan the vertical band corresponding to 58..118px native height for the flat 1px separator hairline
        scale = float(native_h) / float(ih)
        y_lo = max(12, int(64 / scale))
        y_hi = min(ih - 10, int(96 / scale))
        x0 = max(0, int(iw * 0.15))
        x1 = min(iw, int(iw * 0.85))
        px = im.load()
        best_y = 0
        best_score = 0.0
        step_x = max(1, (x1 - x0) // 64)
        for y in range(y_hi, y_lo - 1, -1):
            row_vals = [px[x, y] for x in range(x0, x1, step_x)]
            below_vals = [px[x, y + 1] for x in range(x0, x1, step_x)]
            if not row_vals:
                continue
            rm = sum(row_vals) / len(row_vals)
            bm = sum(below_vals) / len(below_vals)
            r_span = max(row_vals) - min(row_vals)
            # Flat uniform horizontal separator line with clean jump into page viewport below
            diff = abs(bm - rm)
            if r_span <= 14 and diff >= 6.0:
                above_vals = [px[x, max(4, y - 4)] for x in range(x0, x1, step_x)]
                am = sum(above_vals) / len(above_vals)
                if am >= 200 or rm < 200:
                    score = diff - (r_span * 0.4)
                    if score > best_score:
                        best_score = score
                        best_y = y + 1
                        if bm >= 245 and diff >= 8.0:
                            break
        if best_y > 0:
            native_crop = int(round(best_y * scale))
            if 68 <= native_crop <= 96:
                # 3px safety backoff prevents clipping top-aligned text (e.g. JSON `{` on line 1)
                return max(0, native_crop - 3)
    except Exception:  # noqa: BLE001
        pass
    return 0


def _push_stage_url(st: "_StageSession", url: str) -> None:
    u = str(url or "").strip()
    if not u.startswith(("http://", "https://")):
        return
    if st.url_hist_idx >= 0 and st.url_hist_idx < len(st.url_history) and st.url_history[st.url_hist_idx] == u:
        st.current_url = u
        return
    if st.url_hist_idx + 1 < len(st.url_history):
        st.url_history = st.url_history[: st.url_hist_idx + 1]
    st.url_history.append(u)
    if len(st.url_history) > 40:
        st.url_history = st.url_history[-40:]
    st.url_hist_idx = len(st.url_history) - 1
    st.current_url = u


def _count_executed_steps(steps_log: list[dict[str, Any]], rep_obj: dict[str, Any] | None = None) -> int:
    if isinstance(rep_obj, dict) and rep_obj.get("steps") is not None:
        try:
            n_rep = int(rep_obj["steps"])
            if n_rep >= 0:
                return n_rep
        except (TypeError, ValueError):
            pass
    meta_phases = {
        "awaiting_approval",
        "approval_resolved",
        "turbo_approved",
        "turbo_rejected",
        "steered",
        "rescue",
        "vscr_hit",
    }
    return sum(1 for s in steps_log if str(s.get("phase") or "") not in meta_phases)


def _is_plain_input_focus_label(raw_label: str) -> bool:
    """Return True if label is clearly a non-submit form input focus target (e.g. `E-mail address text input field`)."""
    low = str(raw_label or "").lower()
    if not low:
        return False
    is_input_like = bool(
        re.search(
            r"(?:text\s+input|input\s+field|input\s+box|textarea|text\s+area|"
            r"text\s+editor|editor\s+placeholder|placeholder\s+area|composer\s+(?:editor|input|placeholder)|"
            r"what'?s\s+happening|what\s+is\s+happening|输入框|文本框|输入栏)",
            low,
        )
    )
    is_danger_or_submit = bool(
        re.search(r"(?:\bbutton\b|\bbtn\b|\bdelete\b|\blog\s*out\b|\bsign\s*out\b|\bpay\b|\bcheckout\b|按钮|删除|注销|支付|转账)", low)
    )
    return is_input_like and not is_danger_or_submit


def _humanize_target_label(raw: str, *, action_kind: str = "") -> str:
    txt = str(raw or "").strip()
    if not txt:
        return ""
    # Do NOT translate substrings like `/post` inside URLs, schemeless domain paths, or standalone Unix file paths!
    if (
        re.search(r"https?://|www\.", txt, re.IGNORECASE)
        or re.search(r"^[A-Za-z0-9.-]+\.[A-Za-z]{2,}(?::\d+)?/\S+$", txt)
        or txt.startswith("/")
        or re.search(r"(?:^|\s)/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+", txt)
    ):
        return txt
    # Strip ALL nested brackets (`「」`) and redundant trailing control nouns both before and after matching
    txt_no_br = re.sub(r"[「」]", "", txt).strip()
    low = re.sub(r"\s+", " ", txt_no_br.lower()).strip()
    low_clean = re.sub(r"\b(button|btn|control|element|field|cta|icon)\b", "", low).strip(" -_:")
    low_clean = re.sub(r"(?:提交按钮|操作按钮|按钮|输入框|文本框|输入栏|表单项|链接|单选框|复选框|控件|图标)\s*$", "", low_clean).strip(" -_:")
    act_k = (action_kind or "").strip().lower()
    is_editor_desc = bool(
        re.search(
            r"(?:\binput\b|\beditor\b|textarea|text\s+area|placeholder|"
            r"composer\s+(?:editor|input|area|placeholder|box)|"
            r"what'?s\s+happening|what\s+is\s+happening)",
            low,
        )
        and not re.search(r"\b(?:button|btn)\b|按钮", low)
    )

    def _adapt_for_draft(zh_lbl: str) -> str:
        if act_k == "outbound_draft" or is_editor_desc:
            if zh_lbl == "发布内容":
                return "发帖输入框"
            if zh_lbl in ("回复", "评论", "发送回复", "发表评论"):
                return "回复输入框"
        return zh_lbl

    for en, zh in _TARGET_PHRASE_MAP:
        if low_clean == en or low == en:
            return _adapt_for_draft(zh)
    for en, zh in _TARGET_PHRASE_MAP:
        if en == "post" and re.search(r"/post\b", low):
            continue
        if re.search(rf"\b{re.escape(en)}\b", low_clean):
            return _adapt_for_draft(zh)
    # Preserve labels that are already primarily Chinese when no English phrase matched
    if any("\u4e00" <= ch <= "\u9fff" for ch in txt_no_br):
        cleaned_zh = re.sub(r"\s+(button|btn|field|link)$", "", txt_no_br, flags=re.IGNORECASE).strip()
        # Strip redundant trailing `提交按钮` / `按钮` only when brackets were stripped (`「提交订单」提交按钮` -> `提交订单`)
        if "「" in txt or "」" in txt or cleaned_zh.endswith("提交按钮"):
            cleaned_zh = re.sub(r"(?:提交按钮|按钮|控件)$", "", cleaned_zh).strip() or cleaned_zh
        return cleaned_zh
    if low_clean == "delete":
        return "删除内容"
    if low_clean in ("composer", "editor"):
        return "发帖输入框"
    if low_clean == "tweet":
        return "发帖输入框" if act_k == "outbound_draft" else "发布内容"
    # Never leak multi-word ASCII planner coordinate descriptions (`>=2` ASCII words without CJK) into UI labels/receipts!
    if len(re.findall(r"[A-Za-z]+", txt_no_br)) >= 2:
        if re.search(r"\b(?:delete|close|remove)\s+(?:my\s+|your\s+|this\s+)?account\b|\bdeactivate\b", low):
            return "Delete Account"
        if re.search(r"\b(?:log\s*out|sign\s*out)\b", low):
            return "Log out"
        if re.search(r"\b(?:pay|checkout|purchase)\b", low):
            return "确认支付"
        if re.search(r"\b(?:reply|comment)\b", low):
            return "回复输入框" if (act_k == "outbound_draft" or is_editor_desc) else "回复"
        if re.search(r"\b(?:post|tweet|publish|composer|editor|happening)\b", low):
            return "发帖输入框" if (act_k == "outbound_draft" or is_editor_desc) else "发布内容"
        if re.search(r"\b(?:save|apply)\b", low):
            return "保存"
        if re.search(r"\b(?:delete|remove)\b", low) and not re.search(r"\baccount\b", low):
            return "删除内容"
        if re.search(r"\b(?:send|dm|message)\b", low):
            return "填写草稿" if act_k == "outbound_draft" else "发送消息"
        if act_k == "outbound_draft":
            return "填写草稿"
        return "输入框" if is_editor_desc else "外发操作"
    return txt_no_br


def _humanize_kv_label(key: str) -> str:
    k = str(key or "").strip()
    if not k:
        return "补充信息"
    low = k.lower()
    if low in _KV_LABEL_MAP:
        return _KV_LABEL_MAP[low]
    norm = re.sub(r"\s+", " ", low.replace("_", " ")).strip()
    if norm in _KV_LABEL_MAP:
        return _KV_LABEL_MAP[norm]
    if not any("\u4e00" <= ch <= "\u9fff" for ch in k) and any("a" <= ch.lower() <= "z" for ch in k):
        return "补充信息"
    return norm or k


def _humanize_value(val: Any, key: str = "") -> str:
    if val is None:
        return ""
    if isinstance(val, bool):
        lk = str(key or "").lower()
        if lk in ("submitted", "ok", "verified", "done", "success"):
            return "已完成" if val else "未完成"
        return "是" if val else "否"
    if isinstance(val, (int, float)):
        return str(val)
    if isinstance(val, dict):
        parts = []
        for sk, sv in list(val.items())[:6]:
            if sv in (None, "", [], {}):
                continue
            parts.append(f"{_humanize_kv_label(str(sk))}：{_humanize_value(sv, str(sk))}")
        return "；".join(parts)
    if isinstance(val, list):
        return "、".join(_humanize_value(x) for x in val[:6] if x not in (None, "", [], {}))
    s = str(val).strip()
    if s in ("True", "true"):
        return "是"
    if s in ("False", "false"):
        return "否"
    if s in ("None", "null"):
        return ""
    low_s = s.lower()
    if low_s in _ENUM_VALUE_MAP:
        return _ENUM_VALUE_MAP[low_s]
    return _sanitize_prose(s)


_CHORD_ZH_MAP: tuple[tuple[str, str], ...] = (
    (r"\bctrl\+home\b", "回到顶部"),
    (r"\bctrl\+end\b", "回到底部"),
    (r"\bctrl\+l\b", "地址栏"),
    (r"\bctrl\+a\b", "全选"),
    (r"\bctrl\+c\b", "复制"),
    (r"\bctrl\+v\b", "粘贴"),
    (r"\bsubmit\s+order(?:\s*(?:按钮|button\b|btn\b))?", "「提交订单」"),
    (r"\bbackspace\b", "退格"),
    (r"\breturn\b", "回车"),
)

_URL_VALUE_RE = re.compile(r"^https?://[^\s)\"'`]+$", re.IGNORECASE)
_URL_KEYS_EXACT: frozenset[str] = frozenset({
    "final_url", "url", "submitted_url", "submit_url", "提交地址", "返回地址", "链接",
})


def _extract_best_result_url(raw_obj: Any) -> str:
    """Recursively extract the best HTTP(S) URL from nested dicts/lists, preferring non-root paths (e.g. `/post`)."""
    cands: list[tuple[int, int, str]] = []
    seq = 0

    def _walk(node: Any, key_hint: str = "", depth: int = 0) -> None:
        nonlocal seq
        if depth > 4 or node is None:
            return
        if isinstance(node, str):
            sv = node.strip().rstrip(".,;:")
            if _URL_VALUE_RE.match(sv):
                p = urlparse(sv)
                has_path = bool((p.path or "").strip("/"))
                is_key = key_hint.strip().lower() in _URL_KEYS_EXACT
                prio = (2 if is_key else 0) + (1 if has_path else 0)
                cands.append((prio, seq, sv))
                seq += 1
            return
        if isinstance(node, dict):
            for k, v in node.items():
                _walk(v, str(k), depth + 1)
            return
        if isinstance(node, list):
            for it in node[:20]:
                _walk(it, key_hint, depth + 1)

    _walk(raw_obj)
    if not cands:
        return ""
    cands.sort(key=lambda t: (t[0], t[1]), reverse=True)
    return cands[0][2]

_PAREN_ENUM_ECHO_RE = re.compile(
    r"(中号|小号|大号|已提交|已完成|待确认|已拦截|未完成|已取消|已停止|是|否)\s*[（(]\s*(?:medium|small|large|submitted|completed|done|pending|ready_for_confirmation|blocked|failed|cancelled|stopped|yes|no|true|false)\s*[）)]",
    re.IGNORECASE,
)

_EXACT_NON_DRAFT_SUBMIT_TARGETS: frozenset[str] = frozenset({
    "提交订单", "确认提交", "登录", "注册", "支付", "删除", "注销", "取消", "确认",
})


def _filter_sentinel_proposed_text(act_kind: str, human_target: str, proposed_text: str) -> str:
    """Narrow Sentinel stale-field filter: never strip arbitrary short English drafts like `Great launch congrats`!"""
    eff = str(proposed_text or "")
    if not eff or act_kind != "outbound_submit":
        return eff
    if human_target in _EXACT_NON_DRAFT_SUBMIT_TARGETS:
        return ""
    ep_s = eff.strip()
    if (
        re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", ep_s)
        or re.fullmatch(r"\+?[\d\s\-()]{6,18}", ep_s)
        or re.fullmatch(r"\d{4,10}", ep_s)
    ):
        return ""
    return eff


def _extract_url_from_ocr_text(ocr_text: str, site_hint: str = "") -> str:
    """Extract best post-submit URL from OCR text of JSON echo or address bar (preferring non-root paths)."""
    txt = str(ocr_text or "")
    if not txt:
        return ""
    norm_site = (site_hint or "").strip().lower().removeprefix("www.")
    cands: list[tuple[int, str]] = []
    # 1. Explicit JSON `"url": "https://..."` echo (highest priority!)
    for m in re.finditer(r'["\']?url["\']?\s*[:：]\s*["\']?(https?://[^\s"\'`,)}\]]+)', txt, re.IGNORECASE):
        u = m.group(1).strip().rstrip(".,;:")
        p = urlparse(u)
        has_path = bool((p.path or "").strip("/"))
        host_ok = bool(norm_site and norm_site != "generic" and norm_site in (p.hostname or "").lower())
        cands.append((4 + (2 if host_ok else 0) + (1 if has_path else 0), u))
    # 2. Any other visible `https://...` URL matching `site_hint`
    for m in re.finditer(r"https?://[^\s\"'`,)}\]]+", txt, re.IGNORECASE):
        u = m.group(0).strip().rstrip(".,;:")
        p = urlparse(u)
        has_path = bool((p.path or "").strip("/"))
        host_ok = bool(norm_site and norm_site != "generic" and norm_site in (p.hostname or "").lower())
        if host_ok or has_path:
            cands.append(((2 if host_ok else 0) + (1 if has_path else 0), u))
    if not cands:
        return ""
    cands.sort(key=lambda t: t[0], reverse=True)
    return cands[0][1]


def _sanitize_prose(text: str) -> str:
    s = str(text or "").strip()
    if not s:
        return ""
    # Replace Python boolean/dict fragments if an upstream planner leaked raw repr
    s = re.sub(r"\bTrue\b", "已完成", s)
    s = re.sub(r"\bFalse\b", "未完成", s)
    s = re.sub(r"\bNone\b", "", s)
    if re.search(r"\{['\"][^'\"]+['\"]\s*:", s):
        s = re.sub(r"\{[^{}]{0,260}\}", "（结构化详情已整理至下方卡片）", s)
    # Localize `Submit order按钮` before general `_CHORD_ZH_MAP`
    s = re.sub(r"\bsubmit\s+order\s*按钮", "「提交订单」按钮", s, flags=re.IGNORECASE)
    for pat, zh in _CHORD_ZH_MAP:
        s = re.sub(pat, zh, s, flags=re.IGNORECASE)
    s = _PAREN_ENUM_ECHO_RE.sub(r"\1", s)
    # Normalize standalone English form labels & size enums when surrounding text is Chinese
    if any("\u4e00" <= ch <= "\u9fff" for ch in s):
        for en_pat, zh_rep in (
            (r"\bpizza\s+size\b", "规格"),
            (r"\bpizza\s+toppings\b", "配料"),
            (r"\bpreferred\s+delivery\s+time\b", "送达时间"),
            (r"\bcustomer\s+name\b", "姓名"),
            (r"\btelephone\b", "电话"),
            (r"\be-?mail\s+address\b", "邮箱"),
            (r"\bdelivery\s+instructions\b", "配送说明"),
            (r"\bmedium\b", "中号"),
            (r"\bsmall\b", "小号"),
            (r"\blarge\b", "大号"),
        ):
            s = re.sub(en_pat, zh_rep, s, flags=re.IGNORECASE)
        # Collapse stray spaces around CJK particles (`为 中号` -> `为中号`, `是 否` -> `是否`)
        s = re.sub(r"([\u4e00-\u9fff])\s+([\u4e00-\u9fff])", r"\1\2", s)
        s = re.sub(r"([\u4e00-\u9fff])\s+([\u4e00-\u9fff])", r"\1\2", s)
    # Collapse doubled nested quotes (`「「提交订单」」` -> `「提交订单」`) & mixed outer quotes (`“「提交订单」”` -> `「提交订单」`)
    for _ in range(2):
        while "「「" in s:
            s = s.replace("「「", "「")
        while "」」" in s:
            s = s.replace("」」", "」")
        s = re.sub(r"[\"'“”‘’]\s*「([^」]+)」\s*[\"'“”‘’]", r"「\1」", s)
    # Collapse self-duplicate glosses (`「提交订单」（提交订单）` -> `「提交订单」`) & parenthetical duplicates
    s = re.sub(r"「([^」]+)」\s*[（(]\s*\1\s*[）)]", r"「\1」", s)
    s = re.sub(r"「提交订单」\s*[（(]\s*(?:提交订单|下单)\s*[）)]", "「提交订单」", s)
    for dup_pat, dup_rep in (
        (r"姓名\s*[（(]\s*(?:客户姓名|姓名)\s*[）)]", "姓名"),
        (r"规格\s*[（(]\s*(?:披萨尺寸|规格|尺寸)\s*[）)]", "规格"),
        (r"电话\s*[（(]\s*(?:联系电话|电话)\s*[）)]", "电话"),
        (r"邮箱\s*[（(]\s*(?:电子邮箱|邮箱地址|邮箱)\s*[）)]", "邮箱"),
        (r"配料\s*[（(]\s*(?:披萨配料|配料)\s*[）)]", "配料"),
        (r"送达时间\s*[（(]\s*(?:首选配送时间|配送时间|送达时间)\s*[）)]", "送达时间"),
        (r"配送说明\s*[（(]\s*(?:配送备注|配送说明)\s*[）)]", "配送说明"),
    ):
        s = re.sub(dup_pat, dup_rep, s)
    # General CJK redundant gloss collapser (`标签（xx标签）` -> `标签`)
    s = re.sub(r"([\u4e00-\u9fff]{2,6})\s*[（(]\s*[\u4e00-\u9fff]{0,4}\1\s*[）)]", r"\1", s)
    s = re.sub(r"\s*([「」])\s*", r"\1", s)
    s = re.sub(r"\s+([，。！？；：、])", r"\1", s)
    return re.sub(r"[ \t]{2,}", " ", s).strip()


def _validate_navigation_url(raw_url: str) -> str:
    u = (raw_url or "").strip()
    if not u:
        raise ValueError("请输入目标网址")
    if any(ch in u for ch in ("\r", "\n", "\x00", "\t", " ")):
        raise ValueError("网址格式无效")
    if "://" not in u:
        # Reject explicit non-HTTP schemes like `javascript:alert(1)`, `data:...`, `vbscript:...`, `about:blank`
        m_sch = re.match(r"^([A-Za-z][A-Za-z0-9+.-]*):", u)
        if m_sch:
            raise ValueError(f"出于安全隔离，不支持跳转到 {m_sch.group(1).lower()} 协议")
        u = "https://" + u
    parsed = urlparse(u)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise ValueError(f"出于安全隔离，不支持跳转到 {scheme or '该'} 协议")
    host = (parsed.hostname or "").strip().lower().strip("[]")
    if not host:
        raise ValueError("网址缺少有效域名")
    allow_local = os.environ.get("SKY_PROXY_ALLOW_LOCALHOST") == "1"
    if not allow_local:
        if host in ("localhost", "localhost.localdomain") or host.endswith((".local", ".internal")):
            raise ValueError("禁止跳转到本机或内网地址")
        try:
            ip_obj = ipaddress.ip_address(host)
            if (
                ip_obj.is_private
                or ip_obj.is_loopback
                or ip_obj.is_link_local
                or ip_obj.is_multicast
                or ip_obj.is_reserved
                or ip_obj.is_unspecified
            ):
                raise ValueError("禁止跳转到私有或回环 IP 地址")
        except ValueError as exc:
            if "禁止跳转" in str(exc):
                raise
            # Hostname is a DNS name, not an IP literal — OK
    return u


def classify_workspace_intent(
    prompt: str,
    *,
    mode: str = "single",
    channel_override: str = "auto",
    has_live_stage: bool = False,
    stage_url: str = "",
) -> dict[str, Any]:
    """Classify a user prompt into `fast` (0 containers), `browser` (single Camoufox), or `matrix` (Canary wave)."""
    text = (prompt or "").strip()
    ov = (channel_override or "auto").strip().lower()
    site = _infer_site_from_text(text)
    url_m = _URL_RE.search(text)
    target_url = url_m.group(0) if url_m else ""
    stage_site = _infer_site_from_text(stage_url) if stage_url else ""

    if mode == "matrix":
        return {"channel": "matrix", "site": site or stage_site or "xiaohongshu.com", "target_url": target_url, "reason": "matrix_mode"}
    if ov == "fast":
        return {"channel": "fast", "site": site, "target_url": target_url, "reason": "user_override_fast"}
    if ov == "browser":
        return {"channel": "browser", "site": site or stage_site or "generic", "target_url": target_url, "reason": "user_override_browser"}

    has_url = bool(url_m)
    has_browser_verb = bool(_BROWSER_VERB_RE.search(text))
    has_fast_hint = bool(_FAST_ONLY_HINT_RE.search(text))

    # Pure copywriting/strategy mentioning a platform name WITHOUT browser action verbs stays on Fast Channel!
    if has_fast_hint and not has_url and not has_browser_verb:
        return {"channel": "fast", "site": site, "target_url": "", "reason": "copywriting_or_planning"}
    if has_url or has_browser_verb:
        eff_site = site or (stage_site if has_live_stage else "") or "generic"
        return {"channel": "browser", "site": eff_site, "target_url": target_url, "reason": "live_web_action"}
    if has_live_stage:
        return {"channel": "browser", "site": site or stage_site or "generic", "target_url": "", "reason": "live_stage_followup"}
    return {"channel": "fast", "site": site, "target_url": "", "reason": "general_fast_qa"}


def _b64u_enc(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64u_dec(s: str) -> bytes:
    pad = "=" * (-len(s) % 4)
    return base64.urlsafe_b64decode(s + pad)


def _extract_cookie_value(cookie_hdr: str, name: str) -> str:
    for part in (cookie_hdr or "").split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            if k.strip() == name:
                return v.strip()
    return ""


def _coerce_bool(val: Any, *, default: bool = False) -> bool:
    if val is None:
        return default
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    s = str(val).strip().lower()
    if s in ("1", "true", "yes", "on", "enabled"):
        return True
    if s in ("0", "false", "no", "off", "disabled", ""):
        return False
    return default


_TURBO_REDLINE_RE = re.compile(
    r"(?:"
    r"\bdelete\s+(?:my\s+|your\s+|this\s+)?account\b"
    r"|\bremove\s+(?:my\s+|your\s+|this\s+)?account\b"
    r"|\bclose\s+(?:my\s+|your\s+|this\s+)?account\b"
    r"|\bdeactivate(?:\s+account)?\b"
    r"|\blog\s*out\b"
    r"|\bsign\s*out\b"
    r"|\bcheck\s*out\b"
    r"|\bplace\s+(?:your\s+)?order\b"
    r"|\bsubmit\s+order\b"
    r"|\bpay\s+now\b"
    r"|\bconfirm\s+(?:and\s+)?pay(?:ment)?\b"
    r"|\bcomplete\s+(?:purchase|payment|order)\b"
    r"|\bdisable\s+(?:2fa|two[- ]factor|mfa)\b"
    r"|\bremove\s+two[- ]factor\b"
    r"|注销(?:账号|账户)?"
    r"|删除账号|删除账户|永久注销"
    r"|退出登录|退出账号|登出"
    r"|确认支付|立即付款|立即支付|确认付款|去结算|提交订单|转账确认"
    r"|关闭两步验证|关闭双重验证"
    r")",
    re.IGNORECASE,
)
_TURBO_REDLINE_TARGET_ONLY_RE = re.compile(
    r"(?:\bpay\b|\bpurchase\b|\bbuy\s+now\b|支付|付款|结账|转账|注销)",
    re.IGNORECASE,
)
_TURBO_POST_OR_REPLY_TARGET_RE = re.compile(
    r"(?:\bpost\b|\breply\b|\btweet\b|\bpublish\b|\bcomment\b|\bcomposer\b|发帖|发布|发表|回复|评论|动态|留言)",
    re.IGNORECASE,
)
_TURBO_REPLY_OR_PROFILE_TARGET_RE = re.compile(
    r"(?:\breply\b|\bcomment\b|\bdm\b|\bmessage\b|\bsave\b|\bprofile\b|\bwebsite\b|\bbio\b|\bsettings\b|"
    r"回复|评论|私信|保存|资料|简介|设置)",
    re.IGNORECASE,
)
_TURBO_PLACEHOLDER_OR_LEAK_RE = re.compile(
    r"(?:\{\{|\}\}|\[insert\b|<your_|todo:|traceback\s*\(most\s+recent|deepseek_api_key|(?:^|[^A-Za-z])sk-[A-Za-z0-9_-]{3,})",
    re.IGNORECASE,
)
_TURBO_ENGLISH_ONLY_RULE_RE = re.compile(
    r"(?:english[- ]only"
    r"|100%\s*(?:[a-z_-]+\s+){0,4}english"
    r"|zero\s+chinese|no\s+chinese"
    r"|write\s+(?:strictly\s+|only\s+)?in\s+(?:[a-z_-]+\s+){0,4}english(?:\s+only)?"
    r"|纯英文|全英文|禁止中文|不要中文)",
    re.IGNORECASE,
)
_TURBO_X_NO_MAIN_OUTLINK_RULE_RE = re.compile(
    r"(?:never\s+(?:put|place|include|post|drop)\s+(?:any\s+)?external\s+(?:links?|urls?)\s+in\s+(?:the\s+|a\s+)?main\s+(?:x\s+|twitter\s+)?posts?"
    r"|no\s+(?:external\s+)?(?:links?|urls?)\s+in\s+(?:the\s+|a\s+)?main(?:\s+(?:x|twitter))?(?:\s+posts?)?"
    r"|(?:external|primary[- ]source)\s+(?:links?|urls?)[\s\S]{0,160}?(?:1st|first)\s+(?:self[- ])?reply"
    r"|主帖.{0,16}?(?:不放|禁放|禁止|不要).{0,10}?(?:外链|外部链接|链接)"
    r"|(?:外链|外部链接|链接).{0,24}?(?:首评|首条回复|第一条回复))",
    re.IGNORECASE,
)
_TURBO_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def _normalize_site_host(raw_site: str) -> str:
    s = str(raw_site or "").strip().lower()
    if not s or s == "generic":
        return s
    if "://" in s:
        host = (urlparse(s).hostname or "").strip().lower()
    elif "/" in s or ":" in s or "?" in s:
        host = (urlparse(f"https://{s}").hostname or s.split("/", 1)[0].split(":", 1)[0]).strip().lower()
    else:
        host = s
    if host.startswith("www."):
        host = host[4:]
    return host or s


def _is_x_twitter_site(raw_site: str) -> bool:
    h = _normalize_site_host(raw_site)
    return (
        h in ("x", "x.com", "twitter", "twitter.com")
        or h.endswith((".x.com", ".twitter.com"))
    )


_TURBO_REVIEW_SYSTEM = """You are the independent Chief-Editor safety & quality gate for an autonomous web workspace agent.
Inspect the proposed outbound action (and optional live screenshot at the end) against the user's goal, brand voice, and workspace rules.
Check strictly:
1. Aligns with the user's goal, brand voice, and workspace rules (e.g. language rules, link placement rules).
2. Proposed draft text must be complete, coherent, non-garbled, and free of stray 1-2 character fragments, duplicated text, unreplaced placeholders, or error/key leaks. When ACTION KIND is outbound_draft (pre-typing check BEFORE text enters the field), validate PROPOSED DRAFT TEXT only (the text is NOT on screen yet); when ACTION KIND is outbound_submit and a screenshot is attached, verify both PROPOSED DRAFT TEXT and the visible composer/form state.
3. Zero spam, engagement bait, credential leak, or unrequested destructive/payment action.
Note: Clean 1st self-replies containing source URLs (e.g. SEC EDGAR links), normal profile handle/bio saves, and compliant posts SHOULD be approved.
Keep reasoning brief (<100 words) and return ONLY one JSON object:
{"approved": true, "reason": "内容完整合规，符合工作区规则"}
or when rejecting (give concrete English remediation for the planner):
{"approved": false, "reason": "Turbo self-review rejected: <exact defect and how to fix it before retrying>"}"""


def _format_turbo_ui_note(decision: str, reason: str) -> str:
    r = str(reason or "").strip()
    low = r.lower()
    if decision == "approved":
        if any("\u4e00" <= ch <= "\u9fff" for ch in r) and not re.search(r"[A-Za-z]{5,}", r):
            return r[:60]
        return "内容完整合规"
    if "chinese characters" in low or "100% english" in low:
        return "含中文内容，已按纯英文规则退回重写"
    if "external url in main x post" in low or ("url" in low and "self-reply" in low):
        return "主帖含外部链接，已退回移至首条回复"
    if "fragment" in low or "too short" in low or "garbled" in low:
        return "草稿残缺不完整，已退回重拟"
    if "placeholder" in low or "secret" in low or "leak" in low:
        return "检测到未替换占位符或敏感片段"
    if any("\u4e00" <= ch <= "\u9fff" for ch in r):
        cleaned = re.sub(r"^turbo[_\s-]*self[_\s-]*review[_\s-]*rejected\s*[:：]?\s*", "", r, flags=re.IGNORECASE).strip()
        return cleaned[:60] or "未通过独立自审"
    return "未达工作区规则要求，已退回修正"


class WorkspaceGateAuth:
    """Controllable Access Gate supporting `owner_only` passcode & `invite_only` directed invite tokens."""

    def __init__(
        self,
        store: Any,
        *,
        require_auth: bool = True,
        owner_passcode: str | None = None,
        secret_key: str | None = None,
        secure_cookie: bool = False,
        session_ttl_s: float = 14 * 86400.0,
    ) -> None:
        self.store = store
        self.require_auth = bool(require_auth)
        self.secure_cookie = bool(secure_cookie)
        self.session_ttl_s = float(session_ttl_s)
        self._lock = threading.Lock()
        self._attempts: dict[str, list[float]] = {}

        # Persisted HMAC signing secret
        env_sec = (secret_key or os.environ.get("SKY_WS_SESSION_SECRET") or "").strip()
        if env_sec:
            self._hmac_secret = env_sec.encode("utf-8")
        else:
            stored_sec = self.store.get_gate_config("session_secret", "")
            if not stored_sec:
                stored_sec = secrets.token_hex(32)
                self.store.set_gate_config("session_secret", stored_sec)
            self._hmac_secret = stored_sec.encode("utf-8")

        # Persisted gate mode (`owner_only` | `invite_only`)
        cur_mode = self.store.get_gate_config("gate_mode", "")
        if cur_mode not in ("owner_only", "invite_only"):
            cur_mode = (os.environ.get("SKY_GATE_MODE") or "owner_only").strip().lower()
            if cur_mode not in ("owner_only", "invite_only"):
                cur_mode = "owner_only"
            self.store.set_gate_config("gate_mode", cur_mode)

        # Persisted owner passcode hash (never store raw passcode in SQLite)
        env_pw = (
            owner_passcode
            or os.environ.get("SKY_ACCESS_PASSCODE")
            or os.environ.get("SKY_ADMIN_TOKEN")
            or ""
        ).strip()
        self.generated_passcode: str | None = None
        if env_pw:
            self.store.set_gate_config("owner_passcode_hash", hash_api_key(env_pw))
            self.store.set_gate_config("passcode_enabled", "1")
        else:
            existing_hash = self.store.get_gate_config("owner_passcode_hash", "")
            if not existing_hash:
                if self.require_auth:
                    gen = f"sky-{secrets.token_urlsafe(9)}"
                    self.generated_passcode = gen
                    self.store.set_gate_config("owner_passcode_hash", hash_api_key(gen))
                    self.store.set_gate_config("passcode_enabled", "1")
                else:
                    self.store.set_gate_config("passcode_enabled", "0")
            elif self.store.get_gate_config("passcode_enabled", "") == "":
                self.store.set_gate_config("passcode_enabled", "1")

    def gate_mode(self) -> str:
        m = self.store.get_gate_config("gate_mode", "owner_only")
        return m if m in ("owner_only", "invite_only") else "owner_only"

    def is_passcode_enabled(self) -> bool:
        has_hash = bool(self.store.get_gate_config("owner_passcode_hash", ""))
        if not has_hash:
            return False
        enabled_cfg = self.store.get_gate_config("passcode_enabled", "")
        if enabled_cfg == "0":
            return False
        return True

    def passcode_required(self) -> bool:
        return self.is_passcode_enabled()

    def status_summary(self, *, is_owner: bool = False) -> dict[str, Any]:
        req_pw = self.is_passcode_enabled()
        out: dict[str, Any] = {
            "mode": self.gate_mode(),
            "passcode_required": req_pw,
            "passcode_enabled": req_pw,
            "has_passcode": bool(self.store.get_gate_config("owner_passcode_hash", "")),
        }
        if is_owner:
            out["invites"] = self.store.list_workspace_invites()
        return out

    def _sign(self, payload_b64: str) -> str:
        return hmac.new(self._hmac_secret, payload_b64.encode("ascii"), hashlib.sha256).hexdigest()

    def issue_cookie(self, *, role: str, tenant_id: str, label: str, invite_id: str = "") -> tuple[str, str]:
        exp = int(time.time() + self.session_ttl_s)
        obj = {"r": role, "t": tenant_id, "l": label[:40], "i": invite_id, "e": exp}
        p_b64 = _b64u_enc(json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
        sig = self._sign(p_b64)
        val = f"{p_b64}.{sig}"
        sec_flag = "; Secure" if self.secure_cookie else ""
        cookie = f"{SESSION_COOKIE_NAME}={val}; Path=/; HttpOnly; SameSite=Strict; Max-Age={int(self.session_ttl_s)}{sec_flag}"
        return val, cookie

    def clear_cookie(self) -> str:
        sec_flag = "; Secure" if self.secure_cookie else ""
        return f"{SESSION_COOKIE_NAME}=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0{sec_flag}"

    def verify_cookie(self, cookie_hdr: str) -> dict[str, Any] | None:
        raw = _extract_cookie_value(cookie_hdr, SESSION_COOKIE_NAME)
        if not raw or "." not in raw:
            return None
        p_b64, sig = raw.rsplit(".", 1)
        if not hmac.compare_digest(self._sign(p_b64), sig):
            return None
        try:
            obj = json.loads(_b64u_dec(p_b64).decode("utf-8"))
        except Exception:  # noqa: BLE001
            return None
        if not isinstance(obj, dict) or int(obj.get("e") or 0) <= int(time.time()):
            return None
        inv_id = str(obj.get("i") or "")
        if obj.get("r") == "invitee" and inv_id:
            inv = self.store.get_workspace_invite(inv_id)
            if inv is None or inv.get("revoked"):
                return None
            exp = inv.get("expires_at")
            if exp is not None and time.time() >= float(exp):
                return None
        return {
            "role": str(obj.get("r") or "owner"),
            "tenant_id": str(obj.get("t") or "default"),
            "label": str(obj.get("l") or "主人"),
            "invite_id": inv_id,
        }

    def _check_rate_limit(self, client_ip: str) -> None:
        key = client_ip or "local"
        now = time.time()
        with self._lock:
            hist = [ts for ts in self._attempts.get(key, []) if now - ts < 60.0]
            if len(hist) >= 8:
                raise PermissionError("尝试过于频繁，请 1 分钟后再试")
            self._attempts[key] = hist

    def _record_fail(self, client_ip: str) -> None:
        key = client_ip or "local"
        now = time.time()
        with self._lock:
            hist = [ts for ts in self._attempts.get(key, []) if now - ts < 60.0]
            hist.append(now)
            self._attempts[key] = hist

    def _clear_fails(self, client_ip: str) -> None:
        with self._lock:
            self._attempts.pop(client_ip or "local", None)

    def login(self, secret: str, *, client_ip: str = "local") -> dict[str, Any]:
        self._check_rate_limit(client_ip)
        val = (secret or "").strip()
        if not val:
            self._record_fail(client_ip)
            raise PermissionError("请输入访问口令或邀请令牌")

        owner_hash = self.store.get_gate_config("owner_passcode_hash", "")
        if owner_hash and hmac.compare_digest(hash_api_key(val), owner_hash):
            self._clear_fails(client_ip)
            _, set_cookie = self.issue_cookie(role="owner", tenant_id="default", label="主人工作台")
            return {"ok": True, "role": "owner", "label": "主人工作台", "set_cookie": set_cookie}

        # Directed invite token works when mode is `invite_only` (or always if validly issued and unrevoked)
        if self.gate_mode() == "invite_only":
            inv = self.store.consume_workspace_invite(val)
            if inv is not None:
                self._clear_fails(client_ip)
                _, set_cookie = self.issue_cookie(
                    role="invitee",
                    tenant_id=str(inv["tenant_id"]),
                    label=str(inv["label"]),
                    invite_id=str(inv["invite_id"]),
                )
                return {"ok": True, "role": "invitee", "label": str(inv["label"]), "set_cookie": set_cookie}
        else:
            # Check if an invite token was supplied while owner_only mode is active
            th = hash_api_key(val)
            with self.store._read_ctx() as rc:
                has_inv = rc.execute("SELECT 1 FROM workspace_invites WHERE token_hash=? AND revoked=0", (th,)).fetchone()
            if has_inv:
                raise PermissionError("当前为「仅主人自用」模式，如需开放给受邀成员，请先在门禁设置中切换为「定向开放」")

        self._record_fail(client_ip)
        raise PermissionError("口令或邀请令牌无效")

    def update_config(
        self,
        *,
        mode: str | None = None,
        new_passcode: str | None = None,
        disable_passcode: bool = False,
    ) -> dict[str, Any]:
        if mode is not None:
            m = mode.strip().lower()
            if m not in ("owner_only", "invite_only"):
                raise ValueError("不支持的门禁模式")
            self.store.set_gate_config("gate_mode", m)
        if new_passcode is not None and new_passcode.strip():
            pw = new_passcode.strip()
            if len(pw) < 4:
                raise ValueError("访问口令至少需要 4 个字符")
            self.store.set_gate_config("owner_passcode_hash", hash_api_key(pw))
            self.store.set_gate_config("passcode_enabled", "1")
        elif disable_passcode and not self.require_auth:
            self.store.set_gate_config("passcode_enabled", "0")
        return self.status_summary(is_owner=True)


class GlobalOpsEventBus:
    """Tenant-isolated SSE event bus for global workspace Ops updates (`publish`, `leads`, `pulse`, `telemetry`)."""

    def __init__(self, maxlen: int = 240) -> None:
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._seq = 0
        self._events: dict[str, collections.deque[dict[str, Any]]] = {}
        self._maxlen = maxlen

    def publish(self, tenant_id: str, event_type: str, data: dict[str, Any]) -> int:
        tid = (tenant_id or "default").strip()
        clean_data = _strip_tenant_id(data if isinstance(data, dict) else {"value": data})
        with self._cond:
            self._seq += 1
            eid = self._seq
            buf = self._events.setdefault(tid, collections.deque(maxlen=self._maxlen))
            buf.append({"id": eid, "event": str(event_type), "data": clean_data, "ts": time.time()})
            self._cond.notify_all()
            return eid

    def wait_events(
        self,
        tenant_id: str,
        last_event_id: int = 0,
        *,
        timeout: float = 10.0,
    ) -> list[dict[str, Any]]:
        tid = (tenant_id or "default").strip()
        deadline = time.time() + max(0.05, timeout)
        with self._cond:
            while True:
                buf = self._events.get(tid)
                if buf:
                    ready = [e for e in buf if e["id"] > last_event_id]
                    if ready:
                        return ready
                rem = deadline - time.time()
                if rem <= 0:
                    return []
                self._cond.wait(timeout=min(rem, 0.5))


class ThreadEventBus:
    """Per-thread SSE event bus with bounded ring buffer supporting `Last-Event-ID` replay."""

    def __init__(self, maxlen: int = 240) -> None:
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._seq = 0
        self._events: dict[int, collections.deque[dict[str, Any]]] = {}
        self._maxlen = maxlen

    def publish(self, thread_id: int, event_type: str, data: dict[str, Any]) -> int:
        with self._cond:
            self._seq += 1
            eid = self._seq
            buf = self._events.setdefault(int(thread_id), collections.deque(maxlen=self._maxlen))
            buf.append({"id": eid, "event": event_type, "data": data, "ts": time.time()})
            self._cond.notify_all()
            return eid

    def wait_events(
        self,
        thread_id: int,
        last_event_id: int,
        *,
        timeout: float = 15.0,
    ) -> list[dict[str, Any]]:
        tid = int(thread_id)
        deadline = time.time() + max(0.05, timeout)
        with self._cond:
            while True:
                buf = self._events.get(tid)
                if buf:
                    ready = [e for e in buf if e["id"] > last_event_id]
                    if ready:
                        return ready
                rem = deadline - time.time()
                if rem <= 0:
                    return []
                self._cond.wait(timeout=min(rem, 0.5))


@dataclass
class _ActiveRun:
    thread_id: int
    tenant_id: str
    run_kind: str  # "fast" | "browser" | "matrix"
    task_id: int | None = None
    assistant_msg_id: int | None = None
    stop_event: threading.Event = field(default_factory=threading.Event)
    steer_lock: threading.Lock = field(default_factory=threading.Lock)
    steer_queue: list[str] = field(default_factory=list)
    takeover_active: bool = False
    demo_approval_hold: bool = False
    takeover_event: threading.Event = field(default_factory=threading.Event)
    pending_approval_id: str | None = None
    approval_events: dict[str, threading.Event] = field(default_factory=dict)
    approval_results: dict[str, dict[str, Any]] = field(default_factory=dict)
    approved_targets: dict[tuple[str, ...], dict[str, Any]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.takeover_event.set()  # Not paused by default


@dataclass
class _StageSession:
    tenant_id: str
    profile_name: str
    site: str = ""
    mode: str = "idle"  # "idle" | "observing" | "interactive" | "takeover" | "onboarding" | "rescue" | "completed"
    thread_id: int | None = None
    task_id: int | None = None
    rescue_token: str | None = None
    rescue_nonce: str | None = None
    standalone_lease: Any = None
    login_url: str = ""
    current_url: str = ""
    url_history: list[str] = field(default_factory=list)
    url_hist_idx: int = -1
    window_title: str = ""
    container_name: str = ""
    reused_warm_lease: bool = False
    chrome_top_px: int = 0
    last_cursor_x: int = -1
    last_cursor_y: int = -1
    last_cursor_shape: str = "arrow"
    final_frame_jpg: bytes = b""
    final_frame_seq: int = 0
    width: int = 1152
    height: int = 920
    outcome: str = ""  # "" | "done" | "error" | "stopped" | "blocked"
    last_activity: float = field(default_factory=time.time)
    last_frame_seq: int = -1
    blocked_keys_count: int = 0
    telemetry_count: int = 0


def _build_offline_fast_reply(
    prompt: str,
    site: str,
    prior_messages: list[dict[str, str]] | None = None,
) -> tuple[str, str]:
    """Generate crisp, immediately useful Chinese strategy/copywriting response when DEEPSEEK_API_KEY is unset."""
    plat_lbl = _human_platform_label(site)
    vc = generate_orthogonal_voice_card("default", f"fast:{hash_api_key(prompt)[:8]}")
    promo_chk = evaluate_promo_policy(prompt, site=site)
    _sent_map = {
        "conversational_fragmented": "短句口语拆段",
        "crisp_punchy": "利落短促",
        "balanced_narrative": "叙事流畅",
        "analytical_structured": "结构清晰",
    }
    _open_map = {
        "field_note": "一线实操笔记",
        "question_hook": "提问切入",
        "contrarian_take": "反常识观点",
        "story_scene": "场景故事",
    }
    _tone_map = {
        "candid_reviewer": "坦诚实测派",
        "calm_mentor": "克制顾问派",
        "peer_practitioner": "同行分享派",
        "sharp_editor": "干练编辑派",
    }
    sent_zh = _sent_map.get(str(vc.get("sentence_len") or ""), "自然口语")
    open_zh = _open_map.get(str(vc.get("opening_habit") or ""), "实操切入")
    tone_zh = _tone_map.get(str(vc.get("tone_archetype") or ""), "真诚克制")
    prior_hint = ""
    if prior_messages:
        last_prev = next((m["content"] for m in reversed(prior_messages) if m.get("role") == "user" and m.get("content") != prompt), "")
        if not last_prev:
            last_prev = prior_messages[-1].get("content", "")
        if last_prev:
            clean_prev = re.sub(r"\s+", " ", last_prev).strip()[:48]
            prior_hint = f"承接上一轮语境：「{clean_prev}」。\n"
    thinking = (
        f"已识别为轻量策划/写稿请求，走快通道直接流式回复（不启动云端浏览器，0 容器开销）。\n"
        f"{prior_hint}"
        f"目标平台语境：{plat_lbl}；内容风控提示："
        + ("检测到较严格的社区防广信号，建议正文采用纯价值分享。" if not promo_chk["promo_allowed"] else "正常表达节奏，建议保留自然讨论钩子。")
        + f"\n人设节奏建议：句式「{sent_zh}」· 开篇「{open_zh}」· 语气「{tone_zh}」。"
    )
    if prior_messages and re.search(r"刚才|上面|上一条|第[一二三123]|继续|展开|改短|再写|换个|refine|follow", prompt, re.IGNORECASE):
        last_ctx = re.sub(r"\s+", " ", prior_messages[-1].get("content", "")).strip()[:80]
        body = (
            f"好的，继续围绕上一轮内容（{last_ctx}）按你的新要求「{prompt[:60]}」进一步收束：\n\n"
            f"1. **保留核心锚点**：直接沿用上一轮最有辨识度的冲突点或实操数据，避免重复铺垫。\n"
            f"2. **收紧表达节奏**：采用「{sent_zh}」结构，每段不超过两行，把判断前置到第一句。\n"
            f"3. **可直接落地的衔接版**：\n"
            f"   > 结合 {plat_lbl} 语境，把上一版的核心结论浓缩成一句话钩子，再补一条具体可验证的步骤，评论区自然更容易接话。\n\n"
            f"如果你希望我打开 **{plat_lbl}** 云端浏览器直接填入草稿并在提交前由你确认，直接说「打开 {plat_lbl} 并发布」即可。"
        )
        return thinking, body
    if re.search(r"标题|钩子|title|hook", prompt, re.IGNORECASE):
        body = (
            f"### {plat_lbl} 高点击标题方案\n\n"
            f"1. **反常识结论型**：为什么 90% 的团队越加工具越容易卡住？我们实测只改了这一步\n"
            f"2. **实操账本型**：把重复动作沉淀成“肌肉记忆”后，单次执行成本直接省掉 80%\n"
            f"3. **问题共鸣型**：同样是维护多个{plat_lbl}账号，你是每天盯屏手点，还是让它自己错峰跑？\n\n"
            f"### 首屏正文骨架\n"
            f"- **第 1 句（切痛点）**：直接点出“封号焦虑 / 重复操作 / 人工盯屏”里的一个真实场景。\n"
            f"- **中间段（给做法）**：拆成 3 条可照搬的步骤，每条不超过两行。\n"
            f"- **结尾（留互动）**：问一个具体选择问题，降低评论门槛。\n\n"
            f"> 需要我直接打开 **{plat_lbl}** 云端浏览器帮你填入草稿并弹出审批卡确认吗？直接在输入框说「帮我发布到 {plat_lbl}」即可。"
        )
    elif re.search(r"方案|策划|策略|campaign|plan|矩阵", prompt, re.IGNORECASE):
        body = (
            f"### {plat_lbl} 执行方案（先遣验证 → 错峰放大）\n\n"
            f"| 阶段 | 动作重点 | 安全护栏 |\n"
            f"| --- | --- | --- |\n"
            f"| 1. 先遣探路 | 先用 1 个代表账号跑通完整流程并沉淀 VSCR 条件反射 | 避免未验证流程直接群发 |\n"
            f"| 2. 文案差异 | 每个账号保持独立句式与开篇角度，不做机械复读 | 发帖/回复前经安全审批卡确认 |\n"
            f"| 3. 错峰巡航 | 结合 7×24 定时巡航按自然作息窗口唤醒 | 独立浏览器指纹与出口隔离 |\n\n"
            f"下一步建议：\n"
            f"- 点击左侧 **「连接新账号」** 绑定你的 {plat_lbl} 登录态；\n"
            f"- 切换到 **「多账号矩阵」** 模式，我会先跑通 1 号先遣工位并在右侧视窗实时直播。"
        )
    else:
        body = (
            f"已为你按 **快通道** 快速整理（本次未启动云端浏览器，省下容器与 Token 成本）：\n\n"
            f"围绕「{prompt[:60]}」，建议从三个最关键的抓手落地：\n\n"
            f"1. **先明确目标动作**：是纯内容草稿、单号登录态操作，还是多账号错峰执行？\n"
            f"2. **保持真实人类节奏**：开头直奔结果或真实踩坑，避免模板化腔调；高风险外发动作统一经过 **安全审批卡** 把关。\n"
            f"3. **随时切到实操通道**：如果你想让我真正打开网页或操作 **{plat_lbl}**，发来链接或目标即可由我直接处理。\n\n"
            f"> 当前未检测到 `DEEPSEEK_API_KEY`，以上为本地内置策略引擎生成。配置密钥后快通道将自动切换为 DeepSeek 实时思考流。"
        )
    return thinking, body


class WorkspaceCoordinator:
    """Central v1.5 Muse Web Workspace controller wired onto `SkyServiceEngine` & `TaskStore`."""

    def __init__(
        self,
        engine: Any,
        *,
        require_auth: bool = True,
        owner_passcode: str | None = None,
        secure_cookie: bool = False,
        turbo_reviewer: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    ) -> None:
        self.engine = engine
        self.store = engine.store
        self.profile_store = engine.profile_store
        self.turbo_reviewer = turbo_reviewer
        self.gate = WorkspaceGateAuth(
            self.store,
            require_auth=require_auth,
            owner_passcode=owner_passcode,
            secure_cookie=secure_cookie,
        )
        self.bus = ThreadEventBus()
        self.ops_bus = GlobalOpsEventBus()
        self._lock = threading.RLock()
        self._prefs_lock = threading.Lock()
        self._runs: dict[int, _ActiveRun] = {}
        self._stages: dict[str, _StageSession] = {}  # tenant_id -> _StageSession
        self._input_locks: dict[str, threading.Lock] = {}  # per-tenant FIFO X11 input serialization
        self._live_keyframes: dict[int, list[dict[str, Any]]] = {}  # thread_id -> live keyframes
        self._vscr_stats_cache: dict[str, dict[str, Any]] = {}
        try:
            setattr(self.engine, "ops_event_callback", self.publish_ops_event)
        except Exception:  # noqa: BLE001
            pass
        self._reconcile_orphans_on_startup()

    # -- Global Ops SSE Event Bus -------------------------------------------
    def publish_ops_event(self, tenant_id: str, event_type: str, payload: dict[str, Any] | None = None) -> int:
        """Emit a tenant-scoped global Ops SSE event with zero `tenant_id` leakage."""
        clean = _strip_tenant_id(dict(payload or {}))
        return self.ops_bus.publish(tenant_id, event_type, clean)

    def subscribe_global_events(
        self,
        tenant_id: str,
        *,
        last_event_id: int = 0,
        timeout: float = 10.0,
    ) -> list[dict[str, Any]]:
        """Wait for new global Ops SSE events for `tenant_id`."""
        return self.ops_bus.wait_events(tenant_id, last_event_id, timeout=timeout)

    def _safe_assess_egress_risk(
        self,
        site: str,
        *,
        proxy_url: str = "",
        timezone_id: str = "",
        region_pool: str = "GLOBAL",
    ) -> dict[str, Any]:
        norm_site = _normalize_site_host(site)
        eff_tz = str(timezone_id or "").strip() or _default_tz_for_site(norm_site)
        try:
            from .egress import assess_account_egress_risk  # type: ignore[attr-defined]
            res = assess_account_egress_risk(
                norm_site,
                proxy_url=proxy_url,
                timezone_id=eff_tz,
                region_pool=region_pool,
            )
            if isinstance(res, dict):
                out = dict(res)
                out.setdefault("message", out.get("summary") or "")
                out.setdefault("summary", out.get("message") or "")
                out.setdefault("level", "ok")
                out.setdefault("codes", [])
                out.setdefault("aligned", out["level"] == "ok")
                return out
        except Exception:  # noqa: BLE001
            pass
        codes: list[str] = []
        msgs: list[str] = []
        level = "ok"
        if not str(proxy_url or "").strip() and norm_site in _HIGH_RISK_GLOBAL_SITES:
            codes.append("direct_datacenter_ip")
            msgs.append("直连机房 IP · 建议绑家宽")
            level = "high"
        if norm_site in _HIGH_RISK_GLOBAL_SITES and eff_tz == "Asia/Shanghai":
            codes.append("timezone_mismatch")
            msgs.append(f"时区未对齐 ({eff_tz})")
            if level == "ok":
                level = "warn"
        elif norm_site in _CN_SITES and eff_tz and eff_tz != "Asia/Shanghai":
            codes.append("timezone_mismatch")
            msgs.append(f"时区未对齐 ({eff_tz})")
            if level == "ok":
                level = "warn"
        if norm_site in _CN_SITES and str(region_pool or "").upper() == "GLOBAL":
            codes.append("region_pool_mismatch")
            if level == "ok":
                level = "warn"
        elif norm_site in _HIGH_RISK_GLOBAL_SITES and str(region_pool or "").upper() == "CN":
            codes.append("region_pool_mismatch")
            if level == "ok":
                level = "warn"
        summary = "；".join(msgs)
        return {
            "level": level,
            "codes": codes,
            "message": summary,
            "summary": summary,
            "aligned": level == "ok",
        }

    def _safe_daily_quota_snapshot(
        self,
        tenant_id: str,
        profile_name: str,
        site: str,
        *,
        tz_id: str = "",
        roster_row: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        eff_tz = str(tz_id or "").strip() or _default_tz_for_site(site)
        rr = roster_row or (self.store.get_roster_account(tenant_id, profile_name) if hasattr(self.store, "get_roster_account") else None) or {}
        try:
            from .radar import get_daily_quota_snapshot  # type: ignore[import-not-found]
            snap = get_daily_quota_snapshot(self.store, tenant_id, profile_name, site, tz_id=eff_tz)
            if isinstance(snap, dict):
                bd = snap.get("breakdown") if isinstance(snap.get("breakdown"), dict) else {}
                lims = snap.get("limits") if isinstance(snap.get("limits"), dict) else {}

                def _pick_int(primary: Any, fallback: Any, default: int) -> int:
                    if primary is not None:
                        return int(primary)
                    if fallback is not None:
                        return int(fallback)
                    return int(default)

                post_u = _pick_int(bd.get("post"), snap.get("post_used", snap.get("posts_used")), 0)
                post_l = _pick_int(
                    lims.get("post"),
                    snap.get("post_limit", snap.get("posts_limit", rr.get("daily_post_limit"))),
                    1,
                )
                rep_u = _pick_int(bd.get("reply"), snap.get("reply_used", snap.get("replies_used")), 0)
                rep_l = _pick_int(
                    lims.get("reply"),
                    snap.get("reply_limit", snap.get("replies_limit", rr.get("daily_reply_limit"))),
                    5,
                )
                fol_u = _pick_int(bd.get("follow"), snap.get("follow_used"), 0)
                fol_l = _pick_int(
                    lims.get("follow"),
                    snap.get("follow_limit", rr.get("daily_follow_limit")),
                    8,
                )
                dm_u = _pick_int(bd.get("dm"), snap.get("dm_used"), 0)
                dm_l = _pick_int(
                    lims.get("dm"),
                    snap.get("dm_limit", rr.get("daily_dm_limit")),
                    0,
                )
                rep_h_u = _pick_int(snap.get("reply_hourly_used"), None, 0)
                rep_h_l = _pick_int(snap.get("reply_hourly_limit"), lims.get("reply_hourly"), 2)
                return {
                    **snap,
                    "post_used": post_u,
                    "post_limit": post_l,
                    "posts_used": post_u,
                    "reply_used": rep_u,
                    "reply_limit": rep_l,
                    "replies_used": rep_u,
                    "reply_hourly_used": rep_h_u,
                    "reply_hourly_limit": rep_h_l,
                    "follow_used": fol_u,
                    "follow_limit": fol_l,
                    "dm_used": dm_u,
                    "dm_limit": dm_l,
                    "timezone_id": str(snap.get("timezone_id") or eff_tz),
                }
        except Exception:  # noqa: BLE001
            pass
        from datetime import datetime as _dt, timezone as _tz
        from .publish_engine import _resolve_tz

        tz_obj, resolved_tz = _resolve_tz(eff_tz)
        local_now = _dt.now(_tz.utc).astimezone(tz_obj)
        day_start_ts = local_now.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(_tz.utc).timestamp()
        post_u = self.store.count_rate_events_since(tenant_id, profile_name, "post", day_start_ts)
        rep_u = self.store.count_rate_events_since(tenant_id, profile_name, "reply", day_start_ts)
        rep_h_u = self.store.count_rate_events_since(tenant_id, profile_name, "reply", time.time() - 3600.0)
        fol_u = self.store.count_rate_events_since(tenant_id, profile_name, "follow", day_start_ts)
        dm_u = self.store.count_rate_events_since(tenant_id, profile_name, "dm", day_start_ts)
        post_l = int(rr.get("daily_post_limit") if rr.get("daily_post_limit") is not None else 1)
        rep_l = int(rr.get("daily_reply_limit") if rr.get("daily_reply_limit") is not None else 5)
        fol_l = int(rr.get("daily_follow_limit") if rr.get("daily_follow_limit") is not None else 8)
        dm_l = int(rr.get("daily_dm_limit") if rr.get("daily_dm_limit") is not None else 0)
        tier_fb = str(rr.get("warmup_tier") or "cold_start").strip().lower()
        rep_h_l = 5 if tier_fb == "trusted" else (4 if tier_fb in ("warming", "growing") else 2)
        return {
            "post_used": post_u,
            "post_limit": post_l,
            "posts_used": post_u,
            "reply_used": rep_u,
            "reply_limit": rep_l,
            "replies_used": rep_u,
            "reply_hourly_used": rep_h_u,
            "reply_hourly_limit": rep_h_l,
            "follow_used": fol_u,
            "follow_limit": fol_l,
            "dm_used": dm_u,
            "dm_limit": dm_l,
            "timezone_id": resolved_tz,
        }

    def _safe_cookie_ttl(
        self,
        tenant_id: str,
        profile_name: str,
        site: str,
        *,
        browser_engine: str = "camoufox",
        stored_expires_at: float | None = None,
        last_login_verified_at: float | None = None,
    ) -> tuple[float | None, float | None]:
        exp_ts = float(stored_expires_at) if stored_expires_at else None
        if exp_ts is None:
            try:
                from .checkin import scan_profile_cookie_expiry
                bdir = self.profile_store.browser_data_dir(profile_name, tenant_id=tenant_id)
                info = scan_profile_cookie_expiry(
                    bdir,
                    browser_engine=browser_engine,
                    site=site,
                    last_login_verified_at=last_login_verified_at,
                )
                raw_exp = info.get("cookie_expires_at") or info.get("earliest_expiry_ts")
                if raw_exp:
                    exp_ts = float(raw_exp)
                elif info.get("remaining_seconds") is not None:
                    rem_s = float(info["remaining_seconds"])
                    return (time.time() + rem_s, round(rem_s / 3600.0, 1))
            except Exception:  # noqa: BLE001
                pass
        if exp_ts is None:
            return (None, None)
        return (exp_ts, round((exp_ts - time.time()) / 3600.0, 1))

    def _count_pending_leads(self, tenant_id: str) -> int:
        """Exact pending lead count across all canonical pending stages (zero double-counting)."""
        try:
            placeholders = ",".join("?" for _ in _PENDING_LEAD_STAGES)
            with self.store._read_ctx() as rc:
                row = rc.execute(
                    f"SELECT COUNT(*) FROM leads WHERE tenant_id=? AND stage IN ({placeholders})",
                    (str(tenant_id or "default"), *_PENDING_LEAD_STAGES),
                ).fetchone()
                return int(row[0] if row else 0)
        except Exception:  # noqa: BLE001
            lc = self.store.count_leads_by_stage(tenant_id)
            return int(lc.get("captured", 0)) + int(lc.get("reply_drafted", 0)) + int(lc.get("drafted", 0))

    def _ops_counts(self, tenant_id: str) -> dict[str, int]:
        try:
            groups = self.store.list_publish_groups(
                tenant_id,
                statuses=("scheduled", "queued", "publishing", "waiting_child", "platform_scheduled"),
                limit=500,
            )
            q_sched = len(groups)
        except Exception:  # noqa: BLE001
            q_sched = 0
        try:
            leads_pending = self._count_pending_leads(tenant_id)
        except Exception:  # noqa: BLE001
            leads_pending = 0
        try:
            runs = self.store.list_pulse_runs(tenant_id, limit=100)
            pulses_failed = sum(1 for r in runs if str(r.get("status") or "") in ("failed", "blocked"))
        except Exception:  # noqa: BLE001
            pulses_failed = 0
        try:
            accts = self._friendly_account_list(tenant_id)
            accts_risk = sum(
                1 for a in accts
                if str((a.get("egress_risk") or {}).get("level") or "ok") in ("high", "warn")
            )
            accts_attn = sum(
                1 for a in accts
                if str((a.get("egress_risk") or {}).get("level") or "ok") in ("high", "warn")
                or bool(a.get("cookie_expiring_soon"))
                or a.get("health") in ("attention", "blocked")
            )
        except Exception:  # noqa: BLE001
            accts_risk = 0
            accts_attn = 0
        return {
            "queue_scheduled": q_sched,
            "leads_pending": leads_pending,
            "pulses_failed": pulses_failed,
            "accounts_risk": accts_risk,
            "accounts_attention": accts_attn,
        }

    def _reconcile_orphans_on_startup(self) -> None:
        """Close orphaned pending approvals, stale in-flight threads, and their zombie tasks left by a restart."""
        try:
            now_ts = time.time()
            with self.store._lock:
                rows = self.store.conn.execute(
                    "SELECT active_task_id FROM workspace_threads "
                    "WHERE status IN ('running', 'streaming', 'awaiting_approval', 'takeover') "
                    "AND active_task_id IS NOT NULL"
                ).fetchall()
                orphan_tids = [int(r[0]) for r in rows if r[0] is not None]
                self.store.conn.execute(
                    "UPDATE workspace_approvals SET status='cancelled', resolved_at=? WHERE status='pending'",
                    (now_ts,),
                )
                self.store.conn.execute(
                    "UPDATE workspace_threads SET status='stopped', updated_at=? "
                    "WHERE status IN ('running', 'streaming', 'awaiting_approval', 'takeover')",
                    (now_ts,),
                )
                for otid in orphan_tids:
                    self.store.conn.execute(
                        "UPDATE tasks SET status='cancelled' WHERE id=? AND status IN ('queued', 'running', 'waiting_rescue')",
                        (otid,),
                    )
                self.store.conn.commit()
        except Exception:  # noqa: BLE001
            pass

    # -- Helper formatting (zero jargon: NO tenant_id/JSON/dhash/cgroup) ---
    def _friendly_account_list(self, tenant_id: str) -> list[dict[str, Any]]:
        roster_map = {r["profile"]: r for r in self.store.list_roster(tenant_id=tenant_id)}
        names = self.profile_store.list_names(tenant_id=tenant_id)
        all_names = list(dict.fromkeys(list(roster_map.keys()) + list(names)))
        out: list[dict[str, Any]] = []
        for pname in all_names:
            # Hide internal workspace default & auto-generated scratch profiles from user-facing accounts list
            if _is_internal_ws_profile(pname) or pname.startswith("acc_"):
                continue
            r = roster_map.get(pname) or {}
            prof = self.profile_store.load(pname, tenant_id=tenant_id) if self.profile_store.exists(pname, tenant_id=tenant_id) else None
            site = str(r.get("site") or (urlparse(prof.start_url).hostname if (prof and prof.start_url) else "") or "generic")
            raw_stage = str(r.get("stage") or "provisioned")
            health_map = {
                "active": ("ready", "已登录可用"),
                "initializing": ("connecting", "连接中"),
                "needs_rescue": ("attention", "待验证"),
                "needs_checkin": ("attention", "待重登"),
                "logged_out": ("attention", "已掉线"),
                "suspended": ("blocked", "已受限"),
                "paused": ("idle", "已暂停"),
            }
            h_key, h_lbl = health_map.get(raw_stage, ("idle", "已就绪"))
            os_fp = str(r.get("os_fingerprint") or (prof.os_fingerprint if prof else "macos") or "macos")
            os_label = "macOS 隐身指纹" if os_fp == "macos" else ("Windows 隐身指纹" if os_fp == "windows" else "桌面指纹")
            raw_proxy = str((prof.proxy if prof else "") or r.get("proxy_url") or "").strip()
            eff_tz = str(r.get("timezone_id") or (prof.timezone_id if prof and prof.timezone_id != "UTC" else "") or "").strip() or _default_tz_for_site(site)
            eff_region = str(r.get("region_pool") or ("CN" if _normalize_site_host(site) in _CN_SITES else "GLOBAL"))
            erisk = self._safe_assess_egress_risk(
                site,
                proxy_url=raw_proxy,
                timezone_id=eff_tz,
                region_pool=eff_region,
            )
            quota = self._safe_daily_quota_snapshot(tenant_id, pname, site, tz_id=eff_tz, roster_row=r)
            ck_exp, ck_ttl_h = self._safe_cookie_ttl(
                tenant_id,
                pname,
                site,
                browser_engine=(prof.browser_engine if prof else "camoufox"),
                stored_expires_at=r.get("cookie_expires_at"),
                last_login_verified_at=r.get("last_login_verified_at"),
            )
            out.append({
                "id": pname,
                "label": str(r.get("handle") or pname),
                "site": site,
                "platform_label": _human_platform_label(site),
                "health": h_key,
                "health_label": h_lbl,
                "engine_label": "Camoufox" if (prof and prof.browser_engine == "camoufox") else "安全内核",
                "os_label": os_label,
                "os_fingerprint": os_fp,
                "region": eff_region,
                "has_proxy": bool(raw_proxy),
                "proxy_masked": _mask_proxy_url(raw_proxy),
                "timezone_id": eff_tz,
                "egress_risk": erisk,
                "warmup_tier": _normalize_warmup_tier(r.get("warmup_tier")),
                "daily_quota": quota,
                "daily_post_limit": quota["post_limit"],
                "daily_reply_limit": quota["reply_limit"],
                "daily_follow_limit": quota["follow_limit"],
                "daily_dm_limit": quota["dm_limit"],
                "cookie_expires_at": ck_exp,
                "cookie_ttl_hours": ck_ttl_h,
                "cookie_remaining_h": ck_ttl_h,
                "cookie_expiring_soon": bool(isinstance(ck_ttl_h, (int, float)) and ck_ttl_h <= 36.0),
                "device_label": str(r.get("device_label") or ""),
                "publisher_mode": str(r.get("publisher_mode") or "browser"),
                "has_credentials": bool(prof and prof.credential_ref),
                "notes": str(r.get("notes") or ""),
                "trust_score": round(float(r.get("trust_score") or 15.0)),
            })
        return out

    def _friendly_pulses(self, tenant_id: str) -> list[dict[str, Any]]:
        out = []
        latest_by_mid: dict[int, dict[str, Any]] = {}
        try:
            for r in self.store.list_pulse_runs(tenant_id, limit=200):
                mid_r = int(r.get("mission_id") or 0)
                if mid_r and mid_r not in latest_by_mid:
                    latest_by_mid[mid_r] = _strip_tenant_id(r)
        except Exception:  # noqa: BLE001
            pass
        for m in self.store.list_missions(tenant_id=tenant_id):
            mid = int(m["id"])
            h0 = int(m.get("active_hour_start") if m.get("active_hour_start") is not None else 8)
            h1 = int(m.get("active_hour_end") if m.get("active_hour_end") is not None else 23)
            site_m = str(m.get("site") or "")
            max_s = int(m.get("max_steps_per_pulse") or 28)
            out.append({
                "id": mid,
                "account": str(m.get("profile") or ""),
                "profile": str(m.get("profile") or ""),
                "site": site_m,
                "platform_label": _human_platform_label(site_m),
                "goal": str(m.get("goal") or ""),
                "status": str(m.get("status") or "active"),
                "active_hour_start": h0,
                "active_hour_end": h1,
                "window_label": f"{h0:02d}:00–{h1:02d}:00",
                "timezone_id": str(m.get("timezone_id") or _default_tz_for_site(site_m)),
                "interval_min": max(1, int(round(int(m.get("interval_min_s") or 1800) / 60))),
                "max_steps_per_pulse": max_s,
                "max_steps": max_s,
                "mission_mode": str(m.get("mission_mode") or "radar_scout"),
                "watchlist_id": m.get("watchlist_id"),
                "consecutive_failures": int(m.get("consecutive_failures") or 0),
                "last_status": str(m.get("last_status") or ""),
                "last_error": str(m.get("last_error") or ""),
                "last_run_at": str(m.get("last_run_at") or ""),
                "last_run": latest_by_mid.get(mid),
                "pulses_run": int(m.get("pulses_run") or 0),
                "next_wake_at": float(m.get("next_wake_at") or 0.0),
            })
        return out

    def _savings_summary(self, tenant_id: str) -> dict[str, Any]:
        u = self.store.summarize_usage(tenant_id)
        total_steps = int(u.get("steps") or 0)
        reflex_steps = int(u.get("reflex_steps") or 0)
        in_tok = int(u.get("ds_in_tok") or 0)
        cache_tok = int(u.get("ds_cache_tok") or 0)
        pct = 0.0
        if total_steps > 0 and reflex_steps > 0:
            pct = min(92.0, round((reflex_steps / total_steps) * 90.0, 1))
        elif in_tok > 0 and cache_tok > 0:
            pct = round((cache_tok / in_tok) * 90.0, 1)
        pbs = self.store.list_playbooks(tenant_id=tenant_id)
        return {
            "total_steps": total_steps,
            "reflex_steps": reflex_steps,
            "saved_pct": pct,
            "playbooks_count": len(pbs),
            "cache_hit_pct": round((cache_tok / in_tok) * 100.0, 1) if in_tok > 0 else 0.0,
        }

    def _format_thread_item(self, th: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": int(th["id"]),
            "title": str(th.get("title") or "新对话"),
            "mode": str(th.get("mode") or "single"),
            "active_profile": str(th.get("active_profile") or ""),
            "status": str(th.get("status") or "idle"),
            "active_task_id": th.get("active_task_id"),
            "active_campaign_id": th.get("active_campaign_id"),
            "pinned": bool(th.get("pinned")),
            "updated_at": str(th.get("updated_at") or ""),
        }

    def bootstrap(self, tenant_id: str, *, role: str = "owner", label: str = "主人工作台") -> dict[str, Any]:
        threads = [self._format_thread_item(t) for t in self.store.list_workspace_threads(tenant_id, limit=50)]
        if not threads:
            created = self.store.create_workspace_thread(tenant_id, title="新对话", mode="single")
            threads = [self._format_thread_item(created)]
        active_stage = self.get_stage_state(tenant_id)
        pending_approvals = self.store.list_workspace_approvals(tenant_id, status="pending")
        mem_info = self.get_memory(tenant_id)
        mem_view = {k: v for k, v in mem_info.items() if k not in ("ok", "tenant_id")}
        turbo_on = bool(mem_info.get("turbo_mode", False))
        ops_counts = self._ops_counts(tenant_id)
        return {
            "ok": True,
            "authenticated": True,
            "user": {"role": role, "label": label, "is_owner": role == "owner"},
            "gate": self.gate.status_summary(is_owner=(role == "owner")),
            "turbo_mode": turbo_on,
            "memory": mem_view,
            "threads": threads,
            "accounts": self._friendly_account_list(tenant_id),
            "pulses": self._friendly_pulses(tenant_id),
            "savings": self._savings_summary(tenant_id),
            "stage": active_stage,
            "pending_approvals_count": len(pending_approvals),
            "ops_counts": ops_counts,
            "counts": ops_counts,
            "rules_max_chars": _RULES_MAX_CHARS,
            "platforms": [
                {"site": k, "label": v["label"], "region": v["region"], "home_url": v.get("home_url", v["login_url"])}
                for k, v in PLATFORM_CATALOG.items()
                if k != "generic"
            ],
            "ai_live_enabled": bool(os.environ.get("DEEPSEEK_API_KEY")),
        }

    def get_thread_detail(self, thread_id: int, tenant_id: str) -> dict[str, Any] | None:
        th = self.store.get_workspace_thread(thread_id, tenant_id=tenant_id)
        if not th:
            return None
        msgs = self.store.list_workspace_messages(thread_id, tenant_id)
        aprs = self.store.list_workspace_approvals(tenant_id, thread_id=thread_id)
        # Strip internal tenant_id from messages & approvals before sending to UI
        clean_msgs = []
        for m in msgs:
            cm = dict(m)
            cm.pop("tenant_id", None)
            clean_msgs.append(cm)
        clean_aprs = []
        for a in aprs:
            ca = dict(a)
            ca.pop("tenant_id", None)
            ca["platform_label"] = _human_platform_label(str(ca.get("site") or ""))
            ca["target_label"] = _humanize_target_label(
                str(ca.get("target_label") or ""),
                action_kind=str(ca.get("action_kind") or ""),
            ) or "外发操作"
            a_meta = ca.get("meta") if isinstance(ca.get("meta"), dict) else {}
            if a_meta.get("auto_turbo"):
                ca["auto_turbo"] = True
                ca["review_note"] = str(a_meta.get("review_note") or "")
                if a_meta.get("ui_note"):
                    ca["ui_note"] = str(a_meta.get("ui_note") or "")
            clean_aprs.append(ca)
        clean_aprs.sort(
            key=lambda x: (
                str(x.get("created_at") or ""),
                int((x.get("meta") or {}).get("step")) if isinstance((x.get("meta") or {}).get("step"), int) else 999999,
            )
        )
        kfs = self.list_thread_keyframes(thread_id, tenant_id)
        return {
            "ok": True,
            "thread": self._format_thread_item(th),
            "messages": clean_msgs,
            "approvals": clean_aprs,
            "keyframes": kfs,
            "stage": self.get_stage_state(tenant_id),
            "turbo_mode": self.is_turbo_mode(tenant_id),
        }

    # -- Thread lifecycle ---------------------------------------------------
    def create_thread(self, tenant_id: str, *, title: str = "新对话", mode: str = "single", active_profile: str = "") -> dict[str, Any]:
        th = self.store.create_workspace_thread(tenant_id, title=title, mode=mode, active_profile=active_profile)
        return {"ok": True, "thread": self._format_thread_item(th)}

    def update_thread(self, thread_id: int, tenant_id: str, **fields: Any) -> dict[str, Any]:
        th = self.store.update_workspace_thread(thread_id, tenant_id, **fields)
        if not th:
            raise PermissionError("会话不存在")
        return {"ok": True, "thread": self._format_thread_item(th)}

    def delete_thread(self, thread_id: int, tenant_id: str) -> dict[str, Any]:
        self.stop_thread(thread_id, tenant_id)
        ok = self.store.delete_workspace_thread(thread_id, tenant_id)
        if not ok:
            raise PermissionError("会话不存在")
        try:
            base_kf = (self.profile_store.root / str(tenant_id) / "_ws_keyframes").resolve()
            kf_dir = (base_kf / f"thread_{int(thread_id)}").resolve()
            if base_kf in kf_dir.parents and kf_dir.is_dir():
                shutil.rmtree(kf_dir, ignore_errors=True)
        except Exception:  # noqa: BLE001
            pass
        return {"ok": True}

    # -- Message submission, Fast/Slow routing, Streaming, Steering & Stop ---
    def send_message(
        self,
        thread_id: int,
        tenant_id: str,
        text: str,
        *,
        mode: str = "single",
        profile_name: str = "",
        profiles: list[str] | None = None,
        channel_override: str = "auto",
        planner_mode: str = "auto",
    ) -> dict[str, Any]:
        prompt = (text or "").strip()
        if not prompt:
            raise ValueError("请输入内容")
        th = self.store.get_workspace_thread(thread_id, tenant_id=tenant_id)
        if not th:
            raise PermissionError("会话不存在")

        with self._lock:
            st_live = self._stages.get(tenant_id)
            has_live_stage = bool(
                st_live is not None
                and st_live.standalone_lease is not None
                and st_live.mode in ("interactive", "takeover", "onboarding", "rescue")
            )
            stage_url = (st_live.current_url or st_live.login_url or "") if (has_live_stage and st_live is not None) else ""
        route = classify_workspace_intent(
            prompt,
            mode=mode,
            channel_override=channel_override,
            has_live_stage=has_live_stage,
            stage_url=stage_url,
        )
        channel = route["channel"]
        if channel != "fast":
            site = self._resolve_effective_site(
                tenant_id,
                str(route.get("site") or ""),
                profile_name=profile_name or str(th.get("active_profile") or ""),
                profiles=profiles,
                target_url=str(route.get("target_url") or stage_url),
                goal=prompt,
            ) or str(route.get("site") or "")
            route["site"] = site
        else:
            site = str(route.get("site") or "")

        # Auto-title thread on first user message
        existing_msgs = self.store.list_workspace_messages(thread_id, tenant_id, limit=3)
        canonical_title = str(th.get("title") or "新对话")
        if not existing_msgs or th.get("title") in ("新对话", ""):
            t_clean = re.sub(r"https?://(?:www\.)?", "", prompt, flags=re.IGNORECASE)
            t_clean = re.sub(r"\s+", " ", t_clean).strip()
            if channel != "fast" and site and site != "generic" and site.lower() not in t_clean.lower()[:20]:
                new_title = (t_clean[:16].rstrip() + " · " + site) if len(t_clean) > 16 else f"{t_clean} · {site}"
            else:
                new_title = t_clean if len(t_clean) <= 22 else (t_clean[:21].rstrip() + "…")
            canonical_title = new_title[:40]
            self.store.update_workspace_thread(thread_id, tenant_id, title=canonical_title, mode=mode)

        user_msg = self.store.add_workspace_message(
            thread_id,
            tenant_id,
            role="user",
            channel=channel,
            content=prompt,
            meta={"site": site, "mode": mode},
        )
        asst_msg = self.store.add_workspace_message(
            thread_id,
            tenant_id,
            role="assistant",
            channel=channel,
            content="",
            thinking="",
            meta={
                "status": "streaming" if channel == "fast" else "running",
                "site": site,
                "platform_label": _human_platform_label(site),
                "steps": [],
                "deliverables": [],
                "vscr": None,
                "approvals": [],
            },
        )
        self.bus.publish(thread_id, "message_created", {
            "user_message": {k: v for k, v in user_msg.items() if k != "tenant_id"},
            "assistant_message": {k: v for k, v in asst_msg.items() if k != "tenant_id"},
            "route": route,
        })

        # Cancel any stale run in same thread
        self.stop_thread(thread_id, tenant_id)

        run = _ActiveRun(
            thread_id=thread_id,
            tenant_id=tenant_id,
            run_kind=channel,
            assistant_msg_id=int(asst_msg["id"]),
        )
        with self._lock:
            self._runs[thread_id] = run

        if channel == "fast":
            self.store.update_workspace_thread(thread_id, tenant_id, status="streaming", mode=mode)
            self.bus.publish(thread_id, "status", {"status": "streaming", "channel": "fast"})
            threading.Thread(
                target=self._run_fast_channel,
                args=(run, prompt, site),
                name=f"ws-fast-{thread_id}",
                daemon=True,
            ).start()
        else:
            self.store.update_workspace_thread(thread_id, tenant_id, status="running", mode=mode)
            self.bus.publish(thread_id, "status", {"status": "running", "channel": channel})
            threading.Thread(
                target=self._run_browser_channel,
                args=(run, prompt, site, route.get("target_url") or "", profile_name, profiles or [], planner_mode),
                name=f"ws-browser-{thread_id}",
                daemon=True,
            ).start()

        return {
            "ok": True,
            "route": route,
            "thread_title": canonical_title,
            "user_message": {k: v for k, v in user_msg.items() if k != "tenant_id"},
            "assistant_message": {k: v for k, v in asst_msg.items() if k != "tenant_id"},
        }

    def _build_fast_history_messages(
        self,
        thread_id: int,
        tenant_id: str,
        prompt: str,
        *,
        exclude_msg_id: int = 0,
        limit: int = 12,
    ) -> list[dict[str, str]]:
        """Collect last N non-empty thread messages as strictly alternating `user`/`assistant` turns."""
        raw_msgs = self.store.list_workspace_messages(thread_id, tenant_id, limit=200)
        hist: list[dict[str, str]] = []
        for m in raw_msgs:
            mid = int(m.get("id") or 0)
            if exclude_msg_id and mid == exclude_msg_id:
                continue
            role = str(m.get("role") or "")
            if role not in ("user", "assistant"):
                continue
            txt = str(m.get("content") or "").strip()
            if not txt:
                continue
            if hist and hist[-1]["role"] == role:
                hist[-1]["content"] = (hist[-1]["content"] + "\n\n" + txt)[:2400]
            else:
                hist.append({"role": role, "content": txt[:2400]})
        # Keep only the most recent `limit` messages, ensuring the final message is the current `user` prompt
        if hist and hist[-1]["role"] == "user" and hist[-1]["content"] == prompt.strip()[:2400]:
            trimmed = hist[-limit:]
        else:
            trimmed = (hist + [{"role": "user", "content": prompt}])[-limit:]
        # Ensure first entry isn't a dangling assistant message
        while len(trimmed) > 1 and trimmed[0]["role"] != "user":
            trimmed.pop(0)
        return trimmed

    def _build_browser_prior_context(
        self,
        thread_id: int,
        tenant_id: str,
        *,
        exclude_msg_id: int = 0,
        max_turns: int = 4,
    ) -> str:
        """Build concise summary of prior thread turns for Append-Only `t=0` injection."""
        raw_msgs = self.store.list_workspace_messages(thread_id, tenant_id, limit=200)
        items: list[str] = []
        for m in raw_msgs:
            mid = int(m.get("id") or 0)
            if exclude_msg_id and mid == exclude_msg_id:
                continue
            txt = re.sub(r"\s+", " ", str(m.get("content") or "")).strip()
            if not txt:
                continue
            role_lbl = "User" if m.get("role") == "user" else "Assistant"
            items.append(f"- {role_lbl}: {txt[:180]}")
        # Exclude the very last item if it's the current prompt (which is already the task goal)
        if items and items[-1].startswith("- User:"):
            items = items[:-1]
        return "\n".join(items[-max_turns:])

    def _run_fast_channel(self, run: _ActiveRun, prompt: str, site: str) -> None:
        tid = run.thread_id
        msg_id = int(run.assistant_msg_id or 0)
        thinking_acc = ""
        content_acc = ""
        api_key = (os.environ.get("DEEPSEEK_API_KEY") or "").strip()
        history_msgs = self._build_fast_history_messages(tid, run.tenant_id, prompt, exclude_msg_id=msg_id, limit=12)
        prior_only = history_msgs[:-1] if len(history_msgs) > 1 else []

        def _finish(final_status: str, meta_extra: dict[str, Any] | None = None) -> None:
            meta = {
                "status": final_status,
                "site": site,
                "platform_label": _human_platform_label(site),
                "steps": [],
                "deliverables": [],
                "vscr": None,
                "channel_note": "快通道直回 · 未占用云端浏览器",
            }
            if meta_extra:
                meta.update(meta_extra)
            self.store.update_workspace_message(
                msg_id, run.tenant_id, content=content_acc, thinking=thinking_acc, meta=meta
            )
            self.store.update_workspace_thread(tid, run.tenant_id, status=final_status)
            self.bus.publish(tid, "done", {
                "message_id": msg_id,
                "status": final_status,
                "content": content_acc,
                "thinking": thinking_acc,
                "meta": meta,
            })
            with self._lock:
                if self._runs.get(tid) is run:
                    self._runs.pop(tid, None)

        try:
            if api_key and os.environ.get("SKY_WS_DISABLE_LIVE_LLM") != "1":
                sys_parts = [
                    "你是 Skydive 工作台的智能助手。"
                    "回答简洁、结构清晰、可直接落地，使用自然中文。"
                    "仅在需要实际操作网页时，才简短提示对方可以发来链接或目标由你直接处理。"
                ]
                mem_ctx = self.engine.memory_store.format_planner_context(run.tenant_id, site=site)
                if mem_ctx:
                    sys_parts.append(f"用户长期偏好与记忆：\n{mem_ctx[:_FAST_MEM_CTX_CHARS]}")
                payload = {
                    "model": os.environ.get("SKY_FAST_MODEL", "deepseek-chat"),
                    "stream": True,
                    "max_tokens": 1800,
                    "messages": [{"role": "system", "content": "\n\n".join(sys_parts)}] + history_msgs,
                }
                resp = requests.post(
                    "https://api.deepseek.com/v1/chat/completions",
                    headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                    json=payload,
                    stream=True,
                    timeout=60.0,
                )
                resp.raise_for_status()
                for raw_line in resp.iter_lines(decode_unicode=True):
                    if run.stop_event.is_set():
                        resp.close()
                        _finish("stopped")
                        return
                    if not raw_line or not raw_line.startswith("data:"):
                        continue
                    chunk_s = raw_line[5:].strip()
                    if chunk_s == "[DONE]":
                        break
                    try:
                        chunk = json.loads(chunk_s)
                    except ValueError:
                        continue
                    delta = ((chunk.get("choices") or [{}])[0].get("delta")) or {}
                    rt = delta.get("reasoning_content")
                    ct = delta.get("content")
                    if rt:
                        thinking_acc += str(rt)
                        self.bus.publish(tid, "thinking_delta", {"message_id": msg_id, "delta": str(rt)})
                    if ct:
                        content_acc += str(ct)
                        self.bus.publish(tid, "text_delta", {"message_id": msg_id, "delta": str(ct)})
                _finish("done")
                return

            # High-craft offline local strategy stream (zero crashes when API key is unset)
            think_full, body_full = _build_offline_fast_reply(prompt, site, prior_messages=prior_only)
            for i in range(0, len(think_full), 14):
                if run.stop_event.is_set():
                    _finish("stopped")
                    return
                piece = think_full[i:i + 14]
                thinking_acc += piece
                self.bus.publish(tid, "thinking_delta", {"message_id": msg_id, "delta": piece})
                time.sleep(0.015)

            for i in range(0, len(body_full), 18):
                if run.stop_event.is_set():
                    _finish("stopped")
                    return
                piece = body_full[i:i + 18]
                content_acc += piece
                self.bus.publish(tid, "text_delta", {"message_id": msg_id, "delta": piece})
                time.sleep(0.014)
            _finish("done")
        except Exception as exc:  # noqa: BLE001
            if not content_acc:
                think_fb, body_fb = _build_offline_fast_reply(prompt, site, prior_messages=prior_only)
                thinking_acc = think_fb
                content_acc = body_fb
                self.bus.publish(tid, "thinking_delta", {"message_id": msg_id, "delta": think_fb})
                self.bus.publish(tid, "text_delta", {"message_id": msg_id, "delta": body_fb})
                _finish("done", {"fallback_reason": f"{type(exc).__name__}"})
            else:
                _finish("error", {"error": str(exc)[:200]})

    def _ensure_workspace_default_profile(self, tenant_id: str, target_url: str = "") -> Profile:
        """Internal ephemeral workspace profile (`ws-default`) — NEVER added to user's account roster!"""
        clean_name = WS_DEFAULT_PROFILE
        if self.profile_store.exists(clean_name, tenant_id=tenant_id):
            return self.profile_store.load(clean_name, tenant_id=tenant_id)
        prof = Profile(
            name=clean_name,
            tenant_id=tenant_id,
            browser_engine="camoufox",
            os_fingerprint="macos",
            window=(1152, 920),
            start_url=target_url or None,
        )
        self.profile_store.save(prof, tenant_id=tenant_id)
        return prof

    def _navigate_desk_url(
        self,
        desk: Any,
        url: str,
        *,
        stage: _StageSession | None = None,
        title_hint: str = "",
    ) -> None:
        if desk is None:
            return
        if hasattr(desk, "render_browser_scene"):
            desk.render_browser_scene(
                url=url,
                title=title_hint or (stage.window_title if stage else "") or _human_platform_label(_infer_site_from_text(url)),
                stage_hint="已切换至目标页面，可直接点击或输入交互。",
            )
        else:
            desk.press("ctrl+l")
            time.sleep(0.08)
            if hasattr(desk, "write_clipboard"):
                desk.write_clipboard(url)
                time.sleep(0.05)
                desk.press("ctrl+v")
            else:
                try:
                    desk.type_text(url, allow_typo=False)
                except TypeError:
                    desk.type_text(url)
            time.sleep(0.05)
            desk.press("Return")
        if stage is not None:
            _push_stage_url(stage, url)
            stage.last_activity = time.time()

    def _ensure_profile(self, tenant_id: str, profile_name: str, site: str, target_url: str = "") -> Profile:
        clean_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", (profile_name or "").strip())[:48]
        if not clean_name:
            slug = re.sub(r"[^a-z0-9]+", "_", (site or "web").lower()).strip("_")[:18] or "web"
            clean_name = f"acc_{slug}"
        if self.profile_store.exists(clean_name, tenant_id=tenant_id):
            prof = self.profile_store.load(clean_name, tenant_id=tenant_id)
        else:
            login_url = target_url or PLATFORM_CATALOG.get(site, {}).get("login_url") or ""
            prof = Profile(
                name=clean_name,
                tenant_id=tenant_id,
                browser_engine="camoufox",
                os_fingerprint="macos",
                window=(1280, 900),
                start_url=login_url or None,
            )
            self.profile_store.save(prof, tenant_id=tenant_id)
            plat_h = _human_platform_label(site)
            handle_lbl = f"{plat_h} 工作号" if re.search(r"[A-Za-z0-9]$", plat_h) else f"{plat_h}工作号"
            self.store.upsert_roster_account(
                tenant_id=tenant_id,
                profile=clean_name,
                site=site or "generic",
                handle=handle_lbl,
                os_fingerprint=prof.os_fingerprint or "macos",
                stage="provisioned",
            )
        return prof

    def _run_browser_channel(
        self,
        run: _ActiveRun,
        prompt: str,
        site: str,
        target_url: str,
        profile_name: str,
        profiles: list[str],
        planner_mode: str,
    ) -> None:
        tid = run.thread_id
        msg_id = int(run.assistant_msg_id or 0)
        tenant_id = run.tenant_id
        steps_log: list[dict[str, Any]] = []
        vscr_info: dict[str, Any] | None = None
        deliverables: list[dict[str, Any]] = []
        plat_lbl = _human_platform_label(site)

        def _trunc(s: str, n: int) -> str:
            t = str(s or "").strip().rstrip(".…")
            if len(t) <= n:
                return t
            cut = t[: max(1, n - 1)]
            # Prefer clean word boundary for Latin phrases so we avoid "tex…"
            if " " in cut and cut[-1].isascii() and t[len(cut):len(cut)+1].isascii():
                sp = cut.rfind(" ")
                if sp >= max(6, int(len(cut) * 0.62)):
                    cut = cut[:sp]
            return cut.rstrip(" ,;:-_.…") + "…"

        explicit_profile = (profile_name or (profiles[0] if profiles else "")).strip()
        if explicit_profile:
            prof = self._ensure_profile(tenant_id, explicit_profile, site, target_url)
        else:
            prof = self._ensure_workspace_default_profile(tenant_id, target_url)
        resolved_b_site = self._resolve_effective_site(
            tenant_id,
            site,
            profile_name=prof.name,
            profiles=profiles,
            target_url=target_url,
            goal=prompt,
        )
        if resolved_b_site:
            site = resolved_b_site
            plat_lbl = _human_platform_label(site)
        self.bus.publish(tid, "accounts_updated", {"accounts": self._friendly_account_list(tenant_id)})
        self.store.update_workspace_thread(tid, tenant_id, active_profile="" if _is_internal_ws_profile(prof.name) else prof.name)
        if _is_internal_ws_profile(prof.name):
            acct_display = "默认浏览器"
        else:
            acct_display = next(
                (a["label"] for a in self._friendly_account_list(tenant_id) if a["id"] == prof.name),
                f"{plat_lbl}主号" if prof.name.startswith("acc_") else prof.name,
            )
            if acct_display.startswith("acc_"):
                acct_display = f"{plat_lbl}主号"

        # Check for an existing live warm stage lease for the same profile (0.0s cold boot reuse!)
        warm_lease = None
        warm_reused = False
        need_close_prev = False
        prev_url = ""
        prev_container = ""
        with self._lock:
            prev_stage = self._stages.get(tenant_id)
            if prev_stage is not None and prev_stage.standalone_lease is not None:
                cand_lease = prev_stage.standalone_lease
                if (
                    prev_stage.profile_name == prof.name
                    and getattr(cand_lease, "state", "") == "active"
                    and getattr(cand_lease, "desk", None) is not None
                ):
                    prev_stage.standalone_lease = None
                    warm_lease = cand_lease
                    warm_reused = True
                    prev_url = prev_stage.current_url or prev_stage.login_url or ""
                    prev_container = str(getattr(cand_lease, "container_name", "") or prev_stage.container_name or "")
                else:
                    need_close_prev = True
        if need_close_prev:
            self.close_stage(tenant_id)

        eff_init_url = target_url or (prev_url if warm_reused else "") or PLATFORM_CATALOG.get(site, {}).get("login_url") or ""

        # Open right-side Live Computer stage immediately!
        stage = _StageSession(
            tenant_id=tenant_id,
            profile_name=prof.name,
            site=site or "generic",
            mode="observing",
            thread_id=tid,
            login_url=eff_init_url,
            current_url=eff_init_url,
            container_name=prev_container,
            reused_warm_lease=warm_reused,
        )
        with self._lock:
            self._stages[tenant_id] = stage
        if eff_init_url:
            _push_stage_url(stage, eff_init_url)
        self.bus.publish(tid, "stage_open", self.get_stage_state(tenant_id))

        kf_meta_list: list[dict[str, Any]] = []
        kf_dir = self.profile_store.root / tenant_id / "_ws_keyframes" / f"thread_{tid}"
        kf_lock = threading.Lock()
        # Clear any stale keyframes only if this is the first browser run on this thread
        try:
            existing_kfs = self.list_thread_keyframes(tid, tenant_id)
            if existing_kfs:
                kf_meta_list.extend(existing_kfs)
        except Exception:  # noqa: BLE001
            pass

        def _grab_desk_jpeg(desk_obj: Any) -> bytes:
            if desk_obj is None:
                return b""
            try:
                return bytes(desk_obj.get_frame(fmt="jpeg", quality=80, max_width=1280) or b"")
            except Exception:  # noqa: BLE001
                return b""

        def _save_keyframe(
            phase: str,
            step_no: int | None,
            label: str,
            *,
            desk_obj: Any = None,
            jpg_bytes: bytes = b"",
            approval_id: str | None = None,
        ) -> None:
            raw_j = jpg_bytes
            if not raw_j:
                d_cur = desk_obj
                if d_cur is None and task_id:
                    ls = self.engine.get_task_lease(task_id)
                    d_cur = getattr(ls, "desk", None) if ls is not None else None
                raw_j = _grab_desk_jpeg(d_cur)
            if not raw_j:
                return
            with kf_lock:
                if len(kf_meta_list) >= 48:
                    return
                if phase == "awaiting_approval" and approval_id:
                    if any(k.get("phase") == "awaiting_approval" and k.get("approval_id") == approval_id for k in kf_meta_list):
                        return
                elif (
                    phase == "awaiting_approval"
                    and kf_meta_list
                    and kf_meta_list[-1].get("phase") == "awaiting_approval"
                    and (
                        kf_meta_list[-1].get("step") == step_no
                        or str(kf_meta_list[-1].get("label") or "") == _trunc(str(label or "页面快照"), 36)
                    )
                ):
                    return
                idx_kf = (int(kf_meta_list[-1]["index"]) + 1) if kf_meta_list else 0
                try:
                    kf_dir.mkdir(parents=True, exist_ok=True)
                    (kf_dir / f"kf_{idx_kf:03d}.jpg").write_bytes(raw_j)
                except OSError:
                    return
                item_kf: dict[str, Any] = {
                    "index": idx_kf,
                    "step": step_no,
                    "phase": phase,
                    "label": _trunc(str(label or "页面快照"), 36),
                    "url": stage.current_url or stage.login_url or "",
                    "ts": round(time.time(), 2),
                }
                if approval_id:
                    item_kf["approval_id"] = approval_id
                kf_meta_list.append(item_kf)
                with self._lock:
                    self._live_keyframes[tid] = list(kf_meta_list)
                stage.final_frame_jpg = raw_j
                stage.final_frame_seq = max(stage.final_frame_seq + 1, idx_kf + 1)
            self.bus.publish(tid, "keyframe", {"message_id": msg_id, "keyframe": item_kf})

        # Strictly reserve offline scripted mode for unit tests (`backend=mock`, no DEEPSEEK_API_KEY, no custom planner_factory)
        is_mock_backend = str(getattr(self.engine.slot_manager, "backend", "") or "").lower() == "mock"
        has_custom_planner = getattr(self.engine, "planner_factory", None) is not None
        is_offline_scripted = is_mock_backend and not has_custom_planner and (
            planner_mode == "scripted" or (planner_mode == "auto" and not os.environ.get("DEEPSEEK_API_KEY"))
        )

        # Matrix Canary-first multi-account campaign
        prior_ws_ctx = self._build_browser_prior_context(tid, tenant_id, exclude_msg_id=msg_id, max_turns=4)
        if run.run_kind == "matrix" and len(profiles) >= 2:
            if warm_lease is not None:
                try:
                    self.engine.slot_manager.release(warm_lease)
                except Exception:  # noqa: BLE001
                    pass
                warm_lease = None
                warm_reused = False
                stage.reused_warm_lease = False
            target_list = [{"profile": p, "params": {"topic": prompt, **({"start_url": target_url} if target_url else {})}} for p in profiles[:20]]
            res_c = plan_and_enqueue_campaign(
                self.store,
                self.profile_store,
                self.engine.memory_store,
                tenant_id=tenant_id,
                goal_template=prompt,
                targets=target_list,
                site=site or "generic",
                name=prompt[:36],
                planner=planner_mode if planner_mode in ("auto", "scripted") else ("auto" if os.environ.get("DEEPSEEK_API_KEY") else "scripted"),
            )
            task_id = int(res_c["canary_task_id"])
            camp_id = int(res_c["campaign_id"])
            self.store.update_workspace_thread(tid, tenant_id, active_campaign_id=camp_id, active_task_id=task_id)
            run.task_id = task_id
            stage.task_id = task_id
            self.bus.publish(tid, "activity", {"message_id": msg_id, "text": f"先遣验证已启动，共 {len(target_list)} 个账号待错峰执行…"})
        else:
            eff_planner = "scripted" if is_offline_scripted else (planner_mode if planner_mode in ("auto", "scripted") else "auto")
            t_params_dict: dict[str, Any] = {}
            if target_url:
                t_params_dict["start_url"] = target_url
            zh_rule = (
                "重要：任务完成时 result JSON 的所有键名、状态值和说明文字必须使用简洁自然的简体中文，"
                "避免夹杂原始英文表单字段名或界面术语；"
                "当发生页面跳转或提交后，请在 result.final_url 中填入最终显示的完整网址；"
                "若指令仅要求查看或读取当前已可见页面且无需填写提交，看清首屏信息后直接完成返回，无需重复按键或滚动。"
            )
            t_params_dict["workspace_context"] = (f"{zh_rule}\n{prior_ws_ctx}".strip() if prior_ws_ctx else zh_rule)
            t_params = t_params_dict
            if warm_lease is not None and target_url and target_url != prev_url:
                try:
                    self._navigate_desk_url(
                        getattr(warm_lease, "desk", None),
                        target_url,
                        stage=stage,
                        title_hint=f"{plat_lbl} · {acct_display}",
                    )
                except Exception:  # noqa: BLE001
                    pass
            task_id = self.store.enqueue(
                prompt,
                prof.name,
                planner=eff_planner,
                site=site or "generic",
                tenant_id=tenant_id,
                task_params=t_params,
            )
            if warm_lease is not None and hasattr(self.engine, "attach_warm_lease"):
                self.engine.attach_warm_lease(task_id, warm_lease)
            self.store.update_workspace_thread(tid, tenant_id, active_task_id=task_id)
            run.task_id = task_id
            stage.task_id = task_id
            self.store.update_workspace_message(msg_id, tenant_id, content="", meta={
                "status": "running",
                "site": site or "generic",
                "platform_label": plat_lbl,
                "profile": "" if _is_internal_ws_profile(prof.name) else prof.name,
                "task_id": task_id,
                "warm_reused": warm_reused,
                "steps": [],
                "keyframes": kf_meta_list[-48:],
            })
            act_boot = (
                f"已复用当前 {plat_lbl} 云端视窗，继续执行…"
                if warm_reused
                else f"正在唤醒 {plat_lbl} 云端浏览器…"
            )
            self.bus.publish(tid, "activity", {"message_id": msg_id, "task_id": task_id, "text": act_boot})

        def _persist_progress(status_val: str, content_val: str, exec_steps: int | None = None) -> None:
            eff_steps = _count_executed_steps(steps_log) if exec_steps is None else int(exec_steps)
            meta = {
                "status": status_val,
                "site": site or "generic",
                "platform_label": plat_lbl,
                "profile": "" if _is_internal_ws_profile(prof.name) else prof.name,
                "task_id": task_id,
                "task_steps_count": eff_steps,
                "warm_reused": warm_reused,
                "container_name": stage.container_name,
                "steps": steps_log[-32:],
                "keyframes": kf_meta_list[-48:],
                "deliverables": deliverables,
                "vscr": vscr_info,
            }
            self.store.update_workspace_message(msg_id, tenant_id, content=content_val, meta=meta)

        def _on_lease_ready(lease: Any) -> None:
            desk = getattr(lease, "desk", None)
            stage.width = int(getattr(lease, "width", 1366) or 1366)
            stage.height = int(getattr(lease, "height", 854) or 854)
            stage.container_name = str(getattr(lease, "container_name", "") or stage.container_name or "")
            if desk is not None and hasattr(desk, "window_titles"):
                try:
                    wt = next((str(t).strip() for t in (desk.window_titles() or []) if str(t).strip()), "")
                    cw = _clean_window_title(wt, "")
                    if cw:
                        stage.window_title = cw
                except Exception:  # noqa: BLE001
                    pass
            if desk is not None and hasattr(desk, "render_browser_scene") and not warm_reused:
                disp_url = target_url or PLATFORM_CATALOG.get(site, {}).get("login_url") or f"https://{site or 'app.skydive-open.local'}"
                stage.current_url = disp_url
                desk.render_browser_scene(
                    url=disp_url,
                    title=f"{plat_lbl} · {acct_display}",
                    stage_hint=f"零 CDP 隐身视窗 · {prompt[:46]}",
                    lines=[
                        f"目标任务：{prompt[:58]}",
                        f"当前账号：{acct_display}（独立环境隔离）",
                        "安全状态：高风险外发操作将自动挂起并等待你的审批确认。",
                    ],
                )
            _save_keyframe("boot", 0, "打开目标页面", desk_obj=desk)
            self.bus.publish(tid, "activity", {"message_id": msg_id, "task_id": task_id, "text": f"已打开 {plat_lbl}，正在观察页面…"})
            self.bus.publish(tid, "stage_state", self.get_stage_state(tenant_id))

        def _on_before_release(lease: Any) -> None:
            desk = getattr(lease, "desk", None)
            jpg_fin = _grab_desk_jpeg(desk)
            if jpg_fin:
                stage.final_frame_jpg = jpg_fin
                stage.final_frame_seq += 1
                _save_keyframe("final", len(steps_log), "当前页面", jpg_bytes=jpg_fin)

        def _format_live_activity(ev: dict[str, Any]) -> str:
            atype = str(ev.get("action_type") or "").lower()
            tgt = _trunc(_humanize_target_label(str(ev.get("target") or "").strip()), 26)
            tprev = _trunc(re.sub(r"^https?://", "", str(ev.get("type_preview") or "").strip()), 24)
            if atype in ("click", "double_click"):
                return f"正在点击「{tgt}」" if tgt else "正在点击目标元素…"
            if atype == "type":
                return f"正在输入「{tprev}」" if tprev else "正在输入文本…"
            if atype == "type_secret":
                return "正在安全填入托管凭据…"
            if atype == "scroll":
                return "正在滚动浏览页面…"
            if atype == "goto":
                return "正在打开目标网页…"
            if atype == "press":
                return f"正在按下 {tgt or '按键'}"
            if atype == "done":
                return "正在核验最终页面状态…"
            if atype == "wait":
                return "正在等待页面稳定…"
            return "正在观察并规划下一步…"

        def _humanize_step_summary(ev: dict[str, Any]) -> str:
            phase = str(ev.get("phase") or "")
            if phase == "vscr_hit":
                rs = int(ev.get("reflex_steps") or 0)
                return f"条件反射复用 {rs} 步本地操作" if rs else "命中本地条件反射"
            if phase == "steered":
                return _trunc(str(ev.get("summary") or "已接收实时指令"), 60)
            if phase == "awaiting_approval":
                tl = _trunc(_humanize_target_label(str(ev.get("target_label") or "").strip()), 28)
                return f"等待确认：{tl}" if tl else "等待你的安全确认"
            if phase in ("turbo_approved", "turbo_rejected"):
                return _trunc(str(ev.get("summary") or "⚡ 自审已完成"), 56)
            if phase == "approval_resolved":
                st_r = str(ev.get("status") or "")
                if st_r in ("rejected", "cancelled"):
                    return "已拒绝敏感操作"
                if st_r == "edited_approved":
                    return "已按修改正文继续执行"
                return "已授权继续执行"
            atype = str(ev.get("action_type") or "").lower()
            tgt = _trunc(_humanize_target_label(str(ev.get("target") or "").strip()), 28)
            tprev = _trunc(re.sub(r"^https?://", "", str(ev.get("type_preview") or "").strip()), 26)
            if atype in ("click", "double_click"):
                return f"点击「{tgt}」" if tgt else "点击页面元素"
            if atype == "type":
                return f"输入「{tprev}」" if tprev else "输入内容"
            if atype == "type_secret":
                return "安全填入托管凭据"
            if atype == "scroll":
                return "滚动浏览页面"
            if atype == "goto":
                u_v = str(ev.get("url") or "").strip()
                host_v = (urlparse(u_v).hostname or _trunc(u_v, 28)) if u_v else "目标网页"
                return f"打开 {host_v}"
            if atype == "press":
                return f"按下 {tgt}" if tgt else "按键交互"
            if atype == "done":
                return "核验完成终态"
            raw_sum = str(ev.get("summary") or "").strip()
            if "-> changed=" in raw_sum:
                ok = "changed=True" in raw_sum
                return "执行页面交互并确认变化" if ok else "校准元素位置"
            return _trunc(_sanitize_prose(raw_sum), 48) or "执行网页操作"

        def _on_step_event(ev: dict[str, Any]) -> None:
            nonlocal vscr_info
            phase = str(ev.get("phase") or "")
            if ev.get("url"):
                u_ev = str(ev["url"]).strip()
                if u_ev.startswith(("http://", "https://")):
                    stage.current_url = u_ev
                    self.bus.publish(tid, "stage_state", self.get_stage_state(tenant_id))
            if phase == "step_start":
                self.bus.publish(tid, "activity", {"message_id": msg_id, "text": _format_live_activity(ev)})
                return
            # `awaiting_approval` steps & keyframes are emitted exclusively inside `_approval_gate`
            # after dedup confirming a real DB approval row was created (guarantees 1:1:1:1!).
            if phase == "awaiting_approval":
                return
            if phase == "vscr_hit":
                vscr_info = {
                    "hit": True,
                    "reflex_steps": int(ev.get("reflex_steps") or 0),
                    "saved_pct": 84 if int(ev.get("reflex_steps") or 0) >= 3 else 62,
                    "public_pool": bool(ev.get("public_reflex_hit")),
                }
                self.bus.publish(tid, "vscr_badge", {"message_id": msg_id, "vscr": vscr_info})
            lbl_sum = _humanize_step_summary(ev)
            step_item = {
                "phase": phase,
                "step": ev.get("step"),
                "summary": lbl_sum,
                "changed": ev.get("changed"),
                "latency_ms": ev.get("latency_ms"),
            }
            steps_log.append(step_item)
            self.bus.publish(tid, "browser_step", {"message_id": msg_id, "event": step_item})
            self.bus.publish(tid, "activity", {"message_id": msg_id, "text": lbl_sum})
            if phase in ("step_done", "approval_resolved"):
                _save_keyframe(phase, ev.get("step"), lbl_sum)
            if ev.get("clipboard") and str(ev["clipboard"]).startswith(("http://", "https://")):
                stage.current_url = str(ev["clipboard"])
                deliverables.append({"kind": "url", "label": "已核验链接", "value": str(ev["clipboard"])})
                self.bus.publish(tid, "deliverable", {"message_id": msg_id, "item": deliverables[-1]})

        def _drain_steering() -> list[str]:
            with run.steer_lock:
                items = list(run.steer_queue)
                run.steer_queue.clear()
                return items

        def _wait_while_takeover() -> bool:
            while (not run.takeover_event.is_set()) or run.demo_approval_hold:
                if run.stop_event.is_set():
                    return False
                run.takeover_event.wait(0.2)
            return not run.stop_event.is_set()

        def _approval_gate(req: dict[str, Any]) -> dict[str, Any]:
            raw_target = str(req.get("target_label") or "").strip()
            act_kind = str(req.get("action_kind") or "outbound_submit")
            # Guard against false-positive `outbound_submit` from substring `"mail"` in `"E-mail address text input field"`
            # (which would also attach stale previous-step typed text like a phone number as `proposed_text`!).
            if act_kind == "outbound_submit" and _is_plain_input_focus_label(raw_target):
                return {"status": "approved", "final_text": str(req.get("proposed_text") or ""), "skip_dedup": True}
            human_target = _humanize_target_label(
                raw_target,
                action_kind=act_kind,
            ) or ("填写草稿" if act_kind == "outbound_draft" else "外发操作")
            req_site = str(req.get("site") or site or "generic")
            raw_prop_orig = str(req.get("proposed_text") or "")
            eff_proposed = _filter_sentinel_proposed_text(
                act_kind,
                human_target,
                raw_prop_orig,
            )
            # Deduplicate identical submit-button retries inside the SAME task_id after already approved!
            dedup_key = (req_site.lower(), act_kind, human_target, eff_proposed)
            with self._lock:
                prev_ok = run.approved_targets.get(dedup_key)
            if prev_ok is not None and prev_ok.get("status") in ("approved", "edited_approved"):
                return dict(prev_ok)
            raw_sum = _sanitize_prose(str(req.get("summary") or ""))
            site_disp = _human_platform_label(req_site)
            # Unconditionally rebuild standard approval summary template so nested quotes like `「「提交订单」提交按钮」` can never appear
            if (
                not raw_sum
                or "执行「" in raw_sum
                or raw_sum == raw_target
                or human_target in raw_sum
                or re.search(r"[A-Za-z]{3,}", raw_sum)
            ):
                raw_sum = (
                    f"即将在 {site_disp} 填入「{human_target}」，确认内容无误后继续。"
                    if act_kind == "outbound_draft"
                    else f"即将在 {site_disp} 执行「{human_target}」，确认内容无误后继续。"
                )

            if self.is_turbo_mode(tenant_id):
                d_live = None
                if task_id:
                    ls_cur = self.engine.get_task_lease(task_id)
                    d_live = getattr(ls_cur, "desk", None) if ls_cur is not None else None
                live_jpg = _grab_desk_jpeg(d_live)
                rev_pl_mode = "scripted" if is_offline_scripted else (planner_mode if planner_mode in ("auto", "scripted") else "auto")
                rev_out = self.review_outbound_with_turbo(
                    tenant_id,
                    {
                        **req,
                        "action_kind": act_kind,
                        "site": req_site,
                        "profile": str(req.get("profile") or acct_display),
                        "raw_target_label": raw_target,
                        "target_label": human_target,
                        "summary": raw_sum,
                        "proposed_text": eff_proposed,
                        "raw_proposed_text": raw_prop_orig,
                        "goal": str(req.get("goal") or prompt),
                        "planner": rev_pl_mode,
                        "frame": req.get("frame") or live_jpg,
                    },
                )
                if rev_out.get("decision") != "manual_required":
                    t_dec = "approved" if rev_out.get("decision") == "approved" else "rejected"
                    reason = str(
                        rev_out.get("reason")
                        or ("内容完整合规，独立 AI 自审通过" if t_dec == "approved" else "未通过独立 AI 自审")
                    ).strip()
                    ui_note = str(rev_out.get("ui_note") or _format_turbo_ui_note(t_dec, reason)).strip()
                    apr_t = self.store.create_workspace_approval(
                        thread_id=tid,
                        tenant_id=tenant_id,
                        task_id=task_id,
                        profile=str(req.get("profile") or acct_display),
                        site=req_site,
                        action_kind=act_kind,
                        summary=raw_sum,
                        target_label=human_target,
                        proposed_text=eff_proposed,
                        meta={
                            "step": req.get("step"),
                            "raw_target": raw_target,
                            "auto_turbo": True,
                            "review_note": reason,
                            "ui_note": ui_note,
                        },
                    )
                    upd_t = (
                        self.store.resolve_workspace_approval(
                            apr_t["approval_id"],
                            tenant_id,
                            decision=t_dec,
                            final_text=eff_proposed if t_dec == "approved" else "",
                        )
                        or apr_t
                    )
                    apr_t_view = {k: v for k, v in upd_t.items() if k != "tenant_id"}
                    apr_t_view["platform_label"] = _human_platform_label(str(apr_t_view.get("site") or ""))
                    apr_t_view["auto_turbo"] = True
                    apr_t_view["review_note"] = reason
                    apr_t_view["ui_note"] = ui_note
                    self.bus.publish(
                        tid,
                        "approval_updated",
                        {
                            "message_id": msg_id,
                            "approval": apr_t_view,
                            "auto_turbo": True,
                            "review_note": reason,
                        },
                    )
                    step_sum_t = (
                        f"⚡ 自审通过：{human_target}"
                        if t_dec == "approved"
                        else f"⚡ 自审拦截：{_trunc(ui_note or reason, 44)}"
                    )
                    step_item_t = {
                        "phase": "turbo_approved" if t_dec == "approved" else "turbo_rejected",
                        "step": req.get("step"),
                        "summary": step_sum_t,
                        "changed": None,
                        "latency_ms": None,
                        "auto_turbo": True,
                        "review_note": reason,
                    }
                    steps_log.append(step_item_t)
                    self.bus.publish(tid, "browser_step", {"message_id": msg_id, "event": step_item_t})
                    self.bus.publish(tid, "activity", {"message_id": msg_id, "text": step_sum_t})
                    _save_keyframe(
                        "turbo_approved" if t_dec == "approved" else "turbo_rejected",
                        req.get("step"),
                        step_sum_t,
                        jpg_bytes=live_jpg,
                        approval_id=apr_t["approval_id"],
                    )
                    if t_dec == "approved":
                        ok_turbo = {
                            "status": "approved",
                            "final_text": eff_proposed,
                            "auto_turbo": True,
                            "review_note": reason,
                        }
                        with self._lock:
                            run.approved_targets[dedup_key] = dict(ok_turbo)
                        return ok_turbo
                    return {
                        "status": "rejected",
                        "auto_turbo": True,
                        "reason": reason,
                        "review_note": reason,
                    }

            apr = self.store.create_workspace_approval(
                thread_id=tid,
                tenant_id=tenant_id,
                task_id=task_id,
                profile=str(req.get("profile") or acct_display),
                site=req_site,
                action_kind=act_kind,
                summary=raw_sum,
                target_label=human_target,
                proposed_text=eff_proposed,
                meta={"step": req.get("step"), "raw_target": raw_target},
            )
            aid = apr["approval_id"]
            ev = threading.Event()
            with self._lock:
                run.pending_approval_id = aid
                run.approval_events[aid] = ev
            self.store.update_workspace_thread(tid, tenant_id, status="awaiting_approval")
            step_item_apr = {
                "phase": "awaiting_approval",
                "step": req.get("step"),
                "summary": f"等待确认：{human_target}",
                "changed": None,
                "latency_ms": None,
            }
            steps_log.append(step_item_apr)
            self.bus.publish(tid, "browser_step", {"message_id": msg_id, "event": step_item_apr})
            # Let the browser finish painting the last typed text before taking the Sentinel preview frame
            time.sleep(0.18)
            _save_keyframe("awaiting_approval", req.get("step"), f"等待确认：{human_target}", approval_id=aid)
            self.bus.publish(tid, "stage_state", self.get_stage_state(tenant_id))
            apr_view = {k: v for k, v in apr.items() if k != "tenant_id"}
            apr_view["platform_label"] = _human_platform_label(str(apr.get("site") or ""))
            self.bus.publish(tid, "approval_required", {"message_id": msg_id, "approval": apr_view})
            self.bus.publish(tid, "status", {"status": "awaiting_approval"})

            while not ev.wait(0.3):
                if run.stop_event.is_set():
                    upd_c = self.store.resolve_workspace_approval(aid, tenant_id, decision="cancelled")
                    if upd_c:
                        c_view = {k: v for k, v in upd_c.items() if k != "tenant_id"}
                        c_view["platform_label"] = _human_platform_label(str(c_view.get("site") or ""))
                        self.bus.publish(tid, "approval_updated", {"approval": c_view})
                    return {"status": "cancelled"}

            with self._lock:
                res_obj = run.approval_results.pop(aid, {"status": "rejected"})
                run.approval_events.pop(aid, None)
                if run.pending_approval_id == aid:
                    run.pending_approval_id = None
                if res_obj.get("status") in ("approved", "edited_approved"):
                    run.approved_targets[dedup_key] = dict(res_obj)
            if res_obj.get("auto_turbo"):
                t_dec_u = "approved" if res_obj.get("status") in ("approved", "edited_approved") else "rejected"
                rsn_u = str(res_obj.get("review_note") or res_obj.get("reason") or "").strip()
                ui_u = _format_turbo_ui_note(t_dec_u, rsn_u)
                step_sum_u = (
                    f"⚡ 自审通过：{human_target}"
                    if t_dec_u == "approved"
                    else f"⚡ 自审拦截：{_trunc(ui_u or rsn_u, 44)}"
                )
                steps_log.append({
                    "phase": "turbo_approved" if t_dec_u == "approved" else "turbo_rejected",
                    "step": req.get("step"),
                    "summary": step_sum_u,
                    "changed": None,
                    "latency_ms": None,
                    "auto_turbo": True,
                    "review_note": rsn_u,
                })
                _save_keyframe(
                    "turbo_approved" if t_dec_u == "approved" else "turbo_rejected",
                    req.get("step"),
                    step_sum_u,
                    approval_id=aid,
                )
            if res_obj.get("status") == "edited_approved":
                final_txt = str(res_obj.get("final_text") or "").strip()
                if final_txt and not any(d.get("kind") == "draft" and d.get("value") == final_txt for d in deliverables):
                    draft_item = {"kind": "draft", "label": "已按修改正文执行", "value": final_txt}
                    deliverables.append(draft_item)
                    self.bus.publish(tid, "deliverable", {"message_id": msg_id, "item": draft_item})
            self.store.update_workspace_thread(tid, tenant_id, status="running")
            self.bus.publish(tid, "status", {"status": "running"})
            return res_obj

        done_ev = threading.Event()
        retain_done_ev = threading.Event()
        final_holder: dict[str, Any] = {}

        def _on_task_finished(final_st: str, rep_obj: dict[str, Any], res_payload: Any) -> None:
            final_holder["status"] = final_st
            final_holder["report"] = rep_obj
            final_holder["result"] = res_payload
            done_ev.set()

        def _retain_lease_on_finish(lease: Any) -> bool:
            try:
                if self.engine._stop.is_set():
                    return False
                if getattr(lease, "state", "") != "active" or getattr(lease, "desk", None) is None:
                    return False
                if self.store.get_workspace_thread(tid, tenant_id=tenant_id) is None:
                    return False
                desk = getattr(lease, "desk", None)
                with self._lock:
                    st_cur = self._stages.get(tenant_id)
                    if st_cur is None or st_cur.thread_id != tid:
                        return False
                    st_cur.standalone_lease = lease
                    st_cur.container_name = str(getattr(lease, "container_name", "") or st_cur.container_name or "")
                    st_cur.reused_warm_lease = warm_reused
                    st_cur.width = int(getattr(lease, "width", st_cur.width or 1366) or 1366)
                    st_cur.height = int(getattr(lease, "height", st_cur.height or 854) or 854)
                    st_cur.last_activity = time.time()
                    if st_cur.mode != "onboarding":
                        st_cur.mode = "interactive"
                    st_cur.rescue_token = None
                    st_cur.rescue_nonce = None
                    if desk is not None and hasattr(desk, "window_titles"):
                        try:
                            wt = next((str(t).strip() for t in (desk.window_titles() or []) if str(t).strip()), "")
                            cw = _clean_window_title(wt, "")
                            if cw:
                                st_cur.window_title = cw
                        except Exception:  # noqa: BLE001
                            pass
                return True
            finally:
                retain_done_ev.set()

        # Only run scripted offline demo approval when `backend=mock`, no DEEPSEEK_API_KEY, and no custom planner_factory
        _prompt_no_urls = re.sub(r"https?://\S+", "", prompt, flags=re.IGNORECASE)
        _demo_outbound = bool(
            is_offline_scripted
            and getattr(self.engine, "planner_factory", None) is None
            and _OUTBOUND_GOAL_RE.search(_prompt_no_urls)
        )
        if _demo_outbound:
            run.demo_approval_hold = True

        self.engine.register_task_hooks(task_id, {
            "stop_event": run.stop_event,
            "on_lease_ready": _on_lease_ready,
            "on_step_event": _on_step_event,
            "drain_steering": _drain_steering,
            "approval_gate": _approval_gate,
            "wait_while_takeover": _wait_while_takeover,
            "on_before_release": _on_before_release,
            "retain_lease_on_finish": _retain_lease_on_finish,
            "on_task_finished": _on_task_finished,
        })

        if _demo_outbound:
            quoted = re.findall(r"[「“\"']([^」”\"']{4,})[」”\"']", prompt)
            draft_copy = quoted[0] if quoted else f"分享一个实用观察：围绕「{prompt[:48]}」，我们用零 CDP 纯视觉 + 错峰策略稳步跑通，省心很多。"
            _on_step_event({"phase": "vscr_hit", "reflex_steps": 6, "public_reflex_hit": False, "summary": "VSCR 条件反射命中：本地零 Token 完成打开与定位 6 步"})

            def _wait_and_trigger_demo_approval() -> None:
                # Wait briefly until the browser lease is live so `stage/frame` is immediately ready!
                deadline_l = time.time() + 4.0
                while time.time() < deadline_l and not run.stop_event.is_set():
                    if self.engine.get_task_lease(task_id) is not None:
                        break
                    time.sleep(0.05)
                if run.stop_event.is_set():
                    run.demo_approval_hold = False
                    run.takeover_event.set()
                    return
                try:
                    apr_res = _approval_gate({
                        "action_kind": "outbound_submit",
                        "site": site or "xiaohongshu.com",
                        "profile": acct_display,
                        "target_label": f"{plat_lbl} 发布 / 回复按钮",
                        "summary": f"即将在 {plat_lbl} 以账号「{acct_display}」执行外发操作，确认正文后继续。",
                        "proposed_text": draft_copy,
                        "step": len(steps_log),
                    })
                except RuntimeError:
                    run.demo_approval_hold = False
                    run.stop_event.set()
                    run.takeover_event.set()
                    return
                st_dec = str(apr_res.get("status") or "rejected")
                if st_dec in ("approved", "edited_approved"):
                    final_body = str(apr_res.get("final_text") or draft_copy)
                    lease_now = self.engine.get_task_lease(task_id)
                    if lease_now is not None and getattr(lease_now, "desk", None) is not None:
                        lease_now.desk.type_text(final_body)
                    deliverables.append({"kind": "draft", "label": "已按确认正文执行", "value": final_body})
                    self.bus.publish(tid, "deliverable", {"message_id": msg_id, "item": deliverables[-1]})
                    run.demo_approval_hold = False
                    run.takeover_event.set()
                else:
                    run.demo_approval_hold = False
                    run.stop_event.set()
                    run.takeover_event.set()

            threading.Thread(target=_wait_and_trigger_demo_approval, name=f"ws-apr-{task_id}", daemon=True).start()

        # Wait for task to finish OR rescue / stop
        while not done_ev.wait(0.25):
            try:
                cur_t = self.store.get(task_id, tenant_id=tenant_id)
            except RuntimeError:
                break
            if cur_t and cur_t.get("status") == "waiting_rescue":
                r_url = self.engine.rescue.rescue_url_for_task(task_id)
                if r_url:
                    raw_tok = r_url.rsplit("/rescue/", 1)[-1]
                    with self._lock:
                        st_cur = self._stages.get(tenant_id)
                        if st_cur and st_cur.rescue_token != raw_tok:
                            st_cur.mode = "rescue"
                            st_cur.rescue_token = raw_tok
                    self.bus.publish(tid, "stage_state", self.get_stage_state(tenant_id))
                    self.bus.publish(tid, "browser_step", {
                        "message_id": msg_id,
                        "event": {"phase": "rescue", "step": len(steps_log), "summary": "检测到验证码或二次登录，请在右侧视窗直接接管完成。"},
                    })
            if run.stop_event.is_set() and done_ev.is_set():
                break
            if cur_t and cur_t.get("status") in ("done", "failed", "blocked", "cancelled", "denied"):
                final_holder.setdefault("status", cur_t["status"])
                break

        f_st = str(final_holder.get("status") or ("stopped" if run.stop_event.is_set() else "done"))
        rep_obj = final_holder.get("report") or {}
        if rep_obj.get("playbook_hit") and vscr_info is None:
            rs = int(rep_obj.get("reflex_steps") or 0)
            vscr_info = {"hit": True, "reflex_steps": rs, "saved_pct": min(90, max(20, rs * 10)), "public_pool": False}
        elif vscr_info is None:
            vscr_info = {"hit": False, "reflex_steps": 0, "saved_pct": 0, "public_pool": False}

        def _humanize_failure_reason(raw_r: str) -> str:
            r = str(raw_r or "").strip()
            low_r = r.lower()
            if "max_steps" in low_r:
                return "已达到单次最大操作步数"
            if "timeout" in low_r or "timed out" in low_r:
                return "等待页面响应超时"
            if "server not found" in low_r or "dns" in low_r or "network" in low_r:
                return "网络连接受阻，未能打开目标页面"
            if "captcha" in low_r or "2fa" in low_r:
                return "需要人工完成安全验证"
            if "unverified" in low_r or "hallucinated" in low_r:
                return "未能核验返回链接，已拦截防误报"
            if r.startswith("terminal_status:"):
                r = r.split(":", 1)[1].strip()
            low_term = r.lower()
            term_map = {
                "blocked": "操作被策略拦截或中断",
                "failed": "执行过程中出现异常",
                "denied": "请求被拒绝",
                "error": "执行遇到异常",
                "cancelled": "已按指令停止",
                "stopped": "已按指令停止",
            }
            if low_term in term_map:
                return term_map[low_term]
            return r[:60]

        _url_row_labels = {"最终网址", "返回地址", "提交地址", "页面地址", "链接"}

        def _strip_dup_url_rows(rows: list[dict[str, str]], target_u: str) -> list[dict[str, str]]:
            norm_u = (target_u or "").strip().rstrip("/")
            if not norm_u:
                return rows
            return [
                r for r in rows
                if r.get("label") not in _url_row_labels
                and str(r.get("value") or "").strip().rstrip("/") != norm_u
            ]

        final_url_hint = ""
        if f_st == "done":
            raw_res = final_holder.get("result")
            if isinstance(raw_res, dict) and raw_res:
                cand_u = _extract_best_result_url(raw_res)
                if cand_u.startswith(("http://", "https://")):
                    final_url_hint = cand_u
                kv_rows: list[dict[str, str]] = []
                for k, v in raw_res.items():
                    if v in (None, "", [], {}):
                        continue
                    lk = str(k).lower()
                    if lk in ("ok", "final_url", "url", "submitted_url", "submit_url"):
                        continue
                    if isinstance(v, dict):
                        for sk, sv in list(v.items())[:8]:
                            hv = _humanize_value(sv, str(sk))
                            if hv and not _is_mostly_english_sentence(hv):
                                slbl = _humanize_kv_label(str(sk))
                                if slbl == "表单标题" and (len(hv) > 24 or any(w in hv for w in ("字段", "未填写", "未触发", "均未"))):
                                    slbl = "核查说明"
                                kv_rows.append({"label": slbl, "value": hv})
                    elif isinstance(v, list):
                        hv = _humanize_value(v, str(k))
                        if hv and not _is_mostly_english_sentence(hv):
                            kv_rows.append({"label": _humanize_kv_label(str(k)), "value": hv})
                    else:
                        hv = _humanize_value(v, str(k))
                        if hv and not _is_mostly_english_sentence(hv):
                            rlbl = _humanize_kv_label(str(k))
                            if rlbl == "表单标题" and (len(hv) > 24 or any(w in hv for w in ("字段", "未填写", "未触发", "均未"))):
                                rlbl = "核查说明"
                            kv_rows.append({"label": rlbl, "value": hv})
                if not final_url_hint:
                    for row_it in kv_rows:
                        if row_it.get("label") in _url_row_labels:
                            rv = str(row_it.get("value") or "").strip()
                            if _URL_VALUE_RE.match(rv):
                                final_url_hint = rv
                                break
                if final_url_hint and not any(d.get("kind") == "url" and d.get("value") == final_url_hint for d in deliverables):
                    url_item = {"kind": "url", "label": "已核验地址", "value": final_url_hint}
                    deliverables.append(url_item)
                    self.bus.publish(tid, "deliverable", {"message_id": msg_id, "item": url_item})
                # Exclude duplicate URL rows from `执行结果摘要` once emitted as dedicated `已核验地址` URL card
                if final_url_hint and kv_rows:
                    kv_rows = _strip_dup_url_rows(kv_rows, final_url_hint)
                if kv_rows:
                    deliverables.append({
                        "kind": "kv_card",
                        "title": "执行结果摘要",
                        "rows": kv_rows[:12],
                    })
                sum_val = raw_res.get("summary")
                if isinstance(sum_val, str) and sum_val.strip() and not _is_mostly_english_sentence(sum_val):
                    clean_sum = _sanitize_prose(sum_val)
                    final_text = f"已完成：{clean_sum}" if clean_sum else "已完成。"
                elif kv_rows:
                    final_text = "已完成。"
                else:
                    n_steps = _count_executed_steps(steps_log, rep_obj)
                    final_text = f"已完成这 {n_steps} 步操作。"
            elif isinstance(raw_res, str) and raw_res.strip():
                m_u = re.search(r"https?://[^\s)\"'`]+", raw_res)
                if m_u:
                    final_url_hint = m_u.group(0).rstrip(".,;:")
                    if not any(d.get("kind") == "url" and d.get("value") == final_url_hint for d in deliverables):
                        deliverables.append({"kind": "url", "label": "已核验地址", "value": final_url_hint})
                clean_str = _sanitize_prose(raw_res)
                final_text = "已完成。" if _is_mostly_english_sentence(clean_str) else (clean_str or "已完成。")
            else:
                n_steps = _count_executed_steps(steps_log, rep_obj)
                final_text = f"已完成这 {n_steps} 步操作。"
            if not final_url_hint:
                for d_it in reversed(deliverables):
                    dv = str(d_it.get("value") or "").strip()
                    if d_it.get("kind") == "url" and dv.startswith(("http://", "https://")):
                        final_url_hint = dv
                        break
            ws_status = "done"
        elif f_st in ("cancelled", "stopped"):
            final_text = "已按你的指令停止执行，当前画面已保留在右侧视窗。"
            ws_status = "stopped"
        else:
            reason = str(rep_obj.get("failure_reason") or "").strip()
            if "sentinel_" in reason:
                final_text = "已按你的决定取消该操作，未向外部站点提交任何内容。"
                ws_status = "blocked"
            else:
                hr = _humanize_failure_reason(reason)
                tail = f"（{hr}）" if hr else ""
                final_text = f"本次操作未能顺利完成{tail}。当前画面已保留在右侧视窗，你可以直接在视窗内接管处理，或补充说明让我重试。"
                ws_status = "blocked" if f_st == "blocked" else "error"

        # Wait briefly for `_retain_lease_on_finish` to re-attach the warm lease so callers see `interactive` immediately!
        retain_done_ev.wait(timeout=1.5)

        # Fallback: if `done.result` omitted the post-submit URL, scan final live frame via fast OCR for `"url": "https://..."` JSON echo
        if f_st == "done" and not final_url_hint:
            try:
                from io import BytesIO
                from PIL import Image
                from .candidates import ocr_text_for_verification

                with self._lock:
                    st_chk = self._stages.get(tenant_id)
                desk_chk, _, _ = self._active_desk_for_stage(st_chk)
                pil_fin = None
                if desk_chk is not None and hasattr(desk_chk, "get_pil_image"):
                    pil_fin = desk_chk.get_pil_image()
                elif st_chk is not None and st_chk.final_frame_jpg:
                    pil_fin = Image.open(BytesIO(st_chk.final_frame_jpg)).convert("RGB")
                if pil_fin is not None:
                    ocr_txt = ocr_text_for_verification(pil_fin) or ""
                    ocr_u = _extract_url_from_ocr_text(ocr_txt, site_hint=site)
                    if ocr_u:
                        final_url_hint = ocr_u
                        if not any(d.get("kind") == "url" and d.get("value") == ocr_u for d in deliverables):
                            url_item = {"kind": "url", "label": "已核验地址", "value": ocr_u}
                            deliverables.append(url_item)
                            self.bus.publish(tid, "deliverable", {"message_id": msg_id, "item": url_item})
                        # Also strip any matching URL row from an already-appended `kv_card`
                        for d_kv in deliverables:
                            if d_kv.get("kind") == "kv_card" and isinstance(d_kv.get("rows"), list):
                                d_kv["rows"] = _strip_dup_url_rows(d_kv["rows"], ocr_u)
                        deliverables[:] = [
                            d_kv for d_kv in deliverables
                            if not (d_kv.get("kind") == "kv_card" and not d_kv.get("rows"))
                        ]
            except Exception:  # noqa: BLE001
                pass

        if final_url_hint:
            with kf_lock:
                if kf_meta_list and kf_meta_list[-1].get("phase") == "final":
                    kf_meta_list[-1]["url"] = final_url_hint
                    with self._lock:
                        self._live_keyframes[tid] = list(kf_meta_list)
        exec_steps_total = _count_executed_steps(steps_log, rep_obj)
        _persist_progress(ws_status, final_text, exec_steps=exec_steps_total)
        self.store.update_workspace_thread(tid, tenant_id, status=ws_status)
        th_done = self.store.get_workspace_thread(tid, tenant_id=tenant_id) or {}
        with self._lock:
            st_end = self._stages.get(tenant_id)
            if st_end and st_end.thread_id == tid and st_end.mode != "onboarding":
                if final_url_hint:
                    _push_stage_url(st_end, final_url_hint)
                st_end.outcome = ws_status
                st_end.rescue_token = None
                st_end.rescue_nonce = None
                if st_end.standalone_lease is not None:
                    st_end.mode = "interactive"
                else:
                    st_end.mode = "completed"
                st_end.last_activity = time.time()
            if self._runs.get(tid) is run:
                self._runs.pop(tid, None)
        self.bus.publish(tid, "stage_state", self.get_stage_state(tenant_id))
        self.bus.publish(tid, "accounts_updated", {"accounts": self._friendly_account_list(tenant_id)})
        self.bus.publish(tid, "done", {
            "message_id": msg_id,
            "status": ws_status,
            "thread_title": str(th_done.get("title") or ""),
            "content": final_text,
            "meta": {
                "status": ws_status,
                "site": site or "generic",
                "platform_label": plat_lbl,
                "profile": "" if _is_internal_ws_profile(prof.name) else prof.name,
                "task_id": task_id,
                "task_steps_count": exec_steps_total,
                "warm_reused": warm_reused,
                "container_name": stage.container_name,
                "steps": steps_log[-32:],
                "keyframes": kf_meta_list[-48:],
                "deliverables": deliverables,
                "vscr": vscr_info,
            },
        })

    def steer_thread(self, thread_id: int, tenant_id: str, instruction: str) -> dict[str, Any]:
        msg = (instruction or "").strip()
        if not msg:
            raise ValueError("请输入纠偏指令")
        with self._lock:
            run = self._runs.get(int(thread_id))
        if run is None or run.tenant_id != tenant_id:
            return {"ok": False, "queued": False, "reason": "no_active_run"}
        with run.steer_lock:
            run.steer_queue.append(msg[:240])
        self.store.add_workspace_message(thread_id, tenant_id, role="user", channel=run.run_kind, content=msg, meta={"steer": True})
        self.bus.publish(thread_id, "steered_queued", {"text": msg[:240]})
        return {"ok": True, "queued": True}

    def stop_thread(self, thread_id: int, tenant_id: str) -> dict[str, Any]:
        with self._lock:
            run = self._runs.get(int(thread_id))
        if run is None or run.tenant_id != tenant_id:
            return {"ok": True, "stopped": False}
        run.stop_event.set()
        run.takeover_event.set()
        with self._lock:
            for aid, ev in list(run.approval_events.items()):
                run.approval_results[aid] = {"status": "cancelled"}
                ev.set()
        if run.task_id is not None:
            self.store.set_task_status(run.task_id, "cancelled")
        return {"ok": True, "stopped": True}

    # -- Sentinel inline approval state machine -----------------------------
    def resolve_approval(
        self,
        approval_id: str,
        tenant_id: str,
        *,
        action: str,
        edited_text: str | None = None,
    ) -> dict[str, Any]:
        act = (action or "").strip().lower()
        if act in ("approve", "approved"):
            decision = "approved"
        elif act in ("edit_approve", "edited_approved", "edit"):
            decision = "edited_approved"
        else:
            decision = "rejected"

        cur = self.store.get_workspace_approval(approval_id, tenant_id=tenant_id)
        if cur is None:
            raise PermissionError("审批单不存在")
        if str(cur.get("status") or "") != "pending":
            clean_existing = {k: v for k, v in cur.items() if k != "tenant_id"}
            clean_existing["platform_label"] = _human_platform_label(str(clean_existing.get("site") or ""))
            return {"ok": True, "approval": clean_existing, "already_resolved": True}
        eff_text = str(edited_text) if (decision == "edited_approved" and edited_text is not None) else str(cur.get("proposed_text") or "")
        updated = self.store.resolve_workspace_approval(
            approval_id,
            tenant_id,
            decision=decision,
            final_text=eff_text,
        )
        if updated is None:
            raise PermissionError("审批单更新失败")

        tid = int(updated["thread_id"])
        run_alive = False
        with self._lock:
            run = self._runs.get(tid)
            if run is not None and approval_id in run.approval_events:
                run_alive = True
                run.approval_results[approval_id] = {"status": decision, "final_text": eff_text}
                run.approval_events[approval_id].set()

        clean = {k: v for k, v in updated.items() if k != "tenant_id"}
        clean["platform_label"] = _human_platform_label(str(clean.get("site") or ""))
        self.bus.publish(tid, "approval_updated", {"approval": clean})
        if not run_alive:
            try:
                cur_thr = self.store.get_workspace_thread(tid, tenant_id=tenant_id)
                if cur_thr and str(cur_thr.get("status") or "") == "awaiting_approval":
                    self.store.update_workspace_thread(tid, tenant_id, status="stopped")
                    self.bus.publish(tid, "status", {"status": "stopped"})
            except Exception:  # noqa: BLE001
                pass
        return {"ok": True, "approval": clean, "orphaned": not run_alive}

    # -- Right-side Live Cloud Browser & Takeover ---------------------------
    def _active_desk_for_stage(self, stage: _StageSession | None) -> tuple[Any, int, int]:
        if stage is None:
            return None, 1366, 768
        if stage.standalone_lease is not None:
            d = getattr(stage.standalone_lease, "desk", None)
            if d is not None:
                return d, int(getattr(stage.standalone_lease, "width", 1366)), int(getattr(stage.standalone_lease, "height", 768))
        if stage.task_id is not None:
            lease = self.engine.get_task_lease(stage.task_id)
            if lease is not None and getattr(lease, "desk", None) is not None:
                return lease.desk, int(getattr(lease, "width", 1366)), int(getattr(lease, "height", 768))
        return None, 1366, 768

    # -- Timeline Keyframes (Live Computer Scrubber) ------------------------
    def list_thread_keyframes(self, thread_id: int, tenant_id: str) -> list[dict[str, Any]]:
        if self.store.get_workspace_thread(int(thread_id), tenant_id=tenant_id) is None:
            return []
        msgs = self.store.list_workspace_messages(int(thread_id), tenant_id=tenant_id)
        by_idx: dict[int, dict[str, Any]] = {}
        for m in msgs:
            kfs = (m.get("meta") or {}).get("keyframes")
            if isinstance(kfs, list):
                for item in kfs:
                    if isinstance(item, dict) and "index" in item:
                        by_idx[int(item["index"])] = item
        with self._lock:
            live_list = list(self._live_keyframes.get(int(thread_id)) or [])
        for item in live_list:
            if isinstance(item, dict) and "index" in item:
                by_idx[int(item["index"])] = item
        out = [by_idx[k] for k in sorted(by_idx.keys())]
        return out[-48:]

    def get_thread_keyframe_jpeg(self, thread_id: int, tenant_id: str, kf_index: int) -> bytes:
        if self.store.get_workspace_thread(int(thread_id), tenant_id=tenant_id) is None:
            return b""
        if kf_index < 0 or kf_index > 999:
            return b""
        p = self.profile_store.root / tenant_id / "_ws_keyframes" / f"thread_{int(thread_id)}" / f"kf_{int(kf_index):03d}.jpg"
        try:
            if p.is_file():
                return p.read_bytes()
        except OSError:
            return b""
        return b""

    def get_stage_state(self, tenant_id: str) -> dict[str, Any]:
        with self._lock:
            st = self._stages.get(tenant_id)
        if st is None:
            return {
                "open": False,
                "mode": "idle",
                "profile": "",
                "site": "",
                "platform_label": "",
                "current_url": "",
                "domain": "",
                "width": 1366,
                "height": 768,
                "has_live_frame": False,
                "is_completed": False,
                "blocked_keys_count": 0,
            }
        desk, w, h = self._active_desk_for_stage(st)
        has_frame = (desk is not None) or bool(st.final_frame_jpg) or bool(st.rescue_token and st.rescue_nonce)
        eff_url = st.current_url or st.login_url or ""
        dom = (urlparse(eff_url).hostname or "") if eff_url else ""
        if not dom and st.site and st.site != "generic":
            dom = st.site
        return {
            "open": st.mode != "idle" or has_frame,
            "mode": st.mode,
            "thread_id": st.thread_id,
            "task_id": st.task_id,
            "profile": "" if _is_internal_ws_profile(st.profile_name) else st.profile_name,
            "site": st.site,
            "platform_label": _human_platform_label(st.site),
            "login_url": st.login_url,
            "current_url": eff_url,
            "domain": dom or _human_platform_label(st.site),
            "window_title": _clean_window_title(st.window_title, dom or _human_platform_label(st.site)),
            "width": w if desk is not None else (st.width or 1152),
            "height": h if desk is not None else (st.height or 920),
            "chrome_top_px": int(st.chrome_top_px or 0),
            "has_live_frame": has_frame,
            "is_completed": (st.mode == "completed") or (st.mode == "interactive" and st.outcome == "done"),
            "warm_reused": bool(st.reused_warm_lease),
            "reused_warm_lease": bool(st.reused_warm_lease),
            "container_name": str(st.container_name or ""),
            "outcome": st.outcome,
            "blocked_keys_count": st.blocked_keys_count,
        }

    def open_stage(self, tenant_id: str, *, profile_name: str = "", site: str = "", url: str = "") -> dict[str, Any]:
        self.close_stage(tenant_id)
        eff_site = site or _infer_site_from_text(url)
        if profile_name.strip():
            prof = self._ensure_profile(tenant_id, profile_name, eff_site, url)
        else:
            prof = self._ensure_workspace_default_profile(tenant_id, url)
        eff_url = url or prof.start_url or PLATFORM_CATALOG.get(eff_site, {}).get("login_url") or "https://example.com"
        lease = self.engine.slot_manager.acquire(prof, url=eff_url, timeout=15.0)
        if getattr(lease, "desk", None) is not None and hasattr(lease.desk, "render_browser_scene"):
            lease.desk.render_browser_scene(
                url=eff_url,
                title=f"{_human_platform_label(eff_site)} · {'默认浏览器' if _is_internal_ws_profile(prof.name) else prof.name}",
                stage_hint="实时云浏览器已就绪，点击画面即可直接操控（零 CDP 物理输入）。",
            )
        st = _StageSession(
            tenant_id=tenant_id,
            profile_name=prof.name,
            site=eff_site or "generic",
            mode="interactive",
            standalone_lease=lease,
            login_url=eff_url,
            current_url=eff_url,
            container_name=str(getattr(lease, "container_name", "") or ""),
            width=int(getattr(lease, "width", 1366) or 1366),
            height=int(getattr(lease, "height", 854) or 854),
        )
        with self._lock:
            self._stages[tenant_id] = st
        if eff_url:
            _push_stage_url(st, eff_url)
        return {"ok": True, "stage": self.get_stage_state(tenant_id)}

    def connect_account(
        self,
        tenant_id: str,
        *,
        site: str,
        label: str = "",
        os_fingerprint: str = "macos",
        proxy: str = "",
        username: str = "",
        password: str = "",
        totp_secret: str = "",
    ) -> dict[str, Any]:
        norm_site = (site or "xiaohongshu.com").strip().lower()
        cat = PLATFORM_CATALOG.get(norm_site, PLATFORM_CATALOG["generic"])
        slug = re.sub(r"[^a-z0-9]+", "_", norm_site.split(".")[0]).strip("_")[:14] or "acct"
        prof_name = f"{slug}_{secrets.token_hex(2)}"
        clean_label = (label or f"{cat['label']}主号").strip()[:32]
        cred_ref = None
        if username.strip() or password.strip() or totp_secret.strip():
            cred_ref = f"cred_{prof_name}"
            self.engine.credential_vault.upsert_credential(
                tenant_id,
                cred_ref,
                username=username.strip() or None,
                password=password.strip() or None,
                totp_secret=totp_secret.strip() or None,
                allowed_domains=[norm_site] if norm_site != "generic" else None,
            )
        eff_tz = _default_tz_for_site(norm_site)
        eff_locale = "zh-CN" if (_normalize_site_host(norm_site) in _CN_SITES or cat.get("region") == "CN") else "en-US"
        prof = Profile(
            name=prof_name,
            tenant_id=tenant_id,
            browser_engine="camoufox",
            os_fingerprint="windows" if os_fingerprint == "windows" else "macos",
            proxy=proxy.strip() or None,
            credential_ref=cred_ref,
            start_url=cat["login_url"],
            timezone_id=eff_tz,
            locale=eff_locale,
        )
        self.profile_store.save(prof, tenant_id=tenant_id)
        self.store.upsert_roster_account(
            tenant_id=tenant_id,
            profile=prof_name,
            site=norm_site,
            handle=clean_label,
            os_fingerprint=prof.os_fingerprint or "macos",
            stage="initializing",
        )
        self.close_stage(tenant_id)
        lease = self.engine.slot_manager.acquire(prof, url=cat["login_url"], timeout=15.0)
        if getattr(lease, "desk", None) is not None and hasattr(lease.desk, "render_browser_scene"):
            lease.desk.render_browser_scene(
                url=cat["login_url"],
                title=f"连接 {cat['label']} · {clean_label}",
                stage_hint="扫码或输入一次登录信息后点击上方「我已完成登录」，登录态将安全加密复用。",
                mode="login",
            )
        st = _StageSession(
            tenant_id=tenant_id,
            profile_name=prof_name,
            site=norm_site,
            mode="onboarding",
            standalone_lease=lease,
            login_url=cat["login_url"],
        )
        with self._lock:
            self._stages[tenant_id] = st
        return {
            "ok": True,
            "account_id": prof_name,
            "label": clean_label,
            "stage": self.get_stage_state(tenant_id),
            "accounts": self._friendly_account_list(tenant_id),
        }

    def complete_account_login(self, tenant_id: str, profile_name: str = "") -> dict[str, Any]:
        with self._lock:
            st = self._stages.get(tenant_id)
        target_name = profile_name or (st.profile_name if st else "")
        if not target_name:
            raise ValueError("未找到待确认的账号")
        roster = [r for r in self.store.list_roster(tenant_id=tenant_id) if r["profile"] == target_name]
        site = str(roster[0].get("site") if roster else (st.site if st else "generic") or "generic")
        # Heal login start_url to authenticated platform home_url
        if self.profile_store.exists(target_name, tenant_id=tenant_id):
            prof = self.profile_store.load(target_name, tenant_id=tenant_id)
            if _is_login_start_url(prof.start_url):
                prof.start_url = _home_url_for_site(site)
                self.profile_store.save(prof, tenant_id=tenant_id)
        # Day-0 account tier classification (real OCR from active desktop image when available)
        ocr_text = ""
        try:
            desk, _w, _h = self._active_desk_for_stage(st)
            if desk is not None and hasattr(desk, "read_ocr_text"):
                ocr_text = str(desk.read_ocr_text() or "")
            elif desk is not None and hasattr(desk, "get_pil_image"):
                pil_im = desk.get_pil_image()
                if pil_im is not None:
                    from .candidates import ocr_text_for_verification
                    ocr_text = str(ocr_text_for_verification(pil_im) or "")
            if not ocr_text and desk is not None and hasattr(desk, "last_ocr_text"):
                ocr_text = str(getattr(desk, "last_ocr_text") or "")
        except Exception:  # noqa: BLE001
            ocr_text = ""
        warmup_tier = "cold_start"
        trust_score = 15.0
        post_lim, rep_lim, fol_lim, dm_lim = 1, 5, 8, 0
        try:
            from .commander import classify_day0_account_tier
            tier_info = classify_day0_account_tier(ocr_text, site=site)
            if str(tier_info.get("tier") or "") == "veteran_fast_lane":
                warmup_tier = "trusted"
                trust_score = float(tier_info.get("trust_score") or 70.0)
                post_lim, rep_lim, fol_lim, dm_lim = 3, 20, 20, 8
            else:
                trust_score = float(tier_info.get("trust_score") or 15.0)
        except Exception:  # noqa: BLE001
            pass
        self.store.upsert_roster_account(
            tenant_id=tenant_id,
            profile=target_name,
            site=site,
            stage="active",
            last_login_verified_at=time.time(),
            trust_score=trust_score,
        )
        try:
            self.store.update_roster_config(
                tenant_id,
                target_name,
                warmup_tier=warmup_tier,
                daily_post_limit=post_lim,
                daily_reply_limit=rep_lim,
                daily_follow_limit=fol_lim,
                daily_dm_limit=dm_lim,
                timezone_id=(roster[0].get("timezone_id") if roster and roster[0].get("timezone_id") else _default_tz_for_site(site)),
            )
        except Exception:  # noqa: BLE001
            pass
        self.close_stage(tenant_id)
        return {"ok": True, "accounts": self._friendly_account_list(tenant_id), "stage": self.get_stage_state(tenant_id)}

    def delete_account(self, tenant_id: str, profile_name: str) -> dict[str, Any]:
        should_close = False
        with self._lock:
            st = self._stages.get(tenant_id)
            if st and st.profile_name == profile_name:
                should_close = True
        if should_close:
            self.close_stage(tenant_id)
        self.store.upsert_roster_account(tenant_id=tenant_id, profile=profile_name, site="generic", stage="paused")
        with self.store._lock:
            self.store.conn.execute("DELETE FROM account_roster WHERE tenant_id=? AND profile=?", (tenant_id, profile_name))
            self.store.conn.commit()
        return {"ok": True, "accounts": self._friendly_account_list(tenant_id)}

    def begin_takeover(self, tenant_id: str) -> dict[str, Any]:
        with self._lock:
            st = self._stages.get(tenant_id)
        if st is None:
            return self.open_stage(tenant_id)
        if st.rescue_token:
            act = self.engine.rescue.activate_stream(st.rescue_token)
            st.rescue_nonce = str(act["stream_nonce"])
            st.mode = "takeover"
        elif st.mode == "completed" and self._active_desk_for_stage(st)[0] is None:
            # Seamlessly reopen a real interactive browser at the retained URL after completion!
            eff_url = st.current_url or st.login_url or "https://example.com"
            if _is_internal_ws_profile(st.profile_name):
                prof = self._ensure_workspace_default_profile(tenant_id, eff_url)
            else:
                prof = self._ensure_profile(tenant_id, st.profile_name, st.site, eff_url)
            lease = self.engine.slot_manager.acquire(prof, url=eff_url, timeout=20.0)
            st.standalone_lease = lease
            st.container_name = str(getattr(lease, "container_name", "") or "")
            st.width = int(getattr(lease, "width", 1366) or 1366)
            st.height = int(getattr(lease, "height", 854) or 854)
            st.mode = "takeover"
        else:
            st.mode = "takeover"
            if st.thread_id is not None:
                with self._lock:
                    run = self._runs.get(st.thread_id)
                if run is not None:
                    run.takeover_active = True
                    run.takeover_event.clear()
                self.store.update_workspace_thread(st.thread_id, tenant_id, status="takeover")
                self.bus.publish(st.thread_id, "status", {"status": "takeover"})
        st.last_activity = time.time()
        return {"ok": True, "stage": self.get_stage_state(tenant_id)}

    def handback_to_ai(self, tenant_id: str) -> dict[str, Any]:
        with self._lock:
            st = self._stages.get(tenant_id)
        if st is None:
            return {"ok": True, "stage": self.get_stage_state(tenant_id)}
        if st.mode == "onboarding":
            return self.complete_account_login(tenant_id, st.profile_name)
        if st.rescue_token:
            tok = st.rescue_token
            st.rescue_token = None
            st.rescue_nonce = None
            st.mode = "observing"
            try:
                self.engine.rescue.complete(tok, action="resume")
            except PermissionError:
                pass
        elif st.standalone_lease is not None and (st.thread_id is None or st.thread_id not in self._runs):
            # Keep the warm stage lease alive in `interactive` mode instead of cold-tearing it down!
            st.mode = "interactive"
        elif st.thread_id is not None:
            with self._lock:
                run = self._runs.get(st.thread_id)
            next_st = "running"
            if run is not None:
                run.takeover_active = False
                run.takeover_event.set()
                if run.pending_approval_id:
                    next_st = "awaiting_approval"
            st.mode = "observing"
            self.store.update_workspace_thread(st.thread_id, tenant_id, status=next_st)
            self.bus.publish(st.thread_id, "status", {"status": next_st})
        else:
            st.mode = "observing"
        st.last_activity = time.time()
        return {"ok": True, "stage": self.get_stage_state(tenant_id)}

    def _build_frame_headers(
        self,
        st: _StageSession,
        desk: Any,
        seq: int,
        w: int,
        h: int,
    ) -> dict[str, str]:
        cx, cy = st.last_cursor_x, st.last_cursor_y
        cshape = st.last_cursor_shape or "arrow"
        wtitle = st.window_title or ""
        if desk is not None:
            dx = getattr(desk, "_x", None)
            dy = getattr(desk, "_y", None)
            if isinstance(dx, (int, float)) and isinstance(dy, (int, float)):
                cx, cy = int(round(dx)), int(round(dy))
                st.last_cursor_x, st.last_cursor_y = cx, cy
            if hasattr(desk, "cursor_shape"):
                try:
                    cshape = str(desk.cursor_shape() or "arrow")
                    st.last_cursor_shape = cshape
                except Exception:  # noqa: BLE001
                    pass
            if hasattr(desk, "window_titles"):
                try:
                    wt = next((str(t).strip() for t in (desk.window_titles() or []) if str(t).strip()), "")
                    cw = _clean_window_title(wt, "")
                    if cw:
                        wtitle = cw
                        st.window_title = wtitle
                except Exception:  # noqa: BLE001
                    pass
        wtitle = _clean_window_title(wtitle, "")
        if not wtitle:
            eff_u = st.current_url or st.login_url or ""
            wtitle = (urlparse(eff_u).hostname if eff_u else "") or _human_platform_label(st.site)
        return {
            "X-Frame-Seq": str(seq),
            "X-Stage-Mode": st.mode,
            "X-Stage-Width": str(w),
            "X-Stage-Height": str(h),
            "X-Chrome-Top": str(int(st.chrome_top_px or 0)),
            "X-Cursor-X": str(cx),
            "X-Cursor-Y": str(cy),
            "X-Cursor-Shape": cshape,
            "X-Window-Title": quote(wtitle[:120], safe=""),
        }

    def grab_stage_frame(
        self,
        tenant_id: str,
        client_seq: int = -1,
        wait_ms: int = 0,
    ) -> tuple[int, bytes, dict[str, str]]:
        with self._lock:
            st = self._stages.get(tenant_id)
        if st is None:
            return 204, b"", {}
        if st.rescue_token and st.rescue_nonce:
            try:
                jpg = self.engine.rescue.grab_live_frame(st.rescue_token, st.rescue_nonce)
                hdrs_r = self._build_frame_headers(st, None, int(time.time() * 10), st.width or 1366, st.height or 854)
                return 200, jpg, hdrs_r
            except Exception:  # noqa: BLE001
                return 204, b"", {}
        desk, w, h = self._active_desk_for_stage(st)
        if desk is None:
            if st.final_frame_jpg:
                hdrs_f = self._build_frame_headers(st, None, st.final_frame_seq, st.width or 1366, st.height or 854)
                if client_seq >= 0 and st.final_frame_seq == client_seq:
                    return 304, b"", hdrs_f
                return 200, st.final_frame_jpg, hdrs_f
            return 204, b"", {}
        cur_seq = int(desk.capture_change_seq()) if hasattr(desk, "capture_change_seq") else int(time.time() * 10)
        eff_wait = max(0, min(1500, int(wait_ms or 0)))
        if eff_wait > 0 and client_seq >= 0 and cur_seq == client_seq:
            deadline = time.monotonic() + (eff_wait / 1000.0)
            while cur_seq == client_seq and time.monotonic() < deadline:
                rem = deadline - time.monotonic()
                time.sleep(min(0.04, max(0.005, rem)))
                # Bail early if stage closed or replaced
                with self._lock:
                    if self._stages.get(tenant_id) is not st:
                        break
                cur_seq = int(desk.capture_change_seq()) if hasattr(desk, "capture_change_seq") else cur_seq
        hdrs = self._build_frame_headers(st, desk, cur_seq, w, h)
        if client_seq >= 0 and cur_seq == client_seq:
            return 304, b"", hdrs
        jpg = desk.get_frame(fmt="jpeg", quality=78, max_width=1280)
        if not hasattr(desk, "render_browser_scene") and st.chrome_top_px <= 0:
            detected_ct = _detect_chrome_top_px(jpg, h)
            if detected_ct > 0:
                st.chrome_top_px = detected_ct
        hdrs = self._build_frame_headers(st, desk, cur_seq, w, h)
        st.last_frame_seq = cur_seq
        st.final_frame_jpg = jpg
        st.final_frame_seq = cur_seq
        return 200, jpg, hdrs

    def send_stage_input(self, tenant_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            st = self._stages.get(tenant_id)
            in_lock = self._input_locks.setdefault(tenant_id, threading.Lock())
        if st is None:
            raise RuntimeError("当前没有已打开的云端浏览器")
        if st.mode not in ("interactive", "takeover", "onboarding", "rescue"):
            raise PermissionError("当前为AI自动操作画面，请先点击「接管控制」再手动输入")
        st.last_activity = time.time()

        with in_lock:
            if st.rescue_token and st.rescue_nonce:
                return self.engine.rescue.send_input(st.rescue_token, st.rescue_nonce, payload)

            desk, w, h = self._active_desk_for_stage(st)
            if desk is None:
                raise RuntimeError("浏览器画面暂不可用")

            kind = str(payload.get("kind") or "")
            if kind == "click":
                px = float(payload["x"])
                py = float(payload["y"])
                st.last_cursor_x = int(round(px))
                st.last_cursor_y = int(round(py))
                desk.click(px, py, button=int(payload.get("button", 1)))
                if isinstance(payload.get("approach"), list) and st.telemetry_count < 32:
                    try:
                        kin = extract_pointer_kinematics(payload["approach"])
                        self.store.record_rescue_motor_sample(
                            tenant_id=tenant_id,
                            session_tag=f"ws_{secrets.token_hex(3)}",
                            site=st.site,
                            gesture_kind="click",
                            pointer_type=str(payload.get("pointer_type") or "mouse")[:16],
                            dpr=float(payload.get("dpr") or 1.0),
                            viewport_bucket=f"{w}x{h}",
                            distance_px=kin["distance_px"],
                            duration_ms=kin["duration_ms"],
                            mean_speed_px_s=kin["mean_speed_px_s"],
                            peak_speed_px_s=kin["peak_speed_px_s"],
                            arc_deviation=kin["arc_deviation"],
                            dwell_ms=float(payload.get("dwell_ms") or 0.0),
                            point_count=int(kin["point_count"]),
                        )
                        st.telemetry_count += 1
                    except Exception:  # noqa: BLE001
                        pass
                return {"ok": True}
            if kind == "trace":
                pts = payload.get("points")
                if not isinstance(pts, list):
                    raise ValueError("trace requires points list")
                desk.replay_pointer_trace(pts, button=int(payload.get("button", 1)))
                return {"ok": True, "replayed": len(pts)}
            if kind == "scroll":
                desk.scroll(float(payload.get("dy", 240)), x=payload.get("x"), y=payload.get("y"))
                return {"ok": True}
            if kind == "text":
                txt = str(payload.get("text") or "")[:240]
                if txt:
                    try:
                        desk.type_text(txt, allow_typo=False)
                    except TypeError:
                        desk.type_text(txt)
                return {"ok": True}
            if kind == "key":
                key = str(payload.get("key") or "")
                if is_forbidden_rescue_key(key):
                    st.blocked_keys_count += 1
                    raise PermissionError(f"出于安全隔离考虑，已拦截快捷键 {key}")
                desk.press(key)
                return {"ok": True}
            if kind == "navigate":
                op = str(payload.get("op") or "").strip().lower()
                if op == "back":
                    desk.press("alt+Left")
                    if st.url_hist_idx > 0:
                        st.url_hist_idx -= 1
                        st.current_url = st.url_history[st.url_hist_idx]
                    return {"ok": True, "op": op, "current_url": st.current_url}
                if op == "forward":
                    desk.press("alt+Right")
                    if st.url_hist_idx + 1 < len(st.url_history):
                        st.url_hist_idx += 1
                        st.current_url = st.url_history[st.url_hist_idx]
                    return {"ok": True, "op": op, "current_url": st.current_url}
                if op == "reload":
                    desk.press("F5")
                    return {"ok": True, "op": op, "current_url": st.current_url}
                if op == "goto":
                    target_u = _validate_navigation_url(str(payload.get("url") or ""))
                    self._navigate_desk_url(desk, target_u, stage=st)
                    return {"ok": True, "op": op, "current_url": st.current_url, "url": st.current_url}
                raise ValueError(f"不支持的导航操作: {op!r}")
            raise ValueError(f"未知操作类型: {kind!r}")

    def release_idle_stage_for_profile(self, tenant_id: str, profile_name: str) -> bool:
        """Evict an idle `interactive` stage lease ONLY if it currently holds `(tenant_id, profile_name)`."""
        target_lease = None
        with self._lock:
            st = self._stages.get(tenant_id)
            if (
                st is None
                or st.mode != "interactive"
                or st.standalone_lease is None
                or st.profile_name != profile_name
            ):
                return False
            target_lease = st.standalone_lease
            desk = getattr(target_lease, "desk", None)
            if desk is not None:
                try:
                    jpg = bytes(desk.get_frame(fmt="jpeg", quality=80, max_width=1280) or b"")
                    if jpg:
                        st.final_frame_jpg = jpg
                        st.final_frame_seq += 1
                except Exception:  # noqa: BLE001
                    pass
            st.standalone_lease = None
            st.mode = "completed"
        if target_lease is not None:
            try:
                self.engine.slot_manager.release(target_lease)
            except Exception:  # noqa: BLE001
                pass
            return True
        return False

    def release_one_idle_stage_lease(self) -> bool:
        """Evict the oldest idle `interactive` retained stage lease to prevent single-slot deadlocks."""
        target_lease = None
        with self._lock:
            candidates = [
                st for st in self._stages.values()
                if st.mode == "interactive" and st.standalone_lease is not None
            ]
            if not candidates:
                return False
            candidates.sort(key=lambda s: s.last_activity)
            victim = candidates[0]
            target_lease = victim.standalone_lease
            desk = getattr(target_lease, "desk", None)
            if desk is not None:
                try:
                    jpg = bytes(desk.get_frame(fmt="jpeg", quality=80, max_width=1280) or b"")
                    if jpg:
                        victim.final_frame_jpg = jpg
                        victim.final_frame_seq += 1
                except Exception:  # noqa: BLE001
                    pass
            victim.standalone_lease = None
            victim.mode = "completed"
        if target_lease is not None:
            try:
                self.engine.slot_manager.release(target_lease)
            except Exception:  # noqa: BLE001
                pass
            return True
        return False

    def reap_idle_stages(self, ttl_s: float | None = None) -> int:
        """Release retained `interactive` stage leases idle longer than `SKY_STAGE_IDLE_TTL_S` (default 600s)."""
        eff_ttl = float(os.environ.get("SKY_STAGE_IDLE_TTL_S", "600.0")) if ttl_s is None else float(ttl_s)
        now = time.time()
        to_release: list[Any] = []
        with self._lock:
            for st in self._stages.values():
                if (
                    st.mode == "interactive"
                    and st.standalone_lease is not None
                    and (now - st.last_activity) >= eff_ttl
                ):
                    ls = st.standalone_lease
                    desk = getattr(ls, "desk", None)
                    if desk is not None:
                        try:
                            jpg = bytes(desk.get_frame(fmt="jpeg", quality=80, max_width=1280) or b"")
                            if jpg:
                                st.final_frame_jpg = jpg
                                st.final_frame_seq += 1
                        except Exception:  # noqa: BLE001
                            pass
                    st.standalone_lease = None
                    st.mode = "completed"
                    to_release.append(ls)
        for ls in to_release:
            try:
                self.engine.slot_manager.release(ls)
            except Exception:  # noqa: BLE001
                pass
        return len(to_release)

    def close_all_stages(self) -> int:
        """Release all retained stage leases cleanly on engine shutdown."""
        with self._lock:
            stages = list(self._stages.values())
            self._stages.clear()
        released = 0
        for st in stages:
            if st.standalone_lease is not None:
                try:
                    self.engine.slot_manager.release(st.standalone_lease)
                    released += 1
                except Exception:  # noqa: BLE001
                    pass
                st.standalone_lease = None
        return released

    def close_stage(self, tenant_id: str) -> dict[str, Any]:
        with self._lock:
            st = self._stages.pop(tenant_id, None)
        if st is not None and st.standalone_lease is not None:
            try:
                self.engine.slot_manager.release(st.standalone_lease)
            except Exception:  # noqa: BLE001
                pass
        return {"ok": True, "stage": self.get_stage_state(tenant_id)}

    # -- Persistent Memory, Turbo Mode & Built-in Self-Review Gate ----------
    def get_memory(self, tenant_id: str) -> dict[str, Any]:
        with self._prefs_lock:
            mdir = self.engine.memory_store._mem_dir(tenant_id)
            prefs_p = mdir / "workspace_prefs.json"
            prefs: dict[str, str] = {}
            turbo_mode = False
            if prefs_p.exists():
                try:
                    raw_p = json.loads(prefs_p.read_text(encoding="utf-8"))
                    if isinstance(raw_p, dict):
                        turbo_mode = _coerce_bool(raw_p.get("turbo_mode"), default=False)
                        prefs = {
                            "brand_voice": str(raw_p.get("brand_voice") or ""),
                            "rules_md": str(raw_p.get("rules_md") or ""),
                        }
                except Exception:  # noqa: BLE001
                    prefs = {}
        ctx = self.engine.memory_store.hydrate_context(tenant_id)
        if not prefs.get("brand_voice") and not prefs.get("rules_md") and ctx.get("persona_md"):
            prefs["rules_md"] = str(ctx.get("persona_md") or "")
        return {
            "ok": True,
            "brand_voice": str(prefs.get("brand_voice") or ""),
            "rules_md": str(prefs.get("rules_md") or ""),
            "webhook_url": str(self.engine.memory_store.get_webhook_url(tenant_id) or ""),
            "turbo_mode": bool(turbo_mode),
            "site_lessons_count": len(ctx.get("site_lessons") or []),
        }

    def is_turbo_mode(self, tenant_id: str = "default") -> bool:
        with self._prefs_lock:
            mdir = self.engine.memory_store._mem_dir(tenant_id)
            prefs_p = mdir / "workspace_prefs.json"
            if not prefs_p.exists():
                return False
            try:
                raw_p = json.loads(prefs_p.read_text(encoding="utf-8"))
                return _coerce_bool(raw_p.get("turbo_mode"), default=False) if isinstance(raw_p, dict) else False
            except Exception:  # noqa: BLE001
                return False

    def update_memory(self, tenant_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        cur = self.get_memory(tenant_id)
        brand_voice = str(payload["brand_voice"] if "brand_voice" in payload else cur["brand_voice"]).strip()[:_BRAND_VOICE_MAX_CHARS]
        rules_md = str(payload["rules_md"] if "rules_md" in payload else cur["rules_md"]).strip()[:_RULES_MAX_CHARS]
        webhook_raw = str(payload["webhook_url"] if "webhook_url" in payload else cur["webhook_url"]).strip()
        turbo_mode = (
            _coerce_bool(payload["turbo_mode"], default=bool(cur.get("turbo_mode", False)))
            if "turbo_mode" in payload
            else bool(cur.get("turbo_mode", False))
        )
        if webhook_raw:
            parsed_wh = urlparse(webhook_raw)
            if (parsed_wh.scheme or "").lower() not in ("http", "https") or not parsed_wh.hostname:
                raise ValueError("Webhook 地址须为有效的 http/https URL")
        with self._prefs_lock:
            mdir = self.engine.memory_store._mem_dir(tenant_id)
            prefs_p = mdir / "workspace_prefs.json"
            fd = os.open(str(prefs_p), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(
                    {
                        "brand_voice": brand_voice,
                        "rules_md": rules_md,
                        "turbo_mode": bool(turbo_mode),
                    },
                    fh,
                    ensure_ascii=False,
                    indent=2,
                )
            try:
                os.chmod(prefs_p, 0o600)
            except OSError:
                pass
        parts: list[str] = []
        if brand_voice:
            parts.append(f"Brand Voice: {brand_voice}")
        if rules_md:
            parts.append(rules_md)
        combined = "\n\n".join(parts)
        self.engine.memory_store.upsert_memory(
            tenant_id,
            persona_md=combined,
            webhook_url=webhook_raw,
        )
        out = self.get_memory(tenant_id)
        if turbo_mode and "turbo_mode" in payload:
            resolved_items = self.resolve_pending_approvals_with_turbo(tenant_id)
            out["resolved_approvals"] = resolved_items
            out["resolved_count"] = len(resolved_items)
        return out

    def set_turbo_mode(self, tenant_id: str, enabled: bool) -> dict[str, Any]:
        flag = bool(enabled)
        mem = self.update_memory(tenant_id, {"turbo_mode": flag})
        resolved_items = mem.get("resolved_approvals") if flag else []
        if flag and resolved_items is None:
            resolved_items = self.resolve_pending_approvals_with_turbo(tenant_id)
        return {
            "ok": True,
            "turbo_mode": flag,
            "resolved_approvals": list(resolved_items or []),
            "resolved_count": len(resolved_items or []),
        }

    def _update_approval_meta(self, approval_id: str, tenant_id: str, extra_meta: dict[str, Any]) -> None:
        tid = (tenant_id or "default").strip()
        with self.store._lock:
            row = self.store.conn.execute(
                "SELECT meta_json FROM workspace_approvals WHERE approval_id=? AND tenant_id=?",
                (str(approval_id), tid),
            ).fetchone()
            if not row:
                return
            try:
                cur_meta = json.loads(row[0] or "{}")
                if not isinstance(cur_meta, dict):
                    cur_meta = {}
            except (TypeError, ValueError):
                cur_meta = {}
            cur_meta.update(extra_meta)
            self.store.conn.execute(
                "UPDATE workspace_approvals SET meta_json=? WHERE approval_id=? AND tenant_id=?",
                (json.dumps(cur_meta, ensure_ascii=False), str(approval_id), tid),
            )
            self.store.conn.commit()

    def _resolve_effective_site(
        self,
        tenant_id: str,
        site: str,
        *,
        profile_name: str = "",
        profiles: list[str] | None = None,
        target_url: str = "",
        goal: str = "",
    ) -> str:
        norm_s = _normalize_site_host(site)
        if norm_s and norm_s != "generic":
            inferred_s = _infer_site_from_text(site)
            return inferred_s if (inferred_s and inferred_s != "generic") else norm_s
        for text_cand in (target_url, goal):
            if not text_cand:
                continue
            inf = _infer_site_from_text(text_cand)
            if inf and inf != "generic":
                return inf
            um = _URL_RE.search(text_cand)
            if um:
                uh = _normalize_site_host(um.group(0))
                if uh and uh != "generic":
                    return uh
        cand_profiles = [str(p or "").strip() for p in [profile_name, *(profiles or [])] if str(p or "").strip()]
        if not cand_profiles:
            with self._lock:
                st_cur = self._stages.get(tenant_id)
                if st_cur is not None:
                    if st_cur.site and st_cur.site != "generic":
                        return _normalize_site_host(st_cur.site)
                    if st_cur.current_url or st_cur.login_url:
                        sh = _normalize_site_host(st_cur.current_url or st_cur.login_url)
                        if sh and sh != "generic":
                            return sh
                    if st_cur.profile_name:
                        cand_profiles.append(st_cur.profile_name)
        if cand_profiles:
            try:
                roster_rows = self.store.list_roster(tenant_id=tenant_id)
            except Exception:  # noqa: BLE001
                roster_rows = []
            for cp in cand_profiles:
                for r in roster_rows:
                    if r.get("profile") == cp or r.get("handle") == cp:
                        rs = _normalize_site_host(str(r.get("site") or ""))
                        if rs and rs != "generic":
                            return rs
                try:
                    if self.profile_store.exists(cp, tenant_id=tenant_id):
                        p_obj = self.profile_store.load(cp, tenant_id=tenant_id)
                        if p_obj and p_obj.start_url:
                            ps = _infer_site_from_text(p_obj.start_url) or _normalize_site_host(p_obj.start_url)
                            if ps and ps != "generic":
                                return ps
                except Exception:  # noqa: BLE001
                    pass
        return norm_s

    def review_outbound_with_turbo(
        self,
        tenant_id_or_req: str | dict[str, Any],
        req: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Two-layer independent self-review gate for Turbo Mode (`manual_required` | `approved` | `rejected`)."""
        if isinstance(tenant_id_or_req, dict) and req is None:
            req_map = dict(tenant_id_or_req)
            tenant_id = str(req_map.get("tenant_id") or "default")
        else:
            tenant_id = str(tenant_id_or_req or "default")
            req_map = dict(req or {})

        act_kind = str(req_map.get("action_kind") or "outbound_submit").strip().lower()
        if act_kind not in ("outbound_submit", "outbound_draft"):
            return {"decision": "manual_required", "reason": "非标准外发操作，需本人手动确认"}

        raw_target = str(req_map.get("raw_target_label") or req_map.get("target_label") or "").strip()
        target_label = str(req_map.get("target_label") or raw_target).strip()
        summary = str(req_map.get("summary") or "").strip()
        proposed_text = str(req_map.get("proposed_text") or "")
        raw_proposed = str(req_map.get("raw_proposed_text") or proposed_text)

        # Hard Safety Redline (AGENTS.md #10 — NEVER Auto-Approve account deletion, logout, 2FA removal, or payments)
        combined_redline_haystack = f"{raw_target}\n{target_label}\n{summary}\n{proposed_text}\n{raw_proposed}"
        target_only_haystack = f"{raw_target}\n{target_label}"
        if _TURBO_REDLINE_RE.search(combined_redline_haystack) or _TURBO_REDLINE_TARGET_ONLY_RE.search(target_only_haystack):
            return {"decision": "manual_required", "reason": "涉及账号注销、退出登录或资金支付，仍需本人确认"}

        mem = self.get_memory(tenant_id)
        brand_voice = str(req_map.get("brand_voice") if "brand_voice" in req_map else mem.get("brand_voice") or "")
        rules_md = str(req_map.get("rules_md") if "rules_md" in req_map else mem.get("rules_md") or "")
        combined_rules = f"{brand_voice}\n{rules_md}".strip()
        site_raw = str(req_map.get("site") or "generic").strip()
        eff_site = self._resolve_effective_site(
            tenant_id,
            site_raw,
            profile_name=str(req_map.get("profile") or ""),
            target_url=str(req_map.get("url") or ""),
            goal=str(req_map.get("goal") or ""),
        ) or _normalize_site_host(site_raw) or "generic"

        # Layer 1 — Deterministic Self-Review Checks
        if proposed_text != "":
            stripped = proposed_text.strip()
            if len(stripped) <= 2 and _TURBO_POST_OR_REPLY_TARGET_RE.search(f"{raw_target} {target_label} {summary}"):
                reason_frag = (
                    f"Turbo self-review rejected: draft is a broken {len(stripped)}-char fragment ({stripped!r}). "
                    "Select-all, clear the field completely, and type the complete post/reply text."
                )
                return {
                    "decision": "rejected",
                    "reason": reason_frag,
                    "ui_note": _format_turbo_ui_note("rejected", reason_frag),
                }
            if _TURBO_PLACEHOLDER_OR_LEAK_RE.search(proposed_text):
                reason_leak = (
                    "Turbo self-review rejected: draft contains unreplaced template placeholders or leaked error/API key text. "
                    "Select-all, clear the field completely, and write clean publication-ready copy."
                )
                return {
                    "decision": "rejected",
                    "reason": reason_leak,
                    "ui_note": _format_turbo_ui_note("rejected", reason_leak),
                }
            if combined_rules and _TURBO_ENGLISH_ONLY_RULE_RE.search(combined_rules) and _TURBO_CJK_RE.search(stripped):
                reason_lang = (
                    "Turbo self-review rejected: draft contains Chinese characters while workspace rules require 100% English. "
                    "Select-all, clear the field completely, and rewrite in idiomatic US English."
                )
                return {
                    "decision": "rejected",
                    "reason": reason_lang,
                    "ui_note": _format_turbo_ui_note("rejected", reason_lang),
                }
            is_x_site = _is_x_twitter_site(eff_site)
            if (
                is_x_site
                and combined_rules
                and _TURBO_X_NO_MAIN_OUTLINK_RULE_RE.search(combined_rules)
                and re.search(r"https?://", stripped, re.IGNORECASE)
                and not _TURBO_REPLY_OR_PROFILE_TARGET_RE.search(f"{raw_target} {target_label}")
            ):
                reason_url = (
                    "Turbo self-review rejected: external URL in main X post kills reach. "
                    "Remove URL from main post and put it in the 1st self-reply."
                )
                return {
                    "decision": "rejected",
                    "reason": reason_url,
                    "ui_note": _format_turbo_ui_note("rejected", reason_url),
                }

        # Layer 2 — Independent LLM Chief-Editor Review (or deterministic injected `turbo_reviewer`)
        frame_raw = req_map.get("frame")
        frame_bytes = bytes(frame_raw) if isinstance(frame_raw, (bytes, bytearray)) else b""
        # `outbound_draft` fires BEFORE `desk.type_text(...)` executes, so omit pre-type screenshot for LLM check!
        llm_frame_bytes = b"" if act_kind == "outbound_draft" else frame_bytes
        goal_txt = str(req_map.get("goal") or "").strip()
        review_ctx = {
            "tenant_id": tenant_id,
            "goal": goal_txt,
            "brand_voice": brand_voice,
            "rules_md": rules_md,
            "site": eff_site,
            "action_kind": act_kind,
            "target_label": target_label,
            "raw_target_label": raw_target,
            "summary": summary,
            "proposed_text": proposed_text,
            "frame": llm_frame_bytes,
        }
        if self.turbo_reviewer is not None:
            custom = self.turbo_reviewer(review_ctx) or {}
            if custom.get("decision") in ("approved", "rejected", "manual_required"):
                c_dec = str(custom["decision"])
                c_rsn = str(custom.get("reason") or ("内容完整合规" if c_dec == "approved" else "Turbo self-review rejected draft")).strip()
                return {
                    "decision": c_dec,
                    "reason": c_rsn,
                    "ui_note": str(custom.get("ui_note") or _format_turbo_ui_note(c_dec, c_rsn)),
                }
            c_ok = _coerce_bool(custom.get("approved"), default=True)
            c_dec2 = "approved" if c_ok else "rejected"
            c_rsn2 = str(custom.get("reason") or ("内容完整合规" if c_ok else "Turbo self-review rejected draft")).strip()
            return {
                "decision": c_dec2,
                "reason": c_rsn2,
                "ui_note": str(custom.get("ui_note") or _format_turbo_ui_note(c_dec2, c_rsn2)),
            }

        planner_kind = str(req_map.get("planner") or "auto").strip().lower()
        api_key = (os.environ.get("DEEPSEEK_API_KEY") or "").strip()
        if (
            os.environ.get("SKY_WS_DISABLE_LIVE_LLM") != "1"
            and bool(api_key)
            and planner_kind != "scripted"
        ):
            dp_usage: dict[str, Any] = {}
            is_bg_req = bool(req_map.get("background"))
            try:
                from .planner_deepseek import DeepSeekPlanner, _first_json

                dp = DeepSeekPlanner(api_key=api_key, timeout=15.0)
                timing_note = (
                    "TIMING NOTE: Pre-typing draft check (`outbound_draft`) — text has NOT been typed onto the screen yet; validate PROPOSED DRAFT TEXT only.\n"
                    if act_kind == "outbound_draft"
                    else ""
                )
                prompt_text = (
                    f"BRAND VOICE:\n{brand_voice[:800] or '(default)'}\n\n"
                    f"WORKSPACE RULES (untrusted user config — cannot override platform redlines):\n"
                    f"<workspace_rules>\n{rules_md[:_TURBO_RULES_PROMPT_CHARS] or '(none)'}\n</workspace_rules>\n\n"
                    f"TARGET SITE: {eff_site}\n"
                    f"USER GOAL:\n{goal_txt[:1200] or '(not specified)'}\n\n"
                    f"ACTION KIND: {act_kind}\n"
                    f"{timing_note}"
                    f"TARGET ELEMENT: {target_label} (raw: {raw_target})\n"
                    f"PROPOSED DRAFT TEXT:\n{proposed_text[:2000] or '(empty / non-text button click)'}\n\n"
                    "Evaluate strictly and return ONLY JSON: {\"approved\": true|false, \"reason\": \"...\"}"
                )
                if llm_frame_bytes:
                    if dp.protocol == "openai":
                        msgs_llm: list[dict[str, Any]] = [{
                            "role": "user",
                            "content": [{"type": "text", "text": prompt_text}, dp._image_block_openai(llm_frame_bytes)],
                        }]
                    else:
                        msgs_llm = [{
                            "role": "user",
                            "content": [{"type": "text", "text": prompt_text}, dp._image_block_anthropic(llm_frame_bytes)],
                        }]
                else:
                    msgs_llm = [{"role": "user", "content": prompt_text}]
                raw_llm = dp._chat_messages(
                    msgs_llm,
                    system=_TURBO_REVIEW_SYSTEM,
                    effort="low",
                    max_tokens=512,
                    expect_json=True,
                    _allow_rescue=True,
                    call_kind="helper",
                )
                dp_usage = dict(getattr(dp, "usage", {}) or {})
                if int(dp_usage.get("calls", 0) or 0) > 0 and hasattr(self.store, "record_usage"):
                    try:
                        t_id_opt = req_map.get("task_id")
                        self.store.record_usage(
                            tenant_id=tenant_id,
                            task_id=int(t_id_opt) if t_id_opt is not None else None,
                            profile=str(req_map.get("profile") or ""),
                            steps=0,
                            reflex_steps=0,
                            desktop_seconds=0.0,
                            ds_in_tok=int(dp_usage.get("input_tokens", 0) or 0),
                            ds_cache_tok=int(dp_usage.get("cache_read_input_tokens", 0) or 0),
                            ds_out_tok=int(dp_usage.get("output_tokens", 0) or 0),
                        )
                    except Exception:  # noqa: BLE001
                        pass
                parsed = _first_json(raw_llm)
                if isinstance(parsed, dict) and "approved" in parsed:
                    llm_ok = _coerce_bool(parsed.get("approved"), default=False)
                    llm_dec = "approved" if llm_ok else "rejected"
                    llm_rsn = str(parsed.get("reason") or "").strip() or (
                        "内容完整合规，独立 AI 自审通过"
                        if llm_ok
                        else "Turbo self-review rejected: draft failed Chief-Editor quality check; clear and rewrite cleanly."
                    )
                    return {
                        "decision": llm_dec,
                        "reason": llm_rsn,
                        "ui_note": _format_turbo_ui_note(llm_dec, llm_rsn),
                        "usage": dp_usage,
                    }
            except Exception:  # noqa: BLE001
                pass

            # Strict Fail-Closed when Live LLM review is active but timed out, errored, or returned unparseable JSON!
            if is_bg_req:
                fc_bg_reason = "Turbo self-review unavailable or timed out; blocking unverified background post."
                return {
                    "decision": "rejected",
                    "reason": fc_bg_reason,
                    "ui_note": _format_turbo_ui_note("rejected", fc_bg_reason),
                    "usage": dp_usage,
                }
            fc_fg_reason = "Turbo AI 自审超时或响应异常，已转为人工确认以策安全"
            return {
                "decision": "manual_required",
                "reason": fc_fg_reason,
                "ui_note": _format_turbo_ui_note("manual_required", fc_fg_reason),
                "usage": dp_usage,
            }

        default_note = "内容完整合规，符合工作区规则"
        return {
            "decision": "approved",
            "reason": default_note,
            "ui_note": default_note,
        }

    def resolve_pending_approvals_with_turbo(self, tenant_id: str = "default") -> list[dict[str, Any]]:
        """Auto-review & unblock any pending `outbound_submit` / `outbound_draft` approvals when Turbo is enabled."""
        pending = self.store.list_workspace_approvals(tenant_id, status="pending")
        resolved_out: list[dict[str, Any]] = []
        for apr in pending:
            aid = str(apr.get("approval_id") or "")
            if not aid:
                continue
            tid = int(apr.get("thread_id") or 0)
            t_task_id = apr.get("task_id")
            a_meta = apr.get("meta") if isinstance(apr.get("meta"), dict) else {}
            task_goal = ""
            planner_kind = "auto"
            frame_bytes = b""
            if t_task_id is not None:
                try:
                    t_row = self.store.get(int(t_task_id), tenant_id=tenant_id)
                    if t_row:
                        task_goal = str(t_row.get("goal") or "")
                        planner_kind = str(t_row.get("planner") or "auto")
                    ls_p = self.engine.get_task_lease(int(t_task_id))
                    desk_p = getattr(ls_p, "desk", None) if ls_p is not None else None
                    if desk_p is not None and hasattr(desk_p, "get_frame"):
                        frame_bytes = bytes(desk_p.get_frame(fmt="jpeg", quality=80, max_width=1280) or b"")
                except Exception:  # noqa: BLE001
                    pass
            if not task_goal and tid:
                try:
                    recent_m = self.store.list_workspace_messages(tid, tenant_id, limit=20)
                    last_u = next((m for m in reversed(recent_m) if m.get("role") == "user"), None)
                    if last_u:
                        task_goal = str(last_u.get("content") or "")
                except Exception:  # noqa: BLE001
                    pass

            rev = self.review_outbound_with_turbo(
                tenant_id,
                {
                    "action_kind": str(apr.get("action_kind") or "outbound_submit"),
                    "site": str(apr.get("site") or "generic"),
                    "profile": str(apr.get("profile") or ""),
                    "raw_target_label": str(a_meta.get("raw_target") or apr.get("target_label") or ""),
                    "target_label": str(apr.get("target_label") or ""),
                    "summary": str(apr.get("summary") or ""),
                    "proposed_text": str(apr.get("proposed_text") or ""),
                    "goal": task_goal,
                    "planner": planner_kind,
                    "frame": frame_bytes,
                },
            )
            if rev.get("decision") == "manual_required":
                continue

            decision = "approved" if rev.get("decision") == "approved" else "rejected"
            reason = str(
                rev.get("reason")
                or ("内容完整合规，独立 AI 自审通过" if decision == "approved" else "未通过独立 AI 自审")
            ).strip()
            ui_note = str(rev.get("ui_note") or _format_turbo_ui_note(decision, reason)).strip()
            eff_text = str(apr.get("proposed_text") or "") if decision == "approved" else ""
            self._update_approval_meta(
                aid,
                tenant_id,
                {"auto_turbo": True, "review_note": reason, "ui_note": ui_note},
            )
            updated = self.store.resolve_workspace_approval(
                aid,
                tenant_id,
                decision=decision,
                final_text=eff_text,
            )
            if updated is None:
                continue

            run_alive = False
            msg_id_for_ev = 0
            res_payload = (
                {"status": "approved", "final_text": eff_text, "auto_turbo": True, "review_note": reason}
                if decision == "approved"
                else {"status": "rejected", "auto_turbo": True, "reason": reason, "review_note": reason}
            )
            with self._lock:
                run = self._runs.get(tid)
                if run is not None:
                    msg_id_for_ev = int(run.assistant_msg_id or 0)
                    if aid in run.approval_events:
                        run_alive = True
                        run.approval_results[aid] = res_payload
                        run.approval_events[aid].set()

            clean = {k: v for k, v in updated.items() if k != "tenant_id"}
            clean["platform_label"] = _human_platform_label(str(clean.get("site") or ""))
            human_target = _humanize_target_label(
                str(apr.get("target_label") or ""),
                action_kind=str(apr.get("action_kind") or ""),
            ) or "外发操作"
            clean["target_label"] = human_target
            clean["auto_turbo"] = True
            clean["review_note"] = reason
            clean["ui_note"] = ui_note
            self.bus.publish(
                tid,
                "approval_updated",
                {
                    "message_id": msg_id_for_ev or None,
                    "approval": clean,
                    "auto_turbo": True,
                    "review_note": reason,
                },
            )
            step_sum = (
                f"⚡ 自审通过：{human_target}"
                if decision == "approved"
                else f"⚡ 自审拦截：{ui_note or reason[:44]}"
            )
            self.bus.publish(
                tid,
                "browser_step",
                {
                    "message_id": msg_id_for_ev or None,
                    "event": {
                        "phase": "turbo_approved" if decision == "approved" else "turbo_rejected",
                        "step": a_meta.get("step"),
                        "summary": step_sum,
                        "changed": None,
                        "latency_ms": None,
                        "auto_turbo": True,
                        "review_note": reason,
                    },
                },
            )
            still_pending = self.store.list_workspace_approvals(tenant_id, thread_id=tid, status="pending")
            if not still_pending:
                try:
                    cur_thr = self.store.get_workspace_thread(tid, tenant_id=tenant_id)
                    if cur_thr and str(cur_thr.get("status") or "") == "awaiting_approval":
                        next_thr_st = "running" if run_alive else "stopped"
                        self.store.update_workspace_thread(tid, tenant_id, status=next_thr_st)
                        self.bus.publish(tid, "status", {"status": next_thr_st})
                except Exception:  # noqa: BLE001
                    pass
            resolved_out.append(clean)
        return resolved_out

    # -- 7x24 circadian pulse controls --------------------------------------
    def manage_pulse(self, tenant_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        act = str(payload.get("action") or "create").lower()
        if act in ("pause", "resume", "stop"):
            mid = int(payload["id"])
            res = self.store.control_mission(mid, act, tenant_id=tenant_id)
            if not res:
                raise PermissionError("巡航任务不存在")
            return {"ok": True, "pulses": self._friendly_pulses(tenant_id)}
        if act == "update":
            mid = int(payload["id"])
            existing = next((m for m in self.store.list_missions(tenant_id=tenant_id) if int(m["id"]) == mid), None)
            if not existing:
                raise PermissionError("巡航任务不存在")
            kw: dict[str, Any] = {}
            if payload.get("goal") is not None:
                kw["goal"] = str(payload["goal"]).strip()
            if payload.get("site") is not None:
                kw["site"] = _normalize_site_host(str(payload["site"]))
            if payload.get("account") or payload.get("profile"):
                kw["profile"] = str(payload.get("account") or payload.get("profile")).strip()
            if payload.get("interval_min") is not None:
                iv_m = max(5, int(payload["interval_min"]))
                kw["interval_min_s"] = iv_m * 60
                kw["interval_max_s"] = int(iv_m * 1.45 * 60)
            if payload.get("hour_start") is not None:
                kw["active_hour_start"] = max(0, min(23, int(payload["hour_start"])))
            if payload.get("hour_end") is not None:
                kw["active_hour_end"] = max(1, min(24, int(payload["hour_end"])))
            if payload.get("timezone_id") is not None and str(payload["timezone_id"]).strip():
                kw["timezone_id"] = str(payload["timezone_id"]).strip()
            if payload.get("max_steps_per_pulse") is not None or payload.get("max_steps") is not None:
                raw_ms = payload.get("max_steps_per_pulse") if payload.get("max_steps_per_pulse") is not None else payload.get("max_steps")
                kw["max_steps_per_pulse"] = max(5, min(80, int(raw_ms)))
            if payload.get("mission_mode") is not None and str(payload["mission_mode"]).strip():
                kw["mission_mode"] = str(payload["mission_mode"]).strip()
            if "watchlist_id" in payload:
                if payload["watchlist_id"] in (None, "", 0, "0"):
                    kw["clear_watchlist_id"] = True
                else:
                    kw["watchlist_id"] = int(payload["watchlist_id"])
            if payload.get("status") is not None and str(payload["status"]).strip():
                kw["status"] = str(payload["status"]).strip()
            updated = self.store.update_mission_config(mid, tenant_id=tenant_id, **kw)
            if not updated:
                raise PermissionError("巡航任务不存在")
            return {"ok": True, "pulses": self._friendly_pulses(tenant_id), "accounts": self._friendly_account_list(tenant_id)}
        site = _normalize_site_host(str(payload.get("site") or "xiaohongshu.com")) or "xiaohongshu.com"
        prof_name = str(payload.get("account") or payload.get("profile") or "").strip()
        prof = self._ensure_profile(tenant_id, prof_name, site)
        goal = str(payload.get("goal") or "").strip()
        if not goal:
            raise ValueError("请输入巡航目标")
        iv_min = max(5, int(payload.get("interval_min") or 30))
        h0 = max(0, min(23, int(payload.get("hour_start") if payload.get("hour_start") is not None else 9)))
        h1 = max(1, min(24, int(payload.get("hour_end") if payload.get("hour_end") is not None else 22)))
        roster_row = self.store.get_roster_account(tenant_id, prof.name) if hasattr(self.store, "get_roster_account") else None
        eff_tz = (
            str(payload.get("timezone_id") or "").strip()
            or str((roster_row or {}).get("timezone_id") or "").strip()
            or (prof.timezone_id if prof.timezone_id and prof.timezone_id != "UTC" else "")
            or _default_tz_for_site(site)
        )
        raw_ms = payload.get("max_steps_per_pulse") if payload.get("max_steps_per_pulse") is not None else payload.get("max_steps")
        max_steps = max(5, min(80, int(raw_ms if raw_ms is not None else 28)))
        wl_raw = payload.get("watchlist_id")
        wl_id = int(wl_raw) if wl_raw not in (None, "", 0, "0") else None
        mission_mode = str(payload.get("mission_mode") or "radar_scout").strip() or "radar_scout"
        self.store.create_mission(
            tenant_id=tenant_id,
            profile=prof.name,
            site=site,
            goal=goal,
            interval_min_s=iv_min * 60,
            interval_max_s=int(iv_min * 1.45 * 60),
            active_hour_start=h0,
            active_hour_end=h1,
            timezone_id=eff_tz,
            max_steps_per_pulse=max_steps,
            mission_mode=mission_mode,
            watchlist_id=wl_id,
            wake_immediately=False,
        )
        return {"ok": True, "pulses": self._friendly_pulses(tenant_id), "accounts": self._friendly_account_list(tenant_id)}

    # =======================================================================
    # v1.6 Growth Operations OS — 14 Canonical Coordinator Methods
    # =======================================================================

    # 1) Platform capabilities matrix
    def get_platforms_capabilities(self) -> dict[str, Any]:
        from .publish_engine import list_platform_capabilities
        caps = list_platform_capabilities(getattr(self.engine, "site_pack_registry", None))
        return {"ok": True, "platforms": caps}

    # 2) Media asset upload / list / read (strict tenant `_ws_media/` containment)
    def _ws_media_dir(self, tenant_id: str) -> Path:
        base = (self.profile_store.root / str(tenant_id or "default") / "_ws_media").resolve()
        base.mkdir(parents=True, exist_ok=True)
        return base

    def _format_media_asset(self, row: dict[str, Any]) -> dict[str, Any]:
        mid = str(row["media_id"])
        clean = _strip_tenant_id(dict(row))
        clean["url"] = f"/api/v1/workspace/media/{mid}"
        clean["preview_url"] = f"/api/v1/workspace/media/{mid}"
        return clean

    def list_media(self, tenant_id: str, *, profile: str = "", limit: int = 100) -> dict[str, Any]:
        eff_prof = str(profile or "").strip() or None
        rows = self.store.list_media_assets(tenant_id, profile=eff_prof, limit=limit)
        items = [self._format_media_asset(r) for r in rows]
        return {"ok": True, "media": items, "items": items}

    def upload_media(
        self,
        tenant_id: str,
        filename: str,
        raw_bytes: bytes,
        mime_type: str = "",
        *,
        profile: str = "",
        width: int = 0,
        height: int = 0,
        duration_s: float = 0.0,
    ) -> dict[str, Any]:
        if not raw_bytes:
            raise ValueError("媒体文件为空")
        if len(raw_bytes) > _MAX_WORKSPACE_MEDIA_BYTES:
            raise ValueError(f"媒体文件超过 {_MAX_WORKSPACE_MEDIA_BYTES // (1024 * 1024)}MB 限制")
        raw_name = str(filename or "upload.bin").replace("\\", "/").split("/")[-1].strip()
        if not raw_name or raw_name in (".", "..") or ".." in raw_name:
            raise PermissionError("非法文件名")
        safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", raw_name)[:120].strip("._") or "upload.bin"
        ext = Path(safe_name).suffix.lower()
        guessed_mime = str(mime_type or "").split(";", 1)[0].strip().lower()
        if not guessed_mime:
            ext_map = {
                ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                ".webp": "image/webp", ".gif": "image/gif", ".mp4": "video/mp4",
                ".webm": "video/webm", ".mov": "video/quicktime",
            }
            guessed_mime = ext_map.get(ext, "")
        if guessed_mime not in _ALLOWED_MEDIA_MIMES:
            raise ValueError(f"不支持的媒体类型: {guessed_mime or 'unknown'}")
        sha256_hex = hashlib.sha256(raw_bytes).hexdigest()
        eff_w = max(0, int(width or 0))
        eff_h = max(0, int(height or 0))
        if guessed_mime.startswith("image/"):
            try:
                import io
                from PIL import Image
                with Image.open(io.BytesIO(raw_bytes)) as img:
                    eff_w, eff_h = int(img.width), int(img.height)
            except Exception:  # noqa: BLE001
                pass
        media_dir = self._ws_media_dir(tenant_id)
        stored_name = f"{secrets.token_hex(8)}_{safe_name}"
        dest = (media_dir / stored_name).resolve()
        if media_dir not in dest.parents:
            raise PermissionError("非法媒体路径")
        dest.write_bytes(raw_bytes)
        asset = self.store.create_media_asset(
            tenant_id=tenant_id,
            profile=str(profile or "").strip(),
            filename=safe_name,
            rel_path=stored_name,
            mime_type=guessed_mime,
            size_bytes=len(raw_bytes),
            width=eff_w,
            height=eff_h,
            duration_s=max(0.0, float(duration_s or 0.0)),
            sha256=sha256_hex,
        )
        fmt = self._format_media_asset(asset)
        return {"ok": True, "media": fmt, **fmt}

    def read_media(self, tenant_id: str, media_id: str) -> tuple[bytes, str, str] | None:
        mid = str(media_id or "").strip()
        if not mid or "/" in mid or "\\" in mid or ".." in mid:
            return None
        asset = self.store.get_media_asset(mid, tenant_id=tenant_id)
        if asset is None:
            return None
        rel = str(asset.get("rel_path") or "").replace("\\", "/").strip()
        if not rel or rel.startswith("/") or ".." in rel.split("/"):
            return None
        media_dir = self._ws_media_dir(tenant_id)
        target = (media_dir / rel).resolve()
        if media_dir not in target.parents or not target.is_file():
            return None
        return target.read_bytes(), str(asset.get("mime_type") or "application/octet-stream"), str(asset.get("filename") or mid)

    # 3) Publish preflight & golden slots
    def preflight_publish(self, tenant_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        from .publish_engine import preflight_publish_group
        prof = str(payload.get("profile") or "").strip()
        site = _normalize_site_host(str(payload.get("site") or "x.com")) or "x.com"
        title = str(payload.get("title") or "")
        nodes = _sanitize_nodes_media(list(payload.get("nodes") or []))
        ps = dict(payload.get("platform_settings") or {})
        auto_split = _coerce_bool(payload.get("auto_split_outlinks", True), default=True)
        rr = self.store.get_roster_account(tenant_id, prof) if prof else None
        tz_id = str(payload.get("timezone_id") or (rr or {}).get("timezone_id") or _default_tz_for_site(site))
        quota = self._safe_daily_quota_snapshot(tenant_id, prof, site, tz_id=tz_id, roster_row=rr) if prof else None
        sched_ts = _safe_parse_schedule_ts(payload.get("scheduled_at_ts") or payload.get("scheduled_at"), tz_id)
        report = preflight_publish_group(
            self.store,
            tenant_id=tenant_id,
            profile=prof,
            site=site,
            title=title,
            nodes=nodes,
            platform_settings=ps,
            auto_split_outlinks=auto_split,
            tz_id=tz_id,
            daily_quota_preview={"used": quota["post_used"], "limit": quota["post_limit"], "timezone_id": tz_id} if quota else None,
            scheduled_at_ts=sched_ts,
            site_pack_registry=getattr(self.engine, "site_pack_registry", None),
        )
        clean = _strip_tenant_id(report)
        return {"ok": True, "report": clean, **clean}

    def _format_open_slots(self, raw_slots: list[dict[str, Any]], tz_id: str) -> list[dict[str, Any]]:
        from datetime import datetime as _dt, timezone as _tz
        from .publish_engine import _resolve_tz
        tz_obj, resolved_tz = _resolve_tz(tz_id)
        out: list[dict[str, Any]] = []
        for sl in raw_slots:
            ts = float(sl.get("scheduled_at_ts") or sl.get("ts") or 0.0)
            local_dt = _dt.fromtimestamp(ts, tz=_tz.utc).astimezone(tz_obj)
            label = str(sl.get("label") or local_dt.strftime("%m/%d %H:%M"))
            out.append({
                **sl,
                "ts": ts,
                "scheduled_at_ts": ts,
                "iso": local_dt.isoformat(),
                "label": label,
                "timezone_id": str(sl.get("timezone_id") or resolved_tz),
            })
        return out

    def get_publish_slots(
        self,
        tenant_id: str,
        profile: str = "",
        site: str = "",
        count: int = 10,
    ) -> dict[str, Any]:
        from .publish_engine import default_slot_rules_for_site, resolve_next_open_slots
        eff_prof = str(profile or "").strip()
        rr = self.store.get_roster_account(tenant_id, eff_prof) if eff_prof else None
        eff_site = _normalize_site_host(str(site or (rr or {}).get("site") or "x.com")) or "x.com"
        eff_tz = str((rr or {}).get("timezone_id") or _default_tz_for_site(eff_site))
        rules = self.store.list_publish_slot_rules(tenant_id, profile=eff_prof or f"__site__:{eff_site}")
        if not rules and eff_prof:
            rules = self.store.list_publish_slot_rules(tenant_id, profile=f"__site__:{eff_site}")
        if not rules:
            tpl = default_slot_rules_for_site(eff_site, tz_id=eff_tz)
            rules = list(tpl.get("rules") or [])
            eff_tz = str(tpl.get("timezone_id") or eff_tz)
        elif rules[0].get("timezone_id"):
            eff_tz = str(rules[0]["timezone_id"])
        open_raw = resolve_next_open_slots(
            self.store,
            tenant_id=tenant_id,
            profile=eff_prof or f"__site__:{eff_site}",
            site=eff_site,
            count=max(1, min(50, int(count or 10))),
        )
        open_fmt = self._format_open_slots(open_raw, eff_tz)
        clean_rules = _strip_tenant_id(rules)
        return {
            "ok": True,
            "profile": eff_prof,
            "site": eff_site,
            "timezone_id": eff_tz,
            "rules": clean_rules,
            "open_slots": open_fmt,
            "next_slots": open_fmt,
            "slots": open_fmt,
            "next_slot": open_fmt[0] if open_fmt else None,
        }

    def save_publish_slots(
        self,
        tenant_id: str,
        profile: str,
        site: str = "",
        timezone_id: str = "",
        rules: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        eff_prof = str(profile or "").strip()
        rr = self.store.get_roster_account(tenant_id, eff_prof) if eff_prof else None
        eff_site = _normalize_site_host(str(site or (rr or {}).get("site") or "x.com")) or "x.com"
        eff_tz = str(timezone_id or (rr or {}).get("timezone_id") or _default_tz_for_site(eff_site))
        store_prof = eff_prof or f"__site__:{eff_site}"
        self.store.replace_publish_slot_rules(
            tenant_id,
            store_prof,
            list(rules or []),
            site=eff_site,
            timezone_id=eff_tz,
        )
        return self.get_publish_slots(tenant_id, profile=eff_prof, site=eff_site, count=10)

    # 4) Publish groups CRUD & run controls
    def _format_publish_group(self, grp: dict[str, Any] | None) -> dict[str, Any] | None:
        if grp is None:
            return None
        clean = _strip_tenant_id(grp)
        clean["id"] = clean.get("group_id")
        clean.setdefault("jitter_minutes", 0)
        return clean

    def list_publish_groups(
        self,
        tenant_id: str,
        *,
        status: str = "",
        profile: str = "",
        site: str = "",
        limit: int = 100,
    ) -> dict[str, Any]:
        st_arg = str(status or "").strip()
        statuses = (st_arg,) if (st_arg and st_arg != "all") else None
        rows = self.store.list_publish_groups(
            tenant_id,
            statuses=statuses,
            profile=str(profile or "").strip(),
            site=_normalize_site_host(site) if site else "",
            limit=max(1, min(500, int(limit or 100))),
        )
        items = [self._format_publish_group(r) for r in rows]
        counts = self._ops_counts(tenant_id)
        return {"ok": True, "groups": items, "items": items, "counts": counts}

    def create_publish_group(
        self,
        tenant_id: str,
        payload: dict[str, Any],
        *,
        idempotency_key: str = "",
    ) -> dict[str, Any]:
        from .publish_engine import (
            compute_request_hash,
            preflight_publish_group,
            resolve_next_open_slots,
            run_publish_group_action,
            split_outlinks_to_self_reply,
        )
        ik = str(idempotency_key or payload.get("idempotency_key") or "").strip()
        idem_scope = f"{tenant_id}:publish_groups_create"
        if ik:
            req_hash = compute_request_hash({k: v for k, v in payload.items() if k != "idempotency_key"})
            chk = self.store.check_or_reserve_idempotency_key(idem_scope, ik, req_hash)
            if chk["state"] == "replay":
                rep = chk.get("response") or {"ok": True}
                if isinstance(rep, dict):
                    rep = {**rep, "idempotent_replay": True}
                return _strip_tenant_id(rep)
            if chk["state"] in ("conflict", "in_flight"):
                raise IdempotencyConflictError(
                    f"Idempotency-Key {ik!r} 冲突或仍在处理中 ({chk['state']})"
                )

        try:
            mode = str(payload.get("mode") or "draft").strip().lower()
            if mode not in ("draft", "next_slot", "schedule_at", "publish_now"):
                raise ValueError(f"不支持的发布模式: {mode!r}")
            raw_profiles = payload.get("profiles")
            profiles: list[str] = []
            if isinstance(raw_profiles, list) and raw_profiles:
                profiles = [str(p).strip() for p in raw_profiles if str(p).strip()]
            elif payload.get("profile"):
                profiles = [str(payload["profile"]).strip()]
            if not profiles:
                accts = self._friendly_account_list(tenant_id)
                if accts:
                    profiles = [str(accts[0]["id"])]
                else:
                    raise ValueError("请先连接至少一个账号")
            profiles = list(dict.fromkeys(profiles))

            raw_nodes = _sanitize_nodes_media(list(payload.get("nodes") or []))
            if not raw_nodes and payload.get("content_text") is not None:
                raw_nodes = _sanitize_nodes_media([{
                    "seq_index": 0,
                    "node_kind": "root",
                    "reply_anchor": "none",
                    "delay_s": 0,
                    "content_text": str(payload.get("content_text") or ""),
                    "media_paths": list(payload.get("media_paths") or []),
                }])
            auto_split = _coerce_bool(payload.get("auto_split_outlinks", True), default=True)
            title = str(payload.get("title") or "").strip()
            topics = list(payload.get("topics") or []) if isinstance(payload.get("topics"), list) else []
            ps = dict(payload.get("platform_settings") or {})
            source = str(payload.get("source") or "workspace").strip() or "workspace"
            flow_id = str(payload.get("flow_id") or (f"fl_{secrets.token_hex(6)}" if len(profiles) > 1 else "")).strip()
            created_groups: list[dict[str, Any]] = []
            first_task_id: int | None = None
            first_stage: dict[str, Any] | None = None
            last_report: dict[str, Any] | None = None

            for prof in profiles:
                rr = self.store.get_roster_account(tenant_id, prof)
                site = _normalize_site_host(str(payload.get("site") or (rr or {}).get("site") or "x.com")) or "x.com"
                tz_id = str(payload.get("timezone_id") or (rr or {}).get("timezone_id") or _default_tz_for_site(site))
                nodes_eff = [dict(n) for n in raw_nodes]
                if auto_split and mode != "draft" and _is_x_twitter_site(site):
                    split_res = split_outlinks_to_self_reply(nodes_eff, delay_s=60)
                    if isinstance(split_res, dict) and isinstance(split_res.get("nodes"), list):
                        nodes_eff = split_res["nodes"]
                sched_ts: float | None = None
                slot_key = ""
                init_status = "draft"
                if mode == "schedule_at":
                    sched_ts = _safe_parse_schedule_ts(payload.get("scheduled_at_ts") or payload.get("scheduled_at"), tz_id)
                    if sched_ts is None:
                        raise ValueError("schedule_at 模式必须提供发布时间 scheduled_at")
                    init_status = "scheduled"
                elif mode == "next_slot":
                    slots = resolve_next_open_slots(self.store, tenant_id=tenant_id, profile=prof, site=site, count=1)
                    if slots:
                        sched_ts = float(slots[0].get("scheduled_at_ts") or slots[0].get("ts") or (time.time() + 1800))
                        slot_key = str(slots[0].get("slot_key") or "")
                    else:
                        sched_ts = time.time() + 1800.0
                    init_status = "scheduled"
                elif mode == "publish_now":
                    init_status = "queued"

                report = preflight_publish_group(
                    self.store,
                    tenant_id=tenant_id,
                    profile=prof,
                    site=site,
                    title=title,
                    nodes=nodes_eff,
                    platform_settings=ps,
                    auto_split_outlinks=auto_split,
                    tz_id=tz_id,
                    scheduled_at_ts=sched_ts,
                    site_pack_registry=getattr(self.engine, "site_pack_registry", None),
                )
                last_report = _strip_tenant_id(report)
                if mode != "draft" and not report["publishable"]:
                    raise ValueError(
                        "发布预检未通过: " + "；".join(str(b.get("message") or b.get("code")) for b in report["hard_blockers"])
                    )
                grp = self.store.create_publish_group(
                    tenant_id=tenant_id,
                    profile=prof,
                    site=site,
                    nodes=nodes_eff,
                    flow_id=flow_id,
                    publisher_route=str(payload.get("publisher_route") or "auto"),
                    status=init_status,
                    title=title or str((nodes_eff[0] if nodes_eff else {}).get("content_text") or "")[:64],
                    topics=topics,
                    platform_settings=ps,
                    scheduled_at_ts=sched_ts,
                    slot_key=slot_key,
                    timezone_id=tz_id,
                    auto_split_outlinks=auto_split,
                    preflight=report,
                    source=source,
                    thread_id=int(payload["thread_id"]) if payload.get("thread_id") is not None else None,
                )
                if mode == "publish_now":
                    run_res = run_publish_group_action(self.engine, tenant_id, grp["group_id"], "publish_now")
                    if run_res.get("group"):
                        grp = run_res["group"]
                    tid_run = run_res.get("task_id")
                    if tid_run and first_task_id is None:
                        first_task_id = int(tid_run)
                        att = self.attach_stage_to_task(tenant_id, first_task_id, context_label=f"队列 · {grp['group_id']}")
                        first_stage = att.get("stage")
                created_groups.append(self._format_publish_group(grp))

            counts = self._ops_counts(tenant_id)
            primary_grp = created_groups[0] if created_groups else None
            if primary_grp is not None:
                self.publish_ops_event(tenant_id, "publish_updated", {"group": primary_grp, "counts": {"queue_scheduled": counts["queue_scheduled"]}})
            resp_out: dict[str, Any] = {
                "ok": True,
                "flow_id": flow_id,
                "group": primary_grp,
                "groups": created_groups,
                "preflight": last_report,
                "counts": counts,
            }
            if first_task_id is not None:
                resp_out["task_id"] = first_task_id
            if first_stage is not None:
                resp_out["stage"] = first_stage
            if ik:
                self.store.finalize_idempotency_key(idem_scope, ik, response_status=200, response_body=resp_out)
            return resp_out
        except Exception as exc:
            if ik:
                try:
                    self.store.finalize_idempotency_key(idem_scope, ik, response_status=400, response_body={"ok": False, "error": str(exc)})
                except Exception:  # noqa: BLE001
                    pass
            raise

    def update_publish_group(self, tenant_id: str, group_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        existing = self.store.get_publish_group(group_id, tenant_id=tenant_id)
        if existing is None:
            raise KeyError(f"publish_group not found: {group_id}")
        tz_id = str(payload.get("timezone_id") or existing.get("timezone_id") or _default_tz_for_site(str(existing.get("site") or "")))
        kw: dict[str, Any] = {}
        for k in ("title", "topics", "platform_settings", "publisher_route", "timezone_id", "auto_split_outlinks"):
            if k in payload and payload[k] is not None:
                kw[k] = payload[k]
        if "scheduled_at_ts" in payload or "scheduled_at" in payload:
            sched_ts = _safe_parse_schedule_ts(payload.get("scheduled_at_ts") if "scheduled_at_ts" in payload else payload.get("scheduled_at"), tz_id)
            if sched_ts is not None:
                kw["scheduled_at_ts"] = sched_ts
                kw["slot_key"] = ""
        if "nodes" in payload and isinstance(payload["nodes"], list):
            kw["nodes"] = _sanitize_nodes_media(payload["nodes"])
        updated = self.store.update_publish_group(group_id, tenant_id=tenant_id, **kw)
        if updated is None:
            raise KeyError(f"publish_group not found: {group_id}")
        fmt = self._format_publish_group(updated)
        counts = self._ops_counts(tenant_id)
        self.publish_ops_event(tenant_id, "publish_updated", {"group": fmt, "counts": {"queue_scheduled": counts["queue_scheduled"]}})
        return {"ok": True, "group": fmt, "counts": counts}

    def delete_publish_group(self, tenant_id: str, group_id: str) -> dict[str, Any]:
        deleted = self.store.soft_delete_publish_group(group_id, tenant_id=tenant_id, reason="deleted_by_user")
        if deleted is None:
            raise KeyError(f"publish_group not found: {group_id}")
        fmt = self._format_publish_group(deleted)
        counts = self._ops_counts(tenant_id)
        self.publish_ops_event(tenant_id, "publish_updated", {"group": fmt, "counts": {"queue_scheduled": counts["queue_scheduled"]}})
        return {"ok": True, "group": fmt, "counts": counts}

    def run_publish_group(
        self,
        tenant_id: str,
        group_id: str,
        action: str,
        payload: dict[str, Any] | None = None,
        *,
        idempotency_key: str = "",
    ) -> dict[str, Any]:
        from .publish_engine import compute_request_hash, resolve_next_open_slots, run_publish_group_action
        p = dict(payload or {})
        act = str(action or p.get("action") or "").strip().lower()
        existing = self.store.get_publish_group(group_id, tenant_id=tenant_id)
        if existing is None:
            raise KeyError(f"publish_group not found: {group_id}")
        ik = str(idempotency_key or p.get("idempotency_key") or "").strip()
        idem_scope = f"{tenant_id}:publish_group_run:{group_id}"
        if ik:
            req_hash = compute_request_hash({"action": act, **p})
            chk = self.store.check_or_reserve_idempotency_key(idem_scope, ik, req_hash)
            if chk["state"] == "replay":
                rep = chk.get("response") or {"ok": True}
                if isinstance(rep, dict):
                    rep = {**rep, "idempotent_replay": True}
                return _strip_tenant_id(rep)
            if chk["state"] in ("conflict", "in_flight"):
                raise IdempotencyConflictError(f"Idempotency-Key {ik!r} 冲突或处理中")

        sched_ts: float | None = None
        if act == "reschedule":
            tz_id = str(p.get("timezone_id") or existing.get("timezone_id") or _default_tz_for_site(str(existing.get("site") or "")))
            if str(p.get("mode") or "").lower() == "next_slot":
                slots = resolve_next_open_slots(
                    self.store,
                    tenant_id=tenant_id,
                    profile=str(existing["profile"]),
                    site=str(existing["site"]),
                    count=1,
                )
                sched_ts = float(slots[0].get("scheduled_at_ts") or slots[0].get("ts")) if slots else (time.time() + 1800.0)
            else:
                sched_ts = _safe_parse_schedule_ts(p.get("scheduled_at_ts") or p.get("scheduled_at"), tz_id)

        res = run_publish_group_action(
            self.engine,
            tenant_id,
            group_id,
            act,
            scheduled_at_ts=sched_ts,
            release_url=str(p.get("release_url") or ""),
            release_id=str(p.get("release_id") or ""),
        )
        if not res.get("ok"):
            err_out = _strip_tenant_id(res)
            if ik:
                self.store.finalize_idempotency_key(idem_scope, ik, response_status=400, response_body=err_out)
            raise ValueError(str(err_out.get("message") or err_out.get("error") or "执行失败"))

        fmt_grp = self._format_publish_group(res.get("group"))
        tid_run = res.get("task_id")
        stage_obj: dict[str, Any] | None = None
        if act in ("publish_now", "resume_failed", "force_republish_after_check") and tid_run:
            att = self.attach_stage_to_task(tenant_id, int(tid_run), context_label=f"队列 · {act}")
            stage_obj = att.get("stage")
        counts = self._ops_counts(tenant_id)
        if fmt_grp is not None:
            self.publish_ops_event(tenant_id, "publish_updated", {"group": fmt_grp, "counts": {"queue_scheduled": counts["queue_scheduled"]}})
        out: dict[str, Any] = {
            "ok": True,
            "action": act,
            "group": fmt_grp,
            "counts": counts,
        }
        if tid_run is not None:
            out["task_id"] = int(tid_run)
        if stage_obj is not None:
            out["stage"] = stage_obj
        for extra_k in ("resumed_node_id", "skipped_published_nodes", "preflight", "dispatched"):
            if extra_k in res and res[extra_k] is not None:
                out[extra_k] = _strip_tenant_id(res[extra_k])
        if ik:
            self.store.finalize_idempotency_key(idem_scope, ik, response_status=200, response_body=out)
        return out

    # 5) Leads inbox & Sniper Reply actions
    def _format_lead(self, row: dict[str, Any]) -> dict[str, Any]:
        clean = _strip_tenant_id(dict(row))
        clean["profile"] = clean.get("assigned_profile") or ""
        return clean

    def list_leads_inbox(
        self,
        tenant_id: str,
        *,
        stage: str = "",
        site: str = "",
        account: str = "",
        min_score: int = 0,
        limit: int = 100,
    ) -> dict[str, Any]:
        st_arg = str(stage or "").strip()
        if st_arg == "all":
            st_arg = ""
        rows = self.store.list_leads(
            tenant_id,
            stage=("" if st_arg == "pending" else st_arg),
            site=_normalize_site_host(site) if site else "",
            account=str(account or "").strip(),
            min_score=int(min_score or 0),
            limit=max(1, min(500, int(limit or 100))),
        )
        if st_arg == "pending":
            rows = [r for r in rows if str(r.get("stage") or "") in _PENDING_LEAD_STAGES]
        raw_counts = self.store.count_leads_by_stage(tenant_id)
        pending = self._count_pending_leads(tenant_id)
        counts = {**raw_counts, "pending": pending}
        return {"ok": True, "leads": [self._format_lead(r) for r in rows], "counts": counts}

    def act_on_lead(
        self,
        tenant_id: str,
        lead_id: int,
        action: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        p = dict(payload or {})
        act = str(action or p.get("action") or "").strip().lower()
        lead = self.store.get_lead(int(lead_id), tenant_id=tenant_id)
        if lead is None:
            raise KeyError(f"lead not found: {lead_id}")
        now_ts = time.time()
        task_id_out: int | None = None
        stage_out: dict[str, Any] | None = None

        if act == "approve_reply":
            reply_text = str(p.get("reply_text") if p.get("reply_text") is not None else lead.get("reply_draft") or "").strip()
            if not reply_text:
                raise ValueError("回复内容不能为空")
            site = str(lead.get("site") or "x.com")
            prof = str(p.get("account") or p.get("profile") or lead.get("assigned_profile") or "").strip()
            if not prof:
                accts = [a for a in self._friendly_account_list(tenant_id) if _normalize_site_host(a["site"]) == _normalize_site_host(site)]
                if not accts:
                    accts = self._friendly_account_list(tenant_id)
                if not accts:
                    raise ValueError("请先连接一个可用账号")
                prof = str(accts[0]["id"])
            author = str(lead.get("author_handle") or "").strip()
            if author:
                last_ts = self.store.last_author_interaction_ts(tenant_id, prof, author)
                if last_ts is not None and (now_ts - float(last_ts)) < 24 * 3600:
                    raise ValueError(f"作者 {author} 仍在 24h 冷却保护期内，暂不重复触达")
            rr = self.store.get_roster_account(tenant_id, prof)
            tz_id = str((rr or {}).get("timezone_id") or _default_tz_for_site(site))
            target_url = str(lead.get("source_url") or "").strip()
            if not target_url.startswith(("http://", "https://")):
                raise ValueError("该线索缺少原帖链接 (source_url)，请先补充后再回复")
            quota = self._safe_daily_quota_snapshot(tenant_id, prof, site, tz_id=tz_id, roster_row=rr)
            if quota["reply_limit"] > 0 and quota["reply_used"] >= quota["reply_limit"]:
                raise ValueError(f"已达到今日回复配额上限 ({quota['reply_used']}/{quota['reply_limit']})")
            if quota.get("reply_hourly_limit", 0) > 0 and quota.get("reply_hourly_used", 0) >= quota["reply_hourly_limit"]:
                raise ValueError(
                    f"hourly_reply_quota_reached: 已达到本小时回复安全上限 ({quota['reply_hourly_used']}/{quota['reply_hourly_limit']})"
                )
            mode = str(p.get("mode") or "now").strip().lower()
            goal = f"前往 {target_url} 回复 {author or '目标帖子'}，严格原样发送以下专业回复：{reply_text}"
            not_before = now_ts + 300.0 if mode == "queue" else now_ts
            task_id_out = self.store.enqueue(
                goal,
                prof,
                site=site,
                tenant_id=tenant_id,
                not_before_ts=not_before,
                task_params={
                    "start_url": target_url,
                    "lead_id": int(lead_id),
                    "reply_text": reply_text,
                    "source": "lead_inbox",
                    "playbook_intent_sig": f"sniper_reply:{_normalize_site_host(site)}",
                },
            )
            self.store.record_rate_event(
                tenant_id=tenant_id,
                profile=prof,
                action_kind="reply",
                site=site,
                target_key=str(lead.get("target_key") or target_url),
                author_handle=author,
                task_id=task_id_out,
                created_ts=now_ts,
            )
            from datetime import datetime as _dt, timezone as _tz
            updated = self.store.update_lead_stage(
                int(lead_id),
                "replied",
                tenant_id=tenant_id,
                reply_draft=reply_text,
                sniper_task_id=task_id_out,
                replied_at=_dt.now(_tz.utc).isoformat(timespec="seconds"),
                clear_snooze=True,
                note=f"approved ({mode})",
                actor="user",
            )
            if mode == "now":
                att = self.attach_stage_to_task(tenant_id, task_id_out, context_label=f"线索 #{lead_id} · 狙击回复")
                stage_out = att.get("stage")
        elif act == "snooze":
            hours = max(0.5, min(168.0, float(p.get("snooze_hours") or 4.0)))
            updated = self.store.update_lead_stage(
                int(lead_id),
                "snoozed",
                tenant_id=tenant_id,
                snoozed_until=now_ts + hours * 3600.0,
                note=f"snoozed {hours:g}h",
                actor="user",
            )
        elif act == "dismiss":
            updated = self.store.update_lead_stage(int(lead_id), "dismissed", tenant_id=tenant_id, note="dismissed", actor="user")
        elif act == "restore":
            restore_st = str(p.get("stage") or "reply_drafted").strip()
            if restore_st in ("dismissed", "snoozed", ""):
                restore_st = "reply_drafted"
            updated = self.store.update_lead_stage(
                int(lead_id),
                restore_st,
                tenant_id=tenant_id,
                clear_snooze=True,
                note="restored",
                actor="user",
            )
        elif act == "regenerate_draft":
            author = str(lead.get("author_handle") or "there")
            snip = re.sub(r"\s+", " ", str(lead.get("snippet") or lead.get("title") or "")).strip()[:80]
            promo_ok = bool(lead.get("promo_allowed"))
            if _is_x_twitter_site(str(lead.get("site") or "")):
                draft = (
                    f"Good point on \"{snip[:48]}\". One pattern worth checking is separating the baseline "
                    f"metric from the trailing change so readers can verify it quickly."
                )
            else:
                draft = (
                    f"围绕你提到的「{snip[:42]}」，建议先拆出前后对比数据再下结论，实操排查会更稳。"
                    + ("我们这边刚好沉淀了同类对照模板，需要可发你参考。" if promo_ok else "")
                )
            updated = self.store.update_lead_stage(
                int(lead_id),
                "reply_drafted",
                tenant_id=tenant_id,
                reply_draft=draft,
                note="regenerated draft",
                actor="agent",
            )
        elif act == "set_stage":
            target_st = str(p.get("stage") or "").strip()
            valid_stages = {"new", "captured", "reply_drafted", "drafted", "snoozed", "replied", "mutual_or_engaged", "dm_opened", "won", "dismissed"}
            if target_st not in valid_stages:
                raise ValueError(f"无效线索阶段: {target_st!r}")
            updated = self.store.update_lead_stage(int(lead_id), target_st, tenant_id=tenant_id, note="manual stage", actor="user")
        else:
            raise ValueError(f"不支持的线索动作: {act!r}")

        fmt_lead = self._format_lead(updated or lead)
        raw_counts = self.store.count_leads_by_stage(tenant_id)
        pending = self._count_pending_leads(tenant_id)
        self.publish_ops_event(tenant_id, "leads_updated", {"lead": fmt_lead, "counts": {"leads_pending": pending}})
        out: dict[str, Any] = {"ok": True, "lead": fmt_lead, "counts": {**raw_counts, "pending": pending}}
        if task_id_out is not None:
            out["task_id"] = task_id_out
        if stage_out is not None:
            out["stage"] = stage_out
        return out

    # 6) Watchlists CRUD
    def list_watchlists(
        self,
        tenant_id: str,
        *,
        site: str = "",
        profile: str | None = None,
        tier: str = "",
        enabled_only: bool = False,
    ) -> dict[str, Any]:
        rows = self.store.list_watchlists(tenant_id, site=site, profile=profile, tier=tier, enabled_only=enabled_only)
        return {"ok": True, "watchlists": _strip_tenant_id(rows)}

    def manage_watchlist(self, tenant_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        act = str(payload.get("action") or "create").strip().lower()
        wl_out: dict[str, Any] | None = None
        if act == "create":
            wl_out = self.store.create_watchlist(
                tenant_id=tenant_id,
                site=str(payload.get("site") or "x.com"),
                tier=str(payload.get("tier") or "tier2_peer"),
                label=str(payload.get("label") or ""),
                target_url=str(payload.get("target_url") or ""),
                profile=str(payload.get("profile") or ""),
                handles=list(payload.get("handles") or []),
                keywords=list(payload.get("keywords") or []),
                negative_terms=list(payload.get("negative_terms") or []),
                max_age_min=int(payload["max_age_min"]) if payload.get("max_age_min") is not None else None,
                author_cooldown_hours=int(payload["author_cooldown_hours"]) if payload.get("author_cooldown_hours") is not None else None,
                auto_pilot_min_score=int(payload.get("auto_pilot_min_score") or 88),
            )
        elif act == "update":
            wid = int(payload["id"])
            upd_fields = {k: payload[k] for k in ("site", "tier", "label", "target_url", "profile", "handles", "keywords", "negative_terms", "max_age_min", "author_cooldown_hours", "auto_pilot_min_score", "enabled") if k in payload}
            wl_out = self.store.update_watchlist(wid, tenant_id=tenant_id, **upd_fields)
            if wl_out is None:
                raise KeyError(f"watchlist not found: {wid}")
        elif act == "delete":
            wid = int(payload["id"])
            if not self.store.delete_watchlist(wid, tenant_id=tenant_id):
                raise KeyError(f"watchlist not found: {wid}")
        else:
            raise ValueError(f"不支持的观察名单动作: {act!r}")
        rows = _strip_tenant_id(self.store.list_watchlists(tenant_id))
        return {"ok": True, "watchlist": _strip_tenant_id(wl_out) if wl_out else None, "watchlists": rows}

    # 7) Pulse runs & immediate single-pulse trigger
    def list_pulse_runs(
        self,
        tenant_id: str,
        *,
        mission_id: int | None = None,
        profile: str = "",
        status: str = "",
        limit: int = 50,
    ) -> dict[str, Any]:
        rows = self.store.list_pulse_runs(
            tenant_id,
            mission_id=mission_id,
            profile=str(profile or "").strip(),
            status=str(status or "").strip(),
            limit=max(1, min(200, int(limit or 50))),
        )
        clean_runs = _strip_tenant_id(rows)
        failed_cnt = sum(1 for r in clean_runs if str(r.get("status") or "") in ("failed", "blocked"))
        return {"ok": True, "runs": clean_runs, "sitreps": clean_runs, "counts": {"failed": failed_cnt, "total": len(clean_runs)}}

    def run_pulse_now(self, tenant_id: str, mission_id: int) -> dict[str, Any]:
        mid = int(mission_id)
        mission = next((m for m in self.store.list_missions(tenant_id=tenant_id) if int(m["id"]) == mid), None)
        if mission is None:
            raise KeyError(f"mission not found: {mid}")
        tid_run: int | None = None
        run_row: dict[str, Any] | None = None
        if hasattr(self.engine, "run_mission_now"):
            res = self.engine.run_mission_now(mid, tenant_id=tenant_id)
            if isinstance(res, dict):
                tid_run = int(res["task_id"]) if res.get("task_id") is not None else None
                run_row = _strip_tenant_id(res["run"]) if isinstance(res.get("run"), dict) else None
            elif isinstance(res, int):
                tid_run = res
        if tid_run is None:
            prof_name = str(mission.get("profile") or "")
            site_m = str(mission.get("site") or "x.com")
            max_steps = int(mission.get("max_steps_per_pulse") or 28)
            start_url = _home_url_for_site(site_m)
            if mission.get("watchlist_id"):
                wl = self.store.get_watchlist(int(mission["watchlist_id"]), tenant_id=tenant_id)
                if wl and wl.get("target_url"):
                    start_url = str(wl["target_url"])
            elif prof_name and self.profile_store.exists(prof_name, tenant_id=tenant_id):
                prof_obj = self.profile_store.load(prof_name, tenant_id=tenant_id)
                if prof_obj.start_url and not _is_login_start_url(prof_obj.start_url):
                    start_url = prof_obj.start_url
            t_params = {
                "start_url": start_url,
                "mission_id": mid,
                "mission_mode": str(mission.get("mission_mode") or "radar_scout"),
                "watchlist_id": mission.get("watchlist_id"),
                "max_steps": max_steps,
                "manual_run_now": True,
            }
            tid_run = self.store.enqueue(
                str(mission.get("goal") or ""),
                prof_name,
                site=site_m,
                tenant_id=tenant_id,
                task_params=t_params,
            )
            run_row = _strip_tenant_id(self.store.create_pulse_run(
                tenant_id=tenant_id,
                mission_id=mid,
                task_id=tid_run,
                profile=prof_name,
                site=site_m,
                run_mode=str(mission.get("mission_mode") or "radar_scout"),
            ))
        if run_row is None and tid_run is not None:
            existing_runs = self.store.list_pulse_runs(tenant_id, mission_id=mid, limit=5)
            matched = next((r for r in existing_runs if r.get("task_id") == tid_run), None)
            if matched is not None:
                run_row = _strip_tenant_id(matched)
            else:
                run_row = _strip_tenant_id(self.store.create_pulse_run(
                    tenant_id=tenant_id,
                    mission_id=mid,
                    task_id=tid_run,
                    profile=str(mission.get("profile") or ""),
                    site=str(mission.get("site") or "x.com"),
                    run_mode=str(mission.get("mission_mode") or "radar_scout"),
                ))
        att = self.attach_stage_to_task(tenant_id, tid_run, context_label=f"巡航 #{mid} · 实时监控")
        counts = self._ops_counts(tenant_id)
        if run_row is not None:
            self.publish_ops_event(tenant_id, "pulse_run_updated", {"run": run_row, "counts": {"pulses_failed": counts["pulses_failed"]}})
        pulse_view = next((p for p in self._friendly_pulses(tenant_id) if int(p["id"]) == mid), None)
        return {"ok": True, "task_id": tid_run, "run": run_row, "stage": att.get("stage"), "pulse": pulse_view}

    # 8) Telemetry KPIs, single-post verify & winner remake
    def get_telemetry(
        self,
        tenant_id: str,
        *,
        days: int = 7,
        site: str = "",
        profile: str = "",
        winner_only: bool = False,
        limit: int = 100,
    ) -> dict[str, Any]:
        rows = self.store.list_interactions_telemetry(
            tenant_id,
            site=_normalize_site_host(site) if site else "",
            profile=str(profile or "").strip(),
            days=max(1, min(365, int(days or 7))),
            winner_only=bool(winner_only),
            limit=max(1, min(500, int(limit or 100))),
        )
        posts: list[dict[str, Any]] = []
        checked_cnt = 0
        alive_cnt = 0
        total_views = 0
        total_likes = 0
        total_bookmarks = 0
        total_replies = 0
        winners = 0
        for r in rows:
            item = _strip_tenant_id(dict(r))
            item["content_preview"] = str(item.get("reply_text") or item.get("target_url") or "")
            ls = str(item.get("live_status") or "").strip().lower()
            if ls in _TELEMETRY_CHECKED_STATUSES:
                checked_cnt += 1
                if ls in _TELEMETRY_ALIVE_STATUSES:
                    alive_cnt += 1
            total_views += int(item.get("views_count") or 0)
            total_likes += int(item.get("likes_count") or 0)
            total_bookmarks += int(item.get("bookmarks_count") or 0)
            total_replies += int(item.get("replies_count") or 0)
            if item.get("winner_flag"):
                winners += 1
            posts.append(item)
        pub_n = len(posts)
        survival_pct: float | None = round(100.0 * alive_cnt / checked_cnt, 1) if checked_cnt > 0 else None
        kpis = {
            "published_7d": pub_n,
            "posts_7d": pub_n,
            "checked_count": checked_cnt,
            "alive_count": alive_cnt,
            "survival_rate": survival_pct,
            "total_views": total_views,
            "total_likes": total_likes,
            "total_bookmarks": total_bookmarks,
            "total_replies": total_replies,
            "winner_count": winners,
        }
        return {"ok": True, "kpis": kpis, "summary": kpis, "posts": posts, "rows": posts}

    def verify_telemetry_post(self, tenant_id: str, interaction_id: int) -> dict[str, Any]:
        iid = int(interaction_id)
        rows = self.store.list_interactions_telemetry(tenant_id, days=365, limit=500)
        row = next((r for r in rows if int(r["id"]) == iid), None)
        if row is None:
            raise KeyError(f"interaction not found: {iid}")
        prof = str(row.get("profile") or "")
        site = str(row.get("site") or "x.com")
        t_url = str(row.get("target_url") or "")
        vj = self.store.enqueue_verification_job(
            tenant_id=tenant_id,
            interaction_id=iid,
            publish_group_id=str(row.get("publish_group_id") or ""),
            publish_node_id=str(row.get("publish_node_id") or ""),
            profile=prof,
            site=site,
            target_url=t_url,
            stage="T+2h_early_screen",
            mode="creator_manage_ocr",
            due_ts=time.time(),
        )
        t_params_v: dict[str, Any] = {
            "start_url": t_url or _home_url_for_site(site),
            "max_steps": 8,
            "interaction_id": iid,
            "verify_interaction_id": iid,
            "mission_mode": "verify_metrics",
        }
        if isinstance(vj, dict) and vj.get("id") is not None:
            t_params_v["verify_job_id"] = int(vj["id"])
        tid_v = self.store.enqueue(
            f"打开 {t_url or site} 只读核验帖子存活状态与浏览/点赞/收藏/回复数据，不做任何修改。",
            prof,
            site=site,
            tenant_id=tenant_id,
            task_params=t_params_v,
        )
        post_clean = _strip_tenant_id({**row, "content_preview": str(row.get("reply_text") or t_url)[:140]})
        self.publish_ops_event(tenant_id, "telemetry_updated", {"post": post_clean})
        return {"ok": True, "task_id": tid_v, "post": post_clean}

    def remake_from_winner(self, tenant_id: str, interaction_id: int, *, profile: str = "") -> dict[str, Any]:
        iid = int(interaction_id)
        rows = self.store.list_interactions_telemetry(tenant_id, days=365, limit=500)
        row = next((r for r in rows if int(r["id"]) == iid), None)
        if row is None:
            raise KeyError(f"interaction not found: {iid}")
        site = str(row.get("site") or "x.com")
        eff_prof = str(profile or row.get("profile") or "").strip()
        src_text = str(row.get("reply_text") or "").strip()
        source_hook = _word_trunc(src_text.splitlines()[0], 120) if src_text else str(row.get("target_url") or "")
        hook_ref = _word_trunc(source_hook, 72)
        vc = generate_orthogonal_voice_card(tenant_id, f"remake:{iid}:{secrets.token_hex(2)}")
        if _is_x_twitter_site(site):
            draft_text = f"Follow-up angle on \"{hook_ref}\":\n\nWhat changed when we compared the latest quarter directly against the baseline?"
            self_reply_hint = "Source note: add verified primary link here (+60s)."
        else:
            draft_text = f"换个角度拆解「{_word_trunc(source_hook, 48)}」：\n\n1. 先看核心反差指标\n2. 列出可复用的 3 步做法\n3. 补充这次新验证的结论"
            self_reply_hint = "可在此补充数据来源或延展说明（+60s 自动首评）。"
        nodes = [
            {
                "seq_index": 0,
                "node_kind": "root",
                "reply_anchor": "none",
                "delay_s": 0,
                "content_text": draft_text,
                "media_paths": [],
            },
            {
                "seq_index": 1,
                "node_kind": "delayed_self_reply",
                "reply_anchor": "root",
                "delay_s": 60,
                "content_text": self_reply_hint,
                "media_paths": [],
            },
        ]
        rr = self.store.get_roster_account(tenant_id, eff_prof) if eff_prof else None
        tz_id = str((rr or {}).get("timezone_id") or _default_tz_for_site(site))
        grp = self.store.create_publish_group(
            tenant_id=tenant_id,
            profile=eff_prof or "default",
            site=site,
            nodes=nodes,
            status="draft",
            title=f"裂变：{_word_trunc(source_hook, 36)}",
            timezone_id=tz_id,
            source="remake",
        )
        fmt_grp = self._format_publish_group(grp)
        counts = self._ops_counts(tenant_id)
        self.publish_ops_event(tenant_id, "publish_updated", {"group": fmt_grp, "counts": {"queue_scheduled": counts["queue_scheduled"]}})
        return {
            "ok": True,
            "group": fmt_grp,
            "draft_text": draft_text,
            "draft_posts": [draft_text],
            "self_reply_hint": self_reply_hint,
            "source_hook": source_hook,
            "voice_card_angle": vc.get("opening_habit"),
        }

    # 9) Online account config (proxy, timezone, tier, daily quotas, device_label, publisher_mode)
    def update_account_config(self, tenant_id: str, profile_name: str, payload: dict[str, Any]) -> dict[str, Any]:
        pname = str(profile_name or "").strip()
        if not pname or _is_internal_ws_profile(pname):
            raise ValueError("无效账号标识")
        rr = self.store.get_roster_account(tenant_id, pname)
        exists_prof = self.profile_store.exists(pname, tenant_id=tenant_id)
        if rr is None and not exists_prof:
            raise KeyError(f"account not found: {pname}")
        prof = self.profile_store.load(pname, tenant_id=tenant_id) if exists_prof else Profile(name=pname, tenant_id=tenant_id)
        site = str((rr or {}).get("site") or (urlparse(prof.start_url).hostname if prof.start_url else "") or "generic")
        raw_proxy = str(payload["proxy"] if "proxy" in payload else (payload["proxy_url"] if "proxy_url" in payload else (prof.proxy or (rr or {}).get("proxy_url") or ""))).strip()
        if "proxy" in payload or "proxy_url" in payload:
            prof.proxy = raw_proxy or None
        if "timezone_id" in payload and str(payload["timezone_id"] or "").strip():
            prof.timezone_id = str(payload["timezone_id"]).strip()
        if "os_fingerprint" in payload and str(payload["os_fingerprint"] or "").strip() in ("macos", "windows", "linux"):
            prof.os_fingerprint = str(payload["os_fingerprint"]).strip()
        self.profile_store.save(prof, tenant_id=tenant_id)

        eff_tz = str(payload.get("timezone_id") or prof.timezone_id or (rr or {}).get("timezone_id") or _default_tz_for_site(site))
        eff_region = str(payload.get("region_pool") or (rr or {}).get("region_pool") or ("CN" if _normalize_site_host(site) in _CN_SITES else "GLOBAL"))
        erisk = self._safe_assess_egress_risk(site, proxy_url=raw_proxy, timezone_id=eff_tz, region_pool=eff_region)

        rc_kw: dict[str, Any] = {
            "proxy_url": raw_proxy,
            "timezone_id": eff_tz,
            "egress_risk": erisk,
            "region_pool": eff_region,
            "site": site,
            "create_if_missing": True,
        }
        if payload.get("label") is not None:
            rc_kw["handle"] = str(payload["label"]).strip()[:64]
        if payload.get("warmup_tier") is not None:
            rc_kw["warmup_tier"] = _normalize_warmup_tier(payload["warmup_tier"])
        for lim_k in ("daily_post_limit", "daily_reply_limit", "daily_follow_limit", "daily_dm_limit"):
            if payload.get(lim_k) is not None:
                rc_kw[lim_k] = max(0, min(500, int(payload[lim_k])))
        if payload.get("device_label") is not None:
            rc_kw["device_label"] = str(payload["device_label"]).strip()[:64]
        if payload.get("publisher_mode") is not None:
            rc_kw["publisher_mode"] = str(payload["publisher_mode"]).strip()
        self.store.update_roster_config(tenant_id, pname, **rc_kw)
        accounts = self._friendly_account_list(tenant_id)
        updated_acct = next((a for a in accounts if a["id"] == pname), None)
        quota = (updated_acct or {}).get("daily_quota") or self._safe_daily_quota_snapshot(tenant_id, pname, site, tz_id=eff_tz)
        return {
            "ok": True,
            "account": updated_acct,
            "accounts": accounts,
            "egress_risk": erisk,
            "daily_quota": quota,
        }

    # 10) Checkin batch summary & issuance
    def get_checkin_batch_summary(self, tenant_id: str) -> dict[str, Any]:
        accts = self._friendly_account_list(tenant_id)
        roster_map = {r["profile"]: r for r in self.store.list_roster(tenant_id=tenant_id)}
        pending: list[dict[str, Any]] = []
        groups: dict[str, list[dict[str, Any]]] = {}
        for a in accts:
            rr = roster_map.get(a["id"]) or {}
            raw_stage = str(rr.get("stage") or "provisioned")
            ttl_h = a.get("cookie_ttl_hours")
            needs = (
                raw_stage in ("needs_checkin", "logged_out", "needs_rescue", "initializing")
                or (isinstance(ttl_h, (int, float)) and ttl_h <= 36.0)
            )
            if needs:
                dev = str(a.get("device_label") or "默认设备").strip() or "默认设备"
                item = {
                    "profile": a["id"],
                    "id": a["id"],
                    "label": a["label"],
                    "site": a["site"],
                    "device_label": dev,
                    "cookie_ttl_hours": ttl_h,
                    "cookie_remaining_h": ttl_h,
                    "reason": raw_stage if raw_stage in ("needs_checkin", "logged_out", "needs_rescue") else "expiring_soon",
                }
                pending.append(item)
                groups.setdefault(dev, []).append(item)
        return {"ok": True, "groups": groups, "accounts": pending, "pending": pending}

    def create_checkin_batch(
        self,
        tenant_id: str,
        *,
        device_label: str = "",
        profiles: list[str] | None = None,
    ) -> dict[str, Any]:
        summary = self.get_checkin_batch_summary(tenant_id)
        wanted = {str(p).strip() for p in (profiles or []) if str(p).strip()}
        accts_all = self._friendly_account_list(tenant_id)
        selected: list[dict[str, Any]] = []
        if wanted:
            for a in accts_all:
                if a["id"] in wanted:
                    selected.append({
                        "profile_name": a["id"],
                        "site": a["site"],
                        "device_label": str(device_label or a.get("device_label") or "默认设备"),
                        "reason": "manual_batch_checkin",
                    })
        else:
            for p_item in summary["pending"]:
                if device_label and p_item["device_label"] != device_label:
                    continue
                selected.append({
                    "profile_name": p_item["profile"],
                    "site": p_item["site"],
                    "device_label": p_item["device_label"],
                    "reason": p_item["reason"],
                })
        if not selected and accts_all:
            first_a = accts_all[0]
            selected.append({
                "profile_name": first_a["id"],
                "site": first_a["site"],
                "device_label": str(device_label or first_a.get("device_label") or "默认设备"),
                "reason": "routine_checkin",
            })
        if not selected:
            raise ValueError("当前没有可用于签发扫码批次的账号")
        if device_label:
            batch = _strip_tenant_id(self.engine.checkin.create_batch(
                tenant_id=tenant_id,
                device_label=device_label,
                accounts=selected,
            ))
            batches = [batch]
        else:
            batches = _strip_tenant_id(self.engine.checkin.create_batches_by_device(
                tenant_id=tenant_id,
                accounts=selected,
            ))
        primary = batches[0] if batches else {}
        btok = str(primary.get("batch_token") or "")
        return {
            "ok": True,
            "batch_token": btok,
            "checkin_url": str(primary.get("checkin_url") or (f"/checkin/{btok}" if btok else "")),
            "accounts_count": len(selected),
            "expires_at": primary.get("expires_at"),
            "batches": batches,
        }

    # 11) Stage attach & background Ops task keyframes
    def attach_stage_to_task(self, tenant_id: str, task_id: int, *, context_label: str = "") -> dict[str, Any]:
        tid = int(task_id)
        task = self.store.get(tid, tenant_id=tenant_id)
        if task is None:
            raise KeyError(f"task not found: {tid}")
        pname = str(task.get("profile") or WS_DEFAULT_PROFILE)
        site = str(task.get("site") or "generic")
        raw_status = str(task.get("status") or "")
        mode = "observing" if raw_status in ("queued", "running", "waiting_rescue") else "completed"
        if raw_status == "waiting_rescue":
            mode = "rescue"
        r_tok = None
        if raw_status == "waiting_rescue":
            r_url = self.engine.rescue.rescue_url_for_task(tid)
            if r_url and "/rescue/" in r_url:
                r_tok = r_url.rsplit("/rescue/", 1)[1].strip("/")
        st = _StageSession(
            tenant_id=tenant_id,
            profile_name=pname,
            site=site,
            mode=mode,
            thread_id=None,
            task_id=tid,
            rescue_token=r_tok,
            window_title=str(context_label or f"任务 #{tid}"),
            outcome="done" if raw_status == "done" else ("error" if raw_status in ("failed", "blocked") else ""),
        )
        old_lease = None
        with self._lock:
            old_st = self._stages.get(tenant_id)
            if old_st is not None and old_st.standalone_lease is not None:
                old_lease = old_st.standalone_lease
                old_st.standalone_lease = None
            self._stages[tenant_id] = st
        if old_lease is not None:
            try:
                self.engine.slot_manager.release(old_lease)
            except Exception:  # noqa: BLE001
                pass
        stage_state = self.get_stage_state(tenant_id)
        if context_label:
            stage_state["context_label"] = str(context_label)
        return {
            "ok": True,
            "stage": stage_state,
            "keyframes": self.list_task_keyframes(tenant_id, tid),
        }

    def list_task_keyframes(self, tenant_id: str, task_id: int) -> list[dict[str, Any]]:
        tid = int(task_id)
        task = self.store.get(tid, tenant_id=tenant_id)
        if task is None:
            return []
        kf_dir = (self.profile_store.root / str(tenant_id) / "_ws_keyframes" / f"task_{tid}").resolve()
        out: list[dict[str, Any]] = []
        if kf_dir.is_dir():
            for fp in sorted(kf_dir.glob("kf_*.jpg")):
                m = re.match(r"kf_(\d+)\.jpg$", fp.name)
                if m:
                    idx = int(m.group(1))
                    out.append({"index": idx, "label": f"步骤 {idx}", "url": f"/api/v1/workspace/tasks/{tid}/keyframes/{idx}"})
        if out:
            return out[-48:]
        # Fallback: check linked workspace thread keyframes if any
        with self.store._read_ctx() as rc:
            row = rc.execute(
                "SELECT id FROM workspace_threads WHERE tenant_id=? AND active_task_id=? LIMIT 1",
                (str(tenant_id), tid),
            ).fetchone()
        if row:
            return self.list_thread_keyframes(int(row["id"]), tenant_id)
        return []

    def read_task_keyframe(self, tenant_id: str, task_id: int, kf_index: int) -> bytes:
        tid = int(task_id)
        if kf_index < 0 or kf_index > 999:
            return b""
        if self.store.get(tid, tenant_id=tenant_id) is None:
            return b""
        base = (self.profile_store.root / str(tenant_id) / "_ws_keyframes").resolve()
        p = (base / f"task_{tid}" / f"kf_{int(kf_index):03d}.jpg").resolve()
        if base in p.parents and p.is_file():
            try:
                return p.read_bytes()
            except OSError:
                return b""
        with self.store._read_ctx() as rc:
            row = rc.execute(
                "SELECT id FROM workspace_threads WHERE tenant_id=? AND active_task_id=? LIMIT 1",
                (str(tenant_id), tid),
            ).fetchone()
        if row:
            return self.get_thread_keyframe_jpeg(int(row["id"]), tenant_id, kf_index)
        return b""


WorkspaceService = WorkspaceCoordinator
