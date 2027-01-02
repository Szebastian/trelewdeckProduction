# Plan técnico: Etapa 3 «Elige tono inicial y energía»

- **Basado en:** `spec.md`

## Capas afectadas

- **Domain / Application / Infrastructure (Python):** sin cambios.
- **UI web:** `index.html` (layout del panel), `style.css` (estilos nuevos),
  `app.js` (contexto, selección, CTA, etiquetas de tarjeta).
- **Tests:** `tests/unit/test_organize_stage.js` (nuevo),
  `test_candidate_select_render.js` y `test_startup_flow.js` (adaptaciones).

## Diseño y decisiones clave

1. **Layout del panel** (`#organize-panel` + clase `.organize-stage`):
   - `header`: `#organize-title` «Elige tono inicial y energía» +
     `#organize-context` (nombre · duración · n pistas · «Primeras N
     combinaciones Camelot»).
   - `#organize-controls`: fila compacta con `#set-duration` (+ pills
     `.dur-btn`), grupo `.modal-mode-btn` de estrategia, `#generate-candidates`
     y `#candidate-more`.
   - `.organize-body`: a la izquierda el panel de rueda (badge
     `#camelot-active-badge`, `#set-anchor` con placeholder «Elegí un tono»,
     `#camelot-wheel-container` con claves de biblioteca iluminadas y
     `#camelot-compat-summary` breve); a la derecha `#candidate-status`,
     `#candidate-results` y el estado vacío `#candidate-empty` con
     `#candidate-empty-title` / `#candidate-empty-text`.
   - **Tono obligatorio:** sin tono elegido no se auto-busca ni se renderizan
     tarjetas/curvas; el estado vacío pide elegir un tono iluminado. Al
     cambiar de tono se limpian propuestas y selección.
   - `footer`: `#selection-summary`, `#organize-cancel` y
     `#candidate-apply` (CTA).
2. **Se elimina el flujo de dos pasos:** se retiran `#set-wizard` (sus
   bloques se mueven a controles/cuerpo) y `#candidate-summary` +
   `#wizard-edit`. `completeCandidateWizard()` pasa a actualizar el contexto
   y el pie en vez de alternar visibilidad; `resetCandidateDisplay()` ya no
   toca `#set-wizard`.
3. **Tarjeta de propuesta** (sigue siendo `renderCandidateCard`, que escribe
   DOM programático):
   - cabecera: badge `0N` + etiqueta de curva + ruta Camelot + badge de
     confianza;
   - se conservan gráfico con playhead/seek, preescucha («Preescuchar»),
     tiempo y lista de pistas plegable (`Pistas (N)`); se retiran métricas,
     rótulos de ejes, leyenda de curva y el botón por tarjeta para aligerar
     la vista;
   - clic en la tarjeta la marca (`is-selected`, `aria-checked="true"`,
     `role="radio"` dentro de `role="radiogroup"`). El handler delegado de
     `button[data-candidate-id]` se conserva por retrocompatibilidad con HTML
     cacheado.
4. **Etiqueta de curva** `curveLabel(energies)`: función pura y testeable
   que clasifica la progresión real (`Ascenso Progresivo`, `Impacto
   Clímax`, `Groove Sostenido`, `Doble Ola`, `Progresión libre`).
5. **Confianza** `candidateConfidence(candidate)`: media de
   `slots[].energy_score.energy_score` cuando hay datos; si no,
   `average_energy`. Se muestra como entero 0–100 con `%`.
6. **CTA** `#candidate-apply`: deshabilitado sin selección; al pulsar
   `invoke("select_set_candidate", searchId, candidateId)` →
   `renderCandidatePreview(null)` → `closeOrganizeDialog()` →
   `switchTab("mix")` (abre la Sesión de DJ, paso 4) → `notify(...)`.
7. **Selección se limpia** en `resetCandidateDisplay()` y tras cada lote
   nuevo (`renderCandidateBatch`) para no conservar un id de otra búsqueda.
8. **Guard-clauses** en toda lectura de nodos nuevos + bump de `?v=` en
   `style.css`/`app.js` (`20270102-organize-clean`).

## Riesgos y mitigaciones

- **Riesgo:** romper `test_candidate_select_render.js` (depende del flujo
  por `button[data-candidate-id]`) ⇒ **Mitigación:** se conserva ese handler
  en la delegación aunque la tarjeta ya no dibuje el botón; el clic en la
  tarjeta es el camino principal hacia el CTA.
- **Riesgo:** que la rueda no se distinga en modo oscuro ⇒ **Mitigación:**
  claves con pistas con relleno cian, borde brillante y `drop-shadow`; el
  tono activo en azul y compatibles en verde.
- **Riesgo:** `renderSetPlanner()` hace early return sin `#set-anchor` ⇒
  **Mitigación:** el select se mantiene en el HTML (además, accesible).
- **Riesgo:** HTML cacheado sin los nodos nuevos ⇒ guard-clauses + bump.
- **Riesgo:** que la rueda quede corta en pantallas pequeñas ⇒ media query
  (apilar columnas por debajo de 900 px).

## Estrategia de verificación

- Frontend: `tests/unit/test_organize_stage.js` — contexto, marcaje de
  tarjeta, CTA habilitado/deshabilitado, `curveLabel`, confianza, estado
  vacío y guard-clauses con `loadApp({missing})`.
- Gate: `powershell -ExecutionPolicy Bypass -File harness\verify.ps1`.
