"""Caso de uso: Fase 2 — render del set con gate de aprobacion y feedback."""
from __future__ import annotations

from pathlib import Path

from ..domain.models import (
    LABEL_NEGATIVE,
    LABEL_POSITIVE,
    InvalidPlanError,
    MixerConfig,
    RenderResult,
    TransitionFeedback,
    TransitionWindow,
)
from ..domain.policies import ensure_renderable
from ..domain.ports import FeedbackLearner, FeedbackStore, PlanRepository, SetRenderer
from .approve_slot import load_plan


class RenderSet:
    """Habilita la Fase 2 solo con el plan 100 % aprobado y renderiza."""

    def __init__(
        self,
        plans: PlanRepository,
        renderer: SetRenderer,
        feedback: FeedbackStore,
        learner: FeedbackLearner,
        cfg: MixerConfig,
    ) -> None:
        self._plans = plans
        self._renderer = renderer
        self._feedback = feedback
        self._learner = learner
        self._cfg = cfg

    def execute(self, output_path: Path) -> RenderResult:
        plan = load_plan(self._plans)
        ensure_renderable(plan)
        tuned_cfg = self._learner.learn(self._feedback.all()).apply(self._cfg)
        return self._renderer.render(plan, tuned_cfg, output_path)

    def record_feedback(
        self, label: int, slot_index: int, window: TransitionWindow
    ) -> TransitionFeedback:
        """Guarda la preferencia del DJ (label=1/0) para aprendizaje incremental."""
        _ensure_label(label)
        feedback = TransitionFeedback(slot_index=slot_index, label=label, window=window)
        self._feedback.record(feedback)
        return feedback


def _ensure_label(label: int) -> None:
    if label not in (LABEL_NEGATIVE, LABEL_POSITIVE):
        raise InvalidPlanError(f"label invalido: {label} (esperado 0 o 1)")
