from __future__ import annotations

import pytest

from dj_automix.application.rename_set import (
    DEFAULT_SET_NAME,
    MAX_SET_NAME_LENGTH,
    SET_NAME_KEY,
    RenameSet,
)
from dj_automix.domain.models import DomainError


class FakeMetaRepository:
    """MetaRepository en memoria para aislar el caso de uso."""

    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    def get(self, key: str) -> str | None:
        return self.values.get(key)

    def set(self, key: str, value: str) -> None:
        self.values[key] = value


def test_current_returns_default_when_missing() -> None:
    assert RenameSet(FakeMetaRepository()).current() == DEFAULT_SET_NAME


def test_execute_persists_normalized_name() -> None:
    meta = FakeMetaRepository()

    stored = RenameSet(meta).execute("  Sesión   Club Nocturno  ")

    assert stored == "Sesión Club Nocturno"
    assert meta.values[SET_NAME_KEY] == "Sesión Club Nocturno"
    assert RenameSet(meta).current() == "Sesión Club Nocturno"


def test_execute_overwrites_previous_name() -> None:
    meta = FakeMetaRepository()
    rename = RenameSet(meta)

    rename.execute("Primera")
    rename.execute("Segunda")

    assert rename.current() == "Segunda"


@pytest.mark.parametrize(
    "invalid",
    ["", "   ", "\t\n", "x" * (MAX_SET_NAME_LENGTH + 1), 42, None, ["a"]],
)
def test_execute_rejects_invalid_names(invalid: object) -> None:
    meta = FakeMetaRepository()

    with pytest.raises(DomainError):
        RenameSet(meta).execute(invalid)

    assert SET_NAME_KEY not in meta.values


def test_current_falls_back_when_stored_value_is_invalid() -> None:
    meta = FakeMetaRepository()
    meta.set(SET_NAME_KEY, "   ")

    assert RenameSet(meta).current() == DEFAULT_SET_NAME
