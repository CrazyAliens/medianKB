"""Outbound URL safety (SSRF guard) for configurable model / tool endpoints (v0.19).

Blocks URLs whose host is (or resolves to) a private, link-local, metadata,
reserved or multicast address. Loopback (``localhost`` / ``127.0.0.0/8`` / ``::1``)
is allowed by default because medianKB is local-first and people run local LLM
servers (Ollama / vLLM). Overrides:

* ``MEDIANKB_SSRF_ALLOW_HOSTS=host1,host2`` — extra hostnames / IP literals to allow
* ``MEDIANKB_SSRF_ALLOW_PRIVATE=1`` — disable private-network blocking entirely
"""

from __future__ import annotations

import http.client
import ipaddress
import os
import socket
import urllib.error
import urllib.request
from functools import lru_cache
from urllib.parse import urlsplit


class UnsafeUrlError(ValueError):
    """Raised when an outbound URL points at a blocked address."""


def _env_flag(name: str) -> bool:
    return (os.environ.get(name) or "").strip().lower() in {"1", "true", "yes", "on"}


def allow_private_endpoints() -> bool:
    return _env_flag("MEDIANKB_SSRF_ALLOW_PRIVATE")


def allow_loopback() -> bool:
    """v0.25 (F-05): loopback is still allowed by default (local LLM servers),
    but can be turned off with ``MEDIANKB_SSRF_ALLOW_LOOPBACK=0``."""
    return (os.environ.get("MEDIANKB_SSRF_ALLOW_LOOPBACK") or "1").strip().lower() not in {"0", "false", "no", "off"}


def allowed_hosts() -> set[str]:
    raw = os.environ.get("MEDIANKB_SSRF_ALLOW_HOSTS") or ""
    return {item.strip().lower().rstrip(".") for item in raw.split(",") if item.strip()}


def _normalize_ip(value: str):
    try:
        ip = ipaddress.ip_address(value.split("%", 1)[0])
    except ValueError:
        return None
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip


def _is_blocked(ip) -> bool:
    """Loopback is allowed; everything not globally routable is blocked."""
    if ip.is_loopback:
        return not allow_loopback()
    return (not ip.is_global) or ip.is_private or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified


@lru_cache(maxsize=256)
def _resolve_host(host: str) -> tuple[str, ...]:
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except OSError:
        return ()
    addresses: list[str] = []
    for info in infos:
        addr = str(info[4][0])
        if addr not in addresses:
            addresses.append(addr)
    return tuple(addresses)


def check_outbound_url(url: str, *, label: str = "地址") -> None:
    """Validate an outbound http(s) URL; raise :class:`UnsafeUrlError` when unsafe."""
    try:
        parts = urlsplit((url or "").strip())
    except ValueError as exc:
        raise UnsafeUrlError(f"{label}不是有效地址") from exc
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise UnsafeUrlError(f"{label}必须是 http:// 或 https:// 开头的完整地址")
    if allow_private_endpoints():
        return
    host = parts.hostname.strip().strip("[]").rstrip(".").lower()
    if host in allowed_hosts():
        return
    if host == "localhost" or host.endswith(".localhost"):
        if not allow_loopback():
            raise UnsafeUrlError(f"{label}指向回环地址（{host}），已拒绝")
        return
    literal = _normalize_ip(host)
    if literal is not None:
        if _is_blocked(literal):
            raise UnsafeUrlError(f"{label}指向内网或保留地址（{host}），已拒绝")
        return
    for addr in _resolve_host(host):
        ip = _normalize_ip(addr)
        if ip is not None and _is_blocked(ip):
            raise UnsafeUrlError(f"{label}解析到内网或保留地址（{addr}），已拒绝")


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Re-validate every redirect target (prevents redirect-based SSRF)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        check_outbound_url(newurl, label="重定向目标")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def urlopen_safe(request: urllib.request.Request, *, timeout: float):
    """``urllib.request.urlopen`` with SSRF validation on URL, redirects and connect.

    v0.25 (F-05): the socket-level connection re-resolves the hostname and
    validates the very addresses it connects to → closes the DNS-rebinding
    window between the preliminary check and urllib's own resolution.
    """
    check_outbound_url(request.full_url)
    opener = urllib.request.build_opener(
        _SafeRedirectHandler(), _CheckedHTTPHandler(), _CheckedHTTPSHandler()
    )
    return opener.open(request, timeout=timeout)


def _connect_checked(host: str, port: int, timeout):
    """Resolve ``host`` and connect only to addresses passing the SSRF policy."""
    check_host = (host or "").strip().strip("[]").rstrip(".").lower()
    if allow_private_endpoints() or check_host in allowed_hosts():
        return socket.create_connection((host, port), timeout=timeout)
    infos = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
    last_error = None
    for family, socktype, proto, _canon, sockaddr in infos:
        addr = str(sockaddr[0])
        ip = _normalize_ip(addr)
        if ip is not None and _is_blocked(ip):
            raise UnsafeUrlError(f"地址解析到内网或保留地址（{addr}），已拒绝")
        sock = socket.socket(family, socktype, proto)
        sock.settimeout(timeout)
        try:
            sock.connect(sockaddr)
            return sock
        except OSError as exc:
            last_error = exc
            sock.close()
    raise last_error or OSError(f"无法连接到 {host}")


class _CheckedHTTPConnection(http.client.HTTPConnection):
    def connect(self) -> None:
        self.sock = _connect_checked(self.host, self.port, self.timeout)


class _CheckedHTTPSConnection(http.client.HTTPSConnection):
    def connect(self) -> None:
        sock = _connect_checked(self.host, self.port, self.timeout)
        if self._tunnel_host:
            self.sock = sock
            self._tunnel()
            sock = self.sock
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


class _CheckedHTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(_CheckedHTTPConnection, req)


class _CheckedHTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(
            _CheckedHTTPSConnection, req, context=self._context, check_hostname=self._check_hostname
        )
