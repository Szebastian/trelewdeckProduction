from pathlib import Path

import pytest

from dj_automix.domain.models import (
    AnchorKind,
    CamelotKey,
    ExitWindowKind,
    MixerConfig,
    Segment,
    SegmentKind,
    TrackAnalysis,
)
from dj_automix.domain.policies import calculate_mix_conditioning, find_first_kick


def test_mix_in_anchor_on_first_kick() -> None:
    track_b = TrackAnalysis(
        path=Path("D:/music/track_b.mp3"),
        bpm=120.0,
        camelot=CamelotKey(8, "A"),
        energy=0.8,
        duration_beats=400,
        segments=(Segment(SegmentKind.BODY, 0, 400),),
        envelope=(0.5,) * 1024,
        kick_times_seconds=(0.25, 1.0, 1.5, 2.0, 2.5)
    )
    track_a = TrackAnalysis(
        path=Path("D:/music/track_a.mp3"),
        bpm=120.0,
        camelot=CamelotKey(8, "A"),
        energy=0.8,
        duration_beats=400,
        segments=(Segment(SegmentKind.BODY, 0, 400),),
        envelope=(0.5,) * 1024,
    )
    cfg = MixerConfig()
    
    cond = calculate_mix_conditioning(track_a, track_b, cfg)
    
    assert cond.anchor_beat == 2.0
    assert cond.anchor_kind == AnchorKind.KICK


def test_find_first_kick_skips_false_intro_onset() -> None:
    kicks = (0.25, 1.0, 1.5, 2.0, 2.5)

    assert find_first_kick(kicks, bpm=120.0) == 1.0

def test_mix_out_on_break() -> None:
    track_a = TrackAnalysis(
        path=Path("D:/music/track_a.mp3"),
        bpm=120.0,
        camelot=CamelotKey(8, "A"),
        energy=0.8,
        duration_beats=400,
        segments=(Segment(SegmentKind.BODY, 0, 400),),
        envelope=(0.5,) * 1024,
        break_anchors_beats=(380,) # Break cerca del final
    )
    track_b = TrackAnalysis(
        path=Path("D:/music/track_b.mp3"),
        bpm=120.0,
        camelot=CamelotKey(8, "A"),
        energy=0.8,
        duration_beats=400,
        segments=(Segment(SegmentKind.BODY, 0, 400),),
        envelope=(0.5,) * 1024,
    )
    cfg = MixerConfig()
    
    cond = calculate_mix_conditioning(track_a, track_b, cfg)
    
    assert cond.exit_start_beat == 380
    assert cond.exit_kind == ExitWindowKind.NO_KICK_TRUNCATED

def test_adaptive_phases_scaling() -> None:
    # Track A con un break a 390 beats. 
    # El solape sera de 380 a 400 (20 beats). 
    # El break esta a mitad del solape.
    track_a = TrackAnalysis(
        path=Path("D:/music/track_a.mp3"),
        bpm=120.0,
        camelot=CamelotKey(8, "A"),
        energy=0.8,
        duration_beats=1000,
        segments=(Segment(SegmentKind.BODY, 0, 1000),),
        envelope=(0.5,) * 1024,
        break_anchors_beats=(700,) 
    )
    track_b = TrackAnalysis(
        path=Path("D:/music/track_b.mp3"),
        bpm=120.0,
        camelot=CamelotKey(8, "A"),
        energy=0.8,
        duration_beats=1000,
        segments=(Segment(SegmentKind.BODY, 0, 1000),),
        envelope=(0.5,) * 1024,
    )
    # transition_bars=125 compases = 500 beats
    # Fallback start = 1000 - 500 = 500.
    # Window = [500, 1000]. overlap_beats = 500.
    # Break at 900 inside [800, 996]. Progress = (900-800)/196 = 0.5102.
    track_a = TrackAnalysis(
        path=Path("D:/music/track_a.mp3"),
        bpm=120.0,
        camelot=CamelotKey(8, "A"),
        energy=0.8,
        duration_beats=1000,
        segments=(Segment(SegmentKind.BODY, 0, 1000),),
        envelope=(0.5,) * 1024,
        break_anchors_beats=(800, 900) 
    )
    cfg = MixerConfig(transition_bars=125, quadrature_bars=(125,))
    
    cond = calculate_mix_conditioning(track_a, track_b, cfg)
    
    print(f"DEBUG: transition_beats={cond.transition_beats}")
    print(f"DEBUG: exit_start_beat={cond.exit_start_beat}")
    
    assert cond.transition_beats > 0
    assert cond.phase_timings is not None
    assert sum(item.share for item in cond.phase_timings) == pytest.approx(1.0)
    entry_mid_in = cond.phase_timings[0].share + cond.phase_timings[1].share
    # Con ventana exacta [800, 1000] (200 beats) y break en 900 -> progreso 0.5 exacto
    assert cond.transition_beats == 200
    assert entry_mid_in == pytest.approx(0.5, abs=0.01)


