# Flujo de Git, PRs y Releases con Auto-Update — Trelew Deck

Guía práctica para subir cambios nuevos, mantener `main` limpio y publicar versiones que el auto-updater de **Trelew Deck** detecte e instale automáticamente.

---

## 1. Empezar desde `main` al día (rama nueva)

Nunca trabajes ni commitees directo sobre `main`.

```powershell
git checkout main
git pull --ff-only origin main
git checkout -b feat/nombre-corto
```

Prefijos recomendados para ramas:
- `feat/...` — nueva funcionalidad
- `fix/...` — corrección de bugs o CI
- `chore/...` — mantenimiento, config, tooling
- `docs/...` — documentación y guías

---

## 2. Trabajar y verificar el cambio

- Para cambios relevantes, creá una spec SDD en `harness/specs/<nombre-corto>/`:
  ```powershell
  Copy-Item -Recurse "harness\specs\_templates" "harness\specs\<nombre-corto>"
  ```
- Antes de commitear, corré siempre el gate único de verificación:
  ```powershell
  powershell -ExecutionPolicy Bypass -File harness\verify.ps1
  ```

---

## 3. Commitear y subir la rama

```powershell
git status                                       # revisar que no entren archivos no deseados
git add .
git commit -m "feat: descripcion breve del cambio"
git push -u origin feat/nombre-corto
```

Convención de mensajes de commit:
- `feat: ...` — nueva función
- `fix: ...` — arreglo de error
- `chore: ...` — tareas internas / configuración
- `docs: ...` — documentación
- `refactor: ...` — mejora interna sin cambiar comportamiento

---

## 4. Merge en GitHub (Pull Request)

1. Abrí el **Pull Request** en GitHub:
   `https://github.com/Szebastian/trelewdeckProduction` (`feat/nombre-corto` → `main`).
2. Esperá a que el check **`build-windows`** termine en verde ✅.
3. Hacé clic en **Merge pull request** → **Confirm merge**.
4. Tocá **Delete branch** en GitHub para no dejar ramas viejas.
5. Sincronizá tu PC:
   ```powershell
   git checkout main
   git pull --ff-only origin main
   git fetch --prune origin
   git branch -d feat/nombre-corto
   ```

---

## 5. Publicar una nueva versión (Auto-Update)

El sistema de auto-update compara la versión instalada (leída desde los metadatos del paquete / `pyproject.toml`) contra el `manifest.json` publicado en **GitHub Releases**.

1. **Subí el número de versión** (en una rama `chore/release-0.2.0` → PR → merge a `main`):
   - `pyproject.toml` → `version = "0.2.0"`
   - `installer/trelew_deck.iss` → `#define MyAppVersion "0.2.0"`
2. **Con `main` ya actualizado**, creá y subí el tag semántico:
   ```powershell
   git checkout main
   git pull --ff-only origin main
   git tag -a v0.2.0 -m "Trelew Deck v0.2.0"
   git push origin v0.2.0
   ```
3. **GitHub Actions** (`.github/workflows/build.yml`) se encarga automáticamente de:
   - Correr los tests unitarios (`pytest -q tests/unit`).
   - Compilar `dist\TrelewDeck\` (`TrelewDeck.exe` + `updater.exe`).
   - Empaquetar `TrelewDeck-0.2.0.zip`.
   - Generar `SHA256SUMS.txt` y `manifest.json`.
   - Publicar el **GitHub Release `v0.2.0`** con esos 3 archivos adjuntos.
4. La próxima vez que un usuario abra **Trelew Deck**, la app consulta:
   ```text
   https://github.com/Szebastian/trelewdeckProduction/releases/latest/download/manifest.json
   ```
   Si la versión del `manifest.json` es mayor a la instalada, aparece el botón verde **`Actualizar 0.2.0`**.

> **Nota:** Para que el botón verde desaparezca después de actualizar, el número de versión dentro del `.zip` publicado debe coincidir con el del `manifest.json` (por eso es obligatorio subir `pyproject.toml` antes de crear el tag).

---

## Comandos útiles de diagnóstico

```powershell
git status                               # estado del working tree
git branch -avv                          # ramas locales y remotas
git log -n 5 --oneline --decorate        # últimos 5 commits
git ls-remote --heads --tags origin      # verificar qué está realmente en GitHub
git restore <archivo>                    # descartar cambios locales no commiteados
```
