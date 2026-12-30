"""Test de integracion: flujo completo Fase 1 -> Gate -> Fase 2."""
from __future__ import annotations

from pathlib import Path

import pytest

from dj_automix.application.approve_slot import ApproveSlot
from dj_automix.application.organize_tracks import OrganizeTracks
from dj_automix.application.render_set import RenderSet
from dj_automix.domain.models import (
    CamelotKey,
    MixerConfig,
    RenderGateError,
    RenderResult,
    Segment,
    SegmentKind,
    SetPlan,
    TrackAnalysis,
)
from dj_automix.infrastructure.ml.learning import FeedbackLearner
from dj_automix.infrastructure.persistence.feedback_store import JsonFeedbackStore
from dj_automix.infrastructure.persistence.sqlite_plan import SqlitePlanRepository
from dj_automix.infrastructure.persistence.sqlite_store import SqliteTrackRepository


class FakeAnalyzer:
    def analyze(self, path: Path) -> TrackAnalysis:
        return TrackAnalysis(
            path=path.absolute(),
            bpm=124.0,
            camelot=CamelotKey(8, "A"),
            energy=0.7,
            duration_beats=128,
            segments=(Segment(SegmentKind.INTRO, 0, 32), Segment(SegmentKind.OUTRO, 96, 128)),
            envelope=(0.5,) * 100
        )

class FakeRenderer:
    def render(
        self, plan: SetPlan, cfg: MixerConfig, output_path: Path
    ) -> RenderResult:
        del plan, cfg
        return RenderResult(output_path, 100, ())


def test_full_workflow(tmp_path: Path) -> None:
    cfg = MixerConfig()
    db_path = tmp_path / "test.sqlite"
    tracks_repo = SqliteTrackRepository(db_path)
    plans_repo = SqlitePlanRepository(db_path)
    feedback_repo = JsonFeedbackStore(tmp_path / "feedback")
    
    # 1. Fase 1: Organizar
    service = OrganizeTracks(FakeAnalyzer(), tracks_repo, plans_repo, cfg)
    path_a = tmp_path / "a.mp3"
    path_b = tmp_path / "b.mp3"
    path_a.touch()
    path_b.touch()
    
    plan = service.execute([path_a, path_b])
    assert len(plan.slots) == 2
    assert not plan.all_approved
    
    # 2. Gate: Intentar renderizar sin aprobar debe fallar
    renderer = FakeRenderer()
    learner = FeedbackLearner(cfg)
    render_service = RenderSet(plans_repo, renderer, feedback_repo, learner, cfg)
    
    with pytest.raises(RenderGateError):
        render_service.execute(tmp_path / "mix.wav")
        
    # 3. Aprobar
    approve_service = ApproveSlot(plans_repo)
    approve_service.approve_all()
    
    # 4. Fase 2: Renderizar
    result = render_service.execute(tmp_path / "mix.wav")
    assert result.output_path == tmp_path / "mix.wav"


