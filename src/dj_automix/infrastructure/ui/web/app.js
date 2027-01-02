"use strict";

const CHANNELS = ["A", "B"];
const DROP_CHUNK_BYTES = 256 * 1024;
const DEFAULT_TARGET_MINUTES = 60;
const MAX_SET_MINUTES = 720;
const BPM_COMFORT_GAP = 2.0;
const AUDITION_BAR_COUNT = 28;
const TIMELINE_TICK_COUNT = 5;
const VU_SEGMENT_COUNT = 20;
const VU_GREEN_SEGMENTS = 14;
const VU_AMBER_SEGMENTS = 4;
const ENERGY_PROFILE_LABELS = {
  warmup: "Calentamiento",
  main: "Pico de Club",
  extreme: "Extremo",
  random: "Aleatorio",
};
const SEGMENT_NAMES = {
  intro: "Intro",
  body: "Body",
  breakdown: "Breakdown",
  outro: "Outro",
};
const ENERGY_CHART = {
  startX: 68,
  endX: 692,
  baselineY: 162,
  barCount: 124,
  minEnergyPct: 62,
  maxEnergyPct: 100,
  midEnergyPct: 64,
  spanEnergyPct: 34,
  baseY: 138,
  amplitudePct: 106,
  curveStartRatio: 0.25,
  curveEndRatio: 0.8,
};
const EQ_DETENT_CENTER = 0.5;
const EQ_DETENT_ENTER = 0.035;
const EQ_DETENT_EXIT = 0.065;
const EQ_KILL_EPS = 0.001;
const EQ_RANGE_DB = 24.0;
const MIN_MIX_OUT_PX = 14;
const BADGE_EDGE_PAD_PX = 4;
const controls = {
  A: { fader: 1, low: 1, mid: 1, high: 1 },
  B: { fader: 0, low: 1, mid: 1, high: 1 },
};
const eqDetentLocked = {
  A: { low: true, mid: true, high: true },
  B: { low: true, mid: true, high: true },
};

let appState = null;
let selectedFilter = "all";
let searchQuery = "";
let toastTimer = 0;
let resizeTimer = 0;
let playbackTimer = 0;
let selectedKeyMode = "alpha";
let activeEnergyProfile = "warmup";
let targetDurationMinutes = DEFAULT_TARGET_MINUTES;
let durationAutoMode = true;
let started = false;
let candidateSearchId = null;
let candidateSearchRunning = false;
let candidateSearchSeq = 0;
let candidateSearchTimer = 0;
let dragSourceIndex = null;
let liveTableSignature = "";
let deckSignature = "";
const channelWaveSignatures = { A: "", B: "" };
const WAVE_CENTER_RATIO = 0.5;
const WAVE_ZOOM_ORDER = ["1", "2", "4", "16", "32", "full"];
const DEFAULT_WAVE_ZOOM_BARS = "2";

/** Playhead Optimization Engine **/
const playbackView = {
  A: { viewport: null, container: null, markers: null, playhead: null, overview: null, overviewPlayhead: null, slot: null, zoom: 1, scrollX: 0, bars: DEFAULT_WAVE_ZOOM_BARS, waveform: null, waveformKey: null },
  B: { viewport: null, container: null, markers: null, playhead: null, overview: null, overviewPlayhead: null, slot: null, zoom: 1, scrollX: 0, bars: DEFAULT_WAVE_ZOOM_BARS, waveform: null, waveformKey: null },
  syncLock: true,
  inspectAnchor: false,
};
const WAVEFORM_CACHE = new Map();
const WAVEFORM_CACHE_MAX = 4;
const WAVE_STATS_CACHE = new WeakMap();

function initPlaybackView() {
  const stackedCanvas = $("#waveform-stacked-canvas");
  CHANNELS.forEach((ch) => {
    const suffix = ch.toLowerCase();
    playbackView[ch].viewport = $("#wave-stacked-viewport");
    playbackView[ch].canvas = stackedCanvas;
    playbackView[ch].container = null;
    playbackView[ch].markers = null;
    playbackView[ch].playhead = null;
    playbackView[ch].overview = $(`#overview-${suffix}`);
    playbackView[ch].overviewPlayhead = $(`#overview-playhead-${suffix}`);
    playbackView[ch].lastDrawPos = -999;
    playbackView[ch].lastDrawKey = "";
    playbackView[ch].lastPlaying = false;
  });
  if (!playbackView.active) {
    playbackView.active = true;
    requestAnimationFrame(updatePlayheadsLoop);
  }
}

function effectiveBeatPosition(ch, slot, playback, nowMs) {
  const scrub = playbackView[ch] && Number.isFinite(playbackView[ch].scrubBeat)
    ? playbackView[ch].scrubBeat
    : null;
  if (scrub !== null) return scrub;
  const base = Number(playback.position_beats ?? slot.entry_beat) || 0;
  if (!playback.playing || !playbackView.lastPollPerfMs) return base;
  // Acotar interpolación entre polls a 150ms para que el testigo nunca se adelante al sonido
  const rawElapsedSec = Math.max(0, (nowMs - playbackView.lastPollPerfMs) / 1000);
  const clampedElapsedSec = Math.min(0.15, rawElapsedSec);
  const effectiveBpm = ch === "B" && slot.sync_telemetry
    ? Number(slot.sync_telemetry.bpm_effective) || slot.bpm
    : slot.bpm;
  return Math.min(slot.duration_beats, Math.max(0, base + clampedElapsedSec * effectiveBpm / 60));
}

const JOG_RING_CIRCUMFERENCE = 477.52;
const JOG_BAR_BEATS = 4;
const JOG_DOWNBEAT_WINDOW = 0.14;
const JOG_DRAG_THRESHOLD_PX = 6;
const JOG_SCRUB_MS_PER_PX = 3.0;

function computeJogPhase(positionBeats, barBeats = JOG_BAR_BEATS) {
  const safeBar = Math.max(1, barBeats);
  const safePos = Math.max(0, Number(positionBeats) || 0);
  const beatInBar = safePos % safeBar;
  const progress = beatInBar / safeBar;
  return {
    angleDeg: progress * 360,
    progress,
    isDownbeat: beatInBar < JOG_DOWNBEAT_WINDOW,
  };
}

function updateJogVisual(ch, positionBeats, playing) {
  const suffix = ch.toLowerCase();
  const { angleDeg, progress, isDownbeat } = computeJogPhase(positionBeats);
  const transform = `translateX(-50%) rotate(${angleDeg.toFixed(1)}deg)`;
  const marker = $(`#jog-marker-${suffix}`);
  if (marker) marker.style.transform = transform;
  const needle = $(`#jog-needle-${suffix}`);
  if (needle) needle.style.transform = transform;
  const ring = $(`#jog-progress-${suffix}`);
  if (ring) {
    const offset = JOG_RING_CIRCUMFERENCE * (1 - progress);
    ring.setAttribute("stroke-dashoffset", offset.toFixed(2));
  }
  const jog = $(`#jog-${suffix}`);
  if (jog) jog.classList.toggle("is-downbeat", Boolean(playing && isDownbeat));
}

function bindJogScrub(ch) {
  const jog = $(`#jog-${ch.toLowerCase()}`);
  if (!jog) return;
  let pointerId = null;
  let startX = 0;
  let moved = false;
  jog.addEventListener("pointerdown", (e) => {
    if (e.button !== 0 || (appState && appState.automix && appState.automix.playing)) return;
    pointerId = e.pointerId;
    startX = e.clientX;
    moved = false;
  });
  jog.addEventListener("pointermove", (e) => {
    if (pointerId !== e.pointerId) return;
    if (Math.abs(e.clientX - startX) >= JOG_DRAG_THRESHOLD_PX) moved = true;
  });
  jog.addEventListener("pointerup", (e) => {
    if (pointerId !== e.pointerId) return;
    const dx = e.clientX - startX;
    const didScrub = moved && Math.abs(dx) >= JOG_DRAG_THRESHOLD_PX;
    pointerId = null;
    if (didScrub) {
      e.stopPropagation();
      jog.dataset.skipClick = "true";
      const deltaMs = Math.round(dx * JOG_SCRUB_MS_PER_PX);
      if (deltaMs !== 0) invoke("nudge_slot", ch, 0, deltaMs);
    }
  });
  jog.addEventListener("pointercancel", () => { pointerId = null; moved = false; });
}

function updatePlayheadsLoop(nowMs) {
  if (!appState || !playbackView.active) {
    requestAnimationFrame(updatePlayheadsLoop);
    return;
  }

  const automix = appState.automix || {};
  const pair = getPair(appState);
  const off = computeCrossOffset(pair, appState);
  const offsetText = off ? formatOffsetBarsMs(off.barsOff, off.bpm) : "OFFSET --";
  setText("#ruler-offset", offsetText);
  const showOffset = Boolean(off && ((appState.playback?.A?.playing) || (appState.playback?.B?.playing) || automix.playing));

  CHANNELS.forEach((ch) => {
    const view = playbackView[ch];
    const slot = view.slot;
    const playback = appState.playback ? appState.playback[ch] : null;
    if (!slot || !playback) return;

    const pos = effectiveBeatPosition(ch, slot, playback, nowMs);
    const pct = clamp01(pos / (Number(slot.duration_beats) || 1));

    const ov = $(`#overview-playhead-${ch.toLowerCase()}`);
    if (ov) {
      ov.style.display = (playback.playing || pos > 0) ? "block" : "none";
      ov.style.left = `${(pct * 100).toFixed(3)}%`;
    }

    const last = Number(view.lastDrawPos ?? -999);
    const bars = view.bars || "16";
    const redrawStep = bars === "full" ? 1 : 0.12;
    const needsRedraw = Math.abs(pos - last) >= redrawStep || (Boolean(playback.playing) !== Boolean(view.lastPlaying)) || (view.lastDrawKey !== `${slot.path}|${slot.duration_beats}|${bars}`);
    if (needsRedraw) {
      view.lastDrawPos = pos;
      view.lastPlaying = Boolean(playback.playing);
      view.lastDrawKey = `${slot.path}|${slot.duration_beats}|${bars}`;
      if (view.playhead) view.playhead.style.display = "none";
      drawWave(ch, slot);
    } else {
      const offEl = $(`#wave-center-offset-${ch.toLowerCase()}`);
      if (offEl) {
        offEl.classList.toggle("hidden", !showOffset);
        if (showOffset && off) offEl.textContent = formatOffsetBarsMs(off.barsOff, off.bpm).replace("OFFSET ", "");
      }
    }

    updateJogVisual(ch, pos, playback.playing);

    const timeStr = formatTime(pos * 60 / Number(slot.bpm || 120));
    setText(`#deck-${ch.toLowerCase()}-time`, `${timeStr} / ${formatDuration(slot.duration_beats, slot.bpm)}`);
    setText(`#jog-${ch.toLowerCase()}-time`, timeStr);

    if (ch === "A") {
      const totalBars = Math.max(1, Math.ceil(slot.duration_beats / 4));
      const currentBar = Math.min(totalBars, Math.floor(pos / 4) + 1);
      setText("#ruler-bar-a", `COMPAS ${String(currentBar).padStart(2, "0")}`);
    }
  });

  if (automix.playing) {
    const phasePct = clamp01(Number(automix.phase) || 0) * 100;
    setText("#ruler-phase", `FASE ${phasePct.toFixed(1)}%`);
    setText("#phase-readout", `${phasePct.toFixed(1)}%`);
  }

  requestAnimationFrame(updatePlayheadsLoop);
}

function clampScrollX(view, zoom, scrollX) {
  const width = view.viewport ? view.viewport.clientWidth : 0;
  const maxScroll = Math.max(0, width * (zoom - 1));
  return Math.max(0, Math.min(maxScroll, scrollX));
}

function syncWaveformView(ch, zoom, scrollX) {
  const view = playbackView[ch];
  const clampedZoom = Math.max(1, Math.min(50, zoom));
  const clampedScroll = clampScrollX(view, clampedZoom, scrollX);
  view.zoom = clampedZoom;
  view.scrollX = clampedScroll;
  if (view.container) {
    view.container.style.transform = `translateX(${-clampedScroll}px) scaleX(${clampedZoom})`;
  }
  renderWaveMarkers(ch);
  renderPhraseOverlay(ch);

  setText("#zoom-level", `${clampedZoom.toFixed(1)}x`);
  const indicator = $("#zoom-indicator");
  if (indicator) indicator.classList.toggle("hidden", clampedZoom <= 1.01);
  const resetBtn = $("#zoom-reset");
  if (resetBtn) resetBtn.classList.toggle("hidden", clampedZoom <= 1.01);
}

function barsToZoom(totalBeats, bars) {
  if (!bars || bars === "full" || !totalBeats) return 1;
  const windowBeats = Number(bars) * 4;
  if (!Number.isFinite(windowBeats) || windowBeats <= 0 || windowBeats >= totalBeats) return 1;
  return totalBeats / windowBeats;
}

function getChannelPosition(channel, slot) {
  const scrub = playbackView[channel] && Number.isFinite(playbackView[channel].scrubBeat)
    ? playbackView[channel].scrubBeat
    : null;
  if (scrub !== null) return scrub;
  const playback = appState && appState.playback ? (appState.playback[channel] || {}) : {};
  return Number(playback.position_beats ?? (slot ? slot.entry_beat : 0)) || 0;
}

function getWindowRange(slot, channel) {
  const bars = playbackView[channel].bars || "16";
  const total = Number(slot?.duration_beats || 0);
  if (!total) return { startBeat: 0, endBeat: 0, bars, windowBeats: 0 };
  if (bars === "full") return { startBeat: 0, endBeat: total, bars, windowBeats: total };
  const windowBeats = Math.max(4, Number(bars) * 4);
  if (windowBeats >= total) return { startBeat: 0, endBeat: total, bars: "full", windowBeats: total };
  let pos = clamp(getChannelPosition(channel, slot), 0, total);
  if (playbackView.inspectAnchor) {
    const anchors = deckAnchors(getPair(appState || { slots: [] }));
    const anchor = channel === "A" ? anchors.A.mixOutBeat : anchors.B.mixInBeat;
    if (anchor !== null && Number.isFinite(anchor)) {
      pos = clamp(anchor, 0, total);
    }
  }
  const preRollBeats = windowBeats * WAVE_CENTER_RATIO;
  let startBeat = pos - preRollBeats;
  let endBeat = pos + windowBeats - preRollBeats;
  if (bars === "full") {
    startBeat = 0;
    endBeat = total;
  }
  return { startBeat, endBeat, bars, windowBeats: Math.max(1, endBeat - startBeat) };
}

function setZoomBars(bars) {
  const pair = getPair(appState || { slots: [] });
  CHANNELS.forEach((channel) => {
    playbackView[channel].bars = String(bars);
    playbackView[channel].scrollX = 0;
    playbackView[channel].zoom = 1;
  });
  drawStackedCanvas();
  document.querySelectorAll(".zoom-bars-btn").forEach((btn) => {
    const active = String(btn.dataset.zoomBars) === String(bars);
    btn.classList.toggle("bg-apple-blueSoft", active);
    btn.classList.toggle("text-apple-blueText", active);
    btn.classList.toggle("text-apple-muted", !active);
  });
  setText("#zoom-level", bars === "full" ? "FULL" : `${bars}B`);
  const indicator = $("#zoom-indicator");
  if (indicator) indicator.classList.toggle("hidden", String(bars) === "full");
  const resetBtn = $("#zoom-reset");
  if (resetBtn) resetBtn.classList.toggle("hidden", String(bars) === "full");
}

function toggleAnchorInspection() {
  playbackView.inspectAnchor = !playbackView.inspectAnchor;
  const button = $("#anchor-inspection");
  if (button) {
    button.setAttribute("aria-pressed", String(playbackView.inspectAnchor));
    button.classList.toggle("bg-apple-blueSoft", playbackView.inspectAnchor);
    button.classList.toggle("text-apple-blueText", playbackView.inspectAnchor);
  }
  const pair = getPair(appState || { slots: [] });
  CHANNELS.forEach((channel, index) => {
    const slot = pair[index];
    if (slot) drawWave(channel, slot);
  });
}

function resetZoom() {
  setZoomBars(DEFAULT_WAVE_ZOOM_BARS);
}

function handleWaveWheel(e, ch) {
  e.preventDefault();
  const cur = String(playbackView[ch].bars || DEFAULT_WAVE_ZOOM_BARS);
  const idx = WAVE_ZOOM_ORDER.indexOf(cur);
  const currentIdx = idx >= 0 ? idx : WAVE_ZOOM_ORDER.indexOf(DEFAULT_WAVE_ZOOM_BARS);
  const nextIdx = e.deltaY > 0
    ? Math.min(WAVE_ZOOM_ORDER.length - 1, currentIdx + 1)
    : Math.max(0, currentIdx - 1);
  if (nextIdx !== currentIdx) setZoomBars(WAVE_ZOOM_ORDER[nextIdx]);
}

function bindWaveVinylScrub() {
  const viewport = $("#wave-stacked-viewport");
  if (!viewport || viewport.dataset.vinylBound === "1") return;
  viewport.dataset.vinylBound = "1";

  let active = null;

  viewport.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    if (e.target && e.target.closest && e.target.closest("#rb-zoom-rail")) return;
    if (!appState) return;
    const rect = viewport.getBoundingClientRect();
    const isUpper = (e.clientY - rect.top) < (rect.height / 2);
    const primaryCh = isUpper ? "A" : "B";
    const pair = getPair(appState);
    const slot = primaryCh === "A" ? pair[0] : pair[1];
    if (!slot || !slot.duration_beats) return;

    const playback = appState.playback || {};
    const now = performance.now();
    const range = getWindowRange(slot, primaryCh);
    const targets = e.shiftKey ? CHANNELS : [primaryCh];
    const starts = {};
    targets.forEach((c) => {
      const s = c === "A" ? pair[0] : pair[1];
      if (!s) return;
      const pb = playback[c] || {};
      starts[c] = effectiveBeatPosition(c, s, pb, now);
    });

    active = {
      pointerId: e.pointerId,
      startX: e.clientX,
      width: Math.max(100, rect.width || viewport.clientWidth || 1000),
      spanBeats: Math.max(1, range.endBeat - range.startBeat),
      targets: Object.keys(starts),
      starts,
      moved: false,
      lastCommit: {},
    };
    viewport.setPointerCapture(e.pointerId);
    viewport.classList.add("is-scrubbing");
    e.preventDefault();
  });

  viewport.addEventListener("pointermove", (e) => {
    if (!active || e.pointerId !== active.pointerId) return;
    const dx = e.clientX - active.startX;
    if (Math.abs(dx) > 1) active.moved = true;
    const deltaBeats = -(dx / active.width) * active.spanBeats;
    const pair = getPair(appState || { slots: [] });

    active.targets.forEach((c) => {
      const s = c === "A" ? pair[0] : pair[1];
      if (!s) return;
      const total = Math.max(0, Number(s.duration_beats) || 0);
      const nextBeat = clamp(active.starts[c] + deltaBeats, 0, total);
      playbackView[c].scrubBeat = nextBeat;
      active.lastCommit[c] = nextBeat;
      // Mantener sincronia visual inmediata en los overviews
      const pct = total > 0 ? clamp01(nextBeat / total) * 100 : 0;
      const ov = playbackView[c].overviewPlayhead;
      if (ov) {
        ov.style.display = "block";
        ov.style.left = `${pct.toFixed(3)}%`;
      }
      if (c === "A") {
        setText("#ruler-bar-a", `COMPÁS ${String(Math.floor(nextBeat / 4) + 1).padStart(2, "0")}`);
      }
    });
    drawStackedCanvas();
  });

  const endDrag = async (e) => {
    if (!active || (e && e.pointerId !== active.pointerId)) return;
    const session = active;
    active = null;
    viewport.classList.remove("is-scrubbing");
    if (!session.moved) return;

    const bridge = typeof api === "function" ? api() : null;
    let latestState = null;
    for (const c of session.targets) {
      const targetBeat = session.lastCommit[c];
      if (!Number.isFinite(targetBeat)) continue;
      if (appState && appState.playback && appState.playback[c]) {
        appState.playback[c].position_beats = targetBeat;
      }
      if (bridge && typeof bridge.seek_deck === "function") {
        try {
          latestState = await bridge.seek_deck(c, targetBeat);
        } catch (_err) {
          // conservar scrub local si falla el puente
        }
      }
    }
    session.targets.forEach((c) => {
      playbackView[c].scrubBeat = null;
    });
    if (latestState) {
      appState = latestState;
      playbackView.lastPollPerfMs = performance.now();
      render(appState);
    } else {
      drawStackedCanvas();
    }
  };

  viewport.addEventListener("pointerup", endDrag);
  viewport.addEventListener("pointercancel", endDrag);
}

function bindWavePan(_ch) {
  bindWaveVinylScrub();
}

function beatToViewportPx(view, beat) {
  const width = view.viewport ? view.viewport.clientWidth : 1000;
  const totalBeats = view.slot && view.slot.duration_beats ? view.slot.duration_beats : 1;
  return clamp01(beat / totalBeats) * width * view.zoom - view.scrollX;
}

function stopReasonLabel(reason) {
  if (reason === "break") return "hasta break";
  if (reason === "no_kick") return "sin kick";
  if (reason === "outro") return "outro";
  if (reason === "manual_override") return "manual";
  if (reason === "quadrature_fallback") return "fallback";
  return "";
}

// Anclas de cada deck en su propia grilla (A saliente / B entrante).
function deckAnchors(pair) {
  const a = Array.isArray(pair) ? pair[0] : null;
  const b = Array.isArray(pair) ? pair[1] : null;
  const beatValue = (value) => (
    value === null || value === undefined || value === "" ? null : Number(value)
  );
  const breakBeat = (slot, preferMixIn) => {
    if (!slot) return null;
    const bar = preferMixIn
      ? (beatValue(slot.mix_in_break_bar) ?? beatValue(slot.break_stop_bar))
      : beatValue(slot.break_stop_bar);
    return bar === null || !Number.isFinite(bar) ? null : bar * 4;
  };
  return {
    A: {
      mixOutBeat: a ? (beatValue(a.mix_out_start_beat) ?? beatValue(a.exit_beat)) : null,
      mixOutEndBeat: a ? (beatValue(a.mix_out_end_beat) ?? beatValue(a.exit_beat)) : null,
      breakBeat: breakBeat(a, false),
    },
    B: {
      mixInBeat: b ? (beatValue(b.mix_in_beat) ?? beatValue(b.entry_beat)) : null,
      breakBeat: breakBeat(b, true),
    },
  };
}

function deckMarkersFor(ch) {
  const pair = appState ? getPair(appState) : [null, null];
  const slotA = pair[0];
  const slotB = pair[1];
  const anchors = deckAnchors(pair);
  if (ch === "A") {
    return {
      mixInBeat: slotA && slotA.index > 0 ? slotA.mix_in_beat : null,
      mixInWindow: slotA && slotA.index > 0 ? slotA.mix_in_window : null,
      mixOutStartBeat: anchors.A.mixOutBeat,
      mixOutEndBeat: anchors.A.mixOutEndBeat,
      mixOutWindow: slotA ? slotA.mix_out_window : null,
      breakStopBeat: anchors.A.breakBeat,
      breakAnchors: slotA && Array.isArray(slotA.break_anchors) ? slotA.break_anchors : [],
    };
  }
  return {
    mixInBeat: anchors.B.mixInBeat,
    mixInWindow: slotB ? slotB.mix_in_window : null,
    mixOutStartBeat: null,
    mixOutEndBeat: null,
    mixOutWindow: null,
    breakStopBeat: anchors.B.breakBeat,
    breakAnchors: slotB && Array.isArray(slotB.break_anchors) ? slotB.break_anchors : [],
  };
}

function formatMixBlockLabel(kind, win, fallbackBars) {
  const bars = win && Number.isFinite(win.bars) && win.bars > 0
    ? Math.round(win.bars)
    : Math.max(0, Math.round(fallbackBars));
  const suffix = win ? stopReasonLabel(win.stop_reason) : "";
  const barText = bars > 0 ? ` · ${bars}c` : "";
  return suffix ? `${kind}${barText} (${suffix})` : `${kind}${barText}`;
}

function clampBadgeLeftPx(x, approxWidth, containerWidth) {
  const minX = BADGE_EDGE_PAD_PX;
  const maxX = Math.max(minX, containerWidth - approxWidth - BADGE_EDGE_PAD_PX);
  return Math.max(minX, Math.min(maxX, x));
}

function renderPhraseOverlay(ch) {
  const rail = $(`#phrase-${ch.toLowerCase()}`);
  const overlay = rail ? rail.querySelector(".phrase-overlay") : null;
  const view = playbackView[ch];
  const slot = view.slot;
  if (!overlay) return;
  if (!slot || !slot.duration_beats) {
    overlay.replaceChildren();
    return;
  }
  const width = view.viewport ? view.viewport.clientWidth : (rail.clientWidth || 1000);
  const markers = deckMarkersFor(ch);
  const fragments = [];
  const placedRanges = [];

  const reserveBadge = (desiredX, badgeWidth) => {
    let bx = clampBadgeLeftPx(desiredX, badgeWidth, width);
    if (placedRanges.some(([s, e]) => bx < e + 4 && bx + badgeWidth > s - 4)) {
      const altLeft = clampBadgeLeftPx(desiredX - badgeWidth - 4, badgeWidth, width);
      if (placedRanges.every(([s, e]) => altLeft >= e + 4 || altLeft + badgeWidth <= s - 4)) {
        bx = altLeft;
      } else {
        return null;
      }
    }
    placedRanges.push([bx, bx + badgeWidth]);
    return bx;
  };

  // Valles/breaks internos solo como líneas finas de corte (sin etiquetas BODY dominantes)
  markers.breakAnchors.forEach((beat) => {
    const x = beatToViewportPx(view, beat);
    if (x < -2 || x > width + 2) return;
    fragments.push(`<div class="phrase-tick is-break" style="left:${x.toFixed(1)}px"></div>`);
  });

  // MIX OUT (solo en el carril dedicado de Deck A, sin tope de 32c)
  if (markers.mixOutStartBeat !== null && markers.mixOutStartBeat !== undefined) {
    const startX = beatToViewportPx(view, markers.mixOutStartBeat);
    const endBeat = markers.mixOutEndBeat ?? slot.exit_beat;
    const endX = beatToViewportPx(view, endBeat);
    const rangeWidth = Math.max(MIN_MIX_OUT_PX, endX - startX);
    const label = formatMixBlockLabel("MIX OUT", markers.mixOutWindow, (endBeat - markers.mixOutStartBeat) / 4);
    if (startX + rangeWidth >= 0 && startX <= width) {
      const showInside = rangeWidth >= 100;
      fragments.push(
        `<div class="phrase-range is-out" style="left:${startX.toFixed(1)}px;width:${rangeWidth.toFixed(1)}px" title="${escapeHtml(label)}">`
        + (showInside ? `<span class="phrase-range-label">${escapeHtml(label)}</span>` : "")
        + `</div>`,
      );
      if (!showInside) {
        const bx = reserveBadge(startX + 3, Math.min(180, label.length * 5.8 + 10));
        if (bx !== null) {
          fragments.push(`<span class="phrase-badge is-out" style="left:${bx.toFixed(1)}px" title="${escapeHtml(label)}">${escapeHtml(label)}</span>`);
        }
      }
      const stopReason = markers.mixOutWindow ? markers.mixOutWindow.stop_reason : "";
      const stopClass = stopReason === "break" || stopReason === "no_kick"
        ? "phrase-tick is-stop"
        : "phrase-tick is-stop-fallback";
      fragments.push(`<div class="${stopClass}" style="left:${Math.min(width - 2, startX + rangeWidth).toFixed(1)}px" title="${escapeHtml(`Parada MIX OUT: ${stopReasonLabel(stopReason) || "fin"}`)}"></div>`);
    }
  }

  // MIX IN (solo en el carril dedicado de Deck B, o en A si proviene de una pista previa)
  if (markers.mixInBeat !== null && markers.mixInBeat !== undefined) {
    const inX = beatToViewportPx(view, markers.mixInBeat);
    const inWin = markers.mixInWindow;
    const endBeat = inWin ? inWin.end_bar * 4 : slot.duration_beats;
    const endX = beatToViewportPx(view, endBeat);
    const rangeWidth = Math.max(MIN_MIX_OUT_PX, endX - inX);
    const label = formatMixBlockLabel("MIX IN", inWin, (endBeat - markers.mixInBeat) / 4);
    if (inX + rangeWidth >= 0 && inX <= width) {
      const showInside = rangeWidth >= 100;
      fragments.push(
        `<div class="phrase-range is-in" style="left:${inX.toFixed(1)}px;width:${rangeWidth.toFixed(1)}px" title="${escapeHtml(label)}">`
        + (showInside ? `<span class="phrase-range-label">${escapeHtml(label)}</span>` : "")
        + `</div>`,
      );
      if (!showInside) {
        const bx = reserveBadge(inX + 3, Math.min(180, label.length * 5.8 + 10));
        if (bx !== null) {
          fragments.push(`<span class="phrase-badge is-in" style="left:${bx.toFixed(1)}px" title="${escapeHtml(label)}">${escapeHtml(label)}</span>`);
        }
      }
      const inStopReason = inWin ? inWin.stop_reason : "";
      const inStopClass = inStopReason === "break" || inStopReason === "no_kick"
        ? "phrase-tick is-stop"
        : "phrase-tick is-stop-fallback";
      fragments.push(`<div class="${inStopClass}" style="left:${Math.min(width - 2, inX + rangeWidth).toFixed(1)}px" title="${escapeHtml(`Parada MIX IN: ${stopReasonLabel(inStopReason) || "fin"}`)}"></div>`);
    }
  }

  // Marcador fino de break de corte (si existe)
  if (markers.breakStopBeat !== null && markers.breakStopBeat !== undefined) {
    const brkX = beatToViewportPx(view, markers.breakStopBeat);
    if (brkX >= -2 && brkX <= width + 2) {
      fragments.push(`<div class="phrase-tick is-break" style="left:${brkX.toFixed(1)}px"></div>`);
    }
  }

  overlay.innerHTML = fragments.join("");
}

function renderWaveMarkers(ch) {
  const view = playbackView[ch];
  const layer = view.markers;
  const slot = view.slot;
  if (!layer) return;
  if (!slot || !slot.duration_beats) {
    layer.replaceChildren();
    return;
  }
  const width = view.viewport ? view.viewport.clientWidth : 1000;
  const markers = deckMarkersFor(ch);
  const fragments = [];

  // Solo líneas guía finas y sombreado sutil sobre la forma de onda (sin badges pesados)
  markers.breakAnchors.forEach((beat) => {
    const x = beatToViewportPx(view, beat);
    if (x < -2 || x > width + 2) return;
    fragments.push(`<div class="wave-marker-line is-break" style="left:${x.toFixed(1)}px"></div>`);
  });

  if (markers.mixOutStartBeat !== null && markers.mixOutStartBeat !== undefined) {
    const startX = beatToViewportPx(view, markers.mixOutStartBeat);
    const endX = beatToViewportPx(view, markers.mixOutEndBeat ?? slot.exit_beat);
    const shadeWidth = Math.max(MIN_MIX_OUT_PX, endX - startX);
    if (startX + shadeWidth >= 0 && startX <= width) {
      fragments.push(
        `<div class="wave-marker-shade" style="left:${startX.toFixed(1)}px;width:${shadeWidth.toFixed(1)}px"></div>`
        + `<div class="wave-marker-line is-out" style="left:${startX.toFixed(1)}px"></div>`,
      );
    }
  }

  if (markers.mixInBeat !== null && markers.mixInBeat !== undefined) {
    const inX = beatToViewportPx(view, markers.mixInBeat);
    if (inX >= -2 && inX <= width + 2) {
      fragments.push(`<div class="wave-marker-line is-in" style="left:${inX.toFixed(1)}px"></div>`);
    }
  }

  layer.innerHTML = fragments.join("");
}

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];

function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, (character) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[character]);
}

function formatTime(seconds) {
  if (!Number.isFinite(seconds) || seconds < 0) return "--:--";
  const minutes = Math.floor(seconds / 60);
  const remainder = Math.floor(seconds % 60);
  return `${String(minutes).padStart(2, "0")}:${String(remainder).padStart(2, "0")}`;
}

function formatDuration(beats, bpm) {
  return formatTime(beats * 60 / bpm);
}

function formatPercent(value) {
  return `${Math.round(Math.max(0, Math.min(1, value)) * 100)}%`;
}

function displayTitle(slot) {
  return slot ? slot.title.replace(/\.[^.]+$/, "") : "";
}

function notify(message, isError = false) {
  const element = $("#notification");
  element.textContent = message;
  element.classList.toggle("error", isError);
  element.classList.add("visible");
  window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => element.classList.remove("visible"), 4300);
}

function api() {
  if (!window.pywebview || !window.pywebview.api) {
    throw new Error("La conexión con la interfaz local todavía no está lista.");
  }
  return window.pywebview.api;
}

let lastRenderedRevision = -1;

