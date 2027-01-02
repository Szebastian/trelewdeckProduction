# Spec: Skeleton loading al iniciar

- **Estado:** `ready`
- **Fecha:** 2027-01-02
- **Alcance:** ui (frontend puro, sin cambios de API)
- **Predecesor:** `harness/specs/startup-flow/`

## Objetivo

Al abrir Trelew Deck se muestra un **skeleton loading** con efecto shimmer
(estilo CSS skeleton loading) que replica la silueta de la Etapa 1 (barra
superior, stepper de 4 pasos y tarjeta central de «Soltar pistas»), en lugar
de un flash de la interfaz real o una pantalla vacía mientras WebView y
`get_state` terminan de cargar. Al primer render la interfaz real reemplaza al
skeleton.

## Requisitos y criterios de aceptación

- [x] **AC-1:** El HTML contiene `#startup-skeleton` visible de entrada con
      bloques `.skeleton-block` animados (shimmer) y el `body` lleva
      `app-loading`; `#app-shell` permanece oculto hasta terminar la carga.
- [x] **AC-2:** `hideStartupSkeleton()` se ejecuta al finalizar `start()`
      (con estado o con error), agrega `hidden` al skeleton y quita
      `app-loading` del body.
- [x] **AC-3:** Retrocompatibilidad: si falta `#startup-skeleton` o
      `#app-shell` no rompe el arranque; `prefers-reduced-motion` desactiva
      la animación.
- [x] **AC-4:** Gate único `harness\verify.ps1` en verde y test de frontend
      que cubre mostrar/ocultar el skeleton.

## NO-goals

- No depender de Tailwind ni de recursos externos para el skeleton (debe
  verse incluso antes de que cargue el CDN).
- No tocar backend ni el flujo de 4 pasos.
