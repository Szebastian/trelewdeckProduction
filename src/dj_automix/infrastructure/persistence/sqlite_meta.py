"""Repositorio SQLite de metadatos clave-valor del set."""
from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from . import paths

_SCHEMA: Final = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
)
"""

_UPSERT: Final = (
    "INSERT INTO meta (key, value, updated_at) VALUES (?, ?, ?) "
    "ON CONFLICT(key) DO UPDATE SET value = excluded.value, "
    "updated_at = excluded.updated_at"
)

_SELECT: Final = "SELECT value FROM meta WHERE key = ?"


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


class SqliteMetaRepository:
    """Metadatos del set (p. ej. el nombre) en `data/store.sqlite`."""

    def __init__(self, db_path: Path | None = None) -> None:
        self._db_path = db_path if db_path is not None else paths.db_path()

    def _connect(self) -> sqlite3.Connection:
        # Mismo criterio que paths.midi_*_dir(): el directorio debe existir
        # aunque la ruta venga de un override (p. ej. tests con tmp_path).
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        return sqlite3.connect(str(self._db_path))

    def get(self, key: str) -> str | None:
        with closing(self._connect()) as connection:
            connection.executescript(_SCHEMA)
            row = connection.execute(_SELECT, (key,)).fetchone()
        if row is None:
            return None
        return str(row[0])

    def set(self, key: str, value: str) -> None:
        with closing(self._connect()) as connection:
            connection.executescript(_SCHEMA)
            connection.execute(_UPSERT, (key, value, _now_iso()))
            connection.commit()
