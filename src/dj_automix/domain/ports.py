"""Puertos del dominio (Hexagonal): contratos que cumplen los adaptadores."""
from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Protocol

from .models import (
    LearningSignals,
    MidiEvent,
    MidiMapping,
    MidiMarker,
    MidiParam,
    MixerConfig,
    RenderResult,
    SetPlan,
    TrackAnalysis,
    TransitionFeedback,
)


class AudioAnalyzer(Protocol):
    """Analiza un archivo de audio y extrae metadata de cabina."""

    def analyze(self, path: Path) -> TrackAnalysis:
        """Analiza `path`; lanza DomainError si el archivo no es valido."""
        ...


class TrackRepository(Protocol):
    """Persistencia de analisis de pistas (Fase 1)."""

    def save_many(self, tracks: Sequence[TrackAnalysis]) -> None:
        """Inserta o actualiza analisis por ruta absoluta."""
        ...

    def all(self) -> tuple[TrackAnalysis, ...]:
        """Todas las pistas almacenadas, orden estable por ruta."""
        ...

    def delete(self, path: Path) -> None:
        """Elimina el análisis persistido de una pista, no su archivo de audio."""
        ...

    def clear(self) -> None:
        """Elimina todos los análisis persistidos, no los archivos de audio."""
        ...


class PlanRepository(Protocol):
    """Persistencia del plan del set (Fase 1 y Fase 2)."""

    def save(self, plan: SetPlan) -> None:
        """Guarda el plan vigente (unico)."""
        ...

    def load(self) -> SetPlan | None:
        """Devuelve el plan guardado o None si aun no existe."""
        ...

    def clear(self) -> None:
        """Elimina el plan guardado."""
        ...


class MetaRepository(Protocol):
    """Persistencia de metadatos clave-valor del set (p. ej. su nombre)."""

    def get(self, key: str) -> str | None:
        """Devuelve el valor guardado para `key` o None si no existe."""
        ...

    def set(self, key: str, value: str) -> None:
        """Guarda `value` bajo `key`; sobreescribe el valor anterior."""
        ...


class FeedbackStore(Protocol):
    """Almacen de feedback supervisado (label=1/0) para aprendizaje incremental."""

    def record(self, feedback: TransitionFeedback) -> None:
        """Agrega un ejemplo de feedback; nunca sobreescribe los existentes."""
        ...

    def all(self) -> tuple[TransitionFeedback, ...]:
        """Todos los feedbacks en orden cronologico estable."""
        ...


class SetRenderer(Protocol):
    """Fase 2: renderiza el set continuo con DSP determinista."""

    def render(self, plan: SetPlan, cfg: MixerConfig, output_path: Path) -> RenderResult:
        """Renderiza `plan` aplicando las curvas de cabina hacia `output_path`."""
        ...


class FeedbackLearner(Protocol):
    """Aprendizaje incremental: feedback supervisado -> ajustes de cabina."""

    def learn(self, feedbacks: Sequence[TransitionFeedback]) -> LearningSignals:
        """Convierte historial de labels (1/0) en ajustes de configuracion."""
        ...


class MidiController(Protocol):
    """Interfaz con hardware MIDI/USB."""

    def list_devices(self) -> tuple[str, ...]:
        """Nombres de los dispositivos MIDI de entrada disponibles."""
        ...

    def open_device(
        self,
        name: str,
        mapping: MidiMapping,
        callback: Callable[[MidiParam | None, MidiMarker | None, float], None],
    ) -> None:
        """Abre un dispositivo y comienza a escuchar eventos mapeados.

        El callback recibe (param, marker, normalized_value).
        """
        ...

    def close(self) -> None:
        """Cierra el dispositivo abierto."""
        ...


class MidiRecorder(Protocol):
    """Grabador de eventos MIDI alineados al reloj del set (Fase 1)."""

    def start(self, output_path: Path) -> None:
        """Inicia una nueva sesion de grabacion en `output_path` (JSONL)."""
        ...

    def record(self, event: MidiEvent) -> None:
        """Registra un evento normalizado."""
        ...

    def stop(self) -> None:
        """Finaliza la grabacion y cierra el archivo."""
        ...

    def load_session(self, path: Path) -> tuple[MidiEvent, ...]:
        """Carga una sesion grabada para inspeccion o sanity check."""
        ...
