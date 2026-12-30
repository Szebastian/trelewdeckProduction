from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from dj_automix.domain.models import (
    MidiEvent,
    MidiMapping,
    MidiMappingEntry,
    MidiMarker,
    MidiParam,
    MidiProfile,
    MixerConfig,
    midi_norm_to_pitch_pct,
    normalize_midi_value,
)
from dj_automix.infrastructure.midi.controller import MidoMidiController
from dj_automix.infrastructure.midi.profiles import JsonMidiProfileStore
from dj_automix.infrastructure.midi.recorder import JsonlMidiRecorder, read_session_meta
from dj_automix.infrastructure.midi.service import MidiService


def test_midi_modal_markup_and_wiring_exist() -> None:
    root = Path(__file__).resolve().parents[2]
    html = (root / "src/dj_automix/infrastructure/ui/web/index.html").read_text(encoding="utf-8")
    js = (root / "src/dj_automix/infrastructure/ui/web/app.js").read_text(encoding="utf-8")

    for token in (
        'id="midi-open"',
        'id="midi-status-dot"',
        'id="midi-dialog"',
        'id="midi-close"',
        'data-midi-tab="map"',
        'data-midi-tab="profiles"',
        'data-midi-tab="sessions"',
        'id="midi-device-select"',
        'id="midi-reconnect-btn"',
        'id="midi-conflict-bar"',
        'id="midi-session-rec-btn"',
    ):
        assert token in html, f"Falta {token} en index.html"

    for token in (
        "function openMidiModal()",
        "function closeMidiModal()",
        "function bindMidiModal()",
        "pitch_a",
        "pitch_b",
        "REC_TOGGLE",
        "PAUSE_TOGGLE",
        "MARK_IN",
        "SWAP_LOW",
        "MARK_OUT",
    ):
        assert token in js, f"Falta {token} en app.js"


def test_midi_pitch_eq_fader_inversion_and_center_detent() -> None:
    # Detent central para EQ (0.0 dB) y Pitch (0.0%)
    assert normalize_midi_value(0.51, deadzone=0.04, detent_center=True) == 0.5
    assert normalize_midi_value(0.47, deadzone=0.04, detent_center=True) == 0.5
    assert midi_norm_to_pitch_pct(0.5) == 0.0
    assert midi_norm_to_pitch_pct(1.0) == 8.0
    assert midi_norm_to_pitch_pct(0.0) == -8.0

    # Polaridad invertida
    assert normalize_midi_value(0.2, inverted=True) == 0.8
    assert normalize_midi_value(1.0, inverted=True) == 0.0

    entry = MidiMappingEntry(
        channel=0,
        control=10,
        param=MidiParam.PITCH_A,
        inverted=True,
        deadzone=0.04,
        detent_center=True,
    )
    assert entry.apply_conditioning(0.52) == 0.5
    assert entry.apply_conditioning(0.0) == 1.0


def test_midi_windows_busy_and_absent_ports_non_blocking() -> None:
    ctrl = MidoMidiController()
    with patch(
        "dj_automix.infrastructure.midi.controller.mido.open_input",
        side_effect=OSError("Device already in use / busy (winmm error)"),
    ):
        ctrl.open_device("DDJ-400 0", MidiMapping(()), lambda _p, _m, _v: None)
    assert ctrl.status == "busy"
    assert "busy" in ctrl.last_error.lower()

    ctrl.open_device("", MidiMapping(()), lambda _p, _m, _v: None)
    next_status: str = ctrl.status
    assert next_status == "disconnected"


