from __future__ import annotations

import sys
import time
import types
from dataclasses import replace
from pathlib import Path
from threading import RLock
from typing import cast

import pytest

webview_module = types.ModuleType("webview")
webview_module.FileDialog = types.SimpleNamespace(OPEN=1)  # type: ignore[attr-defined]
webview_module.WebViewException = RuntimeError  # type: ignore[attr-defined]
sys.modules.setdefault("webview", webview_module)

from dj_automix.application.approve_slot import ApproveSlot  # noqa: E402
from dj_automix.application.clear_track_list import ClearTrackList  # noqa: E402
from dj_automix.application.organize_tracks import OrganizeTracks  # noqa: E402
from dj_automix.application.record_midi_session import RecordMidiSession  # noqa: E402
from dj_automix.application.remove_track import RemoveTrack  # noqa: E402
from dj_automix.application.reorder_plan import ReorderPlan  # noqa: E402
from dj_automix.domain.models import (  # noqa: E402
    CamelotKey,
    MixerConfig,
    Segment,
    SegmentKind,
    SetPlan,
    TrackAnalysis,
)
from dj_automix.domain.policies import AUDIO_SAMPLE_RATE  # noqa: E402
from dj_automix.infrastructure.audio.live_mixer import AudioPreviewPlayer  # noqa: E402
from dj_automix.infrastructure.midi.controller import MidoMidiController  # noqa: E402
from dj_automix.infrastructure.midi.recorder import JsonlMidiRecorder  # noqa: E402
from dj_automix.infrastructure.persistence import paths as store_paths  # noqa: E402
from dj_automix.infrastructure.persistence.sqlite_plan import (  # noqa: E402
    SqlitePlanRepository,
)
from dj_automix.infrastructure.persistence.sqlite_store import (  # noqa: E402
    SqliteTrackRepository,
)
from dj_automix.infrastructure.ui.web_app import WebViewApi  # noqa: E402


class _Analyzer:
    def analyze(self, path: Path) -> TrackAnalysis:
        bpm = 128.0 if "a" in path.stem.lower() else 136.0
        inter = 136.0 if "bpm_conflict" in path.stem.lower() else bpm
        cached = 180.0 if "bpm_conflict" in path.stem.lower() else bpm
        return TrackAnalysis(
            path=path,
            bpm=bpm,
            bpm_cached=cached,
            bpm_inter_kick=inter,
            camelot=CamelotKey(8, "A"),
            energy=0.7,
            duration_beats=512,
            segments=(Segment(SegmentKind.BODY, 0, 512),),
            envelope=tuple(0.5 for _ in range(64)),
        )


class _Recorder:
    is_recording = True

    def __init__(self) -> None:
        self.events: list[dict[str, object]] = []

    def record_event(self, event: dict[str, object]) -> None:
        self.events.append(dict(event))


class _Player:
    output_latency_ms = 10.0  # 480 muestras a 48 kHz
    master_levels = (0.0, 0.0)
    last_error = None

    def __init__(self, bpms: dict[str, float]) -> None:
        self.bpms = bpms
        self.recorder = _Recorder()
        self._playing: dict[str, tuple[float, float]] = {}

    def play(self, channel: str, path: Path, start_seconds: float, **kwargs: object) -> None:
        self._playing[channel] = (start_seconds, time.monotonic())

    def stop(self, channel: str, *args: object, **kwargs: object) -> None:
        self._playing.pop(channel, None)

    def stop_all(self, *args: object, **kwargs: object) -> None:
        self._playing.clear()

    def is_playing(self, channel: str, *args: object) -> bool:
        return channel in self._playing

    def poll(self, *args: object, **kwargs: object) -> None:
        return None

    def position_seconds(self, channel: str, *args: object) -> float | None:
        sample = self.position_samples(channel, *args)
        return None if sample is None else sample / AUDIO_SAMPLE_RATE

    def position_samples(self, channel: str, *args: object) -> int | None:
        started = self._playing.get(channel)
        if started is None:
            return None
        start_seconds, started_at = started
        elapsed = max(0.0, time.monotonic() - started_at)
        return int(round((start_seconds + elapsed) * AUDIO_SAMPLE_RATE))

    def set_mix(self, *args: object, **kwargs: object) -> None:
        return None

    def get_mix(self, *args: object, **kwargs: object) -> tuple[float, float, float, float]:
        return (0.8, 1.0, 1.0, 1.0)

    def master_levels_state(self) -> tuple[float, float]:
        return (0.0, 0.0)

    def recording_status(self) -> types.SimpleNamespace:
        return types.SimpleNamespace(
            recording=True,
            output_path=None,
            sidecar_path=None,
            duration_seconds=0.0,
            bytes_written=0,
            frames_written=0,
            last_error=None,
        )

    def close(self) -> None:
        return None

    @property
    def sample_rate(self) -> int:
        return AUDIO_SAMPLE_RATE


