from __future__ import annotations

import base64
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from x402.schemas import (
    PaymentPayload,
    PaymentRequirements,
    SettleResponse,
    SupportedKind,
    SupportedResponse,
    VerifyResponse,
)

from app.config import Settings
from app.fetcher import FetchError, FetchResult
from app.main import create_app

FIXTURES = Path(__file__).parent / "fixtures"


def fixture_bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


# ---------------------------------------------------------------------------
# PDF fixture (generated so the test data is easy to read and change)
# ---------------------------------------------------------------------------


def make_pdf(pages: int = 1, encrypted: bool = False) -> bytes:
    import pymupdf

    doc = pymupdf.open()
    for i in range(pages):
        page = doc.new_page()
        y = 72
        page.insert_text((72, y), f"Quarterly Report {i + 1}" if pages > 1 else "Quarterly Report", fontsize=24)
        y += 40
        page.insert_text((72, y), "Overview", fontsize=16)
        y += 26
        body = [
            "Revenue grew steadily during the quarter thanks to new customers",
            "in several regions, while operating costs stayed flat overall.",
        ]
        for line in body:
            page.insert_text((72, y), line, fontsize=11)
            y += 15
        y += 12
        for item in ["First highlight of the quarter", "Second highlight of the quarter"]:
            page.insert_text((72, y), "• " + item, fontsize=11)
            y += 15
        y += 12
        page.insert_text((72, y), "中文段落：本季度收入稳步增长。", fontsize=11, fontname="china-s")
        y += 30
        # A simple 3x2 ruled table.
        x0, col_w, row_h = 72, 120, 20
        rows = [["Region", "Revenue"], ["North", "120"], ["South", "95"]]
        for r, row in enumerate(rows):
            for c, cell in enumerate(row):
                rect = pymupdf.Rect(x0 + c * col_w, y + r * row_h, x0 + (c + 1) * col_w, y + (r + 1) * row_h)
                page.draw_rect(rect, color=(0, 0, 0), width=0.8)
                page.insert_text((rect.x0 + 4, rect.y1 - 6), cell, fontsize=10)
        page.insert_text((300, 800), str(i + 1), fontsize=9)  # page number, should be dropped
    doc.set_metadata({"title": "Quarterly Report"})
    if encrypted:
        data = doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="owner", user_pw="secret")
    else:
        data = doc.tobytes()
    doc.close()
    return data


# ---------------------------------------------------------------------------
# Fakes for the API tests
# ---------------------------------------------------------------------------


class FakeFacilitator:
    """In-memory stand-in for the PayAI facilitator (no network)."""

    def __init__(self, networks: tuple[str, ...] = ("eip155:8453", "eip155:84532"), valid: bool = True):
        self.networks = networks
        self.valid = valid
        self.verify_calls: list[tuple[PaymentPayload, PaymentRequirements]] = []
        self.settle_calls: list[tuple[PaymentPayload, PaymentRequirements]] = []

    def get_supported(self) -> SupportedResponse:
        return SupportedResponse(
            kinds=[SupportedKind(x402_version=2, scheme="exact", network=n) for n in self.networks],
            extensions=["bazaar"],
        )

    async def verify(self, payload, requirements) -> VerifyResponse:
        self.verify_calls.append((payload, requirements))
        if not self.valid:
            return VerifyResponse(is_valid=False, invalid_reason="invalid_signature")
        return VerifyResponse(is_valid=True, payer="0x000000000000000000000000000000000000dEaD")

    async def settle(self, payload, requirements) -> SettleResponse:
        self.settle_calls.append((payload, requirements))
        return SettleResponse(
            success=True,
            payer="0x000000000000000000000000000000000000dEaD",
            transaction="0x" + "ab" * 32,
            network=requirements.network,
        )


class StubFetcher:
    """Returns canned documents instead of touching the network."""

    def __init__(self, documents: dict[str, FetchResult | FetchError]):
        self.documents = documents
        self.calls: list[str] = []

    async def fetch(self, url: str) -> FetchResult:
        self.calls.append(url)
        doc = self.documents.get(url)
        if doc is None:
            raise FetchError(502, "upstream_status", "The URL returned HTTP 404")
        if isinstance(doc, FetchError):
            raise doc
        return doc


class StubTranslator:
    def __init__(self) -> None:
        self.calls: list[str] = []

    async def translate(self, md: str, target: str = "en") -> tuple[str, bool]:
        self.calls.append(md)
        return "# Translated\n\nThis text was translated to English.\n", False


EN_URL = "https://blog.example.com/payments"
ZH_URL = "https://news.example.cn/ai.html"
PDF_URL = "https://files.example.com/report.pdf"


@pytest.fixture
def settings() -> Settings:
    return Settings()


@pytest.fixture
def facilitator() -> FakeFacilitator:
    return FakeFacilitator()


@pytest.fixture
def stub_fetcher() -> StubFetcher:
    return StubFetcher(
        {
            EN_URL: FetchResult(EN_URL, fixture_bytes("article_en.html"), "text/html", "utf-8"),
            ZH_URL: FetchResult(ZH_URL, fixture_bytes("article_gbk.html"), "text/html", None),
            PDF_URL: FetchResult(PDF_URL, make_pdf(), "application/pdf", None),
        }
    )


@pytest.fixture
def make_client(facilitator, stub_fetcher):
    def _make(settings: Settings | None = None, translator: Any | None = None) -> TestClient:
        app = create_app(
            settings or Settings(),
            facilitator=facilitator,
            fetcher=stub_fetcher,  # type: ignore[arg-type]
            translator=translator or StubTranslator(),  # type: ignore[arg-type]
        )
        return TestClient(app)

    return _make


@pytest.fixture
def client(make_client) -> TestClient:
    return make_client()


@pytest.fixture
def translating_settings() -> Settings:
    return replace(Settings(), llm_api_key="sk-test")


def decode_header(value: str) -> dict[str, Any]:
    return json.loads(base64.b64decode(value))


def payment_header_for(payment_required: dict[str, Any]) -> str:
    """Build a PAYMENT-SIGNATURE header that echoes the server's requirements.

    The signature itself is fake; the FakeFacilitator accepts anything.
    """
    payload = PaymentPayload(
        x402_version=2,
        accepted=PaymentRequirements.model_validate(payment_required["accepts"][0]),
        payload={
            "signature": "0x" + "11" * 65,
            "authorization": {
                "from": "0x000000000000000000000000000000000000dEaD",
                "to": payment_required["accepts"][0]["payTo"],
                "value": payment_required["accepts"][0]["amount"],
                "validAfter": "0",
                "validBefore": "9999999999",
                "nonce": "0x" + "22" * 32,
            },
        },
        resource=payment_required.get("resource"),
        extensions=payment_required.get("extensions"),
    )
    return base64.b64encode(payload.model_dump_json(by_alias=True, exclude_none=True).encode()).decode()
