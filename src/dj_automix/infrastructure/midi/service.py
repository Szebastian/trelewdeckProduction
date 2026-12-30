"""Orquestador de MIDI USB, perfiles, aprendizaje (Learn) y prácticas."""
from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from threading import RLock
from typing import Any

from dj_automix.domain.models import (
    COMMAND_TO_MIDI_PARAM,
    DEFAULT_KEYBOARD_BINDINGS,
    DomainError,
    KeyboardBinding,
    MidiEvent,
    MidiMapping,
    MidiMappingEntry,
    MidiMarker,
    MidiParam,
    MidiProfile,
    MixerConfig,
    midi_norm_to_pitch_pct,
    unified_command_for,
)
from dj_automix.infrastructure.midi.controller import MidoMidiController
from dj_automix.infrastructure.midi.profiles import JsonMidiProfileStore, profile_to_dict
from dj_automix.infrastructure.midi.recorder import (
    JsonlMidiRecorder,
    list_midi_sessions,
    read_session_meta,
    set_midi_session_reference,
)

DEFAULT_PROFILE_NAME = "Default"
DEFAULT_EQ_DEADZONE = 0.04
DEFAULT_PITCH_DEADZONE = 0.03

MixCallback = Callable[[MidiParam, float], None]
MarkerCallback = Callable[[MidiMarker], None]
ClockProvider = Callable[[], dict[str, Any]]


def _is_center_detent_param(param: MidiParam | None) -> bool:
    return param in (
        MidiParam.EQ_LOW_A,
        MidiParam.EQ_LOW_B,
        MidiParam.EQ_MID_A,
        MidiParam.EQ_MID_B,
        MidiParam.EQ_HIGH_A,
        MidiParam.EQ_HIGH_B,
        MidiParam.PITCH_A,
        MidiParam.PITCH_B,
    )


def _target_key(entry: MidiMappingEntry) -> tuple[str, str]:
    if entry.param is not None:
        return ("param", entry.param.value)
    if entry.marker is not None:
        return ("marker", entry.marker.value)
    return ("", "")


def _target_label(entry: MidiMappingEntry) -> str:
    labels = {
        "fader_a": "Deck A · Volumen",
        "fader_b": "Deck B · Volumen",
        "eq_low_a": "Deck A · Graves (LOW)",
        "eq_low_b": "Deck B · Graves (LOW)",
        "eq_mid_a": "Deck A · Medios (MID)",
        "eq_mid_b": "Deck B · Medios (MID)",
        "eq_high_a": "Deck A · Agudos (HIGH)",
        "eq_high_b": "Deck B · Agudos (HIGH)",
        "pitch_a": "Deck A · Pitch / Velocidad",
        "pitch_b": "Deck B · Pitch / Velocidad",
        "REC_TOGGLE": "Grabar",
        "PAUSE_TOGGLE": "Pausar",
        "MARK_IN": "Marcar entrada",
        "SWAP_LOW": "Swap graves",
        "MARK_OUT": "Marcar salida",
    }
    _, key = _target_key(entry)
    return labels.get(key, key)


