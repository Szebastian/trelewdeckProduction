"""Tests unitarios para el calculo de angulo/fase del jog wheel por BPM."""
from __future__ import annotations

import pytest

from dj_automix.domain.policies import jog_phase_from_beats, jog_phase_from_samples


def test_jog_phase_wraps_cleanly_per_bar() -> None:
    angle0, progress0, downbeat0 = jog_phase_from_beats(0.0)
    assert angle0 == pytest.approx(0.0)
    assert progress0 == pytest.approx(0.0)
    assert downbeat0 is True

    angle1, progress1, downbeat1 = jog_phase_from_beats(1.0)
    assert angle1 == pytest.approx(90.0)
    assert progress1 == pytest.approx(0.25)
    assert downbeat1 is False

    angle2, progress2, downbeat2 = jog_phase_from_beats(2.0)
    assert angle2 == pytest.approx(180.0)
    assert progress2 == pytest.approx(0.5)
    assert downbeat2 is False

    # Al volver a beat 4 (inicio del siguiente compas) reinicia en 0 deg con downbeat
    angle4, progress4, downbeat4 = jog_phase_from_beats(4.0)
    assert angle4 == pytest.approx(0.0)
    assert progress4 == pytest.approx(0.0)
    assert downbeat4 is True


def test_jog_phase_from_samples_matches_bpm() -> None:
    # A 120 BPM, 1 beat = 0.5 s = 24000 muestras a 48 kHz -> 2 beats = 180 deg
    angle, progress, downbeat = jog_phase_from_samples(48_000, 48_000, 120.0)
    assert angle == pytest.approx(180.0)
    assert progress == pytest.approx(0.5)
    assert downbeat is False

    # A 120 BPM, 4 beats = 2.0 s = 96000 muestras -> compas completo (0 deg, downbeat)
    angle_bar, progress_bar, downbeat_bar = jog_phase_from_samples(96_000, 48_000, 120.0)
    assert angle_bar == pytest.approx(0.0)
    assert progress_bar == pytest.approx(0.0)
    assert downbeat_bar is True


def test_jog_phase_handles_invalid_rate_or_bpm_safely() -> None:
    assert jog_phase_from_samples(1000, 0, 120.0) == (0.0, 0.0, False)
    assert jog_phase_from_samples(1000, 48_000, 0.0) == (0.0, 0.0, False)
