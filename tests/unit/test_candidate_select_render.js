"use strict";

// Reproducción del flujo "Usar esta propuesta" con un DOM simulado:
// verifica que al elegir una propuesta la curva de energía y las tarjetas
// de pistas del set actual se redibujen con el plan nuevo.

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const appPath = path.resolve(
  __dirname,
  "../../src/dj_automix/infrastructure/ui/web/app.js",
);
const livePath = path.resolve(
  __dirname,
  "../../src/dj_automix/infrastructure/ui/web/live_state.js",
);
const source = fs.readFileSync(appPath, "utf8");
const liveSource = fs.readFileSync(livePath, "utf8");

function makeElement(tag = "div") {
  const attrs = {};
  const listeners = {};
  const classes = new Set();
  const el = {
    tagName: String(tag).toUpperCase(),
    dataset: {},
    style: {},
    children: [],
    childNodes: [],
    classList: {
      add: (...names) => names.forEach((name) => classes.add(name)),
      remove: (...names) => names.forEach((name) => classes.delete(name)),
      toggle: (name, force) => {
        const on = force === undefined ? !classes.has(name) : Boolean(force);
        if (on) classes.add(name);
        else classes.delete(name);
        return on;
      },
      contains: (name) => classes.has(name),
    },
    className: "",
    textContent: "",
    innerHTML: "",
    value: "",
    checked: false,
    hidden: false,
    disabled: false,
    title: "",
    options: [],
    parentElement: null,
    parentNode: null,
    clientWidth: 800,
    clientHeight: 400,
    scrollWidth: 800,
    scrollHeight: 400,
    scrollTop: 0,
    scrollLeft: 0,
    offsetWidth: 800,
    offsetHeight: 400,
    draggable: false,
    tabIndex: 0,
    attrs,
    listeners,
    setAttribute: (key, value) => {
      attrs[key] = String(value);
    },
    getAttribute: (key) => (key in attrs ? attrs[key] : null),
    removeAttribute: (key) => {
      delete attrs[key];
    },
    hasAttribute: (key) => key in attrs,
    appendChild: (child) => {
      el.children.push(child);
      return child;
    },
    append: (...nodes) => {
      el.children.push(...nodes);
    },
    prepend: (...nodes) => {
      el.children.unshift(...nodes);
    },
    replaceChildren: (...nodes) => {
      el.children = [...nodes];
    },
    insertBefore: (child) => {
      el.children.push(child);
      return child;
    },
    remove: () => {},
    addEventListener: (type, handler) => {
      (listeners[type] ||= []).push(handler);
    },
    removeEventListener: () => {},
    dispatchEvent: () => true,
    querySelector: () => null,
    querySelectorAll: () => [],
    closest: () => null,
    matches: () => false,
    contains: () => false,
    getElementsByTagName: () => [],
    getBoundingClientRect: () => ({
      left: 0,
      top: 0,
      right: 800,
      bottom: 400,
      width: 800,
      height: 400,
      x: 0,
      y: 0,
    }),
    focus: () => {},
    blur: () => {},
    click: () => {},
    scrollIntoView: () => {},
    getContext: () => makeContext(),
  };
  return el;
}

function makeContext() {
  const handler = {
    get: (target, prop) => {
      if (prop === "canvas") return target.canvas || (target.canvas = makeElement("canvas"));
      if (prop in target) return target[prop];
      if (typeof prop === "symbol") return undefined;
      const fn = (...args) => {
        void args;
        return makeAnything();
      };
      target[prop] = fn;
      return fn;
    },
    set: (target, prop, value) => {
      target[prop] = value;
      return true;
    },
  };
  return new Proxy({}, handler);
}

function makeAnything() {
  const fn = () => makeAnything();
  return new Proxy(fn, {
    get: (target, prop) => {
      if (prop === Symbol.toPrimitive) return () => 0;
      if (prop === "valueOf") return () => 0;
      if (prop === "toString") return () => "";
      if (prop === "width" || prop === "height") return 0;
      if (prop === "length") return 0;
      return makeAnything();
    },
    apply: () => makeAnything(),
  });
}

