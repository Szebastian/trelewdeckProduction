from __future__ import annotations

from dataclasses import replace

import pytest

from dj_automix.domain.models import (
    InvalidConfigError,
    InvalidWindowError,
    MixerConfig,
    PhaseTiming,
    TransitionPhase,
    TransitionWindow,
)
from dj_automix.domain.policies import (
    BASS_CLASH,
    LOW_B_INITIAL_HIGH,
    MID_B_INITIAL_HIGH,
    bass_clash_penalty,
    cabin_curve,
    phase_t,
    transition_keyframes,
    transition_loss,
    transition_overlap_beats,
    transition_phase_at,
    transition_windows,
    validate_transition,
)


def _windows_by_phase(
    cfg: MixerConfig,
) -> dict[TransitionPhase, list[tuple[int, TransitionWindow]]]:
    grouped: dict[TransitionPhase, list[tuple[int, TransitionWindow]]] = {
        phase: [] for phase in TransitionPhase
    }
    for position in range(cfg.transition_bars):
        window = cabin_curve(position, cfg.transition_bars, cfg)
        phase = transition_phase_at(phase_t(position, cfg.transition_bars), cfg)
        grouped[phase].append((position, window))
    return grouped


def test_transition_windows_can_build_ui_preview() -> None:
    windows = transition_windows(MixerConfig())

    assert len(windows) == MixerConfig().transition_bars


def test_transition_window_rejects_values_outside_unit_range() -> None:
    with pytest.raises(InvalidWindowError, match="fA"):
        TransitionWindow(
            f_a=1.1,
            low_a=1.0,
            mid_a=1.0,
            high_a=1.0,
            f_b=0.0,
            low_b=0.0,
            mid_b=0.0,
            high_b=0.0,
        )


@pytest.mark.parametrize(
    ("beats", "expected_bars"),
    [(48, 8), (72, 16), (160, 32)],
)
def test_overlap_snaps_to_quadrature_blocks_of_8_16_32_bars(
    beats: int, expected_bars: int
) -> None:
    cfg = MixerConfig(transition_bars=32)

    overlap = transition_overlap_beats(beats, beats, cfg)

    assert overlap == expected_bars * cfg.bar_beats


def test_overlap_floors_to_available_quadrature() -> None:
    cfg = MixerConfig()

    assert transition_overlap_beats(52, 200, cfg) == 8 * cfg.bar_beats
    assert transition_overlap_beats(24, 24, cfg) == 5 * cfg.bar_beats


def test_entry_raises_f_b_with_low_and_mid_b_killed() -> None:
    cfg = MixerConfig()
    entry = _windows_by_phase(cfg)[TransitionPhase.ENTRY]

    assert [position for position, _ in entry] == [0, 1]
    previous_fader = 0.0
    for _, window in entry:
        assert window.low_b == pytest.approx(0.0, abs=1e-12)
        assert window.mid_b == pytest.approx(0.0, abs=1e-12)
        assert window.high_b == pytest.approx(1.0)
        assert window.f_b > previous_fader
        assert window.channel_a() == pytest.approx((1.0, 1.0, 1.0, 1.0))
        previous_fader = window.f_b
    assert entry[-1][1].f_b == pytest.approx(1.0)


def test_mid_in_brings_mid_b_to_unity_without_low_b() -> None:
    cfg = MixerConfig()
    mid_in = _windows_by_phase(cfg)[TransitionPhase.MID_IN]

    assert len(mid_in) == 4
    previous_mid = 0.0
    for _, window in mid_in:
        assert window.low_b == pytest.approx(0.0, abs=1e-12)
        assert window.f_a == pytest.approx(1.0)
        assert window.f_b == pytest.approx(1.0)
        assert window.mid_b >= previous_mid
        previous_mid = window.mid_b
    assert mid_in[-1][1].channel_b() == pytest.approx((1.0, 0.0, 1.0, 1.0))


def test_low_swap_cuts_mid_a_and_swaps_bass_without_clash() -> None:
    cfg = MixerConfig()
    low_swap = _windows_by_phase(cfg)[TransitionPhase.LOW_SWAP]

    assert len(low_swap) == 4
    for _, window in low_swap:
        assert window.f_a == pytest.approx(1.0)
        assert window.f_b == pytest.approx(1.0)
        assert window.mid_b == pytest.approx(1.0)
        assert window.low_a + window.low_b == pytest.approx(1.0)
        assert bass_clash_penalty(window, cfg) == 0.0
        assert window.mid_a >= 1.0 - cfg.mid_cut_share - 1e-9
    last = low_swap[-1][1]
    assert last.low_a == pytest.approx(0.0, abs=1e-9)
    assert last.low_b == pytest.approx(1.0)
    assert last.mid_a == pytest.approx(1.0 - cfg.mid_cut_share)


def test_outro_prep_cleans_remaining_mid_and_high_of_a() -> None:
    cfg = MixerConfig()
    outro_prep = _windows_by_phase(cfg)[TransitionPhase.OUTRO_PREP]

    assert len(outro_prep) == 2
    for _, window in outro_prep:
        assert window.f_a == pytest.approx(1.0)
        assert window.mid_a <= 1.0 - cfg.mid_cut_share + 1e-9
    last = outro_prep[-1][1]
    assert last.low_a == pytest.approx(0.0, abs=1e-12)
    assert last.mid_a == pytest.approx(0.0, abs=1e-9)
    assert last.high_a == pytest.approx(0.0, abs=1e-9)
    assert last.f_a == pytest.approx(1.0)
    assert last.channel_b() == pytest.approx((1.0, 1.0, 1.0, 1.0))


