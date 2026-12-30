"""Test de integracion: verifica BPM real de kicks en MASTER (180 vs 143.6 BPM)."""
from __future__ import annotations

import json
import wave
from pathlib import Path

import numpy as np
import pytest

from dj_automix.domain.policies import compute_tempo_coupling
from dj_automix.infrastructure.audio.master_recorder import (
    MasterRecorder,
    measure_effective_kick_bpm,
)


def _synth_kick_track(bpm: float, duration_sec: float, sr: int) -> np.ndarray:
    """Genera un tren determinista de kicks sinteticos al BPM indicado."""
    total = int(duration_sec * sr)
    signal = np.zeros(total, dtype=np.float64)
    period_samples = sr * 60.0 / bpm
    kick_len = int(sr * 0.04)
    t = np.arange(kick_len, dtype=np.float64) / sr
    kick = np.sin(2.0 * np.pi * 65.0 * t) * np.exp(-t * 60.0)
    pos = 0.0
    while int(pos) + kick_len < total:
        idx = int(pos)
        signal[idx : idx + kick_len] += kick
        pos += period_samples
    return np.clip(signal, -1.0, 1.0)


def _time_stretch_linear(signal: np.ndarray, ratio: float) -> np.ndarray:
    """Re-muestreo lineal determinista equivalente al speedup `atempo=ratio`."""
    out_len = max(1, int(len(signal) / ratio))
    src_positions = np.arange(out_len, dtype=np.float64) * ratio
    src_indices = np.clip(src_positions, 0.0, len(signal) - 1.0)
    stretched: np.ndarray[tuple[int], np.dtype[np.float64]] = np.interp(
        src_indices, np.arange(len(signal), dtype=np.float64), signal
    )
    return stretched


def test_master_rendered_kick_bpm_matches_180_without_double_stretch(
    tmp_path: Path,
) -> None:
    sr = 22_050
    duration_sec = 8.0
    bpm_a = 180.0
    bpm_b = 143.6

    ratio, bpm_effective = compute_tempo_coupling(bpm_b, bpm_a)
    assert ratio == pytest.approx(bpm_a / bpm_b, abs=1e-6)
    assert bpm_effective == pytest.approx(bpm_a, abs=1e-4)

    track_a = _synth_kick_track(bpm_a, duration_sec, sr)
    track_b_native = _synth_kick_track(bpm_b, duration_sec * ratio, sr)
    track_b_stretched = _time_stretch_linear(track_b_native, ratio)

    count = min(len(track_a), len(track_b_stretched))
    master_mono = 0.5 * track_a[:count] + 0.5 * track_b_stretched[:count]
    master_stereo = np.stack([master_mono, master_mono], axis=1).astype(np.float32)

    recorder = MasterRecorder(sample_rate=sr, channels=2)
    recorder.start(
        tmp_path,
        stem="sync_180_check",
        metadata={
            "target_bpm": bpm_a,
            "bpm_native": bpm_b,
            "dsp_ratio_actual": ratio,
        },
    )
    recorder.write_block(master_stereo)
    status = recorder.stop()

    assert status.output_path is not None
    assert status.sidecar_path is not None

    with wave.open(status.output_path, "rb") as wav_file:
        frames = wav_file.readframes(wav_file.getnframes())
    pcm = np.frombuffer(frames, dtype="<i2").reshape(-1, 2).astype(np.float64) / 32_767.0
    measured_from_wav = measure_effective_kick_bpm(pcm.mean(axis=1), sr)
    assert measured_from_wav is not None
    assert measured_from_wav == pytest.approx(180.0, abs=3.0)

    events = [
        json.loads(line)
        for line in Path(status.sidecar_path).read_text(encoding="utf-8").splitlines()
    ]
    stop_event = events[-1]
    assert stop_event["event"] == "session_stop"
    assert stop_event["dsp_ratio_actual"] == pytest.approx(ratio, abs=1e-6)
    assert stop_event["effective_kick_bpm_measured"] == pytest.approx(180.0, abs=3.0)
