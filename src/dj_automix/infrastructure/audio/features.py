"""Analizador de cabina: BPM, Camelot, energia, segmentos y envelope.

Determinista sobre PCM decodificado; sin dependencias externas salvo numpy.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Final, cast

import numpy as np
import numpy.typing as npt

from ...domain.models import MAX_BPM as DOMAIN_MAX_BPM
from ...domain.models import MIN_BPM as DOMAIN_MIN_BPM
from ...domain.models import (
    CamelotKey,
    EnergyFeatures,
    InvalidAnalysisError,
    MetadataSource,
    Segment,
    SegmentKind,
    TrackAnalysis,
)
from ...domain.policies import (
    REVIEW_MAX_BPM,
    REVIEW_MIN_BPM,
    evaluate_needs_review,
    resolve_pool_bpm_octaves,
)
from .decoder import PcmDecoder
from .ffmpeg import FFmpegDecoder

_ANALYSIS_SR: Final = 22050
_HOP: Final = 512
_FRAME: Final = 1024
_MIN_BPM: Final = 70.0
_MAX_BPM: Final = 180.0
DEFAULT_TARGET_MIN_BPM: Final = 118.0
DEFAULT_TARGET_MAX_BPM: Final = 165.0
_FALLBACK_BPM: Final = 120.0
_FALLBACK_KEY: Final = CamelotKey(8, "A")
_QUIET_LEVEL: Final = 0.35
_INTRO_FALLBACK_BARS: Final = 8
_OUTRO_FALLBACK_BARS: Final = 8
_MIN_BREAKDOWN_BARS: Final = 16
_SMOOTH_SEC: Final = 0.5
_ENVELOPE_POINTS: Final = 1024
_SILENCE_EPS: Final = 1e-9
_CHROMA_LO_HZ: Final = 130.0
_CHROMA_HI_HZ: Final = 2800.0
_CHROMA_FFT_SIZE: Final = 4096
_AUTO_FOLD_LOW_BPM: Final = 100.0
_AUTO_FOLD_HIGH_BPM: Final = 175.0
_ENERGY_LOW_HZ: Final = 20.0
_ENERGY_LOW_MAX_HZ: Final = 150.0
_ENERGY_HIGH_HZ: Final = 4000.0
_MIN_TRANSIENT_FLUX: Final = 0.12
_KICK_LOW_HZ: Final = 40.0
_KICK_HIGH_HZ: Final = 120.0
_KICK_THRESHOLD_STD: Final = 2.0
_TEMPO_DISAGREE_BPM: Final = 5.0
_ONSET_CONFIDENCE_MIN: Final = 0.25
_BREAK_MIN_BEATS: Final = 4
_BAR_BEATS: Final = 4
_BODY_FALLBACK_TRIM: Final = 0.15
_SEMITONES: Final = 12
_A4_HZ: Final = 440.0
_HPSS_KERNEL_TIME: Final = 9
_HPSS_KERNEL_FREQ: Final = 9
_HPSS_POWER: Final = 2.0
_FFPROBE_BINARY: Final = "ffprobe"
_FFPROBE_TIMEOUT_SEC: Final = 15
_BPM_TAG_KEYS: Final = ("bpm", "tbpm")
_KEY_TAG_KEYS: Final = ("tkey", "initialkey", "initial_key", "key")
_CREATE_NO_WINDOW: Final = 0x08000000  # CREATE_NO_WINDOW flag para Windows

_LOGGER = logging.getLogger(__name__)

__all__ = ["FfmpegAudioAnalyzer", "parse_camelot_tag", "resolve_pool_bpm_octaves"]

# Tabla unica canonica pitch class (C=0..B=11) -> numero Camelot
_MINOR_CAMELOT: Final = (5, 12, 7, 2, 9, 4, 11, 6, 1, 8, 3, 10)
_MAJOR_CAMELOT: Final = (8, 3, 10, 5, 12, 7, 2, 9, 4, 1, 6, 11)
_NOTE_TO_PC: Final[dict[str, int]] = {
    "C": 0,
    "B#": 0,
    "C#": 1,
    "DB": 1,
    "D": 2,
    "D#": 3,
    "EB": 3,
    "E": 4,
    "FB": 4,
    "F": 5,
    "E#": 5,
    "F#": 6,
    "GB": 6,
    "G": 7,
    "G#": 8,
    "AB": 8,
    "A": 9,
    "A#": 10,
    "BB": 10,
    "B": 11,
    "CB": 11,
}
_KEY_TAG_RE: Final = re.compile(
    r"^\s*(?P<note>[A-Ga-g][#b♭♯]?)\s*(?P<mode>maj|major|min|minor|m|M)?\s*$"
)
_MAJOR_PROFILE: Final = (6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88)
_MINOR_PROFILE: Final = (6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17)


class FfmpegAudioAnalyzer:
    """AudioAnalyzer que extrae toda la metadata de cabina de un archivo."""

    def __init__(
        self,
        decoder: PcmDecoder | None = None,
        sample_rate: int = _ANALYSIS_SR,
        *,
        target_min_bpm: float = DEFAULT_TARGET_MIN_BPM,
        target_max_bpm: float = DEFAULT_TARGET_MAX_BPM,
        review_min_bpm: float = REVIEW_MIN_BPM,
        review_max_bpm: float = REVIEW_MAX_BPM,
    ) -> None:
        self._decoder = decoder if decoder is not None else FFmpegDecoder()
        self._sr = sample_rate
        self._target_min_bpm = target_min_bpm
        self._target_max_bpm = target_max_bpm
        self._review_min_bpm = review_min_bpm
        self._review_max_bpm = review_max_bpm

    def analyze(self, path: Path) -> TrackAnalysis:
        mono = self._decode_mono(path)
        frames = _frame_signal(mono)
        rms = _frame_rms(frames)
        smooth = _smooth(rms)
        normalized = _normalize(smooth)
        core_frames = _select_core_frames(frames, rms)
        kick_times = _detect_kick_times(frames, self._sr, _HOP)
        core_kick_times = _detect_kick_times(core_frames, self._sr, _HOP)
        kick_bpm = _bpm_from_kick_times(
            core_kick_times if len(core_kick_times) >= 4 else kick_times
        )
        onset_bpm, onset_confidence = _estimate_bpm_from_onsets(
            core_frames, self._sr, _HOP
        )
        bpm_inter_kick = _select_bpm(kick_bpm, onset_bpm, onset_confidence)
        if bpm_inter_kick is not None:
            bpm_inter_kick = _fold_bpm_to_target(
                bpm_inter_kick, self._target_min_bpm, self._target_max_bpm
            )
            dsp_bpm = bpm_inter_kick
            dsp_bpm_conf = _compute_bpm_confidence(
                kick_bpm, onset_bpm, onset_confidence
            )
        else:
            est_bpm, est_conf = _estimate_bpm_with_confidence(
                normalized, self._sr, _HOP
            )
            dsp_bpm = _fold_bpm_to_target(
                est_bpm if est_bpm is not None else _FALLBACK_BPM,
                self._target_min_bpm,
                self._target_max_bpm,
            )
            dsp_bpm_conf = round(max(0.0, min(1.0, est_conf)), 4)

        dsp_key, dsp_key_conf = _estimate_camelot_with_confidence(
            core_frames, self._sr
        )
        tag_bpm, tag_key = _read_audio_tags(path)
        if tag_bpm is not None:
            bpm = tag_bpm
            bpm_source = MetadataSource.TAG
            bpm_confidence = 1.0
        else:
            bpm = dsp_bpm
            bpm_source = MetadataSource.DSP
            bpm_confidence = dsp_bpm_conf
        if tag_key is not None:
            camelot = tag_key
            key_source = MetadataSource.TAG
            key_confidence = 1.0
        else:
            camelot = dsp_key
            key_source = MetadataSource.DSP
            key_confidence = dsp_key_conf

        duration_beats = _duration_beats(mono.size, bpm, self._sr)
        segments = _split_segments(normalized, self._sr, _HOP, bpm, duration_beats)
        break_anchors = _detect_breaks(kick_times, bpm, duration_beats)
        kick_energy_by_bar = _kick_energy_by_bar(
            frames, self._sr, _HOP, bpm, duration_beats, _BAR_BEATS
        )
        needs_review = evaluate_needs_review(
            bpm,
            bpm_confidence,
            key_confidence,
            review_min_bpm=self._review_min_bpm,
            review_max_bpm=self._review_max_bpm,
        )
        return TrackAnalysis(
            path=path,
            bpm=bpm,
            camelot=camelot,
            energy=_energy(normalized),
            duration_beats=duration_beats,
            segments=segments,
            envelope=_downsample(normalized, _ENVELOPE_POINTS),
            energy_features=_energy_features(frames, rms, segments, bpm, self._sr, _HOP),
            bpm_tag=tag_bpm,
            bpm_inter_kick=bpm_inter_kick,
            bpm_raw=bpm,
            key_raw=camelot,
            bpm_source=bpm_source,
            key_source=key_source,
            bpm_confidence=bpm_confidence,
            key_confidence=key_confidence,
            manual_override=False,
            needs_review=needs_review,
            kick_times_seconds=kick_times,
            break_anchors_beats=break_anchors,
            kick_energy_by_bar=kick_energy_by_bar,
        )

    def _decode_mono(self, path: Path) -> npt.NDArray[np.float64]:
        pcm = self._decoder.decode(path, self._sr)
        return pcm.mean(axis=1).astype(np.float64)


def _fold_bpm_to_target(bpm: float, target_min: float, target_max: float) -> float:
    """Elige la octava (x0.5, x1, x2) mas cercana al rango BPM objetivo."""
    if bpm <= 0.0 or target_min <= 0.0 or target_max < target_min:
        return bpm
    raw_candidates = (bpm * 0.5, bpm, bpm * 2.0)
    candidates = tuple(
        candidate
        for candidate in raw_candidates
        if DOMAIN_MIN_BPM <= candidate <= DOMAIN_MAX_BPM
    ) or raw_candidates

    def distance(candidate: float) -> tuple[float, float]:
        if target_min <= candidate <= target_max:
            inside = 0.0
        else:
            inside = min(
                abs(candidate - target_min), abs(candidate - target_max)
            )
        return (inside, abs(candidate - (target_min + target_max) / 2.0))

    best = min(candidates, key=distance)
    return round(best, 2)


def _select_core_frames(
    frames: npt.NDArray[np.float64], rms: npt.NDArray[np.float64]
) -> npt.NDArray[np.float64]:
    """Selecciona el tercio central ponderado por energia RMS evitando intros/colas."""
    count = len(frames)
    if count < 9:
        return frames
    third = max(1, count // 3)
    center = frames[third : count - third]
    center_rms = rms[third : count - third]
    if len(center) < 3:
        return center
    threshold = float(np.percentile(center_rms, 30.0))
    active = center[center_rms >= threshold]
    return active if len(active) >= 4 else center


def _compute_bpm_confidence(
    kick_bpm: float | None,
    onset_bpm: float | None,
    onset_confidence: float,
) -> float:
    clamped_onset = max(0.0, min(1.0, onset_confidence))
    if kick_bpm is not None and onset_bpm is not None:
        if abs(kick_bpm - onset_bpm) <= _TEMPO_DISAGREE_BPM:
            return round(min(1.0, 0.7 + 0.3 * clamped_onset), 4)
        return round(min(1.0, 0.4 + 0.4 * clamped_onset), 4)
    if kick_bpm is not None:
        return 0.65
    return round(clamped_onset, 4)


# --------------------------------------------------------------------------
# Envelope temporal
# --------------------------------------------------------------------------
def _frame_signal(signal: npt.NDArray[np.float64]) -> npt.NDArray[np.float64]:
    padded = _pad_to(signal, _FRAME)
    count = 1 + (padded.size - _FRAME) // _HOP
    indices = np.arange(_FRAME)[None, :] + _HOP * np.arange(count)[:, None]
    window = np.hanning(_FRAME)[None, :]
    frames: npt.NDArray[np.float64] = padded[indices] * window
    return frames


def _pad_to(signal: npt.NDArray[np.float64], size: int) -> npt.NDArray[np.float64]:
    if signal.size >= size:
        return signal
    pad = np.zeros(size - signal.size, dtype=np.float64)
    return np.concatenate([signal, pad])


def _frame_rms(frames: npt.NDArray[np.float64]) -> npt.NDArray[np.float64]:
    return np.sqrt(np.mean(np.square(frames), axis=1))


def _smooth(envelope: npt.NDArray[np.float64]) -> npt.NDArray[np.float64]:
    kernel_size = max(1, int(_SMOOTH_SEC * _ANALYSIS_SR / _HOP))
    kernel = np.ones(kernel_size, dtype=np.float64) / kernel_size
    return np.convolve(envelope, kernel, mode="same")


def _normalize(envelope: npt.NDArray[np.float64]) -> npt.NDArray[np.float64]:
    reference = float(np.percentile(envelope, 95.0))
    if reference <= _SILENCE_EPS:
        return np.zeros_like(envelope)
    return np.clip(envelope / reference, 0.0, 1.0)


def _energy(normalized: npt.NDArray[np.float64]) -> float:
    return float(np.clip(float(normalized.mean()), 0.0, 1.0))


def _energy_features(
    frames: npt.NDArray[np.float64],
    rms: npt.NDArray[np.float64],
    segments: tuple[Segment, ...],
    bpm: float,
    sample_rate: int,
    hop: int,
) -> EnergyFeatures:
    body_mask = _body_frame_mask(len(frames), segments, bpm, sample_rate, hop)
    body_frames = frames[body_mask]
    body_rms = rms[body_mask]
    frequencies = np.fft.rfftfreq(frames.shape[1], d=1.0 / sample_rate)
    spectrum = np.abs(np.fft.rfft(body_frames, axis=1))
    power = np.square(spectrum)
    audible = frequencies >= _ENERGY_LOW_HZ
    low_band = audible & (frequencies <= _ENERGY_LOW_MAX_HZ)
    high_band = frequencies > _ENERGY_HIGH_HZ
    total_power = power[:, audible].sum(axis=1)
    safe_total = np.maximum(total_power, _SILENCE_EPS)
    low_energy = float(np.mean(power[:, low_band].sum(axis=1) / safe_total))
    high_ratio = float(np.mean(power[:, high_band].sum(axis=1) / safe_total))
    dynamic_contrast = float(
        np.percentile(body_rms, 90.0) - np.percentile(body_rms, 50.0)
    )
    body_seconds = max(len(body_frames) * hop / sample_rate, hop / sample_rate)
    return EnergyFeatures(
        low_energy=float(np.clip(low_energy, 0.0, 1.0)),
        transient_density=_transient_density(spectrum, audible, body_seconds),
        high_ratio=float(np.clip(high_ratio, 0.0, 1.0)),
        dynamic_contrast=max(0.0, dynamic_contrast),
    )


def _body_frame_mask(
    frame_count: int,
    segments: tuple[Segment, ...],
    bpm: float,
    sample_rate: int,
    hop: int,
) -> npt.NDArray[np.bool_]:
    frame_times = (np.arange(frame_count, dtype=np.float64) + 0.5) * hop / sample_rate
    body = np.ones(frame_count, dtype=np.bool_)
    for segment in segments:
        if segment.kind not in (SegmentKind.INTRO, SegmentKind.OUTRO):
            continue
        start = segment.start_beat * 60.0 / bpm
        end = segment.end_beat * 60.0 / bpm
        body &= (frame_times < start) | (frame_times >= end)
    if bool(body.any()):
        return body
    trim = int(frame_count * _BODY_FALLBACK_TRIM)
    if frame_count > trim * 2:
        body[:] = False
        body[trim : frame_count - trim] = True
    return body


def _transient_density(
    spectrum: npt.NDArray[np.float64],
    audible: npt.NDArray[np.bool_],
    body_seconds: float,
) -> float:
    magnitudes = spectrum[:, audible]
    totals = np.maximum(magnitudes.sum(axis=1, keepdims=True), _SILENCE_EPS)
    normalized = magnitudes / totals
    flux = np.maximum(normalized[1:] - normalized[:-1], 0.0).sum(axis=1)
    if flux.size < 3:
        return 0.0
    peaks = (
        (flux[1:-1] >= flux[:-2])
        & (flux[1:-1] > flux[2:])
        & (flux[1:-1] >= _MIN_TRANSIENT_FLUX)
    )
    return float(np.count_nonzero(peaks) / body_seconds)


def _duration_beats(sample_count: int, bpm: float, sample_rate: int) -> int:
    seconds = sample_count / sample_rate
    return max(1, round(seconds * bpm / 60.0))


# --------------------------------------------------------------------------
# BPM por autocorrelacion de flux de onset
# --------------------------------------------------------------------------
def _estimate_bpm(envelope: npt.NDArray[np.float64], sample_rate: int, hop: int) -> float:
    bpm, _confidence = _estimate_bpm_with_confidence(envelope, sample_rate, hop)
    return bpm if bpm is not None else _FALLBACK_BPM


def _estimate_bpm_with_confidence(
    envelope: npt.NDArray[np.float64], sample_rate: int, hop: int
) -> tuple[float | None, float]:
    centered = envelope - envelope.mean()
    if float(centered.std()) <= _SILENCE_EPS:
        return None, 0.0
    correlation = np.correlate(centered, centered, mode="full")[centered.size - 1 :]
    frames_per_sec = sample_rate / hop
    min_lag = max(1, int(frames_per_sec * 60.0 / _MAX_BPM))
    max_lag = min(correlation.size - 1, int(frames_per_sec * 60.0 / _MIN_BPM))
    if max_lag <= min_lag:
        return None, 0.0
    best_lag = min_lag + int(np.argmax(correlation[min_lag : max_lag + 1]))
    if correlation[best_lag] <= _SILENCE_EPS:
        return None, 0.0
    # Interpolacion parabolica sub-hop para evitar saltos de ~7 BPM entre lags enteros
    refined_lag = float(best_lag)
    if 0 < best_lag < correlation.size - 1:
        y0 = float(correlation[best_lag - 1])
        y1 = float(correlation[best_lag])
        y2 = float(correlation[best_lag + 1])
        denom = y0 - 2.0 * y1 + y2
        if abs(denom) > _SILENCE_EPS:
            delta = 0.5 * (y0 - y2) / denom
            refined_lag = float(best_lag) + max(-0.5, min(0.5, delta))
    bpm = 60.0 * frames_per_sec / max(refined_lag, _SILENCE_EPS)
    while bpm < _AUTO_FOLD_LOW_BPM and bpm * 2.0 <= _MAX_BPM:
        bpm *= 2.0
    while bpm > _AUTO_FOLD_HIGH_BPM and bpm * 0.5 >= _MIN_BPM:
        bpm /= 2.0
    confidence = float(correlation[best_lag] / correlation[0])
    return float(round(min(max(bpm, _MIN_BPM), _MAX_BPM), 2)), confidence


# --------------------------------------------------------------------------
# Tonalidad Camelot con HPSS + perfiles de Krumhansl
# --------------------------------------------------------------------------
def _estimate_camelot(frames: npt.NDArray[np.float64], sample_rate: int) -> CamelotKey:
    key, _confidence = _estimate_camelot_with_confidence(frames, sample_rate)
    return key


def _estimate_camelot_with_confidence(
    frames: npt.NDArray[np.float64], sample_rate: int
) -> tuple[CamelotKey, float]:
    chroma = _chroma_hpss(frames, sample_rate)
    if float(chroma.sum()) <= _SILENCE_EPS:
        return _FALLBACK_KEY, 0.0
    major_scores = _profile_scores(chroma, _MAJOR_PROFILE)
    minor_scores = _profile_scores(chroma, _MINOR_PROFILE)
    best_major = int(np.argmax(major_scores))
    best_minor = int(np.argmax(minor_scores))
    major_val = float(major_scores[best_major])
    minor_val = float(minor_scores[best_minor])
    if major_val >= minor_val:
        key = CamelotKey(_MAJOR_CAMELOT[best_major], "B")
        best_score = major_val
        runner_up = max(minor_val, float(np.partition(major_scores, -2)[-2]))
    else:
        key = CamelotKey(_MINOR_CAMELOT[best_minor], "A")
        best_score = minor_val
        runner_up = max(major_val, float(np.partition(minor_scores, -2)[-2]))
    margin = max(0.0, best_score - runner_up)
    confidence = max(0.0, min(1.0, 0.5 * max(0.0, best_score) + 0.5 * min(1.0, margin * 3.0)))
    return key, round(confidence, 4)


def _median_filter_axis(
    matrix: npt.NDArray[np.float64], size: int, axis: int
) -> npt.NDArray[np.float64]:
    """Filtro mediana 1D vectorizado sobre un eje sin dependencias externas."""
    radius = size // 2
    if radius <= 0 or matrix.shape[axis] < 3:
        return matrix
    pad_width = [(0, 0), (0, 0)]
    pad_width[axis] = (radius, radius)
    padded = np.pad(matrix, pad_width, mode="edge")
    length = matrix.shape[axis]
    if axis == 0:
        windows = np.stack([padded[i : i + length, :] for i in range(size)], axis=0)
    else:
        windows = np.stack([padded[:, i : i + length] for i in range(size)], axis=0)
    return np.median(windows, axis=0)


def _hpss_harmonic(magnitude: npt.NDArray[np.float64]) -> npt.NDArray[np.float64]:
    """Separacion armonico-percusiva (HPSS) devolviendo solo la componente armonica."""
    if magnitude.shape[0] < 3 or magnitude.shape[1] < 3:
        return magnitude
    harmonic = _median_filter_axis(magnitude, _HPSS_KERNEL_TIME, axis=0)
    percussive = _median_filter_axis(magnitude, _HPSS_KERNEL_FREQ, axis=1)
    h_pow = np.power(np.maximum(harmonic, 0.0), _HPSS_POWER)
    p_pow = np.power(np.maximum(percussive, 0.0), _HPSS_POWER)
    mask = h_pow / np.maximum(h_pow + p_pow, _SILENCE_EPS)
    result: npt.NDArray[np.float64] = np.multiply(magnitude, mask, dtype=np.float64)
    return result


def _chroma_hpss(frames: npt.NDArray[np.float64], sample_rate: int) -> npt.NDArray[np.float64]:
    # FFT con zero-padding a 4096 (~5.4 Hz/bin) y banda armonica sobre el sub-kick (130-2800 Hz)
    # para evitar que las fundamentales del bombo colapsen todos los tracks en F (7B) / C (8B).
    n_fft = max(_CHROMA_FFT_SIZE, int(frames.shape[1]))
    spectrum = np.abs(np.fft.rfft(frames, n=n_fft, axis=1))
    harmonic = _hpss_harmonic(spectrum)
    frequencies = np.fft.rfftfreq(n_fft, d=1.0 / sample_rate)
    band = (frequencies >= _CHROMA_LO_HZ) & (frequencies <= _CHROMA_HI_HZ)
    chroma = np.zeros(_SEMITONES, dtype=np.float64)
    if not bool(band.any()):
        return chroma
    midi = np.rint(
        _SEMITONES * np.log2(np.maximum(frequencies[band], 1.0) / _A4_HZ) + 69.0
    ).astype(int) % _SEMITONES
    # Potencia armonica sin compresion logaritmica para no amplificar sidelobes en bins vacios
    energy = np.square(harmonic[:, band]).mean(axis=0)
    np.add.at(chroma, midi, energy)
    peak = float(np.max(chroma))
    if peak > _SILENCE_EPS:
        chroma = chroma / peak
    return chroma


def parse_camelot_tag(raw: str) -> CamelotKey | None:
    """Convierte etiquetas TKEY/INITIALKEY (Camelot o nota musical) a CamelotKey."""
    text = raw.strip()
    if not text:
        return None
    try:
        return CamelotKey.parse(text)
    except InvalidAnalysisError:
        pass
    normalized = text.replace("♭", "b").replace("♯", "#")
    match = _KEY_TAG_RE.match(normalized)
    if match is None:
        return None
    note = match.group("note").upper()
    pc = _NOTE_TO_PC.get(note)
    if pc is None:
        return None
    mode = (match.group("mode") or "").casefold()
    is_minor = mode in ("m", "min", "minor")
    if is_minor:
        return CamelotKey(_MINOR_CAMELOT[pc], "A")
    return CamelotKey(_MAJOR_CAMELOT[pc], "B")


def _profile_scores(
    chroma: npt.NDArray[np.float64], profile: tuple[float, ...]
) -> npt.NDArray[np.float64]:
    centered_chroma = chroma - chroma.mean()
    chroma_norm = float(np.linalg.norm(centered_chroma))
    scores = np.zeros(_SEMITONES, dtype=np.float64)
    if chroma_norm <= _SILENCE_EPS:
        return scores
    template = np.asarray(profile, dtype=np.float64)
    for root in range(_SEMITONES):
        rotated = np.roll(template, root)
        centered = rotated - rotated.mean()
        denominator = chroma_norm * float(np.linalg.norm(centered))
        if denominator > _SILENCE_EPS:
            scores[root] = float(np.dot(centered_chroma, centered) / denominator)
    return scores


# --------------------------------------------------------------------------
# Segmentos intro/body/breakdown/outro
# --------------------------------------------------------------------------
def _split_segments(
    envelope: npt.NDArray[np.float64],
    sample_rate: int,
    hop: int,
    bpm: float,
    duration_beats: int,
) -> tuple[Segment, ...]:
    quiet = envelope < _QUIET_LEVEL
    intro_beats = _frames_to_beats(_leading_run(quiet), sample_rate, hop, bpm)
    outro_gap = _frames_to_beats(_trailing_run(quiet), sample_rate, hop, bpm)
    intro_end = intro_beats if intro_beats > 0 else _INTRO_FALLBACK_BARS
    outro_start = (
        duration_beats - outro_gap
        if outro_gap > 0
        else duration_beats - _OUTRO_FALLBACK_BARS
    )
    breakdown = _interior_breakdown(quiet, sample_rate, hop, bpm)
    return _build_segments(duration_beats, intro_end, outro_start, breakdown)


def _leading_run(mask: npt.NDArray[np.bool_]) -> int:
    run = 0
    for value in mask:
        if not bool(value):
            break
        run += 1
    return run


def _trailing_run(mask: npt.NDArray[np.bool_]) -> int:
    run = 0
    for value in mask[::-1]:
        if not bool(value):
            break
        run += 1
    return run


def _interior_breakdown(
    mask: npt.NDArray[np.bool_], sample_rate: int, hop: int, bpm: float
) -> tuple[int, int] | None:
    min_frames = _beats_to_frames(_MIN_BREAKDOWN_BARS, sample_rate, hop, bpm)
    best_start = -1
    best_length = 0
    run_start = -1
    for index, value in enumerate(np.append(mask, False)):
        if bool(value):
            if run_start < 0:
                run_start = index
            continue
        if run_start >= 0:
            length = index - run_start
            interior = run_start > 0 and index < mask.size
            if interior and length > best_length:
                best_start, best_length = run_start, length
            run_start = -1
    if best_start < 0 or best_length < min_frames:
        return None
    start_beat = _frames_to_beats(best_start, sample_rate, hop, bpm)
    end_beat = _frames_to_beats(best_start + best_length, sample_rate, hop, bpm)
    if end_beat <= start_beat:
        return None
    return start_beat, end_beat


def _build_segments(
    duration_beats: int,
    intro_end: int,
    outro_start: int,
    breakdown: tuple[int, int] | None,
) -> tuple[Segment, ...]:
    intro_stop = _clamp(intro_end, 1, duration_beats)
    outro_open = _clamp(outro_start, 0, duration_beats - 1)
    if intro_stop >= duration_beats or outro_open <= 0:
        return _halved(duration_beats)
    if intro_stop > outro_open:
        return _halved(duration_beats)
    return _with_optional_breakdown(duration_beats, intro_stop, outro_open, breakdown)


def _with_optional_breakdown(
    duration_beats: int,
    intro_stop: int,
    outro_open: int,
    breakdown: tuple[int, int] | None,
) -> tuple[Segment, ...]:
    intro = Segment(SegmentKind.INTRO, 0, intro_stop)
    outro = Segment(SegmentKind.OUTRO, outro_open, duration_beats)
    if breakdown is None or not _fits(breakdown, intro_stop, outro_open):
        if intro_stop >= outro_open:
            return (intro, outro)
        body = Segment(SegmentKind.BODY, intro_stop, outro_open)
        return (intro, body, outro)
    bd_start, bd_end = breakdown
    segments = [intro]
    if intro_stop < bd_start:
        segments.append(Segment(SegmentKind.BODY, intro_stop, bd_start))
    segments.append(Segment(SegmentKind.BREAKDOWN, bd_start, bd_end))
    if bd_end < outro_open:
        segments.append(Segment(SegmentKind.BODY, bd_end, outro_open))
    segments.append(outro)
    return tuple(segments)


def _fits(breakdown: tuple[int, int], intro_stop: int, outro_open: int) -> bool:
    start, end = breakdown
    return intro_stop <= start < end <= outro_open


def _halved(duration_beats: int) -> tuple[Segment, ...]:
    if duration_beats < 2:
        return (Segment(SegmentKind.BODY, 0, duration_beats),)
    half = duration_beats // 2
    return (
        Segment(SegmentKind.INTRO, 0, half),
        Segment(SegmentKind.OUTRO, half, duration_beats),
    )


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


def _frames_to_beats(frames: int, sample_rate: int, hop: int, bpm: float) -> int:
    seconds = frames * hop / sample_rate
    return round(seconds * bpm / 60.0)


def _beats_to_frames(beats: int, sample_rate: int, hop: int, bpm: float) -> int:
    seconds = beats * 60.0 / bpm
    return max(1, round(seconds * sample_rate / hop))


# --------------------------------------------------------------------------
# Envelope para la UI
# --------------------------------------------------------------------------
def _downsample(envelope: npt.NDArray[np.float64], points: int) -> tuple[float, ...]:
    if envelope.size <= points:
        return tuple(float(value) for value in envelope)
    edges = np.linspace(0, envelope.size, points + 1).astype(int)
    values = [
        float(envelope[edges[i] : edges[i + 1]].mean())
        for i in range(points)
        if edges[i + 1] > edges[i]
    ]
    return tuple(values)


# --------------------------------------------------------------------------
# Deteccion de kicks y breaks
# --------------------------------------------------------------------------
def _detect_kick_times(
    frames: npt.NDArray[np.float64], sample_rate: int, hop: int
) -> tuple[float, ...]:
    """Detecta ataques en la banda de graves (20-120 Hz) mediante spectral flux."""
    if len(frames) < 2:
        return ()
    frequencies = np.fft.rfftfreq(frames.shape[1], d=1.0 / sample_rate)
    band = (frequencies >= _KICK_LOW_HZ) & (frequencies <= _KICK_HIGH_HZ)
    if not bool(band.any()):
        return ()
    spectrum = np.abs(np.fft.rfft(frames, axis=1))[:, band]
    flux = np.maximum(spectrum[1:] - spectrum[:-1], 0.0).sum(axis=1)
    threshold = float(flux.mean() + _KICK_THRESHOLD_STD * flux.std())
    peaks = (flux[1:-1] >= flux[:-2]) & (flux[1:-1] > flux[2:]) & (flux[1:-1] > threshold)
    indices = np.where(peaks)[0] + 1
    times = indices * hop / sample_rate
    return tuple(float(t) for t in times)


def _bpm_from_kick_times(kick_times_seconds: tuple[float, ...]) -> float | None:
    """Convierte la mediana de intervalos inter-kick a un tempo audible."""
    if len(kick_times_seconds) < 2:
        return None
    gaps = sorted(
        b - a
        for a, b in zip(kick_times_seconds, kick_times_seconds[1:], strict=False)
        if b > a
    )
    if not gaps:
        return None
    period_seconds = gaps[len(gaps) // 2]
    bpm = 60.0 / period_seconds
    while bpm > _AUTO_FOLD_HIGH_BPM and bpm / 2.0 >= _MIN_BPM:
        bpm /= 2.0
    while bpm < _AUTO_FOLD_LOW_BPM and bpm * 2.0 <= _MAX_BPM:
        bpm *= 2.0
    return round(min(max(bpm, _MIN_BPM), _MAX_BPM), 2)


def _estimate_bpm_from_onsets(
    frames: npt.NDArray[np.float64], sample_rate: int, hop: int
) -> tuple[float | None, float]:
    """Estima tempo por autocorrelación del flujo de onset en graves."""
    if len(frames) < 2:
        return None, 0.0
    frequencies = np.fft.rfftfreq(frames.shape[1], d=1.0 / sample_rate)
    band = (frequencies >= _KICK_LOW_HZ) & (frequencies <= _KICK_HIGH_HZ)
    if not bool(band.any()):
        return None, 0.0
    spectrum = np.abs(np.fft.rfft(frames, axis=1))[:, band]
    flux = np.maximum(spectrum[1:] - spectrum[:-1], 0.0).sum(axis=1)
    flux = np.maximum(flux - np.median(flux), 0.0)
    return _estimate_bpm_with_confidence(flux, sample_rate, hop)


def _select_bpm(
    kick_bpm: float | None,
    onset_bpm: float | None,
    onset_confidence: float,
) -> float | None:
    """Prefiere el flujo de onset si contradice el promedio inter-kick."""
    if onset_bpm is None:
        return kick_bpm
    if kick_bpm is None:
        return onset_bpm
    if abs(onset_bpm - kick_bpm) <= _TEMPO_DISAGREE_BPM:
        return kick_bpm
    if onset_confidence >= _ONSET_CONFIDENCE_MIN:
        return onset_bpm
    return kick_bpm


def _read_bpm_tag(path: Path) -> float | None:
    """Lee BPM/TBPM desde metadatos ffprobe sin convertirlo en requisito."""
    bpm, _key = _read_audio_tags(path)
    return bpm


def _read_audio_tags(path: Path) -> tuple[float | None, CamelotKey | None]:
    """Lee BPM/TBPM y TKEY/INITIALKEY desde metadatos ffprobe en una sola llamada."""
    if not path.is_file():
        return None, None
    binary = shutil.which(_FFPROBE_BINARY) or _FFPROBE_BINARY
    command = [
        binary,
        "-v",
        "error",
        "-show_entries",
        (
            "format_tags=BPM,TBPM,TKEY,INITIALKEY,INITIAL_KEY,KEY:"
            "stream_tags=BPM,TBPM,TKEY,INITIALKEY,INITIAL_KEY,KEY"
        ),
        "-of",
        "json",
        str(path),
    ]
    try:
        result = subprocess.run(  # noqa: S603 - lista fija, sin shell
            command,
            capture_output=True,
            check=False,
            timeout=_FFPROBE_TIMEOUT_SEC,
            creationflags=_CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except FileNotFoundError:
        _LOGGER.warning("ffprobe no está disponible para leer tags de %s", path.name)
        return None, None
    except subprocess.TimeoutExpired:
        _LOGGER.warning("ffprobe excedió el timeout al leer tags de %s", path.name)
        return None, None
    if result.returncode != 0:
        _LOGGER.warning("ffprobe no pudo leer tags de %s", path.name)
        return None, None
    try:
        payload = cast(
            dict[str, object],
            json.loads(result.stdout.decode("utf-8", errors="replace")),
        )
    except json.JSONDecodeError:
        _LOGGER.warning("ffprobe devolvió metadatos inválidos para %s", path.name)
        return None, None
    return _bpm_from_tag_payload(payload), _key_from_tag_payload(payload)


def _key_from_tag_payload(payload: dict[str, object]) -> CamelotKey | None:
    format_data = payload.get("format")
    if isinstance(format_data, dict):
        value = _key_from_tags(cast(dict[str, object], format_data).get("tags"))
        if value is not None:
            return value
    streams = payload.get("streams")
    if not isinstance(streams, list):
        return None
    for stream in streams:
        if not isinstance(stream, dict):
            continue
        value = _key_from_tags(cast(dict[str, object], stream).get("tags"))
        if value is not None:
            return value
    return None


def _key_from_tags(raw_tags: object) -> CamelotKey | None:
    if not isinstance(raw_tags, dict):
        return None
    tags = cast(dict[str, object], raw_tags)
    for key, raw_value in tags.items():
        if key.casefold() not in _KEY_TAG_KEYS or not isinstance(raw_value, str):
            continue
        parsed = parse_camelot_tag(raw_value)
        if parsed is not None:
            return parsed
    return None


def _bpm_from_tag_payload(payload: dict[str, object]) -> float | None:
    format_data = payload.get("format")
    if isinstance(format_data, dict):
        format_mapping = cast(dict[str, object], format_data)
        value = _bpm_from_tags(format_mapping.get("tags"))
        if value is not None:
            return value
    streams = payload.get("streams")
    if not isinstance(streams, list):
        return None
    for stream in streams:
        if not isinstance(stream, dict):
            continue
        stream_mapping = cast(dict[str, object], stream)
        value = _bpm_from_tags(stream_mapping.get("tags"))
        if value is not None:
            return value
    return None


def _bpm_from_tags(raw_tags: object) -> float | None:
    if not isinstance(raw_tags, dict):
        return None
    tags = cast(dict[str, object], raw_tags)
    for key, raw_value in tags.items():
        if key.casefold() not in _BPM_TAG_KEYS or not isinstance(raw_value, str):
            continue
        try:
            value = float(raw_value)
        except ValueError:
            continue
        if _MIN_BPM <= value <= _MAX_BPM:
            return value
    return None


def _detect_breaks(
    kick_times: tuple[float, ...], bpm: float, duration_beats: int
) -> tuple[int, ...]:
    """Identifica compases donde el kick desaparece (puentes/breaks)."""
    if not kick_times:
        return ()
    beats_per_sec = bpm / 60.0
    kick_beats = np.sort(np.asarray(kick_times) * beats_per_sec)
    gaps = kick_beats[1:] - kick_beats[:-1]
    break_indices = np.where(gaps >= _BREAK_MIN_BEATS)[0]
    anchors = []
    for idx in break_indices:
        # El break empieza justo despues del kick en idx y termina en idx + 1
        start_beat = int(round(kick_beats[idx]))
        anchors.append(start_beat)
    return tuple(sorted(set(anchors)))


def _kick_energy_by_bar(
    frames: npt.NDArray[np.float64],
    sample_rate: int,
    hop: int,
    bpm: float,
    duration_beats: int,
    bar_beats: int,
) -> tuple[float, ...]:
    """Energia RMS de subgrave (40-120 Hz) agregada por compas."""
    bar_count = max(1, (duration_beats + bar_beats - 1) // bar_beats)
    if len(frames) == 0:
        return (0.0,) * bar_count
    frequencies = np.fft.rfftfreq(frames.shape[1], d=1.0 / sample_rate)
    band = (frequencies >= _KICK_LOW_HZ) & (frequencies <= _KICK_HIGH_HZ)
    if not bool(band.any()):
        return (0.0,) * bar_count
    spectrum = np.abs(np.fft.rfft(frames, axis=1))[:, band]
    frame_energy = np.sqrt(np.mean(np.square(spectrum), axis=1))
    frame_times = (np.arange(len(frames), dtype=np.float64) + 0.5) * hop / sample_rate
    frame_beats = frame_times * bpm / 60.0
    frame_bars = np.clip((frame_beats / bar_beats).astype(int), 0, bar_count - 1)
    bar_energies: list[float] = []
    for bar_idx in range(bar_count):
        mask = frame_bars == bar_idx
        bar_energies.append(float(frame_energy[mask].mean()) if bool(mask.any()) else 0.0)
    reference = float(np.median(bar_energies)) if bar_energies else 0.0
    if reference <= _SILENCE_EPS:
        return tuple(round(v, 4) for v in bar_energies)
    return tuple(round(v / reference, 4) for v in bar_energies)
