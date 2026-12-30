from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

import numpy as np
import numpy.typing as npt

WAVEFORM_SCHEMA_VERSION: Final = 4
WAVEFORM_COLUMNS: Final = 4096

_LOW_MAX_HZ: Final = 150.0
_HIGH_MIN_HZ: Final = 4000.0
_TRANSIENT_THRESHOLD: Final = 0.72
_MIN_COLUMN_HEIGHT: Final = 0.012


@dataclass(frozen=True, slots=True)
class WaveformColumn:
    min_value: float
    max_value: float
    low: float
    mid: float
    high: float
    transient: bool


def build_waveform_pyramid(
    mono: npt.NDArray[np.float64],
    sample_rate: int,
    *,
    columns: int = WAVEFORM_COLUMNS,
) -> tuple[WaveformColumn, ...]:
    """Genera columnas min/max + energia por banda para un track mono."""
    if mono.size == 0:
        return (WaveformColumn(-1.0, 1.0, 0.0, 0.0, 0.0, False),) * columns
    samples = np.asarray(mono, dtype=np.float64)
    window = max(1, int(np.ceil(samples.size / columns)))
    pad = columns * window - samples.size
    if pad > 0:
        samples = np.pad(samples, (0, pad))
    framed = samples.reshape(columns, window)

    mins = np.min(framed, axis=1)
    maxs = np.max(framed, axis=1)
    peak = float(np.max(np.abs(framed)))
    if peak > 1e-9:
        mins = mins / peak
        maxs = maxs / peak

    # energia por banda usando FFT por columna (ventana de columna)
    spectrum = np.abs(np.fft.rfft(framed, axis=1))
    freqs = np.fft.rfftfreq(window, d=1.0 / sample_rate)
    low_mask = (freqs >= 20.0) & (freqs <= _LOW_MAX_HZ)
    mid_mask = (freqs > _LOW_MAX_HZ) & (freqs < _HIGH_MIN_HZ)
    high_mask = freqs >= _HIGH_MIN_HZ

    def _band(mask: npt.NDArray[np.bool_]) -> npt.NDArray[np.float64]:
        if not bool(mask.any()):
            return np.zeros(columns, dtype=np.float64)
        values = np.sqrt(np.mean(np.square(spectrum[:, mask]), axis=1))
        ref = float(np.percentile(values, 95.0))
        if ref <= 1e-9:
            return np.zeros(columns, dtype=np.float64)
        return np.clip(values / ref, 0.0, 1.0)

    low = _band(low_mask)
    mid = _band(mid_mask)
    high = _band(high_mask)

    # transitorios: salto positivo de envolvente
    env = np.maximum(np.abs(mins), np.abs(maxs))
    prev = np.concatenate([[env[0]], env[:-1]])
    flux = np.clip(env - prev, 0.0, 1.0)
    flux_ref = float(np.percentile(flux, 95.0))
    transients = (
        flux >= (flux_ref * _TRANSIENT_THRESHOLD)
        if flux_ref > 1e-9
        else np.zeros(columns, dtype=bool)
    )

    result: list[WaveformColumn] = []
    for i in range(columns):
        min_v = float(np.clip(mins[i], -1.0, 1.0))
        max_v = float(np.clip(maxs[i], -1.0, 1.0))
        if abs(max_v - min_v) < _MIN_COLUMN_HEIGHT:
            max_v = min(1.0, max_v + _MIN_COLUMN_HEIGHT / 2)
            min_v = max(-1.0, min_v - _MIN_COLUMN_HEIGHT / 2)
        result.append(
            WaveformColumn(
                min_value=min_v,
                max_value=max_v,
                low=float(low[i]),
                mid=float(mid[i]),
                high=float(high[i]),
                transient=bool(transients[i]),
            )
        )
    return tuple(result)


def waveform_to_payload(columns: Sequence[WaveformColumn]) -> dict[str, object]:
    return {
        "schema_version": WAVEFORM_SCHEMA_VERSION,
        "columns": len(columns),
        "min": [round(c.min_value, 4) for c in columns],
        "max": [round(c.max_value, 4) for c in columns],
        "low": [round(c.low, 4) for c in columns],
        "mid": [round(c.mid, 4) for c in columns],
        "high": [round(c.high, 4) for c in columns],
        "transient": [1 if c.transient else 0 for c in columns],
    }


