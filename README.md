# x402-markdown

Pay-per-call API: URL or PDF to clean Markdown (good with Chinese sites), optional English translation. Paid with [x402](https://x402.org) (USDC on Base).

```
POST /v1/markdown   {"url": "https://...", "translate_to": null | "en"}
→ {"title", "markdown", "source_url", "language", "source_language", "translated_to", "fetched_at", "truncated"}
```

| Endpoint | Price |
|---|---|
| `POST /v1/markdown` | $0.005 |
| `POST /v1/markdown` with `"translate_to": "en"` | $0.02 |
| `GET /`, `GET /health`, `GET /openapi.json`, `GET /docs` | free |

An unpaid call gets `402 Payment Required` with a `PAYMENT-REQUIRED` header (x402 v2). Any x402 client signs a USDC authorization and retries. Payment is only settled when the conversion succeeds (status < 400).

## How it works

- **HTML**: [trafilatura](https://trafilatura.readthedocs.io) extracts the main content as Markdown (headings, lists, tables, links; navigation/ads removed).
- **PDF**: PyMuPDF; headings from font sizes, bullet lists, ruled tables, CJK-aware line joining. No OCR.
- **Encodings**: BOM → HTTP charset → `<meta>` charset → detection. GB2312/GBK are decoded as GB18030 (superset), Big5 as Big5-HKSCS; valid UTF-8 wins over a stale `gb2312` meta.
- **Translation** (optional): any OpenAI-compatible `/chat/completions` endpoint (`LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`). Without a key, `translate_to: "en"` returns 501 *before* asking for payment.
- **SSRF protection**: http/https only, no credentials in URLs, ports 80/443/8080/8443, every DNS answer must be a public address, the connection is pinned to the vetted IP (TLS SNI/Host keep the hostname), redirects are followed manually and re-checked each hop. Blocks loopback, RFC1918, link-local/metadata (169.254.169.254), CGNAT, IPv6 ULA, IPv4-mapped/NAT64/6to4 forms and numeric-IP tricks (`2130706433`, `0x7f000001`).
- **Limits**: 10 MB input (counted after decompression), 200k chars output, 300 PDF pages, 30 s fetch deadline, 5 redirects, 16 KB request body.
- **x402**: official `x402` Python SDK FastAPI middleware, PayAI facilitator, `exact` scheme on Base (`eip155:8453`) or Base Sepolia (`eip155:84532`). The 402 carries Bazaar discovery metadata (input/output JSON schemas and examples) so x402 Bazaar / PayAI discovery can index the endpoint.

## Configuration

All settings are environment variables; see [.env.example](.env.example). Defaults: Base mainnet, PayAI facilitator, payTo `0xb03D38564da8ea152CC9F6DC91B4451EFf19404f`, translation off.

## Development

```bash
uv venv -p 3.12 .venv && uv pip install -p .venv/bin/python -r requirements-dev.txt
.venv/bin/python -m pytest -q

# run (contacts the PayAI facilitator at startup)
.venv/bin/uvicorn app.main:create_app --factory --port 8000
curl -i -X POST localhost:8000/v1/markdown -H 'content-type: application/json' -d '{"url":"https://example.com"}'
```

Local paid flow without a wallet (dev only):

```bash
.venv/bin/uvicorn scripts.mock_facilitator:app --port 8402 &
X402_FACILITATOR_URL=http://127.0.0.1:8402 .venv/bin/uvicorn app.main:create_app --factory --port 8000 &
.venv/bin/python scripts/mock_paid_call.py --api http://127.0.0.1:8000 --url https://www.gov.cn/
```

Real testnet payment (server running with `X402_NETWORK=base-sepolia`, throwaway key holding Base Sepolia USDC):

```bash
TEST_WALLET_PRIVATE_KEY=0x... .venv/bin/python scripts/pay_once.py --api http://localhost:8000 --url https://example.com
```

`pay_once.py` refuses to pay if the server is not on Base Sepolia.

## Deploy

See [DEPLOY.md](DEPLOY.md): Docker Compose + Caddy (automatic HTTPS), one command on a fresh Linux VPS.
