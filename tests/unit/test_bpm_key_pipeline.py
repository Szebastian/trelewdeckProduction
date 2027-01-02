"""Tests unitarios del pipeline BPM/Camelot, precedencia manual>tag>dsp y sidecar JSONL."""
from __future__ import annotations

import json
from pathlib import Path

from dj_automix.application.organize_tracks import OrganizeTracks
from dj_automix.domain.models import (
    CamelotKey,
    MetadataSource,
    MixerConfig,
    Segment,
    SegmentKind,
    TrackAnalysis,
)
from dj_automix.domain.policies import (
    camelot_compatibility,
    compute_tempo_coupling_detailed,
    evaluate_needs_review,
)
from dj_automix.infrastructure.audio.features import (
    _fold_bpm_to_target,
    parse_camelot_tag,
    resolve_pool_bpm_octaves,
)
from dj_automix.infrastructure.audio.master_recorder import MasterRecorder
from dj_automix.infrastructure.persistence.sqlite_plan import SqlitePlanRepository
from dj_automix.infrastructure.persistence.sqlite_store import SqliteTrackRepository


def _make_track(
    path: Path,
    *,
    bpm: float = 138.0,
    camelot: str = "8A",
    bpm_source: MetadataSource = MetadataSource.DSP,
    key_source: MetadataSource = MetadataSource.DSP,
    bpm_raw: float | None = None,
    key_raw: str | None = None,
    manual_override: bool = False,
) -> TrackAnalysis:
    parsed_key = CamelotKey.parse(camelot)
    return TrackAnalysis(
        path=path,
        bpm=bpm,
        camelot=parsed_key,
        energy=0.72,
        duration_beats=512,
        segments=(
            Segment(SegmentKind.INTRO, 0, 64),
            Segment(SegmentKind.BODY, 64, 448),
            Segment(SegmentKind.OUTRO, 448, 512),
        ),
        envelope=(0.3, 0.7, 0.8, 0.4),
        bpm_raw=bpm if bpm_raw is None else bpm_raw,
        key_raw=parsed_key if key_raw is None else CamelotKey.parse(key_raw),
        bpm_source=bpm_source,
        key_source=key_source,
        bpm_confidence=0.92,
        key_confidence=0.81,
        manual_override=manual_override,
    )


class _StubAnalyzer:
    def __init__(self, track: TrackAnalysis) -> None:
        self._track = track

    def analyze(self, path: Path) -> TrackAnalysis:
        return self._track


def test_bpm_raw_preserved_under_beat_sync() -> None:
    track = _make_track(Path("D:/music/test_a.wav"), bpm=143.6, bpm_raw=143.6)
    _req, ratio_applied, bpm_effective, _delta, status = compute_tempo_coupling_detailed(
        track.bpm_raw or track.bpm, 148.0
    )
    assert track.bpm_raw == 143.6
    assert bpm_effective > 147.9
    assert ratio_applied > 1.0
    assert status.value == "SYNC_LOCKED"


def test_manual_override_precedence_on_sqlite_rescan(tmp_path: Path) -> None:
    audio_file = tmp_path / "kick.wav"
    audio_file.write_bytes(b"RIFF")
    db_path = tmp_path / "store.sqlite"
    tracks_repo = SqliteTrackRepository(db_path=db_path)
    plans_repo = SqlitePlanRepository(db_path=db_path)

    manual_track = _make_track(
        audio_file.resolve(),
        bpm=140.0,
        camelot="9A",
        bpm_source=MetadataSource.MANUAL,
        key_source=MetadataSource.MANUAL,
        manual_override=True,
    )
    tracks_repo.save_many((manual_track,))

    # Un re-escaneo con valores distintos de tag/dsp NO debe pisar el override manual.
    rescanned_dsp = _make_track(
        audio_file.resolve(),
        bpm=128.0,
        camelot="4B",
        bpm_source=MetadataSource.TAG,
        key_source=MetadataSource.DSP,
        manual_override=False,
    )
    tracks_repo.save_many((rescanned_dsp,))
    stored = tracks_repo.all()[0]
    assert stored.bpm == 140.0
    assert stored.bpm_raw == 140.0
    assert str(stored.camelot) == "9A"
    assert stored.bpm_source is MetadataSource.MANUAL
    assert stored.manual_override is True

    organizer = OrganizeTracks(
        analyzer=_StubAnalyzer(rescanned_dsp),
        tracks=tracks_repo,
        plans=plans_repo,
        cfg=MixerConfig(),
    )
    plan = organizer.execute((audio_file,))
    assert plan.slots[0].track.bpm == 140.0
    assert str(plan.slots[0].track.camelot) == "9A"
    assert plan.slots[0].track.manual_override is True