def test_midi_learn_conflict_and_profile_crud(tmp_path: Path) -> None:
    service = MidiService(
        profiles_dir=tmp_path / "profiles",
        sessions_dir=tmp_path / "sessions",
        cfg=MixerConfig(),
    )
    # Asignar FADER_A a CC 7 Ch 0
    service.start_learn("param", "fader_a")
    service._on_learn_captured(0, 7, "cc", 0.5)  # noqa: SLF001
    assert service.mapping.find_param(0, 7) == MidiParam.FADER_A

    # Asignar PITCH_A al mismo CC 7 Ch 0 -> detecta conflicto
    service.start_learn("param", "pitch_a")
    service._on_learn_captured(0, 7, "cc", 0.5)  # noqa: SLF001
    st = service.get_state()
    assert st["pending_conflict"] is not None

    # Confirmar reemplazo en 1 clic
    service.resolve_conflict(True)
    assert service.mapping.find_param(0, 7) == MidiParam.PITCH_A

    # Guardar, duplicar, renombrar, exportar, importar y eliminar perfil
    service.save_profile("Mi Controlador")
    store = JsonMidiProfileStore(tmp_path / "profiles")
    loaded = store.load_profile("Mi Controlador")
    assert loaded.mapping.find_param(0, 7) == MidiParam.PITCH_A

    dup = store.duplicate_profile("Mi Controlador", "Copia DDJ")
    assert dup.name == "Copia DDJ"
    renamed = store.rename_profile("Copia DDJ", "DDJ Live")
    assert renamed.name == "DDJ Live"

    export_path = tmp_path / "exports" / "ddj.json"
    store.export_profile("DDJ Live", export_path)
    assert export_path.is_file()

    imported = store.import_profile(export_path)
    assert imported.mapping.find_param(0, 7) == MidiParam.PITCH_A
    store.delete_profile("DDJ Live")
    assert all(p.name != "DDJ Live" for p in store.list_profiles())


def test_midi_session_missing_tracks_loads_in_reference_mode(tmp_path: Path) -> None:
    sessions_dir = tmp_path / "sessions"
    service = MidiService(
        profiles_dir=tmp_path / "profiles",
        sessions_dir=sessions_dir,
        cfg=MixerConfig(),
        clock_provider=lambda: {
            "bar": 16,
            "beat": 64,
            "sample_a": 48000,
            "sample_b": 0,
            "track_pair_hash": "aaa_bbb",
            "track_a_name": "Track A.mp3",
            "track_b_name": "Track B.mp3",
            "track_a_hash": "hash_a_missing",
            "track_b_hash": "hash_b_missing",
        },
    )
    st = service.toggle_session_recording()
    session_id = str(st["last_session_id"])
    assert st["recording"] is True

    service._on_mapped_event(MidiParam.EQ_LOW_A, None, 0.5)  # noqa: SLF001
    service._on_mapped_event(None, MidiMarker.SWAP_LOW, 1.0)  # noqa: SLF001
    service.toggle_session_recording()

    service.set_session_reference(session_id, True)
    data = service.load_session(session_id, available_track_hashes={"other_hash"})
    meta = data["meta"]
    assert isinstance(meta, dict)
    assert meta["missing_tracks"] is True
    assert meta["is_reference"] is True
    assert meta["event_count"] == 2
    assert "SWAP_LOW" in meta["markers"]


def test_profile_and_session_roundtrip_direct(tmp_path: Path) -> None:
    store = JsonMidiProfileStore(tmp_path / "profiles")
    profile = MidiProfile(
        name="Club Set",
        mapping=MidiMapping(
            (MidiMappingEntry(channel=0, control=1, param=MidiParam.PITCH_B, detent_center=True),)
        ),
        device_name="Xone K2",
    )
    store.save_profile(profile)
    reloaded = store.load_profile("Club Set")
    assert reloaded.device_name == "Xone K2"
    assert reloaded.mapping.entries[0].detent_center is True

    rec = JsonlMidiRecorder()
    p = tmp_path / "sessions" / "s1.jsonl"
    rec.start_with_meta(p, name="S1", track_a_hash="h1")
    rec.record(
        MidiEvent(
            timestamp_ms=1000,
            bar=1,
            beat=1,
            sample_a=0,
            sample_b=0,
            deck="A",
            param=MidiParam.PITCH_A,
            value_norm=0.5,
        )
    )
    rec.stop()
    meta = read_session_meta(p, available_track_hashes=set())
    assert meta.missing_tracks is True
    assert meta.event_count == 1


