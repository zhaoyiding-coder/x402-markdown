import json
from dataclasses import replace

import httpx
import pytest

from app.config import Settings
from app.fetcher import FetchError
from app.translate import Translator, split_chunks

S = replace(Settings(), llm_api_key="sk-test", llm_base_url="https://llm.example/v1", llm_model="test-model")


def test_split_chunks_respects_size():
    md = "\n\n".join(f"Paragraph {i} " + "x" * 900 for i in range(20))
    chunks = split_chunks(md, size=3000)
    assert all(len(c) <= 3000 for c in chunks)
    assert "\n\n".join(chunks) == md


async def test_translate_calls_openai_compatible_endpoint():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        payload = json.loads(request.content)
        text = payload["messages"][1]["content"]
        return httpx.Response(200, json={"choices": [{"message": {"content": "EN: " + text[:10]}}]})

    t = Translator(S, transport=httpx.MockTransport(handler))
    out, truncated = await t.translate("# 标题\n\n正文内容。", "en")
    assert out.startswith("EN: # 标题")
    assert truncated is False
    req = seen[0]
    assert str(req.url) == "https://llm.example/v1/chat/completions"
    assert req.headers["authorization"] == "Bearer sk-test"
    assert json.loads(req.content)["model"] == "test-model"


async def test_translate_backend_error_maps_to_502():
    t = Translator(S, transport=httpx.MockTransport(lambda r: httpx.Response(500)))
    with pytest.raises(FetchError) as exc:
        await t.translate("hello", "en")
    assert exc.value.status_code == 502
