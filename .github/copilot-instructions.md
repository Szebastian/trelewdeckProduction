# GitHub Copilot Instructions — Trelew Deck

1. **Fuente de verdad:** seguí siempre [`AGENTS.md`](../AGENTS.md) para arquitectura hexagonal, invariantes de cabina, convenciones Python/Windows y reglas de calidad.
2. **Flujo SDD y loop de agente:** seguí [`harness/README.md`](../harness/README.md) (`spec.md` → `plan.md` → `tasks.md` → loop `leer → editar → ejecutar → resultado → contexto` → verificación).
3. **Roles:** usá las guías en `harness/roles/` (`architect.md`, `implementer.md`, `reviewer.md`) según la fase.
4. **Verificación obligatoria:** antes de dar por cerrada cualquier tarea, ejecutá:
   ```powershell
   powershell -ExecutionPolicy Bypass -File harness\verify.ps1
   ```
   (o `-Targets ...` para validar archivos específicos) y reportá la salida real.
5. **Restricciones:** nunca rompas caché `SHA-256`, SQLite, gate de aprobación al 100 %, compatibilidad nativa con Windows (`pathlib.Path`, UTF-8) ni edites archivos fuera del alcance pedido.
