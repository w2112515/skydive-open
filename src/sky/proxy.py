"""Single-coroutine `asyncio` (`epoll`/`kqueue`) proxy gateway supporting HTTP/HTTPS & SOCKS5 auth upstreams.

Eliminates per-connection `Thread.start()` overhead and `select.select` 1024-FD crashes when multiplexing
hundreds of browser connections across active desktop slots. Supports both TCP loopback (`127.0.0.1:0`)
and per-slot Unix Domain Sockets (`unix:///run/sky/slots/slot-0/proxy.sock`) for `--network=none` sandboxes.
"""
from __future__ import annotations

import asyncio
import base64
from collections import Counter
import ipaddress
import math
import os
import socket
import struct
import threading
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import unquote, urlparse

from .credentials import (
    _BENIGN_EXACT_SUBRESOURCE_HOSTS,
    _BENIGN_INFRA_ROOTS,
    _BENIGN_PKI_VENDOR_ROOTS,
    domain_matches_allowlist,
    is_benign_subresource_domain,
    is_lookalike_phishing_domain,
    normalize_domain_entry,
)
from .mailbox import registrable_root_domain

MAX_OBSERVED_DOMAINS = 512
MAX_BLOCKED_REQUESTS = 256

_PLATFORM_COMPANION_BY_ROOT: dict[str, frozenset[str]] = {
    "bilibili.com": frozenset({"hdslb.com", "bilivideo.com", "biliapi.net"}),
    "douyin.com": frozenset({"douyinpic.com", "douyinstatic.com", "douyinvod.com", "pstatp.com", "snssdk.com"}),
    "xiaohongshu.com": frozenset({"xhscdn.net", "xiaohongshu.net"}),
    "tiktok.com": frozenset({"tiktokv.com", "tiktokcdn-us.com", "tiktokcdn.com"}),
    "youtube.com": frozenset({"ytimg.com", "ggpht.com", "youtube-nocookie.com"}),
    "channels.weixin.qq.com": frozenset({"wx.qq.com", "qpic.cn", "gtimg.cn", "weixin.qq.com"}),
    "qq.com": frozenset({"wx.qq.com", "qpic.cn", "gtimg.cn", "weixin.qq.com"}),
    "reddit.com": frozenset({"redditstatic.com", "redditmedia.com", "redd.it"}),
}


def _is_companion_domain_for_allowlist(host_root: str, allowed: list[str]) -> bool:
    for entry in allowed:
        base_root = registrable_root_domain(entry)
        if base_root and host_root in _PLATFORM_COMPANION_BY_ROOT.get(base_root, ()):
            return True
        norm_entry = normalize_domain_entry(entry)
        if norm_entry and host_root in _PLATFORM_COMPANION_BY_ROOT.get(norm_entry, ()):
            return True
    return False


def _is_metadata_or_internal_ip(host: str) -> tuple[bool, bool]:
    """Return `(is_link_local_metadata, is_private_or_loopback)` for literal host/IP."""
    clean = (host or "").strip().strip("[]").split("%", 1)[0].lower()
    if not clean:
        return False, False
    if clean in ("localhost", "localhost.localdomain") or clean.endswith(".internal"):
        return False, True
    try:
        addr = ipaddress.ip_address(clean)
    except ValueError:
        return False, False
    return bool(addr.is_link_local), bool(
        not addr.is_global or addr.is_private or addr.is_loopback or addr.is_reserved or addr.is_multicast or addr.is_unspecified
    )


def _shannon_entropy(text: str) -> float:
    if not text:
        return 0.0
    n = len(text)
    counts = Counter(text)
    return -sum((c / n) * math.log2(c / n) for c in counts.values())


def _parse_upstream(url: str) -> tuple[str, str, int, str | None, str | None]:
    raw = (url or "").strip()
    if raw.lower() in ("direct", "direct://"):
        return "direct", "", 0, None, None
    u = urlparse(raw)
    scheme = (u.scheme or "").lower()
    if scheme not in ("http", "https", "socks5", "socks5h"):
        raise ValueError(f"Proxy gateway expects direct://, http(s)://, or socks5:// upstream, got {url!r}")
    if not u.hostname or not u.port:
        raise ValueError(f"Proxy upstream needs host:port, got {url!r}")
    user = unquote(u.username) if u.username is not None else None
    pw = unquote(u.password) if u.password is not None else None
    return scheme, u.hostname, int(u.port), user, pw


