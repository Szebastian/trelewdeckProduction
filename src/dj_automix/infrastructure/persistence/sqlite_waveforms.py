"""Cache SQLite de waveforms por sha256 + schema."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from . import paths

_SCHEMA: Final = """
CREATE TABLE IF NOT EXISTS waveforms (
    path TEXT PRIMARY KEY,
    sha256 TEXT NOT NULL,
    schema_version INTEGER NOT NULL,
    payload TEXT NOT NULL,
    updated_at TEXT NOT NULL
)
"""

_UPSERT: Final = (
    "INSERT INTO waveforms (path, sha256, schema_version, payload, updated_at) "
    "VALUES (?, ?, ?, ?, ?) "
    "ON CONFLICT(path) DO UPDATE SET sha256=excluded.sha256, "
    "schema_version=excluded.schema_version, payload=excluded.payload, "
    "updated_at=excluded.updated_at"
)


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


class SqliteWaveformRepository:
    def __init__(self, db_path: Path | None = None) -> None:
        self._db_path = db_path if db_path is not None else paths.db_path()

    def get(self, path: Path, sha256: str, schema_version: int) -> dict[str, object] | None:
        with closing(sqlite3.connect(str(self._db_path))) as connection:
            connection.executescript(_SCHEMA)
            row = connection.execute(
                "SELECT sha256, schema_version, payload FROM waveforms WHERE path = ?",
                (str(path),),
            ).fetchone()
        if row is None:
            return None
        if str(row[0]) != sha256 or int(row[1]) != schema_version:
            return None
        payload = json.loads(str(row[2]))
        if not isinstance(payload, dict):
            return None
        return payload

    def save(
        self, path: Path, sha256: str, schema_version: int, payload: dict[str, object]
    ) -> None:
        with closing(sqlite3.connect(str(self._db_path))) as connection:
            connection.executescript(_SCHEMA)
            connection.execute(
                _UPSERT,
                (
                    str(path),
                    sha256,
                    schema_version,
                    json.dumps(payload, ensure_ascii=False),
                    _now_iso(),
                ),
            )
            connection.commit()
