"""Versión de la app: metadata del paquete → pyproject.toml → fallback.

Nunca lanza excepción: la UI y el updater necesitan un string siempre.
"""
from __future__ import annotations

import logging
import tomllib
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Final

_LOGGER = logging.getLogger(__name__)

_PACKAGE_NAME: Final = "dj-automix"
_FALLBACK_VERSION: Final = "0.1.0-dev"
_PYPROJECT_MAX_LEVELS: Final = 4


def _version_from_metadata() -> str | None:
    """Versión declarada por `pip install -e .` o por el instalador."""
    try:
        return version(_PACKAGE_NAME)
    except PackageNotFoundError:
        return None
    except Exception as exc:  # instalación rota: no debe tumbar la UI
        _LOGGER.warning("No se pudo leer la versión del paquete: %s", exc)
        return None


def _read_pyproject_version(path: Path) -> str | None:
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        _LOGGER.warning("pyproject.toml ilegible en %s: %s", path, exc)
        return None
    project = data.get("project")
    if not isinstance(project, dict):
        return None
    if project.get("name") != _PACKAGE_NAME:
        return None
    raw = project.get("version")
    if not isinstance(raw, str) or not raw.strip():
        return None
    return raw.strip()


def _version_from_pyproject(start_dir: Path) -> str | None:
    """Busca `pyproject.toml` de `dj-automix` hacia arriba desde `start_dir`."""
    current = start_dir
    for _ in range(_PYPROJECT_MAX_LEVELS + 1):
        candidate = current / "pyproject.toml"
        if candidate.is_file():
            found = _read_pyproject_version(candidate)
            if found is not None:
                return found
        if current.parent == current:
            break
        current = current.parent
    return None


def resolve_app_version() -> str:
    """Devuelve la versión de la app; jamás lanza excepción."""
    from_metadata = _version_from_metadata()
    if from_metadata is not None:
        return from_metadata
    from_pyproject = _version_from_pyproject(Path(__file__).resolve().parent)
    if from_pyproject is not None:
        return from_pyproject
    return _FALLBACK_VERSION
