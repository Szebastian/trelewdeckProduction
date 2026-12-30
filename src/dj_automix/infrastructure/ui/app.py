"""Aplicacion principal de la UI: orquestacion de bloques y casos de uso."""
from __future__ import annotations

import sqlite3
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Final

from ...application.approve_slot import ApproveSlot
from ...application.organize_tracks import OrganizeTracks
from ...domain.models import DomainError, MixerConfig, PlanSlot
from ...domain.policies import transition_windows
from ..audio.features import FfmpegAudioAnalyzer
from ..audio.formats import AUDIO_EXTENSIONS
from ..audio.preview import AudioPreviewError, AudioPreviewPlayer
from ..persistence.sqlite_plan import SqlitePlanRepository
from ..persistence.sqlite_store import SqliteTrackRepository
from . import dnd, theme
from .browser_view import BrowserView
from .deck_view import DeckView
from .mixer_view import MixerView
from .waveform_view import WaveformView

_PREVIEW_POLL_MS: Final = 50
_PAGE_MAX_WIDTH: Final = 1440


class DjAutomixApp:
    """Composition Root de la UI: ensambla puertos, adaptadores y vistas."""

    def __init__(self, cfg: MixerConfig) -> None:
        self._cfg = cfg
        self._root = dnd.create_root()
        self._root.title("dj_automix — Cabina de mezcla")
        self._root.geometry("1440x1024")
        self._root.minsize(1120, 760)
        self._root.configure(bg=theme.BG)
        
        # Ensamblaje de servicios
        plans = SqlitePlanRepository()
        self._organize_service = OrganizeTracks(
            FfmpegAudioAnalyzer(), SqliteTrackRepository(), plans, cfg
        )
        self._approve_service = ApproveSlot(plans)
        self._preview_player = AudioPreviewPlayer(cfg)
        self._preview_started_at: dict[str, tuple[PlanSlot, float]] = {}
        
        self._setup_layout()
        self._load_initial_state()
        self._root.after(_PREVIEW_POLL_MS, self._poll_previews)

    def _setup_layout(self) -> None:
        viewport = tk.Frame(self._root, bg=theme.BG)
        viewport.pack(fill="both", expand=True)
        self._scroll_canvas = tk.Canvas(
            viewport, bg=theme.BG, highlightthickness=0,
        )
        scrollbar = ttk.Scrollbar(
            viewport, orient="vertical", command=self._scroll_canvas.yview,
        )
        self._scroll_canvas.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self._scroll_canvas.pack(side="left", fill="both", expand=True)
        self._page = tk.Frame(self._scroll_canvas, bg=theme.BG)
        self._page_window = self._scroll_canvas.create_window(
            0, 0, anchor="nw", window=self._page,
        )
        self._page.bind(
            "<Configure>",
            lambda _event: self._scroll_canvas.configure(
                scrollregion=self._scroll_canvas.bbox("all")
            ),
        )
        self._scroll_canvas.bind("<Configure>", self._resize_page)
        self._scroll_canvas.bind_all(
            "<MouseWheel>",
            lambda event: self._scroll_canvas.yview_scroll(
                int(-event.delta / 120), "units"
            ),
        )

        self._build_header(self._page)

        self._waveforms = WaveformView(
            self._page,
            self._cfg,
            self._on_wave_play,
            self._on_wave_cue,
        )
        self._waveforms.frame.pack(
            fill="x", padx=theme.PAD * 2, pady=(0, theme.PAD)
        )

        deck_rack = tk.Frame(self._page, bg=theme.BG)
        deck_rack.pack(fill="x", padx=theme.PAD * 2, pady=(0, theme.PAD))
        self._deck_a = DeckView(
            deck_rack, "A", self._on_wave_play, self._on_wave_cue
        )
        self._deck_a.frame.pack(side="left", fill="both", expand=True, padx=(0, 5))

        self._mixer = MixerView(deck_rack, self._cfg)
        self._mixer.frame.pack(side="left", fill="both", expand=True, padx=5)
        self._mixer.set_change_handler(self._on_mixer_change)
        self._deck_b = DeckView(
            deck_rack, "B", self._on_wave_play, self._on_wave_cue
        )
        self._deck_b.frame.pack(side="left", fill="both", expand=True, padx=(5, 0))
        self._deck_views = {"A": self._deck_a, "B": self._deck_b}

        self._browser = BrowserView(
            self._page,
            self._on_track_selected,
            self._on_import_tracks,
            self._on_approve_all,
        )
        self._browser.frame.pack(
            fill="both", expand=True, padx=theme.PAD * 2, pady=(0, theme.PAD * 2)
        )

        for target in self._browser.drop_targets:
            dnd.enable_drop(target, self._on_drop)
        self._root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _resize_page(self, event: tk.Event) -> None:
        width = min(event.width, _PAGE_MAX_WIDTH)
        self._scroll_canvas.itemconfigure(self._page_window, width=width)
        self._scroll_canvas.coords(
            self._page_window, max(0, (event.width - width) // 2), 0
        )

    def _build_header(self, parent: tk.Misc) -> None:
        header = tk.Frame(
            parent, bg=theme.PANEL, highlightthickness=1,
            highlightbackground=theme.GRID,
        )
        header.pack(fill="x", padx=theme.PAD * 2, pady=theme.PAD * 2)
        brand = tk.Frame(header, bg=theme.PANEL)
        brand.pack(side="left", padx=theme.PAD, pady=6)
        tk.Label(
            brand, text="DJ", font=theme.MONO_BOLD, fg=theme.FG,
            bg=theme.ACCENT, padx=7, pady=4,
        ).pack(side="left", padx=(0, 8))
        title = tk.Frame(brand, bg=theme.PANEL)
        title.pack(side="left")
        tk.Label(
            title, text="Kinetix Deck", font=theme.TITLE, fg=theme.FG,
            bg=theme.PANEL,
        ).pack(anchor="w")
        tk.Label(
            title, text="CABINA DE MEZCLA", font=theme.MONO_SMALL,
            fg=theme.MUTED, bg=theme.PANEL,
        ).pack(anchor="w")

        flow = tk.Frame(header, bg=theme.RAISED)
        flow.pack(side="left", padx=theme.PAD, pady=8)
        tk.Label(
            flow, text="ANALIZAR  >  APROBAR  >  PREESCUCHAR",
            font=theme.MONO_SMALL, fg=theme.ACCENT_LIGHT,
            bg=theme.RAISED, padx=12, pady=6,
        ).pack(side="left")

        status = tk.Frame(header, bg=theme.RAISED)
        status.pack(side="right", padx=theme.PAD, pady=8)
        tk.Label(
            status, text="SALIDA DE AUDIO", font=theme.LABEL,
            fg=theme.TERTIARY, bg=theme.RAISED, padx=10, pady=6,
        ).pack(side="left")
        tk.Label(
            status, text="DRAG & DROP" if dnd.dnd_available() else "IMPORTAR AUDIO",
            font=theme.MONO_SMALL, fg=theme.MUTED, bg=theme.RAISED,
            padx=10, pady=6,
        ).pack(side="left")

    def _load_initial_state(self) -> None:
        try:
            plan = SqlitePlanRepository().load()
            if plan:
                self._browser.update_plan(plan)
        except Exception:
            pass
        self._mixer.show_preview(transition_windows(self._cfg))

    def _on_drop(self, paths: tuple[Path, ...]) -> None:
        try:
            plan = self._organize_service.append(paths)
            self._browser.update_plan(plan)
        except Exception as e:
            messagebox.showerror("Error de Organizacion", str(e))

    def _on_import_tracks(self) -> None:
        selected = filedialog.askopenfilenames(
            parent=self._root,
            title="Seleccionar archivos de audio",
            filetypes=(
                ("Archivos de audio", " ".join(f"*{ext}" for ext in sorted(AUDIO_EXTENSIONS))),
                ("Todos los archivos", "*.*"),
            ),
        )
        if selected:
            self._on_drop(tuple(Path(path) for path in selected))

    def _on_approve_all(self) -> None:
        try:
            plan = self._approve_service.approve_all()
            self._browser.update_plan(plan)
        except (DomainError, OSError, sqlite3.Error) as exc:
            messagebox.showerror("Error de aprobación", str(exc))

    def _on_track_selected(self, slot_a: PlanSlot, slot_b: PlanSlot | None) -> None:
        self._preview_player.stop_all()
        self._preview_started_at.clear()
        self._waveforms.set_playing("A", False)
        self._waveforms.set_playing("B", False)
        self._waveforms.set_playhead("A", None)
        self._waveforms.set_playhead("B", None)
        self._waveforms.show(slot_a, slot_b)
        self._deck_a.show(slot_a)
        self._deck_b.show(slot_b)

    def _on_wave_play(self, channel: str, slot: PlanSlot) -> None:
        if self._preview_player.is_playing(channel):
            self._preview_player.stop(channel)
            self._preview_started_at.pop(channel, None)
            self._waveforms.set_playing(channel, False)
            self._deck_views[channel].set_playing(False)
            return
        start_seconds = slot.entry_beat * 60.0 / slot.track.bpm
        try:
            self._preview_player.play(channel, slot.track.path, start_seconds)
        except AudioPreviewError as exc:
            messagebox.showerror("Error de reproducción", str(exc))
            return
        self._preview_started_at[channel] = (slot, time.monotonic())
        self._waveforms.set_playhead(channel, float(slot.entry_beat))
        self._waveforms.set_playing(channel, True)
        self._deck_views[channel].set_playing(True)
        self._deck_views[channel].set_playhead(float(slot.entry_beat))

    def _on_mixer_change(self) -> None:
        values = self._mixer.u()
        self._preview_player.set_mix("A", values[0], values[1], values[2], values[3])
        self._preview_player.set_mix("B", values[4], values[5], values[6], values[7])

    def _on_wave_cue(self, channel: str, slot: PlanSlot) -> None:
        self._preview_player.stop(channel)
        self._preview_started_at.pop(channel, None)
        self._waveforms.set_playing(channel, False)
        self._waveforms.set_playhead(channel, float(slot.entry_beat))
        self._deck_views[channel].set_playing(False)
        self._deck_views[channel].set_playhead(float(slot.entry_beat))

    def _poll_previews(self) -> None:
        for channel in ("A", "B"):
            error = self._preview_player.poll(channel)
            playing = self._preview_player.is_playing(channel)
            playback = self._preview_started_at.get(channel)
            if playing and playback is not None:
                slot, started_at = playback
                elapsed = max(0.0, time.monotonic() - started_at)
                position = slot.entry_beat + elapsed * slot.track.bpm / 60.0
                self._waveforms.set_playhead(channel, position)
                self._deck_views[channel].set_playhead(position)
            elif not playing:
                self._preview_started_at.pop(channel, None)
            self._waveforms.set_playing(channel, playing)
            self._deck_views[channel].set_playing(playing)
            if error is not None:
                messagebox.showerror("Error de reproducción", error)
        self._mixer.set_master_levels(*self._preview_player.master_levels)
        self._root.after(_PREVIEW_POLL_MS, self._poll_previews)

    def _on_close(self) -> None:
        try:
            self._preview_player.close()
        finally:
            self._root.destroy()

    def run(self) -> None:
        try:
            self._root.mainloop()
        finally:
            self._preview_player.close()


def run_ui(cfg: MixerConfig) -> None:
    from .web_app import run_ui as run_web_ui

    run_web_ui(cfg)