def test_mix_in_sub_beat_kick_records_sync_offset_ms() -> None:
    track_b = TrackAnalysis(
        path=Path("D:/music/track_b.mp3"),
        bpm=120.0,
        camelot=CamelotKey(8, "A"),
        energy=0.8,
        duration_beats=400,
        segments=(Segment(SegmentKind.BODY, 0, 400),),
        envelope=(0.5,) * 1024,
        kick_times_seconds=(1.05, 1.55, 2.05),
    )
    track_a = TrackAnalysis(
        path=Path("D:/music/track_a.mp3"),
        bpm=120.0,
        camelot=CamelotKey(8, "A"),
        energy=0.8,
        duration_beats=400,
        segments=(Segment(SegmentKind.BODY, 0, 400),),
        envelope=(0.5,) * 1024,
    )
    cond = calculate_mix_conditioning(track_a, track_b, MixerConfig())
    assert cond.anchor_kind is AnchorKind.KICK
    assert cond.anchor_seconds == pytest.approx(1.05)
    assert cond.anchor_beat == pytest.approx(2.1)
    assert cond.sync_offset_ms == pytest.approx(50.0, abs=0.5)


def test_mix_out_break_sets_break_stop_bar() -> None:
    track_a = TrackAnalysis(
        path=Path("D:/music/track_a.mp3"),
        bpm=120.0,
        camelot=CamelotKey(8, "A"),
        energy=0.8,
        duration_beats=400,
        segments=(Segment(SegmentKind.BODY, 0, 400),),
        envelope=(0.5,) * 1024,
        break_anchors_beats=(368,),
    )
    track_b = TrackAnalysis(
        path=Path("D:/music/track_b.mp3"),
        bpm=120.0,
        camelot=CamelotKey(8, "A"),
        energy=0.8,
        duration_beats=400,
        segments=(Segment(SegmentKind.BODY, 0, 400),),
        envelope=(0.5,) * 1024,
    )
    cond = calculate_mix_conditioning(track_a, track_b, MixerConfig())
    assert cond.exit_kind is ExitWindowKind.NO_KICK_TRUNCATED
    assert cond.break_stop_bar == pytest.approx(92.0)