function loadApp() {
  const elements = new Map();
  const elementFor = (selector) => {
    if (!elements.has(selector)) elements.set(selector, makeElement("div"));
    return elements.get(selector);
  };
  const documentStub = {
    body: elementFor("body"),
    documentElement: elementFor("html"),
    title: "",
    hidden: false,
    createElement: (tag) => makeElement(tag),
    createElementNS: (_ns, tag) => makeElement(tag),
    createTextNode: (text) => ({ textContent: text }),
    createDocumentFragment: () => makeElement("#fragment"),
    querySelector: (selector) => elementFor(selector),
    querySelectorAll: () => [],
    getElementById: (id) => elementFor(`#${id}`),
    addEventListener: () => {},
    removeEventListener: () => {},
    getSelection: () => null,
  };
  const windowStub = {
    addEventListener: () => {},
    removeEventListener: () => {},
    devicePixelRatio: 2,
    innerWidth: 1440,
    innerHeight: 900,
    location: { href: "file:///app/index.html", search: "" },
    setTimeout: (fn) => {
      void fn;
      return 0;
    },
    clearTimeout: () => {},
    setInterval: () => 0,
    clearInterval: () => {},
    requestAnimationFrame: () => 0,
    cancelAnimationFrame: () => {},
    getComputedStyle: () => ({ getPropertyValue: () => "" }),
    matchMedia: () => ({ matches: false, addEventListener: () => {}, addListener: () => {} }),
    localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
    confirm: () => true,
    open: () => null,
    btoa: (text) => Buffer.from(String(text), "binary").toString("base64"),
    atob: (text) => Buffer.from(String(text), "base64").toString("binary"),
  };
  const sandbox = {
    window: windowStub,
    document: documentStub,
    console,
    performance: { now: () => Date.now() },
    navigator: { clipboard: {}, userAgent: "node" },
    location: windowStub.location,
    localStorage: windowStub.localStorage,
    setTimeout: windowStub.setTimeout,
    clearTimeout: windowStub.clearTimeout,
    setInterval: windowStub.setInterval,
    clearInterval: windowStub.clearInterval,
    requestAnimationFrame: windowStub.requestAnimationFrame,
    cancelAnimationFrame: windowStub.cancelAnimationFrame,
    getComputedStyle: windowStub.getComputedStyle,
    matchMedia: windowStub.matchMedia,
    btoa: windowStub.btoa,
    atob: windowStub.atob,
    ResizeObserver: class { observe() {} unobserve() {} disconnect() {} },
    IntersectionObserver: class { observe() {} unobserve() {} disconnect() {} },
    MutationObserver: class { observe() {} disconnect() {} },
    URL: { createObjectURL: () => "blob:x", revokeObjectURL: () => {} },
    Blob: class {},
    File: class {},
    FileReader: class {},
    AbortController: class { abort() {} },
    crypto: { getRandomValues: (arr) => arr },
  };
  sandbox.globalThis = sandbox;
  vm.createContext(sandbox);
  vm.runInContext(liveSource, sandbox, { filename: "live_state.js" });
  if (sandbox.window && sandbox.window.liveSlots) {
    sandbox.liveSlots = sandbox.window.liveSlots;
  }
  vm.runInContext(source, sandbox, { filename: "app.js" });
  return { sandbox, elements, windowStub };
}

function makeState(titles, { selectedIndex = 0, energies = null, revision = 1 } = {}) {
  const slots = titles.map((title, index) => ({
    index,
    title,
    path: `D:/music/${title}.mp3`,
    bpm: 120 + index,
    camelot: "8A",
    key: "8A",
    energy: energies ? energies[index] : 0.4 + index * 0.1,
    duration_beats: 128,
    duration_seconds: 60,
    approved: false,
    segments: [],
    envelope: [],
  }));
  return {
    slots,
    plan_revision: revision,
    selected_index: selectedIndex,
    pending_count: slots.length,
    approved_count: 0,
    gate_ready: false,
    anchor_keys: ["8A"],
    messages: [],
    master_levels: [0, 0],
    latency_ms: 0,
    playback: { A: { playing: false }, B: { playing: false } },
    automix: { playing: false },
    recording: { recording: false },
    midi: { active: false, device: null, output_path: null },
    summary: null,
    candidate_preview: null,
    track_count: slots.length,
    average_energy: 0.5,
  };
}

