"use strict";

// Etapa 2 del flujo: pantalla propia «Prepara tu set.» con métricas, nombre
// editable (rename_set), CTA hacia Organizar Set y retorno al dashboard.
// Ver harness/specs/prepare-stage/spec.md (AC-1..AC-7).

const assert = require("node:assert/strict");
const test = require("node:test");

const { loadApp, makeState } = require("./helpers/dom_stub");

// Drena la cola de microtareas de los handlers asíncronos (blur → rename_set).
function flush() {
  return new Promise((resolve) => setImmediate(resolve));
}

function activeStep(flowSteps) {
  const index = flowSteps.findIndex((button) => button.classList.contains("is-active"));
  return index === -1 ? null : index + 1;
}

async function boot(titles, { missing = [], setName, withRename = true, summary = null } = {}) {
  const loaded = loadApp({ missing });
  const state = makeState(titles, { setName });
  state.summary = summary;
  const renameCalls = [];
  const api = {
    get_state: async () => state,
    import_audio: async () => state,
    organize_paths: async () => state,
    get_playback_state: async () => state.playback,
  };
  if (withRename) {
    api.rename_set = async (name) => {
      renameCalls.push(name);
      state.set_name = name;
      return state;
    };
  }
  loaded.windowStub.pywebview = { api };
  await loaded.sandbox.start();
  return { ...loaded, state, renameCalls };
}

function summaryWith(seconds) {
  return {
    track_count: 2,
    estimated_duration_seconds: seconds,
    average_energy: 0.5,
    bpm_min: 120,
    bpm_max: 121,
    overlap_bars: [],
  };
}

test("la Etapa 2 muestra su propia pantalla con métricas y nombre (AC-1, AC-2)", async () => {
  const { sandbox, elements, flowSteps } = await boot(["alfa", "bravo"], {
    summary: summaryWith(100),
  });

  await sandbox.importAudio();

  assert.equal(activeStep(flowSteps), 2, "importar lleva al paso 2");
  assert.equal(
    elements.get("#prepare-stage").classList.contains("hidden"),
    false,
    "la pantalla de resumen debe estar visible",
  );
  assert.equal(
    elements.get("#prepare-view").classList.contains("hidden"),
    true,
    "el dashboard queda oculto detrás del resumen",
  );
  assert.equal(elements.get("#stage2-tracks").textContent, "2", "métrica de pistas");
  // 128 beats a 120 BPM = 64 s; 128 beats a 121 BPM ≈ 63.47 s → 02:07.
  assert.equal(elements.get("#stage2-total").textContent, "02:07", "minutos totales");
  assert.equal(elements.get("#stage2-estimated").textContent, "~2 min", "aprox. con mezclas");
  assert.equal(elements.get("#stage2-name-input").value, "Set actual", "nombre del set");
  assert.equal(elements.get("#hero-set-name").textContent, "Set actual", "nombre en el hero");
  assert.equal(elements.get("#rail-set-name").textContent, "Set actual", "nombre en el rail");
  assert.equal(
    elements.get("#stage2-continue").disabled,
    false,
    "con pistas el CTA queda habilitado",
  );
});

test("sin pistas el CTA de Camelot queda deshabilitado (AC-4)", async () => {
  const { elements } = await boot([]);

  assert.equal(
    elements.get("#stage2-continue").disabled,
    true,
    "no se puede continuar sin pistas",
  );
  assert.equal(elements.get("#stage2-tracks").textContent, "0");
  assert.equal(elements.get("#stage2-total").textContent, "00:00");
  assert.equal(elements.get("#stage2-estimated").textContent, "~0 min");
});

test("el CTA abre Organizar Set en el paso 3 (AC-4)", async () => {
  const { sandbox, elements, flowSteps } = await boot(["alfa", "bravo"]);
  await sandbox.importAudio();

  const handlers = elements.get("#stage2-continue").listeners.click || [];
  assert.ok(handlers.length > 0, "el CTA debe estar conectado");
  handlers[0]();

  assert.equal(activeStep(flowSteps), 3, "el CTA avanza al paso 3");
  assert.equal(
    elements.get("#organize-dialog").classList.contains("hidden"),
    false,
    "el diálogo de Organizar Set debe abrirse",
  );
});

test("alternar entre resumen y dashboard sin cambiar de paso (AC-5)", async () => {
  const { sandbox, elements, flowSteps } = await boot(["alfa", "bravo"]);
  await sandbox.importAudio();

  elements.get("#stage2-dashboard").listeners.click[0]();
  assert.equal(activeStep(flowSteps), 2, "ver la biblioteca no cambia de paso");
  assert.equal(elements.get("#prepare-stage").classList.contains("hidden"), true);
  assert.equal(
    elements.get("#prepare-view").classList.contains("hidden"),
    false,
    "el dashboard queda visible",
  );

  elements.get("#prepare-summary-btn").listeners.click[0]();
  assert.equal(
    elements.get("#prepare-stage").classList.contains("hidden"),
    false,
    "volver al resumen restaura la pantalla",
  );
  assert.equal(elements.get("#prepare-view").classList.contains("hidden"), true);
});

