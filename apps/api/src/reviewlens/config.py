from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "ReviewLens"
    app_env: Literal["local", "test", "development", "staging", "production"] = "local"
    demo_mode: bool = True
    app_session_secret: str = ""
    preview_signing_key: str = ""
    database_url: str = "postgresql+psycopg://localhost:5432/reviewlens"
    redis_url: str = "redis://127.0.0.1:6379/0"
    broker_mode: Literal["postgres", "celery"] = "postgres"
    embedded_worker: bool = False
    session_ttl_minutes: int = 60
    cookie_secure: bool = False
    allowed_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:3000", "http://127.0.0.1:3000"]
    )
    artifact_dir: str = "var/artifacts"
    scanner_scratch_dir: str = "var/scanner-scratch"
    scanner_timeout_seconds: int = 60
    scanner_max_output_bytes: int = 1_000_000
    scanner_concurrency: int = 4
    scanner_service_url: str = ""
    scanner_service_token: str = ""
    github_enabled: bool = False
    github_auth_mode: Literal["app", "pat"] = "app"
    github_pat: str = ""
    github_app_id: str = ""
    github_private_key_path: str = ""
    github_webhook_secret: str = ""
    github_api_version: str = "2022-11-28"
    github_api_base_url: str = "https://api.github.com"
    github_allowed_repositories: Annotated[list[str], NoDecode] = Field(default_factory=list)
    publishing_enabled: bool = False
    llm_provider: Literal["fake", "ollama"] = "fake"
    llm_prompt_version: Literal["v1", "v2"] = "v1"
    llm_prompt_canary_version: Literal["", "v1", "v2"] = ""
    llm_prompt_canary_percent: int = Field(default=0, ge=0, le=100)
    ml_advisory_enabled: bool = True
    ml_model_path: str = "model-artifacts/active.json"
    ml_registry_path: str = "model-artifacts/registry.json"
    mlflow_tracking_uri: str = ""
    aiops_webhook_token: str = ""
    aiops_workspace_slug: str = "demo"
    aiops_prometheus_url: str = ""
    aiops_elasticsearch_url: str = ""
    aiops_jaeger_url: str = ""
    aiops_pulseapi_base_url: str = ""
    aiops_pulseapi_token: str = ""
    aiops_window_max_minutes: int = 120
    aiops_query_timeout_seconds: int = 5
    aiops_llm_timeout_seconds: int = 10
    aiops_ai_enabled: bool = True
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen3:4b"
    ollama_timeout_seconds: int = 60
    llm_max_input_tokens: int = 12_000
    llm_max_output_tokens: int = 2_000
    llm_max_candidates_per_agent: int = 20
    llm_max_agents_per_batch: int = 4
    llm_max_batches_per_run: int = 10
    llm_concurrency: int = 1
    mcp_read_token: str = ""
    review_retention_days: int = 30
    max_changed_files: int = 100
    max_diff_bytes: int = 5 * 1024 * 1024
    max_snapshot_bytes: int = 25 * 1024 * 1024
    max_file_bytes: int = 1024 * 1024
    max_webhook_bytes: int = 1024 * 1024
    max_json_bytes: int = 6 * 1024 * 1024
    run_deadline_seconds: int = 600
    job_max_attempts: int = 3
    max_active_runs_per_workspace: int = 10
    job_lease_seconds: int = 120
    outbox_max_attempts: int = 5
    preview_ttl_seconds: int = 600
    login_rate_limit_per_minute: int = 5
    webhook_rate_limit_per_minute: int = 240
    review_rate_limit_per_minute: int = 30
    publish_rate_limit_per_minute: int = 10
    read_token_rate_limit_per_minute: int = 240
    otel_exporter_otlp_endpoint: str = ""
    otel_service_name: str = "reviewlens-api"
    metrics_token: str = ""
    worker_metrics_port: int = 9100
    log_level: str = "INFO"
    log_file_path: str = ""
    demo_admin_email: str = "demo@reviewlens.local"
    demo_admin_password: str = ""
    demo_workspace_name: str = "ReviewLens Demo"

    @field_validator("github_allowed_repositories", mode="before")
    @classmethod
    def parse_repository_allowlist(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            raw = value.strip()
            if not raw:
                return []
            if raw.startswith("["):
                import json

                try:
                    parsed = json.loads(raw)
                except json.JSONDecodeError as exc:
                    raise ValueError("GITHUB_ALLOWED_REPOSITORIES must be valid JSON or comma-separated") from exc
                if not isinstance(parsed, list):
                    raise ValueError("GITHUB_ALLOWED_REPOSITORIES must be a list")
                value = parsed
            else:
                value = list(raw.replace(";", ",").split(","))
        if not isinstance(value, (list, tuple)):
            raise ValueError("GITHUB_ALLOWED_REPOSITORIES must be a list or comma-separated string")
        normalized: list[str] = []
        for item in value:
            slug = str(item).strip().lower()
            if not slug:
                continue
            if "/" not in slug or slug.count("/") != 1 or slug.startswith("/") or slug.endswith("/"):
                raise ValueError("GITHUB_ALLOWED_REPOSITORIES entries must use owner/name")
            if slug not in normalized:
                normalized.append(slug)
        return normalized

    @property
    def github_mode(self) -> str:
        if self.demo_mode:
            return "demo"
        if self.github_enabled:
            return "github_publish" if self.publishing_enabled else "github_read_only"
        return "local"

    @property
    def github_allowlist(self) -> set[str]:
        return set(self.github_allowed_repositories)

    @model_validator(mode="after")
    def validate_safety(self) -> Settings:
        if self.publishing_enabled and not self.github_enabled:
            raise ValueError("PUBLISHING_ENABLED requires GITHUB_ENABLED")
        if self.demo_mode and self.app_env not in {"local", "test", "development"}:
            raise ValueError("DEMO_MODE must be disabled outside local/development environments")
        if self.demo_mode and self.github_enabled:
            raise ValueError("DEMO_MODE and GITHUB_ENABLED cannot both be enabled")
        if self.app_env in {"staging", "production"}:
            for name in ("app_session_secret", "database_url"):
                value = getattr(self, name)
                if not value or "CHANGE_ME" in value:
                    raise ValueError(f"{name.upper()} must be set to a strong value")
            if self.app_session_secret and len(self.app_session_secret) < 24:
                raise ValueError("APP_SESSION_SECRET must be at least 24 characters")
        if "CHANGE_ME" in self.database_url and self.app_env not in {"local", "test", "development"}:
            raise ValueError("DATABASE_URL contains CHANGE_ME")
        if not self.preview_signing_key:
            self.preview_signing_key = self.app_session_secret
        return self

    @property
    def session_secret(self) -> str:
        if self.app_session_secret:
            return self.app_session_secret
        if self.app_env in {"local", "test", "development"}:
            return "local-dev-session-secret-change-for-real-deployments"
        raise ValueError("APP_SESSION_SECRET is required")

    @property
    def artifact_path(self) -> Path:
        return Path(self.artifact_dir)

    @property
    def scratch_path(self) -> Path:
        return Path(self.scanner_scratch_dir)


@lru_cache
def get_settings() -> Settings:
    return Settings()
