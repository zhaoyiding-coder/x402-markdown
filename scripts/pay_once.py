#!/usr/bin/env python3
"""Pay for ONE call to the API on Base Sepolia (testnet) and print the result.

End-to-end check of the real x402 flow: 402 challenge -> signed USDC
authorization -> verify/settle through the facilitator -> Markdown.

Requirements:
  * The server must run with X402_NETWORK=base-sepolia.
  * TEST_WALLET_PRIVATE_KEY: a *throwaway testnet* key holding a little
    Base Sepolia USDC (faucet: https://faucet.circle.com). No ETH is needed;
    the facilitator pays gas.

Usage:
  export TEST_WALLET_PRIVATE_KEY=0x...
  python scripts/pay_once.py --api http://localhost:8000 --url https://example.com
  python scripts/pay_once.py --api https://md.example.com --url https://www.gov.cn/ --translate

This script refuses to pay on Base mainnet.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import sys

import httpx
from eth_account import Account
from x402 import x402Client
from x402.http.clients import x402HttpxClient
from x402.mechanisms.evm.exact import register_exact_evm_client
from x402.mechanisms.evm.signers import EthAccountSigner

TESTNET = "eip155:84532"


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--api", default=os.environ.get("API_BASE", "http://localhost:8000"))
    parser.add_argument("--url", default="https://example.com/")
    parser.add_argument("--translate", action="store_true", help='send translate_to="en"')
    args = parser.parse_args()

    key = os.environ.get("TEST_WALLET_PRIVATE_KEY")
    if not key:
        print("Set TEST_WALLET_PRIVATE_KEY to a throwaway Base Sepolia test key.", file=sys.stderr)
        return 2

    endpoint = args.api.rstrip("/") + "/v1/markdown"
    body = {"url": args.url, "translate_to": "en" if args.translate else None}

    # 1. Look at the challenge first and make sure it is testnet-only.
    async with httpx.AsyncClient(timeout=60) as plain:
        r = await plain.post(endpoint, json=body)
    if r.status_code != 402:
        print(f"Expected 402, got {r.status_code}: {r.text}", file=sys.stderr)
        return 1
    challenge = json.loads(base64.b64decode(r.headers["payment-required"]))
    accepts = challenge["accepts"]
    print("402 challenge:", json.dumps(accepts, indent=2))
    if any(a["network"] != TESTNET for a in accepts):
        print("Refusing to pay: server is not on Base Sepolia (eip155:84532).", file=sys.stderr)
        return 1

    # 2. Pay and retry automatically. Only the testnet scheme is registered,
    #    so the client cannot sign for mainnet even if the server changes.
    account = Account.from_key(key)
    print("Paying from", account.address)
    client = x402Client()
    register_exact_evm_client(client, EthAccountSigner(account), networks=TESTNET)
    async with x402HttpxClient(client, timeout=180) as http:
        resp = await http.post(endpoint, json=body)

    print("HTTP", resp.status_code)
    settlement = resp.headers.get("payment-response")
    if settlement:
        print("PAYMENT-RESPONSE:", json.dumps(json.loads(base64.b64decode(settlement)), indent=2))
    try:
        data = resp.json()
    except ValueError:
        print(resp.text)
        return 1
    if resp.status_code != 200:
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return 1
    print("title:", data["title"], "| language:", data["language"], "| truncated:", data["truncated"])
    print("-" * 60)
    print(data["markdown"][:2000])
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
