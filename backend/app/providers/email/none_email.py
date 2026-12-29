import logging

from app.providers.email.base import EmailProvider

logger = logging.getLogger(__name__)


class NoneEmailProvider(EmailProvider):
    """Sends nothing. Used by the public demo, whose accounts have no real inbox."""

    provider_name = "none"

    async def send_email(
        self, *, to_email: str, subject: str, html_body: str, text_body: str
    ) -> None:
        del to_email, html_body, text_body
        logger.info("E-mail not sent (EMAIL_PROVIDER=none): %s", subject)
