from __future__ import annotations

import numpy as np

from dj_automix.infrastructure.audio.waveform import (
    bars_to_zoom,
    beat_to_pixel,
    build_waveform_pyramid,
    build_waveform_window,
    waveform_to_payload,
)


def _as_float_list(value: object) -> list[float]:
    assert isinstance(value, list)
    return [float(v) for v in value]


def _as_int_list(value: object) -> list[int]:
    assert isinstance(value, list)
    return [int(v) for v in value]


def test_build_waveform_pyramid_min_max_and_bands() -> None:
    sr = 22050
    t = np.arange(sr) / sr
    # low-frequency kick-like pulse + high hats
    audio = 0.8 * np.sin(2 * np.pi * 60 * t)
    audio[::200] += 0.9
    cols = build_waveform_pyramid(audio.astype(np.float64), sr, columns=128)
    payload = waveform_to_payload(cols)

    assert payload["schema_version"] == 4
    assert payload["columns"] == 128
    mins = _as_float_list(payload["min"])
    maxs = _as_float_list(payload["max"])
    lows = _as_float_list(payload["low"])
    highs = _as_float_list(payload["high"])
    transients = _as_int_list(payload["transient"])
    assert len(mins) == 128
    assert len(maxs) == 128
    assert len(lows) == 128
    assert len(transients) == 128
    assert any(v > 0.05 for v in lows)
    assert any(v > 0.2 for v in highs)
    assert any(v == 1 for v in transients)
    assert all(-1.0 <= v <= 1.0 for v in mins)
    assert all(-1.0 <= v <= 1.0 for v in maxs)
    assert all(a <= b + 1e-6 for a, b in zip(mins, maxs, strict=True))


def test_beat_to_pixel_and_bars_zoom_mapping() -> None:
    # 128 beats total, 1000px width
    assert beat_to_pixel(0, 128, 1000, 1.0, 0.0) == 0.0
    assert beat_to_pixel(64, 128, 1000, 1.0, 0.0) == 500.0
    # zoom 2x, scrolled 100px
    assert beat_to_pixel(64, 128, 1000, 2.0, 100.0) == 900.0

    assert bars_to_zoom(256, None) == 1.0
    assert bars_to_zoom(256, 64) == 1.0
    assert bars_to_zoom(256, 32) == 2.0
    assert bars_to_zoom(256, 16) == 4.0
    assert bars_to_zoom(128, 64) == 1.0


def test_build_waveform_window_preserves_kick_resolution_and_preroll() -> None:
    sr = 22050
    dur_sec = 2.0
    t = np.arange(int(sr * dur_sec)) / sr
    # Dos kicks con decaimiento exponencial separados por 0.5 s (120 BPM)
    audio = np.zeros_like(t)
    for start in (0.0, 0.5, 1.0, 1.5):
        mask = t >= start
        dt = t[mask] - start
        audio[mask] += np.sin(2 * np.pi * 60.0 * dt) * np.exp(-dt * 28.0)

    win = build_waveform_window(audio, sr, -0.5, 1.5, columns=400)
    assert win["columns"] == 400
    amp = _as_float_list(win["amp"])
    low = _as_float_list(win["low"])
    assert len(amp) == 400
    # Pre-roll negativo (-0.5..0.0 s -> primeras 100 columnas) debe ser silencio
    assert max(amp[:95]) == 0.0
    # Picos de kick bien separados de los valles entre golpes
    assert max(amp[100:130]) > 0.8
    assert min(amp[170:195]) < 0.05
    assert any(v > 0.5 for v in low[100:130])
