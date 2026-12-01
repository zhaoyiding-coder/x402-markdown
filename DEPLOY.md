# Deploying x402-markdown

Target: a fresh Linux VPS (Ubuntu 22.04/24.04 or Debian 12, 1 vCPU / 1 GB RAM is enough), Docker Compose, Caddy for automatic HTTPS.

## 0. Before you start

- A domain (or subdomain) you control, e.g. `md.example.com`.
- The VPS public IP.
- Optional: an OpenAI-compatible API key if you want `translate_to: "en"`.
- No wallet key is needed on the server: it only *receives* USDC at `X402_PAY_TO`. The facilitator (PayAI) submits the transaction and pays gas.

## 1. DNS

Create an `A` record (and `AAAA` if the VPS has IPv6) for your domain pointing at the VPS. Check it resolves before continuing:

```bash
dig +short md.example.com
```

## 2. Install Docker (on the VPS, as root or with sudo)

```bash
curl -fsSL https://get.docker.com | sh
sudo usermod -aG docker "$USER" && newgrp docker
docker compose version   # must print v2.x
```

Open the firewall for HTTP/HTTPS if one is active:

```bash
sudo ufw allow 22/tcp && sudo ufw allow 80/tcp && sudo ufw allow 443/tcp && sudo ufw allow 443/udp
sudo ufw --force enable
```

## 3. Get the code

The repository is private, so use a deploy key or a fine-grained read-only token.

```bash
# Option A: deploy key (add ~/.ssh/id_ed25519.pub as a read-only deploy key on GitHub)
ssh-keygen -t ed25519 -N "" -f ~/.ssh/id_ed25519
cat ~/.ssh/id_ed25519.pub
git clone git@github.com:zhaoyiding-coder/x402-markdown.git

# Option B: token (read-only "Contents" permission on this repo)
git clone https://<TOKEN>@github.com/zhaoyiding-coder/x402-markdown.git

cd x402-markdown
```

## 4. Configure

```bash
cp .env.example .env
nano .env
```

Set at least:

```ini
DOMAIN=md.example.com
```

Recommended first run on **testnet**: `X402_NETWORK=base-sepolia`. Switch to `X402_NETWORK=base` once the testnet payment in step 6 works.

Translation (optional):

```ini
LLM_BASE_URL=https://api.openai.com/v1   # any OpenAI-compatible endpoint
LLM_API_KEY=sk-...
LLM_MODEL=gpt-4o-mini
```

`.env` is git-ignored; keep it that way.

## 5. Start (the one command)

```bash
docker compose up -d --build
```

Caddy requests the TLS certificate on first start (takes a few seconds; needs ports 80 and 443 reachable from the internet).

## 6. Verify

```bash
docker compose ps                                   # app should be "healthy"
curl -s https://md.example.com/health               # {"status":"ok",...}
curl -s -o /dev/null -w '%{http_code}\n' https://md.example.com/        # 200
curl -s https://md.example.com/openapi.json | head -c 300

# Unpaid call -> 402 with a PAYMENT-REQUIRED header
curl -si -X POST https://md.example.com/v1/markdown \
  -H 'content-type: application/json' -d '{"url":"https://example.com"}' | head -5

# Decode the challenge: check network, amount (5000 = $0.005), payTo, resource URL
curl -s -D - -o /dev/null -X POST https://md.example.com/v1/markdown \
  -H 'content-type: application/json' -d '{"url":"https://example.com"}' \
  | grep -i '^payment-required:' | cut -d' ' -f2 | tr -d '\r' | base64 -d | python3 -m json.tool
```

End-to-end testnet payment (from your workstation, not the server; server must be on `base-sepolia`). Use a throwaway key that holds a little Base Sepolia USDC from https://faucet.circle.com (no ETH needed):

```bash
pip install -r requirements.txt
TEST_WALLET_PRIVATE_KEY=0x... python scripts/pay_once.py --api https://md.example.com --url https://example.com
```

You should see `HTTP 200`, a `PAYMENT-RESPONSE` with a transaction hash, and the Markdown. Then switch to mainnet:

```bash
sed -i 's/^X402_NETWORK=.*/X402_NETWORK=base/' .env
docker compose up -d
curl -s https://md.example.com/health   # "network":"eip155:8453"
```

## 7. Operations

```bash
docker compose logs -f app          # application logs
docker compose logs -f caddy        # TLS / access logs
docker compose restart app          # after editing .env (or: docker compose up -d)

# Update to the latest main
git pull && docker compose up -d --build

# Roll back
git log --oneline -5 && git checkout <good-commit> && docker compose up -d --build

# Stop everything (certificates are kept in the caddy_data volume)
docker compose down
```

If PyPI is slow from the server (e.g. in mainland China), set a mirror for the build in `.env`: `PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple`.

## 8. Discovery / listing

- The 402 challenge includes the x402 **Bazaar** discovery extension (description, input/output JSON schema, examples) and `resource` = `https://$DOMAIN/v1/markdown`. Facilitators that support Bazaar (PayAI included) catalogue a resource after it is paid through them, so make one real paid call after going live.
- `https://$DOMAIN/openapi.json` is a complete OpenAPI 3.1 document (with an `x-x402` block for pricing) for agent directories; `https://$DOMAIN/` is the human-readable page.

## Troubleshooting

| Symptom | Fix |
|---|---|
| Caddy logs `challenge failed` / no certificate | DNS not pointing at the VPS yet, or ports 80/443 blocked. Fix, then `docker compose restart caddy`. |
| `app` restarts with `Facilitator does not support ...` | `X402_NETWORK` must be `base` or `base-sepolia`; check `X402_FACILITATOR_URL`. |
| 502 `{"error": ...}` on paid calls mentioning the facilitator | PayAI unreachable; check `curl https://facilitator.payai.network/supported` from the VPS. |
| 402 `resource.url` shows `http://` | `PUBLIC_URL` is set by compose from `DOMAIN`; make sure you started with `docker compose`, not `docker run`. |
| `translate_to: "en"` returns 501 | Set `LLM_API_KEY` in `.env` and `docker compose up -d`. |