async function invoke(method, ...args) {
  try {
    const result = await api()[method](...args);
    if (result && Array.isArray(result.slots)) {
      const revision = result.plan_revision;
      // Ignora respuestas con una revisi�n del set m�s vieja que la ya
      // renderizada: evita que un get_state lento pise la propuesta elegida.
      const stale = typeof revision === "number" && revision < lastRenderedRevision;
      if (!stale) {
        if (typeof revision === "number") lastRenderedRevision = revision;
        render(result);
      }
    }
    return result;
  } catch (error) {
    const message = error && error.message ? error.message : String(error);
    notify(message, true);
    return null;
  }
}

function render(state) {
  appState = state;
  deckSignature = deckSignatureOf(state);
  renderHeader(state);
  renderGateNotice(state);
  renderAutomix(state);
  renderSetPlanner(state);
  renderWaveforms(state);
  renderDecks(state);
  renderLibrary(state);
  renderLiveTracks(state);
  renderLevels(state.master_levels || [0, 0]);
  renderRecording(state.recording);
  renderMessages(state.messages);
  syncStageContinue();
  syncPrepareStage();
}

function renderRecording(recording) {
  const btn = $("#record-mix-btn");
  const text = $("#record-mix-text");
  const dot = $("#record-mix-dot");
  const stats = $("#record-mix-stats");
  const saveAs = $("#record-save-as-btn");
  const markersBar = $("#record-markers-bar");
  if (!btn || !recording) return;
  const active = Boolean(recording.recording);
  if (text) text.textContent = active ? "Detener" : "Grabar";
  if (dot) dot.classList.toggle("animate-pulse", active);
  btn.classList.toggle("border-apple-red/50", active);
  if (markersBar) {
    markersBar.classList.toggle("hidden", !active);
    markersBar.classList.toggle("inline-flex", active);
  }
  const hasFile = Boolean(recording.output_path);
  if (saveAs) saveAs.classList.toggle("hidden", active || !hasFile);
  if (stats) {
    const kb = Math.round((Number(recording.bytes_written) || 0) / 1024);
    stats.classList.toggle("hidden", !active && !hasFile);
    if (active) {
      stats.textContent = `${formatTime(Number(recording.duration_seconds) || 0)} · ${kb} KB`;
      stats.title = "Grabando en carpeta temporal de la app. Al detener podrás elegir dónde guardarlo.";
    } else if (hasFile) {
      const fileName = String(recording.output_path).split(/[\\/]/).pop();
      stats.textContent = `📁 ${fileName} · ${kb} KB`;
      stats.title = `Clic para abrir carpeta\nAudio: ${recording.output_path}\nSidecar: ${recording.sidecar_path || ""}`;
    }
  }
}

function setText(selector, value) {
  const element = $(selector);
  if (element) element.textContent = value;
}

function profileLabel(profile) {
  return ENERGY_PROFILE_LABELS[profile] || "";
}

function computeAvailableSetMinutes(state) {
  const target = state || appState;
  const slots = target && Array.isArray(target.slots) ? target.slots : [];
  if (!slots.length) return DEFAULT_TARGET_MINUTES;
  const summary = summarizeSet(target);
  const seconds = Number(summary && summary.estimated_duration_seconds) || 0;
  if (seconds <= 0) return DEFAULT_TARGET_MINUTES;
  return Math.max(1, Math.min(MAX_SET_MINUTES, Math.round(seconds / 60)));
}

function collectCamelotCounts(state) {
  const counts = {};
  const target = state || appState;
  const slots = target && Array.isArray(target.slots) ? target.slots : [];
  for (const slot of slots) {
    const k = String(slot.camelot || "").toUpperCase();
    if (k) counts[k] = (counts[k] || 0) + 1;
  }
  const anchorKeys = target && Array.isArray(target.anchor_keys) ? target.anchor_keys : [];
  for (const rawKey of anchorKeys) {
    const k = String(rawKey || "").toUpperCase();
    if (k && !counts[k]) counts[k] = 0;
  }
  return counts;
}

function sortCamelotKeys(keys) {
  return [...keys].sort((left, right) => {
    const leftNum = Number.parseInt(left, 10) || 0;
    const rightNum = Number.parseInt(right, 10) || 0;
    if (leftNum !== rightNum) return leftNum - rightNum;
    return left.slice(-1).localeCompare(right.slice(-1));
  });
}

function scheduleLiveCandidateSearch(delayMs = 0) {
  if (candidateSearchTimer) {
    clearTimeout(candidateSearchTimer);
    candidateSearchTimer = 0;
  }
  if (!organizeDialogOpen) return;
  const hasTracks = Boolean(appState && Array.isArray(appState.slots) && appState.slots.length >= 2);
  const anchor = $("#set-anchor");
  if (!hasTracks || !anchor || !anchor.value || !isValidSetDuration()) return;
  if (!window.pywebview || !window.pywebview.api) return;
  if (delayMs > 0) {
    candidateSearchTimer = setTimeout(() => {
      candidateSearchTimer = 0;
      searchCandidates();
    }, delayMs);
    return;
  }
  searchCandidates();
}

function selectCamelotAnchor(key, triggerSearch = true) {
  const anchorEl = $("#set-anchor");
  if (!anchorEl) return false;
  const normalized = String(key || "").toUpperCase();
  const hasOption = [...anchorEl.options].some((opt) => opt.value === normalized && !opt.disabled);
  if (!hasOption) {
    notify(`Sin pistas en ${normalized}.`, false);
    return false;
  }
  anchorEl.value = normalized;
  renderCamelotWheel(appState);
  resetCandidateDisplay();
  renderSelectionSummary();
  if (triggerSearch && organizeDialogOpen) scheduleLiveCandidateSearch(0);
  return true;
}

function renderSetPlanner(state) {
  const anchor = $("#set-anchor");
  if (!anchor) return;
  const counts = collectCamelotCounts(state);
  const availableKeys = sortCamelotKeys(Object.keys(counts).filter((key) => counts[key] > 0));
  const previous = anchor.value;
  anchor.replaceChildren();
  const placeholder = document.createElement("option");
  placeholder.value = "";
  placeholder.textContent = "Elegí un tono";
  placeholder.disabled = true;
  anchor.append(placeholder);
  for (const key of availableKeys) {
    const option = document.createElement("option");
    option.value = key;
    const note = CAMELOT_NOTES[key] || "";
    option.textContent = `${key}${note ? ` · ${note}` : ""}`;
    anchor.append(option);
  }
  // Sin tono elegido no hay gráficos: el placeholder queda seleccionado.
  anchor.value = availableKeys.includes(previous) ? previous : "";
  anchor.disabled = availableKeys.length === 0;
  if (durationAutoMode && state && Array.isArray(state.slots) && state.slots.length > 0) {
    const autoMinutes = computeAvailableSetMinutes(state);
    targetDurationMinutes = autoMinutes;
    const durationInput = $("#set-duration");
    if (durationInput) durationInput.value = String(autoMinutes);
  }
  renderCamelotWheel(state);
  if (!anchor.value) resetCandidateDisplay();
  updateSetPlanner();
}

function camelotWedgePath(cx, cy, innerR, outerR, startAngle, endAngle) {
  const rad = (deg) => (deg - 90) * Math.PI / 180;
  const x1 = cx + outerR * Math.cos(rad(startAngle));
  const y1 = cy + outerR * Math.sin(rad(startAngle));
  const x2 = cx + outerR * Math.cos(rad(endAngle));
  const y2 = cy + outerR * Math.sin(rad(endAngle));
  const x3 = cx + innerR * Math.cos(rad(endAngle));
  const y3 = cy + innerR * Math.sin(rad(endAngle));
  const x4 = cx + innerR * Math.cos(rad(startAngle));
  const y4 = cy + innerR * Math.sin(rad(startAngle));
  return `M${x1.toFixed(2)},${y1.toFixed(2)} A${outerR},${outerR} 0 0,1 ${x2.toFixed(2)},${y2.toFixed(2)} L${x3.toFixed(2)},${y3.toFixed(2)} A${innerR},${innerR} 0 0,0 ${x4.toFixed(2)},${y4.toFixed(2)} Z`;
}

function renderCamelotWheel(state) {
  const host = $("#camelot-wheel-container");
  if (!host) return;
  const anchorEl = $("#set-anchor");
  const selectedKey = anchorEl && anchorEl.value ? anchorEl.value.toUpperCase() : "";
  const counts = collectCamelotCounts(state);
  const availableKeys = sortCamelotKeys(Object.keys(counts).filter((key) => counts[key] > 0));

  const size = 240;
  const cx = 120;
  const cy = 120;
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", `0 0 ${size} ${size}`);
  svg.setAttribute("class", "camelot-wheel-svg");

  const compatKeys = [];
  const makeWedge = (num, mode, innerR, outerR, labelR) => {
    const key = `${num}${mode}`;
    const startAngle = (num - 1) * 30 - 15;
    const endAngle = startAngle + 30;
    const isAnchor = key === selectedKey;
    const isCompat = Boolean(selectedKey && !isAnchor && camelotCompatible(selectedKey, key));
    if (isCompat) compatKeys.push(key);
    const count = counts[key] || 0;
    const hasTracks = count > 0;
    const note = CAMELOT_NOTES[key] || "";
    const g = document.createElementNS("http://www.w3.org/2000/svg", "g");
    g.setAttribute("role", "button");
    g.setAttribute("tabindex", "0");
    g.setAttribute("aria-pressed", String(isAnchor));
    g.setAttribute("aria-label", `Tono ${key}${note ? ` (${note})` : ""}${count > 0 ? `, ${count} pistas` : ""}`);
    g.setAttribute("class", `camelot-wedge${isAnchor ? " is-anchor" : ""}${isCompat ? " is-compat" : ""}${hasTracks ? " has-tracks" : ""}`);
    g.dataset.camelotKey = key;

    const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
    path.setAttribute("d", camelotWedgePath(cx, cy, innerR, outerR, startAngle + 0.8, endAngle - 0.8));
    const title = document.createElementNS("http://www.w3.org/2000/svg", "title");
    title.textContent = count > 0
      ? `${key}${note ? ` (${note})` : ""} · ${count} pista(s)`
      : (hasTracks ? `${key}${note ? ` (${note})` : ""} · disponible` : `${key}${note ? ` (${note})` : ""} · sin pistas`);
    path.append(title);

    const midRad = ((startAngle + endAngle) / 2 - 90) * Math.PI / 180;
    const tx = cx + labelR * Math.cos(midRad);
    const ty = cy + labelR * Math.sin(midRad);
    const text = document.createElementNS("http://www.w3.org/2000/svg", "text");
    text.setAttribute("x", tx.toFixed(1));
    text.setAttribute("y", (count > 0 ? ty - 3.6 : ty).toFixed(1));
    text.setAttribute("class", "camelot-label");
    text.textContent = key;

    g.append(path, text);
    if (count > 0) {
      const countText = document.createElementNS("http://www.w3.org/2000/svg", "text");
      countText.setAttribute("x", tx.toFixed(1));
      countText.setAttribute("y", (ty + 5.2).toFixed(1));
      countText.setAttribute("class", "camelot-count");
      countText.textContent = String(count);
      g.append(countText);
    }

    const selectHandler = () => {
      selectCamelotAnchor(key, true);
    };
    g.addEventListener("click", selectHandler);
    g.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        selectHandler();
      }
    });
    return g;
  };

  for (let n = 1; n <= 12; n += 1) {
    svg.append(makeWedge(n, "B", 76, 112, 94));
    svg.append(makeWedge(n, "A", 40, 74, 57));
  }

  host.replaceChildren(svg);

  const badge = $("#camelot-active-badge");
  if (badge) badge.textContent = selectedKey ? `Inicio ${selectedKey}` : "Sin tono";
  const hubKey = $("#hub-key");
  if (hubKey) hubKey.textContent = selectedKey || "--";
  const hubNote = $("#hub-note");
  if (hubNote) hubNote.textContent = selectedKey ? (CAMELOT_NOTES[selectedKey] || "") : "--";
  const summary = $("#camelot-compat-summary");
  if (summary) {
    if (!selectedKey) {
      summary.textContent = availableKeys.length ? "Elegí un tono iluminado" : "Sin tonos en la biblioteca";
    } else {
      const compatInLib = compatKeys.filter((k) => (counts[k] || 0) > 0);
      const totalCompatTracks = (counts[selectedKey] || 0) + compatInLib.reduce((acc, k) => acc + (counts[k] || 0), 0);
      summary.textContent = compatInLib.length
        ? `${totalCompatTracks} pistas compatibles`
        : `${counts[selectedKey] || 0} pistas en ${selectedKey}`;
    }
  }
}

function isValidSetDuration() {
  const input = $("#set-duration");
  if (!input) return false;
  const duration = Number(input.value);
  return Number.isInteger(duration) && duration >= 1 && duration <= MAX_SET_MINUTES;
}

function updateDurationPills() {
  const autoBtn = $("#dur-auto-btn");
  if (autoBtn) {
    const autoMinutes = appState && Array.isArray(appState.slots) && appState.slots.length > 0
      ? computeAvailableSetMinutes(appState)
      : null;
    autoBtn.textContent = autoMinutes ? `Auto (${autoMinutes}m)` : "Auto";
  }
  $$(".dur-btn").forEach((pill) => {
    const raw = pill.dataset.duration;
    const active = raw === "auto"
      ? durationAutoMode
      : (!durationAutoMode && Number(raw) === targetDurationMinutes);
    pill.classList.toggle("is-active", active);
    pill.setAttribute("aria-pressed", String(active));
  });
  setText("#prep-duration-target", `/ ${targetDurationMinutes} min`);
}

function updateProfileButtons() {
  $$(".energy-mode-btn").forEach((button) => {
    const active = button.dataset.energyMode === activeEnergyProfile;
    button.classList.toggle("is-active", active);
    button.setAttribute("aria-pressed", String(active));
  });
  $$(".modal-mode-btn").forEach((button) => {
    const active = button.dataset.modalMode === activeEnergyProfile;
    button.classList.toggle("is-active", active);
    button.setAttribute("aria-pressed", String(active));
  });
  setText("#energy-mode-label", profileLabel(activeEnergyProfile));
}

function updateSetPlanner() {
  const durationInput = $("#set-duration");
  const durationValid = isValidSetDuration();
  if (durationInput) durationInput.setAttribute("aria-invalid", String(!durationValid));
  const error = $("#set-duration-error");
  if (error) error.hidden = durationValid;
  const anchor = $("#set-anchor");
  const hasTracks = Boolean(appState && appState.slots.length >= 2);
  const hint = $("#organize-hint");
  if (hint) hint.hidden = !appState || hasTracks;
  const generate = $("#generate-candidates");
  if (generate) {
    generate.disabled =
      candidateSearchRunning
      || !hasTracks
      || !durationValid
      || !anchor
      || !anchor.value
      || !profileLabel(activeEnergyProfile);
  }
  updateDurationPills();
  updateProfileButtons();
  renderOrganizeContext();
}

function applyDurationPreset(rawDuration) {
  if (rawDuration === "auto") {
    durationAutoMode = true;
    targetDurationMinutes = computeAvailableSetMinutes(appState);
  } else {
    const duration = Number(rawDuration);
    if (!Number.isInteger(duration) || duration < 1 || duration > MAX_SET_MINUTES) return;
    durationAutoMode = false;
    targetDurationMinutes = duration;
  }
  const input = $("#set-duration");
  if (input) input.value = String(targetDurationMinutes);
  updateSetPlanner();
  renderOrganizeContext();
  renderSelectionSummary();
  if (appState) renderPrepareSummary(appState);
  if (organizeDialogOpen) scheduleLiveCandidateSearch(0);
}

function syncDurationFromInput() {
  const input = $("#set-duration");
  if (!input) return;
  const duration = Number(input.value);
  durationAutoMode = false;
  if (isValidSetDuration()) targetDurationMinutes = duration;
  updateSetPlanner();
  renderOrganizeContext();
  renderSelectionSummary();
  if (appState) renderPrepareSummary(appState);
  if (organizeDialogOpen && isValidSetDuration()) scheduleLiveCandidateSearch(220);
}

function selectEnergyProfile(profile, openModal) {
  if (!profileLabel(profile)) return;
  activeEnergyProfile = profile;
  updateSetPlanner();
  if (!openModal) {
    if (organizeDialogOpen) scheduleLiveCandidateSearch(0);
    return;
  }
  resetCandidateDisplay();
  openOrganizeDialog();
}

function resetCandidateDisplay() {
  candidateSearchId = null;
  const results = $("#candidate-results");
  if (results) results.replaceChildren();
  const status = $("#candidate-status");
  if (status) status.textContent = "";
  const more = $("#candidate-more");
  if (more) more.classList.add("hidden");
  updateCandidateEmptyState();
  clearCandidateSelection();
  updateSetPlanner();
  renderOrganizeContext();
}

// Etapa 3: contexto del panel, etiquetas de tarjeta y selección de propuesta.
const CAMELOT_NOTES = {
  "1A": "A♭m", "2A": "E♭m", "3A": "B♭m", "4A": "Fm", "5A": "Cm", "6A": "Gm",
  "7A": "Dm", "8A": "Am", "9A": "Em", "10A": "Bm", "11A": "F♯m", "12A": "D♭m",
  "1B": "B", "2B": "F♯", "3B": "D♭", "4B": "A♭", "5B": "E♭", "6B": "B♭",
  "7B": "F", "8B": "C", "9B": "G", "10B": "D", "11B": "A", "12B": "E",
};

// «8A, 8A, 8B, 9B» → «8A → 8B → 9B» (la ruta se lee por tono, no por pista).
function dedupeCamelotKeys(keys) {
  if (!Array.isArray(keys)) return [];
  const route = [];
  for (const key of keys) {
    if (route[route.length - 1] !== key) route.push(key);
  }
  return route;
}

function directionChanges(values, threshold) {
  const directions = [];
  for (let index = 1; index < values.length; index += 1) {
    const delta = values[index] - values[index - 1];
    if (Math.abs(delta) < threshold) continue;
    const direction = delta > 0 ? 1 : -1;
    if (directions[directions.length - 1] !== direction) directions.push(direction);
  }
  return directions;
}

// Etiqueta de la curva real de la propuesta (nombres del mockup).
function curveLabel(energies) {
  if (!Array.isArray(energies) || energies.length < 2) return "Progresión libre";
  const first = energies[0];
  const last = energies[energies.length - 1];
  const max = Math.max(...energies);
  const min = Math.min(...energies);
  const directions = directionChanges(energies, 0.05);
  const peakAtEnd = energies.indexOf(max) === energies.length - 1;
  if (directions[0] === 1 && directions[1] === -1 && directions[2] === 1) {
    return "Doble Ola";
  }
  if (max - min < 0.08) return last >= 0.6 ? "Groove Sostenido" : "Energía constante";
  if (!peakAtEnd && last < max - 0.08) return "Impacto Clímax";
  if (last - first >= 0.05) return "Ascenso Progresivo";
  if (first >= max - 0.08) return "Groove Sostenido";
  return "Progresión libre";
}

// Confianza 0–100: media del score de energía medido; si no hay score,
// se usa la energía media de la propuesta como respaldo.
function candidateConfidence(candidate) {
  const scores = (candidate.slots || [])
    .map((slot) => (slot.energy_score ? slot.energy_score.energy_score : null))
    .filter((value) => typeof value === "number" && Number.isFinite(value));
  const source = scores.length
    ? scores.reduce((sum, value) => sum + value, 0) / scores.length
    : candidate.average_energy;
  if (typeof source !== "number" || !Number.isFinite(source)) return null;
  return Math.round(Math.max(0, Math.min(1, source)) * 100);
}

function updateCandidateEmptyState() {
  const empty = $("#candidate-empty");
  if (!empty) return;
  const results = $("#candidate-results");
  const count = results ? results.children.length : 0;
  empty.classList.toggle("hidden", count > 0);
  if (count > 0) return;
  const title = $("#candidate-empty-title");
  const text = $("#candidate-empty-text");
  const slots = appState && Array.isArray(appState.slots) ? appState.slots : [];
  const anchor = $("#set-anchor");
  const hasAnchor = Boolean(anchor && anchor.value);
  if (slots.length < 2) {
    if (title) title.textContent = "Sin pistas";
    if (text) text.textContent = "Importá al menos 2 pistas.";
  } else if (!hasAnchor) {
    if (title) title.textContent = "Elegí un tono inicial";
    if (text) text.textContent = "Tocá un tono iluminado en la rueda.";
  } else {
    if (title) title.textContent = "Sin combinaciones";
    if (text) text.textContent = "Probá otra duración o estrategia.";
  }
}

function selectedCandidateCard() {
  const results = $("#candidate-results");
  if (!results) return null;
  return $$(".candidate-card.is-selected", results)[0] || null;
}

function clearCandidateSelection() {
  const results = $("#candidate-results");
  if (results) {
    for (const card of $$(".candidate-card", results)) {
      card.classList.remove("is-selected");
      card.setAttribute("aria-checked", "false");
    }
  }
  updateCandidateApply();
  renderSelectionSummary();
}

function selectCandidateCard(card) {
  if (!card) return;
  const results = $("#candidate-results");
  if (!results) return;
  for (const other of $$(".candidate-card", results)) {
    const on = other === card;
    other.classList.toggle("is-selected", on);
    other.setAttribute("aria-checked", String(on));
  }
  updateCandidateApply();
  renderSelectionSummary();
}

function updateCandidateApply() {
  const apply = $("#candidate-apply");
  if (apply) apply.disabled = !selectedCandidateCard();
}

function renderSelectionSummary() {
  const summary = $("#selection-summary");
  if (!summary) return;
  const card = selectedCandidateCard();
  const anchor = $("#set-anchor");
  const key = anchor && anchor.value ? anchor.value : "";
  const note = key ? CAMELOT_NOTES[key] || "" : "";
  if (!card) {
    summary.textContent = key
      ? `${targetDurationMinutes} min · Inicio ${key}${note ? ` (${note})` : ""}`
      : `${targetDurationMinutes} min · Sin tono`;
    return;
  }
  const label = card.dataset.curveLabel || "";
  const route = card.dataset.route || "";
  summary.textContent =
    `${targetDurationMinutes} min · Inicio ${key}${note ? ` (${note})` : ""} · ${label} (${route})`;
}

function renderOrganizeContext() {
  const context = $("#organize-context");
  if (!context) return;
  const slots = appState && Array.isArray(appState.slots) ? appState.slots : [];
  const name = (appState && appState.set_name) || DEFAULT_SET_NAME;
  context.textContent = slots.length
    ? `${name} · ${slots.length} pistas · ${targetDurationMinutes} min`
    : `${name} · Sin pistas`;
}

async function applySelectedCandidate() {
  const card = selectedCandidateCard();
  if (!card) return;
  const state = await invoke(
    "select_set_candidate",
    card.dataset.searchId,
    card.dataset.candidateId,
  );
  if (!state) return;
  renderCandidatePreview(null);
  closeOrganizeDialog();
  switchTab("mix");
  notify("Combinación aplicada. Sesión de DJ lista.");
}

function renderCandidateCard(candidate, searchId, rank) {
  const card = document.createElement("article");
  card.className = "candidate-card";
  card.dataset.searchId = searchId;
  card.dataset.candidateId = candidate.candidate_id;
  card.setAttribute("role", "radio");
  card.setAttribute("aria-checked", "false");
  card.tabIndex = 0;

  const energies = candidate.slots.map((slot) => slot.energy);
  const label = curveLabel(energies);
  const route = dedupeCamelotKeys(candidate.key_progression).join(" → ");
  const confidence = candidateConfidence(candidate);
  card.dataset.curveLabel = label;
  card.dataset.route = route;
  card.setAttribute(
    "aria-label",
    `Propuesta ${String(rank).padStart(2, "0")} · ${label} · ruta ${route || "sin ruta"}`,
  );
  card.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" && event.key !== " ") return;
    event.preventDefault();
    selectCandidateCard(card);
  });

  const heading = document.createElement("header");
  heading.className = "candidate-head";
  const headLeft = document.createElement("div");
  headLeft.className = "candidate-head-left";
  const rankLabel = document.createElement("span");
  rankLabel.className = "candidate-index-badge";
  rankLabel.textContent = String(rank).padStart(2, "0");
  const curveName = document.createElement("span");
  curveName.className = "candidate-curve-label";
  curveName.textContent = label;
  headLeft.append(rankLabel, curveName);

  const headRight = document.createElement("div");
  headRight.className = "candidate-head-right";
  const routeLabel = document.createElement("span");
  routeLabel.className = "candidate-route";
  routeLabel.textContent = route || "—";
  const confidenceLabel = document.createElement("span");
  confidenceLabel.className = "candidate-confidence";
  if (confidence === null) {
    confidenceLabel.textContent = "—";
  } else {
    if (confidence < 60) confidenceLabel.classList.add("is-low");
    else if (confidence < 80) confidenceLabel.classList.add("is-mid");
    confidenceLabel.textContent = `${confidence}%`;
  }
  headRight.append(routeLabel, confidenceLabel);
  heading.append(headLeft, headRight);

  const duration = document.createElement("div");
  duration.className = "candidate-duration";
  const durationValue = document.createElement("strong");
  durationValue.textContent = formatTime(candidate.duration_seconds);
  duration.append(durationValue);

  const previewButton = document.createElement("button");
  previewButton.type = "button";
  previewButton.className = "candidate-play-button";
  previewButton.dataset.action = "candidate-play";
  previewButton.dataset.searchId = searchId;
  previewButton.dataset.candidateId = candidate.candidate_id;
  previewButton.setAttribute("aria-label", `Preescuchar propuesta ${String(rank).padStart(2, "0")}`);
  const previewIcon = document.createElement("span");
  previewIcon.className = "material-symbols-outlined";
  previewIcon.setAttribute("aria-hidden", "true");
  previewIcon.textContent = "play_arrow";
  const previewLabel = document.createElement("span");
  previewLabel.textContent = "Preescuchar";
  previewButton.append(previewIcon, previewLabel);
  const headingActions = document.createElement("div");
  headingActions.className = "candidate-heading-actions";
  headingActions.append(duration, previewButton);

  const figure = document.createElement("figure");
  figure.className = "candidate-chart";
  const graph = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  graph.setAttribute("viewBox", "0 0 280 112");
  graph.setAttribute("role", "img");
  graph.setAttribute(
    "aria-label",
    `Curva de energía de ${candidate.slots.length} pistas; haz clic para buscar en la preescucha`,
  );
  const plot = { left: 30, right: 272, top: 10, bottom: 78 };
  const plotHeight = plot.bottom - plot.top;
  const plotWidth = plot.right - plot.left;
  const durations = candidate.slots.map(
    (slot) => slot.duration_beats * 60 / slot.bpm,
  );
  const totalDuration = durations.reduce((sum, durationSeconds) => sum + durationSeconds, 0);
  card.dataset.previewDuration = String(totalDuration);
  let elapsed = 0;
  const points = candidate.slots.map((slot, index) => {
    const x = plot.left + (elapsed + durations[index] / 2) / totalDuration * plotWidth;
    elapsed += durations[index];
    return {
      x,
      y: plot.bottom - Math.max(0, Math.min(1, slot.energy)) * plotHeight,
      slot,
      index,
    };
  });

  const createSvgElement = (name, attributes, text) => {
    const element = document.createElementNS("http://www.w3.org/2000/svg", name);
    for (const [attribute, value] of Object.entries(attributes)) {
      element.setAttribute(attribute, String(value));
    }
    if (text) element.textContent = text;
    return element;
  };
  for (const level of [1, 0.5, 0]) {
    const y = plot.bottom - level * plotHeight;
    graph.append(
      createSvgElement("line", {
        x1: plot.left + 12,
        x2: plot.right,
        y1: y,
        y2: y,
        class: "candidate-grid-line",
      }),
    );
  }
  const curve = [
    { x: plot.left, y: points[0].y },
    ...points,
    { x: plot.right, y: points[points.length - 1].y },
  ];
  const linePath = curve.map((point, index) =>
    `${index === 0 ? "M" : "L"}${point.x.toFixed(1)},${point.y.toFixed(1)}`
  ).join(" ");
  const areaPath = `${linePath} L${plot.right},${plot.bottom} L${plot.left},${plot.bottom} Z`;
  graph.append(
    createSvgElement("path", { d: areaPath, class: "candidate-chart-area" }),
    createSvgElement("path", { d: linePath, class: "candidate-chart-line" }),
  );
  for (const point of points) {
    const marker = createSvgElement("circle", {
      cx: point.x.toFixed(1),
      cy: point.y.toFixed(1),
      r: 3.4,
      class: "candidate-chart-point",
    });
    marker.append(
      createSvgElement(
        "title",
        {},
        `${String(point.index + 1).padStart(2, "0")} · ${displayTitle(point.slot)} · energía ${point.slot.energy.toFixed(2)}`,
      ),
    );
    graph.append(marker);
    if (points.length <= 10) {
      graph.append(
        createSvgElement(
          "text",
          { x: point.x.toFixed(1), y: 93, class: "candidate-point-index" },
          String(point.index + 1).padStart(2, "0"),
        ),
      );
    }
  }
  const playhead = createSvgElement("line", {
    x1: plot.left,
    x2: plot.left,
    y1: plot.top,
    y2: plot.bottom,
    class: "candidate-playhead",
    visibility: "hidden",
  });
  const playheadDot = createSvgElement("circle", {
    cx: plot.left,
    cy: points[0].y,
    r: 4.5,
    class: "candidate-playhead-dot",
    visibility: "hidden",
  });
  graph.dataset.action = "candidate-timeline";
  graph.dataset.searchId = searchId;
  graph.dataset.candidateId = candidate.candidate_id;
  graph.append(playhead, playheadDot);
  const previewControls = document.createElement("div");
  previewControls.className = "candidate-preview-controls";
  const previewStatus = document.createElement("div");
  previewStatus.className = "candidate-preview-status";
  const previewTrack = document.createElement("span");
  previewTrack.className = "candidate-preview-track";
  previewTrack.textContent = "Preescucha";
  const previewTime = document.createElement("span");
  previewTime.className = "candidate-preview-time";
  previewTime.textContent = `00:00 / ${formatTime(totalDuration)}`;
  previewStatus.append(previewTrack, previewTime);
  const seek = document.createElement("input");
  seek.className = "candidate-seek";
  seek.type = "range";
  seek.min = "0";
  seek.max = String(totalDuration);
  seek.step = "0.1";
  seek.value = "0";
  seek.dataset.action = "candidate-seek";
  seek.dataset.searchId = searchId;
  seek.dataset.candidateId = candidate.candidate_id;
  seek.setAttribute(
    "aria-label",
    `Navegar la preescucha secuencial de la propuesta ${String(rank).padStart(2, "0")}`,
  );
  previewControls.append(previewStatus, seek);
  figure.append(graph, previewControls);

  const trackDetails = document.createElement("details");
  trackDetails.className = "candidate-track-details";
  const trackSummary = document.createElement("summary");
  trackSummary.textContent = `Pistas (${candidate.slots.length})`;
  const trackList = document.createElement("ol");
  let trackStart = 0;
  candidate.slots.forEach((slot, index) => {
    const item = document.createElement("li");
    item.dataset.startSeconds = String(trackStart);
    item.dataset.durationSeconds = String(durations[index]);
    const number = document.createElement("span");
    number.className = "candidate-track-number";
    number.textContent = String(index + 1).padStart(2, "0");
    const trackTitle = document.createElement("span");
    trackTitle.className = "candidate-track-title";
    trackTitle.textContent = displayTitle(slot);
    const energy = document.createElement("span");
    energy.className = "candidate-track-energy";
    energy.textContent = slot.energy.toFixed(2);
    item.append(number, trackTitle, energy);
    trackList.append(item);
    trackStart += durations[index];
  });
  trackDetails.append(trackSummary, trackList);
  card.append(heading, headingActions, figure, trackDetails);
  return card;
}

function renderCandidateBatch(batch, append) {
  candidateSearchId = batch.search_id;
  const results = $("#candidate-results");
  if (!append) {
    results.replaceChildren();
    clearCandidateSelection();
  }
  for (const candidate of batch.candidates) {
    results.append(
      renderCandidateCard(candidate, batch.search_id, results.children.length + 1),
    );
  }
  updateCandidateEmptyState();
  const count = batch.candidates.length;
  const resultCount = results.children.length;
  let status = "Buscando…";
  if (resultCount > 0) status = `${resultCount} propuestas`;
  else if (batch.complete) status = "Sin resultados";
  $("#candidate-status").textContent = status;
  const more = $("#candidate-more");
  more.textContent = count < batch.requested_count && !batch.complete
    ? "Seguir buscando"
    : "Mostrar 2 más";
  more.classList.toggle("hidden", batch.complete);
}

