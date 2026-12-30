# Trelew Deck

**Trelew Deck** is an open-source, local-first Windows desktop application for organizing DJ music libraries and mixing continuous sets with phase-aligned transitions, 3-band EQ, and unified MIDI USB / keyboard control.

All audio analysis, waveform rendering, and mixing run **100% locally** on your machine. Source audio files are never modified, and no telemetry is collected.

## Key Features

- **Phase 1 — Library Analysis & Planning:** Analyzes BPM, Camelot harmonic keys, energy curves, and structural segments (`intro`, `body`, `breakdown`, `outro`) using FFmpeg, with a 100% approval gate before rendering.
- **Phase 2 — Dual-Deck Mixing Engine:** Real-time stacked Rekordbox-style waveforms with vinyl-feel scrubbing, 2CH mixer with 3-band EQ (`0.0 dB` center detent + `KILL`), and deterministic transitions.
- **Unified Control (Keyboard & MIDI USB):** First-class keyboard mode with smooth slew, fine step (`Shift`), and center reset — seamlessly unified with Windows USB MIDI controllers (`MIDI Learn`, conflict detection, profiles in `profiles/*.json`, and practice session recording in `sessions/*.jsonl`).
- **Master Recording:** Records `MASTER` output to lossless WAV alongside synchronized JSONL telemetry.

## Windows Requirements

- Windows 10 / 11 (64-bit)
- **Microsoft Edge WebView2 Runtime** (preinstalled on most Windows 11 systems)
- **FFmpeg** available in `PATH` (`winget install Gyan.FFmpeg`)

## Development Setup

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e ".[dev,ui]"
.venv\Scripts\pytest.exe
.venv\Scripts\python.exe launcher.py
```

## Building the Windows Executable

```powershell
.venv\Scripts\python.exe scripts\build_windows.py
```

This produces a standalone single-file executable at `dist\Trelew Deck Open Source.exe`.

## Code Signing Policy

Free code signing provided by [SignPath.io](https://signpath.io/), certificate by [SignPath Foundation](https://signpath.org/).

Releases are built reproducibly via GitHub Actions from this public repository.

## License

This project is licensed under the [MIT License](LICENSE).
