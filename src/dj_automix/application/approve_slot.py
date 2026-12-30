"""Caso de uso: aprobacion de posiciones del plan (gate de Fase 2)."""
from __future__ import annotations

from ..domain.models import InvalidPlanError, SetPlan
from ..domain.policies import can_render, ensure_renderable
from ..domain.ports import PlanRepository


def load_plan(plans: PlanRepository) -> SetPlan:
    """Carga el plan vigente o lanza si la Fase 1 no corrio aun."""
    plan = plans.load()
    if plan is None:
        raise InvalidPlanError("no hay un plan organizado; ejecuta 'organize' primero")
    return plan


class ApproveSlot:
    """Aprueba posiciones del set y expone el estado del gate de render."""

    def __init__(self, plans: PlanRepository) -> None:
        self._plans = plans

    def approve(self, index: int) -> SetPlan:
        plan = load_plan(self._plans).approve(index)
        self._plans.save(plan)
        return plan

    def approve_all(self) -> SetPlan:
        plan = load_plan(self._plans).approve_all()
        self._plans.save(plan)
        return plan

    def gate_state(self) -> tuple[int, int]:
        """(aprobadas, total) del plan vigente."""
        plan = load_plan(self._plans)
        approved = len(plan.slots) - len(plan.pending_indices)
        return approved, len(plan.slots)

    def ensure_gate_open(self) -> SetPlan:
        """Valida el gate completo (>= 2 posiciones y 100 % aprobado)."""
        plan = load_plan(self._plans)
        ensure_renderable(plan)
        return plan

    @staticmethod
    def is_renderable(plan: SetPlan) -> bool:
        return can_render(plan)
