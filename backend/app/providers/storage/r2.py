import asyncio
from pathlib import Path
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from app.core.config import Settings
from app.providers.storage.base import PresignedUrl, StorageProvider


class R2StorageProvider(StorageProvider):
    """Cloudflare R2 storage implementation using S3-compatible boto3 API."""

    def __init__(self, settings: Settings) -> None:
        self._bucket = settings.r2_bucket_name
        self._default_expires = settings.presigned_url_expires_seconds
        endpoint_url = settings.r2_endpoint_url or (
            f"https://{settings.r2_account_id}.r2.cloudflarestorage.com"
            if settings.r2_account_id
            else None
        )
        if not endpoint_url:
            raise ValueError(
                "R2_ENDPOINT_URL or R2_ACCOUNT_ID must be configured when STORAGE_PROVIDER=r2."
            )

        self._client: Any = boto3.client(
            "s3",
            endpoint_url=endpoint_url,
            aws_access_key_id=settings.r2_access_key_id,
            aws_secret_access_key=settings.r2_secret_access_key,
            region_name="auto",
            config=Config(signature_version="s3v4"),
        )

    async def generate_presigned_upload_url(
        self,
        object_key: str,
        *,
        content_type: str = "application/octet-stream",
        expires_in_seconds: int | None = None,
        content_length: int | None = None,
    ) -> PresignedUrl:
        ttl = expires_in_seconds or self._default_expires
        params: dict[str, Any] = {
            "Bucket": self._bucket,
            "Key": object_key,
            "ContentType": content_type,
        }
        if content_length is not None and content_length > 0:
            # S3v4 binds ContentLength into the signed request so oversized uploads are rejected
            params["ContentLength"] = int(content_length)

        url = await asyncio.to_thread(
            self._client.generate_presigned_url,
            "put_object",
            Params=params,
            ExpiresIn=ttl,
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
        params: dict[str, Any] = {
            "Bucket": self._bucket,
            "Key": object_key,
        }
        if download_filename:
            safe_name = download_filename.replace('"', "")
            params["ResponseContentDisposition"] = f'attachment; filename="{safe_name}"'

        url = await asyncio.to_thread(
            self._client.generate_presigned_url,
            "get_object",
            Params=params,
            ExpiresIn=ttl,
        )
        return PresignedUrl(
            url=url,
            method="GET",
            expires_in_seconds=ttl,
            headers={},
        )

    async def get_object_size(self, object_key: str) -> int | None:
        def _head() -> int | None:
            try:
                response = self._client.head_object(Bucket=self._bucket, Key=object_key)
                return int(response["ContentLength"])
            except ClientError as exc:
                code = str(exc.response.get("Error", {}).get("Code", ""))
                if code in {"404", "NoSuchKey", "NotFound"}:
                    return None
                raise

        return await asyncio.to_thread(_head)

    async def read_bytes_prefix(self, object_key: str, max_bytes: int = 65536) -> bytes:
        def _read_range() -> bytes:
            response = self._client.get_object(
                Bucket=self._bucket,
                Key=object_key,
                Range=f"bytes=0-{max_bytes - 1}",
            )
            body = response["Body"]
            try:
                return bytes(body.read(max_bytes))
            finally:
                body.close()

        return await asyncio.to_thread(_read_range)

    async def download_to_path(self, object_key: str, destination: Path) -> Path:
        destination.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(
            self._client.download_file,
            self._bucket,
            object_key,
            str(destination),
        )
        return destination

    async def upload_from_path(
        self,
        source: Path,
        object_key: str,
        *,
        content_type: str = "application/octet-stream",
    ) -> None:
        await asyncio.to_thread(
            self._client.upload_file,
            str(source),
            self._bucket,
            object_key,
            ExtraArgs={"ContentType": content_type},
        )

    async def delete_object(self, object_key: str) -> None:
        await asyncio.to_thread(
            self._client.delete_object,
            Bucket=self._bucket,
            Key=object_key,
        )

    async def delete_objects(self, object_keys: list[str]) -> int:
        unique_keys = [k for k in dict.fromkeys(object_keys) if k]
        if not unique_keys:
            return 0

        deleted_count = 0
        for idx in range(0, len(unique_keys), 1000):
            batch = unique_keys[idx : idx + 1000]
            response = await asyncio.to_thread(
                self._client.delete_objects,
                Bucket=self._bucket,
                Delete={"Objects": [{"Key": k} for k in batch], "Quiet": True},
            )
            errors = response.get("Errors", [])
            if errors:
                first = errors[0]
                raise RuntimeError(
                    f"R2 failed to delete {len(errors)} object(s); first: "
                    f"{first.get('Key')} ({first.get('Code')})"
                )
            deleted_count += len(batch)
        return deleted_count

    async def delete_prefix(self, prefix: str) -> int:
        """List and delete all R2 objects under a prefix (e.g. 'jobs/<id>/')."""
        cleaned = prefix.replace("\\", "/").lstrip("/")
        if not cleaned or ".." in cleaned.split("/"):
            raise ValueError(f"Invalid R2 prefix: {prefix!r}")
        if not cleaned.endswith("/"):
            cleaned = f"{cleaned}/"

        def _list_all_keys() -> list[str]:
            keys: list[str] = []
            continuation_token: str | None = None
            while True:
                kwargs: dict[str, Any] = {"Bucket": self._bucket, "Prefix": cleaned}
                if continuation_token:
                    kwargs["ContinuationToken"] = continuation_token
                resp = self._client.list_objects_v2(**kwargs)
                for obj in resp.get("Contents", []):
                    key = obj.get("Key")
                    if key:
                        keys.append(str(key))
                if not resp.get("IsTruncated"):
                    break
                continuation_token = resp.get("NextContinuationToken")
            return keys

        keys = await asyncio.to_thread(_list_all_keys)
        if not keys:
            return 0
        return await self.delete_objects(keys)
