"""Model settings, read from environment variables (see .env.example)."""

from __future__ import annotations

import os
from dataclasses import dataclass


def _env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name)
    return value if value not in (None, "") else default


def _env_temperature(default: float) -> float | None:
    """LLM_TEMPERATURE: a number, or "default" to send none (some models accept only their own)."""
    value = (os.environ.get("LLM_TEMPERATURE") or "").strip().lower()
    if not value:
        return default
    return None if value in ("default", "none") else float(value)


@dataclass(frozen=True)
class Settings:
    # Any OpenAI-compatible chat-completions endpoint that supports tool calling.
    llm_base_url: str = "https://api.openai.com/v1"
    llm_api_key: str | None = None
    llm_model: str | None = None
    llm_timeout_s: float = 60.0
    llm_temperature: float | None = 0.0  # None sends no temperature, so the provider's default applies
    llm_max_tokens: int | None = None  # cap on output tokens, including any thinking; None sends no cap

    @property
    def llm_configured(self) -> bool:
        return bool(self.llm_model)

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            llm_base_url=(_env("LLM_BASE_URL") or cls.llm_base_url).rstrip("/"),
            llm_api_key=_env("LLM_API_KEY"),
            llm_model=_env("LLM_MODEL"),
            llm_timeout_s=float(_env("LLM_TIMEOUT_S") or cls.llm_timeout_s),
            llm_temperature=_env_temperature(cls.llm_temperature),
            llm_max_tokens=int(_env("LLM_MAX_TOKENS")) if _env("LLM_MAX_TOKENS") else None,
        )
