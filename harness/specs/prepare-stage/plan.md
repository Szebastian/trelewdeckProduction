# Plan técnico: Pantalla 2 «Prepara tu set»

- **Basado en:** `spec.md`

## Capas afectadas (Arquitectura Hexagonal)

- **Domain:** `domain/ports.py` → nuevo Protocol `MetaRepository` (clave-valor).
  Sin cambios en `models.py` ni `SetPlan`.
- **Application:** nuevo `application/rename_set.py` (validación + escritura).
- **Infrastructure:**
  - nuevo `infrastructure/persistence/sqlite_meta.py` (tabla `meta`).
  - `infrastructure/ui/web_app.py` (`WebState.set_name`, `get_state()`,
    `rename_set()`, composición en `__init__`).
  - UI web: `index.html`, `style.css`, `app.js`.
- **Interfaces:** sin cambios (`cli.py` no expone rename).

## Diseño y decisiones clave

1. **El nombre NO vive en `SetPlan`.** `SetPlan` es `frozen dataclass`
   serializado por `codec.plan_to_json` (`persistence/codec.py:46`); meterle
   un campo rompería constructores, codecs y decenas de tests. Se persiste
   aparte en una tabla nueva `meta(key, value, updated_at)` con el mismo
   patrón de `sqlite_plan.py` (fila/clave única, `executescript(_SCHEMA)` en
   cada operación ⇒ **cero migraciones**).
2. **Caso de uso** `RenameSet(meta: MetaRepository)` con validación de
   dominio (nombre no vacío tras `strip()`, longitud máxima
   `MAX_SET_NAME_LENGTH = 64`) que lanza `DomainError`. Constantes `Final`
   con nombre (sin números mágicos).
3. **Exposición a la UI:** método público `rename_set(name) -> WebState` en
   `WebViewApi`, con `with self._lock:` y `return self.get_state()`, igual
   que `approve_slot` (`web_app.py:708`). `js_api=api` ya lo registra
   `run_ui()`; el frontend lo llama con `invoke("rename_set", nombre)`.
4. **Estado en el frontend:** `WebState.set_name: str` + constante
   `DEFAULT_SET_NAME` para fallback. `get_state()` lo lee con
   `getattr(self, "_set_name", DEFAULT_SET_NAME)` para seguir siendo
   tolerante a las fixtures que construyen la API con `__new__`
   (`web_app.py:425-429`).
5. **Etapa 2 como pantalla propia:** nueva sección `#prepare-stage` entre
   `#drop-stage` y `#prepare-view`. Sub-estado `prepareStageOpen` (resumen
   vs. biblioteca) que solo cambia con controles explícitos:
   - importar desde la Etapa 1 o clic en el paso 2 del indicador → resumen;
   - «Ver biblioteca y curva» → dashboard; «Ver resumen del set» → resumen;
   - abrir/cerrar el diálogo Organizar Set conserva el sitio de origen (AC-6).
   `syncPrepareStage()` y `syncPrepareView()` comparten el predicado
   `flowStep === 2 || flowStep === 3` (el paso 3 es el diálogo modal sobre
   la misma sección).
6. **Métricas** en `renderPrepareSummary()`: `Tracks` = `slots.length`;
   `Minutos totales` = suma bruta `duration_beats * 60 / bpm`;
   `Aprox. con mezclas` = `summary.estimated_duration_seconds` (la que ya
   descuenta cruces), en `~N min` y color azul.
7. **Nombre en línea:** `#stage2-name-input` con commit en Enter y en
   `blur`; si está vacío se revierte al valor actual; si el backend no
   expone `rename_set`, `invoke()` ya captura la excepción y avisa con
   `notify()` (AC-7).
8. **Retrocompatibilidad:** guard-clauses en todas las funciones nuevas y
   bump de `?v=` en `style.css`/`app.js`.

## Riesgos y mitigaciones

- **Riesgo:** romper `get_state()` en fixtures `__new__` ⇒ **Mitigación:**
  `getattr` con fallback + suite existente.
- **Riesgo:** `mypy` exige la clave nueva en `WebState` ⇒ **Mitigación:**
  añadirla al `TypedDict` y a la construcción del dict.
- **Riesgo:** que el diálogo quede abierto sobre la pantalla equivocada ⇒
  **Mitigación:** `prepareStageOpen` no se toca al abrir/cerrar el diálogo.
- **Riesgo:** HTML cacheado sin `#prepare-stage` ⇒ guard-clauses + bump de
  `?v=`.

## Estrategia de verificación

- Backend: `tests/unit/test_rename_set.py` (caso de uso con repo falso) y
  caso nuevo en `tests/unit/test_web_app.py` (nombre inválido, nombre
  persistido y devuelto en `get_state`).
- Frontend: `tests/unit/test_prepare_stage.js` (arranque en paso 2 con
  métricas, CTA → paso 3, biblioteca ↔ resumen, commit del nombre).
- Comando: `powershell -ExecutionPolicy Bypass -File harness\verify.ps1`
