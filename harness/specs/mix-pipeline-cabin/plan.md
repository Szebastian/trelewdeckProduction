# Plan técnico: Pipeline BPM/tonalidad y cabina Mezcla

- **Basado en:** `spec.md`

## Capas afectadas (Arquitectura Hexagonal)
- **Domain:** `src/dj_automix/domain/models.py`, `src/dj_automix/domain/policies.py`
- **Application:** `src/dj_automix/application/organize_tracks.py`
- **Infrastructure:** `src/dj_automix/infrastructure/audio/features.py`,
  `src/dj_automix/infrastructure/persistence/codec.py`,
  `src/dj_automix/infrastructure/persistence/sqlite_store.py`,
  `src/dj_automix/infrastructure/ui/web_app.py`
- **Interfaces / UI:** `src/dj_automix/interfaces/cli.py`,
  `src/dj_automix/infrastructure/ui/web/app.js`,
  `src/dj_automix/infrastructure/ui/web/index.html`,
  `src/dj_automix/infrastructure/ui/web/style.css`

## Diseño y decisiones clave
1. `MetadataSource` (`tag|dsp|manual`) + precedencia `manual_override > tag > dsp`
   en `OrganizeTracks._analyze`; SQLite protege filas con `manual_override`.
2. `evaluate_needs_review()` en `domain/policies.py` con rango de revisión
   `115–170` y umbrales de confianza; se aplica tras el análisis y al resolver
   octavas del pool.
3. `_fold_bpm_to_target()` con rango configurable `118–165` y candidatos acotados
   al rango de dominio; `resolve_pool_bpm_octaves()` solo corrige pistas DSP.
4. `WebViewApi.update_track_metadata()` aplica override manual de BPM/tono,
   reescala cues/segmentos, guarda track + plan y mantiene `manual_override`.
5. UI: `renderLiveRow()` muestra `bpm_raw`, `Δ Key` vs ancla, badges `MANUAL` y
   `REVISAR`, transición `Fader/EQ NB`/`Corte` y modal `#track-edit-dialog` que
   invoca `update_track_metadata`.

## Riesgos y mitigaciones
- **Riesgo:** cache viejo sin `needs_review` → **Mitigación:** codec usa default
  `False` para campos opcionales.
- **Riesgo:** override manual pisado por re-análisis → **Mitigación:** guard
  clauses en `_analyze` (`context != "forced_reanalyze"` y retorno de `existing`)
  más `save_many` protegido.
- **Riesgo:** BPM base alterado por sync → **Mitigación:** `bpm_raw` separado y
  UI usa `liveBaseBpm()`; tests específicos.

## Estrategia de verificación
- Tests unitarios: `tests/unit/test_bpm_key_pipeline.py`,
  `tests/unit/test_web_app.py`, `tests/unit/test_live_state.js`.
- Comando: `powershell -ExecutionPolicy Bypass -File harness\verify.ps1`