function updateCandidatePreviewCard(card, elapsedSeconds, trackIndex, playing, active) {
  const duration = Number(card.dataset.previewDuration);
  const elapsed = Math.max(0, Math.min(duration, elapsedSeconds));
  const seek = card.querySelector(".candidate-seek");
  if (seek && seek.dataset.dragging !== "true") {
    seek.value = String(elapsed);
  }
  const time = card.querySelector(".candidate-preview-time");
  time.textContent = `${formatTime(elapsed)} / ${formatTime(duration)}`;
  const trackItems = [...card.querySelectorAll(".candidate-track-details li")];
  const activeItem = Number.isInteger(trackIndex)
    ? trackItems[trackIndex]
    : trackItems.find((item, index) => {
      const start = Number(item.dataset.startSeconds);
      const trackDuration = Number(item.dataset.durationSeconds);
      return elapsed < start + trackDuration || index === trackItems.length - 1;
    });
  const activeIndex = activeItem ? trackItems.indexOf(activeItem) : -1;
  for (const [index, item] of trackItems.entries()) {
    item.classList.toggle("candidate-track-active", active && index === activeIndex);
  }
  card.querySelector(".candidate-preview-track").textContent = activeItem && active
    ? `${String(activeIndex + 1).padStart(2, "0")} · ${activeItem.querySelector(".candidate-track-title").textContent}`
    : "Preescucha";

  const button = card.querySelector(".candidate-play-button");
  button.querySelector(".material-symbols-outlined").textContent = playing
    ? "pause"
    : "play_arrow";
  button.querySelector("span:last-child").textContent = playing ? "Pausar" : "Preescuchar";
  const rankBadge = card.querySelector(".candidate-index-badge") || card.querySelector(".candidate-rank");
  const rankText = rankBadge ? rankBadge.textContent : "propuesta";
  button.setAttribute(
    "aria-label",
    `${playing ? "Pausar" : "Preescuchar"} ${String(rankText).toLowerCase()}`,
  );
  button.setAttribute("aria-pressed", String(playing));

  card.dataset.previewActive = String(active);
  card.dataset.previewPlaying = String(playing);
  const graph = card.querySelector(".candidate-chart svg");
  const playhead = graph.querySelector(".candidate-playhead");
  const dot = graph.querySelector(".candidate-playhead-dot");
  const points = [...graph.querySelectorAll(".candidate-chart-point")];
  const plot = { left: 30, right: 272, top: 10, bottom: 78 };
  const ratio = duration > 0 ? elapsed / duration : 0;
  const x = plot.left + ratio * (plot.right - plot.left);
  let y = points[0] ? Number(points[0].getAttribute("cy")) : plot.bottom;
  for (let index = 0; index < points.length - 1; index += 1) {
    const left = points[index];
    const right = points[index + 1];
    const leftX = Number(left.getAttribute("cx"));
    const rightX = Number(right.getAttribute("cx"));
    if (x <= rightX) {
      const leftY = Number(left.getAttribute("cy"));
      const rightY = Number(right.getAttribute("cy"));
      const segmentRatio = Math.max(0, Math.min(1, (x - leftX) / (rightX - leftX)));
      y = leftY + (rightY - leftY) * segmentRatio;
      break;
    }
    y = Number(right.getAttribute("cy"));
  }
  playhead.setAttribute("x1", x.toFixed(1));
  playhead.setAttribute("x2", x.toFixed(1));
  dot.setAttribute("cx", x.toFixed(1));
  dot.setAttribute("cy", y.toFixed(1));
  playhead.setAttribute("visibility", active ? "visible" : "hidden");
  dot.setAttribute("visibility", active ? "visible" : "hidden");
}

function renderCandidatePreview(preview) {
  for (const card of $$(".candidate-card")) {
    if (card.dataset.previewPending === "true") continue;
    const isActive = Boolean(
      preview
      && card.dataset.searchId === preview.search_id
      && card.dataset.candidateId === preview.candidate_id,
    );
    card.dataset.previewPending = "false";
    updateCandidatePreviewCard(
      card,
      isActive ? preview.elapsed_seconds : 0,
      isActive ? preview.track_index : null,
      isActive && preview.playing,
      isActive,
    );
  }
}

async function searchCandidates() {
  if (!isValidSetDuration()) {
    notify(`La duración debe ser un número entero entre 1 y ${MAX_SET_MINUTES} minutos.`, true);
    return;
  }
  const duration = Number($("#set-duration").value);
  const anchorEl = $("#set-anchor");
  const anchorKey = anchorEl ? anchorEl.value : "";
  if (!anchorKey) return;
  const seq = ++candidateSearchSeq;
  targetDurationMinutes = duration;
  resetCandidateDisplay();
  const statusEl = $("#candidate-status");
  if (statusEl) {
    statusEl.textContent = `Buscando ${anchorKey} · ${duration} min…`;
  }
  candidateSearchRunning = true;
  updateSetPlanner();
  const batch = await invoke(
    "search_set_candidates",
    duration,
    anchorKey,
    activeEnergyProfile,
  );
  if (seq !== candidateSearchSeq) return;
  candidateSearchRunning = false;
  if (batch) {
    renderCandidateBatch(batch, false);
    renderSelectionSummary();
  }
  updateSetPlanner();
  if (appState) renderPrepareSummary(appState);
}

async function searchMoreCandidates() {
  if (!candidateSearchId) return;
  const button = $("#candidate-more");
  button.disabled = true;
  const batch = await invoke("more_set_candidates", candidateSearchId);
  if (batch) renderCandidateBatch(batch, true);
  button.disabled = false;
}

function renderMessages(messages) {
  if (Array.isArray(messages)) {
    for (const message of messages) notify(message, true);
  }
}

function getPair(state) {
  return state.selected_pair || [null, null];
}

function renderHeader(state) {
  const total = state.slots.length;
  const approved = state.approved_count;
  const selected = getPair(state);
  const playback = state.playback || {};
  const activeChannels = CHANNELS.filter(
    (channel) => playback[channel] && playback[channel].playing,
  );
  const activeChannel = activeChannels[0] || "A";
  const activeSlot = activeChannel === "B" ? selected[1] : selected[0];
  const activePosition = playback[activeChannel]
    ? Number(playback[activeChannel].position_beats) || 0
    : 0;
  const phase = activeSlot && activeSlot.duration_beats
    ? Math.min(100, Math.max(0, activePosition / activeSlot.duration_beats * 100))
    : 0;
  setText("#master-bpm", activeSlot ? activeSlot.bpm.toFixed(1) : "--.--");
  setText("#phase-readout", activeSlot ? `${phase.toFixed(1)}%` : "--.-%");
  setText("#gate-status", `${approved}/${total}`);
  const gateStatus = $("#gate-status");
  if (gateStatus) gateStatus.classList.toggle("is-ready", state.gate_ready);

  const automix = state.automix || {};
  const automixActive = Boolean(automix.playing);
  const dualPlayBtn = $("#dual-play-btn");
  if (dualPlayBtn) dualPlayBtn.disabled = total === 0;

  const dualPlayerStatus = $("#dual-player-status");
  if (dualPlayerStatus) {
    if (automixActive) {
      const current = Number(automix.current_index);
      const next = current + 1 < total ? current + 1 : null;
      const currentLabel = `Pista ${String(current + 1).padStart(2, "0")}/${String(total).padStart(2, "0")}`;
      dualPlayerStatus.textContent = automix.transitioning && next !== null
        ? `Mezcla automática · transición ${String(current + 1).padStart(2, "0")}→${String(next + 1).padStart(2, "0")}`
        : `Mezcla automática · ${currentLabel}`;
    } else if (activeChannels.length === 2) dualPlayerStatus.textContent = "A + B en reproducción";
    else if (activeChannels.length === 1) dualPlayerStatus.textContent = `Deck ${activeChannel} en reproducción`;
    else if (selected[0] && selected[1]) dualPlayerStatus.textContent = "A y B listos para mezclar";
    else if (selected[0]) dualPlayerStatus.textContent = "Deck A listo · sin siguiente pista";
    else dualPlayerStatus.textContent = "Sin pistas en cabina";
  }
  for (const selector of ["#gate-badge", "#live-gate-badge"]) {
    const badge = $(selector);
    if (badge) badge.classList.toggle("hidden", !state.gate_ready);
  }
  setText("#dual-play-icon", automixActive ? "stop" : "play_arrow");
  setText("#dual-play-text", automixActive ? "Detener mezcla" : "Mezcla automática");
  if (dualPlayBtn) {
    dualPlayBtn.title = automixActive
      ? "Detiene la mezcla automática y devuelve el control manual de los decks"
      : "Reproduce el set con transiciones automáticas por compás";
  }
}

function gateNoticeMessage(state) {
  const total = state.slots.length;
  const pending = state.pending_count;
  if (total === 0) {
    return "El set está vacío. Importa al menos 2 pistas en Preparar para habilitar la mezcla automática y el render final.";
  }
  if (pending > 0) {
    const label = pending === 1 ? "pista pendiente" : "pistas pendientes";
    return `Fase 1 incompleta: ${pending} ${label} (${state.approved_count}/${total}). Puedes preescuchar y ajustar la cabina; aprueba el 100 % para habilitar el render final.`;
  }
  return "Necesitas al menos 2 pistas aprobadas para el render final. La cabina permite preescuchar y ajustar la mezcla.";
}

function renderGateNotice(state) {
  const ready = Boolean(state.gate_ready);
  const notice = $("#gate-notice");
  if (notice) {
    notice.classList.toggle("hidden", ready);
    notice.classList.toggle("inline-flex", !ready);
  }
  if (!ready) {
    const total = Array.isArray(state.slots) ? state.slots.length : 0;
    const approved = Number(state.approved_count) || 0;
    const pending = Math.max(0, total - approved);
    setText(
      "#gate-notice-text",
      total < 2 ? "Fase 1 · sin set" : `Fase 1 · ${pending} pend.`,
    );
    if (notice) notice.title = gateNoticeMessage(state);
  }
  setText("#mixer-status-text", ready ? "EN VIVO" : "PREESCUCHA");
  const mixerDot = $("#mixer-status-dot");
  if (mixerDot) {
    mixerDot.classList.toggle("bg-apple-green", ready);
    mixerDot.classList.toggle("bg-apple-blue", !ready);
  }
}

function deckSignatureOf(state) {
  const automix = state.automix || {};
  return [
    automix.playing ? 1 : 0,
    automix.current_index ?? "",
    automix.channel_a_index ?? "",
    automix.channel_b_index ?? "",
    state.selected_index ?? "",
  ].join("|");
}

function renderAutomix(state) {
  const automix = state.automix || { playing: false };
  const active = Boolean(automix.playing);
  if (active && automix.mix) {
    for (const channel of CHANNELS) {
      const mix = automix.mix[channel];
      if (!mix) continue;
      controls[channel].fader = Number(mix.fader);
      controls[channel].low = Number(mix.low);
      controls[channel].mid = Number(mix.mid);
      controls[channel].high = Number(mix.high);
      renderMixValues(channel);
    }
  } else if (!active) {
    // Sincronizar con el estado manual al detener automix
    CHANNELS.forEach(renderMixValues);
  }
  $$("#mix-view input[data-channel]").forEach((input) => {
    input.disabled = active;
    input.title = active
      ? "Mezcla automática activa: detenla para ajustar el mezclador manualmente"
      : "";
  });
}

function waveSignature(slot, pairedSlot, channel) {
  if (!slot || !Array.isArray(slot.envelope) || slot.envelope.length === 0 || !slot.duration_beats) {
    return "";
  }
  const segments = Array.isArray(slot.segments)
    ? slot.segments.map((segment) => `${segment.kind}:${segment.start_beat}:${segment.end_beat}`).join(",")
    : "";
  let envelopeSum = 0;
  for (const value of slot.envelope) envelopeSum += Number(value) || 0;
  const markerSource = channel === "A" ? pairedSlot : slot;
  const markerKey = markerSource
    ? `${markerSource.mix_in_beat ?? ""}:${markerSource.mix_out_start_beat ?? ""}:${markerSource.mix_out_end_beat ?? ""}:${markerSource.break_stop_bar ?? ""}`
    : "";
  return [
    slot.index,
    slot.path,
    slot.duration_beats,
    slot.entry_beat,
    slot.exit_beat,
    segments,
    slot.envelope.length,
    envelopeSum.toFixed(3),
    markerKey,
  ].join("|");
}

function renderWaveforms(state) {
  const pair = getPair(state);
  CHANNELS.forEach((ch, idx) => {
    const slot = pair[idx];
    const pairedSlot = pair[idx === 0 ? 1 : 0];
    playbackView[ch].slot = slot;
    const signature = waveSignature(slot, pairedSlot, ch);
    if (signature !== channelWaveSignatures[ch]) {
      drawWave(ch, slot);
      renderComposition(ch, slot);
      channelWaveSignatures[ch] = signature;
    } else {
      renderPhraseOverlay(ch);
      renderWaveMarkers(ch);
    }
  });
  renderRuler(state);
}

function updateWavePlayhead(channel, slot, positionBeats) {
  const playhead = $(`#playhead-${channel.toLowerCase()}`);
  if (!playhead) return;
  if (!slot || !slot.duration_beats) {
    playhead.style.display = "none";
    return;
  }
  playhead.style.display = "block";
  playhead.style.left = `${(clamp01(positionBeats / slot.duration_beats) * 100).toFixed(2)}%`;
}

function renderWaveMarkers(channel) {
  const view = playbackView[channel];
  const { slot, markers } = view;
  if (!markers) return;
  if (!slot || !slot.duration_beats) {
    markers.innerHTML = "";
    return;
  }
  const pair = getPair(appState || { slots: [] });
  const slotB = pair[1];
  const anchors = deckAnchors(pair);
  const markersList = [];
  if (channel === "A" && slotB) {
    if (anchors.A.mixOutBeat !== null) {
      markersList.push({ beat: anchors.A.mixOutBeat, label: "MIX OUT", cls: "bg-apple-greenSoft text-apple-green border-apple-green/30" });
    }
    if (anchors.A.breakBeat !== null) {
      markersList.push({ beat: anchors.A.breakBeat, label: "BRK", cls: "bg-apple-amberSoft text-apple-amber border-apple-amber/30" });
    }
  }
  if (channel === "B") {
    if (anchors.B.mixInBeat !== null) {
      markersList.push({ beat: anchors.B.mixInBeat, label: "MIX IN", cls: "bg-apple-blueSoft text-apple-blueText border-apple-blue/30" });
    }
    if (anchors.B.breakBeat !== null) {
      markersList.push({ beat: anchors.B.breakBeat, label: "BRK", cls: "bg-apple-amberSoft text-apple-amber border-apple-amber/30" });
    }
  }

  const range = (typeof getWindowRange === "function") ? getWindowRange(slot, channel) : { startBeat: 0, endBeat: slot.duration_beats };
  const startBeat = Number(range.startBeat || 0);
  const endBeat = Number(range.endBeat || slot.duration_beats);
  const span = Math.max(1, endBeat - startBeat);

  markers.innerHTML = markersList.map((mkr) => {
    const pct = ((Number(mkr.beat) - startBeat) / span) * 100;
    const clampedPct = clamp(pct, 8, 92);
    const transform = "translateX(-50%)";
    const laneOffset = channel === "A" ? "top:14px" : "bottom:14px";
    return `<span class="wave-region-marker absolute px-1 py-0.5 rounded border text-[9px] font-mono whitespace-nowrap ${mkr.cls}" style="left:${clampedPct}%;${laneOffset};transform:${transform}" data-pct="${pct.toFixed(1)}">${mkr.label}</span>`;
  }).join("");
}

function segmentTone(channel, kind) {
  if (kind === "intro" || kind === "outro") return "bg-apple-surface text-apple-secondary";
  if (channel === "A") {
    return kind === "breakdown"
      ? "bg-apple-amberSoft text-apple-amber"
      : "bg-apple-blueSoft text-apple-blueText";
  }
  return kind === "breakdown"
    ? "bg-apple-blueSoft text-apple-blueText"
    : "bg-apple-amberSoft text-apple-amber";
}

function renderOverview(channel, slot) {
  const suffix = channel.toLowerCase();
  const svg = $(`#overview-${suffix}`);
  const markers = $(`#overview-markers-${suffix}`);
  if (!svg) return;
  if (!slot || !Array.isArray(slot.envelope) || !slot.envelope.length) {
    svg.replaceChildren();
    if (markers) markers.innerHTML = "";
    return;
  }
  const width = 1000;
  const height = 28;
  const path = buildOverviewHalfWavePath(slot.envelope, width, height);
  const gradId = `ov-grad-${suffix}`;
  const grid = [];
  for (let beat = 0; beat <= slot.duration_beats; beat += 16) {
    const x = ((beat / slot.duration_beats) * width).toFixed(1);
    grid.push(`<line x1="${x}" y1="0" x2="${x}" y2="${height}" stroke="rgba(255,255,255,0.08)"></line>`);
  }
  svg.innerHTML = `<defs><linearGradient id="${gradId}" x1="0" y1="1" x2="0" y2="0"><stop offset="0%" stop-color="#1E4DB7"/><stop offset="55%" stop-color="#299EF5"/><stop offset="100%" stop-color="#7EE8FF"/></linearGradient></defs><rect width="${width}" height="${height}" fill="#000000"></rect><g>${grid.join("")}</g><path d="${path}" fill="url(#${gradId})" fill-opacity="0.92"></path><line x1="0" y1="${height - 1}" x2="${width}" y2="${height - 1}" stroke="rgba(255,255,255,0.20)"></line>`;
  if (!markers) return;
  const pair = getPair(appState || { slots: [] });
  const slotB = pair[1];
  const anchors = deckAnchors(pair);
  const items = [];
  if (channel === "A" && slotB) {
    if (anchors.A.mixOutBeat !== null) {
      items.push({ beat: anchors.A.mixOutBeat, label: "MIX OUT", cls: "bg-apple-greenSoft text-apple-green border-apple-green/30", priority: 0 });
    }
    if (anchors.A.breakBeat !== null) {
      items.push({ beat: anchors.A.breakBeat, label: "BRK", cls: "bg-apple-amberSoft text-apple-amber border-apple-amber/30", priority: 1 });
    }
  }
  if (channel === "B") {
    if (anchors.B.mixInBeat !== null) {
      items.push({ beat: anchors.B.mixInBeat, label: "MIX IN", cls: "bg-apple-blueSoft text-apple-blueText border-apple-blue/30", priority: 0 });
    }
    if (anchors.B.breakBeat !== null) {
      items.push({ beat: anchors.B.breakBeat, label: "BRK", cls: "bg-apple-amberSoft text-apple-amber border-apple-amber/30", priority: 1 });
    }
  }
  markers.innerHTML = layoutOverviewMarkers(items, slot.duration_beats).map((it) => {
    const horizontal = it.center <= 8
      ? "left:2px"
      : (it.center >= 92 ? "right:2px" : `left:${it.left.toFixed(2)}%`);
    const top = it.row === 0 ? "top:1px" : "bottom:1px";
    return `<span class="wave-region-marker absolute px-1 rounded border text-[8px] font-mono whitespace-nowrap ${it.cls}" style="${horizontal};${top}" title="${it.label}">${it.label}</span>`;
  }).join("");
}

// Dos filas + ancho aproximado de etiqueta: MIX OUT y BRK nunca se pisan.
function layoutOverviewMarkers(items, durationBeats) {
  const approxWidthPct = (label) => ((label.length * 5.8 + 12) / 1000) * 100;
  const total = Math.max(1, Number(durationBeats) || 1);
  const rows = [[], []];
  const placed = [];
  const ordered = [...items].sort((a, b) => (a.priority ?? 0) - (b.priority ?? 0));
  ordered.forEach((it) => {
    const pw = approxWidthPct(it.label);
    const center = clamp01(it.beat / total) * 100;
    const desired = clamp(center - pw / 2, 0, 100 - pw);
    const overlaps = (row, x) => rows[row].some(([a, b]) => x < b + 1 && x + pw > a - 1);
    const candidates = [desired];
    if (rows[0].length) {
      candidates.push(
        clamp(rows[0][rows[0].length - 1][1] + 2, 0, 100 - pw),
        clamp(rows[0][0][0] - pw - 2, 0, 100 - pw),
      );
    }
    const commit = (row, left) => {
      rows[row].push([left, left + pw]);
      placed.push({ ...it, left, row, center });
    };
    // Priorizar filas separadas antes de desplazar horizontalmente.
    for (const row of [0, 1]) {
      if (!overlaps(row, desired)) {
        commit(row, desired);
        return;
      }
    }
    for (const row of [0, 1]) {
      for (const left of candidates.slice(1)) {
        if (!overlaps(row, left)) {
          commit(row, left);
          return;
        }
      }
    }
    commit(1, desired);
  });
  return placed;
}

function renderComposition(channel, slot) {
  if (!slot || !slot.duration_beats) {
    renderOverview(channel, slot);
    return;
  }
  renderOverview(channel, slot);
}

function formatOffsetBarsMs(barsOff, bpm) {
  const msOff = (barsOff * 4 * 60 * 1000) / (Number(bpm) || 120);
  const signBars = barsOff > 0.01 ? "+" : "";
  const signMs = msOff > 1 ? "+" : "";
  return `OFFSET ${signBars}${barsOff.toFixed(2)}B / ${signMs}${Math.round(msOff)}ms`;
}

function computeCrossOffset(pair, state) {
  const a = pair[0];
  const b = pair[1];
  if (!a || !b) return null;
  const bpmA = Number(a.bpm) || 120;
  const bpmB = Number(b.bpm) || 120;
  const playing = Boolean(
    state.playback?.A?.playing || state.playback?.B?.playing || state.automix?.playing
  );
  if (!playing) return { barsOff: 0, bpm: bpmB };
  const anchors = deckAnchors(pair);
  const aPos = Number((state.playback.A || {}).position_beats ?? a.entry_beat ?? 0);
  const bPos = Number((state.playback.B || {}).position_beats ?? b.entry_beat ?? 0);
  // Cada ancla pertenece a la grilla de su deck: convertir desvios a ms antes
  // de comparar evita proyectar beats de B sobre A (offsets falsos de +35B).
  const anchorA = anchors.A.mixOutBeat ?? aPos;
  const anchorB = anchors.B.mixInBeat ?? bPos;
  const msA = (aPos - anchorA) * 60000 / bpmA;
  const msB = (bPos - anchorB) * 60000 / bpmB;
  const msOff = msB - msA;
  return { barsOff: msOff / (4 * 60000 / bpmB), bpm: bpmB };
}

function renderRuler(state) {
  const pair = getPair(state);
  const playingChannel = CHANNELS.find(
    (channel) => state.playback[channel] && state.playback[channel].playing,
  );
  const channel = playingChannel || "A";
  const slot = pair[channel === "A" ? 0 : 1];
  if (!slot || !slot.duration_beats) {
    setText("#ruler-bar-a", "COMPAS --");
    setText("#ruler-bar-b", "TOTAL --");
    setText("#ruler-phase", "FASE 0.0%");
    setText("#ruler-offset", "OFFSET --");
    return;
  }
  const channelPlayback = state.playback[channel] || {};
  const position = Math.max(0, Number(channelPlayback.position_beats) || slot.entry_beat);
  const totalBars = Math.max(1, Math.ceil(slot.duration_beats / 4));
  const currentBar = Math.min(totalBars, Math.floor(position / 4) + 1);
  const phase = Math.round(clamp01(position / slot.duration_beats) * 1000) / 10;
  setText("#ruler-bar-a", `COMPAS ${String(currentBar).padStart(2, "0")}`);
  setText("#ruler-bar-b", `TOTAL ${String(totalBars).padStart(2, "0")}`);
  setText("#ruler-phase", `FASE ${phase.toFixed(1)}%`);
  const off = computeCrossOffset(pair, state);
  setText("#ruler-offset", off ? formatOffsetBarsMs(off.barsOff, off.bpm) : "OFFSET --");
}

function buildOverviewHalfWavePath(envelope, width, height) {
  if (!Array.isArray(envelope) || !envelope.length) return "";
  const baseY = height - 1;
  const step = width / envelope.length;
  let peak = 0;
  for (let i = 0; i < envelope.length; i += 1) {
    const v = Math.abs(Number(envelope[i]) || 0);
    if (v > peak) peak = v;
  }
  const scale = peak > 1e-6 ? (height * 0.80) / peak : 0;
  const pts = [`M0,${baseY}`];
  for (let index = 0; index < envelope.length; index += 1) {
    const value = Math.abs(Number(envelope[index]) || 0);
    const barH = Math.max(1, Math.min(height * 0.86, value * scale));
    const x = Math.min(width, (index + 0.5) * step).toFixed(1);
    pts.push(`L${x},${(baseY - barH).toFixed(1)}`);
  }
  pts.push(`L${width},${baseY} Z`);
  return pts.join(" ");
}

function buildWavePath(envelope, width, height) {
  if (!Array.isArray(envelope) || !envelope.length) return "";
  const mid = height / 2;
  const step = width / envelope.length;
  let peak = 0;
  for (let i = 0; i < envelope.length; i += 1) {
    const v = Math.abs(Number(envelope[i]) || 0);
    if (v > peak) peak = v;
  }
  const scale = peak > 1e-6 ? (height * 0.40) / peak : 0;
  const upper = [];
  const lower = [];
  for (let index = 0; index < envelope.length; index += 1) {
    const value = Math.abs(Number(envelope[index]) || 0);
    const half = Math.max(0.8, Math.min(height * 0.44, value * scale));
    const x = Math.min(width, (index + 0.5) * step).toFixed(1);
    upper.push(`${x},${(mid - half).toFixed(1)}`);
    lower.unshift(`${x},${(mid + half).toFixed(1)}`);
  }
  return `M${upper.join(" L")} L${lower.join(" L")} Z`;
}

function buildWavePathFromCenter(envelope, width, height, playheadX) {
  const mid = height / 2;
  const startX = clamp(playheadX, 0, width);
  const detailPoints = 1024;
  const step = (width - startX) / detailPoints;
  const peak = Math.max(
    1e-6,
    ...envelope.map((value) => Math.abs(Number(value) || 0)),
  );
  const gain = 0.72 / peak;
  const upper = [];
  const lower = [];
  for (let index = 0; index < detailPoints; index += 1) {
    const sourcePosition = (index / Math.max(1, detailPoints - 1)) * (envelope.length - 1);
    const sourceIndex = Math.floor(sourcePosition);
    const nextIndex = Math.min(envelope.length - 1, sourceIndex + 1);
    const fraction = sourcePosition - sourceIndex;
    const value = clamp(
      (
        Number(envelope[sourceIndex] || 0)
        + (Number(envelope[nextIndex] || 0) - Number(envelope[sourceIndex] || 0))
          * fraction
      ) * gain,
      0,
      0.72,
    );
    const half = Math.max(1.2, value * height * 0.72);
    const x = index === 0
      ? startX
      : Math.min(width, startX + index * step);
    upper.push(`${x.toFixed(1)},${(mid - half).toFixed(1)}`);
    lower.unshift(`${x.toFixed(1)},${(mid + half).toFixed(1)}`);
  }
  return `M${upper.join(" L")} L${lower.join(" L")} Z`;
}

function buildWavePathFromPyramid(waveform, width, height) {
  const mins = Array.isArray(waveform.min) ? waveform.min : [];
  const maxs = Array.isArray(waveform.max) ? waveform.max : [];
  const n = Math.min(mins.length, maxs.length);
  if (!n) return "";
  const mid = height / 2;
  const step = width / n;
  const upper = [];
  const lower = [];
  for (let i = 0; i < n; i += 1) {
    const maxV = Math.max(-1, Math.min(1, Number(maxs[i]) || 0));
    const minV = Math.max(-1, Math.min(1, Number(mins[i]) || 0));
    const x = Math.min(width, (i + 0.5) * step).toFixed(1);
    upper.push(`${x},${(mid - maxV * height * 0.46).toFixed(1)}`);
    lower.unshift(`${x},${(mid - minV * height * 0.46).toFixed(1)}`);
  }
  return `M${upper.join(" L")} L${lower.join(" L")} Z`;
}

function buildMirrorWavePath(waveform, width, height, playheadX) {
  const mins = Array.isArray(waveform.min) ? waveform.min : [];
  const maxs = Array.isArray(waveform.max) ? waveform.max : [];
  const n = Math.min(mins.length, maxs.length);
  if (!n) return "";
  const mid = height / 2;
  const startX = clamp(playheadX, 0, width);
  const step = (width - startX) / n;
  const peak = Math.max(
    1e-6,
    ...mins.map((value) => Math.abs(Number(value) || 0)),
    ...maxs.map((value) => Math.abs(Number(value) || 0)),
  );
  const gain = 0.72 / peak;
  const upper = [];
  const lower = [];
  for (let i = 0; i < n; i += 1) {
    const x = i === 0
      ? startX
      : Math.min(width, startX + (i + 0.5) * step);
    const maxV = clamp((Number(maxs[i]) || 0) * gain, -0.72, 0.72);
    const minV = clamp((Number(mins[i]) || 0) * gain, -0.72, 0.72);
    upper.push(`${x.toFixed(1)},${(mid - maxV * height * 0.72).toFixed(1)}`);
    lower.unshift(`${x.toFixed(1)},${(mid - minV * height * 0.72).toFixed(1)}`);
  }
  return `M${upper.join(" L")} L${lower.join(" L")} Z`;
}

function waveformBandColor(channel, waveform, index) {
  const low = Number((waveform.low || [])[index] || 0);
  const mid = Number((waveform.mid || [])[index] || 0);
  const high = Number((waveform.high || [])[index] || 0);
  // bass-heavy => warmer/orange, highs => cyan/blue tint, mids blend
  if (channel === "A") {
    const r = Math.round(30 + high * 70 + mid * 20);
    const g = Math.round(120 + mid * 60 - low * 20);
    const b = Math.round(220 - high * 20 + low * 10);
    return `rgb(${clamp(r,0,255)},${clamp(g,0,255)},${clamp(b,0,255)})`;
  }
  const cyan = Math.round(175 + mid * 35 + high * 25);
  const green = Math.round(215 + high * 25);
  const blue = Math.round(245 + low * 10);
  return `rgb(${clamp(cyan,0,255)},${clamp(green,0,255)},${clamp(blue,0,255)})`;
}

function buildWaveBands(waveform, channel, width, height, playheadX) {
  const mins = Array.isArray(waveform.min) ? waveform.min : [];
  const maxs = Array.isArray(waveform.max) ? waveform.max : [];
  const trans = Array.isArray(waveform.transient) ? waveform.transient : [];
  const n = Math.min(mins.length, maxs.length);
  if (!n) return "";
  const mid = height / 2;
  const startX = clamp(playheadX, 0, width);
  const step = (width - startX) / n;
  const peak = Math.max(
    1e-6,
    ...mins.map((value) => Math.abs(Number(value) || 0)),
    ...maxs.map((value) => Math.abs(Number(value) || 0)),
  );
  const gain = 0.72 / peak;
  const parts = [];
  for (let i = 0; i < n; i += 1) {
    const x = (startX + (i + 0.5) * step).toFixed(2);
    const cMin = clamp((Number(mins[i]) || 0) * gain, -0.72, 0.72);
    const cMax = clamp((Number(maxs[i]) || 0) * gain, -0.72, 0.72);
    const y1 = (mid - cMax * height * 0.72).toFixed(2);
    const y2 = (mid - cMin * height * 0.72).toFixed(2);
    if (Number(trans[i] || 0) > 0) {
      parts.push(
        `<line x1="${x}" y1="${y1}" x2="${x}" y2="${y2}" stroke="rgba(255,255,255,0.92)" stroke-width="1.8"></line>`
      );
    }
  }
  return parts.join("");
}

async function ensureWaveform(channel, slot) {
  if (!slot) return null;
  const key = `${slot.path}|${slot.duration_beats}|${slot.bpm}`;
  const cached = WAVEFORM_CACHE.get(key);
  if (cached) {
    playbackView[channel].waveform = cached;
    playbackView[channel].waveformKey = key;
    return cached;
  }
  if (playbackView[channel].waveformKey === key && playbackView[channel].waveform) {
    return playbackView[channel].waveform;
  }
  try {
    const wf = await api().get_waveform(channel);
    if (wf && wf.min && wf.max) {
      if (WAVEFORM_CACHE.size >= WAVEFORM_CACHE_MAX) {
        WAVEFORM_CACHE.delete(WAVEFORM_CACHE.keys().next().value);
      }
      WAVEFORM_CACHE.set(key, wf);
      playbackView[channel].waveform = wf;
      playbackView[channel].waveformKey = key;
      return wf;
    }
  } catch (_error) {
    // fallback to envelope
  }
  return null;
}

