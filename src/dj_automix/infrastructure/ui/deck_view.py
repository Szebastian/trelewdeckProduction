"""Vista de deck con telemetría real, jog visual y transporte de preescucha."""
from __future__ import annotations

import math
import tkinter as tk
from collections.abc import Callable

from ...domain.models import PlanSlot, SegmentKind
from . import theme

_SEGMENT_COLORS = {
    SegmentKind.INTRO: theme.SEG_INTRO,
    SegmentKind.BODY: theme.SEG_BODY,
    SegmentKind.BREAKDOWN: theme.SEG_BREAKDOWN,
    SegmentKind.OUTRO: theme.SEG_OUTRO,
}
_SEGMENT_LABELS = {
    SegmentKind.INTRO: "INTRO",
    SegmentKind.BODY: "BODY",
    SegmentKind.BREAKDOWN: "BREAK",
    SegmentKind.OUTRO: "OUTRO",
}


class DeckView:
    """Presenta un canal A/B y reutiliza las acciones reales de preescucha."""

    def __init__(
        self,
        parent: tk.Misc,
        channel: str,
        on_play: Callable[[str, PlanSlot], None],
        on_cue: Callable[[str, PlanSlot], None],
    ) -> None:
        self._channel = channel
        self._slot: PlanSlot | None = None
        self._on_play = on_play
        self._on_cue = on_cue
        self._playing = False
        self._playhead_beats = 0.0
        self._accent = theme.WAVE_A if channel == "A" else theme.WAVE_B

        self.frame = tk.Frame(
            parent, bg=theme.PANEL, highlightthickness=1,
            highlightbackground=theme.GRID,
        )
        card = tk.Frame(self.frame, bg=theme.PANEL)
        card.pack(fill="both", expand=True, padx=1, pady=1)
        self._build_header(card)

        self._platter = tk.Canvas(
            card, height=154, bg=theme.PANEL, highlightthickness=0,
        )
        self._platter.pack(fill="x", padx=theme.PAD, pady=(4, 6))
        self._platter.bind("<Configure>", lambda _event: self._draw_platter())

        section_header = tk.Frame(card, bg=theme.PANEL)
        section_header.pack(fill="x", padx=theme.PAD, pady=(0, 4))
        tk.Label(
            section_header, text="ESTRUCTURA DETECTADA", font=theme.LABEL,
            fg=theme.MUTED, bg=theme.PANEL,
        ).pack(side="left")
        self._segment_row = tk.Frame(card, bg=theme.PANEL)
        self._segment_row.pack(fill="x", padx=theme.PAD, pady=(0, 8))

        controls = tk.Frame(card, bg=theme.PANEL)
        controls.pack(fill="x", padx=theme.PAD, pady=(0, theme.PAD))
        self._play_button = tk.Button(
            controls, text="PLAY", command=self._play_selected, font=theme.LABEL,
            bg=theme.ACCENT if channel == "A" else theme.WARN,
            fg=theme.BG, activebackground=theme.ACCENT_LIGHT,
            activeforeground=theme.BG, relief="flat", padx=18, pady=8,
            state=tk.DISABLED,
        )
        self._play_button.pack(side="left", fill="x", expand=True)
        self._cue_button = tk.Button(
            controls, text="CUE", command=self._cue_selected, font=theme.LABEL,
            bg=theme.RAISED, fg=theme.FG, activebackground=theme.HIGHLIGHT,
            activeforeground=theme.FG, relief="flat", padx=18, pady=8,
            state=tk.DISABLED,
        )
        self._cue_button.pack(side="left", fill="x", expand=True, padx=(6, 0))

    def _build_header(self, parent: tk.Misc) -> None:
        header = tk.Frame(parent, bg=theme.PANEL)
        header.pack(fill="x", padx=theme.PAD, pady=(theme.PAD, 0))
        info = tk.Frame(header, bg=theme.PANEL)
        info.pack(side="left", fill="x", expand=True)
        badges = tk.Frame(info, bg=theme.PANEL)
        badges.pack(fill="x", anchor="w")
        tk.Label(
            badges, text=f"DECK {self._channel}", font=theme.LABEL,
            fg=theme.BG, bg=self._accent, padx=8, pady=3,
        ).pack(side="left")
        self._key = tk.Label(
            badges, text="--", font=theme.MONO_BOLD, fg=self._accent,
            bg=theme.PANEL, padx=8,
        )
        self._key.pack(side="left")
        self._status = tk.Label(
            badges, text="SIN PISTA", font=theme.MONO_SMALL,
            fg=theme.MUTED, bg=theme.PANEL,
        )
        self._status.pack(side="left")
        self._title = tk.Label(
            info, text="Selecciona una pista del plan", font=theme.TITLE,
            fg=theme.FG, bg=theme.PANEL, anchor="w",
        )
        self._title.pack(fill="x", pady=(5, 1))
        self._details = tk.Label(
            info, text="KEY --  ·  ENERGY --  ·  -- BEATS",
            font=theme.MONO_SMALL, fg=theme.MUTED, bg=theme.PANEL, anchor="w",
        )
        self._details.pack(fill="x")

        bpm_tile = tk.Frame(
            header, bg=theme.RAISED, highlightthickness=1,
            highlightbackground=theme.GRID,
        )
        bpm_tile.pack(side="right", padx=(theme.PAD, 0), pady=2)
        tk.Label(
            bpm_tile, text="BPM", font=theme.LABEL, fg=theme.MUTED,
            bg=theme.RAISED,
        ).pack(anchor="e", padx=10, pady=(5, 0))
        self._bpm = tk.Label(
            bpm_tile, text="--.--", font=("Consolas", 20, "bold"),
            fg=self._accent, bg=theme.RAISED,
        )
        self._bpm.pack(anchor="e", padx=10, pady=(0, 5))

    def show(self, slot: PlanSlot | None) -> None:
        self._slot = slot
        self._playing = False
        self._playhead_beats = float(slot.entry_beat) if slot is not None else 0.0
        for child in self._segment_row.winfo_children():
            child.destroy()
        if slot is None:
            self._title.configure(text="No hay una pista siguiente")
            self._key.configure(text="--")
            self._bpm.configure(text="--.--")
            self._details.configure(text="KEY --  ·  ENERGY --  ·  -- BEATS")
            self._status.configure(text="VACÍO", fg=theme.MUTED)
            self._play_button.configure(text="PLAY", state=tk.DISABLED)
            self._cue_button.configure(state=tk.DISABLED)
        else:
            track = slot.track
            name = track.path.name
            if len(name) > 46:
                name = f"{name[:43]}..."
            self._title.configure(text=name)
            self._key.configure(text=str(track.camelot))
            self._bpm.configure(text=f"{track.bpm:.2f}")
            self._details.configure(
                text=f"KEY {track.camelot}  ·  ENERGY {track.energy:.2f}  ·  "
                f"{track.duration_beats} BEATS"
            )
            self._status.configure(text="EN CUE", fg=theme.MUTED)
            self._play_button.configure(text="PLAY", state=tk.NORMAL)
            self._cue_button.configure(state=tk.NORMAL)
            self._render_segments(slot)
        self._draw_platter()

    def _render_segments(self, slot: PlanSlot) -> None:
        for segment in slot.track.segments:
            label = tk.Label(
                self._segment_row,
                text=_SEGMENT_LABELS[segment.kind],
                font=theme.MONO_SMALL,
                fg=theme.SEG_LABEL,
                bg=_SEGMENT_COLORS[segment.kind],
                padx=6,
                pady=5,
            )
            label.pack(side="left", fill="x", expand=True, padx=(0, 3))

    def set_playing(self, playing: bool) -> None:
        if playing == self._playing:
            return
        self._playing = playing
        self._play_button.configure(text="STOP" if playing else "PLAY")
        self._refresh_status()
        self._draw_platter()

    def set_playhead(self, position_beats: float) -> None:
        self._playhead_beats = max(0.0, position_beats)
        self._refresh_status()
        self._draw_platter()

    def _play_selected(self) -> None:
        if self._slot is not None:
            self._on_play(self._channel, self._slot)

    def _cue_selected(self) -> None:
        if self._slot is not None:
            self._on_cue(self._channel, self._slot)

    def _refresh_status(self) -> None:
        if self._slot is None:
            return
        at_cue = self._playhead_beats == float(self._slot.entry_beat)
        text = "EN VIVO" if self._playing else "EN CUE" if at_cue else "DETENIDO"
        color = theme.TERTIARY if self._playing else theme.MUTED
        self._status.configure(text=text, fg=color)

    def _draw_platter(self) -> None:
        canvas = self._platter
        canvas.delete("all")
        width = int(canvas.winfo_width())
        height = int(canvas.winfo_height())
        if width <= 1 or height <= 1:
            return
        center_x = width / 2
        center_y = height / 2
        radius = min(height / 2 - 8, 70)
        if radius < 10:
            return
        ring_color = theme.TERTIARY if self._playing else self._accent
        canvas.create_oval(
            center_x - radius, center_y - radius, center_x + radius,
            center_y + radius, fill=theme.RAISED, outline=theme.GRID, width=2,
        )
        for inset in (8, 16, 24, 32):
            groove = radius - inset
            if groove > 10:
                canvas.create_oval(
                    center_x - groove, center_y - groove, center_x + groove,
                    center_y + groove, outline=theme.GRID,
                )
        canvas.create_oval(
            center_x - 27, center_y - 27, center_x + 27, center_y + 27,
            fill=theme.PANEL, outline=theme.GRID,
        )
        seconds = 0.0
        progress = 0.0
        if self._slot is not None:
            track = self._slot.track
            seconds = self._playhead_beats * 60.0 / track.bpm
            progress = self._playhead_beats / track.duration_beats
        minutes = int(seconds // 60)
        seconds_in_minute = seconds % 60
        canvas.create_text(
            center_x, center_y - 5, text=f"{minutes:02d}:{seconds_in_minute:04.1f}",
            fill=theme.FG, font=theme.MONO_BOLD,
        )
        canvas.create_text(
            center_x, center_y + 11,
            text="EN VIVO" if self._playing else "EN CUE",
            fill=ring_color, font=theme.LABEL,
        )
        angle = progress * math.tau - math.pi / 2
        dot_x = center_x + math.cos(angle) * radius
        dot_y = center_y + math.sin(angle) * radius
        canvas.create_oval(
            dot_x - 4, dot_y - 4, dot_x + 4, dot_y + 4,
            fill=ring_color, outline="",
        )
