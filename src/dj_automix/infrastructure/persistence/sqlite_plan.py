"""Repositorio SQLite del plan del set (Fase 1 y Fase 2)."""
from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from ...domain.models import SetPlan
from . import codec, paths

_SCHEMA: Final = """
CREATE TABLE IF NOT EXISTS plan (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    payload TEXT NOT NULL,
    updated_at TEXT NOT NULL
)
"""

_UPSERT: Final = (
    "INSERT INTO plan (id, payload, updated_at) VALUES (1, ?, ?) "
    "ON CONFLICT(id) DO UPDATE SET payload = excluded.payload, "
    "updated_at = excluded.updated_at"
)

_SELECT: Final = "SELECT payload FROM plan WHERE id = 1"


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


class SqlitePlanRepository:
    """Plan unico (una sola fila) en `data/store.sqlite`."""

    def __init__(self, db_path: Path | None = None) -> None:
        self._db_path = db_path if db_path is not None else paths.db_path()

    def save(self, plan: SetPlan) -> None:
        with closing(sqlite3.connect(str(self._db_path))) as connection:
            connection.executescript(_SCHEMA)
            connection.execute(_UPSERT, (codec.plan_to_json(plan), _now_iso()))
            connection.commit()

    def load(self) -> SetPlan | None:
        with closing(sqlite3.connect(str(self._db_path))) as connection:
            connection.executescript(_SCHEMA)
            row = connection.execute(_SELECT).fetchone()
        if row is None:
            return None
        return codec.plan_from_json(str(row[0]))

    def clear(self) -> None:
        with closing(sqlite3.connect(str(self._db_path))) as connection:
            connection.executescript(_SCHEMA)
            connection.execute("DELETE FROM plan WHERE id = 1")
            connection.commit()
