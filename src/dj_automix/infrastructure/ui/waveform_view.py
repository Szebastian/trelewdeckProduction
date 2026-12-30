"""Bloque 1: waveforms A/B con estructura, grilla de compases y cues."""
from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from typing import Final

from ...domain.models import MixerConfig, PlanSlot, SegmentKind
from . import theme

_SEGMENT_COLORS: Final = {
    SegmentKind.INTRO: theme.SEG_INTRO,
    SegmentKind.BODY: theme.SEG_BODY,
    SegmentKind.BREAKDOWN: theme.SEG_BREAKDOWN,
    SegmentKind.OUTRO: theme.SEG_OUTRO,
}
_CHANNEL_COLORS: Final = {"A": theme.WAVE_A, "B": theme.WAVE_B}
_CHANNEL_ROLES: Final = {"A": "SALIENTE", "B": "ENTRANTE"}
_EMPTY_TEXT: Final = {
    "A": "sin pista seleccionada - agrega tracks en el browser",
    "B": "sin pista siguiente en el plan",
}
_EMPTY_COMPOSITION_TEXT: Final = "sin composicion detectada"
_LANE_HEIGHT_PX: Final = 68
_COMPOSITION_HEIGHT_PX: Final = 20
_GRID_STEP_BEATS: Final = 16
_CUE_LABEL_OFFSET: Final = 4
_PLAYHEAD_TAG: Final = "playhead"


