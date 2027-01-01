"use strict";

// Stub de DOM/WebView para cargar app.js con node:test (sin navegador).
// Compartido por tests/unit/test_candidate_select_render.js y
// tests/unit/test_startup_flow.js.

const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const webDir = path.resolve(
  __dirname,
  "../../../src/dj_automix/infrastructure/ui/web",
);
const appPath = path.join(webDir, "app.js");
const livePath = path.join(webDir, "live_state.js");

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

function loadApp({ missing = [] } = {}) {
  const elements = new Map();
  // Selectores ausentes del HTML (p. ej. una versión vieja cacheada): el
  // lookup devuelve null para que las guard-clauses de app.js se ejerciten.
  const missingSet = new Set(missing);
  const elementFor = (selector) => {
    if (missingSet.has(selector)) return null;
    if (!elements.has(selector)) elements.set(selector, makeElement("div"));
    return elements.get(selector);
  };
  // Los 4 botones del indicador de flujo conservan su identidad entre consultas
  // (como en el DOM real) para poder leer sus clases tras cada cambio de paso.
  const flowSteps = [1, 2, 3, 4].map((step) => {
    const button = makeElement("button");
    button.dataset.flowStep = String(step);
    return button;
  });
  const stepsFor = (selector) =>
    typeof selector === "string"
    && selector.includes(".flow-step")
    && !missingSet.has("#flow-stepper")
      ? [...flowSteps]
      : [];
  const stepper = elementFor("#flow-stepper");
  if (stepper) {
    stepper.querySelector = (selector) => stepsFor(selector)[0] || null;
    stepper.querySelectorAll = (selector) => stepsFor(selector);
  }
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
    querySelectorAll: (selector) => stepsFor(selector),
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
  return { sandbox, elements, windowStub, flowSteps };
}

function makeState(
  titles,
  { selectedIndex = 0, energies = null, revision = 1, setName = "Set actual" } = {},
) {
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
    set_name: setName,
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

module.exports = { makeElement, loadApp, makeState };
