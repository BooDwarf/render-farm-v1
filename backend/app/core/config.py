from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[3]

_DEFAULT_SECRET_KEY = "dev-change-me-in-production-32-chars-minimum"
_DEFAULT_CLEANUP_TOKEN = "dev-cleanup-token-change-me"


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
    frontend_base_url: str = "http://localhost:5173"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    # Database (PostgreSQL 16 local / Neon Free; SQLite allowed for unit tests)
    database_url: str = (
        "postgresql+asyncpg://renderfarm:renderfarm@localhost:5432/renderfarm"
    )

    # Security & Internal Tokens
    secret_key: str = _DEFAULT_SECRET_KEY
    internal_cleanup_token: str = _DEFAULT_CLEANUP_TOKEN
    admin_emails: str = ""
    worker_callback_ttl_seconds: int = 7200

    # Proxy & Abuse Protection
    trust_proxy_headers: bool = False
    trusted_proxy_ips: str = ""
    turnstile_secret_key: str = ""
    # Comma-separated keys (minimum 24 characters) accepted from the Blender add-on.
    # These only bypass Turnstile; normal per-IP job creation limits still apply.
    addon_api_keys: str = ""

    # Storage
    storage_provider: Literal["local", "r2"] = "local"
    local_storage_dir: str = str(PROJECT_ROOT / "local_storage")
    presigned_url_expires_seconds: int = 3600
    r2_account_id: str = ""
    r2_access_key_id: str = ""
    r2_secret_access_key: str = ""
    r2_bucket_name: str = "render-farm-v1"
    r2_endpoint_url: str = ""

    # Render Provider & Blender (extensible via provider registry: local, modal, http, ...)
    render_provider: str = "local"
    inspection_provider: str = "local"
    blender_executable: str = Field(default="blender")
    blender_cycles_device: Literal["OPTIX", "CUDA", "CPU"] = "OPTIX"
    render_strict_gpu: bool | None = None

    # Modal.com Provider Settings
    modal_app_name: str = "render-farm-cycles-worker"
    modal_function_name: str = "run_cycles_render"
    modal_inspect_function_name: str = "run_cycles_inspect"
    modal_blender_version: str = "5.3.0"
    modal_blender_executable: str = "/usr/local/bin/blender"
    modal_blender_sha256: str = ""
    modal_gpu_type: Literal["L4", "L40S"] = "L4"
    modal_function_timeout_seconds: int = 3600
    modal_gpu_hourly_usd_l4: float = 0.80
    modal_gpu_hourly_usd_l40s: float = 1.95

    # Vendor-Neutral HTTP Worker Provider Settings (Docker worker on any GPU host)
    http_worker_url: str = ""
    http_worker_token: str = ""
    http_worker_gpu_type: str = "L4"
    http_worker_hourly_usd: float = 0.80
    http_worker_max_timeout_seconds: int = 3600
    http_worker_blender_executable: str = "/usr/local/bin/blender"
    http_inspect_url: str = ""
    http_inspect_token: str = ""

    # Strict Timeouts & Limits
    inspect_timeout_seconds: int = 30
    inspect_max_concurrency: int = 2
    inspect_memory_limit_mb: int = 2048
    preview_timeout_seconds: int = 180
    local_render_max_timeout_seconds: int = 3600
    max_frames: int = 1000
    max_resolution_width: int = 8192
    max_resolution_height: int = 8192
    max_samples: int = 4096
    max_output_zip_bytes: int = 4_800_000_000  # 4.8 GB (under S3/R2 5 GB single-PUT limit)

    # Reconciliation & Stuck-Job Recovery (seconds)
    stuck_paid_seconds: int = 120
    stuck_rendering_grace_seconds: int = 600
    stuck_previewing_grace_seconds: int = 300

    # Payment Gateway
    payment_gateway: Literal["mock", "mercadopago"] = "mock"
    mercadopago_access_token: str = ""
    mercadopago_webhook_secret: str = ""
    pix_expiration_minutes: int = 30
    webhook_timestamp_tolerance_seconds: int = 300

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
    job_create_rate_limit_max: int = 20
    job_create_rate_limit_window_hours: int = 24
    daily_global_preview_limit: int = 100
    job_expiration_hours: int = 24

    # Upload limits (1 GB max, .blend only)
    max_upload_size_bytes: int = 1_073_741_824

    # Email & Order Recovery (Frente A)
    email_provider: Literal["dev", "resend", "smtp"] = "dev"
    email_from: str = "RenderFarm <no-reply@renderfarm.local>"
    dev_emails_path: str = ""
    resend_api_key: str = ""
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_use_tls: bool = True

    recovery_token_ttl_minutes: int = 15
    recovery_notification_token_ttl_hours: int = 24
    recovery_rate_limit_max: int = 3
    recovery_rate_limit_window_minutes: int = 15

    # Passwordless OTP Accounts & Sessions (Frente B)
    auth_otp_ttl_minutes: int = 10
    auth_otp_max_attempts: int = 5
    auth_otp_rate_limit_max: int = 3
    auth_otp_rate_limit_window_minutes: int = 15
    auth_session_ttl_days: int = 30
    auth_session_cookie_name: str = "rf_session"

    # Credits Wallet & Hosted Card Payments Feature Flag (Frente C)
    credit_topup_min_centavos: int = 1000
    credit_topup_max_centavos: int = 200_000
    enable_card_payments: bool = False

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
            if "sslmode" in query_items and "ssl" not in query_items:
                sslmode = query_items.pop("sslmode")
                if sslmode in {"require", "verify-ca", "verify-full"}:
                    query_items["ssl"] = "require"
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
    def effective_render_strict_gpu(self) -> bool:
        """Fail fast on GPU OOM/error on remote cloud GPUs instead of burning money on CPU."""
        if self.render_strict_gpu is not None:
            return self.render_strict_gpu
        return self.render_provider.strip().lower() != "local"

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def admin_emails_set(self) -> frozenset[str]:
        """Exact, normalized admin e-mail allowlist. Empty or wildcard entries grant no access."""
        emails: set[str] = set()
        for raw in self.admin_emails.split(","):
            candidate = raw.strip().lower()
            if not candidate or "*" in candidate or "@" not in candidate:
                continue
            emails.add(candidate)
        return frozenset(emails)

    @property
    def addon_api_keys_set(self) -> frozenset[str]:
        """Normalized add-on API keys. Entries shorter than 24 chars are ignored as unsafe."""
        keys: set[str] = set()
        for raw in self.addon_api_keys.split(","):
            candidate = raw.strip()
            if len(candidate) >= 24:
                keys.add(candidate)
        return frozenset(keys)

    @property
    def effective_frontend_base_url(self) -> str:
        raw = self.frontend_base_url.strip()
        if raw:
            return raw.rstrip("/")
        origins = self.cors_origins_list
        return (origins[0] if origins else "http://localhost:5173").rstrip("/")

    @property
    def effective_dev_emails_path(self) -> Path:
        raw = self.dev_emails_path.strip()
        if raw:
            return Path(raw).resolve()
        return Path(self.local_storage_dir).resolve() / ".dev_emails.jsonl"

    @property
    def trusted_proxy_ips_set(self) -> frozenset[str]:
        return frozenset(ip.strip() for ip in self.trusted_proxy_ips.split(",") if ip.strip())

    def modal_hourly_usd_for_gpu(self, gpu_type: str | None = None) -> float:
        gpu = (gpu_type or self.modal_gpu_type).strip().upper()
        if gpu == "L40S":
            return self.modal_gpu_hourly_usd_l40s
        if gpu == "L4":
            return self.modal_gpu_hourly_usd_l4
        return self.provider_hourly_usd

    def validate_runtime_security(self) -> None:
        """Fail-fast startup guard preventing insecure defaults in staging/production."""
        if self.app_env not in {"staging", "production"}:
            return

        errors: list[str] = []

        if self.secret_key == _DEFAULT_SECRET_KEY or len(self.secret_key.strip()) < 32:
            errors.append(
                "SECRET_KEY precisa ser definido com um valor aleatório de no mínimo 32 caracteres."
            )
        if (
            self.internal_cleanup_token == _DEFAULT_CLEANUP_TOKEN
            or len(self.internal_cleanup_token.strip()) < 24
        ):
            errors.append(
                "INTERNAL_CLEANUP_TOKEN precisa ser definido com um token forte (>= 24 caracteres)."
            )
        if self.storage_provider == "local":
            errors.append(
                "STORAGE_PROVIDER=local não é permitido em staging/production. Configure 'r2'."
            )
        if self.render_provider.strip().lower() == "local":
            errors.append(
                "RENDER_PROVIDER=local não é permitido em staging/production por segurança "
                "(executa arquivos .blend no host da API). Configure 'modal' ou 'http'."
            )
        if self.payment_gateway == "mock":
            errors.append(
                "PAYMENT_GATEWAY=mock não é permitido em staging/production. "
                "Configure 'mercadopago'."
            )
        if self.payment_gateway == "mercadopago":
            if not self.mercadopago_access_token.strip():
                errors.append("MERCADOPAGO_ACCESS_TOKEN é obrigatório em staging/production.")
            if not self.mercadopago_webhook_secret.strip():
                errors.append("MERCADOPAGO_WEBHOOK_SECRET é obrigatório em staging/production.")
        if self.email_provider == "dev":
            errors.append(
                "EMAIL_PROVIDER=dev não é permitido em staging/production. "
                "Configure 'resend' ou 'smtp'."
            )
        if self.email_provider == "resend" and not self.resend_api_key.strip():
            errors.append("RESEND_API_KEY é obrigatório quando EMAIL_PROVIDER=resend.")
        if self.email_provider == "smtp" and not self.smtp_host.strip():
            errors.append("SMTP_HOST é obrigatório quando EMAIL_PROVIDER=smtp.")
        if not self.cors_origins_list or any(o == "*" for o in self.cors_origins_list):
            errors.append(
                "CORS_ORIGINS não pode ser vazio nem conter '*' em staging/production "
                "(autenticação por cookie exige origens explícitas)."
            )
        if not self.is_rate_limit_active:
            errors.append("Rate limit não pode ficar desativado em staging/production.")
        if self.app_env == "production":
            lowered_base = self.app_base_url.strip().lower()
            if lowered_base.startswith("http://localhost") or lowered_base.startswith(
                "http://127.0.0.1"
            ):
                errors.append("APP_BASE_URL não pode apontar para localhost em produção.")

        if errors:
            joined = " ".join(errors)
            raise RuntimeError(
                f"Configuração insegura bloqueada em APP_ENV={self.app_env}: {joined}"
            )


@lru_cache
def get_settings() -> Settings:
    return Settings()