def test_conditioning_codec_roundtrip_and_legacy_payload() -> None:
    import json

    from dj_automix.domain.models import MixConditioning, PlanSlot, SetPlan
    from dj_automix.infrastructure.persistence import codec

    track = TrackAnalysis(
        path=Path("D:/music/track_c.mp3"),
        bpm=124.0,
        camelot=CamelotKey(8, "A"),
        energy=0.75,
        duration_beats=256,
        segments=(Segment(SegmentKind.BODY, 0, 256),),
        envelope=(0.5,) * 8,
    )
    cond = MixConditioning(
        anchor_beat=4.2,
        anchor_seconds=2.03,
        anchor_kind=AnchorKind.KICK,
        exit_start_beat=192.0,
        exit_end_beat=256.0,
        transition_beats=64,
        exit_kind=ExitWindowKind.NO_KICK_TRUNCATED,
        sync_offset_ms=25.0,
        break_stop_bar=48.0,
    )
    plan = SetPlan((PlanSlot(0, track, 4, 256, conditioning=cond),))
    payload = codec.plan_to_json(plan)
    loaded = codec.plan_from_json(payload)
    assert loaded.slots[0].conditioning is not None
    assert loaded.slots[0].conditioning.sync_offset_ms == pytest.approx(25.0)
    assert loaded.slots[0].conditioning.break_stop_bar == pytest.approx(48.0)

    # Legacy cache payload sin sync_offset_ms ni break_stop_bar
    legacy = json.loads(payload)
    del legacy["slots"][0]["conditioning"]["sync_offset_ms"]
    del legacy["slots"][0]["conditioning"]["break_stop_bar"]
    loaded_legacy = codec.plan_from_json(json.dumps(legacy))
    assert loaded_legacy.slots[0].conditioning is not None
    assert loaded_legacy.slots[0].conditioning.sync_offset_ms == 0.0
    assert loaded_legacy.slots[0].conditioning.break_stop_bar is None
    assert loaded_legacy.slots[0].conditioning.mix_in_end_beat is None


def test_long_mix_windows_64_plus_bars_with_break_stop_reason() -> None:
    from dj_automix.domain.models import MixStopReason

    # Track A con breakdown en compas 128 (beat 512) hasta cierre en compas 192 (beat 768) -> 64c
    track_a = TrackAnalysis(
        path=Path("D:/music/track_long_a.mp3"),
        bpm=128.0,
        camelot=CamelotKey(8, "A"),
        energy=0.8,
        duration_beats=768,
        segments=(
            Segment(SegmentKind.BODY, 0, 512),
            Segment(SegmentKind.BREAKDOWN, 512, 768),
        ),
        envelope=(0.5,) * 1024,
    )
    # Track B con primer kick en beat 0 y break en compas 64 (beat 256) -> MIX IN 64c (hasta break)
    track_b = TrackAnalysis(
        path=Path("D:/music/track_long_b.mp3"),
        bpm=128.0,
        camelot=CamelotKey(8, "A"),
        energy=0.82,
        duration_beats=768,
        segments=(Segment(SegmentKind.BODY, 0, 768),),
        envelope=(0.5,) * 1024,
        kick_times_seconds=(0.0,),
        break_anchors_beats=(256,),
    )
    cfg = MixerConfig()
    cond = calculate_mix_conditioning(track_a, track_b, cfg)

    out_win = cond.mix_out_window(cfg.bar_beats)
    in_win = cond.mix_in_window(cfg.bar_beats)

    assert out_win.start_bar == pytest.approx(128.0)
    assert out_win.end_bar == pytest.approx(192.0)
    assert out_win.bars == pytest.approx(64.0)
    assert out_win.stop_reason is MixStopReason.BREAK

    assert in_win.start_bar == pytest.approx(0.0)
    assert in_win.end_bar == pytest.approx(64.0)
    assert in_win.bars == pytest.approx(64.0)
    assert in_win.stop_reason is MixStopReason.BREAK

    assert cond.transition_beats == 256  # 64 compases sin tope rigido de 32c


