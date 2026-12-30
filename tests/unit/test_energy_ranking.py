from __future__ import annotations

from pathlib import Path

import numpy as np

from dj_automix.domain.models import (
    CamelotKey,
    EnergyFeatures,
    MixerConfig,
    Segment,
    SegmentKind,
    TrackAnalysis,
)
from dj_automix.domain.policies import order_tracks, score_track_energies
from dj_automix.infrastructure.audio.features import _energy_features
from dj_automix.infrastructure.persistence.codec import (
    track_from_dict,
    track_from_json,
    track_to_dict,
    track_to_json,
)

_SAMPLE_RATE = 22050
_HOP = 512
_FRAME = 1024


def _track(path: Path, features: EnergyFeatures) -> TrackAnalysis:
    return TrackAnalysis(
        path=path.resolve(),
        bpm=124.0,
        camelot=CamelotKey(8, "A"),
        energy=0.5,
        duration_beats=128,
        segments=(
            Segment(SegmentKind.INTRO, 0, 24),
            Segment(SegmentKind.BODY, 24, 104),
            Segment(SegmentKind.OUTRO, 104, 128),
        ),
        envelope=(0.5,) * 8,
        energy_features=features,
    )


def test_energy_ranking_separates_quiet_and_dancefloor_tracks(tmp_path: Path) -> None:
    quiet = _track(
        tmp_path / "quiet.mp3",
        EnergyFeatures(0.08, 0.3, 0.04, 0.02),
    )
    energetic = _track(
        tmp_path / "energetic.mp3",
        EnergyFeatures(0.82, 8.0, 0.74, 0.48),
    )

    ordered = order_tracks((energetic, quiet), MixerConfig())
    by_name = {track.path.name: track for track in ordered}

    assert [track.path.name for track in ordered] == ["quiet.mp3", "energetic.mp3"]
    assert by_name["quiet.mp3"].energy_score is not None
    assert by_name["energetic.mp3"].energy_score is not None
    assert by_name["quiet.mp3"].energy_score.energy_score < by_name[
        "energetic.mp3"
    ].energy_score.energy_score
    assert by_name["energetic.mp3"].energy_score.low == 1.0
    assert by_name["energetic.mp3"].energy_score.transients == 1.0
    assert by_name["energetic.mp3"].energy_score.high == 1.0
    assert by_name["energetic.mp3"].energy_score.dynamics == 1.0


def test_energy_features_measure_body_without_intro_or_outro() -> None:
    time_axis = np.arange(_FRAME, dtype=np.float64) / _SAMPLE_RATE
    window = np.hanning(_FRAME)
    low_tone = np.sin(2.0 * np.pi * 80.0 * time_axis) * window
    high_tone = np.sin(2.0 * np.pi * 6000.0 * time_axis) * window
    frame_times = (np.arange(240, dtype=np.float64) + 0.5) * _HOP / _SAMPLE_RATE
    body_start = 2 * 60.0 / 120.0
    body_end = 9 * 60.0 / 120.0
    frames = np.asarray(
        [
            low_tone if body_start <= frame_time < body_end else high_tone
            for frame_time in frame_times
        ]
    )
    rms = np.sqrt(np.mean(np.square(frames), axis=1))
    segments = (
        Segment(SegmentKind.INTRO, 0, 2),
        Segment(SegmentKind.BODY, 2, 9),
        Segment(SegmentKind.OUTRO, 9, 11),
    )

    features = _energy_features(frames, rms, segments, 120.0, _SAMPLE_RATE, _HOP)

    assert features.low_energy > 0.95
    assert features.high_ratio < 0.05


def test_energy_score_round_trips_and_legacy_track_payload_still_loads(
    tmp_path: Path,
) -> None:
    track = _track(
        tmp_path / "scored.mp3",
        EnergyFeatures(0.6, 4.0, 0.2, 0.1),
    )
    scored = score_track_energies((track,))[0]

    restored = track_from_json(track_to_json(scored))
    assert restored.energy_features == scored.energy_features
    assert restored.energy_score == scored.energy_score

    legacy_payload = track_to_dict(track)
    legacy_payload.pop("energy_features")
    legacy_payload.pop("energy_score")
    legacy = track_from_dict(legacy_payload)
    assert legacy.energy_features is None
    assert legacy.energy_score is None
