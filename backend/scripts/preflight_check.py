"""Read-only production preflight checks.

From backend/: python -m scripts.preflight_check [--live] [--only db,storage]
Exit 0 means no failures; warnings do not fail the run.
"""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import dataclass, field
from enum import StrEnum

import httpx
from sqlalchemy import text

from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.db.session import dispose_engine, get_session_factory
from app.providers.factory import (
    ProviderConfigurationError,
    create_email_provider,
    create_payment_gateway,
    create_storage_provider,
)
from app.providers.payment.mercadopago_pix import MERCADOPAGO_API_BASE

SECTIONS = ("security", "db", "storage", "email", "payment", "render", "turnstile")


class Status(StrEnum):
    PASS = "PASS"
    WARN = "WARN"
    FAIL = "FAIL"


@dataclass
class Result:
    section: str
    name: str
    status: Status
    detail: str


@dataclass
class Report:
    results: list[Result] = field(default_factory=list)

    def add(self, section: str, name: str, status: Status, detail: str) -> None:
        self.results.append(Result(section, name, status, detail))

    def ok(self, section: str, name: str, detail: str) -> None:
        self.add(section, name, Status.PASS, detail)

    def warn(self, section: str, name: str, detail: str) -> None:
        self.add(section, name, Status.WARN, detail)

    def fail(self, section: str, name: str, detail: str) -> None:
        self.add(section, name, Status.FAIL, detail)


def check_security(settings: Settings, report: Report) -> None:
    try:
        settings.validate_runtime_security()
    except RuntimeError as exc:
        report.fail("security", "runtime guard", str(exc))
    else:
        if settings.app_env in {"staging", "production"}:
            report.ok("security", "runtime guard", f"APP_ENV={settings.app_env} aprovado.")
        else:
            report.warn(
                "security",
                "runtime guard",
                f"APP_ENV={settings.app_env}; o guard de produção não é aplicado.",
            )

    if settings.trust_proxy_headers and not settings.trusted_proxy_ips_set:
        report.warn(
            "security",
            "proxy headers",
            "TRUST_PROXY_HEADERS=true sem TRUSTED_PROXY_IPS permite IP forjado.",
        )
    elif settings.trust_proxy_headers:
        report.ok(
            "security",
            "proxy headers",
            f"Proxies permitidos: {sorted(settings.trusted_proxy_ips_set)}.",
        )
    else:
        report.ok("security", "proxy headers", "Cabeçalhos de proxy não são confiados.")

    if settings.app_env in {"staging", "production"} and not settings.admin_emails_set:
        report.warn("security", "admin", "ADMIN_EMAILS vazio; nenhuma conta será admin.")
    elif settings.admin_emails_set:
        report.ok("security", "admin", f"{len(settings.admin_emails_set)} admin(s).")

    if settings.app_env in {"staging", "production"} and settings.app_base_url.startswith(
        "http://"
    ):
        report.warn("security", "HTTPS", "APP_BASE_URL usa http://; produção deve usar HTTPS.")


async def check_database(settings: Settings, report: Report) -> None:
    driver = settings.database_url.split("://", 1)[0]
    if settings.app_env in {"staging", "production"} and driver.startswith("sqlite"):
        report.fail("db", "driver", "SQLite não é aceito em staging/production.")
        return
    try:
        async with get_session_factory()() as session:
            value = await session.scalar(text("SELECT 1"))
        if value == 1:
            report.ok("db", "SELECT 1", f"Conexão OK via {driver}.")
        else:
            report.fail("db", "SELECT 1", f"Resposta inesperada: {value!r}.")
    except Exception as exc:  # noqa: BLE001
        report.fail("db", "SELECT 1", f"{type(exc).__name__}: {exc}")


