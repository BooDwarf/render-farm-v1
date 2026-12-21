"""Origin / Referer CSRF protection for cookie-authenticated mutating requests."""

from __future__ import annotations

from urllib.parse import urlsplit

from fastapi import Depends, HTTPException, Request

from app.core.config import Settings, get_settings

_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def _normalize_origin(raw: str | None) -> str | None:
    if not raw:
        return None
    cleaned = raw.strip()
    if not cleaned or cleaned.lower() == "null":
        return None
    parts = urlsplit(cleaned)
    if parts.scheme.lower() not in {"http", "https"} or not parts.netloc:
        return None
    return f"{parts.scheme.lower()}://{parts.netloc.lower()}"


def build_allowed_origins(settings: Settings) -> frozenset[str]:
    allowed: set[str] = set()
    for origin in settings.cors_origins_list:
        norm = _normalize_origin(origin)
        if norm:
            allowed.add(norm)
    frontend_norm = _normalize_origin(settings.effective_frontend_base_url)
    if frontend_norm:
        allowed.add(frontend_norm)
    return frozenset(allowed)


async def enforce_csrf_for_cookie_auth(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> None:
    """Require a trusted Origin (or Referer origin) on mutating requests carrying rf_session."""
    if request.method.upper() not in _MUTATING_METHODS:
        return

    session_cookie = request.cookies.get(settings.auth_session_cookie_name)
    if not session_cookie:
        return

    origin_header = request.headers.get("origin")
    referer_header = request.headers.get("referer")
    candidate = _normalize_origin(origin_header) or _normalize_origin(referer_header)
    allowed_origins = build_allowed_origins(settings)

    if not candidate or candidate not in allowed_origins:
        raise HTTPException(
            status_code=403,
            detail="Origem da requisição não autorizada (proteção CSRF).",
        )
