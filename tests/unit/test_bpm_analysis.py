from __future__ import annotations

from pathlib import Path

import numpy as np

from dj_automix.infrastructure.audio.features import FfmpegAudioAnalyzer


class _FakeDecoder:
    def __init__(self, audio: np.ndarray) -> None:
        self._audio = audio.astype(np.float32)

    def decode(self, path: Path, sample_rate: int) -> np.ndarray:
        return self._audio


def _click_track(bpm: float, seconds: float = 30.0, sr: int = 22050) -> np.ndarray:
    samples = int(seconds * sr)
    audio = np.zeros((samples, 2), dtype=np.float32)
    interval = int(round(sr * 60.0 / bpm))
    click = int(sr * 0.01)
    for pos in range(0, samples, interval):
        end = min(samples, pos + click)
        audio[pos:end, :] = 0.9
    return audio


def test_tracks_with_different_tempos_do_not_collapse(tmp_path: Path) -> None:
    sr = 22050
    slow = tmp_path / "slow.wav"
    fast = tmp_path / "fast.wav"
    slow.write_bytes(b"x")
    fast.write_bytes(b"x")

    slow_analyzer = FfmpegAudioAnalyzer(
        decoder=_FakeDecoder(_click_track(120.0, sr=sr)), sample_rate=sr
    )
    fast_analyzer = FfmpegAudioAnalyzer(
        decoder=_FakeDecoder(_click_track(143.6, sr=sr)), sample_rate=sr
    )

    slow_track = slow_analyzer.analyze(slow)
    fast_track = fast_analyzer.analyze(fast)

    assert slow_track.bpm_inter_kick is not None
    assert fast_track.bpm_inter_kick is not None
    assert abs((slow_track.bpm_inter_kick or 0) - 120.0) < 3.0
    assert abs((fast_track.bpm_inter_kick or 0) - 143.6) < 3.0
    assert abs(slow_track.bpm - fast_track.bpm) > 10.0
