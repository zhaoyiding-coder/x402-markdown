#!/usr/bin/env python3
"""DEV ONLY: send a paid request with a FAKE signature (pair with mock_facilitator.py).

Fetches the 402 challenge, echoes its requirements in a PAYMENT-SIGNATURE
header with a dummy signature, and prints the response. A real facilitator
rejects this; the mock facilitator accepts it.
"""

from __future__ import annotations

import argparse
import base64
import json
import sys

import httpx


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--api", default="http://127.0.0.1:8000")
    p.add_argument("--url", default="https://example.com/")
    p.add_argument("--translate", action="store_true")
    args = p.parse_args()
    endpoint = args.api.rstrip("/") + "/v1/markdown"
    body = {"url": args.url, "translate_to": "en" if args.translate else None}

    with httpx.Client(timeout=120, trust_env=False) as http:
        r = http.post(endpoint, json=body)
        print("unpaid ->", r.status_code)
        if r.status_code != 402:
            print(r.text)
            return 1
        pr = json.loads(base64.b64decode(r.headers["payment-required"]))
        acc = pr["accepts"][0]
        print("challenge:", acc["network"], acc["amount"], acc["asset"], "->", acc["payTo"])
        payload = {
            "x402Version": 2,
            "accepted": acc,
            "resource": pr.get("resource"),
            "extensions": pr.get("extensions"),
            "payload": {
                "signature": "0x" + "11" * 65,
                "authorization": {
                    "from": "0x000000000000000000000000000000000000dEaD",
                    "to": acc["payTo"],
                    "value": acc["amount"],
                    "validAfter": "0",
                    "validBefore": "9999999999",
                    "nonce": "0x" + "22" * 32,
                },
            },
        }
        header = base64.b64encode(json.dumps(payload).encode()).decode()
        r = http.post(endpoint, json=body, headers={"PAYMENT-SIGNATURE": header})
        print("paid ->", r.status_code)
        if "payment-response" in r.headers:
            print("PAYMENT-RESPONSE:", base64.b64decode(r.headers["payment-response"]).decode())
        data = r.json()
        if r.status_code != 200:
            print(json.dumps(data, indent=2, ensure_ascii=False))
            return 1
        print("title:", data["title"], "| language:", data["language"], "| truncated:", data["truncated"])
        print("-" * 60)
        print(data["markdown"][:1500])
    return 0


if __name__ == "__main__":
    sys.exit(main())
