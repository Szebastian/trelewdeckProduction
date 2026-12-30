from __future__ import annotations

from dj_automix.domain.policies import (
    anchor_sample_for_beat,
    quantized_launch_samples,
    validated_anchor_bpm,
)

SR = 48_000


def test_quantized_launch_positive_offset() -> None:
    # A ya lleva medio segundo (beat 1 a 120 BPM); el proximo compas es beat 4.
    launch = quantized_launch_samples(
        deck_a_position_samples=SR // 2,
        deck_a_bpm=120.0,
        deck_b_anchor_beat=0.0,
        deck_b_bpm=120.0,
        sample_rate=SR,
        bar_beats=4,
    )
    assert launch["launch_bar"] == 1
    assert launch["deck_a_target_sample"] == 2 * SR
    assert launch["deck_b_start_sample"] == 2 * SR
    assert launch["initial_offset_samples"] == 2 * SR - SR // 2
    assert launch["initial_offset_ms"] == 1500.0


def test_quantized_launch_negative_offset() -> None:
    a_pos = anchor_sample_for_beat(100.0, 120.0, SR)
    launch = quantized_launch_samples(
        deck_a_position_samples=a_pos,
        deck_a_bpm=120.0,
        deck_b_anchor_beat=128.0,
        deck_b_bpm=120.0,
        sample_rate=SR,
        bar_beats=4,
    )
    assert launch["deck_b_start_sample"] >= 0
    assert launch["initial_offset_ms"] < 0
    assert (
        int(launch["deck_b_start_sample"])
        + int(launch["deck_b_anchor_sample"])
        == int(launch["deck_a_target_sample"])
    )


def test_quantized_launch_discounts_buffer_latency() -> None:
    latency = 480  # 10 ms de buffer/salida
    launch = quantized_launch_samples(
        deck_a_position_samples=0,
        deck_a_bpm=120.0,
        deck_b_anchor_beat=0.0,
        deck_b_bpm=120.0,
        sample_rate=SR,
        bar_beats=4,
        latency_samples=latency,
        min_lead_beats=0.5,
    )
    assert launch["latency_samples"] == latency
    # El ancla de B sale del buffer exactamente en el target de A.
    assert (
        int(launch["deck_b_start_sample"])
        + int(launch["deck_b_anchor_sample"])
        + latency
        == int(launch["deck_a_target_sample"])
    )


def test_validated_anchor_bpm_prefers_inter_kick_on_conflict() -> None:
    # Caso observado en logs: bpm_cached=180.0 vs bpm_inter_kick=136.0.
    assert validated_anchor_bpm(180.0, 136.0) == 136.0
    assert validated_anchor_bpm(136.0, 136.0) == 136.0
    assert validated_anchor_bpm(136.0, 68.0) == 68.0
    assert validated_anchor_bpm(128.0, None) == 128.0
