"""Caso de uso: busca combinaciones de pistas para una duración objetivo."""
from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from itertools import combinations
from math import floor
from random import choice
from typing import Literal

from ..domain.models import CamelotKey, MixerConfig, PlanSlot, SetPlan, TrackAnalysis
from ..domain.policies import (
    compatibility_score,
    energy_curve_target,
    estimated_set_duration_seconds,
    score_track_energies,
)

EnergyProfile = Literal["warmup", "main", "extreme", "random"]
ResolvedEnergyProfile = Literal["warmup", "main", "extreme"]
_RANDOM_PROFILES: tuple[ResolvedEnergyProfile, ...] = (
    "warmup",
    "main",
    "extreme",
)

_PROFILE_TARGET_ENERGY = {
    "warmup": 0.48,
    "main": 0.70,
    "extreme": 0.88,
}
_PROFILE_ENERGY_TREND_WEIGHT = {
    "warmup": 0.30,
    "main": 0.15,
    "extreme": 0.05,
}
_PROFILE_DROP_WEIGHT = {
    "warmup": 0.20,
    "main": 0.12,
    "extreme": 0.05,
}
_ROUNDING_TOLERANCE_SECONDS = 0.5


@dataclass(frozen=True, slots=True)
class CandidateBatch:
    plans: tuple[SetPlan, ...]
    scanned_count: int
    complete: bool


