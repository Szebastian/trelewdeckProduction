"""Drag-and-drop en Windows (tkinterdnd2, opcional) y parser de rutas.

`parse_drop_paths` es puro y testeable: resuelve el formato de Windows
`{C:\\ruta con espacios} C:\\otra.mp3` a tuplas de `Path`.
"""
from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from typing import Final, Protocol, cast

try:
    import tkinterdnd2
except ImportError:
    tkinterdnd2 = None

_DROP_HANDLER: Final = "<<Drop>>"
_DROP_ENTER_HANDLER: Final = "<<DropEnter>>"
_DROP_POSITION_HANDLER: Final = "<<DropPosition>>"
_OPEN_BRACE: Final = "{"
_CLOSE_BRACE: Final = "}"
_QUOTE: Final = '"'


class _DropEvent(Protocol):
    data: object


def dnd_available() -> bool:
    return tkinterdnd2 is not None


def create_root() -> tk.Tk:
    """Raiz de la UI; con DnD si el addon esta instalado."""
    if tkinterdnd2 is not None:
        return cast(tk.Tk, tkinterdnd2.TkinterDnD.Tk())
    return tk.Tk()


def enable_drop(widget: object, callback: Callable[[tuple[Path, ...]], None]) -> bool:
    """Registra `widget` para recibir archivos; False si DnD no esta disponible."""
    if tkinterdnd2 is None:
        return False
    register = getattr(widget, "drop_target_register", None)
    binder = getattr(widget, "dnd_bind", None)
    if register is None or binder is None:
        return False
    register(tkinterdnd2.DND_FILES)
    action = tkinterdnd2.COPY
    binder(_DROP_ENTER_HANDLER, lambda _event: action)
    binder(_DROP_POSITION_HANDLER, lambda _event: action)
    binder(
        _DROP_HANDLER,
        lambda event: _handle_drop(event, callback, action),
    )
    return True


def _handle_drop(
    event: _DropEvent, callback: Callable[[tuple[Path, ...]], None], action: str
) -> str:
    callback(parse_drop_paths(str(event.data)))
    return action


def parse_drop_paths(data: str) -> tuple[Path, ...]:
    """Parsea el payload de un drop de Windows a rutas absolutas."""
    tokens: list[str] = []
    current: list[str] = []
    stack: list[str] = []
    
    i = 0
    while i < len(data):
        char = data[i]
        
        if not stack:
            if char in (_OPEN_BRACE, _QUOTE):
                stack.append(_CLOSE_BRACE if char == _OPEN_BRACE else _QUOTE)
            elif char.isspace():
                if current:
                    tokens.append("".join(current))
                    current = []
            else:
                current.append(char)
        else:
            if char == stack[-1]:
                stack.pop()
                # En Tcl, el cierre de un grupo suele terminar el token si no hay nesting
                if not stack:
                    tokens.append("".join(current))
                    current = []
            else:
                # Soporte para nesting basico (llaves dentro de llaves)
                if char == _OPEN_BRACE and stack[-1] == _CLOSE_BRACE:
                    stack.append(_CLOSE_BRACE)
                current.append(char)
        i += 1
        
    if current:
        tokens.append("".join(current))
        
    return tuple(Path(token.strip()) for token in tokens if token.strip())
