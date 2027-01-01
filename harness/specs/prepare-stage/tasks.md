# Tasks: Pantalla 2 «Prepara tu set»

- **Estado:** `done`
- **Basado en:** `spec.md` y `plan.md`

## Tareas

- [x] **T1:** Puerto y caso de uso del nombre del set.
  - Archivos: `src/dj_automix/domain/ports.py` (`MetaRepository`),
    `src/dj_automix/application/rename_set.py` (`RenameSet`,
    `SET_NAME_KEY`, `DEFAULT_SET_NAME`, `MAX_SET_NAME_LENGTH`).
  - Verificación: `ruff`, `mypy`.
  - Notas: `RenameSet` normaliza (colapsa espacios) y valida 1–64
    caracteres; `current()` cae a `DEFAULT_SET_NAME` si falta o es inválido.

- [x] **T2:** Persistencia del nombre en SQLite.
  - Archivos: `src/dj_automix/infrastructure/persistence/sqlite_meta.py`
    (tabla `meta` con el patrón de `sqlite_plan.py`).
  - Verificación: `ruff`, `mypy`.
  - Notas: `_connect()` crea el directorio antes de conectar (mismo
    criterio que `paths.midi_*_dir()`) para tolerar overrides con
    `tmp_path` en tests. `executescript(_SCHEMA)` en cada operación ⇒ cero
    migraciones.

- [x] **T3:** Exponer `rename_set` y `set_name` en la UI.
  - Archivos: `src/dj_automix/infrastructure/ui/web_app.py`
    (`WebState.set_name`, `get_state()`, `rename_set()`, composición en
    `__init__`, tolerante a fixtures `__new__`).
  - Verificación: `ruff`, `mypy`, `pytest`.
  - Notas: `get_state()` lee `getattr(self, "_set_name", DEFAULT_SET_NAME)`
    para no romper las fixtures que construyen la API con `__new__`.

- [x] **T4:** Tests de backend.
  - Archivos: `tests/unit/test_rename_set.py`,
    `tests/unit/test_web_app.py` (nombre inválido + persistencia).
  - Verificación: `pytest`.
  - Notas: `test_web_rename_set_persists_and_reaches_the_state` cubre
    normalización, persistencia entre instancias y rechazo de `"   "`.

- [x] **T5:** HTML de la pantalla 2 + retorno al resumen desde el dashboard.
  - Archivos: `src/dj_automix/infrastructure/ui/web/index.html`
    (`#prepare-stage`, `#stage2-*`, `#prepare-summary-btn`, `#rail-set-name`).
  - Verificación: revisión visual + gate.

- [x] **T6:** Estilos de la pantalla 2 + bump de `?v=`.
  - Archivos: `src/dj_automix/infrastructure/ui/web/style.css`.
  - Verificación: gate.
  - Notas: sin CSS nuevo propio; se reutilizan `machined-platter`,
    `studio-glow` y los tokens existentes. `?v=20270101-prepare-stage`.

- [x] **T7:** Lógica en `app.js`: visibilidad (`prepareStageOpen`),
  métricas, nombre en línea, CTA y guard-clauses.
  - Archivos: `src/dj_automix/infrastructure/ui/web/app.js`.
  - Verificación: `node --check app.js`.
  - Notas: `organizeDialogOpen` recuerda el sitio de origen (resumen vs.
    biblioteca); `goToFlowStep(2)` cierra el diálogo y aterriza en el
    resumen; `commitStageName()` normaliza igual que el backend y revierte
    los nombres vacíos.

- [x] **T8:** Tests de comportamiento del frontend y gate final.
  - Archivos: `tests/unit/test_prepare_stage.js`,
    `tests/unit/test_startup_flow.js` (aserciones adaptadas a la pantalla
    propia), `tests/unit/helpers/dom_stub.js` (`setName` en `makeState`).
  - Verificación: `powershell -ExecutionPolicy Bypass -File harness\verify.ps1`
  - Notas: gate verde (24 tests JS, ruff, mypy 62 archivos, pytest completo).
