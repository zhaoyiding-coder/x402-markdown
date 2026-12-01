"""Request/response models and their JSON Schemas (shared by OpenAPI and x402 discovery)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class MarkdownRequest(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={"examples": [{"url": "https://www.example.com/article.html", "translate_to": None}]},
    )

    url: str = Field(
        ...,
        min_length=1,
        max_length=4096,
        description="Public http(s) URL of an HTML page or a PDF. Private/internal addresses are refused.",
    )
    translate_to: Literal["en"] | None = Field(
        None,
        description='Set to "en" to translate the Markdown into English (priced higher). null = no translation.',
    )


class MarkdownResponse(BaseModel):
    title: str | None = Field(None, description="Document title, if one could be determined.")
    markdown: str = Field(..., description="Clean Markdown of the main content (headings, lists, tables, links).")
    source_url: str = Field(..., description="Final URL after redirects.")
    language: str | None = Field(
        None, description="ISO 639-1 code of the returned Markdown (\"en\" after translation)."
    )
    source_language: str | None = Field(None, description="Detected language of the original document.")
    translated_to: str | None = Field(None, description='"en" when the Markdown was translated, else null.')
    fetched_at: str = Field(..., description="UTC ISO-8601 timestamp of the fetch.")
    truncated: bool = Field(
        ..., description="True if the input or output exceeded the size limits and the Markdown was cut."
    )


class ErrorResponse(BaseModel):
    error: str = Field(..., description="Machine-readable error code.")
    message: str = Field(..., description="Human-readable explanation.")


EXAMPLE_REQUEST = {"url": "https://www.example.com/article.html", "translate_to": None}
EXAMPLE_RESPONSE = {
    "title": "Example article",
    "markdown": "# Example article\n\nFirst paragraph with a [link](https://example.com).\n",
    "source_url": "https://www.example.com/article.html",
    "language": "en",
    "source_language": "en",
    "translated_to": None,
    "fetched_at": "2026-01-01T00:00:00Z",
    "truncated": False,
}

REQUEST_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "url": {
            "type": "string",
            "description": "Public http(s) URL of an HTML page or PDF.",
        },
        "translate_to": {
            "type": ["string", "null"],
            "enum": ["en", None],
            "description": 'Optional. "en" translates the result to English ($0.02 instead of $0.005).',
        },
    },
    "required": ["url"],
    "additionalProperties": False,
}

RESPONSE_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": ["string", "null"]},
        "markdown": {"type": "string"},
        "source_url": {"type": "string"},
        "language": {"type": ["string", "null"]},
        "source_language": {"type": ["string", "null"]},
        "translated_to": {"type": ["string", "null"]},
        "fetched_at": {"type": "string"},
        "truncated": {"type": "boolean"},
    },
    "required": ["markdown", "source_url", "fetched_at", "truncated"],
}