def test_parse_camelot_tag_and_pool_octave_resolution(tmp_path: Path) -> None:
    assert str(parse_camelot_tag("8A")) == "8A"
    assert str(parse_camelot_tag("Am")) == "8A"
    assert str(parse_camelot_tag("C")) == "8B"
    assert str(parse_camelot_tag("F#min")) == "11A"
    assert parse_camelot_tag("invalid-key") is None

    tracks = [
        _make_track(tmp_path / "a.wav", bpm=140.0),
        _make_track(tmp_path / "b.wav", bpm=142.0),
        _make_track(tmp_path / "c.wav", bpm=71.0),
        _make_track(tmp_path / "d.wav", bpm=70.5, manual_override=True),
    ]
    resolved = resolve_pool_bpm_octaves(tracks)
    assert resolved[2].bpm == 142.0
    assert resolved[2].bpm_raw == 142.0
    # El override manual nunca se toca.
    assert resolved[3].bpm == 70.5


def test_camelot_compatibility_and_sidecar_jsonl(tmp_path: Path) -> None:
    compat = camelot_compatibility(CamelotKey.parse("8A"), CamelotKey.parse("9A"))
    assert compat == {
        "key_a": "8A",
        "key_b": "9A",
        "camelot_distance": 1,
        "is_harmonic_match": True,
    }
    clash = camelot_compatibility(CamelotKey.parse("8A"), CamelotKey.parse("2A"))
    assert clash == {
        "key_a": "8A",
        "key_b": "2A",
        "camelot_distance": 6,
        "is_harmonic_match": False,
    }

    recorder = MasterRecorder(sample_rate=48_000, channels=2)
    recorder.start(tmp_path, stem="harmonic_test", metadata=compat)
    recorder.record_event({"event": "mix_marker", "marker": "MARK_IN", **clash})
    status = recorder.stop()
    assert status.sidecar_path is not None
    lines = [
        json.loads(line)
        for line in Path(status.sidecar_path).read_text(encoding="utf-8").splitlines()
    ]
    assert lines[0]["key_a"] == "8A"
    assert lines[0]["key_b"] == "9A"
    assert lines[0]["camelot_distance"] == 1
    assert lines[0]["is_harmonic_match"] is True
    assert lines[1]["marker"] == "MARK_IN"
    assert lines[1]["camelot_distance"] == 6
    assert lines[1]["is_harmonic_match"] is False


def test_mixer_config_exposes_target_bpm_range() -> None:
    default = MixerConfig()
    assert default.target_min_bpm == 118.0
    assert default.target_max_bpm == 165.0
    assert default.review_min_bpm == 115.0
    assert default.review_max_bpm == 170.0
    custom = MixerConfig(target_min_bpm=128.0, target_max_bpm=150.0)
    assert custom.target_min_bpm == 128.0
    assert custom.target_max_bpm == 150.0


def test_dsp_bpm_folds_octave_into_target_range() -> None:
    assert _fold_bpm_to_target(70.0, 118.0, 165.0) == 140.0
    assert _fold_bpm_to_target(71.0, 118.0, 165.0) == 142.0
    assert _fold_bpm_to_target(91.0, 118.0, 165.0) == 182.0
    assert _fold_bpm_to_target(80.0, 118.0, 165.0) == 160.0
    assert _fold_bpm_to_target(143.6, 118.0, 165.0) == 143.6
    assert _fold_bpm_to_target(143.6, 118.0, 165.0) == _fold_bpm_to_target(
        287.2, 118.0, 165.0
    )
    assert _fold_bpm_to_target(296.0, 118.0, 165.0) == 148.0


def test_needs_review_flags_unusual_bpm_or_low_confidence() -> None:
    assert evaluate_needs_review(140.0, 0.9, 0.8) is False
    assert evaluate_needs_review(112.0, 0.9, 0.8) is True
    assert evaluate_needs_review(182.0, 0.9, 0.8) is True
    assert evaluate_needs_review(140.0, 0.30, 0.8) is True
    assert evaluate_needs_review(140.0, 0.9, 0.20) is True

    tracks = [
        _make_track(Path("D:/music/a.wav"), bpm=140.0),
        _make_track(Path("D:/music/b.wav"), bpm=142.0),
        _make_track(Path("D:/music/c.wav"), bpm=91.0),
    ]
    resolved = resolve_pool_bpm_octaves(tracks)
    assert resolved[2].bpm == 182.0
    assert resolved[2].needs_review is True
    assert resolved[0].needs_review is False
