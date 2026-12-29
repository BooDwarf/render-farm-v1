"""The values in render.yaml must pass the production startup checks and select real providers."""

from pathlib import Path

import pytest
import yaml

from app.core.config import Settings
from app.providers.factory import (
    create_inspection_provider,
    create_payment_gateway,
    create_render_provider,
)

BLUEPRINT = Path(__file__).resolve().parents[2] / "render.yaml"

TYPED_BY_THE_OWNER = {
    "DATABASE_URL": "postgresql://user:pass@ep-x.neon.tech/db?sslmode=require",
    "R2_ACCOUNT_ID": "account",
    "R2_ACCESS_KEY_ID": "key",
    "R2_SECRET_ACCESS_KEY": "secret",
    "R2_BUCKET_NAME": "bucket",
    "MODAL_TOKEN_ID": "ak-x",
    "MODAL_TOKEN_SECRET": "as-x",
    "MERCADOPAGO_ACCESS_TOKEN": "TEST-token",
    "MERCADOPAGO_WEBHOOK_SECRET": "webhook-secret",
}


def test_live_blueprint_boots_with_real_render_and_payment(monkeypatch: pytest.MonkeyPatch) -> None:
    service = yaml.safe_load(BLUEPRINT.read_text(encoding="utf-8"))["services"][0]
    asked = {v["key"] for v in service["envVars"] if v.get("sync") is False}
    assert asked == set(TYPED_BY_THE_OWNER)

    for variable in service["envVars"]:
        value = variable.get("value") or TYPED_BY_THE_OWNER.get(variable["key"], "x" * 44)
        monkeypatch.setenv(variable["key"], value)
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "https://renderfarm.onrender.com")

    settings = Settings(_env_file=None)
    settings.validate_runtime_security()

    assert settings.app_base_url == "https://renderfarm.onrender.com"
    assert settings.uploads_enabled and not settings.email_enabled
    assert create_render_provider(settings).provider_name == "modal"
    assert create_inspection_provider(settings).provider_name == "modal"
    assert create_payment_gateway(settings).gateway_name == "mercadopago"
