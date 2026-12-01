"""HTTP API + x402 payment flow, with a mock facilitator (no network, no chain)."""

from dataclasses import replace

from x402.http.utils import decode_payment_response_header

from app.config import Settings

from .conftest import EN_URL, PDF_URL, ZH_URL, StubTranslator, decode_header, payment_header_for

USDC_BASE = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
USDC_BASE_SEPOLIA = "0x036CbD53842c5426634e7929541eC2318f3dCF7e"
PAY_TO = "0xb03D38564da8ea152CC9F6DC91B4451EFf19404f"


def challenge(client, body):
    r = client.post("/v1/markdown", json=body)
    assert r.status_code == 402, r.text
    return r, decode_header(r.headers["payment-required"])


# --- free endpoints ------------------------------------------------------------


def test_health_is_free(client, facilitator):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"
    assert r.json()["network"] == "eip155:8453"
    assert facilitator.verify_calls == []


def test_index_is_free_and_human_readable(client):
    r = client.get("/", headers={"Accept": "text/html"})
    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]
    assert "POST" in r.text and "/v1/markdown" in r.text and "$0.005" in r.text


def test_openapi_document(client):
    r = client.get("/openapi.json")
    assert r.status_code == 200
    spec = r.json()
    op = spec["paths"]["/v1/markdown"]["post"]
    assert "402" in op["responses"]
    assert op["x-x402"]["network"] == "eip155:8453"
    assert op["x-x402"]["payTo"] == PAY_TO
    assert "Markdown" in op["summary"]
    req_schema = spec["components"]["schemas"]["MarkdownRequest"]
    assert req_schema["properties"]["url"]["description"]
    assert set(spec["components"]["schemas"]["MarkdownResponse"]["properties"]) >= {
        "title", "markdown", "source_url", "language", "fetched_at", "truncated",
    }


# --- 402 challenge ---------------------------------------------------------------


def test_unpaid_call_returns_402_challenge(client, facilitator, stub_fetcher):
    r, pr = challenge(client, {"url": EN_URL})
    assert r.headers["cache-control"] == "no-store"
    assert r.json() == {"error": "Payment required"}
    assert pr["x402Version"] == 2
    assert len(pr["accepts"]) == 1
    acc = pr["accepts"][0]
    assert acc["scheme"] == "exact"
    assert acc["network"] == "eip155:8453"
    assert acc["asset"] == USDC_BASE
    assert acc["amount"] == "5000"  # $0.005 with 6 decimals
    assert acc["payTo"] == PAY_TO
    assert acc["extra"] == {"name": "USD Coin", "version": "2"}
    assert pr["resource"]["url"].endswith("/v1/markdown")
    assert pr["resource"]["mimeType"] == "application/json"
    assert "Markdown" in pr["resource"]["description"]
    # Bazaar discovery metadata
    bazaar = pr["extensions"]["bazaar"]
    assert bazaar["info"]["input"]["method"] == "POST"
    assert bazaar["info"]["input"]["bodyType"] == "json"
    assert "url" in bazaar["schema"]["properties"]["input"]["properties"]["body"]["properties"]
    assert "markdown" in bazaar["info"]["output"]["example"]
    # nothing was fetched or verified for an unpaid call
    assert stub_fetcher.calls == []
    assert facilitator.verify_calls == []


def test_translation_is_priced_higher(make_client, translating_settings):
    c = make_client(translating_settings)
    _r, pr = challenge(c, {"url": EN_URL, "translate_to": "en"})
    assert pr["accepts"][0]["amount"] == "20000"  # $0.02
    _r, pr = challenge(c, {"url": EN_URL, "translate_to": None})
    assert pr["accepts"][0]["amount"] == "5000"


def test_public_url_is_used_as_resource(make_client):
    c = make_client(replace(Settings(), public_url="https://md.example.com"))
    _r, pr = challenge(c, {"url": EN_URL})
    assert pr["resource"]["url"] == "https://md.example.com/v1/markdown"


def test_base_sepolia_network(make_client):
    c = make_client(replace(Settings(), network="eip155:84532"))
    _r, pr = challenge(c, {"url": EN_URL})
    assert pr["accepts"][0]["network"] == "eip155:84532"
    assert pr["accepts"][0]["asset"] == USDC_BASE_SEPOLIA