@pytest.fixture()
def temp_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setattr(store_paths, "data_dir", lambda: data_dir)
    monkeypatch.setattr(store_paths, "db_path", lambda: data_dir / "store.sqlite")
    return data_dir / "store.sqlite"


def _make_api(bpms: dict[str, float]) -> WebViewApi:
    api = WebViewApi.__new__(WebViewApi)
    api._lock = RLock()
    api._window = None
    api._cfg = MixerConfig()
    api._player = cast(AudioPreviewPlayer, _Player(bpms))
    api._tracks = SqliteTrackRepository()
    api._plans = SqlitePlanRepository()
    api._plan = None
    api._selected_index = None
    api._starts = {}
    api._playheads = {"A": 0.0, "B": 0.0}
    api._messages = []
    api._upload_directory = None
    api._uploads = {}
    api._candidate_search_id = None
    api._candidate_search = None
    api._candidate_plans = {}
    api._candidate_preview = None
    api._automix = None
    api._automix_snapshot = None
    api._last_sync_audit_ts = 0.0
    api._last_launch = None
    api._waveforms = None
    api._organizer = OrganizeTracks(_Analyzer(), api._tracks, api._plans, api._cfg)
    api._remove_track = RemoveTrack(api._tracks, api._plans)
    api._approver = ApproveSlot(api._plans)
    api._clear_track_list = ClearTrackList(api._tracks, api._plans)
    api._reorder = ReorderPlan(api._plans, api._cfg)
    api._midi_controller = MidoMidiController()
    api._midi_recorder = JsonlMidiRecorder()
    api._midi_session = RecordMidiSession(
        api._midi_controller, api._midi_recorder, api._cfg
    )
    return api


def test_start_on_beat_launch_emits_sidecar_telemetry(
    temp_store: Path, tmp_path: Path
) -> None:
    a = tmp_path / "track_a.mp3"
    b = tmp_path / "track_b.mp3"
    a.write_bytes(b"A")
    b.write_bytes(b"B")

    api = _make_api({"A": 128.0, "B": 136.0})
    state = api.organize_paths([str(a), str(b)])
    assert len(state["slots"]) == 2
    assert state["slots"][0]["downbeat_sample"] == 0
    assert isinstance(state["slots"][1]["mix_in_sample"], int)

    api.toggle_playback("A")
    api.toggle_playback("B")

    events = api._player.recorder.events  # type: ignore[attr-defined]
    launch_events = [e for e in events if e.get("event") == "quantized_launch"]
    assert len(launch_events) == 1
    launch = launch_events[0]
    for key in (
        "launch_bar",
        "deck_a_sample",
        "deck_b_start_sample",
        "initial_offset_ms",
        "post_launch_drift_ms",
    ):
        assert key in launch
    assert int(launch["latency_samples"]) == 480
    assert (
        int(launch["deck_b_start_sample"])
        + int(launch["deck_b_anchor_sample"])
        + int(launch["latency_samples"])
        == int(launch["deck_a_target_sample"])
    )

    # Al envejecer el reloj, se mide y registra la deriva post-arranque una sola vez.
    api._last_launch["started_at"] = time.monotonic() - 1.0  # type: ignore[index]
    api.get_state()
    drift_events = [e for e in events if e.get("event") == "launch_drift"]
    assert len(drift_events) == 1
    assert "post_launch_drift_ms" in drift_events[0]
    api.get_state()
    assert len([e for e in events if e.get("event") == "launch_drift"]) == 1


def test_slot_anchors_use_inter_kick_when_cache_disagrees(
    temp_store: Path, tmp_path: Path
) -> None:
    a = tmp_path / "track_a.mp3"
    b = tmp_path / "bpm_conflict.mp3"
    a.write_bytes(b"A")
    b.write_bytes(b"B")
    api = _make_api({"A": 128.0, "B": 136.0})
    api.organize_paths([str(a), str(b)])
    plan = api._plan
    assert plan is not None
    # Simula un cache persistido discrepante como el observado en cabina.
    api._plan = SetPlan(
        tuple(
            replace(
                slot,
                track=replace(slot.track, bpm_cached=180.0, bpm_inter_kick=136.0),
            )
            if slot.index == 1
            else slot
            for slot in plan.slots
        )
    )
    state = api.get_state()
    slot_b = state["slots"][1]
    assert slot_b["bpm_cached"] == 180.0
    assert slot_b["bpm_inter_kick"] == 136.0
    assert slot_b["downbeat_sample"] == 0
    if slot_b["mix_in_beat"] is not None:
        expected = int(round(float(slot_b["mix_in_beat"]) * 60.0 / 136.0 * AUDIO_SAMPLE_RATE))
        assert slot_b["mix_in_sample"] == expected
