"""Persistencia de perfiles de mapeo MIDI USB en `profiles/*.json`."""
from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path

from dj_automix.domain.models import (
    DEFAULT_KEYBOARD_BINDINGS,
    DomainError,
    KeyboardBinding,
    MidiMapping,
    MidiMappingEntry,
    MidiMarker,
    MidiParam,
    MidiProfile,
)

_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._ -]+")


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def sanitize_profile_name(name: str) -> str:
    cleaned = _SAFE_NAME_RE.sub("", name.strip()).strip(" .")
    if not cleaned:
        raise DomainError("el nombre del perfil MIDI no es válido")
    return cleaned[:64]


def profile_to_dict(profile: MidiProfile) -> dict[str, object]:
    entries: list[dict[str, object]] = []
    for entry in profile.mapping.entries:
        entries.append(
            {
                "channel": entry.channel,
                "control": entry.control,
                "param": entry.param.value if entry.param is not None else None,
                "marker": entry.marker.value if entry.marker is not None else None,
                "msg_type": entry.msg_type,
                "inverted": entry.inverted,
                "deadzone": round(entry.deadzone, 4),
                "detent_center": entry.detent_center,
            }
        )
    kb_items: list[dict[str, object]] = [
        {
            "command": kb.command,
            "action": kb.action,
            "key": kb.key,
            "marker": kb.marker,
        }
        for kb in profile.keyboard_bindings
    ]
    return {
        "schema_version": 2,
        "name": profile.name,
        "device_name": profile.device_name,
        "updated_at": profile.updated_at or _utc_now_iso(),
        "entries": entries,
        "keyboard_bindings": kb_items,
    }


def profile_from_dict(data: dict[str, object], *, fallback_name: str = "Perfil") -> MidiProfile:
    raw_name = str(data.get("name") or fallback_name)
    name = sanitize_profile_name(raw_name)
    device_name = str(data.get("device_name") or "")
    updated_at = str(data.get("updated_at") or "")
    raw_entries = data.get("entries")
    entries: list[MidiMappingEntry] = []
    if isinstance(raw_entries, list):
        for item in raw_entries:
            if not isinstance(item, dict):
                continue
            raw_param = item.get("param")
            raw_marker = item.get("marker")
            try:
                param = MidiParam(str(raw_param)) if raw_param is not None else None
                marker = MidiMarker(str(raw_marker)) if raw_marker is not None else None
                if param is None and marker is None:
                    continue
                entries.append(
                    MidiMappingEntry(
                        channel=int(item["channel"]),
                        control=int(item["control"]),
                        param=param,
                        marker=marker,
                        msg_type=str(item.get("msg_type") or ("note" if marker else "cc")),
                        inverted=bool(item.get("inverted", False)),
                        deadzone=float(item.get("deadzone", 0.0)),
                        detent_center=bool(item.get("detent_center", False)),
                    )
                )
            except (KeyError, ValueError, TypeError):
                continue
    raw_kb = data.get("keyboard_bindings")
    kb_list: list[KeyboardBinding] = []
    if isinstance(raw_kb, list):
        for item in raw_kb:
            if not isinstance(item, dict):
                continue
            cmd = str(item.get("command") or "").strip()
            action = str(item.get("action") or "").strip()
            key = str(item.get("key") or "").strip()
            raw_m = item.get("marker")
            marker_str = str(raw_m) if raw_m is not None else None
            if cmd and action and key:
                kb_list.append(KeyboardBinding(cmd, action, key, marker=marker_str))
    kb_tuple = tuple(kb_list) if kb_list else DEFAULT_KEYBOARD_BINDINGS
    return MidiProfile(
        name=name,
        mapping=MidiMapping(tuple(entries)),
        device_name=device_name,
        updated_at=updated_at,
        keyboard_bindings=kb_tuple,
    )


class JsonMidiProfileStore:
    """Gestiona perfiles de mapeo MIDI en `profiles/*.json` usando escritura atómica."""

    def __init__(self, directory: Path) -> None:
        self._dir = directory
        self._dir.mkdir(parents=True, exist_ok=True)

    @property
    def directory(self) -> Path:
        return self._dir

    def _path_for(self, name: str) -> Path:
        safe = sanitize_profile_name(name)
        return self._dir / f"{safe}.json"

    def list_profiles(self) -> tuple[MidiProfile, ...]:
        profiles: list[MidiProfile] = []
        for path in sorted(self._dir.glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    profiles.append(profile_from_dict(data, fallback_name=path.stem))
            except (OSError, json.JSONDecodeError, DomainError):
                continue
        return tuple(profiles)

    def load_profile(self, name: str) -> MidiProfile:
        path = self._path_for(name)
        if not path.is_file():
            raise DomainError(f"no existe el perfil MIDI '{name}'")
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise DomainError(f"no se pudo leer el perfil MIDI '{name}': {exc}") from exc
        if not isinstance(data, dict):
            raise DomainError(f"el perfil MIDI '{name}' tiene un formato inválido")
        return profile_from_dict(data, fallback_name=path.stem)

    def save_profile(self, profile: MidiProfile) -> Path:
        clean_name = sanitize_profile_name(profile.name)
        target = self._dir / f"{clean_name}.json"
        normalized = MidiProfile(
            name=clean_name,
            mapping=profile.mapping,
            device_name=profile.device_name,
            updated_at=_utc_now_iso(),
            keyboard_bindings=profile.keyboard_bindings,
        )
        tmp = target.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps(profile_to_dict(normalized), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        tmp.replace(target)
        return target

    def rename_profile(self, old_name: str, new_name: str) -> MidiProfile:
        profile = self.load_profile(old_name)
        old_path = self._path_for(old_name)
        renamed = MidiProfile(
            name=sanitize_profile_name(new_name),
            mapping=profile.mapping,
            device_name=profile.device_name,
            updated_at=_utc_now_iso(),
            keyboard_bindings=profile.keyboard_bindings,
        )
        self.save_profile(renamed)
        new_path = self._path_for(renamed.name)
        if old_path != new_path and old_path.is_file():
            old_path.unlink()
        return renamed

    def duplicate_profile(self, name: str, new_name: str) -> MidiProfile:
        source = self.load_profile(name)
        copy = MidiProfile(
            name=sanitize_profile_name(new_name),
            mapping=source.mapping,
            device_name=source.device_name,
            updated_at=_utc_now_iso(),
            keyboard_bindings=source.keyboard_bindings,
        )
        self.save_profile(copy)
        return copy

    def delete_profile(self, name: str) -> None:
        path = self._path_for(name)
        if path.is_file():
            path.unlink()

    def export_profile(self, name: str, destination: Path) -> Path:
        profile = self.load_profile(name)
        destination.parent.mkdir(parents=True, exist_ok=True)
        tmp = destination.with_suffix(destination.suffix + ".tmp")
        tmp.write_text(
            json.dumps(profile_to_dict(profile), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        tmp.replace(destination)
        return destination

    def import_profile(self, source: Path) -> MidiProfile:
        if not source.is_file():
            raise DomainError(f"no existe el archivo '{source}'")
        try:
            data = json.loads(source.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise DomainError(f"archivo de perfil MIDI inválido: {exc}") from exc
        if not isinstance(data, dict):
            raise DomainError("el perfil importado debe ser un objeto JSON")
        profile = profile_from_dict(data, fallback_name=source.stem)
        self.save_profile(profile)
        return profile
