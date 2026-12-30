"""Tests unitarios de sincronia sample-accurate (64/128 compases sin drift)."""
from __future__ import annotations

from pathlib import Path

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
from dj_automix.domain.policies import (
    AUDIO_SAMPLE_RATE,
    build_sync_telemetry,
    calculate_mix_conditioning,
    compute_drift_ms,
    compute_sync_offset_samples,
    compute_tempo_coupling,
    inter_kick_period_ms,
)
from dj_automix.infrastructure.audio.automix import AutoMixSession, AutoMixTimeline
from dj_automix.infrastructure.persistence import codec


def _make_track(
    path: Path,
    *,
    bpm: float,
    beats: int = 512,
    kicks: tuple[float, ...] | None = None,
) -> TrackAnalysis:
    return TrackAnalysis(
        path=path.resolve(),
        bpm=bpm,
        camelot=CamelotKey(8, "A"),
        energy=0.8,
        duration_beats=beats,
        segments=(Segment(SegmentKind.BODY, 0, beats),),
        envelope=(0.5,) * 16,
        kick_times_seconds=kicks,
    )


def test_tempo_coupling_eliminates_drift_at_64_and_128_bars() -> None:
    bpm_a = 143.6
    bpm_b = 138.0
    ratio, bpm_effective = compute_tempo_coupling(bpm_b, bpm_a)

    assert bpm_effective == pytest.approx(bpm_a, abs=1e-6)
    assert compute_drift_ms(bpm_a, bpm_effective, bars=64) == pytest.approx(0.0, abs=1e-6)
    assert compute_drift_ms(bpm_a, bpm_effective, bars=128) == pytest.approx(0.0, abs=1e-6)
    assert ratio == pytest.approx(bpm_a / bpm_b, abs=1e-8)


def test_sync_offset_samples_and_inter_kick_period() -> None:
    # 120 BPM -> 500 ms entre kicks; primer kick en 1.05 s -> 50400 muestras a 48 kHz
    kicks = (1.05, 1.55, 2.05, 2.55)
    assert compute_sync_offset_samples(kicks[0], AUDIO_SAMPLE_RATE) == 50_400
    assert inter_kick_period_ms(kicks) == pytest.approx(500.0, abs=0.01)

    telemetry = build_sync_telemetry(120.0, 126.0, kicks[0], sample_rate=AUDIO_SAMPLE_RATE)
    assert telemetry.bpm_native == pytest.approx(120.0)
    assert telemetry.bpm_effective == pytest.approx(126.0)
    assert telemetry.ratio == pytest.approx(1.05)
    assert telemetry.sync_offset_samples == 50_400
    assert telemetry.drift_ms_at_64_bars == pytest.approx(0.0, abs=1e-4)


def test_conditioning_codec_roundtrip_with_sample_sync_fields(tmp_path: Path) -> None:
    track_a = _make_track(tmp_path / "a.mp3", bpm=140.0)
    track_b = _make_track(tmp_path / "b.mp3", bpm=134.0, kicks=(0.5, 0.947, 1.395))
    cfg = MixerConfig()
    cond = calculate_mix_conditioning(track_a, track_b, cfg)
    assert cond.sync_offset_samples == 24_000
    assert cond.tempo_ratio == pytest.approx(140.0 / 134.0, abs=1e-6)

    plan = SetPlan(
        (
            PlanSlot(0, track_a, 0, 512),
            PlanSlot(1, track_b, 1, 512, conditioning=cond),
        )
    )
    loaded = codec.plan_from_json(codec.plan_to_json(plan))
    loaded_cond = loaded.slots[1].conditioning
    assert loaded_cond is not None
    assert loaded_cond.sync_offset_samples == 24_000
    assert loaded_cond.tempo_ratio == pytest.approx(140.0 / 134.0, abs=1e-6)


def test_automix_sample_clock_drives_coupled_position_and_phases(tmp_path: Path) -> None:
    class RecordingPlayer:
        def __init__(self) -> None:
            self.played: list[tuple[str, float]] = []
            self.mixes: list[tuple[str, tuple[float, float, float, float]]] = []

        def play(
            self,
            channel: str,
            _path: Path,
            start_seconds: float,
            _tempo_ratio: float = 1.0,
        ) -> None:
            self.played.append((channel, start_seconds))

        def stop(self, _channel: str) -> None:
            return None

        def set_mix(
            self, channel: str, fader: float, low: float, mid: float, high: float
        ) -> None:
            self.mixes.append((channel, (fader, low, mid, high)))

    track_a = _make_track(tmp_path / "a.mp3", bpm=140.0, beats=256)
    track_b = _make_track(tmp_path / "b.mp3", bpm=128.0, beats=256)
    plan = SetPlan((PlanSlot(0, track_a, 0, 256), PlanSlot(1, track_b, 0, 256)))
    cfg = MixerConfig()
    timeline = AutoMixTimeline(plan, cfg)
    session = AutoMixSession(timeline, cfg)
    player = RecordingPlayer()

    # Avanza exactamente hasta 8 compases despues del inicio de B usando el reloj de muestras
    step_b = timeline.steps[1]
    assert step_b.effective_bpm == pytest.approx(140.0, abs=1e-6)
    target_elapsed = step_b.start_sec + (8 * cfg.bar_beats) * 60.0 / 140.0
    target_frames = int(round(target_elapsed * AUDIO_SAMPLE_RATE))

    assert session.tick_from_sample_clock(target_frames, AUDIO_SAMPLE_RATE, player) is True
    snapshot = session.snapshot(target_elapsed)
    # B debe avanzar exactamente 32 beats (8 compases) al BPM efectivo acoplado (140), no 128
    assert snapshot.position_beats["B"] == pytest.approx(32.0, abs=0.05)


