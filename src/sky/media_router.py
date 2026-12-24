"""Media Routing, Zero-Retention Ephemeral Upload Pipe, and Two-Track Native Verification.

Architecture rules (v1.4 Slice 3):
  1. **Zero-CDP & Honest Media Routing**:
     - `GLOBAL` official API-capable platforms (`tiktok.com`, `youtube.com`, `instagram.com`,
       `x.com`, `linkedin.com`) route directly via `DirectPlatformPublisher` using `media_url` /
       `PULL_FROM_URL` / `video_url` with **0 bytes of video relayed through our server** and **0 containers**.
     - `CN` walled-garden sites (`xiaohongshu.com`, `douyin.com`, `channels.weixin.qq.com`,
       `bilibili.com`, `kuaishou.com`, `weibo.com`, `zhihu.com`) have no open direct API and route
       through `EphemeralBrowserPipe` / `EphemeralMediaLease`: streaming pull (SSRF-checked, 150MB cap),
       streaming SHA-256, hard same-platform `1 original video = 1 account` lock (`DuplicateSamePlatformVideoError`),
       lossless metadata stripping (0 re-encode, 0 pixel change), and 100% unlink cleanup on exit.
  2. **Two-Track Native Verification**:
     - Closed creator backends verify in the author's own `作品管理` (`T+0_inline` + `T+2.5h_early_screen`
       for canary/ab_probe, or `T+0_inline` + `T+24h_piggyback_pulse` with 0 extra cold starts for followers).
     - Public forums probe via same-tenant alternative proxy (`403`/`429`/login wall -> `"inconclusive"`).
"""
from __future__ import annotations

import hashlib
import ipaddress
import os
import re
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

import certifi
import requests
import urllib3

from .mailbox import validate_public_mailbox_host

_ORIG_REQUESTS_GET = requests.get

CN_WALLED_GARDEN_SITES: frozenset[str] = frozenset({
    "xiaohongshu.com",
    "douyin.com",
    "channels.weixin.qq.com",
    "bilibili.com",
    "kuaishou.com",
    "weibo.com",
    "zhihu.com",
})

GLOBAL_API_CAPABLE_SITES: frozenset[str] = frozenset({
    "tiktok.com",
    "youtube.com",
    "instagram.com",
    "x.com",
    "linkedin.com",
})

CREATOR_MANAGE_SITES: frozenset[str] = frozenset({
    "xiaohongshu.com",
    "douyin.com",
    "channels.weixin.qq.com",
    "tiktok.com",
    "youtube.com",
    "bilibili.com",
    "kuaishou.com",
    "instagram.com",
    "x.com",
    "linkedin.com",
})

DEFAULT_MAX_MEDIA_BYTES = 150 * 1024 * 1024  # 150 MiB

_SITE_ALIASES: dict[str, str] = {
    "twitter.com": "x.com",
    "youtu.be": "youtube.com",
    "studio.youtube.com": "youtube.com",
    "creator.xiaohongshu.com": "xiaohongshu.com",
    "creator.douyin.com": "douyin.com",
    "member.bilibili.com": "bilibili.com",
    "cp.kuaishou.com": "kuaishou.com",
    "studio.tiktok.com": "tiktok.com",
}

_MP4_CONTAINER_BOXES: frozenset[bytes] = frozenset({
    b"moov",
    b"trak",
    b"mdia",
    b"minf",
    b"stbl",
    b"edts",
    b"dinf",
})

_MP4_STRIP_BOXES: frozenset[bytes] = frozenset({b"udta", b"meta"})


class DuplicateSamePlatformVideoError(RuntimeError):
    """Raised when the same original video SHA-256 is reused across >1 account on the same platform."""


def normalize_site_domain(site: str) -> str:
    """Normalize a site name or URL to its canonical platform domain."""
    raw = (site or "").strip().lower()
    if not raw:
        return ""
    if "://" in raw:
        host = (urlparse(raw).hostname or "").strip().lower().strip(".")
    else:
        host = raw.split("/")[0].split(":")[0].strip(".")
    if host.startswith("www."):
        host = host[4:]
    if host in _SITE_ALIASES:
        return _SITE_ALIASES[host]
    for known in (*CN_WALLED_GARDEN_SITES, *GLOBAL_API_CAPABLE_SITES, "reddit.com", "linux.do"):
        if host == known or host.endswith("." + known):
            return known
    return host


def classify_platform_region(site: str) -> str:
    """Classify a platform into `'CN'` (walled garden) or `'GLOBAL'`."""
    norm = normalize_site_domain(site)
    if norm in CN_WALLED_GARDEN_SITES:
        return "CN"
    for cn_site in CN_WALLED_GARDEN_SITES:
        if norm == cn_site or norm.endswith("." + cn_site):
            return "CN"
    return "GLOBAL"


def _resolve_and_pin_public_ip(host: str, *, port: int) -> str:
    """Validate public host/IP and resolve a pinned IP once to prevent DNS rebinding TOCTOU."""
    validate_public_mailbox_host(host, port=port)
    clean_host = (host or "").strip().strip("[]")
    try:
        ipaddress.ip_address(clean_host.split("%", 1)[0])
        return clean_host
    except ValueError:
        pass

    infos = socket.getaddrinfo(clean_host, int(port or 443), type=socket.SOCK_STREAM)
    pinned: str | None = None
    for info in infos:
        ip_str = str(info[4][0]).split("%", 1)[0]
        addr = ipaddress.ip_address(ip_str)
        if (
            not addr.is_global
            or addr.is_private
            or addr.is_loopback
            or addr.is_link_local
            or addr.is_multicast
            or addr.is_reserved
            or addr.is_unspecified
        ):
            raise PermissionError(f"SSRF blocked: DNS resolved to non-public IP {ip_str!r} for {clean_host!r}")
        if pinned is None:
            pinned = ip_str
    if not pinned:
        raise ValueError(f"unable to resolve public IP for {clean_host!r}")
    return pinned


