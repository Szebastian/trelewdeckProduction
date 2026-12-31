"""Punto de entrada de `updater.exe` para empaquetado con PyInstaller."""
from __future__ import annotations

import sys

from dj_automix.infrastructure.updater.updater_helper import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