function requestWaveformWindow(channel, slot, startBeat, endBeat, columns) {
  if (!slot || !window.pywebview || !window.pywebview.api) return;
  const bridge = api();
  if (!bridge || typeof bridge.get_waveform_window !== "function") return;
  const view = playbackView[channel];
  if (Number.isFinite(view.scrubBeat)) return; // No saturar el bridge mientras se arrastra como vinilo
  const span = Math.max(1, endBeat - startBeat);
  if (span > 128) return; // Solo para zoom cercano (kick prep)
  const existing = view.hdWindow;
  if (
    existing
    && existing.path === slot.path
    && startBeat >= existing.start_beat
    && endBeat <= existing.end_beat
    && existing.columns >= Math.min(600, columns * 0.65)
  ) {
    return;
  }
  const pad = span * 0.5;
  const reqStart = startBeat - pad;
  const reqEnd = endBeat + pad;
  const reqCols = Math.max(480, Math.min(1200, Math.round(columns)));
  const reqKey = `${slot.path}|${reqStart.toFixed(2)}|${reqEnd.toFixed(2)}|${reqCols}`;
  if (view.hdWindowPending === reqKey) return;
  const now = performance.now();
  if (view.hdWindowLastTs && (now - view.hdWindowLastTs) < 180) return;
  view.hdWindowPending = reqKey;
  view.hdWindowLastTs = now;
  Promise.resolve(bridge.get_waveform_window(channel, reqStart, reqEnd, reqCols))
    .then((win) => {
      if (win && Array.isArray(win.amp) && win.amp.length) {
        view.hdWindow = win;
        drawStackedCanvas();
      }
    })
    .catch(() => {
      // fallback a la piramide cacheada
    })
    .finally(() => {
      if (view.hdWindowPending === reqKey) view.hdWindowPending = "";
    });
}

function getHdRef(hd) {
  let cached = WAVE_STATS_CACHE.get(hd);
  if (cached) return cached.ref;
  const ampArr = hd.amp;
  const srcLen = ampArr.length;
  const winPeaks = new Array(srcLen);
  let maxPeak = 1e-6;
  for (let i = 0; i < srcLen; i += 1) {
    const v = Math.max(0, Number(ampArr[i]) || 0);
    winPeaks[i] = v;
    if (v > maxPeak) maxPeak = v;
  }
  const ref = Math.max(waveformPercentile(winPeaks, 0.96), maxPeak * 0.65, 1e-6);
  cached = { ref };
  WAVE_STATS_CACHE.set(hd, cached);
  return ref;
}

function drawHdWaveformLayer(ctx, hd, opts) {
  const { width, baselineY, direction, maxHeight, startBeat, endBeat, pixelScale } = opts;
  const isUpper = direction < 0;
  const ampArr = hd.amp;
  const lowArr = Array.isArray(hd.low) ? hd.low : null;
  const midArr = Array.isArray(hd.mid) ? hd.mid : null;
  const highArr = Array.isArray(hd.high) ? hd.high : null;
  const srcLen = ampArr.length;
  const hdStart = Number(hd.start_beat);
  const hdEnd = Number(hd.end_beat);
  const hdSpan = Math.max(1e-6, hdEnd - hdStart);
  const span = Math.max(1e-6, endBeat - startBeat);
  const pw = Math.max(1, Math.round(width * pixelScale));
  const pZeroY = baselineY * pixelScale;
  const pHalfH = Math.max(16 * pixelScale, maxHeight * pixelScale);
  const ref = getHdRef(hd);

  ctx.save();
  ctx.setTransform(1, 0, 0, 1, 0, 0);

  for (let pPx = 0; pPx < pw; pPx += 1) {
    const beat = startBeat + ((pPx + 0.5) / pw) * span;
    if (beat < hdStart || beat > hdEnd) continue;
    const colPos = ((beat - hdStart) / hdSpan) * (srcLen - 1);
    const rawAmp = Math.max(0, sampleWaveColumn(ampArr, colPos));
    if (rawAmp <= 0.004) continue;

    const lowE = lowArr ? Math.max(0, sampleWaveColumn(lowArr, colPos)) : 0.7;
    const midE = midArr ? Math.max(0, sampleWaveColumn(midArr, colPos)) : 0.4;
    const highE = highArr ? Math.max(0, sampleWaveColumn(highArr, colPos)) : 0.2;

    const norm = Math.min(1.0, rawAmp / ref);
    const h = Math.max(1, Math.pow(norm, 1.15) * pHalfH);
    const drawY = isUpper ? pZeroY - h : pZeroY;

    // Capa 1 (exterior): azul profundo / indigo (cuerpo del grave).
    ctx.fillStyle = isUpper ? "#1D4ED8" : "#4338CA";
    ctx.fillRect(pPx, drawY, 1, h);

    // Capa 2 (media): cian / azul electrico (pegada media y brillo).
    const midFrac = clamp(0.32 + midE * 0.45 + highE * 0.25, 0.18, 0.92);
    const midH = Math.max(1, h * midFrac);
    const midY = isUpper ? pZeroY - midH : pZeroY;
    ctx.fillStyle = isUpper ? "#22D3EE" : "#60A5FA";
    ctx.fillRect(pPx, midY, 1, midH);

    // Capa 3 (nucleo): blanco cristalino en el centro del kick y transitorios agudos.
    const coreWeight = clamp(norm * 0.65 + highE * 0.55 - (1 - lowE) * 0.2, 0.0, 1.0);
    if (coreWeight > 0.24) {
      const coreH = Math.max(1, h * Math.min(0.68, coreWeight * 0.72));
      const coreY = isUpper ? pZeroY - coreH : pZeroY;
      ctx.fillStyle = "rgba(245, 252, 255, 0.92)";
      ctx.fillRect(pPx, coreY, 1, coreH);
    }
  }

  ctx.restore();
}

function waveformWindow(waveform, startBeat, endBeat, totalBeats) {
  const mins = Array.isArray(waveform?.min) ? waveform.min : [];
  const maxs = Array.isArray(waveform?.max) ? waveform.max : [];
  const n = Math.min(mins.length, maxs.length);
  if (!n || totalBeats <= 0 || endBeat <= startBeat) return null;
  const rawStartIdx = Math.floor((startBeat / totalBeats) * n);
  const rawEndIdx = Math.ceil((endBeat / totalBeats) * n);
  const startIdx = Math.max(0, rawStartIdx);
  const endIdx = Math.min(n, Math.max(startIdx + 1, rawEndIdx));
  const padLeft = Math.max(0, -rawStartIdx);
  const padRight = Math.max(0, rawEndIdx - n);
  const slice = (arr) => {
    const source = Array.isArray(arr) ? arr.slice(startIdx, endIdx) : [];
    return [
      ...Array(padLeft).fill(0),
      ...source,
      ...Array(padRight).fill(0),
    ];
  };
  return {
    min: slice(mins),
    max: slice(maxs),
    low: slice(waveform.low),
    mid: slice(waveform.mid),
    high: slice(waveform.high),
    transient: slice(waveform.transient),
  };
}

const WAVE_SOFT_KNEE = 0.55;
const WAVE_REF_PERCENTILE = 0.98;
const WAVE_TRANSIENT_CONTRAST = 1.32;

function waveformPercentile(values, fraction) {
  if (!values.length) return 0;
  const sorted = [...values].sort((x, y) => x - y);
  const pos = (sorted.length - 1) * fraction;
  const lo = Math.floor(pos);
  const hi = Math.min(lo + 1, sorted.length - 1);
  return sorted[lo] + (sorted[hi] - sorted[lo]) * (pos - lo);
}

function softCompress(value, knee) {
  return value / (1 + knee * value);
}

function sampleWaveColumn(arr, pos, fallback = 0) {
  if (!arr || !arr.length) return fallback;
  const clamped = clamp(pos, 0, arr.length - 1);
  const lo = Math.floor(clamped);
  const hi = Math.min(arr.length - 1, lo + 1);
  const mix = clamped - lo;
  const a = Number(arr[lo]) || 0;
  const b = Number(arr[hi]) || 0;
  return a + (b - a) * mix;
}

// Render back-to-back estilo Rekordbox a resolucion de pixel fisico:
//   Deck A crece solo HACIA ARRIBA desde la linea central.
//   Deck B crece solo HACIA ABAJO desde la misma linea central.
function drawStackedWaveform(ctx, opts) {
  const {
    width, baselineY, direction, maxHeight, fullWave, env,
    startBeat, endBeat, totalBeats, pixelScale,
  } = opts;
  const isUpper = direction < 0;
  const mins = fullWave && Array.isArray(fullWave.min) ? fullWave.min : null;
  const maxs = fullWave && Array.isArray(fullWave.max) ? fullWave.max : null;
  const trans = fullWave && Array.isArray(fullWave.transient) ? fullWave.transient : null;
  const lows = fullWave && Array.isArray(fullWave.low) ? fullWave.low : null;
  const mids = fullWave && Array.isArray(fullWave.mid) ? fullWave.mid : null;
  const highs = fullWave && Array.isArray(fullWave.high) ? fullWave.high : null;
  const envelope = Array.isArray(env) ? env : [];
  const srcLen = mins && maxs ? Math.min(mins.length, maxs.length) : envelope.length;
  if (!srcLen) return;

  const statsKey = (mins && maxs ? fullWave : envelope);
  let stats = statsKey ? WAVE_STATS_CACHE.get(statsKey) : null;
  if (!stats || stats.srcLen !== srcLen) {
    const peaks = new Array(srcLen);
    let peak = 1e-6;
    for (let i = 0; i < srcLen; i += 1) {
      const mag = mins && maxs
        ? Math.max(Math.abs(Number(mins[i]) || 0), Math.abs(Number(maxs[i]) || 0))
        : Math.abs(Number(envelope[i]) || 0);
      peaks[i] = mag;
      if (mag > peak) peak = mag;
    }
    const ref = Math.max(waveformPercentile(peaks, WAVE_REF_PERCENTILE), peak * 0.12, 1e-6);
    stats = { srcLen, peaks, peak, ref };
    if (statsKey) WAVE_STATS_CACHE.set(statsKey, stats);
  }
  const { peaks, peak, ref } = stats;
  const gain = 1 / ref;
  const normDenom = softCompress(peak * gain, WAVE_SOFT_KNEE);
  const span = Math.max(1, endBeat - startBeat);
  const pw = Math.max(1, Math.round(width * pixelScale));
  const pZeroY = baselineY * pixelScale;
  const pHalfH = Math.max(16 * pixelScale, maxHeight * pixelScale);
  const xStartPx = Math.max(0, Math.floor(pw * Math.max(0, (0 - startBeat) / span)));
  const xEndPx = Math.min(pw, Math.ceil(pw * Math.min(1, (totalBeats - startBeat) / span)));

  ctx.save();
  ctx.setTransform(1, 0, 0, 1, 0, 0);

  // Gradiente vertical Rekordbox: base oscura en el centro -> azul/violeta -> cian/blanco en la cresta del kick.
  const grad = ctx.createLinearGradient(0, pZeroY, 0, pZeroY + direction * pHalfH);
  if (isUpper) {
    grad.addColorStop(0.0, "#0A246B");
    grad.addColorStop(0.42, "#1E5BF0");
    grad.addColorStop(0.78, "#4CC4FF");
    grad.addColorStop(1.0, "#E0F7FF");
  } else {
    grad.addColorStop(0.0, "#1D1B5E");
    grad.addColorStop(0.42, "#4361EE");
    grad.addColorStop(0.78, "#56B4FF");
    grad.addColorStop(1.0, "#D6F3FF");
  }

  for (let pPx = xStartPx; pPx < xEndPx; pPx += 1) {
    const beat = startBeat + ((pPx + 0.5) / pw) * span;
    const colPos = (beat / totalBeats) * srcLen - 0.5;
    const colHalf = Math.max(0, (span / totalBeats) * srcLen / (2 * pw));
    const col0 = Math.max(0, Math.floor(colPos - colHalf));
    const col1 = Math.min(srcLen - 1, Math.ceil(colPos + colHalf));

    let amp = 0;
    const isZoomOut = colHalf >= 0.55;
    if (mins && maxs) {
      let localPos = Math.max(0, sampleWaveColumn(maxs, colPos));
      let localNeg = Math.max(0, -sampleWaveColumn(mins, colPos));
      if (isZoomOut && col1 > col0) {
        // Solo al alejar (varias columnas por pixel) conservamos el pico del bucket.
        for (let i = col0; i <= col1; i += 1) {
          localPos = Math.max(localPos, Math.max(0, Number(maxs[i]) || 0));
          localNeg = Math.max(localNeg, Math.max(0, -(Number(mins[i]) || 0)));
        }
      }
      amp = Math.max(localPos, localNeg);
    } else {
      let localAmp = Math.abs(sampleWaveColumn(envelope, colPos));
      if (isZoomOut && col1 > col0) {
        for (let i = col0; i <= col1; i += 1) {
          localAmp = Math.max(localAmp, Math.abs(Number(envelope[i]) || 0));
        }
      }
      amp = localAmp;
    }

    const lowE = sampleWaveColumn(lows, colPos);
    const midE = sampleWaveColumn(mids, colPos);
    const highE = sampleWaveColumn(highs, colPos);
    const hit = mins && maxs ? sampleWaveColumn(trans, colPos) : 0;
    const localBase = (sampleWaveColumn(peaks, colPos - 3) + sampleWaveColumn(peaks, colPos + 3)) * 0.5;
    const accent = (hit > 0.45 && amp > localBase * 1.05)
      || (amp > localBase * WAVE_TRANSIENT_CONTRAST && amp * gain > 0.45);

    const norm = Math.min(0.98, softCompress(amp * gain, WAVE_SOFT_KNEE) / normDenom * 0.98);
    // Curva de contraste para que cada kick se destaque con claridad y no forme un bloque plano.
    const h = Math.max(1, Math.pow(norm, 1.35) * pHalfH);
    const drawY = isUpper ? pZeroY - h : pZeroY;

    ctx.fillStyle = grad;
    ctx.fillRect(pPx, drawY, 1, h);

    // Tinte sutil por banda dominante (graves azul profundo, agudos cian, medios verde).
    if (lowE > 0.25 || midE > 0.25 || highE > 0.25) {
      ctx.fillStyle = lowE >= midE && lowE >= highE
        ? "rgba(70,130,255,0.12)"
        : highE >= midE
          ? "rgba(155,245,255,0.14)"
          : "rgba(95,210,185,0.10)";
      ctx.fillRect(pPx, drawY, 1, h);
    }

    // Cresta brillante solo en ataques/transitorios del kick.
    if (accent) {
      const crest = Math.max(2, Math.min(5 * pixelScale, h * 0.22));
      const crestY = isUpper ? drawY : drawY + h - crest;
      ctx.fillStyle = hit > 0.7 ? "rgba(255,255,255,0.95)" : "rgba(185,242,255,0.82)";
      ctx.fillRect(pPx, crestY, 1, crest);
    }
  }

  ctx.restore();
}

function drawStackedLane(ctx, channel, slot, width, laneTop, laneHeight, pair, appStateRef, pixelScale = 1) {
  const isUpper = channel === "A";
  // Rekordbox back-to-back geometry:
  //   Deck A baseline sits at the bottom of the upper lane (shared center) and grows UPWARD.
  //   Deck B baseline sits at the top of the lower lane (shared center) and grows DOWNWARD.
  const baselineY = isUpper ? laneTop + laneHeight - 1 : laneTop + 1;
  const direction = isUpper ? -1 : 1;
  const maxHeight = Math.max(18, laneHeight - 16);

  ctx.save();
  ctx.beginPath();
  ctx.rect(0, laneTop, width, laneHeight);
  ctx.clip();

  if (!slot || !slot.duration_beats) {
    ctx.restore();
    return;
  }

  const totalBeats = Number(slot.duration_beats) || 1;
  const range = getWindowRange(slot, channel);
  const startBeat = range.startBeat;
  const endBeat = range.endBeat;
  const span = Math.max(1, endBeat - startBeat);
  const beatToX = (beat) => ((beat - startBeat) / span) * width;

  // Beat / bar / phrase ticks (Rekordbox style: thin vertical line + tiny cap triangle)
  const gridStart = Math.floor(startBeat / 4) * 4;
  for (let beat = gridStart; beat <= endBeat + 0.001; beat += 1) {
    if (beat < 0 || beat > totalBeats) continue;
    const x = beatToX(beat);
    if (x < -1 || x > width + 1) continue;
    const isPhrase = beat % 16 === 0;
    const isBar = beat % 4 === 0;
    if (!isBar) {
      ctx.strokeStyle = "rgba(255,255,255,0.035)";
      ctx.lineWidth = 0.6;
      ctx.beginPath();
      ctx.moveTo(x, baselineY);
      ctx.lineTo(x, baselineY + direction * maxHeight * 0.85);
      ctx.stroke();
      continue;
    }
    ctx.strokeStyle = isPhrase ? "rgba(255,255,255,0.28)" : "rgba(255,255,255,0.16)";
    ctx.lineWidth = isPhrase ? 1 : 0.75;
    const tickEnd = baselineY + direction * (maxHeight * 0.92);
    ctx.beginPath();
    ctx.moveTo(x, baselineY);
    ctx.lineTo(x, tickEnd);
    ctx.stroke();

    // Small cap marker at outer tip of bar/phrase tick (red on phrase downbeat)
    ctx.fillStyle = isPhrase ? "#FF453A" : "rgba(255,255,255,0.55)";
    ctx.beginPath();
    ctx.moveTo(x - 2, tickEnd);
    ctx.lineTo(x + 2, tickEnd);
    ctx.lineTo(x, tickEnd - direction * 3);
    ctx.closePath();
    ctx.fill();
  }

  // Waveform source: ventana HD 1:1 en pixeles si esta cargada; si no, piramide min/max o envelope.
  const wfKey = `${slot.path}|${slot.duration_beats}|${slot.bpm}`;
  const fullWave = playbackView[channel].waveformKey === wfKey
    ? playbackView[channel].waveform
    : null;
  const hd = playbackView[channel].hdWindow;
  const hdCols = Math.min(2400, Math.round(width * pixelScale));
  if (span <= 128) {
    requestWaveformWindow(channel, slot, startBeat, endBeat, hdCols);
  }
  const canUseHd = hd
    && hd.path === slot.path
    && Array.isArray(hd.amp)
    && hd.amp.length > 0
    && startBeat >= Number(hd.start_beat) - 0.5
    && endBeat <= Number(hd.end_beat) + 0.5;
  if (canUseHd) {
    drawHdWaveformLayer(ctx, hd, {
      width,
      baselineY,
      direction,
      maxHeight,
      startBeat,
      endBeat,
      pixelScale,
    });
  } else {
    drawStackedWaveform(ctx, {
      width,
      baselineY,
      direction,
      maxHeight,
      fullWave,
      env: slot.envelope,
      startBeat,
      endBeat,
      totalBeats,
      pixelScale,
    });
  }

  // Cue / Mix anchors (thin vertical line + compact margin pill)
  const playheadX = width * WAVE_CENTER_RATIO;
  const anchors = deckAnchors(pair);
  const markers = [];
  if (isUpper) {
    if (anchors.A.mixOutBeat !== null) {
      markers.push({ beat: anchors.A.mixOutBeat, label: "MIX OUT", color: "#30D158", bg: "rgba(48,209,88,0.16)" });
    }
    if (anchors.A.breakBeat !== null) {
      markers.push({ beat: anchors.A.breakBeat, label: "BRK", color: "#FF9F0A", bg: "rgba(255,159,10,0.18)" });
    }
  } else {
    if (anchors.B.mixInBeat !== null) {
      markers.push({ beat: anchors.B.mixInBeat, label: "MIX IN", color: "#5AC8FA", bg: "rgba(90,200,250,0.16)" });
    }
    if (anchors.B.breakBeat !== null) {
      markers.push({ beat: anchors.B.breakBeat, label: "BRK", color: "#FF9F0A", bg: "rgba(255,159,10,0.18)" });
    }
  }

  ctx.font = "600 9px 'IBM Plex Mono', monospace";
  ctx.textBaseline = "middle";
  const pillY = isUpper ? laneTop + 7 : laneTop + laneHeight - 7;
  const placed = [];
  markers.forEach((m) => {
    const x = beatToX(m.beat);
    if (x < -1 || x > width + 1) return;
    ctx.strokeStyle = m.color;
    ctx.lineWidth = 1;
    ctx.setLineDash([2, 2]);
    ctx.beginPath();
    ctx.moveTo(x, laneTop);
    ctx.lineTo(x, laneTop + laneHeight);
    ctx.stroke();
    ctx.setLineDash([]);

    const tw = ctx.measureText(m.label).width;
    const pw = tw + 8;
    const ph = 11;
    // La etiqueta nunca tapa la linea vertical del playhead central.
    const candidates = [
      x - pw / 2,
      playheadX + 7,
      playheadX - pw - 7,
      x + 4,
      x - pw - 4,
    ];
    let px = null;
    for (const raw of candidates) {
      const candidate = clamp(raw, 4, Math.max(4, width - pw - 4));
      const hitsPlayhead = candidate - 3 < playheadX && candidate + pw + 3 > playheadX;
      const hitsPill = placed.some(([a, b]) => candidate < b + 4 && candidate + pw > a - 4);
      if (!hitsPlayhead && !hitsPill) {
        px = candidate;
        break;
      }
    }
    if (px === null) return;
    placed.push([px, px + pw]);
    ctx.fillStyle = m.bg;
    ctx.fillRect(px, pillY - ph / 2, pw, ph);
    ctx.strokeStyle = m.color;
    ctx.lineWidth = 0.75;
    ctx.strokeRect(px, pillY - ph / 2, pw, ph);
    ctx.fillStyle = m.color;
    ctx.fillText(m.label, px + 4, pillY + 0.5);
  });

  // Rekordbox-style ±Bars readout cleanly to the left of playhead (no heavy box)
  const off = computeCrossOffset(pair, appStateRef || { playback: {} });
  if (off && Number.isFinite(off.barsOff)) {
    const txt = `${off.barsOff >= 0 ? "+" : ""}${off.barsOff.toFixed(1)}Bars`;
    const tw = ctx.measureText(txt).width;
    const tx = clamp(playheadX - tw - 8, 4, Math.max(4, width - tw - 4));
    const ty = isUpper ? laneTop + 14 : laneTop + laneHeight - 14;
    if (placed.every(([a, b]) => tx + tw < a - 4 || tx > b + 4)) {
      ctx.fillStyle = "#5AC8FA";
      ctx.fillText(txt, tx, ty + 0.5);
    }
  }

  ctx.restore();
}

function drawStackedCanvas() {
  const canvas = $("#waveform-stacked-canvas");
  const viewport = $("#wave-stacked-viewport");
  const empty = $("#wave-empty-stacked");
  if (!canvas || !viewport) return;

  const pair = getPair(appState || { slots: [] });
  const hasAny = Boolean(pair[0] || pair[1]);
  if (empty) empty.hidden = hasAny;

  const cssWidth = Math.max(100, viewport.clientWidth || 1000);
  const cssHeight = Math.max(96, viewport.clientHeight || 144);
  const dpr = Math.min(2, window.devicePixelRatio || 1);
  const targetW = Math.round(cssWidth * dpr);
  const targetH = Math.round(cssHeight * dpr);
  if (canvas.width !== targetW || canvas.height !== targetH) {
    canvas.width = targetW;
    canvas.height = targetH;
  }

  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

  // Pure #000000 background
  ctx.fillStyle = "#000000";
  ctx.fillRect(0, 0, cssWidth, cssHeight);

  const halfH = cssHeight / 2;
  drawStackedLane(ctx, "A", pair[0], cssWidth, 0, halfH, pair, appState, dpr);
  drawStackedLane(ctx, "B", pair[1], cssWidth, halfH, halfH, pair, appState, dpr);

  // Horizontal divider between Deck A and Deck B
  ctx.strokeStyle = "rgba(255,255,255,0.14)";
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(0, Math.round(halfH) + 0.5);
  ctx.lineTo(cssWidth, Math.round(halfH) + 0.5);
  ctx.stroke();

  // Reference center playhead line + top/bottom anchor triangles
  const playheadX = cssWidth * WAVE_CENTER_RATIO;
  ctx.strokeStyle = "rgba(255,255,255,0.92)";
  ctx.lineWidth = 1.25;
  ctx.beginPath();
  ctx.moveTo(playheadX, 0);
  ctx.lineTo(playheadX, cssHeight);
  ctx.stroke();

  ctx.fillStyle = "#FF9F0A";
  ctx.beginPath();
  ctx.moveTo(playheadX - 4, 0);
  ctx.lineTo(playheadX + 4, 0);
  ctx.lineTo(playheadX, 5);
  ctx.closePath();
  ctx.fill();

  ctx.beginPath();
  ctx.moveTo(playheadX - 4, cssHeight);
  ctx.lineTo(playheadX + 4, cssHeight);
  ctx.lineTo(playheadX, cssHeight - 5);
  ctx.closePath();
  ctx.fill();

  // Centered ±ms readout on divider (only when playing/active, clamped cleanly)
  const off = computeCrossOffset(pair, appState || { playback: {} });
  const active = Boolean(
    appState?.playback?.A?.playing || appState?.playback?.B?.playing || appState?.automix?.playing
  );
  if (off && active) {
    const msVal = Math.round((off.barsOff * 4 * 60 * 1000) / (Number(off.bpm) || 120));
    const msText = `${msVal > 0 ? "+" : ""}${msVal} ms`;
    ctx.font = "600 9px 'IBM Plex Mono', monospace";
    ctx.textBaseline = "middle";
    const tw = ctx.measureText(msText).width;
    const tx = clamp(playheadX + 8, 4, Math.max(4, cssWidth - tw - 10));
    ctx.fillStyle = "rgba(0,0,0,0.85)";
    ctx.fillRect(tx - 3, halfH - 6, tw + 6, 12);
    ctx.strokeStyle = "rgba(255,255,255,0.18)";
    ctx.lineWidth = 0.75;
    ctx.strokeRect(tx - 3, halfH - 6, tw + 6, 12);
    ctx.fillStyle = "#F5F5F7";
    ctx.fillText(msText, tx, halfH + 0.5);
  }
}

function drawWave(channel, slot) {
  drawStackedCanvas();

  if (!slot) return;
  const wfKey = `${slot.path}|${slot.duration_beats}|${slot.bpm}`;
  const fullWave = playbackView[channel].waveformKey === wfKey
    ? playbackView[channel].waveform
    : null;
  if (!fullWave) {
    ensureWaveform(channel, slot).then((wf) => {
      if (!wf) return;
      const current = appState ? getPair(appState)[channel === "A" ? 0 : 1] : null;
      if (current && current.path === slot.path) {
        drawStackedCanvas();
      }
    });
  }
}

function renderDecks(state) {
  const pair = getPair(state);
  const automixActive = Boolean(state.automix && state.automix.playing);
  for (const [offset, channel] of CHANNELS.entries()) {
    const suffix = channel.toLowerCase();
    const slot = pair[offset];
    const playback = state.playback[channel] || { playing: false, position_beats: 0 };
    const position = playback.position_beats ?? (slot ? slot.entry_beat : 0);
    setText(
      `#deck-${suffix}-title`,
      slot ? displayTitle(slot) : (channel === "A" ? "Sin pista seleccionada" : "Sin siguiente pista"),
    );
    setText(
      `#deck-${suffix}-subtitle`,
      slot ? `Pista ${String(slot.index + 1).padStart(2, "0")} · Energía ${Math.round(clamp01(slot.energy) * 100)}%` : "",
    );
    const baseBpm = slot
      ? (Number.isFinite(Number(slot.bpm_raw)) ? Number(slot.bpm_raw) : slot.bpm)
      : null;
    const syncTel = slot && channel === "B" && slot.sync_telemetry ? slot.sync_telemetry : null;
    const shownBpm = slot
      ? (syncTel ? Number(syncTel.bpm_effective) : slot.bpm)
      : null;
    setText(`#deck-${suffix}-bpm`, shownBpm !== null ? shownBpm.toFixed(1) : "--.--");
    if (slot && baseBpm !== null && shownBpm !== null) {
      const pitchPct = baseBpm > 0 ? ((shownBpm - baseBpm) / baseBpm) * 100 : 0;
      const pitchText = Math.abs(pitchPct) >= 0.05
        ? ` (${pitchPct > 0 ? "+" : ""}${pitchPct.toFixed(1)}%)`
        : "";
      setText(`#deck-${suffix}-bpm-base`, `${baseBpm.toFixed(1)} base${pitchText}`);
    } else {
      setText(`#deck-${suffix}-bpm-base`, "-- base");
    }
    setText(`#deck-${suffix}-key`, formatKey(slot));
    setText(
      `#deck-${suffix}-time`,
      slot
        ? `${formatTime(position * 60 / slot.bpm)} / ${formatDuration(slot.duration_beats, slot.bpm)}`
        : "--:-- / --:--",
    );
    const reanalyzeButton = $(`#reanalyze-${suffix}`);
    if (reanalyzeButton) {
      reanalyzeButton.disabled = !slot;
      reanalyzeButton.title = slot
        ? `Cache ${slot.bpm_cached ?? "--"} · Tag ${slot.bpm_tag ?? "--"} · Kick ${slot.bpm_inter_kick ?? "--"}`
        : `Forzar re-análisis BPM del Deck ${channel}`;
    }
    setText(
      `#console-deck-${suffix}-pos`,
      slot ? `PISTA ${String(slot.index + 1).padStart(2, "0")}` : "--",
    );
    setText(`#jog-${suffix}-bpm`, shownBpm !== null ? shownBpm.toFixed(1) : "--.-");
    setText(`#jog-${suffix}-time`, slot ? formatTime(position * 60 / slot.bpm) : "--:--");
    setText(`#jog-${suffix}-base`, slot ? `BASE ${slot.bpm.toFixed(1)}` : "BASE --.-");
    const otherSlot = pair[offset === 0 ? 1 : 0];
    if (slot && otherSlot) {
      const diff = (shownBpm ?? slot.bpm) - otherSlot.bpm;
      const sign = diff > 0.04 ? "+" : (diff < -0.04 ? "−" : "");
      setText(`#jog-${suffix}-delta`, `Δ ${sign}${Math.abs(diff).toFixed(1)}`);
      const synced = syncTel
        ? syncTel.sync_status === "SYNC_LOCKED"
        : Math.abs(diff) <= 0.1;
      const syncEl = $(`#jog-${suffix}-sync`);
      if (syncEl && channel === "B") {
        syncEl.textContent = synced ? "SYNC" : (syncTel ? syncTel.sync_status : "DRIFT");
        syncEl.classList.toggle("bg-apple-greenSoft", synced);
        syncEl.classList.toggle("text-apple-green", synced);
        syncEl.classList.toggle("bg-apple-amberSoft", !synced);
        syncEl.classList.toggle("text-apple-amber", !synced);
      }
    } else {
      setText(`#jog-${suffix}-delta`, "Δ 0.0");
    }
    const playing = Boolean(slot && playback.playing);
    updateJogVisual(channel, slot ? position : 0, playing);
    const playIcon = $(`#play-icon-${suffix}`);
    if (playIcon) playIcon.textContent = playing ? "pause" : "play_arrow";
    setText(`#play-text-${suffix}`, playing ? "Pausar" : "Reproducir");
    const playButton = $(`#play-${suffix}`);
    if (playButton) playButton.disabled = !slot || automixActive;
    const cueButton = $(`#cue-deck-${suffix}`);
    if (cueButton) cueButton.disabled = !slot || automixActive;
    const cueJump = $(`#cue-jump-${suffix}`);
    if (cueJump) cueJump.disabled = !slot || automixActive;
    const role = $(`#deck-${suffix}-role`);
    if (role) {
      if (channel === "A") {
        role.textContent = "MASTER";
        role.className = "px-1.5 py-0.5 rounded bg-apple-blueSoft text-apple-blueText text-[9px] font-semibold";
      } else {
        const synced = syncTel ? syncTel.sync_status === "SYNC_LOCKED" : false;
        role.textContent = synced ? "BEAT SYNC" : "SYNC";
        role.className = `px-1.5 py-0.5 rounded text-[9px] font-semibold ${synced ? "bg-apple-greenSoft text-apple-green" : "bg-apple-elevated text-apple-secondary"}`;
      }
    }
    
    // Inspección de cabina separada por deck (A OUT / B IN / A BRK / offset ms)
    if (channel === "A" && slot) {
      const slotB = pair[1];
      setText("#inspect-energy", `${Math.round(clamp01(slot.energy) * 100)}%`);
      const outStartBar = slotB && slotB.mix_out_start_bar !== null && slotB.mix_out_start_bar !== undefined
        ? slotB.mix_out_start_bar
        : null;
      const outEndBar = slotB && slotB.mix_out_end_bar !== null && slotB.mix_out_end_bar !== undefined
        ? slotB.mix_out_end_bar
        : null;
      const mixInBar = slotB && slotB.mix_in_bar !== null && slotB.mix_in_bar !== undefined
        ? slotB.mix_in_bar
        : null;
      const mixInEndBar = slotB && slotB.mix_in_end_bar !== null && slotB.mix_in_end_bar !== undefined
        ? slotB.mix_in_end_bar
        : null;
      const bBreakBar = slotB && slotB.b_break_bar !== null && slotB.b_break_bar !== undefined
        ? slotB.b_break_bar
        : null;
      const offsetMs = slotB && slotB.sync_offset_ms !== null && slotB.sync_offset_ms !== undefined
        ? slotB.sync_offset_ms
        : (slot.sync_offset_ms ?? 0);
      const syncTel = slotB && slotB.sync_telemetry ? slotB.sync_telemetry : null;
      const breakStopBar = slotB && slotB.break_stop_bar !== null && slotB.break_stop_bar !== undefined
        ? slotB.break_stop_bar
        : null;
      setText(
        "#inspect-mix-out",
        outStartBar !== null && outEndBar !== null
          ? `A OUT c.${outStartBar.toFixed(1)}–${outEndBar.toFixed(1)}`
          : "A OUT --",
      );
      setText(
        "#inspect-mix-in",
        mixInBar !== null && mixInEndBar !== null
          ? `B IN c.${mixInBar.toFixed(1)}–${mixInEndBar.toFixed(1)}`
          : (mixInBar !== null ? `B IN c.${mixInBar.toFixed(1)}` : "B IN --"),
      );
      const breakEl = $("#inspect-break");
      if (breakEl) {
        const parts = [];
        if (breakStopBar !== null) parts.push(`A BRK c.${breakStopBar.toFixed(1)}`);
        if (bBreakBar !== null) parts.push(`B BRK c.${bBreakBar.toFixed(1)}`);
        if (slotB && slotB.capped_by_break && Number(slotB.length_delta_bars) > 0.5) {
          parts.push(`Δ${Number(slotB.length_delta_bars).toFixed(1)}c`);
        }
        if (parts.length > 0) {
          breakEl.textContent = parts.join(" · ");
          breakEl.classList.remove("hidden");
        } else {
          breakEl.classList.add("hidden");
        }
      }
      setText(
        "#inspect-offset",
        syncTel
          ? `${Math.round(offsetMs)}ms · x${syncTel.ratio_applied.toFixed(4)} (${syncTel.sync_status}) · Δ${syncTel.delta_bpm.toFixed(1)} BPM · Δ64c ${syncTel.drift_ms_at_64_bars.toFixed(1)}ms`
          : `${Math.round(offsetMs)}ms`,
      );
      const inspection = $("#cabin-inspection");
      if (inspection) inspection.classList.remove("hidden");
    } else if (channel === "A") {
      const inspection = $("#cabin-inspection");
      if (inspection) inspection.classList.add("hidden");
    }

    const deckState = $(`#deck-${suffix}-state`);
    if (deckState) {
      deckState.textContent = !slot ? "SIN PISTA" : playing ? "EN AIRE" : "EN PAUSA";
      deckState.classList.toggle("is-live", playing);
    }
    const jog = $(`#jog-${suffix}`);
    if (jog) {
      jog.classList.toggle("is-playing", playing);
      jog.classList.toggle("is-locked", automixActive);
      jog.setAttribute("aria-disabled", String(automixActive));
    }
  }
  const deckBadge = $("#deck-b-badge");
  if (deckBadge) deckBadge.hidden = !pair[1];
  const anchorEl = $("#set-anchor");
  const explicitAnchor = anchorEl && anchorEl.value
    ? String(anchorEl.value).trim().toUpperCase()
    : "";
  const derivedKey = (pair[0] && pair[0].camelot)
    || (state.anchor_keys && state.anchor_keys[0])
    || "8A";
  setText(
    "#key-mode-alpha",
    explicitAnchor ? `ANCLA: ${explicitAnchor}` : `SET: ${derivedKey}`,
  );
  const compatBadge = $("#deck-key-compat");
  if (compatBadge) {
    const slotA = pair[0];
    const slotB = pair[1];
    if (slotA && slotB && slotA.camelot && slotB.camelot) {
      const match = camelotCompatible(slotA.camelot, slotB.camelot);
      const dist = camelotDistance(slotA.camelot, slotB.camelot);
      compatBadge.textContent = match
        ? `Δ Key ${slotA.camelot}→${slotB.camelot} OK`
        : `Δ Key ${dist} (${slotA.camelot}→${slotB.camelot})`;
      compatBadge.classList.remove("hidden", "bg-apple-greenSoft", "text-apple-green", "bg-apple-amberSoft", "text-apple-amber");
      compatBadge.classList.add(
        match ? "bg-apple-greenSoft" : "bg-apple-amberSoft",
        match ? "text-apple-green" : "text-apple-amber",
      );
      compatBadge.title = match
        ? "Tonalidades armónicamente compatibles en Camelot"
        : "Tensión o choque armónico en la rueda de Camelot";
    } else {
      compatBadge.classList.add("hidden");
    }
  }
}

