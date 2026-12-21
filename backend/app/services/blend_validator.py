import io
import re
import zlib
from typing import Literal

import zstandard as zstd

from app.core.exceptions import FileValidationError

MAX_BLEND_SIZE_BYTES = 1_073_741_824  # 1 GB
BLEND_MAGIC = b"BLENDER"
GZIP_MAGIC = b"\x1f\x8b"
ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"
MIN_BLEND_HEADER_LEN = 12
MAX_DECOMPRESSED_PROBE_BYTES = 64

BlendCompression = Literal["raw", "gzip", "zstd"]

_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._ -]")


def sanitize_and_validate_filename(filename: str) -> str:
    """Validate that the uploaded filename is a .blend file and strip unsafe path chars."""
    raw = (filename or "").strip()
    # Extract basename handling both Windows and POSIX separators
    basename = raw.replace("\\", "/").split("/")[-1].strip()
    if not basename or basename in {".", ".."}:
        raise FileValidationError("Nome de arquivo inválido.")

    lower = basename.lower()
    if lower.endswith(".zip"):
        raise FileValidationError(
            "Arquivos .zip não são suportados na v1.0. Envie diretamente o arquivo .blend "
            "com as texturas empacotadas (File > External Data > Pack Resources)."
        )
    if not lower.endswith(".blend"):
        raise FileValidationError(
            "Formato de arquivo inválido. Apenas arquivos .blend do Blender são aceitos."
        )

    cleaned = _SAFE_FILENAME_RE.sub("_", basename)
    if len(cleaned) > 255:
        cleaned = cleaned[:249] + ".blend"
    return cleaned


def validate_file_size(
    file_size_bytes: int,
    *,
    max_size_bytes: int = MAX_BLEND_SIZE_BYTES,
) -> None:
    """Validate that the file size is positive and within the 1 GB limit."""
    if file_size_bytes <= 0:
        raise FileValidationError("O arquivo enviado está vazio.")
    if file_size_bytes > max_size_bytes:
        limit_gb = max_size_bytes / (1024**3)
        raise FileValidationError(
            f"O arquivo excede o limite máximo permitido de {limit_gb:.0f} GB."
        )


def _has_valid_blend_header(data: bytes) -> bool:
    return len(data) >= MIN_BLEND_HEADER_LEN and data.startswith(BLEND_MAGIC)


def validate_blend_magic_bytes(prefix: bytes) -> BlendCompression:
    """Validate .blend magic bytes supporting raw, gzip, and zstd-compressed .blend files."""
    if not prefix or len(prefix) < 4:
        raise FileValidationError(
            "O arquivo é muito pequeno ou corrompido para ser um .blend válido."
        )

    # 1. Uncompressed .blend
    if prefix.startswith(BLEND_MAGIC):
        if _has_valid_blend_header(prefix):
            return "raw"
        raise FileValidationError(
            "Cabeçalho .blend incompleto ou corrompido."
        )

    # 2. Gzip-compressed .blend
    if prefix.startswith(GZIP_MAGIC):
        try:
            decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)
            decompressed = decompressor.decompress(prefix, MAX_DECOMPRESSED_PROBE_BYTES)
        except zlib.error as exc:
            raise FileValidationError(
                "Arquivo gzip corrompido ou não reconhecido como .blend válido."
            ) from exc
        if _has_valid_blend_header(decompressed):
            return "gzip"
        raise FileValidationError(
            "O arquivo compactado não contém um cabeçalho .blend válido do Blender."
        )

    # 3. Zstandard-compressed .blend (default since Blender 3.0+)
    if prefix.startswith(ZSTD_MAGIC):
        try:
            dctx = zstd.ZstdDecompressor()
            with dctx.stream_reader(io.BytesIO(prefix), read_across_frames=False) as reader:
                decompressed = reader.read(MAX_DECOMPRESSED_PROBE_BYTES)
        except zstd.ZstdError as exc:
            raise FileValidationError(
                "Arquivo zstd corrompido ou não reconhecido como .blend válido."
            ) from exc
        if _has_valid_blend_header(decompressed):
            return "zstd"
        raise FileValidationError(
            "O arquivo compactado não contém um cabeçalho .blend válido do Blender."
        )

    raise FileValidationError(
        "O arquivo não é um .blend válido do Blender (assinatura binária inválida)."
    )
