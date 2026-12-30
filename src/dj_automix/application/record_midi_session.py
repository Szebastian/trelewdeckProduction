from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypedDict

from dj_automix.domain.models import (
    MidiEvent,
    MidiMapping,
    MidiMarker,
    MidiParam,
    MixerConfig,
)
from dj_automix.domain.ports import MidiController, MidiRecorder


class DeckState(TypedDict):
    """Estado instantáneo del motor de audio para alinear eventos MIDI."""

    bar: int
    beat: int
    sample_a: int
    sample_b: int
    track_pair_hash: str


class RecordMidiSession:
    """Caso de uso: Captura movimientos MIDI y los alinea al reloj del set."""

    def __init__(
        self,
        controller: MidiController,
        recorder: MidiRecorder,
        cfg: MixerConfig,
    ) -> None:
        self._controller = controller
        self._recorder = recorder
        self._cfg = cfg
        self._active = False
        self._get_state_fn: Callable[[], DeckState] | None = None

    def start(
        self,
        device_name: str,
        output_path: Path,
        mapping: MidiMapping,
        get_state_fn: Callable[[], DeckState],
    ) -> None:
        """Inicia la escucha de hardware y el volcado a JSONL."""
        self.stop()
        self._get_state_fn = get_state_fn
        self._recorder.start(output_path)
        self._controller.open_device(device_name, mapping, self._on_midi_event)
        self._active = True

    def _on_midi_event(
        self, param: MidiParam | None, marker: MidiMarker | None, value: float
    ) -> None:
        if not self._active or self._get_state_fn is None:
            return

        try:
            state = self._get_state_fn()
        except Exception:
            # Si falla el deck (ej. cerrado), no grabamos este evento
            return

        # Inferir deck A/B del parámetro si es posible
        deck = "A"
        if param is not None and "_b" in param.value:
            deck = "B"

        # Calcular dB si es una banda de EQ o fader
        value_db: float | None = None
        if param is not None and param != MidiParam.FADER_A and param != MidiParam.FADER_B:
            # Es un EQ
            value_db = round(self._cfg.band_gain_db(value), 2)
        elif param in (MidiParam.FADER_A, MidiParam.FADER_B):
            # Podríamos aplicar fader law aquí si quisiéramos dB de fader,
            # pero MixerConfig.band_gain_db usa kill_depth_db.
            # Lo dejamos en None o usamos la misma ley si aplica.
            pass

        event = MidiEvent(
            timestamp_ms=int(time.time() * 1000),
            bar=state["bar"],
            beat=state["beat"],
            sample_a=state["sample_a"],
            sample_b=state["sample_b"],
            deck=deck,
            param=param,
            value_norm=round(value, 4),
            value_db=value_db,
            marker=marker,
            track_pair_hash=state["track_pair_hash"],
        )
        self._recorder.record(event)

    def stop(self) -> None:
        """Detiene la captura y cierra el archivo."""
        self._active = False
        self._controller.close()
        self._recorder.stop()
        self._get_state_fn = None
