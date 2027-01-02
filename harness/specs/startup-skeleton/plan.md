# Plan: Skeleton loading al iniciar

- **Archivos:** `index.html`, `style.css`, `app.js`,
  `tests/unit/test_startup_flow.js`.
- **HTML:** insertar `#startup-skeleton` dentro del `body` con
  `app-loading`; bloques shimmer para header, stepper y tarjeta central.
- **CSS:** `.startup-skeleton`, `.skeleton-*`, `@keyframes skeleton-shimmer`,
  `body.app-loading #app-shell { visibility: hidden; }` y fallback para
  `prefers-reduced-motion`.
- **JS:** `hideStartupSkeleton()` con guard-clauses, llamada en `finally` de
  `start()`.
- **Bump de caché:** `?v=20270102-startup-skeleton` en `style.css`/`app.js`.
- **Verificación:** test de frontend + gate.
