"""FastAPI application: pay-per-call URL/PDF -> Markdown, paid with x402.

Run with:  uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8000
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import ValidationError

from . import __version__
from .config import Settings
from .extract import convert
from .fetcher import BlockedURLError, FetchError, SafeFetcher, validate_url
from .landing import render_landing
from .payments import PAID_ROUTE, SERVICE_DESCRIPTION, build_payment_middleware, wants_translation
from .schemas import ErrorResponse, MarkdownRequest, MarkdownResponse
from .translate import Translator

logger = logging.getLogger("x402_markdown")

MAX_REQUEST_BODY = 16 * 1024
MAX_CONCURRENT_CONVERSIONS = 8


def _error(status: int, code: str, message: str, headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": code, "message": message}, headers=headers)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def create_app(
    settings: Settings | None = None,
    facilitator: Any | None = None,
    fetcher: SafeFetcher | None = None,
    translator: Translator | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    fetcher = fetcher or SafeFetcher(settings)
    translator = translator or Translator(settings)
    conversions = asyncio.Semaphore(MAX_CONCURRENT_CONVERSIONS)
    network_name = "Base mainnet" if settings.network == "eip155:8453" else "Base Sepolia (testnet)"

    app = FastAPI(
        title="x402 Markdown",
        version=__version__,
        summary="URL or PDF -> clean Markdown, paid per call with x402 (USDC on Base).",
        description=(
            SERVICE_DESCRIPTION
            + "\n\n**Payment.** `POST /v1/markdown` is paid with the [x402](https://x402.org) protocol. "
            "Call it without payment to receive `402 Payment Required` with a `PAYMENT-REQUIRED` header "
            "(base64 JSON listing the accepted payment: scheme `exact`, USDC on "
            f"{network_name} `{settings.network}`, payTo `{settings.pay_to}`). Sign an EIP-3009 "
            "authorization with any x402 client and retry with the `PAYMENT-SIGNATURE` header. "
            "You are only charged when the conversion succeeds (no settlement on 4xx/5xx).\n\n"
            f"**Prices.** {settings.price_plain} per conversion; {settings.price_translate} with "
            '`translate_to: "en"`.\n\n'
            "**Limits.** Inputs up to "
            f"{settings.max_input_bytes // (1024 * 1024)} MB, Markdown output up to "
            f"{settings.max_output_chars:,} characters, PDFs up to {settings.max_pdf_pages} pages, "
            f"{int(settings.fetch_timeout_s)} s fetch timeout. Only public http(s) URLs are fetched."
        ),
        openapi_tags=[{"name": "paid", "description": "x402-paid endpoints"}, {"name": "free"}],
        docs_url="/docs",
        redoc_url=None,
    )
    app.state.settings = settings

    # ------------------------------------------------------------------
    # Middleware. Order matters: the last one added runs first.
    # 1. x402_gate validates the request *before* asking for money, then
    #    hands over to the official x402 middleware (402 / verify / settle).
    # 2. CORS is outermost so browser agents can read the payment headers.
    # ------------------------------------------------------------------
    x402_middleware = build_payment_middleware(settings, facilitator)

    @app.middleware("http")
    async def x402_gate(request: Request, call_next):
        if request.method != "POST" or request.url.path != "/v1/markdown":
            return await call_next(request)
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > MAX_REQUEST_BODY:
            return _error(413, "request_too_large", f"Request body must be at most {MAX_REQUEST_BODY} bytes")
        raw = await request.body()
        if len(raw) > MAX_REQUEST_BODY:
            return _error(413, "request_too_large", f"Request body must be at most {MAX_REQUEST_BODY} bytes")
        try:
            body = MarkdownRequest.model_validate_json(raw or b"{}")
        except ValidationError as exc:
            details = "; ".join(
                f"{'.'.join(str(p) for p in e['loc']) or 'body'}: {e['msg']}" for e in exc.errors()
            )
            return _error(422, "invalid_request", details)
        if body.translate_to and not settings.translation_enabled:
            return _error(501, "translation_unavailable", "Translation is not configured on this server")
        try:
            validate_url(body.url, settings)
        except BlockedURLError as exc:
            return _error(exc.status_code, exc.code, exc.message)
        token = wants_translation.set(bool(body.translate_to))
        try:
            return await x402_middleware(request, call_next)
        finally:
            wants_translation.reset(token)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["*"],
        expose_headers=["PAYMENT-REQUIRED", "PAYMENT-RESPONSE", "X-PAYMENT-RESPONSE"],
    )

    @app.exception_handler(FetchError)
    async def fetch_error_handler(_request: Request, exc: FetchError) -> JSONResponse:
        return _error(exc.status_code, exc.code, exc.message)

    # ------------------------------------------------------------------
    # Routes
    # ------------------------------------------------------------------

    error_responses: dict[int | str, dict[str, Any]] = {
        400: {"model": ErrorResponse, "description": "Refused URL (non-http(s), private/internal address, bad port)."},
        402: {
            "description": (
                "Payment required. The `PAYMENT-REQUIRED` response header carries the base64-encoded "
                "x402 v2 PaymentRequired object (accepted scheme, network, asset, amount, payTo)."
            ),
        },
        413: {"model": ErrorResponse, "description": "Document larger than the input limit."},
        415: {"model": ErrorResponse, "description": "Content type is neither HTML nor PDF."},
        422: {"model": ErrorResponse, "description": "Invalid request body, or no extractable content."},
        501: {"model": ErrorResponse, "description": "Translation requested but not configured on this server."},
        502: {"model": ErrorResponse, "description": "The target site or translation backend failed."},
        504: {"model": ErrorResponse, "description": "Fetching or translation timed out."},
    }

    @app.post(
        "/v1/markdown",
        response_model=MarkdownResponse,
        responses=error_responses,
        tags=["paid"],
        summary="Convert a URL (HTML page or PDF) to clean Markdown",
        description=(
            "Fetches the URL, extracts the main content and returns Markdown. HTML is extracted with "
            "trafilatura (boilerplate removed; headings, lists, tables and links kept); PDFs with PyMuPDF. "
            "Character encodings are detected automatically (UTF-8, GBK/GB18030, Big5, Shift_JIS, ...). "
            f'Price: {settings.price_plain} per call, {settings.price_translate} with `translate_to: "en"`, '
            "paid via x402 (USDC on Base)."
        ),
        openapi_extra={
            "x-x402": {
                "scheme": "exact",
                "network": settings.network,
                "payTo": settings.pay_to,
                "asset": "USDC",
                "price": {"default": settings.price_plain, "translate_to=en": settings.price_translate},
                "facilitator": settings.facilitator_url,
            }
        },
    )
    async def markdown(req: MarkdownRequest) -> MarkdownResponse:
        fetched = await fetcher.fetch(req.url)
        async with conversions:
            extracted = await run_in_threadpool(
                convert,
                fetched.content,
                fetched.content_type,
                fetched.charset,
                fetched.url,
                settings.max_output_chars,
                settings.max_pdf_pages,
            )
        markdown_text = extracted.markdown
        truncated = extracted.truncated
        language = extracted.language
        translated_to = None
        if req.translate_to:
            translated_to = req.translate_to
            if extracted.language != req.translate_to:
                markdown_text, cut = await translator.translate(markdown_text, req.translate_to)
                truncated = truncated or cut
            language = req.translate_to
        return MarkdownResponse(
            title=extracted.title,
            markdown=markdown_text,
            source_url=fetched.url,
            language=language,
            source_language=extracted.language,
            translated_to=translated_to,
            fetched_at=_now(),
            truncated=truncated,
        )

    @app.get("/health", tags=["free"], summary="Liveness check (free)")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "version": __version__,
            "network": settings.network,
            "translation": settings.translation_enabled,
        }

    @app.get("/", response_class=HTMLResponse, tags=["free"], summary="Human-readable description (free)")
    async def index(request: Request) -> HTMLResponse:
        base = settings.public_url or str(request.base_url).rstrip("/")
        return HTMLResponse(render_landing(settings, base))

    # Make the OpenAPI document self-describing for agent directories.
    def custom_openapi() -> dict[str, Any]:
        if app.openapi_schema:
            return app.openapi_schema
        from fastapi.openapi.utils import get_openapi

        schema = get_openapi(
            title=app.title,
            version=app.version,
            summary=app.summary,
            description=app.description,
            routes=app.routes,
            tags=app.openapi_tags,
        )
        if settings.public_url:
            schema["servers"] = [{"url": settings.public_url}]
        schema["info"]["x-x402"] = {"paidRoutes": [PAID_ROUTE], "network": settings.network, "payTo": settings.pay_to}
        app.openapi_schema = schema
        return schema

    app.openapi = custom_openapi  # type: ignore[method-assign]
    return app

