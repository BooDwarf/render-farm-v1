"""Best-effort transactional email notifications for RenderJob lifecycle milestones.

All notification methods:
- Never raise into callers (DB transactions, webhooks, and worker callbacks remain isolated).
- Retry once on transient transport failure with a short backoff.
- Issue single-use job-scoped `recovery_tokens` links (`#code=...`) so raw job access tokens
  are never stored in plaintext or exposed in URL query strings / server logs.
"""

from __future__ import annotations

import asyncio
import html
import logging
from datetime import UTC, datetime, timedelta, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.security import generate_access_token, hash_token
from app.db.models import PaymentMethod, RecoveryToken, RenderJob
from app.db.repositories import RecoveryTokenRepository
from app.providers.email.base import EmailProvider
from app.providers.factory import create_email_provider

logger = logging.getLogger(__name__)

_BRT_TZ = timezone(timedelta(hours=-3))


def format_brl_from_cents(cents: int | None) -> str:
    if cents is None:
        return "—"
    reais = cents / 100.0
    formatted = f"{reais:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")
    return f"R$ {formatted}"


def format_datetime_brt(dt: datetime | None) -> str:
    if dt is None:
        return "em breve"
    aware = dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    brt = aware.astimezone(_BRT_TZ)
    return brt.strftime("%d/%m/%Y às %H:%M (BRT)")


def _render_html_shell(
    *,
    title: str,
    body_paragraphs: list[str],
    cta_label: str,
    cta_url: str,
    footer_note: str,
) -> str:
    safe_title = html.escape(title)
    safe_cta_label = html.escape(cta_label)
    safe_cta_url = html.escape(cta_url, quote=True)
    safe_footer = html.escape(footer_note)
    paragraphs_html = "".join(
        f'<p style="margin:0 0 14px;font-size:15px;line-height:22px;color:#4A4640;">{p}</p>'
        for p in body_paragraphs
    )
    return (
        '<!doctype html><html lang="pt-BR"><body style="margin:0;padding:24px;'
        "background:#F6F5F3;font-family:system-ui,-apple-system,Segoe UI,sans-serif;"
        'color:#1C1B19;">'
        '<div style="max-width:560px;margin:0 auto;background:#FFFFFF;border:1px solid #E3E0DB;'
        'border-top:3px solid #B8500E;border-radius:10px;padding:28px;">'
        '<p style="margin:0 0 16px;font-size:14px;font-weight:600;color:#1C1B19;">'
        'Render<span style="color:#B8500E;">Farm</span></p>'
        '<h1 style="margin:0 0 16px;font-size:22px;line-height:28px;color:#1C1B19;">'
        f"{safe_title}</h1>"
        f"{paragraphs_html}"
        '<p style="margin:24px 0;">'
        f'<a href="{safe_cta_url}" style="display:inline-block;padding:12px 20px;'
        'background:#B8500E;color:#FFFFFF;text-decoration:none;font-weight:600;'
        f'font-size:15px;border-radius:6px;">{safe_cta_label}</a></p>'
        '<p style="margin:16px 0 0;font-size:12px;line-height:18px;color:#6B665F;'
        f'word-break:break-all;">Se o botão não abrir, copie este link: {safe_cta_url}</p>'
        '<hr style="border:0;border-top:1px solid #E3E0DB;margin:20px 0;" />'
        f'<p style="margin:0;font-size:12px;line-height:18px;color:#6B665F;">{safe_footer}</p>'
        "</div></body></html>"
    )


