from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest

from dj_automix.infrastructure.ui import dnd


class FakeDropWidget:
    def __init__(self) -> None:
        self.registered_types: tuple[object, ...] = ()
        self.handlers: dict[str, Callable[[object], str]] = {}

    def drop_target_register(self, *types: object) -> None:
        self.registered_types = types

    def dnd_bind(self, _sequence: str, handler: Callable[[object], str]) -> None:
        self.handlers[_sequence] = handler


def test_drop_handler_accepts_files_and_returns_copy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        dnd,
        "tkinterdnd2",
        SimpleNamespace(DND_FILES="DND_Files", COPY="copy"),
    )
    widget = FakeDropWidget()
    received: list[tuple[Path, ...]] = []

    assert dnd.enable_drop(widget, received.append)
    assert widget.handlers["<<DropEnter>>"](SimpleNamespace()) == "copy"
    assert widget.handlers["<<DropPosition>>"](SimpleNamespace()) == "copy"
    action = widget.handlers["<<Drop>>"](SimpleNamespace(data="{C:/Music/track one.mp3}"))

    assert widget.registered_types == ("DND_Files",)
    assert action == "copy"
    assert received == [(Path("C:/Music/track one.mp3"),)]
