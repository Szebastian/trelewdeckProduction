"""Modelos de dominio de dj_automix.

Inmutables (`frozen=True`), sin dependencias de infraestructura, con
validacion explicita en `__post_init__` y excepciones de dominio propias.
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from enum import StrEnum
from math import isfinite
from pathlib import Path
from typing import Final

MIN_BPM: Final = 60.0
MAX_BPM: Final = 200.0
MAX_ENVELOPE_POINTS: Final = 2048
MID_B_HARD_LIMIT: Final = 0.5
LABEL_POSITIVE: Final = 1
LABEL_NEGATIVE: Final = 0
WINDOW_SIZE: Final = 8
CONDITIONING_SCHEMA_VERSION: Final = 8
_PHASE_SHARE_TOLERANCE: Final = 1e-6

_CAMELOT_RE: Final = re.compile(r"^(?P<number>[1-9]|1[0-2])(?P<letter>[AB])$")


# --------------------------------------------------------------------------
# Excepciones de dominio
# --------------------------------------------------------------------------
class DomainError(Exception):
    """Base de todos los errores de dominio."""


class InvalidAnalysisError(DomainError):
    """Metadata/audio de una pista viola una invariante."""


class InvalidConfigError(DomainError):
    """Configuracion de cabina fuera de rango."""


class InvalidPlanError(DomainError):
    """El set plan no es valido (vacio, cues ilegales, indices duplicados)."""


class ApprovalError(DomainError):
    """Aprobacion referida a una posicion inexistente."""


class RenderGateError(DomainError):
    """Intento de Fase 2 sin aprobar el 100 % de las posiciones."""


class InvalidWindowError(DomainError):
    """Vector de cabina fuera de dominio."""


# --------------------------------------------------------------------------
# Clave Camelot
# --------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class CamelotKey:
    """Clave Camelot: 1..12, letra 'A' (menor) o 'B' (mayor)."""

    number: int
    letter: str

    def __post_init__(self) -> None:
        if not 1 <= self.number <= 12:
            raise InvalidAnalysisError(f"numero Camelot invalido: {self.number}")
        if self.letter not in ("A", "B"):
            raise InvalidAnalysisError(f"letra Camelot invalida: {self.letter!r}")

    @classmethod
    def parse(cls, raw: str) -> CamelotKey:
        match = _CAMELOT_RE.match(raw.strip().upper())
        if match is None:
            raise InvalidAnalysisError(f"clave Camelot invalida: {raw!r}")
        return cls(number=int(match.group("number")), letter=match.group("letter"))

    def circular_distance(self, other: CamelotKey) -> int:
        gap = abs(self.number - other.number)
        return min(gap, 12 - gap)

    def is_compatible_with(self, other: CamelotKey) -> bool:
        if self.number == other.number:
            return True
        same_letter_adjacent = self.letter == other.letter and self.circular_distance(other) == 1
        return same_letter_adjacent

    def __str__(self) -> str:
        return f"{self.number}{self.letter}"


# --------------------------------------------------------------------------
# Segmentos y analisis de pista
# --------------------------------------------------------------------------
class SegmentKind(StrEnum):
    """Estructura de una pista por compases."""

    INTRO = "intro"
    BODY = "body"
    BREAKDOWN = "breakdown"
    OUTRO = "outro"


@dataclass(frozen=True, slots=True)
class Segment:
    """Trecho contiguo de la pista medido en compases (beats)."""

    kind: SegmentKind
    start_beat: int
    end_beat: int

    def __post_init__(self) -> None:
        if self.start_beat < 0:
            raise InvalidAnalysisError(f"segmento con inicio negativo: {self.start_beat}")
        if self.end_beat <= self.start_beat:
            raise InvalidAnalysisError(
                f"segmento {self.kind.value} vacio: [{self.start_beat}, {self.end_beat})"
            )


@dataclass(frozen=True, slots=True)
class EnergyFeatures:
    """Mediciones espectrales y dinamicas del cuerpo del track."""

    low_energy: float
    transient_density: float
    high_ratio: float
    dynamic_contrast: float

    def __post_init__(self) -> None:
        values = (
            self.low_energy,
            self.transient_density,
            self.high_ratio,
            self.dynamic_contrast,
        )
        if any(not isfinite(value) for value in values):
            raise InvalidAnalysisError("las features de energía deben ser finitas")
        if not 0.0 <= self.low_energy <= 1.0:
            raise InvalidAnalysisError("low_energy debe estar en [0, 1]")
        if not self.transient_density >= 0.0:
            raise InvalidAnalysisError("transient_density no puede ser negativo")
        if not 0.0 <= self.high_ratio <= 1.0:
            raise InvalidAnalysisError("high_ratio debe estar en [0, 1]")
        if not self.dynamic_contrast >= 0.0:
            raise InvalidAnalysisError("dynamic_contrast no puede ser negativo")


@dataclass(frozen=True, slots=True)
class EnergyScore:
    """Componentes normalizados por pool y score energetico compuesto."""

    low: float
    transients: float
    high: float
    dynamics: float
    energy_score: float

    def __post_init__(self) -> None:
        components = (self.low, self.transients, self.high, self.dynamics, self.energy_score)
        if any(
            not isfinite(component) or not 0.0 <= component <= 1.0
            for component in components
        ):
            raise InvalidAnalysisError("los componentes de EnergyScore deben estar en [0, 1]")


class MetadataSource(StrEnum):
    """Origen de los metadatos de BPM o tonalidad."""

    TAG = "tag"
    DSP = "dsp"
    MANUAL = "manual"


@dataclass(frozen=True, slots=True)
class TrackAnalysis:
    """Resultado inmutable de analisis de una pista."""

    path: Path
    bpm: float
    camelot: CamelotKey
    energy: float
    duration_beats: int
    segments: tuple[Segment, ...]
    envelope: tuple[float, ...]
    energy_features: EnergyFeatures | None = None
    energy_score: EnergyScore | None = None
    bpm_cached: float | None = None
    bpm_tag: float | None = None
    bpm_inter_kick: float | None = None
    bpm_raw: float | None = None
    key_raw: CamelotKey | None = None
    bpm_source: MetadataSource = MetadataSource.DSP
    key_source: MetadataSource = MetadataSource.DSP
    bpm_confidence: float | None = None
    key_confidence: float | None = None
    manual_override: bool = False
    needs_review: bool = False
    kick_times_seconds: tuple[float, ...] | None = None
    break_anchors_beats: tuple[int, ...] | None = None
    kick_energy_by_bar: tuple[float, ...] | None = None

    def __post_init__(self) -> None:
        if not self.path.is_absolute():
            raise InvalidAnalysisError(f"la ruta debe ser absoluta: {self.path}")
        if not MIN_BPM <= self.bpm <= MAX_BPM:
            raise InvalidAnalysisError(f"BPM fuera de rango [{MIN_BPM}, {MAX_BPM}]: {self.bpm}")
        if not 0.0 <= self.energy <= 1.0:
            raise InvalidAnalysisError(f"energia fuera de [0, 1]: {self.energy}")
        if self.duration_beats < 1:
            raise InvalidAnalysisError(f"duracion invalida: {self.duration_beats} beats")
        self._validate_segments()
        self._validate_envelope()
        self._validate_bpm_metadata()
        self._validate_kicks()
        self._validate_breaks()
        self._validate_kick_energy_by_bar()

    def _validate_segments(self) -> None:
        if not self.segments:
            raise InvalidAnalysisError("la pista debe tener al menos un segmento")
        cursor = 0
        for segment in self.segments:
            if segment.start_beat < cursor:
                raise InvalidAnalysisError("segmentos solapados o desordenados")
            if segment.end_beat > self.duration_beats:
                raise InvalidAnalysisError(
                    f"segmento {segment.kind.value} excede la duracion de la pista"
                )
            cursor = segment.end_beat

    def _validate_envelope(self) -> None:
        if not 1 <= len(self.envelope) <= MAX_ENVELOPE_POINTS:
            raise InvalidAnalysisError(f"envelope con tamano invalido: {len(self.envelope)}")
        if any(not 0.0 <= value <= 1.0 for value in self.envelope):
            raise InvalidAnalysisError("el envelope debe estar normalizado en [0, 1]")

    def _validate_bpm_metadata(self) -> None:
        for label, value in (
            ("bpm_cached", self.bpm_cached),
            ("bpm_tag", self.bpm_tag),
            ("bpm_inter_kick", self.bpm_inter_kick),
            ("bpm_raw", self.bpm_raw),
        ):
            if value is not None and not MIN_BPM <= value <= MAX_BPM:
                raise InvalidAnalysisError(
                    f"{label} fuera de rango [{MIN_BPM}, {MAX_BPM}]: {value}"
                )
        for label, conf in (
            ("bpm_confidence", self.bpm_confidence),
            ("key_confidence", self.key_confidence),
        ):
            if conf is not None and (not isfinite(conf) or not 0.0 <= conf <= 1.0):
                raise InvalidAnalysisError(f"{label} debe estar en [0, 1]: {conf}")

    def segment(self, kind: SegmentKind) -> Segment | None:
        """Devuelve el primer segmento del tipo pedido, si existe."""
        for segment in self.segments:
            if segment.kind is kind:
                return segment
        return None

    def _validate_kicks(self) -> None:
        if self.kick_times_seconds is None:
            return
        previous = -1.0
        for value in self.kick_times_seconds:
            if not isfinite(value) or value < 0.0:
                raise InvalidAnalysisError("los kicks deben ser tiempos no negativos y finitos")
            if value < previous:
                raise InvalidAnalysisError("los kicks deben estar ordenados cronologicamente")
            previous = value

    def _validate_breaks(self) -> None:
        if self.break_anchors_beats is None:
            return
        previous = -1
        for value in self.break_anchors_beats:
            if value < 0 or value >= self.duration_beats:
                raise InvalidAnalysisError(f"break anchor fuera de rango: {value}")
            if value < previous:
                raise InvalidAnalysisError("los breaks deben estar ordenados")
            previous = value

    def _validate_kick_energy_by_bar(self) -> None:
        if self.kick_energy_by_bar is None:
            return
        if any(not isfinite(v) or v < 0.0 for v in self.kick_energy_by_bar):
            raise InvalidAnalysisError("kick_energy_by_bar debe contener valores >= 0 y finitos")


# --------------------------------------------------------------------------
# Acondicionamiento de mezcla (ancla B + cierre A)
# --------------------------------------------------------------------------
class AnchorKind(StrEnum):
    """Origen del punto de entrada del canal entrante."""

    KICK = "kick"
    FALLBACK_START = "fallback_start"


class ExitWindowKind(StrEnum):
    """Origen del recorte de salida del canal saliente."""

    OUTRO = "outro"
    BODY_FALLBACK = "body_fallback"
    BREAKDOWN_TRUNCATED = "breakdown_truncated"
    NO_KICK_TRUNCATED = "no_kick_truncated"
    LEGACY_FULL = "legacy_full"


class MixStopReason(StrEnum):
    """Motivo de cierre de una ventana MIX IN o MIX OUT."""

    BREAK = "break"
    OUTRO = "outro"
    NO_KICK = "no_kick"
    TRACK_END = "track_end"
    QUADRATURE_FALLBACK = "quadrature_fallback"
    MANUAL_OVERRIDE = "manual_override"


@dataclass(frozen=True, slots=True)
class MixWindowRange:
    """Rango en compases de una ventana MIX IN o MIX OUT para la UI."""

    start_bar: float
    end_bar: float
    bars: float
    stop_reason: MixStopReason

    def __post_init__(self) -> None:
        if any(not isfinite(v) for v in (self.start_bar, self.end_bar, self.bars)):
            raise InvalidPlanError("MixWindowRange contiene valores no finitos")
        if self.start_bar < 0.0 or self.end_bar < self.start_bar or self.bars < 0.0:
            raise InvalidPlanError("rango de ventana de mezcla invalido")


class SyncStatus(StrEnum):
    """Estado honesto de sincronia entre tempo nativo, ratio pedido y DSP real."""

    SYNC_LOCKED = "SYNC_LOCKED"
    SYNC_CLAMPED = "SYNC_CLAMPED"
    OUT_OF_RANGE = "OUT_OF_RANGE"


@dataclass(frozen=True, slots=True)
class SyncTelemetry:
    """Telemetria de sincronia entre canal entrante y tempo objetivo."""

    bpm_native: float
    bpm_effective: float
    ratio: float
    offset_ms: float
    sync_offset_samples: int
    drift_ms_at_64_bars: float
    ratio_requested: float = 1.0
    ratio_applied: float = 1.0
    delta_bpm: float = 0.0
    sync_status: SyncStatus = SyncStatus.SYNC_LOCKED

    def __post_init__(self) -> None:
        values = (
            self.bpm_native,
            self.bpm_effective,
            self.ratio,
            self.offset_ms,
            self.drift_ms_at_64_bars,
            self.ratio_requested,
            self.ratio_applied,
            self.delta_bpm,
        )
        if any(not isfinite(v) for v in values):
            raise InvalidPlanError("SyncTelemetry contiene valores no finitos")
        if (
            self.bpm_native <= 0.0
            or self.bpm_effective <= 0.0
            or self.ratio <= 0.0
            or self.ratio_requested <= 0.0
            or self.ratio_applied <= 0.0
        ):
            raise InvalidPlanError("BPM y ratio de SyncTelemetry deben ser positivos")


@dataclass(frozen=True, slots=True)
class MixConditioning:
    """Ancla de entrada de B y ventana de salida de A para un cruce."""

    anchor_beat: float
    anchor_seconds: float
    anchor_kind: AnchorKind
    exit_start_beat: float
    exit_end_beat: float
    transition_beats: int
    exit_kind: ExitWindowKind
    phase_timings: tuple[PhaseTiming, ...] | None = None
    sync_offset_ms: float = 0.0
    break_stop_bar: float | None = None
    mix_in_end_beat: float | None = None
    mix_in_stop_reason: MixStopReason = MixStopReason.TRACK_END
    mix_out_stop_reason: MixStopReason = MixStopReason.QUADRATURE_FALLBACK
    heuristic_version: int = CONDITIONING_SCHEMA_VERSION
    mix_in_break_bar: float | None = None
    sync_offset_samples: int = 0
    tempo_ratio: float = 1.0
    target_bpm: float | None = None
    ratio_requested: float = 1.0
    sync_status: SyncStatus = SyncStatus.SYNC_LOCKED
    capped_by_break: bool = False
    length_delta_bars: float = 0.0

    def __post_init__(self) -> None:
        values = (
            self.anchor_beat,
            self.anchor_seconds,
            self.exit_start_beat,
            self.exit_end_beat,
            self.sync_offset_ms,
        )
        if any(not isfinite(value) for value in values):
            raise InvalidPlanError("el acondicionamiento contiene valores no finitos")
        if self.mix_in_end_beat is not None and (
            not isfinite(self.mix_in_end_beat) or self.mix_in_end_beat < self.anchor_beat
        ):
            raise InvalidPlanError("mix_in_end_beat invalido")
        if self.break_stop_bar is not None and (
            not isfinite(self.break_stop_bar) or self.break_stop_bar < 0.0
        ):
            raise InvalidPlanError("break_stop_bar invalido")
        if self.anchor_beat < 0.0 or self.anchor_seconds < 0.0:
            raise InvalidPlanError("el ancla de mezcla no puede ser negativa")
        if self.exit_start_beat < 0.0 or self.exit_end_beat < self.exit_start_beat:
            raise InvalidPlanError("ventana de salida invalida")
        if self.transition_beats < 0:
            raise InvalidPlanError("los beats de transicion no pueden ser negativos")

    def mix_in_window(self, bar_beats: int = 4) -> MixWindowRange:
        """Ventana MIX IN en compases (desde el primer kick util hasta break o cierre)."""
        end = self.mix_in_end_beat if self.mix_in_end_beat is not None else self.anchor_beat
        start_bar = round(self.anchor_beat / bar_beats, 2)
        end_bar = round(end / bar_beats, 2)
        return MixWindowRange(
            start_bar=start_bar,
            end_bar=end_bar,
            bars=round(max(0.0, end_bar - start_bar), 2),
            stop_reason=self.mix_in_stop_reason,
        )

    def mix_out_window(self, bar_beats: int = 4) -> MixWindowRange:
        """Ventana MIX OUT en compases (sin limite rigido de 32 compases)."""
        start_bar = round(self.exit_start_beat / bar_beats, 2)
        end_bar = round(self.exit_end_beat / bar_beats, 2)
        return MixWindowRange(
            start_bar=start_bar,
            end_bar=end_bar,
            bars=round(max(0.0, end_bar - start_bar), 2),
            stop_reason=self.mix_out_stop_reason,
        )


# --------------------------------------------------------------------------
# Plan del set
# --------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class PlanSlot:
    """Posicion del set: pista + region de reproduccion en beats."""

    index: int
    track: TrackAnalysis
    entry_beat: int
    exit_beat: int
    approved: bool = False
    conditioning: MixConditioning | None = None

    def __post_init__(self) -> None:
        if self.index < 0:
            raise InvalidPlanError(f"indice de slot invalido: {self.index}")
        if self.entry_beat < 0:
            raise InvalidPlanError(f"cue de entrada negativo: {self.entry_beat}")
        if self.exit_beat <= self.entry_beat:
            raise InvalidPlanError(
                f"cues invalidos en slot {self.index}: [{self.entry_beat}, {self.exit_beat})"
            )
        if self.exit_beat > self.track.duration_beats:
            raise InvalidPlanError(
                f"cue de salida {self.exit_beat} excede la duracion "
                f"{self.track.duration_beats} del slot {self.index}"
            )

    @property
    def duration_beats(self) -> int:
        return self.exit_beat - self.entry_beat


@dataclass(frozen=True, slots=True)
class SetPlan:
    """Orden completo del set con estado de aprobacion por posicion."""

    slots: tuple[PlanSlot, ...]

    def __post_init__(self) -> None:
        if not self.slots:
            raise InvalidPlanError("el plan no puede estar vacio")
        expected = tuple(range(len(self.slots)))
        actual = tuple(slot.index for slot in self.slots)
        if actual != expected:
            raise InvalidPlanError(f"indices de slot no contiguos: {actual}")

    @property
    def pending_indices(self) -> tuple[int, ...]:
        return tuple(slot.index for slot in self.slots if not slot.approved)

    @property
    def all_approved(self) -> bool:
        return not self.pending_indices

    def slot(self, index: int) -> PlanSlot:
        if not 0 <= index < len(self.slots):
            raise ApprovalError(f"posicion {index} inexistente (0..{len(self.slots) - 1})")
        return self.slots[index]

    def approve(self, index: int) -> SetPlan:
        slot = self.slot(index)
        if slot.approved:
            return self
        return self._replaced(index, replace(slot, approved=True))

    def approve_all(self) -> SetPlan:
        return SetPlan(tuple(replace(slot, approved=True) for slot in self.slots))

    def with_cues(self, index: int, entry_beat: int, exit_beat: int) -> SetPlan:
        slot = self.slot(index)
        return self._replaced(index, replace(slot, entry_beat=entry_beat, exit_beat=exit_beat))

    def swap(self, first: int, second: int) -> SetPlan:
        left = self.slot(first)
        right = self.slot(second)
        slots = list(self.slots)
        slots[first], slots[right.index] = right, left
        reindexed = tuple(replace(slot, index=i) for i, slot in enumerate(slots))
        return SetPlan(reindexed)

    def move(self, source: int, target: int) -> SetPlan:
        """Mueve la posicion `source` a `target` y reindexa el plan.

        Reordenar cambia las transiciones entrantes y salientes del bloque
        afectado, por lo que se retira la aprobacion de esas posiciones para
        que el gate de Fase 2 vuelva a exigir revision.
        """
        moving = self.slot(source)
        self.slot(target)
        if source == target:
            return self
        slots = list(self.slots)
        slots.pop(source)
        slots.insert(target, moving)
        first_affected = max(0, min(source, target) - 1)
        last_affected = min(len(slots) - 1, max(source, target) + 1)
        reordered = tuple(
            replace(
                slot,
                index=index,
                approved=slot.approved and not first_affected <= index <= last_affected,
            )
            for index, slot in enumerate(slots)
        )
        return SetPlan(reordered)

    def require_approved(self) -> None:
        """Gate de Fase 2: lanza RenderGateError si falta aprobar algo."""
        pending = self.pending_indices
        if pending:
            raise RenderGateError(
                f"faltan {len(pending)} posiciones por aprobar: {list(pending)}"
            )

    def _replaced(self, index: int, slot: PlanSlot) -> SetPlan:
        slots = list(self.slots)
        slots[index] = slot
        return SetPlan(tuple(slots))


# --------------------------------------------------------------------------
# Vector de cabina y feedback
# --------------------------------------------------------------------------
class TransitionPhase(StrEnum):
    """Fases de la coreografía de mezcla A -> B alineadas a compases."""

    ENTRY = "entry"
    MID_IN = "mid_in"
    LOW_SWAP = "low_swap"
    OUTRO_PREP = "outro_prep"
    FADER_OUT = "fader_out"


TRANSITION_PHASE_ORDER: Final = (
    TransitionPhase.ENTRY,
    TransitionPhase.MID_IN,
    TransitionPhase.LOW_SWAP,
    TransitionPhase.OUTRO_PREP,
    TransitionPhase.FADER_OUT,
)


@dataclass(frozen=True, slots=True)
class PhaseTiming:
    """Participación de una fase dentro de la cuadratura total (0..1)."""

    phase: TransitionPhase
    share: float

    def __post_init__(self) -> None:
        if not isfinite(self.share) or not 0.0 < self.share <= 1.0:
            raise InvalidConfigError(
                f"share inválido para la fase {self.phase.value}: {self.share}"
            )


DEFAULT_PHASE_TIMINGS: Final = (
    PhaseTiming(TransitionPhase.ENTRY, 0.125),
    PhaseTiming(TransitionPhase.MID_IN, 0.25),
    PhaseTiming(TransitionPhase.LOW_SWAP, 0.25),
    PhaseTiming(TransitionPhase.OUTRO_PREP, 0.125),
    PhaseTiming(TransitionPhase.FADER_OUT, 0.25),
)


@dataclass(frozen=True, slots=True)
class TransitionWindow:
    """u_t = [fA, lowA, midA, highA, fB, lowB, midB, highB] en [0, 1]."""

    f_a: float
    low_a: float
    mid_a: float
    high_a: float
    f_b: float
    low_b: float
    mid_b: float
    high_b: float

    def __post_init__(self) -> None:
        for name, value in zip(self._names(), self.as_vector(), strict=True):
            if not 0.0 <= value <= 1.0:
                raise InvalidWindowError(f"{name} fuera de [0, 1]: {value}")

    @staticmethod
    def _names() -> tuple[str, ...]:
        return ("fA", "lowA", "midA", "highA", "fB", "lowB", "midB", "highB")

    @classmethod
    def from_vector(cls, values: Sequence[float]) -> TransitionWindow:
        if len(values) != WINDOW_SIZE:
            raise InvalidWindowError(f"se esperaban {WINDOW_SIZE} valores, llegaron {len(values)}")
        return cls(*values)

    def as_vector(self) -> tuple[float, ...]:
        return (
            self.f_a,
            self.low_a,
            self.mid_a,
            self.high_a,
            self.f_b,
            self.low_b,
            self.mid_b,
            self.high_b,
        )

    def channel_a(self) -> tuple[float, float, float, float]:
        return (self.f_a, self.low_a, self.mid_a, self.high_a)

    def channel_b(self) -> tuple[float, float, float, float]:
        return (self.f_b, self.low_b, self.mid_b, self.high_b)


@dataclass(frozen=True, slots=True)
class TransitionKeyframe:
    """Punto de anclaje de fases expuesto a la UI y al gate de aprobación."""

    phase: TransitionPhase
    progress: float
    bar: float
    beat: float
    window: TransitionWindow

    def __post_init__(self) -> None:
        values = (self.progress, self.bar, self.beat)
        if any(not isfinite(value) for value in values):
            raise InvalidWindowError("el keyframe contiene valores no finitos")
        if not 0.0 <= self.progress <= 1.0:
            raise InvalidWindowError(f"progress fuera de [0, 1]: {self.progress}")
        if self.bar < 0.0 or self.beat < 0.0:
            raise InvalidWindowError("la posición del keyframe no puede ser negativa")


@dataclass(frozen=True, slots=True)
class Violation:
    """Infraccion de una regla de cabina detectada en validacion/loss."""

    code: str
    message: str


@dataclass(frozen=True, slots=True)
class TransitionFeedback:
    """Ejemplo supervisionado de una transicion (aprendizaje incremental)."""

    slot_index: int
    label: int
    window: TransitionWindow
    note: str = ""
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def __post_init__(self) -> None:
        if self.label not in (LABEL_NEGATIVE, LABEL_POSITIVE):
            raise InvalidPlanError(f"label invalido: {self.label} (esperado 0 o 1)")


@dataclass(frozen=True, slots=True)
class RenderResult:
    """Salida de la Fase 2: archivo renderizado, curvas y keyframes por borde."""

    output_path: Path
    duration_beats: int
    boundary_windows: tuple[TransitionWindow, ...]
    boundary_keyframes: tuple[tuple[TransitionKeyframe, ...], ...] = ()


# --------------------------------------------------------------------------
# Captura MIDI (Fase 1 - Dataset de referencia)
# --------------------------------------------------------------------------
class MidiParam(StrEnum):
    """Parámetros de mezcla mapeables a MIDI (sin crossfader)."""

    FADER_A = "fader_a"
    FADER_B = "fader_b"
    EQ_LOW_A = "eq_low_a"
    EQ_LOW_B = "eq_low_b"
    EQ_MID_A = "eq_mid_a"
    EQ_MID_B = "eq_mid_b"
    EQ_HIGH_A = "eq_high_a"
    EQ_HIGH_B = "eq_high_b"
    PITCH_A = "pitch_a"
    PITCH_B = "pitch_b"


class MidiMarker(StrEnum):
    """Hitos y acciones de práctica grabables por botón MIDI."""

    REC_TOGGLE = "REC_TOGGLE"
    PAUSE_TOGGLE = "PAUSE_TOGGLE"
    MARK_IN = "MARK_IN"
    SWAP_LOW = "SWAP_LOW"
    MARK_OUT = "MARK_OUT"


MIDI_DETENT_CENTER: Final = 0.5
MIDI_MAX_DEADZONE: Final = 0.15
MIDI_PITCH_RANGE_PCT: Final = 8.0


def normalize_midi_value(
    raw_norm: float,
    *,
    inverted: bool = False,
    deadzone: float = 0.0,
    detent_center: bool = False,
) -> float:
    """Normaliza un valor MIDI [0, 1] aplicando inversión y zona muerta/detent central."""
    clamped = max(0.0, min(1.0, float(raw_norm)))
    value = 1.0 - clamped if inverted else clamped
    dz = max(0.0, min(MIDI_MAX_DEADZONE, float(deadzone)))
    if detent_center and dz > 0.0:
        if abs(value - MIDI_DETENT_CENTER) <= dz:
            return MIDI_DETENT_CENTER
        if value < MIDI_DETENT_CENTER:
            span = max(1e-6, MIDI_DETENT_CENTER - dz)
            return max(0.0, (value / span) * MIDI_DETENT_CENTER)
        span = max(1e-6, 1.0 - (MIDI_DETENT_CENTER + dz))
        return min(
            1.0,
            MIDI_DETENT_CENTER
            + ((value - (MIDI_DETENT_CENTER + dz)) / span) * (1.0 - MIDI_DETENT_CENTER),
        )
    if dz > 0.0:
        if value <= dz:
            return 0.0
        if value >= 1.0 - dz:
            return 1.0
        return (value - dz) / max(1e-6, 1.0 - 2.0 * dz)
    return value


def midi_norm_to_pitch_pct(value_norm: float, range_pct: float = MIDI_PITCH_RANGE_PCT) -> float:
    """Convierte un valor MIDI normalizado [0, 1] a porcentaje de pitch centrado en 0.0%."""
    clamped = max(0.0, min(1.0, float(value_norm)))
    return round((clamped - MIDI_DETENT_CENTER) * 2.0 * range_pct, 2)


@dataclass(frozen=True, slots=True)
class MidiMappingEntry:
    """Mapeo de un mensaje MIDI (CC o Note) a un parámetro/marcador."""

    channel: int
    control: int  # CC number or Note number
    param: MidiParam | None = None
    marker: MidiMarker | None = None
    msg_type: str = "cc"  # "cc" o "note"
    inverted: bool = False
    deadzone: float = 0.0
    detent_center: bool = False

    def apply_conditioning(self, raw_norm: float) -> float:
        """Aplica inversión y zona muerta/detent central al valor MIDI crudo."""
        return normalize_midi_value(
            raw_norm,
            inverted=self.inverted,
            deadzone=self.deadzone,
            detent_center=self.detent_center,
        )


@dataclass(frozen=True, slots=True)
class MidiMapping:
    """Configuración de mapeo MIDI completa."""

    entries: tuple[MidiMappingEntry, ...] = ()

    def find_entry(
        self, channel: int, control: int, msg_type: str | None = None
    ) -> MidiMappingEntry | None:
        for entry in self.entries:
            if entry.channel != channel or entry.control != control:
                continue
            if msg_type is not None and entry.msg_type != msg_type:
                continue
            return entry
        return None

    def find_param(self, channel: int, control: int) -> MidiParam | None:
        entry = self.find_entry(channel, control)
        return entry.param if entry is not None else None

    def find_marker(self, channel: int, control: int) -> MidiMarker | None:
        entry = self.find_entry(channel, control)
        return entry.marker if entry is not None else None

    def find_conflicts(self, candidate: MidiMappingEntry) -> tuple[MidiMappingEntry, ...]:
        """Devuelve entradas existentes que colisionan con el mismo CC/Note."""
        conflicts: list[MidiMappingEntry] = []
        for entry in self.entries:
            same_msg = (
                entry.channel == candidate.channel
                and entry.control == candidate.control
                and entry.msg_type == candidate.msg_type
            )
            same_target = (
                (candidate.param is not None and entry.param == candidate.param)
                or (candidate.marker is not None and entry.marker == candidate.marker)
            )
            if same_msg and not same_target:
                conflicts.append(entry)
        return tuple(conflicts)

    def with_entry(self, entry: MidiMappingEntry, *, replace_conflicts: bool = True) -> MidiMapping:
        """Devuelve un nuevo mapeo insertando `entry` (opcionalmente limpiando conflictos)."""
        kept: list[MidiMappingEntry] = []
        for existing in self.entries:
            same_target = (
                (entry.param is not None and existing.param == entry.param)
                or (entry.marker is not None and existing.marker == entry.marker)
            )
            same_msg = (
                existing.channel == entry.channel
                and existing.control == entry.control
                and existing.msg_type == entry.msg_type
            )
            if same_target or (replace_conflicts and same_msg):
                continue
            kept.append(existing)
        kept.append(entry)
        return MidiMapping(tuple(kept))

    def without_target(
        self, *, param: MidiParam | None = None, marker: MidiMarker | None = None
    ) -> MidiMapping:
        """Elimina la asignación asociada a un parámetro o marcador."""
        kept = [
            existing
            for existing in self.entries
            if not (
                (param is not None and existing.param == param)
                or (marker is not None and existing.marker == marker)
            )
        ]
        return MidiMapping(tuple(kept))


@dataclass(frozen=True, slots=True)
class MidiSessionMeta:
    """Metadatos de una práctica grabada en `sessions/*.jsonl`."""

    session_id: str
    name: str
    path: str
    created_at: str
    event_count: int = 0
    duration_sec: float = 0.0
    track_pair_hash: str = ""
    track_a_name: str = ""
    track_b_name: str = ""
    track_a_hash: str = ""
    track_b_hash: str = ""
    markers: tuple[str, ...] = ()
    is_reference: bool = False
    missing_tracks: bool = False


@dataclass(frozen=True, slots=True)
class MidiEvent:
    """Evento de control capturado (MIDI USB o Teclado) alineado al deck."""

    timestamp_ms: int
    bar: int
    beat: int
    sample_a: int
    sample_b: int
    deck: str  # "A" o "B"
    param: MidiParam | None = None
    value_norm: float = 0.0  # 0.0 - 1.0
    value_db: float | None = None
    marker: MidiMarker | None = None
    track_pair_hash: str = ""
    source: str = "midi"  # "midi" o "keyboard"
    command: str = ""  # bus unificado ej. deck_a.fader, deck_b.eq.low, deck_a.pitch

    def __post_init__(self) -> None:
        if self.param is None and self.marker is None:
            raise DomainError("MidiEvent debe tener un parámetro o un marcador")
        if not 0.0 <= self.value_norm <= 1.0:
            raise DomainError(f"valor MIDI fuera de rango [0, 1]: {self.value_norm}")
        if self.source not in ("midi", "keyboard"):
            raise DomainError(f"fuente de control inválida: {self.source}")


MIDI_PARAM_TO_COMMAND: Final[dict[MidiParam, str]] = {
    MidiParam.FADER_A: "deck_a.fader",
    MidiParam.FADER_B: "deck_b.fader",
    MidiParam.EQ_LOW_A: "deck_a.eq.low",
    MidiParam.EQ_LOW_B: "deck_b.eq.low",
    MidiParam.EQ_MID_A: "deck_a.eq.mid",
    MidiParam.EQ_MID_B: "deck_b.eq.mid",
    MidiParam.EQ_HIGH_A: "deck_a.eq.high",
    MidiParam.EQ_HIGH_B: "deck_b.eq.high",
    MidiParam.PITCH_A: "deck_a.pitch",
    MidiParam.PITCH_B: "deck_b.pitch",
}
COMMAND_TO_MIDI_PARAM: Final[dict[str, MidiParam]] = {
    cmd: param for param, cmd in MIDI_PARAM_TO_COMMAND.items()
}


def unified_command_for(
    param: MidiParam | None = None, marker: MidiMarker | None = None
) -> str:
    """Devuelve el identificador del bus unificado para un parámetro o marcador."""
    if param is not None:
        return MIDI_PARAM_TO_COMMAND.get(param, param.value)
    if marker is not None:
        return "recorder.marker"
    return ""


@dataclass(frozen=True, slots=True)
class KeyboardBinding:
    """Atajo de teclado mapeado a un control continuo (inc/dec/reset) o marcador."""

    command: str  # deck_a.fader, deck_a.eq.low, deck_a.pitch, recorder.marker, etc.
    action: str  # "inc" | "dec" | "reset" | "trigger"
    key: str  # e.g. "KeyQ", "KeyA", "KeyZ", "Digit1"
    marker: str | None = None


DEFAULT_KEYBOARD_BINDINGS: Final[tuple[KeyboardBinding, ...]] = (
    # Deck A
    KeyboardBinding("deck_a.fader", "inc", "KeyQ"),
    KeyboardBinding("deck_a.fader", "dec", "KeyA"),
    KeyboardBinding("deck_a.eq.high", "inc", "KeyW"),
    KeyboardBinding("deck_a.eq.high", "dec", "KeyS"),
    KeyboardBinding("deck_a.eq.high", "reset", "Digit2"),
    KeyboardBinding("deck_a.eq.mid", "inc", "KeyE"),
    KeyboardBinding("deck_a.eq.mid", "dec", "KeyD"),
    KeyboardBinding("deck_a.eq.mid", "reset", "Digit3"),
    KeyboardBinding("deck_a.eq.low", "inc", "KeyR"),
    KeyboardBinding("deck_a.eq.low", "dec", "KeyF"),
    KeyboardBinding("deck_a.eq.low", "reset", "Digit4"),
    KeyboardBinding("deck_a.pitch", "inc", "KeyT"),
    KeyboardBinding("deck_a.pitch", "dec", "KeyG"),
    KeyboardBinding("deck_a.pitch", "reset", "Digit5"),
    # Deck B
    KeyboardBinding("deck_b.fader", "inc", "KeyU"),
    KeyboardBinding("deck_b.fader", "dec", "KeyJ"),
    KeyboardBinding("deck_b.eq.high", "inc", "KeyI"),
    KeyboardBinding("deck_b.eq.high", "dec", "KeyK"),
    KeyboardBinding("deck_b.eq.high", "reset", "Digit7"),
    KeyboardBinding("deck_b.eq.mid", "inc", "KeyO"),
    KeyboardBinding("deck_b.eq.mid", "dec", "KeyL"),
    KeyboardBinding("deck_b.eq.mid", "reset", "Digit8"),
    KeyboardBinding("deck_b.eq.low", "inc", "KeyP"),
    KeyboardBinding("deck_b.eq.low", "dec", "Semicolon"),
    KeyboardBinding("deck_b.eq.low", "reset", "Digit9"),
    KeyboardBinding("deck_b.pitch", "inc", "BracketLeft"),
    KeyboardBinding("deck_b.pitch", "dec", "Quote"),
    KeyboardBinding("deck_b.pitch", "reset", "Digit0"),
    # Sesión / Práctica
    KeyboardBinding("recorder.marker", "trigger", "KeyM", marker="MARK_IN"),
    KeyboardBinding("recorder.marker", "trigger", "KeyB", marker="SWAP_LOW"),
    KeyboardBinding("recorder.marker", "trigger", "KeyN", marker="MARK_OUT"),
    KeyboardBinding("recorder.marker", "trigger", "KeyV", marker="REC_TOGGLE"),
    KeyboardBinding("recorder.marker", "trigger", "Space", marker="PAUSE_TOGGLE"),
)


@dataclass(frozen=True, slots=True)
class MidiProfile:
    """Perfil unificado de mapeo MIDI USB + Teclado persistido en `profiles/*.json`."""

    name: str
    mapping: MidiMapping
    device_name: str = ""
    updated_at: str = ""
    keyboard_bindings: tuple[KeyboardBinding, ...] = DEFAULT_KEYBOARD_BINDINGS


@dataclass(frozen=True, slots=True)
class LearningSignals:
    """Ajustes incrementales aprendidos del feedback del DJ."""

    mid_b_cap_delta: float = 0.0
    transition_bars_delta: int = 0

    def apply(self, cfg: MixerConfig) -> MixerConfig:
        """Deriva una configuracion afinada sin salir del dominio."""
        tuned_mid_cap = max(
            0.0, min(MID_B_HARD_LIMIT, cfg.mid_b_initial_max + self.mid_b_cap_delta)
        )
        tuned_bars = max(1, cfg.transition_bars + self.transition_bars_delta)
        return replace(cfg, mid_b_initial_max=tuned_mid_cap, transition_bars=tuned_bars)


# --------------------------------------------------------------------------
# Configuracion de cabina (cero numeros magicos)
# --------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class MixerConfig:
    """Todos los umbrales, dB y frecuencias de la cabina y del DSP."""

    # Temporizacion y cuadraturas
    bar_beats: int = 4
    transition_bars: int = 16
    quadrature_bars: tuple[int, ...] = (8, 16, 32)
    # Coreografia de fases (entry, mid_in, low_swap, outro_prep, fader_out)
    phase_timings: tuple[PhaseTiming, ...] = DEFAULT_PHASE_TIMINGS
    mid_cut_share: float = 1.0 / 3.0
    mid_b_initial_max: float = 0.0
    anti_click_ms: float = 5.0
    # Bandas de EQ
    crossover_hz: float = 150.0
    mid_high_hz: float = 4000.0
    eq_transition_ratio: float = 0.25
    # Leyes de ganancia
    fader_law_exponent: float = 1.5
    dual_trim_db: float = -3.0
    kill_depth_db: float = 60.0
    peak_normalize: bool = True
    # Anti-choque de graves
    bass_clash_f_threshold: float = 0.7
    bass_clash_low_sum: float = 1.1
    # Ordenamiento
    max_bpm_gap: float = 8.0
    key_weight: float = 0.1
    bpm_weight: float = 0.3
    energy_weight: float = 0.35
    # Rango BPM objetivo del analisis (techno) y correccion de octava
    target_min_bpm: float = 118.0
    target_max_bpm: float = 165.0
    # Rango fuera del cual una pista techno se marca needs_review
    review_min_bpm: float = 115.0
    review_max_bpm: float = 170.0
    # Aprendizaje incremental
    min_feedback_samples: int = 8
    max_feedback_samples: int = 100
    mid_cap_step: float = 0.05
    transition_bars_step: int = 1

    def __post_init__(self) -> None:
        _check_range(float(self.bar_beats), 1.0, 64.0, "bar_beats")
        _check_range(float(self.transition_bars), 1.0, 256.0, "transition_bars")
        self._check_quadrature()
        self._check_phase_timings()
        _check_range(self.mid_cut_share, 0.01, 0.95, "mid_cut_share")
        _check_range(self.mid_b_initial_max, 0.0, MID_B_HARD_LIMIT, "mid_b_initial_max")
        _check_range(self.anti_click_ms, 0.0, 100.0, "anti_click_ms")
        _check_range(self.crossover_hz, 20.0, 1000.0, "crossover_hz")
        _check_range(self.mid_high_hz, self.crossover_hz + 100.0, 20000.0, "mid_high_hz")
        _check_range(self.eq_transition_ratio, 0.01, 1.0, "eq_transition_ratio")
        _check_range(self.fader_law_exponent, 0.5, 4.0, "fader_law_exponent")
        _check_range(self.dual_trim_db, -24.0, 0.0, "dual_trim_db")
        _check_range(self.kill_depth_db, 12.0, 120.0, "kill_depth_db")
        _check_range(self.bass_clash_f_threshold, 0.05, 1.0, "bass_clash_f_threshold")
        _check_range(self.bass_clash_low_sum, 0.1, 2.0, "bass_clash_low_sum")
        _check_range(self.max_bpm_gap, 1.0, 60.0, "max_bpm_gap")
        _check_range(self.target_min_bpm, 40.0, 200.0, "target_min_bpm")
        _check_range(self.target_max_bpm, self.target_min_bpm + 1.0, 220.0, "target_max_bpm")
        _check_range(self.review_min_bpm, 40.0, 200.0, "review_min_bpm")
        _check_range(self.review_max_bpm, self.review_min_bpm + 1.0, 220.0, "review_max_bpm")
        self._check_weights()
        if self.min_feedback_samples < 1:
            raise InvalidConfigError(f"min_feedback_samples invalido: {self.min_feedback_samples}")
        if self.max_feedback_samples < self.min_feedback_samples:
            raise InvalidConfigError("max_feedback_samples < min_feedback_samples")
        _check_range(self.mid_cap_step, 0.001, 0.5, "mid_cap_step")
        if self.transition_bars_step < 1:
            raise InvalidConfigError(f"transition_bars_step invalido: {self.transition_bars_step}")

    def band_gain_db(self, normalized: float) -> float:
        """Ganancia en dB de una banda: 0.0 = KILL (-kill_depth_db), 1.0 = 0 dB."""
        return (normalized - 1.0) * self.kill_depth_db

    def _check_quadrature(self) -> None:
        if not self.quadrature_bars:
            raise InvalidConfigError("quadrature_bars no puede estar vacio")
        if any(
            isinstance(bars, bool) or not isinstance(bars, int) or bars < 1
            for bars in self.quadrature_bars
        ):
            raise InvalidConfigError(f"bloques de cuadratura invalidos: {self.quadrature_bars}")
        if tuple(sorted(set(self.quadrature_bars))) != tuple(self.quadrature_bars):
            raise InvalidConfigError("quadrature_bars debe ser estrictamente creciente")

    def _check_phase_timings(self) -> None:
        phases = tuple(timing.phase for timing in self.phase_timings)
        if phases != TRANSITION_PHASE_ORDER:
            raise InvalidConfigError(f"fases de transicion invalidas: {phases}")
        total = sum(timing.share for timing in self.phase_timings)
        if abs(total - 1.0) > _PHASE_SHARE_TOLERANCE:
            raise InvalidConfigError(f"la suma de fases debe ser 1.0, es {total}")

    def _check_weights(self) -> None:
        weights = (self.key_weight, self.bpm_weight, self.energy_weight)
        if any(weight < 0.0 for weight in weights):
            raise InvalidConfigError(f"pesos de ordenamiento negativos: {weights}")
        if sum(weights) <= 0.0:
            raise InvalidConfigError("la suma de pesos de ordenamiento debe ser > 0")


def _check_range(value: float, low: float, high: float, name: str) -> None:
    if not low <= value <= high:
        raise InvalidConfigError(f"{name}={value} fuera de [{low}, {high}]")
