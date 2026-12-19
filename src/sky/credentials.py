"""Host-Side Zero-Knowledge Credential & RFC 6238 TOTP 2FA Vault (`0o600`).

Security invariants (AGENTS.md Rule #6 & v1.3 Slice 2 #19):
  1. **Zero secrets inside container**: Account passwords, API tokens, and TOTP seeds live exclusively
     on the host under `<tenants_dir>/<tenant_id>/credentials.json` (`0o600`), never inside
     `browser_data/` or `media/` bind mounts.
  2. **Zero secrets in LLM prompts, step logs, SQLite, or X11 clipboard**: The planner only emits
     symbolic references (`{"type":"type_secret","field":"password"}` or `{"type":"type_totp"}`).
     Secrets are resolved inside the host runtime right at XTEST physical key-tap time.
  3. **Strict Anti-Phishing Domain Guard (`allowed_domains`)**: Enforces `current_site`, live `active_url`,
     `window_title` URL/domain inspection, lookalike brand-impersonation blocking across `observed_domains`,
     and most-recent non-CDN navigation domain verification (`recent_domains`).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import struct
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from .mailbox import registrable_root_domain
from .profiles import default_root

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_FIELD_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_TITLE_URL_RE = re.compile(r"https?://([A-Za-z0-9.-]+\.[A-Za-z]{2,24})(?:[:/\s]|$)", re.IGNORECASE)
_TITLE_DOMAIN_RE = re.compile(
    r"\b([A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+)\b"
)
_COMMON_WEB_TLDS = frozenset({
    "com", "net", "org", "io", "co", "ai", "app", "dev", "xyz", "me", "info", "biz",
    "uk", "cn", "jp", "de", "fr", "au", "ca", "in", "br", "do", "tv", "cc", "gg", "sh", "so",
})
_BENIGN_INFRA_ROOTS = frozenset({
    # Browser vendor & TLS PKI / OCSP / CRL infrastructure
    "mozilla.com", "mozilla.org", "mozilla.net", "firefox.com", "openh264.org",
    "pki.goog", "lencr.org", "digicert.com", "sectigo.com", "usertrust.com",
    "letsencrypt.org", "globalsign.com", "entrust.net", "identrust.com", "amazontrust.com",
    "godaddy.com", "ssl.com", "buypass.com", "harica.gr", "trust-provider.com",
    # Login-page embedded anti-bot / challenge / fraud-telemetry SDKs
    "recaptcha.net", "hcaptcha.com", "arkoselabs.com", "funcaptcha.com",
    "datadome.co", "protechts.net", "perimeterx.net", "px-cdn.net", "px-cloud.net", "pxchk.net",
    "kasada.io", "fpjs.io", "fingerprint.com",
    # Crash reporting, consent banners, fonts & global static CDNs
    "sentry.io", "googletagmanager.com", "google-analytics.com", "doubleclick.net",
    "onetrust.com", "cookielaw.org", "cloudflare.com", "cloudflareinsights.com",
    "cloudfront.net", "fastly.net", "akamaized.net", "akamaihd.net", "edgekey.net", "edgesuite.net",
    "cdn-apple.com", "gstatic.com", "googleapis.com", "googleusercontent.com",
    "jsdelivr.net", "unpkg.com", "fontawesome.com", "typekit.net",
    "intercom.io", "intercomcdn.com", "segment.io", "segment.com", "branch.io",
    # Official platform static asset / shortener domains
    "redditstatic.com", "redditmedia.com", "redd.it",
    "twimg.com", "t.co", "xhscdn.com", "licdn.com",
    "tiktokcdn.com", "byteimg.com", "ibytedtos.com", "ttwstatic.com",
})
# Exact SSO widget hosts embedded on third-party login pages (NEVER whitelist bare `google.com`,
# so `docs.google.com` / `sites.google.com` form-phishing pages remain 100% blocked!).
_BENIGN_EXACT_SUBRESOURCE_HOSTS = frozenset({
    "accounts.google.com",
    "apis.google.com",
    "clients1.google.com",
    "clients2.google.com",
    "clients3.google.com",
    "clients4.google.com",
    "appleid.apple.com",
    "appleid.cdn-apple.com",
})

_BENIGN_PKI_VENDOR_ROOTS = frozenset({
    "apple.com",
    "microsoft.com",
    "amazonaws.com",
})

_ALGO_MAP = {
    "SHA1": hashlib.sha1,
    "SHA256": hashlib.sha256,
    "SHA512": hashlib.sha512,
}


def normalize_domain_entry(raw: str) -> str:
    val = (raw or "").strip().lower()
    if not val:
        return ""
    if "://" in val:
        host = (urlparse(val).hostname or "").lower().strip(".")
    else:
        host = val.split("/")[0].split(":")[0].strip(".")
    return host


def domain_matches_allowlist(candidate_host_or_url: str, allowed_domains: list[str] | set[str]) -> bool:
    """Return True if `candidate_host_or_url` matches or is a subdomain/same-registrable-root of `allowed_domains`."""
    clean_allowed = [normalize_domain_entry(d) for d in (allowed_domains or []) if normalize_domain_entry(d)]
    if not clean_allowed:
        return True
    cand_host = normalize_domain_entry(candidate_host_or_url)
    if not cand_host:
        return False
    cand_root = registrable_root_domain(cand_host)
    for dom in clean_allowed:
        if cand_host == dom or cand_host.endswith("." + dom):
            return True
        dom_root = registrable_root_domain(dom)
        if cand_root and dom_root and cand_root == dom_root:
            if dom == dom_root or dom == f"www.{dom_root}":
                return True
    return False


def _extract_brand_stems(allowed_domains: list[str] | set[str] | None) -> set[str]:
    stems: set[str] = set()
    for raw in (allowed_domains or []):
        dom = normalize_domain_entry(raw)
        if not dom:
            continue
        d_root = registrable_root_domain(dom) or dom
        stem = d_root.split(".", 1)[0].strip().lower()
        if len(stem) >= 3:
            stems.add(stem)
    return stems


def _has_subdomain_brand_spoof(host: str, brand_stems: set[str]) -> bool:
    if not host or not brand_stems:
        return False
    cand_root = registrable_root_domain(host)
    cand_labels = [lbl for lbl in host.split(".") if lbl]
    root_label_cnt = len([lbl for lbl in cand_root.split(".") if lbl]) if cand_root else 2
    sub_labels = cand_labels[:-root_label_cnt] if len(cand_labels) > root_label_cnt else []
    for sl in sub_labels:
        if sl in brand_stems:
            return True
        if "-" in sl or "_" in sl:
            tokens = [t for t in re.split(r"[-_]+", sl) if t]
            if any(t in brand_stems for t in tokens):
                return True
    return False


def is_benign_subresource_domain(
    host_or_url: str,
    allowed_domains: list[str] | set[str] | None = None,
) -> bool:
    """Return True for root-anchored PKI/OCSP, exact SSO button iframe, anti-bot SDK, or brand-matched static CDN hosts."""
    host = normalize_domain_entry(host_or_url)
    if not host:
        return False
    brand_stems = _extract_brand_stems(allowed_domains)
    if brand_stems and _has_subdomain_brand_spoof(host, brand_stems):
        return False
    if host in _BENIGN_EXACT_SUBRESOURCE_HOSTS:
        return True
    root = registrable_root_domain(host)
    if root in _BENIGN_INFRA_ROOTS:
        return True
    if root in _BENIGN_PKI_VENDOR_ROOTS and host.startswith(("ocsp.", "ocsp2.", "crl.", "crl3.", "crl4.")):
        return True
    if brand_stems:
        first_lbl = (root or host).split(".", 1)[0]
        if "-" not in first_lbl and "_" not in first_lbl:
            for sfx in ("static", "assets", "media", "cdn", "img"):
                if first_lbl.endswith(sfx) and first_lbl[:-len(sfx)] in brand_stems:
                    return True
    return False


is_benign_static_cdn_domain = is_benign_subresource_domain


def is_lookalike_phishing_domain(
    candidate_host_or_url: str,
    allowed_domains: list[str] | set[str],
) -> bool:
    """Detect brand-impersonation lookalike phishing hosts (e.g. `reddit-login.evil.xyz`, `certs.reddit-login.evil.xyz`).

    Distinguishes hyphenated/subdomain brand spoofing on foreign registrable roots from legitimate brand-matched
    static asset CDNs like `redditstatic.com`.
    """
    clean_allowed = [normalize_domain_entry(d) for d in (allowed_domains or []) if normalize_domain_entry(d)]
    if not clean_allowed:
        return False
    cand_host = normalize_domain_entry(candidate_host_or_url)
    if not cand_host or domain_matches_allowlist(cand_host, clean_allowed):
        return False

    brand_stems = _extract_brand_stems(clean_allowed)
    if not brand_stems:
        return False

    # 1. Subdomain brand spoofing (`reddit.evil.xyz`, `certs.reddit-login.evil.xyz`, `reddit-login.cloudfront.net`)
    if _has_subdomain_brand_spoof(cand_host, brand_stems):
        return True

    # 2. Registrable-root hyphen/underscore brand spoofing (`reddit-login.xyz`, `my-reddit.net`),
    #    excluding fixed vendor infrastructure roots like `cdn-apple.com` / `google-analytics.com`.
    cand_root = registrable_root_domain(cand_host)
    if cand_root not in _BENIGN_INFRA_ROOTS:
        cand_labels = [lbl for lbl in cand_host.split(".") if lbl]
        for lbl in cand_labels[:-1]:
            if "-" in lbl or "_" in lbl:
                tokens = [t for t in re.split(r"[-_]+", lbl) if t]
                if any(t in brand_stems for t in tokens):
                    return True
    return False


def extract_foreign_domain_from_title(window_title: str, allowed_domains: list[str]) -> str | None:
    """Return an untrusted domain if `window_title` explicitly displays a foreign URL/hostname."""
    title = (window_title or "").strip()
    if not title or not allowed_domains:
        return None
    for m in _TITLE_URL_RE.finditer(title):
        h = normalize_domain_entry(m.group(1))
        if h and not domain_matches_allowlist(h, allowed_domains):
            return h
    for m in _TITLE_DOMAIN_RE.finditer(title):
        cand = m.group(1).lower().strip(".")
        parts = cand.split(".")
        if len(parts) >= 2 and parts[-1] in _COMMON_WEB_TLDS and not all(p.isdigit() for p in parts):
            if not domain_matches_allowlist(cand, allowed_domains):
                return cand
    return None


def parse_totp_config(secret_or_uri: str) -> dict[str, Any]:
    """Parse and validate either an `otpauth://totp/...` URI or a raw Base32 TOTP secret."""
    raw = (secret_or_uri or "").strip()
    if not raw:
        raise ValueError("TOTP secret must not be empty")

    algo = "SHA1"
    digits = 6
    period = 30
    secret_b32 = raw

    if raw.lower().startswith("otpauth://"):
        parsed = urlparse(raw)
        otp_type = (parsed.netloc or "").strip().lower()
        if otp_type != "totp":
            raise ValueError(f"unsupported otpauth type {otp_type!r}: expected 'totp'")
        qs = parse_qs(parsed.query)
        if not qs.get("secret") or not qs["secret"][0].strip():
            raise ValueError("otpauth:// URI missing `secret` query parameter")
        secret_b32 = unquote(qs["secret"][0]).strip()
        if qs.get("algorithm"):
            algo = qs["algorithm"][0].strip().upper().replace("-", "")
        if qs.get("digits"):
            digits = int(qs["digits"][0])
        if qs.get("period"):
            period = int(qs["period"][0])

    if algo not in _ALGO_MAP:
        raise ValueError(f"unsupported TOTP HMAC algorithm: {algo!r}")
    if digits not in (6, 7, 8):
        raise ValueError(f"unsupported TOTP digits={digits}: expected 6..8")
    if not (10 <= period <= 120):
        raise ValueError(f"unsupported TOTP period={period}: expected 10..120")

    cleaned_b32 = re.sub(r"[\s\-]+", "", secret_b32).upper().rstrip("=")
    if not cleaned_b32:
        raise ValueError("TOTP Base32 secret is empty after normalization")
    pad_len = (-len(cleaned_b32)) % 8
    padded_b32 = cleaned_b32 + ("=" * pad_len)
    try:
        key_bytes = base64.b32decode(padded_b32, casefold=True)
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"invalid Base32 TOTP secret: {exc}") from exc
    if not key_bytes:
        raise ValueError("decoded TOTP key must not be empty")

    return {
        "key_bytes": key_bytes,
        "algorithm": algo,
        "digits": digits,
        "period": period,
    }


def compute_totp(
    secret_or_uri: str,
    *,
    for_time: float | None = None,
    period: int | None = None,
    digits: int | None = None,
    min_remaining_s: float = 2.5,
) -> tuple[str, int]:
    """Compute RFC 6238 TOTP code `(code_str, seconds_remaining_in_window)`.

    When `for_time is None` (live physical injection) and the current 30s window has `<= min_remaining_s`
    left, automatically waits into the fresh window so the 6-digit code never expires mid-submit!
    """
    cfg = parse_totp_config(secret_or_uri)
    eff_period = int(period if period is not None else cfg["period"])
    eff_digits = int(digits if digits is not None else cfg["digits"])
    algo_fn = _ALGO_MAP[cfg["algorithm"]]

    now = time.time() if for_time is None else float(for_time)
    rem_float = eff_period - (now % eff_period)
    if for_time is None and 0.0 < rem_float <= max(0.0, float(min_remaining_s)):
        time.sleep(rem_float + 0.12)
        now = time.time()
        rem_float = eff_period - (now % eff_period)

    counter = int(now // eff_period)
    msg = struct.pack(">Q", counter)
    digest = hmac.new(cfg["key_bytes"], msg, algo_fn).digest()
    offset = digest[-1] & 0x0F
    binary = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    code = str(binary % (10 ** eff_digits)).zfill(eff_digits)
    return code, max(1, int(rem_float))


class CredentialVault:
    """Host-only (`0o600`) tenant credential & TOTP 2FA store."""

    def __init__(self, root: Path | str | None = None):
        self.root = Path(root) if root else default_root()
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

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
            raise PermissionError("tenant credential path traversal blocked")
        tdir.mkdir(parents=True, exist_ok=True)
        return tdir / "credentials.json"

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

    @staticmethod
    def _available_fields_for_entry(entry: dict[str, Any]) -> list[str]:
        fields: list[str] = []
        if entry.get("username"):
            fields.append("username")
        if entry.get("password"):
            fields.append("password")
        if entry.get("totp_secret"):
            fields.append("totp")
        extra = entry.get("extra_secrets")
        if isinstance(extra, dict):
            for k in sorted(extra.keys()):
                if extra.get(k) and k not in fields:
                    fields.append(str(k))
        return fields

    @classmethod
    def _redact(cls, entry: dict[str, Any]) -> dict[str, Any]:
        extra = entry.get("extra_secrets")
        extra_keys = sorted(str(k) for k, v in (extra.items() if isinstance(extra, dict) else []) if v)
        return {
            "credential_ref": entry.get("credential_ref"),
            "has_username": bool(entry.get("username")),
            "has_password": bool(entry.get("password")),
            "has_totp": bool(entry.get("totp_secret")),
            "extra_keys": extra_keys,
            "available_fields": cls._available_fields_for_entry(entry),
            "allowed_domains": list(entry.get("allowed_domains") or []),
            "updated_at": entry.get("updated_at"),
        }

    def upsert_credential(
        self,
        tenant_id: str,
        credential_ref: str,
        *,
        username: str | None = None,
        password: str | None = None,
        totp_secret: str | None = None,
        extra_secrets: dict[str, str] | None = None,
        allowed_domains: list[str] | None = None,
    ) -> dict[str, Any]:
        """Create or update a host-side credential record (`0o600`), returning ONLY redacted metadata."""
        cref = self._check_id(credential_ref, "credential_ref")
        if totp_secret is not None and str(totp_secret).strip() != "":
            parse_totp_config(str(totp_secret))

        clean_extra: dict[str, str] | None = None
        if extra_secrets is not None:
            clean_extra = {}
            for k, v in dict(extra_secrets).items():
                ks = str(k).strip()
                if not _FIELD_RE.match(ks) or ks in ("username", "password", "totp"):
                    raise ValueError(f"invalid extra_secrets key: {k!r}")
                if v is not None and str(v) != "":
                    clean_extra[ks] = str(v)

        clean_domains: list[str] | None = None
        if allowed_domains is not None:
            seen_d: list[str] = []
            for d in allowed_domains:
                nd = normalize_domain_entry(str(d))
                if nd and nd not in seen_d:
                    seen_d.append(nd)
            clean_domains = seen_d

        with self._lock:
            all_creds = self._read_all(tenant_id)
            prev = dict(all_creds.get(cref) or {})
            entry: dict[str, Any] = {
                "credential_ref": cref,
                "username": str(prev.get("username") or "") if username is None else str(username),
                "password": str(prev.get("password") or "") if password is None else str(password),
                "totp_secret": (
                    str(prev.get("totp_secret") or "")
                    if totp_secret is None
                    else str(totp_secret).strip()
                ),
                "extra_secrets": (
                    dict(prev.get("extra_secrets") or {})
                    if clean_extra is None
                    else clean_extra
                ),
                "allowed_domains": (
                    list(prev.get("allowed_domains") or [])
                    if clean_domains is None
                    else clean_domains
                ),
                "updated_at": round(time.time(), 2),
            }
            all_creds[cref] = entry
            self._write_all(tenant_id, all_creds)
        return self._redact(entry)

    def delete_credential(self, tenant_id: str, credential_ref: str) -> bool:
        cref = self._check_id(credential_ref, "credential_ref")
        with self._lock:
            all_creds = self._read_all(tenant_id)
            if cref not in all_creds:
                return False
            all_creds.pop(cref, None)
            self._write_all(tenant_id, all_creds)
            return True

    def list_credentials(self, tenant_id: str) -> list[dict[str, Any]]:
        """Return strictly redacted credential metadata summaries (0 raw secrets)."""
        with self._lock:
            all_creds = self._read_all(tenant_id)
        return [self._redact(v) for _, v in sorted(all_creds.items())]

    def get_redacted(self, tenant_id: str, credential_ref: str) -> dict[str, Any] | None:
        cref = self._check_id(credential_ref, "credential_ref")
        with self._lock:
            entry = self._read_all(tenant_id).get(cref)
        return self._redact(entry) if entry else None

    def available_fields(self, tenant_id: str, credential_ref: str) -> list[str]:
        meta = self.get_redacted(tenant_id, credential_ref)
        return list(meta.get("available_fields") or []) if meta else []

    def resolve_secret(
        self,
        tenant_id: str,
        credential_ref: str,
        field: str,
        *,
        current_site: str = "",
        observed_domains: list[str] | None = None,
        recent_domains: list[str] | None = None,
        active_url: str = "",
        window_title: str = "",
        min_totp_remaining_s: float = 2.5,
    ) -> tuple[str, dict[str, Any]]:
        """Resolve a secret or live RFC 6238 TOTP code on the host after enforcing anti-phishing `allowed_domains`."""
        cref = self._check_id(credential_ref, "credential_ref")
        fname = (field or "").strip()
        if not _FIELD_RE.match(fname):
            raise ValueError(f"invalid credential field: {field!r}")

        with self._lock:
            entry = self._read_all(tenant_id).get(cref)
        if not entry:
            raise KeyError(f"credential_ref {cref!r} not found under tenant {tenant_id!r}")

        allowed = list(entry.get("allowed_domains") or [])
        if allowed:
            if not domain_matches_allowlist(current_site, allowed):
                raise PermissionError(
                    f"credential_domain_mismatch: site {current_site!r} not in allowed_domains {allowed}"
                )
            if active_url and not domain_matches_allowlist(active_url, allowed):
                raise PermissionError(
                    f"credential_domain_mismatch: active_url {active_url!r} not in allowed_domains {allowed}"
                )
            bad_title_dom = extract_foreign_domain_from_title(window_title, allowed)
            if bad_title_dom:
                raise PermissionError(
                    f"credential_domain_mismatch: window_title shows untrusted domain {bad_title_dom!r}"
                )
            if observed_domains:
                for obs_d in observed_domains:
                    if is_lookalike_phishing_domain(obs_d, allowed):
                        raise PermissionError(
                            f"credential_domain_mismatch: phishing lookalike domain {obs_d!r} blocked"
                        )
                if not any(domain_matches_allowlist(d, allowed) for d in observed_domains):
                    raise PermissionError(
                        "credential_domain_mismatch: proxy observed_domains do not include any allowed domain"
                    )
            if recent_domains:
                for rec_d in reversed(recent_domains):
                    if is_benign_subresource_domain(rec_d, allowed):
                        continue
                    if not domain_matches_allowlist(rec_d, allowed):
                        raise PermissionError(
                            f"credential_domain_mismatch: most recent navigation domain {rec_d!r} is outside allowed_domains"
                        )
                    break

        low_f = fname.lower()
        if low_f in ("totp", "2fa", "authenticator"):
            t_sec = str(entry.get("totp_secret") or "").strip()
            if not t_sec:
                raise KeyError(f"totp_secret not configured on credential_ref {cref!r}")
            code, rem = compute_totp(t_sec, min_remaining_s=min_totp_remaining_s)
            return code, {"kind": "totp", "field": "totp", "remaining_s": rem}

        if low_f == "username":
            val = str(entry.get("username") or "")
            if not val:
                raise KeyError(f"username not configured on credential_ref {cref!r}")
            return val, {"kind": "secret", "field": "username"}

        if low_f == "password":
            val = str(entry.get("password") or "")
            if not val:
                raise KeyError(f"password not configured on credential_ref {cref!r}")
            return val, {"kind": "secret", "field": "password"}

        extra = entry.get("extra_secrets")
        if isinstance(extra, dict) and fname in extra and extra[fname]:
            return str(extra[fname]), {"kind": "secret", "field": fname}

        raise KeyError(f"field {fname!r} not configured on credential_ref {cref!r}")
