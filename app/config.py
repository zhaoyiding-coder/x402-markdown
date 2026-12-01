"""Runtime configuration, read from environment variables.

Every setting has a safe default so the service starts with no .env at all
(Base mainnet, PayAI facilitator, translation disabled).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

DEFAULT_PAY_TO = "0xb03D38564da8ea152CC9F6DC91B4451EFf19404f"
DEFAULT_FACILITATOR_URL = "https://facilitator.payai.network"

# Friendly aliases -> CAIP-2 network ids used by x402 v2.
NETWORK_ALIASES = {
    "base": "eip155:8453",
    "base-mainnet": "eip155:8453",
    "base-sepolia": "eip155:84532",
}
SUPPORTED_NETWORKS = {"eip155:8453", "eip155:84532"}


def _env(name: str, default: str) -> str:
    value = os.environ.get(name)
    return value.strip() if value and value.strip() else default


def _env_int(name: str, default: int) -> int:
    return int(_env(name, str(default)))


def _env_float(name: str, default: float) -> float:
    return float(_env(name, str(default)))


def normalize_network(value: str) -> str:
    net = NETWORK_ALIASES.get(value.strip().lower(), value.strip())
    if net not in SUPPORTED_NETWORKS:
        raise ValueError(
            f"Unsupported X402_NETWORK {value!r}; use one of: base, base-sepolia, "
            + ", ".join(sorted(SUPPORTED_NETWORKS))
        )
    return net


@dataclass(frozen=True)
class Settings:
    # --- x402 / payments ---
    facilitator_url: str = DEFAULT_FACILITATOR_URL
    pay_to: str = DEFAULT_PAY_TO
    network: str = "eip155:8453"
    price_plain: str = "$0.005"
    price_translate: str = "$0.02"
    # Public base URL (e.g. https://md.example.com); used as the x402 "resource"
    # so discovery indexes the public URL rather than the internal one.
    public_url: str = ""

    # --- fetching limits ---
    max_input_bytes: int = 10 * 1024 * 1024
    max_output_chars: int = 200_000
    max_pdf_pages: int = 300
    fetch_timeout_s: float = 30.0
    max_redirects: int = 5
    allowed_ports: frozenset[int] = field(default_factory=lambda: frozenset({80, 443, 8080, 8443}))
    user_agent: str = "x402-markdown/1.0 (+https://github.com/zhaoyiding-coder/x402-markdown)"

    # --- translation (OpenAI-compatible) ---
    llm_base_url: str = "https://api.openai.com/v1"
    llm_api_key: str = ""
    llm_model: str = "gpt-4o-mini"
    llm_timeout_s: float = 120.0
    max_translate_chars: int = 60_000

    @property
    def translation_enabled(self) -> bool:
        return bool(self.llm_api_key)

    @property
    def is_testnet(self) -> bool:
        return self.network == "eip155:84532"

    @classmethod
    def from_env(cls) -> Settings:
        ports = _env("ALLOWED_PORTS", "80,443,8080,8443")
        return cls(
            facilitator_url=_env("X402_FACILITATOR_URL", DEFAULT_FACILITATOR_URL).rstrip("/"),
            pay_to=_env("X402_PAY_TO", DEFAULT_PAY_TO),
            network=normalize_network(_env("X402_NETWORK", "eip155:8453")),
            price_plain=_env("PRICE_PLAIN", "$0.005"),
            price_translate=_env("PRICE_TRANSLATE", "$0.02"),
            public_url=_env("PUBLIC_URL", "").rstrip("/"),
            max_input_bytes=_env_int("MAX_INPUT_BYTES", 10 * 1024 * 1024),
            max_output_chars=_env_int("MAX_OUTPUT_CHARS", 200_000),
            max_pdf_pages=_env_int("MAX_PDF_PAGES", 300),
            fetch_timeout_s=_env_float("FETCH_TIMEOUT_S", 30.0),
            max_redirects=_env_int("MAX_REDIRECTS", 5),
            allowed_ports=frozenset(int(p) for p in ports.split(",") if p.strip()),
            llm_base_url=_env("LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/"),
            llm_api_key=_env("LLM_API_KEY", ""),
            llm_model=_env("LLM_MODEL", "gpt-4o-mini"),
            llm_timeout_s=_env_float("LLM_TIMEOUT_S", 120.0),
            max_translate_chars=_env_int("MAX_TRANSLATE_CHARS", 60_000),
        )