async def _open_direct_validated(
    dest_host: str,
    dest_port: int,
    connect_timeout: float = 15.0,
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    """Open direct host egress connection while blocking DNS rebinding to loopback/private/metadata IPs."""
    allow_local = os.environ.get("SKY_PROXY_ALLOW_LOCALHOST") == "1"
    loop = asyncio.get_running_loop()
    infos = await asyncio.wait_for(
        loop.getaddrinfo(dest_host, int(dest_port), type=socket.SOCK_STREAM),
        timeout=connect_timeout,
    )
    if not infos:
        raise ConnectionError(f"DNS lookup returned no addresses for {dest_host!r}")
    safe_ip: str | None = None
    for _fam, _stype, _proto, _canon, sockaddr in infos:
        cand_ip = str(sockaddr[0])
        is_meta, is_priv = _is_metadata_or_internal_ip(cand_ip)
        if (is_meta or is_priv) and not allow_local:
            raise PermissionError(f"Direct proxy SSRF blocked private/internal IP {cand_ip} for {dest_host!r}")
        if safe_ip is None:
            safe_ip = cand_ip
    assert safe_ip is not None
    return await asyncio.wait_for(
        asyncio.open_connection(safe_ip, int(dest_port)),
        timeout=connect_timeout,
    )


async def _pipe_stream(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    idle_timeout: float = 90.0,
    on_bytes: Callable[[int], None] | None = None,
) -> None:
    try:
        while True:
            chunk = await asyncio.wait_for(reader.read(65536), timeout=idle_timeout)
            if not chunk:
                break
            if on_bytes is not None:
                on_bytes(len(chunk))
            writer.write(chunk)
            await writer.drain()
    except Exception:  # noqa: BLE001
        pass
    finally:
        try:
            writer.close()
        except Exception:  # noqa: BLE001
            pass


async def _open_socks5_tunnel(
    up_host: str,
    up_port: int,
    user: str | None,
    pw: str | None,
    dest_host: str,
    dest_port: int,
    connect_timeout: float = 15.0,
) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    """RFC 1928 + RFC 1929 SOCKS5 CONNECT handshake (domain-name ATYP=0x03 prevents local DNS leaks!)."""
    reader, writer = await asyncio.wait_for(
        asyncio.open_connection(up_host, up_port), timeout=connect_timeout
    )
    try:
        if user is not None:
            writer.write(b"\x05\x02\x00\x02")
        else:
            writer.write(b"\x05\x01\x00")
        await writer.drain()

        greeting = await asyncio.wait_for(reader.readexactly(2), timeout=connect_timeout)
        ver, method = greeting[0], greeting[1]
        if ver != 5 or method == 0xFF:
            raise ConnectionError("SOCKS5 upstream rejected auth methods")

        if method == 0x02:
            u_b = (user or "").encode("utf-8")[:255]
            p_b = (pw or "").encode("utf-8")[:255]
            writer.write(bytes([0x01, len(u_b)]) + u_b + bytes([len(p_b)]) + p_b)
            await writer.drain()
            auth_resp = await asyncio.wait_for(reader.readexactly(2), timeout=connect_timeout)
            if auth_resp[1] != 0x00:
                raise PermissionError("SOCKS5 username/password authentication failed")

        try:
            ip_obj = ipaddress.ip_address(dest_host)
            if ip_obj.version == 4:
                addr_part = b"\x01" + ip_obj.packed
            else:
                addr_part = b"\x04" + ip_obj.packed
        except ValueError:
            host_b = dest_host.encode("idna")[:255]
            addr_part = bytes([0x03, len(host_b)]) + host_b
        req = b"\x05\x01\x00" + addr_part + struct.pack("!H", int(dest_port))
        writer.write(req)
        await writer.drain()

        hdr = await asyncio.wait_for(reader.readexactly(4), timeout=connect_timeout)
        if hdr[1] != 0x00:
            raise ConnectionError(f"SOCKS5 CONNECT failed with reply code {hdr[1]}")
        atyp = hdr[3]
        if atyp == 0x01:
            await asyncio.wait_for(reader.readexactly(4 + 2), timeout=connect_timeout)
        elif atyp == 0x03:
            alen = (await asyncio.wait_for(reader.readexactly(1), timeout=connect_timeout))[0]
            await asyncio.wait_for(reader.readexactly(alen + 2), timeout=connect_timeout)
        elif atyp == 0x04:
            await asyncio.wait_for(reader.readexactly(16 + 2), timeout=connect_timeout)
        return reader, writer
    except Exception:
        writer.close()
        raise


class LocalProxyBridge:
    """Single-thread asyncio HTTP forward/CONNECT proxy bridging unauthenticated local browsers to auth upstreams."""

    def __init__(
        self,
        upstream: str,
        *,
        unix_socket_path: str | Path | None = None,
        connect_timeout: float = 15.0,
        idle_timeout: float = 90.0,
        allowed_domains: list[str] | set[str] | None = None,
        block_high_entropy_exfil: bool = True,
    ):
        self.scheme, self.up_host, self.up_port, self._user, self._pw = _parse_upstream(upstream)
        self._auth_header: bytes | None = None
        if self._user is not None and self.scheme in ("http", "https"):
            tok = base64.b64encode(f"{self._user}:{self._pw or ''}".encode("utf-8")).decode("ascii")
            self._auth_header = f"Proxy-Authorization: Basic {tok}\r\n".encode("ascii")

        self.unix_socket_path = Path(unix_socket_path) if unix_socket_path else None
        self.connect_timeout = connect_timeout
        self.idle_timeout = idle_timeout
        self.block_high_entropy_exfil = bool(block_high_entropy_exfil)
        self.port: int = 0
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._tcp_server: asyncio.AbstractServer | None = None
        self._unix_server: asyncio.AbstractServer | None = None
        self._active_writers: set[asyncio.StreamWriter] = set()
        self._startup_err: BaseException | None = None
        self._telemetry_lock = threading.Lock()
        self._allowed_domains: list[str] = []
        self._blocked_requests: list[dict[str, Any]] = []
        self.observed_domains: set[str] = set()
        self._recent_domains: list[str] = []
        self.bytes_transferred: int = 0
        self.stats = {"accepted": 0, "active": 0, "errors": 0, "blocked": 0, "bytes_transferred": 0}
        self.set_allowed_domains(allowed_domains)

    def set_allowed_domains(self, domains: list[str] | set[str] | None) -> None:
        """Update the dynamic per-task destination domain allowlist (empty/None disables allowlist gating)."""
        clean: list[str] = []
        seen: set[str] = set()
        for raw in (domains or []):
            nd = normalize_domain_entry(str(raw))
            if nd and nd not in seen:
                seen.add(nd)
                clean.append(nd)
        with self._telemetry_lock:
            self._allowed_domains = clean

    def get_blocked_requests(self) -> list[dict[str, Any]]:
        """Thread-safe snapshot of requests blocked by domain allowlist or high-entropy exfil rules."""
        with self._telemetry_lock:
            return [dict(r) for r in self._blocked_requests]

    def _record_blocked(self, *, host: str, port: int, method: str, reason: str, target: str = "") -> None:
        rec = {
            "ts": round(time.time(), 3),
            "host": host,
            "port": int(port),
            "method": method,
            "reason": reason,
            "target": target[:256],
        }
        with self._telemetry_lock:
            self._blocked_requests.append(rec)
            if len(self._blocked_requests) > MAX_BLOCKED_REQUESTS:
                del self._blocked_requests[:-MAX_BLOCKED_REQUESTS]
            self.stats["blocked"] = int(self.stats.get("blocked", 0)) + 1

    def _check_security_policy(
        self, method: str, dest_host: str, first_line: bytes
    ) -> tuple[bool, str, str]:
        """Validate destination host against `allowed_domains` / benign infra and inspect path/query exfil."""
        with self._telemetry_lock:
            allowed = list(self._allowed_domains)

        norm_host = normalize_domain_entry(dest_host)
        parts = first_line.decode("latin1", "ignore").strip().split()
        target = parts[1] if len(parts) >= 2 else ""

        is_meta, is_priv = _is_metadata_or_internal_ip(norm_host)
        if is_meta and os.environ.get("SKY_PROXY_ALLOW_LOCALHOST") != "1":
            return False, "metadata_ssrf_blocked", target

        if allowed:
            if not norm_host:
                return False, "empty_destination_host", target
            if is_priv and os.environ.get("SKY_PROXY_ALLOW_LOCALHOST") != "1":
                return False, "internal_host_blocked", target
            if is_lookalike_phishing_domain(norm_host, allowed):
                return False, "lookalike_phishing_domain", target
            if not domain_matches_allowlist(norm_host, allowed):
                root = registrable_root_domain(norm_host)
                benign = (
                    is_benign_subresource_domain(norm_host, allowed)
                    or norm_host in _BENIGN_EXACT_SUBRESOURCE_HOSTS
                    or root in _BENIGN_INFRA_ROOTS
                    or (
                        root in _BENIGN_PKI_VENDOR_ROOTS
                        and norm_host.startswith(("ocsp.", "ocsp2.", "crl.", "crl3.", "crl4."))
                    )
                    or _is_companion_domain_for_allowlist(root, allowed)
                )
                if not benign:
                    return False, "domain_not_in_allowlist", target

        if self.block_high_entropy_exfil and method != "CONNECT" and target:
            is_primary = bool(allowed) and bool(norm_host) and domain_matches_allowlist(norm_host, allowed)
            if not is_primary:
                parsed = urlparse(target)
                query = parsed.query or ""
                path = parsed.path or ""
                if (len(query) > 180 and _shannon_entropy(query) > 4.55) or (
                    len(path) > 140 and _shannon_entropy(path) > 4.45
                ):
                    return False, "high_entropy_exfil", target
                # Also catch high-entropy secret chunks hidden alongside low-entropy padding or hex encoding
                combined = f"{path}?{query}"
                for chunk in combined.replace("/", "&").split("&"):
                    val = chunk.split("=", 1)[-1]
                    if (len(val) >= 128 and _shannon_entropy(val) > 4.5) or (
                        len(val) >= 128 and all(c in "0123456789abcdefABCDEF" for c in val) and _shannon_entropy(val) >= 3.6
                    ):
                        return False, "high_entropy_exfil", target

        return True, "", target

    def _record_domain(self, host: str) -> None:
        norm = (host or "").strip().strip("[]").lower().rstrip(".")
        if not norm:
            return
        with self._telemetry_lock:
            if norm in self.observed_domains or len(self.observed_domains) < MAX_OBSERVED_DOMAINS:
                self.observed_domains.add(norm)
            if not self._recent_domains or self._recent_domains[-1] != norm:
                self._recent_domains.append(norm)
                if len(self._recent_domains) > 64:
                    del self._recent_domains[:-64]

    def _add_bytes(self, count: int) -> None:
        if count <= 0:
            return
        with self._telemetry_lock:
            self.bytes_transferred += int(count)
            self.stats["bytes_transferred"] = self.bytes_transferred

    def get_observed_domains(self) -> list[str]:
        """Thread-safe snapshot of lowercased destination domains traversed through this proxy."""
        with self._telemetry_lock:
            return sorted(self.observed_domains)

    def get_recent_domains(self, limit: int = 16) -> list[str]:
        """Chronological tail of recently contacted destination domains (oldest -> newest)."""
        with self._telemetry_lock:
            return list(self._recent_domains[-max(1, int(limit)):])

    def reset_observed_domains(self) -> None:
        """Clear observed destination domains (e.g. between tasks sharing a warm proxy bridge)."""
        with self._telemetry_lock:
            self.observed_domains.clear()
            self._recent_domains.clear()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self) -> "LocalProxyBridge":
        if self._thread is not None:
            return self
        self._ready.clear()
        self._thread = threading.Thread(target=self._run_loop, name="sky-epoll-proxy", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=5.0)
        if self._startup_err is not None:
            raise RuntimeError(f"Proxy bridge failed to start: {self._startup_err}") from self._startup_err
        return self

    def stop(self) -> None:
        loop = self._loop
        if loop is not None and loop.is_running():
            fut = asyncio.run_coroutine_threadsafe(self._async_shutdown(), loop)
            try:
                fut.result(timeout=2.5)
            except Exception:  # noqa: BLE001
                pass
            loop.call_soon_threadsafe(loop.stop)
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        if self.unix_socket_path and self.unix_socket_path.exists():
            try:
                self.unix_socket_path.unlink(missing_ok=True)
            except OSError:
                pass
        self._loop = None

    def _run_loop(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._async_start())
            self._ready.set()
            loop.run_forever()
        except BaseException as exc:  # noqa: BLE001
            self._startup_err = exc
            self._ready.set()
        finally:
            try:
                pending = asyncio.all_tasks(loop)
                for t in pending:
                    t.cancel()
                if pending:
                    loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            except Exception:  # noqa: BLE001
                pass
            loop.close()

    async def _async_start(self) -> None:
        self._tcp_server = await asyncio.start_server(
            self._handle_client, host="127.0.0.1", port=0, backlog=256
        )
        socks = self._tcp_server.sockets or []
        if socks:
            self.port = int(socks[0].getsockname()[1])
        if self.unix_socket_path is not None and hasattr(asyncio, "start_unix_server"):
            self.unix_socket_path.parent.mkdir(parents=True, exist_ok=True)
            self.unix_socket_path.unlink(missing_ok=True)
            self._unix_server = await asyncio.start_unix_server(
                self._handle_client, path=str(self.unix_socket_path), backlog=256
            )
            try:
                os.chmod(self.unix_socket_path, 0o666)
            except OSError:
                pass

    async def _async_shutdown(self) -> None:
        for srv in (self._tcp_server, self._unix_server):
            if srv is not None:
                srv.close()
        for w in list(self._active_writers):
            try:
                w.close()
            except Exception:  # noqa: BLE001
                pass
        self._active_writers.clear()

    async def _read_http_head(self, reader: asyncio.StreamReader) -> bytes:
        buf = bytearray()
        while b"\r\n\r\n" not in buf:
            if len(buf) > 65536:
                raise ValueError("HTTP proxy request header exceeded 64KB")
            chunk = await asyncio.wait_for(reader.read(4096), timeout=self.connect_timeout)
            if not chunk:
                break
            buf.extend(chunk)
        return bytes(buf)

    @staticmethod
    def _split_host_port(authority: str, default_port: int) -> tuple[str, int]:
        s = authority.strip()
        if s.startswith("["):
            end = s.find("]")
            if end < 0:
                raise ValueError(f"malformed IPv6 host: {authority!r}")
            host = s[1:end]
            rest = s[end + 1:]
            if rest.startswith(":"):
                return host, int(rest[1:])
            return host, default_port
        if ":" in s:
            h, p_s = s.rsplit(":", 1)
            return h, int(p_s)
        return s, default_port

    @classmethod
    def _extract_target_host_port(cls, first_line: bytes, headers_raw: bytes) -> tuple[str, str, int]:
        parts = first_line.decode("latin1", "ignore").strip().split()
        if len(parts) < 2:
            raise ValueError("malformed HTTP request line")
        method = parts[0].upper()
        target = parts[1]
        if method == "CONNECT":
            h, p = cls._split_host_port(target, 443)
            return method, h, p

        host_headers: list[str] = []
        for ln in headers_raw.decode("latin1", "ignore").split("\r\n")[1:]:
            if ln.lower().startswith("host:"):
                host_headers.append(ln.split(":", 1)[1].strip())
        if len(host_headers) > 1:
            raise ValueError("multiple Host headers rejected")

        parsed = urlparse(target)
        if parsed.hostname:
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
            if host_headers:
                hdr_h, _ = cls._split_host_port(host_headers[0], int(port))
                if normalize_domain_entry(hdr_h) != normalize_domain_entry(parsed.hostname):
                    raise ValueError("conflicting URI and Host header")
            return method, parsed.hostname, int(port)
        if host_headers:
            h, p = cls._split_host_port(host_headers[0], 80)
            return method, h, p
        raise ValueError("unable to determine destination host")

    async def _handle_client(self, c_reader: asyncio.StreamReader, c_writer: asyncio.StreamWriter) -> None:
        self.stats["accepted"] += 1
        self.stats["active"] += 1
        self._active_writers.add(c_writer)
        u_writer: asyncio.StreamWriter | None = None
        try:
            sock = c_writer.get_extra_info("socket")
            if sock is not None and sock.family in (socket.AF_INET, socket.AF_INET6):
                try:
                    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                except OSError:
                    pass

            raw = await self._read_http_head(c_reader)
            if b"\r\n\r\n" not in raw:
                return
            head, leftover = raw.split(b"\r\n\r\n", 1)
            lines = head.split(b"\r\n")
            method, dest_host, dest_port = self._extract_target_host_port(lines[0], head)
            allowed_ok, block_reason, req_target = self._check_security_policy(method, dest_host, lines[0])
            if not allowed_ok:
                self._record_blocked(
                    host=dest_host,
                    port=dest_port,
                    method=method,
                    reason=block_reason,
                    target=req_target,
                )
                c_writer.write(
                    b"HTTP/1.1 403 Forbidden\r\n"
                    b"Content-Type: text/plain; charset=utf-8\r\n"
                    b"Content-Length: 21\r\n"
                    b"Connection: close\r\n\r\n"
                    b"Blocked by proxy gate"
                )
                await c_writer.drain()
                return
            self._record_domain(dest_host)

            if self.scheme in ("direct", "socks5", "socks5h"):
                if self.scheme == "direct":
                    u_reader, u_writer = await _open_direct_validated(
                        dest_host, dest_port, connect_timeout=self.connect_timeout
                    )
                else:
                    u_reader, u_writer = await _open_socks5_tunnel(
                        self.up_host, self.up_port, self._user, self._pw,
                        dest_host, dest_port, connect_timeout=self.connect_timeout,
                    )
                self._active_writers.add(u_writer)
                if method == "CONNECT":
                    c_writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                    await c_writer.drain()
                    if leftover:
                        self._add_bytes(len(leftover))
                        u_writer.write(leftover)
                        await u_writer.drain()
                else:
                    # Rewrite absolute-URI `GET http://host/path HTTP/1.1` -> origin-form `GET /path HTTP/1.1`
                    req_parts = lines[0].decode("latin1").split(" ")
                    p_u = urlparse(req_parts[1])
                    rel_path = (p_u.path or "/") + (f"?{p_u.query}" if p_u.query else "")
                    new_first = f"{req_parts[0]} {rel_path} {req_parts[2] if len(req_parts) > 2 else 'HTTP/1.1'}".encode("latin1")
                    filtered = [
                        ln for ln in lines[1:]
                        if not ln.lower().startswith((b"proxy-authorization:", b"proxy-connection:"))
                    ]
                    out_payload = b"\r\n".join([new_first, *filtered]) + b"\r\n\r\n" + leftover
                    self._add_bytes(len(out_payload))
                    u_writer.write(out_payload)
                    await u_writer.drain()
            else:
                # HTTP/HTTPS upstream proxy
                ssl_ctx = True if self.scheme == "https" else None
                u_reader, u_writer = await asyncio.wait_for(
                    asyncio.open_connection(self.up_host, self.up_port, ssl=ssl_ctx),
                    timeout=self.connect_timeout,
                )
                self._active_writers.add(u_writer)
                filtered = [ln for ln in lines[1:] if not ln.lower().startswith(b"proxy-authorization:")]
                rebuilt = b"\r\n".join([lines[0], *filtered]) + b"\r\n"
                if self._auth_header:
                    rebuilt += self._auth_header
                rebuilt += b"\r\n" + leftover
                self._add_bytes(len(rebuilt))
                u_writer.write(rebuilt)
                await u_writer.drain()

            await asyncio.gather(
                _pipe_stream(c_reader, u_writer, idle_timeout=self.idle_timeout, on_bytes=self._add_bytes),
                _pipe_stream(u_reader, c_writer, idle_timeout=self.idle_timeout, on_bytes=self._add_bytes),
                return_exceptions=True,
            )
        except Exception:  # noqa: BLE001
            self.stats["errors"] += 1
            try:
                c_writer.write(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
                await c_writer.drain()
            except Exception:  # noqa: BLE001
                pass
        finally:
            self.stats["active"] = max(0, self.stats["active"] - 1)
            self._active_writers.discard(c_writer)
            try:
                c_writer.close()
            except Exception:  # noqa: BLE001
                pass
            if u_writer is not None:
                self._active_writers.discard(u_writer)
                try:
                    u_writer.close()
                except Exception:  # noqa: BLE001
                    pass

    def __enter__(self) -> "LocalProxyBridge":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()
