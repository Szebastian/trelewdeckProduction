"""Tests unitarios para MasterRecorder (WAV PCM16 + sidecar JSONL)."""
from __future__ import annotations

import json
import wave
from pathlib import Path

import numpy as np
import pytest

from dj_automix.infrastructure.audio.master_recorder import MasterRecorder


def test_master_recorder_lifecycle_wav_header_and_sidecar(tmp_path: Path) -> None:
    recorder = MasterRecorder(sample_rate=48_000, channels=2)
    assert recorder.is_recording is False

    started = recorder.start(
        tmp_path,
        stem="audit_mix",
        metadata={
            "deck_a": "a.mp3",
            "deck_b": "b.mp3",
            "sync_status": "SYNC_LOCKED",
            "capped_by_break": False,
            "length_delta_bars": 0.0,
        },
    )
    assert started.recording is True
    assert (tmp_path / "audit_mix.wav.part").is_file()
    assert (tmp_path / "audit_mix.jsonl.part").is_file()
    assert not (tmp_path / "audit_mix.wav").exists()
    assert not (tmp_path / "audit_mix.jsonl").exists()

    block = np.full((1024, 2), 0.25, dtype=np.float32)
    recorder.write_block(block)
    recorder.record_event(
        {
            "event": "mix_update",
            "channel": "A",
            "fader": 1.0,
            "low_db": -60.0,
            "mid_db": 0.0,
            "high_db": 0.0,
            "low_kill": True,
            "mid_kill": False,
            "high_kill": False,
        }
    )
    recorder.write_block(block)

    stopped = recorder.stop()
    assert stopped.recording is False
    assert stopped.frames_written == 2048
    assert stopped.bytes_written == 2048 * 2 * 2
    assert stopped.duration_seconds == pytest.approx(2048 / 48_000, abs=0.01)

    wav_path = tmp_path / "audit_mix.wav"
    sidecar_path = tmp_path / "audit_mix.jsonl"
    assert wav_path.is_file()
    assert sidecar_path.is_file()
    assert not (tmp_path / "audit_mix.wav.part").exists()
    assert not (tmp_path / "audit_mix.jsonl.part").exists()

    with wave.open(str(wav_path), "rb") as reader:
        assert reader.getnchannels() == 2
        assert reader.getsampwidth() == 2
        assert reader.getframerate() == 48_000
        assert reader.getnframes() == 2048

    lines = sidecar_path.read_text(encoding="utf-8").splitlines()
    events = [json.loads(line) for line in lines]
    assert events[0]["event"] == "session_start"
    assert events[0]["sync_status"] == "SYNC_LOCKED"
    assert events[0]["capped_by_break"] is False
    assert events[1]["event"] == "mix_update"
    assert events[1]["frame"] == 1024
    assert events[1]["low_kill"] is True
    assert events[-1]["event"] == "session_stop"
    assert events[-1]["frame"] == 2048

    # Reubicar con Guardar como mueve WAV y sidecar JSONL a la ruta elegida
    export_dir = tmp_path / "exports"
    moved = recorder.relocate_last(export_dir / "mi_set_final")
    assert moved.output_path == str(export_dir / "mi_set_final.wav")
    assert moved.sidecar_path == str(export_dir / "mi_set_final.jsonl")
    assert (export_dir / "mi_set_final.wav").is_file()
    assert (export_dir / "mi_set_final.jsonl").is_file()
    assert not wav_path.exists()
    assert not sidecar_path.exists()
