const assert = require("node:assert/strict");
const test = require("node:test");
const liveSlots = require("../../src/dj_automix/infrastructure/ui/web/live_state.js");
const { loadApp, makeState } = require("./helpers/dom_stub");

test("live table uses the same saved plan slots as Prepare", () => {
  const slots = [{ index: 0 }, { index: 1 }];
  assert.deepEqual(liveSlots({ slots, selected_pair: [] }), slots);
});

test("live table falls back to selected pair only when slots are absent", () => {
  const pair = [{ index: 0 }, { index: 1 }];
  assert.deepEqual(liveSlots({ slots: [], selected_pair: pair }), pair);
});

test("live row hides absolute path from visible cell and keeps SET label in header", async () => {
  const { sandbox, elements, windowStub } = loadApp();
  const state = makeState(["Track Alpha.wav", "Track Beta.wav"], {
    energies: [0.6, 0.7],
  });
  state.slots[0].path = "D:\\Music\\Techno\\Track Alpha.wav";
  state.slots[0].camelot = "8A";
  state.slots[0].bpm_raw = 143.6;
  state.slots[0].manual_override = true;
  state.slots[1].path = "D:\\Music\\Techno\\Track Beta.wav";
  state.slots[1].camelot = "9A";
  state.slots[1].bpm_raw = 146.0;
  state.slots[1].needs_review = true;
  state.selected_pair = [state.slots[0], state.slots[1]];
  state.anchor_keys = ["8A"];
  state.summary = { overlap_bars: [16], estimated_duration_seconds: 120 };
  sandbox.render(state);

  const html = elements.get("#live-tbody").innerHTML;
  assert.ok(html.includes("Track Alpha.wav"), "debe mostrar el nombre limpio");
  assert.ok(
    !html.includes(">D:\\Music\\Techno\\Track Alpha.wav<"),
    "no debe mostrar la ruta absoluta visible en la fila",
  );
  assert.ok(
    html.includes('title="D:\\Music\\Techno\\Track Alpha.wav"'),
    "la ruta completa debe quedar en tooltip",
  );
  assert.equal(
    elements.get("#key-mode-alpha").textContent,
    "SET: 8A",
    "el badge superior debe rotular SET: <ancla>",
  );
  assert.ok(
    elements.get("#deck-key-compat").textContent.includes("OK"),
    "8A->9A debe marcar compatibilidad armonica",
  );
  assert.ok(html.includes("143.6") && html.includes("146.0"), "cada fila conserva su BPM base");
  assert.ok(html.includes("8A") && html.includes("9A"), "cada fila conserva su tono real");
  assert.ok(html.includes("Δ 1"), "la tabla muestra el Δ Key contra el ancla");
  assert.ok(html.includes("MANUAL"), "el override manual se marca en la fila");
  assert.ok(html.includes("REVISAR"), "needs_review se marca en la fila");
  assert.ok(html.includes("Fader/EQ 16B"), "la transicion refleja faders/EQ");
  assert.ok(!html.includes("Crossfade"), "la tabla no rotula Crossfade generico");

  sandbox.openTrackEditor(0);
  const editDialog = elements.get("#track-edit-dialog");
  assert.equal(editDialog.classList.contains("hidden"), false);
  assert.equal(elements.get("#track-edit-bpm").value, "143.6");
  assert.equal(elements.get("#track-edit-key").value, "8A");
  const calls = [];
  windowStub.pywebview = {
    api: {
      update_track_metadata: async (...args) => {
        calls.push(args);
        return { ...state, slots: state.slots.map((slot) => ({ ...slot })) };
      },
    },
  };
  await sandbox.saveTrackEditor({ preventDefault() {} });
  assert.deepEqual(calls, [[0, 143.6, "8A"]]);
  assert.equal(editDialog.classList.contains("hidden"), true);

  const anchorSelect = elements.get("#set-anchor");
  anchorSelect.value = "9A";
  sandbox.render(state);
  assert.equal(
    elements.get("#key-mode-alpha").textContent,
    "ANCLA: 9A",
    "cuando hay un tono ancla explicito la cabecera debe rotular ANCLA",
  );

  state.recording = { recording: true, bytes_written: 0, duration_seconds: 0 };
  sandbox.render(state);
  const markers = elements.get("#record-markers-bar");
  assert.equal(markers.classList.contains("hidden"), false);
  assert.equal(markers.classList.contains("inline-flex"), true);
  const gateNotice = elements.get("#gate-notice");
  assert.equal(gateNotice.classList.contains("hidden"), false);
  assert.equal(gateNotice.classList.contains("inline-flex"), true);

  state.recording = { recording: false };
  sandbox.render(state);
  assert.equal(markers.classList.contains("hidden"), true);
});