def test_kick_energy_track_a_multiple_breaks_selects_post_break_window() -> None:
    from dj_automix.domain.models import MixStopReason
    from dj_automix.domain.policies import detect_kick_breaks

    # 200 compases: breaks en [50..60), [110..124) (76c) y [180..186) (14c < 32c)
    bars_a = [1.0] * 200
    for i in range(50, 60):
        bars_a[i] = 0.1
    for i in range(110, 124):
        bars_a[i] = 0.15
    for i in range(180, 186):
        bars_a[i] = 0.1

    breaks = detect_kick_breaks(bars_a)
    assert breaks == ((50, 60), (110, 124), (180, 186))

    track_a = TrackAnalysis(
        path=Path("D:/music/ringsta_synth.mp3"),
        bpm=143.6,
        camelot=CamelotKey(7, "B"),
        energy=0.77,
        duration_beats=800,
        segments=(
            Segment(SegmentKind.INTRO, 0, 8),
            Segment(SegmentKind.BODY, 8, 792),
            Segment(SegmentKind.OUTRO, 792, 800),
        ),
        envelope=(0.5,) * 1024,
        kick_energy_by_bar=tuple(bars_a),
    )
    track_b = TrackAnalysis(
        path=Path("D:/music/liquid_synth.mp3"),
        bpm=143.6,
        camelot=CamelotKey(8, "B"),
        energy=0.91,
        duration_beats=800,
        segments=(Segment(SegmentKind.BODY, 0, 800),),
        envelope=(0.5,) * 1024,
        kick_energy_by_bar=(1.0,) * 200,
    )
    cfg = MixerConfig()
    cond = calculate_mix_conditioning(track_a, track_b, cfg)
    out_win = cond.mix_out_window(cfg.bar_beats)

    # Ignora el break final corto (14c < 32c), arranca en post-break c.124 y frena en c.180 (56c)
    assert out_win.start_bar == pytest.approx(124.0)
    assert out_win.end_bar == pytest.approx(180.0)
    assert out_win.bars == pytest.approx(56.0)
    assert out_win.stop_reason is MixStopReason.BREAK


def test_kick_energy_track_b_continuous_with_micro_cuts_uses_64c_fallback() -> None:
    from dj_automix.domain.models import MixStopReason

    # Track B continuo con glitches de 1 compas (< min_drop_bars=2 -> no son breaks reales)
    bars_b = [1.0] * 254
    bars_b[0] = 0.0  # silencio inicial
    bars_b[1] = 0.0
    for i in (100, 160):
        bars_b[i] = 0.2

    track_a = TrackAnalysis(
        path=Path("D:/music/track_a_cont.mp3"),
        bpm=143.6,
        camelot=CamelotKey(7, "B"),
        energy=0.77,
        duration_beats=800,
        segments=(Segment(SegmentKind.BODY, 0, 800),),
        envelope=(0.5,) * 1024,
        kick_energy_by_bar=(1.0,) * 200,
    )
    track_b = TrackAnalysis(
        path=Path("D:/music/liquid_cont.mp3"),
        bpm=143.6,
        camelot=CamelotKey(8, "B"),
        energy=0.91,
        duration_beats=1016,
        segments=(
            Segment(SegmentKind.BODY, 0, 984),
            Segment(SegmentKind.OUTRO, 984, 1016),
        ),
        envelope=(0.5,) * 1024,
        kick_energy_by_bar=tuple(bars_b),
    )
    cfg = MixerConfig()
    cond = calculate_mix_conditioning(track_a, track_b, cfg)
    in_win = cond.mix_in_window(cfg.bar_beats)

    # Salta silencio inicial (2 compases), ignora micro-cortes y usa fallback 64c (nunca outro!)
    assert in_win.start_bar == pytest.approx(2.0)
    assert in_win.bars == pytest.approx(64.0)
    assert in_win.stop_reason is MixStopReason.QUADRATURE_FALLBACK


def test_mix_in_detects_local_drop_in_constant_energy_track() -> None:
    from dj_automix.domain.models import MixStopReason
    from dj_automix.domain.policies import detect_kick_breaks, detect_local_kick_drops

    # Energia constante en 1.0 con un break intermedio moderado (0.62 en compases 48..51)
    # El umbral global (0.45 * mediana) NO lo detecta, pero la caida local relativa SI.
    bars_b = [1.0] * 180
    for i in range(48, 52):
        bars_b[i] = 0.62

    assert detect_kick_breaks(bars_b) == ()
    assert detect_local_kick_drops(bars_b) == ((48, 52),)

    track_a = TrackAnalysis(
        path=Path("D:/music/track_a_local.mp3"),
        bpm=140.0,
        camelot=CamelotKey(7, "B"),
        energy=0.8,
        duration_beats=720,
        segments=(Segment(SegmentKind.BODY, 0, 720),),
        envelope=(0.5,) * 1024,
        kick_energy_by_bar=(1.0,) * 180,
    )
    track_b = TrackAnalysis(
        path=Path("D:/music/track_b_local.mp3"),
        bpm=140.0,
        camelot=CamelotKey(8, "B"),
        energy=0.9,
        duration_beats=720,
        segments=(Segment(SegmentKind.BODY, 0, 720),),
        envelope=(0.5,) * 1024,
        kick_energy_by_bar=tuple(bars_b),
    )
    cfg = MixerConfig()
    cond = calculate_mix_conditioning(track_a, track_b, cfg)
    in_win = cond.mix_in_window(cfg.bar_beats)

    assert in_win.start_bar == pytest.approx(0.0)
    assert in_win.end_bar == pytest.approx(48.0)
    assert in_win.bars == pytest.approx(48.0)
    assert in_win.stop_reason is MixStopReason.BREAK
    assert cond.mix_in_break_bar == pytest.approx(48.0)


