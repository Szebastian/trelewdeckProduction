"""Auto-updater con verificación SHA-256, bloqueo de mezcla y rollback."""
from __future__ import annotations

from .manifest import (
    UpdateBlockedError,
    UpdateManifest,
    UpdateVerificationError,
    check_update_allowed,
    compute_file_sha256,
    is_newer_version,
    parse_manifest,
    verify_file_sha256,
)

__all__ = [
    "UpdateBlockedError",
    "UpdateManifest",
    "UpdateVerificationError",
    "check_update_allowed",
    "compute_file_sha256",
    "is_newer_version",
    "parse_manifest",
    "verify_file_sha256",
]
