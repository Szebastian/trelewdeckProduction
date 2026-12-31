"""Reproduccion simultanea A/B con EQ de tres bandas en tiempo real."""
from __future__ import annotations

import queue
import shutil
import subprocess
import sys
import threading
from contextlib import suppress
from dataclasses import dataclass, field
from math import cos, pi, sin, sqrt
from pathlib import Path
from typing import Final, Protocol, cast

import numpy as np
import numpy.typing as npt

from ...domain.models import MixerConfig
from .master_recorder import MasterRecorder, RecordingStatus
from .windows_job import KillOnCloseJob

_FFMPEG_BINARY: Final = "ffmpeg"
_SAMPLE_RATE: Final = 48_000
_AUDIO_CHANNELS: Final = 2
_BLOCK_FRAMES: Final = 1024
_QUEUE_BLOCKS: Final = 16
_MIN_PREBUFFER_BLOCKS: Final = 6
_EQ_NEUTRAL_EPS: Final = 1e-5
_SAMPLE_BYTES: Final = 4
_SHELF_Q: Final = 0.7071067811865476
_MID_Q: Final = 1.5
_NO_WINDOW: Final = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_INITIAL_MIX: Final = (1.0, 1.0, 1.0, 1.0)
_SILENT_MIX: Final = (0.0, 1.0, 1.0, 1.0)
_MIN_OUTPUT_RATIO: Final = 0.95
_MAX_OUTPUT_RATIO: Final = 1.05

AudioBlock = npt.NDArray[np.float32]
MixValues = tuple[float, float, float, float]
BiquadCoefficients = tuple[float, float, float, float, float]


@dataclass(frozen=True, slots=True)
class _EndOfStream:
    pass


QueueItem = AudioBlock | _EndOfStream
_END_OF_STREAM: Final = _EndOfStream()


@dataclass(slots=True)
class _BiquadState:
    first: list[float] = field(default_factory=lambda: [0.0] * _AUDIO_CHANNELS)
    second: list[float] = field(default_factory=lambda: [0.0] * _AUDIO_CHANNELS)


def _new_filter_states() -> list[_BiquadState]:
    return [_BiquadState(), _BiquadState(), _BiquadState()]


class AudioPreviewError(RuntimeError):
    """Error al iniciar o mantener una preescucha de audio."""


class _OutputStream(Protocol):
    def start(self) -> None: ...

    def stop(self) -> None: ...

    def close(self) -> None: ...


@dataclass(slots=True)
class _Playback:
    process: subprocess.Popen[bytes]
    job: KillOnCloseJob
    path: Path
    blocks: queue.Queue[QueueItem] = field(
        default_factory=lambda: queue.Queue(maxsize=_QUEUE_BLOCKS)
    )
    stop_requested: threading.Event = field(default_factory=threading.Event)
    reader: threading.Thread | None = None
    mix: MixValues = _INITIAL_MIX
    pending: AudioBlock | None = None
    pending_offset: int = 0
    finished: bool = False
    return_code: int | None = None
    decode_error: str | None = None
    eq_states: list[_BiquadState] = field(default_factory=_new_filter_states)
    current_fader_gain: float = 1.0
    start_seconds: float = 0.0
    frames_played: int = 0
    tempo_ratio: float = 1.0
    output_ratio: float = 1.0
    source_position: float = 0.0
    pending_start_index: int = 0
    ready: threading.Event = field(default_factory=threading.Event)
    buffered_blocks: int = 0
    cached_eq_key: tuple[float, float, float] | None = None
    cached_eq_coeffs: tuple[BiquadCoefficients, BiquadCoefficients, BiquadCoefficients] | None = (
        None
    )