class _PinnedStreamResponse:
    """Minimal `requests.Response`-compatible streaming adapter backed by an IP-pinned urllib3 connection."""

    def __init__(self, conn: Any, raw_resp: Any) -> None:
        self._conn = conn
        self._raw = raw_resp
        self.status_code = int(raw_resp.status)
        self.headers = dict(raw_resp.headers.items()) if hasattr(raw_resp, "headers") else {}

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"media URL returned HTTP {self.status_code}")

    def iter_content(self, chunk_size: int = 65536):
        while True:
            blk = self._raw.read(chunk_size)
            if not blk:
                break
            yield blk

    def close(self) -> None:
        for obj in (self._raw, self._conn):
            try:
                obj.close()
            except Exception:  # noqa: BLE001
                pass


def pinned_public_stream_get(url: str, *, timeout: float = 20.0) -> _PinnedStreamResponse:
    """Perform an IP-pinned streaming HTTP(S) GET with TLS SNI/cert verification and no redirects."""
    raw = _validate_public_media_url(url)
    parsed = urlparse(raw)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").strip()
    port = parsed.port or (443 if scheme == "https" else 80)
    pinned_ip = _resolve_and_pin_public_ip(host, port=port)

    req_target = parsed.path or "/"
    if parsed.query:
        req_target = f"{req_target}?{parsed.query}"
    host_header = f"[{host}]" if ":" in host else host
    if parsed.port is not None:
        host_header = f"{host_header}:{parsed.port}"

    if scheme == "https":
        conn = urllib3.connection.HTTPSConnection(
            pinned_ip,
            port=port,
            timeout=timeout,
            server_hostname=host,
            assert_hostname=host,
            cert_reqs="CERT_REQUIRED",
            ca_certs=certifi.where(),
        )
    else:
        conn = urllib3.connection.HTTPConnection(pinned_ip, port=port, timeout=timeout)
    try:
        conn.request(
            "GET",
            req_target,
            headers={"Host": host_header, "User-Agent": "skydive-media-pipe/1.0", "Accept-Encoding": "identity"},
        )
        raw_resp = conn.getresponse()
        return _PinnedStreamResponse(conn, raw_resp)
    except BaseException:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass
        raise


def _validate_public_media_url(media_url: str) -> str:
    raw = (media_url or "").strip()
    if not raw:
        raise ValueError("media_url must not be empty")
    parsed = urlparse(raw)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise PermissionError(f"SSRF blocked: unsupported media_url scheme {scheme!r}")
    if parsed.username or parsed.password:
        raise PermissionError("SSRF blocked: credentials in media_url are disallowed")
    host = (parsed.hostname or "").strip()
    port = parsed.port or (443 if scheme == "https" else 80)
    validate_public_mailbox_host(host, port=port)
    return raw


def _call_token_resolver(
    token_resolver: Callable[..., str],
    *,
    tenant_id: str,
    site: str,
    account_id: str,
) -> str:
    try:
        tok = token_resolver(tenant_id, site, account_id)
    except TypeError:
        try:
            tok = token_resolver(tenant_id, site)
        except TypeError:
            tok = token_resolver(site)
    token_str = str(tok or "").strip()
    if not token_str:
        raise PermissionError(f"missing_oauth_token for {site} ({tenant_id})")
    return token_str


