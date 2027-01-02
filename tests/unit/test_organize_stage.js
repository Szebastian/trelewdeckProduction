"use strict";

// Etapa 3 del flujo: panel único «Elige tono inicial y energía».
// Verifica rueda de Camelot iluminada con los tonos de la biblioteca, tono
// obligatorio antes de mostrar gráficos, tarjetas limpias con selección y CTA
// «Organizar DJ Set». Ver harness/specs/organize-stage/spec.md.

const assert = require("node:assert/strict");
const test = require("node:test");

const { loadApp, makeState } = require("./helpers/dom_stub");

function flush() {
  return new Promise((resolve) => setImmediate(resolve));
}

function activeStep(flowSteps) {
  const index = flowSteps.findIndex((button) => button.classList.contains("is-active"));
  return index === -1 ? null : index + 1;
}

function syncSelectOptions(anchor) {
  anchor.options = anchor.children;
}

function installCardQueries(results) {
  results.querySelectorAll = (selector) => {
    if (selector === ".candidate-card") return results.children;
    if (selector === ".candidate-card.is-selected") {
      return results.children.filter((card) => card.classList.contains("is-selected"));
    }
    return [];
  };
}

function makeCandidate(overrides = {}) {
  const slots = overrides.slots || [
    {
      title: "alfa",
      path: "D:/music/alfa.mp3",
      bpm: 120,
      camelot: "8A",
      key: "8A",
      energy: 0.4,
      duration_beats: 128,
      energy_score: { energy_score: 0.8 },
    },
    {
      title: "bravo",
      path: "D:/music/bravo.mp3",
      bpm: 122,
      camelot: "8A",
      key: "8A",
      energy: 0.6,
      duration_beats: 128,
      energy_score: { energy_score: 0.6 },
    },
    {
      title: "charly",
      path: "D:/music/charly.mp3",
      bpm: 124,
      camelot: "9B",
      key: "9B",
      energy: 0.8,
      duration_beats: 128,
      energy_score: { energy_score: 1.0 },
    },
  ];
  return {
    candidate_id: "cand-1",
    duration_seconds: 3600,
    average_energy: 0.6,
    key_progression: ["8A", "8A", "9B"],
    slots,
    ...overrides,
  };
}

function makeBatch(overrides = {}) {
  return {
    search_id: "search-1",
    requested_count: 4,
    scanned_count: 120,
    complete: true,
    candidates: [makeCandidate()],
    ...overrides,
  };
}

function makeMixedState(withTracks = true) {
  const state = makeState(withTracks ? ["alfa", "bravo", "charly"] : []);
  if (withTracks) {
    state.slots[0].camelot = "8A";
    state.slots[1].camelot = "8A";
    state.slots[2].camelot = "9B";
    state.anchor_keys = ["8A", "9B"];
  }
  return state;
}

async function boot({
  withTracks = true,
  batch = makeBatch(),
  missing = [],
  searchSpy,
  selectSpy,
} = {}) {
  const loaded = loadApp({ missing });
  const state = makeMixedState(withTracks);
  const newState = makeMixedState(withTracks);
  newState.plan_revision = 2;
  const api = {
    get_state: async () => state,
    import_audio: async () => state,
    organize_paths: async () => state,
    get_playback_state: async () => state.playback,
    search_set_candidates: async (...args) => {
      if (searchSpy) searchSpy(...args);
      return batch;
    },
    more_set_candidates: async () => batch,
    select_set_candidate: async (...args) => {
      if (selectSpy) selectSpy(...args);
      return newState;
    },
  };
  loaded.windowStub.pywebview = { api };
  await loaded.sandbox.start();
  const anchor = loaded.elements.get("#set-anchor");
  if (anchor) syncSelectOptions(anchor);
  return { ...loaded, state, newState };
}

