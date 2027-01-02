from __future__ import annotations

import base64
import json
import time
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

import pytest

from dj_automix.application.rename_set import DEFAULT_SET_NAME
from dj_automix.domain.models import (
    CamelotKey,
    DomainError,
    EnergyScore,
    MixerConfig,
    PlanSlot,
    Segment,
    SegmentKind,
    SetPlan,
    TrackAnalysis,
)
from dj_automix.infrastructure.audio.master_recorder import MasterRecorder
from dj_automix.infrastructure.persistence import paths
from dj_automix.infrastructure.persistence.sqlite_meta import SqliteMetaRepository
from dj_automix.infrastructure.persistence.sqlite_plan import SqlitePlanRepository
from dj_automix.infrastructure.persistence.sqlite_store import SqliteTrackRepository
from dj_automix.infrastructure.ui import web_app


class FakePreviewPlayer:
    def __init__(self) -> None:
        self.playing: set[str] = set()
        self.master_levels = (0.0, 0.0)
        self.started: list[tuple[str, Path, float]] = []
        self.positions: dict[str, float] = {}
        self.output_ratios: dict[str, float] = {}

    def stop_all(self) -> None:
        self.playing.clear()

    def stop(self, channel: str) -> None:
        self.playing.discard(channel)

    def is_playing(self, channel: str) -> bool:
        return channel in self.playing

    def poll(self, _channel: str) -> None:
        return None

    def play(self, channel: str, path: Path, start_seconds: float) -> None:
        self.playing.add(channel)
        self.started.append((channel, path, start_seconds))

    def position_seconds(self, channel: str) -> float | None:
        return self.positions.get(channel)

    def set_output_ratio(self, channel: str, ratio: float) -> None:
        self.output_ratios[channel] = ratio

    def set_mix(
        self,
        _channel: str,
        _fader: float,
        _low: float,
        _mid: float,
        _high: float,
    ) -> None:
        return None

    def close(self) -> None:
        self.playing.clear()


class FakeAnalyzer:
    def __init__(self, **_kwargs: object) -> None:
        pass

    def analyze(self, path: Path) -> TrackAnalysis:
        return replace(_plan(path.parent).slots[0].track, path=path)


class ForcedReanalysisAnalyzer:
    def analyze(self, path: Path) -> TrackAnalysis:
        return replace(
            _plan(path.parent).slots[0].track,
            path=path,
            bpm=130.0,
            bpm_inter_kick=130.0,
        )


def _plan(tmp_path: Path) -> SetPlan:
    slots: list[PlanSlot] = []
    for index in range(2):
        track = TrackAnalysis(
            path=(tmp_path / f"track-{index}.mp3").resolve(),
            bpm=124.0,
            camelot=CamelotKey(8, "A"),
            energy=0.7,
            duration_beats=128,
            segments=(
                Segment(SegmentKind.INTRO, 0, 32),
                Segment(SegmentKind.BODY, 32, 96),
                Segment(SegmentKind.OUTRO, 96, 128),
            ),
            envelope=(0.5,) * 8,
        )
        slots.append(PlanSlot(index, track, 0, 128))
    return SetPlan(tuple(slots))


