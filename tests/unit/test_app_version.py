from __future__ import annotations

from importlib.metadata import PackageNotFoundError
from pathlib import Path

import pytest

from dj_automix.infrastructure import app_version
from dj_automix.infrastructure.app_version import resolve_app_version

_PYPROJECT_DJ_AUTOMIX = """
[project]
name = "dj-automix"
version = "1.2.3"
"""

_PYPROJECT_OTHER = """
[project]
name = "otro-paquete"
version = "9.9.9"
"""


def _raise_not_found(name: str) -> str:
    raise PackageNotFoundError(name)


def test_resolve_uses_package_metadata(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(app_version, "version", lambda _name: "9.9.9")
    assert resolve_app_version() == "9.9.9"


def test_resolve_falls_back_to_pyproject(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app_version, "version", _raise_not_found)
    (tmp_path / "pyproject.toml").write_text(_PYPROJECT_DJ_AUTOMIX, encoding="utf-8")
    monkeypatch.setattr(app_version, "__file__", str(tmp_path / "app_version.py"))
    assert resolve_app_version() == "1.2.3"


def test_resolve_ignores_pyproject_of_other_package(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app_version, "version", _raise_not_found)
    (tmp_path / "pyproject.toml").write_text(_PYPROJECT_OTHER, encoding="utf-8")
    monkeypatch.setattr(app_version, "__file__", str(tmp_path / "app_version.py"))
    assert resolve_app_version() == "0.1.0-dev"


def test_resolve_never_raises_when_nothing_available(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app_version, "version", _raise_not_found)
    monkeypatch.setattr(app_version, "__file__", str(tmp_path / "app_version.py"))
    assert resolve_app_version() == "0.1.0-dev"
