import gzip

import pytest
import zstandard as zstd

from app.core.exceptions import FileValidationError
from app.services.blend_validator import (
    MAX_BLEND_SIZE_BYTES,
    sanitize_and_validate_filename,
    validate_blend_magic_bytes,
    validate_file_size,
)


def test_sanitize_and_validate_filename_accepts_blend() -> None:
    assert sanitize_and_validate_filename("cena_principal.blend") == "cena_principal.blend"
    assert sanitize_and_validate_filename(r"C:\projetos\meu arquivo.BLEND") == "meu arquivo.BLEND"
    assert sanitize_and_validate_filename("/tmp/nested/scene_01.blend") == "scene_01.blend"


def test_sanitize_and_validate_filename_rejects_zip_and_other_formats() -> None:
    with pytest.raises(FileValidationError, match=r"\.zip"):
        sanitize_and_validate_filename("projeto_texturas.zip")

    with pytest.raises(FileValidationError, match=r"\.blend"):
        sanitize_and_validate_filename("modelo.fbx")

    with pytest.raises(FileValidationError):
        sanitize_and_validate_filename("   ")


def test_validate_file_size_boundaries() -> None:
    validate_file_size(1)
    validate_file_size(MAX_BLEND_SIZE_BYTES)

    with pytest.raises(FileValidationError, match="vazio"):
        validate_file_size(0)

    with pytest.raises(FileValidationError, match="1 GB"):
        validate_file_size(MAX_BLEND_SIZE_BYTES + 1)


def test_magic_bytes_accepts_raw_blend_v4_and_v5() -> None:
    assert validate_blend_magic_bytes(b"BLENDER-v402REND" + b"\x00" * 64) == "raw"
    assert validate_blend_magic_bytes(b"BLENDER17-01v0503" + b"\x00" * 64) == "raw"


def test_magic_bytes_accepts_gzip_blend() -> None:
    compressed = gzip.compress(b"BLENDER-v306" + b"\x00" * 128)
    assert validate_blend_magic_bytes(compressed) == "gzip"


def test_magic_bytes_accepts_zstd_blend() -> None:
    cctx = zstd.ZstdCompressor()
    compressed = cctx.compress(b"BLENDER17-01v0503" + b"\x00" * 128)
    assert validate_blend_magic_bytes(compressed) == "zstd"


@pytest.mark.parametrize(
    "payload",
    [
        b"",
        b"PK\x03\x04fake zip renamed to blend",
        b"NOT_A_BLEND_FILE_HEADER_123456",
        gzip.compress(b"Hello world not a blend file"),
        zstd.ZstdCompressor().compress(b"Random binary payload"),
        b"\x1f\x8bcorrupted_gzip_stream",
        b"\x28\xb5\x2f\xfdcorrupted_zstd_stream",
    ],
)
def test_magic_bytes_rejects_invalid_payloads(payload: bytes) -> None:
    with pytest.raises(FileValidationError):
        validate_blend_magic_bytes(payload)
