"""Serializacion JSON de modelos de dominio para la persistencia local.

Todo payload corrupto lanza `InvalidPlanError` con el campo culpable:
nunca se tragan errores silenciosamente.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import cast

from ...domain.models import (
    AnchorKind,
    CamelotKey,
    EnergyFeatures,
    EnergyScore,
    ExitWindowKind,
    InvalidPlanError,
    MetadataSource,
    MixConditioning,
    MixStopReason,
    PhaseTiming,
    PlanSlot,
    Segment,
    SegmentKind,
    SetPlan,
    SyncStatus,
    TrackAnalysis,
    TransitionFeedback,
    TransitionPhase,
    TransitionWindow,
)


# --------------------------------------------------------------------------
# API publica
# --------------------------------------------------------------------------
def track_to_json(track: TrackAnalysis) -> str:
    return json.dumps(track_to_dict(track), ensure_ascii=False)


def track_from_json(payload: str) -> TrackAnalysis:
    return track_from_dict(_load(payload))


def plan_to_json(plan: SetPlan) -> str:
    data: dict[str, object] = {"slots": [slot_to_dict(slot) for slot in plan.slots]}
    return json.dumps(data, ensure_ascii=False)


def plan_from_json(payload: str) -> SetPlan:
    data = _mapping(_load(payload), "plan")
    slots = tuple(_slot_from_dict(item) for item in _sequence(data.get("slots"), "slots"))
    return SetPlan(slots)


def feedback_to_json(feedback: TransitionFeedback) -> str:
    data: dict[str, object] = {
        "slot_index": feedback.slot_index,
        "label": feedback.label,
        "window": list(feedback.window.as_vector()),
        "note": feedback.note,
        "created_at": feedback.created_at.isoformat(),
    }
    return json.dumps(data, ensure_ascii=False, indent=2)


def feedback_from_json(payload: str) -> TransitionFeedback:
    data = _mapping(_load(payload), "feedback")
    return TransitionFeedback(
        slot_index=_integer(data.get("slot_index"), "slot_index"),
        label=_integer(data.get("label"), "label"),
        window=_window_from(data.get("window")),
        note=_text(data.get("note"), "note"),
        created_at=_timestamp(data.get("created_at")),
    )


# --------------------------------------------------------------------------
# Pistas
# --------------------------------------------------------------------------
def track_to_dict(track: TrackAnalysis) -> dict[str, object]:
    return {
        "path": str(track.path),
        "bpm": track.bpm,
        "camelot": str(track.camelot),
        "energy": track.energy,
        "energy_features": (
            None
            if track.energy_features is None
            else {
                "low_energy": track.energy_features.low_energy,
                "transient_density": track.energy_features.transient_density,
                "high_ratio": track.energy_features.high_ratio,
                "dynamic_contrast": track.energy_features.dynamic_contrast,
            }
        ),
        "energy_score": (
            None
            if track.energy_score is None
            else {
                "low": track.energy_score.low,
                "transients": track.energy_score.transients,
                "high": track.energy_score.high,
                "dynamics": track.energy_score.dynamics,
                "energy_score": track.energy_score.energy_score,
            }
        ),
        "bpm_cached": track.bpm_cached,
        "bpm_tag": track.bpm_tag,
        "bpm_inter_kick": track.bpm_inter_kick,
        "bpm_raw": track.bpm_raw if track.bpm_raw is not None else track.bpm,
        "key_raw": str(track.key_raw if track.key_raw is not None else track.camelot),
        "bpm_source": track.bpm_source.value,
        "key_source": track.key_source.value,
        "bpm_confidence": track.bpm_confidence,
        "key_confidence": track.key_confidence,
        "manual_override": track.manual_override,
        "needs_review": track.needs_review,
        "duration_beats": track.duration_beats,
        "segments": [
            {
                "kind": segment.kind.value,
                "start_beat": segment.start_beat,
                "end_beat": segment.end_beat,
            }
            for segment in track.segments
        ],
        "envelope": list(track.envelope),
        "kick_times_seconds": (
            list(track.kick_times_seconds) if track.kick_times_seconds else None
        ),
        "break_anchors_beats": (
            list(track.break_anchors_beats) if track.break_anchors_beats else None
        ),
        "kick_energy_by_bar": (
            list(track.kick_energy_by_bar) if track.kick_energy_by_bar else None
        ),
    }


def track_from_dict(raw: object) -> TrackAnalysis:
    data = _mapping(raw, "pista")
    bpm = _number(data.get("bpm"), "bpm")
    camelot = CamelotKey.parse(_text(data.get("camelot"), "camelot"))
    raw_key = data.get("key_raw")
    raw_bpm_source = data.get("bpm_source")
    raw_key_source = data.get("key_source")
    raw_override = data.get("manual_override")
    raw_needs_review = data.get("needs_review")
    return TrackAnalysis(
        path=Path(_text(data.get("path"), "path")),
        bpm=bpm,
        camelot=camelot,
        energy=_number(data.get("energy"), "energy"),
        energy_features=_energy_features_from(data.get("energy_features")),
        energy_score=_energy_score_from(data.get("energy_score")),
        bpm_cached=(
            bpm
            if "bpm_cached" not in data
            else _optional_number(data.get("bpm_cached"), "bpm_cached")
        ),
        bpm_tag=_optional_number(data.get("bpm_tag"), "bpm_tag"),
        bpm_inter_kick=_optional_number(
            data.get("bpm_inter_kick"), "bpm_inter_kick"
        ),
        bpm_raw=(
            bpm
            if "bpm_raw" not in data or data.get("bpm_raw") is None
            else _optional_number(data.get("bpm_raw"), "bpm_raw")
        ),
        key_raw=(
            camelot
            if raw_key is None
            else CamelotKey.parse(_text(raw_key, "key_raw"))
        ),
        bpm_source=(
            MetadataSource.DSP
            if raw_bpm_source is None
            else MetadataSource(_text(raw_bpm_source, "bpm_source"))
        ),
        key_source=(
            MetadataSource.DSP
            if raw_key_source is None
            else MetadataSource(_text(raw_key_source, "key_source"))
        ),
        bpm_confidence=_optional_number(data.get("bpm_confidence"), "bpm_confidence"),
        key_confidence=_optional_number(data.get("key_confidence"), "key_confidence"),
        manual_override=(
            False if raw_override is None else _flag(raw_override, "manual_override")
        ),
        needs_review=(
            False
            if raw_needs_review is None
            else _flag(raw_needs_review, "needs_review")
        ),
        duration_beats=_integer(data.get("duration_beats"), "duration_beats"),
        segments=tuple(_segment_from(item) for item in _sequence(data.get("segments"), "segments")),
        envelope=tuple(_number(v, "envelope") for v in _sequence(data.get("envelope"), "envelope")),
        kick_times_seconds=_optional_float_sequence(
            data.get("kick_times_seconds"), "kick_times_seconds"
        ),
        break_anchors_beats=_optional_int_sequence(
            data.get("break_anchors_beats"), "break_anchors_beats"
        ),
        kick_energy_by_bar=_optional_float_sequence(
            data.get("kick_energy_by_bar"), "kick_energy_by_bar"
        ),
    )


def _energy_features_from(raw: object) -> EnergyFeatures | None:
    if raw is None:
        return None
    data = _mapping(raw, "energy_features")
    return EnergyFeatures(
        low_energy=_number(data.get("low_energy"), "low_energy"),
        transient_density=_number(data.get("transient_density"), "transient_density"),
        high_ratio=_number(data.get("high_ratio"), "high_ratio"),
        dynamic_contrast=_number(data.get("dynamic_contrast"), "dynamic_contrast"),
    )


def _energy_score_from(raw: object) -> EnergyScore | None:
    if raw is None:
        return None
    data = _mapping(raw, "energy_score")
    return EnergyScore(
        low=_number(data.get("low"), "low"),
        transients=_number(data.get("transients"), "transients"),
        high=_number(data.get("high"), "high"),
        dynamics=_number(data.get("dynamics"), "dynamics"),
        energy_score=_number(data.get("energy_score"), "energy_score"),
    )


def _segment_from(raw: object) -> Segment:
    data = _mapping(raw, "segmento")
    return Segment(
        kind=SegmentKind(_text(data.get("kind"), "kind")),
        start_beat=_integer(data.get("start_beat"), "start_beat"),
        end_beat=_integer(data.get("end_beat"), "end_beat"),
    )


# --------------------------------------------------------------------------
# Plan
# --------------------------------------------------------------------------
def slot_to_dict(slot: PlanSlot) -> dict[str, object]:
    return {
        "index": slot.index,
        "entry_beat": slot.entry_beat,
        "exit_beat": slot.exit_beat,
        "approved": slot.approved,
        "track": track_to_dict(slot.track),
        "conditioning": _conditioning_to_dict(slot.conditioning),
    }


def _slot_from_dict(raw: object) -> PlanSlot:
    data = _mapping(raw, "slot")
    return PlanSlot(
        index=_integer(data.get("index"), "index"),
        track=track_from_dict(data.get("track")),
        entry_beat=_integer(data.get("entry_beat"), "entry_beat"),
        exit_beat=_integer(data.get("exit_beat"), "exit_beat"),
        approved=_flag(data.get("approved"), "approved"),
        conditioning=_conditioning_from_dict(data.get("conditioning")),
    )


def _conditioning_to_dict(cond: MixConditioning | None) -> dict[str, object] | None:
    if cond is None:
        return None
    return {
        "anchor_beat": cond.anchor_beat,
        "anchor_seconds": cond.anchor_seconds,
        "anchor_kind": cond.anchor_kind.value,
        "exit_start_beat": cond.exit_start_beat,
        "exit_end_beat": cond.exit_end_beat,
        "transition_beats": cond.transition_beats,
        "exit_kind": cond.exit_kind.value,
        "phase_timings": (
            [{"phase": t.phase.value, "share": t.share} for t in cond.phase_timings]
            if cond.phase_timings
            else None
        ),
        "sync_offset_ms": cond.sync_offset_ms,
        "break_stop_bar": cond.break_stop_bar,
        "mix_in_end_beat": cond.mix_in_end_beat,
        "mix_in_stop_reason": cond.mix_in_stop_reason.value,
        "mix_out_stop_reason": cond.mix_out_stop_reason.value,
        "heuristic_version": cond.heuristic_version,
        "mix_in_break_bar": cond.mix_in_break_bar,
        "sync_offset_samples": cond.sync_offset_samples,
        "tempo_ratio": cond.tempo_ratio,
        "target_bpm": cond.target_bpm,
        "ratio_requested": cond.ratio_requested,
        "sync_status": cond.sync_status.value,
        "capped_by_break": cond.capped_by_break,
        "length_delta_bars": cond.length_delta_bars,
    }


def _conditioning_from_dict(raw: object) -> MixConditioning | None:
    if raw is None:
        return None
    data = _mapping(raw, "conditioning")
    raw_offset = data.get("sync_offset_ms")
    raw_break_bar = data.get("break_stop_bar")
    raw_in_end = data.get("mix_in_end_beat")
    raw_in_reason = data.get("mix_in_stop_reason")
    raw_out_reason = data.get("mix_out_stop_reason")
    raw_version = data.get("heuristic_version")
    raw_in_break_bar = data.get("mix_in_break_bar")
    raw_offset_samples = data.get("sync_offset_samples")
    raw_tempo_ratio = data.get("tempo_ratio")
    raw_target_bpm = data.get("target_bpm")
    raw_ratio_requested = data.get("ratio_requested")
    raw_sync_status = data.get("sync_status")
    raw_capped = data.get("capped_by_break")
    raw_delta_bars = data.get("length_delta_bars")
    return MixConditioning(
        anchor_beat=_number(data.get("anchor_beat"), "anchor_beat"),
        anchor_seconds=_number(data.get("anchor_seconds"), "anchor_seconds"),
        anchor_kind=AnchorKind(_text(data.get("anchor_kind"), "anchor_kind")),
        exit_start_beat=_number(data.get("exit_start_beat"), "exit_start_beat"),
        exit_end_beat=_number(data.get("exit_end_beat"), "exit_end_beat"),
        transition_beats=_integer(data.get("transition_beats"), "transition_beats"),
        exit_kind=ExitWindowKind(_text(data.get("exit_kind"), "exit_kind")),
        phase_timings=_phase_timings_from(data.get("phase_timings")),
        sync_offset_ms=0.0 if raw_offset is None else _number(raw_offset, "sync_offset_ms"),
        break_stop_bar=(
            None if raw_break_bar is None else _number(raw_break_bar, "break_stop_bar")
        ),
        mix_in_end_beat=(
            None if raw_in_end is None else _number(raw_in_end, "mix_in_end_beat")
        ),
        mix_in_stop_reason=(
            MixStopReason.TRACK_END
            if raw_in_reason is None
            else MixStopReason(_text(raw_in_reason, "mix_in_stop_reason"))
        ),
        mix_out_stop_reason=(
            MixStopReason.QUADRATURE_FALLBACK
            if raw_out_reason is None
            else MixStopReason(_text(raw_out_reason, "mix_out_stop_reason"))
        ),
        heuristic_version=1 if raw_version is None else _integer(raw_version, "heuristic_version"),
        mix_in_break_bar=(
            None
            if raw_in_break_bar is None
            else _number(raw_in_break_bar, "mix_in_break_bar")
        ),
        sync_offset_samples=(
            0 if raw_offset_samples is None else _integer(raw_offset_samples, "sync_offset_samples")
        ),
        tempo_ratio=1.0 if raw_tempo_ratio is None else _number(raw_tempo_ratio, "tempo_ratio"),
        target_bpm=None if raw_target_bpm is None else _number(raw_target_bpm, "target_bpm"),
        ratio_requested=(
            1.0 if raw_ratio_requested is None else _number(raw_ratio_requested, "ratio_requested")
        ),
        sync_status=(
            SyncStatus.SYNC_LOCKED
            if raw_sync_status is None
            else SyncStatus(_text(raw_sync_status, "sync_status"))
        ),
        capped_by_break=False if raw_capped is None else _flag(raw_capped, "capped_by_break"),
        length_delta_bars=(
            0.0 if raw_delta_bars is None else _number(raw_delta_bars, "length_delta_bars")
        ),
    )


def _phase_timings_from(raw: object) -> tuple[PhaseTiming, ...] | None:
    if raw is None:
        return None
    items = _sequence(raw, "phase_timings")
    return tuple(
        PhaseTiming(
            phase=TransitionPhase(_text(_mapping(item, "phase_timing").get("phase"), "phase")),
            share=_number(_mapping(item, "phase_timing").get("share"), "share"),
        )
        for item in items
    )


# --------------------------------------------------------------------------
# Helpers de lectura tipada (payloads corruptos -> InvalidPlanError)
# --------------------------------------------------------------------------
def _load(payload: str) -> object:
    return json.loads(payload)


def _mapping(value: object, field: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise InvalidPlanError(f"campo {field}: se esperaba un objeto JSON")
    return cast(dict[str, object], value)


def _sequence(value: object, field: str) -> list[object]:
    if not isinstance(value, list):
        raise InvalidPlanError(f"campo {field}: se esperaba una lista JSON")
    return value


def _text(value: object, field: str) -> str:
    if not isinstance(value, str):
        raise InvalidPlanError(f"campo {field}: se esperaba texto")
    return value


def _integer(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise InvalidPlanError(f"campo {field}: se esperaba un entero")
    return value


def _number(value: object, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InvalidPlanError(f"campo {field}: se esperaba un numero")
    return float(value)


def _optional_number(value: object, field: str) -> float | None:
    if value is None:
        return None
    return _number(value, field)


def _flag(value: object, field: str) -> bool:
    if not isinstance(value, bool):
        raise InvalidPlanError(f"campo {field}: se esperaba true/false")
    return value


def _optional_float_sequence(value: object, field: str) -> tuple[float, ...] | None:
    if value is None:
        return None
    return tuple(_number(item, field) for item in _sequence(value, field))


def _optional_int_sequence(value: object, field: str) -> tuple[int, ...] | None:
    if value is None:
        return None
    return tuple(_integer(item, field) for item in _sequence(value, field))


def _window_from(raw: object) -> TransitionWindow:
    values = [_number(item, "window") for item in _sequence(raw, "window")]
    return TransitionWindow.from_vector(values)


def _timestamp(raw: object) -> datetime:
    moment = datetime.fromisoformat(_text(raw, "created_at"))
    if moment.tzinfo is None:
        raise InvalidPlanError("campo created_at: se esperaba una marca horaria con zona")
    return moment
