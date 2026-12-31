# Trelew Deck — Agent Harness & SDD

Sistema unificado de **Spec-Driven Development (SDD)** y flujo agéntico compatible con **Antigravity**, **OpenCode** y **GitHub Copilot**.

**Fuente de verdad única:** `AGENTS.md` (arquitectura, invariantes y convenciones) + `harness/` (flujo, roles, specs y verificación).

## Flujo obligatorio (`SDD` + loop `ReAct`)

```text
Pedido del usuario
  └─► 1. SPECIFY   (harness/specs/<feature>/spec.md)   → Objetivo, alcance, criterios y NO-goals
  └─► 2. PLAN      (harness/specs/<feature>/plan.md)   → Diseño por capa hexagonal y archivos a tocar
  └─► 3. TASKS     (harness/specs/<feature>/tasks.md)  → Pasos atómicos con verificación por tarea
  └─► 4. IMPLEMENT (loop por cada tarea pendiente):
         ┌─────────────────────────────────────────┐
         │  Modelo decide la próxima acción        │
         │         ▼                               │
         │  Herramienta: LEER / EDITAR / EJECUTAR  │
         │         ▼                               │
         │  Resultado real vuelve al contexto      │
         │         ▼                               │
         │  ¿Cumple el criterio? (máx. 3 intentos) │
         └─────────────────────────────────────────┘
  └─► 5. VERIFY    (harness/verify.ps1) → node --check, ruff, mypy, pytest
```

## Estructura

```text
harness/
├── README.md                  # Esta guía
├── GIT_WORKFLOW.md            # Guía paso a paso de Git, PRs y releases con auto-update
├── verify.ps1                 # Gate de verificación único (Windows PowerShell)
├── roles/
│   ├── architect.md           # Diseña spec, plan y tasks (sin editar src/)
│   ├── implementer.md         # Ejecuta tareas con loop leer → editar → ejecutar
│   └── reviewer.md            # Audita diff contra spec, invariantes y tests
└── specs/
    ├── README.md              # Convenciones de specs y estados
    └── _templates/
        ├── spec.md
        ├── plan.md
        └── tasks.md
```

## Reglas de oro del loop

1. **Nunca asumir:** todo estado se comprueba leyendo archivos o ejecutando comandos reales.
2. **Contexto acotado:** cargar solo `AGENTS.md`, la spec activa, la tarea en curso y el output real del último comando.
3. **Cambios mínimos:** respetar la arquitectura hexagonal y no tocar archivos fuera del plan.
4. **Límite de reintentos:** tras 3 fallos seguidos en una misma tarea, frenar y reportar al usuario con el error exacto.
5. **Verificación determinista:** ninguna tarea se marca completada sin evidencia de salida (`ruff`, `mypy`, `pytest` o `node --check`).

## Verificación rápida

```powershell
# Validación estándar (JS + ruff + mypy en src + pytest)
powershell -ExecutionPolicy Bypass -File harness\verify.ps1

# Solo tests unitarios rápidos
powershell -ExecutionPolicy Bypass -File harness\verify.ps1 -Scope quick

# Validar archivos específicos
powershell -ExecutionPolicy Bypass -File harness\verify.ps1 -Targets "src\dj_automix\domain\models.py","tests\unit\test_midi.py"
```

## Compatibilidad entre herramientas

| Herramienta | Punto de entrada | Notas |
| :--- | :--- | :--- |
| **Antigravity** | `AGENTS.md` | Carga `AGENTS.md` automáticamente. Usar `/plan` para features grandes. |
| **OpenCode** | `opencode.json` + `AGENTS.md` | `instructions` apunta a `AGENTS.md` y `harness/README.md`. Permisos allowlist para verificación. |
| **GitHub Copilot** | `.github/copilot-instructions.md` | Adaptador corto que redirige a `AGENTS.md` y `harness/`. |
