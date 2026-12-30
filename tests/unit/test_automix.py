from __future__ import annotations

from pathlib import Path

import pytest

from dj_automix.domain.models import (
    CamelotKey,
    MixerConfig,
    PlanSlot,
    Segment,
    SegmentKind,
    SetPlan,
    TrackAnalysis,
)
from dj_automix.domain.policies import cabin_curve
from dj_automix.infrastructure.audio.automix import AutoMixSession, AutoMixTimeline

MixValues = tuple[float, float, float, float]


class FakeAutoMixPlayer:
    def __init__(self) -> None:
        self.playing: dict[str, Path] = {}
        self.started: list[tuple[str, Path, float]] = []
        self.stopped: list[str] = []
        self.mix: dict[str, MixValues] = {}
        self.mix_calls: list[tuple[str, MixValues]] = []

    def play(self, channel: str, path: Path, start_seconds: float) -> None:
        self.playing[channel] = path
        self.started.append((channel, path, start_seconds))

    def stop(self, channel: str) -> None:
        if self.playing.pop(channel, None) is not None:
            self.stopped.append(channel)

    def set_mix(
        self, channel: str, fader: float, low: float, mid: float, high: float
    ) -> None:
        values = (fader, low, mid, high)
        self.mix[channel] = values
        self.mix_calls.append((channel, values))