test("cerrar Organizar Set regresa al sitio de origen (AC-6)", async () => {
  const { sandbox, elements } = await boot(["alfa", "bravo"]);
  await sandbox.importAudio();

  // Origen = resumen.
  sandbox.openOrganizeDialog();
  sandbox.closeOrganizeDialog();
  assert.equal(elements.get("#prepare-stage").classList.contains("hidden"), false);
  assert.equal(elements.get("#prepare-view").classList.contains("hidden"), true);

  // Origen = dashboard.
  elements.get("#stage2-dashboard").listeners.click[0]();
  sandbox.openOrganizeDialog();
  assert.equal(
    elements.get("#prepare-stage").classList.contains("hidden"),
    true,
    "con el diálogo abierto solo se ve el dashboard",
  );
  sandbox.closeOrganizeDialog();
  assert.equal(elements.get("#prepare-stage").classList.contains("hidden"), true);
  assert.equal(
    elements.get("#prepare-view").classList.contains("hidden"),
    false,
    "cierra sobre el dashboard desde el que se abrió",
  );
});

test("renombrar desde el campo actualiza el estado y las tres vistas (AC-3)", async () => {
  const { sandbox, elements, renameCalls } = await boot(["alfa", "bravo"], {
    setName: "Set actual",
  });
  await sandbox.importAudio();

  const input = elements.get("#stage2-name-input");
  input.value = "  Sesión   Club Nocturno  ";
  input.listeners.blur[0]();
  await flush();

  assert.deepEqual(renameCalls, ["Sesión Club Nocturno"], "invoca rename_set normalizado");
  assert.equal(elements.get("#hero-set-name").textContent, "Sesión Club Nocturno");
  assert.equal(elements.get("#summary-set-name").textContent, "Sesión Club Nocturno");
  assert.equal(elements.get("#rail-set-name").textContent, "Sesión Club Nocturno");
  assert.equal(input.value, "Sesión Club Nocturno", "el campo refleja el valor guardado");
});

test("un nombre vacío se revierte y no llama al backend (AC-3)", async () => {
  const { sandbox, elements, renameCalls } = await boot(["alfa", "bravo"], {
    setName: "Set actual",
  });
  await sandbox.importAudio();

  const input = elements.get("#stage2-name-input");
  input.value = "   ";
  input.listeners.blur[0]();
  await flush();

  assert.deepEqual(renameCalls, [], "no se envía un nombre vacío");
  assert.equal(input.value, "Set actual", "el campo vuelve al nombre vigente");
});

test("Enter también confirma el nombre (AC-3)", async () => {
  const { sandbox, elements, renameCalls } = await boot(["alfa", "bravo"]);
  await sandbox.importAudio();

  const input = elements.get("#stage2-name-input");
  input.value = "After Hours";
  let prevented = false;
  input.listeners.keydown[0]({ key: "Enter", preventDefault: () => { prevented = true; } });
  await flush();

  assert.equal(prevented, true, "Enter no debe recargar el formulario");
  assert.deepEqual(renameCalls, ["After Hours"]);
});

test("sin rename_set en el backend la UI no se rompe (AC-7)", async () => {
  const { sandbox, elements } = await boot(["alfa", "bravo"], { withRename: false });
  await sandbox.importAudio();

  const input = elements.get("#stage2-name-input");
  input.value = "Nombre nuevo";

  assert.doesNotThrow(() => input.listeners.blur[0](), "no debe crashear sin el método");
  await flush();
});

test("tolera un HTML viejo sin los elementos de la Etapa 2 (AC-7)", async () => {
  const { sandbox } = await boot(["alfa", "bravo"], {
    missing: [
      "#prepare-stage",
      "#stage2-tracks",
      "#stage2-total",
      "#stage2-estimated",
      "#stage2-continue",
      "#stage2-name-input",
      "#stage2-dashboard",
      "#prepare-summary-btn",
      "#hero-set-name",
      "#summary-set-name",
      "#rail-set-name",
    ],
  });

  assert.doesNotThrow(() => sandbox.importAudio(), "importar no debe reventar");
  assert.doesNotThrow(() => sandbox.commitStageName(), "renominar no debe reventar");
  assert.doesNotThrow(() => sandbox.setPrepareStage(false));
  assert.doesNotThrow(() => sandbox.openOrganizeDialog());
  assert.doesNotThrow(() => sandbox.closeOrganizeDialog());
});
