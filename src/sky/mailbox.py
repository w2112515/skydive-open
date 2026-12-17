"""Host-side Read-Only Anti-Injection Mailbox OTP & Verification URL Connector.

Security invariants (AGENTS.md Rule #6 & v1.1 Slice 2):
  1. **Zero secrets inside container**: Mailbox credentials live exclusively on the host under
     `<tenants_dir>/<tenant_id>/mailboxes.json` (`0o600`), never inside `browser_data/` or `media/`.
  2. **100% Email Prompt-Injection Immunity**: Raw email HTML, scripts, hidden spans, and prose
     are NEVER returned to the planner or appended to LLM context. Only regex-validated 4..8 char
     OTP codes or `https://` activation links matching the target `allowed_site` root domain pass.
  3. **Host SSRF & Catch-All Hardening**: Blocks private/loopback/link-local/cloud-metadata IMAP &
     HTTP hosts (and HTTP redirects), enforces shared-hosting suffix boundaries (`github.io`, etc.),
     and performs exact RFC-2822 recipient matching (`alan+01@corp.com` != `alan+10@corp.com`).
"""
from __future__ import annotations

import email
import email.policy
import hashlib
import html
import imaplib
import ipaddress
import json
import os
import re
import socket
import threading
import time
from email.header import decode_header
from email.utils import getaddresses, parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests

from .profiles import default_root

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")

_MULTI_PART_TLDS = frozenset({
    "co.uk", "org.uk", "ac.uk", "gov.uk", "me.uk",
    "com.cn", "net.cn", "org.cn", "gov.cn", "edu.cn", "ac.cn",
    "com.au", "net.au", "org.au", "gov.au", "edu.au",
    "co.nz", "org.nz", "net.nz", "ac.nz", "govt.nz",
    "co.jp", "ne.jp", "or.jp", "ac.jp", "go.jp",
    "com.hk", "org.hk", "edu.hk", "gov.hk",
    "com.tw", "org.tw", "edu.tw", "gov.tw",
    "com.sg", "org.sg", "edu.sg", "gov.sg",
    "com.br", "org.br", "gov.br", "edu.br",
    "co.kr", "or.kr", "ac.kr", "go.kr",
    "co.in", "net.in", "org.in", "gov.in", "ac.in",
    "com.mx", "org.mx", "gob.mx", "edu.mx",
    "co.za", "org.za", "gov.za", "ac.za",
    "com.ar", "org.ar", "gob.ar",
    "com.tr", "org.tr", "edu.tr", "gov.tr",
    "co.il", "org.il", "ac.il", "gov.il",
    "co.id", "or.id", "ac.id", "go.id",
    "com.my", "org.my", "edu.my", "gov.my",
    "com.ph", "org.ph", "edu.ph", "gov.ph",
    "com.vn", "org.vn", "edu.vn", "gov.vn",
    "co.th", "in.th", "ac.th", "go.th",
    "com.pl", "co.ke", "com.ng", "com.eg", "com.sa", "com.ua",
})

# Multi-tenant shared hosting suffixes where tenant isolation lives at the 3rd/4th label (never collapse to 2 labels!)
_SHARED_PUBLIC_SUFFIXES_2 = frozenset({
    "github.io", "gitlab.io", "vercel.app", "now.sh", "pages.dev", "workers.dev",
    "netlify.app", "web.app", "firebaseapp.com", "onrender.com", "appspot.com",
    "cloudfunctions.net", "fly.dev", "railway.app", "herokuapp.com",
    "azurewebsites.net", "cloudfront.net", "ngrok-free.app", "ngrok.io",
})
_SHARED_PUBLIC_SUFFIXES_3 = frozenset({
    "s3.amazonaws.com", "elb.amazonaws.com", "execute-api.amazonaws.com",
})

# Complete set of 14 HTML5 void elements that never emit a closing tag
_VOID_TAGS = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img",
    "input", "link", "meta", "param", "source", "track", "wbr",
})

_NON_CONTENT_TAGS = frozenset({"script", "style", "head", "noscript", "svg", "template"})

