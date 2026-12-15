"""Local HTTP proxy bridge: a per-worker 127.0.0.1 port that forwards via an upstream
HTTP(S) proxy (including Basic auth). Chrome gets --proxy-server=http://127.0.0.1:<port>,
so authenticated proxies work without browser extensions.

- https:// upstream: the bridge talks TLS to the proxy (certificate verified).
- Plain-HTTP requests are sent with "Connection: close", one request per connection, so the
  Proxy-Authorization header is added to every request (the bridge does not parse responses).
- Established tunnels stay open while idle for up to IDLE_TIMEOUT (long-poll / websockets).

For SOCKS5 upstreams run gost/3proxy and point this bridge at the local HTTP side.
"""
from __future__ import annotations

import base64
import select
import socket
import ssl
import threading
import time
from urllib.parse import unquote, urlsplit


def _parse_upstream(url: str):
    u = urlsplit(url)
    if u.scheme not in ("http", "https"):
        raise ValueError("only http:// upstream proxies are supported by this bridge "
                         "(use gost/3proxy for socks5)")
    host = u.hostname
    if not host:
        raise ValueError("upstream proxy host missing")
    port = u.port or (443 if u.scheme == "https" else 80)
    user = unquote(u.username) if u.username else None
    pwd = unquote(u.password) if u.password else None
    return u.scheme, host, port, user, pwd


IDLE_TIMEOUT = 900.0  # seconds a connection may sit idle before the bridge closes it
_HOP_HEADERS = (b"proxy-authorization:", b"proxy-connection:", b"connection:", b"keep-alive:")


class LocalProxyBridge:
    def __init__(self, upstream: str):
        (self.upstream_scheme, self.upstream_host, self.upstream_port,
         self.user, self.pwd) = _parse_upstream(upstream)
        self._tls = ssl.create_default_context() if self.upstream_scheme == "https" else None
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.port = 0

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def _auth(self) -> bytes:
        if not self.user:
            return b""
        raw = f"{self.user}:{self.pwd or ''}".encode()
        return b"Proxy-Authorization: Basic " + base64.b64encode(raw) + b"\r\n"

    def start(self) -> "LocalProxyBridge":
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", 0))
        s.listen(64)
        s.settimeout(1.0)
        self._sock = s
        self.port = s.getsockname()[1]
        self._thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    def __enter__(self) -> "LocalProxyBridge":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()

    def _accept_loop(self) -> None:
        while not self._stop.is_set() and self._sock is not None:
            try:
                client, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle, args=(client,), daemon=True).start()

    @staticmethod
    def _read_headers(sock: socket.socket) -> tuple[bytes, bytes]:
        data = b""
        while b"\r\n\r\n" not in data and len(data) < 65536:
            chunk = sock.recv(4096)
            if not chunk:
                break
            data += chunk
        if b"\r\n\r\n" in data:
            head, rest = data.split(b"\r\n\r\n", 1)
            return head, rest
        return data, b""

    def _connect_upstream(self) -> socket.socket:
        sock = socket.create_connection((self.upstream_host, self.upstream_port), timeout=20)
        if self._tls is not None:
            sock = self._tls.wrap_socket(sock, server_hostname=self.upstream_host)
        return sock

    def _pipe(self, a: socket.socket, b: socket.socket) -> None:
        a.settimeout(None)
        b.settimeout(None)
        last = time.time()
        while not self._stop.is_set() and time.time() - last < IDLE_TIMEOUT:
            ready = [s for s in (a, b) if isinstance(s, ssl.SSLSocket) and s.pending()]
            if not ready:
                ready, _, _ = select.select([a, b], [], [], 1.0)
            for s in ready:
                other = b if s is a else a
                try:
                    chunk = s.recv(65536)
                except OSError:
                    return
                if not chunk:
                    return
                try:
                    other.sendall(chunk)
                except OSError:
                    return
                last = time.time()

    def _handle(self, client: socket.socket) -> None:
        upstream: socket.socket | None = None
        try:
            head, rest = self._read_headers(client)
            if not head:
                return
            lines = head.split(b"\r\n")
            first = lines[0].split(b" ")
            if len(first) < 2:
                client.sendall(b"HTTP/1.1 400 Bad Request\r\n\r\n")
                return
            method, target = first[0], first[1]
            upstream = self._connect_upstream()
            auth = self._auth()
            if method.upper() == b"CONNECT":
                req = b"CONNECT " + target + b" HTTP/1.1\r\nHost: " + target + b"\r\n" + auth + b"\r\n"
                upstream.sendall(req)
                resp, _ = self._read_headers(upstream)
                if b" 200" not in resp.split(b"\r\n")[0]:
                    client.sendall(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
                    return
                client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                self._pipe(client, upstream)
            else:
                out = lines[0] + b"\r\n"
                for ln in lines[1:]:
                    if ln.lower().startswith(_HOP_HEADERS):
                        continue
                    out += ln + b"\r\n"
                # one request per connection: the next request comes on a new connection,
                # which gets the auth header again (keep-alive would reuse this one without it)
                out += auth + b"Connection: close\r\n\r\n" + rest
                upstream.sendall(out)
                self._pipe(client, upstream)
        except Exception:  # noqa: BLE001
            try:
                client.sendall(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
            except OSError:
                pass
        finally:
            for s in (client, upstream):
                if s is not None:
                    try:
                        s.close()
                    except OSError:
                        pass