def test_mix_in_rejects_trailing_fadeout_and_total_bars_sentinel() -> None:
    from dj_automix.domain.models import MixStopReason

    # Track de 260 compases con fadeout al final en compas 254..260 (cola final, NO break util)
    bars_b = [1.0] * 260
    for i in range(254, 260):
        bars_b[i] = 0.0

    track_a = TrackAnalysis(
        path=Path("D:/music/track_a_tail.mp3"),
        bpm=143.6,
        camelot=CamelotKey(7, "B"),
        energy=0.77,
        duration_beats=800,
        segments=(Segment(SegmentKind.BODY, 0, 800),),
        envelope=(0.5,) * 1024,
        kick_energy_by_bar=(1.0,) * 200,
    )
    track_b = TrackAnalysis(
        path=Path("D:/music/liquid_tail.mp3"),
        bpm=143.6,
        camelot=CamelotKey(8, "B"),
        energy=0.91,
        duration_beats=1040,
        segments=(Segment(SegmentKind.BODY, 0, 1040),),
        envelope=(0.5,) * 1024,
        kick_energy_by_bar=tuple(bars_b),
    )
    cfg = MixerConfig()
    cond = calculate_mix_conditioning(track_a, track_b, cfg)
    in_win = cond.mix_in_window(cfg.bar_beats)

    # No debe marcar B BRK c.254.0 ni extenderse a 260c; debe aplicar fallback acotado de 64c
    assert cond.mix_in_break_bar is None
    assert in_win.end_bar < 254.0
    assert in_win.bars == pytest.approx(64.0)
    assert in_win.stop_reason is MixStopReason.QUADRATURE_FALLBACK


def test_mix_out_ignores_short_outro_and_expands_to_64c_fallback() -> None:
    from dj_automix.domain.models import MixStopReason

    # Track sin breaks pero con un outro corto de 17c (como Mike Larry sin valleys)
    track_a = TrackAnalysis(
        path=Path("D:/music/short_outro_a.mp3"),
        bpm=180.0,
        camelot=CamelotKey(7, "B"),
        energy=0.89,
        duration_beats=1028,
        segments=(
            Segment(SegmentKind.BODY, 0, 960),
            Segment(SegmentKind.OUTRO, 960, 1028),  # 17c
        ),
        envelope=(0.5,) * 1024,
        kick_energy_by_bar=(1.0,) * 257,
    )
    track_b = TrackAnalysis(
        path=Path("D:/music/continuous_b.mp3"),
        bpm=143.6,
        camelot=CamelotKey(7, "B"),
        energy=0.77,
        duration_beats=780,
        segments=(Segment(SegmentKind.BODY, 0, 780),),
        envelope=(0.5,) * 1024,
        kick_energy_by_bar=(1.0,) * 195,
    )
    cfg = MixerConfig()
    cond = calculate_mix_conditioning(track_a, track_b, cfg)
    out_win = cond.mix_out_window(cfg.bar_beats)

    # No queda atrapado en el outro corto de 17c; abre 64c con quadrature_fallback
    assert out_win.bars == pytest.approx(64.0)
    assert out_win.stop_reason is MixStopReason.QUADRATURE_FALLBACK
