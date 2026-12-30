"""Formatos de audio admitidos para importar y organizar pistas."""
from __future__ import annotations

from typing import Final

AUDIO_EXTENSIONS: Final = frozenset(
    {".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".aiff", ".wma"}
)