def test_web_api_exposes_selected_pair_and_approval_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repository = SqlitePlanRepository(tmp_path / "plan.sqlite")
    repository.save(_plan(tmp_path))
    track_repository = SqliteTrackRepository(tmp_path / "plan.sqlite")
    player = FakePreviewPlayer()
    monkeypatch.setattr(web_app, "SqlitePlanRepository", lambda: repository)
    monkeypatch.setattr(web_app, "SqliteTrackRepository", lambda: track_repository)
    monkeypatch.setattr(web_app, "AudioPreviewPlayer", lambda _cfg: player)
    import_directory = tmp_path / "application-data"
    monkeypatch.setattr(paths, "ensure_data_dir", lambda: import_directory)

    api = web_app.WebViewApi(MixerConfig())
    assert api.get_logs()["content"] == "Todavía no hay errores registrados."
    initial = api.get_state()

    assert initial["selected_index"] == 0
    assert initial["selected_pair"][0] is not None
    assert initial["selected_pair"][1] is not None
    assert initial["gate_ready"] is False
    keyframes = initial["transition_keyframes"]
    assert [item["phase"] for item in keyframes] == [
        "entry",
        "entry",
        "mid_in",
        "low_swap",
        "outro_prep",
        "fader_out",
    ]
    assert keyframes[0]["mix"]["B"] == {
        "fader": 0.0,
        "low": 0.0,
        "mid": 0.0,
        "high": 1.0,
    }
    assert keyframes[-1]["mix"]["A"]["fader"] == 0.0
    assert keyframes[-1]["bar"] == 16.0
    assert initial["summary"] == {
        "track_count": 2,
        "estimated_duration_seconds": pytest.approx((2 * 128 - 64) * 60 / 124, abs=0.01),
        "average_energy": 0.7,
        "bpm_min": 124.0,
        "bpm_max": 124.0,
        "overlap_bars": [16],
    }

    last_slot = api.select_slot(1)
    assert last_slot["selected_index"] == 1
    assert last_slot["selected_pair"][1] is None

    approved = api.approve_all()
    assert approved["pending_count"] == 0
    assert approved["gate_ready"] is True

    payload = b"audio-data"
    token = api.begin_drop_import("C:\\music\\track.mp3", len(payload))
    assert api.append_drop_import(token, 0, base64.b64encode(payload).decode()) == len(payload)
    imported_path = Path(api.finish_drop_import(token))
    assert imported_path.parent == import_directory / "imports"
    assert imported_path.name.endswith("_track.mp3")
    assert imported_path.read_bytes() == payload

    class FailingDialogWindow:
        def create_file_dialog(
            self,
            dialog_type: int = 0,
            directory: str = "",
            allow_multiple: bool = False,
            save_filename: str = "",
            file_types: Sequence[str] = (),
        ) -> Sequence[str] | None:
            raise OSError("file dialog failed")

    api.set_window(FailingDialogWindow())
    with pytest.raises(DomainError, match="Detalle guardado en"):
        api.import_audio()
    # En pytest el log se aísla del directorio operativo de cabina.
    assert not (import_directory / "dj_automix.log").exists()
    log_path = web_app._log_file_path()
    assert log_path.is_file()
    assert "file dialog failed" in log_path.read_text(encoding="utf-8")
    assert "file dialog failed" in api.get_logs()["content"]
    api.close()


def test_web_rename_set_persists_and_reaches_the_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan_repository = SqlitePlanRepository(tmp_path / "plan.sqlite")
    track_repository = SqliteTrackRepository(tmp_path / "plan.sqlite")
    meta_repository = SqliteMetaRepository(tmp_path / "store.sqlite")
    monkeypatch.setattr(web_app, "SqlitePlanRepository", lambda: plan_repository)
    monkeypatch.setattr(web_app, "SqliteTrackRepository", lambda: track_repository)
    monkeypatch.setattr(web_app, "SqliteMetaRepository", lambda: meta_repository)
    monkeypatch.setattr(web_app, "AudioPreviewPlayer", lambda _cfg: FakePreviewPlayer())
    monkeypatch.setattr(paths, "ensure_data_dir", lambda: tmp_path / "application-data")

    api = web_app.WebViewApi(MixerConfig())
    assert api.get_state()["set_name"] == DEFAULT_SET_NAME

    renamed = api.rename_set("  Sesión   Club Nocturno  ")
    assert renamed["set_name"] == "Sesión Club Nocturno"
    assert api.get_state()["set_name"] == "Sesión Club Nocturno"

    # Persiste: una instancia nueva (arranque siguiente) lo ve igual.
    restarted = web_app.WebViewApi(MixerConfig())
    assert restarted.get_state()["set_name"] == "Sesión Club Nocturno"

    with pytest.raises(DomainError, match="1 a 64 caracteres"):
        api.rename_set("   ")
    assert api.get_state()["set_name"] == "Sesión Club Nocturno"


def test_web_slot_payload_exposes_energy_score_breakdown(tmp_path: Path) -> None:
    slot = _plan(tmp_path).slots[0]
    score = EnergyScore(0.1, 0.3, 0.5, 0.7, 0.4)
    scored_track = replace(slot.track, energy_score=score)
    payload = web_app.WebViewApi._serialize_slot(replace(slot, track=scored_track))

    assert payload["energy_score"] == {
        "low": 0.1,
        "transients": 0.3,
        "high": 0.5,
        "dynamics": 0.7,
        "energy_score": 0.4,
    }