function camelotDistance(keyA, keyB) {
  const numA = Number.parseInt(String(keyA || ""), 10);
  const numB = Number.parseInt(String(keyB || ""), 10);
  if (!Number.isInteger(numA) || !Number.isInteger(numB)) return 0;
  const gap = Math.abs(numA - numB);
  return Math.min(gap, 12 - gap);
}

function livePlaybackSignature(state) {
  const playback = state.playback || {};
  const a = playback.A && playback.A.playing ? 1 : 0;
  const b = playback.B && playback.B.playing ? 1 : 0;
  const automix = state.automix || {};
  return [
    state.selected_index,
    a,
    b,
    automix.playing ? 1 : 0,
    automix.current_index ?? "",
    automix.channel_a_index ?? "",
    automix.channel_b_index ?? "",
    automix.transitioning ? 1 : 0,
  ].join("|");
}

function liveRowStatus(slot, state) {
  const selected = state.selected_index;
  const playback = state.playback || {};
  const playingA = Boolean(playback.A && playback.A.playing);
  const playingB = Boolean(playback.B && playback.B.playing);
  const automix = state.automix || {};
  if (automix.playing) {
    if (slot.index === automix.channel_a_index) {
      return {
        label: playingA ? "EN AIRE · A" : "DECK A",
        pill: true,
        classes: "bg-apple-blueSoft text-apple-blueText",
      };
    }
    if (slot.index === automix.channel_b_index) {
      return {
        label: playingB ? "EN AIRE · B" : "SIGUIENTE · B",
        pill: true,
        classes: "bg-apple-amberSoft text-apple-amber",
      };
    }
    if (selected !== null && selected !== undefined && slot.index < selected) {
      return { label: "Anterior", pill: false, classes: "text-apple-muted" };
    }
    return { label: "En cola", pill: false, classes: "text-apple-secondary" };
  }
  if (selected === slot.index) {
    return {
      label: playingA ? "EN AIRE · A" : "DECK A",
      pill: true,
      classes: "bg-apple-blueSoft text-apple-blueText",
    };
  }
  if (selected !== null && selected !== undefined && slot.index === selected + 1) {
    return {
      label: playingB ? "EN AIRE · B" : "SIGUIENTE · B",
      pill: true,
      classes: "bg-apple-amberSoft text-apple-amber",
    };
  }
  if (selected !== null && selected !== undefined && slot.index < selected) {
    return { label: "Anterior", pill: false, classes: "text-apple-muted" };
  }
  return { label: "En cola", pill: false, classes: "text-apple-secondary" };
}

function liveTransitionLabel(slot, state) {
  if (slot.index === 0) return "Apertura";
  const overlaps = state.summary && Array.isArray(state.summary.overlap_bars)
    ? state.summary.overlap_bars
    : [];
  const bars = overlaps[slot.index - 1];
  if (!Number.isFinite(bars)) return "Transición";
  return bars > 0 ? `Fader/EQ ${bars}B` : "Corte";
}

function liveEnergyTone(percent) {
  if (percent >= 88) return "text-apple-amber";
  if (percent >= 76) return "text-apple-blueText";
  return "text-apple-green";
}

function liveBaseBpm(slot) {
  const raw = Number(slot && slot.bpm_raw);
  if (Number.isFinite(raw) && raw > 0) return raw;
  const bpm = Number(slot && slot.bpm);
  return Number.isFinite(bpm) && bpm > 0 ? bpm : 0;
}

function liveAnchorKey(state) {
  const anchorEl = $("#set-anchor");
  const explicit = anchorEl && anchorEl.value
    ? String(anchorEl.value).trim().toUpperCase()
    : "";
  if (explicit) return explicit;
  const fromState = state.anchor_keys && state.anchor_keys[0];
  if (fromState) return String(fromState).trim().toUpperCase();
  const first = state.slots && state.slots[0];
  return first && first.camelot ? String(first.camelot).trim().toUpperCase() : "";
}

function liveKeyTone(slot, state, anchorKey) {
  if (anchorKey && slot.camelot) {
    return camelotCompatible(anchorKey, slot.camelot)
      ? "text-apple-green"
      : "text-apple-amber";
  }
  if (state.selected_index === slot.index) return "text-apple-blueText";
  if (slot.index === 0) return "text-apple-secondary";
  const previous = state.slots[slot.index - 1];
  return previous && !camelotCompatible(previous.camelot, slot.camelot)
    ? "text-apple-amber"
    : "text-apple-green";
}

function renderLiveRow(slot, state) {
  const selected = state.selected_index;
  const isCurrent = selected === slot.index;
  const isNext = selected !== null && selected !== undefined && slot.index === selected + 1;
  const degraded = Boolean(slot.degraded);
  const energyPercent = Math.round(clamp01(slot.energy) * 100);
  const status = liveRowStatus(slot, state);
  const title = escapeHtml(displayTitle(slot));
  const path = escapeHtml(slot.path);
  const rowClasses = ["live-track-row", "transition-colors", "cursor-pointer"];
  if (isCurrent) rowClasses.push("is-current", "bg-apple-elevated/40");
  else if (isNext) rowClasses.push("is-next", "bg-apple-elevated/25");
  else rowClasses.push("hover:bg-apple-elevated/40");
  const indexTone = isCurrent
    ? "text-apple-blueText font-semibold"
    : isNext
      ? "text-apple-amber font-semibold"
      : "text-apple-muted";
  const statusMarkup = status.pill
    ? `<span class="px-2.5 py-1 rounded-full ${status.classes} text-[11px] font-mono font-semibold whitespace-nowrap">${escapeHtml(status.label)}</span>`
    : `<span class="text-[12px] font-medium ${status.classes} whitespace-nowrap">${escapeHtml(status.label)}</span>`;
  const baseBpm = liveBaseBpm(slot);
  const anchorKey = liveAnchorKey(state);
  const keyText = formatKey(slot);
  const keyDistance = anchorKey && slot.camelot ? camelotDistance(anchorKey, slot.camelot) : null;
  const keyDelta = keyDistance === null
    ? ""
    : `<span class="ml-1.5 text-[10px] font-mono ${liveKeyTone(slot, state, anchorKey)} whitespace-nowrap" title="Δ Key vs ${escapeHtml(anchorKey)}">Δ ${keyDistance}</span>`;
  const badges = [
    slot.manual_override
      ? '<span class="shrink-0 inline-flex items-center px-2 py-0.5 rounded-full bg-apple-blueSoft text-apple-blueText text-[10px] font-mono font-semibold">MANUAL</span>'
      : "",
    slot.needs_review
      ? '<span class="shrink-0 inline-flex items-center px-2 py-0.5 rounded-full bg-apple-amberSoft text-apple-amber text-[10px] font-mono font-semibold" title="BPM fuera de rango techno o baja confianza">REVISAR</span>'
      : "",
    degraded
      ? '<span class="shrink-0 inline-flex items-center px-2 py-0.5 rounded-full bg-apple-amberSoft text-apple-amber text-[11px] font-medium">Datos incompletos</span>'
      : "",
  ].join("");
  return `<tr data-index="${slot.index}" class="${rowClasses.join(" ")}" title="${path}">
    <td class="pl-5 pr-2 py-3 font-mono text-[12px] tabular-nums ${indexTone}">${String(slot.index + 1).padStart(2, "0")}</td>
    <td class="px-3 py-3 w-full max-w-0">
      <div class="flex items-center gap-2 min-w-0">
        <span class="text-[13px] font-medium text-apple-text truncate" title="${path}">${title}</span>
        ${badges}
        <button type="button" class="live-edit-btn shrink-0" data-action="edit-track" data-index="${slot.index}" title="Editar BPM y tono" aria-label="Editar BPM y tono de ${title}">
          <span class="material-symbols-outlined" aria-hidden="true">edit</span>
        </button>
      </div>
    </td>
    <td class="px-3 py-3 font-mono text-[13px] tabular-nums text-apple-text whitespace-nowrap">${baseBpm.toFixed(1)}</td>
    <td class="px-3 py-3 font-mono text-[13px] font-semibold whitespace-nowrap">
      <span class="${liveKeyTone(slot, state, anchorKey)}">${escapeHtml(keyText)}</span>${keyDelta}
    </td>
    <td class="px-3 py-3 font-mono text-[12px] tabular-nums ${liveEnergyTone(energyPercent)} whitespace-nowrap">${energyPercent}%</td>
    <td class="px-3 py-3 font-mono text-[12px] text-apple-secondary whitespace-nowrap">${escapeHtml(liveTransitionLabel(slot, state))}</td>
    <td class="px-3 py-3 font-mono text-[12px] tabular-nums text-apple-secondary whitespace-nowrap">${formatDuration(slot.duration_beats, baseBpm)}</td>
    <td class="pl-3 pr-5 py-3 text-right">${statusMarkup}</td>
  </tr>`;
}

function renderLiveTracks(state) {
  const tbody = $("#live-tbody");
  if (!tbody) return;
  const slots = liveSlots(state);
  if (slots.length === 0 && state.selected_pair) {
    const pair = state.selected_pair.filter(Boolean);
    if (pair.length > 0) {
      renderLiveTracks({ ...state, slots: pair });
      return;
    }
  }
  const summary = state.summary || {};
  setText(
    "#live-summary",
    `${slots.length} ${slots.length === 1 ? "pista" : "pistas"} · ${formatTime(summary.estimated_duration_seconds || 0)}`,
  );
  if (slots.length === 0) {
    tbody.innerHTML = '<tr><td colspan="8" class="px-5 py-10 text-center text-[12px] text-apple-secondary">El set está vacío. Importá pistas y aprobalas en Preparar.</td></tr>';
    liveTableSignature = livePlaybackSignature(state);
    return;
  }
  const rows = [];
  slots.forEach((slot, idx) => {
    try {
      rows.push(renderLiveRow(slot || {}, state));
    } catch (error) {
      console.error("renderLiveRow failed", idx, error);
      const title = escapeHtml(String((slot && (slot.title || slot.path)) || `Pista ${idx + 1}`));
      rows.push(`<tr class="border-b border-apple-hairline"><td class="px-5 py-3 text-apple-secondary">${idx + 1}</td><td class="px-3 py-3 text-apple-text font-medium">${title} <span class="ml-2 inline-flex items-center px-2 py-0.5 rounded-full bg-apple-amberSoft text-apple-amber text-[11px] font-medium">No se pudo mostrar</span></td><td class="px-3 py-3">--</td><td class="px-3 py-3">--</td><td class="px-3 py-3">--</td><td class="px-3 py-3">--</td><td class="px-3 py-3">--</td><td class="px-3 py-3 text-right text-apple-muted">--</td></tr>`);
    }
  });
  tbody.innerHTML = rows.join("");
  liveTableSignature = livePlaybackSignature(state);
}
function clamp(value, min, max) {
  return Math.max(min, Math.min(max, Number(value) || 0));
}

function clamp01(value) {
  return Math.max(0, Math.min(1, Number(value) || 0));
}

function selectedSlot(state) {
  if (!state || state.selected_index === null || state.selected_index === undefined) return null;
  return state.slots[state.selected_index] || null;
}

function energyAuditText(slot) {
  const score = slot.energy_score;
  if (!score) return "Score pendiente de recalcular";
  return `Low ${score.low.toFixed(2)} · Transients ${score.transients.toFixed(2)} · High ${score.high.toFixed(2)} · Dynamics ${score.dynamics.toFixed(2)} · Score ${score.energy_score.toFixed(2)}`;
}

function parseCamelot(key) {
  const match = /^(\d{1,2})([AB])$/i.exec(String(key || "").trim());
  if (!match) return null;
  const number = Number(match[1]);
  if (!Number.isInteger(number) || number < 1 || number > 12) return null;
  return { number, letter: match[2].toUpperCase() };
}

function camelotCompatible(firstKey, secondKey) {
  const first = parseCamelot(firstKey);
  const second = parseCamelot(secondKey);
  if (!first || !second) return false;
  if (first.number === second.number) return true;
  const gap = Math.abs(first.number - second.number);
  const distance = Math.min(gap, 12 - gap);
  return first.letter === second.letter && distance === 1;
}

function mixSummary(slot, state) {
  const previous = slot.index > 0 ? state.slots[slot.index - 1] : null;
  if (!previous) {
    return slot.approved
      ? {
        label: "Apertura",
        classes: "bg-apple-blueSoft text-apple-blueText",
        title: "Primera pista del set",
      }
      : {
        label: "Pendiente",
        classes: "bg-apple-amberSoft text-apple-amber",
        title: "Pendiente de aprobación para habilitar la cabina",
      };
  }
  const diff = slot.bpm - previous.bpm;
  const signedDiff = `${diff >= 0 ? "+" : ""}${diff.toFixed(1)} BPM`;
  const tempoOk = Math.abs(diff) <= BPM_COMFORT_GAP;
  const keyOk = camelotCompatible(previous.camelot, slot.camelot);
  const detail = `Diferencia ${signedDiff} · Tono ${previous.camelot} → ${slot.camelot} (${keyOk ? "compatible" : "no compatible"})`;
  if (!slot.approved) {
    return {
      label: "Pendiente",
      classes: "bg-apple-amberSoft text-apple-amber",
      title: `Pendiente de aprobación · ${detail}`,
    };
  }
  if (tempoOk && keyOk) {
    return {
      label: "Óptima",
      classes: "bg-apple-greenSoft text-apple-green",
      title: detail,
    };
  }
  if (!tempoOk) {
    return {
      label: signedDiff,
      classes: "bg-apple-amberSoft text-apple-amber",
      title: detail,
    };
  }
  return {
    label: "Tono",
    classes: "bg-apple-blueSoft text-apple-blueText",
    title: detail,
  };
}

function energyBarColor(energyPercent) {
  if (energyPercent >= 85) return "bg-apple-amber";
  if (energyPercent >= 70) return "bg-apple-blue";
  return "bg-apple-green";
}

function renderTrackRow(slot, state) {
  const isSelected = state.selected_index === slot.index;
  const previewActive = isSelected && state.playback && state.playback.A.playing;
  const energyPercent = Math.round(clamp01(slot.energy) * 100);
  const previous = slot.index > 0 ? state.slots[slot.index - 1] : null;
  const keyCompatible = !previous || camelotCompatible(previous.camelot, slot.camelot);
  const keyColor = keyCompatible ? "text-apple-blue" : "text-apple-amber";
  const mix = mixSummary(slot, state);
  const audit = escapeHtml(energyAuditText(slot));
  const title = escapeHtml(displayTitle(slot));
  const path = escapeHtml(slot.path);
  const key = escapeHtml(formatKey(slot));
  const approval = slot.approved
    ? `<span class="approval-badge text-apple-green" title="Pista aprobada"><span class="material-symbols-outlined text-[18px]" aria-hidden="true">check_circle</span><span class="sr-only">Aprobada</span></span>`
    : `<button type="button" data-action="approve" data-index="${slot.index}" aria-label="Aprobar ${title}" title="Aprobar posición" class="approve-button"><span class="material-symbols-outlined text-[15px]" aria-hidden="true">check</span><span>Aprobar</span></button>`;
  const rowClasses = ["track-row", "hover:bg-apple-elevated/60", "transition-colors"];
  if (isSelected) rowClasses.push("is-selected");
  return `<tr data-index="${slot.index}" class="${rowClasses.join(" ")}" title="${path}">
    <td class="pl-5 pr-2 py-3.5">
      <button type="button" data-action="preview" data-index="${slot.index}" aria-label="${previewActive ? "Pausar" : "Escuchar"} ${title}" title="${previewActive ? "Pausar" : "Escuchar"}" class="row-play w-8 h-8 rounded-full bg-apple-elevated hover:bg-apple-blue hover:text-white text-apple-text flex items-center justify-center transition-colors${previewActive ? " is-playing" : ""}">
        <span class="material-symbols-outlined text-[18px]" aria-hidden="true">${previewActive ? "pause" : "play_arrow"}</span>
      </button>
    </td>
    <td class="px-3 py-3.5 w-full max-w-0">
      <div class="flex flex-col min-w-0">
        <span class="text-[14px] font-medium text-apple-text truncate" title="${title}">${title}</span>
        <span class="text-[12px] text-apple-secondary truncate" title="${path}">${path}</span>
      </div>
    </td>
    <td class="px-3 py-3.5 font-mono text-[13px] tabular-nums text-apple-text">${slot.bpm.toFixed(1)}</td>
    <td class="px-3 py-3.5 font-mono text-[13px] font-semibold ${keyColor}">${key}</td>
    <td class="px-3 py-3.5">
      <div class="flex items-center gap-2" title="${audit}">
        <div class="w-14 h-1 rounded-full bg-apple-hover overflow-hidden"><div class="h-full rounded-full ${energyBarColor(energyPercent)}" style="width:${energyPercent}%"></div></div>
        <span class="font-mono text-[12px] tabular-nums text-apple-secondary">${energyPercent}%</span>
      </div>
    </td>
    <td class="px-3 py-3.5">
      <span class="px-2.5 py-0.5 rounded-full text-[12px] font-medium whitespace-nowrap ${mix.classes}" title="${escapeHtml(mix.title)}">${escapeHtml(mix.label)}</span>
    </td>
    <td class="px-3 py-3.5 font-mono text-[13px] tabular-nums text-apple-secondary">${formatDuration(slot.duration_beats, slot.bpm)}</td>
    <td class="pl-3 pr-5 py-3.5 text-right">
      <div class="inline-flex items-center gap-1.5">
        ${approval}
        <button type="button" data-action="remove" data-index="${slot.index}" aria-label="Quitar ${title}" title="Quitar de la lista" class="w-7 h-7 rounded-full text-apple-muted hover:text-apple-red hover:bg-apple-elevated inline-flex items-center justify-center transition-colors">
          <span class="material-symbols-outlined text-[16px]" aria-hidden="true">close</span>
        </button>
      </div>
    </td>
  </tr>`;
}

function updateFilterButtons() {
  $$(".prep-filter-btn").forEach((button) => {
    const active = button.dataset.filter === selectedFilter;
    button.classList.toggle("is-active", active);
    button.setAttribute("aria-pressed", String(active));
  });
}

function renderLibrary(state) {
  const slots = state.slots;
  const pending = state.pending_count;
  const visible = filteredSlots(slots);
  const tempoCount = slots.filter(
    (slot) => slot.index > 0 && Math.abs(slot.bpm - slots[slot.index - 1].bpm) > BPM_COMFORT_GAP,
  ).length;
  setText("#filter-count-all", String(slots.length));
  setText("#filter-count-approved", String(slots.length - pending));
  setText("#filter-count-pending", String(pending));
  setText("#filter-count-tempo", String(tempoCount));
  setText(
    "#prep-count",
    visible.length === slots.length
      ? `${slots.length} ${slots.length === 1 ? "pista" : "pistas"}`
      : `${visible.length} de ${slots.length} pistas`,
  );
  const approveAll = $("#approve-all");
  if (approveAll) approveAll.disabled = pending === 0 || slots.length === 0;
  const clearList = $("#clear-list");
  if (clearList) clearList.disabled = slots.length === 0;
  const tableWrap = $("#track-table-wrap");
  if (tableWrap) tableWrap.classList.toggle("hidden", slots.length === 0);
  const emptyState = $("#prep-empty-state");
  if (emptyState) emptyState.hidden = slots.length !== 0;
  const tbody = $("#track-tbody");
  if (tbody) {
    if (slots.length === 0) {
      tbody.innerHTML = "";
    } else if (visible.length === 0) {
      tbody.innerHTML = '<tr class="no-results-row"><td colspan="8" class="px-5 py-8 text-center text-[12px] text-apple-secondary">No hay pistas que coincidan con la búsqueda o el filtro.</td></tr>';
    } else {
      tbody.innerHTML = visible.map((slot) => renderTrackRow(slot, state)).join("");
    }
  }
  updateFilterButtons();
  renderPrepareSummary(state);
  renderEnergy(slots, state.selected_index, state);
  renderTransport(state);
}

function filteredSlots(slots) {
  const query = searchQuery.trim().toLocaleLowerCase();
  return slots.filter((slot) => {
    if (selectedFilter === "pending" && slot.approved) return false;
    if (selectedFilter === "approved" && !slot.approved) return false;
    if (selectedFilter === "tempo") {
      const previous = slot.index > 0 ? slots[slot.index - 1] : null;
      if (!previous || Math.abs(slot.bpm - previous.bpm) <= BPM_COMFORT_GAP) return false;
    }
    return !query || `${slot.title} ${slot.path} ${slot.camelot} ${formatKey(slot)} ${slot.bpm}`
      .toLocaleLowerCase().includes(query);
  });
}

// Pantalla 2 (Etapa 2 del flujo): métricas, nombre y CTA del resumen.
function renderPrepareStage(state, summary, count) {
  setText("#stage2-tracks", String(count));
  const rawSeconds = state.slots.reduce(
    (sum, slot) => sum + slot.duration_beats * 60 / slot.bpm,
    0,
  );
  setText("#stage2-total", count ? formatTime(rawSeconds) : "00:00");
  const approxMinutes = Math.round((summary.estimated_duration_seconds || 0) / 60);
  setText("#stage2-estimated", `~${approxMinutes} min`);
  const continueBtn = $("#stage2-continue");
  if (continueBtn) continueBtn.disabled = count === 0;
  const nameInput = $("#stage2-name-input");
  if (nameInput && document.activeElement !== nameInput) {
    nameInput.value = state.set_name || DEFAULT_SET_NAME;
  }
  const setName = state.set_name || DEFAULT_SET_NAME;
  setText("#hero-set-name", setName);
  setText("#summary-set-name", setName);
  setText("#rail-set-name", setName);
}

function summarizeSet(state) {
  if (state.summary) return state.summary;
  const fallback = {
    track_count: state.slots.length,
    estimated_duration_seconds: 0,
    average_energy: 0,
    bpm_min: null,
    bpm_max: null,
    overlap_bars: [],
  };
  if (!state.slots.length) return fallback;
  const totalDuration = state.slots.reduce(
    (sum, slot) => sum + slot.duration_beats * 60 / slot.bpm,
    0,
  );
  const energies = state.slots.map((slot) => slot.energy);
  const bpms = state.slots.map((slot) => slot.bpm);
  return {
    track_count: state.slots.length,
    estimated_duration_seconds: totalDuration,
    average_energy: energies.reduce((a, b) => a + b, 0) / energies.length,
    bpm_min: Math.min(...bpms),
    bpm_max: Math.max(...bpms),
    overlap_bars: [],
  };
}

function renderPrepareSummary(state) {
  const summary = summarizeSet(state);
  const slots = state.slots;
  const count = slots.length;
  const approved = state.approved_count;
  const gateReady = Boolean(state.gate_ready);
  const duration = count ? formatTime(summary.estimated_duration_seconds) : "00:00";
  const targetSeconds = targetDurationMinutes * 60;
  const progress = targetSeconds > 0
    ? Math.max(0, Math.min(100, summary.estimated_duration_seconds / targetSeconds * 100))
    : 0;
  setText("#prep-duration-readout", duration);
  setText("#prep-duration-target", `/ ${targetDurationMinutes} min`);
  const bar = $("#prep-duration-bar");
  if (bar) bar.style.width = `${progress.toFixed(1)}%`;
  setText("#rail-set-meta", duration);
  const gateCount = $("#summary-gate");
  if (gateCount) {
    gateCount.textContent = `${approved}/${count} listas`;
    gateCount.style.color = gateReady ? "#30D158" : "#8E8E93";
  }
  const railDot = $("#rail-set-dot");
  if (railDot) {
    railDot.classList.toggle("bg-apple-green", gateReady);
    railDot.classList.toggle("bg-apple-amber", !gateReady);
  }
  const gateDot = $("#gate-summary-dot");
  if (gateDot) {
    gateDot.classList.toggle("bg-apple-green", gateReady);
    gateDot.classList.toggle("bg-apple-amber", !gateReady);
  }
  setText(
    "#sidebar-gate",
    gateReady
      ? `Gate listo · ${approved}/${count}`
      : `Gate pendiente · ${approved}/${count}`,
  );
  const sidebarGate = $("#sidebar-gate");
  if (sidebarGate) {
    sidebarGate.title = `${approved} de ${count} posiciones aprobadas`;
  }
  renderPrepareStage(state, summary, count);
  if (count === 0) {
    setText("#hero-subtitle", "Importa pistas para analizar BPM, tonalidad y energía.");
    return;
  }
  const first = slots[0];
  const last = slots[count - 1];
  const firstPct = Math.round(clamp01(first.energy) * 100);
  const lastPct = Math.round(clamp01(last.energy) * 100);
  const delta = last.bpm - first.bpm;
  const signedDelta = `${delta >= 0 ? "+" : ""}${delta.toFixed(1)} BPM`;
  const subtitle = count === 1
    ? `${profileLabel(activeEnergyProfile)} · ${firstPct}% de energía · ${first.bpm.toFixed(1)} BPM`
    : `Curva de ${profileLabel(activeEnergyProfile).toLowerCase()} · ${firstPct}% → ${lastPct}% de energía · Δ ${signedDelta}`;
  setText("#hero-subtitle", subtitle);
}

function smoothCurvePath(points) {
  if (!points.length) return "";
  if (points.length === 1) return `M ${points[0].x.toFixed(1)} ${points[0].y.toFixed(1)}`;
  let path = `M ${points[0].x.toFixed(1)} ${points[0].y.toFixed(1)}`;
  for (let index = 0; index < points.length - 1; index += 1) {
    const before = points[index - 1] || points[index];
    const start = points[index];
    const end = points[index + 1];
    const after = points[index + 2] || end;
    const controlOneX = start.x + (end.x - before.x) / 6;
    const controlOneY = start.y + (end.y - before.y) / 6;
    const controlTwoX = end.x - (after.x - start.x) / 6;
    const controlTwoY = end.y - (after.y - start.y) / 6;
    path += ` C ${controlOneX.toFixed(1)} ${controlOneY.toFixed(1)}, ${controlTwoX.toFixed(1)} ${controlTwoY.toFixed(1)}, ${end.x.toFixed(1)} ${end.y.toFixed(1)}`;
  }
  return path;
}

function energyToY(energy) {
  const percent = clamp01(energy) * 100;
  const bounded = Math.max(
    ENERGY_CHART.minEnergyPct,
    Math.min(ENERGY_CHART.maxEnergyPct, percent),
  );
  return Math.round(
    ENERGY_CHART.baseY
    - ((bounded - ENERGY_CHART.midEnergyPct) / ENERGY_CHART.spanEnergyPct)
      * ENERGY_CHART.amplitudePct,
  );
}

function energyCurveTarget(progress) {
  return ENERGY_CHART.curveStartRatio
    + (ENERGY_CHART.curveEndRatio - ENERGY_CHART.curveStartRatio) * clamp01(progress);
}

function sampleEnvelope(envelope, ratio) {
  if (!envelope.length) return 0;
  const position = clamp01(ratio) * (envelope.length - 1);
  const lower = Math.floor(position);
  const upper = Math.min(envelope.length - 1, lower + 1);
  const fraction = position - lower;
  return clamp01(envelope[lower] * (1 - fraction) + envelope[upper] * fraction);
}

function svgElement(name, attributes, text) {
  const element = document.createElementNS("http://www.w3.org/2000/svg", name);
  for (const [attribute, value] of Object.entries(attributes)) {
    if (value !== undefined && value !== null) element.setAttribute(attribute, String(value));
  }
  if (text !== undefined && text !== null) element.textContent = text;
  return element;
}

function renderAuditionBars(slot) {
  const bars = $("#audition-bars");
  if (!bars) return;
  bars.replaceChildren();
  if (!slot) return;
  const envelope = slot.envelope && slot.envelope.length
    ? slot.envelope
    : [clamp01(slot.energy)];
  for (let index = 0; index < AUDITION_BAR_COUNT; index += 1) {
    const from = Math.floor(index * envelope.length / AUDITION_BAR_COUNT);
    const to = Math.max(from + 1, Math.floor((index + 1) * envelope.length / AUDITION_BAR_COUNT));
    let peak = 0;
    for (let cursor = from; cursor < to && cursor < envelope.length; cursor += 1) {
      peak = Math.max(peak, clamp01(envelope[cursor]));
    }
    const ratio = index / Math.max(1, AUDITION_BAR_COUNT - 1);
    const colorClass = ratio < 0.26
      ? "is-green"
      : ratio < 0.72 ? "is-blue" : "is-amber";
    const bar = document.createElement("i");
    bar.className = `audition-bar ${colorClass}`;
    bar.style.height = `${Math.max(3, Math.round(3 + peak * 17))}px`;
    bars.append(bar);
  }
}