def build_waveform_window(
    mono: npt.NDArray[np.float64] | npt.NDArray[np.float32],
    sample_rate: int,
    start_sec: float,
    end_sec: float,
    *,
    columns: int = 1200,
) -> dict[str, object]:
    """Genera una ventana HD rapida (vectorizada, sin loop FFT) para zoom de kick."""
    cols = max(64, min(2048, int(columns)))
    if mono.size == 0 or sample_rate <= 0 or end_sec <= start_sec:
        zeros = [0.0] * cols
        return {
            "columns": cols,
            "start_sec": start_sec,
            "end_sec": end_sec,
            "amp": zeros,
            "low": zeros,
            "mid": zeros,
            "high": zeros,
        }

    total_samples = int(mono.size)
    raw_i0 = int(round(start_sec * sample_rate))
    raw_i1 = int(round(end_sec * sample_rate))
    edges = np.linspace(raw_i0, raw_i1, cols + 1, dtype=np.int64)

    # Normalizacion por pico sobre el tramo visible/acotado (no escanea todo el archivo).
    vis_a = max(0, min(total_samples, raw_i0))
    vis_b = max(vis_a, min(total_samples, raw_i1))
    if vis_b <= vis_a:
        zeros = [0.0] * cols
        return {
            "columns": cols,
            "start_sec": start_sec,
            "end_sec": end_sec,
            "amp": zeros,
            "low": zeros,
            "mid": zeros,
            "high": zeros,
        }

    slice_f32 = np.asarray(mono[vis_a:vis_b], dtype=np.float32)
    abs_slice = np.abs(slice_f32)
    # Estimacion de referencia en float32: rapida y estable.
    stride = max(1, total_samples // 16384)
    global_peak = float(np.max(np.abs(mono[::stride])))
    norm_ref = max(global_peak, float(np.max(abs_slice)), 1e-6)

    # Separacion rapida de 3 bandas O(N) con cumsum (sin FFT ni convolve pesado).
    win_low = max(4, min(64, int(sample_rate / 300)))
    padded = np.pad(slice_f32, (win_low // 2, win_low - win_low // 2), mode="edge")
    cs = np.empty(padded.size + 1, dtype=np.float32)
    cs[0] = 0.0
    np.cumsum(padded, out=cs[1:])
    low_sig = (cs[win_low:] - cs[:-win_low])[: slice_f32.size] / np.float32(win_low)
    high_sig = np.empty_like(slice_f32)
    high_sig[0] = 0.0
    high_sig[1:] = slice_f32[1:] - slice_f32[:-1]
    mid_sig = slice_f32 - low_sig - high_sig * np.float32(0.5)

    abs_low = np.abs(low_sig)
    abs_mid = np.abs(mid_sig)
    abs_high = np.abs(high_sig)

    # Reduccion vectorizada por columna (solo columnas dentro de [vis_a, vis_b)).
    starts = edges[:-1]
    ends = np.maximum(edges[1:], starts + 1)
    valid = (starts < vis_b) & (ends > vis_a)
    rel_starts = np.clip(starts - vis_a, 0, slice_f32.size - 1)
    rel_ends = np.clip(ends - vis_a, 1, slice_f32.size)

    amp = np.zeros(cols, dtype=np.float32)
    low = np.zeros(cols, dtype=np.float32)
    mid = np.zeros(cols, dtype=np.float32)
    high = np.zeros(cols, dtype=np.float32)

    valid_idx = np.flatnonzero(valid)
    rs = rel_starts[valid_idx]
    re = rel_ends[valid_idx]
    if valid_idx.size > 0:
        # Reduccion directa por columna (soporta ventanas < 1 muestra).
        col_amp = np.empty(valid_idx.size, dtype=np.float32)
        col_low = np.empty(valid_idx.size, dtype=np.float32)
        col_mid = np.empty(valid_idx.size, dtype=np.float32)
        col_high = np.empty(valid_idx.size, dtype=np.float32)
        for k in range(valid_idx.size):
            a = int(rs[k])
            b = int(re[k])
            if b <= a:
                b = a + 1
            col_amp[k] = float(abs_slice[a:b].max())
            col_low[k] = float(abs_low[a:b].mean())
            col_mid[k] = float(abs_mid[a:b].mean())
            col_high[k] = float(abs_high[a:b].mean())
        amp[valid_idx] = np.clip(col_amp / np.float32(norm_ref), 0.0, 1.0)
        denom = np.maximum(np.maximum(col_low, col_mid), np.maximum(col_high, np.float32(1e-6)))
        low[valid_idx] = np.clip(col_low / denom, 0.0, 1.0)
        mid[valid_idx] = np.clip(col_mid / denom, 0.0, 1.0)
        high[valid_idx] = np.clip(col_high / denom, 0.0, 1.0)

    return {
        "columns": cols,
        "start_sec": start_sec,
        "end_sec": end_sec,
        "amp": [round(float(v), 3) for v in amp],
        "low": [round(float(v), 3) for v in low],
        "mid": [round(float(v), 3) for v in mid],
        "high": [round(float(v), 3) for v in high],
    }


def beat_to_pixel(
    beat: float, total_beats: int, width_px: float, zoom: float, scroll_px: float
) -> float:
    """Mapea compases a pixeles en un viewport con zoom/pan."""
    if total_beats <= 0 or width_px <= 0:
        return 0.0
    ratio = min(1.0, max(0.0, beat / total_beats))
    return ratio * width_px * max(1.0, zoom) - scroll_px


def bars_to_zoom(total_beats: int, bars: int | None, bar_beats: int = 4) -> float:
    """Convierte una ventana en compases (16B/32B/64B/FULL) a factor de zoom."""
    if bars is None or bars <= 0 or total_beats <= 0:
        return 1.0
    window_beats = bars * bar_beats
    if window_beats >= total_beats:
        return 1.0
    return total_beats / window_beats