test("elegir una propuesta redibuja la curva de energía y las posiciones", async () => {
  const { sandbox, elements, windowStub } = loadApp();

  const oldState = makeState(["alfa", "bravo", "charly"], {
    energies: [0.4, 0.5, 0.6],
    revision: 1,
  });
  const newState = makeState(["charly", "alfa", "bravo"], {
    selectedIndex: 0,
    energies: [0.9, 0.2, 0.7],
    revision: 2,
  });

  let selectedCalls = 0;
  windowStub.pywebview = {
    api: {
      select_set_candidate: async (searchId, candidateId) => {
        selectedCalls += 1;
        assert.equal(searchId, "search-1");
        assert.equal(candidateId, "cand-2");
        return newState;
      },
      get_state: async () => newState,
      get_playback_state: async () => newState.playback,
    },
  };

  sandbox.render(oldState);
  const line = elements.get("#energy-curve-line");
  const cards = elements.get("#energy-track-cards");
  const oldPath = line.attrs.d;
  assert.ok(oldPath && oldPath.length > 0, "la curva inicial debe estar dibujada");
  assert.equal(cards.children.length, 3, "tres tarjetas de pista");

  const choose = makeElement("button");
  choose.dataset.searchId = "search-1";
  choose.dataset.candidateId = "cand-2";
  const event = {
    target: {
      closest: (selector) => (selector === "button[data-candidate-id]" ? choose : null),
    },
  };

  const results = elements.get("#candidate-results");
  const handlers = results.listeners.click || [];
  assert.ok(handlers.length > 0, "el handler de candidatos debe estar registrado");
  await handlers[0](event);

  assert.equal(selectedCalls, 1, "select_set_candidate debe llamarse una vez");

  const newPath = line.attrs.d;
  assert.ok(newPath && newPath !== oldPath, "la curva de energía debe redibujarse");
  assert.equal(cards.children.length, 3, "las tarjetas deben reconstruirse");

  const cardIndexes = cards.children.map((card) => card.dataset.index);
  assert.deepEqual(
    cardIndexes,
    ["0", "1", "2"],
    "las posiciones deben corresponder al plan nuevo",
  );

  // El orden nuevo (charly primero) debe reflejarse en las tarjetas.
  const cardText = cards.children.map((card) => card.innerHTML).join("\n");
  assert.ok(cardText.includes("charly"), "charly debe figurar en las tarjetas");
  assert.ok(
    cards.children[0].innerHTML.includes("charly"),
    "la primera tarjeta debe ser charly (plan nuevo)",
  );

  // Volver a la pestaña Preparar re-renderiza desde appState: no debe reventar
  // ni volver al plan anterior.
  sandbox.switchTab("prepare");
  const afterTab = elements.get("#energy-track-cards");
  assert.equal(afterTab.children.length, 3, "cambiar de pestaña conserva las tarjetas");
  assert.ok(
    afterTab.children[0].innerHTML.includes("charly"),
    "cambiar de pestaña conserva la propuesta elegida",
  );
  assert.ok(
    elements.get("#energy-curve-line").attrs.d === newPath,
    "cambiar de pestaña conserva la curva nueva",
  );
});

test("una respuesta vieja de get_state no pisa la propuesta elegida", async () => {
  const { sandbox, elements, windowStub } = loadApp();

  const oldState = makeState(["alfa", "bravo", "charly"], {
    energies: [0.4, 0.5, 0.6],
    revision: 1,
  });
  const newState = makeState(["charly", "alfa", "bravo"], {
    energies: [0.9, 0.2, 0.7],
    revision: 2,
  });

  let resolveStale;
  const staleResponse = new Promise((resolve) => {
    resolveStale = resolve;
  });
  windowStub.pywebview = {
    api: {
      get_state: () => staleResponse,
      select_set_candidate: async () => newState,
      get_playback_state: async () => newState.playback,
    },
  };

  sandbox.render(oldState);
  const line = elements.get("#energy-curve-line");
  const cards = elements.get("#energy-track-cards");
  const oldPath = line.attrs.d;
  assert.ok(oldPath && oldPath.length > 0, "la curva inicial debe estar dibujada");

  // Un get_state disparado antes de la selección queda en vuelo (revisión 1).
  const inflight = sandbox.invoke("get_state");

  // La selección responde primero (revisión 2) y redibuja el set nuevo.
  const selected = await sandbox.invoke("select_set_candidate", "s1", "c1");
  assert.ok(selected, "la selección debe devolver el estado");
  const newPath = line.attrs.d;
  assert.ok(newPath && newPath !== oldPath, "la curva debe quedar con la propuesta nueva");
  assert.ok(
    cards.children[0].innerHTML.includes("charly"),
    "la primera posición debe ser charly",
  );

  // La respuesta vieja llega después: no debe pisar el render nuevo.
  resolveStale(oldState);
  await inflight;

  assert.equal(
    line.attrs.d,
    newPath,
    "la respuesta vieja no debe alterar la curva de energía",
  );
  assert.ok(
    cards.children[0].innerHTML.includes("charly"),
    "la respuesta vieja no debe alterar las posiciones",
  );
});
