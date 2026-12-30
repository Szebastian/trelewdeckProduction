from __future__ import annotations

import wave
from pathlib import Path

import numpy as np
import numpy.typing as npt
import pytest

from dj_automix.domain.models import (
    CamelotKey,
    MixerConfig,
    PlanSlot,
    Segment,
    SegmentKind,
    SetPlan,
    TrackAnalysis,
)
from dj_automix.infrastructure.audio.dsp import DeterministicDspRenderer

_SAMPLE_RATE = 8000
_AMPLITUDE = 0.5
_BPM = 120.0
_BEATS = 64


class ConstantDecoder:
    """PCM constante: aisla discontinuidades de ganancia del contenido espectral."""

    def decode(self, path: Path, sample_rate: int) -> npt.NDArray[np.float32]:
        del path
        frames = int(round(_BEATS * 60.0 / _BPM * sample_rate))
        return np.full((frames, 2), _AMPLITUDE, dtype=np.float32)


def _plan(tmp_path: Path) -> SetPlan:
    slots: list[PlanSlot] = []
    for index in range(2):
        track = TrackAnalysis(
            path=(tmp_path / f"track-{index}.mp3").resolve(),
            bpm=_BPM,
            camelot=CamelotKey(8, "A"),
            energy=0.5,
            duration_beats=_BEATS,
            segments=(
                Segment(SegmentKind.INTRO, 0, 16),
                Segment(SegmentKind.BODY, 16, 48),
                Segment(SegmentKind.OUTRO, 48, 64),
            ),
            envelope=(0.5,) * 8,
        )
        slots.append(PlanSlot(index, track, 0, _BEATS))
    return SetPlan(tuple(slots))


def _read_wav(path: Path) -> npt.NDArray[np.float64]:
    with wave.open(str(path), "rb") as handle:
        raw = handle.readframes(handle.getnframes())
    pcm = np.frombuffer(raw, dtype="<i2").reshape(-1, 2)
    return pcm.astype(np.float64) / 32767.0


def _render(tmp_path: Path, name: str, cfg: MixerConfig) -> npt.NDArray[np.float64]:
    output = tmp_path / name
    result = DeterministicDspRenderer(ConstantDecoder(), sample_rate=_SAMPLE_RATE).render(
        _plan(tmp_path), cfg, output
    )
    assert len(result.boundary_keyframes) == 1
    return _read_wav(output)


def test_dsp_micro_ramp_avoids_click_at_fader_out_dual_trim_change(
    tmp_path: Path,
) -> None:
    smooth = _render(
        tmp_path,
        "smooth.wav",
        MixerConfig(transition_bars=8, peak_normalize=False, anti_click_ms=10.0),
    )
    clicky = _render(
        tmp_path,
        "clicky.wav",
        MixerConfig(transition_bars=8, peak_normalize=False, anti_click_ms=0.0),
    )

    smooth_step = float(np.max(np.abs(np.diff(smooth, axis=0))))
    clicky_step = float(np.max(np.abs(np.diff(clicky, axis=0))))
    assert smooth_step < 0.02
    assert clicky_step > smooth_step * 3.0

    # Ultimo compas de la transicion (A en KILL, B a unidad): B suena a 0 dB.
    transition_end = int(round(32.0 * _SAMPLE_RATE))
    last_bar_middle = transition_end - _SAMPLE_RATE
    tail = smooth[last_bar_middle - 100 : last_bar_middle + 100, 0]
    assert float(np.mean(tail)) == pytest.approx(_AMPLITUDE, abs=1e-3)
