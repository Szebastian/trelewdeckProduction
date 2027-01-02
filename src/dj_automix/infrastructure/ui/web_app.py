"""Interfaz WebView integrada con los casos de uso y el mixer local."""
from __future__ import annotations

import base64
import binascii
import contextlib
import logging
import os
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass, replace
from math import isfinite
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir
from threading import RLock
from typing import Any, Final, NotRequired, Protocol, TypedDict
from uuid import uuid4

import numpy as np
import numpy.typing as npt
import webview

from ...application.approve_slot import ApproveSlot
from ...application.build_set_candidates import (
    BuildSetCandidates,
    EnergyProfile,
)
from ...application.clear_track_list import ClearTrackList
from ...application.organize_tracks import OrganizeTracks
from ...application.record_midi_session import DeckState, RecordMidiSession
from ...application.remove_track import RemoveTrack
from ...application.rename_set import DEFAULT_SET_NAME, RenameSet
from ...application.reorder_plan import ReorderPlan
from ...domain.models import (
    CONDITIONING_SCHEMA_VERSION,
    MAX_BPM,
    MIN_BPM,
    CamelotKey,
    DomainError,
    ExitWindowKind,
    MetadataSource,
    MidiMapping,
    MidiMappingEntry,
    MidiMarker,
    MidiParam,
    MixConditioning,
    MixerConfig,
    MixStopReason,
    PlanSlot,
    Segment,
    SegmentKind,
    SetPlan,
    TrackAnalysis,
)
from ...domain.policies import (
    AUDIO_SAMPLE_RATE,
    anchor_sample_for_beat,
    build_sync_telemetry,
    camelot_compatibility,
    compute_tempo_coupling,
    condition_set_plan,
    estimated_set_duration_seconds,
    quantized_launch_samples,
    transition_keyframes,
    transition_overlap_beats,
    validated_anchor_bpm,
)
from ...infrastructure.app_version import resolve_app_version
from ...infrastructure.audio.automix import (
    AutoMixSession,
    AutoMixSnapshot,
    AutoMixTimeline,
)
from ...infrastructure.audio.features import FfmpegAudioAnalyzer
from ...infrastructure.audio.formats import AUDIO_EXTENSIONS
from ...infrastructure.audio.preview import AudioPreviewError, AudioPreviewPlayer
from ...infrastructure.audio.waveform import (
    WAVEFORM_COLUMNS,
    WAVEFORM_SCHEMA_VERSION,
    build_waveform_pyramid,
    build_waveform_window,
    waveform_to_payload,
)
from ...infrastructure.midi.controller import MidoMidiController
from ...infrastructure.midi.recorder import JsonlMidiRecorder
from ...infrastructure.midi.service import MidiService
from ...infrastructure.persistence import paths
from ...infrastructure.persistence.file_hash import file_sha256
from ...infrastructure.persistence.sqlite_meta import SqliteMetaRepository
from ...infrastructure.persistence.sqlite_plan import SqlitePlanRepository
from ...infrastructure.persistence.sqlite_store import SqliteTrackRepository
from ...infrastructure.persistence.sqlite_waveforms import SqliteWaveformRepository
from ...infrastructure.updater import UpdateBlockedError, UpdateManifest, check_update_allowed
from ...infrastructure.updater.client import check_for_update, download_update

_APP_VERSION: Final = resolve_app_version()
_ENV_MANIFEST_URL: Final = "DJ_AUTOMIX_MANIFEST_URL"
_DEFAULT_MANIFEST_URL: Final = (
    "https://github.com/Szebastian/trelewdeckProduction/releases/latest/download/manifest.json"
)

_CHANNELS: Final = ("A", "B")
_CANDIDATE_PREVIEW_CHANNEL: Final = "candidate-preview"
_WINDOW_SIZE: Final = (1280, 800)
_MIN_WINDOW_SIZE: Final = (760, 560)
_INITIAL_CANDIDATE_COUNT: Final = 4
_MORE_CANDIDATE_COUNT: Final = 2
_CANDIDATE_SCAN_LIMIT: Final = 25_000
_MAX_SET_DURATION_MINUTES: Final = 720
_AUDIO_FILE_FILTER: Final = (
    "Audio files (" + ";".join(f"*{extension}" for extension in sorted(AUDIO_EXTENSIONS)) + ")",
)
_WAV_FILE_FILTER: Final = ("WAV audio (*.wav)",)
_LOG_FILE_NAME: Final = "dj_automix.log"
_SILENT_MIX: Final = (0.0, 1.0, 1.0, 1.0)
_MAX_PHASE_CORRECTION: Final = 0.003
_PHASE_CORRECTION_GAIN: Final = 0.02
_PHASE_CORRECTION_THRESHOLD: Final = 0.01
_LOGGER = logging.getLogger(__name__)


class SegmentPayload(TypedDict):
    kind: str
    start_beat: int
    end_beat: int


class EnergyScorePayload(TypedDict):
    low: float
    transients: float
    high: float
    dynamics: float
    energy_score: float


class SyncTelemetryPayload(TypedDict):
    bpm_native: float
    bpm_effective: float
    ratio: float
    ratio_requested: float
    ratio_applied: float
    delta_bpm: float
    sync_status: str
    offset_ms: float
    sync_offset_samples: int
    drift_ms_at_64_bars: float


class MixWindowPayload(TypedDict):
    start_bar: float
    end_bar: float
    bars: float
    stop_reason: str


class SlotPayload(TypedDict):
    index: int
    path: str
    title: str
    bpm: float
    bpm_cached: float | None
    bpm_tag: float | None
    bpm_inter_kick: float | None
    bpm_raw: float | None
    key_raw: str | None
    bpm_source: str
    key_source: str
    bpm_confidence: float | None
    key_confidence: float | None
    manual_override: bool
    needs_review: bool
    camelot: str
    energy: float
    energy_score: EnergyScorePayload | None
    duration_beats: int
    entry_beat: int
    exit_beat: int
    approved: bool
    envelope: list[float]
    segments: list[SegmentPayload]
    break_anchors: list[int]
    mix_in_beat: float | None
    mix_out_start_beat: float | None
    mix_out_end_beat: float | None
    mix_in_bar: float | None
    mix_in_end_bar: float | None
    b_break_bar: float | None
    mix_out_start_bar: float | None
    mix_out_end_bar: float | None
    mix_in_window: MixWindowPayload | None
    mix_out_window: MixWindowPayload | None
    sync_offset_ms: float | None
    sync_offset_samples: int | None
    sync_telemetry: SyncTelemetryPayload | None
    capped_by_break: bool
    length_delta_bars: float
    break_stop_bar: float | None
    anchor_kind: str | None
    exit_kind: str | None
    degraded: NotRequired[bool]
    downbeat_sample: NotRequired[int | None]
    mix_in_sample: NotRequired[int | None]


class SetCandidatePayload(TypedDict):
    candidate_id: str
    slots: list[SlotPayload]
    duration_seconds: int
    average_energy: float
    key_progression: list[str]


class CandidateBatchPayload(TypedDict):
    search_id: str
    candidates: list[SetCandidatePayload]
    complete: bool
    scanned_count: int
    target_seconds: int
    anchor_key: str
    energy_profile: str
    requested_count: int


class CandidatePreviewPayload(TypedDict):
    search_id: str
    candidate_id: str
    playing: bool
    elapsed_seconds: float
    duration_seconds: float
    track_index: int
    track_title: str


class PlaybackPayload(TypedDict):
    playing: bool
    position_beats: float


class MixPayload(TypedDict):
    fader: float
    low: float
    mid: float
    high: float


class ChannelMixPayload(TypedDict):
    A: MixPayload
    B: MixPayload


class TransitionKeyframePayload(TypedDict):
    phase: str
    progress: float
    bar: float
    beat: float
    mix: ChannelMixPayload


class AutoMixPayload(TypedDict):
    playing: bool
    current_index: int | None
    channel_a_index: int | None
    channel_b_index: int | None
    transitioning: bool
    phase: float
    mix: ChannelMixPayload


class RecordingPayload(TypedDict):
    recording: bool
    output_path: str | None
    sidecar_path: str | None
    duration_seconds: float
    bytes_written: int
    frames_written: int


class MidiStatePayload(TypedDict):
    active: bool
    device: str | None
    output_path: str | None


class RealtimeState(TypedDict):
    playback: dict[str, PlaybackPayload]
    candidate_preview: CandidatePreviewPayload | None
    plan_revision: int
    master_levels: list[float]
    latency_ms: float
    messages: list[str]
    automix: AutoMixPayload
    recording: RecordingPayload
    midi: MidiStatePayload


class LogsPayload(TypedDict):
    path: str
    content: str


class SetSummaryPayload(TypedDict):
    track_count: int
    estimated_duration_seconds: float
    average_energy: float
    bpm_min: float | None
    bpm_max: float | None
    overlap_bars: list[int]


class WebState(TypedDict):
    slots: list[SlotPayload]
    plan_revision: int
    anchor_keys: list[str]
    selected_index: int | None
    selected_pair: list[SlotPayload | None]
    pending_count: int
    approved_count: int
    gate_ready: bool
    set_name: str
    summary: SetSummaryPayload
    transition_keyframes: list[TransitionKeyframePayload]
    playback: dict[str, PlaybackPayload]
    master_levels: list[float]
    messages: list[str]
    automix: AutoMixPayload
    recording: RecordingPayload
    midi: MidiStatePayload


class _FileDialogWindow(Protocol):
    def create_file_dialog(
        self,
        dialog_type: int = ...,
        directory: str = ...,
        allow_multiple: bool = ...,
        save_filename: str = ...,
        file_types: Sequence[str] = ...,
    ) -> Sequence[str] | None: ...

    def destroy(self) -> None: ...


class PendingUpload(TypedDict):
    path: Path
    expected_size: int
    written_size: int
    name: str


@dataclass(slots=True)
class _CandidatePlayback:
    search_id: str
    candidate_id: str
    plan: SetPlan
    elapsed_seconds: float = 0.0
    track_index: int = 0
    track_offset_seconds: float = 0.0
    started_at: float | None = None
    playing: bool = False


