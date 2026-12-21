import asyncio
import contextlib
import json
import logging
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core.exceptions import DomainError

logger = logging.getLogger(__name__)

INSPECT_START_MARKER = "<<<INSPECT_JSON>>>"
INSPECT_END_MARKER = "<<<END_INSPECT_JSON>>>"

INSPECT_SCRIPT_PATH = Path(__file__).resolve().parents[2] / "worker" / "inspect.py"

SUPPORTED_IMAGE_FORMATS = frozenset(
    {
        "PNG",
        "JPEG",
        "OPEN_EXR",
        "OPEN_EXR_MULTILAYER",
        "TIFF",
        "BMP",
        "TARGA",
        "TARGA_RAW",
        "WEBP",
    }
)

VIDEO_OUTPUT_FORMATS = frozenset({"FFMPEG", "AVI_JPEG", "AVI_RAW"})

MIN_RECOMMENDED_BLENDER_VERSION = (4, 2, 0)

DEFAULT_MAX_FRAMES = 1000
DEFAULT_MAX_RESOLUTION_WIDTH = 8192
DEFAULT_MAX_RESOLUTION_HEIGHT = 8192
DEFAULT_MAX_SAMPLES = 4096

# Allowlist of OS-level environment variables safe for the local Blender inspection subprocess.
# Never inherit DATABASE_URL, SECRET_KEY, R2_*, MERCADOPAGO_*, or INTERNAL_* tokens.
_SAFE_INSPECT_ENV_KEYS = frozenset(
    {
        "PATH",
        "PATHEXT",
        "SYSTEMROOT",
        "SYSTEMDRIVE",
        "WINDIR",
        "COMSPEC",
        "TEMP",
        "TMP",
        "USERPROFILE",
        "LOCALAPPDATA",
        "APPDATA",
        "PROGRAMFILES",
        "PROGRAMFILES(X86)",
        "COMMONPROGRAMFILES",
        "HOME",
        "LANG",
        "LC_ALL",
    }
)

_inspect_semaphore: asyncio.Semaphore | None = None
_inspect_semaphore_limit: int = 0


def _get_inspect_semaphore(max_concurrency: int) -> asyncio.Semaphore:
    global _inspect_semaphore, _inspect_semaphore_limit
    limit = max(1, max_concurrency)
    if _inspect_semaphore is None or _inspect_semaphore_limit != limit:
        _inspect_semaphore = asyncio.Semaphore(limit)
        _inspect_semaphore_limit = limit
    return _inspect_semaphore


def build_sanitized_inspect_env() -> dict[str, str]:
    """Return a minimal environment stripped of DB, storage, payment, and app secrets."""
    env = {k: v for k, v in os.environ.items() if k.upper() in _SAFE_INSPECT_ENV_KEYS}
    env["PYTHONUTF8"] = "1"
    return env


def _build_posix_memory_limiter(memory_limit_mb: int | None) -> Any:
    """Build a POSIX preexec_fn capping virtual memory (RLIMIT_AS) against decompression bombs."""
    if os.name == "nt" or not memory_limit_mb or memory_limit_mb <= 0:
        return None
    try:
        import resource
    except ImportError:
        return None

    limit_bytes = int(memory_limit_mb) * 1024 * 1024

    def _set_limits() -> None:
        with contextlib.suppress(ValueError, OSError):
            resource.setrlimit(resource.RLIMIT_AS, (limit_bytes, limit_bytes))

    return _set_limits


class InspectionExecutionError(DomainError):
    """Raised when Blender headless inspection fails to execute or times out."""


@dataclass(frozen=True, slots=True)
class InspectionEvaluation:
    accepted: bool
    rejection_reasons: list[str]
    warnings: list[str]
    effective_output_format: str
    output_format_overridden: bool
    normalized_report: dict[str, Any]


def build_inspect_command(
    *,
    blender_executable: str,
    blend_path: Path,
    inspect_script_path: Path = INSPECT_SCRIPT_PATH,
) -> list[str]:
    """Build the hardened Blender CLI command (never runs embedded Python scripts)."""
    return [
        blender_executable,
        "--background",
        "--factory-startup",
        "--disable-autoexec",
        str(blend_path),
        "--python",
        str(inspect_script_path),
    ]


