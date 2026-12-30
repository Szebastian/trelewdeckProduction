const assert = require("node:assert/strict");
const test = require("node:test");
const liveSlots = require("../../src/dj_automix/infrastructure/ui/web/live_state.js");

test("live table uses the same saved plan slots as Prepare", () => {
  const slots = [{ index: 0 }, { index: 1 }];
  assert.deepEqual(liveSlots({ slots, selected_pair: [] }), slots);
});

test("live table falls back to selected pair only when slots are absent", () => {
  const pair = [{ index: 0 }, { index: 1 }];
  assert.deepEqual(liveSlots({ slots: [], selected_pair: pair }), pair);
});
