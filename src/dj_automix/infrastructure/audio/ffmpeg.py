"""Decoder FFmpeg: verificacion explicita y decodificacion por pipe.

Compatible con Windows: sin shell, rutas con espacios/UTF-8 via lista de
argumentos (`subprocess` con lista no pasa por cmd.exe).
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Final

import numpy as np
import numpy.typing as npt

from ...domain.models import DomainError, InvalidAnalysisError

_FFMPEG_BINARY: Final = "ffmpeg"
_VERSION_ARGS: Final = ("-version",)
_VERSION_TIMEOUT_SEC: Final = 15
_DECODE_TIMEOUT_SEC: Final = 600
_STDERR_LIMIT_CHARS: Final = 500
_INSTALL_HINT: Final = "FFmpeg no se encuentra en el PATH. Instalar con: winget install Gyan.FFmpeg"
_CREATE_NO_WINDOW: Final = 0x08000000  # CREATE_NO_WINDOW flag para Windows


class FFmpegUnavailableError(DomainError):
    """FFmpeg no esta instalado o no responde."""


class AudioDecodeError(DomainError):
    """FFmpeg no pudo decodificar el archivo solicitado."""


class FFmpegDecoder:
    """PcmDecoder respaldado por el binario `ffmpeg` del sistema."""

    def __init__(self, binary: str | None = None) -> None:
        self._binary = binary if binary is not None else _which_or_default()

    def ensure_available(self) -> None:
        """Verifica FFmpeg antes de cualquier decodificacion."""
        try:
            result = subprocess.run(  # noqa: S603 - lista fija, sin shell
                [self._binary, *_VERSION_ARGS],
                capture_output=True,
                check=False,
                timeout=_VERSION_TIMEOUT_SEC,
                creationflags=_CREATE_NO_WINDOW if subprocess.os.name == "nt" else 0,
            )
        except FileNotFoundError as exc:
            raise FFmpegUnavailableError(_INSTALL_HINT) from exc
        except subprocess.TimeoutExpired as exc:
            raise FFmpegUnavailableError("FFmpeg no responde al ejecutar -version") from exc
        if result.returncode != 0:
            raise FFmpegUnavailableError("FFmpeg devolvio un error al ejecutar -version")

    def decode(self, path: Path, sample_rate: int) -> npt.NDArray[np.float32]:
        self.ensure_available()
        if not path.is_file():
            raise InvalidAnalysisError(f"archivo de audio inexistente: {path}")
        stdout = self._run_decode(path, sample_rate)
        samples = np.frombuffer(stdout, dtype="<f4")
        if samples.size == 0:
            raise AudioDecodeError(f"FFmpeg no produjo audio para {path.name}")
        usable = samples[: samples.size - (samples.size % 2)]
        return usable.reshape(-1, 2).copy()

    def _run_decode(self, path: Path, sample_rate: int) -> bytes:
        command = [
            self._binary,
            "-v",
            "error",
            "-i",
            str(path),
            "-f",
            "f32le",
            "-ac",
            "2",
            "-ar",
            str(sample_rate),
            "pipe:1",
        ]
        try:
            result = subprocess.run(  # noqa: S603 - lista fija, sin shell
                command,
                capture_output=True,
                check=False,
                timeout=_DECODE_TIMEOUT_SEC,
                creationflags=_CREATE_NO_WINDOW if subprocess.os.name == "nt" else 0,
            )
        except subprocess.TimeoutExpired as exc:
            raise AudioDecodeError(f"timeout al decodificar {path.name}") from exc
        if result.returncode != 0:
            detail = result.stderr.decode("utf-8", errors="replace").strip()
            raise AudioDecodeError(
                f"no se pudo decodificar {path.name}: {detail[:_STDERR_LIMIT_CHARS]}"
            )
        return result.stdout


def _which_or_default() -> str:
    return shutil.which(_FFMPEG_BINARY) or _FFMPEG_BINARY