class DirectPlatformPublisher:
    """Zero-byte-relay publisher for `GLOBAL` platforms with official APIs."""

    _ENDPOINTS: dict[str, str] = {
        "tiktok.com": "https://open.tiktokapis.com/v2/post/publish/video/init/",
        "youtube.com": "https://www.googleapis.com/upload/youtube/v3/videos",
        "instagram.com": "https://graph.facebook.com/v19.0/me/media",
        "x.com": "https://api.x.com/2/tweets",
        "linkedin.com": "https://api.linkedin.com/rest/posts",
    }

    def __init__(
        self,
        *,
        token_resolver: Callable[..., str] | None = None,
        http_post: Callable[..., Any] | None = None,
        timeout: float = 15.0,
    ) -> None:
        self.token_resolver = token_resolver
        self.http_post = http_post or requests.post
        self.timeout = float(timeout)

    def publish(
        self,
        *,
        tenant_id: str,
        site: str,
        media_url: str,
        account_id: str = "",
        title: str = "",
        caption: str = "",
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        region = classify_platform_region(site)
        if region == "CN":
            raise PermissionError("domestic_platform_has_no_open_direct_api")

        norm_site = normalize_site_domain(site)
        if norm_site not in GLOBAL_API_CAPABLE_SITES:
            raise ValueError(f"platform {norm_site or site!r} does not have an official direct publish API")

        safe_url = _validate_public_media_url(media_url)
        if self.token_resolver is None:
            raise PermissionError(f"missing_oauth_token for {norm_site}")
        token = _call_token_resolver(
            self.token_resolver,
            tenant_id=tenant_id,
            site=norm_site,
            account_id=account_id,
        )

        endpoint = self._ENDPOINTS[norm_site]
        payload = self._build_payload(norm_site, safe_url, title=title, caption=caption, extra=extra or {})
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        }
        resp = self.http_post(
            endpoint,
            headers=headers,
            json=payload,
            timeout=self.timeout,
        )
        status_code = int(getattr(resp, "status_code", 200))
        if hasattr(resp, "raise_for_status"):
            resp.raise_for_status()
        elif status_code >= 400:
            raise RuntimeError(f"direct platform API returned status {status_code}")

        resp_data: Any = {}
        if hasattr(resp, "json"):
            try:
                resp_data = resp.json()
            except Exception:  # noqa: BLE001
                resp_data = {}
        elif isinstance(resp, dict):
            resp_data = resp

        return {
            "ok": True,
            "mode": "direct_api",
            "region": "GLOBAL",
            "site": norm_site,
            "endpoint": endpoint,
            "media_url": safe_url,
            "bytes_relayed": 0,
            "containers_started": 0,
            "status_code": status_code,
            "response": resp_data,
        }

    @staticmethod
    def _build_payload(
        site: str,
        media_url: str,
        *,
        title: str,
        caption: str,
        extra: dict[str, Any],
    ) -> dict[str, Any]:
        if site == "tiktok.com":
            return {
                "post_info": {
                    "title": (title or caption)[:150],
                    "privacy_level": extra.get("privacy_level", "PUBLIC_TO_EVERYONE"),
                },
                "source_info": {
                    "source": "PULL_FROM_URL",
                    "video_url": media_url,
                },
            }
        if site == "youtube.com":
            return {
                "video_url": media_url,
                "snippet": {
                    "title": (title or caption or "Untitled")[:100],
                    "description": caption,
                },
                "status": {
                    "privacyStatus": extra.get("privacyStatus", "public"),
                    "selfDeclaredMadeForKids": bool(extra.get("selfDeclaredMadeForKids", False)),
                },
            }
        if site == "instagram.com":
            return {
                "media_type": extra.get("media_type", "REELS"),
                "video_url": media_url,
                "caption": caption,
            }
        if site == "x.com":
            return {
                "text": caption or title,
                "media_url": media_url,
            }
        return {
            "commentary": caption or title,
            "media_url": media_url,
            "visibility": extra.get("visibility", "PUBLIC"),
        }


# ---------------------------------------------------------------------------
# Lossless Metadata Stripping (ffmpeg fast path + pure-Python JPEG / MP4)
# ---------------------------------------------------------------------------

def _strip_jpeg_bytes_lossless(data: bytes) -> tuple[bytes, int]:
    """Losslessly strip JPEG APP1..APP13 (EXIF/XMP/IPTC/ICC) and COM markers; 0 re-encoding."""
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        raise ValueError("not a valid JPEG SOI header")

    out = bytearray(b"\xff\xd8")
    pos = 2
    n = len(data)
    removed_markers = 0

    while pos < n:
        if data[pos] != 0xFF:
            # Unexpected trailing data; copy remainder verbatim
            out.extend(data[pos:])
            break
        # Skip padding 0xFF bytes
        while pos < n and data[pos] == 0xFF:
            pos += 1
        if pos >= n:
            break
        marker = data[pos]
        pos += 1

        if marker == 0x00:
            out.extend(b"\xff\x00")
            continue
        if marker == 0xD9:  # EOI
            out.extend(b"\xff\xd9")
            break
        if marker == 0x01 or (0xD0 <= marker <= 0xD7):  # TEM / RSTn standalone
            out.extend((0xFF, marker))
            continue

        if pos + 2 > n:
            raise ValueError("truncated JPEG marker length")
        seg_len = struct.unpack(">H", data[pos:pos + 2])[0]
        if seg_len < 2 or pos + seg_len > n:
            raise ValueError("invalid JPEG marker segment length")

        if marker == 0xDA:  # SOS: header + entropy-coded scan through EOI
            out.extend((0xFF, marker))
            out.extend(data[pos:])
            break

        if (0xE1 <= marker <= 0xED) or marker == 0xFE:
            removed_markers += 1
        else:
            out.extend((0xFF, marker))
            out.extend(data[pos:pos + seg_len])

        pos += seg_len

    return bytes(out), removed_markers


@dataclass
class _Mp4Box:
    box_type: bytes
    orig_start: int
    orig_end: int
    header_size: int
    ext_size: bool
    children: list["_Mp4Box"] | None = None
    raw_payload: bytes = b""


def _parse_mp4_boxes(data: bytes, start: int, end: int) -> list[_Mp4Box]:
    boxes: list[_Mp4Box] = []
    pos = start
    while pos + 8 <= end:
        size32, btype = struct.unpack(">I4s", data[pos:pos + 8])
        if size32 == 1:
            if pos + 16 > end:
                raise ValueError("truncated MP4 extended box header")
            size = struct.unpack(">Q", data[pos + 8:pos + 16])[0]
            hdr = 16
            ext = True
        elif size32 == 0:
            size = end - pos
            hdr = 8
            ext = False
        else:
            size = size32
            hdr = 8
            ext = False

        if size < hdr or pos + size > end:
            raise ValueError(f"invalid MP4 box size {size} for {btype!r}")

        box_end = pos + size
        if btype in _MP4_CONTAINER_BOXES:
            children = _parse_mp4_boxes(data, pos + hdr, box_end)
            boxes.append(_Mp4Box(btype, pos, box_end, hdr, ext, children=children))
        else:
            boxes.append(_Mp4Box(btype, pos, box_end, hdr, ext, raw_payload=data[pos + hdr:box_end]))
        pos = box_end
    return boxes


