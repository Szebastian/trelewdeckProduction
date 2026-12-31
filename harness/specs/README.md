# Specs (SDD) — Trelew Deck

Cada cambio relevante vive en su propia subcarpeta `harness/specs/<feature-kebab-case>/`:

- `spec.md` — **Qué** se construye y cómo se valida.
- `plan.md` — **Cómo** se diseña sobre la arquitectura hexagonal.
- `tasks.md` — **Checklist** ejecutable tarea por tarea.

## Estados válidos

- `draft` — En redacción / pendiente de revisión.
- `approved` — Aprobada por el usuario; lista para implementar.
- `in_progress` — En ejecución (loop `leer → editar → ejecutar`).
- `verified` — Todas las tareas `[x]` y `harness\verify.ps1` en verde.

## Crear una nueva spec

```powershell
Copy-Item -Recurse "harness\specs\_templates" "harness\specs\mi-feature"
```
