"""Repositorio SQLite de pistas analizadas (Fase 1)."""
from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from ...domain.models import TrackAnalysis
from . import codec, paths

_SCHEMA: Final = """
CREATE TABLE IF NOT EXISTS tracks (
    path TEXT PRIMARY KEY,
    payload TEXT NOT NULL,
    updated_at TEXT NOT NULL
)
"""

_INSERT: Final = (
    "INSERT INTO tracks (path, payload, updated_at) VALUES (?, ?, ?) "
    "ON CONFLICT(path) DO UPDATE SET payload = excluded.payload, "
    "updated_at = excluded.updated_at"
)


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


class SqliteTrackRepository:
    """Persiste analisis por ruta absoluta en `data/store.sqlite`."""

    def __init__(self, db_path: Path | None = None) -> None:
        self._db_path = db_path if db_path is not None else paths.db_path()

    def save_many(self, tracks: Sequence[TrackAnalysis]) -> None:
        if not tracks:
            return
        rows = [(str(t.path), codec.track_to_json(t), _now_iso()) for t in tracks]
        with closing(sqlite3.connect(str(self._db_path))) as connection:
            connection.executescript(_SCHEMA)
            connection.executemany(_INSERT, rows)
            connection.commit()

    def all(self) -> tuple[TrackAnalysis, ...]:
        with closing(sqlite3.connect(str(self._db_path))) as connection:
            connection.executescript(_SCHEMA)
            rows = connection.execute("SELECT payload FROM tracks ORDER BY path").fetchall()
        return tuple(codec.track_from_json(_payload(row)) for row in rows)

    def delete(self, path: Path) -> None:
        with closing(sqlite3.connect(str(self._db_path))) as connection:
            connection.executescript(_SCHEMA)
            connection.execute("DELETE FROM tracks WHERE path = ?", (str(path),))
            connection.commit()

    def clear(self) -> None:
        with closing(sqlite3.connect(str(self._db_path))) as connection:
            connection.executescript(_SCHEMA)
            connection.execute("DELETE FROM tracks")
            connection.commit()


def _payload(row: Sequence[object]) -> str:
    return str(row[0])