def _collect_stripped_mp4_spans(boxes: list[_Mp4Box], removed_spans: list[tuple[int, int]]) -> list[_Mp4Box]:
    kept: list[_Mp4Box] = []
    for box in boxes:
        if box.box_type in _MP4_STRIP_BOXES:
            removed_spans.append((box.orig_start, box.orig_end - box.orig_start))
            continue
        if box.children is not None:
            box.children = _collect_stripped_mp4_spans(box.children, removed_spans)
        kept.append(box)
    return kept


def _shift_offset(old_offset: int, removed_spans: list[tuple[int, int]]) -> int:
    delta = sum(length for start, length in removed_spans if start < old_offset)
    return max(0, old_offset - delta)


def _patch_stco_co64_payload(box_type: bytes, payload: bytes, removed_spans: list[tuple[int, int]]) -> bytes:
    if len(payload) < 8:
        return payload
    version_flags = payload[:4]
    count = struct.unpack(">I", payload[4:8])[0]
    if box_type == b"stco":
        expected = 8 + count * 4
        if len(payload) < expected:
            return payload
        out = bytearray(version_flags + payload[4:8])
        for i in range(count):
            off = struct.unpack(">I", payload[8 + i * 4:12 + i * 4])[0]
            out.extend(struct.pack(">I", _shift_offset(off, removed_spans)))
        out.extend(payload[expected:])
        return bytes(out)
    if box_type == b"co64":
        expected = 8 + count * 8
        if len(payload) < expected:
            return payload
        out = bytearray(version_flags + payload[4:8])
        for i in range(count):
            off = struct.unpack(">Q", payload[8 + i * 8:16 + i * 8])[0]
            out.extend(struct.pack(">Q", _shift_offset(off, removed_spans)))
        out.extend(payload[expected:])
        return bytes(out)
    return payload


def _serialize_mp4_boxes(boxes: list[_Mp4Box], removed_spans: list[tuple[int, int]]) -> bytes:
    out = bytearray()
    for box in boxes:
        if box.children is not None:
            body = _serialize_mp4_boxes(box.children, removed_spans)
        elif box.box_type in (b"stco", b"co64") and removed_spans:
            body = _patch_stco_co64_payload(box.box_type, box.raw_payload, removed_spans)
        else:
            body = box.raw_payload

        if box.ext_size or (8 + len(body)) > 0xFFFFFFFF:
            total = 16 + len(body)
            out.extend(struct.pack(">I4sQ", 1, box.box_type, total))
        else:
            total = 8 + len(body)
            out.extend(struct.pack(">I4s", total, box.box_type))
        out.extend(body)
    return bytes(out)


def _strip_mp4_bytes_lossless(data: bytes) -> tuple[bytes, int]:
    """Losslessly strip MP4 `udta`/`meta` boxes and patch `stco`/`co64` chunk offsets."""
    boxes = _parse_mp4_boxes(data, 0, len(data))
    removed_spans: list[tuple[int, int]] = []
    kept = _collect_stripped_mp4_spans(boxes, removed_spans)
    if not removed_spans:
        return data, 0
    return _serialize_mp4_boxes(kept, removed_spans), len(removed_spans)


def _detect_media_kind(path: Path, head: bytes) -> str:
    ext = path.suffix.lower()
    if head.startswith(b"\xff\xd8") or ext in (".jpg", ".jpeg"):
        return "jpeg"
    if (len(head) >= 8 and head[4:8] == b"ftyp") or ext in (".mp4", ".mov", ".m4v"):
        return "mp4"
    if head.startswith(b"\x89PNG\r\n\x1a\n") or ext == ".png":
        return "png"
    return "unknown"


def _strip_png_bytes_lossless(data: bytes) -> tuple[bytes, int]:
    """Strip ancillary text/time metadata chunks (`tEXt`, `zTXt`, `iTXt`, `tIME`, `eXIf`) from PNG losslessly."""
    sig = b"\x89PNG\r\n\x1a\n"
    if not data.startswith(sig):
        raise ValueError("not a valid PNG")
    strip_types = {b"tEXt", b"zTXt", b"iTXt", b"tIME", b"eXIf"}
    out = bytearray(sig)
    pos = len(sig)
    removed = 0
    while pos + 12 <= len(data):
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        ctype = data[pos + 4:pos + 8]
        chunk_end = pos + 12 + length
        if chunk_end > len(data):
            raise ValueError("truncated PNG chunk")
        if ctype in strip_types:
            removed += 1
        else:
            out.extend(data[pos:chunk_end])
        pos = chunk_end
        if ctype == b"IEND":
            break
    return bytes(out), removed