def extract_inspection_json(stdout: str) -> dict[str, Any]:
    """Extract and parse JSON payload between inspect markers from Blender stdout."""
    start_idx = stdout.find(INSPECT_START_MARKER)
    if start_idx == -1:
        raise InspectionExecutionError(
            "Não foi possível ler o relatório de inspeção do Blender (marcador ausente)."
        )
    content_start = start_idx + len(INSPECT_START_MARKER)
    end_idx = stdout.find(INSPECT_END_MARKER, content_start)
    if end_idx == -1:
        raise InspectionExecutionError(
            "Relatório de inspeção do Blender incompleto (marcador final ausente)."
        )

    raw_json = stdout[content_start:end_idx].strip()
    try:
        parsed = json.loads(raw_json)
    except json.JSONDecodeError as exc:
        raise InspectionExecutionError(
            "Falha ao decodificar o JSON de inspeção retornado pelo Blender."
        ) from exc

    if not isinstance(parsed, dict):
        raise InspectionExecutionError("Formato inesperado no JSON de inspeção do Blender.")
    return parsed


def parse_version_tuple(version_str: str | None) -> tuple[int, int, int] | None:
    """Parse a semantic version string like '5.3.0' into a 3-int tuple."""
    if not version_str:
        return None
    parts = [p for p in version_str.strip().split(".") if p.isdigit()]
    if len(parts) < 2:
        return None
    major = int(parts[0])
    minor = int(parts[1])
    patch = int(parts[2]) if len(parts) >= 3 else 0
    return (major, minor, patch)