test("la rueda ilumina solo los tonos presentes en la biblioteca", async () => {
  const { sandbox, elements } = await boot();
  sandbox.render(makeMixedState());

  const svg = elements.get("#camelot-wheel-container").children[0];
  const wedges = svg.children;
  assert.equal(wedges.length, 24, "la rueda dibuja 12 mayores + 12 menores");
  const byKey = new Map(wedges.map((wedge) => [wedge.dataset.camelotKey, wedge]));
  for (const key of ["8A", "9B"]) {
    assert.match(
      byKey.get(key).getAttribute("class"),
      /has-tracks/,
      `${key} debe estar iluminado`,
    );
  }
  for (const key of ["1A", "5B", "12A"]) {
    assert.doesNotMatch(
      byKey.get(key).getAttribute("class"),
      /has-tracks/,
      `${key} sin pistas no debe iluminarse`,
    );
  }
});

test("sin tono elegido no se muestran gráficos ni se busca (AC-5)", async () => {
  const calls = [];
  const { sandbox, elements } = await boot({ searchSpy: (...args) => calls.push(args) });
  elements.get("#organize-dialog").classList.add("hidden");

  sandbox.openOrganizeDialog();

  const anchor = elements.get("#set-anchor");
  assert.equal(anchor.value, "", "el placeholder queda seleccionado al abrir");
  assert.equal(anchor.children[0].value, "", "la primera opción es el placeholder");
  assert.equal(anchor.children[0].disabled, true);
  assert.equal(elements.get("#candidate-results").children.length, 0, "sin propuestas ni gráficos");
  assert.equal(
    elements.get("#candidate-empty").classList.contains("hidden"),
    false,
    "se muestra el estado vacío",
  );
  assert.equal(elements.get("#candidate-empty-title").textContent, "Elegí un tono inicial");
  assert.equal(
    elements.get("#candidate-empty-text").textContent,
    "Tocá un tono iluminado en la rueda.",
  );
  assert.equal(elements.get("#generate-candidates").disabled, true);
  assert.equal(elements.get("#candidate-apply").disabled, true);
  assert.deepEqual(calls, [], "no se dispara búsqueda sin tono elegido");
  assert.equal(
    elements.get("#camelot-active-badge").textContent,
    "Sin tono",
    "la rueda indica que falta elegir tono",
  );
});

test("elegir un tono en la rueda lo marca como inicio y habilita la búsqueda (AC-5)", async () => {
  const { sandbox, elements } = await boot();
  sandbox.openOrganizeDialog();
  elements.get("#set-duration").value = "60";
  elements.get("#set-anchor").options = elements.get("#set-anchor").children;

  const selected = sandbox.selectCamelotAnchor("8A", false);
  assert.equal(selected, true);
  const anchor = elements.get("#set-anchor");
  assert.equal(anchor.value, "8A");
  assert.equal(elements.get("#camelot-active-badge").textContent, "Inicio 8A");
  assert.equal(elements.get("#hub-key").textContent, "8A");
  assert.equal(elements.get("#hub-note").textContent, "Am");
  assert.equal(elements.get("#generate-candidates").disabled, false);
  assert.equal(
    elements.get("#candidate-empty-title").textContent,
    "Sin combinaciones",
    "con tono elegido el vacío invita a buscar",
  );
  const svg = elements.get("#camelot-wheel-container").children[0];
  const anchorWedge = svg.children.find((wedge) => wedge.dataset.camelotKey === "8A");
  assert.match(anchorWedge.getAttribute("class"), /is-anchor/);

  assert.equal(
    sandbox.selectCamelotAnchor("1A", false),
    false,
    "no se puede elegir un tono ausente de la biblioteca",
  );
  assert.equal(anchor.value, "8A", "el tono elegido no cambia");
});

