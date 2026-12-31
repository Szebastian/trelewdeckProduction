# Tasks: dynamic-app-version

- **Estado:** `done`
- **Basado en:** `spec.md` y `plan.md`

## Tareas

- [x] **T1:** Crear `resolve_app_version()` con la cadena metadata →
  `pyproject.toml` → `"0.1.0-dev"` (nunca lanza excepción).
  - Archivos: `src/dj_automix/infrastructure/app_version.py`
  - Verificación: `.venv\Scripts\ruff.exe check src/dj_automix/infrastructure/app_version.py`
    y `.venv\Scripts\mypy.exe src/dj_automix/infrastructure/app_version.py`

- [x] **T2:** Reemplazar el literal en `web_app.py` por
  `_APP_VERSION: Final = resolve_app_version()` (las 3 referencias de
  `check_app_update()` quedan intactas).
  - Archivos: `src/dj_automix/infrastructure/ui/web_app.py` (línea 92)
  - Verificación: `.venv\Scripts\ruff.exe check src` + `.venv\Scripts\mypy.exe src`
    → sin errores nuevos (AC-1, AC-3)

- [x] **T3:** Tests unitarios de los 3 caminos de fallback (metadata OK,
  metadata rota + pyproject, todo ausente → `"0.1.0-dev"`).
  - Archivos: `tests/unit/test_app_version.py`
  - Verificación: `.venv\Scripts\python.exe -m pytest -q tests/unit/test_app_version.py`

- [x] **T4:** Correr el gate completo y dejar la salida real como evidencia.
  - Archivos: `harness/verify.ps1`
  - Verificación: `powershell -ExecutionPolicy Bypass -File harness\verify.ps1`
    → `Todos los checks pasaron.` (AC-5)
