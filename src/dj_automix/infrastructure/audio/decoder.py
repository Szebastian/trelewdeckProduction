"""Contrato de decodificacion PCM (adaptador interno de infraestructura)."""
from __future__ import annotations

from pathlib import Path
from typing import Protocol

import numpy as np
import numpy.typing as npt


class PcmDecoder(Protocol):
    """Decodifica un archivo de audio a PCM estereo float32."""

    def decode(self, path: Path, sample_rate: int) -> npt.NDArray[np.float32]:
        """Devuelve un arreglo con forma (muestras, 2) en [-1, 1]."""
        ...
