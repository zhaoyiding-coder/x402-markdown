"""Input/output size limits and content-type handling."""

from dataclasses import replace

import httpx
import pytest

from app import fetcher as fetcher_mod
from app.config import Settings
from app.fetcher import FetchError, SafeFetcher

SMALL = replace(Settings(), max_input_bytes=1000)


@pytest.fixture(autouse=True)
def public_dns(monkeypatch):
    async def fake_resolve(host, port):
        return ["93.184.215.14"]

    monkeypatch.setattr(fetcher_mod, "resolve_host", fake_resolve)


async def test_declared_content_length_over_limit():
    f = SafeFetcher(SMALL, transport=httpx.MockTransport(
        lambda r: httpx.Response(200, headers={"Content-Type": "text/html", "Content-Length": "5000"}, content=b"x" * 5000)
    ))
    with pytest.raises(FetchError) as exc:
        await f.fetch("http://big.example/")
    assert exc.value.status_code == 413


async def test_streamed_body_over_limit_without_content_length():
    async def stream():
        for _ in range(10):
            yield b"y" * 500

    f = SafeFetcher(SMALL, transport=httpx.MockTransport(
        lambda r: httpx.Response(200, headers={"Content-Type": "text/html"}, content=stream())
    ))
    with pytest.raises(FetchError) as exc:
        await f.fetch("http://chunked.example/")
    assert exc.value.status_code == 413
    assert exc.value.code == "too_large"


async def test_body_under_limit_ok():
    f = SafeFetcher(SMALL, transport=httpx.MockTransport(
        lambda r: httpx.Response(200, headers={"Content-Type": "text/html; charset=GBK"}, content=b"<p>ok</p>")
    ))
    res = await f.fetch("http://small.example/")
    assert res.content == b"<p>ok</p>"
    assert res.content_type == "text/html"
    assert res.charset == "GBK"


async def test_unsupported_content_type():
    f = SafeFetcher(SMALL, transport=httpx.MockTransport(
        lambda r: httpx.Response(200, headers={"Content-Type": "image/png"}, content=b"\x89PNG")
    ))
    with pytest.raises(FetchError) as exc:
        await f.fetch("http://img.example/a.png")
    assert exc.value.status_code == 415


async def test_upstream_error_status():
    f = SafeFetcher(SMALL, transport=httpx.MockTransport(lambda r: httpx.Response(404)))
    with pytest.raises(FetchError) as exc:
        await f.fetch("http://missing.example/")
    assert exc.value.status_code == 502


def test_api_request_body_too_large(client):
    r = client.post("/v1/markdown", json={"url": "https://example.com/" + "a" * 20_000})
    assert r.status_code == 413
    assert "payment-required" not in r.headers


def test_api_output_is_truncated(make_client, facilitator):
    from .conftest import EN_URL, decode_header, payment_header_for

    c = make_client(replace(Settings(), max_output_chars=300))
    challenge = decode_header(c.post("/v1/markdown", json={"url": EN_URL}).headers["payment-required"])
    r = c.post("/v1/markdown", json={"url": EN_URL}, headers={"PAYMENT-SIGNATURE": payment_header_for(challenge)})
    assert r.status_code == 200
    body = r.json()
    assert body["truncated"] is True
    assert len(body["markdown"]) <= 301