class EmailNotificationService:
    """Best-effort lifecycle notifications for RenderJobs."""

    def __init__(
        self,
        *,
        session: AsyncSession,
        settings: Settings,
        email_provider: EmailProvider | None = None,
    ) -> None:
        self.session = session
        self.settings = settings
        self._email_provider = email_provider
        self.recovery_tokens = RecoveryTokenRepository(session)

    def _resolve_provider(self) -> EmailProvider | None:
        if self._email_provider is not None:
            return self._email_provider
        try:
            self._email_provider = create_email_provider(self.settings)
        except Exception:
            logger.warning(
                "Could not initialize EmailProvider (%s); skipping notification.",
                self.settings.email_provider,
            )
            return None
        return self._email_provider

    async def _create_job_recovery_link(self, job: RenderJob) -> str:
        raw_code = generate_access_token()
        ttl_hours = max(1, int(self.settings.recovery_notification_token_ttl_hours))
        expires_at = datetime.now(UTC) + timedelta(hours=ttl_hours)
        token_row = RecoveryToken(
            token_hash=hash_token(raw_code),
            email=job.customer_email.strip().lower(),
            job_id=job.id,
            expires_at=expires_at,
        )
        await self.recovery_tokens.create(token_row)
        await self.session.commit()
        base = self.settings.effective_frontend_base_url
        return f"{base}/recuperar#code={raw_code}"

    async def _send_with_retry(
        self,
        *,
        to_email: str,
        subject: str,
        html_body: str,
        text_body: str,
        max_attempts: int = 2,
    ) -> bool:
        provider = self._resolve_provider()
        if provider is None:
            return False

        for attempt in range(1, max_attempts + 1):
            try:
                await provider.send_email(
                    to_email=to_email,
                    subject=subject,
                    html_body=html_body,
                    text_body=text_body,
                )
                return True
            except Exception:
                logger.warning(
                    "Failed to send email to %s (subject=%r, attempt=%s/%s)",
                    to_email,
                    subject,
                    attempt,
                    max_attempts,
                    exc_info=True,
                )
                if attempt < max_attempts:
                    await asyncio.sleep(0.15)
        return False

    async def notify_job_paid(self, job: RenderJob) -> bool:
        try:
            link = await self._create_job_recovery_link(job)
            safe_name = html.escape(job.original_filename)
            price_str = format_brl_from_cents(job.quoted_price_cents)
            short_id = str(job.id)[:8]

            paid_with_credits = job.payment_method == PaymentMethod.CREDITS.value
            method = "em créditos" if paid_with_credits else "via Pix"
            retention = f"{self.settings.job_expiration_hours} horas"

            subject = f"Pagamento confirmado — pedido {short_id} ({job.original_filename})"
            text_body = (
                f"Recebemos seu pagamento {method} ({price_str}) para {job.original_filename}.\n\n"
                "Seu render em Cycles entrou em processamento. Você pode fechar o navegador "
                "e acompanhar o progresso a qualquer momento pelo link abaixo:\n"
                f"{link}\n\n"
                "Aviso importante: os arquivos enviados e os quadros finais ficam disponíveis "
                f"por {retention} após a conclusão do render."
            )
            html_body = _render_html_shell(
                title="Pagamento confirmado",
                body_paragraphs=[
                    f"Recebemos seu pagamento {method} (<strong>{html.escape(price_str)}</strong>) "
                    f"para o arquivo <code>{safe_name}</code> (pedido <code>{short_id}</code>).",
                    "Seu render em Cycles foi enviado para processamento. Você pode acompanhar "
                    "o andamento em qualquer dispositivo pelo link abaixo.",
                ],
                cta_label="Acompanhar pedido",
                cta_url=link,
                footer_note=(
                    "Os arquivos enviados e os quadros gerados são excluídos automaticamente "
                    f"{retention} após a conclusão do render."
                ),
            )
            return await self._send_with_retry(
                to_email=job.customer_email,
                subject=subject,
                html_body=html_body,
                text_body=text_body,
            )
        except Exception:
            await self.session.rollback()
            logger.exception("Best-effort notify_job_paid failed for job %s", job.id)
            return False

    async def notify_job_done(self, job: RenderJob) -> bool:
        try:
            link = await self._create_job_recovery_link(job)
            safe_name = html.escape(job.original_filename)
            exp_str = format_datetime_brt(job.expires_at)
            short_id = str(job.id)[:8]

            subject = f"Render concluído — {job.original_filename} pronto para baixar"
            text_body = (
                f"A renderização de {job.original_filename} (pedido {short_id}) foi concluída.\n\n"
                "Abra o link abaixo para baixar o arquivo .zip com todos os quadros finais:\n"
                f"{link}\n\n"
                f"Disponível para download até: {exp_str}.\n"
                "Após esse prazo, os arquivos são removidos automaticamente."
            )
            html_body = _render_html_shell(
                title="Renderização concluída",
                body_paragraphs=[
                    f"Todos os quadros de <code>{safe_name}</code> "
                    f"(pedido <code>{short_id}</code>) "
                    "estão prontos para download em arquivo <code>.zip</code>.",
                    f"Os arquivos ficam disponíveis até <strong>{html.escape(exp_str)}</strong> "
                    "e são excluídos automaticamente depois disso.",
                ],
                cta_label="Abrir pedido e baixar .zip",
                cta_url=link,
                footer_note=(
                    "Baixe o arquivo .zip antes do vencimento. Link de acesso de uso único "
                    "— se precisar de outro, use 'Retomar pedido' no site."
                ),
            )
            return await self._send_with_retry(
                to_email=job.customer_email,
                subject=subject,
                html_body=html_body,
                text_body=text_body,
            )
        except Exception:
            await self.session.rollback()
            logger.exception("Best-effort notify_job_done failed for job %s", job.id)
            return False

    async def notify_job_paused_budget_cap(self, job: RenderJob) -> bool:
        try:
            link = await self._create_job_recovery_link(job)
            safe_name = html.escape(job.original_filename)
            exp_str = format_datetime_brt(job.expires_at)
            short_id = str(job.id)[:8]
            has_partial_zip = bool(job.r2_output_key)

            subject = f"Tempo contratado atingido — pedido {short_id} ({job.original_filename})"
            if has_partial_zip:
                extra_text = (
                    "Os quadros concluídos antes do limite foram preservados em um arquivo .zip "
                    f"parcial, disponível até {exp_str}. Não há cobrança adicional."
                )
                extra_html = (
                    "Os quadros concluídos antes do limite foram preservados em um arquivo "
                    "<code>.zip</code> parcial, disponível até "
                    f"<strong>{html.escape(exp_str)}</strong>. "
                    "Você nunca paga além do valor fechado."
                )
                cta_label = "Baixar quadros prontos (.zip)"
            else:
                extra_text = (
                    "Nenhum quadro completo pôde ser empacotado antes do limite. "
                    "Não há cobrança adicional e o estorno automático será processado se aplicável."
                )
                extra_html = (
                    "Nenhum quadro completo pôde ser empacotado antes do limite. "
                    "Não há cobrança adicional e o estorno automático será processado se aplicável."
                )
                cta_label = "Ver detalhes do pedido"

            text_body = (
                f"O pedido {short_id} ({job.original_filename}) atingiu o teto "
                "de tempo contratado.\n\n"
                f"{extra_text}\n\n"
                f"Acesse seu pedido pelo link:\n{link}"
            )
            html_body = _render_html_shell(
                title="Tempo contratado atingido",
                body_paragraphs=[
                    f"O render de <code>{safe_name}</code> (pedido <code>{short_id}</code>) "
                    "atingiu o teto de tempo contratado (overdraft = 0).",
                    extra_html,
                ],
                cta_label=cta_label,
                cta_url=link,
                footer_note="Os arquivos preservados são apagados automaticamente ao fim do prazo.",
            )
            return await self._send_with_retry(
                to_email=job.customer_email,
                subject=subject,
                html_body=html_body,
                text_body=text_body,
            )
        except Exception:
            await self.session.rollback()
            logger.exception("Best-effort notify_job_paused_budget_cap failed for job %s", job.id)
            return False

    async def notify_job_failed_after_payment(
        self,
        job: RenderJob,
        *,
        refunded: bool = False,
    ) -> bool:
        try:
            link = await self._create_job_recovery_link(job)
            safe_name = html.escape(job.original_filename)
            short_id = str(job.id)[:8]
            reason = (job.error_message or "Erro durante o processamento na GPU.").strip()

            refund_text = (
                "O estorno automático do valor pago via Pix já foi confirmado."
                if refunded
                else "Como não houve entrega do arquivo final, o estorno automático "
                "do seu pagamento Pix foi acionado pelo sistema."
            )
            subject = (
                f"Problema no pedido {short_id} — estorno automático "
                f"({job.original_filename})"
            )
            text_body = (
                f"Não foi possível concluir a renderização de {job.original_filename} "
                f"(pedido {short_id}).\n\n"
                f"Motivo registrado: {reason}\n"
                f"{refund_text}\n\n"
                f"Consulte os detalhes do pedido em:\n{link}"
            )
            html_body = _render_html_shell(
                title="Não foi possível concluir o render",
                body_paragraphs=[
                    f"Ocorreu uma falha ao processar <code>{safe_name}</code> "
                    f"(pedido <code>{short_id}</code>).",
                    f"<strong>Detalhe:</strong> {html.escape(reason)}",
                    html.escape(refund_text),
                ],
                cta_label="Ver detalhes do pedido",
                cta_url=link,
                footer_note=(
                    "Você pode revisar a cena e iniciar um novo envio quando quiser."
                ),
            )
            return await self._send_with_retry(
                to_email=job.customer_email,
                subject=subject,
                html_body=html_body,
                text_body=text_body,
            )
        except Exception:
            await self.session.rollback()
            logger.exception(
                "Best-effort notify_job_failed_after_payment failed for job %s", job.id
            )
            return False
