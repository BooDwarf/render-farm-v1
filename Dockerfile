# The whole website in one container: React app, API and demo worker.
#
#   docker build -t renderfarm .
#   docker run --rm -p 8000:8000 --env-file demo.env renderfarm
#
# render.yaml deploys this image as the public demo. The API alone is backend/Dockerfile,
# and the GPU worker is backend/worker/Dockerfile.

# ---------- Stage 1: website ----------
FROM node:22-slim AS frontend
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# ---------- Stage 2: Python dependencies ----------
FROM python:3.13-slim AS dependencies
WORKDIR /build
COPY backend/pyproject.toml ./
COPY backend/app ./app
COPY backend/worker ./worker
# Installing the package brings its dependencies. The code itself runs from /app/backend.
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir ".[cloud]" \
    && /opt/venv/bin/pip uninstall --yes render-farm-backend

# ---------- Stage 3: runtime ----------
FROM python:3.13-slim
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    SERVE_FRONTEND=true

RUN useradd --system --uid 1001 --create-home appuser \
    && install --directory --owner=appuser /data

COPY --from=dependencies /opt/venv /opt/venv
# Same layout as the repository, because the default paths in config.py depend on it.
COPY backend/ /app/backend/
COPY --from=frontend /build/dist /app/frontend/dist

WORKDIR /app/backend
USER appuser
EXPOSE 8000

# One process on purpose: the maintenance loop and the demo worker live inside it.
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
