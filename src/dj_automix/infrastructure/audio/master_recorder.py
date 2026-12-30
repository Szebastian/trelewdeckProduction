"""Grabacion del bus MASTER (WAV PCM16) con sidecar JSONL de telemetria.

Escribe de forma segura en archivos `.part` y los renombra atomicamente al
detener la captura. Compatible con rutas `pathlib.Path` en Windows y UTF-8.
"""
from __future__ import annotations

import json
import shutil
import threading
import wave
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any, Final

import numpy as np
import numpy.typing as npt

_PCM16_MAX: Final = 32_767.0
_DEFAULT_SR: Final = 48_000
_CHANNELS: Final = 2
_SAMPLE_WIDTH_BYTES: Final = 2
_MIN_MEASURED_BPM: Final = 60.0
_MAX_MEASURED_BPM: Final = 240.0
_ONSET_REFRACTORY_SEC: Final = 0.20
_ONSET_THRESHOLD_STD: Final = 1.5
_MEASURE_WINDOW_SECONDS: Final = 12.0

AudioBlock = npt.NDArray[np.float32]


@dataclass(frozen=True, slots=True)
class RecordingStatus:
    """Instantanea inmutable del estado de grabacion para la interfaz."""

    recording: bool
    output_path: str | None
    sidecar_path: str | None
    duration_seconds: float
    bytes_written: int
    frames_written: int


