from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from dj_automix.infrastructure.updater import (
    UpdateBlockedError,
    UpdateVerificationError,
    check_update_allowed,
    compute_file_sha256,
    is_newer_version,
    parse_manifest,
    verify_file_sha256,
)
from dj_automix.infrastructure.updater.updater_helper import apply_update_with_rollback


def _make_update_zip(zip_path: Path, version_text: str) -> str:
    with zipfile.ZipFile(zip_path, "w") as zf:
        zf.writestr("TrelewDeck/TrelewDeck.exe", version_text)
        zf.writestr("TrelewDeck/version.txt", version_text)
    return compute_file_sha256(zip_path)


def test_manifest_parse_and_version_comparison() -> None:
    sha = "a" * 64
    manifest = parse_manifest(
        {
            "version": "0.2.0",
            "url": "https://example.com/TrelewDeck-0.2.0.zip",
            "sha256": sha.upper(),
            "schema_version": 6,
        }
    )
    assert manifest.version == "0.2.0"
    assert manifest.sha256 == sha
    assert manifest.schema_version == 6
    assert is_newer_version("0.2.0", "0.1.0") is True
    assert is_newer_version("0.1.0", "0.1.0") is False
    assert is_newer_version("0.0.9", "0.1.0") is False

    with pytest.raises(UpdateVerificationError):
        parse_manifest(
            {
                "version": "0.2.0",
                "url": "https://example.com/bad.zip",
                "sha256": "not-a-sha",
                "schema_version": 6,
            }
        )


def test_sha256_verification_and_update_blocking(tmp_path: Path) -> None:
    pkg = tmp_path / "pkg.zip"
    good_sha = _make_update_zip(pkg, "v0.2.0")
    assert verify_file_sha256(pkg, good_sha) is True
    assert verify_file_sha256(pkg, "0" * 64) is False
    assert verify_file_sha256(tmp_path / "missing.zip", good_sha) is False

    # Bloqueo cuando hay mezcla o grabación activa
    check_update_allowed(mixing_active=False, recording_active=False)
    with pytest.raises(UpdateBlockedError):
        check_update_allowed(mixing_active=True, recording_active=False)
    with pytest.raises(UpdateBlockedError):
        check_update_allowed(mixing_active=False, recording_active=True)
    with pytest.raises(UpdateBlockedError):
        check_update_allowed(mixing_active=True, recording_active=True)


def test_apply_update_success_and_rollback_on_failure(tmp_path: Path) -> None:
    app_dir = tmp_path / "Programs" / "TrelewDeck"
    app_dir.mkdir(parents=True)
    (app_dir / "TrelewDeck.exe").write_text("v0.1.0", encoding="utf-8")
    (app_dir / "version.txt").write_text("v0.1.0", encoding="utf-8")

    pkg = tmp_path / "updates" / "TrelewDeck-0.2.0.zip"
    pkg.parent.mkdir(parents=True)
    good_sha = _make_update_zip(pkg, "v0.2.0")

    # 1. SHA-256 inválido no toca app_dir
    with pytest.raises(UpdateVerificationError):
        apply_update_with_rollback(
            package_path=pkg,
            expected_sha256="f" * 64,
            app_dir=app_dir,
            running_check=lambda _pid: False,
            launcher=lambda _exe: True,
        )
    assert (app_dir / "version.txt").read_text(encoding="utf-8") == "v0.1.0"

    # 2. Fallo de arranque -> rollback automático restaura v0.1.0
    ok_fail = apply_update_with_rollback(
        package_path=pkg,
        expected_sha256=good_sha,
        app_dir=app_dir,
        parent_pid=1234,
        running_check=lambda _pid: False,
        launcher=lambda _exe: False,
    )
    assert ok_fail is False
    assert (app_dir / "version.txt").read_text(encoding="utf-8") == "v0.1.0"

    # 3. Arranque sano -> deja instalada v0.2.0
    ok_win = apply_update_with_rollback(
        package_path=pkg,
        expected_sha256=good_sha,
        app_dir=app_dir,
        parent_pid=1234,
        running_check=lambda _pid: False,
        launcher=lambda _exe: True,
    )
    assert ok_win is True
    assert (app_dir / "version.txt").read_text(encoding="utf-8") == "v0.2.0"