function renderAuditionSegments(slot) {
  const container = $("#audition-segments");
  if (!container) return;
  container.replaceChildren();
  if (!slot) return;
  for (const segment of slot.segments || []) {
    const label = SEGMENT_NAMES[segment.kind] || segment.kind;
    const tag = document.createElement("span");
    tag.className = "audition-segment";
    tag.textContent = label;
    tag.title = `${label}: ${formatDuration(segment.start_beat, slot.bpm)}–${formatDuration(segment.end_beat, slot.bpm)}`;
    container.append(tag);
  }
}

function renderEnergy(slots, selectedIndex, state) {
  const line = $("#energy-curve-line");
  if (!line) return;
  const glow = $("#energy-curve-glow");
  const micro = $("#energy-curve-micro");
  const area = $("#energy-curve-area");
  const target = $("#energy-curve-target");
  const segments = $("#energy-curve-segments");
  const guides = $("#energy-curve-guides");
  const bars = $("#energy-curve-bars");
  const transitions = $("#energy-curve-transitions");
  const nodes = $("#energy-curve-nodes");
  const timeline = $("#energy-timeline");
  const cards = $("#energy-track-cards");
  const emptyState = $("#energy-empty-state");
  const chart = $("#energy-curve-svg");
  const summary = summarizeSet(state || { slots, summary: null });
  const resetGroups = [segments, guides, bars, transitions, nodes, timeline, cards];
  for (const group of resetGroups) {
    if (group) group.replaceChildren();
  }
  line.setAttribute("d", "");
  if (glow) glow.setAttribute("d", "");
  if (micro) micro.setAttribute("d", "");
  area.setAttribute("d", "");
  if (target) target.setAttribute("d", "");
  if (chart) chart.classList.toggle("is-empty", slots.length === 0);
  if (emptyState) emptyState.style.display = slots.length === 0 ? "" : "none";
  if (cards) cards.replaceChildren();
  const sequenceEmpty = $("#sequence-empty");
  if (sequenceEmpty) sequenceEmpty.hidden = slots.length > 0;

  if (slots.length === 0) {
    setText("#energy-summary", "Sin pistas");
    setText("#energy-telemetry-avg", "ENERGÍA MEDIA --");
    setText("#energy-telemetry-peak", "PICO --");
    setText("#energy-telemetry-bpm", "Δ -- BPM");
    return;
  }

  const { startX, endX, baselineY, barCount } = ENERGY_CHART;
  const count = slots.length;
  const stepX = count > 1 ? (endX - startX) / (count - 1) : 0;
  const points = slots.map((slot, idx) => ({
    slot,
    x: Math.round(count === 1 ? (startX + endX) / 2 : startX + idx * stepX),
    y: energyToY(slot.energy),
    energyPercent: Math.round(clamp01(slot.energy) * 100),
    idx,
  }));
  const firstPoint = points[0];
  const lastPoint = points[count - 1];
  const trackSpanStart = Math.max(8, firstPoint.x - 44);
  const trackSpanEnd = Math.min(752, lastPoint.x + 44);
  const linePath = smoothCurvePath(points);
  const areaPath = `${linePath} L ${lastPoint.x} ${baselineY} L ${firstPoint.x} ${baselineY} Z`;
  line.setAttribute("d", linePath);
  if (glow) glow.setAttribute("d", linePath);
  area.setAttribute("d", areaPath);

  if (target) {
    const targetStartY = energyToY(energyCurveTarget(0));
    const targetEndY = energyToY(energyCurveTarget(1));
    target.setAttribute("d", `M ${startX} ${targetStartY} L ${endX} ${targetEndY}`);
  }

  if (segments) {
    const halfStep = stepX / 2;
    points.forEach((point, idx) => {
      let segX;
      let segW;
      if (count === 1) {
        segX = trackSpanStart;
        segW = trackSpanEnd - trackSpanStart;
      } else if (idx === 0) {
        segX = Math.max(0, point.x - 48);
        segW = Math.round(halfStep + 48);
      } else if (idx === count - 1) {
        segX = Math.max(0, Math.round(point.x - halfStep));
        segW = Math.round(halfStep + 48);
      } else {
        segX = Math.max(0, Math.round(point.x - halfStep));
        segW = Math.round(stepX);
      }
      if (point.slot.index === selectedIndex) {
        segments.append(svgElement("rect", {
          x: segX,
          y: 14,
          width: segW,
          height: baselineY - 14,
          fill: "url(#activeSegmentGrad)",
          rx: 4,
        }));
      }
      if (idx > 0) {
        const mixX = Math.round((points[idx - 1].x + point.x) / 2);
        const overlapBars = Array.isArray(summary.overlap_bars)
          ? summary.overlap_bars[idx - 1]
          : null;
        const band = svgElement("rect", {
          x: mixX - 16,
          y: 14,
          width: 32,
          height: baselineY - 14,
          fill: "rgba(255,255,255,0.025)",
        });
        if (overlapBars !== null && overlapBars !== undefined) {
          band.append(svgElement(
            "title",
            {},
            overlapBars > 0
              ? `Cruce estimado: ${overlapBars} compases`
              : "Sin solape estimado entre estas pistas",
          ));
        }
        segments.append(band);
      }
    });
  }

  if (guides) {
    points.forEach((point) => {
      guides.append(svgElement("line", {
        x1: point.x,
        y1: point.y + 7,
        x2: point.x,
        y2: baselineY,
        stroke: point.slot.index === selectedIndex
          ? "rgba(10,132,255,0.35)"
          : "rgba(255,255,255,0.12)",
        "stroke-width": 1,
        "stroke-dasharray": "2 3",
      }));
    });
  }

  if (bars) {
    const microPoints = [];
    for (let barIndex = 0; barIndex <= barCount; barIndex += 1) {
      const u = barIndex / barCount;
      const bx = Math.round(trackSpanStart + u * (trackSpanEnd - trackSpanStart));
      let nearest = 0;
      let localRatio = 0.5;
      let interpY = firstPoint.y;
      if (count === 1) {
        localRatio = clamp01((bx - trackSpanStart) / Math.max(1, trackSpanEnd - trackSpanStart));
      } else {
        const raw = (bx - startX) / stepX;
        nearest = Math.max(0, Math.min(count - 1, Math.round(raw)));
        localRatio = clamp01(raw - nearest + 0.5);
        const i0 = Math.max(0, Math.min(count - 1, Math.floor(raw)));
        const i1 = Math.min(count - 1, i0 + 1);
        const frac = clamp01(raw - i0);
        interpY = points[i0].y * (1 - frac) + points[i1].y * frac;
      }
      const slot = slots[nearest];
      const envelope = slot.envelope && slot.envelope.length
        ? slot.envelope
        : [clamp01(slot.energy)];
      const envelopeValue = sampleEnvelope(envelope, localRatio);
      const availableHeight = Math.max(12, baselineY - interpY + 4);
      const barHeight = Math.min(
        baselineY - 16,
        Math.max(5, Math.round(availableHeight * (0.28 + envelopeValue * 0.68) * 0.86)),
      );
      const barTopY = baselineY - barHeight;
      const isNearActive = slot.index === selectedIndex;
      const color = u < 0.26 ? "#30D158" : u < 0.72 ? "#0A84FF" : "#FF9F0A";
      const opacity = isNearActive
        ? (0.5 + envelopeValue * 0.34).toFixed(2)
        : (0.24 + envelopeValue * 0.24).toFixed(2);
      bars.append(svgElement("rect", {
        x: bx - 1.25,
        y: barTopY,
        width: 2.5,
        height: barHeight,
        rx: 1.25,
        fill: color,
        "fill-opacity": opacity,
      }));
      if (envelopeValue > 0.72) {
        bars.append(svgElement("rect", {
          x: bx - 1.25,
          y: Math.max(16, barTopY - 2.5),
          width: 2.5,
          height: 1.5,
          rx: 0.75,
          fill: "#F5F5F7",
          "fill-opacity": isNearActive ? 0.65 : 0.32,
        }));
      }
      if (barIndex % 2 === 0) {
        microPoints.push({ x: bx, y: Math.max(18, barTopY - 1) });
      }
    }
    if (micro && microPoints.length > 1) micro.setAttribute("d", smoothCurvePath(microPoints));
  }

  if (transitions && count > 1) {
    const stride = stepX >= 34 ? 1 : Math.max(1, Math.ceil(34 / Math.max(1, stepX)));
    for (let index = 1; index < count; index += stride) {
      const previousPoint = points[index - 1];
      const point = points[index];
      const middleX = Math.round((previousPoint.x + point.x) / 2);
      const middleY = Math.round((previousPoint.y + point.y) / 2);
      const bpmDiff = point.slot.bpm - previousPoint.slot.bpm;
      const diffLabel = `${bpmDiff >= 0 ? "+" : ""}${bpmDiff.toFixed(1)}`;
      const group = svgElement("g", {});
      group.append(
        svgElement(
          "title",
          {},
          `${displayTitle(previousPoint.slot)} → ${displayTitle(point.slot)} · ${diffLabel} BPM`,
        ),
        svgElement("rect", {
          x: middleX - 19,
          y: middleY - 9,
          width: 38,
          height: 18,
          rx: 9,
          fill: "#1B1B1F",
          stroke: "rgba(255,255,255,0.14)",
          "stroke-width": 1,
        }),
        svgElement("text", {
          x: middleX,
          y: middleY + 3,
          "text-anchor": "middle",
          fill: Math.abs(bpmDiff) <= BPM_COMFORT_GAP ? "#30D158" : "#FF9F0A",
          "font-size": 9,
          "font-weight": 600,
          "font-family": "IBM Plex Mono, monospace",
        }, diffLabel),
      );
      transitions.append(group);
    }
  }

  if (nodes) {
    points.forEach((point) => {
      const nodeColor = point.idx === 0
        ? "#30D158"
        : point.idx === count - 1 ? "#FF9F0A" : "#0A84FF";
      const isSelected = point.slot.index === selectedIndex;
      const group = svgElement("g", {
        class: "energy-node",
        role: "button",
        tabindex: 0,
        "data-index": point.slot.index,
        "aria-label": `Seleccionar posición ${String(point.idx + 1).padStart(2, "0")}: ${displayTitle(point.slot)}`,
      });
      group.append(svgElement(
        "title",
        {},
        `${displayTitle(point.slot)} · ${point.slot.bpm.toFixed(1)} BPM · ${formatKey(point.slot)} · ${point.energyPercent}% de energía`,
      ));
      if (isSelected) {
        group.append(svgElement("circle", {
          cx: point.x,
          cy: point.y,
          r: 13,
          fill: nodeColor,
          "fill-opacity": 0.26,
        }));
      }
      group.append(
        svgElement("circle", {
          cx: point.x,
          cy: point.y,
          r: isSelected ? 6.5 : 5.5,
          fill: nodeColor,
          stroke: "#09090B",
          "stroke-width": 2.5,
        }),
        svgElement("text", {
          x: point.x,
          y: Math.max(13, point.y - 13),
          "text-anchor": "middle",
          fill: isSelected ? "#FFFFFF" : "#F5F5F7",
          "font-size": 10,
          "font-weight": isSelected ? 700 : 600,
          "font-family": "IBM Plex Mono, monospace",
        }, `${point.energyPercent}%`),
      );
      group.addEventListener("click", () => selectSlot(point.slot.index));
      group.addEventListener("keydown", (event) => {
        if (event.key !== "Enter" && event.key !== " ") return;
        event.preventDefault();
        selectSlot(point.slot.index);
      });
      nodes.append(group);
    });
  }

  if (timeline) {
    const rawTotal = slots.reduce(
      (sum, slot) => sum + slot.duration_beats * 60 / slot.bpm,
      0,
    );
    const estimatedTotal = summary.estimated_duration_seconds || rawTotal;
    for (let tick = 0; tick < TIMELINE_TICK_COUNT; tick += 1) {
      const ratio = tick / (TIMELINE_TICK_COUNT - 1);
      const x = Math.round(startX + (endX - startX) * ratio);
      timeline.append(svgElement("text", {
        x,
        y: 182,
        "text-anchor": "middle",
        class: "energy-timeline-label",
      }, formatTime(estimatedTotal * ratio)));
    }
  }

  if (cards) {
    points.forEach((point) => {
      const slot = point.slot;
      const isSelected = slot.index === selectedIndex;
      const title = escapeHtml(displayTitle(slot));
      const card = document.createElement("div");
      card.className = [
        "sequence-card",
        "rounded-xl",
        "p-3",
        "flex",
        "flex-col",
        "gap-1.5",
        "cursor-grab",
        "active:cursor-grabbing",
        "transition-colors",
        "border",
        isSelected
          ? "is-selected bg-apple-elevated border-apple-blue/60"
          : "bg-apple-bg/70 border-apple-hairline hover:border-apple-hairlineStrong",
      ].join(" ");
      card.dataset.index = String(slot.index);
      card.draggable = true;
      card.tabIndex = 0;
      card.setAttribute("role", "button");
      card.setAttribute("aria-label", `Seleccionar posición ${String(point.idx + 1).padStart(2, "0")}: ${displayTitle(slot)}`);
      card.innerHTML = `<div class="flex items-center justify-between gap-2">
          <div class="inline-flex items-center gap-1">
            <span class="material-symbols-outlined text-[13px] text-apple-muted" aria-hidden="true">drag_indicator</span>
            <span class="text-[11px] font-semibold font-mono text-apple-blueText">${String(point.idx + 1).padStart(2, "0")}</span>
          </div>
          <span class="font-mono text-[11px] tabular-nums text-apple-secondary">${slot.bpm.toFixed(1)} · ${escapeHtml(formatKey(slot))}</span>
        </div>
        <span class="sequence-card-title text-[13px] font-medium text-apple-text leading-snug" title="${title}">${title}</span>
        <div class="flex items-center justify-between pt-1">
          <span class="font-mono text-[11px] tabular-nums text-apple-secondary">${point.energyPercent}%</span>
          <div class="inline-flex items-center gap-1">
            <button type="button" data-action="move-prev" data-index="${point.idx}" aria-label="Mover ${title} antes" title="Mover antes" class="w-6 h-6 rounded-full bg-apple-elevated border border-apple-hairlineStrong text-apple-text hover:bg-apple-hover text-[11px] font-mono disabled:opacity-25 transition-colors"${point.idx === 0 ? " disabled" : ""}>←</button>
            <button type="button" data-action="move-next" data-index="${point.idx}" aria-label="Mover ${title} después" title="Mover después" class="w-6 h-6 rounded-full bg-apple-elevated border border-apple-hairlineStrong text-apple-text hover:bg-apple-hover text-[11px] font-mono disabled:opacity-25 transition-colors"${point.idx === count - 1 ? " disabled" : ""}>→</button>
          </div>
        </div>`;
      cards.append(card);
    });
  }

  const first = slots[0];
  const last = slots[count - 1];
  const firstPercent = Math.round(clamp01(first.energy) * 100);
  const lastPercent = Math.round(clamp01(last.energy) * 100);
  const energyDelta = last.bpm - first.bpm;
  const signedDelta = `${energyDelta >= 0 ? "+" : ""}${energyDelta.toFixed(1)} BPM`;
  setText(
    "#energy-summary",
    count === 1
      ? `${firstPercent}% · ${first.bpm.toFixed(1)} BPM`
      : `${firstPercent}% → ${lastPercent}% · Δ ${signedDelta}`,
  );
  const averageEnergy = Math.round(clamp01(summary.average_energy) * 100);
  const peakEnergy = Math.round(Math.max(...slots.map((slot) => clamp01(slot.energy))) * 100);
  const bpmMin = summary.bpm_min === null || summary.bpm_min === undefined
    ? Math.min(...slots.map((slot) => slot.bpm))
    : summary.bpm_min;
  const bpmMax = summary.bpm_max === null || summary.bpm_max === undefined
    ? Math.max(...slots.map((slot) => slot.bpm))
    : summary.bpm_max;
  const bpmRange = Math.max(0, bpmMax - bpmMin);
  setText("#energy-telemetry-avg", `ENERGÍA MEDIA ${averageEnergy}%`);
  setText("#energy-telemetry-peak", `PICO ${peakEnergy}%`);
  setText("#energy-telemetry-bpm", `Δ ${bpmRange >= 0 ? "+" : ""}${bpmRange.toFixed(1)} BPM`);
}

function renderTransport(state) {
  const slot = selectedSlot(state);
  const playButton = $("#audition-play-btn");
  if (!playButton) return;
  playButton.disabled = !slot;
  const cueButton = $("#audition-cue");
  if (cueButton) cueButton.disabled = !slot;
  setText("#audition-title", slot ? displayTitle(slot) : "Sin pista seleccionada");
  setText(
    "#audition-meta",
    slot
      ? `Pista ${String(slot.index + 1).padStart(2, "0")} · ${slot.bpm.toFixed(1)} BPM · ${formatKey(slot)}`
      : "Elige una pista de la lista",
  );
  renderAuditionBars(slot);
  renderAuditionSegments(slot);
  const duration = $("#audition-dur");
  if (duration) {
    duration.textContent = slot
      ? formatTime(Math.max(0, slot.exit_beat - slot.entry_beat) * 60 / slot.bpm)
      : "--:--";
  }
  updateTransportProgress(state);
}

function updateTransportProgress(state) {
  const slot = selectedSlot(state);
  const playback = state && state.playback ? state.playback.A : null;
  const playing = Boolean(playback && playback.playing);
  const icon = $("#audition-play-icon");
  if (icon) icon.textContent = playing ? "pause" : "play_arrow";
  const playButton = $("#audition-play-btn");
  if (playButton) {
    playButton.classList.toggle("is-playing", playing);
    playButton.setAttribute(
      "aria-label",
      playing ? "Pausar pre-escucha" : "Reproducir pre-escucha",
    );
  }
  const time = $("#audition-time");
  const playhead = $("#audition-playhead");
  const bars = $$("#audition-bars .audition-bar");
  if (!slot) {
    if (time) time.textContent = "00:00";
    if (playhead) playhead.style.left = "0%";
    bars.forEach((bar) => bar.classList.remove("is-played"));
    return;
  }
  const position = playback ? Number(playback.position_beats) || 0 : slot.entry_beat;
  const span = Math.max(1, slot.exit_beat - slot.entry_beat);
  const ratio = clamp01((position - slot.entry_beat) / span);
  if (time) {
    time.textContent = formatTime(Math.max(0, (position - slot.entry_beat) * 60 / slot.bpm));
  }
  if (playhead) playhead.style.left = `${(ratio * 100).toFixed(1)}%`;
  const playedCount = Math.round(ratio * bars.length);
  bars.forEach((bar, index) => bar.classList.toggle("is-played", index < playedCount));
}

function renderLevels(levels) {
  const safe = Array.isArray(levels) ? levels : [0, 0];
  const left = clamp01(safe[0]);
  const right = clamp01(safe[1]);
  updateMeter($("#vu-left"), left);
  updateMeter($("#vu-right"), right);
  const peak = Math.max(left, right);
  const label = peak > 0.001 ? `${(20 * Math.log10(peak)).toFixed(1)} dB`.replace("-", "−") : "−∞ dB";
  setText("#master-db", label);
}

function updateMeter(element, level) {
  if (!element) return;
  if (element.childElementCount !== VU_SEGMENT_COUNT) {
    element.replaceChildren(...Array.from({ length: VU_SEGMENT_COUNT }, () => {
      const segment = document.createElement("span");
      segment.className = "vu-seg";
      return segment;
    }));
  }
  const active = Math.round(clamp01(level) * VU_SEGMENT_COUNT);
  [...element.children].forEach((segment, index) => {
    const fromBottom = VU_SEGMENT_COUNT - 1 - index;
    let tone = "is-green";
    if (fromBottom >= VU_GREEN_SEGMENTS + VU_AMBER_SEGMENTS) tone = "is-red";
    else if (fromBottom >= VU_GREEN_SEGMENTS) tone = "is-amber";
    segment.classList.toggle("is-on", fromBottom < active);
    segment.classList.remove("is-green", "is-amber", "is-red");
    segment.classList.add(tone);
  });
}

function switchTab(tab) {
  const isPrepare = tab === "prepare";
  document.body.classList.toggle("prep-mode", isPrepare);
  syncPrepareView();
  $("#mix-view").classList.toggle("hidden", isPrepare);
  $$("#main-nav button").forEach((btn) => {
    const active = btn.dataset.tab === tab;
    btn.classList.toggle("is-active", active);
    btn.setAttribute("aria-pressed", String(active));
  });
  document.title = isPrepare ? "Trelew Deck — Preparación" : "Trelew Deck — Cabina";
  if (isPrepare) {
    if (flowStep > 1) updateFlowStep(2);
  } else {
    updateFlowStep(4);
  }
  if (!appState) return;
  if (isPrepare) {
    renderLibrary(appState);
    renderTransport(appState);
  } else {
    renderGateNotice(appState);
    renderAutomix(appState);
    renderLiveTracks(appState);
    renderWaveforms(appState);
    renderDecks(appState);
  }
}

/* ==========================================================================
   Flujo guiado de 4 pasos: ① Soltar pista → ② Preparar → ③ Tono → ④ Cabina
   ========================================================================== */
const FLOW_STEP_COUNT = 4;
const STAGE_STATUS_DEFAULT = "WAV · FLAC · AIFF · MP3 · M4A";
const DEFAULT_SET_NAME = "Set actual";
let flowStep = 1;
// Sub-estado del paso 2: resumen (pantalla propia) vs. biblioteca/curva.
let prepareStageOpen = true;
// El diálogo Organizar Set se superpone a la sección Preparar; al cerrarlo
// hay que volver al sitio exacto desde el que se abrió (resumen o biblioteca).
let organizeDialogOpen = false;

function stageHasTracks() {
  return Boolean(appState && Array.isArray(appState.slots) && appState.slots.length > 0);
}

function stageTrackLabel(count) {
  return `${String(count)} pista${count === 1 ? "" : "s"}`;
}

function syncStageContinue() {
  const button = $("#stage-continue");
  if (!button) return;
  const hasTracks = stageHasTracks();
  button.classList.toggle("hidden", !hasTracks);
  const label = $("#stage-continue-label");
  if (label) {
    label.textContent = hasTracks
      ? `Continuar con ${stageTrackLabel(appState.slots.length)}`
      : "Continuar";
  }
  const status = $("#stage-status");
  if (status) {
    status.textContent = hasTracks
      ? `${stageTrackLabel(appState.slots.length)} lista${appState.slots.length === 1 ? "" : "s"} · ${STAGE_STATUS_DEFAULT}`
      : STAGE_STATUS_DEFAULT;
  }
}

// El paso 3 es el diálogo Organizar Set sobre la misma sección Preparar.
function inPrepareSection() {
  return flowStep === 2 || flowStep === 3;
}

function syncPrepareStage() {
  const stage = $("#prepare-stage");
  if (!stage) return;
  const visible = inPrepareSection() && prepareStageOpen && !organizeDialogOpen;
  stage.classList.toggle("hidden", !visible);
}

function setPrepareStage(open) {
  prepareStageOpen = Boolean(open);
  syncPrepareStage();
  syncPrepareView();
}

// Confirma el nombre editado en la Etapa 2 (Enter o blur del campo).
function commitStageName() {
  const input = $("#stage2-name-input");
  if (!input) return;
  // Misma normalización que RenameSet: colapsa espacios y recorta los bordes.
  const value = input.value.trim().replace(/\s+/g, " ");
  const current = (appState && appState.set_name) || DEFAULT_SET_NAME;
  if (!value) {
    input.value = current;
    return;
  }
  if (value === current) return;
  invoke("rename_set", value);
}

function syncPrepareView() {
  const prepareView = $("#prepare-view");
  if (!prepareView) return;
  const prepareRequested = document.body.classList.contains("prep-mode");
  prepareView.classList.toggle(
    "hidden",
    !(prepareRequested && flowStep === 2 && !prepareStageOpen && !organizeDialogOpen),
  );
}

function updateFlowStep(step) {
  const target = Number(step);
  if (!Number.isInteger(target) || target < 1 || target > FLOW_STEP_COUNT) return;
  flowStep = target;

  $$("#flow-stepper .flow-step").forEach((button) => {
    const value = Number(button.dataset.flowStep);
    const active = value === flowStep;
    button.classList.toggle("is-active", active);
    button.classList.toggle("is-done", value < flowStep);
    if (active) button.setAttribute("aria-current", "step");
    else button.removeAttribute("aria-current");
  });

  const stepper = $("#flow-stepper");
  if (stepper) stepper.classList.toggle("is-compact", flowStep === 4);

  const stage = $("#drop-stage");
  if (stage) stage.classList.toggle("hidden", flowStep !== 1);
  syncStageContinue();
  syncPrepareStage();
  syncPrepareView();
}

function advanceFlowAfterImport() {
  if (flowStep === 1) {
    prepareStageOpen = true;
    updateFlowStep(2);
  } else {
    syncStageContinue();
  }
}

function bindStageDrop() {
  const stepper = $("#flow-stepper");
  if (stepper) stepper.classList.toggle("is-compact", flowStep === 4);

  const stage = $("#drop-stage");
  if (!stage) return;
  const frame = $("#drop-frame");
  const setDragging = (on) => {
    if (frame) frame.classList.toggle("drag-over", on);
  };
  const hasFiles = (event) =>
    Boolean(event.dataTransfer) && [...event.dataTransfer.types].includes("Files");
  stage.addEventListener("dragenter", (event) => {
    if (!hasFiles(event)) return;
    event.preventDefault();
    setDragging(true);
  });
  stage.addEventListener("dragover", (event) => {
    if (hasFiles(event)) event.preventDefault();
  });
  stage.addEventListener("dragleave", (event) => {
    if (event.relatedTarget && stage.contains(event.relatedTarget)) return;
    setDragging(false);
  });
  stage.addEventListener("drop", (event) => {
    if (!event.dataTransfer || !event.dataTransfer.files.length) return;
    event.preventDefault();
    event.stopPropagation();
    setDragging(false);
    importDroppedFiles([...event.dataTransfer.files]).catch((error) => {
      notify(error && error.message ? error.message : String(error), true);
    });
  });
}

function goToFlowStep(step) {
  const target = Number(step);
  if (!Number.isInteger(target) || target < 1 || target > FLOW_STEP_COUNT) return;
  if (target !== 3) closeOrganizeDialog();
  if (target === 1) {
    updateFlowStep(1);
    return;
  }
  if (target === 4) {
    switchTab("mix");
    return;
  }
  switchTab("prepare");
  if (target === 3) openOrganizeDialog();
  else {
    // El paso 2 siempre aterriza en la pantalla de resumen.
    prepareStageOpen = true;
    updateFlowStep(2);
  }
}

function bindFlowStepper() {
  const stepper = $("#flow-stepper");
  if (!stepper) return;
  $$(".flow-step", stepper).forEach((button) => {
    button.addEventListener("click", () => goToFlowStep(button.dataset.flowStep));
  });
}

function bindStageActions() {
  bindEvent("#stage-choose-btn", "click", () => {
    importAudio().catch((error) => {
      notify(error && error.message ? error.message : String(error), true);
    });
  });
  bindEvent("#stage-continue", "click", () => goToFlowStep(2));
}

function knobToBackendEq(knobValue) {
  const k = clamp01(knobValue);
  if (k <= EQ_KILL_EPS) return 0.0;
  if (k >= EQ_DETENT_CENTER - EQ_KILL_EPS) return 1.0;
  return k / EQ_DETENT_CENTER;
}

function backendEqToKnob(backendValue) {
  const v = clamp01(backendValue);
  if (v <= EQ_KILL_EPS) return 0.0;
  if (v >= 1.0 - EQ_KILL_EPS) return EQ_DETENT_CENTER;
  return v * EQ_DETENT_CENTER;
}

function applyEqDetent(channel, band, rawKnob) {
  const k = clamp01(rawKnob);
  const locked = Boolean(eqDetentLocked[channel] && eqDetentLocked[channel][band]);
  const dist = Math.abs(k - EQ_DETENT_CENTER);
  if (locked) {
    if (dist <= EQ_DETENT_EXIT) return EQ_DETENT_CENTER;
    eqDetentLocked[channel][band] = false;
    return k;
  }
  if (dist <= EQ_DETENT_ENTER) {
    eqDetentLocked[channel][band] = true;
    return EQ_DETENT_CENTER;
  }
  return k;
}

function formatEqValue(value) {
  const v = clamp01(value);
  if (v <= EQ_KILL_EPS) return "KILL";
  if (v >= 1.0 - EQ_KILL_EPS) return "0.0 dB";
  const db = (v - 1.0) * EQ_RANGE_DB;
  return `${db.toFixed(1)} dB`.replace("-", "−");
}

function renderMixValues(channel) {
  const suffix = channel.toLowerCase();
  for (const band of ["high", "mid", "low"]) {
    const value = clamp01(controls[channel][band]);
    const knobPos = backendEqToKnob(value);
    const label = formatEqValue(value);
    setText(`#value-${band}-${suffix}`, label);
    const knob = $(`#knob-${band}-${suffix}`);
    if (knob) knob.style.transform = `rotate(${Math.round(-135 + knobPos * 270)}deg)`;
    const input = $(`#${band}-${suffix}`);
    if (input) {
      input.value = String(knobPos);
      input.setAttribute("aria-valuetext", label);
      const stage = input.closest(".hw-knob-stage");
      if (stage) stage.classList.toggle("is-detent", Math.abs(knobPos - EQ_DETENT_CENTER) <= EQ_KILL_EPS);
    }
    const killBtn = $(`button[data-kill-channel='${channel}'][data-kill-band='${band}']`);
    if (killBtn) killBtn.classList.toggle("is-active", value <= EQ_KILL_EPS);
  }
  const fader = $(`#fader-${suffix}`);
  if (fader) fader.value = String(clamp01(controls[channel].fader));
}

function bytesToBase64(bytes) {
  let binary = "";
  const stringChunkSize = 0x8000;
  for (let offset = 0; offset < bytes.length; offset += stringChunkSize) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + stringChunkSize));
  }
  return window.btoa(binary);
}

async function importAudio() {
  const state = await invoke("import_audio");
  if (state) {
    resetCandidateDisplay();
    advanceFlowAfterImport();
  }
}

let trackEditorIndex = null;

function openTrackEditor(index) {
  if (!appState || !Array.isArray(appState.slots)) return;
  const slot = appState.slots[index];
  if (!slot) return;
  trackEditorIndex = index;
  const dialog = $("#track-edit-dialog");
  const bpmInput = $("#track-edit-bpm");
  const keyInput = $("#track-edit-key");
  const errorEl = $("#track-edit-error");
  if (!dialog || !bpmInput || !keyInput) return;
  setText("#track-edit-title", `Editar BPM y tono · Pista ${String(index + 1).padStart(2, "0")}`);
  setText("#track-edit-path", displayTitle(slot));
  bpmInput.value = liveBaseBpm(slot).toFixed(1);
  keyInput.value = String(slot.camelot || "");
  if (errorEl) {
    errorEl.textContent = "";
    errorEl.hidden = true;
    errorEl.classList.add("hidden");
  }
  dialog.classList.remove("hidden");
  bpmInput.focus();
  bpmInput.select?.();
}

function closeTrackEditor() {
  const dialog = $("#track-edit-dialog");
  if (dialog) dialog.classList.add("hidden");
  trackEditorIndex = null;
}

async function saveTrackEditor(event) {
  if (event && typeof event.preventDefault === "function") event.preventDefault();
  if (trackEditorIndex === null) return;
  const bpmInput = $("#track-edit-bpm");
  const keyInput = $("#track-edit-key");
  const errorEl = $("#track-edit-error");
  const bpmValue = Number(bpmInput ? bpmInput.value : NaN);
  const keyValue = String(keyInput ? keyInput.value : "").trim().toUpperCase();
  const showError = (message) => {
    if (!errorEl) return;
    errorEl.textContent = message;
    errorEl.hidden = false;
    errorEl.classList.remove("hidden");
  };
  if (!Number.isFinite(bpmValue) || bpmValue <= 0) {
    showError("Ingresá un BPM válido (por ejemplo 142.0).");
    return;
  }
  if (!/^([1-9]|1[0-2])[AB]$/.test(keyValue)) {
    showError("Tono Camelot inválido. Usá formato 8A o 8B.");
    return;
  }
  try {
    await invoke("update_track_metadata", trackEditorIndex, bpmValue, keyValue);
    closeTrackEditor();
    notify("Override manual guardado.");
  } catch (error) {
    showError(String(error && error.message ? error.message : error));
  }
}

async function openLogs() {
  $("#logs-dialog").classList.remove("hidden");
  $("#logs-content").value = "Cargando registro...";
  $("#logs-close").focus();
  await refreshLogs();
}

function closeLogs() {
  $("#logs-dialog").classList.add("hidden");
  $("#logs-open").focus();
}

async function refreshLogs() {
  const logs = await invoke("get_logs");
  if (!logs) return;
  $("#logs-path").textContent = logs.path;
  $("#logs-content").value = logs.content;
}

