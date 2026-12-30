from __future__ import annotations

from pathlib import Path

import pytest

from dj_automix.application.reorder_plan import ReorderPlan
from dj_automix.domain.models import (
    ApprovalError,
    CamelotKey,
    InvalidPlanError,
    MixerConfig,
    PlanSlot,
    Segment,
    SegmentKind,
    SetPlan,
    TrackAnalysis,
)
from dj_automix.infrastructure.persistence.sqlite_plan import SqlitePlanRepository


def _approved_plan(tmp_path: Path) -> SetPlan:
    slots: list[PlanSlot] = []
    for index in range(5):
        track = TrackAnalysis(
            path=(tmp_path / f"track-{index}.mp3").resolve(),
            bpm=124.0,
            camelot=CamelotKey(8, "A"),
            energy=0.5 + index * 0.1,
            duration_beats=128,
            segments=(
                Segment(SegmentKind.INTRO, 0, 32),
                Segment(SegmentKind.BODY, 32, 96),
                Segment(SegmentKind.OUTRO, 96, 128),
            ),
            envelope=(0.5,) * 8,
        )
        slots.append(PlanSlot(index, track, 0, 128, approved=True))
    return SetPlan(tuple(slots))


def _names(plan: SetPlan) -> list[str]:
    return [slot.track.path.name for slot in plan.slots]


def test_set_plan_move_reorders_and_unapproves_affected_block(tmp_path: Path) -> None:
    plan = _approved_plan(tmp_path)

    moved = plan.move(1, 2)

    assert _names(moved) == [
        "track-0.mp3",
        "track-2.mp3",
        "track-1.mp3",
        "track-3.mp3",
        "track-4.mp3",
    ]
    assert [slot.index for slot in moved.slots] == [0, 1, 2, 3, 4]
    assert [slot.approved for slot in moved.slots] == [False, False, False, False, True]
    assert plan.move(2, 2) is plan


def test_set_plan_move_rejects_out_of_range_slots(tmp_path: Path) -> None:
    plan = _approved_plan(tmp_path)

    with pytest.raises(ApprovalError, match="inexistente"):
        plan.move(0, 5)


def test_reorder_plan_persists_move_and_validates_integer_positions(tmp_path: Path) -> None:
    repository = SqlitePlanRepository(tmp_path / "plan.sqlite")
    repository.save(_approved_plan(tmp_path))
    use_case = ReorderPlan(repository, MixerConfig())

    moved = use_case.move(4, 0)

    assert _names(moved) == [
        "track-4.mp3",
        "track-0.mp3",
        "track-1.mp3",
        "track-2.mp3",
        "track-3.mp3",
    ]
    persisted = repository.load()
    assert persisted is not None
    assert _names(persisted) == _names(moved)
    assert persisted.pending_indices == (0, 1, 2, 3, 4)
    with pytest.raises(InvalidPlanError, match="entero"):
        use_case.move(True, 0)
    with pytest.raises(ApprovalError, match="inexistente"):
        use_case.move(0, 9)
