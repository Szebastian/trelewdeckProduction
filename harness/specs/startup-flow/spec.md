# Spec: Flujo de pasos al iniciar (Soltar pista → Preparar → Tono → Cabina)

- **Estado:** `ready`
- **Fecha:** 2027-01-01
- **Alcance:** ui

## Objetivo

Al iniciar el programa mostrar una secuencia guiada de 4 pasos —
① Soltar pista, ② Preparar set, ③ Elegir tono inicial, ④ Sesión de DJ set —
con un indicador de progreso siempre visible, para que el usuario nuevo sepa
en qué etapa está y qué sigue. La Etapa 1 (soltar pistas) se muestra siempre
al arrancar, con el diseño de drop a pantalla completa inspirado en el mockup
provisto (adaptado a los tokens/estilos actuales de la app).

## Requisitos y criterios de aceptación

- [x] **AC-1:** Al iniciar, la app muestra la Etapa 1 a pantalla completa
      (título, plato de drop, botón «Elegir archivos», drag & drop) y el
      indicador de 4 pasos con el paso 1 activo.
- [x] **AC-2:** El indicador de pasos es visible durante todo el flujo y
      muestra el paso activo, los completados y los pendientes.
- [x] **AC-3:** Importar pistas (drop o diálogo) avanza a la Etapa 2
      (vista Preparar) y marca el paso 1 como completado.
- [x] **AC-4:** Abrir «Organizar Set» marca la Etapa 3 (tono inicial /
      rueda Camelot); cerrar el diálogo sin ir a cabina vuelve a la Etapa 2.
- [x] **AC-5:** «Enviar Set a Cabina» / pestaña Mezcla marca la Etapa 4
      (sesión de DJ set); volver a Preparar regresa el indicador a la Etapa 2.
- [x] **AC-6:** Si ya hay pistas importadas al iniciar, la Etapa 1 muestra un
      botón «Continuar» para saltar directo a la Etapa 2.
- [x] **AC-7:** Clic en un paso del indicador navega a esa etapa (1 vuelve a
      la pantalla de drop; 2 a Preparar; 3 abre Organizar Set; 4 a Cabina).
- [x] **AC-8:** `node --check`, `node --test`, `ruff`, `mypy src` y `pytest`
      pasan (gate único `harness\verify.ps1`).

> Los AC-1..AC-7 están cubiertos por `tests/unit/test_startup_flow.js`;
> falta únicamente la revisión visual manual en la app empaquetada.

## NO-goals (fuera de alcance)

- No modificar dominio, aplicación, persistencia ni el gate de aprobación.
- No romper caché `SHA-256`, SQLite ni gate de aprobación al 100 %.
- No rediseñar las vistas Preparar/Cabina existentes; solo agregar la
  Etapa 1 y el indicador de pasos.

## Preguntas abiertas
- Ninguna (alcance cerrado con el usuario: siempre al iniciar, Etapa 1
  adaptada al estilo actual, etapas 2-4 mapeadas a vistas existentes).
