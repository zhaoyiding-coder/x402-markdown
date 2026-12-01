"""Markdown -> English translation via any OpenAI-compatible chat endpoint."""

from __future__ import annotations

import asyncio

import httpx

from .config import Settings
from .fetcher import FetchError

SYSTEM_PROMPT = (
    "You are a professional translator. Translate the user's Markdown document into fluent, "
    "natural English. Preserve the Markdown structure exactly: headings, lists, tables, "
    "emphasis, code blocks and link URLs must stay intact; translate only human-readable text "
    "(including link text and table cells). Do not add commentary, notes or a preamble, and do "
    "not wrap the output in a code fence. If a passage is already English, keep it unchanged."
)

CHUNK_CHARS = 6000
MAX_CONCURRENCY = 4


def split_chunks(md: str, size: int = CHUNK_CHARS) -> list[str]:
    """Split on paragraph boundaries into chunks of at most ~size chars."""
    chunks: list[str] = []
    current = ""
    for para in md.split("\n\n"):
        while len(para) > size:  # a single huge paragraph: hard split
            if current:
                chunks.append(current)
                current = ""
            chunks.append(para[:size])
            para = para[size:]
        if current and len(current) + 2 + len(para) > size:
            chunks.append(current)
            current = para
        else:
            current = f"{current}\n\n{para}" if current else para
    if current:
        chunks.append(current)
    return chunks


class Translator:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self.settings = settings
        self._transport = transport

    async def _translate_chunk(self, client: httpx.AsyncClient, chunk: str, target: str) -> str:
        s = self.settings
        payload = {
            "model": s.llm_model,
            "temperature": 0.2,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": chunk},
            ],
        }
        try:
            resp = await client.post(
                f"{s.llm_base_url}/chat/completions",
                json=payload,
                headers={"Authorization": f"Bearer {s.llm_api_key}"},
            )
        except httpx.HTTPError as exc:
            raise FetchError(502, "translation_failed", f"Translation backend unreachable: {type(exc).__name__}") from None
        if resp.status_code != 200:
            raise FetchError(502, "translation_failed", f"Translation backend returned HTTP {resp.status_code}")
        try:
            content = resp.json()["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError):
            raise FetchError(502, "translation_failed", "Translation backend returned an unexpected response") from None
        content = (content or "").strip()
        if content.startswith("```") and content.endswith("```"):
            content = content.split("\n", 1)[1].rsplit("```", 1)[0].strip() if "\n" in content else content
        return content

    async def translate(self, md: str, target: str = "en") -> tuple[str, bool]:
        """Return (translated_markdown, truncated_input)."""
        s = self.settings
        truncated = False
        if len(md) > s.max_translate_chars:
            cut = md.rfind("\n\n", 0, s.max_translate_chars)
            md = md[: cut if cut > 0 else s.max_translate_chars]
            truncated = True
        chunks = split_chunks(md)
        sem = asyncio.Semaphore(MAX_CONCURRENCY)
        async with httpx.AsyncClient(transport=self._transport, timeout=s.llm_timeout_s) as client:

            async def run(chunk: str) -> str:
                async with sem:
                    return await self._translate_chunk(client, chunk, target)

            try:
                async with asyncio.timeout(s.llm_timeout_s):
                    results = await asyncio.gather(*(run(c) for c in chunks))
            except TimeoutError:
                raise FetchError(504, "translation_timeout", "Translation timed out") from None
        return "\n\n".join(results).strip() + "\n", truncated