def test_web_imports_append_to_existing_set(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "store.sqlite"
    plan_repository = SqlitePlanRepository(db_path)
    track_repository = SqliteTrackRepository(db_path)
    player = FakePreviewPlayer()
    monkeypatch.setattr(web_app, "SqlitePlanRepository", lambda: plan_repository)
    monkeypatch.setattr(web_app, "SqliteTrackRepository", lambda: track_repository)
    monkeypatch.setattr(web_app, "AudioPreviewPlayer", lambda _cfg: player)
    monkeypatch.setattr(web_app, "FfmpegAudioAnalyzer", FakeAnalyzer)

    api = web_app.WebViewApi(MixerConfig())
    paths = (tmp_path / "first.mp3", tmp_path / "second.mp3")
    for path in paths:
        path.touch()

    first = api.organize_paths([str(paths[0])])
    second = api.organize_paths([str(paths[1])])
    duplicate = api.organize_paths([str(paths[1])])

    assert len(first["slots"]) == 1
    assert len(second["slots"]) == 2
    assert len(duplicate["slots"]) == 2
    assert {Path(slot["path"]) for slot in duplicate["slots"]} == {
        path.resolve() for path in paths
    }
    api.close()


def test_web_forced_reanalysis_bypasses_cached_bpm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "store.sqlite"
    plan_repository = SqlitePlanRepository(db_path)
    track_repository = SqliteTrackRepository(db_path)
    plan = _plan(tmp_path)
    source_paths = tuple(slot.track.path for slot in plan.slots)
    for path in source_paths:
        path.touch()
    plan_repository.save(plan)
    track_repository.save_many(tuple(slot.track for slot in plan.slots))
    player = FakePreviewPlayer()
    analyzer = ForcedReanalysisAnalyzer()
    import_directory = tmp_path / "application-data"
    monkeypatch.setattr(paths, "ensure_data_dir", lambda: import_directory)
    monkeypatch.setattr(web_app, "SqlitePlanRepository", lambda: plan_repository)
    monkeypatch.setattr(web_app, "SqliteTrackRepository", lambda: track_repository)
    monkeypatch.setattr(web_app, "AudioPreviewPlayer", lambda _cfg: player)
    monkeypatch.setattr(web_app, "FfmpegAudioAnalyzer", lambda **_kw: analyzer)

    api = web_app.WebViewApi(MixerConfig())
    state = api.reanalyze_active_track("A")

    assert state["slots"][0]["bpm"] == 130.0
    assert state["slots"][0]["bpm_cached"] == 130.0
    assert state["slots"][0]["bpm_inter_kick"] == 130.0
    api.close()


def test_web_saved_prepare_plan_is_visible_in_mix_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "store.sqlite"
    plan_repository = SqlitePlanRepository(db_path)
    track_repository = SqliteTrackRepository(db_path)
    plan = _plan(tmp_path)
    for path in tuple(slot.track.path for slot in plan.slots):
        path.touch()
    plan_repository.save(plan)
    track_repository.save_many(tuple(slot.track for slot in plan.slots))
    player = FakePreviewPlayer()
    monkeypatch.setattr(web_app, "SqlitePlanRepository", lambda: plan_repository)
    monkeypatch.setattr(web_app, "SqliteTrackRepository", lambda: track_repository)
    monkeypatch.setattr(web_app, "AudioPreviewPlayer", lambda _cfg: player)

    api = web_app.WebViewApi(MixerConfig())
    state = api.get_state()

    assert [slot["index"] for slot in state["slots"]] == [0, 1]
    assert [slot["index"] for slot in state["selected_pair"] if slot is not None] == [0, 1]
    api.close()


def test_web_sync_blocks_when_cached_and_inter_kick_bpms_disagree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "store.sqlite"
    plan_repository = SqlitePlanRepository(db_path)
    track_repository = SqliteTrackRepository(db_path)
    base_plan = _plan(tmp_path)
    conflicting_track = replace(
        base_plan.slots[1].track,
        bpm_cached=180.0,
        bpm_inter_kick=136.0,
    )
    plan = SetPlan(
        tuple(
            replace(slot, track=conflicting_track)
            if slot.index == 1
            else slot
            for slot in base_plan.slots
        )
    )
    for path in tuple(slot.track.path for slot in plan.slots):
        path.touch()
    plan_repository.save(plan)
    track_repository.save_many(tuple(slot.track for slot in plan.slots))
    player = FakePreviewPlayer()
    monkeypatch.setattr(web_app, "SqlitePlanRepository", lambda: plan_repository)
    monkeypatch.setattr(web_app, "SqliteTrackRepository", lambda: track_repository)
    monkeypatch.setattr(web_app, "AudioPreviewPlayer", lambda _cfg: player)

    api = web_app.WebViewApi(MixerConfig())
    api.toggle_playback("A")
    blocked = api.toggle_playback("B")

    assert len(player.started) == 1
    assert any("SYNC bloqueado" in message for message in blocked["messages"])
    api.close()


def test_web_automix_blocks_when_cached_and_inter_kick_bpms_disagree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "store.sqlite"
    plan_repository = SqlitePlanRepository(db_path)
    track_repository = SqliteTrackRepository(db_path)
    base_plan = _plan(tmp_path)
    conflicting_track = replace(
        base_plan.slots[1].track,
        bpm_cached=180.0,
        bpm_inter_kick=136.0,
    )
    plan = SetPlan(
        tuple(
            replace(slot, track=conflicting_track)
            if slot.index == 1
            else slot
            for slot in base_plan.slots
        )
    )
    for path in tuple(slot.track.path for slot in plan.slots):
        path.touch()
    plan_repository.save(plan)
    track_repository.save_many(tuple(slot.track for slot in plan.slots))
    player = FakePreviewPlayer()
    monkeypatch.setattr(web_app, "SqlitePlanRepository", lambda: plan_repository)
    monkeypatch.setattr(web_app, "SqliteTrackRepository", lambda: track_repository)
    monkeypatch.setattr(web_app, "AudioPreviewPlayer", lambda _cfg: player)

    api = web_app.WebViewApi(MixerConfig())
    blocked = api.toggle_automix()

    assert blocked["automix"]["playing"] is False
    assert any("SYNC bloqueado" in message for message in blocked["messages"])
    api.close()


def test_web_track_controls_preview_approve_remove_and_clear(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "store.sqlite"
    plan_repository = SqlitePlanRepository(db_path)
    track_repository = SqliteTrackRepository(db_path)
    plan = _plan(tmp_path)
    source_paths = tuple(slot.track.path for slot in plan.slots)
    for path in source_paths:
        path.touch()
    plan_repository.save(plan)
    track_repository.save_many(tuple(slot.track for slot in plan.slots))
    player = FakePreviewPlayer()
    monkeypatch.setattr(web_app, "SqlitePlanRepository", lambda: plan_repository)
    monkeypatch.setattr(web_app, "SqliteTrackRepository", lambda: track_repository)
    monkeypatch.setattr(web_app, "AudioPreviewPlayer", lambda _cfg: player)

    api = web_app.WebViewApi(MixerConfig())
    playing = api.preview_slot(0)
    assert playing["playback"]["A"]["playing"] is True
    stopped = api.preview_slot(0)
    assert stopped["playback"]["A"]["playing"] is False

    approved = api.approve_slot(0)
    assert approved["approved_count"] == 1
    remaining = api.remove_slot(0)
    assert len(remaining["slots"]) == 1
    assert Path(remaining["slots"][0]["path"]) == source_paths[1]
    assert tuple(track.path for track in track_repository.all()) == (source_paths[1],)
    assert source_paths[0].is_file()

    cleared = api.clear_track_list()
    assert cleared["slots"] == []
    assert plan_repository.load() is None
    assert track_repository.all() == ()
    assert all(path.is_file() for path in source_paths)
    api.close()


def test_web_manual_sync_nudges_b_phase_without_restarting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "store.sqlite"
    plan_repository = SqlitePlanRepository(db_path)
    track_repository = SqliteTrackRepository(db_path)
    plan = _plan(tmp_path)
    for path in tuple(slot.track.path for slot in plan.slots):
        path.touch()
    plan_repository.save(plan)
    track_repository.save_many(tuple(slot.track for slot in plan.slots))
    player = FakePreviewPlayer()
    monkeypatch.setattr(web_app, "SqlitePlanRepository", lambda: plan_repository)
    monkeypatch.setattr(web_app, "SqliteTrackRepository", lambda: track_repository)
    monkeypatch.setattr(web_app, "AudioPreviewPlayer", lambda _cfg: player)

    api = web_app.WebViewApi(MixerConfig())
    api.toggle_playback("A")
    api.toggle_playback("B")
    player.positions = {"A": 0.0, "B": 0.25}

    api.get_state()

    assert player.output_ratios["B"] == pytest.approx(1.003, abs=1e-6)
    assert len(player.started) == 2
    api.close()


def test_removing_last_track_clears_plan_without_deleting_audio(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "store.sqlite"
    plan_repository = SqlitePlanRepository(db_path)
    track_repository = SqliteTrackRepository(db_path)
    plan = SetPlan((_plan(tmp_path).slots[0],))
    source_path = plan.slots[0].track.path
    source_path.touch()
    plan_repository.save(plan)
    track_repository.save_many((plan.slots[0].track,))
    monkeypatch.setattr(web_app, "SqlitePlanRepository", lambda: plan_repository)
    monkeypatch.setattr(web_app, "SqliteTrackRepository", lambda: track_repository)
    monkeypatch.setattr(web_app, "AudioPreviewPlayer", lambda _cfg: FakePreviewPlayer())

    api = web_app.WebViewApi(MixerConfig())
    state = api.remove_slot(0)

    assert state["slots"] == []
    assert state["selected_index"] is None
    assert plan_repository.load() is None
    assert track_repository.all() == ()
    assert source_path.is_file()
    api.close()


def test_web_api_generates_exact_candidates_and_selects_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "store.sqlite"
    plan_repository = SqlitePlanRepository(db_path)
    track_repository = SqliteTrackRepository(db_path)
    tracks = tuple(
        TrackAnalysis(
            path=(tmp_path / f"candidate-{index}.mp3").resolve(),
            bpm=120.0,
            camelot=CamelotKey(number, "A"),
            energy=energy,
            duration_beats=122,
            segments=(
                Segment(SegmentKind.INTRO, 0, 20),
                Segment(SegmentKind.BODY, 20, 100),
                Segment(SegmentKind.OUTRO, 100, 122),
            ),
            envelope=(0.5,) * 8,
        )
        for index, (number, energy) in enumerate(((8, 0.3), (9, 0.7)))
    )
    track_repository.save_many(tracks)
    player = FakePreviewPlayer()
    monkeypatch.setattr(web_app, "SqlitePlanRepository", lambda: plan_repository)
    monkeypatch.setattr(web_app, "SqliteTrackRepository", lambda: track_repository)
    monkeypatch.setattr(web_app, "AudioPreviewPlayer", lambda _cfg: player)

    api = web_app.WebViewApi(MixerConfig(transition_bars=1))
    batch = api.search_set_candidates(2, "8A", "main")

    assert batch["complete"] is True
    assert len(batch["candidates"]) == 1
    assert batch["candidates"][0]["duration_seconds"] == 120
    assert batch["candidates"][0]["key_progression"][0] == "8A"
    selected = api.select_set_candidate(
        batch["search_id"], batch["candidates"][0]["candidate_id"]
    )
    assert len(selected["slots"]) == 2
    assert selected["pending_count"] == 2
    assert plan_repository.load() is not None
    random_batch = api.search_set_candidates(2, "8A", "random")
    assert random_batch["energy_profile"] in {"warmup", "main", "extreme"}
    api.close()


def test_plan_revision_tracks_set_changes_so_ui_can_drop_stale_states(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "store.sqlite"
    plan_repository = SqlitePlanRepository(db_path)
    track_repository = SqliteTrackRepository(db_path)
    tracks = tuple(
        TrackAnalysis(
            path=(tmp_path / f"revision-{index}.mp3").resolve(),
            bpm=120.0,
            camelot=CamelotKey(8, "A"),
            energy=0.2 + index * 0.2,
            duration_beats=122,
            segments=(
                Segment(SegmentKind.INTRO, 0, 20),
                Segment(SegmentKind.BODY, 20, 100),
                Segment(SegmentKind.OUTRO, 100, 122),
            ),
            envelope=(0.5,) * 8,
        )
        for index in range(4)
    )
    track_repository.save_many(tracks)
    player = FakePreviewPlayer()
    monkeypatch.setattr(web_app, "SqlitePlanRepository", lambda: plan_repository)
    monkeypatch.setattr(web_app, "SqliteTrackRepository", lambda: track_repository)
    monkeypatch.setattr(web_app, "AudioPreviewPlayer", lambda _cfg: player)

    api = web_app.WebViewApi(MixerConfig(transition_bars=1))
    initial = api.get_state()
    first_revision = initial["plan_revision"]

    batch = api.search_set_candidates(4, "8A", "extreme")
    selected = api.select_set_candidate(
        batch["search_id"], batch["candidates"][0]["candidate_id"]
    )

    # Elegir una propuesta cambia el set: la revisión debe crecer para que la
    # UI descarte cualquier get_state lento que llegue con el plan anterior.
    assert selected["plan_revision"] > first_revision
    assert api.get_state()["plan_revision"] == selected["plan_revision"]
    assert api.get_playback_state()["plan_revision"] == selected["plan_revision"]
    assert [slot["path"] for slot in selected["slots"]] != [
        slot["path"] for slot in initial["slots"]
    ]

    cleared = api.clear_track_list()
    assert cleared["plan_revision"] > selected["plan_revision"]
    api.close()


def test_candidate_preview_plays_sequentially_and_seeks_without_selecting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "store.sqlite"
    plan_repository = SqlitePlanRepository(db_path)
    track_repository = SqliteTrackRepository(db_path)
    tracks = tuple(
        replace(
            slot.track,
            path=(tmp_path / f"preview-{index}.mp3").resolve(),
            bpm=120.0,
            duration_beats=122,
            segments=(
                Segment(SegmentKind.INTRO, 0, 24),
                Segment(SegmentKind.BODY, 24, 96),
                Segment(SegmentKind.OUTRO, 96, 122),
            ),
        )
        for index, slot in enumerate(_plan(tmp_path).slots)
    )
    track_repository.save_many(tracks)
    player = FakePreviewPlayer()
    clock = [100.0]
    monkeypatch.setattr(web_app, "SqlitePlanRepository", lambda: plan_repository)
    monkeypatch.setattr(web_app, "SqliteTrackRepository", lambda: track_repository)
    monkeypatch.setattr(web_app, "AudioPreviewPlayer", lambda _cfg: player)
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])

    api = web_app.WebViewApi(MixerConfig(transition_bars=1))
    batch = api.search_set_candidates(2, "8A", "main")
    candidate_id = batch["candidates"][0]["candidate_id"]

    started = api.toggle_candidate_preview(batch["search_id"], candidate_id)
    assert started["playing"] is True
    assert started["track_index"] == 0
    assert player.started[-1] == ("candidate-preview", tracks[0].path, 0.0)
    assert api.get_state()["slots"] == []

    clock[0] += 62.0
    advanced = api.get_playback_state()["candidate_preview"]
    assert advanced is not None
    assert advanced["playing"] is True
    assert advanced["track_index"] == 1
    assert player.started[-1][0:2] == ("candidate-preview", tracks[1].path)
    assert player.started[-1][2] == pytest.approx(1.0)

    seeked = api.seek_candidate_preview(batch["search_id"], candidate_id, 65.0)
    assert seeked["playing"] is True
    assert seeked["track_index"] == 1
    assert player.started[-1][0:2] == ("candidate-preview", tracks[1].path)
    assert player.started[-1][2] == pytest.approx(4.0)

    paused = api.toggle_candidate_preview(batch["search_id"], candidate_id)
    assert paused["playing"] is False
    assert paused["elapsed_seconds"] == pytest.approx(65.0, abs=0.5)
    paused_state = api.get_playback_state()["candidate_preview"]
    assert paused_state is not None
    assert paused_state["playing"] is False
    api.close()


def test_web_automix_previews_without_gate_and_blocks_manual_mix_while_active(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "store.sqlite"
    plan_repository = SqlitePlanRepository(db_path)
    track_repository = SqliteTrackRepository(db_path)
    plan = _plan(tmp_path)
    for slot in plan.slots:
        slot.track.path.touch()
    plan_repository.save(plan)
    track_repository.save_many(tuple(slot.track for slot in plan.slots))
    player = FakePreviewPlayer()
    clock = [100.0]
    monkeypatch.setattr(web_app, "SqlitePlanRepository", lambda: plan_repository)
    monkeypatch.setattr(web_app, "SqliteTrackRepository", lambda: track_repository)
    monkeypatch.setattr(web_app, "AudioPreviewPlayer", lambda _cfg: player)
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])

    api = web_app.WebViewApi(MixerConfig())
    started = api.toggle_automix()

    assert started["gate_ready"] is False
    assert started["pending_count"] == 2
    assert started["automix"]["playing"] is True
    assert started["automix"]["current_index"] == 0
    assert started["automix"]["channel_a_index"] == 0
    assert started["automix"]["channel_b_index"] == 1
    assert started["automix"]["transitioning"] is False
    assert started["automix"]["mix"]["A"]["fader"] == pytest.approx(1.0)
    assert started["automix"]["mix"]["B"]["fader"] == pytest.approx(0.0)
    assert started["playback"]["A"]["playing"] is True
    assert started["playback"]["B"]["playing"] is False
    assert player.started == [("A", plan.slots[0].track.path, 0.0)]

    with pytest.raises(DomainError, match="mezcla automática"):
        api.set_mix("A", 0.5, 1.0, 1.0, 1.0)

    clock[0] += 45.0
    live = api.get_playback_state()

    assert live["automix"]["playing"] is True
    assert live["automix"]["transitioning"] is True
    assert live["playback"]["B"]["playing"] is True
    assert player.started[-1][0:2] == ("B", plan.slots[1].track.path)
    # En low_swap: fA sigue a unidad, fB ya entro y midA empieza a ceder cuerpo.
    assert live["automix"]["mix"]["A"]["fader"] == pytest.approx(1.0)
    assert live["automix"]["mix"]["B"]["fader"] == pytest.approx(1.0)
    assert live["automix"]["mix"]["A"]["mid"] < 1.0
    assert live["automix"]["mix"]["B"]["low"] > 0.0

    clock[0] += 12.0
    closing = api.get_playback_state()

    assert closing["automix"]["playing"] is True
    # En fader_out (cierre): recien ahora cae fA y B queda a unidad.
    assert closing["automix"]["mix"]["A"]["fader"] < 1.0
    assert closing["automix"]["mix"]["B"]["fader"] == pytest.approx(1.0)

    clock[0] += 68.0
    finished = api.get_playback_state()

    assert finished["automix"]["playing"] is False
    assert finished["playback"]["A"]["playing"] is False
    assert finished["playback"]["B"]["playing"] is False
    assert api.get_state()["selected_index"] == 1

    manual = api.set_mix("B", 0.25, 1.0, 0.5, 0.75)
    assert manual["automix"]["playing"] is False
    api.close()


def test_web_move_slot_reorders_persists_and_resets_affected_approvals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "store.sqlite"
    plan_repository = SqlitePlanRepository(db_path)
    track_repository = SqliteTrackRepository(db_path)
    base = _plan(tmp_path)
    third_track = replace(base.slots[0].track, path=(tmp_path / "track-2.mp3").resolve())
    plan = SetPlan((*base.slots, PlanSlot(2, third_track, 0, 128)))
    source_paths = tuple(slot.track.path for slot in plan.slots)
    for path in source_paths:
        path.touch()
    plan_repository.save(plan)
    track_repository.save_many(tuple(slot.track for slot in plan.slots))
    player = FakePreviewPlayer()
    monkeypatch.setattr(web_app, "SqlitePlanRepository", lambda: plan_repository)
    monkeypatch.setattr(web_app, "SqliteTrackRepository", lambda: track_repository)
    monkeypatch.setattr(web_app, "AudioPreviewPlayer", lambda _cfg: player)

    api = web_app.WebViewApi(MixerConfig())
    assert api.approve_all()["gate_ready"] is True
    moved = api.move_slot(2, 0)
    expected_order = (source_paths[2], source_paths[0], source_paths[1])

    assert [Path(slot["path"]) for slot in moved["slots"]] == list(expected_order)
    assert [slot["index"] for slot in moved["slots"]] == [0, 1, 2]
    assert moved["selected_index"] == 0
    assert moved["pending_count"] == 3
    assert moved["gate_ready"] is False
    assert moved["summary"]["overlap_bars"] == [16, 16]
    persisted = plan_repository.load()
    assert persisted is not None
    assert tuple(slot.track.path for slot in persisted.slots) == expected_order
    with pytest.raises(DomainError, match="fuera del plan"):
        api.move_slot(0, 9)
    with pytest.raises(DomainError, match="entero"):
        api.move_slot(True, 0)
    api.close()


def test_web_slot_dto_exposes_conditioning_bars_and_controls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "store.sqlite"
    plan_repository = SqlitePlanRepository(db_path)
    track_repository = SqliteTrackRepository(db_path)
    base = _plan(tmp_path)
    track_a = replace(base.slots[0].track, break_anchors_beats=(96,))
    track_b = replace(base.slots[1].track, kick_times_seconds=(1.0,))
    plan = SetPlan(
        (
            PlanSlot(0, track_a, 0, 128),
            PlanSlot(1, track_b, 0, 128),
        )
    )
    plan_repository.save(plan)
    track_repository.save_many((track_a, track_b))
    monkeypatch.setattr(web_app, "SqlitePlanRepository", lambda: plan_repository)
    monkeypatch.setattr(web_app, "SqliteTrackRepository", lambda: track_repository)
    monkeypatch.setattr(web_app, "AudioPreviewPlayer", lambda _cfg: FakePreviewPlayer())

    api = web_app.WebViewApi(MixerConfig())
    state = api.get_state()
    slot_b = state["slots"][1]
    assert slot_b["mix_in_bar"] == pytest.approx(0.52, abs=0.05)
    assert slot_b["mix_out_start_bar"] == pytest.approx(24.0)
    assert slot_b["mix_out_end_bar"] == pytest.approx(32.0)
    assert slot_b["mix_in_window"] is not None
    assert slot_b["mix_out_window"] is not None
    assert slot_b["mix_out_window"]["bars"] == pytest.approx(8.0)
    assert slot_b["mix_out_window"]["stop_reason"] == "no_kick"
    assert slot_b["sync_offset_ms"] is not None

    nudged = api.nudge_slot("A", delta_beats=4.0, delta_ms=0.0)
    assert nudged["playback"]["A"]["position_beats"] == pytest.approx(4.0)

    overridden = api.override_mix_out(0, 80.0, 120.0)
    assert overridden["slots"][1]["mix_out_start_bar"] == pytest.approx(20.0)
    assert overridden["slots"][1]["mix_out_end_bar"] == pytest.approx(30.0)
    assert overridden["slots"][0]["approved"] is False
    api.close()


def test_import_error_logging_is_isolated_under_pytest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    operational = tmp_path / "dj_automix.log"
    monkeypatch.setattr(web_app.paths, "ensure_data_dir", lambda: tmp_path)
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "unit::test")

    path = web_app._log_import_error()

    assert path != operational
    assert not operational.exists()
    assert path.name.startswith("dj_automix_pytest_")


