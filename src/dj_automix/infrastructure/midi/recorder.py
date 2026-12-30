from __future__ import annotations

import json
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import TextIO

from dj_automix.domain.models import MidiEvent, MidiMarker, MidiParam, MidiSessionMeta
from dj_automix.domain.ports import MidiRecorder


def _meta_path_for(session_path: Path) -> Path:
    return session_path.with_suffix(".meta.json")


class JsonlMidiRecorder(MidiRecorder):
    """Grabador que persiste eventos MIDI en formato JSONL + sidecar `.meta.json`."""

    def __init__(self) -> None:
        self._file: TextIO | None = None
        self._output_path: Path | None = None
        self._event_count = 0
        self._first_ts_ms: int | None = None
        self._last_ts_ms: int | None = None
        self._markers: list[str] = []
        self._meta_base: dict[str, object] = {}

    @property
    def is_recording(self) -> bool:
        return self._file is not None

    @property
    def event_count(self) -> int:
        return self._event_count

    @property
    def current_path(self) -> Path | None:
        return self._output_path

    def start(self, output_path: Path) -> None:
        self.start_with_meta(output_path)

    def start_with_meta(
        self,
        output_path: Path,
        *,
        name: str = "",
        track_pair_hash: str = "",
        track_a_name: str = "",
        track_b_name: str = "",
        track_a_hash: str = "",
        track_b_hash: str = "",
    ) -> None:
        self.stop()
        output_path.parent.mkdir(parents=True, exist_ok=True)
        self._output_path = output_path
        self._event_count = 0
        self._first_ts_ms = None
        self._last_ts_ms = None
        self._markers = []
        self._meta_base = {
            "session_id": output_path.stem,
            "name": name or output_path.stem,
            "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "track_pair_hash": track_pair_hash,
            "track_a_name": track_a_name,
            "track_b_name": track_b_name,
            "track_a_hash": track_a_hash,
            "track_b_hash": track_b_hash,
            "is_reference": False,
        }
        self._file = output_path.open("a", encoding="utf-8")

    def record(self, event: MidiEvent) -> None:
        if self._file is None:
            return

        data = asdict(event)
        if data["param"] is not None:
            data["param"] = data["param"].value
        if data["marker"] is not None:
            data["marker"] = data["marker"].value
            self._markers.append(str(data["marker"]))

        if self._first_ts_ms is None:
            self._first_ts_ms = event.timestamp_ms
        self._last_ts_ms = event.timestamp_ms
        self._event_count += 1

        self._file.write(json.dumps(data, ensure_ascii=False) + "\n")
        self._file.flush()

    def stop(self) -> None:
        if self._file is not None:
            self._file.close()
            self._file = None
        if self._output_path is not None and self._meta_base:
            duration_sec = 0.0
            if self._first_ts_ms is not None and self._last_ts_ms is not None:
                duration_sec = max(0.0, (self._last_ts_ms - self._first_ts_ms) / 1000.0)
            payload = {
                **self._meta_base,
                "event_count": self._event_count,
                "duration_sec": round(duration_sec, 2),
                "markers": list(self._markers),
            }
            meta_path = _meta_path_for(self._output_path)
            tmp = meta_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
            tmp.replace(meta_path)
        self._output_path = None
        self._meta_base = {}

    def load_session(self, path: Path) -> tuple[MidiEvent, ...]:
        if not path.exists():
            return ()

        events: list[MidiEvent] = []
        with path.open(encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    data = json.loads(line)
                    if data.get("param") is not None:
                        data["param"] = MidiParam(data["param"])
                    if data.get("marker") is not None:
                        data["marker"] = MidiMarker(data["marker"])
                    if data.get("source") is None:
                        data["source"] = "midi"
                    if data.get("command") is None:
                        data["command"] = ""
                    events.append(MidiEvent(**data))
                except (json.JSONDecodeError, ValueError, TypeError):
                    continue

        return tuple(events)


def read_session_meta(
    session_path: Path,
    *,
    available_track_hashes: set[str] | None = None,
) -> MidiSessionMeta:
    """Lee metadatos `.meta.json` (o los reconstruye desde `.jsonl` si falta el sidecar)."""
    meta_path = _meta_path_for(session_path)
    raw: dict[str, object] = {}
    if meta_path.is_file():
        try:
            loaded = json.loads(meta_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                raw = loaded
        except (OSError, json.JSONDecodeError):
            raw = {}

    track_a_hash = str(raw.get("track_a_hash") or "")
    track_b_hash = str(raw.get("track_b_hash") or "")
    missing = False
    if available_track_hashes is not None and (
        (track_a_hash and track_a_hash not in available_track_hashes)
        or (track_b_hash and track_b_hash not in available_track_hashes)
    ):
        missing = True
    raw_count = raw.get("event_count")
    event_count = int(raw_count) if isinstance(raw_count, (int, float, str)) else 0
    raw_duration = raw.get("duration_sec")
    duration_sec = float(raw_duration) if isinstance(raw_duration, (int, float, str)) else 0.0
    markers_raw = raw.get("markers")
    markers = (
        tuple(str(m) for m in markers_raw)
        if isinstance(markers_raw, list)
        else ()
    )
    if not raw and session_path.is_file():
        events = JsonlMidiRecorder().load_session(session_path)
        event_count = len(events)
        if len(events) >= 2:
            duration_sec = max(0.0, (events[-1].timestamp_ms - events[0].timestamp_ms) / 1000.0)
        markers = tuple(e.marker.value for e in events if e.marker is not None)

    return MidiSessionMeta(
        session_id=str(raw.get("session_id") or session_path.stem),
        name=str(raw.get("name") or session_path.stem),
        path=str(session_path),
        created_at=str(raw.get("created_at") or ""),
        event_count=event_count,
        duration_sec=duration_sec,
        track_pair_hash=str(raw.get("track_pair_hash") or ""),
        track_a_name=str(raw.get("track_a_name") or ""),
        track_b_name=str(raw.get("track_b_name") or ""),
        track_a_hash=track_a_hash,
        track_b_hash=track_b_hash,
        markers=markers,
        is_reference=bool(raw.get("is_reference", False)),
        missing_tracks=missing,
    )


def list_midi_sessions(
    sessions_dir: Path,
    *,
    available_track_hashes: set[str] | None = None,
) -> tuple[MidiSessionMeta, ...]:
    if not sessions_dir.is_dir():
        return ()
    items = [
        read_session_meta(path, available_track_hashes=available_track_hashes)
        for path in sorted(sessions_dir.glob("*.jsonl"), reverse=True)
    ]
    return tuple(items)


def set_midi_session_reference(
    sessions_dir: Path, session_id: str, is_reference: bool
) -> MidiSessionMeta:
    session_path = sessions_dir / f"{session_id}.jsonl"
    meta_path = _meta_path_for(session_path)
    raw: dict[str, object] = {}
    if meta_path.is_file():
        try:
            loaded = json.loads(meta_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                raw = loaded
        except (OSError, json.JSONDecodeError):
            raw = {}
    raw["session_id"] = session_id
    raw.setdefault("name", session_id)
    raw["is_reference"] = bool(is_reference)
    tmp = meta_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(raw, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(meta_path)
    return read_session_meta(session_path)
