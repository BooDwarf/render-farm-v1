"""Serves the built React app from the API, so one container is the whole website."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

API_PREFIXES = ("api/", "storage/", "webhooks/", "internal/")

# Same origin for everything, plus the one third party the site can load: Cloudflare Turnstile.
CONTENT_SECURITY_POLICY = "; ".join(
    (
        "default-src 'self'",
        "script-src 'self' https://challenges.cloudflare.com",
        "frame-src https://challenges.cloudflare.com",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data: blob: https:",
        "connect-src 'self' https:",
        "frame-ancestors 'none'",
        "base-uri 'self'",
        "form-action 'self'",
    )
)


def mount_frontend(app: FastAPI, dist_dir: Path) -> None:
    root = dist_dir.resolve()
    index = root / "index.html"
    if not index.is_file():
        raise RuntimeError(f"SERVE_FRONTEND=true, but {index} does not exist. Run npm run build.")

    @app.get("/{path:path}", include_in_schema=False)
    async def serve_frontend(path: str) -> FileResponse:
        if path.startswith(API_PREFIXES):
            raise HTTPException(status_code=404, detail="Não encontrado.")
        candidate = (root / path).resolve()
        if path and candidate.is_relative_to(root) and candidate.is_file():
            # Vite puts a content hash in every /assets file name, so those never change.
            hashed = path.startswith("assets/")
            cache = "public, max-age=31536000, immutable" if hashed else "public, max-age=3600"
            return FileResponse(candidate, headers={"Cache-Control": cache})
        # Any other path is a page of the single-page app; React Router picks the component.
        return FileResponse(
            index,
            headers={
                "Cache-Control": "no-cache",
                "Content-Security-Policy": CONTENT_SECURITY_POLICY,
            },
        )
