# Tasks: Flujo de pasos al iniciar

- **Estado:** `done`
- **Basado en:** `spec.md` y `plan.md`

## Tareas

- [x] **T1:** Agregar `#drop-stage` (Etapa 1) y `#flow-stepper` (indicador de
  4 pasos) al `index.html`, con tokens/estilos actuales de la app.
  - Archivos: `src/dj_automix/infrastructure/ui/web/index.html`
  - Verificación: `node --check` no aplica (HTML); revisión visual + gate.

- [x] **T2:** Estilos del indicador y de la Etapa 1 en `style.css`
  (`.flow-step`, `.is-active`, `.is-done`, plato de drop) + bump de `?v=`.
  - Archivos: `src/dj_automix/infrastructure/ui/web/style.css`
  - Verificación: gate.

- [x] **T3:** Lógica de flujo en `app.js`: `flowStep`, `setFlowStep()`,
  enganches en `start()`, `importAudio()`, `importDroppedFiles()`,
  `openOrganizeDialog()`, `closeOrganizeDialog()`, `switchTab()` y clics del
  indicador / «Elegir archivos» / «Continuar».
  - Archivos: `src/dj_automix/infrastructure/ui/web/app.js`
  - Verificación: `node --check app.js`.

- [x] **T4:** Tests de comportamiento del flujo y verificación final
  - Archivos: `tests/unit/test_startup_flow.js`,
    `tests/unit/helpers/dom_stub.js` (stub compartido),
    `tests/unit/test_candidate_select_render.js` (refactorizado al helper)
  - Verificación: `powershell -ExecutionPolicy Bypass -File harness\verify.ps1`
    → **verde** (node --check, 14 tests JS, ruff, mypy, pytest).

## Notas de implementación

- Estado de flujo: `flowStep` + `updateFlowStep(n)` en `app.js`; sin cambios
  de backend ni de API (retrocompatible).
- `switchTab()` es el único dueño de la visibilidad de `#prepare-view` vía
  `syncPrepareView()`: la Etapa 1 (paso 1) la mantiene oculta.
- `render()` llama a `syncStageContinue()` para que «Continuar» (AC-6) se
  refresque con cada estado nuevo.
- Guard-clauses en `updateFlowStep()`, `syncStageContinue()`,
  `syncPrepareView()`, `bindFlowStepper()`, `bindStageActions()` y
  `bindStageDrop()` para HTML cacheado viejo (testado).
