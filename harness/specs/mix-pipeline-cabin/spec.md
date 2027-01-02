# Spec: Pipeline BPM/tonalidad y cabina Mezcla

- **Estado:** `implemented`
- **Fecha:** 2027-01-02
- **Alcance:** `domain`, `application`, `infrastructure`, `ui`

## Objetivo
Separar el BPM/tono base (`bpm_raw`/`key_raw`) del BPM/pitch efectivo de `BEAT SYNC`
y mostrar en la cabina `Mezcla` valores reales, editables y consistentes con la
mezcla por faders/EQ, sin pisar overrides manuales ni colapsar filas a un único
valor.

## Requisitos y criterios de aceptación
- [x] **AC-1:** `bpm_raw`/`key_raw` se conservan al sincronizar (MASTER → FOLLOWER);
      `bpm_effective` solo aplica al deck B y nunca sobrescribe el BPM base.
- [x] **AC-2:** Precedencia `manual_override > tag > dsp` al analizar y al
      re-escanear SQLite; `bpm_source`/`key_source` ∈ `tag|dsp|manual`.
- [x] **AC-3:** Persistencia retrocompatible de `bpm_raw`, `bpm_source`,
      `bpm_confidence`, `key_raw`, `key_source`, `key_confidence`,
      `manual_override` y `needs_review` en SQLite/SHA-256.
- [x] **AC-4:** Rango BPM objetivo configurable por defecto **118–165 BPM** con
      corrección de octava `×0.5`/`×1`/`×2` (`70 -> 140`, `91 -> 182`) evaluada
      contra tempo local por ventanas RMS del tercio central.
- [x] **AC-5:** `needs_review = true` si el BPM queda fuera de `115–170` (perfil
      techno) o si la confianza de BPM/tono es baja; se recalcula al resolver
      octavas del pool.
- [x] **AC-6:** Tono estable vía HPSS antes de chroma y promedio por ventanas
      armónicas; la tabla muestra el tono real y `Δ Key`/semáforo contra el ancla
      `SET`/`ANCLA`.
- [x] **AC-7:** `Pistas del Set` muestra `bpm_raw` por fila (nunca el BPM del deck
      sincronizado ni el ancla), solo nombre limpio con ruta en tooltip, y cada
      fila conserva su propio BPM/tono.
- [x] **AC-8:** Edición manual rápida de BPM y tono desde `Pistas del Set` guarda
      `manual_override = 1` en SQLite, `bpm_source = key_source = manual`,
      `needs_review = false`, y sobrevive a re-análisis/forzado.
- [x] **AC-9:** La columna `TRANSICIÓN` refleja mezcla por faders/EQ (`Fader/EQ NB`)
      o `Corte`, sin rotular `Crossfade` genérico.
- [x] **AC-10:** Badge `SET: <tono>` o `ANCLA: <tono>` según ancla explícita;
      `Grabar` activo muestra `MARK IN`, `SWAP LOW`, `MARK OUT` y el sidecar JSONL
      incluye `key_a`, `key_b`, `camelot_distance` e `is_harmonic_match`.

## NO-goals (fuera de alcance)
- No modificar el audio fuente ni el `CONDITIONING_SCHEMA_VERSION` (= 8).
- No romper caché `SHA-256`, SQLite, perfiles, bus con slew, sesiones JSONL,
  gate de aprobación al 100 % ni `updater.exe`.

## Preguntas abiertas
- El pedido mencionaba conservar `CONDITIONING_SCHEMA_VERSION = 6`; el repo ya
  estaba en `8` y se mantiene `8` para no invalidar condicionamientos guardados.
