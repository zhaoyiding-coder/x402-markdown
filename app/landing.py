"""Free human-readable landing page served at GET /."""

from __future__ import annotations

from html import escape

from .config import Settings


def render_landing(settings: Settings, base_url: str) -> str:
    b = escape(base_url)
    net = "Base mainnet" if settings.network == "eip155:8453" else "Base Sepolia (testnet)"
    translation = (
        "available" if settings.translation_enabled else "not configured on this server (returns 501)"
    )
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>x402 Markdown</title>
<meta name="description" content="Pay-per-call API: URL or PDF to clean Markdown, paid with x402 (USDC on Base).">
<style>
  :root {{ --bg:#fff; --fg:#1d1d1f; --muted:#5f6368; --code:#f4f4f5; --accent:#0052ff; }}
  @media (prefers-color-scheme: dark) {{
    :root {{ --bg:#111214; --fg:#e8e8ea; --muted:#a0a3a8; --code:#1d1f23; --accent:#6b9bff; }}
  }}
  body {{ background:var(--bg); color:var(--fg); font:16px/1.6 system-ui,-apple-system,"Segoe UI",sans-serif;
         max-width:760px; margin:0 auto; padding:32px 16px; }}
  h1 {{ font-size:1.8rem; margin-bottom:0.2rem; }}
  .sub {{ color:var(--muted); margin-top:0; }}
  pre, code {{ background:var(--code); border-radius:6px; font:14px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace; }}
  pre {{ padding:12px 14px; overflow-x:auto; }}
  code {{ padding:1px 4px; }}
  pre code {{ padding:0; }}
  table {{ border-collapse:collapse; width:100%; }}
  td, th {{ text-align:left; padding:6px 8px; border-bottom:1px solid var(--code); vertical-align:top; }}
  a {{ color:var(--accent); }}
</style>
</head>
<body>
<h1>x402 Markdown</h1>
<p class="sub">URL or PDF &rarr; clean Markdown. Pay per call with <a href="https://x402.org">x402</a>: USDC on {net}, no account, no API key.</p>

<h2>Pricing</h2>
<table>
<tr><th>Call</th><th>Price</th></tr>
<tr><td><code>POST /v1/markdown</code></td><td>{escape(settings.price_plain)} USDC</td></tr>
<tr><td><code>POST /v1/markdown</code> with <code>"translate_to": "en"</code></td><td>{escape(settings.price_translate)} USDC (translation {translation})</td></tr>
<tr><td><code>GET /health</code>, <code>GET /</code>, <code>GET /openapi.json</code></td><td>free</td></tr>
</table>
<p>You are only charged when the conversion succeeds.</p>

<h2>What you get</h2>
<ul>
<li>Main content only: navigation, ads and boilerplate removed (trafilatura). Headings, lists, tables and links kept.</li>
<li>PDFs converted with PyMuPDF (headings by font size, tables, lists).</li>
<li>Good with Chinese sites: GBK / GB18030 / Big5 encodings detected automatically.</li>
<li>Optional English translation of the Markdown.</li>
<li>Limits: {settings.max_input_bytes // (1024 * 1024)} MB input, {settings.max_output_chars:,} characters of output, {settings.max_pdf_pages} PDF pages. Only public http(s) URLs.</li>
</ul>

<h2>Request</h2>
<pre><code>POST {b}/v1/markdown
Content-Type: application/json

{{"url": "https://example.com/article.html", "translate_to": null}}</code></pre>

<h2>Response</h2>
<pre><code>{{
  "title": "Example article",
  "markdown": "# Example article\\n\\n...",
  "source_url": "https://example.com/article.html",
  "language": "en",
  "source_language": "en",
  "translated_to": null,
  "fetched_at": "2026-01-01T00:00:00Z",
  "truncated": false
}}</code></pre>

<h2>Paying</h2>
<p>An unpaid call returns <code>402 Payment Required</code> with a <code>PAYMENT-REQUIRED</code> header
(base64 JSON: scheme <code>exact</code>, network <code>{escape(settings.network)}</code>,
payTo <code>{escape(settings.pay_to)}</code>). Any x402 client (Python <code>x402</code>, <code>@x402/fetch</code>,
<code>@x402/axios</code>, ...) signs the USDC authorization and retries automatically.</p>
<pre><code>pip install "x402[httpx,evm]"
# see scripts/pay_once.py in the repository for a complete example</code></pre>

<p>Machine-readable spec: <a href="{b}/openapi.json">{b}/openapi.json</a> &middot; <a href="{b}/docs">interactive docs</a> &middot; <a href="{b}/health">health</a></p>
</body>
</html>
"""