class MidiService:
    """Capa de servicio thread-safe para MIDI USB en la UI local."""

    def __init__(
        self,
        *,
        profiles_dir: Path,
        sessions_dir: Path,
        cfg: MixerConfig,
        controller: MidoMidiController | None = None,
        on_param: MixCallback | None = None,
        on_marker: MarkerCallback | None = None,
        clock_provider: ClockProvider | None = None,
    ) -> None:
        self._cfg = cfg
        self._controller = controller or MidoMidiController()
        self._profiles = JsonMidiProfileStore(profiles_dir)
        self._sessions_dir = sessions_dir
        self._sessions_dir.mkdir(parents=True, exist_ok=True)
        self._recorder = JsonlMidiRecorder()
        self._on_param = on_param
        self._on_marker = on_marker
        self._clock_provider = clock_provider
        self._lock = RLock()

        self._active_profile_name = DEFAULT_PROFILE_NAME
        self._mapping = MidiMapping(())
        self._keyboard_bindings: tuple[KeyboardBinding, ...] = DEFAULT_KEYBOARD_BINDINGS
        self._preferred_device = ""
        self._learning_target: tuple[str, str] | None = None
        self._pending_conflict: dict[str, object] | None = None
        self._last_raw_event: dict[str, object] | None = None
        self._live_values: dict[str, float] = {
            MidiParam.FADER_A.value: 1.0,
            MidiParam.FADER_B.value: 0.0,
            MidiParam.EQ_LOW_A.value: 0.5,
            MidiParam.EQ_LOW_B.value: 0.5,
            MidiParam.EQ_MID_A.value: 0.5,
            MidiParam.EQ_MID_B.value: 0.5,
            MidiParam.EQ_HIGH_A.value: 0.5,
            MidiParam.EQ_HIGH_B.value: 0.5,
            MidiParam.PITCH_A.value: 0.5,
            MidiParam.PITCH_B.value: 0.5,
        }
        self._pitch_pct: dict[str, float] = {"A": 0.0, "B": 0.0}
        self._last_session_id = ""
        self._controller.set_monitor_callback(self._on_raw_monitor)

        # Cargar último perfil existente si está disponible
        existing = self._profiles.list_profiles()
        if existing:
            self._active_profile_name = existing[0].name
            self._mapping = existing[0].mapping
            self._keyboard_bindings = existing[0].keyboard_bindings
            self._preferred_device = existing[0].device_name

    @property
    def controller(self) -> MidoMidiController:
        return self._controller

    @property
    def mapping(self) -> MidiMapping:
        with self._lock:
            return self._mapping

    @property
    def pitch_pct(self) -> dict[str, float]:
        with self._lock:
            return dict(self._pitch_pct)

    def list_devices(self) -> list[str]:
        return list(self._controller.list_devices())

    def connect(self, device_name: str) -> dict[str, object]:
        with self._lock:
            self._preferred_device = device_name.strip()
            mapping = self._mapping
        self._controller.open_device(device_name, mapping, self._on_mapped_event)
        return self.get_state()

    def disconnect(self) -> dict[str, object]:
        self._controller.close()
        return self.get_state()

    def reconnect(self) -> dict[str, object]:
        with self._lock:
            target = self._preferred_device or self._controller.device_name
            mapping = self._mapping
        if not target:
            devices = self._controller.list_devices()
            if devices:
                target = devices[0]
        if target:
            self._preferred_device = target
            self._controller.open_device(target, mapping, self._on_mapped_event)
        return self.get_state()

    def start_learn(self, target_kind: str, target_key: str) -> dict[str, object]:
        kind = target_kind.strip().lower()
        if kind not in ("param", "marker"):
            raise DomainError("tipo de destino MIDI inválido")
        # Validar que el enum exista
        if kind == "param":
            MidiParam(target_key)
        else:
            MidiMarker(target_key)
        with self._lock:
            self._learning_target = (kind, target_key)
            self._pending_conflict = None
        self._controller.start_learn(self._on_learn_captured)
        return self.get_state()

    def cancel_learn(self) -> dict[str, object]:
        with self._lock:
            self._learning_target = None
            self._pending_conflict = None
        self._controller.cancel_learn()
        return self.get_state()

    def _on_raw_monitor(
        self, channel: int, control: int, msg_type: str, raw_norm: float
    ) -> None:
        with self._lock:
            self._last_raw_event = {
                "channel": channel,
                "control": control,
                "msg_type": msg_type,
                "value_norm": round(raw_norm, 4),
            }

    def _on_learn_captured(
        self, channel: int, control: int, msg_type: str, _raw_norm: float
    ) -> None:
        with self._lock:
            target = self._learning_target
            self._learning_target = None
            if target is None:
                return
            kind, key = target
            param = MidiParam(key) if kind == "param" else None
            marker = MidiMarker(key) if kind == "marker" else None
            detent = _is_center_detent_param(param)
            deadzone = (
                DEFAULT_PITCH_DEADZONE
                if param in (MidiParam.PITCH_A, MidiParam.PITCH_B)
                else (DEFAULT_EQ_DEADZONE if detent else 0.0)
            )
            candidate = MidiMappingEntry(
                channel=channel,
                control=control,
                param=param,
                marker=marker,
                msg_type=msg_type,
                inverted=False,
                deadzone=deadzone,
                detent_center=detent,
            )
            conflicts = self._mapping.find_conflicts(candidate)
            if conflicts:
                self._pending_conflict = {
                    "candidate": {
                        "channel": channel,
                        "control": control,
                        "msg_type": msg_type,
                        "param": param.value if param else None,
                        "marker": marker.value if marker else None,
                        "inverted": False,
                        "deadzone": deadzone,
                        "detent_center": detent,
                    },
                    "conflict_label": _target_label(conflicts[0]),
                    "target_label": _target_label(candidate),
                }
                return
            self._mapping = self._mapping.with_entry(candidate, replace_conflicts=True)
            self._controller.set_mapping(self._mapping)

    def resolve_conflict(self, accept_replace: bool) -> dict[str, object]:
        with self._lock:
            pending = self._pending_conflict
            self._pending_conflict = None
            if accept_replace and pending is not None:
                raw = pending.get("candidate")
                if isinstance(raw, dict):
                    param = MidiParam(str(raw["param"])) if raw.get("param") else None
                    marker = MidiMarker(str(raw["marker"])) if raw.get("marker") else None
                    entry = MidiMappingEntry(
                        channel=int(raw["channel"]),
                        control=int(raw["control"]),
                        param=param,
                        marker=marker,
                        msg_type=str(raw.get("msg_type") or "cc"),
                        inverted=bool(raw.get("inverted", False)),
                        deadzone=float(raw.get("deadzone", 0.0)),
                        detent_center=bool(raw.get("detent_center", False)),
                    )
                    self._mapping = self._mapping.with_entry(entry, replace_conflicts=True)
                    self._controller.set_mapping(self._mapping)
        return self.get_state()

    def clear_target(self, target_kind: str, target_key: str) -> dict[str, object]:
        with self._lock:
            if target_kind == "param":
                self._mapping = self._mapping.without_target(param=MidiParam(target_key))
            elif target_kind == "marker":
                self._mapping = self._mapping.without_target(marker=MidiMarker(target_key))
            self._controller.set_mapping(self._mapping)
        return self.get_state()

    def update_entry_options(
        self,
        target_kind: str,
        target_key: str,
        *,
        inverted: bool | None = None,
        deadzone: float | None = None,
        detent_center: bool | None = None,
    ) -> dict[str, object]:
        with self._lock:
            updated: list[MidiMappingEntry] = []
            for entry in self._mapping.entries:
                kind, key = _target_key(entry)
                if kind == target_kind and key == target_key:
                    updated.append(
                        MidiMappingEntry(
                            channel=entry.channel,
                            control=entry.control,
                            param=entry.param,
                            marker=entry.marker,
                            msg_type=entry.msg_type,
                            inverted=entry.inverted if inverted is None else bool(inverted),
                            deadzone=entry.deadzone if deadzone is None else float(deadzone),
                            detent_center=(
                                entry.detent_center
                                if detent_center is None
                                else bool(detent_center)
                            ),
                        )
                    )
                else:
                    updated.append(entry)
            self._mapping = MidiMapping(tuple(updated))
            self._controller.set_mapping(self._mapping)
        return self.get_state()

    def _on_mapped_event(
        self,
        param: MidiParam | None,
        marker: MidiMarker | None,
        value: float,
        source: str = "midi",
    ) -> None:
        with self._lock:
            if param is not None:
                self._live_values[param.value] = round(value, 4)
                if param == MidiParam.PITCH_A:
                    self._pitch_pct["A"] = midi_norm_to_pitch_pct(value)
                elif param == MidiParam.PITCH_B:
                    self._pitch_pct["B"] = midi_norm_to_pitch_pct(value)
            recording = self._recorder.is_recording

        if recording:
            self._record_event(param, marker, value, source=source)

        if param is not None and self._on_param is not None:
            self._on_param(param, value)
        elif marker is not None and value > 0.5 and self._on_marker is not None:
            self._on_marker(marker)

    def dispatch_command(
        self,
        command: str,
        value_norm: float,
        *,
        source: str = "keyboard",
        marker: str | None = None,
    ) -> dict[str, object]:
        """Bus unificado MIDI USB + Teclado sobre el mismo motor y JSONL."""
        if source not in ("midi", "keyboard"):
            raise DomainError(f"fuente inválida: {source}")
        clamped = max(0.0, min(1.0, float(value_norm)))
        if command == "recorder.marker" and marker:
            m = MidiMarker(marker)
            self._on_mapped_event(None, m, 1.0, source=source)
            return self.get_state()
        param = COMMAND_TO_MIDI_PARAM.get(command)
        if param is None:
            raise DomainError(f"comando de cabina desconocido: {command}")
        self._on_mapped_event(param, None, clamped, source=source)
        return self.get_state()

    def update_keyboard_binding(
        self,
        command: str,
        action: str,
        new_key: str,
        *,
        marker: str | None = None,
    ) -> dict[str, object]:
        clean_key = new_key.strip()
        if not clean_key:
            raise DomainError("la tecla asignada no puede estar vacía")
        with self._lock:
            kept: list[KeyboardBinding] = []
            for kb in self._keyboard_bindings:
                same_target = (
                    kb.command == command
                    and kb.action == action
                    and kb.marker == marker
                )
                same_key = kb.key == clean_key
                if same_target or same_key:
                    continue
                kept.append(kb)
            kept.append(KeyboardBinding(command, action, clean_key, marker=marker))
            self._keyboard_bindings = tuple(kept)
        return self.get_state()

    def reset_keyboard_bindings(self) -> dict[str, object]:
        with self._lock:
            self._keyboard_bindings = DEFAULT_KEYBOARD_BINDINGS
        return self.get_state()

    def _record_event(
        self,
        param: MidiParam | None,
        marker: MidiMarker | None,
        value: float,
        *,
        source: str = "midi",
    ) -> None:
        clock = self._clock_provider() if self._clock_provider is not None else {}
        deck = "B" if (param is not None and param.value.endswith("_b")) else "A"
        value_db: float | None = None
        if param in (
            MidiParam.EQ_LOW_A,
            MidiParam.EQ_LOW_B,
            MidiParam.EQ_MID_A,
            MidiParam.EQ_MID_B,
            MidiParam.EQ_HIGH_A,
            MidiParam.EQ_HIGH_B,
        ):
            value_db = round(self._cfg.band_gain_db(value), 2)
        event = MidiEvent(
            timestamp_ms=int(datetime.now(UTC).timestamp() * 1000),
            bar=int(clock.get("bar", 1)),
            beat=int(clock.get("beat", 0)),
            sample_a=int(clock.get("sample_a", 0)),
            sample_b=int(clock.get("sample_b", 0)),
            deck=deck,
            param=param,
            value_norm=round(value, 4),
            value_db=value_db,
            marker=marker,
            track_pair_hash=str(clock.get("track_pair_hash", "")),
            source=source,
            command=unified_command_for(param, marker),
        )
        self._recorder.record(event)

    # --- Perfiles ---
    def save_profile(self, name: str) -> dict[str, object]:
        with self._lock:
            profile = MidiProfile(
                name=name,
                mapping=self._mapping,
                device_name=self._controller.device_name or self._preferred_device,
                keyboard_bindings=self._keyboard_bindings,
            )
            self._profiles.save_profile(profile)
            self._active_profile_name = profile.name.strip() or DEFAULT_PROFILE_NAME
        return self.get_state()

    def load_profile(self, name: str) -> dict[str, object]:
        profile = self._profiles.load_profile(name)
        with self._lock:
            self._active_profile_name = profile.name
            self._mapping = profile.mapping
            self._keyboard_bindings = profile.keyboard_bindings
            if profile.device_name:
                self._preferred_device = profile.device_name
            self._controller.set_mapping(self._mapping)
        return self.get_state()

    def rename_profile(self, old_name: str, new_name: str) -> dict[str, object]:
        renamed = self._profiles.rename_profile(old_name, new_name)
        with self._lock:
            if self._active_profile_name == old_name:
                self._active_profile_name = renamed.name
        return self.get_state()

    def duplicate_profile(self, name: str, new_name: str) -> dict[str, object]:
        self._profiles.duplicate_profile(name, new_name)
        return self.get_state()

    def delete_profile(self, name: str) -> dict[str, object]:
        self._profiles.delete_profile(name)
        return self.get_state()

    def export_profile(self, name: str, destination: Path) -> Path:
        return self._profiles.export_profile(name, destination)

    def import_profile(self, source: Path) -> dict[str, object]:
        profile = self._profiles.import_profile(source)
        with self._lock:
            self._active_profile_name = profile.name
            self._mapping = profile.mapping
            self._keyboard_bindings = profile.keyboard_bindings
            self._controller.set_mapping(self._mapping)
        return self.get_state()

    # --- Prácticas / Sesiones ---
    def toggle_session_recording(self) -> dict[str, object]:
        with self._lock:
            if self._recorder.is_recording:
                self._recorder.stop()
                return self.get_state()
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            session_id = f"practice_{stamp}"
            output_path = self._sessions_dir / f"{session_id}.jsonl"
            clock = self._clock_provider() if self._clock_provider is not None else {}
            self._recorder.start_with_meta(
                output_path,
                name=f"Práctica {datetime.now().strftime('%d/%m %H:%M')}",
                track_pair_hash=str(clock.get("track_pair_hash", "")),
                track_a_name=str(clock.get("track_a_name", "")),
                track_b_name=str(clock.get("track_b_name", "")),
                track_a_hash=str(clock.get("track_a_hash", "")),
                track_b_hash=str(clock.get("track_b_hash", "")),
            )
            self._last_session_id = session_id
        return self.get_state()

    def load_session(
        self, session_id: str, *, available_track_hashes: set[str] | None = None
    ) -> dict[str, object]:
        session_path = self._sessions_dir / f"{session_id}.jsonl"
        if not session_path.is_file():
            raise DomainError(f"no existe la práctica '{session_id}'")
        meta = read_session_meta(session_path, available_track_hashes=available_track_hashes)
        events = self._recorder.load_session(session_path)
        return {
            "meta": {
                "session_id": meta.session_id,
                "name": meta.name,
                "path": meta.path,
                "created_at": meta.created_at,
                "event_count": meta.event_count,
                "duration_sec": meta.duration_sec,
                "track_a_name": meta.track_a_name,
                "track_b_name": meta.track_b_name,
                "markers": list(meta.markers),
                "is_reference": meta.is_reference,
                "missing_tracks": meta.missing_tracks,
            },
            "events": [
                {
                    "timestamp_ms": e.timestamp_ms,
                    "bar": e.bar,
                    "beat": e.beat,
                    "deck": e.deck,
                    "param": e.param.value if e.param else None,
                    "marker": e.marker.value if e.marker else None,
                    "value_norm": e.value_norm,
                    "value_db": e.value_db,
                    "source": e.source,
                    "command": e.command,
                }
                for e in events
            ],
        }

    def set_session_reference(self, session_id: str, is_reference: bool) -> dict[str, object]:
        set_midi_session_reference(self._sessions_dir, session_id, is_reference)
        return self.get_state()

    def get_state(self, *, available_track_hashes: set[str] | None = None) -> dict[str, object]:
        devices = self.list_devices()
        profiles = [profile_to_dict(p) for p in self._profiles.list_profiles()]
        sessions = [
            {
                "session_id": s.session_id,
                "name": s.name,
                "path": s.path,
                "created_at": s.created_at,
                "event_count": s.event_count,
                "duration_sec": s.duration_sec,
                "track_a_name": s.track_a_name,
                "track_b_name": s.track_b_name,
                "markers": list(s.markers),
                "is_reference": s.is_reference,
                "missing_tracks": s.missing_tracks,
            }
            for s in list_midi_sessions(
                self._sessions_dir, available_track_hashes=available_track_hashes
            )
        ]
        with self._lock:
            entries = [
                {
                    "channel": e.channel,
                    "control": e.control,
                    "param": e.param.value if e.param else None,
                    "marker": e.marker.value if e.marker else None,
                    "msg_type": e.msg_type,
                    "inverted": e.inverted,
                    "deadzone": round(e.deadzone, 4),
                    "detent_center": e.detent_center,
                }
                for e in self._mapping.entries
            ]
            learn = (
                {"kind": self._learning_target[0], "key": self._learning_target[1]}
                if self._learning_target is not None
                else None
            )
            hw_status = self._controller.status
            input_mode = (
                "midi"
                if hw_status == "connected"
                else ("busy" if hw_status in ("busy", "error") else "keyboard")
            )
            return {
                "status": hw_status,
                "input_mode": input_mode,
                "device_name": self._controller.device_name or self._preferred_device,
                "devices": devices,
                "last_error": self._controller.last_error,
                "active_profile": self._active_profile_name,
                "profiles": profiles,
                "entries": entries,
                "keyboard_bindings": [
                    {
                        "command": kb.command,
                        "action": kb.action,
                        "key": kb.key,
                        "marker": kb.marker,
                    }
                    for kb in self._keyboard_bindings
                ],
                "learning": learn,
                "pending_conflict": self._pending_conflict,
                "last_raw_event": self._last_raw_event,
                "live_values": dict(self._live_values),
                "pitch_pct": dict(self._pitch_pct),
                "recording": self._recorder.is_recording,
                "recording_events": self._recorder.event_count,
                "last_session_id": self._last_session_id,
                "sessions": sessions,
            }

    def close(self) -> None:
        self._recorder.stop()
        self._controller.close()
