from __future__ import annotations

from pathlib import Path

from dj_automix.infrastructure.persistence.paths import (
    ENV_DATA_DIR,
    migrate_legacy_data_if_needed,
    resolve_data_dir,
    resolve_updates_dir,
)


def test_resolve_data_dir_env_override_wins(tmp_path: Path) -> None:
    custom = tmp_path / "custom_data"
    resolved = resolve_data_dir(
        env={ENV_DATA_DIR: str(custom), "LOCALAPPDATA": str(tmp_path / "local")},
        frozen=True,
        platform="win32",
    )
    assert resolved == custom


def test_resolve_data_dir_frozen_windows_uses_local_appdata(tmp_path: Path) -> None:
    local = tmp_path / "LocalAppData"
    resolved = resolve_data_dir(
        env={"LOCALAPPDATA": str(local)},
        frozen=True,
        platform="win32",
    )
    assert resolved == local / "TrelewDeck" / "data"


def test_resolve_data_dir_windows_dev_uses_legacy_repo_data_when_present(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    (repo / "data").mkdir(parents=True)
    local = tmp_path / "LocalAppData"
    assert (
        resolve_data_dir(
            env={"LOCALAPPDATA": str(local)},
            frozen=False,
            root=repo,
            platform="win32",
        )
        == repo / "data"
    )
    # Sin repo/data cae a %LocalAppData%\TrelewDeck\data
    empty_repo = tmp_path / "empty_repo"
    empty_repo.mkdir()
    assert (
        resolve_data_dir(
            env={"LOCALAPPDATA": str(local)},
            frozen=False,
            root=empty_repo,
            platform="win32",
        )
        == local / "TrelewDeck" / "data"
    )


def test_resolve_updates_dir_windows(tmp_path: Path) -> None:
    local = tmp_path / "LocalAppData"
    assert (
        resolve_updates_dir(env={"LOCALAPPDATA": str(local)})
        == local / "TrelewDeck" / "updates"
    )


def test_migrate_legacy_data_is_copy_only_and_idempotent(tmp_path: Path) -> None:
    legacy = tmp_path / "legacy_data"
    (legacy / "profiles").mkdir(parents=True)
    (legacy / "sessions").mkdir(parents=True)
    (legacy / "store.sqlite").write_bytes(b"sqlite-legacy")
    (legacy / "profiles" / "ddj.json").write_text("{}", encoding="utf-8")
    (legacy / "sessions" / "s1.jsonl").write_text("{}\n", encoding="utf-8")

    target = tmp_path / "target_data"
    first = migrate_legacy_data_if_needed(target, (legacy,))
    assert "store.sqlite" in first
    assert "profiles/ddj.json" in first
    assert "sessions/s1.jsonl" in first
    # Originales intactos
    assert (legacy / "store.sqlite").is_file()

    # No sobrescribe archivos ya existentes en target
    (target / "store.sqlite").write_bytes(b"sqlite-newer")
    second = migrate_legacy_data_if_needed(target, (legacy,))
    assert second == ()
    assert (target / "store.sqlite").read_bytes() == b"sqlite-newer"
