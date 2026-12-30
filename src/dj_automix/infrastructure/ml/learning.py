"""Aprendizaje incremental: historial de labels -> ajustes de cabina.

Regla simple y conservadora (KISS/YAGNI): con suficiente feedback, sube el
tope de `midB` inicial si el DJ aprobo transiciones, y alarga la transicion
si el DJ las rechazo. Determinista: solo depende del historial ordenado.
"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from ...domain.models import (
    LABEL_POSITIVE,
    LearningSignals,
    MixerConfig,
    TransitionFeedback,
)

_DEFAULT_POSITIVE_RATIO: Final = 0.5
_MAX_ADJUSTMENT: Final = 1.0
_HALF: Final = 0.5


class FeedbackLearner:
    """Implementa el puerto FeedbackLearner con una regla incremental acotada."""

    def __init__(self, cfg: MixerConfig) -> None:
        self._cfg = cfg

    def learn(self, feedbacks: Sequence[TransitionFeedback]) -> LearningSignals:
        if not feedbacks:
            return LearningSignals()
        recent = self._recent(feedbacks)
        ratio = self._positive_ratio(recent)
        score = (ratio - _DEFAULT_POSITIVE_RATIO) * _MAX_ADJUSTMENT
        return LearningSignals(
            mid_b_cap_delta=self._cap_delta(score, recent),
            transition_bars_delta=self._bars_delta(score, recent),
        )

    def _recent(self, feedbacks: Sequence[TransitionFeedback]) -> tuple[TransitionFeedback, ...]:
        # El orden cronologico esta garantizado por el almacen; aqui se acota.
        return tuple(feedbacks[-self._cfg.max_feedback_samples :])

    @staticmethod
    def _positive_ratio(feedbacks: Sequence[TransitionFeedback]) -> float:
        positive = sum(1 for item in feedbacks if item.label == LABEL_POSITIVE)
        return positive / len(feedbacks)

    def _cap_delta(self, score: float, feedbacks: Sequence[TransitionFeedback]) -> float:
        # Solo se arriesga a subir el tope si hay al menos min_feedback_samples.
        if len(feedbacks) < self._cfg.min_feedback_samples:
            return 0.0
        return score * self._cfg.mid_cap_step * _HALF

    def _bars_delta(self, score: float, feedbacks: Sequence[TransitionFeedback]) -> int:
        if len(feedbacks) < self._cfg.min_feedback_samples:
            return 0
        if score >= 0.0:
            return 0
        return -self._cfg.transition_bars_step
