from __future__ import annotations

import importlib
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

from dj_automix.interfaces import gui_runtime


def test_ui_relaunches_with_project_python_when_audio_dependency_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_root = tmp_path
    pythonw = project_root / ".venv" / "Scripts" / "pythonw.exe"
    pythonw.parent.mkdir(parents=True)
    pythonw.touch()
    cli_file = project_root / "src" / "dj_automix" / "interfaces" / "cli.py"
    cli_file.parent.mkdir(parents=True)
    cli_file.touch()
    popen = Mock()

    def missing_sounddevice(_name: str) -> None:
        raise ModuleNotFoundError("sounddevice")

    monkeypatch.setattr(gui_runtime, "__file__", str(cli_file))
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(importlib, "import_module", missing_sounddevice)
    monkeypatch.setattr(subprocess, "Popen", popen)

    assert gui_runtime.start_local_gui_if_needed()

    args = popen.call_args.args[0]
    assert args == [str(pythonw), "-m", "dj_automix.interfaces.gui"]
    assert popen.call_args.kwargs["cwd"] == project_root


def test_ui_relaunches_with_project_python_when_webview_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_root = tmp_path
    pythonw = project_root / ".venv" / "Scripts" / "pythonw.exe"
    pythonw.parent.mkdir(parents=True)
    pythonw.touch()
    cli_file = project_root / "src" / "dj_automix" / "interfaces" / "cli.py"
    cli_file.parent.mkdir(parents=True)
    cli_file.touch()
    popen = Mock()

    def missing_webview(name: str) -> object:
        if name == "webview":
            raise ModuleNotFoundError("webview")
        return object()

    monkeypatch.setattr(gui_runtime, "__file__", str(cli_file))
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(importlib, "import_module", missing_webview)
    monkeypatch.setattr(subprocess, "Popen", popen)

    assert gui_runtime.start_local_gui_if_needed()
    assert popen.call_args.args[0] == [
        str(pythonw),
        "-m",
        "dj_automix.interfaces.gui",
    ]
