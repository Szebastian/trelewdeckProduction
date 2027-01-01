# dj_automix — Guía para agentes y contribuidores

Motor Python (Windows-first) que **organiza** tracks (Fase 1) y **mezcla** sets
profesionales con curvas de cabina por compás (Fase 2).

## Arquitectura

Hexagonal (Puertos y Adaptadores) + Vertical Slicing por caso de uso, con
SOLID, DRY, KISS, YAGNI y Screaming Architecture:

```text
src/dj_automix/
├── domain/           # Reglas y modelos puros. SIN imports de infraestructura.
│   ├── models.py     # dataclass(frozen=True), excepciones de dominio, MixerConfig
│   ├── policies.py   # Ordenamiento, curvas de cabina, validación, gate, loss
│   └── ports.py      # Protocol: AudioAnalyzer, repositorios, SetRenderer
├── application/      # Casos de uso (un archivo = un caso de uso)
│   ├── organize_tracks.py  # Fase 1: analizar → ordenar → plan
│   ├── build_plan.py       # Construye slots con cues por defecto
│   ├── approve_slot.py     # Aprobación por posición + gate
│   └── render_set.py       # Fase 2: gate → curvas → render + feedback
├── infrastructure/   # Adaptadores (reemplazables)
│   ├── audio/        # FFmpeg, features (BPM/Camelot/energía), DSP determinista
│   ├── ml/           # Aprendizaje incremental desde feedback label=1/0
│   ├── persistence/  # SQLite + JSON de feedback (nunca toca el audio fuente)
│   └── ui/           # UI local estilo rekordbox (WebView2, tema oscuro)
└── interfaces/       # cli.py (composition root)
```

**Reglas de dependencia:** `domain` no importa nada de los demás paquetes;
`application` solo importa `domain`; `infrastructure` e `interfaces` importan
`domain` + `application`. Los adaptadores implementan los `Protocol` de
`domain/ports.py` (inversión de dependencias).

## Flujo obligatorio en dos fases

1. **Fase 1 — Organización:** drag-and-drop en Windows → analiza metadata/audio
   (BPM, Camelot, energía, duración, segmentos `intro`/`body`/`breakdown`/
   `outro`) → formulario pregunta-a-pregunta para duración y curva energética
   (tranquila, media, hard o aleatoria; el tono Camelot se toma de las pistas)
   → explorar propuestas exactas de duración (4 iniciales y 2 por cada «mostrar
   más», con energía y progresión Camelot) → preescuchar cada propuesta por
   pista en secuencia y navegar su timeline de energía (sin simular cruces) →
   elegir una → reordenar, agrupar, editar cues → **aprobar el 100 % de las
   posiciones**. La duración estimada descuenta los cruces con la misma regla de
   solape que usa el renderer.
2. **Fase 2 — Mezcla:** solo sobre el plan 100 % aprobado. Curvas de cabina por
   compás `u_t = [fA, lowA, midA, highA, fB, lowB, midB, highB] ∈ [0,1]`,
   render DSP determinista, feedback (`label=1/0`) para aprendizaje incremental.

## Ranking energético de Fase 1

- Medir `low_energy` (20–150 Hz), densidad de transientes, `high_ratio` (>4 kHz)
  y contraste dinámico (`p90 - p50` RMS) en el cuerpo, excluyendo intro/outro.
- Normalizar los cuatro componentes con percentiles p5–p95 del pool y exponer
  el desglose junto al `energy_score`; el orden A→B considera delta energético,
  curva ascendente objetivo, BPM y distancia Camelot con menor peso armónico.
- Los campos nuevos del cache son opcionales para leer análisis anteriores.
  Al reordenar una lista, recalcular solo pistas cacheadas sin estas métricas.

## Invariantes de cabina (no tocar sin actualizar tests)

- `fA/fB`: ley musical no lineal (`fader_law_exponent`) + compensación de
  sonoridad (`dual_trim_db` cuando ambos canales suenan).
- `low*`: full kill disponible (`kill_depth_db`), crossover `crossover_hz`
  (~150 Hz) para low-end swap entre `outro A` e `intro B`.
- `mid*`: banda `crossover_hz..mid_high_hz` (~150 Hz–4 kHz); `high*`: >
  `mid_high_hz` (~4 kHz).