# Exact zero-value / invisible CSS declarations (normalized with whitespace stripped; never matches `0.9rem` or `0.95`)
_HIDDEN_STYLE_RE = re.compile(
    r"(?:^|;)(?:"
    r"display:none"
    r"|visibility:(?:hidden|collapse)"
    r"|opacity:0(?:%|;|$)"
    r"|font-size:0(?:px|pt|em|rem|%|vh|vw|;|$)"
    r"|max-height:0(?:px|pt|em|rem|%|vh|vw|;|$)"
    r"|line-height:0(?:px|pt|%|;|$)"
    r"|color:transparent"
    r"|mso-hide:all"
    r")(?=$|;)",
    re.IGNORECASE,
)

_OTP_KEYWORD_RE = re.compile(
    r"(?:verification\s*code|security\s*code|login\s*code|confirmation\s*code|"
    r"one[-\s]?time\s*(?:password|code|passcode)|passcode|otp|auth\s*code|"
    r"verify\s*(?:your)?\s*(?:email|account)|code\s*(?:is|:)|pin\s*(?:is|:)|"
    r"验证码|校验码|动态码|激活码|确认码|安全码)",
    re.IGNORECASE,
)

# Matches standalone 4..8 digit codes, 3-3 hyphenated digits, or 5..8 uppercase+digit tokens (not preceded by #)
_CANDIDATE_TOKEN_RE = re.compile(
    r"(?<![#A-Za-z0-9_/-])(?:\d{3}-\d{3}|\d{4,8}|(?=[A-Z0-9]{5,8}\b)(?=[A-Z0-9]*\d)[A-Z0-9]{5,8})(?![A-Za-z0-9_%-])"
)

_URL_TEXT_RE = re.compile(r"https://[^\s<>'\"`)\]]+", re.IGNORECASE)

_VERIFY_URL_POSITIVE_RE = re.compile(
    r"(?:verif|confirm|activat|token|auth|magic|validate|callback|login|signup|register|email|code)",
    re.IGNORECASE,
)
_VERIFY_URL_NEGATIVE_RE = re.compile(
    r"(?:unsubscribe|optout|opt-out|privacy|terms|legal|preferences|help|support|"
    r"\.(?:png|jpe?g|gif|webp|svg|ico|css|js|woff2?|ttf)(?:\?|$))",
    re.IGNORECASE,
)


