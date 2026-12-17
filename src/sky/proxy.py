"""Single-coroutine `asyncio` (`epoll`/`kqueue`) proxy gateway supporting HTTP/HTTPS & SOCKS5 auth upstreams.

Eliminates per-connection `Thread.start()` overhead and `select.select` 1024-FD crashes when multiplexing
hundreds of browser connections across active desktop slots. Supports both TCP loopback (`127.0.0.1:0`)
and per-slot Unix Domain Sockets (`unix:///run/sky/slots/slot-0/proxy.sock`) for `--network=none` sandboxes.
"""
from __future__ import annotations

import asyncio
import base64
import ipaddress
import os
import socket
import struct
import threading
from pathlib import Path
from typing import Callable
from urllib.parse import unquote, urlparse

MAX_OBSERVED_DOMAINS = 512


def _parse_upstream(url: str) -> tuple[str, str, int, str | None, str | None]:
    u = urlparse(url)
    scheme = (u.scheme or "").lower()
    if scheme not in ("http", "https", "socks5", "socks5h"):
        raise ValueError(f"Proxy gateway expects http(s):// or socks5:// upstream, got {url!r}")
    if not u.hostname or not u.port:
        raise ValueError(f"Proxy upstream needs host:port, got {url!r}")
    user = unquote(u.username) if u.username is not None else None
    pw = unquote(u.password) if u.password is not None else None
    return scheme, u.hostname, int(u.port), user, pw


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
    ):
        self.scheme, self.up_host, self.up_port, self._user, self._pw = _parse_upstream(upstream)
        self._auth_header: bytes | None = None
        if self._user is not None and self.scheme in ("http", "https"):
            tok = base64.b64encode(f"{self._user}:{self._pw or ''}".encode("utf-8")).decode("ascii")
            self._auth_header = f"Proxy-Authorization: Basic {tok}\r\n".encode("ascii")

        self.unix_socket_path = Path(unix_socket_path) if unix_socket_path else None
        self.connect_timeout = connect_timeout
        self.idle_timeout = idle_timeout
        self.port: int = 0
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._tcp_server: asyncio.AbstractServer | None = None
        self._unix_server: asyncio.AbstractServer | None = None
        self._active_writers: set[asyncio.StreamWriter] = set()
        self._startup_err: BaseException | None = None
        self._telemetry_lock = threading.Lock()
        self.observed_domains: set[str] = set()
        self._recent_domains: list[str] = []
        self.bytes_transferred: int = 0
        self.stats = {"accepted": 0, "active": 0, "errors": 0, "bytes_transferred": 0}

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
        parts = first_line.decode("latin1", "ignore").strip().split(" ")
        if len(parts) < 2:
            raise ValueError("malformed HTTP request line")
        method = parts[0].upper()
        target = parts[1]
        if method == "CONNECT":
            h, p = cls._split_host_port(target, 443)
            return method, h, p
        parsed = urlparse(target)
        if parsed.hostname:
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
            return method, parsed.hostname, int(port)
        for ln in headers_raw.decode("latin1", "ignore").split("\r\n")[1:]:
            if ln.lower().startswith("host:"):
                hv = ln.split(":", 1)[1].strip()
                h, p = cls._split_host_port(hv, 80)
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
            self._record_domain(dest_host)

            if self.scheme in ("socks5", "socks5h"):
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
