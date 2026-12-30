"""Caso de uso: vaciar la lista local de análisis y el plan activo."""
from __future__ import annotations

from ..domain.ports import PlanRepository, TrackRepository


class ClearTrackList:
    """Limpia datos de análisis, sin modificar los archivos de audio originales."""

    def __init__(self, tracks: TrackRepository, plans: PlanRepository) -> None:
        self._tracks = tracks
        self._plans = plans

    def execute(self) -> None:
        self._tracks.clear()
        self._plans.clear()
