from __future__ import annotations

from pathlib import Path

from dj_automix.domain.models import (
    MidiEvent,
    MidiMapping,
    MidiMappingEntry,
    MidiMarker,
    MidiParam,
)
from dj_automix.infrastructure.midi.controller import MidoMidiController
from dj_automix.infrastructure.midi.recorder import JsonlMidiRecorder


def test_jsonl_recorder_roundtrip(tmp_path: Path) -> None:
    recorder = JsonlMidiRecorder()
    output_path = tmp_path / "session.jsonl"

    event = MidiEvent(
        timestamp_ms=1000,
        bar=1,
        beat=4,
        sample_a=44100,
        sample_b=0,
        deck="A",
        param=MidiParam.FADER_A,
        value_norm=0.5,
        track_pair_hash="test_hash",
    )

    recorder.start(output_path)
    recorder.record(event)
    recorder.stop()

    loaded = recorder.load_session(output_path)
    assert len(loaded) == 1
    assert loaded[0].timestamp_ms == 1000
    assert loaded[0].param == MidiParam.FADER_A
    assert loaded[0].value_norm == 0.5
    assert loaded[0].track_pair_hash == "test_hash"


def test_midi_mapping() -> None:
    mapping = MidiMapping(
        (
            MidiMappingEntry(channel=0, control=7, param=MidiParam.FADER_A),
            MidiMappingEntry(channel=0, control=60, marker=MidiMarker.MARK_IN),
        )
    )

    assert mapping.find_param(0, 7) == MidiParam.FADER_A
    assert mapping.find_param(0, 8) is None
    assert mapping.find_marker(0, 60) == MidiMarker.MARK_IN
    assert mapping.find_marker(0, 61) is None


def test_mido_controller_no_hardware() -> None:
    controller = MidoMidiController()
    # No debe fallar aunque no haya backend MIDI instalado o hardware conectado
    devices = controller.list_devices()
    assert isinstance(devices, tuple)


def test_jsonl_recorder_ignores_corrupt_lines(tmp_path: Path) -> None:
    output_path = tmp_path / "corrupt.jsonl"
    output_path.write_text('{"timestamp_ms": 1000, "bar": 1}\nINVALID\n{}', encoding="utf-8")

    recorder = JsonlMidiRecorder()
    loaded = recorder.load_session(output_path)
    # Solo la primera línea es parcialmente válida pero le faltan campos obligatorios para MidiEvent
    # MidiEvent.__post_init__ lanzará error si no tiene param o marker.
    # Así que cargará 0 eventos.
    assert len(loaded) == 0