def evaluate_inspection_report(
    raw_report: dict[str, Any],
    *,
    worker_blender_version: str,
    max_frames: int = DEFAULT_MAX_FRAMES,
    max_resolution_width: int = DEFAULT_MAX_RESOLUTION_WIDTH,
    max_resolution_height: int = DEFAULT_MAX_RESOLUTION_HEIGHT,
    max_samples: int = DEFAULT_MAX_SAMPLES,
) -> InspectionEvaluation:
    """Apply Cycles-only + resource limit acceptance/rejection rules and build PT-BR messages."""
    rejection_reasons: list[str] = []
    warnings: list[str] = []

    render_engine = str(raw_report.get("render_engine", "")).upper()
    if render_engine != "CYCLES":
        if "EEVEE" in render_engine:
            rejection_reasons.append(
                f"Motor de renderização '{render_engine}' (EEVEE) não é suportado na v1.0. "
                "Altere o Render Engine da cena para Cycles (CYCLES) e envie o arquivo novamente."
            )
        else:
            rejection_reasons.append(
                f"Motor de renderização '{render_engine or 'DESCONHECIDO'}' não é suportado. "
                "Esta plataforma aceita exclusivamente projetos configurados para Cycles."
            )

    if raw_report.get("has_camera") is False:
        rejection_reasons.append(
            "Nenhuma câmera ativa foi encontrada na cena. Defina uma câmera ativa antes de enviar."
        )

    frame_start = int(raw_report.get("frame_start", 1))
    frame_end = int(raw_report.get("frame_end", 1))
    frame_step = max(1, int(raw_report.get("frame_step", 1)))
    total_frames = int(raw_report.get("total_frames", 0))
    if total_frames <= 0 or frame_end < frame_start:
        rejection_reasons.append(
            f"Intervalo de frames inválido ({frame_start} a {frame_end}). "
            "Verifique os parâmetros Frame Start e Frame End na cena."
        )
    elif max_frames > 0 and total_frames > max_frames:
        rejection_reasons.append(
            f"A cena possui {total_frames} frames, excedendo o limite máximo de "
            f"{max_frames} frames por job. Divida o intervalo em envios menores."
        )

    resolution_x = int(raw_report.get("resolution_x", 0))
    resolution_y = int(raw_report.get("resolution_y", 0))
    resolution_percentage = int(raw_report.get("resolution_percentage", 100))
    samples = int(raw_report.get("samples", 0))

    effective_x = round(resolution_x * resolution_percentage / 100)
    effective_y = round(resolution_y * resolution_percentage / 100)
    if (resolution_x > 0 or resolution_y > 0) and (
        effective_x <= 0
        or effective_y <= 0
        or (max_resolution_width > 0 and effective_x > max_resolution_width)
        or (max_resolution_height > 0 and effective_y > max_resolution_height)
    ):
        rejection_reasons.append(
            f"Resolução efetiva ({effective_x} × {effective_y}) fora do limite permitido "
            f"(máximo {max_resolution_width} × {max_resolution_height})."
        )

    if max_samples > 0 and samples > max_samples:
        rejection_reasons.append(
            f"A cena está configurada com {samples} amostras no Cycles, acima do limite "
            f"máximo de {max_samples} amostras por job."
        )

    # Unpacked external textures/assets -> reject with step-by-step Pack Resources guide
    missing_files = list(raw_report.get("missing_files") or [])
    if missing_files:
        preview_names: list[str] = []
        for item in missing_files[:5]:
            if isinstance(item, dict):
                preview_names.append(str(item.get("filepath") or item.get("name") or "arquivo"))
            else:
                preview_names.append(str(item))
        extra_count = max(0, len(missing_files) - 5)
        extra_suffix = f" (e mais {extra_count})" if extra_count else ""
        rejection_reasons.append(
            f"Foram encontrados {len(missing_files)} arquivo(s) externo(s) não empacotado(s): "
            f"{', '.join(preview_names)}{extra_suffix}. "
            "No Blender, acesse File > External Data > Pack Resources "
            "(Arquivo > Dados Externos > Empacotar Recursos), "
            "salve o arquivo .blend e envie novamente."
        )

    # Physics caches: external missing cache -> REJECT; unbaked live sim -> WARNING
    physics_items = list(raw_report.get("unbaked_physics_warnings") or [])
    for item in physics_items:
        if not isinstance(item, dict):
            warnings.append(str(item))
            continue
        severity = str(item.get("severity", "warning")).lower()
        obj_name = str(item.get("object", "Objeto"))
        mod_name = str(item.get("modifier", "Simulação"))
        physics_type = str(item.get("physics_type", "Física"))
        filepath = str(item.get("filepath", ""))

        if severity == "error":
            path_hint = f" ({filepath})" if filepath else ""
            rejection_reasons.append(
                f"Cache externo de física ausente ou não portátil em '{obj_name}' "
                f"({physics_type} / {mod_name}){path_hint}. "
                "Remova a dependência de cache externo em disco ou converta "
                "a simulação antes de enviar."
            )
        else:
            warnings.append(
                f"Simulação sem bake detectada em '{obj_name}' ({physics_type} / {mod_name}). "
                "O resultado pode variar entre frames; recomendamos fazer o bake "
                "antes do render final."
            )

    # Output format check: preserve valid image formats; override video formats to PNG
    raw_format = str(raw_report.get("file_format", "PNG")).upper()
    if raw_format in SUPPORTED_IMAGE_FORMATS:
        effective_output_format = raw_format
        output_format_overridden = False
    else:
        effective_output_format = "PNG"
        output_format_overridden = True
        format_label = "vídeo" if raw_format in VIDEO_OUTPUT_FORMATS else "não suportado"
        warnings.append(
            f"O formato de saída '{raw_format}' ({format_label}) será convertido automaticamente "
            "para sequência de imagens PNG para permitir reaproveitamento "
            "das prévias e entrega em .zip."
        )

    # Blender version compatibility check (accept 4.2+ and 5.x; warn on major mismatch)
    file_ver_str = str(raw_report.get("file_blender_version") or "")
    runtime_ver_str = str(raw_report.get("blender_version") or "")
    file_ver = parse_version_tuple(file_ver_str)
    worker_ver = parse_version_tuple(worker_blender_version)
    runtime_ver = parse_version_tuple(runtime_ver_str)

    if file_ver is not None and file_ver < MIN_RECOMMENDED_BLENDER_VERSION:
        warnings.append(
            f"O arquivo foi salvo no Blender {file_ver_str} (anterior ao 4.2 LTS). "
            "Verifique cuidadosamente as prévias visuais antes de aprovar o render completo."
        )

    if file_ver is not None and worker_ver is not None and file_ver[0] != worker_ver[0]:
        warnings.append(
            f"Divergência de versão maior do Blender: arquivo salvo em {file_ver_str}, "
            f"enquanto o worker configurado usa Blender {worker_blender_version}. "
            "Confira as prévias para garantir fidelidade visual."
        )
    elif runtime_ver is not None and worker_ver is not None and runtime_ver[0] != worker_ver[0]:
        warnings.append(
            f"Divergência de versão maior entre o inspetor ({runtime_ver_str}) "
            f"e o worker configurado ({worker_blender_version})."
        )

    accepted = len(rejection_reasons) == 0

    normalized_report: dict[str, Any] = {
        "blender_version": runtime_ver_str,
        "file_blender_version": file_ver_str,
        "scene_name": raw_report.get("scene_name"),
        "render_engine": render_engine,
        "has_camera": bool(raw_report.get("has_camera", True)),
        "frame_start": frame_start,
        "frame_end": frame_end,
        "frame_step": frame_step,
        "total_frames": total_frames,
        "resolution_x": resolution_x,
        "resolution_y": resolution_y,
        "resolution_percentage": resolution_percentage,
        "samples": samples,
        "file_format": raw_format,
        "effective_output_format": effective_output_format,
        "output_format_overridden": output_format_overridden,
        "missing_files": missing_files,
        "unbaked_physics_warnings": physics_items,
        "warnings": warnings,
        "rejection_reasons": rejection_reasons,
        "accepted": accepted,
    }

    return InspectionEvaluation(
        accepted=accepted,
        rejection_reasons=rejection_reasons,
        warnings=warnings,
        effective_output_format=effective_output_format,
        output_format_overridden=output_format_overridden,
        normalized_report=normalized_report,
    )