async function copyLogs() {
  const field = $("#logs-content");
  try {
    if (!window.isSecureContext || !navigator.clipboard?.writeText) {
      throw new Error("El portapapeles no está disponible en este contexto.");
    }
    await navigator.clipboard.writeText(field.value);
    notify("Logs copiados al portapapeles.");
    return;
  } catch {
    field.focus();
    field.select();
    let copied = false;
    try {
      copied = document.execCommand("copy");
    } catch {
      copied = false;
    }
    if (copied) {
      notify("Logs copiados al portapapeles.");
      return;
    }
  }
  notify("No se pudieron copiar automáticamente. Selecciona el texto y copia manualmente.", true);
}

async function selectSlot(index) {
  if (!Number.isInteger(index) || index < 0) return;
  await invoke("select_slot", index);
}

async function togglePlayback(channel) {
  if (!appState) return;
  if (appState.automix && appState.automix.playing) {
    notify("Mezcla automática activa: pulsa «Detener mezcla» para controlar los decks manualmente.", true);
    return;
  }
  await invoke("toggle_playback", channel);
}

async function reanalyzeTrack(channel) {
  const result = await invoke("reanalyze_active_track", channel);
  if (result) notify(`BPM reanalizado en Deck ${channel}.`);
}

async function toggleAutomix() {
  if (!appState) return;
  if (!appState.slots.length) {
    notify("El set está vacío. Importa pistas en Preparar para iniciar la mezcla automática.", true);
    return;
  }
  await invoke("toggle_automix");
}

async function setMix(channel) {
  return invoke(
    "set_mix",
    channel,
    controls[channel].fader,
    controls[channel].low,
    controls[channel].mid,
    controls[channel].high,
  );
}

function openOrganizeDialog() {
  const dialog = $("#organize-dialog");
  if (!dialog) return;
  dialog.classList.remove("hidden");
  document.body.classList.remove("modal-open");
  organizeDialogOpen = true;
  if (durationAutoMode && appState && Array.isArray(appState.slots) && appState.slots.length > 0) {
    const autoMinutes = computeAvailableSetMinutes(appState);
    targetDurationMinutes = autoMinutes;
    const durationInput = $("#set-duration");
    if (durationInput) durationInput.value = String(autoMinutes);
  }
  syncPrepareStage();
  syncPrepareView();
  updateFlowStep(3);
  renderCamelotWheel(appState);
  updateSetPlanner();
  renderOrganizeContext();
  renderSelectionSummary();
  const panel = $("#organize-panel");
  if (panel) panel.focus({ preventScroll: true });
  // Auto-generar las primeras 4 combinaciones y sus curvas de energía al entrar a Etapa 3.
  const results = $("#candidate-results");
  const anchor = $("#set-anchor");
  const hasTracks = Boolean(appState && Array.isArray(appState.slots) && appState.slots.length >= 2);
  if (
    hasTracks
    && anchor
    && anchor.value
    && results
    && results.children.length === 0
    && !candidateSearchRunning
    && window.pywebview
    && window.pywebview.api
  ) {
    searchCandidates();
  }
}

function closeOrganizeDialog() {
  const dialog = $("#organize-dialog");
  if (!dialog || dialog.classList.contains("hidden")) return;
  dialog.classList.add("hidden");
  document.body.classList.remove("modal-open");
  organizeDialogOpen = false;
  updateFlowStep(2);
  syncPrepareStage();
  syncPrepareView();
  const opener = $("#auto-organize-btn");
  if (opener) opener.focus();
}

async function moveSlot(source, target) {
  if (!appState || source === target) return;
  if (!Number.isInteger(source) || !Number.isInteger(target)) return;
  const state = await invoke("move_slot", source, target);
  if (state) {
    resetCandidateDisplay();
    notify(
      `Pista movida a la posición ${String(target + 1).padStart(2, "0")}. Revisa y aprueba las posiciones afectadas.`,
    );
  }
}

function clearDropTargets() {
  $$("#energy-track-cards .sequence-card").forEach((card) => {
    card.classList.remove("is-drop-target", "is-dragging");
  });
  dragSourceIndex = null;
}

function bindTrackReorder() {
  const container = $("#energy-track-cards");
  if (!container) return;
  container.addEventListener("dragstart", (event) => {
    const card = event.target.closest(".sequence-card[data-index]");
    if (!card) return;
    dragSourceIndex = Number(card.dataset.index);
    card.classList.add("is-dragging");
    event.dataTransfer.effectAllowed = "move";
    event.dataTransfer.setData("text/plain", String(dragSourceIndex));
  });
  container.addEventListener("dragover", (event) => {
    if (dragSourceIndex === null) return;
    const card = event.target.closest(".sequence-card[data-index]");
    if (!card) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = "move";
    const targetIndex = Number(card.dataset.index);
    $$(".sequence-card", container).forEach((candidate) => {
      candidate.classList.toggle(
        "is-drop-target",
        candidate === card && targetIndex !== dragSourceIndex,
      );
    });
  });
  container.addEventListener("dragleave", (event) => {
    if (!event.relatedTarget || !container.contains(event.relatedTarget)) {
      $$(".sequence-card", container).forEach((card) => card.classList.remove("is-drop-target"));
    }
  });
  container.addEventListener("drop", async (event) => {
    if (dragSourceIndex === null) return;
    const card = event.target.closest(".sequence-card[data-index]");
    event.preventDefault();
    const source = dragSourceIndex;
    dragSourceIndex = null;
    clearDropTargets();
    if (!card) return;
    const target = Number(card.dataset.index);
    if (Number.isInteger(target) && target !== source) await moveSlot(source, target);
  });
  container.addEventListener("dragend", clearDropTargets);
}

function bindEvent(selector, eventName, handler) {
  const element = $(selector);
  if (element) element.addEventListener(eventName, handler);
}

function bindEvents() {
  bindEvent("#logs-open", "click", openLogs);
  bindEvent("#logs-close", "click", closeLogs);
  bindEvent("#logs-refresh", "click", refreshLogs);
  bindEvent("#logs-copy", "click", copyLogs);
  bindEvent("#organize-close", "click", closeOrganizeDialog);
  bindEvent("#organize-cancel", "click", closeOrganizeDialog);
  bindEvent("#auto-organize-btn", "click", openOrganizeDialog);
  bindEvent("#rename-set", "click", openOrganizeDialog);
  bindEvent("#rail-set-item", "click", openOrganizeDialog);
  bindEvent("#stage2-continue", "click", openOrganizeDialog);
  bindEvent("#stage2-dashboard", "click", () => setPrepareStage(false));
  bindEvent("#prepare-summary-btn", "click", () => setPrepareStage(true));
  bindEvent("#stage2-name-input", "keydown", (event) => {
    if (event.key !== "Enter") return;
    event.preventDefault();
    commitStageName();
  });
  bindEvent("#stage2-name-input", "blur", commitStageName);
  $$("[data-open-organize]").forEach((button) => {
    button.addEventListener("click", openOrganizeDialog);
  });
  bindEvent("#organize-dialog", "click", (event) => {
    if (event.target === event.currentTarget) closeOrganizeDialog();
  });
  bindEvent("#logs-dialog", "click", (event) => {
    if (event.target === event.currentTarget) closeLogs();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    const editor = $("#track-edit-dialog");
    if (editor && !editor.classList.contains("hidden")) {
      closeTrackEditor();
      return;
    }
    const logs = $("#logs-dialog");
    if (logs && !logs.classList.contains("hidden")) {
      closeLogs();
      return;
    }
    const organize = $("#organize-dialog");
    if (organize && !organize.classList.contains("hidden")) closeOrganizeDialog();
  });

  $$(".dur-btn").forEach((pill) => {
    pill.addEventListener("click", () => applyDurationPreset(pill.dataset.duration));
  });
  $$(".energy-mode-btn").forEach((button) => {
    button.addEventListener("click", () => {
      selectEnergyProfile(button.dataset.energyMode, true);
    });
  });
  $$(".modal-mode-btn").forEach((button) => {
    button.addEventListener("click", () => {
      selectEnergyProfile(button.dataset.modalMode, false);
    });
  });

  bindEvent("#import-top", "click", importAudio);
  bindEvent("#drop-zone", "click", importAudio);
  $$("[data-import]").forEach((button) => button.addEventListener("click", importAudio));
  bindEvent("#reanalyze-a", "click", () => reanalyzeTrack("A"));
  bindEvent("#reanalyze-b", "click", () => reanalyzeTrack("B"));
  bindEvent("#set-duration", "input", syncDurationFromInput);
  bindEvent("#set-anchor", "change", () => {
    renderCamelotWheel(appState);
    resetCandidateDisplay();
    renderSelectionSummary();
    if (organizeDialogOpen) scheduleLiveCandidateSearch(0);
  });
  bindEvent("#generate-candidates", "click", searchCandidates);
  bindEvent("#candidate-more", "click", searchMoreCandidates);
  bindEvent("#candidate-apply", "click", applySelectedCandidate);

  const candidateResults = $("#candidate-results");
  if (candidateResults) {
    candidateResults.addEventListener("click", async (event) => {
      const playButton = event.target.closest("button[data-action='candidate-play']");
      if (playButton) {
        const preview = await invoke(
          "toggle_candidate_preview",
          playButton.dataset.searchId,
          playButton.dataset.candidateId,
        );
        if (preview) renderCandidatePreview(preview);
        return;
      }

      const chart = event.target.closest("svg[data-action='candidate-timeline']");
      if (chart) {
        const card = chart.closest(".candidate-card");
        const seek = card.querySelector(".candidate-seek");
        const bounds = chart.getBoundingClientRect();
        const chartX = (event.clientX - bounds.left) / bounds.width * 280;
        const ratio = Math.max(0, Math.min(1, (chartX - 30) / (272 - 30)));
        const elapsed = Math.min(Number(seek.max), Math.round(ratio * Number(seek.max)));
        seek.value = String(elapsed);
        card.dataset.previewPending = "true";
        updateCandidatePreviewCard(
          card,
          elapsed,
          null,
          card.dataset.previewPlaying === "true",
          true,
        );
        const preview = await invoke(
          "seek_candidate_preview",
          chart.dataset.searchId,
          chart.dataset.candidateId,
          elapsed,
        );
        card.dataset.previewPending = "false";
        renderCandidatePreview(preview);
        return;
      }

      const card = event.target.closest(".candidate-card");
      if (card && !event.target.closest("button, input, details")) {
        selectCandidateCard(card);
        return;
      }

      const button = event.target.closest("button[data-candidate-id]");
      if (!button) return;
      const state = await invoke(
        "select_set_candidate",
        button.dataset.searchId,
        button.dataset.candidateId,
      );
      if (state) {
        renderCandidatePreview(null);
        closeOrganizeDialog();
        notify("Combinación seleccionada. Revisa y aprueba sus posiciones.");
      }
    });
    candidateResults.addEventListener("input", (event) => {
      const seek = event.target.closest("input[data-action='candidate-seek']");
      if (!seek) return;
      const card = seek.closest(".candidate-card");
      card.dataset.previewPending = "true";
      updateCandidatePreviewCard(
        card,
        Number(seek.value),
        null,
        card.dataset.previewPlaying === "true",
        true,
      );
    });
    candidateResults.addEventListener("change", async (event) => {
      const seek = event.target.closest("input[data-action='candidate-seek']");
      if (!seek) return;
      const card = seek.closest(".candidate-card");
      const elapsed = Number(seek.value);
      seek.dataset.dragging = "false";
      const preview = await invoke(
        "seek_candidate_preview",
        seek.dataset.searchId,
        seek.dataset.candidateId,
        elapsed,
      );
      card.dataset.previewPending = "false";
      renderCandidatePreview(preview);
    });
    candidateResults.addEventListener("pointerdown", (event) => {
      const seek = event.target.closest("input[data-action='candidate-seek']");
      if (seek) seek.dataset.dragging = "true";
    });
    candidateResults.addEventListener("pointercancel", (event) => {
      const seek = event.target.closest("input[data-action='candidate-seek']");
      if (!seek) return;
      seek.dataset.dragging = "false";
      const card = seek.closest(".candidate-card");
      card.dataset.previewPending = "false";
      renderCandidatePreview(null);
    });
  }

  bindEvent("#clear-list", "click", async () => {
    const count = appState ? appState.slots.length : 0;
    if (count === 0) return;
    const confirmed = window.confirm(
      `¿Quitar las ${count} pistas de la lista? Se borrarán sus análisis y el plan guardado, pero no los archivos de audio originales.`,
    );
    if (!confirmed) return;
    const state = await invoke("clear_track_list");
    if (state) resetCandidateDisplay();
  });
  bindEvent("#approve-all", "click", () => invoke("approve_all"));
  bindEvent("#send-to-cabin", "click", () => switchTab("mix"));
  bindEvent("#gate-notice-cta", "click", () => switchTab("prepare"));
  bindEvent("#audition-play-btn", "click", () => {
    if (appState && appState.selected_index !== null) {
      invoke("preview_slot", appState.selected_index);
    }
  });
  bindEvent("#audition-cue", "click", () => invoke("cue", "A"));
  bindEvent("#dual-play-btn", "click", toggleAutomix);
  bindEvent("#record-mix-btn", "click", () => invoke("toggle_recording"));
  bindEvent("#record-mix-stats", "click", () => invoke("open_recording_folder"));
  $$("[data-mix-marker]").forEach((button) => {
    button.addEventListener("click", () => {
      const marker = button.dataset.mixMarker;
      if (marker) invoke("record_mix_marker", marker);
    });
  });
  bindEvent("#record-save-as-btn", "click", () => invoke("save_recording_as"));
  bindEvent("#rb-zoom-in", "click", () => {
    const idx = Math.max(0, WAVE_ZOOM_ORDER.indexOf(String(playbackView.A.bars || DEFAULT_WAVE_ZOOM_BARS)));
    setZoomBars(WAVE_ZOOM_ORDER[Math.max(0, idx - 1)]);
  });
  bindEvent("#rb-zoom-out", "click", () => {
    const idx = Math.max(0, WAVE_ZOOM_ORDER.indexOf(String(playbackView.A.bars || DEFAULT_WAVE_ZOOM_BARS)));
    setZoomBars(WAVE_ZOOM_ORDER[Math.min(WAVE_ZOOM_ORDER.length - 1, idx + 1)]);
  });
  bindEvent("#rb-zoom-rst", "click", resetZoom);
  bindEvent("#edit-selection", "click", () => switchTab("prepare"));
  const liveBody = $("#live-tbody");
  if (liveBody) {
    liveBody.addEventListener("click", async (event) => {
      const editButton = event.target.closest("[data-action='edit-track']");
      if (editButton) {
        event.stopPropagation?.();
        const editIndex = Number(editButton.dataset.index);
        if (Number.isInteger(editIndex)) openTrackEditor(editIndex);
        return;
      }
      const row = event.target.closest("tr[data-index]");
      if (!row) return;
      const index = Number(row.dataset.index);
      if (Number.isInteger(index)) await selectSlot(index);
    });
  }
  bindEvent("#track-edit-close", "click", closeTrackEditor);
  bindEvent("#track-edit-cancel", "click", closeTrackEditor);
  bindEvent("#track-edit-dialog", "click", (event) => {
    if (event.target === event.currentTarget) closeTrackEditor();
  });
  bindEvent("#track-edit-form", "submit", saveTrackEditor);

  $$("#main-nav button").forEach((button) => button.addEventListener("click", () => {
    switchTab(button.dataset.tab);
  }));

  bindEvent("#prep-search", "input", (event) => {
    searchQuery = event.target.value;
    if (appState) renderLibrary(appState);
  });
  $$(".prep-filter-btn").forEach((button) => button.addEventListener("click", () => {
    selectedFilter = button.dataset.filter;
    if (appState) renderLibrary(appState);
  }));

  const trackBody = $("#track-tbody");
  if (trackBody) {
    trackBody.addEventListener("click", async (event) => {
      const actionButton = event.target.closest("button[data-action]");
      const row = event.target.closest("tr[data-index]");
      if (!row) return;
      const index = Number(row.dataset.index);
      if (!Number.isInteger(index)) return;
      if (actionButton) {
        const action = actionButton.dataset.action;
        if (action === "preview") return invoke("preview_slot", index);
        if (action === "approve") return invoke("approve_slot", index);
        if (action === "remove") {
          const slot = appState && appState.slots[index];
          if (!slot) return;
          const confirmed = window.confirm(
            `¿Quitar "${displayTitle(slot)}" de la lista? El archivo de audio original no se borra.`,
          );
          if (!confirmed) return;
          const state = await invoke("remove_slot", index);
          if (state) resetCandidateDisplay();
          return;
        }
      }
      await selectSlot(index);
    });
  }

  const sequenceCards = $("#energy-track-cards");
  if (sequenceCards) {
    sequenceCards.addEventListener("click", async (event) => {
      const actionButton = event.target.closest("button[data-action]");
      if (actionButton) {
        const index = Number(actionButton.dataset.index);
        if (!Number.isInteger(index) || !appState) return;
        if (actionButton.dataset.action === "move-prev") {
          await moveSlot(index, Math.max(0, index - 1));
          return;
        }
        if (actionButton.dataset.action === "move-next") {
          await moveSlot(index, Math.min(appState.slots.length - 1, index + 1));
          return;
        }
      }
      const card = event.target.closest(".sequence-card[data-index]");
      if (!card) return;
      const index = Number(card.dataset.index);
      if (Number.isInteger(index)) await selectSlot(index);
    });
    sequenceCards.addEventListener("keydown", (event) => {
      if (event.key !== "Enter" && event.key !== " ") return;
      if (event.target.closest("button[data-action]")) return;
      const card = event.target.closest(".sequence-card[data-index]");
      if (!card) return;
      event.preventDefault();
      const index = Number(card.dataset.index);
      if (Number.isInteger(index)) selectSlot(index);
    });
  }

  for (const channel of CHANNELS) {
    const suffix = channel.toLowerCase();
    bindEvent(`#play-${suffix}`, "click", () => togglePlayback(channel));
    bindEvent(`#cue-deck-${suffix}`, "click", () => invoke("cue", channel));
    bindEvent(`#jog-${suffix}`, "click", (e) => {
      if (e.currentTarget.dataset.skipClick === "true") {
        e.currentTarget.dataset.skipClick = "false";
        return;
      }
      togglePlayback(channel);
    });
    bindJogScrub(channel);
    
    const jog = $(`#jog-${suffix}`);
    if (jog) {
      jog.addEventListener("keydown", (event) => {
        if (event.key !== "Enter" && event.key !== " ") return;
        event.preventDefault();
        togglePlayback(channel);
      });
    }

    const waveViewport = $(`#wave-viewport-${suffix}`);
    if (waveViewport) {
      waveViewport.addEventListener("wheel", (e) => handleWaveWheel(e, channel), { passive: false });
    }
  }

  initPlaybackView();
  CHANNELS.forEach((channel) => bindWavePan(channel));
  const stackedViewport = $("#wave-stacked-viewport");
  if (stackedViewport) {
    stackedViewport.addEventListener("wheel", (e) => handleWaveWheel(e, "A"), { passive: false });
  }

  bindEvent("#zoom-reset", "click", resetZoom);
  document.querySelectorAll(".zoom-bars-btn").forEach((btn) => {
    btn.addEventListener("click", () => setZoomBars(btn.dataset.zoomBars || "full"));
  });
  bindEvent("#cue-jump-a", "click", async () => { if (appState) await invoke("cue", "A"); });
  bindEvent("#cue-jump-b", "click", async () => { if (appState) await invoke("cue", "B"); });
  bindEvent("#zoom-sync-lock", "click", () => {
    playbackView.syncLock = !playbackView.syncLock;
    const btn = $("#zoom-sync-lock");
    if (btn) {
      btn.setAttribute("aria-pressed", String(playbackView.syncLock));
      btn.classList.toggle("bg-apple-blueSoft", playbackView.syncLock);
      btn.classList.toggle("text-apple-blueText", playbackView.syncLock);
    }
  });
  bindEvent("#anchor-inspection", "click", toggleAnchorInspection);
  bindEvent("#preview-crossfade-btn", "click", () => invoke("preview_crossfade"));
  bindEvent("#override-mix-out-btn", "click", () => {
    if (!appState || appState.selected_index === null) return;
    const slot = selectedSlot(appState);
    if (!slot) return;
    const playback = appState.playback ? appState.playback.A : null;
    const startBeat = Math.max(0, Number(playback && playback.position_beats) || slot.entry_beat);
    const endBeat = Math.min(slot.duration_beats, Math.max(startBeat + 16, slot.exit_beat));
    invoke("override_mix_out", slot.index, startBeat, endBeat);
  });
  $$(".nudge-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const ch = btn.dataset.nudgeChannel;
      const beats = Number(btn.dataset.nudgeBeats) || 0;
      const ms = Number(btn.dataset.nudgeMs) || 0;
      invoke("nudge_slot", ch, beats, ms);
    });
  });

  $$("input[type='range'][data-channel]").forEach((input) => {
    input.addEventListener("input", () => {
      const { channel, control } = input.dataset;
      if (control === "fader") {
        controls[channel].fader = clamp01(Number(input.value));
      } else {
        const snapped = applyEqDetent(channel, control, Number(input.value));
        input.value = String(snapped);
        controls[channel][control] = knobToBackendEq(snapped);
      }
      renderMixValues(channel);
      setMix(channel);
    });
    if (input.dataset.control !== "fader") {
      input.addEventListener("dblclick", () => {
        const { channel, control } = input.dataset;
        eqDetentLocked[channel][control] = true;
        controls[channel][control] = 1.0;
        renderMixValues(channel);
        setMix(channel);
      });
    }
  });
  $$(".eq-kill-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const ch = btn.dataset.killChannel;
      const band = btn.dataset.killBand;
      const next = controls[ch][band] <= EQ_KILL_EPS ? 1.0 : 0.0;
      eqDetentLocked[ch][band] = next >= 1.0 - EQ_KILL_EPS;
      controls[ch][band] = next;
      renderMixValues(ch);
      setMix(ch);
    });
  });
  bindEvent("#key-mode-alpha", "click", () => setKeyMode("alpha"));
  bindEvent("#key-mode-classic", "click", () => setKeyMode("classic"));
  window.addEventListener("resize", () => {
    window.clearTimeout(resizeTimer);
    resizeTimer = window.setTimeout(() => {
      if (appState) renderWaveforms(appState);
    }, 100);
  });
  bindTrackReorder();
  bindDropFeedback();
  bindFlowStepper();
  bindStageActions();
  bindStageDrop();
}

function setKeyMode(mode) {
  selectedKeyMode = mode;
  const alpha = selectedKeyMode === "alpha";
  const alphaButton = $("#key-mode-alpha");
  const classicButton = $("#key-mode-classic");
  if (alphaButton) {
    alphaButton.classList.toggle("is-active", alpha);
    alphaButton.setAttribute("aria-pressed", String(alpha));
  }
  if (classicButton) {
    classicButton.classList.toggle("is-active", !alpha);
    classicButton.setAttribute("aria-pressed", String(!alpha));
  }
  if (appState) {
    renderWaveforms(appState);
    renderDecks(appState);
    renderLibrary(appState);
  }
}

function formatKey(slot) {
  if (!slot) return "--";
  if (selectedKeyMode === "alpha") return slot.camelot;
  const number = Number.parseInt(slot.camelot, 10);
  const minor = slot.camelot.endsWith("A");
  const pitchClasses = minor
    ? ["G#", "D#", "A#", "F", "C", "G", "D", "A", "E", "B", "F#", "C#"]
    : ["B", "F#", "C#", "G#", "D#", "A#", "F", "C", "G", "D", "A", "E"];
  return `${pitchClasses[(number - 1 + 12) % 12]}${minor ? "m" : ""}`;
}

function bindDropFeedback() {
  const dropZone = $("#drop-zone");
  const dropTargets = [dropZone, $("#prepare-view")].filter(Boolean);
  for (const target of dropTargets) {
    target.addEventListener("dragenter", (event) => {
      if (!event.dataTransfer || ![...event.dataTransfer.types].includes("Files")) return;
      event.preventDefault();
      if (dropZone) dropZone.classList.add("drag-over");
    });
    target.addEventListener("dragover", (event) => {
      if (event.dataTransfer && [...event.dataTransfer.types].includes("Files")) event.preventDefault();
    });
    target.addEventListener("dragleave", (event) => {
      if (event.relatedTarget && target.contains(event.relatedTarget)) return;
      if (dropZone) dropZone.classList.remove("drag-over");
    });
    target.addEventListener("drop", (event) => {
      if (!event.dataTransfer || !event.dataTransfer.files.length) return;
      event.preventDefault();
      event.stopPropagation();
      if (dropZone) dropZone.classList.remove("drag-over");
      importDroppedFiles([...event.dataTransfer.files]).catch((error) => {
        notify(error && error.message ? error.message : String(error), true);
      });
    });
  }
}

async function importDroppedFiles(files) {
  const paths = [];
  try {
    for (const file of files) {
      if (file.path) {
        paths.push(file.path);
        continue;
      }
      const token = await invoke("begin_drop_import", file.name, file.size);
      if (!token) continue;
      
      try {
        for (let offset = 0; offset < file.size; offset += DROP_CHUNK_BYTES) {
          const buffer = await file.slice(offset, offset + DROP_CHUNK_BYTES).arrayBuffer();
          const bytes = new Uint8Array(buffer);
          await api().append_drop_import(token, offset, bytesToBase64(bytes));
        }
        const savedPath = await api().finish_drop_import(token);
        if (savedPath) paths.push(savedPath);
      } catch (error) {
        await api().abort_drop_import(token);
        throw error;
      }
    }
    
    if (paths.length) {
      const state = await invoke("organize_paths", paths);
      if (state) {
        resetCandidateDisplay();
        advanceFlowAfterImport();
      }
    }
  } catch (error) {
    notify(error && error.message ? error.message : "Error al procesar los archivos arrastrados", true);
  }
}

async function refreshPlayback() {
  try {
    const live = await api().get_playback_state();
    if (!live || !appState) return;
    appState.playback = live.playback;
    appState.master_levels = live.master_levels;
    playbackView.lastPollPerfMs = performance.now();
    playbackView.latencyMs = Number(live.latency_ms) || 0;
    if (live.automix) appState.automix = live.automix;
    const planChanged =
      typeof live.plan_revision === "number"
      && typeof appState.plan_revision === "number"
      && live.plan_revision !== appState.plan_revision;
    const stateChanged =
      planChanged || deckSignatureOf(appState) !== deckSignature;
    if (stateChanged) {
      await invoke("get_state");
    } else {
      renderHeader(appState);
      const mixView = $("#mix-view");
      if (mixView && !mixView.classList.contains("hidden")) {
        renderAutomix(appState);
        renderWaveforms(appState);
        renderDecks(appState);
        if (livePlaybackSignature(appState) !== liveTableSignature) renderLiveTracks(appState);
      }
      renderLevels(appState.master_levels);
      if (live.recording) {
        appState.recording = live.recording;
        renderRecording(live.recording);
      }
      updateTransportProgress(appState);
    }
    renderCandidatePreview(live.candidate_preview);
    renderMessages(live.messages);
  } catch (error) {
    window.clearInterval(playbackTimer);
    notify(error && error.message ? error.message : String(error), true);
  }
}

function hideStartupSkeleton() {
  const skeleton = $("#startup-skeleton");
  if (skeleton) skeleton.classList.add("hidden");
  if (document.body) document.body.classList.remove("app-loading");
}

async function start() {
  if (started) return;
  started = true;
  try {
    switchTab("prepare");
    const state = await invoke("get_state");
    if (state) {
      render(state);
      switchTab("prepare");
      playbackTimer = window.setInterval(refreshPlayback, 120);
    }
    // Etapa 1 siempre al iniciar; si ya hay pistas, «Continuar» salta al paso 2.
    updateFlowStep(1);
  } finally {
    hideStartupSkeleton();
  }
}

/* ==========================================================================
   MIDI USB Modal, Learn, Profiles, Practice Sessions & Live Mixer Sync
   ========================================================================== */
const MIDI_DECK_PARAMS = {
  A: [
    { key: "fader_a", label: "Volumen (Fader)", kind: "fader", isPitch: false },
    { key: "eq_low_a", label: "Graves (LOW)", kind: "eq", isPitch: false },
    { key: "eq_mid_a", label: "Medios (MID)", kind: "eq", isPitch: false },
    { key: "eq_high_a", label: "Agudos (HIGH)", kind: "eq", isPitch: false },
    { key: "pitch_a", label: "Pitch / Velocidad", kind: "pitch", isPitch: true },
  ],
  B: [
    { key: "fader_b", label: "Volumen (Fader)", kind: "fader", isPitch: false },
    { key: "eq_low_b", label: "Graves (LOW)", kind: "eq", isPitch: false },
    { key: "eq_mid_b", label: "Medios (MID)", kind: "eq", isPitch: false },
    { key: "eq_high_b", label: "Agudos (HIGH)", kind: "eq", isPitch: false },
    { key: "pitch_b", label: "Pitch / Velocidad", kind: "pitch", isPitch: true },
  ],
};
const MIDI_MARKER_ITEMS = [
  { key: "REC_TOGGLE", label: "Grabar" },
  { key: "PAUSE_TOGGLE", label: "Pausar" },
  { key: "MARK_IN", label: "Marcar entrada" },
  { key: "SWAP_LOW", label: "Swap graves" },
  { key: "MARK_OUT", label: "Marcar salida" },
];

let midiState = null;
let midiPollTimer = 0;
let midiActiveTab = "keyboard";
let kbLearnTarget = null;
const kbHeldKeys = new Map();
let kbSlewRaf = 0;
let kbSlewLastTs = 0;
let kbLastDispatchTs = 0;
const kbPitchValues = { A: 0.5, B: 0.5 };
const KB_SLEW_RATE_NORMAL = 0.72; // unidades normalizadas / seg
const KB_SLEW_RATE_FINE = 0.18;   // paso fino con Shift
const KB_CENTER_SNAP = 0.02;

function isTypingTarget(el) {
  if (!el) return false;
  const tag = String(el.tagName || "").toUpperCase();
  return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || Boolean(el.isContentEditable);
}

function prettyKeyCode(code) {
  const s = String(code || "");
  if (s.startsWith("Key")) return s.slice(3);
  if (s.startsWith("Digit")) return s.slice(5);
  const map = { Semicolon: ";", BracketLeft: "[", Quote: "'", Space: "Espacio" };
  return map[s] || s;
}

function getActiveKeyboardBindings() {
  if (midiState && Array.isArray(midiState.keyboard_bindings) && midiState.keyboard_bindings.length) {
    return midiState.keyboard_bindings;
  }
  return [
    { command: "deck_a.fader", action: "inc", key: "KeyQ" },
    { command: "deck_a.fader", action: "dec", key: "KeyA" },
    { command: "deck_a.eq.high", action: "inc", key: "KeyW" },
    { command: "deck_a.eq.high", action: "dec", key: "KeyS" },
    { command: "deck_a.eq.high", action: "reset", key: "Digit2" },
    { command: "deck_a.eq.mid", action: "inc", key: "KeyE" },
    { command: "deck_a.eq.mid", action: "dec", key: "KeyD" },
    { command: "deck_a.eq.mid", action: "reset", key: "Digit3" },
    { command: "deck_a.eq.low", action: "inc", key: "KeyR" },
    { command: "deck_a.eq.low", action: "dec", key: "KeyF" },
    { command: "deck_a.eq.low", action: "reset", key: "Digit4" },
    { command: "deck_a.pitch", action: "inc", key: "KeyT" },
    { command: "deck_a.pitch", action: "dec", key: "KeyG" },
    { command: "deck_a.pitch", action: "reset", key: "Digit5" },
    { command: "deck_b.fader", action: "inc", key: "KeyU" },
    { command: "deck_b.fader", action: "dec", key: "KeyJ" },
    { command: "deck_b.eq.high", action: "inc", key: "KeyI" },
    { command: "deck_b.eq.high", action: "dec", key: "KeyK" },
    { command: "deck_b.eq.high", action: "reset", key: "Digit7" },
    { command: "deck_b.eq.mid", action: "inc", key: "KeyO" },
    { command: "deck_b.eq.mid", action: "dec", key: "KeyL" },
    { command: "deck_b.eq.mid", action: "reset", key: "Digit8" },
    { command: "deck_b.eq.low", action: "inc", key: "KeyP" },
    { command: "deck_b.eq.low", action: "dec", key: "Semicolon" },
    { command: "deck_b.eq.low", action: "reset", key: "Digit9" },
    { command: "deck_b.pitch", action: "inc", key: "BracketLeft" },
    { command: "deck_b.pitch", action: "dec", key: "Quote" },
    { command: "deck_b.pitch", action: "reset", key: "Digit0" },
    { command: "recorder.marker", action: "trigger", key: "KeyM", marker: "MARK_IN" },
    { command: "recorder.marker", action: "trigger", key: "KeyB", marker: "SWAP_LOW" },
    { command: "recorder.marker", action: "trigger", key: "KeyN", marker: "MARK_OUT" },
    { command: "recorder.marker", action: "trigger", key: "KeyV", marker: "REC_TOGGLE" },
    { command: "recorder.marker", action: "trigger", key: "Space", marker: "PAUSE_TOGGLE" },
  ];
}

