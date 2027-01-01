"""Caso de uso: renombrar el set actual (metadato persistido)."""
from __future__ import annotations

from typing import Final

from ..domain.models import DomainError
from ..domain.ports import MetaRepository

SET_NAME_KEY: Final = "set_name"
DEFAULT_SET_NAME: Final = "Set actual"
MAX_SET_NAME_LENGTH: Final = 64


class RenameSet:
    """Valida y guarda el nombre del set; nunca toca el plan ni el audio."""

    def __init__(self, meta: MetaRepository) -> None:
        self._meta = meta

    @staticmethod
    def _normalize(name: object) -> str | None:
        if not isinstance(name, str):
            return None
        value = " ".join(name.split())
        if not value or len(value) > MAX_SET_NAME_LENGTH:
            return None
        return value

    def clean(self, name: object) -> str:
        """Devuelve el nombre ya normalizado o lanza DomainError."""
        value = self._normalize(name)
        if value is None:
            raise DomainError(
                f"el nombre del set debe tener de 1 a {MAX_SET_NAME_LENGTH} caracteres"
            )
        return value

    def execute(self, name: object) -> str:
        """Valida `name` y lo persiste; devuelve el valor guardado."""
        value = self.clean(name)
        self._meta.set(SET_NAME_KEY, value)
        return value

    def current(self) -> str:
        """Nombre vigente o el por defecto si falta o es inválido."""
        return self._normalize(self._meta.get(SET_NAME_KEY)) or DEFAULT_SET_NAME
