"""Caso de uso: quitar una pista de la lista y del plan activo."""
from __future__ import annotations

from dataclasses import replace

from ..domain.models import InvalidPlanError, SetPlan
from ..domain.ports import PlanRepository, TrackRepository
from .approve_slot import load_plan


class RemoveTrack:
    """Quita una pista y renumera posiciones sin tocar el audio original."""

    def __init__(self, tracks: TrackRepository, plans: PlanRepository) -> None:
        self._tracks = tracks
        self._plans = plans

    def execute(self, index: int) -> SetPlan | None:
        if not isinstance(index, int) or isinstance(index, bool):
            raise InvalidPlanError("la posición a quitar debe ser un entero")
        plan = load_plan(self._plans)
        removed = plan.slot(index)
        remaining = tuple(slot for slot in plan.slots if slot.index != index)
        self._tracks.delete(removed.track.path)
        if not remaining:
            self._plans.clear()
            return None
        updated = SetPlan(tuple(replace(slot, index=i) for i, slot in enumerate(remaining)))
        self._plans.save(updated)
        return updated
