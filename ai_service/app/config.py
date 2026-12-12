
"""Configuration settings for the VoteBot AI Service."""

from __future__ import annotations

import secrets
from functools import lru_cache
from pathlib import Path
from typing import List

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

AI_SERVICE_DIR = Path(__file__).resolve().parent.parent
SESSION_SECRET_FILE = AI_SERVICE_DIR / ".session_secret"
ENV_FILE = AI_SERVICE_DIR / ".env"


def _load_or_create_runtime_secret() -> str:
    """Return a stable server-only HMAC secret across local dev restarts."""
    if SESSION_SECRET_FILE.exists():
        stored = SESSION_SECRET_FILE.read_text(encoding="utf-8").strip()
        if len(stored) >= 32:
            return stored

    generated = secrets.token_hex(32)
    try:
        SESSION_SECRET_FILE.write_text(generated, encoding="utf-8")
    except OSError:
        pass

    return generated


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(ENV_FILE),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Google Gemini Configuration
    gemini_api_key: str = Field(default="", alias="GEMINI_API_KEY")
    gemini_model: str = Field(
    default="gemini-3.5-flash-lite",
    alias="GEMINI_MODEL",
)
    gemini_embedding_model: str = Field(
        default="gemini-embedding-001",
        alias="GEMINI_EMBEDDING_MODEL",
    )

    llm_temperature: float = Field(default=0.2, alias="LLM_TEMPERATURE")
    llm_timeout_seconds: int = Field(default=30, alias="LLM_TIMEOUT_SECONDS")
    llm_max_tokens: int = Field(default=700, alias="LLM_MAX_TOKENS")

    # Security & Sessions
    ai_session_secret: str = Field(default="", alias="AI_SESSION_SECRET")
    session_ttl_minutes: int = Field(default=480, alias="SESSION_TTL_MINUTES")

    # Rate Limiting
    rate_limit_requests: int = Field(default=30, alias="RATE_LIMIT_REQUESTS")
    rate_limit_window_seconds: int = Field(
        default=60, alias="RATE_LIMIT_WINDOW_SECONDS"
    )

    # Server
    ai_service_host: str = Field(default="127.0.0.1", alias="AI_SERVICE_HOST")
    ai_service_port: int = Field(default=8000, alias="AI_SERVICE_PORT")
    cors_origins: str = Field(
        default="http://localhost:3000,http://127.0.0.1:3000",
        alias="CORS_ORIGINS",
    )

    @property
    def effective_session_secret(self) -> str:
        if self.ai_session_secret and len(self.ai_session_secret.strip()) >= 16:
            return self.ai_session_secret.strip()
        return _load_or_create_runtime_secret()

    @property
    def cors_origin_list(self) -> List[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def is_llm_configured(self) -> bool:
        key = (self.gemini_api_key or "").strip()
        return bool(key) and key != "your_gemini_api_key_here"


@lru_cache
def get_settings() -> Settings:
    return Settings()
