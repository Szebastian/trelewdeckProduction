"""Punto de entrada gráfico para iniciar dj_automix sin consola."""
from __future__ import annotations

import sqlite3
from tkinter import messagebox

from ..domain.models import DomainError, MixerConfig
from .gui_runtime import start_local_gui_if_needed


def _check_ffmpeg() -> None:
    import shutil
    if not shutil.which("ffmpeg"):
        raise OSError(
            "FFmpeg no encontrado en el sistema.\n"
            "Es necesario para decodificar audio.\n"
            "Instálalo con: winget install Gyan.FFmpeg"
        )

def setup_emergency_logging() -> str:
    import os
    from pathlib import Path
    log_path = Path(os.environ.get("APPDATA", ".")) / "dj_automix" / "dj_automix_boot.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    return str(log_path)

def main() -> None:
    log_file = setup_emergency_logging()
    with open(log_file, "a", encoding="utf-8") as f:
        import datetime
        f.write(f"\n--- Boot Attempt: {datetime.datetime.now()} ---\n")
        if start_local_gui_if_needed():
            f.write("Relanzando via gui_runtime...\n")
            return
        try:
            f.write("Verificando FFmpeg...\n")
            _check_ffmpeg()
            f.write("Cargando MixerConfig y UI...\n")
            from ..domain.models import MixerConfig
            from ..infrastructure.ui.web_app import run_ui
            
            run_ui(MixerConfig())
        except Exception as exc:
            import traceback
            err = traceback.format_exc()
            f.write(f"ERROR FATAL:\n{err}\n")
            messagebox.showerror("Error Crítico", f"El programa no pudo iniciar.\nSe ha guardado un log en:\n{log_file}\n\nError: {exc}")


if __name__ == "__main__":
    main()
