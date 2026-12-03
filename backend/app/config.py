"""Application settings, loaded from environment variables (and an optional .env file)."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_JWT_SECRET = "dev-only-insecure-secret-change-me-0123456789"  # noqa: S105 - rejected in production


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "AgentForge AI"
    app_env: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"
    run_migrations_on_start: bool = False

    # Database
    database_url: str = "postgresql+psycopg://agentforge:agentforge@127.0.0.1:5452/agentforge"
    db_pool_size: int = 5
    db_max_overflow: int = 5

    # Auth
    jwt_secret_key: str = DEV_JWT_SECRET
    encryption_key: str | None = None  # separate key for stored credentials (recommended)
    access_token_minutes: int = 15
    refresh_token_days: int = 14
    password_reset_minutes: int = 30
    registration_enabled: bool = True
    cookie_secure: bool | None = None

    # URLs / CORS
    frontend_url: str = "http://localhost:5173"
    backend_url: str = "http://localhost:8000"
    cors_origins: str = ""
    frontend_dist: str | None = None
    render_external_url: str | None = None

    # Background execution
    embedded_worker: bool = True
    worker_poll_seconds: float = 1.0
    worker_threads: int = 2
    job_visibility_timeout_seconds: int = 300
    job_max_attempts: int = 3

    # Hard platform ceilings. Workspace and workflow settings can only be lower.
    max_steps_ceiling: int = 200
    max_duration_ceiling_seconds: int = 1800
    max_ai_requests_ceiling: int = 100
    max_tokens_per_execution_ceiling: int = 500_000
    max_agent_iterations_ceiling: int = 12
    max_node_retries: int = 3
    max_nodes_per_workflow: int = 60
    max_log_entries_per_execution: int = 2000
    max_output_chars: int = 50_000
    approval_default_hours: int = 24

    # Workspace defaults (editable by admins, capped by the ceilings above)
    default_monthly_token_limit: int = 2_000_000
    default_monthly_cost_limit_usd: float = 20.0
    default_daily_execution_limit: int = 200
    default_max_concurrent_executions: int = 3
    usage_warning_ratio: float = 0.8

    # AI providers
    platform_ai_keys_enabled: bool = False  # share env keys with every workspace
    openai_api_key: str | None = None
    anthropic_api_key: str | None = None
    gemini_api_key: str | None = None
    default_ai_provider: Literal["openai", "anthropic", "gemini", "simulated"] = "simulated"
    simulated_provider_enabled: bool = True
    provider_timeout_seconds: float = 60.0

    # HTTP tool (SSRF-protected)
    http_tool_timeout_seconds: float = 15.0
    http_tool_max_response_bytes: int = 1_000_000
    http_tool_max_redirects: int = 3
    http_tool_allowed_ports: str = "80,443"

    # Email (password reset)
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: str | None = None
    smtp_from: str | None = None
    smtp_starttls: bool = True

    rate_limit_enabled: bool = True

    @field_validator("database_url")
    @classmethod
    def _normalise_db_url(cls, value: str) -> str:
        for prefix in ("postgres://", "postgresql://"):
            if value.startswith(prefix):
                return "postgresql+psycopg://" + value[len(prefix) :]
        return value

    @model_validator(mode="after")
    def _render_defaults(self) -> Settings:
        if self.render_external_url:
            url = self.render_external_url.rstrip("/")
            if "frontend_url" not in self.model_fields_set:
                self.frontend_url = url
            if "backend_url" not in self.model_fields_set:
                self.backend_url = url
        return self

    @model_validator(mode="after")
    def _production_checks(self) -> Settings:
        if self.app_env == "production":
            if self.jwt_secret_key == DEV_JWT_SECRET or len(self.jwt_secret_key) < 32:
                raise ValueError("JWT_SECRET_KEY must be set to a random value of at least 32 characters")
        return self

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def secure_cookies(self) -> bool:
        if self.cookie_secure is not None:
            return self.cookie_secure
        return self.is_production or self.backend_url.startswith("https://")

    @property
    def allowed_origins(self) -> list[str]:
        origins = {self.frontend_url.rstrip("/")}
        origins.update(o.strip().rstrip("/") for o in self.cors_origins.split(",") if o.strip())
        return sorted(o for o in origins if o)

    @property
    def smtp_configured(self) -> bool:
        return bool(self.smtp_host and self.smtp_from)

    @property
    def allowed_ports(self) -> set[int]:
        return {int(p) for p in self.http_tool_allowed_ports.split(",") if p.strip().isdigit()}


@lru_cache
def get_settings() -> Settings:
    return Settings()
