from __future__ import annotations

import io
import subprocess
from pathlib import Path
from unittest.mock import Mock

import numpy as np
import pytest

from dj_automix.domain.models import MixerConfig
from dj_automix.infrastructure.audio import live_mixer
from dj_automix.infrastructure.audio.live_mixer import AudioPreviewError, AudioPreviewPlayer


def _stub_playback(
    monkeypatch: pytest.MonkeyPatch, process_count: int
) -> tuple[list[Mock], Mock]:
    jobs: list[Mock] = []

    def create_job() -> Mock:
        job = Mock()
        jobs.append(job)
        return job

    processes = []
    for pid in range(1000, 1000 + process_count):
        process = Mock()
        process.pid = pid
        process.stdout = io.BytesIO()
        process.poll.return_value = None
        process.wait.return_value = 0
        processes.append(process)

    popen = Mock(side_effect=processes)
    monkeypatch.setattr(live_mixer, "KillOnCloseJob", create_job)
    monkeypatch.setattr(subprocess, "Popen", popen)
    monkeypatch.setattr(AudioPreviewPlayer, "_ensure_stream", lambda _self: None)
    return jobs, popen


def _amplitude(signal: np.ndarray, sample_rate: int, frequency: float) -> float:
    spectrum = np.fft.rfft(signal)
    index = int(round(frequency * signal.size / sample_rate))
    return float(abs(spectrum[index]))