test("buscar muestra tarjetas limpias con ruta, curva y confianza (AC-2, AC-6)", async () => {
  const calls = [];
  const { sandbox, elements } = await boot({ searchSpy: (...args) => calls.push(args) });
  sandbox.openOrganizeDialog();
  sandbox.selectCamelotAnchor("8A", false);
  elements.get("#set-duration").value = "60";
  sandbox.updateSetPlanner();

  await sandbox.searchCandidates();

  assert.equal(calls.length, 1);
  assert.deepEqual(calls[0], [60, "8A", "warmup"]);
  const results = elements.get("#candidate-results");
  assert.equal(results.children.length, 1);
  assert.equal(elements.get("#candidate-empty").classList.contains("hidden"), true);
  assert.equal(elements.get("#candidate-status").textContent, "1 propuestas");
  assert.equal(elements.get("#candidate-more").classList.contains("hidden"), true);

  const card = results.children[0];
  assert.equal(card.dataset.curveLabel, "Ascenso Progresivo");
  assert.equal(card.dataset.route, "8A → 9B", "la ruta deduplica repeticiones consecutivas");
  assert.equal(card.getAttribute("role"), "radio");
  assert.equal(card.getAttribute("aria-checked"), "false");
  assert.equal(
    card.children.length,
    4,
    "tarjeta limpia: cabecera, acciones, gráfico y pistas",
  );
  assert.equal(
    card.children[0].children[1].children[1].textContent,
    "80%",
    "confianza media 0.80/0.60/1.00",
  );
  assert.equal(card.children[0].children[0].children[1].textContent, "Ascenso Progresivo");
  assert.equal(card.children[0].children[1].children[0].textContent, "8A → 9B");
  const headingActions = card.children[1];
  const previewButton = headingActions.children[1];
  const previewLabel = previewButton.children[1];
  assert.equal(previewLabel.textContent, "Preescuchar");
  const trackDetails = card.children[3];
  assert.equal(trackDetails.children[0].textContent, "Pistas (3)");
});

test("marcar una tarjeta actualiza el pie y habilita «Organizar DJ Set» (AC-3, AC-4)", async () => {
  const { sandbox, elements } = await boot();
  sandbox.openOrganizeDialog();
  sandbox.selectCamelotAnchor("8A", false);
  await sandbox.searchCandidates();
  const results = elements.get("#candidate-results");
  installCardQueries(results);
  const card = results.children[0];

  // Clic delegado en la tarjeta (no en un botón ni en el gráfico).
  const handler = results.listeners.click[0];
  await handler({
    target: {
      closest: (selector) => {
        if (selector === ".candidate-card") return card;
        return null;
      },
    },
  });

  assert.equal(card.classList.contains("is-selected"), true);
  assert.equal(card.getAttribute("aria-checked"), "true");
  assert.equal(elements.get("#candidate-apply").disabled, false);
  const duration = elements.get("#set-duration").value;
  assert.equal(
    elements.get("#selection-summary").textContent,
    `${duration} min · Inicio 8A (Am) · Ascenso Progresivo (8A → 9B)`,
  );
});

test("«Organizar DJ Set» aplica la propuesta marcada y abre la Sesión de DJ (AC-4)", async () => {
  const selectedCalls = [];
  const { sandbox, elements, flowSteps } = await boot({
    selectSpy: (...args) => selectedCalls.push(args),
  });
  sandbox.openOrganizeDialog();
  sandbox.selectCamelotAnchor("8A", false);
  await sandbox.searchCandidates();
  const results = elements.get("#candidate-results");
  installCardQueries(results);
  const card = results.children[0];
  sandbox.selectCandidateCard(card);

  const applyHandlers = elements.get("#candidate-apply").listeners.click || [];
  assert.ok(applyHandlers.length > 0, "el CTA debe estar conectado");
  await applyHandlers[0]();
  await flush();

  assert.deepEqual(selectedCalls, [["search-1", "cand-1"]]);
  assert.equal(
    elements.get("#organize-dialog").classList.contains("hidden"),
    true,
    "el diálogo se cierra",
  );
  assert.equal(activeStep(flowSteps), 4, "avanza al paso 4 (Sesión de DJ)");
  assert.equal(
    elements.get("#mix-view").classList.contains("hidden"),
    false,
    "la vista de cabina queda visible",
  );
});

