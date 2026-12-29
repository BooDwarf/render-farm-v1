"""Development-only inspection endpoints (strictly disabled outside APP_ENV=development)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.api.deps import SettingsDep
from app.providers.email.dev_email import read_dev_emails

router = APIRouter(prefix="/api/v1/dev", tags=["dev-only"])


@router.get("/emails")
async def list_dev_emails(
    settings: SettingsDep,
    limit: int = Query(default=50, ge=1, le=200),
) -> dict[str, Any]:
    """Return locally captured development emails from `.dev_emails.jsonl`."""
    if settings.app_env != "development":
        raise HTTPException(
            status_code=404,
            detail="Endpoint disponível apenas em desenvolvimento.",
        )

    emails = read_dev_emails(settings.effective_dev_emails_path, limit=limit)
    return {
        "count": len(emails),
        "log_path": str(settings.effective_dev_emails_path),
        "emails": emails,
    }