def test_web_manual_track_metadata_override_survives_reanalysis(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "store.sqlite"
    plan_repository = SqlitePlanRepository(db_path)
    track_repository = SqliteTrackRepository(db_path)
    plan = _plan(tmp_path)
    for path in tuple(slot.track.path for slot in plan.slots):
        path.touch()
    plan_repository.save(plan)
    track_repository.save_many(tuple(slot.track for slot in plan.slots))
    player = FakePreviewPlayer()
    import_directory = tmp_path / "application-data"
    monkeypatch.setattr(paths, "ensure_data_dir", lambda: import_directory)
    monkeypatch.setattr(web_app, "SqlitePlanRepository", lambda: plan_repository)
    monkeypatch.setattr(web_app, "SqliteTrackRepository", lambda: track_repository)
    monkeypatch.setattr(web_app, "AudioPreviewPlayer", lambda _cfg: player)
    monkeypatch.setattr(
        web_app, "FfmpegAudioAnalyzer", lambda **_kw: ForcedReanalysisAnalyzer()
    )

    api = web_app.WebViewApi(MixerConfig())
    edited = api.update_track_metadata(0, bpm=147.5, key="10b")
    slot = edited["slots"][0]
    assert slot["bpm"] == 147.5
    assert slot["bpm_raw"] == 147.5
    assert slot["camelot"] == "10B"
    assert slot["bpm_source"] == "manual"
    assert slot["key_source"] == "manual"
    assert slot["manual_override"] is True
    assert slot["needs_review"] is False
    stored = next(t for t in track_repository.all() if t.path == plan.slots[0].track.path)
    assert stored.manual_override is True
    assert stored.bpm == 147.5
    assert str(stored.camelot) == "10B"

    # El re-análisis forzado no debe pisar el override manual.
    forced = api.reanalyze_active_track("A")
    forced_slot = forced["slots"][0]
    assert forced_slot["bpm"] == 147.5
    assert forced_slot["bpm_raw"] == 147.5
    assert forced_slot["camelot"] == "10B"
    assert forced_slot["manual_override"] is True

    with pytest.raises(DomainError):
        api.update_track_metadata(0, bpm=140.0, key="13Z")
    with pytest.raises(DomainError):
        api.update_track_metadata(0, bpm=10.0)
    api.close()


def test_web_recording_sidecar_contains_keys_and_markers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "store.sqlite"
    plan_repository = SqlitePlanRepository(db_path)
    track_repository = SqliteTrackRepository(db_path)
    plan = _plan(tmp_path)
    slot_b = plan.slots[1]
    plan = SetPlan(
        (
            plan.slots[0],
            replace(
                slot_b,
                track=replace(slot_b.track, camelot=CamelotKey(9, "A")),
            ),
        )
    )
    plan_repository.save(plan)
    track_repository.save_many(tuple(slot.track for slot in plan.slots))
    recorder = MasterRecorder(sample_rate=48_000, channels=2)
    player = FakePreviewPlayer()
    player.recorder = recorder  # type: ignore[attr-defined]
    player.recording_status = recorder.status  # type: ignore[attr-defined]
    data_dir = tmp_path / "application-data"
    monkeypatch.setattr(web_app, "SqlitePlanRepository", lambda: plan_repository)
    monkeypatch.setattr(web_app, "SqliteTrackRepository", lambda: track_repository)
    monkeypatch.setattr(web_app, "AudioPreviewPlayer", lambda _cfg: player)
    monkeypatch.setattr(paths, "ensure_data_dir", lambda: data_dir)

    api = web_app.WebViewApi(MixerConfig())
    state = api.toggle_recording()
    assert state["recording"]["recording"] is True
    api.record_mix_marker("MARK_IN")
    api.record_mix_marker("SWAP_LOW")
    api.record_mix_marker("MARK_OUT")
    stopped = recorder.stop()
    assert stopped.sidecar_path is not None
    lines = [
        json.loads(line)
        for line in Path(stopped.sidecar_path).read_text(encoding="utf-8").splitlines()
    ]
    start = lines[0]
    assert start["key_a"] == "8A"
    assert start["key_b"] == "9A"
    assert start["camelot_distance"] == 1
    assert start["is_harmonic_match"] is True
    markers = [entry for entry in lines if entry.get("event") == "mix_marker"]
    assert [entry["marker"] for entry in markers] == ["MARK_IN", "SWAP_LOW", "MARK_OUT"]
    for entry in markers:
        assert entry["key_a"] == "8A"
        assert entry["key_b"] == "9A"
        assert entry["camelot_distance"] == 1
        assert entry["is_harmonic_match"] is True
    api.close()