async def check_storage(settings: Settings, report: Report) -> None:
    try:
        storage = create_storage_provider(settings)
    except (ProviderConfigurationError, ValueError) as exc:
        report.fail("storage", "configuração", str(exc))
        return
    if settings.storage_provider != "r2":
        report.warn("storage", "provider", "Provider local; produção exige R2.")
        return
    try:
        await asyncio.to_thread(
            storage._client.list_objects_v2,  # type: ignore[attr-defined]
            Bucket=settings.r2_bucket_name,
            MaxKeys=1,
        )
        report.ok("storage", "R2", f"Bucket {settings.r2_bucket_name!r} acessível.")
    except Exception as exc:  # noqa: BLE001
        report.fail("storage", "R2", f"{type(exc).__name__}: {exc}")

    if settings.presigned_url_expires_seconds < settings.modal_function_timeout_seconds:
        report.warn(
            "storage",
            "URL TTL",
            "PRESIGNED_URL_EXPIRES_SECONDS é menor que MODAL_FUNCTION_TIMEOUT_SECONDS.",
        )


def check_email(settings: Settings, report: Report) -> None:
    try:
        provider = create_email_provider(settings)
    except ProviderConfigurationError as exc:
        report.fail("email", "configuração", str(exc))
        return
    name = getattr(provider, "provider_name", settings.email_provider)
    if settings.email_provider == "dev":
        report.warn("email", "provider", "EMAIL_PROVIDER=dev grava em arquivo, não envia.")
    else:
        report.ok("email", "provider", f"Provider ativo: {name}.")
    sender = settings.email_from.strip()
    if not sender or "@" not in sender:
        report.fail("email", "EMAIL_FROM", f"EMAIL_FROM inválido: {sender!r}.")
    elif "renderfarm.local" in sender:
        report.warn("email", "EMAIL_FROM", "EMAIL_FROM usa o domínio de exemplo.")
    else:
        report.ok("email", "EMAIL_FROM", f"Remetente: {sender}.")


async def check_payment(settings: Settings, report: Report, *, live: bool) -> None:
    try:
        create_payment_gateway(settings)
    except ProviderConfigurationError as exc:
        report.fail("payment", "configuração", str(exc))
        return
    if settings.payment_gateway != "mercadopago":
        report.warn("payment", "gateway", "PAYMENT_GATEWAY=mock; produção exige mercadopago.")
        return
    report.ok("payment", "gateway", "Mercado Pago configurado.")
    if not settings.mercadopago_webhook_secret.strip():
        report.fail("payment", "webhook", "MERCADOPAGO_WEBHOOK_SECRET ausente.")
    else:
        report.ok("payment", "webhook", "Segredo de webhook presente.")
    if not live:
        report.warn("payment", "API", "Chamada real pulada; use --live para validar o token.")
        return
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.get(
                f"{MERCADOPAGO_API_BASE}/v1/payment_methods",
                headers={"Authorization": f"Bearer {settings.mercadopago_access_token.strip()}"},
            )
        if response.status_code == 200:
            report.ok("payment", "API", "GET /v1/payment_methods respondeu 200.")
        elif response.status_code in {401, 403}:
            report.fail("payment", "API", f"Token rejeitado (HTTP {response.status_code}).")
        else:
            report.warn("payment", "API", f"HTTP {response.status_code} inesperado.")
    except Exception as exc:  # noqa: BLE001
        report.fail("payment", "API", f"{type(exc).__name__}: {exc}")


