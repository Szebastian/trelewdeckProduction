from __future__ import annotations

from collections.abc import Sequence

from ..domain.models import MixerConfig, PlanSlot, SetPlan, TrackAnalysis
from ..domain.policies import order_tracks


class BuildPlan:
    """Convierte analisis en posiciones del set con cues por defecto.

    Cues por defecto: `entry_beat = 0` (arranque de la pista) y
    `exit_beat = duration_beats` (fin de la pista). El usuario puede
    editarlos despues; el dominio valida cada cambio.
    """

    def __init__(self, cfg: MixerConfig) -> None:
        self._cfg = cfg

    def execute(self, analyses: Sequence[TrackAnalysis]) -> SetPlan:
        ordered = order_tracks(analyses, self._cfg)
        slots = tuple(
            PlanSlot(index=index, track=track, entry_beat=0, exit_beat=track.duration_beats)
            for index, track in enumerate(ordered)
        )
        return SetPlan(slots)
