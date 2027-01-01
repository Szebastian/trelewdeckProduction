# Plan técnico: dynamic-app-version

- **Basado en:** `spec.md`

## Capas afectadas (Arquitectura Hexagonal)

- **Domain:** `sin cambios`
- **Application:** `sin cambios`
- **Infrastructure:** `src/dj_automix/infrastructure/app_version.py` (nuevo) y
  `src/dj_automix/infrastructure/ui/web_app.py` (solo la línea 92).
- **Interfaces / UI:** `sin cambios` (`gui.py`, `cli.py`, JS intactos).

## Diseño y decisiones clave

1. **Módulo dedicado** `infrastructure/app_version.py` con
   `resolve_app_version() -> str` (sin estado, sin `Any`, `from __future__ import
   annotations`). Se evita importar `web_app` en los tests porque ese módulo
   arrastra `pywebview` y toda la API de la UI.
2. **Cadena de fallbacks determinista** (cada paso envuelto en su propio
   `try`, sin `except Exception: pass` genérico):
   1. `importlib.metadata.version("dj-automix")` → `PackageNotFoundError`.
   2. `tomllib` leyendo `pyproject.toml` buscando hacia arriba desde el
      módulo (máx. 4 niveles) con `name == "dj-automix"`.
   3. `"0.1.0-dev"` (constante `Final` con nombre).
3. **Un solo punto de uso:** en `web_app.py` queda
   `_APP_VERSION: Final = resolve_app_version()`; las 3 referencias
   (líneas 1793, 1798/1804/1807) no cambian.
4. **Compatibilidad:** si el paquete está instalado (hoy: `installed: 0.1.0`),
   el valor observable es idéntico al actual → cero cambio de comportamiento
   para el updater en dev. Retrocompatible con el resto del código.

## Riesgos y mitigaciones

- **Riesgo:** build congelado sin `.dist-info` → `"0.1.0-dev"` y el updater
  podría comparar raro → **Mitigación:** AC-2 lo permite explícitamente; el
  Reviewer valida `is_newer_version` con ese caso y lo reporta (arreglo de
  updater = fuera de alcance).
- **Riesgo:** romper el import de `web_app` si metadata/pyproject fallan →
  **Mitigación:** `resolve_app_version()` nunca propaga excepción (AC-2) y
  tiene test de "ambos ausentes".
- **Riesgos de regresión en Windows:** rutas con `pathlib.Path`, lectura UTF-8
  (`tomllib` binary open `rb`), sin `print()` fuera de `cli.py`.

## Estrategia de verificación

- Tests unitarios: `tests/unit/test_app_version.py` (≥3 casos, AC-4) usando
  `monkeypatch` sobre `importlib.metadata.version` y `tmp_path` con un
  `pyproject.toml` de mentira.
- Comando final: `powershell -ExecutionPolicy Bypass -File harness\verify.ps1`
  (scope `full`).