test("cambiar de tono limpia propuestas y selección anterior (AC-5)", async () => {
  const { sandbox, elements } = await boot();
  sandbox.openOrganizeDialog();
  sandbox.selectCamelotAnchor("8A", false);
  await sandbox.searchCandidates();
  const results = elements.get("#candidate-results");
  installCardQueries(results);
  sandbox.selectCandidateCard(results.children[0]);
  assert.equal(elements.get("#candidate-apply").disabled, false);

  sandbox.selectCamelotAnchor("9B", false);

  assert.equal(results.children.length, 0, "se borran los gráficos del tono anterior");
  assert.equal(elements.get("#candidate-apply").disabled, true);
  assert.match(elements.get("#selection-summary").textContent, /Inicio 9B/);
  assert.equal(elements.get("#candidate-empty").classList.contains("hidden"), false);
});

test("menos texto: contexto y resumen compactos", async () => {
  const { sandbox, elements } = await boot();
  sandbox.openOrganizeDialog();

  assert.match(
    elements.get("#organize-context").textContent,
    /^Set actual · 3 pistas · \d+ min$/,
    "el contexto no repite duración disponible ni modo auto",
  );
  assert.equal(
    elements.get("#selection-summary").textContent,
    `${elements.get("#set-duration").value} min · Sin tono`,
  );
});

test("etiquetas de curva y confianza derivadas de datos reales", async () => {
  const { sandbox } = await boot();

  assert.equal(sandbox.curveLabel([0.2, 0.4, 0.7]), "Ascenso Progresivo");
  assert.equal(sandbox.curveLabel([0.3, 0.9, 0.4]), "Impacto Clímax");
  assert.equal(sandbox.curveLabel([0.7, 0.72, 0.71]), "Groove Sostenido");
  assert.equal(sandbox.curveLabel([0.2, 0.5, 0.3, 0.6]), "Doble Ola");
  assert.equal(sandbox.curveLabel([0.5]), "Progresión libre");

  assert.equal(
    sandbox.candidateConfidence({
      average_energy: 0.2,
      slots: [{ energy_score: { energy_score: 0.8 } }, { energy_score: { energy_score: 0.6 } }],
    }),
    70,
  );
  assert.equal(
    sandbox.candidateConfidence({ average_energy: 0.55, slots: [] }),
    55,
    "sin energy_score usa la energía media",
  );
  assert.equal(
    sandbox.candidateConfidence({ average_energy: null, slots: [] }),
    null,
  );
});

test("tolera un HTML viejo sin los nodos nuevos (AC-7)", async () => {
  const { sandbox } = await boot({
    missing: [
      "#organize-dialog",
      "#organize-context",
      "#organize-panel",
      "#candidate-results",
      "#candidate-empty",
      "#candidate-empty-title",
      "#candidate-empty-text",
      "#candidate-apply",
      "#selection-summary",
      "#set-anchor",
      "#set-duration",
      "#generate-candidates",
      "#candidate-more",
      "#candidate-status",
      "#camelot-wheel-container",
      "#camelot-active-badge",
      "#camelot-compat-summary",
      "#organize-hint",
    ],
  });

  assert.doesNotThrow(() => sandbox.openOrganizeDialog());
  assert.doesNotThrow(() => sandbox.closeOrganizeDialog());
  assert.doesNotThrow(() => sandbox.renderOrganizeContext());
  assert.doesNotThrow(() => sandbox.renderSelectionSummary());
  assert.doesNotThrow(() => sandbox.updateCandidateEmptyState());
  assert.doesNotThrow(() => sandbox.selectCandidateCard(null));
  assert.doesNotThrow(() => sandbox.clearCandidateSelection());
  assert.doesNotThrow(() => sandbox.updateCandidateApply());
  assert.doesNotThrow(() => sandbox.selectCamelotAnchor("8A", false));
  assert.doesNotThrow(() => sandbox.resetCandidateDisplay());
});
