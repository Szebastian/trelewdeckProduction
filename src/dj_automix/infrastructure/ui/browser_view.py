"""Explorador del plan con filtros, selección de decks y curva de energía."""
from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from tkinter import ttk
from typing import Final

from ...domain.models import PlanSlot, SetPlan
from . import theme

_COLUMNS: Final = ("#", "BPM", "KEY", "NRJ", "BEATS", "STATE", "TRACK")
_COL_WIDTHS: Final = {
    "#": 38,
    "BPM": 72,
    "KEY": 54,
    "NRJ": 58,
    "BEATS": 70,
    "STATE": 88,
}
_FILTER_LABELS: Final = {
    "all": "Todas las pistas",
    "pending": "Pendientes",
    "approved": "Aprobadas",
}


class BrowserView:
    """Lista pistas del plan; importar, filtrar y aprobar son acciones reales."""

    def __init__(
        self,
        parent: tk.Misc,
        on_select: Callable[[PlanSlot, PlanSlot | None], None],
        on_import: Callable[[], None],
        on_approve_all: Callable[[], None],
    ) -> None:
        self.frame = tk.Frame(parent, bg=theme.PANEL, highlightthickness=1,
                              highlightbackground=theme.GRID)
        self._on_select = on_select
        self._plan: SetPlan | None = None
        self._filter = "all"
        self._last_selected: tuple[PlanSlot, PlanSlot | None] | None = None
        self._filter_buttons: dict[str, tk.Button] = {}
        self._filter_counts: dict[str, tk.Label] = {}

        header = tk.Frame(self.frame, bg=theme.PANEL)
        header.pack(fill="x", padx=theme.PAD, pady=(theme.PAD, 6))
        tk.Label(
            header, text="BIBLIOTECA / PLAN DE MEZCLA", font=theme.TITLE,
            fg=theme.FG, bg=theme.PANEL,
        ).pack(side="left")
        self._make_button(
            header, "IMPORTAR AUDIO", on_import, theme.FG, theme.SURFACE
        ).pack(side="left", padx=(theme.PAD, 0))
        self._approve_button = self._make_button(
            header, "APROBAR TODO", on_approve_all, theme.TERTIARY, theme.SURFACE
        )
        self._approve_button.configure(state=tk.DISABLED)
        self._approve_button.pack(side="left", padx=(6, 0))
        self._gate_label = tk.Label(
            header, text="GATE 0/0", font=theme.MONO_BOLD, fg=theme.WARN,
            bg=theme.PANEL,
        )
        self._gate_label.pack(side="right")

        body = tk.Frame(self.frame, bg=theme.PANEL)
        body.pack(fill="both", expand=True, padx=theme.PAD, pady=(0, theme.PAD))
        self._build_sidebar(body)
        main = tk.Frame(body, bg=theme.PANEL)
        main.pack(side="left", fill="both", expand=True)
        self._build_energy_panel(main)
        self._build_track_table(main)
        self.drop_targets: tuple[object, ...] = (
            self.frame, self._sidebar, self._table_frame, self._tree, self._energy_panel,
        )

    def _build_sidebar(self, parent: tk.Misc) -> None:
        sidebar = tk.Frame(
            parent, bg=theme.BG, width=175, highlightthickness=1,
            highlightbackground=theme.GRID,
        )
        self._sidebar = sidebar
        sidebar.pack(side="left", fill="y", padx=(0, theme.PAD))
        sidebar.pack_propagate(False)
        tk.Label(
            sidebar, text="COLECCIÓN", font=theme.LABEL, fg=theme.MUTED,
            bg=theme.BG, anchor="w",
        ).pack(fill="x", padx=theme.PAD, pady=(theme.PAD, 6))
        for key, title in _FILTER_LABELS.items():
            row = tk.Frame(sidebar, bg=theme.BG)
            row.pack(fill="x", padx=6, pady=2)
            button = tk.Button(
                row, text=title, command=self._filter_command(key),
                anchor="w", font=theme.BODY, bg=theme.RAISED, fg=theme.FG,
                activebackground=theme.HIGHLIGHT, activeforeground=theme.FG,
                relief="flat", padx=8, pady=6,
            )
            button.pack(side="left", fill="x", expand=True)
            count = tk.Label(
                row, text="0", font=theme.MONO_SMALL, fg=theme.MUTED,
                bg=theme.RAISED, padx=5,
            )
            count.pack(side="right", fill="y")
            self._filter_buttons[key] = button
            self._filter_counts[key] = count
        tk.Frame(sidebar, bg=theme.GRID, height=1).pack(
            fill="x", padx=theme.PAD, pady=theme.PAD
        )
        tk.Label(
            sidebar, text="Arrastra archivos de audio aquí o usa Importar Audio.",
            font=theme.MONO_SMALL, fg=theme.MUTED, bg=theme.BG,
            justify="left", wraplength=145,
        ).pack(fill="x", padx=theme.PAD)

    def _filter_command(self, filter_key: str) -> Callable[[], None]:
        def apply_filter() -> None:
            self._set_filter(filter_key)

        return apply_filter

    def _build_track_table(self, parent: tk.Misc) -> None:
        center = tk.Frame(parent, bg=theme.PANEL)
        self._table_frame = center
        center.pack(side="bottom", fill="both", expand=True, pady=(theme.PAD, 0))

        toolbar = tk.Frame(center, bg=theme.RAISED)
        toolbar.pack(fill="x", pady=(0, 4))
        tk.Label(
            toolbar, text="BUSCAR", font=theme.MONO_SMALL,
            fg=theme.MUTED, bg=theme.RAISED,
        ).pack(side="left", padx=(8, 6))
        self._search_var = tk.StringVar()
        search = ttk.Entry(toolbar, textvariable=self._search_var, style="Dark.TEntry")
        search.pack(side="left", fill="x", expand=True, padx=(0, 8), pady=6)
        search.bind("<KeyRelease>", lambda _event: self._render_tree())
        self._track_count = tk.Label(
            toolbar, text="0 pistas", font=theme.MONO_SMALL, fg=theme.MUTED,
            bg=theme.RAISED,
        )
        self._track_count.pack(side="right", padx=8)

        style = ttk.Style()
        style.configure(
            "Dark.Treeview", background=theme.BG, foreground=theme.FG,
            fieldbackground=theme.BG, borderwidth=0, rowheight=27,
            font=theme.MONO_SMALL,
        )
        style.configure(
            "Dark.Treeview.Heading", background=theme.RAISED, foreground=theme.MUTED,
            relief="flat", font=theme.LABEL,
        )
        style.configure(
            "Dark.TEntry", fieldbackground=theme.RAISED, foreground=theme.FG,
            insertcolor=theme.FG,
        )
        style.map(
            "Dark.Treeview",
            background=[("selected", theme.ACCENT)],
            foreground=[("selected", theme.FG)],
        )
        table_frame = tk.Frame(center, bg=theme.BG)
        table_frame.pack(fill="both", expand=True)
        self._tree = ttk.Treeview(
            table_frame, columns=_COLUMNS, show="headings", style="Dark.Treeview",
        )
        for column in _COLUMNS:
            self._tree.heading(column, text=column)
            self._tree.column(
                column, width=_COL_WIDTHS.get(column, 220),
                anchor="w" if column == "TRACK" else "center",
                stretch=column == "TRACK",
            )
        scrollbar = ttk.Scrollbar(table_frame, orient="vertical", command=self._tree.yview)
        self._tree.configure(yscrollcommand=scrollbar.set)
        self._tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        self._tree.bind("<<TreeviewSelect>>", self._on_tree_select)

    def _build_energy_panel(self, parent: tk.Misc) -> None:
        panel = tk.Frame(
            parent, bg=theme.BG, highlightthickness=1,
            highlightbackground=theme.GRID,
        )
        self._energy_panel = panel
        panel.pack(side="top", fill="x")
        energy_header = tk.Frame(panel, bg=theme.BG)
        energy_header.pack(fill="x", padx=theme.PAD, pady=(theme.PAD, 0))
        tk.Label(
            energy_header, text="CURVA DE ENERGÍA DEL SET", font=theme.LABEL,
            fg=theme.FG, bg=theme.BG, anchor="w",
        ).pack(side="left")
        self._energy_summary = tk.Label(
            energy_header, text="Del plan actual", font=theme.MONO_SMALL,
            fg=theme.ACCENT_LIGHT, bg=theme.BG, anchor="e",
        )
        self._energy_summary.pack(side="right", padx=theme.PAD)
        self._energy_canvas = tk.Canvas(
            panel, bg=theme.RAISED, highlightthickness=0, height=92,
        )
        self._energy_canvas.pack(fill="x", padx=theme.PAD, pady=(6, 4))
        self._energy_canvas.bind("<Configure>", lambda _event: self._draw_energy_curve())
        self._energy_tracks = tk.Frame(panel, bg=theme.BG)
        self._energy_tracks.pack(fill="x", padx=theme.PAD, pady=(0, theme.PAD))

    @staticmethod
    def _make_button(
        parent: tk.Misc, text: str, command: Callable[[], None],
        foreground: str, background: str,
    ) -> tk.Button:
        return tk.Button(
            parent, text=text, command=command, font=theme.LABEL,
            bg=background, fg=foreground, activebackground=theme.ACCENT,
            activeforeground=theme.FG, relief="flat", padx=12, pady=6,
        )

    def update_plan(self, plan: SetPlan) -> None:
        selected = self._tree.selection()
        selected_index = (
            int(self._tree.item(selected[0])["values"][0]) - 1 if selected else 0
        )
        self._plan = plan
        self._approve_button.configure(
            state=tk.NORMAL if plan.pending_indices else tk.DISABLED
        )
        approved = len(plan.slots) - len(plan.pending_indices)
        total = len(plan.slots)
        gate_ready = plan.all_approved and total >= 2
        self._gate_label.configure(
            text=f"GATE {approved}/{total}  ·  {'LISTO' if gate_ready else 'PENDIENTE'}",
            fg=theme.TERTIARY if gate_ready else theme.WARN,
        )
        self._update_filters()
        self._render_tree(selected_index)
        self._draw_energy_curve()
        self._render_energy_cards(plan)

    def _render_energy_cards(self, plan: SetPlan) -> None:
        for child in self._energy_tracks.winfo_children():
            child.destroy()
        if not plan.slots:
            tk.Label(
                self._energy_tracks, text="El plan no contiene pistas.",
                font=theme.MONO_SMALL, fg=theme.MUTED, bg=theme.BG,
            ).pack(anchor="w")
            self._energy_summary.configure(text="Del plan actual")
            return
        for slot in plan.slots[:8]:
            card = tk.Frame(
                self._energy_tracks, bg=theme.RAISED,
                highlightthickness=1, highlightbackground=theme.GRID,
            )
            card.pack(side="left", fill="x", expand=True, padx=(0, 4))
            tk.Label(
                card, text=f"{slot.index + 1:02d}  ·  {slot.track.energy:.2f}",
                font=theme.MONO_SMALL,
                fg=theme.TERTIARY if slot.approved else theme.WARN,
                bg=theme.RAISED,
            ).pack(anchor="w", padx=6, pady=(4, 0))
            tk.Label(
                card, text=slot.track.path.name, font=theme.BODY, fg=theme.FG,
                bg=theme.RAISED, anchor="w", wraplength=145,
            ).pack(fill="x", padx=6, pady=(0, 4))

    def _update_filters(self) -> None:
        slots = self._plan.slots if self._plan is not None else ()
        counts = {
            "all": len(slots),
            "pending": sum(not slot.approved for slot in slots),
            "approved": sum(slot.approved for slot in slots),
        }
        for key, count in counts.items():
            background = theme.ACCENT if key == self._filter else theme.RAISED
            self._filter_counts[key].configure(text=str(count))
            self._filter_buttons[key].configure(
                bg=background,
                fg=theme.FG,
            )
            self._filter_counts[key].configure(bg=background)

    def _set_filter(self, filter_key: str) -> None:
        self._filter = filter_key
        self._update_filters()
        self._render_tree()

    def _render_tree(self, preferred_index: int | None = None) -> None:
        if preferred_index is None:
            selected = self._tree.selection()
            preferred_index = (
                int(self._tree.item(selected[0])["values"][0]) - 1 if selected else 0
            )
        self._tree.delete(*self._tree.get_children())
        if self._plan is None:
            self._track_count.configure(text="0 pistas")
            return
        query = self._search_var.get().strip().casefold()
        visible: list[PlanSlot] = []
        for slot in self._plan.slots:
            if self._filter == "pending" and slot.approved:
                continue
            if self._filter == "approved" and not slot.approved:
                continue
            track = slot.track
            searchable = f"{track.path.name} {track.camelot} {track.bpm:.2f}".casefold()
            if query and query not in searchable:
                continue
            visible.append(slot)
            state = "OK" if slot.approved else "PENDING"
            self._tree.insert(
                "", "end",
                values=(
                    slot.index + 1, f"{track.bpm:.2f}", str(track.camelot),
                    f"{track.energy:.2f}", track.duration_beats, state, track.path.name,
                ),
                tags=(state,),
            )
        self._tree.tag_configure("OK", foreground=theme.TERTIARY)
        self._tree.tag_configure("PENDING", foreground=theme.MUTED)
        self._track_count.configure(text=f"{len(visible)} pistas")
        children = self._tree.get_children()
        if children:
            chosen = next(
                (
                    item for item in children
                    if int(self._tree.item(item)["values"][0]) - 1 == preferred_index
                ),
                children[0],
            )
            self._tree.selection_set(chosen)
            self._tree.focus(chosen)
            self._show_selected_pair()

    def _draw_energy_curve(self) -> None:
        canvas = self._energy_canvas
        canvas.delete("all")
        width = int(canvas.winfo_width())
        height = int(canvas.winfo_height())
        if width <= 1 or height <= 1:
            return
        pad_x = 12
        pad_y = 12
        for fraction in (0.0, 0.5, 1.0):
            y = pad_y + (1.0 - fraction) * (height - 2 * pad_y)
            canvas.create_line(pad_x, y, width - pad_x, y, fill=theme.GRID, dash=(2, 3))
        slots = self._plan.slots if self._plan is not None else ()
        if not slots:
            canvas.create_text(
                width // 2, height // 2, text="Sin datos", fill=theme.MUTED,
                font=theme.MONO_SMALL,
            )
            return
        points: list[float] = []
        for index, slot in enumerate(slots):
            x = (
                pad_x + index / max(len(slots) - 1, 1) * (width - 2 * pad_x)
                if len(slots) > 1 else width / 2
            )
            y = pad_y + (1.0 - slot.track.energy) * (height - 2 * pad_y)
            points.extend((x, y))
        if len(points) >= 4:
            canvas.create_line(*points, fill=theme.ACCENT_LIGHT, width=2, smooth=True)
        for index, slot in enumerate(slots):
            x = (
                pad_x + index / max(len(slots) - 1, 1) * (width - 2 * pad_x)
                if len(slots) > 1 else width / 2
            )
            y = pad_y + (1.0 - slot.track.energy) * (height - 2 * pad_y)
            color = theme.TERTIARY if slot.approved else theme.WARN
            canvas.create_oval(x - 3, y - 3, x + 3, y + 3, fill=color, outline="")
        self._energy_summary.configure(
            text=f"{len(slots)} pistas  ·  "
            f"ENERGÍA {slots[0].track.energy:.2f} → {slots[-1].track.energy:.2f}"
        )

    def _on_tree_select(self, _event: tk.Event) -> None:
        self._show_selected_pair()

    def _show_selected_pair(self) -> None:
        selection = self._tree.selection()
        if selection and self._plan:
            index = int(self._tree.item(selection[0])["values"][0]) - 1
            slot_a = self._plan.slots[index]
            slot_b = self._plan.slots[index + 1] if index + 1 < len(self._plan.slots) else None
            selected_pair = (slot_a, slot_b)
            if selected_pair != self._last_selected:
                self._last_selected = selected_pair
                self._on_select(slot_a, slot_b)