- **Cuadratura y fases:** los cruces se ajustan a bloques de 8/16/32 compases
  (`quadrature_bars`) alineados a downbeats. La coreografía A→B tiene cinco
  fases con pesos `phase_timings` (1/8, 1/4, 1/4, 1/8, 1/4):
  1. `entry`: sube `fB` con `lowB` y `midB` en KILL (`0.0`).
  2. `mid_in`: lleva `midB` de KILL a `0 dB` con `lowB` aún en KILL.
  3. `low_swap`: baja `midA` ~1/3 (`mid_cut_share`), luego `lowA → KILL` y
     `lowB → 0 dB` manteniendo `lowA + lowB <= 1`.
  4. `outro_prep`: limpia `midA` y `highA` de A a KILL con `fA = 1`.
  5. `fader_out`: recién al final cae `fA` de 1 a 0; el DSP aplica una
     micro-rampa anti-clic (`anti_click_ms`) en cada borde de bloque.
- Los `transition_keyframes` (fase, `progress`, `bar`, `beat`, ventana) se
  exponen a la UI y al gate de aprobación; el render los devuelve por borde.
- **Anti-choque de graves:** `bass_clash_penalty` en validación/loss cuando
  `fA` y `fB` están altos a la vez con `lowA + lowB >= bass_clash_low_sum`;
  `validate_transition` además penaliza `midB > mid_b_initial_max` (0.0 por
  defecto) y `lowB > 0` durante `entry`.
- **Gate:** `ensure_renderable` bloquea Fase 2/render si falta aprobar
  cualquier posición o hay menos de 2 slots. La vista previa/automix en vivo
  no requiere aprobación previa; sí bloquea los controles manuales.

## Convenciones de código

- `pathlib.Path` en todo el código; sin rutas hardcodeadas ni comandos Unix.
- Persistencia local en `data/` (o `%APPDATA%\dj_automix`), override con la
  variable `DJ_AUTOMIX_DATA`. El audio fuente jamás se modifica.
- `from __future__ import annotations`, tipado estricto, `dataclass(frozen=True)`,
  cero `Any` innecesario, cero números mágicos (todo en `MixerConfig` o
  constantes `Final` con nombre), sin `print()` fuera de `interfaces/cli.py`,
  sin `except Exception: pass` (excepciones de dominio explícitas).
- Funciones cortas, guard clauses / early returns, sin anidamientos profundos.

## Comandos

```powershell
pip install -e ".[dev,ui]"       # pywebview, sounddevice y herramientas de desarrollo
ruff check src tests
mypy
pytest

dj-automix organize "D:\Music\set\a.mp3" "D:\Music\set"
dj-automix status
dj-automix approve --all
dj-automix render -o "D:\Music\set\mix.wav" --label 1
dj-automix ui
```

Los archivos arrastrados desde WebView se copian a `data/imports/`; la fuente
nunca se modifica. Las nuevas importaciones se agregan a los análisis existentes
y se vuelve a ordenar el set. Los errores de importación de la UI guardan el detalle en
`dj_automix.log` dentro del directorio de datos; la sección «Logs» permite ver y
copiar el registro desde la aplicación.
FFmpeg es requisito de runtime para decodificar audio: `winget install Gyan.FFmpeg`
y verificar con `ffmpeg -version`.
La UI de Windows usa Microsoft Edge WebView2 Runtime.

## Tests

- `tests/unit`: políticas, modelos, gate, learner.
- `tests/integration`: flujo Fase 1 → gate → Fase 2 con adaptadores fake
  (sin FFmpeg) y persistencia en directorio temporal.
- `tests/golden`: curvas de cabina deterministas contra JSON versionado.

## Harness de agentes y SDD

- Todo el flujo agéntico, plantillas SDD, roles y gate de verificación viven en `harness/` (`harness/README.md`).
- Para cambios relevantes, crear o actualizar `harness/specs/<feature>/` (`spec.md`, `plan.md`, `tasks.md`) a partir de `harness/specs/_templates/` antes de implementar.
- Ejecutar cada tarea con el loop `leer → editar → ejecutar → resultado → contexto` (máx. 3 intentos por tarea) usando los roles de `harness/roles/` (`architect.md`, `implementer.md`, `reviewer.md`).
- Validar con el gate único:
  ```powershell
  powershell -ExecutionPolicy Bypass -File harness\verify.ps1
  ```
- Mismo harness compartido por **Antigravity** (`AGENTS.md`), **OpenCode** (`opencode.json`) y **GitHub Copilot** (`.github/copilot-instructions.md`).
