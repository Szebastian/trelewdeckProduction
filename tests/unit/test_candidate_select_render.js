"use strict";

// Reproducción del flujo "Usar esta propuesta" con un DOM simulado:
// verifica que al elegir una propuesta la curva de energía y las tarjetas
// de pistas del set actual se redibujen con el plan nuevo.

const assert = require("node:assert/strict");
const test = require("node:test");

const { loadApp, makeElement, makeState } = require("./helpers/dom_stub");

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