def strip_media_metadata_lossless(
    path: Path | str,
    *,
    force_python: bool = False,
) -> dict[str, Any]:
    """Losslessly strip metadata via `ffmpeg -map_metadata -1 -c copy`, with pure-Python JPEG/MP4/PNG fallback."""
    target = Path(path)
    if not target.is_file():
        raise FileNotFoundError(f"media file not found: {target}")

    orig_size = target.stat().st_size
    with target.open("rb") as fh:
        head = fh.read(32)
    kind = _detect_media_kind(target, head)

    ffmpeg_bin = None if force_python else shutil.which("ffmpeg")
    if ffmpeg_bin and kind in ("mp4", "jpeg", "png"):
        ext_map = {"mp4": ".mp4", "jpeg": ".jpg", "png": ".png"}
        out_name = f".strip_{os.getpid()}_{target.name}"
        if target.suffix.lower() not in (".mp4", ".mov", ".m4v", ".jpg", ".jpeg", ".png"):
            out_name = f".strip_{os.getpid()}_{target.stem}{ext_map[kind]}"
        tmp_out = target.with_name(out_name)
        try:
            proc = subprocess.run(
                [
                    ffmpeg_bin,
                    "-y",
                    "-v",
                    "error",
                    "-i",
                    str(target),
                    "-map_metadata",
                    "-1",
                    "-c",
                    "copy",
                    str(tmp_out),
                ],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            if proc.returncode == 0 and tmp_out.is_file() and tmp_out.stat().st_size > 0:
                os.replace(tmp_out, target)
                new_size = target.stat().st_size
                return {
                    "method": "ffmpeg",
                    "kind": kind,
                    "reencoded": False,
                    "orig_bytes": orig_size,
                    "final_bytes": new_size,
                    "removed_bytes": max(0, orig_size - new_size),
                }
        except Exception:  # noqa: BLE001
            pass
        finally:
            tmp_out.unlink(missing_ok=True)

    raw = target.read_bytes()
    removed_items = 0
    if kind == "jpeg":
        cleaned, removed_items = _strip_jpeg_bytes_lossless(raw)
    elif kind == "mp4":
        cleaned, removed_items = _strip_mp4_bytes_lossless(raw)
    elif kind == "png":
        cleaned, removed_items = _strip_png_bytes_lossless(raw)
    else:
        return {
            "method": "noop",
            "kind": kind,
            "reencoded": False,
            "orig_bytes": orig_size,
            "final_bytes": orig_size,
            "removed_bytes": 0,
            "removed_items": 0,
        }

    if cleaned != raw:
        tmp_py = target.with_name(f".pystrip_{os.getpid()}_{target.name}")
        try:
            tmp_py.write_bytes(cleaned)
            os.replace(tmp_py, target)
        finally:
            tmp_py.unlink(missing_ok=True)

    final_size = target.stat().st_size
    return {
        "method": "python",
        "kind": kind,
        "reencoded": False,
        "orig_bytes": orig_size,
        "final_bytes": final_size,
        "removed_bytes": max(0, orig_size - final_size),
        "removed_items": removed_items,
    }


# ---------------------------------------------------------------------------
# Ephemeral Browser Upload Pipe & Lease (0 MB Retained After Exit)
# ---------------------------------------------------------------------------

@dataclass
class EphemeralMediaLease:
    """Context-managed temporary file lease that guarantees 100% unlink & dir removal on `__exit__`."""

    path: Path
    temp_dir: Path
    tenant_id: str
    site: str
    sha256: str
    stripped_sha256: str
    size_bytes: int
    strip_info: dict[str, Any] = field(default_factory=dict)
    cleaned: bool = False

    def __enter__(self) -> "EphemeralMediaLease":
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> bool:
        self.cleanup()
        return False

    def cleanup(self) -> None:
        if self.cleaned:
            return
        try:
            if self.temp_dir.exists():
                for root, dirs, files in os.walk(self.temp_dir, topdown=False):
                    rp = Path(root)
                    for fn in files:
                        (rp / fn).unlink(missing_ok=True)
                    for dn in dirs:
                        try:
                            (rp / dn).rmdir()
                        except OSError:
                            pass
            self.path.unlink(missing_ok=True)
            shutil.rmtree(self.temp_dir, ignore_errors=True)
        finally:
            self.cleaned = True


class EphemeralBrowserPipe:
    """Zero-retention ephemeral media fetcher with SSRF, 150MB cap, SHA-256 same-platform lock, and lossless strip."""

    def __init__(
        self,
        *,
        max_bytes: int = DEFAULT_MAX_MEDIA_BYTES,
        ledger_checker: Callable[[str, str, str], Any] | None = None,
        http_get: Callable[..., Any] | None = None,
        work_dir: Path | str | None = None,
        strip_metadata: bool = True,
        force_python_strip: bool = False,
    ) -> None:
        self.max_bytes = int(max_bytes)
        self.ledger_checker = ledger_checker
        self._custom_http_get = http_get is not None
        self.http_get = http_get or requests.get
        self.work_dir = Path(work_dir) if work_dir is not None else None
        self.strip_metadata = bool(strip_metadata)
        self.force_python_strip = bool(force_python_strip)
        self._lock = threading.Lock()
        self._default_ledger: set[tuple[str, str, str]] = set()

    def lease(
        self,
        *,
        tenant_id: str,
        site: str,
        media_url: str = "",
        local_source_path: str | Path | None = None,
        filename_hint: str = "",
        trusted_local_roots: tuple[Path | str, ...] | list[Path | str] | None = None,
        timeout: float = 30.0,
    ) -> EphemeralMediaLease:
        if bool(media_url) == (local_source_path is not None):
            raise ValueError("provide exactly one of media_url or local_source_path")

        norm_site = normalize_site_domain(site)
        if not norm_site:
            raise ValueError("site must not be empty")

        if self.work_dir is not None:
            self.work_dir.mkdir(parents=True, exist_ok=True)
        tmp_dir = Path(tempfile.mkdtemp(prefix="sky_ephemeral_", dir=str(self.work_dir) if self.work_dir else None))
        tmp_path: Path | None = None

        try:
            if media_url:
                safe_url = _validate_public_media_url(media_url)
                name_from_url = Path(urlparse(safe_url).path).name
                fname = self._safe_filename(filename_hint or name_from_url or "upload.mp4")
                tmp_path = tmp_dir / fname
                sha256, total_bytes = self._stream_from_url(safe_url, tmp_path, timeout=timeout)
            else:
                src = Path(str(local_source_path))
                if src.is_symlink():
                    raise PermissionError("local_source_path symlink blocked")
                resolved_src = src.resolve()
                if trusted_local_roots is not None:
                    allowed = False
                    for r in trusted_local_roots:
                        rr = Path(r).resolve()
                        if resolved_src == rr or rr in resolved_src.parents:
                            allowed = True
                            break
                    if not allowed:
                        raise PermissionError(f"local_source_path outside trusted roots: {resolved_src}")
                if not resolved_src.is_file():
                    raise FileNotFoundError(f"local_source_path not found: {resolved_src}")
                fname = self._safe_filename(filename_hint or resolved_src.name or "upload.mp4")
                tmp_path = tmp_dir / fname
                sha256, total_bytes = self._stream_from_file(resolved_src, tmp_path)

            self._enforce_same_platform_lock(tenant_id, norm_site, sha256)

            strip_info: dict[str, Any] = {"method": "skipped", "reencoded": False}
            if self.strip_metadata:
                strip_info = strip_media_metadata_lossless(tmp_path, force_python=self.force_python_strip)

            stripped_sha = self._hash_file(tmp_path)
            return EphemeralMediaLease(
                path=tmp_path,
                temp_dir=tmp_dir,
                tenant_id=tenant_id,
                site=norm_site,
                sha256=sha256,
                stripped_sha256=stripped_sha,
                size_bytes=total_bytes,
                strip_info=strip_info,
            )
        except BaseException:
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)
            shutil.rmtree(tmp_dir, ignore_errors=True)
            raise

    open_lease = lease

    @staticmethod
    def _safe_filename(raw: str) -> str:
        name = Path(raw).name.strip()
        cleaned = re.sub(r"[^A-Za-z0-9_.\-]+", "_", name).strip("._")
        if not cleaned:
            cleaned = "media.bin"
        return cleaned[:96]

    def _stream_from_url(self, url: str, dest: Path, *, timeout: float) -> tuple[str, int]:
        if (
            not self._custom_http_get
            and requests.get is _ORIG_REQUESTS_GET
            and os.environ.get("SKY_ALLOW_PRIVATE_MAILBOX_HOSTS") != "1"
            and not any(os.environ.get(k) for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"))
        ):
            resp = pinned_public_stream_get(url, timeout=timeout)
        else:
            resp = self.http_get(
                url,
                stream=True,
                timeout=timeout,
                allow_redirects=False,
            )
        try:
            status = int(getattr(resp, "status_code", 200))
            if 300 <= status < 400:
                raise PermissionError("SSRF guard: media URL redirects are disallowed")
            if hasattr(resp, "raise_for_status"):
                resp.raise_for_status()
            elif status >= 400:
                raise RuntimeError(f"media URL returned HTTP {status}")

            clen = getattr(resp, "headers", {}).get("Content-Length") if hasattr(resp, "headers") else None
            if clen is not None:
                try:
                    if int(clen) > self.max_bytes:
                        raise ValueError(f"media Content-Length {clen} exceeds {self.max_bytes} byte limit")
                except ValueError as exc:
                    if "exceeds" in str(exc):
                        raise

            h = hashlib.sha256()
            total = 0
            chunks = resp.iter_content(chunk_size=65536) if hasattr(resp, "iter_content") else [getattr(resp, "content", b"")]
            with dest.open("wb") as fh:
                for chunk in chunks:
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > self.max_bytes:
                        raise ValueError(f"ephemeral media exceeds {self.max_bytes} byte limit")
                    h.update(chunk)
                    fh.write(chunk)
            return h.hexdigest(), total
        finally:
            if hasattr(resp, "close"):
                try:
                    resp.close()
                except Exception:  # noqa: BLE001
                    pass

    def _stream_from_file(self, src: Path, dest: Path) -> tuple[str, int]:
        h = hashlib.sha256()
        total = 0
        with src.open("rb") as rfh, dest.open("wb") as wfh:
            while True:
                chunk = rfh.read(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > self.max_bytes:
                    raise ValueError(f"ephemeral media exceeds {self.max_bytes} byte limit")
                h.update(chunk)
                wfh.write(chunk)
        return h.hexdigest(), total

    @staticmethod
    def _hash_file(path: Path) -> str:
        h = hashlib.sha256()
        with path.open("rb") as fh:
            while True:
                chunk = fh.read(65536)
                if not chunk:
                    break
                h.update(chunk)
        return h.hexdigest()

    def _enforce_same_platform_lock(self, tenant_id: str, norm_site: str, sha256: str) -> None:
        if self.ledger_checker is not None:
            res = self.ledger_checker(tenant_id, norm_site, sha256)
            allowed = res.get("allowed", True) if isinstance(res, dict) else bool(res)
            if not allowed:
                raise DuplicateSamePlatformVideoError(
                    f"Same-platform original video lock triggered for tenant={tenant_id!r}, site={norm_site!r}, sha256={sha256[:12]}"
                )
            return

        key = (tenant_id, norm_site, sha256)
        with self._lock:
            if key in self._default_ledger:
                raise DuplicateSamePlatformVideoError(
                    f"Same-platform original video lock triggered for tenant={tenant_id!r}, site={norm_site!r}, sha256={sha256[:12]}"
                )
            self._default_ledger.add(key)


# ---------------------------------------------------------------------------
# Two-Track Native Verification
# ---------------------------------------------------------------------------

def plan_verification_schedule(
    site: str,
    *,
    role: str = "follower",
    published_ts: float | None = None,
) -> dict[str, Any]:
    """Plan two-track post-publish liveness verification without cross-tenant honeypot probes."""
    norm_site = normalize_site_domain(site)
    norm_role = (role or "follower").strip().lower()
    base_ts = float(published_ts if published_ts is not None else time.time())

    if norm_site in CREATOR_MANAGE_SITES:
        if norm_role in ("canary", "ab_probe"):
            checks = [
                {
                    "stage": "T+0_inline",
                    "delay_s": 0,
                    "run_at": base_ts,
                    "mode": "creator_manage_ocr",
                    "extra_cold_start": False,
                },
                {
                    "stage": "T+2.5h_early_screen",
                    "delay_s": 9000,
                    "run_at": base_ts + 9000.0,
                    "mode": "creator_manage_ocr",
                    "extra_cold_start": False,
                },
            ]
            return {
                "site": norm_site,
                "role": norm_role,
                "track": "creator_manage",
                "stages": ["T+0_inline", "T+2.5h_early_screen"],
                "checks": checks,
                "extra_cold_starts": 1,
                "proxy_isolation": "author_session",
                "cross_tenant_probe_pool": False,
            }

        checks = [
            {
                "stage": "T+0_inline",
                "delay_s": 0,
                "run_at": base_ts,
                "mode": "creator_manage_ocr",
                "extra_cold_start": False,
            },
            {
                "stage": "T+24h_piggyback_pulse",
                "delay_s": 86400,
                "run_at": base_ts + 86400.0,
                "mode": "creator_manage_ocr",
                "extra_cold_start": False,
                "piggyback": True,
            },
        ]
        return {
            "site": norm_site,
            "role": norm_role,
            "track": "creator_manage",
            "stages": ["T+0_inline", "T+24h_piggyback_pulse"],
            "checks": checks,
            "extra_cold_starts": 0,
            "proxy_isolation": "author_session",
            "cross_tenant_probe_pool": False,
        }

    checks = [
        {
            "stage": "T+0_inline",
            "delay_s": 0,
            "run_at": base_ts,
            "mode": "same_tenant_alt_proxy",
            "extra_cold_start": False,
        },
        {
            "stage": "T+15m_alt_proxy_probe",
            "delay_s": 900,
            "run_at": base_ts + 900.0,
            "mode": "same_tenant_alt_proxy",
            "extra_cold_start": False,
        },
    ]
    return {
        "site": norm_site,
        "role": norm_role,
        "track": "public_forum_same_tenant_alt_proxy",
        "stages": ["T+0_inline", "T+15m_alt_proxy_probe"],
        "checks": checks,
        "extra_cold_starts": 0,
        "proxy_isolation": "same_tenant_alt_proxy",
        "cross_tenant_probe_pool": False,
    }


_NUM_TOKEN_PAT = r"(\d+(?:,\d{3})*(?:\.\d+)?)\s*(万|w|W|m|M|k|K|千)?"


def _parse_metric_number(num_str: str, unit: str | None) -> int:
    val = float(num_str.replace(",", ""))
    u = (unit or "").lower()
    if u in ("万", "w"):
        val *= 10000.0
    elif u == "m":
        val *= 1000000.0
    elif u in ("k", "千"):
        val *= 1000.0
    return int(round(val))


_METRIC_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("views", ("播放量", "播放", "浏览量", "浏览", "阅读量", "阅读", "观看", "impressions", "impression", "views", "view")),
    ("likes", ("点赞", "获赞", "赞", "likes", "like")),
    ("bookmarks", ("收藏", "加藏", "bookmarks", "bookmark", "saves", "favorites")),
    ("replies_explicit", ("回复", "replies", "reply")),
    ("comments", ("评论", "留言", "comments", "comment")),
    ("reposts", ("转发", "转推", "分享", "reposts", "repost", "retweets", "retweet", "shares", "share")),
)

_LABEL_TO_METRIC_KEY: dict[str, str] = {}
_ALL_LABELS_SORTED: list[str] = []
for _mkey, _lbs in _METRIC_GROUPS:
    for _lb in _lbs:
        _LABEL_TO_METRIC_KEY[_lb.lower()] = _mkey
        _ALL_LABELS_SORTED.append(_lb)
_ALL_LABELS_SORTED.sort(key=len, reverse=True)
_ALL_LABELS_ALT = "|".join(re.escape(lb) for lb in _ALL_LABELS_SORTED)

# Single-pass non-overlapping tokenizer: consumes `(label [:：=]? num)` OR `(num [次个]? label)`
# left-to-right so adjacent metrics never cross-steal values!
_METRIC_PAIR_RE = re.compile(
    rf"(?P<l_first>{_ALL_LABELS_ALT})\s*[:：=]?\s*(?P<n_after>\d+(?:,\d{{3}})*(?:\.\d+)?)\s*(?P<u_after>万|w|W|m|M|k|K|千)?"
    rf"|(?P<n_before>\d+(?:,\d{{3}})*(?:\.\d+)?)\s*(?P<u_before>万|w|W|m|M|k|K|千)?\s*(?:次|个)?\s*(?P<l_second>{_ALL_LABELS_ALT})",
    re.IGNORECASE,
)


def _extract_all_metrics(text: str) -> dict[str, int]:
    found: dict[str, int] = {}
    for m in _METRIC_PAIR_RE.finditer(text):
        l_first = m.group("l_first")
        if l_first is not None:
            key = _LABEL_TO_METRIC_KEY.get(l_first.lower())
            num_s = m.group("n_after")
            unit_s = m.group("u_after")
        else:
            key = _LABEL_TO_METRIC_KEY.get((m.group("l_second") or "").lower())
            num_s = m.group("n_before")
            unit_s = m.group("u_before")
        if key and num_s and key not in found:
            found[key] = _parse_metric_number(num_s, unit_s)
    return found


def _extract_metric_value(text: str, labels: tuple[str, ...]) -> int | None:
    parsed = _extract_all_metrics(text)
    for lb in labels:
        mk = _LABEL_TO_METRIC_KEY.get(lb.lower())
        if mk and mk in parsed:
            return parsed[mk]
    return None


_SHADOW_REJECTED_RE = re.compile(
    r"(未通过|审核不通过|不通过|被驳回|已驳回|违规|仅自己可见|仅作者可见|限流|不适宜公开|已下架|下架处理|"
    r"not\s+approved|rejected|violation|shadow\s*ban|private\s*only|taken\s*down|"
    r"this\s+post\s+(?:is\s+unavailable|was\s+deleted)|post\s+is\s+unavailable|violated\s+the\s+x\s+rules|"
    r"account\s+(?:is\s+)?suspended|rate\s+limit\s+exceeded|show\s+probable\s+spam)",
    re.IGNORECASE,
)
_DRAFT_FAILED_RE = re.compile(
    r"(草稿箱|存为草稿|已存草稿|草稿|上传失败|发布失败|提交失败|未发布|转码失败|"
    r"\bdraft\b|upload\s+failed|publish\s+failed|failed\s+to\s+(?:upload|publish))",
    re.IGNORECASE,
)
_UNDER_REVIEW_RE = re.compile(
    r"(审核中|正在审核|待审核|处理中|转码中|审校中|"
    r"under\s+review|in\s+review|pending\s+review|processing)",
    re.IGNORECASE,
)
_LIVE_CONFIRMED_RE = re.compile(
    r"(已发布|发布成功|公开可见|所有人可见|全部可见|已上线|正常展示|"
    r"\bpublished\b|\blive\b|\bpublic\b)",
    re.IGNORECASE,
)


def classify_creator_manage_ocr(ocr_text: str) -> dict[str, Any]:
    """Parse creator-center `作品管理` or X status-page OCR text into liveness status & metrics."""
    raw = (ocr_text or "").strip()
    parsed = _extract_all_metrics(raw) if raw else {}
    views_val = parsed.get("views")
    likes_val = parsed.get("likes")
    bookmarks_val = parsed.get("bookmarks")
    explicit_replies = parsed.get("replies_explicit")
    comments_only = parsed.get("comments")
    comments_val = explicit_replies if explicit_replies is not None else comments_only
    reposts_val = parsed.get("reposts")
    metrics: dict[str, int | None] = {
        "views": views_val,
        "likes": likes_val,
        "bookmarks": bookmarks_val,
        "comments": comments_val,
    }
    if explicit_replies is not None:
        metrics["replies"] = explicit_replies
    if reposts_val is not None:
        metrics["reposts"] = reposts_val

    if not raw:
        return {"status": "unknown", "metrics": metrics}
    if _SHADOW_REJECTED_RE.search(raw):
        return {"status": "shadow_or_rejected", "metrics": metrics}
    if _DRAFT_FAILED_RE.search(raw):
        return {"status": "draft_or_failed", "metrics": metrics}
    if _UNDER_REVIEW_RE.search(raw):
        return {"status": "under_review", "metrics": metrics}
    if _LIVE_CONFIRMED_RE.search(raw) or any(v is not None for v in metrics.values()):
        return {"status": "live_confirmed", "metrics": metrics}
    return {"status": "unknown", "metrics": metrics}


_FORUM_LOGIN_WALL_RE = re.compile(
    r"(请先登录|登录后(?:查看|继续|浏览)|扫码登录|立即登录|"
    r"\blog\s*in\s+to\s+(?:view|continue|reddit|x|linkedin)\b|"
    r"\bsign\s*in\s+to\s+(?:view|continue)\b|"
    r"just\s+a\s+moment|attention\s+required|verify\s+you\s+are\s+human|"
    r"enable\s+javascript\s+and\s+cookies|cloudflare|captcha|安全验证|人机校验|访问受限)",
    re.IGNORECASE,
)

_FORUM_REMOVED_RE = re.compile(
    r"(\[removed\]|\[deleted\]|"
    r"this\s+post\s+(?:has\s+been|was)\s+(?:removed|deleted)|"
    r"sorry,\s+this\s+post\s+has\s+been\s+removed|"
    r"page\s+not\s+found|"
    r"帖子不存在|该帖(?:已被)?删除|内容不存在|已被作者删除|该主题不存在或已被删除)",
    re.IGNORECASE,
)


def classify_public_forum_probe(status_code: int, body_text: str = "") -> str:
    """Three-state public forum probe classifier (`live_confirmed` | `removed` | `inconclusive`).

    403/429/5xx, redirects, empty shells, and login/anti-bot walls MUST return `'inconclusive'`
    so normal campaigns never false-trip the circuit breaker.
    """
    code = int(status_code)
    body = (body_text or "").strip()

    if code in (401, 403, 407, 429) or code >= 500 or (300 <= code < 400):
        return "inconclusive"
    if _FORUM_LOGIN_WALL_RE.search(body):
        return "inconclusive"
    if _FORUM_REMOVED_RE.search(body):
        return "removed"
    if code in (404, 410):
        return "removed"
    if 200 <= code < 300 and body:
        return "live_confirmed"
    return "inconclusive"
