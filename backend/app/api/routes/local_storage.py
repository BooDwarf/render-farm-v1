import mimetypes
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse

from app.api.deps import SettingsDep
from app.core.security import verify_local_storage_request
from app.providers.storage.local import LocalStorageProvider

router = APIRouter(prefix="/storage/local", tags=["local-storage"])


def _ensure_local_mode_and_signature(
    *,
    settings: SettingsDep,
    method: str,
    object_key: str,
    exp: int,
    sig: str,
    content_length: int | None = None,
) -> Path:
    if settings.storage_provider != "local":
        raise HTTPException(status_code=404, detail="Local storage endpoint is disabled.")

    normalized_key = object_key.replace("\\", "/").lstrip("/")
    if not verify_local_storage_request(
        method=method,
        object_key=normalized_key,
        expires_at=exp,
        signature=sig,
        secret_key=settings.secret_key,
        content_length=content_length,
    ):
        raise HTTPException(
            status_code=403,
            detail="URL assinada inválida ou expirada.",
        )

    provider = LocalStorageProvider(settings)
    try:
        return provider.resolve_safe_path(normalized_key)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Chave de armazenamento inválida.") from exc


@router.put("/{object_key:path}", status_code=200)
async def upload_local_object(
    object_key: str,
    request: Request,
    settings: SettingsDep,
    exp: int = Query(...),
    sig: str = Query(...),
    cl: int | None = Query(default=None),
) -> Response:
    dest_path = _ensure_local_mode_and_signature(
        settings=settings,
        method="PUT",
        object_key=object_key,
        exp=exp,
        sig=sig,
        content_length=cl,
    )
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dest_path.with_suffix(dest_path.suffix + ".uploading")

    total_written = 0
    max_bytes = (
        min(settings.max_upload_size_bytes, cl)
        if cl is not None
        else settings.max_upload_size_bytes
    )
    try:
        with tmp_path.open("wb") as fh:
            async for chunk in request.stream():
                total_written += len(chunk)
                if total_written > max_bytes:
                    raise HTTPException(
                        status_code=413,
                        detail="O arquivo excede o tamanho assinado ou o limite máximo permitido.",
                    )
                fh.write(chunk)
        if cl is not None and total_written != cl:
            raise HTTPException(
                status_code=400,
                detail="O tamanho enviado não corresponde ao Content-Length assinado na URL.",
            )
        tmp_path.replace(dest_path)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise

    return Response(status_code=200, headers={"X-Uploaded-Bytes": str(total_written)})


@router.get("/{object_key:path}")
async def download_local_object(
    object_key: str,
    settings: SettingsDep,
    exp: int = Query(...),
    sig: str = Query(...),
    filename: str | None = Query(default=None),
) -> FileResponse:
    file_path = _ensure_local_mode_and_signature(
        settings=settings,
        method="GET",
        object_key=object_key,
        exp=exp,
        sig=sig,
    )
    if not file_path.is_file():
        raise HTTPException(status_code=404, detail="Arquivo não encontrado no storage local.")

    media_type, _ = mimetypes.guess_type(str(file_path))
    return FileResponse(
        path=file_path,
        media_type=media_type or "application/octet-stream",
        filename=filename,
    )
