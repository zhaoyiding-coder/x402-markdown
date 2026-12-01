"""SSRF protection: schemes, private addresses, redirects, DNS rebinding."""

import httpx
import pytest

from app import fetcher as fetcher_mod
from app.config import Settings
from app.fetcher import BlockedURLError, FetchError, SafeFetcher, is_public_ip, validate_url

S = Settings()

BLOCKED_URLS = [
    "file:///etc/passwd",
    "ftp://example.com/file",
    "gopher://example.com/",
    "javascript:alert(1)",
    "data:text/html,hi",
    "http://127.0.0.1/",
    "http://127.1/",
    "http://2130706433/",  # decimal 127.0.0.1
    "http://0x7f000001/",  # hex 127.0.0.1
    "http://0177.0.0.1/",  # octal
    "http://0.0.0.0/",
    "http://10.0.0.5/",
    "http://172.16.3.4/",
    "http://192.168.1.1/",
    "http://100.64.0.1/",  # CGNAT
    "http://169.254.169.254/latest/meta-data/",  # cloud metadata
    "http://[::1]/",
    "http://[::ffff:127.0.0.1]/",
    "http://[::ffff:a9fe:a9fe]/",  # mapped 169.254.169.254
    "http://[fe80::1]/",
    "http://[fd00::1]/",
    "http://[64:ff9b::a9fe:a9fe]/",  # NAT64 -> 169.254.169.254
    "http://localhost/",
    "http://LOCALHOST./",
    "http://foo.localhost/",
    "http://printer.local/",
    "http://metadata.google.internal/",
    "http://user:pass@example.com/",
    "http://example.com:22/",
    "https://example.com:6379/",
    "http://",
    "not a url",
]


@pytest.mark.parametrize("url", BLOCKED_URLS)
def test_static_refusals(url):
    with pytest.raises(BlockedURLError):
        validate_url(url, S)


@pytest.mark.parametrize(
    "url", ["https://example.com/a?b=c", "http://example.com:8080/x", "http://93.184.215.14/", "https://例子.中国/"]
)
def test_static_allows_public(url):
    validate_url(url, S)


@pytest.mark.parametrize(
    "ip,public",
    [
        ("8.8.8.8", True),
        ("2606:4700:4700::1111", True),
        ("127.0.0.1", False),
        ("10.1.2.3", False),
        ("169.254.169.254", False),
        ("224.0.0.1", False),
        ("255.255.255.255", False),
        ("::", False),
        ("::ffff:10.0.0.1", False),
        ("2002:7f00:1::1", False),  # 6to4 of 127.0.0.1
        ("fe80::1%eth0", False),
    ],
)
def test_is_public_ip(ip, public):
    if "%" in ip:
        import ipaddress

        assert is_public_ip(ipaddress.ip_address(ip)) is public
    else:
        assert is_public_ip(ip) is public


# --- network-level checks with a fake resolver + mock transport ---------------


def _patch_dns(monkeypatch, table):
    async def fake_resolve(host, port):
        if host not in table:
            raise OSError("NXDOMAIN")
        return table[host]

    monkeypatch.setattr(fetcher_mod, "resolve_host", fake_resolve)


class Recorder:
    def __init__(self, handler):
        self.handler = handler
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.handler(request)


async def test_hostname_resolving_to_private_ip_is_refused(monkeypatch):
    _patch_dns(monkeypatch, {"evil.example": ["10.0.0.7"]})
    rec = Recorder(lambda r: httpx.Response(200, text="secret"))
    f = SafeFetcher(S, transport=httpx.MockTransport(rec))
    with pytest.raises(BlockedURLError):
        await f.fetch("http://evil.example/")
    assert rec.requests == []  # never connected


async def test_mixed_public_and_private_answers_are_refused(monkeypatch):
    # Classic rebinding setup: one public and one internal A record.
    _patch_dns(monkeypatch, {"rebind.example": ["93.184.215.14", "127.0.0.1"]})
    rec = Recorder(lambda r: httpx.Response(200, text="x"))
    f = SafeFetcher(S, transport=httpx.MockTransport(rec))
    with pytest.raises(BlockedURLError):
        await f.fetch("http://rebind.example/")
    assert rec.requests == []


