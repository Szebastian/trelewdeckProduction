# Tasks: Pipeline BPM/tonalidad y cabina Mezcla

- **Estado:** `done`
- **Basado en:** `spec.md` y `plan.md`

## Tareas

- [x] **T1:** Separar BPM/tono base y efectivo; `MetadataSource`, precedencia y
      persistencia SQLite/codec.
  - Archivos: `domain/models.py`, `domain/policies.py`,
    `application/organize_tracks.py`, `persistence/codec.py`,
    `persistence/sqlite_store.py`, `audio/features.py`
  - Verificación: `pytest tests/unit/test_bpm_key_pipeline.py`

- [x] **T2:** Rango objetivo 118–165, octava `70->140`/`91->182`, `needs_review`
      y resolución de octavas del pool.
  - Archivos: `domain/models.py`, `domain/policies.py`, `audio/features.py`,
    `infrastructure/ui/web_app.py`, `interfaces/cli.py`
  - Verificación: tests de `_fold_bpm_to_target`, `evaluate_needs_review`,
    `resolve_pool_bpm_octaves`

- [x] **T3:** Override manual BPM/tono en backend y protección ante re-análisis.
  - Archivos: `infrastructure/ui/web_app.py`, `application/organize_tracks.py`
  - Verificación: `test_web_manual_track_metadata_override_survives_reanalysis`

- [x] **T4:** UI `Pistas del Set`: BPM base, tono real + `Δ Key`, badges,
      transición faders/EQ, edición inline/modal y badge `SET`/`ANCLA`.
  - Archivos: `infrastructure/ui/web/app.js`, `index.html`, `style.css`
  - Verificación: `node --test tests/unit/test_live_state.js`

- [x] **T5:** Sidecar JSONL con compatibilidad Camelot y marcadores de grabación.
  - Archivos: `infrastructure/ui/web_app.py`, `tests/unit/test_web_app.py`
  - Verificación: `test_web_recording_sidecar_contains_keys_and_markers`

- [x] **T6:** Agregar/actualizar tests unitarios y correr verificación final.
  - Archivos: `tests/unit/test_bpm_key_pipeline.py`, `tests/unit/test_web_app.py`,
    `tests/unit/test_live_state.js`
  - Verificación: `powershell -ExecutionPolicy Bypass -File harness\verify.ps1`
