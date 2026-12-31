from __future__ import annotations

import sys
import types
from pathlib import Path
from typing import cast

import pytest

webview_module = types.ModuleType("webview")
webview_module.FileDialog = types.SimpleNamespace(OPEN=1)  # type: ignore[attr-defined]
webview_module.WebViewException = RuntimeError  # type: ignore[attr-defined]
sys.modules.setdefault("webview", webview_module)

from threading import RLock  # noqa: E402

from dj_automix.application.approve_slot import ApproveSlot  # noqa: E402
from dj_automix.application.clear_track_list import ClearTrackList  # noqa: E402
from dj_automix.application.organize_tracks import OrganizeTracks  # noqa: E402
from dj_automix.application.record_midi_session import RecordMidiSession  # noqa: E402
from dj_automix.application.remove_track import RemoveTrack  # noqa: E402
from dj_automix.application.reorder_plan import ReorderPlan  # noqa: E402
from dj_automix.domain.models import (  # noqa: E402
    CamelotKey,
    MixerConfig,
    PlanSlot,
    Segment,
    SegmentKind,
    TrackAnalysis,
)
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
from dj_automix.infrastructure.ui.web_app import SlotPayload, WebViewApi  # noqa: E402


class _FakeAnalyzer:
    def analyze(self, path: Path) -> TrackAnalysis:
        name = path.stem
        bpm = 128.0 if "a" in name.lower() else 130.0
        return TrackAnalysis(
            path=path,
            bpm=bpm,
            camelot=CamelotKey(8, "A"),
            energy=0.7,
            duration_beats=512,
            segments=(Segment(SegmentKind.BODY, 0, 512),),
            envelope=tuple(0.5 for _ in range(64)),
        )


class _FakePlayer:
    output_latency_ms = 0.0
    master_levels = (0.0, 0.0)
    last_error = None

    def play(self, *args: object, **kwargs: object) -> None:
        return None

    def stop(self, *args: object, **kwargs: object) -> None:
        return None

    def stop_all(self, *args: object, **kwargs: object) -> None:
        return None

    def is_playing(self, *args: object, **kwargs: object) -> bool:
        return False

    def poll(self, *args: object, **kwargs: object) -> None:
        return None

    def position_seconds(self, *args: object, **kwargs: object) -> float:
        return 0.0

    def set_mix(self, *args: object, **kwargs: object) -> None:
        return None

    def get_mix(self, *args: object, **kwargs: object) -> tuple[float, float, float, float]:
        return (0.8, 1.0, 1.0, 1.0)

    def master_levels_state(self) -> tuple[float, float]:
        return (0.0, 0.0)

    def start_recording(self, *args: object, **kwargs: object) -> None:
        raise AssertionError("not used")

    def stop_recording(self) -> None:
        raise AssertionError("not used")

    def recording_status(self) -> types.SimpleNamespace:
        return types.SimpleNamespace(
            recording=False,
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
        return 48000


@pytest.fixture()
def temp_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setattr(store_paths, "data_dir", lambda: data_dir)
    monkeypatch.setattr(store_paths, "db_path", lambda: data_dir / "store.sqlite")
    return data_dir / "store.sqlite"


def _make_api() -> WebViewApi:
    api = WebViewApi.__new__(WebViewApi)
    api._lock = RLock()
    api._window = None
    api._cfg = MixerConfig()
    api._player = cast(AudioPreviewPlayer, _FakePlayer())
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
    api._organizer = OrganizeTracks(_FakeAnalyzer(), api._tracks, api._plans, api._cfg)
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


def test_prepare_saved_tracks_are_returned_by_mix_state(
    temp_store: Path, tmp_path: Path
) -> None:
    a = tmp_path / "track_a.mp3"
    b = tmp_path / "track_b.mp3"
    a.write_bytes(b"A")
    b.write_bytes(b"B")

    api = _make_api()
    state = api.organize_paths([str(a), str(b)])

    assert len(state["slots"]) == 2
    titles = [slot["title"] for slot in state["slots"]]
    assert titles == [a.name, b.name]

    # Simulate switching to Mix view: frontend calls get_state() again.
    mix_state = api.get_state()
    assert len(mix_state["slots"]) == 2
    assert [s["title"] for s in mix_state["slots"]] == titles
    assert [s["path"] for s in mix_state["slots"]] == [s["path"] for s in state["slots"]]


def test_get_state_degrades_broken_slot_instead_of_emptying_list(
    temp_store: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    a = tmp_path / "track_a.mp3"
    b = tmp_path / "track_b.mp3"
    a.write_bytes(b"A")
    b.write_bytes(b"B")

    api = _make_api()
    api.organize_paths([str(a), str(b)])

    original = WebViewApi._serialize_slot_payload

    def boom(
        slot: PlanSlot,
        track: TrackAnalysis,
        bar_beats: float = 4.0,
    ) -> SlotPayload:
        if slot.index == 1:
            raise RuntimeError("boom")
        return original(slot, track, bar_beats)

    monkeypatch.setattr(WebViewApi, "_serialize_slot_payload", staticmethod(boom))
    state = api.get_state()

    assert len(state["slots"]) == 2
    assert state["slots"][0]["title"] == a.name
    assert state["slots"][1]["title"] == b.name
    assert state["slots"][1]["segments"] == []
    assert any("No se pudo serializar" in msg or "boom" in msg for msg in state["messages"])