def _run_blender_inspect_sync(
    *,
    blender_executable: str,
    blend_path: Path,
    timeout_seconds: int,
    inspect_script_path: Path = INSPECT_SCRIPT_PATH,
    memory_limit_mb: int | None = 2048,
) -> dict[str, Any]:
    cmd = build_inspect_command(
        blender_executable=blender_executable,
        blend_path=blend_path,
        inspect_script_path=inspect_script_path,
    )
    logger.info("Running sanitized headless Blender inspection: %s", cmd)
    popen_kwargs: dict[str, Any] = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "env": build_sanitized_inspect_env(),
    }
    limiter = _build_posix_memory_limiter(memory_limit_mb)
    if limiter is not None:
        popen_kwargs["preexec_fn"] = limiter

    try:
        proc = subprocess.Popen(cmd, **popen_kwargs)
    except FileNotFoundError as exc:
        raise InspectionExecutionError(
            f"Executável do Blender não encontrado em '{blender_executable}'. "
            "Verifique a variável BLENDER_EXECUTABLE no arquivo .env."
        ) from exc

    try:
        stdout, stderr = proc.communicate(timeout=timeout_seconds)
    except subprocess.TimeoutExpired as exc:
        proc.kill()
        proc.communicate()
        raise InspectionExecutionError(
            f"A inspeção do arquivo excedeu o tempo limite de {timeout_seconds}s "
            "e foi interrompida."
        ) from exc

    if proc.returncode != 0:
        logger.error(
            "Blender inspection exited with code %s. stderr=%s",
            proc.returncode,
            stderr[-1000:],
        )
        raise InspectionExecutionError(
            "O Blender falhou ao abrir ou inspecionar o arquivo .blend. "
            "Verifique se o arquivo não está corrompido."
        )

    return extract_inspection_json(stdout)


async def run_blender_inspection(
    *,
    blender_executable: str,
    blend_path: Path,
    timeout_seconds: int = 30,
    inspect_script_path: Path = INSPECT_SCRIPT_PATH,
    max_concurrency: int = 2,
    memory_limit_mb: int | None = 2048,
) -> dict[str, Any]:
    """Run sanitized Blender inspection off the event loop with concurrency & memory caps."""
    sem = _get_inspect_semaphore(max_concurrency)
    async with sem:
        return await asyncio.to_thread(
            _run_blender_inspect_sync,
            blender_executable=blender_executable,
            blend_path=blend_path,
            timeout_seconds=timeout_seconds,
            inspect_script_path=inspect_script_path,
            memory_limit_mb=memory_limit_mb,
        )
