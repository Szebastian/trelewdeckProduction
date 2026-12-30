"""Mezclador de dos canales con EQ rotativo y medidor master real."""
from __future__ import annotations

import math
import tkinter as tk
from collections.abc import Callable, Sequence
from typing import Final

from ...domain.models import MixerConfig, TransitionWindow
from . import theme

_CURVE_COLORS: Final = (
    theme.WAVE_A,
    "#3a7bd5",
    "#76c7f2",
    "#a7dcf7",
    theme.WAVE_B,
    "#d5a33a",
    "#f2d076",
    "#f7e6a7",
)
_CURVE_NAMES: Final = ("fA", "lowA", "midA", "highA", "fB", "lowB", "midB", "highB")
_EQ_COLORS: Final = {
    "high": theme.ACCENT_LIGHT,
    "mid": "#76c7f2",
    "low": theme.WARN,
}
_KILL_EPSILON: Final = 0.02
_PREVIEW_HEIGHT: Final = 56
_PREVIEW_PAD: Final = 6
_FADER_SCALE_LENGTH: Final = 126
_KNOB_SIZE: Final = 42
_METER_SEGMENTS: Final = 12


class MixerView:
    """Controla el vector de mezcla y dibuja EQ, VU y curvas por compás."""

    def __init__(
        self,
        parent: tk.Misc,
        cfg: MixerConfig,
        on_change: Callable[[], None] | None = None,
    ) -> None:
        self._cfg = cfg
        self._on_change = on_change
        self._ready = False
        self._preview_windows: tuple[TransitionWindow, ...] = ()
        self._master_levels = (0.0, 0.0)
        self._knob_drags: dict[str, tuple[int, float]] = {}
        self._knob_canvases: dict[str, tk.Canvas] = {}
        self._band_readouts: dict[str, tk.Label] = {}
        self._indicators: dict[str, tk.Label] = {}
        self.frame = tk.Frame(parent, bg=theme.PANEL, width=theme.MIXER_WIDTH)
        self._vars: dict[str, tk.DoubleVar] = self._initial_vars()
        self._build_header()
        strips = tk.Frame(self.frame, bg=theme.PANEL)
        strips.pack(fill="both", expand=True, padx=4)
        self._build_channel(strips, "A")
        self._build_meter(strips)
        self._build_channel(strips, "B")
        self._build_preview()
        self._ready = True
        self.reset()

    @staticmethod
    def _initial_vars() -> dict[str, tk.DoubleVar]:
        values = {
            "fA": 1.0,
            "fB": 0.0,
            "lowA": 1.0,
            "midA": 1.0,
            "highA": 1.0,
            "lowB": 1.0,
            "midB": 1.0,
            "highB": 1.0,
        }
        return {key: tk.DoubleVar(value=value) for key, value in values.items()}

    def _build_header(self) -> None:
        header = tk.Frame(self.frame, bg=theme.PANEL)
        header.pack(fill="x", padx=theme.PAD, pady=(theme.PAD, 4))
        tk.Label(
            header, text="MEZCLADOR 2CH", font=theme.TITLE,
            fg=theme.FG, bg=theme.PANEL,
        ).pack(side="left")
        tk.Label(
            header, text="MASTER L/R", font=theme.MONO_SMALL,
            fg=theme.MUTED, bg=theme.PANEL,
        ).pack(side="right")

    def _build_channel(self, parent: tk.Misc, name: str) -> None:
        accent = theme.WAVE_A if name == "A" else theme.WAVE_B
        strip = tk.Frame(
            parent, bg=theme.RAISED, highlightthickness=1,
            highlightbackground=theme.GRID,
        )
        strip.pack(side="left", fill="both", expand=True, padx=2)
        tk.Label(
            strip, text=f"CANAL {name}", font=theme.LABEL,
            fg=accent, bg=theme.RAISED,
        ).pack(fill="x", padx=4, pady=(5, 2))
        controls = tk.Frame(strip, bg=theme.RAISED)
        controls.pack(fill="both", expand=True, padx=3, pady=(0, 4))

        bands = tk.Frame(controls, bg=theme.RAISED)
        bands.pack(side="left", fill="both", expand=True)
        for band in ("high", "mid", "low"):
            self._build_band(bands, name, band)

        fader_column = tk.Frame(controls, bg=theme.RAISED)
        fader_column.pack(side="right", fill="y", padx=(2, 0))
        fader = tk.Scale(
            fader_column, from_=1.0, to=0.0, orient="vertical",
            length=_FADER_SCALE_LENGTH, resolution=0.01, showvalue=False,
            font=theme.MONO_SMALL, bg=theme.RAISED, fg=theme.FG,
            highlightthickness=0, troughcolor=theme.BG, bd=0,
            command=self._on_scale,
        )
        fader.pack()
        fader.configure(variable=self._vars[f"f{name}"])
        tk.Label(
            fader_column, text="CH FADER", font=theme.MONO_SMALL,
            fg=theme.MUTED, bg=theme.RAISED,
        ).pack(pady=(0, 2))
        if name == "B":
            warning = tk.Label(
                strip, text="MID B < 0.5", font=theme.MONO_SMALL,
                fg=theme.MUTED, bg=theme.RAISED,
            )
            warning.pack(fill="x", pady=(0, 4))
            self._indicators["mid_b_warn"] = warning

    def _build_band(self, parent: tk.Misc, channel: str, band: str) -> None:
        key = f"{band}{channel}"
        row = tk.Frame(parent, bg=theme.RAISED)
        row.pack(fill="x", pady=(2, 0))
        canvas = tk.Canvas(
            row, width=_KNOB_SIZE, height=_KNOB_SIZE,
            bg=theme.RAISED, highlightthickness=0, cursor="hand2",
        )
        canvas.pack(side="left")
        self._knob_canvases[key] = canvas
        canvas.bind("<Button-1>", self._knob_binding(key, self._start_knob_drag))
        canvas.bind("<B1-Motion>", self._knob_binding(key, self._move_knob))
        canvas.bind("<ButtonRelease-1>", self._knob_binding(key, self._end_knob_drag))
        canvas.bind("<MouseWheel>", self._knob_binding(key, self._turn_knob))

        readout_column = tk.Frame(row, bg=theme.RAISED)
        readout_column.pack(side="left", fill="x", expand=True, padx=(2, 0))
        tk.Label(
            readout_column, text=band.upper(), font=theme.LABEL,
            fg=theme.MUTED, bg=theme.RAISED, anchor="w",
        ).pack(fill="x")
        readout = tk.Label(
            readout_column, text="0 dB", font=theme.MONO_SMALL,
            fg=theme.FG, bg=theme.RAISED, anchor="w",
        )
        readout.pack(fill="x")
        self._band_readouts[key] = readout

    @staticmethod
    def _knob_binding(
        key: str, handler: Callable[[tk.Event, str], None]
    ) -> Callable[[tk.Event], None]:
        def bind_event(event: tk.Event) -> None:
            handler(event, key)

        return bind_event

    def _start_knob_drag(self, event: tk.Event, key: str) -> None:
        self._knob_drags[key] = (int(event.y), float(self._vars[key].get()))

    def _move_knob(self, event: tk.Event, key: str) -> None:
        drag = self._knob_drags.get(key)
        if drag is None:
            return
        start_y, start_value = drag
        value = start_value + (start_y - int(event.y)) / 90.0
        self._vars[key].set(min(1.0, max(0.0, value)))
        self.refresh()

    def _end_knob_drag(self, _event: tk.Event, key: str) -> None:
        self._knob_drags.pop(key, None)

    def _turn_knob(self, event: tk.Event, key: str) -> None:
        direction = 1.0 if int(event.delta) > 0 else -1.0
        value = float(self._vars[key].get()) + direction * 0.04
        self._vars[key].set(min(1.0, max(0.0, value)))
        self.refresh()

    def _build_meter(self, parent: tk.Misc) -> None:
        meter = tk.Frame(
            parent, bg=theme.RAISED, width=42, highlightthickness=1,
            highlightbackground=theme.GRID,
        )
        meter.pack(side="left", fill="y", padx=3)
        meter.pack_propagate(False)
        tk.Label(
            meter, text="L/R", font=theme.MONO_SMALL,
            fg=theme.MUTED, bg=theme.RAISED,
        ).pack(pady=(5, 2))
        self._meter_canvas = tk.Canvas(
            meter, bg=theme.RAISED, highlightthickness=0, width=38,
        )
        self._meter_canvas.pack(fill="both", expand=True, padx=2, pady=(0, 5))
        self._meter_canvas.bind("<Configure>", lambda _event: self._draw_meter())

    def _draw_meter(self) -> None:
        canvas = self._meter_canvas
        canvas.delete("all")
        width = int(canvas.winfo_width())
        height = int(canvas.winfo_height())
        if width <= 1 or height <= 1:
            return
        column_width = max(4, (width - 10) // 2)
        gap = 3
        segment_gap = 2
        segment_height = max(
            3, (height - (_METER_SEGMENTS - 1) * segment_gap) // _METER_SEGMENTS
        )
        colors = (theme.TERTIARY, theme.TERTIARY, theme.TERTIARY,
                  theme.TERTIARY, theme.TERTIARY, theme.TERTIARY,
                  theme.TERTIARY, theme.TERTIARY, theme.WARN, theme.WARN,
                  theme.DANGER, theme.DANGER)
        for column, level in enumerate(self._master_levels):
            x0 = 5 + column * (column_width + gap)
            lit_count = min(
                _METER_SEGMENTS,
                int(level * _METER_SEGMENTS + 0.5),
            )
            for segment in range(_METER_SEGMENTS):
                y1 = height - segment * (segment_height + segment_gap)
                y0 = y1 - segment_height
                color = (
                    colors[segment]
                    if segment < lit_count else theme.HIGHLIGHT
                )
                canvas.create_rectangle(
                    x0, y0, x0 + column_width, y1,
                    fill=color, outline="",
                )

    def set_master_levels(self, left: float, right: float) -> None:
        self._master_levels = (
            min(1.0, max(0.0, left)),
            min(1.0, max(0.0, right)),
        )
        self._draw_meter()

    def _build_preview(self) -> None:
        box = tk.Frame(
            self.frame, bg=theme.BG, highlightthickness=1,
            highlightbackground=theme.GRID,
        )
        box.pack(fill="x", padx=theme.PAD, pady=(4, theme.PAD))
        tk.Label(
            box, text="CURVAS DE TRANSICIÓN", font=theme.MONO_SMALL,
            fg=theme.MUTED, bg=theme.BG,
        ).pack(anchor="w", padx=6, pady=(4, 0))
        self._preview = tk.Canvas(
            box, height=_PREVIEW_HEIGHT, bg=theme.BG, highlightthickness=0,
        )
        self._preview.pack(fill="x", padx=4, pady=4)
        self._preview.bind("<Configure>", lambda _event: self._draw_preview())

    def reset(self) -> None:
        """Canal A al 100 %, canal B en silencio."""
        self._vars["fA"].set(1.0)
        self._vars["fB"].set(0.0)
        for channel in ("A", "B"):
            for band in ("low", "mid", "high"):
                self._vars[f"{band}{channel}"].set(1.0)
        self.refresh()

    def set_change_handler(self, handler: Callable[[], None]) -> None:
        self._on_change = handler
        handler()

    def u(self) -> tuple[float, ...]:
        """Vector u_t = [fA, lowA, midA, highA, fB, lowB, midB, highB]."""
        order = ("fA", "lowA", "midA", "highA", "fB", "lowB", "midB", "highB")
        return tuple(float(self._vars[key].get()) for key in order)

    def show_preview(self, windows: Sequence[TransitionWindow]) -> None:
        """Dibuja las ocho curvas de la transición seleccionada."""
        self._preview_windows = tuple(windows)
        self._draw_preview()

    def _draw_preview(self) -> None:
        self._preview.delete("all")
        width = int(self._preview.winfo_width())
        height = int(self._preview.winfo_height())
        if width <= 1 or height <= 1 or not self._preview_windows:
            return
        count = len(self._preview_windows)
        for curve_index in range(len(_CURVE_NAMES)):
            points: list[float] = []
            for position, window in enumerate(self._preview_windows):
                x = position / max(count - 1, 1) * (width - 1)
                value = window.as_vector()[curve_index]
                y = _PREVIEW_PAD + (1.0 - value) * (height - 2 * _PREVIEW_PAD)
                points.extend((x, y))
            self._preview.create_line(
                *points, fill=_CURVE_COLORS[curve_index], width=1,
            )
        self._preview.create_text(
            4, 4, anchor="nw", text=" ".join(_CURVE_NAMES),
            fill=theme.MUTED, font=theme.MONO_SMALL,
        )

    def refresh(self) -> None:
        """Actualiza los readouts del EQ y la restricción midB."""
        for key in self._knob_canvases:
            self._draw_knob(key)
        for key, label in self._band_readouts.items():
            value = float(self._vars[key].get())
            killed = value <= _KILL_EPSILON
            gain_db = (value - 1.0) * self._cfg.kill_depth_db
            label.configure(
                text="KILL" if killed else f"{gain_db:+.0f} dB",
                fg=theme.DANGER if killed else theme.FG,
            )
        for key, label in self._indicators.items():
            if key == "mid_b_warn":
                over = float(self._vars["midB"].get()) > self._cfg.mid_b_initial_max
                label.configure(
                    fg=theme.WARN if over else theme.MUTED,
                    text="MID B OVER!" if over else "MID B KILL",
                )
        if self._on_change is not None:
            self._on_change()

    def _draw_knob(self, key: str) -> None:
        canvas = self._knob_canvases[key]
        canvas.delete("all")
        value = float(self._vars[key].get())
        center = _KNOB_SIZE / 2
        radius = 15
        canvas.create_oval(
            center - radius, center - radius, center + radius, center + radius,
            fill=theme.PANEL, outline=theme.GRID, width=2,
        )
        canvas.create_line(
            *self._arc_points(center, center, radius + 4, 0.0, 1.0),
            fill=theme.GRID, width=2,
        )
        if value > 0.0:
            canvas.create_line(
                *self._arc_points(center, center, radius + 4, 0.0, value),
                fill=_EQ_COLORS[key[:-1]], width=2,
            )
        angle = math.radians(135.0 + 135.0 * value)
        pointer_x = center + math.cos(angle) * 9
        pointer_y = center - math.sin(angle) * 9
        canvas.create_line(
            center, center, pointer_x, pointer_y,
            fill=theme.FG, width=2, capstyle=tk.ROUND,
        )
        canvas.create_oval(
            center - 2, center - 2, center + 2, center + 2,
            fill=theme.FG, outline="",
        )

    @staticmethod
    def _arc_points(
        center_x: float, center_y: float, radius: float,
        start_fraction: float, end_fraction: float,
    ) -> list[float]:
        points: list[float] = []
        samples = 24
        for index in range(samples + 1):
            fraction = start_fraction + (
                (end_fraction - start_fraction) * index / samples
            )
            angle = math.radians(135.0 + 135.0 * fraction)
            points.extend((
                center_x + math.cos(angle) * radius,
                center_y - math.sin(angle) * radius,
            ))
        return points

    def _on_scale(self, _value: str) -> None:
        if self._ready:
            self.refresh()
