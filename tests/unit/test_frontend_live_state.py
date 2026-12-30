from __future__ import annotations

import subprocess
from pathlib import Path


def test_frontend_live_table_uses_saved_plan_state() -> None:
    root = Path(__file__).resolve().parents[2]
    subprocess.run(
        ["node", "--test", "tests/unit/test_live_state.js"],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    )


def test_frontend_canvas_resolution_offset_and_marker_layout() -> None:
    root = Path(__file__).resolve().parents[2]
    subprocess.run(
        ["node", "--test", "tests/unit/test_waveform_canvas.js"],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    )


def test_frontend_starts_in_prepare_view() -> None:
    root = Path(__file__).resolve().parents[2]
    app_js = (root / "src/dj_automix/infrastructure/ui/web/app.js").read_text(
        encoding="utf-8"
    )
    start = app_js.index("async function start()")
    assert 'switchTab("prepare");' in app_js[start : start + 260]


def test_frontend_has_clamp_for_waveform_rendering() -> None:
    root = Path(__file__).resolve().parents[2]
    app_js = (root / "src/dj_automix/infrastructure/ui/web/app.js").read_text(
        encoding="utf-8"
    )
    assert "function clamp(value, min, max)" in app_js


def test_frontend_waveform_uses_non_opaque_region_blocks() -> None:
    root = Path(__file__).resolve().parents[2]
    app_js = (root / "src/dj_automix/infrastructure/ui/web/app.js").read_text(
        encoding="utf-8"
    )
    assert 'fill="${color}" fill-opacity="0.18"' not in app_js
    assert 'class="wave-region-marker' in app_js


def test_frontend_waveform_clamps_region_labels_to_edges() -> None:
    root = Path(__file__).resolve().parents[2]
    app_js = (root / "src/dj_automix/infrastructure/ui/web/app.js").read_text(
        encoding="utf-8"
    )
    assert "const clampedPct = clamp(pct, 8, 92);" in app_js


def test_frontend_waveform_uses_beat_sync_badge() -> None:
    root = Path(__file__).resolve().parents[2]
    app_js = (root / "src/dj_automix/infrastructure/ui/web/app.js").read_text(
        encoding="utf-8"
    )
    assert 'role.textContent = synced ? "BEAT SYNC" : "SYNC";' in app_js


def test_frontend_overview_uses_line_not_energy_block() -> None:
    root = Path(__file__).resolve().parents[2]
    app_js = (root / "src/dj_automix/infrastructure/ui/web/app.js").read_text(
        encoding="utf-8"
    )
    index_html = (
        root / "src/dj_automix/infrastructure/ui/web/index.html"
    ).read_text(encoding="utf-8")
    assert "const scale = peak > 1e-6 ? (height * 0.40) / peak : 0;" in app_js
    assert 'fill="#000000"' in app_js
    assert 'id="waveform-stacked-canvas"' in index_html


def test_frontend_uses_pre_roll_and_zero_rest_offset() -> None:
    root = Path(__file__).resolve().parents[2]
    app_js = (root / "src/dj_automix/infrastructure/ui/web/app.js").read_text(
        encoding="utf-8"
    )
    assert "const preRollBeats = windowBeats * WAVE_CENTER_RATIO;" in app_js
    assert "const padLeft = Math.max(0, -rawStartIdx);" in app_js


def test_frontend_separates_wave_and_region_layers() -> None:
    root = Path(__file__).resolve().parents[2]
    app_js = (root / "src/dj_automix/infrastructure/ui/web/app.js").read_text(
        encoding="utf-8"
    )
    assert 'fill="${color}" fill-opacity="0.18"' not in app_js
    assert "function drawStackedLane(" in app_js
    assert "ctx.clip();" in app_js
    assert "function drawStackedCanvas()" in app_js


def test_frontend_uses_center_ratio_and_collision_layout() -> None:
    root = Path(__file__).resolve().parents[2]
    app_js = (root / "src/dj_automix/infrastructure/ui/web/app.js").read_text(
        encoding="utf-8"
    )
    assert "const WAVE_CENTER_RATIO = 0.5;" in app_js
    assert "function layoutOverviewMarkers(" in app_js
    assert "const tx = clamp(playheadX + 8, 4, Math.max(4, cssWidth - tw - 10));" in app_js
    assert "const gain = 1 / ref;" in app_js


def test_frontend_waveform_has_visible_amplitude_and_transients() -> None:
    root = Path(__file__).resolve().parents[2]
    app_js = (root / "src/dj_automix/infrastructure/ui/web/app.js").read_text(
        encoding="utf-8"
    )
    assert "const maxHeight = Math.max(18, laneHeight - 16);" in app_js
    assert "const pZeroY = baselineY * pixelScale;" in app_js
    assert "ctx.setTransform(1, 0, 0, 1, 0, 0);" in app_js
    assert "const drawY = isUpper ? pZeroY - h : pZeroY;" in app_js
    assert "ctx.fillRect(pPx, drawY, 1, h);" in app_js
    assert (
        "const accent = (hit > 0.45 && amp > localBase * 1.05)"
        in app_js
    )
    assert "function softCompress(value, knee)" in app_js
    assert (
        'drawStackedLane(ctx, "A", pair[0], cssWidth, 0, halfH, pair, appState, dpr);'
        in app_js
    )
    assert 'ctx.fillStyle = "#000000";' in app_js


def test_frontend_region_bands_use_thin_alpha_tints() -> None:
    root = Path(__file__).resolve().parents[2]
    app_js = (root / "src/dj_automix/infrastructure/ui/web/app.js").read_text(
        encoding="utf-8"
    )
    assert "function buildRegionBands" not in app_js
    assert 'data-region="transition"' not in app_js


def test_frontend_does_not_render_null_break_as_zero() -> None:
    root = Path(__file__).resolve().parents[2]
    app_js = (root / "src/dj_automix/infrastructure/ui/web/app.js").read_text(
        encoding="utf-8"
    )
    assert "rawBreakBar" not in app_js
    assert "if (!playing) return { barsOff: 0" in app_js


def test_frontend_has_transition_anchor_inspection_mode() -> None:
    root = Path(__file__).resolve().parents[2]
    app_js = (root / "src/dj_automix/infrastructure/ui/web/app.js").read_text(
        encoding="utf-8"
    )
    index_html = (
        root / "src/dj_automix/infrastructure/ui/web/index.html"
    ).read_text(encoding="utf-8")
    assert "playbackView.inspectAnchor" in app_js
    assert 'id="anchor-inspection"' in index_html


def test_frontend_detailed_fallback_starts_at_center_line() -> None:
    root = Path(__file__).resolve().parents[2]
    app_js = (root / "src/dj_automix/infrastructure/ui/web/app.js").read_text(
        encoding="utf-8"
    )
    assert "function buildWavePathFromCenter" in app_js
    assert "const startX = clamp(playheadX, 0, width);" in app_js
    assert "const detailPoints = 1024;" in app_js
    assert "const gain = 0.72 / peak;" in app_js
    assert "function buildMirrorWavePath(waveform, width, height, playheadX)" in app_js
    assert "const x = i === 0" in app_js
