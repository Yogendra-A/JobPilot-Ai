"""Centralized safe outbound HTTP client with SSRF, size, timeout, and rate-limit guards."""
from __future__ import annotations

import asyncio
import ipaddress
import socket
from dataclasses import dataclass
from time import monotonic
from urllib.parse import urljoin, urlsplit

import httpx

from ..web_urls import parse_web_url

MAX_RESPONSE_BYTES = 2 * 1024 * 1024
DEFAULT_TIMEOUT_SECONDS = 10.0
MAX_REDIRECTS = 3
MAX_CONCURRENCY = 4
MIN_HOST_INTERVAL_SECONDS = 0.35


class OutboundBlockedError(ValueError):
    """Raised when a destination fails URL, SSRF, redirect, or size validation."""


def _is_blocked_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_outbound_url(raw_url: str, *, resolve_dns: bool = True) -> str:
    """Validate an external HTTP/HTTPS URL and block private/loopback/link-local targets."""
    try:
        parsed = parse_web_url(raw_url)
    except ValueError as exc:
        raise OutboundBlockedError(str(exc)) from None
    parts = urlsplit(str(parsed))
    if parts.scheme.lower() not in {"http", "https"}:
        raise OutboundBlockedError("Only HTTP and HTTPS destinations are permitted.")
    if parts.port not in {None, 80, 443}:
        raise OutboundBlockedError("Only standard web ports (80/443) are permitted.")
    host = (parts.hostname or "").rstrip(".").lower()
    if not host or host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
        raise OutboundBlockedError("Loopback and local hostnames are blocked.")
    try:
        ip = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        ip = None
    if ip is not None:
        if _is_blocked_ip(ip):
            raise OutboundBlockedError("Private, loopback, or link-local IP addresses are blocked.")
        return str(parsed)
    if resolve_dns:
        try:
            infos = socket.getaddrinfo(host, parts.port or (443 if parts.scheme == "https" else 80), type=socket.SOCK_STREAM)
        except OSError:
            raise OutboundBlockedError("Destination hostname could not be resolved.") from None
        if not infos:
            raise OutboundBlockedError("Destination hostname returned no addresses.")
        for info in infos:
            addr = info[4][0].split("%", 1)[0]
            try:
                resolved = ipaddress.ip_address(addr)
            except ValueError:
                raise OutboundBlockedError("Invalid resolved IP address.") from None
            if _is_blocked_ip(resolved):
                raise OutboundBlockedError("Destination resolves to a blocked private or loopback address.")
    return str(parsed)


@dataclass
class OutboundResponse:
    url: str
    status_code: int
    content_type: str
    text: str


class SafeHttpClient:
    """Bounded-concurrency, rate-limited, SSRF-safe async HTTP fetcher."""

    def __init__(
        self,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        resolve_dns: bool = True,
        max_concurrency: int = MAX_CONCURRENCY,
        min_host_interval: float = MIN_HOST_INTERVAL_SECONDS,
        max_bytes: int = MAX_RESPONSE_BYTES,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        self._transport = transport
        self._resolve_dns = resolve_dns
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self._min_host_interval = min_host_interval
        self._max_bytes = max_bytes
        self._timeout = timeout
        self._host_locks: dict[str, asyncio.Lock] = {}
        self._last_request: dict[str, float] = {}

    async def _throttle(self, host: str) -> None:
        lock = self._host_locks.setdefault(host, asyncio.Lock())
        async with lock:
            now = monotonic()
            last = self._last_request.get(host)
            if last is not None and (wait := self._min_host_interval - (now - last)) > 0:
                await asyncio.sleep(wait)
            self._last_request[host] = monotonic()

    async def get(self, url: str) -> OutboundResponse:
        current = validate_outbound_url(url, resolve_dns=self._resolve_dns)
        headers = {
            "User-Agent": "JobPilot-AI/1.0 (Local Career Workspace; +https://127.0.0.1)",
            "Accept": "application/json, text/html, application/xhtml+xml;q=0.9, */*;q=0.5",
        }
        async with self._semaphore:
            async with httpx.AsyncClient(
                transport=self._transport,
                timeout=httpx.Timeout(self._timeout),
                follow_redirects=False,
                headers=headers,
            ) as client:
                for _ in range(MAX_REDIRECTS + 1):
                    host = (urlsplit(current).hostname or "").lower()
                    await self._throttle(host)
                    async with client.stream("GET", current) as response:
                        if response.status_code in {301, 302, 303, 307, 308} and "location" in response.headers:
                            target = urljoin(current, response.headers["location"])
                            current = validate_outbound_url(target, resolve_dns=self._resolve_dns)
                            continue
                        chunks: list[bytes] = []
                        total = 0
                        async for chunk in response.aiter_bytes():
                            total += len(chunk)
                            if total > self._max_bytes:
                                raise OutboundBlockedError("Response exceeded maximum allowed size.")
                            chunks.append(chunk)
                        body = b"".join(chunks).decode(response.encoding or "utf-8", errors="replace")
                        return OutboundResponse(
                            url=current,
                            status_code=response.status_code,
                            content_type=(response.headers.get("content-type") or "").split(";", 1)[0].strip().lower(),
                            text=body,
                        )
                raise OutboundBlockedError("Too many HTTP redirects.")
