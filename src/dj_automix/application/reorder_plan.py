"""Caso de uso: reordenar posiciones del plan (Fase 1)."""
from __future__ import annotations

from ..domain.models import InvalidPlanError, MixerConfig, SetPlan
from ..domain.policies import condition_set_plan
from ..domain.ports import PlanRepository
from .approve_slot import load_plan


class ReorderPlan:
    """Mueve una pista a otra posicion y persiste el plan resultante."""

    def __init__(self, plans: PlanRepository, cfg: MixerConfig) -> None:
        self._plans = plans
        self._cfg = cfg

    def move(self, source: int, target: int) -> SetPlan:
        for label, value in (("origen", source), ("destino", target)):
            if not isinstance(value, int) or isinstance(value, bool):
                raise InvalidPlanError(f"la posicion de {label} debe ser un entero")
        plan = load_plan(self._plans)
        moved = plan.move(source, target)
        if moved != plan:
            conditioned = condition_set_plan(moved, self._cfg)
            self._plans.save(conditioned)
            return conditioned
        return moved
