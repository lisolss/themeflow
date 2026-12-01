const test = require("node:test");
const assert = require("node:assert/strict");
const state = require("../themeflow/gui/static/gui_state.js");

test("second-wave URL includes the currently displayed quality gate", () => {
  assert.equal(typeof state.secondWaveBacktestUrl, "function");
  assert.equal(
    state.secondWaveBacktestUrl({ min_recall: 0.31, min_sample_count: 88, min_trade_count: 12 }),
    "/api/second-wave-backtest?profile_min_recall=0.31&profile_min_sample_count=88&profile_min_trade_count=12"
  );
});

test("quality gates compare normalized numeric values", () => {
  assert.equal(typeof state.qualityGatesEqual, "function");
  assert.equal(
    state.qualityGatesEqual(
      { min_recall: "0.30", min_sample_count: "50", min_trade_count: "10" },
      { min_recall: 0.3, min_sample_count: 50, min_trade_count: 10 }
    ),
    true
  );
});

test("only the latest request id may commit", () => {
  assert.equal(typeof state.isLatestRequest, "function");
  assert.equal(state.isLatestRequest(4, 5), false);
  assert.equal(state.isLatestRequest(5, 5), true);
});

test("changing signal source or priority resets page", () => {
  assert.equal(typeof state.nextSignalQuery, "function");
  assert.deepEqual(
    state.nextSignalQuery(
      { source: "official", priority: "P4", page: 3, pageSize: 50 },
      { source: "discovery" }
    ),
    { source: "discovery", priority: "P4", page: 1, pageSize: 50 }
  );
  assert.deepEqual(
    state.nextSignalQuery(
      { source: "official", priority: "P4", page: 3, pageSize: 50 },
      { page: 2 }
    ),
    { source: "official", priority: "P4", page: 2, pageSize: 50 }
  );
});

test("revision mismatch identifies stale panels", () => {
  assert.equal(typeof state.revisionMismatches, "function");
  assert.deepEqual(
    state.revisionMismatches(
      { active: "a", market: "m" },
      {
        signals: "a",
        radar: "old",
        review: "a",
        statusActive: "a",
        statusMarket: "m",
        themeDetail: "old",
        secondWave: "a",
      }
    ),
    ["radar", "themeDetail"]
  );
});

test("signal freshness uses source time with seven and fifteen minute thresholds", () => {
  assert.equal(typeof state.signalFreshness, "function");
  const now = "2026-07-14T10:20:00+08:00";
  assert.deepEqual(state.signalFreshness({ source_as_of: "2026-07-14T10:14:00+08:00" }, now), { state: "fresh", ageSeconds: 360 });
  assert.deepEqual(state.signalFreshness({ source_as_of: "2026-07-14T10:10:00+08:00" }, now), { state: "delayed", ageSeconds: 600 });
  assert.deepEqual(state.signalFreshness({ source_as_of: "2026-07-14T10:00:00+08:00" }, now), { state: "stale", ageSeconds: 1200 });
  assert.deepEqual(state.signalFreshness({}, now), { state: "unavailable", ageSeconds: null });
});

test("date-only source falls back to snapshot generation time", () => {
  assert.deepEqual(
    state.signalFreshness(
      { source_as_of: "2026-07-15", snapshot_generated_at: "2026-07-15T09:24:00+08:00" },
      "2026-07-15T09:25:00+08:00"
    ),
    { state: "fresh", ageSeconds: 60 }
  );
});
