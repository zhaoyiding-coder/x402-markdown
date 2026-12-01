"""Safe HTTP fetcher with SSRF protection.

Defences:
* only http/https, no userinfo, only allow-listed ports;
* the hostname is resolved once, *every* resolved address must be public
  (globally routable) and the connection is pinned to that vetted address,
  so a DNS answer that changes between check and connect (DNS rebinding)
  cannot redirect us to an internal host;
* redirects are followed manually, and each hop is re-validated the same way;
* response bodies are streamed with a hard byte cap (measured after
  decompression, so gzip bombs are cut off too) and an overall deadline.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from dataclasses import dataclass

import httpx

from .config import Settings

_BLOCKED_V6_NETS = [
    ipaddress.ip_network("64:ff9b::/96"),  # NAT64 well-known prefix -> embeds IPv4
    ipaddress.ip_network("64:ff9b:1::/48"),  # local-use NAT64
    ipaddress.ip_network("2002::/16"),  # 6to4 -> embeds IPv4
    ipaddress.ip_network("2001::/32"),  # Teredo
]
_BLOCKED_HOSTNAMES = {"localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback"}
_BLOCKED_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home.arpa", ".intranet")

ALLOWED_CONTENT_TYPES = {
    "text/html",
    "application/xhtml+xml",
    "text/plain",
    "text/markdown",
    "application/pdf",
    "application/x-pdf",
    "application/octet-stream",
    "",
}


class FetchError(Exception):
    """A fetch failure that maps to a client-visible HTTP error."""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


class BlockedURLError(FetchError):
    def __init__(self, message: str) -> None:
        super().__init__(400, "blocked_url", message)


@dataclass
class FetchResult:
    url: str
    content: bytes
    content_type: str  # media type only, lower-cased
    charset: str | None


def is_public_ip(value: str | ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """True only for globally routable unicast addresses."""
    ip = ipaddress.ip_address(value) if isinstance(value, str) else value
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return is_public_ip(ip.ipv4_mapped)
        if any(ip in net for net in _BLOCKED_V6_NETS):
            return False
        if ip.scope_id:
            return False
    return bool(
        ip.is_global
        and not ip.is_multicast
        and not ip.is_private
        and not ip.is_loopback
        and not ip.is_link_local
        and not ip.is_reserved
        and not ip.is_unspecified
    )


def _ip_literal(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        pass
    # Legacy numeric IPv4 forms (e.g. "2130706433", "0x7f.1", "017700000001")
    # that some resolvers accept: let inet_aton interpret them and refuse.
    try:
        packed = socket.inet_aton(host)
    except (OSError, ValueError):
        return None
    return ipaddress.IPv4Address(packed)


@dataclass
class ValidatedURL:
    url: httpx.URL
    host: str  # ASCII (punycode) hostname, no brackets
    port: int
    ip_literal: ipaddress.IPv4Address | ipaddress.IPv6Address | None


def validate_url(raw: str, settings: Settings) -> ValidatedURL:
    """Static checks that need no network access."""
    if not isinstance(raw, str) or len(raw) > 4096:
        raise BlockedURLError("URL must be a string of at most 4096 characters")
    try:
        url = httpx.URL(raw.strip())
    except Exception as exc:  # httpx.InvalidURL and friends
        raise BlockedURLError(f"Invalid URL: {exc}") from None
    if url.scheme not in ("http", "https"):
        raise BlockedURLError("Only http:// and https:// URLs are allowed")
    if url.userinfo:
        raise BlockedURLError("URLs with embedded credentials are not allowed")
    try:
        host = url.raw_host.decode("ascii").strip("[]").rstrip(".").lower()
    except UnicodeDecodeError:
        raise BlockedURLError("Invalid hostname") from None
    if not host:
        raise BlockedURLError("URL has no hostname")
    port = url.port or (443 if url.scheme == "https" else 80)
    if port not in settings.allowed_ports:
        allowed = ", ".join(str(p) for p in sorted(settings.allowed_ports))
        raise BlockedURLError(f"Port {port} is not allowed (allowed: {allowed})")
    if host in _BLOCKED_HOSTNAMES or host.endswith(_BLOCKED_SUFFIXES):
        raise BlockedURLError("Internal hostnames are not allowed")
    literal = _ip_literal(host)
    if literal is not None and not is_public_ip(literal):
        raise BlockedURLError("Private, loopback, link-local and reserved addresses are not allowed")
    return ValidatedURL(url=url, host=host, port=port, ip_literal=literal)


async def resolve_host(host: str, port: int) -> list[str]:
    """Resolve a hostname to IP strings. Separate function so tests can patch it."""
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(info[4][0] for info in infos))


async def _pin_address(target: ValidatedURL) -> str:
    if target.ip_literal is not None:
        return str(target.ip_literal)
    try:
        addresses = await resolve_host(target.host, target.port)
    except (OSError, UnicodeError):
        raise FetchError(502, "dns_error", f"Could not resolve host {target.host!r}") from None
    if not addresses:
        raise FetchError(502, "dns_error", f"Could not resolve host {target.host!r}")
    # Refuse if ANY answer is non-public: mixed answers are a classic rebinding trick.
    for addr in addresses:
        if not is_public_ip(addr.split("%", 1)[0]):
            raise BlockedURLError(f"Host {target.host!r} resolves to a non-public address")
    ipv4 = [a for a in addresses if ":" not in a]
    return (ipv4 or addresses)[0]


def _parse_content_type(header: str | None) -> tuple[str, str | None]:
    if not header:
        return "", None
    parts = [p.strip() for p in header.split(";")]
    media = parts[0].lower()
    charset = None
    for p in parts[1:]:
        if p.lower().startswith("charset="):
            charset = p.split("=", 1)[1].strip().strip("\"'") or None
    return media, charset


class SafeFetcher:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self.settings = settings
        self._transport = transport

    def _client(self) -> httpx.AsyncClient:
        s = self.settings
        timeout = httpx.Timeout(s.fetch_timeout_s, connect=min(10.0, s.fetch_timeout_s))
        return httpx.AsyncClient(
            transport=self._transport,
            follow_redirects=False,
            trust_env=False,  # never route through env proxies: that would bypass IP pinning
            timeout=timeout,
            headers={
                "User-Agent": s.user_agent,
                "Accept": "text/html,application/xhtml+xml,application/pdf;q=0.9,*/*;q=0.5",
                "Accept-Language": "*",
            },
        )

    async def fetch(self, raw_url: str) -> FetchResult:
        try:
            async with asyncio.timeout(self.settings.fetch_timeout_s):
                async with self._client() as client:
                    return await self._fetch(client, raw_url)
        except TimeoutError:
            raise FetchError(504, "timeout", "Fetching the URL timed out") from None

    async def _fetch(self, client: httpx.AsyncClient, raw_url: str) -> FetchResult:
        s = self.settings
        current = raw_url
        for _hop in range(s.max_redirects + 1):
            target = validate_url(current, s)
            ip = await _pin_address(target)
            ip_host = f"[{ip}]" if ":" in ip else ip
            pinned = target.url.copy_with(host=ip_host)
            default_port = 443 if target.url.scheme == "https" else 80
            host_header = target.host if target.port == default_port else f"{target.host}:{target.port}"
            extensions = {"sni_hostname": target.host} if target.url.scheme == "https" else {}
            request = client.build_request(
                "GET", pinned, headers={"Host": host_header}, extensions=extensions
            )
            try:
                response = await client.send(request, stream=True)
            except httpx.TimeoutException:
                raise FetchError(504, "timeout", "Fetching the URL timed out") from None
            except httpx.HTTPError as exc:
                raise FetchError(502, "fetch_failed", f"Could not fetch the URL: {type(exc).__name__}") from None
            try:
                if response.status_code in (301, 302, 303, 307, 308):
                    location = response.headers.get("location")
                    if not location:
                        raise FetchError(502, "bad_redirect", "Redirect without Location header")
                    current = str(target.url.join(location))
                    continue
                if response.status_code >= 400:
                    raise FetchError(
                        502, "upstream_status", f"The URL returned HTTP {response.status_code}"
                    )
                media, charset = _parse_content_type(response.headers.get("content-type"))
                if media not in ALLOWED_CONTENT_TYPES:
                    raise FetchError(
                        415, "unsupported_content_type", f"Unsupported content type {media!r}; HTML and PDF are supported"
                    )
                declared = response.headers.get("content-length")
                if declared and declared.isdigit() and int(declared) > s.max_input_bytes:
                    raise FetchError(413, "too_large", f"Document exceeds {s.max_input_bytes} bytes")
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > s.max_input_bytes:
                        raise FetchError(413, "too_large", f"Document exceeds {s.max_input_bytes} bytes")
                return FetchResult(url=str(target.url), content=bytes(body), content_type=media, charset=charset)
            except httpx.TimeoutException:
                raise FetchError(504, "timeout", "Fetching the URL timed out") from None
            except httpx.HTTPError as exc:
                raise FetchError(502, "fetch_failed", f"Could not read the response: {type(exc).__name__}") from None
            finally:
                await response.aclose()
        raise FetchError(502, "too_many_redirects", f"More than {s.max_redirects} redirects")
