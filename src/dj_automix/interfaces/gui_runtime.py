"""Selecciona el entorno local de Windows para ejecutar la interfaz."""
from __future__ import annotations

import importlib
import subprocess
import sys
from pathlib import Path


def start_local_gui_if_needed() -> bool:
    # Si estamos en un ejecutable congelado (PyInstaller), no intentamos relanzar.
    if getattr(sys, "frozen", False):
        return False
    if sys.platform != "win32" or _can_import_ui_dependencies():
        return False
    project_root = Path(__file__).resolve().parents[3]
    pythonw = project_root / ".venv" / "Scripts" / "pythonw.exe"
    if not pythonw.is_file() or Path(sys.executable).resolve() == pythonw.resolve():
        return False
    subprocess.Popen(
        [str(pythonw), "-m", "dj_automix.interfaces.gui"],
        cwd=project_root,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return True


def _can_import_ui_dependencies() -> bool:
    for module_name in ("sounddevice", "webview"):
        try:
            importlib.import_module(module_name)
        except (ImportError, OSError):
            return False
    return True