class AudioPreviewPlayer:
    """Decodifica FFmpeg y mezcla ambos canales con controles EQ en vivo."""

    def __init__(
        self, cfg: MixerConfig | None = None, binary: str | None = None
    ) -> None:
        self._cfg = cfg or MixerConfig()
        self._binary = binary
        self._playbacks: dict[str, _Playback] = {}
        self._mix: dict[str, MixValues] = {"A": _INITIAL_MIX, "B": _SILENT_MIX}
        self._stream: _OutputStream | None = None
        self._lock = threading.Lock()
        self._closed = False
        self._master_levels = (0.0, 0.0)
        self._output_latency_ms = (_BLOCK_FRAMES / _SAMPLE_RATE) * 1000.0
        self._recorder = MasterRecorder(_SAMPLE_RATE, _AUDIO_CHANNELS)

    @property
    def recorder(self) -> MasterRecorder:
        """Grabador del bus MASTER post-EQ/post-fader."""
        return self._recorder

    def recording_status(self) -> RecordingStatus:
        """Estado actual de la grabacion del bus MASTER."""
        return self._recorder.status()

    @property
    def master_levels(self) -> tuple[float, float]:
        """Picos recientes del bus master izquierdo/derecho, normalizados [0, 1]."""
        return self._master_levels

    @property
    def sample_rate(self) -> int:
        """Frecuencia de muestreo de salida del motor."""
        return _SAMPLE_RATE

    @property
    def output_latency_ms(self) -> float:
        """Latencia estimada del buffer de salida en milisegundos."""
        return self._output_latency_ms

    def position_samples(self, channel: str) -> int | None:
        """Indice exacto de muestra en la pista fuente (compensado por latencia)."""
        with self._lock:
            playback = self._playbacks.get(channel)
            if playback is None:
                return None
            latency_frames = int(round((self._output_latency_ms / 1000.0) * _SAMPLE_RATE))
            start_sample = int(round(playback.start_seconds * _SAMPLE_RATE))
            source_position = max(
                0.0,
                playback.source_position - (latency_frames * playback.output_ratio),
            )
            return start_sample + int(round(source_position * playback.tempo_ratio))

    def position_seconds(self, channel: str) -> float | None:
        """Posicion real de audio (seg) segun muestras efectivamente enviadas a salida."""
        sample = self.position_samples(channel)
        if sample is None:
            return None
        return sample / _SAMPLE_RATE

    def dsp_ratio_actual(self, channel: str) -> float | None:
        """Ratio de time-stretch real aplicado actualmente al sink DSP del canal."""
        with self._lock:
            playback = self._playbacks.get(channel)
            if playback is None:
                return None
            return playback.tempo_ratio

    def set_mix(
        self, channel: str, fader: float, low: float, mid: float, high: float
    ) -> None:
        values = (fader, low, mid, high)
        if any(not 0.0 <= value <= 1.0 for value in values):
            raise AudioPreviewError("los controles del mixer deben estar entre 0 y 1")
        mix: MixValues = (float(fader), float(low), float(mid), float(high))
        with self._lock:
            self._mix[channel] = mix
            playback = self._playbacks.get(channel)
            if playback is not None:
                playback.mix = mix

    def set_output_ratio(self, channel: str, ratio: float) -> None:
        """Ajusta fino el ritmo de salida para corregir fase sin reiniciar."""
        if not _MIN_OUTPUT_RATIO <= ratio <= _MAX_OUTPUT_RATIO:
            raise AudioPreviewError(
                f"output_ratio fuera de rango [{_MIN_OUTPUT_RATIO}, {_MAX_OUTPUT_RATIO}]"
            )
        with self._lock:
            playback = self._playbacks.get(channel)
            if playback is not None:
                playback.output_ratio = float(ratio)

    def play(
        self,
        channel: str,
        path: Path,
        start_seconds: float,
        tempo_ratio: float = 1.0,
    ) -> None:
        if self._closed:
            raise AudioPreviewError("el reproductor de preescucha ya fue cerrado")
        if not path.is_file():
            raise AudioPreviewError(f"el archivo de audio no existe: {path}")
        if start_seconds < 0.0:
            raise AudioPreviewError(f"posicion de inicio negativa: {start_seconds}")
        if not 0.5 <= tempo_ratio <= 2.0:
            raise AudioPreviewError(f"tempo_ratio fuera de rango [0.5, 2.0]: {tempo_ratio}")
        binary = self._binary or shutil.which(_FFMPEG_BINARY)
        if binary is None:
            raise AudioPreviewError("FFmpeg no esta disponible en el PATH.")

        self.stop(channel)
        self._ensure_stream()
        command = [
            binary,
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            f"{start_seconds:.6f}",
            "-i",
            str(path),
            "-vn",
        ]
        if abs(tempo_ratio - 1.0) > 1e-6:
            command.extend(["-af", f"atempo={tempo_ratio:.8f}"])
        command.extend(
            [
                "-ac",
                str(_AUDIO_CHANNELS),
                "-ar",
                str(_SAMPLE_RATE),
                "-f",
                "f32le",
                "-acodec",
                "pcm_f32le",
                "pipe:1",
            ]
        )
        try:
            process = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                creationflags=_NO_WINDOW,
            )
        except OSError as exc:
            raise AudioPreviewError(f"no se pudo iniciar FFmpeg para {path.name}: {exc}") from exc

        job: KillOnCloseJob | None = None
        try:
            job = KillOnCloseJob()
            job.assign(process.pid)
        except OSError as exc:
            with suppress(ProcessLookupError):
                process.terminate()
            if job is not None:
                job.close()
            raise AudioPreviewError(
                f"no se pudo garantizar el cierre automatico de FFmpeg: {exc}"
            ) from exc

        playback = _Playback(
            process=process,
            job=job,
            path=path,
            start_seconds=float(start_seconds),
            frames_played=0,
            tempo_ratio=float(tempo_ratio),
            output_ratio=1.0,
            source_position=0.0,
        )
        with self._lock:
            playback.mix = self._mix.get(channel, _INITIAL_MIX)
            self._playbacks[channel] = playback
        playback.reader = threading.Thread(
            target=self._read_audio,
            args=(playback,),
            name=f"dj-automix-{channel}-decoder",
            daemon=True,
        )
        playback.reader.start()
        playback.ready.wait(timeout=1.0)

    def stop(self, channel: str) -> None:
        with self._lock:
            playback = self._playbacks.pop(channel, None)
        if playback is None:
            return
        playback.stop_requested.set()
        try:
            if playback.process.poll() is None:
                with suppress(ProcessLookupError):
                    playback.process.terminate()
        finally:
            playback.job.close()

    def stop_all(self) -> None:
        with self._lock:
            channels = tuple(self._playbacks)
            self._master_levels = (0.0, 0.0)
        for channel in channels:
            self.stop(channel)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._recorder.is_recording:
            self._recorder.stop()
        self.stop_all()
        stream, self._stream = self._stream, None
        if stream is not None:
            stream.stop()
            stream.close()

    def is_playing(self, channel: str) -> bool:
        with self._lock:
            playback = self._playbacks.get(channel)
            return playback is not None and not playback.finished

    def poll(self, channel: str) -> str | None:
        with self._lock:
            playback = self._playbacks.get(channel)
            if playback is None or not playback.finished:
                return None
            self._playbacks.pop(channel)

        playback.job.close()
        if playback.decode_error is not None:
            return f"no se pudo reproducir {playback.path.name}: {playback.decode_error}"
        if playback.return_code not in (0, None):
            return (
                f"no se pudo reproducir {playback.path.name}: "
                f"FFmpeg termino con codigo {playback.return_code}"
            )
        return None

    def _ensure_stream(self) -> None:
        if self._stream is not None:
            return
        try:
            import sounddevice as sd  # type: ignore[import-untyped]
        except ImportError as exc:
            raise AudioPreviewError(
                f"Falta sounddevice para {sys.executable}. "
                "Inicia con el acceso directo dj_automix del Escritorio."
            ) from exc

        stream: _OutputStream | None = None
        try:
            stream = sd.OutputStream(
                samplerate=_SAMPLE_RATE,
                channels=_AUDIO_CHANNELS,
                dtype="float32",
                blocksize=_BLOCK_FRAMES,
                callback=self._audio_callback,
            )
            stream.start()
            latency = getattr(stream, "latency", None)
            if isinstance(latency, (int, float)) and latency > 0.0:
                self._output_latency_ms = float(latency) * 1000.0
        except sd.PortAudioError as exc:
            if stream is not None:
                stream.close()
            raise AudioPreviewError(f"no se pudo abrir la salida de audio: {exc}") from exc
        self._stream = stream

    def _read_audio(self, playback: _Playback) -> None:
        stdout = playback.process.stdout
        if stdout is None:
            playback.decode_error = "FFmpeg no abrio el flujo de audio"
            playback.return_code = playback.process.wait()
            self._enqueue_eof(playback)
            return
        block_bytes = _BLOCK_FRAMES * _AUDIO_CHANNELS * _SAMPLE_BYTES
        try:
            while not playback.stop_requested.is_set():
                raw = stdout.read(block_bytes)
                if not raw:
                    break
                samples = np.frombuffer(raw, dtype="<f4")
                if samples.size % _AUDIO_CHANNELS:
                    playback.decode_error = "FFmpeg genero una trama de audio incompleta"
                    with suppress(ProcessLookupError):
                        playback.process.terminate()
                    break
                block = samples.reshape(-1, _AUDIO_CHANNELS).copy()
                if not self._enqueue_block(playback, block):
                    return
        except OSError as exc:
            if not playback.stop_requested.is_set():
                playback.decode_error = str(exc)
        playback.return_code = playback.process.wait()
        self._enqueue_eof(playback)

    def _enqueue_block(self, playback: _Playback, block: AudioBlock) -> bool:
        while not playback.stop_requested.is_set():
            try:
                playback.blocks.put(block, timeout=0.1)
                playback.buffered_blocks += 1
                if playback.buffered_blocks >= _MIN_PREBUFFER_BLOCKS:
                    playback.ready.set()
                return True
            except queue.Full:
                continue
        return False

    def _enqueue_eof(self, playback: _Playback) -> None:
        while not playback.stop_requested.is_set():
            try:
                playback.blocks.put(_END_OF_STREAM, timeout=0.1)
                playback.ready.set()
                return
            except queue.Full:
                continue

    def _audio_callback(
        self,
        output: AudioBlock,
        frames: int,
        _time_info: object,
        _status: object,
    ) -> None:
        output.fill(0.0)
        with self._lock:
            playbacks = tuple(self._playbacks.values())
        dual_active = sum(playback.mix[0] > 0.0 for playback in playbacks) > 1
        for playback in playbacks:
            if (
                playback.stop_requested.is_set()
                or playback.finished
                or not playback.ready.is_set()
            ):
                continue
            samples = self._next_frames(playback, frames)
            output += self._process_block(playback, samples, dual_active)
        np.clip(output, -1.0, 1.0, out=output)
        if frames:
            # Tap de niveles post-clip y grabacion MASTER
            l_max = float(np.max(np.abs(output[:, 0])))
            r_max = float(np.max(np.abs(output[:, 1])))
            self._master_levels = (l_max, r_max)
            if self._recorder.is_recording:
                self._recorder.write_block(output)

    def _next_frames(self, playback: _Playback, frames: int) -> AudioBlock:
        output = np.zeros((frames, _AUDIO_CHANNELS), dtype=np.float32)
        if frames <= 0:
            return output

        # Fast-path vectorizado cuando no hay micro-ajuste de tempo/fase.
        if abs(playback.output_ratio - 1.0) <= 1e-6:
            filled = 0
            pos_int = int(playback.source_position)
            while filled < frames:
                if playback.pending is None and not self._pull_next_block(playback):
                    break
                block = playback.pending
                if block is None:
                    break
                offset = pos_int - playback.pending_start_index
                if offset < 0:
                    break
                block_len = len(block)
                if offset >= block_len:
                    playback.pending = None
                    playback.pending_start_index += block_len
                    continue
                take = min(frames - filled, block_len - offset)
                output[filled : filled + take] = block[offset : offset + take]
                filled += take
                pos_int += take
                if offset + take >= block_len:
                    playback.pending = None
                    playback.pending_start_index += block_len
            playback.source_position += float(filled)
            if filled:
                playback.frames_played += filled
            return output

        # Camino con resampling fino (output_ratio != 1.0) optimizado con arrays locales.
        filled = 0
        ratio = playback.output_ratio
        source_index = playback.source_position
        while filled < frames:
            floor_index = int(source_index)
            fraction = np.float32(source_index - floor_index)
            current = self._source_frame(playback, floor_index)
            if current is None:
                break
            following = self._source_frame(playback, floor_index + 1)
            if following is None:
                output[filled] = current
            else:
                output[filled] = current + (following - current) * fraction
            source_index += ratio
            filled += 1
        playback.source_position = source_index
        if filled:
            playback.frames_played += filled
        return output

    def _pull_next_block(self, playback: _Playback) -> bool:
        try:
            queued = playback.blocks.get_nowait()
        except queue.Empty:
            return False
        if isinstance(queued, _EndOfStream):
            playback.finished = True
            return False
        playback.pending = queued
        return True

    def _source_frame(
        self, playback: _Playback, source_index: int
    ) -> AudioBlock | None:
        while playback.pending is None:
            try:
                queued = playback.blocks.get_nowait()
            except queue.Empty:
                return None
            if isinstance(queued, _EndOfStream):
                playback.finished = True
                return None
            playback.pending = queued
        while source_index >= playback.pending_start_index + len(playback.pending):
            block_len = len(playback.pending)
            playback.pending = None
            playback.pending_start_index += block_len
            while playback.pending is None:
                try:
                    queued = playback.blocks.get_nowait()
                except queue.Empty:
                    return None
                if isinstance(queued, _EndOfStream):
                    playback.finished = True
                    return None
                playback.pending = queued
        offset = source_index - playback.pending_start_index
        if offset < 0:
            return None
        block = playback.pending[offset]
        return cast(AudioBlock, block)

    def _process_block(
        self, playback: _Playback, samples: AudioBlock, dual_active: bool
    ) -> AudioBlock:
        fader, low, mid, high = playback.mix
        fader_gain = fader**self._cfg.fader_law_exponent
        if dual_active:
            fader_gain *= _db_to_gain(self._cfg.dual_trim_db)
        count = samples.shape[0]
        ramp = np.linspace(0.0, 1.0, count, dtype=np.float32)[:, None]
        fader_ramp = playback.current_fader_gain + (
            fader_gain - playback.current_fader_gain
        ) * ramp
        playback.current_fader_gain = fader_gain
        eq_key = (low, mid, high)
        low_neutral = abs(low - 1.0) <= _EQ_NEUTRAL_EPS
        mid_neutral = abs(mid - 1.0) <= _EQ_NEUTRAL_EPS
        high_neutral = abs(high - 1.0) <= _EQ_NEUTRAL_EPS

        if not (low_neutral and mid_neutral and high_neutral):
            if playback.cached_eq_key != eq_key or playback.cached_eq_coeffs is None:
                playback.cached_eq_key = eq_key
                playback.cached_eq_coeffs = (
                    _low_shelf_coefficients(
                        (low - 1.0) * self._cfg.kill_depth_db,
                        self._cfg.crossover_hz,
                    ),
                    _peak_coefficients(
                        (mid - 1.0) * self._cfg.kill_depth_db,
                        sqrt(self._cfg.crossover_hz * self._cfg.mid_high_hz),
                    ),
                    _high_shelf_coefficients(
                        (high - 1.0) * self._cfg.kill_depth_db,
                        self._cfg.mid_high_hz,
                    ),
                )
            neutrals = (low_neutral, mid_neutral, high_neutral)
            output = samples
            for state, coefficients, is_neutral in zip(
                playback.eq_states, playback.cached_eq_coeffs, neutrals, strict=True
            ):
                if is_neutral:
                    # Reset suave del estado cuando la banda vuelve a 0.0 dB exacto.
                    state.first[0] = 0.0
                    state.first[1] = 0.0
                    state.second[0] = 0.0
                    state.second[1] = 0.0
                    continue
                output = _apply_biquad(output, state, coefficients)
        else:
            for state in playback.eq_states:
                state.first[0] = 0.0
                state.first[1] = 0.0
                state.second[0] = 0.0
                state.second[1] = 0.0
            output = samples
        output *= fader_ramp
        return output


