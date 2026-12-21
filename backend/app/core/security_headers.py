"""Pure ASGI middleware injecting HTTP security headers on every response."""

from __future__ import annotations

from starlette.types import ASGIApp, Message, Receive, Scope, Send

_BASE_SECURITY_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
)

_HSTS_HEADER: tuple[bytes, bytes] = (
    b"strict-transport-security",
    b"max-age=31536000; includeSubDomains",
)


class SecurityHeadersMiddleware:
    """Adds standard defensive HTTP headers without buffering request/response streams."""

    def __init__(self, app: ASGIApp, *, enable_hsts: bool = False) -> None:
        self.app = app
        self._headers = (
            (*_BASE_SECURITY_HEADERS, _HSTS_HEADER)
            if enable_hsts
            else _BASE_SECURITY_HEADERS
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_security_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                raw_headers = list(message.get("headers", []))
                existing_names = {name.lower() for name, _ in raw_headers}
                for header_name, header_value in self._headers:
                    if header_name not in existing_names:
                        raw_headers.append((header_name, header_value))
                message["headers"] = raw_headers
            await send(message)

        await self.app(scope, receive, send_with_security_headers)
