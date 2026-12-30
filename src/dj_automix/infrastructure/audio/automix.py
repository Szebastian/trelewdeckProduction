"""Reproduccion automatica del set con curvas de cabina por compas.

La linea de tiempo replica la regla de solape del renderer: cada pista ocupa
un canal alterno (A/B) y cada transicion aplica `cabin_curve` por compas. El
motor es deterministico: recibe el reloj desde afuera (`now`) y solo usa el
reproductor en vivo para iniciar/detener canales y fijar el mezclador.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from math import ceil
from pathlib import Path
from typing import Final, Protocol

from ...domain.models import (
    AnchorKind,
    MixerConfig,
    PhaseTiming,
    PlanSlot,
    SetPlan,
    TransitionWindow,
)
from ...domain.policies import (
    AUDIO_SAMPLE_RATE,
    cabin_curve,
    compute_sync_offset_samples,
    compute_tempo_coupling,
    transition_overlap_beats,
)

CHANNELS: Final = ("A", "B")
MixValues = tuple[float, float, float, float]
_STATIC_MIX: Final = (1.0, 1.0, 1.0, 1.0)
_SILENT_MIX: Final = (0.0, 1.0, 1.0, 1.0)
_SECONDS_PER_MINUTE: Final = 60.0
_TEMPO_EPS: Final = 1e-6


class AutoMixPlayer(Protocol):
    """Controles minimos del reproductor en vivo que usa la mezcla automatica."""

    def play(self, channel: str, path: Path, start_seconds: float) -> None: ...

    def stop(self, channel: str) -> None: ...

    def set_mix(
        self, channel: str, fader: float, low: float, mid: float, high: float
    ) -> None: ...


@dataclass(frozen=True, slots=True)
class AutoMixStep:
    """Una pista dentro de la linea de tiempo automatica."""

    order: int
    slot_index: int
    slot: PlanSlot
    channel: str
    start_sec: float
    end_sec: float
    transition_start_sec: float | None
    transition_bars: int
    transition_bar_sec: float
    phase_timings: tuple[PhaseTiming, ...] | None = None
    tempo_ratio: float = 1.0
    sync_offset_samples: int = 0

    @property
    def effective_bpm(self) -> float:
        """BPM efectivo acoplado exactamente al factor de time-stretch DSP."""
        return self.slot.track.bpm * self.tempo_ratio

    @property
    def entry_seconds(self) -> float:
        cond = self.slot.conditioning
        if cond is not None and cond.anchor_kind is AnchorKind.KICK:
            return cond.anchor_seconds
        return self.slot.entry_beat * _SECONDS_PER_MINUTE / self.slot.track.bpm

    def phase_progress_at(self, elapsed: float) -> float:
        """Progreso normalizado [0, 1] de la transicion saliente."""
        if not self.has_transition or self.transition_start_sec is None:
            return 0.0
        span = self.transition_bars * self.transition_bar_sec
        if span <= 0.0 or elapsed < self.transition_start_sec:
            return 0.0
        return max(0.0, min(1.0, (elapsed - self.transition_start_sec) / span))

    @property
    def has_transition(self) -> bool:
        return self.transition_start_sec is not None and self.transition_bars > 0

    def window_at(self, elapsed: float, cfg: MixerConfig) -> TransitionWindow | None:
        """Ventana de cabina vigente durante la transicion de salida."""
        if not self.has_transition or self.transition_start_sec is None:
            return None
        if elapsed < self.transition_start_sec:
            return None
        bar = int((elapsed - self.transition_start_sec) / self.transition_bar_sec)
        bar = max(0, min(self.transition_bars - 1, bar))
        return cabin_curve(bar, self.transition_bars, cfg, self.phase_timings)


class AutoMixTimeline:
    """Horario global del set (segundos de pared) desde `start_index`."""

    def __init__(self, plan: SetPlan, cfg: MixerConfig, start_index: int = 0) -> None:
        self.plan = plan
        self.cfg = cfg
        self.steps = _build_steps(plan, cfg, start_index)
        self.total_seconds = self.steps[-1].end_sec

    def active_steps(self, elapsed: float) -> tuple[AutoMixStep, ...]:
        return tuple(
            step for step in self.steps if step.start_sec <= elapsed < step.end_sec
        )

    def current_step(self, elapsed: float) -> AutoMixStep:
        for step in self.steps:
            if step.start_sec <= elapsed < step.end_sec:
                return step
        return self.steps[-1] if elapsed >= self.steps[-1].end_sec else self.steps[0]


@dataclass(frozen=True, slots=True)
class AutoMixSnapshot:
    """Estado instantaneo de la cabina automatica para la interfaz."""

    current_slot_index: int
    current_channel: str
    next_slot_index: int | None
    channel_a_slot: int | None
    channel_b_slot: int | None
    active_channels: tuple[str, ...]
    transitioning: bool
    position_beats: dict[str, float]
    mix: dict[str, MixValues]
    phase_progress: float = 0.0


class AutoMixSession:
    """Ejecuta la linea de tiempo sobre el reproductor en vivo."""

    def __init__(self, timeline: AutoMixTimeline, cfg: MixerConfig) -> None:
        self.timeline = timeline
        self._cfg = cfg
        self._started_at: float | None = None
        self._playing = False
        self._started_step: dict[str, int] = {}
        self._applied_mix: dict[str, MixValues] = {}

    @property
    def playing(self) -> bool:
        return self._playing

    def start(self, now: float) -> None:
        self._started_at = now
        self._playing = True

    def elapsed(self, now: float) -> float:
        if self._started_at is None:
            return 0.0
        return max(0.0, now - self._started_at)

    def tick_from_sample_clock(
        self, master_frames: int, sample_rate: int, player: AutoMixPlayer
    ) -> bool:
        """Ejecuta el scheduler de fases directamente desde el reloj de muestras."""
        if sample_rate <= 0:
            return False
        elapsed = max(0, master_frames) / sample_rate
        if self._started_at is None:
            self._started_at = 0.0
            self._playing = True
        return self.tick(self._started_at + elapsed, player)

    def tick(self, now: float, player: AutoMixPlayer) -> bool:
        """Sincroniza canales y mezclador; devuelve False al terminar el set."""
        if not self._playing or self._started_at is None:
            return False
        elapsed = self.elapsed(now)
        if elapsed >= self.timeline.total_seconds:
            self._stop_started(player)
            self._playing = False
            return False
        active = self.timeline.active_steps(elapsed)
        active_channels = {step.channel for step in active}
        desired: dict[str, MixValues] = dict.fromkeys(CHANNELS, _SILENT_MIX)
        for step in active:
            if self._started_step.get(step.channel) != step.order:
                offset = step.entry_seconds + max(0.0, elapsed - step.start_sec)
                _start_player(
                    player,
                    step.channel,
                    step.slot.track.path,
                    offset,
                    step.tempo_ratio,
                )
                self._started_step[step.channel] = step.order
            desired[step.channel] = self._step_mix(step, elapsed)
        for channel in CHANNELS:
            if channel in active_channels:
                continue
            if channel in self._started_step:
                player.stop(channel)
                del self._started_step[channel]
        for channel in CHANNELS:
            mix = desired[channel]
            if self._applied_mix.get(channel) != mix:
                player.set_mix(channel, mix[0], mix[1], mix[2], mix[3])
                self._applied_mix[channel] = mix
        return True

    def snapshot(self, now: float) -> AutoMixSnapshot:
        elapsed = min(self.elapsed(now), self.timeline.total_seconds)
        steps = self.timeline.steps
        current = self.timeline.current_step(elapsed)
        next_step = steps[current.order + 1] if current.order + 1 < len(steps) else None
        positions: dict[str, float] = {}
        for channel in CHANNELS:
            assigned = _assigned_step(channel, current, next_step)
            positions[channel] = _channel_position(assigned, elapsed)
        active_channels = tuple(
            step.channel for step in self.timeline.active_steps(elapsed)
        )
        transitioning = next_step is not None and elapsed >= next_step.start_sec
        phase_progress = current.phase_progress_at(elapsed) if transitioning else 0.0
        return AutoMixSnapshot(
            current_slot_index=current.slot_index,
            current_channel=current.channel,
            next_slot_index=next_step.slot_index if next_step is not None else None,
            channel_a_slot=_slot_for_channel("A", current, next_step),
            channel_b_slot=_slot_for_channel("B", current, next_step),
            active_channels=active_channels,
            transitioning=transitioning,
            position_beats=positions,
            mix={
                channel: self._applied_mix.get(channel, _SILENT_MIX)
                for channel in CHANNELS
            },
            phase_progress=phase_progress,
        )

    def _step_mix(self, step: AutoMixStep, elapsed: float) -> MixValues:
        if step.order > 0:
            previous = self.timeline.steps[step.order - 1]
            if elapsed < previous.end_sec:
                incoming = previous.window_at(elapsed, self._cfg)
                if incoming is not None:
                    return incoming.channel_b()
        outgoing = step.window_at(elapsed, self._cfg)
        if outgoing is not None:
            return outgoing.channel_a()
        return _STATIC_MIX

    def _stop_started(self, player: AutoMixPlayer) -> None:
        for channel in tuple(self._started_step):
            player.stop(channel)
        self._started_step.clear()


def _assigned_step(
    channel: str, current: AutoMixStep, next_step: AutoMixStep | None
) -> AutoMixStep | None:
    if current.channel == channel:
        return current
    if next_step is not None and next_step.channel == channel:
        return next_step
    return None


def _slot_for_channel(
    channel: str, current: AutoMixStep, next_step: AutoMixStep | None
) -> int | None:
    assigned = _assigned_step(channel, current, next_step)
    return assigned.slot_index if assigned is not None else None


def _channel_position(step: AutoMixStep | None, elapsed: float) -> float:
    if step is None:
        return 0.0
    slot = step.slot
    if elapsed <= step.start_sec:
        return float(slot.entry_beat)
    advanced = (elapsed - step.start_sec) * step.effective_bpm / _SECONDS_PER_MINUTE
    return min(float(slot.exit_beat), slot.entry_beat + advanced)


def _build_steps(
    plan: SetPlan, cfg: MixerConfig, start_index: int
) -> tuple[AutoMixStep, ...]:
    selected = plan.slots[start_index:]
    overlaps = _safe_overlaps(selected, cfg)
    starts: list[float] = [0.0]
    for order in range(1, len(selected)):
        previous = selected[order - 1]
        gap_beats = previous.duration_beats - overlaps[order - 1]
        starts.append(
            starts[-1] + gap_beats * _SECONDS_PER_MINUTE / previous.track.bpm
        )
    steps: list[AutoMixStep] = []
    for order, slot in enumerate(selected):
        bpm = slot.track.bpm
        start_sec = starts[order]
        end_sec = start_sec + slot.duration_beats * _SECONDS_PER_MINUTE / bpm
        overlap_beats = overlaps[order] if order + 1 < len(selected) else 0

        next_slot_conditioning = None
        if order + 1 < len(selected):
            next_slot_conditioning = selected[order + 1].conditioning

        # Sincronizar tempo de entrada B al BPM de la pista saliente A (mismo factor exacto)
        if order == 0:
            tempo_ratio = 1.0
            effective_bpm = bpm
        else:
            prev_bpm = selected[order - 1].track.bpm
            tempo_ratio, effective_bpm = compute_tempo_coupling(bpm, prev_bpm)

        anchor_sec = (
            slot.conditioning.anchor_seconds
            if slot.conditioning is not None and slot.conditioning.anchor_kind is AnchorKind.KICK
            else slot.entry_beat * _SECONDS_PER_MINUTE / bpm
        )
        offset_samples = compute_sync_offset_samples(anchor_sec, AUDIO_SAMPLE_RATE)

        steps.append(
            AutoMixStep(
                order=order,
                slot_index=start_index + order,
                slot=slot,
                channel=CHANNELS[order % len(CHANNELS)],
                start_sec=start_sec,
                end_sec=end_sec,
                transition_start_sec=(
                    starts[order + 1] if order + 1 < len(selected) else None
                ),
                transition_bars=overlap_beats // cfg.bar_beats,
                transition_bar_sec=cfg.bar_beats * _SECONDS_PER_MINUTE / effective_bpm,
                phase_timings=(
                    next_slot_conditioning.phase_timings
                    if next_slot_conditioning is not None
                    else None
                ),
                tempo_ratio=tempo_ratio,
                sync_offset_samples=offset_samples,
            )
        )
    return tuple(steps)


def _start_player(
    player: AutoMixPlayer,
    channel: str,
    path: Path,
    offset: float,
    tempo_ratio: float,
) -> None:
    if abs(tempo_ratio - 1.0) > _TEMPO_EPS:
        try:
            player.play(channel, path, offset, tempo_ratio=tempo_ratio)  # type: ignore[call-arg]
            return
        except TypeError:
            pass
    player.play(channel, path, offset)


def _safe_overlaps(slots: Sequence[PlanSlot], cfg: MixerConfig) -> tuple[int, ...]:
    """Solapes por borde sin mas de dos canales activos a la vez."""
    overlaps: list[int] = []
    for order, slot in enumerate(slots):
        if order == len(slots) - 1:
            overlaps.append(0)
            continue
        following = slots[order + 1]
        if following.conditioning is not None:
            full = following.conditioning.transition_beats
        else:
            full = transition_overlap_beats(slot.duration_beats, following.duration_beats, cfg)

        if order == 0:
            overlaps.append(full)
            continue
        previous_overlap = overlaps[order - 1]
        previous_bpm = slots[order - 1].track.bpm
        busy_beats = ceil(previous_overlap * slot.track.bpm / previous_bpm)
        max_bars = max(0, (slot.duration_beats - busy_beats) // cfg.bar_beats)
        overlaps.append(min(full // cfg.bar_beats, max_bars) * cfg.bar_beats)
    return tuple(overlaps)
