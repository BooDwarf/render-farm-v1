from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class PresignedUrl:
    url: str
    method: str
    expires_in_seconds: int
    headers: dict[str, str]


class StorageProvider(ABC):
    """Abstract storage interface shared by Cloudflare R2 and Local dev storage."""

    @abstractmethod
    async def generate_presigned_upload_url(
        self,
        object_key: str,
        *,
        content_type: str = "application/octet-stream",
        expires_in_seconds: int | None = None,
        content_length: int | None = None,
    ) -> PresignedUrl:
        """Generate a presigned PUT URL for direct upload (optionally bound to content_length)."""

    @abstractmethod
    async def generate_presigned_download_url(
        self,
        object_key: str,
        *,
        expires_in_seconds: int | None = None,
        download_filename: str | None = None,
    ) -> PresignedUrl:
        """Generate a presigned GET URL for direct download."""

    @abstractmethod
    async def get_object_size(self, object_key: str) -> int | None:
        """Return object size in bytes, or None if the object does not exist."""

    @abstractmethod
    async def read_bytes_prefix(self, object_key: str, max_bytes: int = 65536) -> bytes:
        """Read up to max_bytes from the start of an object without downloading it fully."""

    @abstractmethod
    async def download_to_path(self, object_key: str, destination: Path) -> Path:
        """Download an object to a local file path."""

    @abstractmethod
    async def upload_from_path(
        self,
        source: Path,
        object_key: str,
        *,
        content_type: str = "application/octet-stream",
    ) -> None:
        """Upload a local file to storage."""

    @abstractmethod
    async def delete_object(self, object_key: str) -> None:
        """Delete a single object (idempotent if missing)."""

    @abstractmethod
    async def delete_objects(self, object_keys: list[str]) -> int:
        """Delete multiple objects and return how many keys were requested/deleted."""

    async def delete_prefix(self, prefix: str) -> int:
        """Delete every object under a key prefix (e.g. 'jobs/<id>/') to prevent orphans."""
        del prefix
        return 0