def _apply_biquad(
    samples: AudioBlock,
    state: _BiquadState,
    coefficients: BiquadCoefficients,
) -> AudioBlock:
    b0, b1, b2, a1, a2 = coefficients
    s0_l, s0_r = state.first[0], state.first[1]
    s1_l, s1_r = state.second[0], state.second[1]
    # Iterar sobre listas de floats evita el overhead de indexar NumPy muestra a muestra.
    raw = samples.tolist()
    out: list[tuple[float, float]] = []
    append = out.append
    for left_in, right_in in raw:
        left_out = b0 * left_in + s0_l
        right_out = b0 * right_in + s0_r
        s0_l = b1 * left_in - a1 * left_out + s1_l
        s0_r = b1 * right_in - a1 * right_out + s1_r
        s1_l = b2 * left_in - a2 * left_out
        s1_r = b2 * right_in - a2 * right_out
        append((left_out, right_out))
    state.first[0], state.first[1] = s0_l, s0_r
    state.second[0], state.second[1] = s1_l, s1_r
    return np.asarray(out, dtype=np.float32)


def _low_shelf_coefficients(gain_db: float, frequency_hz: float) -> BiquadCoefficients:
    omega = 2.0 * pi * frequency_hz / _SAMPLE_RATE
    cosine = cos(omega)
    alpha = sin(omega) / (2.0 * _SHELF_Q)
    amplitude = 10.0 ** (gain_db / 40.0)
    root_amplitude = sqrt(amplitude)
    b0 = amplitude * (
        (amplitude + 1.0)
        - (amplitude - 1.0) * cosine
        + 2.0 * root_amplitude * alpha
    )
    b1 = 2.0 * amplitude * (
        (amplitude - 1.0) - (amplitude + 1.0) * cosine
    )
    b2 = amplitude * (
        (amplitude + 1.0)
        - (amplitude - 1.0) * cosine
        - 2.0 * root_amplitude * alpha
    )
    a0 = (
        (amplitude + 1.0)
        + (amplitude - 1.0) * cosine
        + 2.0 * root_amplitude * alpha
    )
    a1 = -2.0 * ((amplitude - 1.0) + (amplitude + 1.0) * cosine)
    a2 = (
        (amplitude + 1.0)
        + (amplitude - 1.0) * cosine
        - 2.0 * root_amplitude * alpha
    )
    return _normalize_biquad(b0, b1, b2, a0, a1, a2)