def test_bpm_octave_detection_and_honest_clamp_telemetry() -> None:
    from dj_automix.domain.models import SyncStatus
    from dj_automix.domain.policies import (
        compute_tempo_coupling_detailed,
        resolve_bpm_octave,
    )

    # Octavas tipicas en techno (half-time / double-time)
    assert resolve_bpm_octave(72.0, 144.0) == pytest.approx(144.0)
    assert resolve_bpm_octave(288.0, 144.0) == pytest.approx(144.0)
    assert resolve_bpm_octave(143.6, 143.6) == pytest.approx(143.6)

    # Caso real: 180.0 (A) vs 143.6 (B) dentro del rango de FFmpeg atempo [0.5, 2.0]
    # Ambos BPM deben igualarse exactamente para sincronizarse con drift 0.00ms.
    telemetry = build_sync_telemetry(143.6, 180.0, 0.0, sample_rate=AUDIO_SAMPLE_RATE)
    assert telemetry.ratio_requested == pytest.approx(180.0 / 143.6, abs=1e-4)
    assert telemetry.ratio_applied == pytest.approx(180.0 / 143.6, abs=1e-4)
    assert telemetry.bpm_effective == pytest.approx(180.0, abs=0.01)
    assert telemetry.delta_bpm == pytest.approx(0.0, abs=0.01)
    assert telemetry.sync_status is SyncStatus.SYNC_LOCKED
    assert telemetry.drift_ms_at_64_bars == pytest.approx(0.0, abs=1e-2)

    # Con clamp explicito [0.85, 1.15], reporta honestamente OUT_OF_RANGE y drift real
    req, app, eff, delta, status = compute_tempo_coupling_detailed(
        143.6, 180.0, min_ratio=0.85, max_ratio=1.15
    )
    assert req == pytest.approx(180.0 / 143.6, abs=1e-4)
    assert app == pytest.approx(1.15)
    assert eff == pytest.approx(143.6 * 1.15, abs=0.01)
    assert delta == pytest.approx(180.0 - 143.6 * 1.15, abs=0.05)
    assert status is SyncStatus.OUT_OF_RANGE


def test_symmetric_length_compensation_respects_breaks(tmp_path: Path) -> None:
    # A tiene break en [140..144) -> MIX OUT inicial = [144..200) (56c), pero break previo
    # permite expandir hacia atras. B tiene MIX IN de 64c (sin breaks, fallback 64c).
    bars_a = [1.0] * 200
    for i in range(140, 144):
        bars_a[i] = 0.1
    track_a = TrackAnalysis(
        path=(tmp_path / "sym_a.mp3").resolve(),
        bpm=140.0,
        camelot=CamelotKey(8, "A"),
        energy=0.8,
        duration_beats=800,
        segments=(Segment(SegmentKind.BODY, 0, 800),),
        envelope=(0.5,) * 16,
        kick_energy_by_bar=tuple(bars_a),
    )
    track_b = TrackAnalysis(
        path=(tmp_path / "sym_b.mp3").resolve(),
        bpm=140.0,
        camelot=CamelotKey(8, "A"),
        energy=0.85,
        duration_beats=800,
        segments=(Segment(SegmentKind.BODY, 0, 800),),
        envelope=(0.5,) * 16,
        kick_energy_by_bar=(1.0,) * 200,
    )
    cfg = MixerConfig()
    cond = calculate_mix_conditioning(track_a, track_b, cfg)
    out_win = cond.mix_out_window(cfg.bar_beats)
    in_win = cond.mix_in_window(cfg.bar_beats)

    # A queda frenada por el break en 144 -> capped_by_break=True y delta honesto = 8c
    assert out_win.bars == pytest.approx(56.0)
    assert in_win.bars == pytest.approx(64.0)
    assert cond.capped_by_break is True
    assert cond.length_delta_bars == pytest.approx(8.0)


def test_symmetric_length_compensation_expands_shorter_side_when_free(tmp_path: Path) -> None:
    # A sin breaks -> MIX OUT 64c. B con break en c.48 -> MIX IN 48c (< 64c).
    # Como B tiene break en c.48, no lo cruza y reporta capped_by_break=True, delta=16c.
    bars_b = [1.0] * 200
    for i in range(48, 52):
        bars_b[i] = 0.1
    track_a = TrackAnalysis(
        path=(tmp_path / "free_a.mp3").resolve(),
        bpm=140.0,
        camelot=CamelotKey(8, "A"),
        energy=0.8,
        duration_beats=800,
        segments=(Segment(SegmentKind.BODY, 0, 800),),
        envelope=(0.5,) * 16,
        kick_energy_by_bar=(1.0,) * 200,
    )
    track_b = TrackAnalysis(
        path=(tmp_path / "free_b.mp3").resolve(),
        bpm=140.0,
        camelot=CamelotKey(8, "A"),
        energy=0.85,
        duration_beats=800,
        segments=(Segment(SegmentKind.BODY, 0, 800),),
        envelope=(0.5,) * 16,
        kick_energy_by_bar=tuple(bars_b),
    )
    cfg = MixerConfig()
    cond = calculate_mix_conditioning(track_a, track_b, cfg)
    assert cond.mix_in_window(cfg.bar_beats).bars == pytest.approx(48.0)
    assert cond.capped_by_break is True
    assert cond.length_delta_bars == pytest.approx(16.0)
