"""What the public demo adds on top of the normal flow: throwaway accounts and one-click orders."""

from __future__ import annotations

import secrets
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.security import generate_access_token
from app.db.models import RenderJob, User
from app.demo.scenes import SampleScene, get_scene
from app.providers.email.base import EmailProvider
from app.providers.inspect.base import InspectionProvider
from app.providers.render.base import RenderProvider
from app.providers.storage.base import StorageProvider
from app.services.auth_service import AuthService
from app.services.credit_service import CreditService
from app.services.job_service import JobService

# ".example" is reserved (RFC 2606), so these addresses can never belong to someone.
VISITOR_EMAIL_DOMAIN = "demo.example"


def new_visitor_email() -> str:
    return f"visitante-{secrets.token_hex(4)}@{VISITOR_EMAIL_DOMAIN}"


class SampleInspectionProvider(InspectionProvider):
    """Returns the inspection report saved next to the scene (made by worker/inspect.py)."""

    provider_name = "sample"

    def __init__(self, scene: SampleScene) -> None:
        self._scene = scene

    async def inspect_blend(
        self, *, job_id: str, blend_key: str, storage: StorageProvider
    ) -> dict[str, Any]:
        del job_id, blend_key, storage
        return dict(self._scene.inspection)


class DemoService:
    def __init__(
        self,
        *,
        session: AsyncSession,
        settings: Settings,
        storage: StorageProvider,
        render_provider: RenderProvider,
        email_provider: EmailProvider,
    ) -> None:
        self.session = session
        self.settings = settings
        self.storage = storage
        self.render_provider = render_provider
        self.email_provider = email_provider

    async def order_sample(
        self, scene_id: str, *, user: User | None, client_ip: str | None
    ) -> tuple[RenderJob, str]:
        """Do in one click what an upload does: create the job, store the file, and inspect it."""
        scene = get_scene(self.settings, scene_id)
        jobs = JobService(
            session=self.session,
            storage=self.storage,
            settings=self.settings,
            render_provider=self.render_provider,
            inspection_provider=SampleInspectionProvider(scene),
            email_provider=self.email_provider,
        )
        user_id: UUID | None = user.id if user is not None else None
        job, access_token, _ = await jobs.create_job(
            customer_email=user.email if user is not None else new_visitor_email(),
            original_filename=scene.filename,
            file_size_bytes=scene.blend_path.stat().st_size,
            client_ip=client_ip,
            user_id=user_id,
            sample_scene_id=scene.id,
        )
        assert job.r2_input_key is not None
        await self.storage.upload_from_path(scene.blend_path, job.r2_input_key)
        await jobs.confirm_upload(job.id, access_token)
        job, _ = await jobs.inspect_job(job.id, access_token)
        return job, access_token

    async def create_visitor(self, *, user_agent: str | None, client_ip: str | None) -> str:
        """Create an account with demo credits and return its session token."""
        now = datetime.now(UTC)
        auth = AuthService(
            session=self.session, settings=self.settings, email_provider=self.email_provider
        )
        user = await auth.users.get_or_create_by_email(new_visitor_email(), now=now)
        token = generate_access_token()
        await auth.open_session(
            user, token, now=now, user_agent=user_agent, client_ip=client_ip
        )
        await CreditService(session=self.session, settings=self.settings).grant_demo_credits(
            user.id
        )
        await self.session.commit()
        return token
