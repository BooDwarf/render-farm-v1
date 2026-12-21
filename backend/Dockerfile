# Production image for the render-farm-v1 API.
#
# Build from the backend/ directory so the COPY paths and .dockerignore line up:
#   docker build -t renderfarm-api backend/
#   docker run --rm -p 8000:8000 --env-file backend/.env renderfarm-api
#
# One Uvicorn worker per container on purpose: Fly/Render/K8s scale by replicas.
# No --proxy-headers here; app.api.routes.jobs.extract_client_ip() already resolves
# the client IP from X-Forwarded-For using TRUST_PROXY_HEADERS + TRUSTED_PROXY_IPS.

# ---------- Stage 1: build the wheel environment ----------
FROM python:3.13-slim AS builder

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /build

# Build deps only in this stage; asyncpg/pillow ship wheels for cp313 but keep gcc as a fallback.
RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential \
    && rm -rf /var/lib/apt/lists/*

# Self-contained venv copied verbatim into the runtime stage.
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# pyproject.toml + sources are required for a non-editable install (setuptools find).
COPY pyproject.toml ./
COPY app ./app
COPY worker ./worker

# Non-editable: the package is copied into site-packages, so /build may disappear.
# The [cloud] extra installs the Modal SDK, required at runtime when
# RENDER_PROVIDER=modal / INSPECTION_PROVIDER=modal (imported lazily on first dispatch).
RUN pip install --upgrade pip setuptools wheel \
    && pip install ".[cloud]"

# ---------- Stage 2: runtime ----------
FROM python:3.13-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONFAULTHANDLER=1 \
    PATH="/opt/venv/bin:$PATH" \
    APP_ENV=production

# curl is intentionally omitted; the healthcheck uses stdlib urllib instead.
RUN groupadd --system --gid 1001 appuser \
    && useradd --system --uid 1001 --gid 1001 --create-home appuser

COPY --from=builder /opt/venv /opt/venv

WORKDIR /app

# Runtime code: app/ and worker/ are importable from site-packages, but alembic
# migrations and the operational scripts are run from this working directory.
COPY --chown=appuser:appuser app ./app
COPY --chown=appuser:appuser worker ./worker
COPY --chown=appuser:appuser alembic ./alembic
COPY --chown=appuser:appuser scripts ./scripts
COPY --chown=appuser:appuser alembic.ini pyproject.toml ./

USER appuser

EXPOSE 8000

# GET /health is public and dependency-free (see app/api/routes/health.py).
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import urllib.request,sys; sys.exit(0) if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4).status == 200 else sys.exit(1)"]

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
