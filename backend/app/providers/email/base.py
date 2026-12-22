from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class EmailMessage:
    to_email: str
    subject: str
    html_body: str
    text_body: str
    from_email: str
    sent_at: datetime


class EmailProvider(ABC):
    """Pluggable transactional email provider interface."""

    provider_name: str = "base"

    @abstractmethod
    async def send_email(
        self,
        *,
        to_email: str,
        subject: str,
        html_body: str,
        text_body: str,
    ) -> None:
        """Send a transactional email containing both HTML and plain-text bodies."""
