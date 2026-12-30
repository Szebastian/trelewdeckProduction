"""DSP determinista: faders con ley musical, EQ de 3 bandas y mezcla.

Las ventanas de cabina (`u_t`) se aplican por compases; el low-end swap usa el
crossover configurado y el resultado se escribe como WAV 16-bit estereo.
"""
from __future__ import annotations

import wave
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import numpy as np
import numpy.typing as npt

from ...domain.models import (
    InvalidPlanError,
    MixerConfig,
    RenderResult,
    SetPlan,
    TrackAnalysis,
    TransitionKeyframe,
    TransitionWindow,
)
from ...domain.policies import (
    cabin_curve,
    static_a_window,
    transition_keyframes,
    transition_overlap_beats,
)
from .decoder import PcmDecoder
from .ffmpeg import FFmpegDecoder

_OUTPUT_SR: Final = 44100
_PEAK_TARGET_DB: Final = -0.1
_INT16_MAX: Final = 32767
_ROLE_A: Final = "A"
_ROLE_B: Final = "B"
_STATIC_VALUES: Final = (1.0, 1.0, 1.0, 1.0)
_SILENT_GAINS: Final = (0.0, 0.0, 0.0, 0.0)
_MS_PER_SECOND: Final = 1000.0
Gains = tuple[float, float, float, float]

MaskFetcher = Callable[
    [int], tuple[npt.NDArray[np.float64], npt.NDArray[np.float64], npt.NDArray[np.float64]]
]


@dataclass(frozen=True, slots=True)
class _SlotTiming:
    """Posicion temporal de un slot en la linea del set (segundos)."""

    index: int
    start_sec: float
    region_beats: int
    bpm: float

    @property
    def duration_sec(self) -> float:
        return self.region_beats * 60.0 / self.bpm


class DeterministicDspRenderer:
    """SetRenderer con DSP reproducible: misma entrada -> mismo WAV."""

    def __init__(self, decoder: PcmDecoder | None = None, sample_rate: int = _OUTPUT_SR) -> None:
        self._decoder = decoder if decoder is not None else FFmpegDecoder()
        self._sr = sample_rate
        self._mask_cache: dict[
            int, tuple[npt.NDArray[np.float64], npt.NDArray[np.float64], npt.NDArray[np.float64]]
        ] = {}

    def render(self, plan: SetPlan, cfg: MixerConfig, output_path: Path) -> RenderResult:
        if len(plan.slots) < 2:
            raise InvalidPlanError("el render requiere al menos 2 posiciones")
        timings, overlaps = _build_timing(plan, cfg)
        master = _allocate_master(timings, self._sr)
        masks = self._build_mask_fetcher(cfg)
        cache: dict[Path, npt.NDArray[np.float32]] = {}
        for position, slot in enumerate(plan.slots):
            region = _region_of(
                slot.track,
                slot.entry_beat,
                slot.exit_beat,
                self._sr,
                self._decoder,
                cache,
            )
            _mix_slot(
                master=master,
                region=region,
                timing=timings[position],
                overlaps=overlaps,
                cfg=cfg,
                sr=self._sr,
                masks=masks,
            )
        _write_wav(output_path, master, self._sr, cfg)
        return RenderResult(
            output_path=output_path,
            duration_beats=sum(slot.duration_beats for slot in plan.slots) - sum(overlaps),
            boundary_windows=_boundary_windows(overlaps, cfg),
            boundary_keyframes=_boundary_keyframes(overlaps, cfg),
        )

    def _build_mask_fetcher(self, cfg: MixerConfig) -> MaskFetcher:
        """Cachea las mascaras de banda por tamanio de trama y configuracion."""

        def fetch(size: int) -> tuple[
            npt.NDArray[np.float64], npt.NDArray[np.float64], npt.NDArray[np.float64]
        ]:
            cached = self._mask_cache.get(size)
            if cached is not None:
                return cached
            computed = _compute_masks(size, self._sr, cfg)
            self._mask_cache[size] = computed
            return computed

        return fetch


