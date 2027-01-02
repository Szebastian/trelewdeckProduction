"""Politicas de dominio: ordenamiento, curvas de cabina, validacion y gate.

Todas las funciones son puras y deterministicas. Sin I/O, sin infraestructura.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from math import ceil, isfinite
from typing import Final

from .models import (
    MAX_BPM,
    MID_B_HARD_LIMIT,
    MIN_BPM,
    AnchorKind,
    CamelotKey,
    EnergyScore,
    ExitWindowKind,
    InvalidPlanError,
    MetadataSource,
    MixConditioning,
    MixerConfig,
    MixStopReason,
    PhaseTiming,
    SegmentKind,
    SetPlan,
    SyncStatus,
    SyncTelemetry,
    TrackAnalysis,
    TransitionKeyframe,
    TransitionPhase,
    TransitionWindow,
    Violation,
)

MID_B_INITIAL_HIGH: Final = "MID_B_INITIAL_HIGH"
LOW_B_INITIAL_HIGH: Final = "LOW_B_INITIAL_HIGH"
BASS_CLASH: Final = "BASS_CLASH"

_KEY_DISTANCE_MAX: Final = 6.0
_ENERGY_LIFT: Final = 0.5
_ENERGY_SCALE: Final = 0.5
_ENERGY_CURVE_WEIGHT: Final = 0.25
_ENERGY_COMPONENT_COUNT: Final = 4
_CURVE_START_ENERGY: Final = 0.25
_CURVE_END_ENERGY: Final = 0.8
AUDIO_SAMPLE_RATE: Final = 48_000
MIN_TEMPO_RATIO: Final = 0.5
MAX_TEMPO_RATIO: Final = 2.0
RATIO_CLAMP_EPS: Final = 1e-4
OUT_OF_RANGE_RATIO_DELTA: Final = 0.25
_BPM_OCTAVE_FACTORS: Final = (0.5, 1.0, 2.0)
_ENERGY_PERCENTILE_LOW: Final = 5.0
_ENERGY_PERCENTILE_HIGH: Final = 95.0
_EPS: Final = 1e-9

KICK_BREAK_THRESHOLD_RATIO: Final = 0.45
MIN_KICK_BREAK_BARS: Final = 4
FIRST_KICK_MATCHES: Final = 3
FIRST_KICK_TOLERANCE: Final = 0.12
LOCAL_DROP_WINDOW_BARS: Final = 16
LOCAL_DROP_THRESHOLD_RATIO: Final = 0.72
MIN_LOCAL_BREAK_BARS: Final = 2
MIN_MIX_OUT_BARS: Final = 32
MIN_MIX_IN_TAIL_BARS: Final = 16
DEFAULT_MIX_IN_FALLBACK_BARS: Final = 64
DEFAULT_MIX_OUT_FALLBACK_BARS: Final = 64


# --------------------------------------------------------------------------
# Utilidades numericas
# --------------------------------------------------------------------------
def clamp01(value: float) -> float:
    """Recorta al dominio [0, 1]."""
    return max(0.0, min(1.0, value))


def ramp(value: float, start: float, end: float) -> float:
    """Rampa lineal 0->1 entre `start` y `end` (0 fuera del rango)."""
    if end - start <= _EPS:
        raise InvalidPlanError(f"rampa degenerada: start={start}, end={end}")
    return clamp01((value - start) / (end - start))


def smoothstep(value: float) -> float:
    """Curva suave 0->1 (derivada cero en los extremos)."""
    t = clamp01(value)
    return t * t * (3.0 - 2.0 * t)


def phase_t(position: int, total: int) -> float:
    """Progreso normalizado (0, 1] al cierre del compas `position` de `total`."""
    if total < 1:
        raise InvalidPlanError(f"total de compases invalido: {total}")
    if not 0 <= position < total:
        raise InvalidPlanError(f"posicion de compase invalida: {position} (0..{total - 1})")
    return (position + 1) / total


def jog_phase_from_beats(
    position_beats: float, bar_beats: int = 4, downbeat_window: float = 0.14
) -> tuple[float, float, bool]:
    """Calcula (angle_deg [0, 360), bar_progress [0, 1), is_downbeat) del jog wheel."""
    safe_bar = max(1, bar_beats)
    safe_pos = max(0.0, float(position_beats))
    beat_in_bar = safe_pos % safe_bar
    progress = beat_in_bar / safe_bar
    angle_deg = progress * 360.0
    is_downbeat = beat_in_bar < downbeat_window
    return angle_deg, progress, is_downbeat


def jog_phase_from_samples(
    sample_pos: int, sample_rate: int, bpm: float, bar_beats: int = 4
) -> tuple[float, float, bool]:
    """Deriva el angulo/fase del jog wheel desde `sample_pos` y `bpm` reales."""
    if sample_rate <= 0 or bpm <= 0.0:
        return 0.0, 0.0, False
    beats = (max(0, sample_pos) / sample_rate) * (bpm / 60.0)
    return jog_phase_from_beats(beats, bar_beats=bar_beats)


def compute_sync_offset_samples(
    anchor_seconds: float, sample_rate: int = AUDIO_SAMPLE_RATE
) -> int:
    """Convierte el ancla del primer kick util de B a indice exacto de muestra."""
    if sample_rate <= 0 or anchor_seconds <= 0.0:
        return 0
    return int(round(anchor_seconds * sample_rate))


def validated_anchor_bpm(track_bpm: float, bpm_inter_kick: float | None) -> float:
    """Usa inter-kick BPM cuando es confiable; evita cache/tag discrepante."""
    base = float(track_bpm)
    if bpm_inter_kick is None or bpm_inter_kick <= 0:
        return base
    for factor in _BPM_OCTAVE_FACTORS:
        candidate = bpm_inter_kick * factor
        if abs(candidate - base) / max(base, _EPS) <= 0.08:
            return float(bpm_inter_kick)
    if abs(base - bpm_inter_kick) > 8.0:
        return float(bpm_inter_kick)
    return base


def anchor_sample_for_beat(
    anchor_beat: float, bpm: float, sample_rate: int = AUDIO_SAMPLE_RATE
) -> int:
    if bpm <= 0 or sample_rate <= 0:
        return 0
    seconds = max(0.0, float(anchor_beat)) * 60.0 / float(bpm)
    return compute_sync_offset_samples(seconds, sample_rate)


def quantized_launch_samples(
    *,
    deck_a_position_samples: int,
    deck_a_bpm: float,
    deck_b_anchor_beat: float,
    deck_b_bpm: float,
    sample_rate: int = AUDIO_SAMPLE_RATE,
    bar_beats: int = 4,
    latency_samples: int = 0,
    min_lead_beats: float = 0.0,
    deck_b_duration_samples: int | None = None,
) -> dict[str, int | float]:
    """Calcula arranque cuantizado de B al próximo beat/bar de A.

    Devuelve offsets en muestras para que el ancla/kick de B caiga alineada
    al objetivo de A, descontando latencia de buffer/salida.
    """
    sr = max(1, int(sample_rate))
    a_bpm = max(_EPS, float(deck_a_bpm))
    b_bpm = max(_EPS, float(deck_b_bpm))
    a_pos = max(0, int(deck_a_position_samples))
    b_anchor_sample = anchor_sample_for_beat(deck_b_anchor_beat, b_bpm, sr)
    beats_per_sample_a = a_bpm / (60.0 * sr)
    a_beats_now = a_pos * beats_per_sample_a
    latency_beats = (max(0, int(latency_samples)) / sr) * (a_bpm / 60.0)
    target = a_beats_now + latency_beats + max(0.0, float(min_lead_beats))
    bar = max(1, int(bar_beats))
    target_bar_beat = int(ceil(target / bar) * bar)
    if target_bar_beat - a_beats_now < max(0.0, float(min_lead_beats)):
        target_bar_beat += bar
    lat = max(0, int(latency_samples))
    # No se puede hacer seek negativo en B: avanza el compas objetivo hasta
    # que el inicio de B sea alcanzable (>= 0).
    max_start = (
        None if deck_b_duration_samples is None else max(0, int(deck_b_duration_samples))
    )
    for _ in range(64):
        target_sample_a = int(round(target_bar_beat * 60.0 * sr / a_bpm))
        deck_b_start_sample = int(target_sample_a - b_anchor_sample - lat)
        if deck_b_start_sample >= 0 and (
            max_start is None or deck_b_start_sample <= max_start
        ):
            break
        target_bar_beat += bar
    else:
        deck_b_start_sample = max(0, min(int(b_anchor_sample), max_start or 0))
    initial_offset_samples = int(deck_b_start_sample - a_pos)
    target_offset_samples = int(target_sample_a - (a_pos + b_anchor_sample))
    return {
        "launch_bar": int(target_bar_beat // bar),
        "launch_beat": int(target_bar_beat),
        "deck_a_sample": int(a_pos),
        "deck_a_target_sample": int(target_sample_a),
        "deck_b_anchor_sample": int(b_anchor_sample),
        "deck_b_start_sample": int(deck_b_start_sample),
        "latency_samples": int(lat),
        "initial_offset_samples": int(initial_offset_samples),
        "initial_offset_ms": round((initial_offset_samples / sr) * 1000.0, 3),
        "target_offset_ms": round((target_offset_samples / sr) * 1000.0, 3),
        "post_launch_drift_ms": 0.0,
    }


def resolve_bpm_octave(bpm_native: float, target_bpm: float) -> float:
    """Elige el armonico de octava (x0.5, x1.0, x2.0) mas cercano al BPM objetivo."""
    if bpm_native <= _EPS or target_bpm <= _EPS:
        return bpm_native
    return min(
        (bpm_native * factor for factor in _BPM_OCTAVE_FACTORS),
        key=lambda candidate: abs(candidate - target_bpm),
    )


REVIEW_MIN_BPM: Final = 115.0
REVIEW_MAX_BPM: Final = 170.0
_BPM_REVIEW_CONFIDENCE_MIN: Final = 0.45
_KEY_REVIEW_CONFIDENCE_MIN: Final = 0.35


def evaluate_needs_review(
    bpm: float,
    bpm_confidence: float | None,
    key_confidence: float | None,
    *,
    review_min_bpm: float = REVIEW_MIN_BPM,
    review_max_bpm: float = REVIEW_MAX_BPM,
) -> bool:
    """Marca revisión manual si el BPM queda fuera del rango techno o hay baja confianza."""
    if not isfinite(bpm) or bpm < review_min_bpm or bpm > review_max_bpm:
        return True
    if bpm_confidence is not None and bpm_confidence < _BPM_REVIEW_CONFIDENCE_MIN:
        return True
    return key_confidence is not None and key_confidence < _KEY_REVIEW_CONFIDENCE_MIN


def resolve_pool_bpm_octaves(tracks: Sequence[TrackAnalysis]) -> tuple[TrackAnalysis, ...]:
    """Corrige errores de octava (x0.5/x2) contra la mediana del pool.

    Solo ajusta pistas cuyo BPM proviene de DSP: respeta `manual_override` y
    la precedencia de tags. El BPM base (`bpm_raw`) se mantiene alineado con
    el BPM corregido y se recalcula `needs_review` sobre el valor final.
    """
    if len(tracks) < 3:
        return tuple(tracks)
    bpms = sorted(
        track.bpm_raw if track.bpm_raw is not None else track.bpm for track in tracks
    )
    median_bpm = bpms[len(bpms) // 2]
    resolved: list[TrackAnalysis] = []
    for track in tracks:
        if track.manual_override:
            resolved.append(track)
            continue
        base_bpm = track.bpm_raw if track.bpm_raw is not None else track.bpm
        effective_bpm = base_bpm
        if track.bpm_source is MetadataSource.DSP:
            folded = resolve_bpm_octave(base_bpm, median_bpm)
            if abs(folded - base_bpm) > 1.0 and MIN_BPM <= folded <= MAX_BPM:
                effective_bpm = round(folded, 2)
        needs_review = evaluate_needs_review(
            effective_bpm, track.bpm_confidence, track.key_confidence
        )
        if effective_bpm != base_bpm or needs_review != track.needs_review:
            resolved.append(
                replace(
                    track,
                    bpm=effective_bpm,
                    bpm_raw=effective_bpm,
                    needs_review=needs_review,
                )
            )
        else:
            resolved.append(track)
    return tuple(resolved)


def camelot_compatibility(
    key_a: CamelotKey | None,
    key_b: CamelotKey | None,
) -> dict[str, str | int | bool | None]:
    """Calcula compatibilidad armonica y distancia Camelot entre Deck A y Deck B."""
    if key_a is None or key_b is None:
        return {
            "key_a": str(key_a) if key_a is not None else None,
            "key_b": str(key_b) if key_b is not None else None,
            "camelot_distance": None,
            "is_harmonic_match": False,
        }
    return {
        "key_a": str(key_a),
        "key_b": str(key_b),
        "camelot_distance": key_a.circular_distance(key_b),
        "is_harmonic_match": key_a.is_compatible_with(key_b),
    }


def compute_tempo_coupling_detailed(
    bpm_native: float,
    target_bpm: float,
    *,
    min_ratio: float = MIN_TEMPO_RATIO,
    max_ratio: float = MAX_TEMPO_RATIO,
) -> tuple[float, float, float, float, SyncStatus]:
    """Devuelve `(ratio_requested, ratio_applied, bpm_effective, delta_bpm, sync_status)`."""
    if bpm_native <= _EPS or target_bpm <= _EPS:
        return 1.0, 1.0, max(_EPS, bpm_native), 0.0, SyncStatus.SYNC_LOCKED
    ratio_requested = target_bpm / bpm_native
    ratio_applied = max(min_ratio, min(max_ratio, ratio_requested))
    bpm_effective = bpm_native * ratio_applied
    delta_bpm = target_bpm - bpm_effective
    if abs(ratio_requested - ratio_applied) > RATIO_CLAMP_EPS:
        status = (
            SyncStatus.OUT_OF_RANGE
            if abs(ratio_requested - 1.0) > OUT_OF_RANGE_RATIO_DELTA
            else SyncStatus.SYNC_CLAMPED
        )
    else:
        status = SyncStatus.SYNC_LOCKED
    return ratio_requested, ratio_applied, bpm_effective, delta_bpm, status


def compute_tempo_coupling(
    bpm_native: float,
    target_bpm: float,
    *,
    min_ratio: float = MIN_TEMPO_RATIO,
    max_ratio: float = MAX_TEMPO_RATIO,
) -> tuple[float, float]:
    """Calcula `(ratio_applied, bpm_effective)` acoplados con el mismo factor exacto."""
    _req, applied, effective, _delta, _status = compute_tempo_coupling_detailed(
        bpm_native, target_bpm, min_ratio=min_ratio, max_ratio=max_ratio
    )
    return applied, effective


def compute_drift_ms(
    bpm_a: float,
    bpm_b_effective: float,
    *,
    bars: int = 64,
    bar_beats: int = 4,
) -> float:
    """Drift acumulado en ms entre A y B tras `bars` compases."""
    if bpm_a <= _EPS or bpm_b_effective <= _EPS or bars <= 0:
        return 0.0
    total_beats = bars * bar_beats
    duration_a_ms = total_beats * 60_000.0 / bpm_a
    duration_b_ms = total_beats * 60_000.0 / bpm_b_effective
    return duration_b_ms - duration_a_ms


def inter_kick_period_ms(kick_times_seconds: Sequence[float] | None) -> float | None:
    """Mediana de distancia inter-kick (ms) para verificar estabilidad ritmica."""
    if not kick_times_seconds or len(kick_times_seconds) < 2:
        return None
    gaps = sorted(
        (b - a) * 1000.0
        for a, b in zip(kick_times_seconds, kick_times_seconds[1:], strict=False)
        if b > a
    )
    if not gaps:
        return None
    return gaps[len(gaps) // 2]


def build_sync_telemetry(
    bpm_native: float,
    target_bpm: float,
    anchor_seconds: float,
    *,
    sample_rate: int = AUDIO_SAMPLE_RATE,
    bar_beats: int = 4,
    offset_ms: float | None = None,
) -> SyncTelemetry:
    """Construye la telemetria honesta de sincronia entre pista B y tempo maestro A."""
    ratio_req, ratio_app, bpm_effective, delta_bpm, status = (
        compute_tempo_coupling_detailed(bpm_native, target_bpm)
    )
    sync_samples = compute_sync_offset_samples(anchor_seconds, sample_rate)
    computed_offset_ms = (
        anchor_seconds * 1000.0 if offset_ms is None else float(offset_ms)
    )
    drift_64 = compute_drift_ms(
        target_bpm, bpm_effective, bars=64, bar_beats=bar_beats
    )
    return SyncTelemetry(
        bpm_native=round(bpm_native, 4),
        bpm_effective=round(bpm_effective, 4),
        ratio=round(ratio_app, 8),
        offset_ms=round(computed_offset_ms, 2),
        sync_offset_samples=sync_samples,
        drift_ms_at_64_bars=round(drift_64, 4),
        ratio_requested=round(ratio_req, 8),
        ratio_applied=round(ratio_app, 8),
        delta_bpm=round(delta_bpm, 4),
        sync_status=status,
    )


# --------------------------------------------------------------------------
# Fase 1: ordenamiento de tracks
# --------------------------------------------------------------------------
def key_compatibility(first: CamelotKey, second: CamelotKey) -> float:
    """1.0 = misma tonalidad; decae con la distancia circular Camelot."""
    return 1.0 - first.circular_distance(second) / _KEY_DISTANCE_MAX


def energy_curve_target(progress: float) -> float:
    """Energia objetivo: ascenso gradual desde el inicio hasta el cierre del set."""
    t = clamp01(progress)
    return _CURVE_START_ENERGY + (_CURVE_END_ENERGY - _CURVE_START_ENERGY) * t


def score_track_energies(
    tracks: Sequence[TrackAnalysis],
) -> tuple[TrackAnalysis, ...]:
    """Adjunta scores normalizados contra percentiles p5-p95 del pool."""
    features = [track.energy_features for track in tracks if track.energy_features is not None]
    if not features:
        return tuple(replace(track, energy_score=None) for track in tracks)

    low_values = [item.low_energy for item in features]
    transient_values = [item.transient_density for item in features]
    high_values = [item.high_ratio for item in features]
    dynamic_values = [item.dynamic_contrast for item in features]
    low_bounds = _percentile_bounds(low_values)
    transient_bounds = _percentile_bounds(transient_values)
    high_bounds = _percentile_bounds(high_values)
    dynamic_bounds = _percentile_bounds(dynamic_values)

    scored: list[TrackAnalysis] = []
    for track in tracks:
        item = track.energy_features
        if item is None:
            scored.append(replace(track, energy_score=None))
            continue
        low = _normalize_percentile(item.low_energy, low_bounds)
        transients = _normalize_percentile(item.transient_density, transient_bounds)
        high = _normalize_percentile(item.high_ratio, high_bounds)
        dynamics = _normalize_percentile(item.dynamic_contrast, dynamic_bounds)
        score = (low + transients + high + dynamics) / _ENERGY_COMPONENT_COUNT
        scored.append(
            replace(
                track,
                energy_score=EnergyScore(low, transients, high, dynamics, score),
            )
        )
    return tuple(scored)


def bpm_compatibility(first: float, second: float, cfg: MixerConfig) -> float:
    """Proximidad de tempo normalizada contra `max_bpm_gap`."""
    return clamp01(1.0 - abs(first - second) / cfg.max_bpm_gap)


def compatibility_score(
    previous: TrackAnalysis,
    candidate: TrackAnalysis,
    cfg: MixerConfig,
    target_energy: float | None = None,
) -> float:
    """Compatibilidad A→B por tempo, energia, curva objetivo y armonia."""
    key_part = key_compatibility(previous.camelot, candidate.camelot)
    bpm_part = bpm_compatibility(previous.bpm, candidate.bpm, cfg)
    previous_score = previous.energy_score
    candidate_score = candidate.energy_score
    if previous_score is None or candidate_score is None:
        energy_part = clamp01(
            _ENERGY_LIFT + _ENERGY_SCALE * (candidate.energy - previous.energy)
        )
        weight_sum = cfg.key_weight + cfg.bpm_weight + cfg.energy_weight
        weighted = (
            cfg.key_weight * key_part
            + cfg.bpm_weight * bpm_part
            + cfg.energy_weight * energy_part
        )
        return weighted / weight_sum

    energy_delta_part = clamp01(
        1.0 - abs(candidate_score.energy_score - previous_score.energy_score)
    )
    curve_target = (
        energy_curve_target(0.5) if target_energy is None else clamp01(target_energy)
    )
    curve_part = clamp01(1.0 - abs(candidate_score.energy_score - curve_target))
    weight_sum = (
        cfg.key_weight + cfg.bpm_weight + cfg.energy_weight + _ENERGY_CURVE_WEIGHT
    )
    weighted = (
        cfg.key_weight * key_part
        + cfg.bpm_weight * bpm_part
        + cfg.energy_weight * energy_delta_part
        + _ENERGY_CURVE_WEIGHT * curve_part
    )
    return weighted / weight_sum


def order_tracks(
    tracks: Sequence[TrackAnalysis], cfg: MixerConfig
) -> tuple[TrackAnalysis, ...]:
    """Ordena por score y curva energética, con desempate determinista por ruta."""
    if not tracks:
        return ()
    scored = score_track_energies(tracks)
    remaining = list(scored)
    has_energy_features = any(track.energy_score is not None for track in scored)
    if has_energy_features:
        start = min(
            remaining,
            key=lambda track: (
                abs(_track_energy_score(track) - energy_curve_target(0.0)),
                str(track.path),
            ),
        )
    else:
        start = min(remaining, key=lambda track: (track.energy, str(track.path)))
    remaining.remove(start)
    ordered = [start]
    while remaining:
        current = ordered[-1]
        progress = len(ordered) / (len(scored) - 1) if len(scored) > 1 else 1.0
        target = energy_curve_target(progress)
        best = min(
            remaining,
            key=lambda track: (
                -compatibility_score(current, track, cfg, target),
                str(track.path),
            ),
        )
        remaining.remove(best)
        ordered.append(best)
    return tuple(ordered)


def _track_energy_score(track: TrackAnalysis) -> float:
    return track.energy_score.energy_score if track.energy_score is not None else track.energy


def _percentile_bounds(values: Sequence[float]) -> tuple[float, float]:
    return (
        _percentile(values, _ENERGY_PERCENTILE_LOW),
        _percentile(values, _ENERGY_PERCENTILE_HIGH),
    )


def _percentile(values: Sequence[float], percentile: float) -> float:
    ordered = sorted(values)
    position = (len(ordered) - 1) * percentile / 100.0
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    fraction = position - lower
    return ordered[lower] + (ordered[upper] - ordered[lower]) * fraction


def _normalize_percentile(value: float, bounds: tuple[float, float]) -> float:
    low, high = bounds
    if high - low <= _EPS:
        return 0.5
    return clamp01((value - low) / (high - low))


def transition_overlap_beats(first_beats: int, second_beats: int, cfg: MixerConfig) -> int:
    """Solape en compases completos, ajustado a las cuadraturas 8/16/32."""
    max_bars = (min(first_beats, second_beats) - cfg.bar_beats) // cfg.bar_beats
    limit = min(cfg.transition_bars, max(max_bars, 0))
    quadratures = [bars for bars in cfg.quadrature_bars if bars <= limit]
    bars = max(quadratures) if quadratures else limit
    return bars * cfg.bar_beats


def calculate_mix_conditioning(
    prev: TrackAnalysis, current: TrackAnalysis, cfg: MixerConfig
) -> MixConditioning:
    """Calcula ancla de entrada en B y ventana de salida en A por estructura.

    Soporta ventanas largas de 64, 96 o 128+ compases sin tope fijo de 32.
    """
    # 1. Mix In: primer kick util de B (con precision sub-beat en ms)
    anchor_beat, anchor_sec, anchor_kind, sync_offset_ms = _find_mix_in_anchor(
        current, cfg
    )
    mix_in_end_beat, mix_in_stop_reason, mix_in_break_bar = _find_mix_in_end(
        current, anchor_beat, cfg
    )

    # 2. Mix Out: detectar break/ausencia de kick o fin natural de A (sin tope de 32c)
    exit_start, exit_end, exit_kind, break_stop_bar, mix_out_stop_reason = (
        _find_mix_out_window(prev, current, cfg)
    )

    # 2b. Compensacion simetrica: el tramo mas corto se acomoda al mas largo
    # respetando los breaks / no-kick como limite duro.
    (
        exit_start_f,
        mix_in_end_beat,
        capped_by_break,
        length_delta_bars,
    ) = _compensate_symmetric_lengths(
        prev,
        current,
        float(exit_start),
        float(exit_end),
        float(anchor_beat),
        float(mix_in_end_beat),
        mix_in_break_bar,
        exit_kind,
        cfg,
    )

    # 3. Transicion: solape alineado a compases respetando la longitud compensada (64/96/128+c)
    exit_span = max(0, int(round(exit_end - exit_start_f)))
    available_b = max(0, int(round(mix_in_end_beat - anchor_beat)))
    overlap_beats = _structural_overlap_beats(
        exit_span,
        available_b,
        prev.duration_beats,
        current.duration_beats,
        exit_kind,
        cfg,
    )

    # 4. Fases adaptativas: escalar/recortar segun la distancia real al break
    phase_timings = _calculate_adaptive_phases(prev, exit_start_f, overlap_beats, cfg)
    sync_offset_samples = compute_sync_offset_samples(anchor_sec, AUDIO_SAMPLE_RATE)
    ratio_req, ratio_app, _bpm_eff, _delta, sync_status = (
        compute_tempo_coupling_detailed(current.bpm, prev.bpm)
    )

    return MixConditioning(
        anchor_beat=float(anchor_beat),
        anchor_seconds=float(anchor_sec),
        anchor_kind=anchor_kind,
        exit_start_beat=exit_start_f,
        exit_end_beat=float(exit_end),
        transition_beats=overlap_beats,
        exit_kind=exit_kind,
        phase_timings=phase_timings,
        sync_offset_ms=sync_offset_ms,
        break_stop_bar=break_stop_bar,
        mix_in_end_beat=float(mix_in_end_beat),
        mix_in_stop_reason=mix_in_stop_reason,
        mix_out_stop_reason=mix_out_stop_reason,
        mix_in_break_bar=mix_in_break_bar,
        sync_offset_samples=sync_offset_samples,
        tempo_ratio=round(ratio_app, 8),
        target_bpm=round(prev.bpm, 4),
        ratio_requested=round(ratio_req, 8),
        sync_status=sync_status,
        capped_by_break=capped_by_break,
        length_delta_bars=length_delta_bars,
    )


def _compensate_symmetric_lengths(
    prev: TrackAnalysis,
    current: TrackAnalysis,
    exit_start: float,
    exit_end: float,
    anchor_beat: float,
    mix_in_end: float,
    mix_in_break_bar: float | None,
    exit_kind: ExitWindowKind,
    cfg: MixerConfig,
) -> tuple[float, float, bool, float]:
    """Expande el tramo mas corto hacia el mas largo sin cruzar breaks."""
    bar_beats = float(cfg.bar_beats)
    out_bars = max(0.0, (exit_end - exit_start) / bar_beats)
    in_bars = max(0.0, (mix_in_end - anchor_beat) / bar_beats)
    capped = False

    if out_bars + 0.5 < in_bars:
        # Expandir MIX OUT hacia atras en compases, frenando en el break anterior
        min_start_beat = 0.0
        if exit_kind in (
            ExitWindowKind.NO_KICK_TRUNCATED,
            ExitWindowKind.BREAKDOWN_TRUNCATED,
        ):
            min_start_beat = exit_start
        profile_a = _bar_energy_profile(prev, cfg)
        if profile_a:
            for _b_s, b_e in reversed(_combined_kick_breaks(profile_a)):
                if b_e * bar_beats <= exit_start:
                    min_start_beat = max(min_start_beat, float(b_e * bar_beats))
                    break
        desired_start = exit_end - in_bars * bar_beats
        new_start = max(min_start_beat, desired_start)
        if new_start > desired_start + 1e-3:
            capped = True
        exit_start = new_start
    elif in_bars + 0.5 < out_bars:
        # Expandir MIX IN hacia adelante, frenando en el break de B o cola final
        total_b_bars = max(1, current.duration_beats // cfg.bar_beats)
        max_end_beat = float(max(0, total_b_bars - MIN_MIX_IN_TAIL_BARS) * cfg.bar_beats)
        if mix_in_break_bar is not None:
            max_end_beat = min(max_end_beat, mix_in_break_bar * bar_beats)
        desired_end = anchor_beat + out_bars * bar_beats
        new_end = min(max_end_beat, desired_end)
        if new_end < desired_end - 1e-3:
            capped = True
        mix_in_end = max(mix_in_end, new_end)

    final_out_bars = max(0.0, (exit_end - exit_start) / bar_beats)
    final_in_bars = max(0.0, (mix_in_end - anchor_beat) / bar_beats)
    delta_bars = round(abs(final_out_bars - final_in_bars), 2)
    return exit_start, mix_in_end, capped, delta_bars


def detect_local_kick_drops(
    energy_by_bar: Sequence[float],
    *,
    start_bar: int = 0,
    window_bars: int = LOCAL_DROP_WINDOW_BARS,
    drop_ratio: float = LOCAL_DROP_THRESHOLD_RATIO,
    min_drop_bars: int = MIN_LOCAL_BREAK_BARS,
) -> tuple[tuple[int, int], ...]:
    """Detecta caidas locales relativas a la ventana previa de compases."""
    if not energy_by_bar or start_bar >= len(energy_by_bar):
        return ()
    drops: list[tuple[int, int]] = []
    run_start: int | None = None
    for idx in range(max(0, start_bar), len(energy_by_bar)):
        win_start = max(start_bar, idx - window_bars)
        history = [v for v in energy_by_bar[win_start:idx] if v > _EPS]
        if len(history) < max(2, min_drop_bars):
            continue
        history_sorted = sorted(history)
        local_ref = history_sorted[len(history_sorted) // 2]
        if energy_by_bar[idx] < local_ref * drop_ratio:
            if run_start is None:
                run_start = idx
        elif run_start is not None:
            if idx - run_start >= min_drop_bars:
                drops.append((run_start, idx))
            run_start = None
    if run_start is not None and len(energy_by_bar) - run_start >= min_drop_bars:
        drops.append((run_start, len(energy_by_bar)))
    return tuple(drops)


def detect_kick_breaks(
    energy_by_bar: Sequence[float],
    *,
    threshold_ratio: float = KICK_BREAK_THRESHOLD_RATIO,
    min_break_bars: int = MIN_KICK_BREAK_BARS,
) -> tuple[tuple[int, int], ...]:
    """Detecta tramos contiguos (start_bar, end_bar) sin kick relativo a la mediana."""
    if not energy_by_bar:
        return ()
    positives = sorted(v for v in energy_by_bar if v > _EPS)
    if not positives:
        return ()
    median = positives[len(positives) // 2]
    threshold = median * threshold_ratio
    breaks: list[tuple[int, int]] = []
    run_start: int | None = None
    for idx, value in enumerate(energy_by_bar):
        if value < threshold:
            if run_start is None:
                run_start = idx
        elif run_start is not None:
            if idx - run_start >= min_break_bars:
                breaks.append((run_start, idx))
            run_start = None
    if run_start is not None and len(energy_by_bar) - run_start >= min_break_bars:
        breaks.append((run_start, len(energy_by_bar)))
    return tuple(breaks)


def _bar_energy_profile(track: TrackAnalysis, cfg: MixerConfig) -> tuple[float, ...]:
    """Usa kick_energy_by_bar si existe; si no, re-muestrea envelope por compas."""
    if track.kick_energy_by_bar:
        return track.kick_energy_by_bar
    bar_count = max(1, (track.duration_beats + cfg.bar_beats - 1) // cfg.bar_beats)
    env = track.envelope
    if not env:
        return ()
    # Si el envelope es constante/sintetico (sin variacion), no inventar breaks
    if max(env) - min(env) <= _EPS:
        return ()
    profile: list[float] = []
    env_len = len(env)
    for bar_idx in range(bar_count):
        start = int(bar_idx * env_len / bar_count)
        end = max(start + 1, int((bar_idx + 1) * env_len / bar_count))
        chunk = env[start:min(env_len, end)]
        profile.append(sum(chunk) / len(chunk) if chunk else 0.0)
    return tuple(profile)


def _first_active_kick_bar(energy_by_bar: Sequence[float]) -> int:
    """Primer compas con kick real (sin silencio inicial)."""
    if not energy_by_bar:
        return 0
    positives = sorted(v for v in energy_by_bar if v > _EPS)
    if not positives:
        return 0
    threshold = positives[len(positives) // 2] * KICK_BREAK_THRESHOLD_RATIO
    for idx, value in enumerate(energy_by_bar):
        if value >= threshold:
            return idx
    return 0


def _find_mix_in_end(
    track: TrackAnalysis, anchor_beat: float, cfg: MixerConfig
) -> tuple[float, MixStopReason, float | None]:
    """Determina el corte real de MIX IN en B (descarta cola final / total_bars)."""
    min_window_beats = float(cfg.bar_beats)
    start_bar = int(anchor_beat // cfg.bar_beats)
    total_bars = max(1, track.duration_beats // cfg.bar_beats)
    max_valid_break_bar = max(0, total_bars - MIN_MIX_IN_TAIL_BARS)
    fallback_end = min(
        float(track.duration_beats),
        anchor_beat + DEFAULT_MIX_IN_FALLBACK_BARS * cfg.bar_beats,
    )

    def _is_valid_break_bar(bar: float) -> bool:
        return (
            bar * cfg.bar_beats >= anchor_beat + min_window_beats
            and bar < max_valid_break_bar
            and bar < total_bars
        )

    # 1. Breaks detectados por energia de kick (umbral global + caida local relativa)
    profile = _bar_energy_profile(track, cfg)
    if profile:
        global_breaks = [
            float(b_start)
            for b_start, _b_end in detect_kick_breaks(profile)
            if _is_valid_break_bar(float(b_start))
        ]
        local_drops = [
            float(b_start)
            for b_start, _b_end in detect_local_kick_drops(profile, start_bar=start_bar)
            if _is_valid_break_bar(float(b_start))
        ]
        candidates = sorted(set(global_breaks + local_drops))
        if candidates:
            chosen_bar = candidates[0]
            return float(chosen_bar * cfg.bar_beats), MixStopReason.BREAK, chosen_bar

    # 2. Break anchors explicitos (excluyendo cola final / total_bars)
    if track.break_anchors_beats:
        for b_beat in track.break_anchors_beats:
            b_bar = round(float(b_beat) / cfg.bar_beats, 2)
            if _is_valid_break_bar(b_bar):
                return float(b_beat), MixStopReason.BREAK, b_bar

    # 3. Breakdown estructural valido (no en la cola final)
    breakdown = track.segment(SegmentKind.BREAKDOWN)
    if breakdown:
        b_bar = round(float(breakdown.start_beat) / cfg.bar_beats, 2)
        if _is_valid_break_bar(b_bar):
            return float(breakdown.start_beat), MixStopReason.BREAK, b_bar

    # 4. Fallback acotado de entrada (max 64c, nunca total_bars ni break fantasma)
    return fallback_end, MixStopReason.QUADRATURE_FALLBACK, None


def _structural_overlap_beats(
    exit_span_beats: int,
    available_b_beats: int,
    first_duration_beats: int,
    second_duration_beats: int,
    exit_kind: ExitWindowKind,
    cfg: MixerConfig,
) -> int:
    """Solape en compases completos respetando la longitud compensada (sin tope de 16c).

    En pistas cortas (sin breaks) con duracion <= 2 * transition_bars se preserva la
    regla clasica `transition_overlap_beats` para no solapar el 100 % desde el inicio.
    """
    short_pair = (
        min(first_duration_beats, second_duration_beats)
        <= 2 * cfg.transition_bars * cfg.bar_beats
    )
    if short_pair and exit_kind not in (
        ExitWindowKind.NO_KICK_TRUNCATED,
        ExitWindowKind.BREAKDOWN_TRUNCATED,
    ):
        return transition_overlap_beats(
            first_duration_beats, second_duration_beats, cfg
        )
    usable_beats = min(exit_span_beats, available_b_beats)
    bars = max(0, usable_beats // cfg.bar_beats)
    if bars > 0:
        return bars * cfg.bar_beats
    return transition_overlap_beats(exit_span_beats, available_b_beats, cfg)


def _calculate_adaptive_phases(
    track: TrackAnalysis, exit_start: float, overlap_beats: int, cfg: MixerConfig
) -> tuple[PhaseTiming, ...] | None:
    if overlap_beats <= 0 or not track.break_anchors_beats:
        return None

    # Buscar el primer break dentro del solape de salida
    exit_end = exit_start + overlap_beats
    structural_event: int | None = None
    for b_beat in track.break_anchors_beats:
        if exit_start < b_beat < exit_end:
            structural_event = b_beat
            break

    if structural_event is None:
        return None

    progress_at_event = (structural_event - exit_start) / overlap_beats
    if not 0.15 <= progress_at_event <= 0.85:
        return None

    default_shares = {item.phase: item.share for item in cfg.phase_timings}
    entry_default = default_shares[TransitionPhase.ENTRY]
    mid_in_default = default_shares[TransitionPhase.MID_IN]
    low_swap_default = default_shares[TransitionPhase.LOW_SWAP]
    outro_default = default_shares[TransitionPhase.OUTRO_PREP]
    fader_default = default_shares[TransitionPhase.FADER_OUT]

    pre_sum = entry_default + mid_in_default
    post_sum = outro_default + fader_default

    # Anclar inicio de low_swap en el evento estructural escalando las fases previas
    target_start_low_swap = progress_at_event
    s1 = target_start_low_swap * (entry_default / pre_sum)
    s2 = target_start_low_swap * (mid_in_default / pre_sum)
    available_after = 1.0 - (s1 + s2)
    s3 = min(low_swap_default, max(0.08, available_after * 0.65))
    remaining = 1.0 - (s1 + s2 + s3)

    if remaining < 0.05:
        return None

    s4 = remaining * (outro_default / post_sum)
    s5 = remaining - s4

    if min(s1, s2, s3, s4, s5) <= _EPS:
        return None

    return (
        PhaseTiming(TransitionPhase.ENTRY, s1),
        PhaseTiming(TransitionPhase.MID_IN, s2),
        PhaseTiming(TransitionPhase.LOW_SWAP, s3),
        PhaseTiming(TransitionPhase.OUTRO_PREP, s4),
        PhaseTiming(TransitionPhase.FADER_OUT, s5),
    )


def _find_mix_in_anchor(
    track: TrackAnalysis, cfg: MixerConfig
) -> tuple[float, float, AnchorKind, float]:
    if track.kick_times_seconds:
        first_kick_sec = find_first_kick(track.kick_times_seconds, track.bpm)
        if first_kick_sec is None:
            first_kick_sec = track.kick_times_seconds[0]
        first_kick_beat = first_kick_sec * track.bpm / 60.0
        nearest_beat = round(first_kick_beat)
        offset_ms = (first_kick_beat - nearest_beat) * 60_000.0 / track.bpm
        return first_kick_beat, first_kick_sec, AnchorKind.KICK, round(offset_ms, 2)

    # Si tenemos energia por compas (kick o envelope), saltar silencio inicial
    profile = _bar_energy_profile(track, cfg)
    if profile:
        first_bar = _first_active_kick_bar(profile)
        if first_bar > 0:
            beat = float(first_bar * cfg.bar_beats)
            return beat, beat * 60.0 / track.bpm, AnchorKind.KICK, 0.0

    # Fallback si no hay kicks: mantener inicio del slot sin recortar el intro
    return 0.0, 0.0, AnchorKind.FALLBACK_START, 0.0


def find_first_kick(
    kick_times_seconds: Sequence[float],
    bpm: float,
) -> float | None:
    """Busca el inicio de una secuencia rítmica estable dentro del intro."""
    if not kick_times_seconds or bpm <= _EPS:
        return None
    period = 60.0 / bpm
    tolerance = period * FIRST_KICK_TOLERANCE
    kicks = tuple(sorted(kick_times_seconds))
    for candidate_index, candidate in enumerate(kicks):
        matches = 0
        for future in kicks[candidate_index + 1 :]:
            delta = future - candidate
            multiplier = round(delta / period)
            if multiplier < 1:
                continue
            if abs(delta - multiplier * period) <= tolerance:
                matches += 1
            if matches >= FIRST_KICK_MATCHES:
                return candidate
    return kicks[0]


def _combined_kick_breaks(
    profile: Sequence[float], *, start_bar: int = 0
) -> tuple[tuple[int, int], ...]:
    """Combina breaks globales y caidas locales relativas en intervalos ordenados."""
    raw = sorted(
        list(detect_kick_breaks(profile))
        + list(detect_local_kick_drops(profile, start_bar=start_bar))
    )
    if not raw:
        return ()
    merged: list[tuple[int, int]] = [raw[0]]
    for s, e in raw[1:]:
        prev_s, prev_e = merged[-1]
        if s <= prev_e:
            merged[-1] = (prev_s, max(prev_e, e))
        else:
            merged.append((s, e))
    return tuple(merged)


def _find_mix_out_window(
    track: TrackAnalysis, current: TrackAnalysis, cfg: MixerConfig
) -> tuple[int, int, ExitWindowKind, float | None, MixStopReason]:
    total_bars = max(1, track.duration_beats // cfg.bar_beats)

    # Prioridad 1: Breaks detectados por energia (global + caida local relativa).
    # Arranca en la cuadratura POSTERIOR al break util y FRENA en el proximo break
    # (sin cruzar un valle sin avisar).
    profile = _bar_energy_profile(track, cfg)
    if profile:
        kick_breaks = _combined_kick_breaks(profile)
        if kick_breaks:
            for idx in range(len(kick_breaks) - 1, -1, -1):
                b_start_bar, b_end_bar = kick_breaks[idx]
                if idx + 1 < len(kick_breaks):
                    next_break_start = kick_breaks[idx + 1][0]
                    end_bar = min(total_bars, next_break_start)
                    stop_reason = MixStopReason.BREAK
                else:
                    end_bar = total_bars
                    stop_reason = MixStopReason.BREAK
                span_bars = end_bar - b_end_bar
                if span_bars >= MIN_MIX_OUT_BARS:
                    start_beat = b_end_bar * cfg.bar_beats
                    end_beat = min(track.duration_beats, end_bar * cfg.bar_beats)
                    stop_bar = float(end_bar) if idx + 1 < len(kick_breaks) else float(b_start_bar)
                    return (
                        start_beat,
                        end_beat,
                        ExitWindowKind.BREAKDOWN_TRUNCATED,
                        round(stop_bar, 2),
                        stop_reason,
                    )

    # Prioridad 2: Breaks explicitos en la mitad final (permite ventanas largas)
    if track.break_anchors_beats:
        for b_beat in track.break_anchors_beats:
            if b_beat > track.duration_beats * 0.5:
                return (
                    b_beat,
                    track.duration_beats,
                    ExitWindowKind.NO_KICK_TRUNCATED,
                    round(b_beat / cfg.bar_beats, 2),
                    MixStopReason.NO_KICK,
                )

    # Prioridad 3: Breakdown detectado en la mitad final (permite ventanas de 64/96/128+c)
    breakdown = track.segment(SegmentKind.BREAKDOWN)
    if breakdown and breakdown.start_beat > track.duration_beats * 0.5:
        return (
            breakdown.start_beat,
            track.duration_beats,
            ExitWindowKind.BREAKDOWN_TRUNCATED,
            round(breakdown.start_beat / cfg.bar_beats, 2),
            MixStopReason.BREAK,
        )

    # Prioridad 4: Outro solo si cubre al menos MIN_MIX_OUT_BARS; si es un outro corto (~17c),
    # abrir ventana hacia atras hasta DEFAULT_MIX_OUT_FALLBACK_BARS (64c) para no atrapar la mezcla.
    outro = track.segment(SegmentKind.OUTRO)
    if outro:
        outro_bars = (outro.end_beat - outro.start_beat) // cfg.bar_beats
        if outro_bars >= MIN_MIX_OUT_BARS:
            return (
                outro.start_beat,
                outro.end_beat,
                ExitWindowKind.OUTRO,
                None,
                MixStopReason.OUTRO,
            )
        target_beats = max(
            cfg.transition_bars * cfg.bar_beats,
            DEFAULT_MIX_OUT_FALLBACK_BARS * cfg.bar_beats,
        )
        start = max(0, outro.end_beat - target_beats)
        return (
            start,
            outro.end_beat,
            ExitWindowKind.OUTRO,
            None,
            MixStopReason.QUADRATURE_FALLBACK,
        )

    # Fallback: ultimo bloque de cuadratura (64c si el track lo permite)
    body = track.segment(SegmentKind.BODY)
    if body:
        target_beats = max(
            cfg.transition_bars * cfg.bar_beats,
            DEFAULT_MIX_OUT_FALLBACK_BARS * cfg.bar_beats,
        )
        start = max(body.start_beat, body.end_beat - target_beats)
        return (
            start,
            body.end_beat,
            ExitWindowKind.BODY_FALLBACK,
            None,
            MixStopReason.QUADRATURE_FALLBACK,
        )

    start = max(0, track.duration_beats - cfg.transition_bars * cfg.bar_beats)
    return (
        start,
        track.duration_beats,
        ExitWindowKind.LEGACY_FULL,
        None,
        MixStopReason.QUADRATURE_FALLBACK,
    )


def condition_set_plan(plan: SetPlan, cfg: MixerConfig) -> SetPlan:
    """Aplica acondicionamiento estructural a todos los slots del plan."""
    slots = list(plan.slots)
    for i in range(1, len(slots)):
        prev_slot = slots[i - 1]
        current_slot = slots[i]
        
        conditioning = calculate_mix_conditioning(prev_slot.track, current_slot.track, cfg)

        # La salida de la anterior se ajusta para terminar donde termina la mezcla estructural
        slots[i - 1] = replace(
            prev_slot,
            exit_beat=int(conditioning.exit_end_beat),
        )
        
        # El actual se ajusta para empezar en su primer kick útil
        slots[i] = replace(
            current_slot,
            entry_beat=int(conditioning.anchor_beat),
            conditioning=conditioning,
        )

    return SetPlan(tuple(slots))


def estimated_set_duration_seconds(plan: SetPlan, cfg: MixerConfig) -> float:
    """Duración final calculada con la misma ley de solape que usa el renderer."""
    duration = sum(
        slot.duration_beats * 60.0 / slot.track.bpm for slot in plan.slots
    )
    for previous, current in zip(plan.slots, plan.slots[1:], strict=False):
        overlap = transition_overlap_beats(
            previous.duration_beats, current.duration_beats, cfg
        )
        duration -= overlap * 60.0 / previous.track.bpm
    return duration


# --------------------------------------------------------------------------
# Fase 2: curvas de cabina por compas
# --------------------------------------------------------------------------
def static_a_window() -> TransitionWindow:
    """Ventana sin transicion: canal A al 100 %, canal B en silencio."""
    return TransitionWindow(
        f_a=1.0, low_a=1.0, mid_a=1.0, high_a=1.0, f_b=0.0, low_b=0.0, mid_b=0.0, high_b=0.0
    )


def phase_bounds(
    cfg: MixerConfig, timings: tuple[PhaseTiming, ...] | None = None
) -> tuple[tuple[TransitionPhase, float, float], ...]:
    """Tramos normalizados (fase, inicio, fin) de la coreografia A -> B."""
    bounds: list[tuple[TransitionPhase, float, float]] = []
    cursor = 0.0
    actual_timings = timings if timings is not None else cfg.phase_timings
    last = len(actual_timings) - 1
    for index, timing in enumerate(actual_timings):
        end = 1.0 if index == last else min(1.0, cursor + timing.share)
        bounds.append((timing.phase, cursor, end))
        cursor = end
    return tuple(bounds)


def transition_phase_at(
    progress: float, cfg: MixerConfig, timings: tuple[PhaseTiming, ...] | None = None
) -> TransitionPhase:
    """Fase vigente en un progreso normalizado; los bordes cierran la fase previa."""
    t = clamp01(progress)
    if t <= 0.0:
        return TransitionPhase.ENTRY
    for phase, _start, end in phase_bounds(cfg, timings):
        if t <= end + _EPS:
            return phase
    return TransitionPhase.FADER_OUT


def _phase_windows(cfg: MixerConfig) -> tuple[TransitionWindow, ...]:
    """Ventanas objetivo K0..K5 en los bordes de las cinco fases."""
    mid_after_cut = float(clamp01(1.0 - cfg.mid_cut_share))
    return (
        TransitionWindow.from_vector((1.0, 1.0, 1.0, 1.0, 0.0, 0.0, 0.0, 1.0)),
        TransitionWindow.from_vector((1.0, 1.0, 1.0, 1.0, 1.0, 0.0, 0.0, 1.0)),
        TransitionWindow.from_vector((1.0, 1.0, 1.0, 1.0, 1.0, 0.0, 1.0, 1.0)),
        TransitionWindow.from_vector((1.0, 0.0, mid_after_cut, 1.0, 1.0, 1.0, 1.0, 1.0)),
        TransitionWindow.from_vector((1.0, 0.0, 0.0, 0.0, 1.0, 1.0, 1.0, 1.0)),
        TransitionWindow.from_vector((0.0, 0.0, 0.0, 0.0, 1.0, 1.0, 1.0, 1.0)),
    )


def transition_keyframes(
    total_bars: int, cfg: MixerConfig, timings: tuple[PhaseTiming, ...] | None = None
) -> tuple[TransitionKeyframe, ...]:
    """Keyframes de fases alineados a downbeats (enteros en cuadraturas 8/16/32)."""
    if total_bars < 1:
        raise InvalidPlanError(f"la transicion requiere al menos 1 compas: {total_bars}")
    windows = _phase_windows(cfg)
    keyframes = [
        TransitionKeyframe(
            phase=TransitionPhase.ENTRY,
            progress=0.0,
            bar=0.0,
            beat=0.0,
            window=windows[0],
        )
    ]
    for index, (phase, _start, end) in enumerate(phase_bounds(cfg, timings)):
        bar = end * total_bars
        keyframes.append(
            TransitionKeyframe(
                phase=phase,
                progress=end,
                bar=bar,
                beat=bar * cfg.bar_beats,
                window=windows[index + 1],
            )
        )
    return tuple(keyframes)


def _interpolate_window(
    start: TransitionWindow, end: TransitionWindow, amount: float
) -> TransitionWindow:
    values = tuple(
        clamp01(first + (second - first) * amount)
        for first, second in zip(start.as_vector(), end.as_vector(), strict=True)
    )
    return TransitionWindow.from_vector(values)


def cabin_curve(
    position: int, total: int, cfg: MixerConfig, timings: tuple[PhaseTiming, ...] | None = None
) -> TransitionWindow:
    """Ventana de cabina al cierre del compas `position` de una transicion de `total`."""
    progress = phase_t(position, total)
    windows = _phase_windows(cfg)
    for index, (_phase, start, end) in enumerate(phase_bounds(cfg, timings)):
        if progress <= end + _EPS:
            local = clamp01((progress - start) / (end - start))
            return _interpolate_window(windows[index], windows[index + 1], smoothstep(local))
    return windows[-1]


def transition_windows(cfg: MixerConfig) -> tuple[TransitionWindow, ...]:
    """Serie completa de ventanas (una por compas) de una transicion tipo."""
    return tuple(
        cabin_curve(position, cfg.transition_bars, cfg)
        for position in range(cfg.transition_bars)
    )


# --------------------------------------------------------------------------
# Validacion, penalizacion y loss
# --------------------------------------------------------------------------
def bass_clash_penalty(window: TransitionWindow, cfg: MixerConfig) -> float:
    """Anti-choque de graves en [0, 1].

    Penaliza solo cuando ambos faders estan altos (`>= bass_clash_f_threshold`)
    Y la suma de lows supera `bass_clash_low_sum`; crece con el exceso.
    """
    fader_excess = min(window.f_a, window.f_b) / cfg.bass_clash_f_threshold
    low_excess = (window.low_a + window.low_b) / cfg.bass_clash_low_sum
    if fader_excess < 1.0 or low_excess < 1.0:
        return 0.0
    return clamp01((fader_excess - 1.0) + (low_excess - 1.0))


def mid_initial_penalty(
    position: int, total: int, window: TransitionWindow, cfg: MixerConfig
) -> float:
    """Exceso de `midB` sobre el tope KILL durante la fase `entry`, en [0, 1]."""
    if transition_phase_at(phase_t(position, total), cfg) is not TransitionPhase.ENTRY:
        return 0.0
    excess = window.mid_b - cfg.mid_b_initial_max
    if excess <= 0.0:
        return 0.0
    span = MID_B_HARD_LIMIT - cfg.mid_b_initial_max
    if span <= _EPS:
        return 1.0
    return clamp01(excess / span)


def low_b_initial_penalty(
    position: int, total: int, window: TransitionWindow, cfg: MixerConfig
) -> float:
    """Exceso de `lowB` sobre KILL (0.0) durante la fase `entry`, en [0, 1]."""
    if transition_phase_at(phase_t(position, total), cfg) is not TransitionPhase.ENTRY:
        return 0.0
    return clamp01(window.low_b)


def validate_transition(
    position: int, total: int, window: TransitionWindow, cfg: MixerConfig
) -> tuple[Violation, ...]:
    """Reglas de cabina sobre una ventana; vacia si la ventana es legal."""
    violations: list[Violation] = []
    if mid_initial_penalty(position, total, window, cfg) > 0.0:
        violations.append(
            Violation(
                code=MID_B_INITIAL_HIGH,
                message=(
                    f"midB={window.mid_b:.3f} excede el tope {cfg.mid_b_initial_max} "
                    f"en entry (t={phase_t(position, total):.2f})"
                ),
            )
        )
    if low_b_initial_penalty(position, total, window, cfg) > 0.0:
        violations.append(
            Violation(
                code=LOW_B_INITIAL_HIGH,
                message=(
                    f"lowB={window.low_b:.3f} debe permanecer en KILL (0.0) "
                    f"durante entry (t={phase_t(position, total):.2f})"
                ),
            )
        )
    if bass_clash_penalty(window, cfg) > 0.0:
        violations.append(
            Violation(
                code=BASS_CLASH,
                message=(
                    f"fA={window.f_a:.2f}, fB={window.f_b:.2f}, "
                    f"lowA+lowB={window.low_a + window.low_b:.2f} "
                    f"> umbral {cfg.bass_clash_low_sum}"
                ),
            )
        )
    return tuple(violations)


def transition_loss(windows: Sequence[TransitionWindow], cfg: MixerConfig) -> float:
    """Loss de validacion (>= 0): choque de graves + entry fuera de KILL."""
    if not windows:
        return 0.0
    total = len(windows)
    penalties = [
        bass_clash_penalty(window, cfg)
        + mid_initial_penalty(position, total, window, cfg)
        + low_b_initial_penalty(position, total, window, cfg)
        for position, window in enumerate(windows)
    ]
    return sum(penalties) / total


# --------------------------------------------------------------------------
# Gate de aprobacion (Fase 1 -> Fase 2)
# --------------------------------------------------------------------------
def can_render(plan: SetPlan) -> bool:
    """True solo con >= 2 posiciones y el 100 % aprobado."""
    return len(plan.slots) >= 2 and plan.all_approved


def ensure_renderable(plan: SetPlan) -> None:
    """Gate obligatorio: lanza si la Fase 2 no esta habilitada."""
    if len(plan.slots) < 2:
        raise InvalidPlanError("se requieren al menos 2 posiciones para mezclar")
    plan.require_approved()
