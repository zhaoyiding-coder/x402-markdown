"""A real x402 client (official SDK, real EIP-712 signing) against our server.

Uses the publicly known Hardhat/Anvil test account #0 as a signing test
vector: it is not a wallet we control or fund, and the facilitator is mocked,
so no chain is touched.
"""

from dataclasses import replace

import httpx
from eth_account import Account
from x402 import x402Client
from x402.http.clients.httpx import x402AsyncTransport
from x402.mechanisms.evm.exact import register_exact_evm_client
from x402.mechanisms.evm.signers import EthAccountSigner

from app.config import Settings
from app.main import create_app

from .conftest import EN_URL

HARDHAT_TEST_KEY_0 = "0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80"


async def test_official_client_pays_and_gets_markdown(facilitator, stub_fetcher):
    settings = replace(Settings(), network="eip155:84532")
    app = create_app(settings, facilitator=facilitator, fetcher=stub_fetcher)
    account = Account.from_key(HARDHAT_TEST_KEY_0)
    client = x402Client()
    register_exact_evm_client(client, EthAccountSigner(account), networks="eip155:84532")

    transport = x402AsyncTransport(client, transport=httpx.ASGITransport(app=app))
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http:
        resp = await http.post("/v1/markdown", json={"url": EN_URL})

    assert resp.status_code == 200, resp.text
    assert "## Why micropayments matter" in resp.json()["markdown"]
    payload, requirements = facilitator.settle_calls[0]
    assert requirements.amount == "5000"
    assert requirements.network == "eip155:84532"
    auth = payload.payload["authorization"]
    assert auth["from"].lower() == account.address.lower()
    assert auth["to"] == settings.pay_to
    assert auth["value"] == "5000"
