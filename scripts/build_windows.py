"""Build empaquetado de Windows (--onedir --windowed) para TrelewDeck.exe y updater.exe."""
from __future__ import annotations

import os
import shutil
import sqlite3
import sys
from pathlib import Path

import PyInstaller.__main__
from PIL import Image

APP_NAME = "TrelewDeck"
UPDATER_NAME = "updater"


def _ensure_icon(project_root: Path) -> Path | None:
    icon_path = project_root / "icon.ico"
    if icon_path.is_file():
        return icon_path
    splash_path = project_root / "splash.png"
    if not splash_path.is_file():
        return None
    img = Image.open(splash_path)
    size = min(img.size)
    left = (img.width - size) // 2
    top = (img.height - size) // 2
    img.crop((left, top, left + size, top + size)).save(
        icon_path,
        format="ICO",
        sizes=[(256, 256), (128, 128), (64, 64), (32, 32)],
    )
    return icon_path


def _clean_db_if_requested(project_root: Path) -> None:
    if "--clean-db" not in sys.argv:
        return
    db_file = project_root / "data" / "store.sqlite"
    if not db_file.is_file():
        return
    with sqlite3.connect(str(db_file)) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS plan (id INTEGER)")
        conn.execute("CREATE TABLE IF NOT EXISTS tracks (path TEXT)")
        conn.execute("DELETE FROM plan")
        conn.execute("DELETE FROM tracks")
        conn.commit()


def build() -> None:
    project_root = Path(__file__).resolve().parents[1]
    os.chdir(project_root)

    for folder in ("build", "dist"):
        path = project_root / folder
        if path.exists():
            shutil.rmtree(path)

    icon_path = _ensure_icon(project_root)
    _clean_db_if_requested(project_root)

    web_assets = (
        f"{project_root}/src/dj_automix/infrastructure/ui/web;"
        "dj_automix/infrastructure/ui/web"
    )
    icon_arg = [f"--icon={icon_path}"] if icon_path is not None else []

    # Tcl/Tk 9 (Python 3.15): los scripts de Tk quedan sueltos en tcl/tk9.0 y
    # PyInstaller no los copia. Sin ellos messagebox.showerror no puede abrir el
    # diálogo de error crítico al arrancar.
    tk_data_dir = Path(sys.base_prefix) / "tcl" / "tk9.0"
    tk_arg = [f"--add-data={tk_data_dir};_tk_data"] if tk_data_dir.is_dir() else []

    # 1. Build principal: TrelewDeck.exe (--onedir --windowed, sin --splash Tcl/Tk)
    app_args = [
        f"--name={APP_NAME}",
        "--onedir",
        "--windowed",
        "--noconfirm",
        "--clean",
        *icon_arg,
        f"--add-data={web_assets}",
        *tk_arg,
        "--collect-all=dj_automix",
        "--collect-all=webview",
        "--collect-submodules=webview",
        "--collect-all=mido",
        "--collect-all=rtmidi",
        "--copy-metadata=pywebview",
        "--hidden-import=webview.platforms.winforms",
        "--hidden-import=clr",
        "--hidden-import=mido.backends.rtmidi",
        "--paths=src",
        str(project_root / "launcher.py"),
    ]
    PyInstaller.__main__.run(app_args)

    # 2. Build helper: updater.exe (--onefile --windowed para ser 100% autónomo)
    updater_args = [
        f"--name={UPDATER_NAME}",
        "--onefile",
        "--windowed",
        "--noconfirm",
        "--clean",
        *icon_arg,
        "--paths=src",
        str(project_root / "updater_entry.py"),
    ]
    PyInstaller.__main__.run(updater_args)

    # Copiar updater.exe junto a TrelewDeck.exe (se ejecuta desde updates/ al aplicar)
    dist_app = project_root / "dist" / APP_NAME
    updater_exe = project_root / "dist" / f"{UPDATER_NAME}.exe"
    if updater_exe.is_file() and dist_app.is_dir():
        shutil.copy2(updater_exe, dist_app / f"{UPDATER_NAME}.exe")

    print(f"\nBuild completado en: {dist_app}")
    print(f"Helper updater en:   {updater_exe}")


if __name__ == "__main__":
    build()
