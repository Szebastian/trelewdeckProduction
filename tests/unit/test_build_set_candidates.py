from __future__ import annotations

from pathlib import Path

from dj_automix.application.build_set_candidates import BuildSetCandidates
from dj_automix.domain.models import (
    CamelotKey,
    MixerConfig,
    Segment,
    SegmentKind,
    TrackAnalysis,
)
from dj_automix.domain.policies import estimated_set_duration_seconds


def _track(
    path: Path, key: CamelotKey, energy: float
) -> TrackAnalysis:
    return TrackAnalysis(
        path=path.resolve(),
        bpm=120.0,
        camelot=key,
        energy=energy,
        duration_beats=120,
        segments=(
            Segment(SegmentKind.INTRO, 0, 24),
            Segment(SegmentKind.BODY, 24, 96),
            Segment(SegmentKind.OUTRO, 96, 120),
        ),
        envelope=(0.5,) * 8,
    )


def test_candidate_search_finds_exact_mixed_duration_and_pages() -> None:
    tracks = (
        _track(Path("anchor.mp3"), CamelotKey(8, "A"), 0.3),
        _track(Path("compatible-a.mp3"), CamelotKey(9, "A"), 0.5),
        _track(Path("compatible-b.mp3"), CamelotKey(7, "A"), 0.8),
    )
    cfg = MixerConfig(transition_bars=1)
    search = BuildSetCandidates(tracks, cfg, 118, CamelotKey(8, "A"), "warmup")

    first = search.next_batch(candidate_limit=1, scan_limit=20)
    second = search.next_batch(candidate_limit=1, scan_limit=20)
    final = search.next_batch(candidate_limit=1, scan_limit=20)

    assert len(first.plans) == 1
    assert len(second.plans) == 1
    assert first.plans[0].slots[0].track.camelot == CamelotKey(8, "A")
    assert round(estimated_set_duration_seconds(first.plans[0], cfg)) == 118
    assert {slot.track.path for slot in first.plans[0].slots} != {
        slot.track.path for slot in second.plans[0].slots
    }
    assert final.plans == ()
    assert final.complete is True


def test_random_profile_resolves_to_one_supported_energy_style() -> None:
    tracks = (
        _track(Path("anchor.mp3"), CamelotKey(8, "A"), 0.3),
        _track(Path("compatible.mp3"), CamelotKey(9, "A"), 0.7),
    )
    search = BuildSetCandidates(
        tracks,
        MixerConfig(transition_bars=1),
        60,
        CamelotKey(8, "A"),
        "random",
    )

    assert search.profile in {"warmup", "main", "extreme"}


def test_candidate_search_returns_closest_fallback_when_no_exact_match() -> None:
    tracks = (
        _track(Path("anchor.mp3"), CamelotKey(8, "A"), 0.4),
        _track(Path("compatible.mp3"), CamelotKey(9, "A"), 0.6),
    )
    cfg = MixerConfig(transition_bars=1)
    # 300s no coincide al segundo exacto (118s), pero igual debe ofrecer la combinacion cercana.
    search = BuildSetCandidates(tracks, cfg, 300, CamelotKey(8, "A"), "warmup")
    batch = search.next_batch(candidate_limit=4, scan_limit=20)
    assert len(batch.plans) == 1
    assert batch.plans[0].slots[0].track.camelot == CamelotKey(8, "A")