class BuildSetCandidates:
    """Genera combinaciones sin repetir pistas y ordena cada una desde su tono ancla."""

    def __init__(
        self,
        tracks: Sequence[TrackAnalysis],
        cfg: MixerConfig,
        target_seconds: int,
        anchor: CamelotKey,
        profile: EnergyProfile,
    ) -> None:
        self._tracks = tuple(
            sorted(score_track_energies(tracks), key=lambda track: str(track.path))
        )
        self._cfg = cfg
        self._target_seconds = target_seconds
        self._anchor = anchor
        self._profile: ResolvedEnergyProfile
        if profile == "random":
            self._profile = choice(_RANDOM_PROFILES)
        else:
            self._profile = profile
        self._track_durations = tuple(
            sorted(track.duration_beats * 60.0 / track.bpm for track in self._tracks)
        )
        self._max_overlap_seconds = (
            cfg.transition_bars * cfg.bar_beats * 60.0
            / min((track.bpm for track in self._tracks), default=1.0)
        )
        self._combinations = self._all_combinations()
        self._scanned_count = 0
        self._complete = len(self._tracks) < 2
        self._pending_candidates: list[tuple[float, SetPlan]] = []
        self._fallback_candidates: list[tuple[float, float, SetPlan]] = []
        self._fallback_limit = 16
        self._found_exact = False

    @property
    def target_seconds(self) -> int:
        return self._target_seconds

    @property
    def anchor(self) -> CamelotKey:
        return self._anchor

    @property
    def profile(self) -> ResolvedEnergyProfile:
        return self._profile

    def next_batch(self, candidate_limit: int, scan_limit: int) -> CandidateBatch:
        if not self._pending_candidates:
            self._scan_candidates(scan_limit)
        self._pending_candidates.sort(
            key=lambda candidate: (-candidate[0], self._tie_breaker(candidate[1]))
        )
        candidates = self._pending_candidates[:candidate_limit]
        del self._pending_candidates[:candidate_limit]
        if candidates:
            self._found_exact = True
        if (
            not candidates
            and not self._found_exact
            and self._fallback_candidates
        ):
            # Si este barrido no encontró coincidencia exacta, devolver las más cercanas.
            self._fallback_candidates.sort(
                key=lambda item: (item[0], -item[1], self._tie_breaker(item[2]))
            )
            fallback_slice = self._fallback_candidates[:candidate_limit]
            del self._fallback_candidates[:candidate_limit]
            return CandidateBatch(
                plans=tuple(plan for _, _, plan in fallback_slice),
                scanned_count=self._scanned_count,
                complete=self._complete and not self._fallback_candidates,
            )
        return CandidateBatch(
            plans=tuple(plan for _, plan in candidates),
            scanned_count=self._scanned_count,
            complete=(
                self._complete
                and not self._pending_candidates
                and (self._found_exact or not self._fallback_candidates)
            ),
        )

    def _scan_candidates(self, scan_limit: int) -> None:
        scanned = 0
        while scanned < scan_limit and not self._complete:
            try:
                tracks = next(self._combinations)
            except StopIteration:
                self._complete = True
                break
            scanned += 1
            self._scanned_count += 1
            if not any(track.camelot == self._anchor for track in tracks):
                continue
            full_duration = sum(
                track.duration_beats * 60.0 / track.bpm for track in tracks
            )
            maximum_overlap = (len(tracks) - 1) * self._max_overlap_seconds
            estimated_approx = full_duration - maximum_overlap * 0.5
            if (
                full_duration + _ROUNDING_TOLERANCE_SECONDS < self._target_seconds
                or full_duration - maximum_overlap - _ROUNDING_TOLERANCE_SECONDS
                > self._target_seconds
            ):
                if len(self._fallback_candidates) < self._fallback_limit or abs(
                    estimated_approx - self._target_seconds
                ) < max((item[0] for item in self._fallback_candidates), default=float("inf")):
                    plan_fb = self._build_plan(tracks)
                    dur_fb = estimated_set_duration_seconds(plan_fb, self._cfg)
                    delta = abs(dur_fb - self._target_seconds)
                    self._fallback_candidates.append((delta, self._profile_score(plan_fb), plan_fb))
                    if len(self._fallback_candidates) > self._fallback_limit:
                        self._fallback_candidates.sort(
                            key=lambda item: (item[0], -item[1], self._tie_breaker(item[2]))
                        )
                        del self._fallback_candidates[self._fallback_limit :]
                continue
            plan = self._build_plan(tracks)
            duration = estimated_set_duration_seconds(plan, self._cfg)
            if floor(duration + _ROUNDING_TOLERANCE_SECONDS) != self._target_seconds:
                delta = abs(duration - self._target_seconds)
                self._fallback_candidates.append((delta, self._profile_score(plan), plan))
                if len(self._fallback_candidates) > self._fallback_limit:
                    self._fallback_candidates.sort(
                        key=lambda item: (item[0], -item[1], self._tie_breaker(item[2]))
                    )
                    del self._fallback_candidates[self._fallback_limit :]
                continue
            self._pending_candidates.append((self._profile_score(plan), plan))

    def _all_combinations(self) -> Iterator[tuple[TrackAnalysis, ...]]:
        # Primero tamaños cuya duración puede alcanzar exactamente el objetivo.
        exact_sizes: list[int] = []
        fallback_sizes: list[int] = []
        for size in range(2, len(self._tracks) + 1):
            minimum_duration = sum(self._track_durations[:size]) - (
                size - 1
            ) * self._max_overlap_seconds
            maximum_duration = sum(self._track_durations[-size:])
            if (
                minimum_duration - _ROUNDING_TOLERANCE_SECONDS <= self._target_seconds
                <= maximum_duration + _ROUNDING_TOLERANCE_SECONDS
            ):
                exact_sizes.append(size)
            else:
                fallback_sizes.append(size)
        for size in exact_sizes:
            yield from combinations(self._tracks, size)
        if not exact_sizes:
            # Si ningún tamaño alcanza el objetivo, buscar empezando por los más cercanos.
            fallback_sizes.sort(
                key=lambda size: min(
                    abs(sum(self._track_durations[-size:]) - self._target_seconds),
                    abs(
                        sum(self._track_durations[:size])
                        - (size - 1) * self._max_overlap_seconds
                        - self._target_seconds
                    ),
                )
            )
            for size in fallback_sizes:
                yield from combinations(self._tracks, size)

    def _build_plan(self, tracks: Sequence[TrackAnalysis]) -> SetPlan:
        ordered = self._order_from_anchor(tracks)
        return SetPlan(
            tuple(
                PlanSlot(index, track, 0, track.duration_beats)
                for index, track in enumerate(ordered)
            )
        )

    def _order_from_anchor(
        self, tracks: Sequence[TrackAnalysis]
    ) -> tuple[TrackAnalysis, ...]:
        remaining = list(tracks)
        anchor_tracks = [track for track in remaining if track.camelot == self._anchor]
        start = min(
            anchor_tracks,
            key=lambda track: (
                abs(track.energy - _PROFILE_TARGET_ENERGY[self._profile]),
                str(track.path),
            ),
        )
        remaining.remove(start)
        ordered = [start]
        while remaining:
            previous = ordered[-1]
            target_energy = energy_curve_target(len(ordered) / (len(tracks) - 1))
            following = min(
                remaining,
                key=lambda track: (
                    -compatibility_score(
                        previous, track, self._cfg, target_energy
                    ),
                    str(track.path),
                ),
            )
            ordered.append(following)
            remaining.remove(following)
        return tuple(ordered)

    def _profile_score(self, plan: SetPlan) -> float:
        energies = tuple(slot.track.energy for slot in plan.slots)
        average = sum(energies) / len(energies)
        trend = energies[-1] - energies[0]
        drops = sum(
            max(0.0, previous - current)
            for previous, current in zip(energies, energies[1:], strict=False)
        )
        return (
            -abs(average - _PROFILE_TARGET_ENERGY[self._profile])
            + trend * _PROFILE_ENERGY_TREND_WEIGHT[self._profile]
            - drops * _PROFILE_DROP_WEIGHT[self._profile]
        )

    @staticmethod
    def _tie_breaker(plan: SetPlan) -> tuple[str, ...]:
        return tuple(str(slot.track.path) for slot in plan.slots)
