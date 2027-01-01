# Plan técnico: Flujo de pasos al iniciar

- **Basado en:** `spec.md`

## Capas afectadas (Arquitectura Hexagonal)
- **Domain:** `sin cambios`
- **Application:** `sin cambios`
- **Infrastructure:** `sin cambios`
- **Interfaces / UI:** `src/dj_automix/infrastructure/ui/web/index.html`,
  `.../web/app.js`, `.../web/style.css`

## Diseño y decisiones clave
1. **Estado de flujo en el frontend:** `flowStep` (1..4) + `setFlowStep(n)`
   en `app.js`. No hay estado de flujo en el backend: es puramente de
   presentación y se deriva de eventos existentes (importar, abrir/cerrar
   Organizar Set, cambiar de pestaña). Sin cambios de API ⇒ retrocompatible.
2. **Etapa 1:** sección `#drop-stage` a pantalla completa (fuera de
   `#prepare-view`), con el mismo patrón de drop ya usado por
   `bindDropFeedback()`/`importDroppedFiles()`. Se reutiliza `importAudio()`
   para «Elegir archivos». Se oculta con la clase `hidden` (mismo mecanismo
   que las vistas existentes).
3. **Indicador:** `#flow-stepper` con 4 botones `data-flow-step`, debajo del
   header. Clases `is-active` / `is-done` con estilos nuevos en `style.css`
   (mismo patrón que `.top-tab.is-active`).
4. **Enganches:** `start()` muestra la Etapa 1; `importAudio()` /
   `importDroppedFiles()` → paso 2; `openOrganizeDialog()` → paso 3;
   `closeOrganizeDialog()` → paso 2; `switchTab("mix")` → paso 4;
   `switchTab("prepare")` → paso 2 (salvo que el paso actual sea 1).
5. **Retrocompatibilidad:** si `#drop-stage` o `#flow-stepper` no existen
   (HTML cacheado viejo), `setFlowStep()` hace guard-clause con `return`.

## Riesgos y mitigaciones
- **Riesgo:** romper el arranque actual (`start()` + `pywebviewready`) →
  **Mitigación:** la Etapa 1 se muestra detrás del mismo `switchTab("prepare")`
  de siempre; tests existentes de `render()`/`switchTab()` siguen en verde.
- **Riesgo:** que los tests JS existentes fallen por elementos nuevos →
  **Mitigación:** el stub de DOM crea elementos bajo demanda; `setFlowStep()`
  tolera elementos ausentes.
- **Riesgo:** HTML cacheado sin los elementos nuevos → **Mitigación:**
  guard-clauses; bump del query string `?v=` de `app.js`/`style.css`.

## Estrategia de verificación
- Tests unitarios: `tests/unit/test_startup_flow.js` (node:test, con el stub
  de DOM ya existente): arranque en paso 1, avance por importación, apertura
  de Organizar Set, salto a Cabina.
- Comando: `powershell -ExecutionPolicy Bypass -File harness\verify.ps1`
