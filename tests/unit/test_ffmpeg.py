from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from dj_automix.infrastructure.audio.ffmpeg import FFmpegDecoder


def test_decode_reads_little_endian_float32_pcm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "track.wav"
    source.touch()
    decoder = FFmpegDecoder()
    raw_pcm = np.asarray((0.25, -0.25, 0.5, -0.5), dtype="<f4").tobytes()

    def skip_availability_check() -> None:
        return None

    def return_pcm(_path: Path, _sample_rate: int) -> bytes:
        return raw_pcm

    monkeypatch.setattr(decoder, "ensure_available", skip_availability_check)
    monkeypatch.setattr(decoder, "_run_decode", return_pcm)

    pcm = decoder.decode(source, 22050)

    np.testing.assert_array_equal(pcm, np.asarray(((0.25, -0.25), (0.5, -0.5)), dtype=np.float32))
