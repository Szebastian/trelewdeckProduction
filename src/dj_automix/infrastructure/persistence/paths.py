"""Ubicación de datos locales en Windows y modo desarrollo.

Separación estricta:
- En ejecución empaquetada (o Windows sin `DJ_AUTOMIX_DATA` y sin modo dev local),
  los datos viven en `%LocalAppData%\\TrelewDeck\\data\\` y las descargas de
  actualización en `%LocalAppData%\\TrelewDeck\\updates\\`.
- El audio fuente nunca se escribe ni se modifica.
- Override total con la variable de entorno `DJ_AUTOMIX_DATA` (útil en tests).
"""
from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final

ENV_DATA_DIR: Final = "DJ_AUTOMIX_DATA"
PROJECT_MARKER: Final = "pyproject.toml"
APP_DIR_NAME: Final = "TrelewDeck"
LEGACY_APP_DIR_NAME: Final = "dj_automix"
DATA_SUBDIR_NAME: Final = "data"
UPDATES_SUBDIR_NAME: Final = "updates"
DB_FILE_NAME: Final = "store.sqlite"
FEEDBACK_DIR_NAME: Final = "feedback"
PROFILES_DIR_NAME: Final = "profiles"
SESSIONS_DIR_NAME: Final = "sessions"

_LEGACY_FILES: Final[tuple[str, ...]] = (DB_FILE_NAME,)
_LEGACY_SUBDIRS: Final[tuple[str, ...]] = (
    FEEDBACK_DIR_NAME,
    PROFILES_DIR_NAME,
    SESSIONS_DIR_NAME,
)


def project_root(start: Path | None = None) -> Path | None:
    """Raíz del proyecto (carpeta con pyproject.toml) buscando hacia arriba."""
    current = start if start is not None else Path.cwd()
    for candidate in (current, *current.parents):
        if (candidate / PROJECT_MARKER).is_file():
            return candidate
    return None


def _roaming_dir(env: Mapping[str, str]) -> Path:
    roaming = env.get("APPDATA")
    if roaming:
        return Path(roaming)
    return Path.home()


def resolve_local_app_dir(
    env: Mapping[str, str] | None = None,
) -> Path:
    """Carpeta base por usuario en Windows (`%LocalAppData%\\TrelewDeck`)."""
    environ = env if env is not None else os.environ
    local_app = environ.get("LOCALAPPDATA")
    if local_app:
        return Path(local_app).expanduser() / APP_DIR_NAME
    return _roaming_dir(environ) / APP_DIR_NAME


def resolve_data_dir(
    *,
    env: Mapping[str, str] | None = None,
    frozen: bool | None = None,
    root: Path | None = None,
    platform: str | None = None,
) -> Path:
    """Resuelve la carpeta de datos de forma pura y testeable.

    Prioridad:
    1. `DJ_AUTOMIX_DATA` (override explícito para tests/debug).
    2. Ejecutable empaquetado (`frozen=True`): `%LocalAppData%\\TrelewDeck\\data`.
    3. Windows (`win32`): `%LocalAppData%\\TrelewDeck\\data` (si no existe `repo/data` legacy
       en modo desarrollo; si `repo/data` existe, mantiene compatibilidad en dev).
    4. Otros entornos dev: `repo/data` -> `%APPDATA%\\dj_automix`.
    """
    environ = env if env is not None else os.environ
    override = environ.get(ENV_DATA_DIR)
    if override:
        return Path(override).expanduser()

    is_frozen = bool(getattr(sys, "frozen", False)) if frozen is None else frozen
    plat = sys.platform if platform is None else platform
    detected_root = root if root is not None else project_root()

    if is_frozen:
        return resolve_local_app_dir(environ) / DATA_SUBDIR_NAME

    if plat == "win32":
        if detected_root is not None:
            legacy_repo_data = detected_root / DATA_SUBDIR_NAME
            if legacy_repo_data.is_dir():
                return legacy_repo_data
        return resolve_local_app_dir(environ) / DATA_SUBDIR_NAME

    if detected_root is not None:
        return detected_root / DATA_SUBDIR_NAME
    return _roaming_dir(environ) / LEGACY_APP_DIR_NAME


def resolve_updates_dir(env: Mapping[str, str] | None = None) -> Path:
    """Carpeta de descargas de auto-update (`%LocalAppData%\\TrelewDeck\\updates`)."""
    environ = env if env is not None else os.environ
    override = environ.get(ENV_DATA_DIR)
    if override:
        return Path(override).expanduser() / UPDATES_SUBDIR_NAME
    return resolve_local_app_dir(environ) / UPDATES_SUBDIR_NAME


def migrate_legacy_data_if_needed(
    target_dir: Path,
    legacy_dirs: Sequence[Path],
) -> tuple[str, ...]:
    """Copia datos existentes desde ubicaciones legacy si no existen en `target_dir`.

    Nunca elimina ni modifica los archivos originales ni el audio fuente.
    """
    target_dir.mkdir(parents=True, exist_ok=True)
    migrated: list[str] = []
    for legacy in legacy_dirs:
        if not legacy.is_dir() or legacy.resolve() == target_dir.resolve():
            continue
        for filename in _LEGACY_FILES:
            src = legacy / filename
            dst = target_dir / filename
            if src.is_file() and not dst.exists():
                shutil.copy2(src, dst)
                migrated.append(filename)
        for subdir in _LEGACY_SUBDIRS:
            src_dir = legacy / subdir
            dst_dir = target_dir / subdir
            if not src_dir.is_dir():
                continue
            dst_dir.mkdir(parents=True, exist_ok=True)
            for item in src_dir.iterdir():
                dst_item = dst_dir / item.name
                if item.is_file() and not dst_item.exists():
                    shutil.copy2(item, dst_item)
                    migrated.append(f"{subdir}/{item.name}")
    return tuple(migrated)


def data_dir() -> Path:
    """Directorio activo de persistencia."""
    return resolve_data_dir()


def updates_dir() -> Path:
    """Directorio activo de descargas de actualizaciones."""
    path = resolve_updates_dir()
    path.mkdir(parents=True, exist_ok=True)
    return path


def ensure_data_dir() -> Path:
    path = data_dir()
    path.mkdir(parents=True, exist_ok=True)
    if not os.environ.get(ENV_DATA_DIR):
        candidates: list[Path] = []
        root = project_root()
        if root is not None:
            candidates.append(root / DATA_SUBDIR_NAME)
        candidates.append(_roaming_dir(os.environ) / LEGACY_APP_DIR_NAME)
        migrate_legacy_data_if_needed(path, candidates)
    return path


def feedback_dir() -> Path:
    path = ensure_data_dir() / FEEDBACK_DIR_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def midi_profiles_dir() -> Path:
    path = ensure_data_dir() / PROFILES_DIR_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def midi_sessions_dir() -> Path:
    path = ensure_data_dir() / SESSIONS_DIR_NAME
    path.mkdir(parents=True, exist_ok=True)
    return path


def db_path() -> Path:
    return ensure_data_dir() / DB_FILE_NAME
