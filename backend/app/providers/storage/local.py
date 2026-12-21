import asyncio
import shutil
import time
from pathlib import Path
from urllib.parse import quote, urlencode

from app.core.config import Settings
from app.core.security import sign_local_storage_request
from app.providers.storage.base import PresignedUrl, StorageProvider


class LocalStorageProvider(StorageProvider):
    """Local filesystem storage emulating R2 presigned URLs via HMAC-signed dev routes."""

    def __init__(self, settings: Settings) -> None:
        self._root = Path(settings.local_storage_dir).resolve()
        self._root.mkdir(parents=True, exist_ok=True)
        self._base_url = settings.app_base_url.rstrip("/")
        self._secret_key = settings.secret_key
        self._default_expires = settings.presigned_url_expires_seconds

    @property
    def root_dir(self) -> Path:
        return self._root

    def resolve_safe_path(self, object_key: str) -> Path:
        """Resolve an object key inside root_dir, blocking path traversal."""
        cleaned = object_key.replace("\\", "/").lstrip("/")
        if not cleaned or ".." in cleaned.split("/"):
            raise ValueError(f"Invalid storage object key: {object_key!r}")
        target = (self._root / cleaned).resolve()
        try:
            target.relative_to(self._root)
        except ValueError as exc:
            raise ValueError(f"Storage key escapes root directory: {object_key!r}") from exc
        return target

    def _build_signed_url(
        self,
        method: str,
        object_key: str,
        expires_in_seconds: int,
        download_filename: str | None = None,
        content_length: int | None = None,
    ) -> str:
        normalized_key = object_key.replace("\\", "/").lstrip("/")
        self.resolve_safe_path(normalized_key)
        expires_at = int(time.time()) + expires_in_seconds
        sig = sign_local_storage_request(
            method,
            normalized_key,
            expires_at,
            self._secret_key,
            content_length=content_length,
        )
        query: dict[str, str | int] = {"exp": expires_at, "sig": sig}
        if content_length is not None:
            query["cl"] = int(content_length)
        if download_filename:
            query["filename"] = download_filename
        encoded_key = quote(normalized_key, safe="/")
        return f"{self._base_url}/storage/local/{encoded_key}?{urlencode(query)}"

    async def generate_presigned_upload_url(
        self,
        object_key: str,
        *,
        content_type: str = "application/octet-stream",
        expires_in_seconds: int | None = None,
        content_length: int | None = None,
    ) -> PresignedUrl:
        ttl = expires_in_seconds or self._default_expires
        url = self._build_signed_url(
            "PUT",
            object_key,
            ttl,
            content_length=content_length,
        )
        return PresignedUrl(
            url=url,
            method="PUT",
            expires_in_seconds=ttl,
            headers={"Content-Type": content_type},
        )

    async def generate_presigned_download_url(
        self,
        object_key: str,
        *,
        expires_in_seconds: int | None = None,
        download_filename: str | None = None,
    ) -> PresignedUrl:
        ttl = expires_in_seconds or self._default_expires
        url = self._build_signed_url("GET", object_key, ttl, download_filename=download_filename)
        return PresignedUrl(
            url=url,
            method="GET",
            expires_in_seconds=ttl,
            headers={},
        )

    async def get_object_size(self, object_key: str) -> int | None:
        path = self.resolve_safe_path(object_key)
        if not path.is_file():
            return None
        return path.stat().st_size

    async def read_bytes_prefix(self, object_key: str, max_bytes: int = 65536) -> bytes:
        path = self.resolve_safe_path(object_key)
        if not path.is_file():
            raise FileNotFoundError(f"Object not found in local storage: {object_key}")

        def _read() -> bytes:
            with path.open("rb") as fh:
                return fh.read(max_bytes)

        return await asyncio.to_thread(_read)

    async def download_to_path(self, object_key: str, destination: Path) -> Path:
        source = self.resolve_safe_path(object_key)
        if not source.is_file():
            raise FileNotFoundError(f"Object not found in local storage: {object_key}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(shutil.copy2, source, destination)
        return destination

    async def upload_from_path(
        self,
        source: Path,
        object_key: str,
        *,
        content_type: str = "application/octet-stream",
    ) -> None:
        del content_type
        dest = self.resolve_safe_path(object_key)
        dest.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(shutil.copy2, source, dest)

    async def delete_object(self, object_key: str) -> None:
        path = self.resolve_safe_path(object_key)
        if path.is_file():
            await asyncio.to_thread(path.unlink, True)

    async def delete_objects(self, object_keys: list[str]) -> int:
        deleted = 0
        for key in dict.fromkeys(object_keys):
            if not key:
                continue
            path = self.resolve_safe_path(key)
            if path.is_file():
                await asyncio.to_thread(path.unlink, True)
                deleted += 1
        return deleted

    async def delete_prefix(self, prefix: str) -> int:
        """Delete all files under a local prefix directory (e.g. 'jobs/<id>/')."""
        cleaned = prefix.replace("\\", "/").strip("/")
        if not cleaned or ".." in cleaned.split("/"):
            raise ValueError(f"Invalid storage prefix: {prefix!r}")
        target_dir = self.resolve_safe_path(cleaned)
        if not target_dir.exists():
            return 0

        def _purge_tree() -> int:
            if target_dir.is_file():
                target_dir.unlink(missing_ok=True)
                return 1
            files = [p for p in target_dir.rglob("*") if p.is_file()]
            count = len(files)
            shutil.rmtree(target_dir, ignore_errors=True)
            return count

        return await asyncio.to_thread(_purge_tree)