def test_fader_out_drops_f_a_only_at_closing() -> None:
    cfg = MixerConfig()
    phases = _windows_by_phase(cfg)

    for phase in (
        TransitionPhase.ENTRY,
        TransitionPhase.MID_IN,
        TransitionPhase.LOW_SWAP,
        TransitionPhase.OUTRO_PREP,
    ):
        assert all(window.f_a == 1.0 for _, window in phases[phase])

    closing = phases[TransitionPhase.FADER_OUT]
    faders = [window.f_a for _, window in closing]
    assert len(faders) == 4
    assert faders[0] < 1.0
    assert all(later < earlier for earlier, later in zip(faders, faders[1:], strict=False))
    assert faders[-1] == pytest.approx(0.0, abs=1e-9)
    assert closing[-1][1].channel_a() == pytest.approx((0.0, 0.0, 0.0, 0.0))
    assert closing[-1][1].channel_b() == pytest.approx((1.0, 1.0, 1.0, 1.0))


@pytest.mark.parametrize("total_bars", [8, 16, 32])
def test_keyframes_expose_phase_boundaries_on_downbeats(total_bars: int) -> None:
    cfg = MixerConfig(transition_bars=total_bars)
    keyframes = transition_keyframes(total_bars, cfg)

    assert len(keyframes) == 6
    assert [keyframe.phase for keyframe in keyframes] == [
        TransitionPhase.ENTRY,
        TransitionPhase.ENTRY,
        TransitionPhase.MID_IN,
        TransitionPhase.LOW_SWAP,
        TransitionPhase.OUTRO_PREP,
        TransitionPhase.FADER_OUT,
    ]
    expected_bars = [
        0.0,
        total_bars / 8.0,
        total_bars * 3.0 / 8.0,
        total_bars * 5.0 / 8.0,
        total_bars * 3.0 / 4.0,
        float(total_bars),
    ]
    assert [keyframe.bar for keyframe in keyframes] == pytest.approx(expected_bars)
    assert all(float(keyframe.bar).is_integer() for keyframe in keyframes)
    assert [keyframe.beat for keyframe in keyframes] == pytest.approx(
        [bar * cfg.bar_beats for bar in expected_bars]
    )
    assert keyframes[0].window.channel_b() == pytest.approx((0.0, 0.0, 0.0, 1.0))
    end_entry, end_mid_in, end_low_swap, end_outro_prep, end_fader_out = keyframes[1:]
    assert end_entry.window.low_b == 0.0
    assert end_entry.window.mid_b == 0.0
    assert end_entry.window.f_b == pytest.approx(1.0)
    assert end_mid_in.window.low_b == 0.0
    assert end_mid_in.window.mid_b == pytest.approx(1.0)
    assert end_low_swap.window.low_a == pytest.approx(0.0, abs=1e-9)
    assert end_low_swap.window.low_b == pytest.approx(1.0)
    assert end_low_swap.window.mid_a == pytest.approx(1.0 - cfg.mid_cut_share)
    assert end_outro_prep.window.mid_a == pytest.approx(0.0, abs=1e-9)
    assert end_outro_prep.window.high_a == pytest.approx(0.0, abs=1e-9)
    assert end_outro_prep.window.f_a == pytest.approx(1.0)
    assert end_fader_out.window.f_a == pytest.approx(0.0, abs=1e-9)
    assert end_fader_out.window.channel_b() == pytest.approx((1.0, 1.0, 1.0, 1.0))
    assert end_fader_out.progress == 1.0


def test_generated_transition_passes_gate_with_zero_loss() -> None:
    cfg = MixerConfig()
    windows = transition_windows(cfg)

    assert transition_loss(windows, cfg) == 0.0
    for position, window in enumerate(windows):
        assert validate_transition(position, len(windows), window, cfg) == ()


def test_gate_penalizes_entry_kills_and_bass_clash() -> None:
    cfg = MixerConfig()
    entry = cabin_curve(0, cfg.transition_bars, cfg)

    bad_mid = replace(entry, low_b=0.0, mid_b=0.25)
    codes = {item.code for item in validate_transition(0, cfg.transition_bars, bad_mid, cfg)}
    assert MID_B_INITIAL_HIGH in codes

    bad_low = replace(entry, low_b=0.2, mid_b=0.0)
    codes = {item.code for item in validate_transition(0, cfg.transition_bars, bad_low, cfg)}
    assert LOW_B_INITIAL_HIGH in codes

    clash = TransitionWindow(
        f_a=1.0,
        low_a=0.6,
        mid_a=1.0,
        high_a=1.0,
        f_b=1.0,
        low_b=0.6,
        mid_b=0.0,
        high_b=1.0,
    )
    codes = {item.code for item in validate_transition(5, cfg.transition_bars, clash, cfg)}
    assert BASS_CLASH in codes


def test_config_validates_phase_timings_and_exposes_band_db() -> None:
    cfg = MixerConfig()

    assert cfg.band_gain_db(1.0) == 0.0
    assert cfg.band_gain_db(0.0) == pytest.approx(-cfg.kill_depth_db)
    bad_timings = (
        PhaseTiming(TransitionPhase.ENTRY, 0.5),
        PhaseTiming(TransitionPhase.MID_IN, 0.25),
        PhaseTiming(TransitionPhase.LOW_SWAP, 0.25),
        PhaseTiming(TransitionPhase.OUTRO_PREP, 0.125),
        PhaseTiming(TransitionPhase.FADER_OUT, 0.25),
    )
    with pytest.raises(InvalidConfigError, match="suma de fases"):
        MixerConfig(phase_timings=bad_timings)
