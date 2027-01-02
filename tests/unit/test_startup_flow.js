"use strict";

// Flujo guiado de 4 pasos al iniciar: ① Soltar pista → ② Preparar set →
// ③ Elegir tono inicial → ④ Sesión de DJ set. Verifica el indicador y la
// Etapa 1 con un DOM simulado (sin navegador).

const assert = require("node:assert/strict");
const test = require("node:test");

const { loadApp, makeState } = require("./helpers/dom_stub");

function activeStep(flowSteps) {
  const index = flowSteps.findIndex((button) => button.classList.contains("is-active"));
  return index === -1 ? null : index + 1;
}

function doneSteps(flowSteps) {
  return flowSteps
    .map((button, index) => (button.classList.contains("is-done") ? index + 1 : null))
    .filter((step) => step !== null);
}

// Drena la cola de microtareas de los handlers asíncronos (click → importar).
function flush() {
  return new Promise((resolve) => setImmediate(resolve));
}

async function bootWithTracks(titles) {
  const loaded = loadApp();
  const state = makeState(titles);
  loaded.windowStub.pywebview = {
    api: {
      get_state: async () => state,
      import_audio: async () => state,
      organize_paths: async () => state,
      get_playback_state: async () => state.playback,
    },
  };
  await loaded.sandbox.start();
  return loaded;
}

test("al iniciar muestra la Etapa 1 con el paso 1 activo y «Continuar»", async () => {
  const { sandbox, elements, windowStub, flowSteps } = loadApp();
  const state = makeState(["alfa", "bravo", "charly"]);

  // Estado previo: así venía el botón en un HTML cacheado viejo.
  elements.get("#stage-continue").classList.add("hidden");
  windowStub.pywebview = {
    api: {
      get_state: async () => state,
      get_playback_state: async () => state.playback,
    },
  };

  await sandbox.start();

  assert.equal(activeStep(flowSteps), 1, "el paso 1 debe quedar activo");
  assert.deepEqual(doneSteps(flowSteps), [], "al iniciar no hay pasos completados");
  assert.equal(
    elements.get("#drop-stage").classList.contains("hidden"),
    false,
    "la Etapa 1 debe estar visible a pantalla completa",
  );
  assert.equal(
    elements.get("#prepare-view").classList.contains("hidden"),
    true,
    "la vista Preparar queda detrás de la Etapa 1",
  );
  assert.equal(
    elements.get("#stage-continue").classList.contains("hidden"),
    false,
    "con pistas importadas debe mostrarse «Continuar» (AC-6)",
  );
  assert.match(
    elements.get("#stage-continue-label").textContent,
    /Continuar con 3 pistas/,
    "el botón indica cuántas pistas hay",
  );
  assert.match(
    elements.get("#stage-status").textContent,
    /3 pistas listas/,
    "el estado del plato refleja las pistas cargadas",
  );
});

test("«Elegir archivos» importa y avanza a la Etapa 2 marcando el paso 1", async () => {
  const { sandbox, elements, flowSteps } = await bootWithTracks(["alfa", "bravo"]);
  assert.equal(activeStep(flowSteps), 1, "arranca en el paso 1");

  const choose = elements.get("#stage-choose-btn");
  const handlers = choose.listeners.click || [];
  assert.ok(handlers.length > 0, "el botón «Elegir archivos» debe estar conectado");
  handlers[0]();
  await flush();

  assert.equal(activeStep(flowSteps), 2, "importar avanza a la Etapa 2 (AC-3)");
  assert.deepEqual(doneSteps(flowSteps), [1], "el paso 1 queda completado");
  assert.equal(
    elements.get("#drop-stage").classList.contains("hidden"),
    true,
    "la Etapa 1 se oculta al avanzar",
  );
  assert.equal(
    elements.get("#prepare-stage").classList.contains("hidden"),
    false,
    "la Etapa 2 muestra su propia pantalla (AC-1)",
  );
  assert.equal(
    elements.get("#prepare-view").classList.contains("hidden"),
    true,
    "el dashboard queda detrás de la pantalla de resumen",
  );
});

test("abrir Organizar Set marca el paso 3 y cerrarlo vuelve al paso 2", async () => {
  const { sandbox, elements, flowSteps } = await bootWithTracks(["alfa", "bravo"]);

  await sandbox.importAudio();
  assert.equal(activeStep(flowSteps), 2, "tras importar estamos en la Etapa 2");

  sandbox.openOrganizeDialog();
  assert.equal(activeStep(flowSteps), 3, "Organizar Set marca el paso 3 (AC-4)");
  assert.deepEqual(doneSteps(flowSteps), [1, 2], "los pasos anteriores quedan completados");
  assert.equal(
    elements.get("#organize-dialog").classList.contains("hidden"),
    false,
    "el diálogo debe estar abierto",
  );

  sandbox.closeOrganizeDialog();
  assert.equal(activeStep(flowSteps), 2, "cerrar el diálogo regresa al paso 2 (AC-4)");
  assert.deepEqual(doneSteps(flowSteps), [1], "el paso 3 no queda completado");
});