def _slot(
    tmp_path: Path, index: int, *, bpm: float = 120.0, beats: int = 128
) -> PlanSlot:
    track = TrackAnalysis(
        path=(tmp_path / f"track-{index}.mp3").resolve(),
        bpm=bpm,
        camelot=CamelotKey(8, "A"),
        energy=0.7,
        duration_beats=beats,
        segments=(
            Segment(SegmentKind.INTRO, 0, beats // 4),
            Segment(SegmentKind.BODY, beats // 4, beats - beats // 4),
            Segment(SegmentKind.OUTRO, beats - beats // 4, beats),
        ),
        envelope=(0.5,) * 8,
    )
    return PlanSlot(index, track, 0, beats)


def _plan(tmp_path: Path, count: int, *, beats: int = 128) -> SetPlan:
    return SetPlan(tuple(_slot(tmp_path, index, beats=beats) for index in range(count)))


def test_timeline_uses_cabin_overlap_and_never_stacks_three_channels(
    tmp_path: Path,
) -> None:
    cfg = MixerConfig()
    timeline = AutoMixTimeline(_plan(tmp_path, 3), cfg)

    first, second, third = timeline.steps
    assert [step.channel for step in timeline.steps] == ["A", "B", "A"]
    assert first.start_sec == 0.0
    assert second.start_sec == pytest.approx(32.0)
    assert first.end_sec == pytest.approx(64.0)
    assert second.end_sec == pytest.approx(96.0)
    assert third.start_sec >= first.end_sec
    assert third.start_sec == pytest.approx(64.0)
    assert timeline.total_seconds == pytest.approx(128.0)

    for elapsed in (0.0, 31.9, 32.0, 63.9, 64.0, 95.9):
        assert len(timeline.active_steps(elapsed)) <= 2


def test_session_starts_incoming_in_overlap_and_follows_cabin_curve(
    tmp_path: Path,
) -> None:
    cfg = MixerConfig()
    plan = _plan(tmp_path, 2)
    timeline = AutoMixTimeline(plan, cfg)
    session = AutoMixSession(timeline, cfg)
    player = FakeAutoMixPlayer()
    session.start(100.0)

    assert session.tick(100.0, player) is True
    assert player.started == [("A", plan.slots[0].track.path, 0.0)]
    assert player.mix["A"] == pytest.approx((1.0, 1.0, 1.0, 1.0))
    assert player.mix["B"] == pytest.approx((0.0, 1.0, 1.0, 1.0))
    initial = session.snapshot(100.0)
    assert initial.current_slot_index == 0
    assert initial.channel_a_slot == 0
    assert initial.channel_b_slot == 1
    assert initial.active_channels == ("A",)
    assert initial.transitioning is False

    assert session.tick(132.0, player) is True
    assert player.started[-1] == ("B", plan.slots[1].track.path, 0.0)
    assert session.snapshot(132.0).transitioning is True

    assert session.tick(148.0, player) is True
    expected = cabin_curve(8, cfg.transition_bars, cfg)
    assert player.mix["A"] == pytest.approx(expected.channel_a())
    assert player.mix["B"] == pytest.approx(expected.channel_b())
    transition = session.snapshot(148.0)
    assert transition.transitioning is True
    assert transition.active_channels == ("A", "B")
    assert transition.mix["A"] == pytest.approx(expected.channel_a())
    assert transition.mix["B"] == pytest.approx(expected.channel_b())
    assert transition.position_beats["B"] == pytest.approx(32.0)

    assert session.tick(164.0, player) is True
    assert "A" in player.stopped
    assert set(player.playing) == {"B"}
    assert player.mix["B"] == pytest.approx((1.0, 1.0, 1.0, 1.0))
    after = session.snapshot(164.0)
    assert after.current_slot_index == 1
    assert after.channel_a_slot is None
    assert after.channel_b_slot == 1
    assert after.transitioning is False
    assert after.active_channels == ("B",)
    assert after.position_beats["B"] == pytest.approx(64.0)

    assert session.tick(195.9, player) is True
    assert session.tick(196.0, player) is False
    assert player.playing == {}
    assert session.playing is False
    assert session.snapshot(196.0).current_slot_index == 1


def test_session_can_start_from_selected_slot(tmp_path: Path) -> None:
    cfg = MixerConfig()
    plan = _plan(tmp_path, 2)
    timeline = AutoMixTimeline(plan, cfg, start_index=1)
    session = AutoMixSession(timeline, cfg)
    player = FakeAutoMixPlayer()
    session.start(50.0)

    assert session.tick(50.0, player) is True
    assert player.started == [("A", plan.slots[1].track.path, 0.0)]
    snapshot = session.snapshot(50.0)
    assert snapshot.current_slot_index == 1
    assert snapshot.channel_a_slot == 1
    assert snapshot.channel_b_slot is None
    assert timeline.total_seconds == pytest.approx(64.0)


def test_automix_syncs_incoming_track_tempo_ratio_to_outgoing_bpm(tmp_path: Path) -> None:
    plan = SetPlan(
        (
            _slot(tmp_path, 0, bpm=140.0, beats=256),
            _slot(tmp_path, 1, bpm=128.0, beats=256),
        )
    )
    timeline = AutoMixTimeline(plan, MixerConfig())

    assert timeline.steps[0].tempo_ratio == pytest.approx(1.0)
    assert timeline.steps[1].tempo_ratio == pytest.approx(140.0 / 128.0)


def test_automix_passes_tempo_ratio_to_capable_player(tmp_path: Path) -> None:
    class TempoAwarePlayer:
        def __init__(self) -> None:
            self.calls: list[tuple[str, Path, float, float]] = []

        def play(
            self,
            channel: str,
            path: Path,
            start_seconds: float,
            tempo_ratio: float = 1.0,
        ) -> None:
            self.calls.append((channel, path, start_seconds, tempo_ratio))

        def stop(self, _channel: str) -> None:
            return None

        def set_mix(
            self, _channel: str, _fader: float, _low: float, _mid: float, _high: float
        ) -> None:
            return None

    plan = SetPlan(
        (
            _slot(tmp_path, 0, bpm=136.0, beats=128),
            _slot(tmp_path, 1, bpm=130.0, beats=128),
        )
    )
    timeline = AutoMixTimeline(plan, MixerConfig())
    session = AutoMixSession(timeline, MixerConfig())
    player = TempoAwarePlayer()

    session.start(0.0)
    assert session.tick(timeline.steps[1].start_sec + 0.1, player) is True
    assert player.calls[-1][0] == "B"
    assert player.calls[-1][3] == pytest.approx(136.0 / 130.0)