def test_preview_channels_decode_and_mix_simultaneously(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    track_a = tmp_path / "a.mp3"
    track_b = tmp_path / "b.mp3"
    track_a.touch()
    track_b.touch()
    jobs, popen = _stub_playback(monkeypatch, 2)
    player = AudioPreviewPlayer(binary="ffmpeg.exe")

    player.play("A", track_a, 1.5)
    player.play("B", track_b, 2.0)

    assert player.is_playing("A")
    assert player.is_playing("B")
    command_a = popen.call_args_list[0].args[0]
    command_b = popen.call_args_list[1].args[0]
    assert command_a[command_a.index("-ss") + 1] == "1.500000"
    assert command_a[command_a.index("-f") + 1] == "f32le"
    assert command_b[-1] == "pipe:1"
    jobs[0].assign.assert_called_once_with(1000)
    jobs[1].assign.assert_called_once_with(1001)
    player.close()


def test_stopping_one_channel_does_not_stop_the_other(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    track_a = tmp_path / "a.mp3"
    track_b = tmp_path / "b.mp3"
    track_a.touch()
    track_b.touch()
    jobs, _popen = _stub_playback(monkeypatch, 2)
    player = AudioPreviewPlayer(binary="ffmpeg.exe")

    player.play("A", track_a, 1.0)
    player.play("B", track_b, 2.0)
    player.stop("A")

    assert not player.is_playing("A")
    assert player.is_playing("B")
    jobs[0].close.assert_called_once()
    jobs[1].close.assert_not_called()
    player.close()


@pytest.mark.parametrize(
    ("band", "target_frequency", "unaffected_frequency"),
    (
        ("low", 60.0, 10_000.0),
        ("mid", 775.0, 60.0),
        ("high", 10_000.0, 60.0),
    ),
)
def test_live_eq_attenuates_selected_band_only(
    band: str, target_frequency: float, unaffected_frequency: float
) -> None:
    cfg = MixerConfig()
    player = AudioPreviewPlayer(cfg)
    sample_rate = 48_000
    duration_samples = 12_288
    time_axis = np.arange(duration_samples, dtype=np.float32) / sample_rate
    signal = np.column_stack(
        (
            np.sin(2.0 * np.pi * target_frequency * time_axis),
            np.sin(2.0 * np.pi * unaffected_frequency * time_axis),
        )
    ).astype(np.float32)
    mix = {"low": 1.0, "mid": 1.0, "high": 1.0}
    mix[band] = 0.0
    playback = live_mixer._Playback(
        process=Mock(),
        job=Mock(),
        path=Path("track.wav"),
        mix=(1.0, mix["low"], mix["mid"], mix["high"]),
    )

    processed = player._process_block(playback, signal, dual_active=False)

    input_target = _amplitude(signal[:, 0], sample_rate, target_frequency)
    output_target = _amplitude(processed[:, 0], sample_rate, target_frequency)
    input_unaffected = _amplitude(signal[:, 1], sample_rate, unaffected_frequency)
    output_unaffected = _amplitude(processed[:, 1], sample_rate, unaffected_frequency)
    assert output_target / input_target < 0.1
    assert output_unaffected / input_unaffected > 0.5


def test_mix_values_must_remain_in_unit_range() -> None:
    player = AudioPreviewPlayer()

    with pytest.raises(AudioPreviewError, match="entre 0 y 1"):
        player.set_mix("A", 1.0, 1.2, 1.0, 1.0)


def test_master_levels_report_the_output_peak() -> None:
    player = AudioPreviewPlayer()
    playback = live_mixer._Playback(
        process=Mock(),
        job=Mock(),
        path=Path("track.wav"),
        pending=np.array(((0.25, -0.5), (-0.75, 0.125)), dtype=np.float32),
    )
    playback.ready.set()
    player._playbacks["A"] = playback
    output = np.empty((2, 2), dtype=np.float32)

    player._audio_callback(output, 2, None, None)

    assert player.master_levels == pytest.approx((0.75, 0.5), abs=0.01)


def test_output_ratio_resamples_without_restarting_ffmpeg() -> None:
    player = AudioPreviewPlayer()
    playback = live_mixer._Playback(
        process=Mock(),
        job=Mock(),
        path=Path("track.wav"),
        pending=np.array(
            ((0.0, 0.0), (1.0, 1.0), (2.0, 2.0), (3.0, 3.0)),
            dtype=np.float32,
        ),
        output_ratio=1.5,
    )
    player._playbacks["B"] = playback

    output = player._next_frames(playback, 3)

    assert output[:, 0] == pytest.approx((0.0, 1.5, 3.0))
    assert playback.source_position == pytest.approx(4.5)
    assert playback.frames_played == 3


def test_output_ratio_is_fine_tuned_with_bounds() -> None:
    player = AudioPreviewPlayer()
    playback = live_mixer._Playback(
        process=Mock(),
        job=Mock(),
        path=Path("track.wav"),
    )
    player._playbacks["B"] = playback

    player.set_output_ratio("B", 1.01)

    assert playback.output_ratio == pytest.approx(1.01)
    with pytest.raises(AudioPreviewError, match="output_ratio"):
        player.set_output_ratio("B", 1.10)


def test_preview_waits_for_first_audio_block(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    track = tmp_path / "track.mp3"
    track.touch()
    _jobs, _popen = _stub_playback(monkeypatch, 1)
    player = AudioPreviewPlayer(binary="ffmpeg.exe")

    player.play("A", track, 0.0)

    assert player._playbacks["A"].ready.is_set()
    player.close()


def test_preview_waits_for_four_audio_blocks() -> None:
    player = AudioPreviewPlayer()
    playback = live_mixer._Playback(
        process=Mock(),
        job=Mock(),
        path=Path("track.wav"),
    )
    block = np.zeros((live_mixer._BLOCK_FRAMES, 2), dtype=np.float32)

    for _ in range(live_mixer._MIN_PREBUFFER_BLOCKS - 1):
        assert player._enqueue_block(playback, block)
    assert not playback.ready.is_set()

    assert player._enqueue_block(playback, block)
    assert playback.buffered_blocks == live_mixer._MIN_PREBUFFER_BLOCKS
    assert playback.ready.is_set()


def test_close_releases_jobs_and_prevents_reuse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    track = tmp_path / "track.mp3"
    track.touch()
    jobs, _popen = _stub_playback(monkeypatch, 1)
    player = AudioPreviewPlayer(binary="ffmpeg.exe")
    player.play("A", track, 0.0)

    player.close()
    player.close()

    jobs[0].close.assert_called_once()
    with pytest.raises(AudioPreviewError, match="ya fue cerrado"):
        player.play("A", track, 0.0)
