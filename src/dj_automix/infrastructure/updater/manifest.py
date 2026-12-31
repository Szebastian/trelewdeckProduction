"""Esquema, validación SHA-256 y reglas de bloqueo para auto-update."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from dj_automix.domain.models import DomainError

_SHA256_RE: Final = re.compile(r"^[0-9a-fA-F]{64}$")
_VERSION_PART_RE: Final = re.compile(r"\d+")
_CHUNK_BYTES: Final = 64 * 1024


class UpdateBlockedError(DomainError):
    """Se intenta actualizar mientras hay mezcla o grabación activa."""


class UpdateVerificationError(DomainError):
    """El manifiesto o el archivo descargado no pasó la verificación."""


@dataclass(frozen=True, slots=True)
class UpdateManifest:
    """Metadatos de una nueva versión (`manifest.json`)."""

    version: str
    url: str
    sha256: str
    schema_version: int

    def __post_init__(self) -> None:
        if not self.version.strip():
            raise UpdateVerificationError("version vacía en manifest.json")
        if not self.url.strip().startswith(("https://", "http://")):
            raise UpdateVerificationError("url inválida en manifest.json")
        if not _SHA256_RE.match(self.sha256.strip()):
            raise UpdateVerificationError("sha256 inválido en manifest.json")
        if self.schema_version < 1:
            raise UpdateVerificationError("schema_version inválido en manifest.json")


def parse_manifest(data: dict[str, object]) -> UpdateManifest:
    """Valida y convierte un diccionario JSON en `UpdateManifest`."""
    try:
        version = str(data["version"]).strip()
        url = str(data["url"]).strip()
        sha256 = str(data["sha256"]).strip().lower()
        raw_schema = data["schema_version"]
        if not isinstance(raw_schema, (int, float, str)):
            raise UpdateVerificationError("schema_version debe ser entero")
        schema_version = int(raw_schema)
    except (KeyError, ValueError, TypeError) as exc:
        raise UpdateVerificationError(f"manifest.json incompleto o inválido: {exc}") from exc
    return UpdateManifest(
        version=version,
        url=url,
        sha256=sha256,
        schema_version=schema_version,
    )


def _version_tuple(version: str) -> tuple[int, ...]:
    nums = [int(match) for match in _VERSION_PART_RE.findall(version)]
    return tuple(nums) if nums else (0,)


def is_newer_version(candidate: str, current: str) -> bool:
    """Compara versiones semánticas simples (ej. '0.2.0' > '0.1.0')."""
    cand = list(_version_tuple(candidate))
    curr = list(_version_tuple(current))
    width = max(len(cand), len(curr))
    cand.extend([0] * (width - len(cand)))
    curr.extend([0] * (width - len(curr)))
    return tuple(cand) > tuple(curr)


def compute_file_sha256(path: Path) -> str:
    """Calcula el digest SHA-256 en streaming."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest().lower()


def verify_file_sha256(path: Path, expected_sha256: str) -> bool:
    """Verifica que `path` exista y coincida exactamente con `expected_sha256`."""
    expected = expected_sha256.strip().lower()
    if not _SHA256_RE.match(expected):
        return False
    if not path.is_file():
        return False
    return compute_file_sha256(path) == expected


def check_update_allowed(*, mixing_active: bool, recording_active: bool) -> None:
    """Bloquea cualquier descarga/aplicación si hay mezcla o grabación en curso."""
    if mixing_active and recording_active:
        raise UpdateBlockedError(
            "No se puede actualizar mientras hay una mezcla y una grabación activas."
        )
    if mixing_active:
        raise UpdateBlockedError(
            "No se puede actualizar mientras hay una mezcla en curso."
        )
    if recording_active:
        raise UpdateBlockedError(
            "No se puede actualizar mientras hay una grabación activa."
        )