test("la pestaña Mezcla marca el paso 4 y volver a Preparar regresa al 2", async () => {
  const { sandbox, flowSteps } = await bootWithTracks(["alfa", "bravo"]);
  await sandbox.importAudio();

  sandbox.switchTab("mix");
  assert.equal(activeStep(flowSteps), 4, "Enviar Set a Cabina marca el paso 4 (AC-5)");
  assert.deepEqual(doneSteps(flowSteps), [1, 2, 3], "los pasos previos quedan completados");

  sandbox.switchTab("prepare");
  assert.equal(activeStep(flowSteps), 2, "volver a Preparar regresa al paso 2 (AC-5)");
});

test("clic en el indicador navega a la etapa elegida", async () => {
  const { sandbox, elements, flowSteps } = await bootWithTracks(["alfa", "bravo"]);
  await sandbox.importAudio();

  // Paso 1: vuelve a la pantalla de drop.
  flowSteps[0].listeners.click[0]();
  assert.equal(activeStep(flowSteps), 1, "el clic en 1 vuelve a la Etapa 1 (AC-7)");
  assert.equal(
    elements.get("#drop-stage").classList.contains("hidden"),
    false,
    "la Etapa 1 vuelve a mostrarse",
  );

  // Paso 3: abre Organizar Set.
  flowSteps[2].listeners.click[0]();
  assert.equal(activeStep(flowSteps), 3, "el clic en 3 abre Organizar Set (AC-7)");
  assert.equal(
    elements.get("#organize-dialog").classList.contains("hidden"),
    false,
    "el diálogo de Organizar Set debe abrirse",
  );

  // Paso 4: salta a Cabina.
  flowSteps[3].listeners.click[0]();
  assert.equal(activeStep(flowSteps), 4, "el clic en 4 va a Cabina (AC-7)");
  assert.equal(
    elements.get("#mix-view").classList.contains("hidden"),
    false,
    "la vista de mezcla debe estar visible",
  );

  // Paso 2: regresa a Preparar.
  flowSteps[1].listeners.click[0]();
  assert.equal(activeStep(flowSteps), 2, "el clic en 2 vuelve a Preparar (AC-7)");
  assert.equal(
    elements.get("#prepare-stage").classList.contains("hidden"),
    false,
    "la Etapa 2 debe mostrarse de nuevo",
  );
  assert.equal(
    elements.get("#prepare-view").classList.contains("hidden"),
    true,
    "el dashboard sigue detrás del resumen",
  );
});

test("el skeleton de arranque se oculta al terminar la carga", async () => {
  const { sandbox, elements, windowStub } = loadApp();
  const state = makeState(["alfa", "bravo"]);
  const skeleton = sandbox.document.querySelector("#startup-skeleton");
  const body = elements.get("body");

  // Estado inicial del HTML: cuerpo en carga y skeleton visible.
  body.classList.add("app-loading");
  assert.equal(body.classList.contains("app-loading"), true);
  assert.equal(skeleton.classList.contains("hidden"), false);

  windowStub.pywebview = {
    api: {
      get_state: async () => state,
      get_playback_state: async () => state.playback,
    },
  };
  await sandbox.start();

  assert.equal(
    skeleton.classList.contains("hidden"),
    true,
    "el skeleton se oculta al primer render (AC-2)",
  );
  assert.equal(
    body.classList.contains("app-loading"),
    false,
    "el body deja de estar en carga (AC-2)",
  );
});

test("el skeleton también se oculta si get_state falla", async () => {
  const { sandbox, elements, windowStub } = loadApp();
  const skeleton = sandbox.document.querySelector("#startup-skeleton");
  const body = elements.get("body");
  body.classList.add("app-loading");

  windowStub.pywebview = {
    api: {
      get_state: async () => {
        throw new Error("backend caído");
      },
      get_playback_state: async () => ({}),
    },
  };
  await sandbox.start();

  assert.equal(skeleton.classList.contains("hidden"), true);
  assert.equal(body.classList.contains("app-loading"), false);
});

test("el arranque tolera un HTML viejo sin skeleton", async () => {
  const loaded = loadApp({ missing: ["#startup-skeleton"] });
  const state = makeState(["alfa"]);
  loaded.windowStub.pywebview = {
    api: {
      get_state: async () => state,
      get_playback_state: async () => state.playback,
    },
  };

  await assert.doesNotReject(() => loaded.sandbox.start());
  assert.equal(
    loaded.elements.get("body").classList.contains("app-loading"),
    false,
    "sin skeleton igual se libera el body (AC-3)",
  );
});

test("el flujo tolera un HTML viejo sin los elementos nuevos", () => {
  const { sandbox, flowSteps } = loadApp({
    missing: ["#drop-stage", "#flow-stepper", "#stage-continue", "#stage-choose-btn"],
  });

  assert.doesNotThrow(() => sandbox.updateFlowStep(3), "sin indicador no debe reventar");
  assert.doesNotThrow(() => sandbox.updateFlowStep(1));
  assert.doesNotThrow(() => sandbox.goToFlowStep(4));
  assert.equal(activeStep(flowSteps), null, "sin indicador no hay nada que marcar");
  assert.deepEqual(doneSteps(flowSteps), [], "sin indicador no hay pasos que completar");
});
