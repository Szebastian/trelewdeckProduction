# Plan técnico: <Nombre de la feature>

- **Basado en:** `spec.md`

## Capas afectadas (Arquitectura Hexagonal)
- **Domain:** `<archivos o "sin cambios">`
- **Application:** `<archivos o "sin cambios">`
- **Infrastructure:** `<archivos o "sin cambios">`
- **Interfaces / UI:** `<archivos o "sin cambios">`

## Diseño y decisiones clave
1. <decisión técnica breve y por qué>
2. <migración o retrocompatibilidad si aplica>

## Riesgos y mitigaciones
- **Riesgo:** <descripción> → **Mitigación:** <cómo se cubre>

## Estrategia de verificación
- Tests unitarios: `tests/unit/test_<feature>.py`
- Comando: `powershell -ExecutionPolicy Bypass -File harness\verify.ps1`
