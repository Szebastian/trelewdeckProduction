# Spec: Etapa 3 «Elige tono inicial y energía» (panel único)

- **Estado:** `ready`
- **Fecha:** 2027-01-02
- **Alcance:** ui (frontend puro, sin cambios de API)
- **Predecesor:** `harness/specs/startup-flow/`, `harness/specs/prepare-stage/`

## Objetivo

El paso ③ del flujo guiado deja de ser un «wizard → resultados» y pasa a ser
**un solo panel con el layout del mockup**: cabecera con el contexto de la
sesión, fila compacta de controles (duración + estrategia + buscar),
**rueda de Camelot a la izquierda** iluminada con los tonos presentes en la
biblioteca, y **las propuestas reales del backend como tarjetas a la derecha**
solo cuando el DJ elige un tono. Pie con resumen y CTA **«Organizar DJ Set»**.
La vista es visualmente limpia: menos texto y tarjetas sin bloques
redundantes. Se conservan capacidades: selección de tono, búsqueda exacta de
combinaciones, preescucha secuencial con playhead/seek, «Mostrar 2 más» y
aplicación de la propuesta.

## Requisitos y criterios de aceptación

- [x] **AC-1:** Al abrir el paso 3 el panel muestra: título «Elige tono
      inicial y energía», línea de contexto compacta (`#organize-context`:
      nombre del set · n pistas · duración), fila de controles siempre
      visible, rueda a la izquierda y zona de resultados a la derecha. No hay
      pasos ocultos de wizard.
- [x] **AC-2:** Cada tarjeta es una propuesta real y limpia: badge de orden,
      etiqueta de curva derivada de la energía real, **ruta Camelot**
      (`key_progression` sin repeticiones consecutivas), **% de confianza**
      (media de `energy_score` de las pistas si existe; si no, la energía
      media), gráfico con playhead/seek, tiempo y botón de preescucha
      «Preescuchar», y lista de pistas plegable. Sin métricas ni rótulos
      duplicados.
- [x] **AC-3:** Hacer clic en una tarjeta la marca como seleccionada
      (`aria-checked` + anillo visual); el pie
      (`#selection-summary`) muestra `X min · Inicio 8A (Am) · <etiqueta>
      (<ruta>)`.
- [x] **AC-4:** El CTA **«Organizar DJ Set»** aplica la propuesta marcada
      (`select_set_candidate`), cierra el diálogo y avanza al paso 4
      (**Sesión de DJ**, vista de cabina). Sin selección queda deshabilitado.
- [x] **AC-5:** La rueda **ilumina únicamente las claves con pistas** en la
      biblioteca (`has-tracks` + brillo); las demás quedan apagadas. Elegir
      tono refresca hub/badge/leyenda, limpia propuestas y CTA de búsquedas
      anteriores.
- [x] **AC-6:** **El tono es obligatorio para ver gráficos:** al abrir el
      paso 3 no hay tono preseleccionado (placeholder), no se muestran
      tarjetas ni curvas y no se dispara búsqueda; el estado vacío invita a
      tocar un tono iluminado. Con tono elegido, «Buscar» y «Mostrar 2 más»
      funcionan dentro de la fila compacta; sin resultados se muestra un
      estado vacío breve.
- [x] **AC-7:** Retrocompatibilidad: un HTML cacheado sin los nodos nuevos
      no rompe la app (guard-clauses) y el flujo existente de selección por
      `button[data-candidate-id]` sigue operativo.
- [x] **AC-8:** `node --check`, `node --test`, `ruff`, `mypy src` y `pytest`
      pasan (gate único `harness\verify.ps1`).

## Requisitos de backend

- **Ninguno.** Todo lo necesario ya existe: `key_progression`,
  `energy_score` en `SlotPayload`, `select_set_candidate`,
  `toggle_candidate_preview`, `seek_candidate_preview`.

## NO-goals (fuera de alcance)

- No cambiar `BuildSetCandidates`, el gate de aprobación ni la caché de
  ondas.
- No tocar las Etapas 1, 2 y 4.
- No inventar nombres de propuesta: la etiqueta se deriva de la curva real.
- No añadir fuentes, CDNs ni tokens de color nuevos.

## Decisiones cerradas con el usuario

1. **Alcance:** un solo panel con el layout del mockup (no pantalla
   completa, no solo la zona de rueda).
2. **Tarjetas:** propuestas reales del backend, no rutas teóricas.
3. **Controles:** duración y estrategia en fila compacta siempre visible;
   el % es confianza (score de energía) con respaldo a energía media.
4. **CTA:** aplica la propuesta marcada y lleva directo a la Sesión de DJ
   (paso 4, vista de cabina).
5. **Rueda iluminada:** solo se encienden los tonos con pistas de la
   biblioteca, con halo; el tono activo usa azul y los compatibles verde.
6. **Tono obligatorio:** sin tono elegido no se buscan ni muestran gráficos;
   el placeholder del selector y el estado vacío guían la elección.
7. **Vista limpia:** contexto, leyenda, estado vacío, pie y tarjetas usan
   textos breves; se retiran chips duplicados, métricas medias, rótulos de
   ejes y el botón por tarjeta (la selección es la tarjeta + CTA del pie).
