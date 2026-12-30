"""Ubicacion de datos locales.

Separacion estricta: la persistencia vive en `data/` (proyecto) o en
`%APPDATA%\\dj_automix`; el audio fuente nunca se escribe ni se modifica.
Override total con la variable de entorno `DJ_AUTOMIX_DATA` (util en tests).
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Final

ENV_DATA_DIR: Final = "DJ_AUTOMIX_DATA"
PROJECT_MARKER: Final = "pyproject.toml"
APP_DIR_NAME: Final = "dj_automix"
DB_FILE_NAME: Final = "store.sqlite"
FEEDBACK_DIR_NAME: Final = "feedback"
PROFILES_DIR_NAME: Final = "profiles"
SESSIONS_DIR_NAME: Final = "sessions"


def project_root(start: Path | None = None) -> Path | None:
    """Raiz del proyecto (carpeta con pyproject.toml) buscando hacia arriba."""
    current = start if start is not None else Path.cwd()
    for candidate in (current, *current.parents):
        if (candidate / PROJECT_MARKER).is_file():
            return candidate
    return None


def data_dir() -> Path:
    """Prioridad: `DJ_AUTOMIX_DATA` -> `data/` del proyecto -> `%APPDATA%`."""
    override = os.environ.get(ENV_DATA_DIR)
    if override:
        return Path(override).expanduser()
    root = project_root()
    if root is not None:
        return root / "data"
    return _roaming_dir() / APP_DIR_NAME


def _roaming_dir() -> Path:
    roaming = os.environ.get("APPDATA")
    if roaming:
        return Path(roaming)
    return Path.home()


def ensure_data_dir() -> Path:
    path = data_dir()
    path.mkdir(parents=True, exist_ok=True)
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