def validate_public_mailbox_host(host: str, *, port: int = 443) -> None:
    """Reject loopback, RFC1918 private, link-local (169.254/16 cloud metadata), multicast, and reserved IPs."""
    clean_host = (host or "").strip().strip("[]")
    if not clean_host:
        raise ValueError("mailbox host must not be empty")
    if os.environ.get("SKY_ALLOW_PRIVATE_MAILBOX_HOSTS") == "1":
        return

    def _assert_public_ip(ip_str: str) -> None:
        addr = ipaddress.ip_address(ip_str.split("%", 1)[0])
        if (
            not addr.is_global
            or addr.is_private
            or addr.is_loopback
            or addr.is_link_local
            or addr.is_multicast
            or addr.is_reserved
            or addr.is_unspecified
        ):
            raise PermissionError(f"SSRF blocked: non-public mailbox host/IP {clean_host!r} ({addr})")

    # Direct IP literal check first
    try:
        ipaddress.ip_address(clean_host.split("%", 1)[0])
    except ValueError:
        pass
    else:
        _assert_public_ip(clean_host)
        return

    if clean_host.lower() in ("localhost", "localhost.localdomain") or clean_host.lower().endswith(".internal"):
        raise PermissionError(f"SSRF blocked: internal mailbox hostname {clean_host!r}")

    try:
        infos = socket.getaddrinfo(clean_host, int(port or 443), type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise ValueError(f"unable to resolve mailbox host {clean_host!r}: {exc}") from exc
    if not infos:
        raise ValueError(f"no DNS records for mailbox host {clean_host!r}")
    for info in infos:
        sockaddr = info[4]
        if sockaddr and sockaddr[0]:
            _assert_public_ip(str(sockaddr[0]))


def registrable_root_domain(host_or_url: str) -> str:
    """Extract tenant-isolated registrable domain (respecting ccSLDs AND shared hosting suffixes like `github.io`)."""
    raw = (host_or_url or "").strip().lower()
    if not raw:
        return ""
    if "://" in raw:
        host = (urlparse(raw).hostname or "").lower().strip(".")
    else:
        host = raw.split("/")[0].split(":")[0].strip(".")
    if not host:
        return ""
    parts = [p for p in host.split(".") if p]
    if len(parts) <= 2:
        cand2 = ".".join(parts)
        # Bare shared public suffix itself (e.g. "github.io") cannot act as a wildcard tenant root!
        if cand2 in _SHARED_PUBLIC_SUFFIXES_2:
            return ""
        return cand2
    tail3 = ".".join(parts[-3:])
    if tail3 in _SHARED_PUBLIC_SUFFIXES_3:
        return ".".join(parts[-4:]) if len(parts) >= 4 else ""
    tail2 = ".".join(parts[-2:])
    if tail2 in _SHARED_PUBLIC_SUFFIXES_2 or tail2 in _MULTI_PART_TLDS:
        return ".".join(parts[-3:])
    return tail2


def _domain_allowed(candidate_url: str, allowed_domains: set[str]) -> bool:
    if not allowed_domains:
        return False
    try:
        u = urlparse(candidate_url)
    except ValueError:
        return False
    if (u.scheme or "").lower() != "https":
        return False
    if u.username or u.password:
        return False
    host = (u.hostname or "").lower().strip(".")
    if not host:
        return False
    cand_root = registrable_root_domain(host)
    if not cand_root:
        return False
    for dom in allowed_domains:
        d = dom.lower().strip(".")
        if not d:
            continue
        d_root = registrable_root_domain(d)
        if not d_root:
            continue
        if host == d or host.endswith("." + d) or cand_root == d_root:
            return True
    return False


class _SafeHTMLStripper(HTMLParser):
    """Stack-disciplined HTML5 stripper immune to `<wbr>` void elements, unclosed `<p>` tags, and CSS hiding tricks."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._stack: list[tuple[str, bool]] = []  # (tag_name, hidden_here)
        self.text_parts: list[str] = []
        self.hrefs: list[str] = []

    def _is_hidden(self) -> bool:
        return any(h for _, h in self._stack)

    @staticmethod
    def _element_hides_subtree(tag: str, attrs: list[tuple[str, str | None]]) -> bool:
        if tag in _NON_CONTENT_TAGS:
            return True
        attr_map = {(k or "").lower(): (v or "") for k, v in attrs}
        if "hidden" in attr_map or attr_map.get("aria-hidden", "").strip().lower() == "true":
            return True
        style_norm = re.sub(r"\s+", "", attr_map.get("style", "").lower())
        if style_norm and _HIDDEN_STYLE_RE.search(style_norm):
            return True
        return False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower().strip()
        hide_here = self._element_hides_subtree(t, attrs)

        if t in _VOID_TAGS:
            if t == "br" and not self._is_hidden() and not hide_here:
                self.text_parts.append("\n")
            return

        # HTML5 implicit paragraph/list closure so unclosed `<p>`/`<li>` never leak across siblings
        if t in ("p", "div", "table", "ul", "ol", "h1", "h2", "h3", "h4") and self._stack and self._stack[-1][0] == "p":
            self._stack.pop()
        elif t == "li" and self._stack and self._stack[-1][0] == "li":
            self._stack.pop()

        self._stack.append((t, hide_here))
        if self._is_hidden():
            return

        if t == "a":
            for k, v in attrs:
                if k and k.lower() == "href" and v:
                    self.hrefs.append(v.strip())
        if t in ("p", "div", "tr", "li", "td", "h1", "h2", "h3", "h4"):
            self.text_parts.append("\n")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower().strip()
        if t == "br" and not self._is_hidden():
            self.text_parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower().strip()
        if t in _VOID_TAGS:
            return
        for idx in range(len(self._stack) - 1, -1, -1):
            if self._stack[idx][0] == t:
                del self._stack[idx:]
                break
        if not self._is_hidden() and t in ("p", "div", "tr", "li", "td"):
            self.text_parts.append(" ")

    def handle_data(self, data: str) -> None:
        if not self._is_hidden() and data:
            self.text_parts.append(data)


def _strip_html_and_collect_links(raw: str) -> tuple[str, list[str]]:
    if not raw:
        return "", []
    cleaned = re.sub(r"<!--[\s\S]*?-->", " ", raw)
    parser = _SafeHTMLStripper()
    try:
        parser.feed(cleaned)
        parser.close()
    except Exception:  # noqa: BLE001
        plain_fallback = re.sub(r"<[^>]+>", " ", cleaned)
        return html.unescape(plain_fallback), _URL_TEXT_RE.findall(plain_fallback)
    plain = html.unescape("".join(parser.text_parts))
    plain = re.sub(r"[ \t\r\f\v]+", " ", plain)
    plain = re.sub(r"\n{2,}", "\n", plain).strip()
    links = list(parser.hrefs) + _URL_TEXT_RE.findall(plain)
    return plain, links


def _is_noise_number(token: str, context_before: str, context_after: str, near_keyword: bool) -> bool:
    norm = token.replace("-", "")
    if norm in ("0000", "000000", "123456789"):
        return True
    # Common calendar years (e.g. "Copyright 2026") should not trigger unless directly after "code:"
    if norm.isdigit() and len(norm) == 4 and 1990 <= int(norm) <= 2039:
        if not re.search(r"(?:code|pin|otp|码)\s*[:：is为是]\s*$", context_before, re.IGNORECASE):
            return True
    # CSS dimensions or ports in plain text ("width 600 px", ":8080")
    if re.match(r"^\s*(?:px|pt|em|rem|ms|seconds?|minutes?|hours?|days?)\b", context_after, re.IGNORECASE):
        return True
    if context_before.endswith(":") and re.search(r"https?://[^\s]*:$", context_before):
        return True
    # Alphanumeric tokens without digits are already excluded by regex; require keyword proximity for 4-digit numbers
    if norm.isdigit() and len(norm) == 4 and not near_keyword:
        return True
    return False


def extract_safe_verification(
    raw_subject: str,
    raw_body: str,
    *,
    allowed_site: str = "",
    extra_allowed_domains: list[str] | tuple[str, ...] = (),
) -> dict[str, str | None]:
    """Extract ONLY a sanitized OTP code and/or root-domain-verified `https://` activation URL.

    Never returns raw email prose, completely defeating HTML/text prompt injection.
    """
    subj_text, subj_links = _strip_html_and_collect_links(raw_subject or "")
    body_text, body_links = _strip_html_and_collect_links(raw_body or "")
    combined = f"{subj_text}\n{body_text}".strip()

    # 1. Extract best OTP candidate scored by proximity to verification keywords
    kw_spans = [(m.start(), m.end()) for m in _OTP_KEYWORD_RE.finditer(combined)]
    best_code: str | None = None
    best_score = -1

    for m in _CANDIDATE_TOKEN_RE.finditer(combined):
        tok = m.group(0)
        s, e = m.start(), m.end()
        # Ignore tokens sitting inside a URL
        line_before = combined[max(0, s - 96):s]
        if re.search(r"https?://[^\s]*$", line_before, re.IGNORECASE):
            continue
        ctx_before = combined[max(0, s - 24):s]
        ctx_after = combined[e:min(len(combined), e + 20)]

        near_kw = False
        kw_dist = 9999
        for ks, ke in kw_spans:
            if ke <= s and (s - ke) <= 85:
                near_kw = True
                kw_dist = min(kw_dist, s - ke)
            elif e <= ks and (ks - e) <= 35:
                near_kw = True
                kw_dist = min(kw_dist, ks - e + 15)

        if _is_noise_number(tok, ctx_before, ctx_after, near_kw):
            continue

        norm_code = tok.replace("-", "")
        score = 0
        if near_kw:
            score += 100 - min(85, kw_dist)
        if norm_code.isdigit() and len(norm_code) == 6:
            score += 35
        elif norm_code.isdigit() and len(norm_code) in (5, 7, 8):
            score += 20
        elif any(c.isalpha() for c in norm_code) and near_kw:
            score += 18
        else:
            if not norm_code.isdigit() and not near_kw:
                continue
        if s < len(subj_text) + 1:
            score += 15

        if score > best_score and score >= 25:
            best_score = score
            best_code = norm_code

    # 2. Extract domain-verified HTTPS activation link
    allowed_set: set[str] = set()
    root = registrable_root_domain(allowed_site)
    if root:
        allowed_set.add(root)
    for d in extra_allowed_domains:
        rd = registrable_root_domain(d)
        if rd:
            allowed_set.add(rd)

    best_url: str | None = None
    best_url_score = -1
    seen_urls: set[str] = set()
    for raw_link in [*subj_links, *body_links]:
        link = html.unescape(raw_link).strip().rstrip(".,;\"')]>")
        if not link or link in seen_urls or len(link) > 1024:
            continue
        if any(ord(ch) < 33 for ch in link):
            continue
        seen_urls.add(link)
        if not _domain_allowed(link, allowed_set):
            continue
        if _VERIFY_URL_NEGATIVE_RE.search(link):
            continue
        uscore = 10
        if _VERIFY_URL_POSITIVE_RE.search(link):
            uscore += 50
        if "?" in link or len(urlparse(link).path) > 12:
            uscore += 10
        if uscore > best_url_score:
            best_url_score = uscore
            best_url = link

    return {"otp_code": best_code, "verify_url": best_url}


def _recipient_matches(raw_recipient_header: str, recipient_hint: str) -> bool:
    """Exact RFC-2822 recipient matching preventing Catch-All `alan+1` vs `alan+10` or `01@` vs `alan+01@` collisions."""
    rh = (recipient_hint or "").strip().lower()
    if not rh:
        return True
    rcpt_raw = (raw_recipient_header or "").strip()
    if not rcpt_raw:
        return False
    parsed_addrs = [addr.strip().lower() for _, addr in getaddresses([rcpt_raw]) if addr and addr.strip()]
    if not parsed_addrs:
        return False
    if "@" in rh:
        return rh in parsed_addrs
    return any(a.split("@", 1)[0] == rh for a in parsed_addrs)


def _decode_mime_header(val: str | None) -> str:
    if not val:
        return ""
    out: list[str] = []
    for part, enc in decode_header(val):
        if isinstance(part, bytes):
            out.append(part.decode(enc or "utf-8", errors="replace"))
        else:
            out.append(str(part))
    return "".join(out)


def _extract_email_body(msg: email.message.Message) -> str:
    plain_parts: list[str] = []
    html_parts: list[str] = []
    if msg.is_multipart():
        for part in msg.walk():
            disp = str(part.get("Content-Disposition") or "").lower()
            if "attachment" in disp:
                continue
            ctype = (part.get_content_type() or "").lower()
            if ctype not in ("text/plain", "text/html"):
                continue
            payload = part.get_payload(decode=True)
            if not payload:
                continue
            charset = part.get_content_charset() or "utf-8"
            decoded = payload.decode(charset, errors="replace")
            if ctype == "text/plain":
                plain_parts.append(decoded)
            else:
                html_parts.append(decoded)
    else:
        payload = msg.get_payload(decode=True)
        if payload:
            charset = msg.get_content_charset() or "utf-8"
            decoded = payload.decode(charset, errors="replace")
            if (msg.get_content_type() or "").lower() == "text/html":
                html_parts.append(decoded)
            else:
                plain_parts.append(decoded)
    return "\n".join([*plain_parts, *html_parts])


class MailboxVault:
    """Host-only (`0o600`) tenant mailbox credential store and consumed-OTP deduplicator."""

    def __init__(self, root: Path | str | None = None):
        self.root = Path(root) if root else default_root()
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._consumed_ids: set[str] = set()

    @staticmethod
    def _check_id(val: str, label: str) -> str:
        v = (val or "").strip()
        if not _ID_RE.match(v):
            raise ValueError(f"invalid {label}: {val!r}")
        return v

    def _vault_path(self, tenant_id: str) -> Path:
        tid = self._check_id(tenant_id, "tenant_id")
        tdir = (self.root / tid).resolve()
        if self.root.resolve() not in tdir.parents and tdir != self.root.resolve():
            raise PermissionError("tenant path traversal blocked")
        tdir.mkdir(parents=True, exist_ok=True)
        return tdir / "mailboxes.json"

    def _local_inbox_path(self, tenant_id: str, mailbox_ref: str) -> Path:
        tid = self._check_id(tenant_id, "tenant_id")
        mref = self._check_id(mailbox_ref, "mailbox_ref")
        p = (self.root / tid / f"local_inbox_{mref}.jsonl").resolve()
        if self.root.resolve() not in p.parents:
            raise PermissionError("inbox path traversal blocked")
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    def _read_all(self, tenant_id: str) -> dict[str, dict[str, Any]]:
        p = self._vault_path(tenant_id)
        if not p.exists():
            return {}
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:  # noqa: BLE001
            return {}

    def _write_all(self, tenant_id: str, data: dict[str, dict[str, Any]]) -> Path:
        p = self._vault_path(tenant_id)
        tmp = p.with_suffix(".json.tmp")
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.chmod(tmp, 0o600)
        os.replace(tmp, p)
        os.chmod(p, 0o600)
        return p

    def upsert_mailbox(
        self,
        tenant_id: str,
        mailbox_ref: str,
        config: dict[str, Any],
    ) -> dict[str, Any]:
        """Store read-only IMAP / HTTP JSON / local inbox config with `0o600` permissions & SSRF host check."""
        mref = self._check_id(mailbox_ref, "mailbox_ref")
        provider = str(config.get("provider") or "local").lower().strip()
        if provider not in ("imap", "http_json", "local"):
            raise ValueError(f"unsupported mailbox provider: {provider!r} (expected 'imap', 'http_json', or 'local')")
        entry: dict[str, Any] = {
            "mailbox_ref": mref,
            "provider": provider,
            "address": str(config.get("address") or ""),
            "allowed_domains": [str(d) for d in (config.get("allowed_domains") or []) if d],
            "updated_at": round(time.time(), 2),
        }
        if provider == "imap":
            host = str(config.get("host") or "").strip()
            port = int(config.get("port") or 993)
            username = str(config.get("username") or "").strip()
            password = str(config.get("password") or "")
            if not host or not username or not password:
                raise ValueError("imap mailbox requires non-empty host, username, and password")
            validate_public_mailbox_host(host, port=port)
            entry.update({
                "host": host,
                "port": port,
                "username": username,
                "password": password,
                "folder": str(config.get("folder") or "INBOX"),
            })
        elif provider == "http_json":
            url = str(config.get("url") or "").strip()
            if not url.startswith(("https://", "http://")):
                raise ValueError("http_json mailbox requires valid http(s) url")
            parsed_u = urlparse(url)
            validate_public_mailbox_host(parsed_u.hostname or "", port=parsed_u.port or (443 if parsed_u.scheme == "https" else 80))
            entry.update({
                "url": url,
                "headers": dict(config.get("headers") or {}),
            })

        with self._lock:
            all_boxes = self._read_all(tenant_id)
            all_boxes[mref] = entry
            self._write_all(tenant_id, all_boxes)
        return self._redact(entry)

    @staticmethod
    def _redact(entry: dict[str, Any]) -> dict[str, Any]:
        safe = {
            "mailbox_ref": entry.get("mailbox_ref"),
            "provider": entry.get("provider"),
            "address": entry.get("address") or entry.get("username") or "",
            "allowed_domains": list(entry.get("allowed_domains") or []),
            "updated_at": entry.get("updated_at"),
        }
        if entry.get("provider") == "imap":
            safe["host"] = entry.get("host")
            safe["port"] = entry.get("port")
            safe["folder"] = entry.get("folder", "INBOX")
        elif entry.get("provider") == "http_json":
            u = urlparse(str(entry.get("url") or ""))
            safe["endpoint_host"] = u.hostname or ""
        return safe

    def get_mailbox(self, tenant_id: str, mailbox_ref: str) -> dict[str, Any] | None:
        mref = self._check_id(mailbox_ref, "mailbox_ref")
        with self._lock:
            return self._read_all(tenant_id).get(mref)

    def list_mailboxes(self, tenant_id: str) -> list[dict[str, Any]]:
        """List redacted mailbox summaries (0 passwords/headers exposed)."""
        with self._lock:
            all_boxes = self._read_all(tenant_id)
        return [self._redact(v) for _, v in sorted(all_boxes.items())]

    def deliver_local_email(
        self,
        tenant_id: str,
        mailbox_ref: str,
        *,
        sender: str,
        subject: str,
        body: str,
        recipient: str = "",
        ts: float | None = None,
    ) -> str:
        """Deliver an inbound message to a local/webhook inbox (`0o600` JSONL) for testing or webhook push."""
        mref = self._check_id(mailbox_ref, "mailbox_ref")
        with self._lock:
            all_boxes = self._read_all(tenant_id)
            if mref not in all_boxes:
                all_boxes[mref] = {
                    "mailbox_ref": mref,
                    "provider": "local",
                    "address": recipient or "",
                    "allowed_domains": [],
                    "updated_at": round(time.time(), 2),
                }
                self._write_all(tenant_id, all_boxes)
            msg_ts = float(ts if ts is not None else time.time())
            msg_id = hashlib.sha1(
                f"{msg_ts}:{sender}:{recipient}:{subject}:{body[:128]}".encode("utf-8")
            ).hexdigest()[:16]
            rec = {
                "id": msg_id,
                "ts": msg_ts,
                "sender": sender,
                "recipient": recipient,
                "subject": subject,
                "body": body,
            }
            ipath = self._local_inbox_path(tenant_id, mref)
            fd = os.open(str(ipath), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            os.chmod(ipath, 0o600)
        return msg_id

    def mark_consumed(self, tenant_id: str, mailbox_ref: str, msg_id: str) -> None:
        with self._lock:
            self._consumed_ids.add(f"{tenant_id}:{mailbox_ref}:{msg_id}")

    def is_consumed(self, tenant_id: str, mailbox_ref: str, msg_id: str) -> bool:
        with self._lock:
            return f"{tenant_id}:{mailbox_ref}:{msg_id}" in self._consumed_ids

    def fetch_recent_messages(
        self,
        tenant_id: str,
        mailbox_ref: str,
        *,
        limit: int = 15,
    ) -> list[dict[str, Any]]:
        """Fetch raw messages internally on the host (NEVER expose return value directly to LLMs!)."""
        cfg = self.get_mailbox(tenant_id, mailbox_ref)
        if not cfg:
            return []
        provider = cfg.get("provider", "local")
        if provider == "local":
            ipath = self._local_inbox_path(tenant_id, mailbox_ref)
            if not ipath.exists():
                return []
            lines = ipath.read_text(encoding="utf-8", errors="replace").splitlines()
            msgs: list[dict[str, Any]] = []
            for ln in lines[-max(1, limit):]:
                if not ln.strip():
                    continue
                try:
                    msgs.append(json.loads(ln))
                except json.JSONDecodeError:
                    continue
            return list(reversed(msgs))

        if provider == "http_json":
            url_s = str(cfg["url"])
            pu = urlparse(url_s)
            # Re-validate DNS on every fetch to defeat DNS-rebinding SSRF; disallow redirects to private networks
            validate_public_mailbox_host(pu.hostname or "", port=pu.port or (443 if pu.scheme == "https" else 80))
            resp = requests.get(
                url_s,
                headers=dict(cfg.get("headers") or {}),
                timeout=6.0,
                allow_redirects=False,
            )
            if 300 <= resp.status_code < 400:
                raise PermissionError("SSRF guard: mailbox HTTP redirects are disallowed")
            resp.raise_for_status()
            payload = resp.json()
            items = payload.get("messages", []) if isinstance(payload, dict) else (payload if isinstance(payload, list) else [])
            out: list[dict[str, Any]] = []
            for idx, it in enumerate(items[:limit]):
                if not isinstance(it, dict):
                    continue
                body = str(it.get("body") or it.get("html") or it.get("text") or "")
                subj = str(it.get("subject") or "")
                sender = str(it.get("sender") or it.get("from") or "")
                rcpt = str(it.get("recipient") or it.get("to") or "")
                mid = str(it.get("id") or hashlib.sha1(f"{idx}:{sender}:{subj}:{body[:80]}".encode("utf-8")).hexdigest()[:16])
                out.append({
                    "id": mid,
                    "ts": float(it.get("ts") or it.get("timestamp") or time.time()),
                    "sender": sender,
                    "recipient": rcpt,
                    "subject": subj,
                    "body": body,
                })
            return out

        if provider == "imap":
            host_s = str(cfg["host"])
            port_i = int(cfg.get("port") or 993)
            validate_public_mailbox_host(host_s, port=port_i)
            conn = imaplib.IMAP4_SSL(host_s, port_i, timeout=8.0)
            try:
                conn.login(str(cfg["username"]), str(cfg["password"]))
                conn.select(str(cfg.get("folder") or "INBOX"), readonly=True)
                typ, data = conn.search(None, "ALL")
                if typ != "OK" or not data or not data[0]:
                    return []
                uids = data[0].split()[-max(1, limit):]
                out = []
                for uid in reversed(uids):
                    ftyp, fdata = conn.fetch(uid, "(RFC822)")
                    if ftyp != "OK" or not fdata:
                        continue
                    raw_bytes = b""
                    for part in fdata:
                        if isinstance(part, tuple) and len(part) >= 2 and isinstance(part[1], (bytes, bytearray)):
                            raw_bytes = bytes(part[1])
                            break
                    if not raw_bytes:
                        continue
                    msg = email.message_from_bytes(raw_bytes, policy=email.policy.compat32)
                    subj = _decode_mime_header(msg.get("Subject"))
                    sender = _decode_mime_header(msg.get("From"))
                    rcpt = _decode_mime_header(msg.get("Delivered-To") or msg.get("To"))
                    msg_ts = time.time()
                    if msg.get("Date"):
                        try:
                            msg_ts = parsedate_to_datetime(str(msg.get("Date"))).timestamp()
                        except Exception:  # noqa: BLE001
                            pass
                    mid = str(msg.get("Message-ID") or uid.decode("ascii", "ignore")).strip()
                    out.append({
                        "id": mid,
                        "ts": msg_ts,
                        "sender": sender,
                        "recipient": rcpt,
                        "subject": subj,
                        "body": _extract_email_body(msg),
                    })
                return out
            finally:
                try:
                    conn.logout()
                except Exception:  # noqa: BLE001
                    pass

        return []


def poll_verification(
    vault: MailboxVault,
    tenant_id: str,
    mailbox_ref: str,
    *,
    allowed_site: str = "",
    sender_hint: str = "",
    recipient_hint: str = "",
    since_ts: float = 0.0,
    timeout: float = 12.0,
    poll_interval: float = 1.2,
    consume: bool = True,
) -> dict[str, Any]:
    """Poll host-side mailbox for a sanitized OTP code or domain-verified activation link.

    Returns `{"ok": bool, "otp_code": str|None, "verify_url": str|None, "error": str|None}`.
    """
    cfg = vault.get_mailbox(tenant_id, mailbox_ref)
    if not cfg:
        return {"ok": False, "otp_code": None, "verify_url": None, "error": f"mailbox_not_configured:{mailbox_ref}"}

    extra_domains = list(cfg.get("allowed_domains") or [])
    deadline = time.time() + max(0.02, float(timeout))
    shint = (sender_hint or "").strip().lower()
    rhint = (recipient_hint or "").strip().lower()

    while True:
        try:
            messages = vault.fetch_recent_messages(tenant_id, mailbox_ref, limit=20)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "otp_code": None, "verify_url": None, "error": f"mailbox_fetch_error:{type(exc).__name__}"}

        site_root = registrable_root_domain(allowed_site)
        site_stem = site_root.split(".")[0] if site_root else ""
        ranked_msgs = sorted(
            messages,
            key=lambda m: (
                1 if (site_stem and site_stem in str(m.get("sender") or "").lower()) else 0,
                float(m.get("ts") or 0.0),
            ),
            reverse=True,
        )
        for msg in ranked_msgs:
            mid = str(msg.get("id") or "")
            if mid and vault.is_consumed(tenant_id, mailbox_ref, mid):
                continue
            mts = float(msg.get("ts") or 0.0)
            if since_ts > 0 and mts > 0 and mts < (since_ts - 300.0):
                continue
            if rhint and not _recipient_matches(str(msg.get("recipient") or ""), rhint):
                continue
            sender = str(msg.get("sender") or "").lower()
            subj = str(msg.get("subject") or "")
            if shint and (shint not in sender) and (shint not in subj.lower()):
                continue

            extracted = extract_safe_verification(
                subj,
                str(msg.get("body") or ""),
                allowed_site=allowed_site,
                extra_allowed_domains=extra_domains,
            )
            if extracted["otp_code"] or extracted["verify_url"]:
                if consume and mid:
                    vault.mark_consumed(tenant_id, mailbox_ref, mid)
                return {
                    "ok": True,
                    "otp_code": extracted["otp_code"],
                    "verify_url": extracted["verify_url"],
                    "error": None,
                }

        rem = deadline - time.time()
        if rem <= 0:
            break
        time.sleep(min(rem, max(0.02, poll_interval)))

    return {"ok": False, "otp_code": None, "verify_url": None, "error": "otp_timeout"}
