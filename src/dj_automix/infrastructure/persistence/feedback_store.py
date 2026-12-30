"""Feedback supervisado del DJ como JSON individuales en `data/feedback/`."""
from __future__ import annotations

from pathlib import Path
from typing import Final

from ...domain.models import TransitionFeedback
from . import codec, paths

_FILE_SUFFIX: Final = ".json"


class JsonFeedbackStore:
    """Un archivo por feedback; nombre unico por timestamp de creacion."""

    def __init__(self, directory: Path | None = None) -> None:
        self._dir = directory if directory is not None else paths.feedback_dir()
        self._dir.mkdir(parents=True, exist_ok=True)

    def record(self, feedback: TransitionFeedback) -> None:
        stamp = feedback.created_at.strftime("%Y%m%dT%H%M%S%f")
        path = self._dir / f"{stamp}_{feedback.slot_index:03d}{_FILE_SUFFIX}"
        path.write_text(codec.feedback_to_json(feedback), encoding="utf-8")

    def all(self) -> tuple[TransitionFeedback, ...]:
        files = sorted(self._dir.glob(f"*{_FILE_SUFFIX}"))
        return tuple(
            codec.feedback_from_json(path.read_text(encoding="utf-8")) for path in files
        )