def check_render(settings: Settings, report: Report) -> None:
    provider = settings.render_provider.strip().lower()
    if provider == "local":
        report.warn("render", "provider", "RENDER_PROVIDER=local é bloqueado em produção.")
        return
    report.ok("render", "provider", f"RENDER_PROVIDER={provider}.")
    if provider == "modal":
        try:
            import modal  # noqa: F401
        except ImportError:
            report.fail("render", "modal", "Pacote 'modal' ausente. Instale o extra 'cloud'.")
        else:
            report.ok("render", "modal", "Import do SDK Modal OK.")
        if not settings.modal_app_name.strip():
            report.fail("render", "MODAL_APP_NAME", "MODAL_APP_NAME vazio.")
        else:
            report.ok(
                "render",
                "MODAL_APP_NAME",
                f"{settings.modal_app_name} / {settings.modal_function_name} "
                f"({settings.modal_gpu_type}).",
            )
        if not settings.modal_blender_sha256.strip():
            report.warn("render", "MODAL_BLENDER_SHA256", "Checksum do Blender não definido.")
    elif provider == "http" and not settings.http_worker_url.strip():
        report.fail("render", "HTTP_WORKER_URL", "HTTP_WORKER_URL vazio.")
    if settings.effective_render_strict_gpu:
        report.ok("render", "strict GPU", "Fallback para CPU desativado.")
    else:
        report.warn("render", "strict GPU", "Fallback para CPU ativo; custo pode subir.")


def check_turnstile(settings: Settings, report: Report) -> None:
    secret = settings.turnstile_secret_key.strip()
    if not secret:
        if settings.app_env in {"staging", "production"}:
            report.warn(
                "turnstile",
                "TURNSTILE_SECRET_KEY",
                "Ausente: verificação anti-robô desativada. Configure a chave em produção.",
            )
        else:
            report.ok("turnstile", "TURNSTILE_SECRET_KEY", "Desligado em desenvolvimento.")
        return
    report.ok("turnstile", "TURNSTILE_SECRET_KEY", f"Presente ({len(secret)} caracteres).")
    if secret.startswith(("1x0000", "2x0000")):
        report.warn("turnstile", "chave de teste", "Chave de teste detectada em uso.")


async def run_checks(settings: Settings, sections: set[str], *, live: bool) -> Report:
    report = Report()
    if "security" in sections:
        check_security(settings, report)
    if "db" in sections:
        await check_database(settings, report)
    if "storage" in sections:
        await check_storage(settings, report)
    if "email" in sections:
        check_email(settings, report)
    if "payment" in sections:
        await check_payment(settings, report, live=live)
    if "render" in sections:
        check_render(settings, report)
    if "turnstile" in sections:
        check_turnstile(settings, report)
    return report


def print_report(report: Report, settings: Settings) -> None:
    print(f"\nPreflight render-farm-v1 (APP_ENV={settings.app_env})")
    print("=" * 72)
    current = ""
    for result in report.results:
        if result.section != current:
            current = result.section
            print(f"\n[{current.upper()}]")
        print(f"  {result.status.value:<4} {result.name}: {result.detail}")
    passed = sum(result.status is Status.PASS for result in report.results)
    warned = sum(result.status is Status.WARN for result in report.results)
    failed = sum(result.status is Status.FAIL for result in report.results)
    print("\n" + "=" * 72)
    print(f"PASS={passed}  WARN={warned}  FAIL={failed}")
    print("Resultado: FALHOU" if failed else "Resultado: OK")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="preflight_check",
        description="Verifica configuração e conectividade antes do deploy.",
    )
    parser.add_argument(
        "--only",
        default="",
        help=f"Seções separadas por vírgula: {','.join(SECTIONS)}.",
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help="Permite chamadas reais a APIs de terceiros (Mercado Pago).",
    )
    return parser.parse_args(argv)


async def _main_async(sections: set[str], *, live: bool) -> int:
    settings = get_settings()
    configure_logging(debug=settings.app_debug)
    try:
        report = await run_checks(settings, sections, live=live)
    finally:
        await dispose_engine()
    print_report(report, settings)
    return int(any(result.status is Status.FAIL for result in report.results))


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.only.strip():
        requested = {part.strip().lower() for part in args.only.split(",") if part.strip()}
        unknown = requested - set(SECTIONS)
        if unknown:
            print(f"Seções desconhecidas: {', '.join(sorted(unknown))}")
            print(f"Disponíveis: {', '.join(SECTIONS)}")
            return 1
        sections = requested
    else:
        sections = set(SECTIONS)
    return asyncio.run(_main_async(sections, live=args.live))


if __name__ == "__main__":
    raise SystemExit(main())
