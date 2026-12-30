"""Test de integracion end-to-end para compensacion simetrica MIX OUT <-> MIX IN."""
from __future__ import annotations

from pathlib import Path

import pytest

from dj_automix.domain.models import (
    CamelotKey,
    MixerConfig,
    PlanSlot,
    Segment,
    SegmentKind,
    SetPlan,
    TrackAnalysis,
)
from dj_automix.domain.policies import condition_set_plan
from dj_automix.infrastructure.audio.automix import AutoMixTimeline
from dj_automix.infrastructure.persistence import codec
from dj_automix.infrastructure.ui.web_app import WebViewApi


def test_end_to_end_symmetric_compensation_expands_mix_in_to_match_mix_out(
    tmp_path: Path,
) -> None:
    # A: 200 compases con breakdown en compas 120 -> MIX OUT = 80c (120..200)
    track_a = TrackAnalysis(
        path=(tmp_path / "track_a.mp3").resolve(),
        bpm=140.0,
        camelot=CamelotKey(8, "A"),
        energy=0.8,
        duration_beats=800,
        segments=(
            Segment(SegmentKind.BODY, 0, 480),
            Segment(SegmentKind.BREAKDOWN, 480, 800),
        ),
        envelope=(0.5,) * 16,
    )
    # B: 200 compases sin breaks -> MIX IN inicial 64c, libre para expandirse a 80c
    track_b = TrackAnalysis(
        path=(tmp_path / "track_b.mp3").resolve(),
        bpm=140.0,
        camelot=CamelotKey(8, "A"),
        energy=0.85,
        duration_beats=800,
        segments=(Segment(SegmentKind.BODY, 0, 800),),
        envelope=(0.5,) * 16,
        kick_energy_by_bar=(1.0,) * 200,
    )
    cfg = MixerConfig()
    raw_plan = SetPlan(
        (
            PlanSlot(0, track_a, 0, 800),
            PlanSlot(1, track_b, 0, 800),
        )
    )

    # 1. Policies
    conditioned = condition_set_plan(raw_plan, cfg)
    cond = conditioned.slots[1].conditioning
    assert cond is not None
    assert cond.mix_out_window(cfg.bar_beats).bars == pytest.approx(80.0)
    assert cond.mix_in_window(cfg.bar_beats).bars == pytest.approx(80.0)
    assert cond.capped_by_break is False
    assert cond.length_delta_bars == pytest.approx(0.0)
    assert cond.transition_beats == 80 * cfg.bar_beats

    # 2. Codec roundtrip
    reloaded = codec.plan_from_json(codec.plan_to_json(conditioned))
    reloaded_cond = reloaded.slots[1].conditioning
    assert reloaded_cond is not None
    assert reloaded_cond.transition_beats == 80 * cfg.bar_beats
    assert reloaded_cond.mix_out_window(cfg.bar_beats).bars == pytest.approx(80.0)
    assert reloaded_cond.mix_in_window(cfg.bar_beats).bars == pytest.approx(80.0)

    # 3. DTO serialization (WebViewApi)
    dto_b = WebViewApi._serialize_slot(reloaded.slots[1], float(cfg.bar_beats))
    assert dto_b["mix_out_window"] is not None
    assert dto_b["mix_in_window"] is not None
    assert dto_b["mix_out_window"]["bars"] == pytest.approx(80.0)
    assert dto_b["mix_in_window"]["bars"] == pytest.approx(80.0)
    assert dto_b["capped_by_break"] is False
    assert dto_b["length_delta_bars"] == pytest.approx(0.0)

    # 4. Scheduler (AutoMixTimeline) ejecuta realmente los 80 compases compensados
    timeline = AutoMixTimeline(reloaded, cfg)
    assert timeline.steps[0].transition_bars == 80


def test_end_to_end_symmetric_compensation_expands_short_outro_to_64_bars(
    tmp_path: Path,
) -> None:
    # A: sin breaks, outro corto de 17c -> debe abrir a 64c para igualar MIX IN
    track_a = TrackAnalysis(
        path=(tmp_path / "short_outro.mp3").resolve(),
        bpm=140.0,
        camelot=CamelotKey(8, "A"),
        energy=0.8,
        duration_beats=800,
        segments=(
            Segment(SegmentKind.BODY, 0, 732),
            Segment(SegmentKind.OUTRO, 732, 800),
        ),
        envelope=(0.5,) * 16,
        kick_energy_by_bar=(1.0,) * 200,
    )
    track_b = TrackAnalysis(
        path=(tmp_path / "plain_b.mp3").resolve(),
        bpm=140.0,
        camelot=CamelotKey(8, "A"),
        energy=0.85,
        duration_beats=800,
        segments=(Segment(SegmentKind.BODY, 0, 800),),
        envelope=(0.5,) * 16,
        kick_energy_by_bar=(1.0,) * 200,
    )
    cfg = MixerConfig()
    plan = condition_set_plan(
        SetPlan((PlanSlot(0, track_a, 0, 800), PlanSlot(1, track_b, 0, 800))),
        cfg,
    )
    reloaded = codec.plan_from_json(codec.plan_to_json(plan))
    dto_b = WebViewApi._serialize_slot(reloaded.slots[1], float(cfg.bar_beats))
    assert dto_b["mix_out_window"] is not None
    assert dto_b["mix_in_window"] is not None
    assert dto_b["mix_out_window"]["bars"] == pytest.approx(64.0)
    assert dto_b["mix_in_window"]["bars"] == pytest.approx(64.0)
    assert dto_b["length_delta_bars"] == pytest.approx(0.0)
    assert dto_b["capped_by_break"] is False

    # Antes de este fix, AutoMixTimeline recortaba a 16c (cfg.transition_bars)
    timeline = AutoMixTimeline(reloaded, cfg)
    assert timeline.steps[0].transition_bars == 64