def test_keyboard_only_mode_unified_bus_and_jsonl_source(tmp_path: Path) -> None:
    received: list[tuple[MidiParam, float]] = []
    markers: list[MidiMarker] = []
    service = MidiService(
        profiles_dir=tmp_path / "profiles",
        sessions_dir=tmp_path / "sessions",
        cfg=MixerConfig(),
        on_param=lambda p, v: received.append((p, v)),
        on_marker=markers.append,
        clock_provider=lambda: {
            "bar": 4,
            "beat": 16,
            "sample_a": 48000,
            "sample_b": 0,
            "track_pair_hash": "kb_pair",
            "track_a_name": "A.mp3",
            "track_b_name": "B.mp3",
            "track_a_hash": "ha",
            "track_b_hash": "hb",
        },
    )
    st = service.get_state()
    assert st["input_mode"] == "keyboard"
    assert st["status"] == "disconnected"
    assert len(st["keyboard_bindings"]) >= 20  # type: ignore[arg-type]

    # Grabar práctica SOLO con teclado (sin abrir ningún puerto MIDI)
    rec_st = service.toggle_session_recording()
    session_id = str(rec_st["last_session_id"])
    service.dispatch_command("deck_a.fader", 0.75, source="keyboard")
    service.dispatch_command("deck_a.eq.low", 0.5, source="keyboard")
    service.dispatch_command("deck_b.pitch", 0.5, source="keyboard")
    service.dispatch_command("recorder.marker", 1.0, source="keyboard", marker="SWAP_LOW")
    # También verificar que un evento MIDI entra al mismo bus y JSONL
    service.dispatch_command("deck_b.fader", 0.6, source="midi")
    service.toggle_session_recording()

    assert (MidiParam.FADER_A, 0.75) in received
    assert (MidiParam.PITCH_B, 0.5) in received
    assert (MidiParam.FADER_B, 0.6) in received
    assert MidiMarker.SWAP_LOW in markers

    session_path = tmp_path / "sessions" / f"{session_id}.jsonl"
    events = JsonlMidiRecorder().load_session(session_path)
    assert len(events) == 5
    assert events[0].source == "keyboard"
    assert events[0].command == "deck_a.fader"
    assert events[3].marker == MidiMarker.SWAP_LOW
    assert events[3].command == "recorder.marker"
    assert events[4].source == "midi"
    assert events[4].command == "deck_b.fader"


def test_keyboard_bindings_persist_in_profile_and_slew_suppression_in_ui(tmp_path: Path) -> None:
    service = MidiService(
        profiles_dir=tmp_path / "profiles",
        sessions_dir=tmp_path / "sessions",
        cfg=MixerConfig(),
    )
    service.update_keyboard_binding("deck_a.pitch", "inc", "ArrowUp")
    service.save_profile("Teclado Live")

    store = JsonMidiProfileStore(tmp_path / "profiles")
    reloaded = store.load_profile("Teclado Live")
    assert any(
        kb.command == "deck_a.pitch" and kb.action == "inc" and kb.key == "ArrowUp"
        for kb in reloaded.keyboard_bindings
    )

    root = Path(__file__).resolve().parents[2]
    html = (root / "src/dj_automix/infrastructure/ui/web/index.html").read_text(encoding="utf-8")
    js = (root / "src/dj_automix/infrastructure/ui/web/app.js").read_text(encoding="utf-8")
    assert 'data-midi-tab="keyboard"' in html
    assert 'id="midi-panel-keyboard"' in html
    assert 'id="kb-reset-defaults"' in html
    for token in (
        "function isTypingTarget(",
        "function stepContinuousCommand(",
        "function kbSlewLoop(",
        "KB_SLEW_RATE_FINE",
        "KB_SLEW_RATE_NORMAL",
        "KB_CENTER_SNAP",
        'if (isTypingTarget(e.target)) return;',
        'dispatch_control_command',
    ):
        assert token in js, f"Falta {token} en app.js"