class MasterRecorder:
    """Captura el bus MASTER post-EQ/post-fader y su telemetria por bloque."""

    def __init__(
        self,
        sample_rate: int = _DEFAULT_SR,
        channels: int = _CHANNELS,
    ) -> None:
        self._sample_rate = sample_rate
        self._channels = channels
        self._lock = threading.Lock()
        self._wav: wave.Wave_write | None = None
        self._sidecar: IO[str] | None = None
        self._part_wav_path: Path | None = None
        self._final_wav_path: Path | None = None
        self._part_sidecar_path: Path | None = None
        self._final_sidecar_path: Path | None = None
        self._frames_written = 0
        self._bytes_written = 0
        self._recording = False
        self._last_output: Path | None = None
        self._last_sidecar: Path | None = None
        self._dsp_ratio_actual: float | None = None
        self._tail_mono: list[npt.NDArray[np.float32]] = []
        self._tail_samples = 0

    @property
    def is_recording(self) -> bool:
        with self._lock:
            return self._recording

    def status(self) -> RecordingStatus:
        with self._lock:
            output = self._final_wav_path if self._recording else self._last_output
            sidecar = (
                self._final_sidecar_path if self._recording else self._last_sidecar
            )
            duration = (
                self._frames_written / self._sample_rate
                if self._sample_rate > 0
                else 0.0
            )
            return RecordingStatus(
                recording=self._recording,
                output_path=str(output) if output is not None else None,
                sidecar_path=str(sidecar) if sidecar is not None else None,
                duration_seconds=round(duration, 2),
                bytes_written=self._bytes_written,
                frames_written=self._frames_written,
            )

    def start(
        self,
        output_dir: Path,
        *,
        stem: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> RecordingStatus:
        """Inicia una nueva captura WAV + JSONL usando escritura segura `.part`."""
        with self._lock:
            if self._recording:
                return self._status_unlocked()
            output_dir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
            base_name = stem if stem else f"trelew_mix_{stamp}"
            final_wav = output_dir / f"{base_name}.wav"
            final_sidecar = output_dir / f"{base_name}.jsonl"
            part_wav = output_dir / f"{base_name}.wav.part"
            part_sidecar = output_dir / f"{base_name}.jsonl.part"

            wav_file = wave.open(str(part_wav), "wb")  # noqa: SIM115
            wav_file.setnchannels(self._channels)
            wav_file.setsampwidth(_SAMPLE_WIDTH_BYTES)
            wav_file.setframerate(self._sample_rate)

            sidecar_file = part_sidecar.open("w", encoding="utf-8")

            self._wav = wav_file
            self._sidecar = sidecar_file
            self._part_wav_path = part_wav
            self._final_wav_path = final_wav
            self._part_sidecar_path = part_sidecar
            self._final_sidecar_path = final_sidecar
            self._frames_written = 0
            self._bytes_written = 0
            self._recording = True
            self._tail_mono.clear()
            self._tail_samples = 0
            raw_ratio = metadata.get("dsp_ratio_actual") if metadata else None
            self._dsp_ratio_actual = (
                float(raw_ratio) if isinstance(raw_ratio, (int, float)) else None
            )

            header_event: dict[str, Any] = {
                "event": "session_start",
                "timestamp": datetime.now(UTC).isoformat(),
                "sample_rate": self._sample_rate,
                "channels": self._channels,
                "frame": 0,
            }
            if metadata:
                header_event.update(metadata)
            self._write_event_unlocked(header_event)
            return self._status_unlocked()

    def write_block(self, samples: AudioBlock) -> None:
        """Escribe un bloque float32 estereo `[-1, 1]` como PCM 16-bit."""
        with self._lock:
            if not self._recording or self._wav is None:
                return
            if samples.size == 0:
                return
            clipped = np.clip(samples, -1.0, 1.0)
            pcm16 = (clipped * _PCM16_MAX).astype("<i2")
            raw = pcm16.tobytes()
            self._wav.writeframesraw(raw)
            frames = int(clipped.shape[0])
            self._frames_written += frames
            self._bytes_written += len(raw)
            mono = clipped.mean(axis=1).astype(np.float32, copy=False)
            self._tail_mono.append(mono)
            self._tail_samples += frames
            max_tail = int(self._sample_rate * _MEASURE_WINDOW_SECONDS)
            while self._tail_samples > max_tail and len(self._tail_mono) > 1:
                dropped = self._tail_mono.pop(0)
                self._tail_samples -= int(dropped.shape[0])

    def record_event(self, payload: dict[str, Any]) -> None:
        """Registra una entrada de telemetria sincronizada al indice de muestra."""
        with self._lock:
            if not self._recording or self._sidecar is None:
                return
            event = dict(payload)
            event.setdefault("frame", self._frames_written)
            event.setdefault(
                "time_sec",
                round(self._frames_written / self._sample_rate, 4)
                if self._sample_rate > 0
                else 0.0,
            )
            self._write_event_unlocked(event)

    def stop(self) -> RecordingStatus:
        """Cierra WAV/JSONL con flush y promueve atomicamente los `.part` a finales."""
        with self._lock:
            if not self._recording:
                return self._status_unlocked()
            wav_file, self._wav = self._wav, None
            sidecar_file, self._sidecar = self._sidecar, None
            part_wav, final_wav = self._part_wav_path, self._final_wav_path
            part_sidecar, final_sidecar = (
                self._part_sidecar_path,
                self._final_sidecar_path,
            )
            self._recording = False

            if sidecar_file is not None:
                measured_bpm = None
                if self._tail_mono:
                    joined = np.concatenate(self._tail_mono).astype(np.float64)
                    measured_bpm = measure_effective_kick_bpm(
                        joined, self._sample_rate
                    )
                stop_event = {
                    "event": "session_stop",
                    "timestamp": datetime.now(UTC).isoformat(),
                    "frame": self._frames_written,
                    "duration_seconds": round(
                        self._frames_written / self._sample_rate, 4
                    )
                    if self._sample_rate > 0
                    else 0.0,
                    "bytes_written": self._bytes_written,
                    "dsp_ratio_actual": self._dsp_ratio_actual,
                    "effective_kick_bpm_measured": measured_bpm,
                }
                sidecar_file.write(json.dumps(stop_event, ensure_ascii=False) + "\n")
                sidecar_file.flush()
                sidecar_file.close()

            if wav_file is not None:
                wav_file.close()

            if part_wav is not None and final_wav is not None and part_wav.exists():
                part_wav.replace(final_wav)
                self._last_output = final_wav
            if (
                part_sidecar is not None
                and final_sidecar is not None
                and part_sidecar.exists()
            ):
                part_sidecar.replace(final_sidecar)
                self._last_sidecar = final_sidecar

            self._part_wav_path = None
            self._part_sidecar_path = None
            return self._status_unlocked()

    def relocate_last(self, destination_wav: Path) -> RecordingStatus:
        """Mueve la ultima grabacion WAV y su sidecar JSONL a la ruta elegida."""
        with self._lock:
            if self._recording:
                raise RuntimeError("detiene la grabacion antes de mover los archivos")
            if self._last_output is None or not self._last_output.is_file():
                raise FileNotFoundError("no hay una grabacion reciente para guardar")
            target_wav = (
                destination_wav
                if destination_wav.suffix.casefold() == ".wav"
                else destination_wav.with_suffix(".wav")
            )
            target_wav.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(self._last_output), str(target_wav))
            self._last_output = target_wav
            if self._last_sidecar is not None and self._last_sidecar.is_file():
                target_sidecar = target_wav.with_suffix(".jsonl")
                shutil.move(str(self._last_sidecar), str(target_sidecar))
                self._last_sidecar = target_sidecar
            return self._status_unlocked()

    def _write_event_unlocked(self, event: dict[str, Any]) -> None:
        if self._sidecar is None:
            return
        self._sidecar.write(json.dumps(event, ensure_ascii=False) + "\n")
        self._sidecar.flush()

    def _status_unlocked(self) -> RecordingStatus:
        output = self._final_wav_path if self._recording else self._last_output
        sidecar = self._final_sidecar_path if self._recording else self._last_sidecar
        duration = (
            self._frames_written / self._sample_rate if self._sample_rate > 0 else 0.0
        )
        return RecordingStatus(
            recording=self._recording,
            output_path=str(output) if output is not None else None,
            sidecar_path=str(sidecar) if sidecar is not None else None,
            duration_seconds=round(duration, 2),
            bytes_written=self._bytes_written,
            frames_written=self._frames_written,
        )


