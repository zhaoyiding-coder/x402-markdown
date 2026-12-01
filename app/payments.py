"""x402 payment wiring (official `x402` package, FastAPI middleware)."""

from __future__ import annotations

import contextvars
from typing import Any

from x402 import x402ResourceServer
from x402.extensions.bazaar import OutputConfig, declare_discovery_extension
from x402.http import FacilitatorConfig, HTTPFacilitatorClient
from x402.http.middleware.fastapi import payment_middleware
from x402.http.types import PaymentOption, RouteConfig
from x402.mechanisms.evm.exact import ExactEvmServerScheme

from .config import Settings
from .schemas import EXAMPLE_REQUEST, EXAMPLE_RESPONSE, REQUEST_JSON_SCHEMA, RESPONSE_JSON_SCHEMA

PAID_ROUTE = "POST /v1/markdown"

# Set by the pre-payment middleware from the parsed request body, read by the
# dynamic price below. Both run in the same task, so a ContextVar is safe.
wants_translation: contextvars.ContextVar[bool] = contextvars.ContextVar("wants_translation", default=False)

SERVICE_DESCRIPTION = (
    "Convert any public web page or PDF into clean Markdown (title, headings, lists, tables, links). "
    "Handles Chinese sites well (GBK/GB18030/Big5 encodings). Optional translation to English. "
    "Body: {\"url\": \"https://...\", \"translate_to\": null | \"en\"}. "
    "$0.005 per conversion, $0.02 with translation."
)


def build_routes(settings: Settings) -> dict[str, RouteConfig]:
    def price(_ctx: Any) -> str:
        return settings.price_translate if wants_translation.get() else settings.price_plain

    extensions = declare_discovery_extension(
        input=EXAMPLE_REQUEST,
        input_schema=REQUEST_JSON_SCHEMA,
        body_type="json",
        output=OutputConfig(example=EXAMPLE_RESPONSE, schema=RESPONSE_JSON_SCHEMA),
    )
    return {
        PAID_ROUTE: RouteConfig(
            accepts=PaymentOption(
                scheme="exact",
                pay_to=settings.pay_to,
                price=price,
                network=settings.network,
                max_timeout_seconds=180,
            ),
            resource=f"{settings.public_url}/v1/markdown" if settings.public_url else None,
            description=SERVICE_DESCRIPTION,
            mime_type="application/json",
            service_name="x402-markdown",
            tags=["markdown", "web-scraping", "pdf", "chinese", "translation"],
            extensions=extensions,
        )
    }


def build_resource_server(settings: Settings, facilitator: Any | None = None) -> x402ResourceServer:
    if facilitator is None:
        facilitator = HTTPFacilitatorClient(FacilitatorConfig(url=settings.facilitator_url, timeout=30.0))
    server = x402ResourceServer(facilitator)
    server.register(settings.network, ExactEvmServerScheme())
    return server


def build_payment_middleware(settings: Settings, facilitator: Any | None = None):
    """Return the x402 middleware callable: (request, call_next) -> response."""
    server = build_resource_server(settings, facilitator)
    return payment_middleware(build_routes(settings), server)
