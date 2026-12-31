from __future__ import annotations

import contextlib
import logging
import threading
from collections.abc import Callable
from typing import Literal

import mido  # type: ignore[import-untyped]

from dj_automix.domain.models import MidiMapping, MidiMarker, MidiParam
from dj_automix.domain.ports import MidiController

LOGGER = logging.getLogger(__name__)

MidiConnectionStatus = Literal["disconnected", "connected", "busy", "error"]
LearnCallback = Callable[[int, int, str, float], None]
RawMonitorCallback = Callable[[int, int, str, float], None]

_BUSY_KEYWORDS = (
    "busy",
    "in use",
    "already",
    "ocupado",
    "errno",
    "could not open",
    "winmm",
)


def _classify_open_error(exc: Exception) -> MidiConnectionStatus:
    text = str(exc).lower()
    if any(token in text for token in _BUSY_KEYWORDS):
        return "busy"
    return "error"


class MidoMidiController(MidiController):
    """Adaptador MIDI no bloqueante que utiliza mido (WinMM en Windows)."""

    def __init__(self) -> None:
        self._input: mido.ports.BaseInput | None = None
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._state_lock = threading.Lock()
        self._mapping = MidiMapping(())
        self._callback: Callable[[MidiParam | None, MidiMarker | None, float], None] | None = None
        self._learn_callback: LearnCallback | None = None
        self._monitor_callback: RawMonitorCallback | None = None
        self._status: MidiConnectionStatus = "disconnected"
        self._device_name = ""
        self._last_error = ""

    @property
    def status(self) -> MidiConnectionStatus:
        with self._state_lock:
            return self._status

    @property
    def device_name(self) -> str:
        with self._state_lock:
            return self._device_name

    def set_device_name(self, name: str | None) -> None:
        """Recuerda el dispositivo elegido sin abrirlo (payload de estado de la UI)."""
        with self._state_lock:
            self._device_name = name or ""

    @property
    def last_error(self) -> str:
        with self._state_lock:
            return self._last_error

    def list_devices(self) -> tuple[str, ...]:
        try:
            return tuple(mido.get_input_names())
        except Exception as exc:
            LOGGER.warning("No se pudieron listar puertos MIDI: %s", exc)
            with self._state_lock:
                self._last_error = str(exc)
            return ()

    def set_mapping(self, mapping: MidiMapping) -> None:
        """Actualiza el mapeo activo en caliente sin reabrir el puerto."""
        with self._state_lock:
            self._mapping = mapping

    def set_monitor_callback(self, callback: RawMonitorCallback | None) -> None:
        """Registra un observador liviano para barras de valor en vivo."""
        with self._state_lock:
            self._monitor_callback = callback

    def start_learn(self, callback: LearnCallback) -> None:
        """Espera el próximo CC o Note entrante y lo entrega al callback una sola vez."""
        with self._state_lock:
            self._learn_callback = callback

    def cancel_learn(self) -> None:
        with self._state_lock:
            self._learn_callback = None

    def open_device(
        self,
        name: str,
        mapping: MidiMapping,
        callback: Callable[[MidiParam | None, MidiMarker | None, float], None],
    ) -> None:
        self.close()
        clean_name = name.strip()
        if not clean_name:
            with self._state_lock:
                self._status = "disconnected"
                self._device_name = ""
                self._last_error = "No hay puerto MIDI seleccionado"
            return
        try:
            port = mido.open_input(clean_name)
        except Exception as exc:
            status = _classify_open_error(exc)
            LOGGER.warning("No se pudo abrir puerto MIDI '%s' (%s): %s", clean_name, status, exc)
            with self._state_lock:
                self._input = None
                self._status = status
                self._device_name = clean_name
                self._last_error = str(exc)
            return

        with self._state_lock:
            self._input = port
            self._mapping = mapping
            self._callback = callback
            self._status = "connected"
            self._device_name = clean_name
            self._last_error = ""
            self._stop_event.clear()

        thread = threading.Thread(
            target=self._listen,
            args=(port,),
            daemon=True,
            name=f"MidiListener-{clean_name}",
        )
        with self._state_lock:
            self._thread = thread
        thread.start()

    def _listen(self, port: mido.ports.BaseInput) -> None:
        try:
            for msg in port:
                if self._stop_event.is_set():
                    break
                self._handle_message(msg)
        except Exception as exc:
            LOGGER.warning("Puerto MIDI desconectado o con error: %s", exc)
            with self._state_lock:
                if not self._stop_event.is_set():
                    self._status = _classify_open_error(exc)
                    self._last_error = str(exc)
        finally:
            with self._state_lock:
                if self._input is port:
                    self._input = None
                    if self._stop_event.is_set():
                        self._status = "disconnected"

    def _handle_message(self, msg: mido.Message) -> None:
        msg_type: str | None = None
        channel = 0
        control = 0
        raw_norm = 0.0
        is_learnable = False

        if msg.type == "control_change":
            msg_type = "cc"
            channel = int(msg.channel)
            control = int(msg.control)
            raw_norm = float(msg.value) / 127.0
            is_learnable = True
        elif msg.type in ("note_on", "note_off"):
            msg_type = "note"
            channel = int(msg.channel)
            control = int(msg.note)
            raw_norm = 1.0 if (msg.type == "note_on" and int(msg.velocity) > 0) else 0.0
            is_learnable = msg.type == "note_on" and int(msg.velocity) > 0
        else:
            return

        with self._state_lock:
            learn_cb = self._learn_callback if is_learnable else None
            if learn_cb is not None:
                self._learn_callback = None
            monitor_cb = self._monitor_callback
            mapping = self._mapping
            event_cb = self._callback

        if monitor_cb is not None:
            monitor_cb(channel, control, msg_type, raw_norm)

        if learn_cb is not None:
            learn_cb(channel, control, msg_type, raw_norm)
            return

        if event_cb is None:
            return

        entry = mapping.find_entry(channel, control, msg_type=msg_type)
        if entry is None:
            entry = mapping.find_entry(channel, control, msg_type=None)
        if entry is None:
            return

        conditioned = entry.apply_conditioning(raw_norm)
        if entry.param is not None:
            event_cb(entry.param, None, conditioned)
        elif entry.marker is not None:
            event_cb(None, entry.marker, raw_norm)

    def close(self) -> None:
        self._stop_event.set()
        with self._state_lock:
            port = self._input
            thread = self._thread
            self._input = None
            self._thread = None
            self._learn_callback = None
            if self._status == "connected":
                self._status = "disconnected"
        if port is not None:
            with contextlib.suppress(Exception):
                port.close()
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=0.3)