class WebViewApi:
    """API local expuesta a la vista web; toda operación sigue siendo Python."""

    def __init__(self, cfg: MixerConfig) -> None:
        self._lock = RLock()
        self._cfg = cfg
        self._plans = SqlitePlanRepository()
        self._tracks = SqliteTrackRepository()
        self._meta = SqliteMetaRepository()
        self._renamer = RenameSet(self._meta)
        self._set_name: str = self._renamer.current()
        self._organizer = OrganizeTracks(
            FfmpegAudioAnalyzer(
                target_min_bpm=cfg.target_min_bpm,
                target_max_bpm=cfg.target_max_bpm,
                review_min_bpm=cfg.review_min_bpm,
                review_max_bpm=cfg.review_max_bpm,
            ),
            self._tracks,
            self._plans,
            cfg,
        )
        self._approver = ApproveSlot(self._plans)
        self._remove_track = RemoveTrack(self._tracks, self._plans)
        self._reorder = ReorderPlan(self._plans, cfg)
        self._clear_track_list = ClearTrackList(self._tracks, self._plans)
        self._player = AudioPreviewPlayer(cfg)
        self._waveforms = SqliteWaveformRepository()
        self._midi_controller = MidoMidiController()
        self._midi_recorder = JsonlMidiRecorder()
        self._midi_session = RecordMidiSession(
            self._midi_controller, self._midi_recorder, cfg
        )
        self._live_mix: dict[str, list[float]] = {
            "A": [1.0, 0.5, 0.5, 0.5],
            "B": [0.0, 0.5, 0.5, 0.5],
        }
        self._midi_service = MidiService(
            profiles_dir=paths.midi_profiles_dir(),
            sessions_dir=paths.midi_sessions_dir(),
            cfg=cfg,
            controller=self._midi_controller,
            on_param=self._handle_midi_param,
            on_marker=self._handle_midi_marker,
            clock_provider=self._midi_clock_snapshot,
        )
        self._pending_update: UpdateManifest | None = None
        self._last_update_error: str = ""
        self._pcm_cache: dict[str, tuple[npt.NDArray[np.float32], int]] = {}
        self._window: _FileDialogWindow | None = None
        # Revisi�n monot�nica del set: incrementa cada vez que el plan cambia,
        # para que la UI descarte respuestas viejas que lleguen fuera de orden.
        self._plan_value: SetPlan | None = None
        self._plan_revision = 0
        self._plan = self._plans.load()
        if self._plan is not None and self._conditioning_is_stale(self._plan):
            self._plan = condition_set_plan(self._plan, cfg)

        self._selected_index = 0 if self._plan is not None else None
        self._starts: dict[str, tuple[PlanSlot, float]] = {}
        self._playheads: dict[str, float] = {
            "A": float(self._plan.slots[0].entry_beat) if self._plan is not None else 0.0,
            "B": (
                float(self._plan.slots[1].entry_beat)
                if self._plan is not None and len(self._plan.slots) > 1
                else 0.0
            ),
        }
        self._messages: list[str] = []
        self._upload_directory: TemporaryDirectory[str] | None = None
        self._uploads: dict[str, PendingUpload] = {}
        self._candidate_search_id: str | None = None
        self._candidate_search: BuildSetCandidates | None = None
        self._candidate_plans: dict[str, SetPlan] = {}
        self._candidate_preview: _CandidatePlayback | None = None
        self._automix: AutoMixSession | None = None
        self._automix_snapshot: AutoMixSnapshot | None = None
        self._last_sync_audit_ts: float = 0.0
        self._last_launch: dict[str, Any] | None = None

    def set_window(self, window: _FileDialogWindow) -> None:
        self._window = window

    @property
    def _plan(self) -> SetPlan | None:
        # tolerante a fixtures que construyen la API con __new__ (sin __init__)
        value: SetPlan | None = getattr(self, "_plan_value", None)
        return value

    @_plan.setter
    def _plan(self, value: SetPlan | None) -> None:
        self._plan_value = value
        self._plan_revision = getattr(self, "_plan_revision", 0) + 1

    def get_state(self) -> WebState:
        with self._lock:
            playback = self._refresh_playback()
            plan = self._plan
            slots: list[SlotPayload] = []
            if plan is not None:
                for slot in plan.slots:
                    try:
                        slots.append(self._serialize_slot_payload(slot, slot.track))
                    except Exception as exc:
                        _LOGGER.exception(
                            "No se pudo serializar slot index=%s path=%s para la UI",
                            getattr(slot, "index", None),
                            getattr(getattr(slot, "track", None), "path", None),
                        )
                        track_obj = getattr(slot, "track", None)
                        track_name = getattr(track_obj, "path", "desconocida")
                        self._messages.append(
                            "No se pudo mostrar una pista en Mezcla/Preparar "
                            f"({track_name}): {exc}"
                        )
                        slots.append(self._serialize_slot_fallback(slot, slot.track))
            selected, next_slot = self._selected_pair_slots(plan)
            pending_count = 0 if plan is None else len(plan.pending_indices)
            total = len(slots)
            messages, self._messages = self._messages, []

            def _safe(slot: PlanSlot | None) -> SlotPayload | None:
                if slot is None:
                    return None
                try:
                    return self._serialize_slot_payload(slot, slot.track)
                except Exception:
                    _LOGGER.exception(
                        "No se pudo serializar selected_pair index=%s path=%s",
                        getattr(slot, "index", None),
                        getattr(getattr(slot, "track", None), "path", None),
                    )
                    return self._serialize_slot_fallback(slot, slot.track)

            return {
                "slots": slots,
                "anchor_keys": sorted(
                    {str(track.camelot) for track in self._tracks.all()}
                ),
                "selected_index": self._selected_index,
                "selected_pair": [_safe(selected), _safe(next_slot)],
                "plan_revision": getattr(self, "_plan_revision", 0),
                "pending_count": pending_count,
                "approved_count": total - pending_count,
                "gate_ready": plan is not None and plan.all_approved and total >= 2,
                "set_name": getattr(self, "_set_name", DEFAULT_SET_NAME),
                "summary": self._summary_payload(plan),
                "transition_keyframes": self._transition_keyframes_payload(),
                "playback": playback,
                "master_levels": list(self._player.master_levels),
                "messages": messages,
                "automix": self._automix_payload(),
                "recording": self._recording_payload(),
                "midi": self._midi_payload(),
            }

    def get_playback_state(self) -> RealtimeState:
        with self._lock:
            playback = self._refresh_playback()
            candidate_preview = self._refresh_candidate_preview()
            messages, self._messages = self._messages, []
            return {
                "playback": playback,
                "candidate_preview": candidate_preview,
                "plan_revision": getattr(self, "_plan_revision", 0),
                "master_levels": list(self._player.master_levels),
                "latency_ms": float(getattr(self._player, "output_latency_ms", 0.0)),
                "messages": messages,
                "automix": self._automix_payload(),
                "recording": self._recording_payload(),
                "midi": self._midi_payload(),
            }

    def get_logs(self) -> LogsPayload:
        log_path = _log_file_path()
        if not log_path.is_file():
            return {"path": str(log_path), "content": "Todavía no hay errores registrados."}
        try:
            content = log_path.read_text(encoding="utf-8")
        except OSError as exc:
            raise DomainError(f"No se pudo leer el registro: {log_path}") from exc
        return {"path": str(log_path), "content": content}

    def import_audio(self) -> WebState:
        try:
            window = self._window
            if window is None:
                raise RuntimeError("La ventana de importación todavía no está disponible.")
            selected = window.create_file_dialog(
                webview.FileDialog.OPEN,
                allow_multiple=True,
                file_types=_AUDIO_FILE_FILTER,
            )
            if not selected:
                return self.get_state()
            return self.organize_paths(list(selected))
        except (DomainError, OSError, RuntimeError, sqlite3.Error, webview.WebViewException) as exc:
            log_path = _log_import_error()
            raise DomainError(
                f"No se pudo importar audio: {exc}. Detalle guardado en {log_path}"
            ) from exc

    def organize_paths(self, paths: list[str]) -> WebState:
        audio_paths = self._collect_audio_paths(paths)
        with self._lock:
            plan = self._organizer.append(audio_paths)

            # Precarga de PCM en segundo plano para evitar "lags" al ver waveforms
            def preload() -> None:
                for p in audio_paths:
                    with contextlib.suppress(Exception):
                        self._get_mono_pcm(p)

            threading.Thread(target=preload, daemon=True, name="PCM-Preloader").start()

            self._reset_candidate_search()
            self._replace_plan(plan)
            return self.get_state()

    def search_set_candidates(
        self, target_minutes: int, anchor_key: str, energy_profile: str
    ) -> CandidateBatchPayload:
        with self._lock:
            if (
                not isinstance(target_minutes, int)
                or isinstance(target_minutes, bool)
                or not 1 <= target_minutes <= _MAX_SET_DURATION_MINUTES
            ):
                raise DomainError(
                    f"la duración debe estar entre 1 y {_MAX_SET_DURATION_MINUTES} minutos"
                )
            profile = _energy_profile(energy_profile)
            if not isinstance(anchor_key, str):
                raise DomainError("el tono de referencia debe ser una clave Camelot")
            anchor = CamelotKey.parse(anchor_key)
            tracks = self._tracks.all()
            if len(tracks) < 2:
                raise DomainError("importa al menos dos pistas para preparar combinaciones")
            self._stop_candidate_preview()
            self._candidate_search_id = uuid4().hex
            self._candidate_search = BuildSetCandidates(
                tracks,
                self._cfg,
                target_minutes * 60,
                anchor,
                profile,
            )
            self._candidate_plans.clear()
            return self._candidate_page(_INITIAL_CANDIDATE_COUNT)

    def more_set_candidates(self, search_id: str) -> CandidateBatchPayload:
        with self._lock:
            if (
                not isinstance(search_id, str)
                or search_id != self._candidate_search_id
                or self._candidate_search is None
            ):
                raise DomainError("la búsqueda de combinaciones ya no está disponible")
            return self._candidate_page(_MORE_CANDIDATE_COUNT)

    def select_set_candidate(self, search_id: str, candidate_id: str) -> WebState:
        with self._lock:
            if (
                not isinstance(search_id, str)
                or not isinstance(candidate_id, str)
                or search_id != self._candidate_search_id
            ):
                raise DomainError("la propuesta ya no está disponible")
            plan = self._candidate_plans.get(candidate_id)
            if plan is None:
                raise DomainError("la combinación seleccionada ya no está disponible")
            self._stop_candidate_preview()
            self._plans.save(plan)
            self._replace_plan(plan)
            return self.get_state()

    def toggle_candidate_preview(
        self, search_id: str, candidate_id: str
    ) -> CandidatePreviewPayload:
        with self._lock:
            self._stop_automix()
            plan = self._require_candidate_plan(search_id, candidate_id)
            preview = self._candidate_preview
            same_candidate = (
                preview is not None
                and preview.search_id == search_id
                and preview.candidate_id == candidate_id
            )
            if same_candidate and preview is not None and preview.playing:
                self._refresh_candidate_preview()
                if preview.playing:
                    preview.elapsed_seconds = self._candidate_elapsed(preview)
                    self._player.stop(_CANDIDATE_PREVIEW_CHANNEL)
                    preview.started_at = None
                    preview.playing = False
                    return self._serialize_candidate_preview(preview)

            if not same_candidate:
                self._stop_candidate_preview()
                self._player.stop_all()
                self._starts.clear()
                preview = _CandidatePlayback(search_id, candidate_id, plan)
                self._candidate_preview = preview
            if preview is None:
                raise DomainError("no se pudo iniciar la preescucha de la propuesta")

            if preview.elapsed_seconds >= self._candidate_duration(preview.plan):
                preview.elapsed_seconds = 0.0
            self._player.stop_all()
            self._starts.clear()
            self._start_candidate_track(preview, preview.elapsed_seconds)
            return self._serialize_candidate_preview(preview)

    def seek_candidate_preview(
        self, search_id: str, candidate_id: str, elapsed_seconds: float
    ) -> CandidatePreviewPayload:
        with self._lock:
            self._stop_automix()
            plan = self._require_candidate_plan(search_id, candidate_id)
            if (
                not isinstance(elapsed_seconds, (int, float))
                or isinstance(elapsed_seconds, bool)
                or not isfinite(elapsed_seconds)
            ):
                raise DomainError("la posición de preescucha debe ser un número válido")
            duration = self._candidate_duration(plan)
            if not 0.0 <= elapsed_seconds <= duration:
                raise DomainError(
                    f"la posición de preescucha debe estar entre 0 y {duration:.1f} segundos"
                )

            preview = self._candidate_preview
            same_candidate = (
                preview is not None
                and preview.search_id == search_id
                and preview.candidate_id == candidate_id
            )
            was_playing = same_candidate and preview is not None and preview.playing
            if was_playing and preview is not None:
                self._refresh_candidate_preview()
                was_playing = preview.playing
            if not same_candidate:
                self._stop_candidate_preview()
                self._player.stop_all()
                self._starts.clear()
                preview = _CandidatePlayback(search_id, candidate_id, plan)
                self._candidate_preview = preview
            if preview is None:
                raise DomainError("no se pudo posicionar la preescucha de la propuesta")

            self._player.stop(_CANDIDATE_PREVIEW_CHANNEL)
            preview.elapsed_seconds = float(elapsed_seconds)
            preview.started_at = None
            preview.playing = False
            preview.track_index, preview.track_offset_seconds = (
                self._candidate_track_position(preview.plan, preview.elapsed_seconds)
            )
            if was_playing and preview.elapsed_seconds < duration:
                self._start_candidate_track(preview, preview.elapsed_seconds)
            return self._serialize_candidate_preview(preview)

    def approve_all(self) -> WebState:
        with self._lock:
            plan = self._approver.approve_all()
            self._plan = plan
            return self.get_state()

    def approve_slot(self, index: int) -> WebState:
        with self._lock:
            self._plan = self._approver.approve(index)
            return self.get_state()

    def rename_set(self, name: str) -> WebState:
        """Renombra el set actual y devuelve el estado actualizado."""
        with self._lock:
            self._set_name = self._renamer.execute(name)
            return self.get_state()

    def preview_slot(self, index: int) -> WebState:
        with self._lock:
            self._stop_automix()
            plan = self._require_plan()
            if not isinstance(index, int) or isinstance(index, bool):
                raise DomainError("la posición seleccionada debe ser un entero")
            plan.slot(index)
            if self._selected_index == index and self._player.is_playing("A"):
                self._playheads["A"] = self._current_position("A")
                self._player.stop("A")
                self._starts.pop("A", None)
                return self.get_state()
            self.select_slot(index)
            return self.toggle_playback("A")

    def remove_slot(self, index: int) -> WebState:
        with self._lock:
            plan = self._require_plan()
            if not isinstance(index, int) or isinstance(index, bool):
                raise DomainError("la posición a quitar debe ser un entero")
            plan.slot(index)
            selected = self._selected_index
            self._stop_automix()
            self._player.stop_all()
            self._starts.clear()
            self._plan = self._remove_track.execute(index)
            self._reset_candidate_search()
            if self._plan is None:
                self._selected_index = None
                self._playheads = {"A": 0.0, "B": 0.0}
                return self.get_state()
            if selected is None:
                selected = 0
            elif selected > index:
                selected -= 1
            self._selected_index = min(selected, len(self._plan.slots) - 1)
            self._playheads = {
                "A": float(self._plan.slots[self._selected_index].entry_beat),
                "B": (
                    float(self._plan.slots[self._selected_index + 1].entry_beat)
                    if self._selected_index + 1 < len(self._plan.slots)
                    else 0.0
                ),
            }
            return self.get_state()

    def move_slot(self, source: int, target: int) -> WebState:
        """Reordena el plan moviendo una posicion y conserva la seleccion."""
        with self._lock:
            plan = self._require_plan()
            for label, value in (("origen", source), ("destino", target)):
                if not isinstance(value, int) or isinstance(value, bool):
                    raise DomainError(f"la posición de {label} debe ser un entero")
                if not 0 <= value < len(plan.slots):
                    raise DomainError(f"posición de {label} fuera del plan: {value + 1}")
            self._stop_automix()
            self._player.stop_all()
            self._starts.clear()
            self._plan = self._reorder.move(source, target)
            self._reset_candidate_search()
            self._selected_index = target
            self._playheads = {
                "A": float(self._plan.slots[target].entry_beat),
                "B": (
                    float(self._plan.slots[target + 1].entry_beat)
                    if target + 1 < len(self._plan.slots)
                    else 0.0
                ),
            }
            return self.get_state()

    def clear_track_list(self) -> WebState:
        with self._lock:
            self._stop_automix()
            self._player.stop_all()
            self._starts.clear()
            self._clear_track_list.execute()
            self._reset_candidate_search()
            self._plan = None
            self._selected_index = None
            self._playheads = {"A": 0.0, "B": 0.0}
            return self.get_state()

    def _candidate_page(self, requested_count: int) -> CandidateBatchPayload:
        search = self._candidate_search
        search_id = self._candidate_search_id
        if search is None or search_id is None:
            raise DomainError("primero genera una búsqueda de combinaciones")
        batch = search.next_batch(requested_count, _CANDIDATE_SCAN_LIMIT)
        candidates: list[SetCandidatePayload] = []
        for plan in batch.plans:
            candidate_id = str(len(self._candidate_plans))
            self._candidate_plans[candidate_id] = plan
            slots = [self._serialize_slot(slot) for slot in plan.slots]
            duration_seconds = search.target_seconds
            average_energy = sum(slot.track.energy for slot in plan.slots) / len(plan.slots)
            candidates.append(
                {
                    "candidate_id": candidate_id,
                    "slots": slots,
                    "duration_seconds": duration_seconds,
                    "average_energy": average_energy,
                    "key_progression": [
                        str(slot.track.camelot) for slot in plan.slots
                    ],
                }
            )
        return {
            "search_id": search_id,
            "candidates": candidates,
            "complete": batch.complete,
            "scanned_count": batch.scanned_count,
            "target_seconds": search.target_seconds,
            "anchor_key": str(search.anchor),
            "energy_profile": search.profile,
            "requested_count": requested_count,
        }

    def _reset_candidate_search(self) -> None:
        self._stop_candidate_preview()
        self._candidate_search_id = None
        self._candidate_search = None
        self._candidate_plans.clear()

    def _require_candidate_plan(self, search_id: str, candidate_id: str) -> SetPlan:
        if (
            not isinstance(search_id, str)
            or not isinstance(candidate_id, str)
            or search_id != self._candidate_search_id
        ):
            raise DomainError("la propuesta ya no está disponible")
        plan = self._candidate_plans.get(candidate_id)
        if plan is None:
            raise DomainError("la combinación seleccionada ya no está disponible")
        return plan

    @staticmethod
    def _candidate_duration(plan: SetPlan) -> float:
        return sum(
            slot.track.duration_beats * 60.0 / slot.track.bpm for slot in plan.slots
        )

    @staticmethod
    def _candidate_track_position(plan: SetPlan, elapsed_seconds: float) -> tuple[int, float]:
        elapsed = max(0.0, elapsed_seconds)
        for index, slot in enumerate(plan.slots):
            duration = slot.track.duration_beats * 60.0 / slot.track.bpm
            if elapsed < duration or index == len(plan.slots) - 1:
                return index, min(duration, max(0.0, elapsed))
            elapsed -= duration
        last = plan.slots[-1]
        return len(plan.slots) - 1, last.track.duration_beats * 60.0 / last.track.bpm

    def _start_candidate_track(
        self, preview: _CandidatePlayback, elapsed_seconds: float
    ) -> None:
        index, offset = self._candidate_track_position(preview.plan, elapsed_seconds)
        slot = preview.plan.slots[index]
        self._player.play(_CANDIDATE_PREVIEW_CHANNEL, slot.track.path, offset)
        preview.elapsed_seconds = elapsed_seconds
        preview.track_index = index
        preview.track_offset_seconds = offset
        preview.started_at = time.monotonic()
        preview.playing = True

    def _candidate_elapsed(self, preview: _CandidatePlayback) -> float:
        elapsed = preview.elapsed_seconds
        if preview.playing and preview.started_at is not None:
            elapsed += max(0.0, time.monotonic() - preview.started_at)
        return min(self._candidate_duration(preview.plan), elapsed)

    def _serialize_candidate_preview(
        self, preview: _CandidatePlayback
    ) -> CandidatePreviewPayload:
        return {
            "search_id": preview.search_id,
            "candidate_id": preview.candidate_id,
            "playing": preview.playing,
            "elapsed_seconds": self._candidate_elapsed(preview),
            "duration_seconds": self._candidate_duration(preview.plan),
            "track_index": preview.track_index,
            "track_title": preview.plan.slots[preview.track_index].track.path.name,
        }

    def _refresh_candidate_preview(self) -> CandidatePreviewPayload | None:
        preview = self._candidate_preview
        if preview is None:
            return None
        if not preview.playing:
            return self._serialize_candidate_preview(preview)

        elapsed = self._candidate_elapsed(preview)
        total_duration = self._candidate_duration(preview.plan)
        if elapsed >= total_duration:
            self._player.stop(_CANDIDATE_PREVIEW_CHANNEL)
            preview.elapsed_seconds = total_duration
            preview.started_at = None
            preview.playing = False
            return self._serialize_candidate_preview(preview)

        error = self._player.poll(_CANDIDATE_PREVIEW_CHANNEL)
        if error is not None:
            self._messages.append(error)
        track_index, _ = self._candidate_track_position(preview.plan, elapsed)
        if track_index != preview.track_index:
            self._start_candidate_track(preview, elapsed)
        elif not self._player.is_playing(_CANDIDATE_PREVIEW_CHANNEL):
            track_end = sum(
                slot.track.duration_beats * 60.0 / slot.track.bpm
                for slot in preview.plan.slots[: preview.track_index + 1]
            )
            next_elapsed = max(elapsed, track_end)
            if next_elapsed >= total_duration:
                preview.elapsed_seconds = total_duration
                preview.started_at = None
                preview.playing = False
            else:
                self._start_candidate_track(preview, next_elapsed)
        return self._serialize_candidate_preview(preview)

    def _stop_candidate_preview(self) -> None:
        preview = self._candidate_preview
        if preview is not None and preview.playing:
            preview.elapsed_seconds = self._candidate_elapsed(preview)
        self._player.stop(_CANDIDATE_PREVIEW_CHANNEL)
        self._candidate_preview = None

    def select_slot(self, index: int) -> WebState:
        with self._lock:
            plan = self._require_plan()
            if not isinstance(index, int) or isinstance(index, bool):
                raise DomainError("la posición seleccionada debe ser un entero")
            if not 0 <= index < len(plan.slots):
                raise DomainError(f"posición fuera del plan: {index + 1}")
            self._stop_candidate_preview()
            self._stop_automix()
            self._player.stop_all()
            self._starts.clear()
            self._selected_index = index
            self._reset_playheads()
            return self.get_state()

    def reanalyze_active_track(self, channel: str) -> WebState:
        """Forzar re-an�lisis del track activo, ignorando BPM cacheado."""
        self._validate_channel(channel)
        with self._lock:
            slot = self._selected_slot(channel)
            if slot is None:
                raise DomainError(f"no hay pista activa en el canal {channel}")
            selected_index = self._selected_index
            plan = self._organizer.reanalyze(slot.track.path)
            self._replace_plan(plan)
            self._selected_index = selected_index
            self._reset_playheads()
            refreshed = self._selected_slot(channel)
            if refreshed is not None:
                t = refreshed.track
                self._messages.append(
                    "Re-an�lisis forzado completado: "
                    f"{t.path.name} | base={t.bpm:.2f} kick={t.bpm_inter_kick} "
                    f"tag={t.bpm_tag} cache={t.bpm_cached}"
                )
            return self.get_state()


    def update_track_metadata(
        self, index: int, bpm: float | None = None, key: str | None = None
    ) -> WebState:
        """Guarda un override manual de BPM y/o tono para una pista del set."""
        with self._lock:
            plan = self._require_plan()
            if not isinstance(index, int) or isinstance(index, bool):
                raise DomainError("la posición seleccionada debe ser un entero")
            if not 0 <= index < len(plan.slots):
                raise DomainError(f"posición fuera del plan: {index + 1}")
            if bpm is None and key is None:
                raise DomainError("indicá un BPM o un tono para editar")
            validated_bpm: float | None = None
            if bpm is not None:
                if (
                    not isinstance(bpm, (int, float))
                    or isinstance(bpm, bool)
                    or not isfinite(float(bpm))
                ):
                    raise DomainError("el BPM debe ser un número válido")
                validated_bpm = float(bpm)
                if not MIN_BPM <= validated_bpm <= MAX_BPM:
                    raise DomainError(
                        f"el BPM debe estar entre {MIN_BPM:.0f} y {MAX_BPM:.0f}"
                    )
            validated_key: CamelotKey | None = None
            if key is not None:
                if not isinstance(key, str) or not key.strip():
                    raise DomainError("el tono debe ser una clave Camelot (ej. 8A)")
                try:
                    validated_key = CamelotKey.parse(key.strip().upper())
                except DomainError as exc:
                    raise DomainError(
                        f"tono Camelot inválido: {key}. Usá formato 8A o 8B"
                    ) from exc
            slot = plan.slots[index]
            updated_track = _apply_manual_track_metadata(
                slot.track,
                bpm=validated_bpm,
                key=validated_key,
            )
            self._stop_automix()
            slots = tuple(
                _rescale_slot_cues(item, updated_track)
                if item.index == index
                else item
                for item in plan.slots
            )
            conditioned = condition_set_plan(SetPlan(slots), self._cfg)
            self._tracks.save_many((updated_track,))
            self._plans.save(conditioned)
            self._plan = conditioned
            self._reset_candidate_search()
            self._messages.append(
                f"Override manual guardado: {updated_track.path.name} · "
                f"BPM {updated_track.bpm:.1f} · {updated_track.camelot}"
            )
            return self.get_state()

    def _get_mono_pcm(self, path: Path) -> tuple[npt.NDArray[np.float32], int]:
        key = str(path)
        with self._lock:
            cached = self._pcm_cache.get(key)
            if cached is not None:
                return cached

        # Decodificar el audio completo una sola vez
        analyzer = FfmpegAudioAnalyzer()
        mono = np.asarray(analyzer._decode_mono(path), dtype=np.float32)  # noqa: SLF001
        sr = int(analyzer._sr)  # noqa: SLF001

        with self._lock:
            # Caché de PCM para evitar re-decodificar pistas activas/recientes
            # Aumentamos el límite a 4 pistas (A, B y próximas 2)
            if len(self._pcm_cache) >= 4:
                # Expulsar el más antiguo (FIFO simple por el dict ordenado de Python 3.7+)
                self._pcm_cache.pop(next(iter(self._pcm_cache)))
            self._pcm_cache[key] = (mono, sr)

        return mono, sr

    def get_waveform(self, channel: str) -> dict[str, object] | None:
        """Devuelve piramide min/max por bandas para el slot activo (cacheada por sha256+schema)."""
        self._validate_channel(channel)
        with self._lock:
            slot = self._selected_slot(channel)
            if slot is None:
                return None
            path = slot.track.path
            if not path.is_file():
                return None
            sha = file_sha256(path)
            cached = self._waveforms.get(path, sha, WAVEFORM_SCHEMA_VERSION)
            if cached is not None:
                return cached
        mono, sr = self._get_mono_pcm(path)
        pyramid = build_waveform_pyramid(mono.astype(np.float64), sr, columns=WAVEFORM_COLUMNS)
        payload = waveform_to_payload(pyramid)
        payload["sha256"] = sha
        payload["path"] = str(path)
        with self._lock:
            self._waveforms.save(path, sha, WAVEFORM_SCHEMA_VERSION, payload)
        return payload

    def get_waveform_window(
        self,
        channel: str,
        start_beat: float,
        end_beat: float,
        columns: int = 1200,
    ) -> dict[str, object] | None:
        """Devuelve una ventana HD rapida (sin retener el lock durante decode/calculo)."""
        self._validate_channel(channel)
        with self._lock:
            slot = self._selected_slot(channel)
            if slot is None:
                return None
            path = slot.track.path
            if not path.is_file():
                return None
            bpm = float(slot.track.bpm)
            if bpm <= 0:
                return None
        sec_per_beat = 60.0 / bpm
        start_sec = float(start_beat) * sec_per_beat
        end_sec = float(end_beat) * sec_per_beat
        mono, sr = self._get_mono_pcm(path)
        payload = build_waveform_window(
            mono,
            sr,
            start_sec,
            end_sec,
            columns=int(columns),
        )
        payload["start_beat"] = float(start_beat)
        payload["end_beat"] = float(end_beat)
        payload["path"] = str(path)
        return payload

    def _log_sync_bpm_discrepancy(self, master: TrackAnalysis, follower: TrackAnalysis) -> None:
        # Debounce/coalesce: UI/playback refresh can trigger this repeatedly.
        now = time.monotonic()
        last = getattr(self, "_last_sync_audit_ts", 0.0)
        if (now - last) < 2.0:
            # Still surface critical cache/inter-kick mismatch as message once per window.
            self._warn_bpm_cache_mismatch(master, follower, emit_log=False)
            return
        self._last_sync_audit_ts = now
        for label, track in (("MASTER/A", master), ("SYNC/B", follower)):
            inter = track.bpm_inter_kick
            tag = track.bpm_tag
            cached = track.bpm_cached
            disagree = inter is not None and abs(inter - track.bpm) > 5.0
            tag_disagree = tag is not None and abs(tag - track.bpm) > 5.0
            cache_disagree = (
                cached is not None and inter is not None and abs(cached - inter) > 8.0
            )
            _LOGGER.info(
                "BPM_SYNC_AUDIT role=%s path=%s base=%.2f inter_kick=%s tag=%s cached=%s "
                "disagree=%s tag_disagree=%s cache_disagree=%s",
                label,
                track.path,
                track.bpm,
                f"{inter:.2f}" if inter is not None else None,
                f"{tag:.2f}" if tag is not None else None,
                f"{cached:.2f}" if cached is not None else None,
                disagree,
                tag_disagree,
                cache_disagree,
            )
            if disagree or tag_disagree:
                self._messages.append(
                    f"Aviso BPM {label}: base {track.bpm:.2f} difiere de "
                    f"inter-kick/tag ({inter}/{tag}). Usa Reanalizar."
                )
        self._warn_bpm_cache_mismatch(master, follower, emit_log=True)

    def _warn_bpm_cache_mismatch(
        self, master: TrackAnalysis, follower: TrackAnalysis, *, emit_log: bool
    ) -> None:
        for label, track in (("MASTER/A", master), ("SYNC/B", follower)):
            inter = track.bpm_inter_kick
            cached = track.bpm_cached
            if cached is None or inter is None:
                continue
            delta = abs(cached - inter)
            if delta <= 8.0:
                continue
            msg = (
                f"BPM en conflicto {label} ({track.path.name}): cache={cached:.2f} vs "
                f"inter-kick={inter:.2f} (Δ{delta:.2f}). Reanálisis forzado recomendado; "
                "no confíes en SYNC hasta confirmar BPM real."
            )
            if msg not in self._messages:
                self._messages.append(msg)
            if emit_log:
                _LOGGER.warning("%s path=%s", msg, track.path)

    def _quantized_start_for_b(
        self, slot_a: PlanSlot, slot_b: PlanSlot
    ) -> dict[str, int | float] | None:
        """Alinea el ancla/kick de B al proximo compas de A con latencia compensada."""
        pos_fn = getattr(self._player, "position_samples", None)
        a_samples: int | None = None
        if callable(pos_fn):
            raw = pos_fn("A")
            if isinstance(raw, (int, float)):
                a_samples = max(0, int(raw))
        if a_samples is None:
            seconds_fn = getattr(self._player, "position_seconds", None)
            if callable(seconds_fn):
                sec = seconds_fn("A")
                if isinstance(sec, (int, float)):
                    a_samples = max(0, int(round(float(sec) * AUDIO_SAMPLE_RATE)))
        if a_samples is None:
            a_samples = max(
                0,
                int(
                    round(
                        self._current_position("A")
                        * 60.0
                        / slot_a.track.bpm
                        * AUDIO_SAMPLE_RATE
                    )
                ),
            )
        latency_ms = getattr(self._player, "output_latency_ms", 0.0)
        latency_samples = int(
            round(max(0.0, float(latency_ms or 0.0)) / 1000.0 * AUDIO_SAMPLE_RATE)
        )
        a_bpm = validated_anchor_bpm(slot_a.track.bpm, slot_a.track.bpm_inter_kick)
        b_bpm = validated_anchor_bpm(slot_b.track.bpm, slot_b.track.bpm_inter_kick)
        cond = slot_b.conditioning
        anchor_beat = float(cond.anchor_beat) if cond is not None else float(slot_b.entry_beat)
        return quantized_launch_samples(
            deck_a_position_samples=a_samples,
            deck_a_bpm=a_bpm,
            deck_b_anchor_beat=anchor_beat,
            deck_b_bpm=b_bpm,
            sample_rate=AUDIO_SAMPLE_RATE,
            bar_beats=max(1, int(self._cfg.bar_beats)),
            latency_samples=latency_samples,
            deck_b_duration_samples=anchor_sample_for_beat(
                float(slot_b.track.duration_beats), b_bpm, AUDIO_SAMPLE_RATE
            ),
        )

    def _record_launch_telemetry(
        self,
        quantized: dict[str, int | float],
        slot_a: PlanSlot,
        slot_b: PlanSlot,
        tempo_ratio: float,
    ) -> None:
        """Registra el arranque cuantizado y su deriva posterior en el sidecar JSONL."""
        event = {
            "event": "quantized_launch",
            "launch_bar": int(quantized["launch_bar"]),
            "deck_a_sample": int(quantized["deck_a_sample"]),
            "deck_a_target_sample": int(quantized["deck_a_target_sample"]),
            "deck_b_anchor_sample": int(quantized["deck_b_anchor_sample"]),
            "deck_b_start_sample": int(quantized["deck_b_start_sample"]),
            "initial_offset_ms": float(quantized["initial_offset_ms"]),
            "post_launch_drift_ms": 0.0,
            "latency_samples": int(quantized["latency_samples"]),
            "tempo_ratio": round(float(tempo_ratio), 6),
            "deck_a_path": str(slot_a.track.path),
            "deck_b_path": str(slot_b.track.path),
        }
        self._last_launch = {**event, "started_at": time.monotonic(), "drift_sent": False}
        recorder = getattr(self._player, "recorder", None)
        if recorder is not None and getattr(recorder, "is_recording", False):
            recorder.record_event(event)

    def _update_launch_drift(self) -> None:
        """Mide una vez la deriva A/B tras el arranque y la escribe al sidecar."""
        launch = getattr(self, "_last_launch", None)
        if launch is None or launch.get("drift_sent"):
            return
        if time.monotonic() - float(launch["started_at"]) < 0.5:
            return
        if not (self._player.is_playing("A") and self._player.is_playing("B")):
            return
        pos_fn = getattr(self._player, "position_samples", None)
        if not callable(pos_fn):
            return
        a_samples = pos_fn("A")
        b_samples = pos_fn("B")
        if a_samples is None or b_samples is None:
            return
        ratio = max(1e-6, float(launch["tempo_ratio"]))
        expected_a = float(launch["deck_a_target_sample"]) + (
            int(b_samples) - int(launch["deck_b_start_sample"])
        ) / ratio
        drift_ms = round((int(a_samples) - expected_a) / AUDIO_SAMPLE_RATE * 1000.0, 3)
        launch["drift_sent"] = True
        launch["post_launch_drift_ms"] = drift_ms
        recorder = getattr(self._player, "recorder", None)
        if recorder is not None and getattr(recorder, "is_recording", False):
            recorder.record_event(
                {
                    "event": "launch_drift",
                    "launch_bar": launch["launch_bar"],
                    "deck_a_sample": int(a_samples),
                    "deck_b_start_sample": launch["deck_b_start_sample"],
                    "initial_offset_ms": launch["initial_offset_ms"],
                    "post_launch_drift_ms": drift_ms,
                }
            )

    @staticmethod
    def _sync_block_reason(master: TrackAnalysis, follower: TrackAnalysis) -> tuple[bool, str]:
        # Block SYNC lock when BPM provenance disagrees strongly; require forced reanalysis.
        for label, track in (("MASTER/A", master), ("SYNC/B", follower)):
            inter = track.bpm_inter_kick
            cached = track.bpm_cached
            if inter is None or cached is None:
                continue
            delta = abs(cached - inter)
            if delta > 8.0:
                return (
                    True,
                    (
                        f"SYNC bloqueado ({label} {track.path.name}): "
                        f"|bpm_cached-inter_kick|={delta:.2f} > 8.0. "
                        "Ejecutá Reanalizar antes de sincronizar."
                    ),
                )
        return (False, "")

    def toggle_automix(self) -> WebState:
        """Inicia o detiene la mezcla automatica del set en la cabina."""
        with self._lock:
            if self._automix is not None:
                self._stop_automix()
                return self.get_state()
            return self._start_automix()

    def toggle_playback(self, channel: str) -> WebState:
        self._validate_channel(channel)
        with self._lock:
            self._stop_candidate_preview()
            self._stop_automix()
            self._refresh_playback()
            if self._player.is_playing(channel):
                self._playheads[channel] = self._current_position(channel)
                self._player.stop(channel)
                self._starts.pop(channel, None)
                return self.get_state()
            slot = self._selected_slot(channel)
            if slot is None:
                raise DomainError(f"no hay pista para el canal {channel}")
            start_beat = float(slot.entry_beat)
            start_sec = start_beat * 60.0 / max(slot.track.bpm, 1e-6)
            tempo_ratio = 1.0
            quantized: dict[str, int | float] | None = None
            slot_a: PlanSlot | None = None
            if channel == "B" and self._player.is_playing("A"):
                slot_a = self._selected_slot("A")
                if slot_a is not None:
                    tempo_ratio, _ = compute_tempo_coupling(
                        slot.track.bpm, slot_a.track.bpm
                    )
                    self._log_sync_bpm_discrepancy(slot_a.track, slot.track)
                    blocked, reason = self._sync_block_reason(
                        slot_a.track, slot.track
                    )
                    if blocked:
                        self._messages.append(reason)
                        return self.get_state()
                    quantized = self._quantized_start_for_b(slot_a, slot)
                    if quantized is not None:
                        start_sec = max(
                            0.0, float(quantized["deck_b_start_sample"]) / AUDIO_SAMPLE_RATE
                        )
                        start_beat = start_sec * slot.track.bpm / 60.0
            try:
                self._player.play(
                    channel,
                    slot.track.path,
                    start_sec,
                    tempo_ratio=tempo_ratio,
                )
            except TypeError:
                self._player.play(
                    channel,
                    slot.track.path,
                    start_sec,
                )
            self._starts[channel] = (slot, time.monotonic())
            self._playheads[channel] = start_beat
            if quantized is not None and slot_a is not None:
                self._record_launch_telemetry(quantized, slot_a, slot, tempo_ratio)
            return self.get_state()

    def cue(self, channel: str) -> WebState:
        self._validate_channel(channel)
        with self._lock:
            self._stop_candidate_preview()
            self._stop_automix()
            slot = self._selected_slot(channel)
            if slot is None:
                raise DomainError(f"no hay pista para el canal {channel}")
            self._player.stop(channel)
            self._starts.pop(channel, None)
            self._playheads[channel] = float(slot.entry_beat)
            return self.get_state()

    def seek_deck(self, channel: str, beat: float) -> WebState:
        """Posiciona el playhead del canal en el beat indicado (arrastre estilo vinilo)."""
        self._validate_channel(channel)
        if not isfinite(beat):
            raise DomainError("la posicion debe ser un numero finito")
        with self._lock:
            slot = self._selected_slot(channel)
            if slot is None:
                raise DomainError(f"no hay pista para el canal {channel}")
            target = max(0.0, min(float(slot.track.duration_beats), float(beat)))
            self._playheads[channel] = target
            if self._player.is_playing(channel):
                start_sec = target * 60.0 / slot.track.bpm
                self._player.play(channel, slot.track.path, start_sec)
                elapsed_sec = (target - slot.entry_beat) * 60.0 / slot.track.bpm
                self._starts[channel] = (slot, time.monotonic() - elapsed_sec)
            return self.get_state()

    def nudge_slot(
        self, channel: str, delta_beats: float = 0.0, delta_ms: float = 0.0
    ) -> WebState:
        """Desplaza el playhead o el offset del canal seleccionado (-/+ compas o ms)."""
        self._validate_channel(channel)
        if not isfinite(delta_beats) or not isfinite(delta_ms):
            raise DomainError("el ajuste fino debe ser un numero finito")
        with self._lock:
            slot = self._selected_slot(channel)
            if slot is None:
                raise DomainError(f"no hay pista para el canal {channel}")
            extra_beats = float(delta_beats) + (float(delta_ms) / 60_000.0) * slot.track.bpm
            current = self._current_position(channel)
            target = max(0.0, min(float(slot.track.duration_beats), current + extra_beats))
            self._playheads[channel] = target
            if self._player.is_playing(channel):
                start_sec = target * 60.0 / slot.track.bpm
                self._player.play(channel, slot.track.path, start_sec)
                elapsed_sec = (target - slot.entry_beat) * 60.0 / slot.track.bpm
                self._starts[channel] = (slot, time.monotonic() - elapsed_sec)
            plan = self._plan
            if plan is not None and slot.conditioning is not None and delta_ms != 0.0:
                updated_cond = replace(
                    slot.conditioning,
                    sync_offset_ms=round(slot.conditioning.sync_offset_ms + float(delta_ms), 2),
                )
                updated_slots = list(plan.slots)
                updated_slots[slot.index] = replace(slot, conditioning=updated_cond)
                self._plan = SetPlan(tuple(updated_slots))
            return self.get_state()

    def override_mix_out(
        self, slot_index: int, exit_start_beat: float, exit_end_beat: float
    ) -> WebState:
        """Permite al DJ redefinir manualmente el rango MIX OUT del slot."""
        with self._lock:
            plan = self._require_plan()
            if not isinstance(slot_index, int) or isinstance(slot_index, bool):
                raise DomainError("la posición seleccionada debe ser un entero")
            slot = plan.slot(slot_index)
            if not isfinite(exit_start_beat) or not isfinite(exit_end_beat):
                raise DomainError("los limites de MIX OUT deben ser finitos")
            start = max(0.0, min(float(slot.track.duration_beats - 1), float(exit_start_beat)))
            end = max(start + 1.0, min(float(slot.track.duration_beats), float(exit_end_beat)))
            slots = list(plan.slots)
            slots[slot_index] = replace(slot, exit_beat=int(round(end)), approved=False)
            if slot_index + 1 < len(slots):
                next_slot = slots[slot_index + 1]
                prev_cond = next_slot.conditioning
                if prev_cond is not None:
                    new_cond = replace(
                        prev_cond,
                        exit_start_beat=start,
                        exit_end_beat=end,
                        transition_beats=max(0, int(end - start)),
                        exit_kind=ExitWindowKind.LEGACY_FULL,
                        break_stop_bar=None,
                        mix_out_stop_reason=MixStopReason.MANUAL_OVERRIDE,
                    )
                    slots[slot_index + 1] = replace(next_slot, conditioning=new_cond)
            self._plan = SetPlan(tuple(slots))
            self._plans.save(self._plan)
            return self.get_state()

    def preview_crossfade(self) -> WebState:
        """Posiciona A cerca de MIX OUT y B en MIX IN para preescuchar el cruce."""
        with self._lock:
            plan = self._require_plan()
            self._stop_candidate_preview()
            self._stop_automix()
            slot_a, slot_b = self._selected_pair_slots(plan)
            if slot_a is None or slot_b is None:
                raise DomainError("se requieren dos pistas (A y B) para preescuchar el cruce")
            cond = slot_b.conditioning
            default_start_a = float(
                slot_a.exit_beat - self._cfg.transition_bars * self._cfg.bar_beats
            )
            start_a = cond.exit_start_beat if cond is not None else max(0.0, default_start_a)
            start_a = max(0.0, min(float(slot_a.track.duration_beats - 1), start_a))
            start_b_sec = (
                cond.anchor_seconds
                if cond is not None
                else float(slot_b.entry_beat) * 60.0 / slot_b.track.bpm
            )
            start_b_beat = start_b_sec * slot_b.track.bpm / 60.0
            tempo_ratio, _ = compute_tempo_coupling(slot_b.track.bpm, slot_a.track.bpm)
            self._player.play("A", slot_a.track.path, start_a * 60.0 / slot_a.track.bpm)
            try:
                self._player.play(
                    "B",
                    slot_b.track.path,
                    start_b_sec,
                    tempo_ratio=tempo_ratio,
                )
            except TypeError:
                self._player.play("B", slot_b.track.path, start_b_sec)
            now = time.monotonic()
            self._starts["A"] = (
                replace(slot_a, entry_beat=int(round(start_a))),
                now,
            )
            self._starts["B"] = (
                replace(slot_b, entry_beat=int(round(start_b_beat))),
                now,
            )
            self._playheads["A"] = start_a
            self._playheads["B"] = start_b_beat
            return self.get_state()

    def toggle_recording(self) -> WebState:
        """Inicia o detiene la grabacion WAV + JSONL del bus MASTER."""
        with self._lock:
            recorder = getattr(self._player, "recorder", None)
            if recorder is None:
                raise DomainError("el reproductor actual no soporta grabacion MASTER")
            if recorder.is_recording:
                stopped = recorder.stop()
                self._prompt_save_recording(recorder, stopped.output_path)
                return self.get_state()
            slot_a, slot_b = self._selected_pair_slots(self._plan)
            metadata: dict[str, object] = {}
            metadata.update(
                camelot_compatibility(
                    slot_a.track.camelot if slot_a is not None else None,
                    slot_b.track.camelot if slot_b is not None else None,
                )
            )
            if slot_a is not None:
                metadata["deck_a"] = slot_a.track.path.name
            if slot_b is not None and slot_b.conditioning is not None:
                cond = slot_b.conditioning
                bar_beats = int(self._cfg.bar_beats)
                metadata["deck_b"] = slot_b.track.path.name
                metadata["mix_in_window"] = {
                    "start_bar": cond.mix_in_window(bar_beats).start_bar,
                    "end_bar": cond.mix_in_window(bar_beats).end_bar,
                    "bars": cond.mix_in_window(bar_beats).bars,
                    "stop_reason": cond.mix_in_window(bar_beats).stop_reason.value,
                }
                metadata["mix_out_window"] = {
                    "start_bar": cond.mix_out_window(bar_beats).start_bar,
                    "end_bar": cond.mix_out_window(bar_beats).end_bar,
                    "bars": cond.mix_out_window(bar_beats).bars,
                    "stop_reason": cond.mix_out_window(bar_beats).stop_reason.value,
                }
                metadata["capped_by_break"] = cond.capped_by_break
                metadata["length_delta_bars"] = cond.length_delta_bars
                metadata["sync_telemetry"] = _sync_telemetry_payload(
                    slot_b.track.bpm, cond, bar_beats
                )
            ratio_fn = getattr(self._player, "dsp_ratio_actual", None)
            if callable(ratio_fn):
                metadata["dsp_ratio_actual"] = ratio_fn("B")
            recordings_dir = paths.ensure_data_dir() / "recordings"
            recorder.start(recordings_dir, metadata=metadata)
            return self.get_state()

    def record_mix_marker(self, marker: str) -> WebState:
        """Registra un marcador (MARK_IN/SWAP_LOW/MARK_OUT) en el sidecar JSONL activo."""
        with self._lock:
            recorder = getattr(self._player, "recorder", None)
            if recorder is None or not recorder.is_recording:
                return self.get_state()
            slot_a, slot_b = self._selected_pair_slots(self._plan)
            event: dict[str, object] = {
                "event": "mix_marker",
                "marker": str(marker).strip().upper(),
                "source": "ui",
            }
            event.update(
                camelot_compatibility(
                    slot_a.track.camelot if slot_a is not None else None,
                    slot_b.track.camelot if slot_b is not None else None,
                )
            )
            if slot_a is not None:
                event["deck_a"] = slot_a.track.path.name
                event["bpm_raw_a"] = (
                    slot_a.track.bpm_raw if slot_a.track.bpm_raw is not None else slot_a.track.bpm
                )
            if slot_b is not None:
                event["deck_b"] = slot_b.track.path.name
                event["bpm_raw_b"] = (
                    slot_b.track.bpm_raw if slot_b.track.bpm_raw is not None else slot_b.track.bpm
                )
            recorder.record_event(event)
            return self.get_state()

    def save_recording_as(self) -> WebState:
        """Abre el dialogo Guardar como para elegir donde ubicar la grabacion."""
        with self._lock:
            recorder = getattr(self._player, "recorder", None)
            if recorder is None:
                raise DomainError("el reproductor actual no soporta grabacion MASTER")
            current = recorder.status()
            if current.recording:
                raise DomainError("detiene la grabacion antes de guardar el archivo")
            if not current.output_path:
                raise DomainError("todavia no hay ninguna grabacion para guardar")
            self._prompt_save_recording(recorder, current.output_path)
            return self.get_state()

    def open_recording_folder(self) -> WebState:
        """Abre la carpeta donde se guardo la ultima grabacion."""
        with self._lock:
            st = self._recording_payload()
            raw_path = st.get("output_path")
            target = (
                Path(raw_path).parent
                if raw_path
                else (paths.ensure_data_dir() / "recordings")
            )
            target.mkdir(parents=True, exist_ok=True)
            try:
                if sys.platform == "win32":
                    os.startfile(str(target))
                else:
                    subprocess.Popen(["xdg-open", str(target)])
            except OSError as exc:
                raise DomainError(f"no se pudo abrir la carpeta: {target}") from exc
            return self.get_state()

    def _prompt_save_recording(
        self, recorder: object, current_output: str | None
    ) -> None:
        if not current_output:
            return
        source = Path(current_output)
        window = self._window
        if window is None:
            self._messages.append(f"Grabación guardada en: {source}")
            return
        try:
            selected = window.create_file_dialog(
                webview.FileDialog.SAVE,
                directory=str(source.parent),
                save_filename=source.name,
                file_types=_WAV_FILE_FILTER,
            )
        except (OSError, webview.WebViewException) as exc:
            self._messages.append(
                f"No se pudo abrir el diálogo Guardar como ({exc}). Archivo en: {source}"
            )
            return
        if not selected:
            self._messages.append(f"Grabación conservada en: {source}")
            return
        chosen_raw = selected if isinstance(selected, str) else selected[0]
        target = Path(chosen_raw)
        relocate = getattr(recorder, "relocate_last", None)
        if not callable(relocate):
            return
        try:
            moved = relocate(target)
        except OSError as exc:
            self._messages.append(
                f"No se pudo mover la grabación ({exc}). Archivo en: {source}"
            )
            return
        self._messages.append(f"Grabación guardada en: {moved.output_path}")

    def _recording_payload(self) -> RecordingPayload:
        status_fn = getattr(self._player, "recording_status", None)
        if not callable(status_fn):
            return {
                "recording": False,
                "output_path": None,
                "sidecar_path": None,
                "duration_seconds": 0.0,
                "bytes_written": 0,
                "frames_written": 0,
            }
        st = status_fn()
        return {
            "recording": bool(st.recording),
            "output_path": st.output_path,
            "sidecar_path": st.sidecar_path,
            "duration_seconds": float(st.duration_seconds),
            "bytes_written": int(st.bytes_written),
            "frames_written": int(st.frames_written),
        }

    def _midi_clock_snapshot(self) -> dict[str, Any]:
        with self._lock:
            slot_a, slot_b = self._selected_pair_slots(self._plan)
            pos_a = self._current_position("A")
            pos_b = self._current_position("B")
            bpm_a = slot_a.track.bpm if slot_a else 120.0
            bpm_b = slot_b.track.bpm if slot_b else 120.0
            sample_a = int(pos_a * 60.0 / bpm_a * AUDIO_SAMPLE_RATE)
            sample_b = int(pos_b * 60.0 / bpm_b * AUDIO_SAMPLE_RATE)
            name_a = slot_a.track.path.name if slot_a else ""
            name_b = slot_b.track.path.name if slot_b else ""
            hash_a = (
                file_sha256(slot_a.track.path)
                if (slot_a and slot_a.track.path.is_file())
                else ""
            )
            hash_b = (
                file_sha256(slot_b.track.path)
                if (slot_b and slot_b.track.path.is_file())
                else ""
            )
            pair_hash = f"{hash_a[:8]}_{hash_b[:8]}" if (hash_a or hash_b) else ""
            return {
                "bar": int(pos_a // self._cfg.bar_beats) + 1,
                "beat": int(pos_a),
                "sample_a": sample_a,
                "sample_b": sample_b,
                "track_pair_hash": pair_hash,
                "track_a_name": name_a,
                "track_b_name": name_b,
                "track_a_hash": hash_a,
                "track_b_hash": hash_b,
            }

    def _available_track_hashes(self) -> set[str]:
        hashes: set[str] = set()
        for track in self._tracks.all():
            if track.path.is_file():
                try:
                    hashes.add(file_sha256(track.path))
                except OSError:
                    continue
        return hashes

    def _handle_midi_param(self, param: MidiParam, value: float) -> None:
        idx_map: dict[MidiParam, tuple[str, int]] = {
            MidiParam.FADER_A: ("A", 0),
            MidiParam.EQ_LOW_A: ("A", 1),
            MidiParam.EQ_MID_A: ("A", 2),
            MidiParam.EQ_HIGH_A: ("A", 3),
            MidiParam.FADER_B: ("B", 0),
            MidiParam.EQ_LOW_B: ("B", 1),
            MidiParam.EQ_MID_B: ("B", 2),
            MidiParam.EQ_HIGH_B: ("B", 3),
        }
        target = idx_map.get(param)
        if target is None:
            return
        channel, idx = target
        with self._lock:
            self._live_mix[channel][idx] = float(value)
            f, lo, mi, hi = self._live_mix[channel]
        with contextlib.suppress(AudioPreviewError):
            self._player.set_mix(channel, f, lo, mi, hi)

    def _handle_midi_marker(self, marker: MidiMarker) -> None:
        if marker == MidiMarker.REC_TOGGLE:
            self._midi_service.toggle_session_recording()
        elif marker == MidiMarker.PAUSE_TOGGLE:
            self._pause_channel("A")
            self._pause_channel("B")

    def _pause_channel(self, channel: str) -> None:
        """Pausa el canal solo si está sonando (el hito MIDI es pausa, no toggle)."""
        if self._player.is_playing(channel):
            self.toggle_playback(channel)

    def get_midi_state(self) -> dict[str, object]:
        return self._midi_service.get_state(
            available_track_hashes=self._available_track_hashes()
        )

    def connect_midi_device(self, device_name: str) -> dict[str, object]:
        return self._midi_service.connect(device_name)

    def disconnect_midi_device(self) -> dict[str, object]:
        return self._midi_service.disconnect()

    def reconnect_midi_device(self) -> dict[str, object]:
        return self._midi_service.reconnect()

    def start_midi_learn(self, target_kind: str, target_key: str) -> dict[str, object]:
        return self._midi_service.start_learn(target_kind, target_key)

    def cancel_midi_learn(self) -> dict[str, object]:
        return self._midi_service.cancel_learn()

    def resolve_midi_conflict(self, accept_replace: bool) -> dict[str, object]:
        return self._midi_service.resolve_conflict(accept_replace)

    def clear_midi_target(self, target_kind: str, target_key: str) -> dict[str, object]:
        return self._midi_service.clear_target(target_kind, target_key)

    def update_midi_entry_options(
        self,
        target_kind: str,
        target_key: str,
        inverted: bool | None = None,
        deadzone: float | None = None,
        detent_center: bool | None = None,
    ) -> dict[str, object]:
        return self._midi_service.update_entry_options(
            target_kind,
            target_key,
            inverted=inverted,
            deadzone=deadzone,
            detent_center=detent_center,
        )

    def save_midi_profile(self, name: str) -> dict[str, object]:
        return self._midi_service.save_profile(name)

    def load_midi_profile(self, name: str) -> dict[str, object]:
        return self._midi_service.load_profile(name)

    def rename_midi_profile(self, old_name: str, new_name: str) -> dict[str, object]:
        return self._midi_service.rename_profile(old_name, new_name)

    def duplicate_midi_profile(self, name: str, new_name: str) -> dict[str, object]:
        return self._midi_service.duplicate_profile(name, new_name)

    def delete_midi_profile(self, name: str) -> dict[str, object]:
        return self._midi_service.delete_profile(name)

    def export_midi_profile(self, name: str) -> dict[str, object]:
        window = self._window
        if window is None:
            dest = paths.midi_profiles_dir() / f"{name}.export.json"
            self._midi_service.export_profile(name, dest)
            return self.get_midi_state()
        selected = window.create_file_dialog(
            webview.FileDialog.SAVE,
            directory=str(paths.midi_profiles_dir()),
            save_filename=f"{name}.json",
            file_types=("Perfil MIDI JSON (*.json)",),
        )
        if selected:
            raw = selected if isinstance(selected, str) else selected[0]
            self._midi_service.export_profile(name, Path(raw))
        return self.get_midi_state()

    def import_midi_profile(self) -> dict[str, object]:
        window = self._window
        if window is None:
            return self.get_midi_state()
        selected = window.create_file_dialog(
            webview.FileDialog.OPEN,
            directory=str(paths.midi_profiles_dir()),
            file_types=("Perfil MIDI JSON (*.json)",),
        )
        if selected:
            raw = selected if isinstance(selected, str) else selected[0]
            self._midi_service.import_profile(Path(raw))
        return self.get_midi_state()

    def toggle_midi_session_recording(self) -> dict[str, object]:
        return self._midi_service.toggle_session_recording()

    def get_midi_session(self, session_id: str) -> dict[str, object]:
        return self._midi_service.load_session(
            session_id, available_track_hashes=self._available_track_hashes()
        )

    def set_midi_session_reference(
        self, session_id: str, is_reference: bool
    ) -> dict[str, object]:
        return self._midi_service.set_session_reference(session_id, is_reference)

    def dispatch_control_command(
        self,
        command: str,
        value_norm: float,
        source: str = "keyboard",
        marker: str | None = None,
    ) -> dict[str, object]:
        """Despacha un comando normalizado (teclado o MIDI) al mixer y al JSONL."""
        return self._midi_service.dispatch_command(
            command, value_norm, source=source, marker=marker
        )

    def update_keyboard_binding(
        self,
        command: str,
        action: str,
        new_key: str,
        marker: str | None = None,
    ) -> dict[str, object]:
        return self._midi_service.update_keyboard_binding(
            command, action, new_key, marker=marker
        )

    def reset_keyboard_bindings(self) -> dict[str, object]:
        return self._midi_service.reset_keyboard_bindings()

    def _manifest_url(self) -> str:
        return os.environ.get(_ENV_MANIFEST_URL, "").strip() or _DEFAULT_MANIFEST_URL

    def _is_mixing_or_recording(self) -> tuple[bool, bool]:
        mixing = (
            self._automix is not None
            or self._player.is_playing("A")
            or self._player.is_playing("B")
        )
        recording = (
            self._player.recording_status().recording
            or self._midi_recorder.is_recording
            or self._midi_service.get_state().get("recording") is True
        )
        return mixing, recording

    def check_app_update(self) -> dict[str, object]:
        """Consulta `manifest.json` sin bloquear la UI ni interrumpir el audio."""
        try:
            manifest = check_for_update(self._manifest_url(), _APP_VERSION, timeout=5.0)
        except Exception as exc:
            self._last_update_error = str(exc)
            return {
                "available": False,
                "current_version": _APP_VERSION,
                "error": str(exc),
            }
        self._pending_update = manifest
        self._last_update_error = ""
        if manifest is None:
            return {"available": False, "current_version": _APP_VERSION}
        return {
            "available": True,
            "current_version": _APP_VERSION,
            "version": manifest.version,
            "url": manifest.url,
            "sha256": manifest.sha256,
            "schema_version": manifest.schema_version,
        }

    def install_app_update(self) -> dict[str, object]:
        """Descarga la actualización verificada por SHA-256 y lanza `updater.exe`."""
        manifest = self._pending_update
        if manifest is None:
            checked = self.check_app_update()
            manifest = self._pending_update
            if manifest is None:
                return checked
        try:
            mixing, recording = self._is_mixing_or_recording()
            check_update_allowed(mixing_active=mixing, recording_active=recording)
            updates_root = paths.updates_dir()
            pkg_path = download_update(
                manifest,
                updates_root,
                mixing_active=mixing,
                recording_active=recording,
            )
            if not getattr(sys, "frozen", False):
                return {
                    "ok": True,
                    "downloaded": str(pkg_path),
                    "version": manifest.version,
                    "dev_mode": True,
                }
            app_dir = Path(sys.executable).resolve().parent
            helper_src = app_dir / "updater.exe"
            if not helper_src.is_file():
                raise DomainError("No se encontró updater.exe en la carpeta de la aplicación.")
            helper_run = updates_root / "updater_run.exe"
            shutil.copy2(helper_src, helper_run)
            subprocess.Popen(
                [
                    str(helper_run),
                    "--package",
                    str(pkg_path),
                    "--sha256",
                    manifest.sha256,
                    "--app-dir",
                    str(app_dir),
                    "--exe",
                    Path(sys.executable).name,
                    "--pid",
                    str(os.getpid()),
                ],
                cwd=str(updates_root),
            )
            if self._window is not None:
                window = self._window
                threading.Timer(0.25, window.destroy).start()
            return {"ok": True, "restarting": True, "version": manifest.version}
        except UpdateBlockedError as exc:
            return {"ok": False, "blocked": True, "error": str(exc)}
        except Exception as exc:
            logging.getLogger(__name__).exception("Error instalando actualización")
            return {"ok": False, "error": str(exc)}

    def _midi_payload(self) -> MidiStatePayload:
        current_path = self._midi_recorder.current_path
        return {
            "active": self._midi_session._active or self._midi_recorder.is_recording,
            "device": self._midi_controller.device_name or None,
            "output_path": str(current_path) if current_path is not None else None,
        }

    def get_midi_devices(self) -> list[str]:
        return list(self._midi_controller.list_devices())

    def start_midi_recording(self, device_name: str) -> WebState:
        with self._lock:
            # Mapping por defecto (configurable en el futuro)
            mapping = self._get_default_midi_mapping()

            output_dir = paths.ensure_data_dir() / "midi_sessions"
            output_path = output_dir / f"midi_{int(time.time())}.jsonl"

            def get_deck_state() -> DeckState:
                with self._lock:
                    plan = self._plan
                    slot_a, slot_b = self._selected_pair_slots(plan)

                    pos_a = self._current_position("A")
                    pos_b = self._current_position("B")

                    # Convertir beats a samples para alineación precisa
                    bpm_a = slot_a.track.bpm if slot_a else 120.0
                    bpm_b = slot_b.track.bpm if slot_b else 120.0

                    sample_a = int(pos_a * 60.0 / bpm_a * AUDIO_SAMPLE_RATE)
                    sample_b = int(pos_b * 60.0 / bpm_b * AUDIO_SAMPLE_RATE)

                    pair_hash = ""
                    if slot_a and slot_b:
                        # Un hash simple para identificar el par de tracks en la sesión
                        pair_hash = f"{slot_a.track.path.name}_{slot_b.track.path.name}"

                    return {
                        "bar": int(pos_a // self._cfg.bar_beats),
                        "beat": int(pos_a),
                        "sample_a": sample_a,
                        "sample_b": sample_b,
                        "track_pair_hash": pair_hash,
                    }

            self._midi_session.start(device_name, output_path, mapping, get_deck_state)
            # Guardamos el nombre para el payload de estado
            self._midi_controller.set_device_name(device_name)
            return self.get_state()

    def stop_midi_recording(self) -> WebState:
        with self._lock:
            self._midi_session.stop()
            self._midi_controller.set_device_name(None)
            return self.get_state()

    def midi_marker(self, marker_name: str) -> WebState:
        """Permite disparar un hito MIDI manualmente desde la UI."""
        with self._lock:
            if not self._midi_session._active:
                return self.get_state()
            try:
                marker = MidiMarker(marker_name)
                self._midi_session._on_midi_event(None, marker, 1.0)
            except ValueError:
                pass
            return self.get_state()

    def load_midi_session(self) -> list[dict[str, Any]]:
        """Abre un diálogo para cargar una sesión MIDI y devolver sus eventos."""
        window = self._window
        if window is None:
            return []
        selected = window.create_file_dialog(
            webview.FileDialog.OPEN,
            directory=str(paths.ensure_data_dir() / "midi_sessions"),
            file_types=("MIDI Session JSONL (*.jsonl)",),
        )
        if not selected:
            return []

        path = Path(selected[0])
        events = self._midi_recorder.load_session(path)
        # Serializar para el frontend
        return [
            {
                "timestamp_ms": ev.timestamp_ms,
                "bar": ev.bar,
                "beat": ev.beat,
                "deck": ev.deck,
                "param": ev.param.value if ev.param else None,
                "value_norm": ev.value_norm,
                "marker": ev.marker.value if ev.marker else None,
            }
            for ev in events
        ]

    def _get_default_midi_mapping(self) -> MidiMapping:
        """Mapeo genérico (CC comunes en mixers DJ)."""
        return MidiMapping(
            (
                MidiMappingEntry(channel=0, control=7, param=MidiParam.FADER_A),
                MidiMappingEntry(channel=1, control=7, param=MidiParam.FADER_B),
                MidiMappingEntry(channel=0, control=16, param=MidiParam.EQ_LOW_A),
                MidiMappingEntry(channel=1, control=16, param=MidiParam.EQ_LOW_B),
                MidiMappingEntry(channel=0, control=17, param=MidiParam.EQ_MID_A),
                MidiMappingEntry(channel=1, control=17, param=MidiParam.EQ_MID_B),
                MidiMappingEntry(channel=0, control=18, param=MidiParam.EQ_HIGH_A),
                MidiMappingEntry(channel=1, control=18, param=MidiParam.EQ_HIGH_B),
                # Botones (Note On/Off)
                MidiMappingEntry(channel=0, control=60, marker=MidiMarker.MARK_IN),
                MidiMappingEntry(channel=0, control=61, marker=MidiMarker.SWAP_LOW),
                MidiMappingEntry(channel=0, control=62, marker=MidiMarker.MARK_OUT),
            )
        )

    def set_mix(
        self,
        channel: str,
        fader: float,
        low: float,
        mid: float,
        high: float,
    ) -> WebState:
        self._validate_channel(channel)
        with self._lock:
            if self._automix is not None:
                raise DomainError(
                    "la mezcla automática está activa; detenla para ajustar "
                    "el mezclador manualmente"
                )
            self._player.set_mix(channel, fader, low, mid, high)
            recorder = getattr(self._player, "recorder", None)
            if recorder is not None and recorder.is_recording:
                ratio_fn = getattr(self._player, "dsp_ratio_actual", None)
                dsp_ratio = ratio_fn(channel) if callable(ratio_fn) else None
                recorder.record_event(
                    {
                        "event": "mix_update",
                        "channel": channel,
                        "dsp_ratio_actual": dsp_ratio,
                        "fader": round(float(fader), 4),
                        "low_db": round(self._cfg.band_gain_db(low), 2),
                        "mid_db": round(self._cfg.band_gain_db(mid), 2),
                        "high_db": round(self._cfg.band_gain_db(high), 2),
                        "low_kill": low <= 0.001,
                        "mid_kill": mid <= 0.001,
                        "high_kill": high <= 0.001,
                    }
                )
            return self.get_state()

    def begin_drop_import(self, name: str, size: int) -> str:
        safe_name = Path(name.replace("\\", "/")).name
        if Path(safe_name).suffix.casefold() not in AUDIO_EXTENSIONS:
            raise DomainError(f"formato de audio no compatible: {safe_name}")
        if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
            raise DomainError(f"el archivo está vacío: {safe_name}")
        with self._lock:
            destination_dir = paths.ensure_data_dir() / "imports"
            destination_dir.mkdir(parents=True, exist_ok=True)
            if self._upload_directory is None:
                self._upload_directory = TemporaryDirectory(
                    prefix=".drop-", dir=destination_dir
                )
            token = uuid4().hex
            path = Path(self._upload_directory.name) / f"{token}.part"
            path.touch()
            self._uploads[token] = {
                "path": path,
                "expected_size": size,
                "written_size": 0,
                "name": safe_name,
            }
        return token

    def append_drop_import(self, token: str, offset: int, chunk_base64: str) -> int:
        with self._lock:
            upload = self._uploads.get(token)
            if upload is None:
                raise DomainError("la carga arrastrada ya no está disponible")
            if not isinstance(offset, int) or isinstance(offset, bool):
                raise DomainError("la posición del bloque no es válida")
            if offset != upload["written_size"]:
                raise DomainError("los bloques del archivo llegaron fuera de orden")
            try:
                chunk = base64.b64decode(chunk_base64, validate=True)
            except binascii.Error as exc:
                raise DomainError("el bloque recibido no tiene formato válido") from exc
            new_size = upload["written_size"] + len(chunk)
            if new_size > upload["expected_size"]:
                raise DomainError("la carga supera el tamaño declarado del archivo")
            with upload["path"].open("ab") as stream:
                stream.write(chunk)
            upload["written_size"] = new_size
            return new_size

    def finish_drop_import(self, token: str) -> str:
        with self._lock:
            upload = self._uploads.get(token)
            if upload is None:
                raise DomainError("la carga arrastrada ya no está disponible")
            if upload["written_size"] != upload["expected_size"]:
                raise DomainError(
                    f"la carga de {upload['name']} quedó incompleta "
                    f"({upload['written_size']}/{upload['expected_size']} bytes)"
                )
            destination_dir = paths.ensure_data_dir() / "imports"
            destination = destination_dir / f"{uuid4().hex}_{upload['name']}"
            upload["path"].replace(destination)
            del self._uploads[token]
            return str(destination)

    def abort_drop_import(self, token: str) -> None:
        with self._lock:
            upload = self._uploads.pop(token, None)
            if upload is not None:
                upload["path"].unlink(missing_ok=True)

    def close(self) -> None:
        with self._lock:
            self._automix = None
            self._automix_snapshot = None
            self._player.close()
            self._uploads.clear()
            if self._upload_directory is not None:
                self._upload_directory.cleanup()
                self._upload_directory = None

    @staticmethod
    def _conditioning_is_stale(plan: SetPlan) -> bool:
        for slot in plan.slots[1:]:
            cond = slot.conditioning
            if cond is None or cond.heuristic_version < CONDITIONING_SCHEMA_VERSION:
                return True
        return False

    def _replace_plan(self, plan: SetPlan) -> None:
        self._automix = None
        self._automix_snapshot = None
        self._player.stop_all()
        self._starts.clear()
        self._plan = condition_set_plan(plan, self._cfg)
        self._selected_index = 0
        self._reset_playheads()

    def _start_automix(self) -> WebState:
        plan = self._require_plan()
        if not plan.slots:
            raise DomainError("no hay pistas en el set para la mezcla automática")
        for previous, current in zip(plan.slots, plan.slots[1:], strict=False):
            blocked, reason = self._sync_block_reason(
                previous.track, current.track
            )
            if blocked:
                self._messages.append(reason)
                return self.get_state()
        self._stop_candidate_preview()
        self._automix = None
        self._automix_snapshot = None
        self._player.stop_all()
        self._starts.clear()
        start_index = self._selected_index
        if start_index is None or not 0 <= start_index < len(plan.slots):
            start_index = 0
        session = AutoMixSession(AutoMixTimeline(plan, self._cfg, start_index), self._cfg)
        now = time.monotonic()
        session.start(now)
        self._automix = session
        self._selected_index = start_index
        self._reset_playheads()
        self._tick_automix(now)
        return self.get_state()

    def _stop_automix(self) -> None:
        if self._automix is None:
            return
        self._automix = None
        self._automix_snapshot = None
        self._player.stop_all()
        self._starts.clear()
        self._reset_playheads()

    def _tick_automix(self, now: float) -> None:
        session = self._automix
        if session is None:
            self._automix_snapshot = None
            return
        try:
            alive = session.tick(now, self._player)
        except AudioPreviewError as exc:
            self._messages.append(str(exc))
            self._stop_automix()
            return
        if not alive:
            current_index = session.snapshot(now).current_slot_index
            self._automix = None
            self._automix_snapshot = None
            self._starts.clear()
            self._selected_index = current_index
            self._reset_playheads()
            return
        snapshot = session.snapshot(now)
        self._automix_snapshot = snapshot
        self._selected_index = snapshot.current_slot_index

    def _reset_playheads(self) -> None:
        plan = self._plan
        index = self._selected_index
        if plan is None or index is None or not 0 <= index < len(plan.slots):
            self._playheads = {"A": 0.0, "B": 0.0}
            return
        self._playheads = {
            "A": float(plan.slots[index].entry_beat),
            "B": (
                float(plan.slots[index + 1].entry_beat)
                if index + 1 < len(plan.slots)
                else 0.0
            ),
        }

    def _selected_pair_slots(
        self, plan: SetPlan | None
    ) -> tuple[PlanSlot | None, PlanSlot | None]:
        if plan is None:
            return None, None
        snapshot = self._automix_snapshot
        if snapshot is not None and self._automix is not None:
            left = (
                plan.slots[snapshot.channel_a_slot]
                if snapshot.channel_a_slot is not None
                else None
            )
            right = (
                plan.slots[snapshot.channel_b_slot]
                if snapshot.channel_b_slot is not None
                else None
            )
            return left, right
        if self._selected_index is None:
            return None, None
        selected = plan.slots[self._selected_index]
        next_slot = (
            plan.slots[self._selected_index + 1]
            if self._selected_index + 1 < len(plan.slots)
            else None
        )
        return selected, next_slot

    def _transition_keyframes_payload(self) -> list[TransitionKeyframePayload]:
        plan = self._plan
        if plan is None:
            return []
        _, next_slot = self._selected_pair_slots(plan)
        timings = (
            next_slot.conditioning.phase_timings
            if next_slot is not None and next_slot.conditioning is not None
            else None
        )
        bars = (
            next_slot.conditioning.transition_beats // self._cfg.bar_beats
            if next_slot is not None and next_slot.conditioning is not None
            else self._cfg.transition_bars
        )
        return [
            {
                "phase": keyframe.phase.value,
                "progress": keyframe.progress,
                "bar": keyframe.bar,
                "beat": keyframe.beat,
                "mix": {
                    "A": _mix_payload(keyframe.window.channel_a()),
                    "B": _mix_payload(keyframe.window.channel_b()),
                },
            }
            for keyframe in transition_keyframes(bars, self._cfg, timings)
        ]

    def _automix_payload(self) -> AutoMixPayload:
        snapshot = self._automix_snapshot
        if self._automix is None or snapshot is None:
            return {
                "playing": False,
                "current_index": None,
                "channel_a_index": None,
                "channel_b_index": None,
                "transitioning": False,
                "phase": 0.0,
                "mix": {
                    "A": _mix_payload(_SILENT_MIX),
                    "B": _mix_payload(_SILENT_MIX),
                },
            }
        return {
            "playing": True,
            "current_index": snapshot.current_slot_index,
            "channel_a_index": snapshot.channel_a_slot,
            "channel_b_index": snapshot.channel_b_slot,
            "transitioning": snapshot.transitioning,
            "phase": snapshot.phase_progress,
            "mix": {
                "A": _mix_payload(snapshot.mix["A"]),
                "B": _mix_payload(snapshot.mix["B"]),
            },
        }

    def _real_channel_position_beats(
        self, channel: str, slot: PlanSlot
    ) -> float | None:
        pos_fn = getattr(self._player, "position_seconds", None)
        if not callable(pos_fn):
            return None
        seconds = pos_fn(channel)
        if seconds is None:
            return None
        beats = max(0.0, float(seconds) * slot.track.bpm / 60.0)
        return min(float(slot.track.duration_beats), beats)

    def _refresh_playback(self) -> dict[str, PlaybackPayload]:
        now = time.monotonic()
        self._tick_automix(now)
        self._update_launch_drift()
        snapshot = self._automix_snapshot
        result: dict[str, PlaybackPayload] = {}
        for channel in _CHANNELS:
            error = self._player.poll(channel)
            if error is not None:
                self._messages.append(error)
            playing = self._player.is_playing(channel)
            if snapshot is not None and self._automix is not None:
                plan = self._plan
                slot_idx = (
                    snapshot.channel_a_slot
                    if channel == "A"
                    else snapshot.channel_b_slot
                )
                real_beats = None
                if plan is not None and slot_idx is not None and 0 <= slot_idx < len(plan.slots):
                    real_beats = self._real_channel_position_beats(channel, plan.slots[slot_idx])
                position = (
                    real_beats
                    if real_beats is not None
                    else snapshot.position_beats.get(channel, 0.0)
                )
                self._playheads[channel] = position
                result[channel] = {"playing": playing, "position_beats": position}
                continue
            started = self._starts.get(channel)
            if playing and started is not None:
                slot, started_at = started
                real_beats = self._real_channel_position_beats(channel, slot)
                if real_beats is not None:
                    self._playheads[channel] = real_beats
                else:
                    position = slot.entry_beat + (
                        max(0.0, now - started_at) * slot.track.bpm / 60.0
                    )
                    self._playheads[channel] = min(
                        float(slot.track.duration_beats), position
                    )
            elif started is not None:
                self._playheads[channel] = min(
                    float(started[0].track.duration_beats),
                    self._playheads[channel],
                )
                self._starts.pop(channel, None)
            result[channel] = {
                "playing": playing,
                "position_beats": self._playheads[channel],
            }
        self._maintain_manual_sync()
        return result

    def _maintain_manual_sync(self) -> None:
        """Corrige fase B hacia A con un nudge fino, sin reiniciar FFmpeg."""
        if self._automix is not None:
            return
        slot_a, slot_b = self._selected_pair_slots(self._plan)
        if slot_a is None or slot_b is None:
            return
        if not self._player.is_playing("A") or not self._player.is_playing("B"):
            return
        position_fn = getattr(self._player, "position_seconds", None)
        ratio_fn = getattr(self._player, "set_output_ratio", None)
        if not callable(position_fn) or not callable(ratio_fn):
            return
        seconds_a = position_fn("A")
        seconds_b = position_fn("B")
        if seconds_a is None or seconds_b is None:
            return
        phase_a = (seconds_a * slot_a.track.bpm / 60.0) % 1.0
        phase_b = (seconds_b * slot_b.track.bpm / 60.0) % 1.0
        phase_error = (phase_a - phase_b + 0.5) % 1.0 - 0.5
        if abs(phase_error) < _PHASE_CORRECTION_THRESHOLD:
            ratio_fn("B", 1.0)
            return
        correction = max(
            -_MAX_PHASE_CORRECTION,
            min(
                _MAX_PHASE_CORRECTION,
                phase_error * _PHASE_CORRECTION_GAIN,
            ),
        )
        ratio_fn("B", 1.0 + correction)

    def _current_position(self, channel: str) -> float:
        started = self._starts.get(channel)
        if started is None:
            return self._playheads[channel]
        slot, started_at = started
        real_beats = self._real_channel_position_beats(channel, slot)
        if real_beats is not None:
            return real_beats
        position = slot.entry_beat + (
            max(0.0, time.monotonic() - started_at) * slot.track.bpm / 60.0
        )
        return min(float(slot.track.duration_beats), position)

    def _selected_slot(self, channel: str) -> PlanSlot | None:
        plan = self._plan
        index = self._selected_index
        if plan is None or index is None:
            return None
        if channel == "A":
            return plan.slots[index]
        next_index = index + 1
        return plan.slots[next_index] if next_index < len(plan.slots) else None

    def _require_plan(self) -> SetPlan:
        if self._plan is None:
            raise DomainError("todavía no hay un plan; importa pistas primero")
        return self._plan

    def _summary_payload(self, plan: SetPlan | None) -> SetSummaryPayload:
        if plan is None:
            return {
                "track_count": 0,
                "estimated_duration_seconds": 0.0,
                "average_energy": 0.0,
                "bpm_min": None,
                "bpm_max": None,
                "overlap_bars": [],
            }
        tracks = tuple(slot.track for slot in plan.slots)
        bpms = tuple(track.bpm for track in tracks)
        bar_beats = self._cfg.bar_beats
        overlaps = [
            (
                second.conditioning.transition_beats // bar_beats
                if (
                    second.conditioning is not None
                    and second.conditioning.transition_beats > 0
                    and second.conditioning.transition_beats
                    < min(first.duration_beats, second.duration_beats)
                )
                else transition_overlap_beats(
                    first.duration_beats, second.duration_beats, self._cfg
                )
                // bar_beats
            )
            for first, second in zip(plan.slots, plan.slots[1:], strict=False)
        ]
        return {
            "track_count": len(tracks),
            "estimated_duration_seconds": round(
                estimated_set_duration_seconds(plan, self._cfg), 2
            ),
            "average_energy": round(sum(track.energy for track in tracks) / len(tracks), 4),
            "bpm_min": min(bpms),
            "bpm_max": max(bpms),
            "overlap_bars": overlaps,
        }

    @staticmethod
    def _validate_channel(channel: str) -> None:
        if channel not in _CHANNELS:
            raise DomainError(f"canal inválido: {channel}")

    @staticmethod
    def _serialize_slot(slot: PlanSlot, bar_beats: float = 4.0) -> SlotPayload:
        track = slot.track
        try:
            return WebViewApi._serialize_slot_payload(slot, track, bar_beats)
        except Exception:
            _LOGGER.exception(
                "Fallo serializando slot index=%s path=%s; se usa payload degradado",
                getattr(slot, "index", None),
                getattr(track, "path", None),
            )
            return WebViewApi._serialize_slot_fallback(slot, track)

    @staticmethod
    def _serialize_slot_fallback(slot: PlanSlot, track: TrackAnalysis) -> SlotPayload:
        anchor_bpm = validated_anchor_bpm(track.bpm, track.bpm_inter_kick)
        downbeat_sample = anchor_sample_for_beat(0.0, anchor_bpm, AUDIO_SAMPLE_RATE)
        return {
            "index": slot.index,
            "path": str(track.path),
            "title": track.path.name,
            "bpm": float(getattr(track, "bpm", 0.0) or 0.0),
            "bpm_cached": getattr(track, "bpm_cached", None),
            "bpm_tag": getattr(track, "bpm_tag", None),
            "bpm_inter_kick": getattr(track, "bpm_inter_kick", None),
            "bpm_raw": getattr(track, "bpm_raw", None)
            if getattr(track, "bpm_raw", None) is not None
            else float(getattr(track, "bpm", 0.0) or 0.0),
            "key_raw": str(
                getattr(track, "key_raw", None)
                if getattr(track, "key_raw", None) is not None
                else getattr(track, "camelot", "8A")
            ),
            "bpm_source": str(
                getattr(getattr(track, "bpm_source", None), "value", "dsp")
            ),
            "key_source": str(
                getattr(getattr(track, "key_source", None), "value", "dsp")
            ),
            "bpm_confidence": getattr(track, "bpm_confidence", None),
            "key_confidence": getattr(track, "key_confidence", None),
            "manual_override": bool(getattr(track, "manual_override", False)),
            "needs_review": bool(getattr(track, "needs_review", False)),
            "camelot": str(getattr(track, "camelot", "8A")),
            "energy": float(getattr(track, "energy", 0.0) or 0.0),
            "energy_score": None,
            "duration_beats": int(getattr(track, "duration_beats", 0) or 0),
            "entry_beat": int(getattr(slot, "entry_beat", 0) or 0),
            "exit_beat": int(getattr(slot, "exit_beat", 0) or 0),
            "approved": bool(getattr(slot, "approved", False)),
            "envelope": list(getattr(track, "envelope", ()) or ()),
            "segments": [],
            "break_anchors": [],
            "mix_in_beat": None,
            "mix_out_start_beat": None,
            "mix_out_end_beat": None,
            "mix_in_bar": None,
            "mix_in_end_bar": None,
            "b_break_bar": None,
            "mix_out_start_bar": None,
            "mix_out_end_bar": None,
            "mix_in_window": None,
            "mix_out_window": None,
            "sync_offset_ms": None,
            "sync_offset_samples": None,
            "sync_telemetry": None,
            "capped_by_break": False,
            "length_delta_bars": 0.0,
            "break_stop_bar": None,
            "anchor_kind": None,
            "exit_kind": None,
            "downbeat_sample": downbeat_sample,
            "mix_in_sample": None,
            "degraded": True,
        }

    @staticmethod
    def _serialize_slot_payload(
        slot: PlanSlot, track: TrackAnalysis, bar_beats: float = 4.0
    ) -> SlotPayload:
        cond: MixConditioning | None = slot.conditioning
        anchor_bpm = validated_anchor_bpm(track.bpm, track.bpm_inter_kick)
        downbeat_sample = anchor_sample_for_beat(0.0, anchor_bpm, AUDIO_SAMPLE_RATE)
        mix_in_sample = (
            anchor_sample_for_beat(cond.anchor_beat, anchor_bpm, AUDIO_SAMPLE_RATE)
            if cond is not None
            else None
        )
        if cond:
            total_bars = max(1, track.duration_beats // int(bar_beats))
            kick_p50 = None
            if track.kick_energy_by_bar:
                sorted_k = sorted(track.kick_energy_by_bar)
                kick_p50 = round(sorted_k[len(sorted_k) // 2], 4)
            _LOGGER.info(
                "Slot %d (%s): total_bars=%d kick_rms_p50=%s "
                "MIX_IN=[%.2f, %.2f] (%s, b_brk=%s) MIX_OUT=[%.2f, %.2f] (%s, a_brk=%s)",
                slot.index,
                track.path.name,
                total_bars,
                kick_p50,
                cond.anchor_beat / bar_beats,
                (cond.mix_in_end_beat or cond.anchor_beat) / bar_beats,
                cond.mix_in_stop_reason.value,
                cond.mix_in_break_bar,
                cond.exit_start_beat / bar_beats,
                cond.exit_end_beat / bar_beats,
                cond.mix_out_stop_reason.value,
                cond.break_stop_bar,
            )
        return {
            "index": slot.index,
            "path": str(track.path),
            "title": track.path.name,
            "bpm": track.bpm,
            "bpm_cached": track.bpm_cached,
            "bpm_tag": track.bpm_tag,
            "bpm_inter_kick": track.bpm_inter_kick,
            "bpm_raw": track.bpm_raw if track.bpm_raw is not None else track.bpm,
            "key_raw": str(track.key_raw if track.key_raw is not None else track.camelot),
            "bpm_source": track.bpm_source.value,
            "key_source": track.key_source.value,
            "bpm_confidence": track.bpm_confidence,
            "key_confidence": track.key_confidence,
            "manual_override": track.manual_override,
            "needs_review": track.needs_review,
            "camelot": str(track.camelot),
            "energy": track.energy,
            "energy_score": (
                None
                if track.energy_score is None
                else {
                    "low": track.energy_score.low,
                    "transients": track.energy_score.transients,
                    "high": track.energy_score.high,
                    "dynamics": track.energy_score.dynamics,
                    "energy_score": track.energy_score.energy_score,
                }
            ),
            "duration_beats": track.duration_beats,
            "entry_beat": slot.entry_beat,
            "exit_beat": slot.exit_beat,
            "approved": slot.approved,
            "envelope": list(track.envelope),
            "segments": [
                {
                    "kind": segment.kind.value,
                    "start_beat": segment.start_beat,
                    "end_beat": segment.end_beat,
                }
                for segment in track.segments
            ],
            "break_anchors": list(track.break_anchors_beats or []),
            "mix_in_beat": cond.anchor_beat if cond is not None else None,
            "mix_out_start_beat": cond.exit_start_beat if cond is not None else None,
            "mix_out_end_beat": cond.exit_end_beat if cond is not None else None,
            "mix_in_bar": round(cond.anchor_beat / bar_beats, 2) if cond is not None else None,
            "mix_in_end_bar": (
                cond.mix_in_window(int(bar_beats)).end_bar if cond is not None else None
            ),
            "b_break_bar": cond.mix_in_break_bar if cond is not None else None,
            "mix_out_start_bar": (
                round(cond.exit_start_beat / bar_beats, 2) if cond is not None else None
            ),
            "mix_out_end_bar": (
                round(cond.exit_end_beat / bar_beats, 2) if cond is not None else None
            ),
            "mix_in_window": (
                None
                if cond is None
                else {
                    "start_bar": cond.mix_in_window(int(bar_beats)).start_bar,
                    "end_bar": cond.mix_in_window(int(bar_beats)).end_bar,
                    "bars": cond.mix_in_window(int(bar_beats)).bars,
                    "stop_reason": cond.mix_in_window(int(bar_beats)).stop_reason.value,
                }
            ),
            "mix_out_window": (
                None
                if cond is None
                else {
                    "start_bar": cond.mix_out_window(int(bar_beats)).start_bar,
                    "end_bar": cond.mix_out_window(int(bar_beats)).end_bar,
                    "bars": cond.mix_out_window(int(bar_beats)).bars,
                    "stop_reason": cond.mix_out_window(int(bar_beats)).stop_reason.value,
                }
            ),
            "sync_offset_ms": cond.sync_offset_ms if cond is not None else None,
            "sync_offset_samples": cond.sync_offset_samples if cond is not None else None,
            "sync_telemetry": (
                None
                if cond is None
                else _sync_telemetry_payload(track.bpm, cond, int(bar_beats))
            ),
            "capped_by_break": cond.capped_by_break if cond is not None else False,
            "length_delta_bars": cond.length_delta_bars if cond is not None else 0.0,
            "break_stop_bar": cond.break_stop_bar if cond is not None else None,
            "anchor_kind": cond.anchor_kind.value if cond is not None else None,
            "exit_kind": cond.exit_kind.value if cond is not None else None,
            "downbeat_sample": downbeat_sample,
            "mix_in_sample": mix_in_sample,
            "degraded": False,
        }

    @staticmethod
    def _collect_audio_paths(paths: list[str]) -> tuple[Path, ...]:
        collected: list[Path] = []
        for raw_path in paths:
            path = Path(raw_path)
            if not path.exists():
                raise DomainError(f"la ruta no existe: {path}")
            if path.is_file():
                if path.suffix.casefold() in AUDIO_EXTENSIONS:
                    collected.append(path.resolve())
                continue
            if path.is_dir():
                collected.extend(
                    item.resolve()
                    for item in sorted(path.rglob("*"))
                    if item.is_file() and item.suffix.casefold() in AUDIO_EXTENSIONS
                )
        unique_paths = tuple(dict.fromkeys(collected))
        if not unique_paths:
            raise DomainError("no se encontraron archivos de audio en las rutas indicadas")
        return unique_paths


def run_ui(cfg: MixerConfig) -> None:
    """Abre la ventana nativa WebView2 y garantiza el cierre del audio."""
    if getattr(sys, "frozen", False):
        # En PyInstaller, los archivos están en sys._MEIPASS
        base_path = Path(sys._MEIPASS)  # type: ignore[attr-defined]
        assets = base_path / "dj_automix" / "infrastructure" / "ui" / "web"
    else:
        assets = Path(__file__).with_name("web")

    api = WebViewApi(cfg)
    window = webview.create_window(
        "Trelew Deck Open Source",
        url=(assets / "index.html").resolve().as_uri(),
        js_api=api,
        width=_WINDOW_SIZE[0],
        height=_WINDOW_SIZE[1],
        min_size=_MIN_WINDOW_SIZE,
        maximized=True,
        background_color="#111317",
    )
    if window is None:
        api.close()
        raise OSError("no se pudo crear la ventana de dj_automix")
    api.set_window(window)
    
    # Cerrar splash screen de PyInstaller si existe
    try:
        import pyi_splash  # type: ignore[import-untyped]

        pyi_splash.close()
    except ImportError:
        pass

    try:
        webview.start(gui="edgechromium")
    except webview.WebViewException as exc:
        raise OSError(
            "No se pudo iniciar WebView2. Verifica que Microsoft Edge "
            "WebView2 Runtime esté instalado."
        ) from exc
    finally:
        api.close()


def _mix_payload(values: tuple[float, float, float, float]) -> MixPayload:
    fader, low, mid, high = values
    return {"fader": fader, "low": low, "mid": mid, "high": high}


def _sync_telemetry_payload(
    bpm_native: float, cond: MixConditioning, bar_beats: int
) -> SyncTelemetryPayload:
    # Usar el target_bpm real (BPM del deck saliente A) para exponer clamps y drift reales
    real_target_bpm = (
        cond.target_bpm if cond.target_bpm is not None else bpm_native * cond.tempo_ratio
    )
    telemetry = build_sync_telemetry(
        bpm_native,
        real_target_bpm,
        cond.anchor_seconds,
        sample_rate=AUDIO_SAMPLE_RATE,
        bar_beats=bar_beats,
        offset_ms=cond.sync_offset_ms,
    )
    return {
        "bpm_native": telemetry.bpm_native,
        "bpm_effective": telemetry.bpm_effective,
        "ratio": telemetry.ratio,
        "ratio_requested": telemetry.ratio_requested,
        "ratio_applied": telemetry.ratio_applied,
        "delta_bpm": telemetry.delta_bpm,
        "sync_status": telemetry.sync_status.value,
        "offset_ms": telemetry.offset_ms,
        "sync_offset_samples": telemetry.sync_offset_samples,
        "drift_ms_at_64_bars": telemetry.drift_ms_at_64_bars,
    }


def _energy_profile(value: str) -> EnergyProfile:
    if value == "warmup":
        return "warmup"
    if value == "main":
        return "main"
    if value == "extreme":
        return "extreme"
    if value == "random":
        return "random"
    raise DomainError(f"perfil de energía inválido: {value}")


def _apply_manual_track_metadata(
    track: TrackAnalysis,
    *,
    bpm: float | None,
    key: CamelotKey | None,
) -> TrackAnalysis:
    """Aplica un override manual de BPM/tono preservando la duración física del audio."""
    bpm_value = track.bpm
    bpm_raw = track.bpm_raw if track.bpm_raw is not None else track.bpm
    bpm_source = track.bpm_source
    bpm_confidence = track.bpm_confidence
    duration_beats = track.duration_beats
    segments = track.segments
    breaks = track.break_anchors_beats
    if bpm is not None:
        bpm_value = round(bpm, 2)
        bpm_raw = bpm_value
        bpm_source = MetadataSource.MANUAL
        bpm_confidence = 1.0
        factor = bpm_value / track.bpm if track.bpm > 0 else 1.0
        new_duration = max(1, round(track.duration_beats * factor))
        if new_duration != track.duration_beats:
            duration_beats = new_duration
            segments = _rescale_segments(
                track.segments, track.duration_beats, new_duration
            )
            if breaks is not None:
                scale = new_duration / track.duration_beats
                breaks = tuple(
                    sorted(
                        {
                            min(new_duration - 1, max(0, round(value * scale)))
                            for value in breaks
                        }
                    )
                )
    camelot = track.camelot
    key_raw = track.key_raw if track.key_raw is not None else track.camelot
    key_source = track.key_source
    key_confidence = track.key_confidence
    if key is not None:
        camelot = key
        key_raw = key
        key_source = MetadataSource.MANUAL
        key_confidence = 1.0
    return replace(
        track,
        bpm=bpm_value,
        bpm_raw=bpm_raw,
        camelot=camelot,
        key_raw=key_raw,
        bpm_source=bpm_source,
        key_source=key_source,
        bpm_confidence=bpm_confidence,
        key_confidence=key_confidence,
        manual_override=True,
        needs_review=False,
        duration_beats=duration_beats,
        segments=segments,
        break_anchors_beats=breaks,
    )


def _rescale_segments(
    segments: tuple[Segment, ...], old_duration: int, new_duration: int
) -> tuple[Segment, ...]:
    count = len(segments)
    if count == 0 or new_duration < count or old_duration <= 0:
        return (Segment(SegmentKind.BODY, 0, max(1, new_duration)),)
    scale = new_duration / old_duration
    scaled: list[Segment] = []
    cursor = 0
    for position, segment in enumerate(segments):
        start = cursor
        if position == count - 1:
            end = new_duration
        else:
            remaining = count - position - 1
            raw_end = round(segment.end_beat * scale)
            end = max(start + 1, min(new_duration - remaining, raw_end))
        scaled.append(replace(segment, start_beat=start, end_beat=end))
        cursor = end
    return tuple(scaled)


def _rescale_slot_cues(slot: PlanSlot, updated: TrackAnalysis) -> PlanSlot:
    if updated.duration_beats == slot.track.duration_beats:
        return replace(slot, track=updated)
    scale = updated.duration_beats / max(1, slot.track.duration_beats)
    entry = min(updated.duration_beats - 1, max(0, round(slot.entry_beat * scale)))
    exit_beat = min(
        updated.duration_beats, max(entry + 1, round(slot.exit_beat * scale))
    )
    return replace(slot, track=updated, entry_beat=entry, exit_beat=exit_beat)


_PYTEST_LOG_NAME: Final = f"dj_automix_pytest_{os.getpid()}_{uuid4().hex[:8]}.log"


def _log_file_path() -> Path:
    # Los tests no deben contaminar el log operativo de cabina ni compartir
    # archivo con otras ejecuciones de pytest.
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return Path(gettempdir()) / _PYTEST_LOG_NAME
    return paths.ensure_data_dir() / _LOG_FILE_NAME


def _log_import_error() -> Path:
    log_path = _log_file_path()
    handler = logging.FileHandler(log_path, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    try:
        _LOGGER.addHandler(handler)
        _LOGGER.exception("Error al importar audio")
    finally:
        _LOGGER.removeHandler(handler)
        handler.close()
    return log_path
