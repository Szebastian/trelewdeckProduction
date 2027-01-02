from __future__ import annotations

import logging
import time
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

from ..domain.models import (
    InvalidAnalysisError,
    MixerConfig,
    SetPlan,
    TrackAnalysis,
)
from ..domain.policies import condition_set_plan, resolve_pool_bpm_octaves
from ..domain.ports import AudioAnalyzer, PlanRepository, TrackRepository
from .build_plan import BuildPlan

_LOGGER = logging.getLogger(__name__)
_BPM_DISAGREE_WARN = 5.0
_BPM_CACHE_DISAGREE_BLOCK = 8.0
_LAST_AUDIT: dict[tuple[str, str], float] = {}
_AUDIT_DEBOUNCE_SECONDS = 2.0


class OrganizeTracks:
    """Drag-and-drop -> analisis -> orden sugerido -> plan persistido."""

    def __init__(
        self,
        analyzer: AudioAnalyzer,
        tracks: TrackRepository,
        plans: PlanRepository,
        cfg: MixerConfig,
    ) -> None:
        self._analyzer = analyzer
        self._tracks = tracks
        self._plans = plans
        self._cfg = cfg

    def execute(self, paths: Sequence[Path]) -> SetPlan:
        if not paths:
            raise InvalidAnalysisError("no se recibio ninguna pista para organizar")
        analyses = resolve_pool_bpm_octaves(
            tuple(self._analyze(path) for path in paths)
        )
        self._tracks.save_many(analyses)
        return self._build_and_save_plan(analyses)

    def append(self, paths: Sequence[Path]) -> SetPlan:
        """Agrega an�lisis nuevos a la colecci�n existente y vuelve a ordenar el set."""
        if not paths:
            raise InvalidAnalysisError("no se recibio ninguna pista para organizar")
        analyses_by_path = {track.path: track for track in self._tracks.all()}
        new_analyses = tuple(self._analyze(path) for path in paths)
        new_paths = {track.path for track in new_analyses}
        legacy_tracks = tuple(
            track
            for path, track in analyses_by_path.items()
            if track.energy_features is None and not track.manual_override and path not in new_paths
        )
        refreshable = tuple(track for track in legacy_tracks if track.path.is_file())
        unavailable = tuple(track for track in legacy_tracks if not track.path.is_file())
        for track in unavailable:
            _LOGGER.warning(
                "Se conserva el an�lisis anterior de %s: no est� disponible para "
                "recalcular EnergyScore.",
                track.path,
            )
        refreshed = tuple(self._analyze(track.path) for track in refreshable)
        analyses_by_path.update((track.path, track) for track in new_analyses)
        analyses_by_path.update((track.path, track) for track in refreshed)
        resolved_pool = resolve_pool_bpm_octaves(tuple(analyses_by_path.values()))
        resolved_by_path = {track.path: track for track in resolved_pool}
        self._tracks.save_many(resolved_pool)
        return self._build_and_save_plan(tuple(resolved_by_path.values()))

    def reanalyze(self, path: Path) -> SetPlan:
        """Reanaliza una pista existente, ignorando su valor BPM cacheado."""
        resolved = self._resolve(path)
        plan = self._plans.load()
        if plan is None:
            raise InvalidAnalysisError("no hay un plan para reanalizar")
        slot = next((item for item in plan.slots if item.track.path == resolved), None)
        if slot is None:
            raise InvalidAnalysisError(f"la pista no pertenece al plan: {resolved}")
        analysis = self._analyze(
            resolved,
            cached_bpm=slot.track.bpm,
            context="forced_reanalyze",
        )
        analysis = replace(analysis, bpm_cached=analysis.bpm)
        self._tracks.save_many((analysis,))
        slots = tuple(
            replace(
                item,
                track=analysis,
                entry_beat=(
                    item.entry_beat
                    if item.entry_beat < analysis.duration_beats
                    else 0
                ),
                exit_beat=analysis.duration_beats,
                approved=False,
            )
            if item.track.path == resolved
            else item
            for item in plan.slots
        )
        refreshed = condition_set_plan(SetPlan(slots), self._cfg)
        self._plans.save(refreshed)
        return refreshed

    def _build_and_save_plan(self, analyses: Sequence[TrackAnalysis]) -> SetPlan:
        plan = BuildPlan(self._cfg).execute(analyses)
        conditioned = condition_set_plan(plan, self._cfg)
        self._plans.save(conditioned)
        return conditioned

    def _analyze(
        self,
        path: Path,
        *,
        cached_bpm: float | None = None,
        context: str = "analyze",
    ) -> TrackAnalysis:
        resolved = self._resolve(path)
        existing = next(
            (track for track in self._tracks.all() if track.path == resolved),
            None,
        )
        if existing is not None and existing.manual_override and context != "forced_reanalyze":
            _LOGGER.info("Se conserva manual_override=true para %s", resolved)
            return existing
        analysis = self._analyzer.analyze(resolved)
        if existing is not None and existing.manual_override:
            _LOGGER.info("Se preserva manual_override=true tras re-escaneo de %s", resolved)
            return existing
        if cached_bpm is not None:
            analysis = replace(analysis, bpm_cached=cached_bpm)
        self._log_bpm_audit(analysis, context=context)
        return analysis

    def _log_bpm_audit(self, track: TrackAnalysis, *, context: str) -> None:
        inter = track.bpm_inter_kick
        tag = track.bpm_tag
        cached = track.bpm_cached
        base = track.bpm
        disagree = inter is not None and abs(inter - base) > _BPM_DISAGREE_WARN
        tag_disagree = tag is not None and abs(tag - base) > _BPM_DISAGREE_WARN
        cache_disagree = (
            cached is not None
            and inter is not None
            and abs(cached - inter) > _BPM_CACHE_DISAGREE_BLOCK
        )
        key = (context, str(track.path))
        now = time.monotonic()
        last = _LAST_AUDIT.get(key)
        if last is not None and (now - last) < _AUDIT_DEBOUNCE_SECONDS:
            return
        _LAST_AUDIT[key] = now
        _LOGGER.info(
            "BPM_AUDIT context=%s path=%s bpm_base=%.2f bpm_inter_kick=%s bpm_tag=%s "
            "bpm_cached=%s disagree=%s tag_disagree=%s cache_disagree=%s",
            context,
            track.path,
            base,
            f"{inter:.2f}" if inter is not None else None,
            f"{tag:.2f}" if tag is not None else None,
            f"{cached:.2f}" if cached is not None else None,
            disagree,
            tag_disagree,
            cache_disagree,
        )
        if cache_disagree:
            _LOGGER.warning(
                "BPM cache/inter-kick disagreement > %.1f BPM (cached=%.2f inter_kick=%.2f) "
                "for %s. Forced reanalysis recommended before SYNC.",
                _BPM_CACHE_DISAGREE_BLOCK,
                cached,
                inter,
                track.path,
            )

    def _resolve(self, path: Path) -> Path:
        resolved = path.resolve()
        if not resolved.exists():
            raise InvalidAnalysisError(f"la pista no existe: {resolved}")
        if not resolved.is_file():
            raise InvalidAnalysisError(f"la ruta no es un archivo: {resolved}")
        return resolved
