"""CLI de dj_automix: composition root y comandos de las dos fases.

Un unico lugar donde se ensamblan adaptadores y casos de uso.
"""
from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from ..application.approve_slot import ApproveSlot, load_plan
from ..application.organize_tracks import OrganizeTracks
from ..application.render_set import RenderSet
from ..domain.models import (
    DomainError,
    MixerConfig,
    RenderResult,
    SetPlan,
    TrackAnalysis,
    TransitionWindow,
)
from ..infrastructure.audio.dsp import DeterministicDspRenderer
from ..infrastructure.audio.features import FfmpegAudioAnalyzer
from ..infrastructure.audio.formats import AUDIO_EXTENSIONS
from ..infrastructure.ml.learning import FeedbackLearner
from ..infrastructure.persistence.feedback_store import JsonFeedbackStore
from ..infrastructure.persistence.sqlite_plan import SqlitePlanRepository
from ..infrastructure.persistence.sqlite_store import SqliteTrackRepository
from .gui_runtime import start_local_gui_if_needed

_EXIT_OK: Final = 0
_EXIT_ERROR: Final = 1
_EXIT_IO: Final = 2
_TABLE_HEADER: Final = (
    f"{'#':>3}  {'BPM':>6}  {'CLVT':>5}  "
    f"{'NRJ':>4}  {'BARS':>6}  {'STATE':<8}  TRACK"
)


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.handler(args))
    except DomainError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return _EXIT_ERROR
    except OSError as exc:
        print(f"io error: {exc}", file=sys.stderr)
        return _EXIT_IO


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dj-automix",
        description="Organiza tracks (Fase 1) y mezcla el set (Fase 2) con curvas de cabina.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    organize = subparsers.add_parser("organize", help="Analiza tracks/carpetas y arma el plan")
    organize.add_argument("paths", nargs="+", type=Path, help="Archivos o carpetas de audio")
    organize.set_defaults(handler=_cmd_organize)

    status = subparsers.add_parser("status", help="Muestra el plan y el estado del gate")
    status.set_defaults(handler=_cmd_status)

    approve = subparsers.add_parser("approve", help="Aprueba posiciones del plan (Fase 1)")
    group = approve.add_mutually_exclusive_group(required=True)
    group.add_argument("--slot", type=int, help="Indice de la posicion a aprobar")
    group.add_argument("--all", action="store_true", help="Aprueba la totalidad de las posiciones")
    approve.set_defaults(handler=_cmd_approve)

    render = subparsers.add_parser("render", help="Renderiza el set (Fase 2, gate total)")
    render.add_argument("-o", "--output", required=True, type=Path, help="WAV de salida")
    render.add_argument("--label", type=int, choices=(0, 1), help="Feedback de la transicion")
    render.add_argument("--slot", type=int, default=0, help="Posicion a la que asignar el label")
    render.set_defaults(handler=_cmd_render)

    ui = subparsers.add_parser("ui", help="Abre la interfaz local estilo rekordbox")
    ui.set_defaults(handler=_cmd_ui)
    return parser


# --------------------------------------------------------------------------
# Comandos
# --------------------------------------------------------------------------
def _cmd_organize(args: argparse.Namespace) -> int:
    cfg = MixerConfig()
    tracks = _collect_tracks(args.paths)
    service = OrganizeTracks(
        FfmpegAudioAnalyzer(
            target_min_bpm=cfg.target_min_bpm,
            target_max_bpm=cfg.target_max_bpm,
            review_min_bpm=cfg.review_min_bpm,
            review_max_bpm=cfg.review_max_bpm,
        ),
        SqliteTrackRepository(),
        SqlitePlanRepository(),
        cfg,
    )
    plan = service.execute(tracks)
    print(_format_plan(plan))
    print(f"plan guardado: {len(plan.slots)} posiciones, gate 0/{len(plan.slots)}")
    return _EXIT_OK


def _cmd_status(args: argparse.Namespace) -> int:
    del args
    plan = load_plan(SqlitePlanRepository())
    print(_format_plan(plan))
    approved = len(plan.slots) - len(plan.pending_indices)
    print(f"gate: {approved}/{len(plan.slots)} aprobadas")
    return _EXIT_OK


def _cmd_approve(args: argparse.Namespace) -> int:
    approve = ApproveSlot(SqlitePlanRepository())
    plan = approve.approve_all() if bool(args.all) else approve.approve(int(args.slot))
    approved = len(plan.slots) - len(plan.pending_indices)
    print(f"gate: {approved}/{len(plan.slots)} aprobadas")
    if plan.all_approved:
        print("Fase 2 habilitada: plan 100 % aprobado")
    return _EXIT_OK


def _cmd_render(args: argparse.Namespace) -> int:
    cfg = MixerConfig()
    service = RenderSet(
        SqlitePlanRepository(),
        DeterministicDspRenderer(),
        JsonFeedbackStore(),
        FeedbackLearner(cfg),
        cfg,
    )
    result = service.execute(Path(args.output))
    print(
        f"render ok: {result.output_path} "
        f"({result.duration_beats} beats, {len(result.boundary_windows)} transiciones)"
    )
    if args.label is not None:
        window = _feedback_window(result, int(args.slot))
        service.record_feedback(int(args.label), int(args.slot), window)
        print(f"feedback guardado: label={int(args.label)} slot={int(args.slot)}")
    return _EXIT_OK


def _cmd_ui(args: argparse.Namespace) -> int:
    del args
    if start_local_gui_if_needed():
        return _EXIT_OK
    # Import local: la UI solo se carga al pedirla (evita tkinter en CLI headless).
    from ..infrastructure.ui.web_app import run_ui

    run_ui(MixerConfig())
    return _EXIT_OK


def _feedback_window(result: RenderResult, slot_index: int) -> TransitionWindow:
    windows = result.boundary_windows
    if not windows:
        raise DomainError("no hay transiciones en el render para registrar feedback")
    position = slot_index if 0 <= slot_index < len(windows) else 0
    return windows[position]


# --------------------------------------------------------------------------
# Utilidades
# --------------------------------------------------------------------------
def _collect_tracks(paths: Sequence[Path]) -> tuple[Path, ...]:
    collected: list[Path] = []
    for path in paths:
        if path.is_file():
            if path.suffix.lower() in AUDIO_EXTENSIONS:
                collected.append(path.resolve())
            continue
        if path.is_dir():
            collected.extend(
                sorted(
                    item.resolve()
                    for item in path.rglob("*")
                    if item.is_file() and item.suffix.lower() in AUDIO_EXTENSIONS
                )
            )
            continue
        raise DomainError(f"la ruta no existe: {path}")
    if not collected:
        raise DomainError("no se encontraron archivos de audio en las rutas indicadas")
    return tuple(collected)


def _format_plan(plan: SetPlan) -> str:
    rows = [_TABLE_HEADER]
    for slot in plan.slots:
        rows.append(_format_slot(slot.track, slot.index, slot.approved))
    return "\n".join(rows)


def _format_slot(track: TrackAnalysis, index: int, approved: bool) -> str:
    state = "OK" if approved else "PENDING"
    return (
        f"{index:>3}  {track.bpm:>6.2f}  {str(track.camelot):>5}  {track.energy:>4.2f}  "
        f"{track.duration_beats:>6}  {state:<8}  {track.path.name}"
    )


if __name__ == "__main__":
    raise SystemExit(main())
