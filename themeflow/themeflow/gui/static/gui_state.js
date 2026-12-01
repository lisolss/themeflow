(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  root.ThemeFlowGuiState = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const DEFAULT_GATE = {
    min_recall: 0.15,
    min_sample_count: 50,
    min_trade_count: 10,
  };

  function finiteNumber(value, fallback) {
    const number = Number(value);
    return Number.isFinite(number) ? number : fallback;
  }

  function normalizeQualityGate(gate = {}) {
    return {
      min_recall: finiteNumber(gate.min_recall, DEFAULT_GATE.min_recall),
      min_sample_count: finiteNumber(gate.min_sample_count, DEFAULT_GATE.min_sample_count),
      min_trade_count: finiteNumber(gate.min_trade_count, DEFAULT_GATE.min_trade_count),
    };
  }

  function secondWaveBacktestUrl(gate = {}) {
    const normalized = normalizeQualityGate(gate);
    const params = new URLSearchParams({
      profile_min_recall: String(normalized.min_recall),
      profile_min_sample_count: String(normalized.min_sample_count),
      profile_min_trade_count: String(normalized.min_trade_count),
    });
    return `/api/second-wave-backtest?${params.toString()}`;
  }

  function qualityGatesEqual(left, right) {
    const a = normalizeQualityGate(left);
    const b = normalizeQualityGate(right);
    return a.min_recall === b.min_recall
      && a.min_sample_count === b.min_sample_count
      && a.min_trade_count === b.min_trade_count;
  }

  function isLatestRequest(requestId, latestRequestId) {
    return Number(requestId) === Number(latestRequestId);
  }

  function nextSignalQuery(current, patch) {
    const previous = {
      source: current?.source || "official",
      priority: current?.priority || "ALL",
      page: Number(current?.page || 1),
      pageSize: Number(current?.pageSize || 50),
    };
    const next = { ...previous, ...(patch || {}) };
    if ((patch && Object.hasOwn(patch, "source") && patch.source !== previous.source)
      || (patch && Object.hasOwn(patch, "priority") && patch.priority !== previous.priority)) {
      next.page = 1;
    }
    next.page = Math.max(1, Number(next.page || 1));
    next.pageSize = Math.max(1, Number(next.pageSize || 50));
    return next;
  }

  function signalFreshness(snapshot = {}, now = new Date().toISOString()) {
    const sourceAsOf = String(snapshot.source_as_of || "");
    const timestamp = sourceAsOf.includes("T")
      ? sourceAsOf
      : (snapshot.snapshot_generated_at || snapshot.generated_at || sourceAsOf || "");
    const sourceTime = Date.parse(timestamp);
    const nowTime = Date.parse(now);
    if (!timestamp || !Number.isFinite(sourceTime) || !Number.isFinite(nowTime)) {
      return { state: "unavailable", ageSeconds: null };
    }
    const ageSeconds = Math.max(0, Math.floor((nowTime - sourceTime) / 1000));
    if (ageSeconds <= 7 * 60) return { state: "fresh", ageSeconds };
    if (ageSeconds <= 15 * 60) return { state: "delayed", ageSeconds };
    return { state: "stale", ageSeconds };
  }

  function revisionMismatches(expected, actual) {
    const mismatches = [];
    const comparisons = [
      ["signals", expected?.active, actual?.signals],
      ["radar", expected?.market, actual?.radar],
      ["review", expected?.active, actual?.review],
      ["status", expected?.active, actual?.statusActive],
      ["status", expected?.market, actual?.statusMarket],
      ["themeDetail", expected?.active, actual?.themeDetail],
      ["secondWave", expected?.active, actual?.secondWave],
    ];
    for (const [panel, wanted, received] of comparisons) {
      if (!wanted || !received || wanted === received || mismatches.includes(panel)) continue;
      mismatches.push(panel);
    }
    return mismatches;
  }

  return {
    isLatestRequest,
    nextSignalQuery,
    normalizeQualityGate,
    qualityGatesEqual,
    revisionMismatches,
    secondWaveBacktestUrl,
    signalFreshness,
  };
});