class WaveformView:
    """Dibuja A (saliente) y B (siguiente entrante) con envolvente y cues."""

    def __init__(
        self,
        parent: tk.Misc,
        cfg: MixerConfig,
        on_play: Callable[[str, PlanSlot], None],
        on_cue: Callable[[str, PlanSlot], None],
    ) -> None:
        self._cfg = cfg
        self._on_play = on_play
        self._on_cue = on_cue
        self._slots: dict[str, PlanSlot | None] = {"A": None, "B": None}
        self._playhead_beats: dict[str, float | None] = {"A": None, "B": None}
        self._titles: dict[str, tk.Label] = {}
        self._keys: dict[str, tk.Label] = {}
        self._metrics: dict[str, tk.Label] = {}
        self._times: dict[str, tk.Label] = {}
        self._composition_canvases: dict[str, tk.Canvas] = {}
        self._canvases: dict[str, tk.Canvas] = {}
        self._play_buttons: dict[str, tk.Button] = {}
        self._cue_buttons: dict[str, tk.Button] = {}
        self.frame = tk.Frame(parent, bg=theme.PANEL)

        header = tk.Frame(self.frame, bg=theme.PANEL)
        header.pack(fill="x", padx=theme.PAD, pady=(theme.PAD, 0))
        tk.Label(
            header,
            text="FORMAS DE ONDA PARALELAS",
            font=theme.TITLE,
            fg=theme.FG,
            bg=theme.PANEL,
        ).pack(side="left")
        for channel in ("A", "B"):
            self._build_lane(channel)

    def _build_lane(self, channel: str) -> None:
        accent = _CHANNEL_COLORS[channel]
        lane = tk.Frame(
            self.frame, bg=theme.RAISED, highlightthickness=1,
            highlightbackground=theme.GRID,
        )
        lane.pack(fill="x", padx=theme.PAD, pady=(6, 0))
        lane_header = tk.Frame(lane, bg=theme.RAISED)
        lane_header.pack(fill="x", padx=6, pady=(5, 2))
        tk.Label(
            lane_header,
            text=channel, font=theme.LABEL, fg=theme.BG,
            bg=theme.ACCENT if channel == "A" else theme.WARN,
            padx=7, pady=3,
        ).pack(side="left", padx=(0, 6))
        key = tk.Label(
            lane_header, text="--", font=theme.MONO_BOLD,
            fg=accent, bg=theme.RAISED,
        )
        key.pack(side="left", padx=(0, 8))
        self._keys[channel] = key
        title = tk.Label(
            lane_header,
            text="sin pista seleccionada",
            font=theme.BODY, fg=theme.FG, bg=theme.RAISED,
            anchor="w",
        )
        title.pack(side="left", fill="x", expand=True)
        self._titles[channel] = title
        metadata = tk.Frame(lane_header, bg=theme.RAISED)
        metadata.pack(side="right", padx=(6, 0))
        metrics = tk.Label(
            metadata, text="-- BPM  ·  -- beats", font=theme.MONO_SMALL,
            fg=theme.MUTED, bg=theme.RAISED, anchor="e",
        )
        metrics.pack(anchor="e")
        self._metrics[channel] = metrics
        time_label = tk.Label(
            metadata, text="--:--.- / --:--.-", font=theme.MONO_SMALL,
            fg=theme.FG, bg=theme.RAISED, anchor="e",
        )
        time_label.pack(anchor="e")
        self._times[channel] = time_label

        visual_row = tk.Frame(lane, bg=theme.RAISED)
        visual_row.pack(fill="x", padx=6, pady=(0, 6))
        controls = tk.Frame(visual_row, bg=theme.RAISED)
        controls.pack(side="left", padx=(0, 6))
        def play_selected_channel() -> None:
            self._request_play(channel)

        def cue_selected_channel() -> None:
            self._request_cue(channel)

        play_button = tk.Button(
            controls,
            text="PLAY",
            command=play_selected_channel,
            bg=theme.ACCENT if channel == "A" else theme.WARN,
            fg=theme.BG,
            activebackground=theme.ACCENT_LIGHT,
            activeforeground=theme.BG,
            relief="flat",
            padx=8,
            pady=6,
        )
        play_button.pack(fill="x", pady=(0, 4))
        cue_button = tk.Button(
            controls,
            text="CUE",
            command=cue_selected_channel,
            bg=theme.RAISED,
            fg=theme.ACCENT_LIGHT,
            activebackground=theme.WARN,
            activeforeground=theme.BG,
            relief="flat",
            padx=8,
            pady=6,
        )
        cue_button.pack(fill="x")
        self._play_buttons[channel] = play_button
        self._cue_buttons[channel] = cue_button

        visual = tk.Frame(visual_row, bg=theme.RAISED)
        visual.pack(side="left", fill="x", expand=True)
        composition = tk.Canvas(
            visual,
            height=_COMPOSITION_HEIGHT_PX,
            bg=theme.BG,
            highlightthickness=0,
        )
        composition.pack(fill="x", expand=True, pady=(0, 3))
        composition.bind("<Configure>", lambda _event: self.redraw())
        self._composition_canvases[channel] = composition

        canvas = tk.Canvas(
            visual,
            height=_LANE_HEIGHT_PX,
            bg=theme.BG,
            highlightthickness=0,
        )
        canvas.pack(fill="x", expand=True)
        canvas.bind("<Configure>", lambda _event: self.redraw())
        self._canvases[channel] = canvas

    def show(self, slot_a: PlanSlot, slot_b: PlanSlot | None) -> None:
        self._slots = {"A": slot_a, "B": slot_b}
        self._playhead_beats = {"A": None, "B": None}
        for channel, slot in self._slots.items():
            if slot is None:
                self._play_buttons[channel].configure(state=tk.DISABLED)
                self._cue_buttons[channel].configure(state=tk.DISABLED)
            else:
                self._play_buttons[channel].configure(state=tk.NORMAL)
                self._cue_buttons[channel].configure(state=tk.NORMAL)
            if slot is None:
                self._titles[channel].configure(text="sin siguiente pista")
                self._keys[channel].configure(text="--")
                self._metrics[channel].configure(text="-- BPM  ·  -- beats")
                self._times[channel].configure(text="--:--.- / --:--.-")
                continue
            track = slot.track
            self._titles[channel].configure(text=track.path.name)
            self._keys[channel].configure(text=str(track.camelot))
            self._metrics[channel].configure(
                text=f"{track.bpm:.2f} BPM  ·  {track.energy:.2f} NRJ  ·  "
                f"{track.duration_beats} BEATS"
            )
            self._update_time(channel)
        self.redraw()

    def set_playing(self, channel: str, playing: bool) -> None:
        self._play_buttons[channel].configure(text="STOP" if playing else "PLAY")

    def set_playhead(self, channel: str, position_beats: float | None) -> None:
        self._playhead_beats[channel] = position_beats
        self._update_time(channel)
        self._draw_playhead(channel)

    def _update_time(self, channel: str) -> None:
        slot = self._slots[channel]
        position = self._playhead_beats[channel]
        if slot is None or position is None:
            self._times[channel].configure(text="--:--.- / --:--.-")
            return
        bpm = slot.track.bpm
        current_seconds = position * 60.0 / bpm
        total_seconds = slot.track.duration_beats * 60.0 / bpm
        self._times[channel].configure(
            text=f"{self._format_time(current_seconds)} / "
            f"{self._format_time(total_seconds)}"
        )

    @staticmethod
    def _format_time(seconds: float) -> str:
        minutes = int(seconds // 60)
        remainder = seconds % 60
        return f"{minutes:02d}:{remainder:04.1f}"

    def clear(self) -> None:
        self._slots = {"A": None, "B": None}
        for title in self._titles.values():
            title.configure(text="sin pista seleccionada")
        for key in self._keys.values():
            key.configure(text="--")
        for metrics in self._metrics.values():
            metrics.configure(text="-- BPM  ·  -- beats")
        for time_label in self._times.values():
            time_label.configure(text="--:--.- / --:--.-")
        for channel in self._play_buttons:
            self._play_buttons[channel].configure(text="PLAY", state="disabled")
            self._cue_buttons[channel].configure(state="disabled")
        self.redraw()

    def _request_play(self, channel: str) -> None:
        slot = self._slots[channel]
        if slot is not None:
            self._on_play(channel, slot)

    def _request_cue(self, channel: str) -> None:
        slot = self._slots[channel]
        if slot is not None:
            self._on_cue(channel, slot)

    def redraw(self) -> None:
        for channel, canvas in self._canvases.items():
            self._redraw_lane(channel, self._composition_canvases[channel], canvas)

    def _redraw_lane(
        self, channel: str, composition: tk.Canvas, canvas: tk.Canvas
    ) -> None:
        composition_width = int(composition.winfo_width())
        composition_height = int(composition.winfo_height())
        width = int(canvas.winfo_width())
        height = int(canvas.winfo_height())
        composition.delete("all")
        canvas.delete("all")
        if min(composition_width, composition_height, width, height) <= 1:
            return
        slot = self._slots[channel]
        if slot is None:
            composition.create_text(
                composition_width // 2,
                composition_height // 2,
                text=_EMPTY_COMPOSITION_TEXT,
                fill=theme.MUTED,
                font=theme.MONO_SMALL,
            )
            canvas.create_text(
                width // 2,
                height // 2,
                text=_EMPTY_TEXT[channel],
                fill=theme.MUTED,
                font=theme.MONO,
            )
            self._draw_playhead(channel)
            return
        self._draw_segments(composition, slot, composition_width, composition_height)
        self._draw_envelope(canvas, slot, width, height, _CHANNEL_COLORS[channel])
        self._draw_grid(canvas, slot, width, height)
        self._draw_cues(canvas, slot, width, height)
        self._draw_playhead(channel)

    def _draw_playhead(self, channel: str) -> None:
        slot = self._slots[channel]
        position = self._playhead_beats[channel]
        canvases = (self._composition_canvases[channel], self._canvases[channel])
        if slot is None or position is None:
            for canvas in canvases:
                canvas.delete(_PLAYHEAD_TAG)
            return

        duration = slot.track.duration_beats
        clamped_position = max(0.0, min(position, float(duration)))
        for canvas in canvases:
            width = int(canvas.winfo_width())
            height = int(canvas.winfo_height())
            if width <= 1 or height <= 1:
                continue
            x = clamped_position / duration * width
            items = canvas.find_withtag(_PLAYHEAD_TAG)
            if items:
                canvas.coords(items[0], x, 0, x, height)
            else:
                canvas.create_line(
                    x,
                    0,
                    x,
                    height,
                    fill=theme.FG,
                    width=2,
                    tags=(_PLAYHEAD_TAG,),
                )
            canvas.tag_raise(_PLAYHEAD_TAG)

    def _draw_segments(
        self, canvas: tk.Canvas, slot: PlanSlot, width: int, height: int
    ) -> None:
        total = slot.track.duration_beats
        for segment in slot.track.segments:
            x0 = segment.start_beat / total * width
            x1 = segment.end_beat / total * width
            color = _SEGMENT_COLORS[segment.kind]
            canvas.create_rectangle(
                x0, 0, x1, height, fill=color, outline=theme.BG, width=1
            )
            if x1 - x0 > 40:
                canvas.create_text(
                    (x0 + x1) / 2,
                    height // 2,
                    text=segment.kind.value.upper(),
                    fill=theme.SEG_LABEL,
                    font=theme.MONO_SMALL,
                )

    def _draw_envelope(
        self, canvas: tk.Canvas, slot: PlanSlot, width: int, height: int, color: str
    ) -> None:
        envelope = slot.track.envelope
        top = 4
        bottom = height - 4
        center = (top + bottom) / 2
        half = (bottom - top) / 2
        for x in range(width):
            index = min(int(x * len(envelope) / width), len(envelope) - 1)
            amplitude = envelope[index] * half
            canvas.create_line(
                x, center - amplitude, x, center + amplitude, fill=color
            )

    def _draw_grid(self, canvas: tk.Canvas, slot: PlanSlot, width: int, height: int) -> None:
        total = slot.track.duration_beats
        beat = _GRID_STEP_BEATS
        while beat < total:
            x = beat / total * width
            canvas.create_line(x, 0, x, height, fill=theme.GRID)
            canvas.create_text(
                x + _CUE_LABEL_OFFSET,
                height - _CUE_LABEL_OFFSET,
                text=f"{beat}",
                anchor="sw",
                fill=theme.MUTED,
                font=theme.MONO_SMALL,
            )
            beat += _GRID_STEP_BEATS

    def _draw_cues(self, canvas: tk.Canvas, slot: PlanSlot, width: int, height: int) -> None:
        total = slot.track.duration_beats
        for beat, color, label in (
            (slot.entry_beat, theme.ACCENT, "IN"),
            (slot.exit_beat, theme.WARN, "OUT"),
        ):
            x = beat / total * width
            canvas.create_line(x, 0, x, height, fill=color, dash=(4, 3))
            canvas.create_text(
                x + _CUE_LABEL_OFFSET,
                _CUE_LABEL_OFFSET,
                text=label,
                anchor="nw",
                fill=color,
                font=theme.MONO_SMALL,
            )
