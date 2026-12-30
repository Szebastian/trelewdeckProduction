from __future__ import annotations

import logging
from dataclasses import replace
from pathlib import Path

import pytest

from dj_automix.application import organize_tracks
from dj_automix.application.organize_tracks import OrganizeTracks
from dj_automix.domain.models import (
    CamelotKey,
    EnergyFeatures,
    MixerConfig,
    Segment,
    SegmentKind,
    TrackAnalysis,
)
from dj_automix.infrastructure.persistence.sqlite_plan import SqlitePlanRepository
from dj_automix.infrastructure.persistence.sqlite_store import SqliteTrackRepository


class FeatureAnalyzer:
    def __init__(self) -> None:
        self.calls: list[Path] = []

    def analyze(self, path: Path) -> TrackAnalysis:
        self.calls.append(path)
        value = 0.8 if path.stem == "new" else 0.4
        return _track(
            path,
            EnergyFeatures(value, value * 10, value, value * 0.5),
        )


def _track(path: Path, features: EnergyFeatures | None = None) -> TrackAnalysis:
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


def test_append_upgrades_only_cached_tracks_missing_energy_features(
    tmp_path: Path,
) -> None:
    database = tmp_path / "store.sqlite"
    track_repository = SqliteTrackRepository(database)
    plan_repository = SqlitePlanRepository(database)
    old_path = (tmp_path / "old.mp3").resolve()
    current_path = (tmp_path / "current.mp3").resolve()
    new_path = (tmp_path / "new.mp3").resolve()
    for path in (old_path, current_path, new_path):
        path.touch()
    track_repository.save_many(
        (
            _track(old_path),
            _track(current_path, EnergyFeatures(0.5, 5.0, 0.5, 0.25)),
        )
    )
    analyzer = FeatureAnalyzer()
    organizer = OrganizeTracks(
        analyzer,
        track_repository,
        plan_repository,
        MixerConfig(),
    )

    plan = organizer.append((new_path,))

    assert analyzer.calls == [new_path, old_path]
    cached = {track.path: track for track in track_repository.all()}
    assert all(track.energy_features is not None for track in cached.values())
    assert all(slot.track.energy_score is not None for slot in plan.slots)
    assert old_path.stat().st_size == 0
    assert new_path.stat().st_size == 0


def test_bpm_audit_debounces_repeated_refreshes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    track = replace(
        _track(tmp_path / "audit.mp3"),
        bpm_cached=180.0,
        bpm_inter_kick=136.0,
    )
    organizer = OrganizeTracks(
        FeatureAnalyzer(),
        SqliteTrackRepository(tmp_path / "store.sqlite"),
        SqlitePlanRepository(tmp_path / "store.sqlite"),
        MixerConfig(),
    )
    monkeypatch.setattr(organize_tracks, "_LAST_AUDIT", {})

    with caplog.at_level(logging.INFO, logger=organize_tracks._LOGGER.name):
        organizer._log_bpm_audit(track, context="test")
        organizer._log_bpm_audit(track, context="test")

    assert sum("BPM_AUDIT" in message for message in caplog.messages) == 1
