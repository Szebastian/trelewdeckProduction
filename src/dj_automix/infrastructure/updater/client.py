"""Cliente de chequeo de `manifest.json` y descarga segura con SHA-256."""
from __future__ import annotations

import json
import urllib.request
from pathlib import Path
from typing import Final

from .manifest import (
    UpdateManifest,
    UpdateVerificationError,
    check_update_allowed,
    is_newer_version,
    parse_manifest,
    verify_file_sha256,
)

_DEFAULT_TIMEOUT_SEC: Final = 15.0
_CHUNK_BYTES: Final = 64 * 1024


def fetch_manifest(manifest_url: str, *, timeout: float = _DEFAULT_TIMEOUT_SEC) -> UpdateManifest:
    """Descarga y valida `manifest.json` desde `manifest_url`."""
    with urllib.request.urlopen(manifest_url, timeout=timeout) as response:
        raw = response.read().decode("utf-8-sig")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise UpdateVerificationError("manifest.json debe ser un objeto JSON")
    return parse_manifest(data)


def check_for_update(
    manifest_url: str,
    current_version: str,
    *,
    timeout: float = _DEFAULT_TIMEOUT_SEC,
) -> UpdateManifest | None:
    """Devuelve el manifiesto si hay una versión más nueva, o `None`."""
    manifest = fetch_manifest(manifest_url, timeout=timeout)
    if is_newer_version(manifest.version, current_version):
        return manifest
    return None


def download_update(
    manifest: UpdateManifest,
    updates_dir: Path,
    *,
    mixing_active: bool = False,
    recording_active: bool = False,
    timeout: float = _DEFAULT_TIMEOUT_SEC,
) -> Path:
    """Descarga la actualización en `updates_dir` (`.part` → final) verificando SHA-256."""
    check_update_allowed(mixing_active=mixing_active, recording_active=recording_active)
    updates_dir.mkdir(parents=True, exist_ok=True)
    target_name = f"TrelewDeck-{manifest.version}.zip"
    part_path = updates_dir / f"{target_name}.part"
    final_path = updates_dir / target_name

    try:
        with (
            urllib.request.urlopen(manifest.url, timeout=timeout) as response,
            part_path.open("wb") as handle,
        ):
            while chunk := response.read(_CHUNK_BYTES):
                handle.write(chunk)
        if not verify_file_sha256(part_path, manifest.sha256):
            part_path.unlink(missing_ok=True)
            raise UpdateVerificationError(
                "El archivo descargado no coincide con el SHA-256 del manifest."
            )
        part_path.replace(final_path)
    except Exception:
        part_path.unlink(missing_ok=True)
        raise
    return final_path
