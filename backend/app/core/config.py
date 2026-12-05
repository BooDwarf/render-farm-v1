from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(str(PROJECT_ROOT / ".env"), ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Application
    app_env: Literal["development", "staging", "production", "test"] = "development"
    app_debug: bool = False
    app_base_url: str = "http://localhost:8000"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    # Database (PostgreSQL 16 local / Neon Free; SQLite allowed for unit tests)
    database_url: str = (
        "postgresql+asyncpg://renderfarm:renderfarm@localhost:5432/renderfarm"
    )

    # Security & Internal Tokens
    secret_key: str = "dev-change-me-in-production-32-chars-minimum"
    internal_cleanup_token: str = "dev-cleanup-token-change-me"
    worker_callback_ttl_seconds: int = 7200

    # Storage
    storage_provider: Literal["local", "r2"] = "local"
    local_storage_dir: str = str(PROJECT_ROOT / "local_storage")
    presigned_url_expires_seconds: int = 3600
    r2_account_id: str = ""
    r2_access_key_id: str = ""
    r2_secret_access_key: str = ""
    r2_bucket_name: str = "render-farm-v1"
    r2_endpoint_url: str = ""

    # Render Provider & Blender
    render_provider: Literal["local", "modal"] = "local"
    blender_executable: str = Field(default="blender")
    blender_cycles_device: Literal["OPTIX", "CUDA", "CPU"] = "OPTIX"
    modal_app_name: str = "render-farm-cycles-worker"
    modal_function_name: str = "run_cycles_render"
    modal_blender_version: str = "5.3.0"
    modal_blender_executable: str = "/usr/local/bin/blender"
    modal_gpu_type: Literal["L4", "L40S"] = "L4"
    modal_function_timeout_seconds: int = 3600

    # Strict Timeouts (seconds)
    inspect_timeout_seconds: int = 30
    preview_timeout_seconds: int = 180

    # Payment Gateway
    payment_gateway: Literal["mock", "mercadopago"] = "mock"
    mercadopago_access_token: str = ""
    mercadopago_webhook_secret: str = ""

    # Pricing & Overdraft Cap
    provider_hourly_usd: float = 0.80
    usd_to_brl_rate: float = 5.80
    pricing_safety_margin: float = 1.20
    pricing_commercial_margin: float = 2.5862
    gpu_rate_per_second_brl: float | None = None
    min_price_brl: float = 4.90
    pricing_min_job_cents: int | None = None
    fixed_overhead_sec: float = 25.0
    budget_cap_multiplier: float = 1.35

    # Rate Limiting & Retention
    rate_limit_enabled: bool | None = None
    preview_rate_limit_max: int = 5
    preview_rate_limit_window_hours: int = 24
    job_expiration_hours: int = 24

    # Upload limits (1 GB max, .blend only)
    max_upload_size_bytes: int = 1_073_741_824

    @field_validator("database_url", mode="before")
    @classmethod
    def normalize_database_url(cls, value: str) -> str:
        """Normalize postgres:// or postgresql:// URLs (e.g. Neon) for asyncpg."""
        if not isinstance(value, str):
            return value
        url = value.strip()
        if url.startswith("postgres://"):
            url = "postgresql+asyncpg://" + url[len("postgres://") :]
        elif url.startswith("postgresql://"):
            url = "postgresql+asyncpg://" + url[len("postgresql://") :]

        if url.startswith("postgresql+asyncpg://"):
            parts = urlsplit(url)
            query_items = dict(parse_qsl(parts.query, keep_blank_values=True))
            # asyncpg expects `ssl=require` rather than libpq's `sslmode=require`
            if "sslmode" in query_items and "ssl" not in query_items:
                sslmode = query_items.pop("sslmode")
                if sslmode in {"require", "verify-ca", "verify-full"}:
                    query_items["ssl"] = "require"
            # channel_binding is not supported as a DSN param in asyncpg
            query_items.pop("channel_binding", None)
            url = urlunsplit(
                (
                    parts.scheme,
                    parts.netloc,
                    parts.path,
                    urlencode(query_items),
                    parts.fragment,
                )
            )
        return url

    @property
    def effective_min_job_cents(self) -> int:
        if self.pricing_min_job_cents is not None:
            return int(self.pricing_min_job_cents)
        return max(100, round(self.min_price_brl * 100))

    @property
    def is_rate_limit_active(self) -> bool:
        if self.rate_limit_enabled is not None:
            return self.rate_limit_enabled
        return self.app_env != "development"

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
