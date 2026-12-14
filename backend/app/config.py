"""Application configuration loaded from environment variables.

All secrets come from the environment. Nothing sensitive has a usable default:
in production the application refuses to start with the development JWT secret.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Development placeholder only; rejected at startup when ENVIRONMENT=production.
_DEV_JWT_SECRET = "dev-only-insecure-secret-change-me-0123456789"  # noqa: S105


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    environment: Literal["development", "test", "production"] = "development"
    app_name: str = "AI Business Automation Platform"
    log_level: str = "INFO"

    # Database
    database_url: str = "postgresql+psycopg://app:app@localhost:5432/docautomation"
    db_pool_size: int = 5
    db_echo: bool = False

    # Auth
    jwt_secret: SecretStr = SecretStr(_DEV_JWT_SECRET)
    jwt_algorithm: Literal["HS256"] = "HS256"
    access_token_minutes: int = Field(default=60, ge=5, le=24 * 60)
    login_max_attempts: int = 5
    login_window_seconds: int = 300

    # CORS (comma separated origins)
    cors_origins: str = "http://localhost:5173"

    # Uploads / storage
    storage_dir: Path = Path("./data/uploads")
    max_upload_bytes: int = Field(default=10 * 1024 * 1024, ge=1024)
    max_pdf_pages: int = Field(default=50, ge=1)
    # PDF parsing runs in a separate process: wall-clock limit everywhere, memory/CPU limits on POSIX.
    pdf_parse_timeout_seconds: float = Field(default=30.0, gt=0, le=600)
    pdf_parse_memory_mb: int = Field(default=512, ge=64)
    max_concurrent_pdf_inspections: int = Field(default=4, ge=1, le=64)
    max_llm_text_chars: int = Field(default=60_000, ge=1000)
    uploads_per_minute: int = 20
    scanned_chars_per_page_threshold: int = 40

    # Processing
    processing_mode: Literal["worker", "inline"] = "worker"
    job_max_attempts: int = 3
    job_stale_after_seconds: int = 600
    worker_poll_seconds: float = 2.0
    auto_approve_clean_documents: bool = False
    # Separation of duties: by default the uploader of a document cannot approve it.
    allow_self_approval: bool = False

    # Claude / Anthropic
    anthropic_api_key: SecretStr | None = None
    llm_mode: Literal["anthropic", "mock"] = "mock"
    llm_model: str = "claude-opus-5-5"
    llm_effort: Literal["low", "medium", "high"] = "medium"
    llm_max_tokens: int = 8000
    llm_timeout_seconds: float = 120.0
    llm_max_retries: int = 2
    llm_enable_refusal_fallback: bool = True
    llm_allow_pdf_vision: bool = True
    llm_vision_max_bytes: int = 8 * 1024 * 1024

    # Business rules
    confidence_threshold: float = Field(default=0.75, ge=0, le=1)
    classification_confidence_threshold: float = Field(default=0.7, ge=0, le=1)
    high_amount_threshold: float = 50_000.0
    amount_tolerance: float = 0.01

    @field_validator("log_level")
    @classmethod
    def _upper(cls, v: str) -> str:
        return v.upper()

    @model_validator(mode="after")
    def _job_timing(self) -> Settings:
        # A job may legitimately run this long (2 parser runs + every LLM attempt); it must not be
        # declared stale and re-queued while still working, or results are discarded and paid twice.
        # (+60 s per SDK retry for rate-limit back-off, +60 s margin)
        worst_case = (2 * self.pdf_parse_timeout_seconds + (self.llm_max_retries + 1) * self.llm_timeout_seconds
                      + 60 * self.llm_max_retries + 60)
        if self.job_stale_after_seconds < worst_case:
            raise ValueError(f"JOB_STALE_AFTER_SECONDS must be at least {int(worst_case)} with the current "
                             "PDF and LLM timeouts")
        return self

    @model_validator(mode="after")
    def _production_safety(self) -> Settings:
        if self.environment == "production":
            secret = self.jwt_secret.get_secret_value()
            if secret == _DEV_JWT_SECRET or len(secret) < 32 or _is_placeholder(secret):
                raise ValueError("JWT_SECRET must be set to a random value of at least 32 characters in production")
            if _is_placeholder(self.database_url):
                raise ValueError("DATABASE_URL still contains a placeholder password")
            if self.llm_mode == "anthropic" and not self.anthropic_api_key:
                raise ValueError("ANTHROPIC_API_KEY is required when LLM_MODE=anthropic")
            if self.anthropic_api_key and _is_placeholder(self.anthropic_api_key.get_secret_value()):
                raise ValueError("ANTHROPIC_API_KEY still contains a placeholder value")
        return self

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


def _is_placeholder(value: str) -> bool:
    """Values copied unchanged from .env.example must never run in production."""
    v = value.lower().replace("_", "-")
    return any(p in v for p in ("change-me", "changeme", "replace-me", "example-secret"))


@lru_cache
def get_settings() -> Settings:
    return Settings()
