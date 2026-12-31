"""Helper `updater.exe`: espera al PID, aplica swap atómico y hace rollback si falla."""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
import zipfile
from collections.abc import Callable
from pathlib import Path

from .manifest import UpdateVerificationError, verify_file_sha256


def is_pid_running(pid: int) -> bool:
    """Comprueba si un proceso sigue activo sin matar ni bloquear."""
    if pid <= 0:
        return False
    if sys.platform != "win32":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        process_query_limited = 0x1000
        handle = kernel32.OpenProcess(process_query_limited, False, pid)
        if not handle:
            return False
        try:
            exit_code = ctypes.c_ulong(0)
            if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return int(exit_code.value) == 259  # STILL_ACTIVE
            return False
        finally:
            kernel32.CloseHandle(handle)
    except OSError:
        return False


def wait_for_pid_exit(
    pid: int,
    *,
    timeout_sec: float = 20.0,
    poll_interval_sec: float = 0.2,
    running_check: Callable[[int], bool] = is_pid_running,
) -> bool:
    """Espera hasta que el proceso `pid` finalice."""
    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if not running_check(pid):
            return True
        time.sleep(poll_interval_sec)
    return not running_check(pid)


def _extract_package(package_path: Path, staging_dir: Path) -> Path:
    if staging_dir.exists():
        shutil.rmtree(staging_dir)
    staging_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(package_path, "r") as zf:
        zf.extractall(staging_dir)
    entries = list(staging_dir.iterdir())
    if len(entries) == 1 and entries[0].is_dir():
        return entries[0]
    return staging_dir


def _copy_tree_contents(src_dir: Path, dst_dir: Path) -> None:
    dst_dir.mkdir(parents=True, exist_ok=True)
    for item in src_dir.iterdir():
        target = dst_dir / item.name
        if item.is_dir():
            if target.exists():
                shutil.rmtree(target)
            shutil.copytree(item, target)
        else:
            shutil.copy2(item, target)


def _default_launch_and_verify(exe_path: Path, health_wait_sec: float = 2.0) -> bool:
    if not exe_path.is_file():
        return False
    try:
        proc = subprocess.Popen([str(exe_path)], cwd=str(exe_path.parent))
    except OSError:
        return False
    time.sleep(health_wait_sec)
    return proc.poll() is None


def apply_update_with_rollback(
    *,
    package_path: Path,
    expected_sha256: str,
    app_dir: Path,
    executable_name: str = "TrelewDeck.exe",
    parent_pid: int = 0,
    updates_root: Path | None = None,
    running_check: Callable[[int], bool] = is_pid_running,
    launcher: Callable[[Path], bool] = _default_launch_and_verify,
) -> bool:
    """Verifica SHA-256, espera al PID, respalda, hace swap y revierte si falla el arranque.

    Nunca toca `%LocalAppData%\\TrelewDeck\\data\\`.
    """
    if not verify_file_sha256(package_path, expected_sha256):
        raise UpdateVerificationError("SHA-256 del paquete de actualización inválido.")

    if parent_pid > 0 and not wait_for_pid_exit(
        parent_pid, running_check=running_check
    ):
        raise TimeoutError(f"El proceso padre (PID {parent_pid}) no cerró a tiempo.")

    work_root = updates_root if updates_root is not None else package_path.parent
    staging_dir = work_root / "_staging"
    backup_dir = work_root / "_rollback_backup"

    payload_dir = _extract_package(package_path, staging_dir)

    if backup_dir.exists():
        shutil.rmtree(backup_dir)
    backup_dir.mkdir(parents=True, exist_ok=True)
    if app_dir.is_dir():
        _copy_tree_contents(app_dir, backup_dir)

    try:
        if app_dir.exists():
            shutil.rmtree(app_dir)
        _copy_tree_contents(payload_dir, app_dir)
        exe_path = app_dir / executable_name
        healthy = launcher(exe_path)
        if not healthy:
            raise RuntimeError("El nuevo ejecutable no superó la comprobación de arranque.")
        return True
    except Exception:
        # Rollback automático hacia el respaldo previo
        if app_dir.exists():
            shutil.rmtree(app_dir)
        _copy_tree_contents(backup_dir, app_dir)
        return False
    finally:
        if staging_dir.exists():
            shutil.rmtree(staging_dir, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Actualizador automático de Trelew Deck")
    parser.add_argument("--package", required=True, type=Path)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--app-dir", required=True, type=Path)
    parser.add_argument("--exe", default="TrelewDeck.exe")
    parser.add_argument("--pid", type=int, default=0)
    args = parser.parse_args(argv)
    ok = apply_update_with_rollback(
        package_path=args.package,
        expected_sha256=args.sha256,
        app_dir=args.app_dir,
        executable_name=args.exe,
        parent_pid=args.pid,
    )
    return 0 if ok else 1