function getCommandValue(cmd) {
  if (cmd === "deck_a.fader") return controls.A.fader;
  if (cmd === "deck_a.eq.low") return controls.A.low;
  if (cmd === "deck_a.eq.mid") return controls.A.mid;
  if (cmd === "deck_a.eq.high") return controls.A.high;
  if (cmd === "deck_a.pitch") return kbPitchValues.A;
  if (cmd === "deck_b.fader") return controls.B.fader;
  if (cmd === "deck_b.eq.low") return controls.B.low;
  if (cmd === "deck_b.eq.mid") return controls.B.mid;
  if (cmd === "deck_b.eq.high") return controls.B.high;
  if (cmd === "deck_b.pitch") return kbPitchValues.B;
  return 0.5;
}

function setCommandValueLocal(cmd, value) {
  const v = clamp01(value);
  if (cmd === "deck_a.fader") { controls.A.fader = v; renderMixValues("A"); }
  else if (cmd === "deck_a.eq.low") { controls.A.low = v; renderMixValues("A"); }
  else if (cmd === "deck_a.eq.mid") { controls.A.mid = v; renderMixValues("A"); }
  else if (cmd === "deck_a.eq.high") { controls.A.high = v; renderMixValues("A"); }
  else if (cmd === "deck_a.pitch") { kbPitchValues.A = v; }
  else if (cmd === "deck_b.fader") { controls.B.fader = v; renderMixValues("B"); }
  else if (cmd === "deck_b.eq.low") { controls.B.low = v; renderMixValues("B"); }
  else if (cmd === "deck_b.eq.mid") { controls.B.mid = v; renderMixValues("B"); }
  else if (cmd === "deck_b.eq.high") { controls.B.high = v; renderMixValues("B"); }
  else if (cmd === "deck_b.pitch") { kbPitchValues.B = v; }
  const pA = (kbPitchValues.A - 0.5) * 16.0;
  const pB = (kbPitchValues.B - 0.5) * 16.0;
  setText("#kb-pitch-a-readout", `PITCH ${pA >= 0 ? "+" : ""}${pA.toFixed(1)}%`);
  setText("#kb-pitch-b-readout", `PITCH ${pB >= 0 ? "+" : ""}${pB.toFixed(1)}%`);
  return v;
}

function stepContinuousCommand(cmd, dir, dtSec, fine) {
  const rate = fine ? KB_SLEW_RATE_FINE : KB_SLEW_RATE_NORMAL;
  const prev = getCommandValue(cmd);
  let next = clamp01(prev + dir * rate * dtSec);
  const isCentered = !cmd.endsWith(".fader");
  if (isCentered && Math.abs(next - 0.5) <= KB_CENTER_SNAP && Math.abs(prev - 0.5) > KB_CENTER_SNAP) {
    next = 0.5;
  }
  return setCommandValueLocal(cmd, next);
}

function pushKeyboardCommand(cmd, value, marker = null) {
  const bridge = midiBridge();
  if (!bridge || typeof bridge.dispatch_control_command !== "function") return;
  bridge.dispatch_control_command(cmd, value, "keyboard", marker).catch(() => {});
}

function kbSlewLoop(nowMs) {
  if (!kbHeldKeys.size) {
    kbSlewRaf = 0;
    kbSlewLastTs = 0;
    return;
  }
  const dt = kbSlewLastTs ? Math.min(0.05, Math.max(0.008, (nowMs - kbSlewLastTs) / 1000)) : 0.016;
  kbSlewLastTs = nowMs;
  const sendNow = (nowMs - kbLastDispatchTs) >= 45;
  if (sendNow) kbLastDispatchTs = nowMs;
  kbHeldKeys.forEach((info) => {
    const dir = info.action === "inc" ? 1 : -1;
    const v = stepContinuousCommand(info.command, dir, dt, info.fine);
    if (sendNow) pushKeyboardCommand(info.command, v);
  });
  kbSlewRaf = requestAnimationFrame(kbSlewLoop);
}

function renderKeyboardPanel() {
  const bindings = getActiveKeyboardBindings();
  const findKey = (cmd, action, marker = null) => {
    const found = bindings.find((b) => b.command === cmd && b.action === action && (b.marker || null) === marker);
    return found ? prettyKeyCode(found.key) : "—";
  };
  const renderDeck = (hostId, deck) => {
    const host = $(hostId);
    if (!host) return;
    const d = deck.toLowerCase();
    const rows = [
      { cmd: `deck_${d}.fader`, label: "Volumen (Fader)", kind: "fader" },
      { cmd: `deck_${d}.eq.high`, label: "Agudos (HIGH)", kind: "eq" },
      { cmd: `deck_${d}.eq.mid`, label: "Medios (MID)", kind: "eq" },
      { cmd: `deck_${d}.eq.low`, label: "Graves (LOW)", kind: "eq" },
      { cmd: `deck_${d}.pitch`, label: "Pitch / Velocidad", kind: "pitch" },
    ];
    host.innerHTML = rows.map((r) => {
      const valNorm = clamp01(getCommandValue(r.cmd));
      const incLearning = kbLearnTarget && kbLearnTarget.command === r.cmd && kbLearnTarget.action === "inc";
      const decLearning = kbLearnTarget && kbLearnTarget.command === r.cmd && kbLearnTarget.action === "dec";
      const rstLearning = kbLearnTarget && kbLearnTarget.command === r.cmd && kbLearnTarget.action === "reset";
      return `
        <div class="midi-row${r.kind === "pitch" ? " is-pitch" : ""}">
          <span class="midi-row-name">${escapeHtml(r.label)}</span>
          <span class="midi-row-val">${escapeHtml(formatMidiValue(r.kind, valNorm))}</span>
          <div class="midi-meter"><div class="midi-meter-fill" style="width:${(valNorm * 100).toFixed(1)}%"></div></div>
          <div class="flex items-center gap-1">
            <button type="button" class="midi-btn midi-btn-xs${decLearning ? " is-learning" : ""}" data-kb-learn="${r.cmd}:dec" title="Bajar">${decLearning ? "Tecla…" : `− ${escapeHtml(findKey(r.cmd, "dec"))}`}</button>
            <button type="button" class="midi-btn midi-btn-xs${incLearning ? " is-learning" : ""}" data-kb-learn="${r.cmd}:inc" title="Subir">${incLearning ? "Tecla…" : `+ ${escapeHtml(findKey(r.cmd, "inc"))}`}</button>
            ${r.kind !== "fader" ? `<button type="button" class="midi-btn midi-btn-xs${rstLearning ? " is-learning" : ""}" data-kb-learn="${r.cmd}:reset" title="Reset 0.0 dB / 0.0%">${rstLearning ? "…" : `0 ${escapeHtml(findKey(r.cmd, "reset"))}`}</button>` : ""}
          </div>
        </div>
      `;
    }).join("");
  };
  renderDeck("#kb-rows-a", "A");
  renderDeck("#kb-rows-b", "B");

  const mkHost = $("#kb-rows-markers");
  if (mkHost) {
    mkHost.innerHTML = MIDI_MARKER_ITEMS.map((item) => {
      const k = findKey("recorder.marker", "trigger", item.key);
      const learning = kbLearnTarget && kbLearnTarget.command === "recorder.marker" && kbLearnTarget.marker === item.key;
      return `
        <div class="midi-marker-tile">
          <div class="flex items-center justify-between gap-2">
            <span class="text-[11px] font-medium text-white">${escapeHtml(item.label)}</span>
            <span class="midi-cc-badge is-mapped">${escapeHtml(k)}</span>
          </div>
          <button type="button" class="midi-btn midi-btn-xs justify-center${learning ? " is-learning" : ""}" data-kb-learn="recorder.marker:trigger:${item.key}">${learning ? "Presioná una tecla…" : "Asignar tecla"}</button>
        </div>
      `;
    }).join("");
  }
}

function midiBridge() {
  return window.pywebview && window.pywebview.api ? window.pywebview.api : null;
}

function formatMidiValue(kind, norm) {
  const v = clamp01(Number(norm) || 0);
  if (kind === "fader") return `${Math.round(v * 100)}%`;
  if (kind === "pitch") {
    const pct = (v - 0.5) * 16.0;
    return `${pct >= 0 ? "+" : ""}${pct.toFixed(1)}%`;
  }
  if (v <= EQ_KILL_EPS) return "KILL";
  const db = (v - 0.5) * EQ_RANGE_DB * 2;
  return `${db >= 0 ? "+" : ""}${db.toFixed(1)} dB`;
}

function findMidiEntry(entries, kind, key) {
  if (!Array.isArray(entries)) return null;
  return entries.find((e) => (kind === "param" ? e.param === key : e.marker === key)) || null;
}

function updateMidiTopBadge(state) {
  const dot = $("#midi-status-dot");
  const label = $("#midi-status-label");
  const badge = $("#midi-modal-badge");
  const status = state ? state.status : "disconnected";
  const devName = state && state.device_name ? String(state.device_name) : "";
  if (dot) {
    dot.classList.remove("bg-apple-muted", "bg-apple-blue", "bg-apple-green", "bg-apple-amber");
    if (status === "connected") dot.classList.add("bg-apple-green");
    else if (status === "busy" || status === "error") dot.classList.add("bg-apple-amber");
    else dot.classList.add("bg-apple-blue");
  }
  if (label) {
    if (status === "connected" && devName) label.textContent = `MIDI: ${devName}`;
    else if (status === "busy" || status === "error") label.textContent = "MIDI · Ocupado";
    else label.textContent = "Teclado";
  }
  if (badge) {
    badge.className = "midi-badge";
    if (status === "connected") {
      badge.classList.add("is-ok");
      badge.textContent = devName || "Conectado";
    } else if (status === "busy") {
      badge.classList.add("is-busy");
      badge.textContent = "Puerto ocupado";
    } else if (status === "error") {
      badge.classList.add("is-busy");
      badge.textContent = "Error de puerto";
    } else {
      badge.classList.add("is-ok");
      badge.textContent = "Modo Teclado";
    }
  }
}

function syncMidiToMixerUI(state) {
  if (!state || state.status !== "connected" || !state.live_values) return;
  const lv = state.live_values;
  let changedA = false;
  let changedB = false;
  const apply = (ch, field, val) => {
    if (!Number.isFinite(val)) return;
    if (Math.abs((controls[ch][field] ?? 0) - val) > 0.002) {
      controls[ch][field] = val;
      if (ch === "A") changedA = true;
      else changedB = true;
    }
  };
  apply("A", "fader", Number(lv.fader_a));
  apply("A", "low", Number(lv.eq_low_a));
  apply("A", "mid", Number(lv.eq_mid_a));
  apply("A", "high", Number(lv.eq_high_a));
  apply("B", "fader", Number(lv.fader_b));
  apply("B", "low", Number(lv.eq_low_b));
  apply("B", "mid", Number(lv.eq_mid_b));
  apply("B", "high", Number(lv.eq_high_b));
  if (changedA) renderMixValues("A");
  if (changedB) renderMixValues("B");
}

function renderMidiRows(containerId, items, state) {
  const host = $(containerId);
  if (!host) return;
  const entries = state ? state.entries : [];
  const learning = state ? state.learning : null;
  const liveValues = state && state.live_values ? state.live_values : {};
  host.innerHTML = items.map((item) => {
    const entry = findMidiEntry(entries, "param", item.key);
    const isLearning = learning && learning.kind === "param" && learning.key === item.key;
    const badgeText = entry
      ? `${String(entry.msg_type || "cc").toUpperCase()} ${entry.control} · Ch ${Number(entry.channel) + 1}`
      : "Sin asignar";
    const valNorm = clamp01(Number(liveValues[item.key] ?? (item.kind === "fader" ? 0 : 0.5)));
    const valText = formatMidiValue(item.kind, valNorm);
    return `
      <div class="midi-row${item.isPitch ? " is-pitch" : ""}">
        <span class="midi-row-name">${escapeHtml(item.label)}</span>
        <span class="midi-cc-badge${entry ? " is-mapped" : ""}">${escapeHtml(badgeText)}</span>
        <div class="flex flex-col gap-0.5">
          <div class="midi-meter"><div class="midi-meter-fill" style="width:${(valNorm * 100).toFixed(1)}%"></div></div>
          <span class="midi-row-val">${escapeHtml(valText)}</span>
        </div>
        <div class="flex items-center gap-1">
          ${entry ? `<button type="button" class="midi-btn midi-btn-xs${entry.inverted ? " is-on" : ""}" data-midi-inv="param:${item.key}" title="Invertir polaridad">Inv</button>` : ""}
          ${entry && item.kind !== "fader" ? `<button type="button" class="midi-btn midi-btn-xs${entry.detent_center ? " is-on" : ""}" data-midi-detent="param:${item.key}" title="Detent central (0.0 dB / 0.0%)">0</button>` : ""}
          <button type="button" class="midi-btn midi-btn-xs${isLearning ? " is-learning" : ""}" data-midi-learn="param:${item.key}">${isLearning ? "Esperando…" : "Asignar"}</button>
          ${entry ? `<button type="button" class="midi-btn midi-btn-xs" data-midi-clear="param:${item.key}" title="Quitar asignación">×</button>` : ""}
        </div>
      </div>
    `;
  }).join("");
}

function renderMidiMarkers(state) {
  const host = $("#midi-rows-markers");
  if (!host) return;
  const entries = state ? state.entries : [];
  const learning = state ? state.learning : null;
  host.innerHTML = MIDI_MARKER_ITEMS.map((item) => {
    const entry = findMidiEntry(entries, "marker", item.key);
    const isLearning = learning && learning.kind === "marker" && learning.key === item.key;
    const badgeText = entry
      ? `${String(entry.msg_type || "note").toUpperCase()} ${entry.control} · Ch ${Number(entry.channel) + 1}`
      : "Sin asignar";
    return `
      <div class="midi-marker-tile">
        <div class="flex items-center justify-between gap-2">
          <span class="text-[11px] font-medium text-white">${escapeHtml(item.label)}</span>
          <span class="midi-cc-badge${entry ? " is-mapped" : ""}">${escapeHtml(badgeText)}</span>
        </div>
        <div class="flex items-center gap-1">
          <button type="button" class="midi-btn midi-btn-xs flex-1 justify-center${isLearning ? " is-learning" : ""}" data-midi-learn="marker:${item.key}">${isLearning ? "Esperando…" : "Asignar"}</button>
          ${entry ? `<button type="button" class="midi-btn midi-btn-xs" data-midi-clear="marker:${item.key}" title="Quitar">×</button>` : ""}
        </div>
      </div>
    `;
  }).join("");
}

function renderMidiProfiles(state) {
  const host = $("#midi-profiles-list");
  if (!host) return;
  const profiles = state && Array.isArray(state.profiles) ? state.profiles : [];
  if (!profiles.length) {
    host.innerHTML = `<p class="text-[12px] text-apple-muted m-0">Todavía no hay perfiles guardados en <code>profiles/*.json</code>.</p>`;
    return;
  }
  host.innerHTML = profiles.map((p) => {
    const name = String(p.name || "Perfil");
    const count = Array.isArray(p.entries) ? p.entries.length : 0;
    const active = state && state.active_profile === name;
    return `
      <div class="midi-list-item">
        <div class="min-w-0">
          <div class="flex items-center gap-2">
            <span class="text-[12px] font-semibold text-white truncate">${escapeHtml(name)}</span>
            ${active ? `<span class="midi-badge is-ok">Activo</span>` : ""}
          </div>
          <span class="text-[10px] font-mono text-apple-secondary">${count} controles · ${escapeHtml(String(p.device_name || "Cualquier puerto"))}</span>
        </div>
        <div class="flex flex-wrap items-center gap-1.5">
          <button type="button" class="midi-btn midi-btn-xs" data-profile-load="${escapeHtml(name)}">Cargar</button>
          <button type="button" class="midi-btn midi-btn-xs" data-profile-dup="${escapeHtml(name)}">Duplicar</button>
          <button type="button" class="midi-btn midi-btn-xs" data-profile-rename="${escapeHtml(name)}">Renombrar</button>
          <button type="button" class="midi-btn midi-btn-xs" data-profile-export="${escapeHtml(name)}">Exportar</button>
          <button type="button" class="midi-btn midi-btn-xs" data-profile-del="${escapeHtml(name)}">×</button>
        </div>
      </div>
    `;
  }).join("");
}

function renderMidiSessions(state) {
  const host = $("#midi-sessions-list");
  const recBtn = $("#midi-session-rec-btn");
  const recLabel = $("#midi-session-rec-label");
  const recStats = $("#midi-session-rec-stats");
  const recording = Boolean(state && state.recording);
  if (recBtn) recBtn.classList.toggle("is-recording", recording);
  if (recLabel) recLabel.textContent = recording ? "Detener práctica" : "Grabar práctica";
  if (recStats) recStats.textContent = `${state ? Number(state.recording_events || 0) : 0} eventos`;
  if (!host) return;
  const sessions = state && Array.isArray(state.sessions) ? state.sessions : [];
  if (!sessions.length) {
    host.innerHTML = `<p class="text-[12px] text-apple-muted m-0">Todavía no hay prácticas grabadas en <code>sessions/*.jsonl</code>.</p>`;
    return;
  }
  host.innerHTML = sessions.map((s) => `
    <div class="midi-list-item">
      <div class="min-w-0">
        <div class="flex flex-wrap items-center gap-2">
          <span class="text-[12px] font-semibold text-white">${escapeHtml(String(s.name || s.session_id))}</span>
          ${s.is_reference ? `<span class="midi-badge is-ok">Referencia</span>` : ""}
          ${s.missing_tracks ? `<span class="midi-badge is-busy">Modo referencia</span>` : ""}
        </div>
        <span class="text-[10px] font-mono text-apple-secondary">${Number(s.event_count || 0)} eventos · ${Number(s.duration_sec || 0).toFixed(1)}s · ${escapeHtml(String(s.track_a_name || "Deck A"))} → ${escapeHtml(String(s.track_b_name || "Deck B"))}</span>
      </div>
      <div class="flex flex-wrap items-center gap-1.5">
        <button type="button" class="midi-btn midi-btn-xs" data-session-view="${escapeHtml(String(s.session_id))}">Previsualizar</button>
        <button type="button" class="midi-btn midi-btn-xs${s.is_reference ? " is-on" : ""}" data-session-ref="${escapeHtml(String(s.session_id))}" data-session-ref-next="${s.is_reference ? "0" : "1"}">${s.is_reference ? "Quitar ref." : "Usar como ref."}</button>
      </div>
    </div>
  `).join("");
}

function renderMidiState(state) {
  midiState = state;
  updateMidiTopBadge(state);
  syncMidiToMixerUI(state);

  const select = $("#midi-device-select");
  if (select) {
    const devices = state && Array.isArray(state.devices) ? state.devices : [];
    const current = state && state.device_name ? String(state.device_name) : "";
    if (!devices.length) {
      select.innerHTML = `<option value="">Sin dispositivos MIDI detectados</option>`;
    } else {
      select.innerHTML = devices.map((d) => `<option value="${escapeHtml(d)}"${d === current ? " selected" : ""}>${escapeHtml(d)}</option>`).join("");
    }
  }

  const errEl = $("#midi-hw-error");
  if (errEl) {
    const msg = state && state.last_error ? String(state.last_error) : "";
    const show = Boolean(msg && (state.status === "busy" || state.status === "error"));
    errEl.classList.toggle("hidden", !show);
    errEl.textContent = show ? `Puerto no disponible (sin congelar audio): ${msg}` : "";
  }

  const conflictBar = $("#midi-conflict-bar");
  const conflictText = $("#midi-conflict-text");
  if (conflictBar && conflictText) {
    const c = state ? state.pending_conflict : null;
    conflictBar.classList.toggle("hidden", !c);
    if (c) {
      conflictText.textContent = `Ese control ya está asignado a "${c.conflict_label}". ¿Reemplazar por "${c.target_label}"?`;
    }
  }

  const pA = state && state.pitch_pct ? Number(state.pitch_pct.A || 0) : 0;
  const pB = state && state.pitch_pct ? Number(state.pitch_pct.B || 0) : 0;
  setText("#midi-pitch-a-readout", `PITCH ${pA >= 0 ? "+" : ""}${pA.toFixed(1)}%`);
  setText("#midi-pitch-b-readout", `PITCH ${pB >= 0 ? "+" : ""}${pB.toFixed(1)}%`);

  renderMidiRows("#midi-rows-a", MIDI_DECK_PARAMS.A, state);
  renderMidiRows("#midi-rows-b", MIDI_DECK_PARAMS.B, state);
  renderMidiMarkers(state);
  renderKeyboardPanel();
  renderMidiProfiles(state);
  renderMidiSessions(state);

  const mon = $("#midi-live-monitor");
  if (mon) {
    const raw = state ? state.last_raw_event : null;
    mon.textContent = raw
      ? `Última señal: ${String(raw.msg_type || "cc").toUpperCase()} ${raw.control} · Ch ${Number(raw.channel) + 1} · ${(Number(raw.value_norm || 0) * 100).toFixed(0)}%`
      : "Esperando señal MIDI…";
  }
}

async function refreshMidiState() {
  const bridge = midiBridge();
  if (!bridge || typeof bridge.get_midi_state !== "function") return;
  try {
    const st = await bridge.get_midi_state();
    if (st) renderMidiState(st);
  } catch (_err) {
    // no bloquear UI si el backend MIDI no está listo
  }
}

function switchMidiTab(tab) {
  midiActiveTab = tab;
  document.querySelectorAll(".midi-tab").forEach((btn) => {
    const active = btn.dataset.midiTab === tab;
    btn.classList.toggle("is-active", active);
    btn.setAttribute("aria-selected", String(active));
  });
  ["keyboard", "map", "profiles", "sessions"].forEach((name) => {
    const panel = $(`#midi-panel-${name}`);
    if (panel) panel.classList.toggle("hidden", name !== tab);
  });
  if (tab === "keyboard") renderKeyboardPanel();
}

function openMidiModal() {
  const dialog = $("#midi-dialog");
  if (!dialog) return;
  dialog.classList.remove("hidden");
  switchMidiTab(midiActiveTab);
  refreshMidiState();
  if (!midiPollTimer) {
    midiPollTimer = window.setInterval(refreshMidiState, 180);
  }
}

function closeMidiModal() {
  const dialog = $("#midi-dialog");
  if (dialog) dialog.classList.add("hidden");
  const bridge = midiBridge();
  if (bridge && midiState && midiState.learning && typeof bridge.cancel_midi_learn === "function") {
    bridge.cancel_midi_learn().catch(() => {});
  }
  if (midiPollTimer && (!midiState || midiState.status !== "connected")) {
    window.clearInterval(midiPollTimer);
    midiPollTimer = 0;
  }
}

function bindMidiModal() {
  bindEvent("#midi-open", "click", openMidiModal);
  bindEvent("#midi-close", "click", closeMidiModal);
  const dialog = $("#midi-dialog");
  if (dialog) {
    dialog.addEventListener("click", (e) => {
      if (e.target === dialog) closeMidiModal();
    });
  }
  document.addEventListener("keydown", async (e) => {
    if (kbLearnTarget) {
      e.preventDefault();
      if (e.key === "Escape") {
        kbLearnTarget = null;
        renderKeyboardPanel();
        return;
      }
      const target = kbLearnTarget;
      kbLearnTarget = null;
      const bridge = midiBridge();
      if (bridge && typeof bridge.update_keyboard_binding === "function") {
        const st = await bridge.update_keyboard_binding(target.command, target.action, e.code, target.marker || null);
        renderMidiState(st);
      } else {
        renderKeyboardPanel();
      }
      return;
    }

    if (e.key === "Escape") {
      if (!dialog || dialog.classList.contains("hidden")) return;
      if (midiState && midiState.learning) {
        const bridge = midiBridge();
        if (bridge && typeof bridge.cancel_midi_learn === "function") {
          bridge.cancel_midi_learn().then(renderMidiState).catch(() => {});
        }
        return;
      }
      closeMidiModal();
      return;
    }

    // Supresión automática de atajos cuando el foco está en inputs/búsquedas
    if (isTypingTarget(e.target)) return;
    if (e.ctrlKey || e.metaKey || e.altKey) return;

    const bindings = getActiveKeyboardBindings();
    const match = bindings.find((b) => b.key === e.code);
    if (!match) return;
    e.preventDefault();

    if (match.action === "reset") {
      const v = setCommandValueLocal(match.command, 0.5);
      pushKeyboardCommand(match.command, v);
      renderKeyboardPanel();
      return;
    }
    if (match.action === "trigger" && match.marker) {
      if (e.repeat) return;
      pushKeyboardCommand("recorder.marker", 1.0, match.marker);
      return;
    }
    kbHeldKeys.set(e.code, {
      command: match.command,
      action: match.action,
      fine: Boolean(e.shiftKey),
    });
    if (!kbSlewRaf) kbSlewRaf = requestAnimationFrame(kbSlewLoop);
  });

  document.addEventListener("keyup", (e) => {
    kbHeldKeys.delete(e.code);
  });
  window.addEventListener("blur", () => {
    kbHeldKeys.clear();
  });

  bindEvent("#kb-reset-defaults", "click", async () => {
    const bridge = midiBridge();
    if (bridge && typeof bridge.reset_keyboard_bindings === "function") {
      renderMidiState(await bridge.reset_keyboard_bindings());
    }
  });
  document.querySelectorAll(".midi-tab").forEach((btn) => {
    btn.addEventListener("click", () => switchMidiTab(btn.dataset.midiTab || "map"));
  });

  bindEvent("#midi-connect-btn", "click", async () => {
    const sel = $("#midi-device-select");
    const bridge = midiBridge();
    if (!bridge || !sel || !sel.value) return;
    renderMidiState(await bridge.connect_midi_device(sel.value));
  });
  bindEvent("#midi-reconnect-btn", "click", async () => {
    const bridge = midiBridge();
    if (!bridge) return;
    renderMidiState(await bridge.reconnect_midi_device());
  });
  bindEvent("#midi-disconnect-btn", "click", async () => {
    const bridge = midiBridge();
    if (!bridge) return;
    renderMidiState(await bridge.disconnect_midi_device());
  });
  bindEvent("#midi-conflict-replace", "click", async () => {
    const bridge = midiBridge();
    if (bridge) renderMidiState(await bridge.resolve_midi_conflict(true));
  });
  bindEvent("#midi-conflict-cancel", "click", async () => {
    const bridge = midiBridge();
    if (bridge) renderMidiState(await bridge.resolve_midi_conflict(false));
  });
  bindEvent("#midi-profile-save", "click", async () => {
    const input = $("#midi-profile-name");
    const bridge = midiBridge();
    const name = input && input.value ? input.value.trim() : "";
    if (!bridge || !name) return;
    renderMidiState(await bridge.save_midi_profile(name));
    input.value = "";
  });
  bindEvent("#midi-profile-import", "click", async () => {
    const bridge = midiBridge();
    if (bridge) renderMidiState(await bridge.import_midi_profile());
  });
  bindEvent("#midi-session-rec-btn", "click", async () => {
    const bridge = midiBridge();
    if (bridge) renderMidiState(await bridge.toggle_midi_session_recording());
  });

  if (dialog) {
    dialog.addEventListener("click", async (e) => {
      const btn = e.target.closest("button");
      if (!btn) return;
      const bridge = midiBridge();
      if (!bridge) return;

      if (btn.dataset.kbLearn) {
        const [command, action, marker] = btn.dataset.kbLearn.split(":");
        kbLearnTarget = { command, action, marker: marker || null };
        renderKeyboardPanel();
      } else if (btn.dataset.midiLearn) {
        const [kind, key] = btn.dataset.midiLearn.split(":");
        renderMidiState(await bridge.start_midi_learn(kind, key));
      } else if (btn.dataset.midiClear) {
        const [kind, key] = btn.dataset.midiClear.split(":");
        renderMidiState(await bridge.clear_midi_target(kind, key));
      } else if (btn.dataset.midiInv) {
        const [kind, key] = btn.dataset.midiInv.split(":");
        const entry = findMidiEntry(midiState ? midiState.entries : [], kind, key);
        if (entry) renderMidiState(await bridge.update_midi_entry_options(kind, key, !entry.inverted, null, null));
      } else if (btn.dataset.midiDetent) {
        const [kind, key] = btn.dataset.midiDetent.split(":");
        const entry = findMidiEntry(midiState ? midiState.entries : [], kind, key);
        if (entry) renderMidiState(await bridge.update_midi_entry_options(kind, key, null, null, !entry.detent_center));
      } else if (btn.dataset.profileLoad) {
        renderMidiState(await bridge.load_midi_profile(btn.dataset.profileLoad));
      } else if (btn.dataset.profileDup) {
        const newName = `${btn.dataset.profileDup} copia`;
        renderMidiState(await bridge.duplicate_midi_profile(btn.dataset.profileDup, newName));
      } else if (btn.dataset.profileRename) {
        const newName = window.prompt("Nuevo nombre del perfil MIDI:", btn.dataset.profileRename);
        if (newName && newName.trim()) {
          renderMidiState(await bridge.rename_midi_profile(btn.dataset.profileRename, newName.trim()));
        }
      } else if (btn.dataset.profileExport) {
        renderMidiState(await bridge.export_midi_profile(btn.dataset.profileExport));
      } else if (btn.dataset.profileDel) {
        renderMidiState(await bridge.delete_midi_profile(btn.dataset.profileDel));
      } else if (btn.dataset.sessionRef) {
        renderMidiState(await bridge.set_midi_session_reference(btn.dataset.sessionRef, btn.dataset.sessionRefNext === "1"));
      } else if (btn.dataset.sessionView) {
        const data = await bridge.get_midi_session(btn.dataset.sessionView);
        const box = $("#midi-session-preview");
        if (box && data && data.meta) {
          box.classList.remove("hidden");
          const lines = (data.events || []).slice(0, 24).map((ev) => (
            `c.${ev.bar}:${ev.beat} · Deck ${ev.deck} · ${ev.param || ev.marker} · ${ev.value_db !== null && ev.value_db !== undefined ? `${ev.value_db} dB` : `${Math.round(Number(ev.value_norm || 0) * 100)}%`}`
          ));
          box.textContent = `${data.meta.name}${data.meta.missing_tracks ? " [MODO REFERENCIA: falta audio]" : ""}\n` + (lines.length ? lines.join("\n") : "(sin eventos)");
        }
      }
    });
  }
}

async function checkAppUpdateOnStartup() {
  const bridge = midiBridge();
  if (!bridge || typeof bridge.check_app_update !== "function") return;
  try {
    const info = await bridge.check_app_update();
    const btn = $("#update-btn");
    const label = $("#update-btn-label");
    if (!btn || !label) return;
    if (info && info.available && info.version) {
      label.textContent = `Actualizar ${info.version}`;
      btn.classList.remove("hidden");
      btn.dataset.version = String(info.version);
      notify(`Nueva versión disponible: v${info.version}. Tocá «Actualizar ${info.version}» para instalar.`, false);
    } else {
      btn.classList.add("hidden");
    }
  } catch (_err) {
    // chequeo silencioso: nunca interrumpe al DJ si no hay red
  }
}

function bindUpdateButton() {
  bindEvent("#update-btn", "click", async () => {
    const bridge = midiBridge();
    const btn = $("#update-btn");
    const label = $("#update-btn-label");
    if (!bridge || typeof bridge.install_app_update !== "function") return;
    if (btn) btn.disabled = true;
    if (label) label.textContent = "Descargando…";
    try {
      const res = await bridge.install_app_update();
      if (res && res.ok) {
        if (res.dev_mode) {
          notify(`Actualización v${res.version} descargada y verificada (SHA-256) en: ${res.downloaded}`, false);
          if (label) label.textContent = `Lista v${res.version}`;
        } else {
          notify(`Instalando v${res.version}… Trelew Deck se reiniciará.`, false);
        }
      } else {
        const msg = res && res.error ? res.error : "No se pudo actualizar.";
        notify(msg, true);
        if (btn && label) {
          btn.disabled = false;
          label.textContent = `Actualizar ${btn.dataset.version || ""}`.trim();
        }
      }
    } catch (err) {
      notify(err && err.message ? err.message : String(err), true);
      if (btn && label) {
        btn.disabled = false;
        label.textContent = `Actualizar ${btn.dataset.version || ""}`.trim();
      }
    }
  });
}

bindEvents();
bindMidiModal();
bindUpdateButton();
renderMixValues("A");
renderMixValues("B");

if (window.pywebview && window.pywebview.api) {
  start();
  refreshMidiState();
  window.setTimeout(checkAppUpdateOnStartup, 1200);
} else {
  window.addEventListener("pywebviewready", () => {
    start();
    refreshMidiState();
    window.setTimeout(checkAppUpdateOnStartup, 1200);
  }, { once: true });
  // Si el puente de pywebview nunca avisa, no dejar al DJ atrapado en el skeleton.
  if (typeof window.setTimeout === "function") {
    window.setTimeout(() => {
      if (!started) hideStartupSkeleton();
    }, 10000);
  }
}
