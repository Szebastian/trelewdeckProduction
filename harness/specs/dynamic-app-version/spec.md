# Spec: dynamic-app-version

- **Estado:** `ready`
- **Fecha:** 2026-12-30
- **Alcance:** `infrastructure`

## Objetivo

`_APP_VERSION` está hardcodeado como `"0.1.0"` en
`src/dj_automix/infrastructure/ui/web_app.py:92`, así que el updater
(`check_app_update()`, líneas 1793–1807) compara la versión real del paquete
contra un número fijo: al cambiar `pyproject.toml` o publicar un release, la
app sigue reportando `0.1.0`. La versión debe resolverse desde los metadatos
del paquete instalado, con fallbacks deterministas y sin excepciones.

## Requisitos y criterios de aceptación

- [ ] **AC-1:** `_APP_VERSION` se resuelve con
      `importlib.metadata.version("dj-automix")` (hoy devuelve `0.1.0` en el
      venv: `pip install -e .`), sin valor literal en `web_app.py`.
- [ ] **AC-2:** si `PackageNotFoundError` u otro error impide leer metadata,
      se busca `version` en `pyproject.toml` más cercano hacia arriba
      (`tomllib`); si tampoco existe, se usa `"0.1.0-dev"`. **Nunca lanza
      excepción** (el import de `web_app` no puede fallar).
- [ ] **AC-3:** `check_app_update()` conserva su firma y su comportamiento;
      los payloads `current_version` (líneas 1798, 1804, 1807) devuelven la
      versión resuelta.
- [ ] **AC-4:** existe `tests/unit/test_app_version.py` con ≥3 casos:
      metadata disponible, metadata ausente + `pyproject.toml` presente,
      y ambos ausentes → `"0.1.0-dev"`.
- [ ] **AC-5:** `powershell -ExecutionPolicy Bypass -File harness\verify.ps1`
      termina en verde con salida real (node --check, ruff, mypy, pytest).

## NO-goals (fuera de alcance)

- No modificar `infrastructure/updater/` (`client.py`, `manifest.py`,
  `updater_helper.py`) ni la lógica de `is_newer_version` / bloqueo.
- No cambiar `version` en `pyproject.toml` ni el `manifest.json` publicado.
- No tocar el instalador (`installer/`, `*.spec`, `scripts/build_windows.py`).
- No romper caché `SHA-256`, SQLite ni el gate de aprobación al 100 %.
- No tocar `CONDITIONING_SCHEMA_VERSION` ni la UI/JS.

## Preguntas abiertas

- **Respuesta (decisión de diseño):** ¿dónde vive el resolvedor? → en un
  módulo nuevo `src/dj_automix/infrastructure/app_version.py`, para poder
  testearlo sin importar `web_app` (que arrastra `pywebview`).
- **Respuesta:** ¿cachear el valor? → sí, una sola vez en import
  (`Final`), como hoy.
- **Riesgo abierto para el Reviewer:** en un build PyInstaller congelado puede
  faltar el `.dist-info` y el `pyproject.toml`; el resultado sería
  `"0.1.0-dev"`. Verificar `is_newer_version("0.1.0", "0.1.0-dev")` no rompa
  el updater (si rompe, documentarlo en el PR; arreglarlo está fuera de
  alcance de esta spec).