async def test_connection_is_pinned_to_vetted_ip(monkeypatch):
    """Resolve once, connect to that IP: a second (rebinding) lookup can't redirect us."""
    answers = iter([["93.184.215.14"], ["127.0.0.1"]])

    async def flipping_resolve(host, port):
        return next(answers)

    monkeypatch.setattr(fetcher_mod, "resolve_host", flipping_resolve)
    rec = Recorder(lambda r: httpx.Response(200, html="<html><body><p>hello</p></body></html>"))
    f = SafeFetcher(S, transport=httpx.MockTransport(rec))
    result = await f.fetch("https://site.example/page")
    req = rec.requests[0]
    assert req.url.host == "93.184.215.14"
    assert req.headers["host"] == "site.example"
    assert req.extensions["sni_hostname"] == "site.example"
    assert result.url == "https://site.example/page"


async def test_redirect_to_private_address_is_refused(monkeypatch):
    _patch_dns(monkeypatch, {"redir.example": ["93.184.215.14"]})

    def handler(request):
        return httpx.Response(302, headers={"Location": "http://169.254.169.254/latest/meta-data/"})

    rec = Recorder(handler)
    f = SafeFetcher(S, transport=httpx.MockTransport(rec))
    with pytest.raises(BlockedURLError):
        await f.fetch("http://redir.example/")
    assert len(rec.requests) == 1


async def test_redirect_to_hostname_resolving_private_is_refused(monkeypatch):
    _patch_dns(monkeypatch, {"a.example": ["93.184.215.14"], "internal.example": ["192.168.0.10"]})
    rec = Recorder(lambda r: httpx.Response(301, headers={"Location": "http://internal.example/admin"}))
    f = SafeFetcher(S, transport=httpx.MockTransport(rec))
    with pytest.raises(BlockedURLError):
        await f.fetch("http://a.example/")


async def test_redirect_to_non_http_scheme_is_refused(monkeypatch):
    _patch_dns(monkeypatch, {"a.example": ["93.184.215.14"]})
    rec = Recorder(lambda r: httpx.Response(302, headers={"Location": "file:///etc/passwd"}))
    f = SafeFetcher(S, transport=httpx.MockTransport(rec))
    with pytest.raises(BlockedURLError):
        await f.fetch("http://a.example/")


async def test_public_redirect_is_followed_and_revalidated(monkeypatch):
    _patch_dns(monkeypatch, {"a.example": ["93.184.215.14"], "b.example": ["93.184.215.15"]})

    def handler(request):
        if request.headers["host"] == "a.example":
            return httpx.Response(302, headers={"Location": "https://b.example/final"})
        return httpx.Response(200, html="<p>ok</p>")

    rec = Recorder(handler)
    f = SafeFetcher(S, transport=httpx.MockTransport(rec))
    result = await f.fetch("http://a.example/start")
    assert result.url == "https://b.example/final"
    assert [r.url.host for r in rec.requests] == ["93.184.215.14", "93.184.215.15"]


async def test_too_many_redirects(monkeypatch):
    _patch_dns(monkeypatch, {"loop.example": ["93.184.215.14"]})
    rec = Recorder(lambda r: httpx.Response(302, headers={"Location": "/again"}))
    f = SafeFetcher(S, transport=httpx.MockTransport(rec))
    with pytest.raises(FetchError) as exc:
        await f.fetch("http://loop.example/")
    assert exc.value.code == "too_many_redirects"
    assert len(rec.requests) == S.max_redirects + 1


def test_api_refuses_private_url_before_payment(client, facilitator):
    r = client.post("/v1/markdown", json={"url": "http://169.254.169.254/latest/meta-data/"})
    assert r.status_code == 400
    assert r.json()["error"] == "blocked_url"
    assert "payment-required" not in r.headers
    assert facilitator.verify_calls == []


def test_api_refuses_file_scheme(client):
    r = client.post("/v1/markdown", json={"url": "file:///etc/passwd"})
    assert r.status_code == 400