def _high_shelf_coefficients(gain_db: float, frequency_hz: float) -> BiquadCoefficients:
    omega = 2.0 * pi * frequency_hz / _SAMPLE_RATE
    cosine = cos(omega)
    alpha = sin(omega) / (2.0 * _SHELF_Q)
    amplitude = 10.0 ** (gain_db / 40.0)
    root_amplitude = sqrt(amplitude)
    b0 = amplitude * (
        (amplitude + 1.0)
        + (amplitude - 1.0) * cosine
        + 2.0 * root_amplitude * alpha
    )
    b1 = -2.0 * amplitude * (
        (amplitude - 1.0) + (amplitude + 1.0) * cosine
    )
    b2 = amplitude * (
        (amplitude + 1.0)
        + (amplitude - 1.0) * cosine
        - 2.0 * root_amplitude * alpha
    )
    a0 = (
        (amplitude + 1.0)
        - (amplitude - 1.0) * cosine
        + 2.0 * root_amplitude * alpha
    )
    a1 = 2.0 * ((amplitude - 1.0) - (amplitude + 1.0) * cosine)
    a2 = (
        (amplitude + 1.0)
        - (amplitude - 1.0) * cosine
        - 2.0 * root_amplitude * alpha
    )
    return _normalize_biquad(b0, b1, b2, a0, a1, a2)


def _peak_coefficients(gain_db: float, frequency_hz: float) -> BiquadCoefficients:
    omega = 2.0 * pi * frequency_hz / _SAMPLE_RATE
    cosine = cos(omega)
    alpha = sin(omega) / (2.0 * _MID_Q)
    amplitude = 10.0 ** (gain_db / 40.0)
    b0 = 1.0 + alpha * amplitude
    b1 = -2.0 * cosine
    b2 = 1.0 - alpha * amplitude
    a0 = 1.0 + alpha / amplitude
    a1 = -2.0 * cosine
    a2 = 1.0 - alpha / amplitude
    return _normalize_biquad(b0, b1, b2, a0, a1, a2)


def _normalize_biquad(
    b0: float, b1: float, b2: float, a0: float, a1: float, a2: float
) -> BiquadCoefficients:
    return (b0 / a0, b1 / a0, b2 / a0, a1 / a0, a2 / a0)


def _db_to_gain(db: float) -> float:
    return float(10.0 ** (db / 20.0))
