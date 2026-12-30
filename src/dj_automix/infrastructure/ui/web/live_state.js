(function (root, factory) {
  const liveSlots = factory();
  if (typeof module === "object" && module.exports) module.exports = liveSlots;
  else root.liveSlots = liveSlots;
})(typeof window !== "undefined" ? window : globalThis, function () {
  return function liveSlots(state) {
    const slots = state && Array.isArray(state.slots) ? state.slots : [];
    if (slots.length > 0) return slots;
    const pair = state && Array.isArray(state.selected_pair) ? state.selected_pair : [];
    return pair.filter(Boolean);
  };
});