def measure_effective_kick_bpm(
    mono: npt.NDArray[np.float64], sample_rate: int
) -> float | None:
    """Estima el BPM efectivo medido sobre el audio MASTER por intervalo inter-onset."""
    if sample_rate <= 0 or mono.size < sample_rate:
        return None
    hop = max(1, int(sample_rate * 0.01))
    count = mono.size // hop
    if count < 20:
        return None
    trimmed = mono[: count * hop].reshape(count, hop)
    rms = np.sqrt(np.mean(np.square(trimmed), axis=1))
    flux = np.maximum(np.diff(rms), 0.0)
    if flux.size < 4:
        return None
    std = float(flux.std())
    if std <= 1e-9:
        return None
    threshold = float(flux.mean() + _ONSET_THRESHOLD_STD * std)
    min_gap_hops = max(1, int(_ONSET_REFRACTORY_SEC / (hop / sample_rate)))
    peaks: list[int] = []
    for idx in range(1, flux.size - 1):
        val = float(flux[idx])
        if val <= threshold or val < float(flux[idx - 1]) or val <= float(flux[idx + 1]):
            continue
        if not peaks or idx - peaks[-1] >= min_gap_hops:
            peaks.append(idx)
    if len(peaks) < 3:
        return None
    hop_sec = hop / sample_rate
    gaps = [
        (b - a) * hop_sec
        for a, b in zip(peaks, peaks[1:], strict=False)
        if b > a
    ]
    if not gaps:
        return None
    median_gap = float(np.median(gaps))
    if median_gap <= 1e-6:
        return None
    bpm = 60.0 / median_gap
    if not _MIN_MEASURED_BPM <= bpm <= _MAX_MEASURED_BPM:
        return None
    return round(bpm, 2)
