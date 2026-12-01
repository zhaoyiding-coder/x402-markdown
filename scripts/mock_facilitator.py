#!/usr/bin/env python3
"""DEV ONLY: a fake x402 facilitator that approves every payment.

Lets you exercise the full paid flow locally without a wallet or a chain:

  uvicorn scripts.mock_facilitator:app --port 8402
  X402_FACILITATOR_URL=http://127.0.0.1:8402 uvicorn app.main:create_app --factory --port 8000
  python scripts/mock_paid_call.py --api http://127.0.0.1:8000 --url https://example.com

Never point a production server at this.
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request

app = FastAPI(title="mock x402 facilitator")
calls: list[dict[str, Any]] = []


@app.get("/supported")
async def supported() -> dict[str, Any]:
    return {
        "kinds": [
            {"x402Version": 2, "scheme": "exact", "network": "eip155:8453"},
            {"x402Version": 2, "scheme": "exact", "network": "eip155:84532"},
        ],
        "extensions": ["bazaar"],
        "signers": {},
    }


@app.post("/verify")
async def verify(request: Request) -> dict[str, Any]:
    body = await request.json()
    calls.append({"verify": body})
    auth = body.get("paymentPayload", {}).get("payload", {}).get("authorization", {})
    return {"isValid": True, "payer": auth.get("from", "0x0000000000000000000000000000000000000001")}


@app.post("/settle")
async def settle(request: Request) -> dict[str, Any]:
    body = await request.json()
    calls.append({"settle": body})
    req = body.get("paymentRequirements", {})
    auth = body.get("paymentPayload", {}).get("payload", {}).get("authorization", {})
    return {
        "success": True,
        "payer": auth.get("from", "0x0000000000000000000000000000000000000001"),
        "transaction": "0x" + "ab" * 32,
        "network": req.get("network", "eip155:84532"),
    }


@app.get("/_calls")
async def get_calls() -> list[dict[str, Any]]:
    return calls