# --------------------------------------------------------------------------
# Linea de tiempo
# --------------------------------------------------------------------------
def _build_timing(
    plan: SetPlan, cfg: MixerConfig
) -> tuple[tuple[_SlotTiming, ...], tuple[int, ...]]:
    timings: list[_SlotTiming] = []
    overlaps: list[int] = []
    start_sec = 0.0
    for position, slot in enumerate(plan.slots):
        if position > 0:
            previous = timings[-1]
            overlap = _overlap_beats(previous.region_beats, slot.duration_beats, cfg)
            overlaps.append(overlap)
            start_sec = previous.start_sec + (previous.region_beats - overlap) * 60.0 / previous.bpm
        timings.append(
            _SlotTiming(
                index=slot.index,
                start_sec=start_sec,
                region_beats=slot.duration_beats,
                bpm=slot.track.bpm,
            )
        )
    return tuple(timings), tuple(overlaps)


def _overlap_beats(first: int, second: int, cfg: MixerConfig) -> int:
    """Compases de solape alineados a compases completos (nunca mas del 50 %)."""
    return transition_overlap_beats(first, second, cfg)


def _boundary_windows(
    overlaps: tuple[int, ...], cfg: MixerConfig
) -> tuple[TransitionWindow, ...]:
    windows: list[TransitionWindow] = []
    for overlap in overlaps:
        total = overlap // cfg.bar_beats
        if total < 1:
            windows.append(static_a_window())
            continue
        windows.append(cabin_curve(total // 2, total, cfg))
    return tuple(windows)


def _boundary_keyframes(
    overlaps: tuple[int, ...], cfg: MixerConfig
) -> tuple[tuple[TransitionKeyframe, ...], ...]:
    return tuple(
        transition_keyframes(total, cfg) if total >= 1 else ()
        for total in (overlap // cfg.bar_beats for overlap in overlaps)
    )


def _allocate_master(
    timings: tuple[_SlotTiming, ...], sr: int
) -> npt.NDArray[np.float64]:
    last = timings[-1]
    total_samples = int(round((last.start_sec + last.duration_sec) * sr))
    return np.zeros((total_samples, 2), dtype=np.float64)


# --------------------------------------------------------------------------
# Extraccion de region por pista
# --------------------------------------------------------------------------
def _region_of(
    track: TrackAnalysis,
    entry_beat: int,
    exit_beat: int,
    sample_rate: int,
    decoder: PcmDecoder,
    cache: dict[Path, npt.NDArray[np.float32]],
) -> npt.NDArray[np.float64]:
    audio = cache.get(track.path)
    if audio is None:
        audio = decoder.decode(track.path, sample_rate)
        cache[track.path] = audio
    samples_per_beat = sample_rate * 60.0 / track.bpm
    start = int(round(entry_beat * samples_per_beat))
    end = min(int(round(exit_beat * samples_per_beat)), audio.shape[0])
    region = audio[start:end]
    if region.shape[0] == 0:
        raise InvalidPlanError(f"region de audio vacia en {track.path.name}")
    return region.astype(np.float64)


# --------------------------------------------------------------------------
# Mezcla por compases
# --------------------------------------------------------------------------
def _mix_slot(
    master: npt.NDArray[np.float64],
    region: npt.NDArray[np.float64],
    timing: _SlotTiming,
    overlaps: tuple[int, ...],
    cfg: MixerConfig,
    sr: int,
    masks: MaskFetcher,
) -> None:
    transitions = _transitions_of(timing, overlaps)
    samples_per_beat = sr * 60.0 / timing.bpm
    previous_gains: Gains = _SILENT_GAINS
    for bar_start in range(0, timing.region_beats, cfg.bar_beats):
        bar_end = min(bar_start + cfg.bar_beats, timing.region_beats)
        for piece_start, piece_end, window, role in _bar_pieces(
            bar_start, bar_end, transitions, cfg
        ):
            previous_gains = _add_piece(
                master=master,
                region=region,
                timing=timing,
                samples_per_beat=samples_per_beat,
                piece_start=piece_start,
                piece_end=piece_end,
                window=window,
                role=role,
                cfg=cfg,
                sr=sr,
                masks=masks,
                previous_gains=previous_gains,
            )


def _transitions_of(
    timing: _SlotTiming, overlaps: tuple[int, ...]
) -> tuple[tuple[int, int, str], ...]:
    """Regiones de solape de este slot: (inicio, fin, rol) en beats locales."""
    transitions: list[tuple[int, int, str]] = []
    if timing.index > 0:
        previous_overlap = overlaps[timing.index - 1]
        if previous_overlap > 0:
            transitions.append((0, previous_overlap, _ROLE_B))
    if timing.index < len(overlaps):
        next_overlap = overlaps[timing.index]
        if next_overlap > 0:
            transitions.append(
                (timing.region_beats - next_overlap, timing.region_beats, _ROLE_A)
            )
    return tuple(transitions)


def _bar_pieces(
    bar_start: int,
    bar_end: int,
    transitions: tuple[tuple[int, int, str], ...],
    cfg: MixerConfig,
) -> tuple[tuple[int, int, TransitionWindow | None, str], ...]:
    """Divide un compas en trozos estaticos o con ventana de transicion."""
    pieces: list[tuple[int, int, TransitionWindow | None, str]] = []
    cursor = bar_start
    for trans_start, trans_end, role in transitions:
        if trans_end <= cursor or trans_start >= bar_end:
            continue
        if cursor < trans_start:
            pieces.append((cursor, trans_start, None, role))
            cursor = trans_start
        piece_end = min(bar_end, trans_end)
        if cursor < piece_end:
            window = _window_at(cursor, trans_start, trans_end, cfg)
            pieces.append((cursor, piece_end, window, role))
            cursor = piece_end
    if cursor < bar_end:
        pieces.append((cursor, bar_end, None, _ROLE_A))
    return tuple(pieces)


def _window_at(
    position: int, trans_start: int, trans_end: int, cfg: MixerConfig
) -> TransitionWindow:
    total = max(1, (trans_end - trans_start) // cfg.bar_beats)
    within = min((position - trans_start) // cfg.bar_beats, total - 1)
    return cabin_curve(within, total, cfg)


def _add_piece(
    master: npt.NDArray[np.float64],
    region: npt.NDArray[np.float64],
    timing: _SlotTiming,
    samples_per_beat: float,
    piece_start: int,
    piece_end: int,
    window: TransitionWindow | None,
    role: str,
    cfg: MixerConfig,
    sr: int,
    masks: MaskFetcher,
    previous_gains: Gains,
) -> Gains:
    sample_start = int(round(piece_start * samples_per_beat))
    sample_end = min(int(round(piece_end * samples_per_beat)), region.shape[0])
    if sample_end <= sample_start:
        return previous_gains
    chunk = region[sample_start:sample_end]
    values = _STATIC_VALUES if window is None else _channel_values(window, role)
    dual = window is not None and min(window.f_a, window.f_b) > 0.0
    gains = _gains(values, dual=dual, cfg=cfg)
    processed = _apply_piece(chunk, gains, previous_gains, masks, cfg, sr)
    _accumulate(master, processed, timing, piece_start, sr)
    return gains


def _channel_values(window: TransitionWindow, role: str) -> tuple[float, float, float, float]:
    return window.channel_a() if role == _ROLE_A else window.channel_b()


def _gains(values: tuple[float, float, float, float], dual: bool, cfg: MixerConfig) -> Gains:
    fader, low, mid, high = values
    fader_gain = fader**cfg.fader_law_exponent
    if dual:
        fader_gain *= _db_to_gain(cfg.dual_trim_db)
    return (
        fader_gain,
        _db_to_gain(cfg.band_gain_db(low)),
        _db_to_gain(cfg.band_gain_db(mid)),
        _db_to_gain(cfg.band_gain_db(high)),
    )


def _apply_piece(
    chunk: npt.NDArray[np.float64],
    gains: Gains,
    previous_gains: Gains,
    masks: MaskFetcher,
    cfg: MixerConfig,
    sr: int,
) -> npt.NDArray[np.float64]:
    """Aplica EQ/fader con micro-rampa anti-clic en el borde de cada bloque."""
    processed = _apply_eq(chunk, gains, masks)
    frames = min(int(round(sr * cfg.anti_click_ms / _MS_PER_SECOND)), chunk.shape[0])
    if frames < 2 or previous_gains == gains:
        return processed
    ramp = _smoothstep_np(np.linspace(0.0, 1.0, frames, dtype=np.float64))[:, None]
    prefix = chunk[:frames]
    before = _apply_eq(prefix, previous_gains, masks)
    after = _apply_eq(prefix, gains, masks)
    processed[:frames] = before * (1.0 - ramp) + after * ramp
    return processed


def _apply_eq(
    chunk: npt.NDArray[np.float64],
    gains: tuple[float, float, float, float],
    masks: MaskFetcher,
) -> npt.NDArray[np.float64]:
    fader_gain, low_gain, mid_gain, high_gain = gains
    if fader_gain <= 0.0:
        return np.zeros_like(chunk)
    low_mask, mid_mask, high_mask = masks(chunk.shape[0])
    response = low_gain * low_mask + mid_gain * mid_mask + high_gain * high_mask
    spectrum = np.fft.rfft(chunk, axis=0)
    filtered = np.fft.irfft(spectrum * response[:, None], n=chunk.shape[0], axis=0)
    return filtered * fader_gain


def _smoothstep_np(values: npt.NDArray[np.float64]) -> npt.NDArray[np.float64]:
    t = np.clip(values, 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _compute_masks(
    size: int, sr: int, cfg: MixerConfig
) -> tuple[npt.NDArray[np.float64], npt.NDArray[np.float64], npt.NDArray[np.float64]]:
    frequencies = np.fft.rfftfreq(size, d=1.0 / sr)
    low_width = cfg.crossover_hz * cfg.eq_transition_ratio
    low = 1.0 - _smoothstep_np(
        (frequencies - (cfg.crossover_hz - low_width / 2.0)) / max(low_width, 1.0)
    )
    high_width = cfg.mid_high_hz * cfg.eq_transition_ratio
    high = _smoothstep_np(
        (frequencies - (cfg.mid_high_hz - high_width / 2.0)) / max(high_width, 1.0)
    )
    mid = np.clip(1.0 - low - high, 0.0, 1.0)
    return low, mid, high


def _accumulate(
    master: npt.NDArray[np.float64],
    processed: npt.NDArray[np.float64],
    timing: _SlotTiming,
    piece_start: int,
    sr: int,
) -> None:
    absolute = int(round((timing.start_sec + piece_start * 60.0 / timing.bpm) * sr))
    target_end = min(absolute + processed.shape[0], master.shape[0])
    if target_end <= absolute:
        return
    count = target_end - absolute
    master[absolute:target_end] += processed[:count]


def _db_to_gain(db: float) -> float:
    return float(10.0 ** (db / 20.0))


# --------------------------------------------------------------------------
# Salida WAV
# --------------------------------------------------------------------------
def _write_wav(
    output_path: Path, master: npt.NDArray[np.float64], sr: int, cfg: MixerConfig
) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    peak = float(np.max(np.abs(master))) if master.size else 0.0
    scaled = _normalize_peak(master, peak, cfg)
    pcm = (np.clip(scaled, -1.0, 1.0) * _INT16_MAX).astype("<i2")
    with output_path.open("wb") as raw, wave.open(raw, "wb") as handle:
        handle.setnchannels(2)
        handle.setsampwidth(2)
        handle.setframerate(sr)
        handle.writeframes(pcm.tobytes())


def _normalize_peak(
    master: npt.NDArray[np.float64], peak: float, cfg: MixerConfig
) -> npt.NDArray[np.float64]:
    if peak <= 0.0:
        return master
    if not cfg.peak_normalize:
        return np.clip(master, -1.0, 1.0)
    target = _db_to_gain(_PEAK_TARGET_DB)
    if peak <= target:
        return master
    return master * (target / peak)
