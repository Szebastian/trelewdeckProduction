# Tasks: Etapa 3 «Elige tono inicial y energía»

- **Estado:** `done`
- **Basado en:** `spec.md` y `plan.md`

## Tareas

- [x] **T1:** Layout del panel en HTML.
  - Archivos: `src/dj_automix/infrastructure/ui/web/index.html`.
  - Contenido: cabecera + `#organize-context`, `#organize-controls`
    (duración/estrategia/buscar/más), `.organize-body` (rueda + resultados),
    `footer` con `#selection-summary` y `#candidate-apply`; se retiran
    `#set-wizard`, `#candidate-summary`, `#wizard-edit`, `#camelot-library-keys`
    y textos largos.
  - Verificación: revisión visual + `node --check`.

- [x] **T2:** Estilos del panel + bump de `?v=`.
  - Archivos: `src/dj_automix/infrastructure/ui/web/style.css`,
    `index.html` (`?v=20270102-organize-clean`).
  - Contenido: rueda iluminada (`has-tracks`/`is-compat`/`is-anchor` con
    brillo y halo).
  - Verificación: gate.

- [x] **T3:** Lógica en `app.js`.
  - Archivos: `src/dj_automix/infrastructure/ui/web/app.js`.
  - Contenido: tono obligatorio (placeholder + sin búsqueda automática),
    `renderOrganizeContext()`, `curveLabel()`, `candidateConfidence()`,
    tarjeta limpia (ruta + % + etiqueta, sin botón por tarjeta), marcaje de
    tarjeta (`#candidate-results` click), CTA `#candidate-apply`, limpieza de
    selección en `resetCandidateDisplay()` / `renderCandidateBatch()`,
    guard-clauses y `?v=`.
  - Verificación: `node --check app.js`.

- [x] **T4:** Tests del frontend.
  - Archivos: `tests/unit/test_organize_stage.js`,
    ajustes en `test_candidate_select_render.js` y `test_startup_flow.js`.
  - Verificación: `node --test tests/unit/*.js`.

- [x] **T5:** Gate final + spec/plan/tasks en `ready`/`done`.
  - Verificación: `powershell -ExecutionPolicy Bypass -File harness\verify.ps1`.
