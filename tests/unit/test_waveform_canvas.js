"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const appPath = path.resolve(
  __dirname,
  "../../src/dj_automix/infrastructure/ui/web/app.js",
);
const source = fs.readFileSync(appPath, "utf8");

function loadApp() {
  const sandbox = {
    window: { addEventListener() {}, devicePixelRatio: 2 },
    document: {
      querySelector: () => null,
      querySelectorAll: () => [],
      addEventListener() {},
      documentElement: { style: {} },
    },
    requestAnimationFrame() {},
  };
  vm.createContext(sandbox);
  vm.runInContext(source, sandbox, { filename: "app.js" });
  return sandbox;
}

// Pista A saliente (143.55 BPM) y pista B entrante (136 BPM) del plan real.
const pair = [
  {
    bpm: 143.55,
    duration_beats: 777,
    mix_out_start_beat: 568,
    mix_out_end_beat: 756,
    break_stop_bar: 189,
    exit_beat: 756,
  },
  {
    bpm: 136.0,
    duration_beats: 774,
    mix_in_beat: 0.4737,
    mix_out_start_beat: 648,
    break_stop_bar: 158,
    mix_in_break_bar: 29,
    entry_beat: 0.0,
  },
];

test("deckAnchors keeps each deck on its own beat grid", () => {
  const app = loadApp();
  const anchors = app.deckAnchors(pair);
  assert.equal(anchors.A.mixOutBeat, 568);
  assert.equal(anchors.A.breakBeat, 756);
  assert.equal(anchors.B.mixInBeat, 0.4737);
  assert.equal(anchors.B.breakBeat, 116);
});

test("computeCrossOffset is zero at planned entry and does not invent +35.75B", () => {
  const app = loadApp();
  const planned = app.computeCrossOffset(pair, {
    playback: {
      A: { playing: true, position_beats: 568 },
      B: { playing: true, position_beats: 0.4737 },
    },
  });
  assert.ok(Math.abs(planned.barsOff) < 0.01);
  assert.equal(planned.bpm, 136.0);

  // Antes: proyectar mix_out_start_beat de B (648) sobre A en 505 daba +35.75B.
  const staleGridError = ((0.4737 - 0.4737) - (505 - 648)) / 4;
  assert.ok(Math.abs(staleGridError - 35.75) < 0.001);

  const corrected = app.computeCrossOffset(pair, {
    playback: {
      A: { playing: true, position_beats: 505 },
      B: { playing: true, position_beats: 0.4737 },
    },
  });
  const expectedBars = (63 * 60 / 143.55) / (4 * 60 / 136.0);
  assert.ok(Math.abs(corrected.barsOff - expectedBars) < 0.01);
  assert.ok(corrected.barsOff < 16);
});

test("overview markers separate MIX OUT and BRK without overlap", () => {
  const app = loadApp();
  const close = app.layoutOverviewMarkers(
    [
      { beat: 568, label: "MIX OUT", priority: 0 },
      { beat: 575, label: "BRK", priority: 1 },
    ],
    777,
  );
  assert.equal(close.length, 2);
  assert.notEqual(close[0].row, close[1].row);

  const real = app.layoutOverviewMarkers(
    [
      { beat: 568, label: "MIX OUT", priority: 0 },
      { beat: 756, label: "BRK", priority: 1 },
    ],
    777,
  );
  assert.equal(real.length, 2);
  for (const item of real) {
    assert.ok(item.left >= 0 && item.left <= 100);
  }
});

function fakeCtx() {
  const calls = [];
  return {
    calls,
    fillStyle: null,
    strokeStyle: "",
    lineWidth: 1,
    setTransform() {},
    createLinearGradient: () => ({ kind: "gradient", addColorStop() {} }),
    save() {},
    restore() {},
    beginPath() {},
    moveTo() {},
    lineTo() {},
    stroke() {},
    fillRect(x, y, w, h) {
      calls.push({ x, y, w, h, style: this.fillStyle });
    },
  };
}

test("stacked waveform renders at devicePixelRatio with soft dynamics and transient-only highlight", () => {
  const app = loadApp();
  const columns = 128;
  const min = [];
  const max = [];
  const low = [];
  const mid = [];
  const high = [];
  const transient = [];
  for (let i = 0; i < columns; i += 1) {
    const base = 0.18 + 0.08 * Math.sin(i * 0.45);
    const isKick = i === 10 || i === 42 || i === 78 || i === 110;
    const amp = isKick ? 1.0 : (i === 60 ? 1.35 : base);
    max.push(amp);
    min.push(-amp * 0.92);
    low.push(isKick ? 0.9 : 0.3);
    mid.push(0.25);
    high.push(0.15);
    transient.push(isKick ? 1 : 0);
  }
  const canvas = fakeCtx();
  app.drawStackedWaveform(canvas, {
    width: 200,
    baselineY: 79,
    direction: -1,
    maxHeight: 64,
    fullWave: { min, max, low, mid, high, transient },
    env: null,
    startBeat: 0,
    endBeat: 16,
    totalBeats: 16,
    pixelScale: 2,
  });

  const baseCols = canvas.calls.filter((c) => c.style && c.style.kind === "gradient");
  assert.equal(baseCols.length, 400);
  assert.equal(new Set(baseCols.map((c) => c.x)).size, 400);
  assert.ok(baseCols.every((c) => c.w === 1));
  assert.ok(new Set(baseCols.map((c) => c.h.toFixed(3))).size > 40);
  const maxH = Math.max(...baseCols.map((c) => c.h));
  assert.ok(maxH > 0 && maxH <= 64 * 2 * 0.99);
  // Deck A back-to-back: crece solo hacia arriba desde la linea central.
  assert.ok(baseCols.every((c) => c.y + c.h <= 79 * 2 + 0.01));

  const crests = canvas.calls.filter(
    (c) => c.style === "rgba(255,255,255,0.95)" || c.style === "rgba(185,242,255,0.82)",
  );
  assert.ok(crests.length > 0);
  assert.ok(crests.length < 400 * 0.25);
});