def test_translation_without_key_is_501_before_payment(client, facilitator):
    r = client.post("/v1/markdown", json={"url": EN_URL, "translate_to": "en"})
    assert r.status_code == 501
    assert r.json()["error"] == "translation_unavailable"
    assert "payment-required" not in r.headers


def test_invalid_body_is_422_before_payment(client):
    for body in ({}, {"url": 5}, {"url": EN_URL, "translate_to": "fr"}, {"url": EN_URL, "x": 1}):
        r = client.post("/v1/markdown", json=body)
        assert r.status_code == 422, body
        assert "payment-required" not in r.headers
    r = client.post("/v1/markdown", content=b"not json", headers={"content-type": "application/json"})
    assert r.status_code == 422


# --- paid calls (mock facilitator) ----------------------------------------------


def paid(client, body):
    _r, pr = challenge(client, body)
    return client.post("/v1/markdown", json=body, headers={"PAYMENT-SIGNATURE": payment_header_for(pr)})


def test_paid_call_returns_markdown_and_settles(client, facilitator):
    r = paid(client, {"url": EN_URL})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["source_url"] == EN_URL
    assert body["title"].startswith("Understanding Payment Protocols")
    assert "## Why micropayments matter" in body["markdown"]
    assert body["language"] == "en"
    assert body["truncated"] is False
    assert body["fetched_at"].endswith("Z")
    assert body["translated_to"] is None
    assert len(facilitator.verify_calls) == 1
    assert len(facilitator.settle_calls) == 1
    settle = decode_payment_response_header(r.headers["payment-response"])
    assert settle.success is True
    assert settle.transaction == "0x" + "ab" * 32


def test_paid_call_chinese_gbk_page(client):
    r = paid(client, {"url": ZH_URL})
    assert r.status_code == 200
    body = r.json()
    assert body["language"] == "zh"
    assert "镕" in body["markdown"]


def test_paid_call_pdf(client):
    r = paid(client, {"url": PDF_URL})
    assert r.status_code == 200
    assert r.json()["markdown"].startswith("# Quarterly Report")


def test_failed_conversion_is_not_settled(client, facilitator):
    r = paid(client, {"url": "https://unknown.example.com/missing"})
    assert r.status_code == 502
    assert r.json()["error"] == "upstream_status"
    assert len(facilitator.verify_calls) == 1
    assert facilitator.settle_calls == []  # customer is not charged


def test_invalid_payment_gets_402(make_client, facilitator, stub_fetcher):
    facilitator.valid = False
    c = make_client()
    r = paid(c, {"url": EN_URL})
    assert r.status_code == 402
    assert stub_fetcher.calls == []
    assert facilitator.settle_calls == []


def test_cheap_payment_cannot_buy_translation(make_client, translating_settings, facilitator):
    c = make_client(translating_settings)
    _r, cheap = challenge(c, {"url": EN_URL})  # $0.005 challenge
    r = c.post(
        "/v1/markdown",
        json={"url": EN_URL, "translate_to": "en"},
        headers={"PAYMENT-SIGNATURE": payment_header_for(cheap)},
    )
    assert r.status_code == 402
    assert facilitator.verify_calls == []


def test_paid_translation(make_client, translating_settings, facilitator):
    translator = StubTranslator()
    c = make_client(translating_settings, translator=translator)
    r = paid(c, {"url": ZH_URL, "translate_to": "en"})
    assert r.status_code == 200
    body = r.json()
    assert body["language"] == "en"
    assert body["source_language"] == "zh"
    assert body["translated_to"] == "en"
    assert "translated to English" in body["markdown"]
    assert len(translator.calls) == 1
    assert facilitator.settle_calls[0][1].amount == "20000"


def test_translation_skipped_for_english_source(make_client, translating_settings):
    translator = StubTranslator()
    c = make_client(translating_settings, translator=translator)
    r = paid(c, {"url": EN_URL, "translate_to": "en"})
    assert r.status_code == 200
    assert translator.calls == []
    assert "## Why micropayments matter" in r.json()["markdown"]
