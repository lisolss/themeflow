const SIGNAL_SOURCE_STORAGE_KEY = "themeflow_signal_source";
const guiState = window.ThemeFlowGuiState;
const REQUIRED_CAPABILITIES = ["signal_query_v1", "refresh_revision_v1", "panel_stale_status_v1", "second_wave_materialized_v1"];

function readSelectedSignalSource() {
  try {
    const value = window.localStorage.getItem(SIGNAL_SOURCE_STORAGE_KEY);
    return ["official", "second_wave", "discovery"].includes(value) ? value : "official";
  } catch (error) {
    return "official";
  }
}

function persistSelectedSignalSource(value) {
  try {
    const selected = ["official", "second_wave", "discovery"].includes(value) ? value : "official";
    window.localStorage.setItem(SIGNAL_SOURCE_STORAGE_KEY, selected);
  } catch (error) {
    // Local storage may be unavailable in restricted browser contexts.
  }
}

const app = {
  page: "workbench",
  dashboard: null,
  radar: null,
  config: null,
  llmConfig: null,
  log: null,
  tasks: { available: [], running: [] },
  review: { signals: [], workload: {} },
  adaptive: { exists: false, recommendation: {}, registry_root: "" },
  secondWave: { exists: false, recommendation: {}, result_rows: [], profile_cards: [], registry_root: "" },
  secondWaveScreening: null,
  secondWaveSort: { key: "score", direction: "desc" },
  secondWaveQualityGateDirty: false,
  secondWaveQualityGateRefreshTimer: null,
  secondWaveRequestId: 0,
  secondWaveAbortController: null,
  secondWaveAppliedGate: null,
  signalQuery: { source: readSelectedSignalSource(), priority: "ALL", page: 1, pageSize: 50 },
  signalPage: { rows: [], total_count: 0, filtered_count: 0, source_revision: {}, page: 1, page_size: 50 },
  signalRequestId: 0,
  signalAbortController: null,
  signalLoading: false,
  loadAllGeneration: 0,
  backendCompatible: false,
  backendVersion: null,
  panelStatus: {
    dashboard: { stale: false, error: "", lastSuccessAt: "" },
    radar: { stale: false, error: "", lastSuccessAt: "" },
    signals: { stale: false, error: "", lastSuccessAt: "" },
    review: { stale: false, error: "", lastSuccessAt: "" },
    secondWave: { stale: false, error: "", lastSuccessAt: "" },
    status: { stale: false, error: "", lastSuccessAt: "" },
    themeDetail: { stale: false, error: "", lastSuccessAt: "" },
    config: { stale: false, error: "", lastSuccessAt: "" },
    llmConfig: { stale: false, error: "", lastSuccessAt: "" },
    log: { stale: false, error: "", lastSuccessAt: "" },
    tasks: { stale: false, error: "", lastSuccessAt: "" },
    adaptive: { stale: false, error: "", lastSuccessAt: "" },
  },
  lastAdaptiveTaskStatus: "",
  lastSecondWaveTaskStatus: "",
  lastLLMPreReviewTaskStatus: "",
  status: null,
  apiWarnings: [],
  selectedPriority: "ALL",
  selectedSignalSource: readSelectedSignalSource(),
  selectedThemeId: "",
  themeDetail: null,
  pendingConfirm: null,
  loadAllPromise: null,
  tasksRefreshPromise: null,
};

const titles = {
  workbench: "工作台",
  signals: "信号中心",
  rotation: "轮动雷达",
  review: "人工复核",
  theme: "题材详情",
  adaptive: "参数回测",
  runs: "运行中心",
  status: "系统状态",
  config: "配置",
  log: "开发日志",
};

const $ = (id) => document.getElementById(id);

const stateLabels = {
  unknown: "未知",
  noise: "噪声",
  seedling: "萌芽",
  watching: "观察",
  ignition: "启动",
  main_wave: "主升",
  acceleration: "加速",
  crowded: "拥挤",
  divergence: "分歧",
  fading: "退潮",
  dormant: "沉寂",
  resurrection: "复活",
  fake_rebound: "假反弹",
  invalidated: "失效",
  archived: "归档",
};

const signalTypeLabels = {
  BUY: "买入",
  STRONG_BUY: "强买",
  WATCH: "观察",
  REDUCE: "减仓",
  EXIT: "退出",
};

const statusLabels = {
  emitted: "已发出",
  deduped: "已合并",
  candidate: "候选",
  leading: "主导",
  released: "释放",
  blocked: "卡位受阻",
  rotation_watch: "轮动观察",
  crowded: "拥挤",
  fading: "退潮",
  hot: "热门",
  rotating: "轮动",
  concentrated: "集中",
  vacuum: "真空",
  balanced: "均衡",
  risk_off: "避险",
  available: "可用",
  unavailable: "不可用",
  installed: "已安装",
  unknown: "未知",
  missing: "缺失",
  Ready: "就绪",
  Disabled: "已禁用",
  Running: "运行中",
  queued: "排队中",
  running: "运行中",
  finished: "已完成",
  failed: "失败",
  succeeded: "已成功",
  evaluated: "已评估",
  ok: "正常",
  partial: "部分完成",
  configured: "已配置",
  dry_run: "模拟运行",
  state_changed: "状态已切换",
  no_state_change: "状态未变化",
  missing_evidence: "证据不足",
  blocked_with_missing_evidence: "卡位且证据不足",
  valid: "有效",
  invalid_for_optimization: "无法优化",
  data_quality_blocked: "数据质量阻断",
};

const triggerLabels = {
  funds_confirmed: "资金确认",
  attention_release: "注意力释放",
  leader_breakdown: "龙头转弱",
  no_change: "未变化",
};

const metricLabels = {
  leader_rs: "龙头超额",
  best_rs: "最佳超额",
  best_code: "最佳代码",
  breadth: "扩散率",
  sample_size: "样本数",
  leaders: "龙头",
  amount_confirmation: "成交额确认",
  capital_intensity: "资金强度",
  catalyst_freshness: "催化新鲜度",
  attention_release: "注意力释放",
  blocked: "卡位受阻",
  crowding: "拥挤度",
  events_count: "事件数",
  catalyst_count: "催化数",
  scores_count: "涨跌样本",
  second_wave_score: "二次发酵分",
  event_reaction: "事件后超额",
  avg_abnormal_return: "平均超额反应",
  abnormal_return: "超额反应",
  confirmed_count: "确认数",
  max_pre_runup: "前置涨幅",
  pre_runup_risk: "追高风险",
  chip_cooling: "冷却分",
  chip_cooling_score: "冷却分",
  dormancy_days: "沉寂天数",
  time_cooling_score: "时间冷却",
  leader_drawdown_score: "龙头回撤",
  historical_hit_rate: "历史胜率",
  avg_excess_return_leader: "历史平均超额",
  effective_score: "历史有效分",
  best_horizon: "最佳窗口",
  evidence_ids: "证据ID",
  counter_evidence_ids: "反证据ID",
};

function displayName(item) {
  return item?.display_name || item?.theme_name || item?.name || item?.theme_id || "-";
}

function stateLabel(value) {
  const text = String(value || "");
  return stateLabels[text] || text || "-";
}

function transitionLabel(fromState, toState) {
  return `${stateLabel(fromState)} -> ${stateLabel(toState)}`;
}

function signalTypeLabel(value) {
  const text = String(value || "");
  return signalTypeLabels[text] || text || "-";
}

function statusLabel(value) {
  const text = String(value || "");
  return statusLabels[text] || text || "-";
}

function triggerLabel(value) {
  const text = String(value || "");
  return triggerLabels[text] || text || "-";
}

function discoveryWaveLabel(value) {
  return ({ new_theme: "新题材启动", second_wave: "题材二波", first_wave_continuation: "第一波延续" })[String(value || "")] || String(value || "-");
}

function discoveryDriverLabel(value) {
  return ({
    event_capital_resonance: "事件资金共振",
    capital_only: "纯资金驱动",
    event_only: "事件观察",
    unconfirmed: "驱动未确认",
  })[String(value || "")] || String(value || "-");
}

function discoveryContext(candidate) {
  if (candidate?.candidate_type !== "theme_discovery") return "";
  return `${discoveryWaveLabel(candidate.wave_type)} / ${discoveryDriverLabel(candidate.driver_type)}`;
}
function healthLabel(ok) {
  if (ok === true) return "正常";
  if (ok === false) return "异常";
  return "未知";
}

function toast(message) {
  const node = $("toast");
  node.textContent = message;
  node.classList.add("show");
  window.setTimeout(() => node.classList.remove("show"), 2600);
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    cache: "no-store",
    ...options,
  });
  const raw = await response.text();
  let payload = {};
  try {
    payload = raw ? JSON.parse(raw) : {};
  } catch (error) {
    throw new Error(`${path} 返回非 JSON 响应：${response.status} ${response.statusText}`);
  }
  if (!response.ok) {
    throw new Error(payload.error || response.statusText);
  }
  return payload;
}

async function safeApi(path, fallback) {
  try {
    return await api(path);
  } catch (error) {
    app.apiWarnings.push(`${path}: ${error.message}`);
    return typeof fallback === "function" ? fallback(error) : JSON.parse(JSON.stringify(fallback));
  }
}

async function safeApiResult(path, fallback, options = {}) {
  try {
    return { ok: true, data: await api(path, options), error: "" };
  } catch (error) {
    if (error?.name === "AbortError") throw error;
    return {
      ok: false,
      data: typeof fallback === "function" ? fallback(error) : JSON.parse(JSON.stringify(fallback)),
      error: error.message || String(error),
    };
  }
}

function setPanelStatus(panel, ok, error = "") {
  const previous = app.panelStatus[panel] || { stale: false, error: "", lastSuccessAt: "" };
  app.panelStatus[panel] = ok
    ? { stale: false, error: "", lastSuccessAt: new Date().toISOString() }
    : { ...previous, stale: true, error: error || "数据版本不一致" };
}

function renderPanelFreshness(id, panel) {
  const node = $(id);
  if (!node) return;
  const status = app.panelStatus[panel] || {};
  node.classList.toggle("stale", Boolean(status.stale));
  node.textContent = status.stale ? `旧数据：${status.error || "刷新失败"}` : "";
}

function signalQueryUrl(query = app.signalQuery) {
  const params = new URLSearchParams({
    source: query.source || "official",
    priority: query.priority || "ALL",
    page: String(query.page || 1),
    page_size: String(query.pageSize || 50),
  });
  return `/api/signals?${params.toString()}`;
}

function readSecondWaveQualityGate() {
  return guiState.normalizeQualityGate({
    min_recall: $("secondWaveProfileMinRecall")?.value ?? app.secondWave?.profile_quality_gate?.min_recall,
    min_sample_count: $("secondWaveProfileMinSampleCount")?.value ?? app.secondWave?.profile_quality_gate?.min_sample_count,
    min_trade_count: $("secondWaveProfileMinTradeCount")?.value ?? app.secondWave?.profile_quality_gate?.min_trade_count,
  });
}

function sourceIdentity(source) {
  if (!source) return "";
  return source.revision || [source.date || "", source.slot || "", source.path || ""].join("|");
}

function normalizeSelectedSignalSource() {
  let changed = false;
  if (app.selectedSignalSource === "second_wave" && !app.secondWaveScreening) {
    app.selectedSignalSource = "official";
    app.signalQuery = guiState.nextSignalQuery(app.signalQuery, { source: "official" });
    persistSelectedSignalSource("official");
    app.apiWarnings.push("二波筛选不可用，已回退到正式信号");
    changed = true;
  }
  return changed;
}

async function loadAll() {
  if (app.loadAllPromise) return app.loadAllPromise;
  const refreshButton = $("refreshBtn");
  if (refreshButton) refreshButton.disabled = true;
  if (app.signalAbortController) app.signalAbortController.abort();
  if (app.secondWaveAbortController) app.secondWaveAbortController.abort();
  app.signalRequestId += 1;
  app.secondWaveRequestId += 1;
  const generation = ++app.loadAllGeneration;
  app.loadAllPromise = loadAllOnce(generation, 0).catch((error) => {
    setPanelStatus("dashboard", false, error.message);
    renderShell();
    throw error;
  }).finally(() => {
    app.loadAllPromise = null;
    if (refreshButton && app.backendCompatible) refreshButton.disabled = false;
  });
  return app.loadAllPromise;
}

async function loadAllOnce(generation, attempt = 0) {
  app.apiWarnings = [];
  const dashboard = await api("/api/dashboard");
  if (!guiState.isLatestRequest(generation, app.loadAllGeneration)) return;

  const radarFallback = app.radar || { hot_themes: [], side_feedback_themes: [], rotation_candidate_details: [], executable_signals: [], blocked_or_watch_themes: [], source: {} };
  const secondWaveFallback = app.secondWave || { exists: false, recommendation: {}, result_rows: [], profile_cards: [], registry_root: "", active_screening: null };
  const signalFallback = app.signalPage || { rows: [], total_count: 0, filtered_count: 0, source_revision: {}, page: 1, page_size: app.signalQuery.pageSize };
  const themeFallback = app.themeDetail || null;
  const qualityGate = readSecondWaveQualityGate();
  app.signalQuery = { ...app.signalQuery, source: app.selectedSignalSource };
  const themePath = app.selectedThemeId ? `/api/theme-detail?theme_id=${encodeURIComponent(app.selectedThemeId)}` : "";

  const [cycleRadarResult, radarResult, configResult, llmConfigResult, logResult, tasksResult, reviewResult, adaptiveResult, secondWaveResult, statusResult, signalsResult, themeResult] = await Promise.all([
    safeApiResult("/api/cycle-radar", app.cycleRadar || { exists: false, tracks: [], boards: {}, stage_counts: {} }),
    safeApiResult("/api/market-radar?limit=30", radarFallback),
    safeApiResult("/api/config", { path: "", config: app.config || {} }),
    safeApiResult("/api/llm-config", app.llmConfig || { path: "", config: {}, summary: { exists: false, status: "missing", providers: [], task_routes: {} } }),
    safeApiResult("/api/development-log", app.log || { path: "", content: "# ThemeFlow Development Log\n" }),
    safeApiResult("/api/tasks", app.tasks || { available: [], running: [], artifacts: [] }),
    safeApiResult("/api/review-queue", app.review || { signals: [], workload: {}, actions: [], decisions: [] }),
    safeApiResult("/api/adaptive-backtest", app.adaptive || { exists: false, recommendation: {}, registry_root: "" }),
    safeApiResult(guiState.secondWaveBacktestUrl(qualityGate), secondWaveFallback),
    safeApiResult("/api/system-status", app.status || {
      paths: {}, benchmark: {}, quote_status: {}, latest_daily: {}, latest_intraday: {},
      data_health: { overall_status: "missing", items: [] }, scheduler: { tasks: [] },
      llm: { exists: false, status: "missing", providers: [], task_routes: {} },
    }),
    safeApiResult(signalQueryUrl(app.signalQuery), signalFallback),
    themePath ? safeApiResult(themePath, themeFallback) : Promise.resolve({ ok: true, data: null, error: "" }),
  ]);
  app.cycleRadar = cycleRadarResult.data || app.cycleRadar;

  if (!guiState.isLatestRequest(generation, app.loadAllGeneration)) return;
  const expected = {
    active: sourceIdentity(dashboard.active_signal_source),
    market: sourceIdentity(dashboard.market_state_source),
  };
  const actual = {
    signals: sourceIdentity(signalsResult.data?.source_revision),
    radar: sourceIdentity(radarResult.data?.source),
    review: sourceIdentity(reviewResult.data?.current_signal_source),
    statusActive: sourceIdentity(statusResult.data?.active_signal_source),
    statusMarket: sourceIdentity(statusResult.data?.market_state_source),
    themeDetail: sourceIdentity(themeResult.data?.active_signal_source),
    secondWave: sourceIdentity(secondWaveResult.data?.active_screening?.source),
  };
  const mismatches = guiState.revisionMismatches(expected, actual);
  if (secondWaveResult.ok && !guiState.qualityGatesEqual(qualityGate, secondWaveResult.data?.profile_quality_gate || {})) {
    if (!mismatches.includes("secondWave")) mismatches.push("secondWave");
  }
  if (mismatches.length && attempt === 0) {
    return loadAllOnce(generation, 1);
  }

  const staleSet = new Set(mismatches);
  const radar = staleSet.has("radar") ? radarFallback : radarResult.data;
  const review = staleSet.has("review") ? (app.review || reviewResult.data) : reviewResult.data;
  const secondWave = staleSet.has("secondWave") ? secondWaveFallback : secondWaveResult.data;
  const status = staleSet.has("status") ? (app.status || statusResult.data) : statusResult.data;
  const signalPage = staleSet.has("signals") ? signalFallback : signalsResult.data;
  const themeDetail = staleSet.has("themeDetail") ? themeFallback : themeResult.data;

  app.dashboard = dashboard;
  app.radar = radar;
  app.config = configResult.data?.config || app.config || {};
  app.llmConfig = llmConfigResult.data || app.llmConfig;
  app.log = logResult.data || app.log;
  app.tasks = tasksResult.data || app.tasks;
  app.review = review;
  app.adaptive = adaptiveResult.data;
  app.secondWave = secondWave;
  app.secondWaveScreening = secondWave?.active_screening || null;
  app.status = status;
  app.signalPage = signalPage;
  if (app.selectedThemeId) app.themeDetail = themeDetail;
  if (!staleSet.has("secondWave") && secondWaveResult.ok) {
    app.secondWaveAppliedGate = guiState.normalizeQualityGate(secondWave.profile_quality_gate || qualityGate);
    app.secondWaveQualityGateDirty = false;
  }

  setPanelStatus("dashboard", true);
  setPanelStatus("radar", radarResult.ok && !staleSet.has("radar"), staleSet.has("radar") ? "数据版本不一致" : radarResult.error);
  setPanelStatus("signals", signalsResult.ok && !staleSet.has("signals"), staleSet.has("signals") ? "数据版本不一致" : signalsResult.error);
  setPanelStatus("review", reviewResult.ok && !staleSet.has("review"), staleSet.has("review") ? "数据版本不一致" : reviewResult.error);
  setPanelStatus("secondWave", secondWaveResult.ok && !staleSet.has("secondWave"), staleSet.has("secondWave") ? "筛选条件或数据版本不一致" : secondWaveResult.error);
  setPanelStatus("status", statusResult.ok && !staleSet.has("status"), staleSet.has("status") ? "数据版本不一致" : statusResult.error);
  setPanelStatus("config", configResult.ok, configResult.error);
  setPanelStatus("llmConfig", llmConfigResult.ok, llmConfigResult.error);
  setPanelStatus("log", logResult.ok, logResult.error);
  setPanelStatus("tasks", tasksResult.ok, tasksResult.error);
  setPanelStatus("adaptive", adaptiveResult.ok, adaptiveResult.error);
  if (app.selectedThemeId) {
    setPanelStatus("themeDetail", themeResult.ok && !staleSet.has("themeDetail"), staleSet.has("themeDetail") ? "数据版本不一致" : themeResult.error);
  }

  for (const [name, result] of Object.entries({ radar: radarResult, config: configResult, llm: llmConfigResult, log: logResult, tasks: tasksResult, review: reviewResult, adaptive: adaptiveResult, secondWave: secondWaveResult, status: statusResult, signals: signalsResult, themeDetail: themeResult })) {
    if (!result.ok) app.apiWarnings.push(`${name}: ${result.error}`);
  }
  for (const panel of mismatches) app.apiWarnings.push(`${panel}: 数据版本不一致`);

  const sourceChanged = normalizeSelectedSignalSource();
  if (sourceChanged) {
    const fallbackResult = await safeApiResult(signalQueryUrl(app.signalQuery), app.signalPage);
    if (guiState.isLatestRequest(generation, app.loadAllGeneration) && fallbackResult.ok) {
      app.signalPage = fallbackResult.data;
      setPanelStatus("signals", true);
    } else if (!fallbackResult.ok) {
      setPanelStatus("signals", false, fallbackResult.error);
    }
  }
  renderAll();
  if (app.apiWarnings.length) toast(`刷新完成，${app.apiWarnings.length} 个面板使用旧数据或被阻断`);
}

function renderAll() {
  renderShell();
  renderCycleRadar();
  renderWorkbench();
  renderSignals();
  renderCandidateSignals();
  renderHotThemes();
  renderRotationRadar();
  renderReview();
  renderAdaptive();
  renderSecondWave();
  renderRuns();
  renderStatus();
  renderConfig();
  renderLog();
  if (app.themeDetail) renderThemeDetail();
}

function renderShell() {
  $("pageTitle").textContent = titles[app.page] || "ThemeFlow";
  const stalePanels = Object.entries(app.panelStatus || {}).filter(([, status]) => status?.stale).map(([name]) => name);
  const warning = stalePanels.length ? ` | 旧数据面板：${stalePanels.join(", ")}` : "";
  $("runtimeMeta").textContent = app.dashboard ? `${app.dashboard.project_root} | ${app.dashboard.generated_at}${warning}` : "加载中";
  document.querySelectorAll(".nav-item").forEach((button) => button.classList.toggle("active", button.dataset.page === app.page));
  document.querySelectorAll(".page").forEach((page) => page.classList.toggle("active", page.id === `page-${app.page}`));
}

function discoverySignalRows() {
  return (app.dashboard?.signal_candidates || []).filter((item) => item?.candidate_type === "theme_discovery");
}

function renderWorkbench() {
  const data = app.dashboard;
  if (!data) return;
  $("attentionState").textContent = statusLabel(data.attention.state || "-");
  $("benchmarkState").textContent = data.benchmark.code ? `${data.benchmark.code} ${healthLabel(data.benchmark.ok)}` : "-";
  const diagnostics = data.signal_diagnostics || {};
  $("signalsCount").textContent = `${data.signals_count || 0}/${diagnostics.candidate_signals_count || 0}`;
  $("quoteState").textContent = `${data.quote_status.available_count || 0}/${data.quote_status.requested_count || 0}`;
  const discovery = data.theme_discovery || {};
  $("discoveryState").textContent = `新 ${discovery.new_theme_count || 0} / 二 ${discovery.second_wave_count || 0}`;
  $("leadingThemes").textContent = (data.attention.leading_themes || []).join(", ") || "-";
  $("hotThemesPreview").innerHTML = (app.radar?.hot_themes || []).slice(0, 8).map((theme) => `
    <button class="radar-chip" data-theme-id="${escapeHtml(theme.theme_id || "")}" type="button">
      <strong>${escapeHtml(theme.rank)}. ${escapeHtml(theme.name)}</strong>
      <span>${escapeHtml(statusLabel(theme.status))} ${formatPercent(theme.capital_share || theme.share)}</span>
    </button>
  `).join("") || `<div class="empty">暂无热门题材</div>`;
  renderTags("blockedThemes", data.attention.blocked_themes || []);
  const topSignals = (app.dashboard?.signals || []).slice(0, 6);
  $("workbenchSignals").innerHTML = topSignals.length ? topSignals.map(signalListItem).join("") : `<div class="empty">暂无正式信号</div>`;
  const discoveryRows = discoverySignalRows().slice(0, 8);
  $("workbenchDiscovery").innerHTML = discoveryRows.length ? discoveryRows.map(signalListItem).join("") : `<div class="empty">暂无题材发现提醒</div>`;
  $("todoList").innerHTML = buildTodos(data).map((item) => `<div class="todo">${escapeHtml(item)}</div>`).join("");
}

function buildTodos(data) {
  const rows = [];
  const diagnostics = data.signal_diagnostics || {};
  if ((data.quote_status.available_count || 0) === 0) rows.push("盘中 quote 尚未形成可用资金证据");
  if (data.benchmark.ok !== true) rows.push("基准状态异常，买入类信号应保持关闭");
  if ((diagnostics.deduped_signals_count || 0) > 0) rows.push(`${diagnostics.deduped_signals_count} 条候选信号被同主题/子题材合并`);
  if ((diagnostics.missing_evidence_themes_count || 0) > 0) rows.push(`${diagnostics.missing_evidence_themes_count} 个题材缺少启动证据，优先检查扩散率和历史有效性`);
  if ((diagnostics.blocked_themes_count || 0) > 0) rows.push(`${diagnostics.blocked_themes_count} 个题材处于卡位受阻，需要评估卡位和资金释放`);
  if ((diagnostics.discovery_reminders_count || 0) > 0) rows.push(`${diagnostics.discovery_reminders_count} 条题材发现 P2/P4 提醒待观察`);
  const memory = data.event_memory || {};
  if ((memory.visible_events_count || 0) === 0) rows.push("10 个交易日事件池为空，需检查资讯归并链路");
  const newsFetch = data.news_fetch || {};
  if (["fetch_failed", "fetch_error", "missing_fetch_script"].includes(newsFetch.status)) rows.push(`实时新闻补缺异常：${newsFetch.status}`);
  if ((data.signals_count || 0) > 0) rows.push(`${data.signals_count} 条信号待人工复核`);
  if (!rows.length) rows.push("暂无阻断项");
  return rows;
}

function signalListItem(signal) {
  const priority = String(signal.priority || "WATCH").toLowerCase();
  const isDiscovery = signal.candidate_type === "theme_discovery";
  const state = isDiscovery ? discoveryContext(signal) : transitionLabel(signal.from_state, signal.to_state);
  const score = signal.ranking_score ?? signal.score ?? 0;
  return `
    <button class="signal-item" data-theme-id="${escapeHtml(signal.theme_id)}" type="button">
      <span class="priority ${priority}">${escapeHtml(signal.priority || "WATCH")}</span>
      <strong>${escapeHtml(displayName(signal))}</strong>
      <span>${escapeHtml(state)}</span>
      <small>${formatNumber(score)} | ${escapeHtml(isDiscovery ? discoveryDriverLabel(signal.driver_type) : (signal.subtheme_signature || "generic"))} | ${escapeHtml(signal.why_now || signal.reason || "")}</small>
    </button>
  `;
}

function renderSignals() {
  if (!app.dashboard) return;
  const page = app.signalPage || { rows: [], total_count: 0, filtered_count: 0, source_revision: {} };
  const source = page.source_revision || {};
  const sourceLabel = [source.date || "", source.slot || "", source.path || ""].filter(Boolean).join(" | ");
  $("dailyMeta").textContent = sourceLabel || "暂无信号来源";
  renderPanelFreshness("signalsPanelStatus", "signals");
  renderSignalSourceControls();
  document.querySelectorAll(".filter").forEach((button) => {
    button.classList.toggle("active", button.dataset.priority === app.signalQuery.priority);
  });
  const rows = page.rows || [];
  const body = $("signalsBody");
  body.innerHTML = "";
  if (app.signalLoading) {
    $("dailyMeta").textContent = app.selectedSignalSource === "second_wave" ? "正在读取二波快照" : "正在读取信号";
    body.innerHTML = `<tr><td colspan="7">正在读取${app.selectedSignalSource === "second_wave" ? "二波筛选快照" : "信号数据"}…</td></tr>`;
    $("signalsPageMeta").textContent = "加载中";
    $("signalsPrevBtn").disabled = true;
    $("signalsNextBtn").disabled = true;
    return;
  }
  if (!rows.length) {
    body.innerHTML = `<tr><td colspan="7">暂无符合当前筛选条件的信号</td></tr>`;
  } else {
    for (const signal of rows) {
      const tr = document.createElement("tr");
      tr.className = "clickable-row";
      tr.dataset.themeId = signal.theme_id;
      const priority = String(signal.priority || "WATCH").toLowerCase();
      const isDiscovery = signal.candidate_type === "theme_discovery";
      const score = signal.ranking_score ?? signal.score ?? 0;
      const structure = isDiscovery ? discoveryWaveLabel(signal.wave_type) : (signal.subtheme_signature || "generic");
      const state = isDiscovery ? discoveryDriverLabel(signal.driver_type) : transitionLabel(signal.from_state, signal.to_state);
      const leaders = isDiscovery ? `确认 ${signal.intraday_metrics?.confirmed_count || 0}/${signal.intraday_metrics?.sample_size || 0}` : (signal.leader_pool || []).join(", ");
      tr.innerHTML = `
        <td><span class="priority ${priority}">${escapeHtml(signal.priority || "WATCH")}</span></td>
        <td><strong>${escapeHtml(displayName(signal))}</strong><br><small>${escapeHtml(signalTypeLabel(signal.signal_type))} | ${escapeHtml(structure)}</small></td>
        <td>${escapeHtml(state)}</td>
        <td>${formatNumber(score)}<br><small>${isDiscovery ? `事件 ${formatNumber(signal.event_score)} / 资金 ${formatNumber(signal.capital_score)}` : `有效 ${formatNumber(signal.effective_score)}`}</small></td>
        <td>${escapeHtml(leaders)}</td>
        <td>${escapeHtml(signal.why_now || signal.reason || "")}</td>
        <td>${isDiscovery ? "观察提醒" : renderReviewActions(signal)}</td>
      `;
      body.appendChild(tr);
    }
  }
  const currentPage = Number(page.page || app.signalQuery.page || 1);
  const pageSize = Number(page.page_size || app.signalQuery.pageSize || 50);
  const filteredCount = Number(page.filtered_count || 0);
  const totalCount = Number(page.total_count || 0);
  const startRow = filteredCount ? (currentPage - 1) * pageSize + 1 : 0;
  const endRow = Math.min(currentPage * pageSize, filteredCount);
  $("signalsPageMeta").textContent = `筛选后 ${filteredCount} / 总计 ${totalCount} | 当前 ${startRow}-${endRow}`;
  $("signalsPrevBtn").disabled = currentPage <= 1;
  $("signalsNextBtn").disabled = currentPage * pageSize >= filteredCount;
}

function renderSignalSourceControls() {
  const screening = app.secondWaveScreening;
  document.querySelectorAll("[data-signal-source]").forEach((button) => {
    button.classList.toggle("active", button.dataset.signalSource === app.selectedSignalSource);
    if (button.dataset.signalSource === "second_wave") {
      button.disabled = !screening;
    }
  });
  const meta = $("signalSourceMeta");
  if (!meta) return;
  const page = app.signalPage || {};
  meta.className = "";
  if (app.selectedSignalSource === "second_wave") {
    if (app.signalLoading) {
      meta.textContent = "正在读取二波筛选快照…";
      meta.classList.add("loading");
      return;
    }
    const freshness = guiState.signalFreshness(page);
    const freshnessLabels = { fresh: "已更新", delayed: "更新延迟", stale: "数据已过期", unavailable: "暂无快照" };
    const sourceTime = page.source_as_of ? formatTaskTime(page.source_as_of) : "-";
    const generatedTime = page.snapshot_generated_at ? formatTaskTime(page.snapshot_generated_at) : "-";
    const nextTime = page.next_refresh_at ? formatTaskTime(page.next_refresh_at) : "-";
    const refreshFailed = page.refresh_status?.status === "failed" ? ` | 后台失败：${page.refresh_status.error || "未知错误"}` : "";
    meta.classList.add(`freshness-${freshness.state}`);
    meta.textContent = `二波筛选 ${page.snapshot_selected_count ?? page.filtered_count ?? 0}/${page.snapshot_input_count ?? page.total_count ?? 0} | ${freshnessLabels[freshness.state]} | 数据 ${sourceTime} | 生成 ${generatedTime} | 下一轮 ${nextTime}${refreshFailed}`;
    return;
  }
  if (app.selectedSignalSource === "discovery") {
    meta.textContent = `题材发现 ${page.filtered_count || 0}/${page.total_count || 0} | 新题材、二波与第一波延续分型`;
    return;
  }
  meta.textContent = `正式信号 ${page.filtered_count || 0}/${page.total_count || 0} | 当前交易决策源`;
}

function renderCandidateSignals() {
  const body = $("candidateSignalsBody");
  if (!body) return;
  const candidates = app.dashboard?.signal_candidates || [];
  body.innerHTML = "";
  if (!candidates.length) {
    body.innerHTML = `<tr><td colspan="7">暂无候选信号诊断</td></tr>`;
    return;
  }
  for (const candidate of candidates.slice(0, 80)) {
    const tr = document.createElement("tr");
    if (candidate.theme_id) {
      tr.className = "clickable-row";
      tr.dataset.themeId = candidate.theme_id;
    }
    const isDiscovery = candidate.candidate_type === "theme_discovery";
    const status = isDiscovery ? "discovery" : (candidate.emitted ? "emitted" : (candidate.deduped ? "deduped" : "candidate"));
    const context = discoveryContext(candidate);
    tr.innerHTML = `
      <td><span class="status-pill ${escapeHtml(status)}">${escapeHtml(isDiscovery ? "题材发现" : statusLabel(status))}</span></td>
      <td><strong>${escapeHtml(displayName(candidate))}</strong><br><small>${escapeHtml(context || candidate.theme_id || "")}</small></td>
      <td>${escapeHtml(isDiscovery ? discoveryWaveLabel(candidate.wave_type) : (candidate.subtheme_signature || "generic"))}</td>
      <td>${escapeHtml(signalTypeLabel(candidate.signal_type))}<br><small>${escapeHtml(candidate.priority || "")}</small></td>
      <td>${escapeHtml(isDiscovery ? discoveryDriverLabel(candidate.driver_type) : transitionLabel(candidate.from_state, candidate.to_state))}<br><small>${escapeHtml(isDiscovery ? candidate.reason || "" : triggerLabel(candidate.trigger_type))}</small></td>
      <td>${escapeHtml(evidenceSummary(candidate))}</td>
      <td>${escapeHtml(candidate.news_coverage_gap ? "资讯覆盖可能缺失" : (candidate.dedupe_reason ? "同主题/子题材/状态合并" : "-"))}</td>
    `;
    body.appendChild(tr);
  }
}

function renderReview() {
  renderPanelFreshness("reviewPanelStatus", "review");
  const review = app.review || { signals: [], workload: {} };
  const workload = review.workload || {};
  const priority = workload.priority_pending || {};
  $("reviewPending").textContent = String(workload.pending_count ?? 0);
  $("reviewHighPriority").textContent = `${priority.P0 || 0}/${priority.P1 || 0}`;
  $("reviewDone").textContent = String(workload.reviewed_count ?? 0);
  $("reviewExpired").textContent = String(workload.expired_pending_count ?? 0);
  $("reviewLedgerPath").textContent = review.ledger_path || "-";
  renderLLMPreReviewTaskStatus();
  const rows = review.signals || [];
  const body = $("reviewBody");
  body.innerHTML = "";
  if (!rows.length) {
    body.innerHTML = `<tr><td colspan="7">暂无待复核信号</td></tr>`;
    return;
  }
  for (const signal of rows) {
    const tr = document.createElement("tr");
    tr.className = signal.theme_id ? "clickable-row" : "";
    if (signal.theme_id) tr.dataset.themeId = signal.theme_id;
    const priorityClass = String(signal.priority || "WATCH").toLowerCase();
    const decision = signal.latest_decision || {};
    tr.innerHTML = `
      <td><span class="review-status ${escapeHtml(signal.review_status || "pending")}">${escapeHtml(reviewStatusLabel(signal.review_status))}</span></td>
      <td><span class="priority ${priorityClass}">${escapeHtml(signal.priority || "WATCH")}</span></td>
      <td><strong>${escapeHtml(displayName(signal))}</strong><br><small>${escapeHtml(signal.signal_id || "")}</small></td>
      <td>${formatNumber(signal.ranking_score)}<br><small>有效 ${formatNumber(signal.effective_score)}</small></td>
      <td>${escapeHtml(signal.why_now || "")}</td>
      <td>
        ${renderLLMPreReview(signal.llm_pre_review || {})}
        <div class="human-decision-line">${decision.action ? `<strong>${escapeHtml(reviewActionLabel(decision.action))}</strong><br><small>${escapeHtml(decision.reason || "")}</small>` : "未复核"}</div>
      </td>
      <td>${renderReviewActions(signal)}</td>
    `;
    body.appendChild(tr);
  }
}

function renderLLMPreReview(review) {
  if (!review || !Object.keys(review).length) {
    return `<div class="pre-review empty">未预复核</div>`;
  }
  const news = review.external_news || {};
  return `
    <div class="pre-review">
      <div class="pre-review-head">
        <span class="status-pill ${escapeHtml(preReviewClass(review.conclusion))}">${escapeHtml(review.conclusion || "证据不足")}</span>
        <small>${escapeHtml(review.confidence || "低")} | ${escapeHtml(review.created_at || review.timestamp || "")}</small>
      </div>
      ${renderTextList("正方", review.bull_case || [])}
      ${renderTextList("反方", review.bear_case || [])}
      ${renderTextList("缺口", review.data_gaps || [])}
      ${renderPreReviewNews(news)}
    </div>
  `;
}

function preReviewClass(conclusion) {
  const text = String(conclusion || "");
  if (text.includes("确认")) return "succeeded";
  if (text.includes("否决")) return "failed";
  if (text.includes("观察")) return "running";
  return "blocked";
}

function renderReviewActions(signal) {
  const signalId = escapeHtml(signal.signal_id || "");
  if (!signalId) return "-";
  return `
    <div class="review-actions">
      <button class="mini-button approve" data-review-signal="${signalId}" data-review-action="approve_signal" type="button">确认</button>
      <button class="mini-button reject" data-review-signal="${signalId}" data-review-action="reject_signal" type="button">否决</button>
      <button class="mini-button" data-review-signal="${signalId}" data-review-action="downgrade_priority" type="button">降级</button>
      <button class="mini-button" data-review-signal="${signalId}" data-review-action="add_evidence" type="button">补证据</button>
    </div>
  `;
}

function reviewStatusLabel(status) {
  return status === "reviewed" ? "已复核" : "待复核";
}

function reviewActionLabel(action) {
  const labels = {
    approve_signal: "确认信号",
    reject_signal: "否决信号",
    downgrade_priority: "降级",
    upgrade_priority: "升级",
    mark_false_positive: "标记误报",
    mark_missed_opportunity: "标记错过",
    add_evidence: "补充证据",
    force_watch: "强制观察",
  };
  return labels[action] || action || "-";
}

function evidenceTypeLabel(type) {
  const labels = {
    news: "催化",
    leader: "龙头",
    relative_strength: "相对强度",
    breadth: "扩散",
    breadth_delta: "扩散增强",
    event_reaction: "事件反应",
    effectiveness: "历史有效性",
    chip_cooling: "筹码冷却",
    weak_price: "弱价格反应",
    intraday_capital: "盘中资金",
    ranking_features: "排序特征",
    benchmark_invalid: "基准异常",
    counter: "反证据",
  };
  return labels[type] || type || "-";
}

function evidenceSummary(item) {
  const details = item.evidence_details || [];
  const titles = [];
  const scores = [];
  for (const detail of details) {
    const value = detail.value || {};
    for (const event of value.events || []) {
      if (event.title) titles.push(event.title);
    }
    for (const score of value.scores || []) {
      if (score.code) scores.push(`${score.code} ${formatSignedPercent(score.return ?? score.change_pct)}`);
    }
  }
  const pieces = [...titles.slice(0, 2), ...scores.slice(0, 3)];
  return pieces.length ? pieces.join("；") : (item.evidence_ids || []).join(", ");
}

function renderEventEvidence(value) {
  const events = value.events || [];
  if (!events.length) return "";
  return `
    <div class="evidence-subtable">
      <h4>事件来源</h4>
      ${events.slice(0, 8).map((event) => `
        <div class="evidence-event">
          <strong>${escapeHtml(event.title || event.summary || event.text || "-")}</strong>
          <small>${escapeHtml(event.date || "")} | ${escapeHtml(event.source || "")}</small>
          ${event.summary ? `<p>${escapeHtml(event.summary)}</p>` : ""}
          ${event.text ? `<p>${escapeHtml(event.text)}</p>` : ""}
        </div>
      `).join("")}
    </div>
  `;
}

function renderScoreEvidence(value) {
  const scores = value.scores || [];
  if (!scores.length) return "";
  return `
    <div class="table-wrap compact-table evidence-subtable">
      <h4>涨跌与资金证据</h4>
      <table>
        <thead><tr><th>代码</th><th>涨跌</th><th>基准</th><th>超额</th><th>成交额/量比</th></tr></thead>
        <tbody>${scores.slice(0, 10).map((score) => `
          <tr>
            <td>${escapeHtml(score.code || "")}</td>
            <td>${escapeHtml(formatSignedPercent(score.return ?? score.change_pct))}</td>
            <td>${escapeHtml(formatSignedPercent(score.benchmark_return))}</td>
            <td>${escapeHtml(formatSignedPercent(score.rs ?? score.capital_score))}</td>
            <td>${escapeHtml(formatAmount(score.amount ?? score.amount_ratio))}</td>
          </tr>
        `).join("")}</tbody>
      </table>
    </div>
  `;
}

function renderHotThemes() {
  const body = $("hotThemesBody");
  if (!body) return;
  const rows = app.radar?.hot_themes || [];
  body.innerHTML = "";
  if (!rows.length) {
    body.innerHTML = `<tr><td colspan="6">暂无热门题材</td></tr>`;
    return;
  }
  for (const theme of rows) {
    const tr = document.createElement("tr");
    tr.className = theme.theme_id ? "clickable-row" : "";
    if (theme.theme_id) tr.dataset.themeId = theme.theme_id;
    tr.innerHTML = `
      <td>${escapeHtml(theme.rank || "-")}</td>
      <td><strong>${escapeHtml(theme.name || "-")}</strong></td>
      <td><span class="status-pill ${escapeHtml(theme.status || "hot")}">${escapeHtml(statusLabel(theme.status || "hot"))}</span></td>
      <td>${formatPercent(theme.capital_share || theme.share)}</td>
      <td>${theme.trade_signal_priority ? `<span class="priority ${String(theme.trade_signal_priority).toLowerCase()}">${escapeHtml(theme.trade_signal_priority)}</span>` : "无"}</td>
      <td>${escapeHtml(theme.diagnosis || "")}</td>
    `;
    body.appendChild(tr);
  }
}

function renderRotationRadar() {
  renderPanelFreshness("rotationPanelStatus", "radar");
  const radar = app.radar || {};
  const attentionState = $("rotationAttentionState");
  if (!attentionState) return;
  const rows = radar.hot_themes || [];
  const rotationRows = radar.side_feedback_themes || [];
  const leading = rows.find((theme) => theme.status === "leading") || rows[0] || {};
  $("rotationAttentionState").textContent = statusLabel(radar.attention_state || "unknown");
  $("rotationMainTheme").textContent = leading.name || "-";
  $("rotationCandidateCount").textContent = String(rotationRows.length);
  $("rotationExecutableCount").textContent = String(radar.executable_signals_count || 0);
  const summary = $("rotationSummary");
  summary.innerHTML = rotationRows.length
    ? rotationRows.slice(0, 3).map((theme) => `
      <button class="rotation-note" data-theme-id="${escapeHtml(theme.theme_id || "")}" type="button">
        <strong>${escapeHtml(theme.name || "-")}</strong>
        <span>支线反馈分 ${sideFeedbackScore(theme)}，${escapeHtml(sideFeedbackReason(theme))}</span>
      </button>
    `).join("")
    : `<div class="empty">暂无轮动观察候选</div>`;
  const body = $("rotationCandidatesBody");
  body.innerHTML = "";
  if (!rotationRows.length) {
    body.innerHTML = `<tr><td colspan="8">暂无支线反馈候选</td></tr>`;
  } else {
    for (const theme of rotationRows) {
      const tr = document.createElement("tr");
      tr.className = theme.theme_id ? "clickable-row" : "";
      if (theme.theme_id) tr.dataset.themeId = theme.theme_id;
      tr.innerHTML = `
        <td><strong>${escapeHtml(theme.name || "-")}</strong></td>
        <td>${escapeHtml(theme.rank || "-")}</td>
        <td>${sideFeedbackScore(theme)}<br><small>${escapeHtml(intradayFeedbackText(theme))}</small></td>
        <td>${escapeHtml(evidenceList(theme.available_evidence))}</td>
        <td>${escapeHtml(evidenceList(theme.missing_evidence))}</td>
        <td><span class="status-pill ${theme.blocked_before ? "blocked" : "hot"}">${theme.blocked_before ? "曾受阻" : "低位反馈"}</span></td>
        <td>${escapeHtml(sideFeedbackReason(theme))}</td>
      `;
      body.appendChild(tr);
    }
  }
  const hot = $("rotationHotThemes");
  hot.innerHTML = rows.slice(0, 12).map((theme) => `
    <button class="rotation-card" data-theme-id="${escapeHtml(theme.theme_id || "")}" type="button">
      <div class="rotation-card-head">
        <span class="status-pill ${escapeHtml(theme.status || "hot")}">${escapeHtml(statusLabel(theme.status || "hot"))}</span>
        <small>${formatPercent(theme.capital_share || theme.share)} | ${theme.trade_signal_priority ? escapeHtml(theme.trade_signal_priority) : "无交易信号"}</small>
      </div>
      <strong>${escapeHtml(theme.rank || "-")}. ${escapeHtml(theme.name || "-")}</strong>
      <div class="rotation-state-lines">
        ${radarTransitionLine(theme.radar_transition)}
        ${lifecycleTransitionLine(theme.lifecycle_transition)}
      </div>
    </button>
  `).join("") || `<div class="empty">暂无市场热度数据</div>`;
}

function sideFeedbackScore(theme) {
  return formatNumber(theme.side_feedback_score ?? theme.rotation_score ?? 0);
}

function sideFeedbackReason(theme) {
  const base = theme.side_feedback_reason || theme.diagnosis || "";
  const intraday = intradayReasonText(theme.intraday_reason);
  return intraday ? `${base}，${intraday}` : base;
}

function intradayFeedbackText(theme) {
  const metrics = theme.intraday_metrics || {};
  if (!metrics.available) return "-";
  const score = formatNumber(theme.intraday_score || 0);
  const breadth = formatPercent(metrics.confirmed_breadth || 0);
  const positive = formatPercent(metrics.positive_ratio || 0);
  const avg = formatPercent(metrics.avg_change_pct || 0);
  return `盘中 ${score} | 扩散 ${breadth} | 上涨 ${positive} | 均 ${avg}`;
}

function intradayReasonText(reason) {
  const labels = {
    weak_intraday_breadth: "盘中扩散偏弱",
    weak_intraday_avg_change: "盘中均涨幅偏弱",
    intraday_breadth_confirmed: "盘中扩散确认",
  };
  return labels[reason] || "";
}

function radarTransitionLine(transition) {
  const row = transition || {};
  const toStatus = row.to_status ? statusLabel(row.to_status) : "暂无";
  if (!row.changed || !row.from_status) {
    const basis = row.basis || row.reason || "暂无切换记录";
    return `
      <div class="rotation-state-line">
        <span>轮动</span>
        <strong>当前：${escapeHtml(toStatus)}</strong>
        <small>${escapeHtml(basis)}</small>
      </div>
    `;
  }
  const fromStatus = statusLabel(row.from_status);
  const date = row.changed_at_display || row.changed_at || "暂无日期";
  const basis = row.basis || row.reason || "暂无依据";
  return `
    <div class="rotation-state-line">
      <span>轮动</span>
      <strong>${escapeHtml(fromStatus)} -> ${escapeHtml(toStatus)}</strong>
      <small>${escapeHtml(date)} | ${escapeHtml(basis)}</small>
    </div>
  `;
}

function lifecycleTransitionLine(transition) {
  const row = transition || {};
  const fromState = row.from_state ? stateLabel(row.from_state) : "暂无";
  const toState = row.to_state ? stateLabel(row.to_state) : "暂无";
  const date = row.changed_at_display || row.changed_at || "暂无日期";
  const basis = row.basis || "暂无依据";
  const evidence = row.evidence_count ? ` | 证据 ${row.evidence_count}` : "";
  return `
    <div class="rotation-state-line">
      <span>生命周期</span>
      <strong>${escapeHtml(fromState)} -> ${escapeHtml(toState)}</strong>
      <small>${escapeHtml(date)} | ${escapeHtml(basis)}${escapeHtml(evidence)}</small>
    </div>
  `;
}

function evidenceList(values) {
  const rows = Array.isArray(values) ? values : [];
  return rows.length ? rows.slice(0, 4).map((item) => metricLabels[item] || item).join(" / ") : "-";
}

async function selectTheme(themeId) {
  if (!themeId) return;
  app.selectedThemeId = themeId;
  const detail = await api(`/api/theme-detail?theme_id=${encodeURIComponent(themeId)}`);
  app.themeDetail = detail;
  const expectedRevision = sourceIdentity(app.dashboard?.active_signal_source);
  const detailRevision = sourceIdentity(detail.active_signal_source);
  setPanelStatus("themeDetail", !expectedRevision || !detailRevision || expectedRevision === detailRevision, "数据版本不一致");
  showPage("theme");
  renderThemeDetail();
}

function renderThemeDetail() {
  renderPanelFreshness("themePanelStatus", "themeDetail");
  const detail = app.themeDetail;
  if (!detail) return;
  const signal = detail.latest_signal || {};
  $("themeTitle").textContent = displayName({ display_name: signal.display_name || detail.display_name, theme_name: detail.theme_name, theme_id: detail.theme_id });
  $("themeMeta").textContent = `${detail.theme_id} | ${detail.timeline_count || 0} 个演进节点`;
  $("themeOverview").innerHTML = `
    <div class="detail-grid">
      <div><span>优先级</span><strong>${escapeHtml(signal.priority || "-")}</strong></div>
      <div><span>状态</span><strong>${escapeHtml(transitionLabel(signal.from_state, signal.to_state))}</strong></div>
      <div><span>排名分</span><strong>${formatNumber(signal.ranking_score)}</strong></div>
      <div><span>有效性</span><strong>${formatNumber(signal.effective_score)}</strong></div>
    </div>
    ${renderSecondWaveSummary(detail.second_wave || {})}
    <div class="narrative">${escapeHtml(signal.why_now || "暂无 why_now")}</div>
    ${signal.signal_id ? `<div class="review-actions detail-review">${renderReviewActions(signal)}</div>` : ""}
    ${renderLLMReviewActions(detail)}
    ${renderLLMReviews(detail.llm_reviews || [])}
  `;
  $("themeTimeline").innerHTML = detail.timeline.length ? detail.timeline.map(timelineItem).join("") : `<div class="empty">暂无时间线</div>`;
  $("themeEvidence").innerHTML = renderEvidenceGroups(detail.evidence_groups || {});
  $("themePool").innerHTML = renderPools(detail.pools || {});
}

function renderSecondWaveSummary(summary) {
  if (!summary || summary.stage === "none") return "";
  return `
    <section class="evidence-group second-wave-summary">
      <h3>二次发酵判断</h3>
      <article class="evidence-card">
        <strong>${escapeHtml(summary.stage_label || summary.stage || "-")}</strong>
        <p>旧逻辑是否重新具备赚钱驱动，必须同时看历史有效性、冷却程度、事件后反应、扩散和追高风险。</p>
        <div class="metric-tags">${renderMetrics({
          second_wave_score: summary.score || 0,
          event_reaction: summary.event_reaction || 0,
          chip_cooling: summary.chip_cooling || 0,
          historical_hit_rate: summary.historical_hit_rate || 0,
          pre_runup_risk: summary.pre_runup_risk || 0,
        })}</div>
        ${summary.event_time ? `<p class="status-line">事件锚点：${escapeHtml(summary.event_time)}</p>` : ""}
        ${renderSecondWaveEvents(summary.news_events || [])}
        ${renderSecondWaveScores(summary.price_scores || [])}
        ${renderSecondWaveHistory(summary.history_samples || [])}
      </article>
    </section>
  `;
}

function renderLLMReviewActions(detail) {
  if (!detail?.theme_id) return "";
  const resurrection = needsSecondWaveReview(detail);
  return `
    <section class="llm-panel">
      <div>
        <h3>LLM 复核</h3>
        <p>只做解释、质疑和人工核对清单，不触发状态、优先级或交易信号。</p>
      </div>
      <div class="review-actions">
        <button class="mini-button" data-llm-review="${escapeHtml(detail.theme_id)}" data-llm-task="state_explain" type="button">状态解释</button>
        ${resurrection ? `<button class="mini-button" data-llm-review="${escapeHtml(detail.theme_id)}" data-llm-task="resurrection_review" type="button">复燃复核</button>` : ""}
      </div>
    </section>
  `;
}

function needsSecondWaveReview(detail) {
  const signal = detail.latest_signal || {};
  const secondWave = detail.second_wave || {};
  return signal.from_state === "dormant" || ["resurrection", "fake_rebound"].includes(signal.to_state) || (secondWave.stage && secondWave.stage !== "none");
}

function renderLLMReviews(rows) {
  if (!rows.length) return "";
  return `
    <section class="llm-reviews">
      <h3>LLM 历史复核</h3>
      ${rows.slice().reverse().slice(0, 8).map((review) => `
        <details class="llm-review-card">
          <summary>
            <strong>${escapeHtml(llmTaskLabel(review.task))}</strong>
            <span>${escapeHtml(review.timestamp || "")} | ${review.can_trigger_state ? "可触发" : "非触发"}</span>
          </summary>
          <div class="metric-tags">${renderMetrics(review.prompt_summary || {})}</div>
          ${renderStructuredLLMReview(review.structured || {})}
          ${renderLLMResponse(review.response)}
          <small>${escapeHtml(review._source_path || "")}</small>
        </details>
      `).join("")}
    </section>
  `;
}

function renderStructuredLLMReview(structured) {
  if (!structured || !Object.keys(structured).length) return "";
  if (structured.schema_version === "human_pre_review_v1") {
    return renderStructuredPreReview(structured);
  }
  const rows = [
    ["逻辑强度", formatNumber(structured.logic_strength)],
    ["催化有效性", structured.catalyst_effectiveness || "-"],
    ["资金确认", structured.capital_confirmation || "-"],
    ["仓位风险", structured.position_risk || "-"],
  ];
  return `
    <div class="llm-structured">
      <p>${escapeHtml(structured.state_explanation || "暂无结构化解释")}</p>
      <div class="detail-grid">${rows.map(([label, value]) => `<div><span>${escapeHtml(label)}</span><strong>${escapeHtml(value)}</strong></div>`).join("")}</div>
      ${renderTextList("证据缺口", structured.evidence_gaps || [])}
      ${renderTextList("观察触发", structured.watch_triggers || [])}
      ${renderTextList("人工核对", structured.human_checklist || [])}
    </div>
  `;
}

function renderStructuredPreReview(structured) {
  const facts = structured.objective_facts || {};
  const metrics = facts.objective_metrics || {};
  const news = structured.external_news || {};
  return `
    <div class="llm-structured pre-review-detail">
      <p><strong>${escapeHtml(structured.conclusion || "证据不足")}</strong> | 置信度 ${escapeHtml(structured.confidence || "低")} | 人工复核辅助，不触发状态</p>
      <div class="detail-grid">
        <div><span>优先级</span><strong>${escapeHtml(facts.priority || "-")}</strong></div>
        <div><span>排序分</span><strong>${formatNumber(facts.ranking_score)}</strong></div>
        <div><span>资金强度</span><strong>${formatNumber(metrics.capital_intensity)}</strong></div>
        <div><span>扩散</span><strong>${formatNumber(metrics.breadth)}</strong></div>
      </div>
      ${renderTextList("正方", structured.bull_case || [])}
      ${renderTextList("反方", structured.bear_case || [])}
      ${renderTextList("缺失数据", structured.data_gaps || [])}
      ${renderTextList("人工核对", structured.human_checklist || [])}
      ${renderPreReviewNews(news)}
    </div>
  `;
}

function renderTextList(title, rows) {
  if (!rows.length) return "";
  return `<div class="status-line"><strong>${escapeHtml(title)}：</strong>${rows.map((row) => `<span class="tag">${escapeHtml(row)}</span>`).join("")}</div>`;
}

function renderPreReviewNews(news) {
  if (!news || !news.enabled) return `<small>本地新闻：关闭</small>`;
  const items = Array.isArray(news.items) ? news.items : [];
  const sourceLabel = news.source === "local_news" ? "本地新闻" : "本地新闻";
  return `
    <div class="pre-review-news">
      <small>${escapeHtml(sourceLabel)}：${escapeHtml(news.status || "enabled")} | ${items.length} 条</small>
      ${items.slice(0, 3).map((item) => `
        <div class="pre-review-news-item">
          <strong>${escapeHtml(item.title || item.summary || "-")}</strong>
          <small>${escapeHtml(item.published_at || "")} | ${escapeHtml(item.source || "")}</small>
        </div>
      `).join("")}
    </div>
  `;
}

function renderLLMResponse(response) {
  if (!response) return `<div class="empty">暂无响应</div>`;
  const payload = compactLLMResponse(response);
  return `<pre>${escapeHtml(JSON.stringify(payload, null, 2))}</pre>`;
}

function compactLLMResponse(response) {
  if (!response || typeof response !== "object") return response;
  const copy = { ...response };
  if (copy.user && String(copy.user).length > 1200) copy.user = `${String(copy.user).slice(0, 1200)}...`;
  if (copy.system && String(copy.system).length > 500) copy.system = `${String(copy.system).slice(0, 500)}...`;
  return copy;
}

function llmTaskLabel(task) {
  const labels = {
    state_explain: "状态解释",
    resurrection_review: "复燃复核",
    human_pre_review_synthesis: "人工预复核",
    human_pre_review_bull: "预复核正方",
    human_pre_review_bear: "预复核反方",
    human_pre_review_news: "外部新闻调查",
    pool_proposal: "股池建议",
    human_briefing: "人工简报",
    thesis_update: "逻辑更新",
  };
  return labels[task] || task || "-";
}

function renderSecondWaveEvents(events) {
  if (!events.length) return "";
  return `
    <div class="second-wave-evidence">
      <h4>催化新闻</h4>
      ${events.slice(0, 5).map((event) => `
        <div class="evidence-event">
          <strong>${escapeHtml(event.title || "-")}</strong>
          <small>${escapeHtml(event.date || "")} | ${escapeHtml(event.source || "")}</small>
          ${event.summary ? `<p>${escapeHtml(event.summary)}</p>` : ""}
        </div>
      `).join("")}
    </div>
  `;
}

function renderSecondWaveScores(scores) {
  if (!scores.length) return "";
  return `
    <div class="table-wrap compact-table second-wave-evidence">
      <h4>涨跌与资金样本</h4>
      <table>
        <thead><tr><th>代码</th><th>证据</th><th>涨跌</th><th>基准</th><th>超额</th><th>成交额/量比</th></tr></thead>
        <tbody>${scores.slice(0, 8).map((score) => `
          <tr>
            <td>${escapeHtml(score.code || "")}</td>
            <td>${escapeHtml(evidenceTypeLabel(score.evidence_type || ""))}</td>
            <td>${escapeHtml(formatSignedPercent(score.return ?? score.change_pct))}</td>
            <td>${escapeHtml(formatSignedPercent(score.benchmark_return))}</td>
            <td>${escapeHtml(formatSignedPercent(score.rs ?? score.capital_score))}</td>
            <td>${escapeHtml(formatAmount(score.amount ?? score.amount_ratio))}</td>
          </tr>
        `).join("")}</tbody>
      </table>
    </div>
  `;
}

function renderSecondWaveHistory(samples) {
  if (!samples.length) return "";
  return `
    <div class="second-wave-evidence">
      <h4>历史相似样本</h4>
      <div class="tag-list">${samples.slice(0, 8).map((item) => `<span class="tag">${escapeHtml(item)}</span>`).join("")}</div>
    </div>
  `;
}

function timelineItem(item) {
  return `
    <div class="timeline-item ${escapeHtml(item.type)}">
      <div class="timeline-time">
        <strong>北京时间 ${escapeHtml(item.display_time_local || item.timestamp || "-")}</strong>
        <small>${escapeHtml(item.source_id || "")}</small>
      </div>
      <div>
        <strong>${escapeHtml(timelineTitle(item))}</strong>
        <span>${escapeHtml(item.layer || item.type || "")}</span>
        <p>${escapeHtml(timelineDescription(item))}</p>
        <div class="timeline-details">${renderMetrics(item.details || {})}</div>
        <small>${escapeHtml(item.source_path || "")}</small>
      </div>
    </div>
  `;
}

function renderEvidenceGroups(groups) {
  const entries = Object.entries(groups);
  if (!entries.length) return `<div class="empty">暂无证据</div>`;
  const detailRows = app.themeDetail?.evidence_details || [];
  return entries.map(([name, rows]) => `
    <section class="evidence-group">
      <h3>${escapeHtml(name)}</h3>
      ${(rows || []).length ? rows.map((item) => `
        <article class="evidence-card">
          <strong>${escapeHtml(item.title || "-")}</strong>
          <p>${escapeHtml(item.claim || "")}</p>
          <div class="metric-tags">${renderMetrics(item.metrics || {})}</div>
        </article>
      `).join("") : `<div class="empty">暂无</div>`}
    </section>
  `).join("") + renderEvidenceDetails(detailRows);
}

function timelineTitle(item) {
  if (item.type === "signal") {
    const payload = item.payload || {};
    return `${payload.priority || ""} ${signalTypeLabel(payload.signal_type)} ${displayName(payload)}`.trim();
  }
  if (item.type === "state" && String(item.title || "").includes(" -> ")) {
    const [fromState, toState] = String(item.title).split(" -> ");
    return transitionLabel(fromState, toState);
  }
  if (item.type === "pool") {
    const pool = String(item.title || "").replace(" changed", "");
    return `${poolLabel(pool)}变化`;
  }
  if (item.type === "human") return reviewActionLabel(item.title);
  return item.title || "-";
}

function timelineDescription(item) {
  if (item.type === "state") return triggerLabel(item.description);
  if (item.type === "pool") {
    const text = String(item.description || "");
    return text.replace("added:", "新增：").replace("removed:", "移除：");
  }
  return item.description || "";
}

function poolLabel(pool) {
  const labels = {
    leader_pool: "龙头池",
    sector_equal_pool: "核心/等权池",
    core_pool: "核心池",
    watch_pool: "观察池",
  };
  return labels[pool] || pool || "股池";
}

function renderEvidenceDetails(rows) {
  if (!rows.length) return `<section class="evidence-group"><h3>证据明细</h3><div class="empty">暂无 raw detail</div></section>`;
  return `
    <section class="evidence-group">
      <h3>证据明细</h3>
      ${rows.map((item) => `
        <details class="evidence-detail">
          <summary>
            <strong>${escapeHtml(item.evidence_id || "-")}</strong>
            <span>${escapeHtml(evidenceTypeLabel(item.evidence_type))} | ${escapeHtml(item.group || "")} | 信号 ${escapeHtml(item.source_signal_id || "")}</span>
          </summary>
          <p>${escapeHtml(item.claim || "")}</p>
          <div class="metric-tags">${renderMetrics(item.metrics || {})}</div>
          ${renderEventEvidence(item.value || item.raw_payload?.value || {})}
          ${renderScoreEvidence(item.value || item.raw_payload?.value || {})}
          <pre>${escapeHtml(JSON.stringify(item.raw_payload || item.raw_signal || item, null, 2))}</pre>
        </details>
      `).join("")}
    </section>
  `;
}

function renderPools(pools) {
  const sections = [
    ["leader_pool", "龙头池"],
    ["sector_equal_pool", "核心/等权池"],
    ["core_pool", "核心池"],
    ["watch_pool", "观察池"],
  ];
  return sections.map(([key, title]) => {
    const rows = pools[key] || [];
    if (!rows.length) return "";
    return `
      <section class="pool-section">
        <h3>${title}</h3>
        <div class="table-wrap compact-table">
          <table>
            <thead><tr><th>代码</th><th>名称</th><th>行业</th><th>概念</th></tr></thead>
            <tbody>${rows.map((row) => `
              <tr>
                <td>${escapeHtml(row.code || "")}</td>
                <td><strong>${escapeHtml(row.name || "")}</strong></td>
                <td>${escapeHtml(row.industry || "")}</td>
                <td>${escapeHtml((row.concepts || []).join(", "))}</td>
              </tr>
            `).join("")}</tbody>
          </table>
        </div>
      </section>
    `;
  }).join("") || `<div class="empty">暂无股池</div>`;
}

function renderRuns() {
  const tasks = app.tasks.available || [];
  renderSchedulerCards();
  $("runCards").innerHTML = tasks.map((task) => `
    <article class="run-card">
      <div>
        <h3>${escapeHtml(task.label)}</h3>
        <p>${escapeHtml(task.purpose)}</p>
      </div>
      <dl>
        <dt>时机</dt><dd>${escapeHtml(task.when_to_use)}</dd>
        <dt>产物</dt><dd>${escapeHtml(task.outputs)}</dd>
        <dt>风险</dt><dd>${escapeHtml(task.risk)}</dd>
      </dl>
      <button data-run-task="${escapeHtml(task.name)}" type="button">运行</button>
    </article>
  `).join("");
  renderTasks(app.tasks.running || []);
  renderLatestArtifacts(app.tasks.artifacts || []);
}

function renderSchedulerCards() {
  const node = $("schedulerCards");
  if (!node) return;
  const scheduler = app.status?.scheduler || {};
  const rows = scheduler.tasks || [];
  const queryMeta = scheduler.queried_by || scheduler.status_error ? `
    <p><strong>查询账户</strong>：${escapeHtml(scheduler.queried_by || "未知")}${scheduler.status_error ? `；<span class="bad">${escapeHtml(scheduler.status_error)}</span>` : ""}</p>
  ` : "";
  node.innerHTML = queryMeta + (rows.length ? rows.map((task) => `
    <article class="run-card">
      <div>
        <h3>${escapeHtml(task.label || task.name)}</h3>
        <p>${escapeHtml(task.description || "")}</p>
      </div>
      <dl>
        <dt>状态</dt><dd>${task.enabled ? "已启用" : "已停用"}</dd>
        <dt>安装</dt><dd>${escapeHtml(statusLabel(schedulerInstallStatus(task)))}${task.state ? ` / ${escapeHtml(statusLabel(task.state))}` : ""}</dd>
        <dt>时间</dt><dd>${escapeHtml((task.times || []).join(", "))}</dd>
        <dt>下次运行</dt><dd>${escapeHtml(task.next_run_time || "-")}</dd>
        <dt>上次运行</dt><dd>${escapeHtml(task.last_run_time || "-")}${task.last_task_result !== undefined ? ` / 结果 ${escapeHtml(task.last_task_result)}` : ""}</dd>
        <dt>脚本</dt><dd>${escapeHtml(task.script || "")}</dd>
      </dl>
    </article>
  `).join("") : `<div class="empty">暂无自动计划配置</div>`);
}

function schedulerInstallStatus(task) {
  return task.install_status || (task.installed === true ? "installed" : (task.installed === false ? "missing" : "unknown"));
}

function renderTasks(tasks) {
  const list = $("taskList");
  list.innerHTML = "";
  if (!tasks.length) {
    list.textContent = "暂无任务";
    return;
  }
  for (const task of tasks) {
    const row = document.createElement("div");
    row.className = "task-row";
    row.innerHTML = `
      <strong>${escapeHtml(task.name)} | ${escapeHtml(statusLabel(task.status))}</strong>
      <small>${escapeHtml(task.started_at || "")}</small>
      <div>${escapeHtml(task.log_path || "")}</div>
      ${renderArtifacts(task.artifacts || [])}
    `;
    list.appendChild(row);
  }
}

function renderArtifacts(artifacts) {
  if (!artifacts.length) return `<div class="empty">暂无可打开产物</div>`;
  return `
    <div class="artifact-list">
      ${artifacts.map((item) => `
        <div class="artifact-row">
          <span>
            <strong>${escapeHtml(item.label || item.name || "-")}</strong>
            <small>${escapeHtml(item.relative_path || item.path || "")}</small>
          </span>
          <span class="artifact-actions">
            <a href="${escapeHtml(item.preview_url || "#")}" target="_blank" rel="noreferrer">打开</a>
            <a href="${escapeHtml(item.download_url || "#")}">下载</a>
          </span>
        </div>
      `).join("")}
    </div>
  `;
}

function renderLatestArtifacts(artifacts) {
  const node = $("taskArtifacts");
  if (!node) return;
  node.innerHTML = renderArtifacts(artifacts);
}

function adaptiveBacktestAvailable() {
  return (app.tasks?.available || []).some((task) => task.name === "adaptive_backtest");
}

function adaptiveBacktestTasks() {
  return (app.tasks?.running || []).filter((task) => task.name === "adaptive_backtest");
}

function secondWaveBacktestAvailable() {
  return (app.tasks?.available || []).some((task) => task.name === "second_wave_backtest");
}

function secondWaveBacktestTasks() {
  return (app.tasks?.running || []).filter((task) => task.name === "second_wave_backtest");
}

function llmPreReviewTasks() {
  return (app.tasks?.running || []).filter((task) => task.name === "llm_pre_review");
}

function latestAdaptiveBacktestTask() {
  const tasks = adaptiveBacktestTasks();
  if (!tasks.length) return null;
  return tasks.sort((left, right) => taskTimestamp(right) - taskTimestamp(left))[0];
}

function latestSecondWaveBacktestTask() {
  const tasks = secondWaveBacktestTasks();
  if (!tasks.length) return null;
  return tasks.sort((left, right) => taskTimestamp(right) - taskTimestamp(left))[0];
}

function latestLLMPreReviewTask() {
  const tasks = llmPreReviewTasks();
  if (!tasks.length) return null;
  return tasks.sort((left, right) => taskTimestamp(right) - taskTimestamp(left))[0];
}

function taskTimestamp(task) {
  const value = task?.started_at || task?.finished_at || "";
  const parsed = Date.parse(value);
  return Number.isFinite(parsed) ? parsed : 0;
}

function formatTaskTime(value) {
  if (!value) return "-";
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return value;
  return parsed.toLocaleString("zh-CN", { hour12: false });
}

function formatElapsedSeconds(value) {
  const seconds = Number(value || 0);
  if (!Number.isFinite(seconds) || seconds <= 0) return "-";
  if (seconds < 60) return `${seconds.toFixed(1)} 秒`;
  return `${Math.floor(seconds / 60)} 分 ${Math.round(seconds % 60)} 秒`;
}

function renderTaskProgress(task) {
  const progress = task?.progress || {};
  const percent = Math.max(0, Math.min(100, Number(progress.percent || 0)));
  const message = progress.message || progress.stage || "";
  const logTail = String(task?.log_tail || "").trim();
  if (!message && !logTail) return "";
  return `
    <div class="task-progress">
      ${message ? `
        <div class="progress-bar" aria-label="任务进度">
          <span style="width:${percent}%"></span>
        </div>
        <p>${escapeHtml(progress.stage || "-")} | ${escapeHtml(message)} | ${percent.toFixed(0)}%</p>
      ` : ""}
      ${logTail ? `<pre>${escapeHtml(logTail)}</pre>` : ""}
    </div>
  `;
}

function llmPreReviewRunMessage(status) {
  return {
    queued: "任务已进入队列，等待执行线程接手。",
    running: "正在对人工复核队列做 LLM 预复核，请等待。",
    succeeded: "LLM 预复核已完成，复核队列会自动刷新。",
    failed: "LLM 预复核失败，请查看任务日志和 LLM 配置。",
  }[String(status || "")] || "最近一次 LLM 预复核任务状态。";
}

function renderLLMPreReviewTaskStatus() {
  const node = $("llmPreReviewTaskStatus");
  if (!node) return;
  const task = latestLLMPreReviewTask();
  if (!task) {
    node.innerHTML = `
      <div class="status-block review-run-card">
        <div class="adaptive-run-head">
          <h3>LLM 预复核进度</h3>
          <span class="status-pill">未运行</span>
        </div>
        <p>自动任务每天只复核当天未处理的新题材/信号；手动按钮可用于即时检查。</p>
      </div>
    `;
    return;
  }
  const status = String(task.status || "");
  const progress = task.progress || {};
  node.innerHTML = `
    <div class="status-block review-run-card ${escapeHtml(status)}">
      <div class="adaptive-run-head">
        <h3>LLM 预复核进度</h3>
        <span class="status-pill ${escapeHtml(status)}">${escapeHtml(statusLabel(status))}</span>
      </div>
      <p>${escapeHtml(llmPreReviewRunMessage(status))}</p>
      <dl>
        <dt>开始</dt><dd>${escapeHtml(formatTaskTime(task.started_at))}</dd>
        <dt>耗时</dt><dd>${escapeHtml(formatElapsedSeconds(task.elapsed_seconds))}</dd>
        <dt>阶段</dt><dd>${escapeHtml(progress.stage || "-")} ${progress.current ? `(${escapeHtml(progress.current)}/${escapeHtml(progress.total || "-")})` : ""}</dd>
        <dt>目标</dt><dd>${escapeHtml(progress.theme_name || progress.signal_id || "-")}</dd>
      </dl>
      ${renderTaskProgress(task)}
      ${renderArtifacts(task.artifacts || [])}
    </div>
  `;
}

function adaptiveRunMessage(status) {
  return {
    queued: "任务已进入队列，等待执行线程接手。",
    running: "正在扫描正式信号和候选信号，自动补全 outcome，并遍历参数组合，请等待。",
    succeeded: "回测已完成，系统会自动刷新推荐结果；也可以手动点击“刷新结果”。",
    failed: "回测失败，请打开任务日志查看错误和数据缺口。",
  }[String(status || "")] || "任务状态已更新。";
}

function renderAdaptiveRunStatus() {
  const node = $("adaptiveRunStatus");
  if (!node) return;
  if (!adaptiveBacktestAvailable()) {
    node.innerHTML = `
      <div class="status-block adaptive-run-card failed">
        <div class="adaptive-run-head">
          <h3>回测运行状态</h3>
          <span class="status-pill failed">任务不可用</span>
        </div>
        <p>当前后端未暴露 adaptive_backtest，页面静态文件已经更新，但 GUI 后端仍是旧进程。请重启 GUI 后再运行参数回测。</p>
      </div>
    `;
    return;
  }
  const task = latestAdaptiveBacktestTask();
  if (!task) {
    node.innerHTML = `
      <div class="status-block adaptive-run-card">
        <div class="adaptive-run-head">
          <h3>回测运行状态</h3>
          <span class="status-pill missing">尚未启动</span>
        </div>
        <p>点击“开始回测”并确认后，这里会显示排队、运行、完成或失败状态。</p>
      </div>
    `;
    return;
  }
  const status = String(task.status || "queued");
  const returnCode = task.returncode === null || task.returncode === undefined
    ? ""
    : `<dt>返回码</dt><dd>${escapeHtml(task.returncode)}</dd>`;
  node.innerHTML = `
    <div class="status-block adaptive-run-card ${escapeHtml(status)}">
      <div class="adaptive-run-head">
        <h3>回测运行状态</h3>
        <span class="status-pill ${escapeHtml(status)}">${escapeHtml(statusLabel(status))}</span>
      </div>
      <p>${escapeHtml(adaptiveRunMessage(status))}</p>
      <dl>
        <dt>任务ID</dt><dd>${escapeHtml(task.task_id || "-")}</dd>
        <dt>开始</dt><dd>${escapeHtml(formatTaskTime(task.started_at))}</dd>
        <dt>结束</dt><dd>${escapeHtml(formatTaskTime(task.finished_at))}</dd>
        <dt>耗时</dt><dd>${formatElapsedSeconds(task.elapsed_seconds)}</dd>
        <dt>日志</dt><dd>${escapeHtml(task.log_path || "-")}</dd>
        ${returnCode}
      </dl>
      ${renderTaskProgress(task)}
      ${task.error ? `<p class="bad">${escapeHtml(task.error)}</p>` : ""}
      ${renderArtifacts(task.artifacts || [])}
    </div>
  `;
}

function renderSecondWaveRunStatus() {
  const node = $("secondWaveRunStatus");
  if (!node) return;
  if (!secondWaveBacktestAvailable()) {
    node.innerHTML = `
      <div class="status-block adaptive-run-card failed">
        <div class="adaptive-run-head">
          <h3>二波回测运行状态</h3>
          <span class="status-pill failed">任务不可用</span>
        </div>
        <p>当前后端未暴露 second_wave_backtest，请重启 GUI 后再运行板块二波专项回测。</p>
      </div>
    `;
    return;
  }
  const task = latestSecondWaveBacktestTask();
  if (!task) {
    node.innerHTML = `
      <div class="status-block adaptive-run-card">
        <div class="adaptive-run-head">
          <h3>二波回测运行状态</h3>
          <span class="status-pill missing">尚未启动</span>
        </div>
        <p>点击“开始二波回测”后，这里会展示任务 ID、运行时间、日志和产物。</p>
      </div>
    `;
    return;
  }
  const status = String(task.status || "queued");
  node.innerHTML = `
    <div class="status-block adaptive-run-card ${escapeHtml(status)}">
      <div class="adaptive-run-head">
        <h3>二波回测运行状态</h3>
        <span class="status-pill ${escapeHtml(status)}">${escapeHtml(statusLabel(status))}</span>
      </div>
      <dl>
        <dt>任务ID</dt><dd>${escapeHtml(task.task_id || "-")}</dd>
        <dt>开始</dt><dd>${escapeHtml(formatTaskTime(task.started_at))}</dd>
        <dt>结束</dt><dd>${escapeHtml(formatTaskTime(task.finished_at))}</dd>
        <dt>耗时</dt><dd>${formatElapsedSeconds(task.elapsed_seconds)}</dd>
        <dt>日志</dt><dd>${escapeHtml(task.log_path || "-")}</dd>
      </dl>
      ${renderTaskProgress(task)}
      ${task.error ? `<p class="bad">${escapeHtml(task.error)}</p>` : ""}
      ${renderArtifacts(task.artifacts || [])}
    </div>
  `;
}

function renderStatus() {
  renderPanelFreshness("statusPanelStatus", "status");
  const status = app.status;
  if (!status) return;
  const pathRows = Object.entries(status.paths || {}).map(([name, info]) => `
    <div class="status-row">
      <strong>${escapeHtml(name)}</strong>
      <span class="${info.exists ? "ok" : "bad"}">${info.exists ? "存在" : "缺失"}</span>
      <small>${escapeHtml(info.path)}</small>
    </div>
  `).join("");
  $("systemStatus").innerHTML = `
    ${renderDataHealth(status.data_health)}
    <div class="status-block"><h3>路径</h3>${pathRows}</div>
    <div class="status-block"><h3>基准</h3><p>${escapeHtml(status.benchmark.code || "-")} | ${healthLabel(status.benchmark.ok)}</p></div>
    <div class="status-block"><h3>行情</h3><p>${status.quote_status.available_count || 0}/${status.quote_status.requested_count || 0} | ${escapeHtml(statusLabel(status.quote_status.status || "-"))}</p></div>
    <div class="status-block"><h3>信号</h3><p>${app.dashboard?.signals_count || 0}/${app.dashboard?.signal_diagnostics?.candidate_signals_count || 0} | 已合并 ${app.dashboard?.signal_diagnostics?.deduped_signals_count || 0}</p></div>
    <div class="status-block"><h3>最新产物</h3><p>${escapeHtml(status.latest_daily.date || "-")} | ${escapeHtml(status.latest_intraday.slot || "-")}</p></div>
    <div class="status-block"><h3>运行模式</h3><p>${escapeHtml(controlModeLabel(status.control_mode?.signal_execution))} | 参数：${escapeHtml(parameterApplyLabel(status.control_mode?.parameter_apply))}</p></div>
    <div class="status-block"><h3>自动计划</h3>${renderSchedulerList(status.scheduler)}</div>
    <div class="status-block wide-block"><h3>LLM 分级路由</h3>${renderLLMStatus(status.llm)}</div>
  `;
}

function renderDataHealth(health) {
  const payload = health || { overall_status: "missing", items: [] };
  const rows = payload.items || [];
  if (!rows.length) {
    return `<div class="status-block wide-block"><h3>数据健康</h3><p>暂无数据健康检查结果</p></div>`;
  }
  return `
    <div class="status-block wide-block data-health-panel">
      <div class="data-health-title">
        <h3>数据健康</h3>
        <span class="health-badge ${healthStatusClass(payload.overall_status)}">${escapeHtml(healthStatusLabel(payload.overall_status))}</span>
      </div>
      <div class="data-health-grid">
        ${rows.map((item) => `
          <div class="data-health-card ${healthStatusClass(item.status)}">
            <div class="data-health-card-title">
              <strong>${escapeHtml(item.label || item.key || "-")}</strong>
              <span>${escapeHtml(healthStatusLabel(item.status))}</span>
            </div>
            <p>${escapeHtml(item.summary || "-")}</p>
            ${item.detail ? `<small>${escapeHtml(item.detail)}</small>` : ""}
            ${item.path ? `<small>${escapeHtml(item.path)}</small>` : ""}
          </div>
        `).join("")}
      </div>
    </div>
  `;
}

function healthStatusClass(status) {
  const value = String(status || "missing").toLowerCase();
  if (value === "ok" || value === "available" || value === "installed") return "health-ok";
  if (value === "warn" || value === "partial" || value === "unknown") return "health-warn";
  return "health-bad";
}

function healthStatusLabel(status) {
  const value = String(status || "missing").toLowerCase();
  if (value === "ok") return "正常";
  if (value === "warn") return "警告";
  if (value === "bad") return "异常";
  return statusLabel(status);
}

function renderAdaptive() {
  const data = app.adaptive || {};
  const recommendation = data.recommendation || {};
  const audit = data.data_audit || recommendation.data_audit || {};
  const profiles = recommendation.profiles || {};
  const names = Object.keys(profiles);
  const recommendationValid = adaptiveRecommendationValid(recommendation);
  renderAdaptiveRunStatus();
  if ($("adaptiveMeta")) {
    $("adaptiveMeta").textContent = data.exists ? `${recommendation.run_id || "-"} | ${escapeHtml(data.path || "")}` : "暂无 adaptive backtest 产物";
  }
  if ($("adaptiveSummary")) {
    $("adaptiveSummary").innerHTML = `
      <div><span>候选组合</span><strong>${recommendation.candidate_count || 0}</strong></div>
      <div><span>窗口</span><strong>${escapeHtml((recommendation.windows || []).join(" / ") || "20 / 10 / 5")}</strong></div>
      <div><span>完整样本</span><strong>${audit.complete_samples_count || 0}/${audit.samples_count || 0}</strong></div>
      <div><span>可评分样本</span><strong>${audit.usable_samples_count ?? recommendation.scoring_rows_count ?? 0}</strong></div>
      <div><span>优化状态</span><strong class="${recommendationValid ? "ok" : "bad"}">${escapeHtml(statusLabel(recommendation.optimization_status || (recommendationValid ? "valid" : "invalid_for_optimization")))}</strong></div>
      <div><span>参数注册表</span><strong>${escapeHtml(data.registry_root || "-")}</strong></div>
    `;
  }
  if ($("adaptiveDataAudit")) {
    $("adaptiveDataAudit").innerHTML = renderAdaptiveAudit(audit) + renderAdaptiveWaterfall(recommendation);
  }
  if (!$("adaptiveProfilesBody")) return;
  if (!names.length) {
    $("adaptiveProfilesBody").innerHTML = `<tr><td colspan="8">暂无推荐参数。点击“开始回测”，系统会先检查数据源并自动补全 outcome，再生成 recommendation.json。</td></tr>`;
    return;
  }
  if (!recommendationValid) {
    $("adaptiveProfilesBody").innerHTML = `
      <tr>
        <td colspan="8">
          <strong class="bad">本轮无法产生有效参数推荐</strong><br>
          <small>${escapeHtml((recommendation.optimization_blockers || []).map(riskFlagLabel).join(" / ") || "候选组合没有形成可评分收益")}</small>
        </td>
      </tr>
    `;
    return;
  }
  $("adaptiveProfilesBody").innerHTML = names.map((name) => {
    const profile = profiles[name] || {};
    const params = profile.params || {};
    const risks = profile.risk_flags || [];
    const canApply = recommendationValid && profile.can_apply !== false;
    return `
      <tr>
        <td><strong>${escapeHtml(profileLabel(name))}</strong><br><small>${escapeHtml(profile.params_hash || "")}</small></td>
        <td>${formatNumber(profile.adaptive_score)}</td>
        <td>${formatNumber(profile.score_5d)}</td>
        <td>${formatNumber(profile.score_10d)}</td>
        <td>${formatNumber(profile.score_20d)}</td>
        <td>${risks.length ? `<span class="bad">${escapeHtml(risks.map(riskFlagLabel).join(", "))}</span>` : `<span class="ok">可应用</span>`}</td>
        <td><small>${escapeHtml(parameterSummary(params))}</small></td>
        <td><button class="link-button" data-adaptive-profile="${escapeHtml(name)}" type="button" ${canApply ? "" : "disabled"}>一键应用</button></td>
      </tr>
    `;
  }).join("");
}

function adaptiveRecommendationValid(recommendation) {
  const status = String(recommendation?.optimization_status || "valid");
  if (status === "invalid_for_optimization") return false;
  if ((recommendation?.optimization_blockers || []).length) return false;
  return true;
}

function renderAdaptiveAudit(audit) {
  if (!audit || !Object.keys(audit).length) {
    return `
      <div class="status-block"><h3>数据源</h3><p>等待回测</p></div>
      <div class="status-block"><h3>自动补全</h3><p>尚未执行</p></div>
      <div class="status-block wide-block"><h3>缺口</h3><p>暂无审计结果</p></div>
    `;
  }
  const missing = audit.missing || [];
  const paths = audit.paths || {};
  return `
    <div class="status-block"><h3>源信号</h3><p>${audit.source_signals_count || 0} 条 | ${audit.source_signal_files_count || 0} 个文件</p></div>
    <div class="status-block"><h3>Outcome</h3><p>${audit.outcomes_count || 0} 条 | ${escapeHtml(audit.horizon || "T+5")}</p></div>
    <div class="status-block"><h3>有效样本</h3><p>${audit.complete_samples_count || 0}/${audit.samples_count || 0} | ${audit.can_run_backtest ? "可回测" : "不可回测"}</p></div>
    <div class="status-block"><h3>可评分样本</h3><p>${audit.usable_samples_count || 0}/${audit.complete_samples_count || 0} | ${audit.can_optimize_parameters ? "可优化" : "不可优化"}</p></div>
    <div class="status-block"><h3>特征完整</h3><p>${audit.feature_complete_count || 0} 原生 | ${audit.legacy_feature_fallback_count || 0} legacy 兜底</p></div>
    <div class="status-block"><h3>可交易样本</h3><p>${audit.tradable_samples_count || 0} 条 | ${escapeHtml(audit.sample_quality_status || "-")}</p></div>
    <div class="status-block"><h3>自动补全</h3><p>${audit.auto_fill ? "已启用" : "未启用"}</p></div>
    <div class="status-block wide-block"><h3>Horizon 尝试</h3>${renderAdaptiveAttempts(audit.attempted_horizons || [])}</div>
    <div class="status-block wide-block"><h3>数据路径</h3><p>${escapeHtml(paths.samples_path || "-")}</p><small>${escapeHtml(paths.outcomes_path || "")}</small></div>
    <div class="status-block wide-block"><h3>质量提示</h3><p>${(audit.quality_warnings || []).length ? `<span class="bad">${escapeHtml((audit.quality_warnings || []).map(riskFlagLabel).join(", "))}</span>` : `<span class="ok">样本质量可用于参数优化</span>`}</p></div>
    <div class="status-block wide-block"><h3>缺口</h3><p>${missing.length ? `<span class="bad">${escapeHtml(missing.join(", "))}</span>` : `<span class="ok">未发现阻断缺口</span>`}</p></div>
  `;
}

function renderAdaptiveAttempts(attempts) {
  if (!attempts.length) return `<p>未记录</p>`;
  return attempts.map((item) => `
    <p>${escapeHtml(item.horizon || `T+${item.horizon_days || ""}`)}：完整 ${item.complete_samples_count || 0}/${item.samples_count || 0}，可评分 ${item.usable_samples_count || 0} ${item.can_optimize_parameters ? "<span class=\"ok\">已采用</span>" : "<span class=\"bad\">未采用</span>"}</p>
  `).join("");
}

function renderAdaptiveWaterfall(recommendation) {
  const profile = recommendation?.profiles?.best_adaptive || {};
  const windows = profile.window_scores || recommendation?.top_candidates?.[0]?.window_scores || {};
  const rows = Object.entries(windows).map(([name, score]) => {
    const waterfall = score?.filter_waterfall || {};
    const rejected = waterfall.rejected_by || {};
    const rejectedText = Object.entries(rejected).map(([key, value]) => `${riskFlagLabel(key)} ${value}`).join(" / ") || "无";
    return `
      <tr>
        <td>${escapeHtml(name)}</td>
        <td>${waterfall.input_rows || 0}</td>
        <td>${waterfall.complete_rows || 0}</td>
        <td>${waterfall.window_rows || 0}</td>
        <td>${waterfall.selected_before_caps || 0}</td>
        <td>${waterfall.final_signals || score?.signals_count || 0}</td>
        <td>${escapeHtml(rejectedText)}</td>
      </tr>
    `;
  }).join("");
  if (!rows) {
    return `<div class="status-block wide-block"><h3>筛选瀑布</h3><p>等待参数回测生成 filter_waterfall</p></div>`;
  }
  return `
    <div class="status-block wide-block">
      <h3>筛选瀑布</h3>
      <div class="mini-table-wrap">
        <table class="mini-table">
          <thead><tr><th>窗口</th><th>输入</th><th>Outcome</th><th>窗口内</th><th>阈值后</th><th>最终</th><th>主要过滤</th></tr></thead>
          <tbody>${rows}</tbody>
        </table>
      </div>
    </div>
  `;
}

function renderSecondWave() {
  renderPanelFreshness("secondWavePanelStatus", "secondWave");
  const data = app.secondWave || {};
  const recommendation = data.recommendation || {};
  const audit = data.data_audit || recommendation.data_audit || {};
  const qualityGate = data.profile_quality_gate || recommendation.profile_quality_gate || {};
  syncSecondWaveQualityGateInputs(qualityGate);
  const rows = sortedSecondWaveRows(data.result_rows || []);
  renderSecondWaveRunStatus();
  if ($("secondWaveMeta")) {
    $("secondWaveMeta").textContent = data.exists ? `${recommendation.run_id || "-"} | ${data.path || ""}` : "暂无板块二波回测产物";
  }
  if ($("secondWaveSummary")) {
    $("secondWaveSummary").innerHTML = `
      <div><span>候选组合</span><strong>${recommendation.candidate_count || 0}</strong></div>
      <div><span>回测区间</span><strong>${escapeHtml((recommendation.backtest_start_date || "-") + " 至 " + (recommendation.backtest_end_date || "-"))}</strong></div>
      <div><span>周期</span><strong>${escapeHtml((recommendation.horizons || []).join(" / ") || "T+3 / T+5")}</strong></div>
      <div><span>完整样本</span><strong>${audit.complete_samples_count || 0}/${audit.samples_count || 0}</strong></div>
      <div><span>并行工作器</span><strong>${escapeHtml(recommendation.execution?.max_workers || "-")} / ${escapeHtml(recommendation.execution?.backend || "-")}</strong></div>
      <div><span>搜索阶段</span><strong>${escapeHtml((recommendation.search_stages || []).map((item) => `${item.stage}:${item.candidate_count}`).join(" / ") || "-")}</strong></div>
      <div><span>当前输入门槛</span><strong>${escapeHtml(qualityGateSummary(readSecondWaveQualityGate()))}</strong></div>
      <div><span>结果门槛</span><strong>${escapeHtml(qualityGateSummary(qualityGate))}</strong></div>
      <div><span>优化状态</span><strong class="${secondWaveRecommendationValid(recommendation) ? "ok" : "bad"}">${escapeHtml(statusLabel(recommendation.optimization_status || "-"))}</strong></div>
      <div><span>参数注册表</span><strong>${escapeHtml(data.registry_root || "-")}</strong></div>
    `;
  }
  if ($("secondWaveActiveProfile")) {
    $("secondWaveActiveProfile").innerHTML = renderSecondWaveActiveProfile(data.active_profile || {});
  }
  if ($("secondWaveDataAudit")) {
    $("secondWaveDataAudit").innerHTML = renderSecondWaveAudit(audit);
  }
  renderSecondWaveProfileCards(data.profile_cards || []);
  if (!$("secondWaveProfilesBody")) return;
  if (!rows.length) {
    $("secondWaveProfilesBody").innerHTML = `<tr><td colspan="16">暂无板块二波候选参数。点击“开始二波回测”后会生成可排序结果。</td></tr>`;
    return;
  }
  $("secondWaveProfilesBody").innerHTML = rows.map((row) => `
    <tr>
      <td>${escapeHtml(row.rank || "-")}</td>
      <td><strong>${escapeHtml(row.params_hash || "-")}</strong><br><small>${escapeHtml(row.can_apply ? "可应用" : "需复核")}</small></td>
      <td>${formatNumber(row.score)}</td>
      <td>${formatPercent(row.mean_excess_return)}</td>
      <td>${formatPercent(row.win_rate)}</td>
      <td>${formatPercent(row.avg_leader_excess)}</td>
      <td>${formatPercent(row.resurrection_precision)}</td>
      <td>${formatPercent(row.resurrection_recall)}</td>
      <td>${formatPercent(row.fake_rebound_filter_rate)}</td>
      <td>${formatPercent(row.max_drawdown)}</td>
      <td>${escapeHtml(row.selected_count || 0)}<br><small>${escapeHtml(row.usable_count || 0)}/${escapeHtml(row.sample_count || 0)}</small>${renderSecondWaveTrades(row.trades || [], row.trade_stats || {})}</td>
      <td>${primaryRejectionLabel(row.primary_rejection)}<br><small>${escapeHtml(filterWaterfallSummary(row.filter_waterfall))}</small></td>
      <td>${missedAttributionLabel(row.missed_attribution)}</td>
      <td>${(row.risk_flags || []).length ? `<span class="bad">${escapeHtml(row.risk_flags.map(riskFlagLabel).join(", "))}</span>` : `<span class="ok">可应用</span>`}</td>
      <td><small>${escapeHtml(parameterSummary(row.params || {}))}</small></td>
      <td>
        <button class="link-button" data-second-wave-candidate="${escapeHtml(row.params_hash || "")}" type="button" ${row.can_apply ? "" : "disabled"}>应用</button>
        <button class="link-button" data-second-wave-candidate-screen="${escapeHtml(row.params_hash || "")}" type="button" ${row.can_apply ? "" : "disabled"}>筛选</button>
      </td>
    </tr>
  `).join("");
}

function syncSecondWaveQualityGateInputs(gate) {
  if (!gate || !Object.keys(gate).length) return;
  if (app.secondWaveQualityGateDirty) return;
  if ($("secondWaveProfileMinRecall") && gate.min_recall !== undefined) $("secondWaveProfileMinRecall").value = gate.min_recall;
  if ($("secondWaveProfileMinSampleCount") && gate.min_sample_count !== undefined) $("secondWaveProfileMinSampleCount").value = gate.min_sample_count;
  if ($("secondWaveProfileMinTradeCount") && gate.min_trade_count !== undefined) $("secondWaveProfileMinTradeCount").value = gate.min_trade_count;
}

function qualityGateSummary(gate) {
  return `召回>=${formatPercent(gate.min_recall ?? 0.15)} / 样本>=${gate.min_sample_count ?? 50} / 交易>=${gate.min_trade_count ?? 10}`;
}

function renderSecondWaveActiveProfile(profile) {
  if (!profile || !Object.keys(profile).length) {
    return `<div class="status-block wide-block"><h3>当前正式二波参数</h3><p>尚未读取到 active profile</p></div>`;
  }
  const accepted = Boolean(profile.accepted);
  const metrics = profile.backtest_metrics || {};
  const reasons = profile.reject_reasons || profile.quality_flags || [];
  return `
    <div class="status-block ${accepted ? "" : "wide-block"}">
      <h3>当前正式二波参数</h3>
      <p><span class="${accepted ? "ok" : "bad"}">${escapeHtml(profile.status_label || (accepted ? "已生效" : "未生效"))}</span></p>
    </div>
    <div class="status-block"><h3>来源</h3><p>${escapeHtml(profile.source_run_id || profile.source_path || "-")}</p></div>
    <div class="status-block"><h3>应用</h3><p>${escapeHtml([profile.applied_by, profile.applied_at].filter(Boolean).join(" | ") || "-")}</p></div>
    <div class="status-block"><h3>质量</h3><p>召回 ${formatPercent(metrics.resurrection_recall || 0)} | 样本 ${escapeHtml(metrics.sample_count || 0)} | 交易 ${escapeHtml(metrics.trade_count || metrics.selected_count || 0)}</p></div>
    <div class="status-block wide-block"><h3>审计结果</h3><p>${reasons.length ? `<span class="bad">${escapeHtml(reasons.map(riskFlagLabel).join(", "))}</span>` : `<span class="ok">来源和质量门槛通过</span>`}</p></div>
  `;
}

function renderSecondWaveAudit(audit) {
  if (!audit || !Object.keys(audit).length) {
    return `
      <div class="status-block"><h3>数据审计</h3><p>等待板块二波回测</p></div>
      <div class="status-block wide-block"><h3>缺口</h3><p>暂无缺失明细</p></div>
    `;
  }
  const missing = audit.missing_counts || {};
  const details = audit.missing_details || [];
  const warnings = audit.quality_warnings || audit.missing || [];
  const dataPreparation = audit.data_preparation || {};
  const preparationCoverage = dataPreparation.coverage || {};
  const preparationActions = dataPreparation.actions || [];
  const preparationGaps = dataPreparation.unresolved_gaps || [];
  return `
    <div class="status-block"><h3>数据准备</h3><p>${escapeHtml(statusLabel(dataPreparation.status || "-"))}</p></div>
    <div class="status-block"><h3>源覆盖</h3><p>${formatPercent(preparationCoverage.native_report_coverage_ratio || 0)} 原生 | ${formatPercent(preparationCoverage.source_date_coverage_ratio || 0)} 含补齐</p></div>
    <div class="status-block"><h3>自动补齐</h3><p>${preparationActions.length ? escapeHtml(preparationActions.map(riskFlagLabel).join(", ")) : "未执行"}</p></div>
    <div class="status-block"><h3>源信号</h3><p>${audit.source_signals_count || 0} 条 | ${audit.source_signal_files_count || 0} 个文件</p></div>
    <div class="status-block"><h3>完整样本</h3><p>${audit.complete_samples_count || 0}/${audit.samples_count || 0}</p></div>
    <div class="status-block"><h3>可评分样本</h3><p>${audit.usable_samples_count || 0}</p></div>
    <div class="status-block"><h3>未成熟 outcome</h3><p>${audit.immature_outcomes_count || 0}</p></div>
    <div class="status-block"><h3>缺 outcome</h3><p>${missing.missing_outcome || 0}</p></div>
    <div class="status-block"><h3>缺有效性/冷却</h3><p>${missing.missing_effectiveness || 0} / ${missing.missing_chip_cooling || 0}</p></div>
    <div class="status-block"><h3>缺沉寂天数</h3><p>${missing.missing_dormancy_days || 0}</p></div>
    <div class="status-block wide-block"><h3>质量提示</h3><p>${warnings.length ? `<span class="bad">${escapeHtml(warnings.map(riskFlagLabel).join(", "))}</span>` : `<span class="ok">样本可用于二波参数优化</span>`}</p></div>
    <div class="status-block wide-block"><h3>准备缺口</h3><p>${preparationGaps.length ? `<span class="bad">${escapeHtml(preparationGaps.map(riskFlagLabel).join(", "))}</span>` : `<span class="ok">准备阶段未发现阻断缺口</span>`}</p></div>
    <div class="status-block wide-block"><h3>缺失明细</h3><p>${details.slice(0, 6).map((item) => `${item.theme_id || "-"} ${item.horizon || ""} ${riskFlagLabel(item.reason)}`).join(" / ") || "暂无"}</p></div>
  `;
}

function renderSecondWaveProfileCards(cards) {
  const node = $("secondWaveProfileCards");
  if (!node) return;
  if (!cards.length) {
    node.innerHTML = `<div class="empty">暂无二波参数应用卡片</div>`;
    return;
  }
  node.innerHTML = cards.map((card) => `
    <article class="second-wave-card">
      <div class="adaptive-run-head">
        <h3>${escapeHtml(card.label || card.profile_name)}</h3>
        <span class="status-pill ${card.can_apply ? "succeeded" : "failed"}">${card.can_apply ? "可应用" : "需复核"}</span>
      </div>
      <p class="status-line">${escapeHtml(card.run_id || "-")} | ${escapeHtml(card.backtest_start_date || "-")} 至 ${escapeHtml(card.backtest_end_date || "-")} | ${escapeHtml((card.horizons || []).join("/"))}</p>
      <p class="status-line">Profile：${escapeHtml((card.profile_labels || [card.label || card.profile_name]).join(" / "))}</p>
      <dl>
        <dt>综合</dt><dd>${formatNumber(card.score)}</dd>
        <dt>龙头超额</dt><dd>${formatPercent(card.avg_leader_excess)}</dd>
        <dt>板块超额</dt><dd>${formatPercent(card.avg_sector_excess)}</dd>
        <dt>精确率</dt><dd>${formatPercent(card.resurrection_precision)}</dd>
        <dt>召回</dt><dd>${formatPercent(card.resurrection_recall)}</dd>
        <dt>假反弹过滤</dt><dd>${formatPercent(card.fake_rebound_filter_rate)}</dd>
        <dt>最大回撤</dt><dd>${formatPercent(card.max_drawdown)}</dd>
        <dt>入选/可用</dt><dd>${escapeHtml(card.selected_count || 0)}/${escapeHtml(card.usable_count || 0)}</dd>
        <dt>样本</dt><dd>${escapeHtml(card.sample_count || 0)}</dd>
      </dl>
      ${renderMissedAttribution(card.missed_attribution)}
      ${renderSecondWaveTrades(card.trades || [], card.trade_stats || {})}
      ${Number(card.selected_count || 0) === 0 ? `<p class="bad">${escapeHtml(secondWaveNoSelectionReason(card))}</p>` : ""}
      <p><small>${escapeHtml(parameterSummary(card.params || {}))}</small></p>
      ${(card.risk_flags || []).length ? `<p class="bad">${escapeHtml(card.risk_flags.map(riskFlagLabel).join(", "))}</p>` : ""}
      <div class="card-actions">
        <button class="link-button" data-second-wave-profile="${escapeHtml(card.profile_name)}" type="button" ${card.can_apply ? "" : "disabled"}>应用参数</button>
        <button class="link-button" data-second-wave-screen="${escapeHtml(card.profile_name)}" type="button" ${card.can_apply ? "" : "disabled"}>应用并筛选</button>
      </div>
    </article>
  `).join("");
}

function sortedSecondWaveRows(rows) {
  const key = app.secondWaveSort?.key || "score";
  const direction = app.secondWaveSort?.direction === "asc" ? 1 : -1;
  return [...rows].sort((left, right) => {
    const lv = Number(left?.[key]);
    const rv = Number(right?.[key]);
    if (Number.isFinite(lv) && Number.isFinite(rv)) return (lv - rv) * direction;
    return String(left?.[key] || "").localeCompare(String(right?.[key] || "")) * direction;
  });
}

function secondWaveRecommendationValid(recommendation) {
  const status = String(recommendation?.optimization_status || "valid");
  if (status === "invalid_for_optimization") return false;
  if ((recommendation?.optimization_blockers || []).length) return false;
  return true;
}

function primaryRejectionLabel(rejection) {
  if (!rejection || !rejection.reason) return "-";
  return `${riskFlagLabel(rejection.reason)} ${rejection.count || 0}`;
}

function filterWaterfallSummary(waterfall) {
  if (!waterfall || !Object.keys(waterfall).length) return "";
  const selected = waterfall.selected_rows ?? waterfall.final_signals ?? 0;
  const complete = waterfall.complete_rows ?? 0;
  const input = waterfall.input_rows ?? 0;
  const missed = waterfall.missed_count ?? 0;
  return `入选 ${selected} / 完整 ${complete} / 输入 ${input} / 错过 ${missed}`;
}

function missedAttributionLabel(attribution) {
  if (!attribution || !Object.keys(attribution).length) return "-";
  const missed = Number(attribution.missed_count || 0);
  if (!missed) return "0";
  const primary = Array.isArray(attribution.rejected_by_primary) ? attribution.rejected_by_primary.slice(0, 2) : [];
  const reasons = primary.map((item) => `${riskFlagLabel(item.reason)} ${item.count || 0}`).join(" / ");
  return `<strong>${escapeHtml(missed)}</strong><br><small>${escapeHtml(reasons || "暂无原因")}</small>`;
}

function renderMissedAttribution(attribution) {
  if (!attribution || !Number(attribution.missed_count || 0)) return "";
  const examples = Array.isArray(attribution.examples) ? attribution.examples.slice(0, 3) : [];
  const reasons = Array.isArray(attribution.rejected_by_primary) ? attribution.rejected_by_primary.slice(0, 3) : [];
  return `
    <div class="second-wave-missed">
      <small>错过正收益机会 ${escapeHtml(attribution.missed_count || 0)} 条：${escapeHtml(reasons.map((item) => `${riskFlagLabel(item.reason)} ${item.count || 0}`).join(" / ") || "-")}</small>
      ${examples.length ? `<small>样例：${escapeHtml(examples.map((item) => `${item.theme_name || item.theme_id || item.signal_id}:${riskFlagLabel(item.reject_reason)}`).join("；"))}</small>` : ""}
    </div>
  `;
}

function renderSecondWaveTrades(trades, tradeStats = {}) {
  const rows = Array.isArray(trades) ? trades : [];
  const trade_count = Number(tradeStats.trade_count ?? rows.length ?? 0);
  const horizon_result_count = Number(tradeStats.horizon_result_count ?? tradeStats.exit_scenario_count ?? 0);
  if (!rows.length) {
    return trade_count ? `<div class="second-wave-trades"><small>模拟交易流水 ${escapeHtml(trade_count)} 笔，明细未写入当前产物</small></div>` : "";
  }
  const summary = tradeStats && Object.keys(tradeStats).length
    ? `<small>模拟交易流水 ${escapeHtml(trade_count)} 笔 | 退出情景 ${escapeHtml(horizon_result_count || rows.reduce((sum, trade) => sum + secondWaveTradeExits(trade).length, 0))} 条 | 胜率 ${formatPercent(tradeStats.win_rate)} | 累计 ${formatSignedPercent(tradeStats.total_excess_return)}</small>`
    : `<small>模拟交易流水 ${escapeHtml(trade_count || rows.length)} 笔</small>`;
  return `
    <div class="second-wave-trades">
      ${summary}
      ${rows.map((trade) => {
        const entry_date = trade.entry_date || "-";
        const exits = secondWaveTradeExits(trade);
        const components = Array.isArray(trade.components) ? trade.components : [];
        const componentText = components.length ? components.join(", ") : "-";
        return `<div class="second-wave-trade-row" data-exit-action="${escapeHtml(trade.exit_action || "exit_scenarios")}">
          <div>
            <strong>${escapeHtml(trade.theme_name || trade.theme_id || trade.signal_id || "-")}</strong>
            <small>${escapeHtml(entry_date)} 买入 | ${escapeHtml(secondWaveTargetLabel(trade.target_type))} | ${escapeHtml(secondWaveWeightingLabel(trade.weighting))}</small>
            <small>成分：${escapeHtml(componentText)}</small>
          </div>
          <div class="second-wave-exits">
            ${exits.map((exitRow) => `
              <span>
                <b>${escapeHtml(exitRow.horizon || "-")}</b>
                ${escapeHtml(exitRow.exit_date || "-")} 卖出
                ${formatSignedPercent(exitRow.primary_excess_return)}
              </span>
            `).join("")}
          </div>
        </div>`;
      }).join("")}
      ${tradeStats.truncated ? `<small>${escapeHtml(rows.length)} / ${escapeHtml(trade_count)} 笔，明细已截断</small>` : ""}
    </div>
  `;
}

function secondWaveTradeExits(trade) {
  if (Array.isArray(trade?.exits) && trade.exits.length) return trade.exits;
  return [{
    horizon: trade?.horizon || "",
    exit_date: trade?.exit_date || "",
    primary_excess_return: trade?.primary_excess_return || 0,
  }];
}

function secondWaveTargetLabel(value) {
  return {
    leader_equal_basket: "龙头等权股票篮子",
    sector_equal_basket: "板块等权股票篮子",
    empty_basket: "空篮子",
  }[String(value || "")] || String(value || "龙头等权股票篮子");
}

function secondWaveWeightingLabel(value) {
  return {
    equal_weight: "等权",
  }[String(value || "")] || String(value || "等权");
}

function secondWaveNoSelectionReason(card) {
  const primary = primaryRejectionLabel(card.primary_rejection);
  return primary === "-" ? "本组参数未选出样本，收益指标为空。" : `本组参数未选出样本，首要过滤：${primary}。`;
}

function controlModeLabel(value) {
  return {
    full_auto: "全自动",
    hybrid_review: "混合复核",
    manual_gate: "人工确认",
  }[String(value || "")] || "全自动";
}

function parameterApplyLabel(value) {
  return {
    review_required: "人工确认应用",
    auto_if_pass_guard: "达标自动应用",
  }[String(value || "")] || "人工确认应用";
}

function profileLabel(value) {
  return {
    best_adaptive: "综合最优",
    best_5d: "5日最强",
    best_10d: "10日确认",
    best_20d: "20日稳定",
    best_low_drawdown: "低回撤",
    best_precision: "高命中",
    best_capture: "强捕获",
  }[String(value || "")] || value;
}

function riskFlagLabel(value) {
  return {
    sample_too_small: "样本太少",
    short_term_overfit_risk: "短期过拟合",
    no_complete_outcomes: "缺少完整 outcome",
    no_scoring_samples: "缺少可评分样本",
    no_tradable_samples: "缺少可交易样本",
    all_candidates_zero: "候选组合全 0",
    all_scores_zero: "收益评分全 0",
    feature_missing: "特征缺失",
    legacy_feature_fallback: "旧格式保守兜底",
    legacy_only_scoring_samples: "仅有旧格式兜底样本",
    active_profile_missing: "未找到正式二波参数",
    active_profile_not_audited: "旧格式裸参数未审计",
    active_profile_missing_params: "缺参数体",
    active_profile_missing_source_run_id: "缺回测来源",
    active_profile_missing_backtest_metrics: "缺回测指标",
    active_profile_missing_applied_by: "缺应用人",
    active_profile_missing_applied_at: "缺应用时间",
    low_resurrection_recall: "复燃召回过低",
    low_sample_count: "样本数过低",
    low_trade_count: "交易次数过低",
    leader_rs: "龙头强度不足",
    breadth: "扩散率不足",
    effective_score: "历史有效性不足",
    historical_hit_rate: "历史胜率不足",
    chip_cooling: "筹码冷却不足",
    dormancy_days: "沉寂天数不足",
    missing_dormancy_days: "缺沉寂天数",
    fake_rebound_scope: "假反弹样本排除",
    event_reaction: "事件反应不足",
    second_wave_score: "二波确认分不足",
    insufficient_scoring_samples: "缺少入选样本",
    priority_watch: "分数低于 P2",
    daily_cap: "单日上限",
    historical_backfill_generated: "已自动生成历史二波回填",
    historical_backfill_proxy: "使用历史代理补齐",
    historical_backfill_failed: "历史回填失败",
    partial_native_source_coverage: "原生二波源覆盖不完整",
    native_source_coverage_missing: "原生二波源缺失",
    native_report_dates_missing: "缺少原生日报/盘中日期",
    second_wave_source_unavailable: "二波源信号不可用",
    market_root_missing: "行情目录缺失",
    effectiveness_history_missing: "历史有效性数据缺失",
    native_report_coverage_ratio: "原生报告覆盖率",
  }[String(value || "")] || value;
}

function parameterSummary(params) {
  const keys = [
    "dormancy_days_min",
    "min_event_reaction_rs",
    "min_event_breadth",
    "chip_cooling_min",
    "effective_min",
    "historical_hit_min",
    "second_wave_score_threshold",
    "max_second_wave_per_day",
    "p0_threshold",
    "p1_threshold",
    "min_leader_rs",
    "min_breadth",
    "blocked_penalty",
  ];
  return keys.filter((key) => params[key] !== undefined).map((key) => `${key}=${params[key]}`).join(" | ");
}

function renderLLMStatus(llm) {
  if (!llm || !llm.exists) return `<p>未找到 LLM 路由配置</p>`;
  const providers = llm.providers || [];
  return `
    <p>${escapeHtml(statusLabel(llm.status))} | ${llm.llm_can_trigger_state ? "允许触发状态" : "非触发边界"} | ${escapeHtml(llm.config_path || "")}</p>
    <div class="llm-provider-list">
      ${providers.map((provider) => `
        <div class="llm-provider">
          <strong>${escapeHtml(provider.name)}</strong>
          <span class="status-pill ${escapeHtml(provider.status || "")}">${escapeHtml(statusLabel(provider.status))}</span>
          <small>${escapeHtml(provider.model_id || "")} | ${escapeHtml((provider.tasks || []).join(", "))}</small>
          ${(provider.missing || []).length ? `<small class="bad">缺少：${escapeHtml((provider.missing || []).join(", "))}</small>` : `<small class="ok">环境变量已配置</small>`}
        </div>
      `).join("")}
    </div>
  `;
}

function renderSchedulerList(scheduler) {
  const rows = scheduler?.tasks || [];
  if (!rows.length) return `<p>暂无自动计划配置</p>`;
  const summary = scheduler.installation_summary || {};
  return `
    <div class="scheduler-list">
      <p><strong>安装汇总</strong>：已安装 ${summary.installed ?? 0}，缺失 ${summary.missing ?? 0}，未知 ${summary.unknown ?? 0}</p>
      ${scheduler.queried_by ? `<p><strong>查询账户</strong>：${escapeHtml(scheduler.queried_by)}</p>` : ""}
      ${scheduler.status_error ? `<p class="bad"><strong>查询错误</strong>：${escapeHtml(scheduler.status_error)}</p>` : ""}
      ${rows.map((task) => `
        <p>
          <strong>${escapeHtml(task.name)}</strong>：${task.enabled ? "已启用" : "已停用"}，
          ${escapeHtml((task.times || []).join(", "))}；
          安装 ${escapeHtml(statusLabel(schedulerInstallStatus(task)))}${task.state ? ` / ${escapeHtml(statusLabel(task.state))}` : ""}；
          下次 ${escapeHtml(task.next_run_time || "-")}；
          上次 ${escapeHtml(task.last_run_time || "-")}${task.last_task_result !== undefined ? ` / 结果 ${escapeHtml(task.last_task_result)}` : ""}
        </p>
      `).join("")}
      <small>${escapeHtml(scheduler.config_path || "")}</small>
    </div>
  `;
}

function renderConfig() {
  if (!app.config) return;
  $("configEditor").value = JSON.stringify(app.config, null, 2);
  if ($("llmConfigEditor")) $("llmConfigEditor").value = JSON.stringify(app.llmConfig?.config || {}, null, 2);
  renderLLMSecretsSummary();
  $("configSummary").innerHTML = `
    <div><span>market_root</span><strong>${escapeHtml(app.config.market_root || "-")}</strong></div>
    <div><span>info_root</span><strong>${escapeHtml(app.config.info_root || "-")}</strong></div>
    <div><span>reports_root</span><strong>${escapeHtml(app.config.reports_root || "-")}</strong></div>
    <div><span>llm_routes</span><strong>${escapeHtml(app.status?.llm?.config_path || "configs/llm_routes.json")}</strong></div>
    <div><span>llm_status</span><strong>${escapeHtml(statusLabel(app.status?.llm?.status || "missing"))}</strong></div>
    <div><span>llm_boundary</span><strong>${app.status?.llm?.llm_can_trigger_state ? "配置允许触发" : "非触发"}</strong></div>
  `;
}

function renderLLMSecretsSummary() {
  if (!$("llmSecretsSummary")) return;
  const summary = app.llmConfig?.summary || app.status?.llm || {};
  const provider = (summary.providers || [])[0] || {};
  $("llmSecretsSummary").innerHTML = `
    <div><span>secrets_path</span><strong>${escapeHtml(summary.secrets_path || app.llmConfig?.secrets_path || "-")}</strong></div>
    <div><span>secrets_exists</span><strong>${summary.secrets_exists ? "已存在" : "未创建"}</strong></div>
    <div><span>base_url</span><strong>${escapeHtml(provider.base_url_source || "missing")}</strong></div>
    <div><span>api_key</span><strong>${escapeHtml(provider.api_key_source || "missing")}</strong></div>
  `;
}

function renderLog() {
  $("developmentLog").textContent = app.log?.content || "# ThemeFlow Development Log\n";
}

function renderTags(id, values) {
  const node = $(id);
  node.innerHTML = "";
  for (const value of values) {
    const tag = document.createElement("span");
    tag.className = "tag";
    tag.textContent = value;
    node.appendChild(tag);
  }
}

async function refreshSystemStatus() {
  const result = await safeApiResult("/api/system-status", app.status || { paths: {}, data_health: { overall_status: "missing", items: [] }, scheduler: { tasks: [] } });
  if (result.ok) app.status = result.data;
  setPanelStatus("status", result.ok, result.error);
  renderStatus();
  renderSchedulerCards();
  renderShell();
}

function showPage(page) {
  app.page = page;
  renderShell();
  if (page === "status") refreshSystemStatus().catch((error) => toast(error.message));
}

function showConfirm({ title, body, acceptText, onAccept }) {
  app.pendingConfirm = onAccept;
  $("confirmTitle").textContent = title;
  $("confirmBody").innerHTML = body;
  $("acceptConfirmBtn").textContent = acceptText || "确认";
  $("confirmModal").classList.remove("hidden");
}

function hideConfirm() {
  app.pendingConfirm = null;
  $("confirmModal").classList.add("hidden");
}

async function runTask(name) {
  const task = (app.tasks.available || []).find((item) => item.name === name);
  if (!task) {
    const message = name === "adaptive_backtest"
      ? "任务不可用：当前后端未暴露 adaptive_backtest，请重启 GUI。"
      : `任务不可用：${name}`;
    toast(message);
    if (name === "adaptive_backtest") renderAdaptive();
    if (name === "second_wave_backtest") renderSecondWave();
    return;
  }
  showConfirm({
    title: `确认运行：${task.label}`,
    acceptText: "确认运行",
    body: `
      <p>${escapeHtml(task.purpose)}</p>
      <ul>
        <li>时机：${escapeHtml(task.when_to_use)}</li>
        <li>产物：${escapeHtml(task.outputs)}</li>
        <li>风险：${escapeHtml(task.risk)}</li>
      </ul>
    `,
    onAccept: async () => {
      const started = await api("/api/tasks/run", { method: "POST", body: JSON.stringify({ task: name, options: taskRunOptions(name) }) });
      toast(`任务已启动：${started.name}`);
      await refreshTasks();
    },
  });
}

function taskRunOptions(name) {
  if (name === "llm_pre_review") {
    return { limit: 20 };
  }
  if (name !== "second_wave_backtest") return {};
  const horizons = Array.from($("secondWaveHorizons")?.selectedOptions || []).map((item) => item.value);
  return {
    start_date: $("secondWaveStartDate")?.value || "",
    end_date: $("secondWaveEndDate")?.value || "",
    horizons,
    sample_scope: $("secondWaveSampleScope")?.value || "all",
    optimizer_mode: $("secondWaveOptimizerMode")?.value || "coarse_to_fine",
    max_combinations: Number($("secondWaveMaxCombinations")?.value || 20000),
    max_workers: Number($("secondWaveMaxWorkers")?.value || 4),
    parallel_backend: $("secondWaveParallelBackend")?.value || "process",
    profile_min_recall: Number($("secondWaveProfileMinRecall")?.value || 0.15),
    profile_min_sample_count: Number($("secondWaveProfileMinSampleCount")?.value || 50),
    profile_min_trade_count: Number($("secondWaveProfileMinTradeCount")?.value || 10),
    allow_excessive: Boolean($("secondWaveAllowExcessive")?.checked),
  };
}

async function refreshTasks() {
  if (app.loadAllPromise) return app.loadAllPromise;
  if (app.tasksRefreshPromise) return app.tasksRefreshPromise;
  const refreshGeneration = app.loadAllGeneration;
  app.tasksRefreshPromise = refreshTasksOnce(refreshGeneration).finally(() => {
    app.tasksRefreshPromise = null;
  });
  return app.tasksRefreshPromise;
}

async function refreshTasksOnce(refreshGeneration) {
  const previousAdaptiveStatus = app.lastAdaptiveTaskStatus;
  const previousSecondWaveStatus = app.lastSecondWaveTaskStatus;
  const previousLLMPreReviewStatus = app.lastLLMPreReviewTaskStatus;
  const tasks = await safeApi("/api/tasks", app.tasks || { available: [], running: [], artifacts: [] });
  if (refreshGeneration !== app.loadAllGeneration || app.loadAllPromise) return;
  app.tasks = tasks;
  const latestAdaptive = latestAdaptiveBacktestTask();
  const latestSecondWave = latestSecondWaveBacktestTask();
  const latestLLMPreReview = latestLLMPreReviewTask();
  app.lastAdaptiveTaskStatus = latestAdaptive?.status || "";
  app.lastSecondWaveTaskStatus = latestSecondWave?.status || "";
  app.lastLLMPreReviewTaskStatus = latestLLMPreReview?.status || "";
  renderRuns();
  renderAdaptive();
  renderSecondWave();
  renderLLMPreReviewTaskStatus();
  if (latestAdaptive?.status === "succeeded" && previousAdaptiveStatus !== "succeeded") {
    await refreshAdaptive();
  }
  if (latestSecondWave?.status === "succeeded" && previousSecondWaveStatus !== "succeeded") {
    await refreshSecondWave();
  }
  if (latestLLMPreReview?.status === "succeeded" && previousLLMPreReviewStatus !== "succeeded") {
    await refreshReview();
  }
}

async function refreshSignals() {
  const requestId = ++app.signalRequestId;
  if (app.signalAbortController) app.signalAbortController.abort();
  const controller = new AbortController();
  app.signalAbortController = controller;
  app.signalLoading = true;
  renderSignals();
  try {
    const payload = await api(signalQueryUrl(app.signalQuery), { signal: controller.signal });
    if (!guiState.isLatestRequest(requestId, app.signalRequestId)) return;
    app.signalPage = payload;
    app.signalLoading = false;
    setPanelStatus("signals", true);
    renderSignals();
  } catch (error) {
    if (error?.name === "AbortError") return;
    if (!guiState.isLatestRequest(requestId, app.signalRequestId)) return;
    app.signalLoading = false;
    setPanelStatus("signals", false, error.message);
    renderSignals();
    toast(`信号刷新失败：${error.message}`);
  }
}

async function refreshReview() {
  const result = await safeApiResult("/api/review-queue", app.review || { signals: [], workload: {}, actions: [], decisions: [] });
  app.review = result.data;
  setPanelStatus("review", result.ok, result.error);
  renderReview();
}

async function refreshAdaptive() {
  app.adaptive = await safeApi("/api/adaptive-backtest", app.adaptive || { exists: false, recommendation: {}, registry_root: "" });
  renderAdaptive();
}

async function refreshSecondWave() {
  const qualityGate = readSecondWaveQualityGate();
  const requestId = ++app.secondWaveRequestId;
  if (app.secondWaveAbortController) app.secondWaveAbortController.abort();
  const controller = new AbortController();
  app.secondWaveAbortController = controller;
  try {
    const payload = await api(guiState.secondWaveBacktestUrl(qualityGate), { signal: controller.signal });
    if (!guiState.isLatestRequest(requestId, app.secondWaveRequestId)) return;
    if (!guiState.qualityGatesEqual(qualityGate, payload.profile_quality_gate || {})) return;
    app.secondWave = payload;
    app.secondWaveScreening = payload?.active_screening || null;
    app.secondWaveAppliedGate = guiState.normalizeQualityGate(payload.profile_quality_gate || qualityGate);
    app.secondWaveQualityGateDirty = false;
    setPanelStatus("secondWave", true);
    renderSecondWave();
    renderWorkbench();
    if (app.selectedSignalSource === "second_wave") await refreshSignals();
  } catch (error) {
    if (error?.name === "AbortError") return;
    if (!guiState.isLatestRequest(requestId, app.secondWaveRequestId)) return;
    setPanelStatus("secondWave", false, error.message);
    renderSecondWave();
    toast(`二波结果刷新失败：${error.message}`);
  }
}

function secondWaveBacktestUrl() {
  return guiState.secondWaveBacktestUrl(readSecondWaveQualityGate());
}

function showSecondWaveApplyDialog(profileName, screen = false, paramsHash = "") {
  const cards = app.secondWave?.profile_cards || [];
  const rows = app.secondWave?.result_rows || [];
  const card = profileName ? cards.find((item) => String(item.profile_name || "") === String(profileName || "")) : null;
  const candidate = paramsHash ? rows.find((item) => String(item.params_hash || "") === String(paramsHash || "")) : null;
  const target = card || candidate;
  const targetLabel = card?.label || (candidate ? `候选 ${candidate.params_hash || ""}` : profileName);
  const recommendation = app.secondWave?.recommendation || {};
  if (!target) {
    toast("未找到二波推荐参数");
    return;
  }
  if (!secondWaveRecommendationValid(recommendation) || target.can_apply === false) {
    toast("本轮二波回测不可直接应用，请先处理风险标记");
    return;
  }
  showConfirm({
    title: `${screen ? "应用并筛选" : "应用参数"}：${targetLabel}`,
    acceptText: screen ? "应用并筛选" : "应用参数",
    body: `
      <p>将把该参数组合写入 second_wave 策略参数注册表，不会覆盖普通 adaptive 参数。</p>
      <p class="status-line">综合 ${formatNumber(target.score)} | 平均收益 ${formatPercent(target.mean_excess_return)} | 龙头超额 ${formatPercent(target.avg_leader_excess)} | 假反弹过滤 ${formatPercent(target.fake_rebound_filter_rate)}</p>
      <label>操作者
        <input id="secondWaveOperatorInput" value="lisol">
      </label>
      <label class="wide">理由
        <textarea id="secondWaveReasonInput">应用板块二波专项回测 ${targetLabel}</textarea>
      </label>
    `,
    onAccept: async () => {
      const qualityGate = readSecondWaveQualityGate();
      const applyPayload = {
        operator: $("secondWaveOperatorInput").value.trim() || "gui",
        reason: $("secondWaveReasonInput").value.trim() || `apply ${targetLabel}`,
        screen,
        profile_min_recall: qualityGate.min_recall,
        profile_min_sample_count: qualityGate.min_sample_count,
        profile_min_trade_count: qualityGate.min_trade_count,
      };
      if (candidate) applyPayload.params_hash = paramsHash;
      else applyPayload.profile = profileName;
      const result = await api("/api/second-wave-apply", {
        method: "POST",
        body: JSON.stringify(applyPayload),
      });
      app.secondWave = result.latest;
      app.secondWaveScreening = result.screening || result.latest?.active_screening || null;
      if (app.secondWaveScreening) {
        app.page = "signals";
        app.selectedSignalSource = "second_wave";
        app.signalQuery = guiState.nextSignalQuery(app.signalQuery, { source: "second_wave" });
        persistSelectedSignalSource("second_wave");
      }
      toast(screen ? `二波参数已应用并生成筛选预览：${result.applied.version_id}` : `二波参数已应用：${result.applied.version_id}`);
      renderSecondWave();
      if (app.secondWaveScreening) toast(`second_wave_screening ${app.secondWaveScreening.selected_count || 0}/${app.secondWaveScreening.input_count || 0}`);
      renderShell();
      renderWorkbench();
      if (app.secondWaveScreening) await refreshSignals();
      else renderSignals();
    },
  });
}

function applySecondWaveAndScreen(profileName) {
  showSecondWaveApplyDialog(profileName, true);
}

function applySecondWaveCandidateAndScreen(paramsHash) {
  showSecondWaveApplyDialog("", true, paramsHash);
}

function showAdaptiveApplyDialog(profileName) {
  const recommendation = app.adaptive?.recommendation || {};
  const profile = app.adaptive?.recommendation?.profiles?.[profileName];
  if (!profile) {
    toast("未找到推荐参数");
    return;
  }
  if (!adaptiveRecommendationValid(recommendation) || profile.can_apply === false) {
    toast("本轮无法产生有效参数推荐，不能一键应用");
    return;
  }
  showConfirm({
    title: `应用参数：${profileLabel(profileName)}`,
    acceptText: "一键应用",
    body: `
      <p>将把该 profile 写入参数注册表并立即设为 active/current。应用会记录来源回测 run、profile、操作者和理由。</p>
      <p class="status-line">综合 ${formatNumber(profile.adaptive_score)} | 5日 ${formatNumber(profile.score_5d)} | 10日 ${formatNumber(profile.score_10d)} | 20日 ${formatNumber(profile.score_20d)}</p>
      <label>操作者
        <input id="adaptiveOperatorInput" value="lisol">
      </label>
      <label class="wide">理由
        <textarea id="adaptiveReasonInput">应用近期自适应回测 ${profileLabel(profileName)}</textarea>
      </label>
    `,
    onAccept: async () => {
      const result = await api("/api/adaptive-apply", {
        method: "POST",
        body: JSON.stringify({
          profile: profileName,
          operator: $("adaptiveOperatorInput").value.trim() || "gui",
          reason: $("adaptiveReasonInput").value.trim() || `apply ${profileName}`,
        }),
      });
      app.adaptive = result.latest;
      toast(`参数已应用：${result.applied.version_id}`);
      renderAdaptive();
    },
  });
}

function findSignalForReview(signalId) {
  const sources = [
    ...(app.review?.signals || []),
    ...(app.radar?.executable_signals || []),
    ...(app.dashboard?.signals || []),
    app.themeDetail?.latest_signal || {},
  ];
  return sources.find((signal) => String(signal.signal_id || "") === String(signalId || "")) || null;
}

function showReviewDialog(signalId, action) {
  const signal = findSignalForReview(signalId);
  if (!signal) {
    toast("未找到信号");
    return;
  }
  const evidenceIds = (signal.evidence_ids || []).join(", ");
  showConfirm({
    title: `人工复核：${displayName(signal)}`,
    acceptText: "写入复核",
    body: `
      <div class="review-form">
        <label>动作
          <select id="reviewActionInput">
            ${reviewActionOptions(action)}
          </select>
        </label>
        <label>操作者
          <input id="reviewOperatorInput" value="lisol">
        </label>
        <label>信心
          <input id="reviewConfidenceInput" type="number" min="0" max="1" step="0.05" value="0.8">
        </label>
        <label>仓位提示
          <select id="reviewSizeInput">
            <option value="">不指定</option>
            <option value="tiny">极小</option>
            <option value="small">小仓</option>
            <option value="normal">正常</option>
          </select>
        </label>
        <label class="wide">关联证据
          <input id="reviewEvidenceInput" value="${escapeHtml(evidenceIds)}">
        </label>
        <label class="wide">理由
          <textarea id="reviewReasonInput" placeholder="必须写清资金、卡位、失效条件或否决原因"></textarea>
        </label>
      </div>
      <p class="status-line">${escapeHtml(signal.priority || "WATCH")} | ${escapeHtml(signal.why_now || "")}</p>
    `,
    onAccept: async () => {
      const reason = $("reviewReasonInput").value.trim();
      if (!reason) {
        toast("复核理由不能为空");
        return;
      }
      const linkedEvidence = $("reviewEvidenceInput").value.split(",").map((item) => item.trim()).filter(Boolean);
      await api("/api/human-decisions", {
        method: "POST",
        body: JSON.stringify({
          action: $("reviewActionInput").value,
          theme_id: signal.theme_id,
          signal_id: signal.signal_id,
          reason,
          operator: $("reviewOperatorInput").value.trim() || "gui",
          confidence: Number($("reviewConfidenceInput").value || 1),
          size_hint: $("reviewSizeInput").value,
          linked_evidence_ids: linkedEvidence,
        }),
      });
      toast("人工复核已写入");
      await refreshReview();
      if (app.selectedThemeId) {
        app.themeDetail = await api(`/api/theme-detail?theme_id=${encodeURIComponent(app.selectedThemeId)}`);
        renderThemeDetail();
      }
    },
  });
}

function showLLMReviewDialog(themeId, task) {
  const detail = app.themeDetail || {};
  const signal = detail.latest_signal || {};
  showConfirm({
    title: `LLM 复核：${displayName({ display_name: signal.display_name, theme_name: detail.theme_name, theme_id: themeId })}`,
    acceptText: "开始复核",
    body: `
      <p>任务：${escapeHtml(llmTaskLabel(task))}</p>
      <p>边界：LLM 只写入解释和人工核对清单，不触发状态、优先级或交易信号。</p>
      <p class="status-line">${escapeHtml(transitionLabel(signal.from_state, signal.to_state))} | ${escapeHtml(signal.why_now || "")}</p>
    `,
    onAccept: async () => {
      await api("/api/llm-review", {
        method: "POST",
        body: JSON.stringify({ theme_id: themeId, task }),
      });
      toast("LLM 复核已写入");
      app.themeDetail = await api(`/api/theme-detail?theme_id=${encodeURIComponent(themeId)}`);
      renderThemeDetail();
    },
  });
}

function reviewActionOptions(selected) {
  const rows = [
    ["approve_signal", "确认"],
    ["reject_signal", "否决"],
    ["downgrade_priority", "降级"],
    ["upgrade_priority", "升级"],
    ["add_evidence", "补证据"],
    ["force_watch", "强制观察"],
    ["mark_false_positive", "标记误报"],
    ["mark_missed_opportunity", "标记错过"],
  ];
  return rows.map(([value, label]) => `<option value="${value}" ${value === selected ? "selected" : ""}>${label}</option>`).join("");
}

async function saveConfig() {
  const config = JSON.parse($("configEditor").value);
  showConfirm({
    title: "确认保存配置",
    acceptText: "保存",
    body: `<p>将备份并覆盖 configs\\themeflow.json。保存不会自动重新运行任务。</p>`,
    onAccept: async () => {
      const result = await api("/api/config", { method: "POST", body: JSON.stringify({ config }) });
      app.config = result.config;
      $("configStatus").textContent = `已保存：${result.path}`;
      toast("配置已保存");
      renderConfig();
    },
  });
}

async function saveLLMConfig() {
  const config = JSON.parse($("llmConfigEditor").value);
  showConfirm({
    title: "确认保存 LLM 路由",
    acceptText: "保存 LLM 路由",
    body: `<p>将备份并覆盖 configs\\llm_routes.json。保存只改变模型路由和 provider 配置，不会触发交易状态。</p>`,
    onAccept: async () => {
      const result = await api("/api/llm-config", { method: "POST", body: JSON.stringify({ config }) });
      app.llmConfig = result;
      app.status = await api("/api/system-status");
      app.tasks = await api("/api/tasks");
      $("llmConfigStatus").textContent = `已保存：${result.path}`;
      toast("LLM 路由已保存");
      renderConfig();
      renderStatus();
      renderRuns();
    },
  });
}

async function saveLLMSecrets() {
  const summary = app.llmConfig?.summary || {};
  const provider = (summary.providers || [])[0] || {};
  const baseKey = provider.base_url_env || "CODEX_PROXY_BASE_URL";
  const apiKey = provider.api_key_env || "CODEX_PROXY_KEY";
  const secrets = {};
  if ($("llmBaseUrlInput").value.trim()) secrets[baseKey] = $("llmBaseUrlInput").value.trim();
  if ($("llmApiKeyInput").value.trim()) secrets[apiKey] = $("llmApiKeyInput").value.trim();
  if (!Object.keys(secrets).length) {
    toast("请至少填写 Base URL 或 API Key");
    return;
  }
  showConfirm({
    title: "确认保存 LLM 本地密钥",
    acceptText: "保存本地密钥",
    body: `<p>将写入本地私有文件 llm_secrets.local.json。页面不会回显 API Key；保存不会触发交易状态。</p>`,
    onAccept: async () => {
      const result = await api("/api/llm-secrets", { method: "POST", body: JSON.stringify({ secrets }) });
      app.llmConfig = { ...(app.llmConfig || {}), ...result };
      app.status = await api("/api/system-status");
      $("llmSecretsStatus").textContent = `已保存：${result.secrets_path}`;
      $("llmApiKeyInput").value = "";
      toast("LLM 本地密钥已保存");
      renderConfig();
      renderStatus();
    },
  });
}

async function appendLog() {
  const message = $("logInput").value.trim();
  if (!message) {
    toast("日志内容为空");
    return;
  }
  await api("/api/development-log", {
    method: "POST",
    body: JSON.stringify({ area: $("logArea").value, message }),
  });
  $("logInput").value = "";
  app.log = await api("/api/development-log");
  renderLog();
  toast("开发日志已记录");
}

function formatNumber(value) {
  const num = Number(value || 0);
  return num.toFixed(4);
}

function formatPercent(value) {
  const num = Number(value || 0);
  return `${(num * 100).toFixed(2)}%`;
}

function renderMetrics(metrics) {
  return Object.entries(metrics || {}).map(([key, value]) => `
    <span class="metric-tag"><b>${escapeHtml(metricLabels[key] || key)}</b>${escapeHtml(formatMetricValue(value))}</span>
  `).join("");
}

function formatMetricValue(value) {
  if (Array.isArray(value)) return value.slice(0, 8).join(", ");
  if (typeof value === "number") return Number.isInteger(value) ? String(value) : value.toFixed(4);
  if (typeof value === "boolean") return value ? "是" : "否";
  if (value && typeof value === "object") return JSON.stringify(value);
  return value ?? "";
}

function formatSignedPercent(value) {
  if (value === undefined || value === null || value === "") return "-";
  const num = Number(value || 0);
  const sign = num > 0 ? "+" : "";
  return `${sign}${(num * 100).toFixed(2)}%`;
}

function formatAmount(value) {
  if (value === undefined || value === null || value === "") return "-";
  const num = Number(value || 0);
  if (Math.abs(num) >= 100000000) return `${(num / 100000000).toFixed(2)}亿`;
  if (Math.abs(num) >= 10000) return `${(num / 10000).toFixed(2)}万`;
  return num.toFixed(2);
}

function escapeHtml(value) {
  return String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

document.querySelectorAll(".nav-item").forEach((button) => button.addEventListener("click", () => showPage(button.dataset.page)));
document.querySelectorAll("[data-page-link]").forEach((button) => button.addEventListener("click", () => showPage(button.dataset.pageLink)));
document.querySelectorAll(".filter").forEach((button) => button.addEventListener("click", () => {
  app.selectedPriority = button.dataset.priority;
  app.signalQuery = guiState.nextSignalQuery(app.signalQuery, { priority: button.dataset.priority });
  refreshSignals().catch((error) => toast(error.message));
}));
document.querySelectorAll("[data-signal-source]").forEach((sourceButton) => sourceButton.addEventListener("click", () => {
  app.selectedSignalSource = sourceButton.dataset.signalSource;
  app.signalQuery = guiState.nextSignalQuery(app.signalQuery, { source: app.selectedSignalSource });
  persistSelectedSignalSource(app.selectedSignalSource);
  app.signalLoading = true;
  renderSignals();
  refreshSignals().catch((error) => toast(error.message));
}));
$("signalsPrevBtn").addEventListener("click", () => {
  app.signalQuery = guiState.nextSignalQuery(app.signalQuery, { page: Math.max(1, app.signalQuery.page - 1) });
  refreshSignals().catch((error) => toast(error.message));
});
$("signalsNextBtn").addEventListener("click", () => {
  app.signalQuery = guiState.nextSignalQuery(app.signalQuery, { page: app.signalQuery.page + 1 });
  refreshSignals().catch((error) => toast(error.message));
});
document.querySelectorAll(".theme-tab").forEach((button) => button.addEventListener("click", () => {
  document.querySelectorAll(".theme-tab").forEach((item) => item.classList.toggle("active", item === button));
  document.querySelectorAll(".theme-section").forEach((section) => section.classList.toggle("active", section.id.toLowerCase().endsWith(button.dataset.themeTab)));
}));
["secondWaveProfileMinRecall", "secondWaveProfileMinSampleCount", "secondWaveProfileMinTradeCount"].forEach((id) => {
  const input = $(id);
  if (!input) return;
  input.addEventListener("input", () => {
    app.secondWaveQualityGateDirty = true;
    window.clearTimeout(app.secondWaveQualityGateRefreshTimer);
    app.secondWaveQualityGateRefreshTimer = window.setTimeout(() => {
      refreshSecondWave().catch((error) => toast(error.message));
    }, 500);
  });
  input.addEventListener("change", () => {
    app.secondWaveQualityGateDirty = true;
    window.clearTimeout(app.secondWaveQualityGateRefreshTimer);
    refreshSecondWave().catch((error) => toast(error.message));
  });
});
$("refreshBtn").addEventListener("click", () => loadAll().catch((error) => toast(error.message)));
$("saveConfigBtn").addEventListener("click", () => saveConfig().catch((error) => toast(error.message)));
$("saveLLMConfigBtn").addEventListener("click", () => saveLLMConfig().catch((error) => toast(error.message)));
$("saveLLMSecretsBtn").addEventListener("click", () => saveLLMSecrets().catch((error) => toast(error.message)));
$("appendLogBtn").addEventListener("click", () => appendLog().catch((error) => toast(error.message)));
$("cancelConfirmBtn").addEventListener("click", hideConfirm);
$("acceptConfirmBtn").addEventListener("click", async () => {
  const action = app.pendingConfirm;
  hideConfirm();
  if (action) await action().catch((error) => toast(error.message));
});
document.addEventListener("click", (event) => {
  const llmButton = event.target.closest("[data-llm-review]");
  if (llmButton) {
    event.preventDefault();
    event.stopPropagation();
    showLLMReviewDialog(llmButton.dataset.llmReview, llmButton.dataset.llmTask || "state_explain");
    return;
  }
  const reviewButton = event.target.closest("[data-review-signal]");
  if (reviewButton) {
    event.preventDefault();
    event.stopPropagation();
    showReviewDialog(reviewButton.dataset.reviewSignal, reviewButton.dataset.reviewAction || "approve_signal");
    return;
  }
  const signalItem = event.target.closest("[data-theme-id]");
  if (signalItem) selectTheme(signalItem.dataset.themeId).catch((error) => toast(error.message));
  const runButton = event.target.closest("[data-run-task]");
  if (runButton) runTask(runButton.dataset.runTask).catch((error) => toast(error.message));
  const adaptiveButton = event.target.closest("[data-adaptive-profile]");
  if (adaptiveButton) showAdaptiveApplyDialog(adaptiveButton.dataset.adaptiveProfile);
  const adaptiveRefresh = event.target.closest("[data-adaptive-refresh]");
  if (adaptiveRefresh) refreshAdaptive().catch((error) => toast(error.message));
  const secondWaveRefresh = event.target.closest("[data-second-wave-refresh]");
  if (secondWaveRefresh) refreshSecondWave().catch((error) => toast(error.message));
  const secondWaveSort = event.target.closest("[data-second-wave-sort]");
  if (secondWaveSort) {
    const key = secondWaveSort.dataset.secondWaveSort;
    const current = app.secondWaveSort || { key: "score", direction: "desc" };
    app.secondWaveSort = { key, direction: current.key === key && current.direction === "desc" ? "asc" : "desc" };
    renderSecondWave();
  }
  const secondWaveApply = event.target.closest("[data-second-wave-profile]");
  if (secondWaveApply) showSecondWaveApplyDialog(secondWaveApply.dataset.secondWaveProfile);
  const secondWaveScreen = event.target.closest("[data-second-wave-screen]");
  if (secondWaveScreen) applySecondWaveAndScreen(secondWaveScreen.dataset.secondWaveScreen);
  const secondWaveCandidate = event.target.closest("[data-second-wave-candidate]");
  if (secondWaveCandidate) showSecondWaveApplyDialog("", false, secondWaveCandidate.dataset.secondWaveCandidate);
  const secondWaveCandidateScreen = event.target.closest("[data-second-wave-candidate-screen]");
  if (secondWaveCandidateScreen) applySecondWaveCandidateAndScreen(secondWaveCandidateScreen.dataset.secondWaveCandidateScreen);
});

async function checkBackendCompatibility() {
  try {
    const version = await api("/api/version");
    const capabilities = new Set(version.capabilities || []);
    const missing = REQUIRED_CAPABILITIES.filter((item) => !capabilities.has(item));
    if (missing.length || version.frontend_version !== "2026-07-15") {
      throw new Error(`缺少能力：${missing.join(", ") || "frontend_version"}`);
    }
    app.backendVersion = version;
    app.backendCompatible = true;
    return true;
  } catch (error) {
    app.backendCompatible = false;
    $("runtimeMeta").textContent = `前后端版本不一致，请重启 GUI：${error.message}`;
    $("refreshBtn").disabled = true;
    document.querySelectorAll(".filter, [data-signal-source], [data-second-wave-refresh]").forEach((node) => {
      node.disabled = true;
    });
    return false;
  }
}

async function startApp() {
  if (!await checkBackendCompatibility()) return;
  await loadAll();
  window.setInterval(refreshTasks, 5000);
}

titles["cycle-radar"] = "全市场行业反转跟踪 (L1 · V4)";
app.page = "cycle-radar";
app.cycleRadarFilter = { stage: "ALL", archetype: "ALL", query: "" };

const CYCLE_STAGE_META = [
  { key: "early_inflection", label: "反转预期", cls: "early" },
  { key: "expectation_expansion", label: "反转确认", cls: "expansion" },
  { key: "trend_sustaining", label: "景气延续", cls: "sustaining" },
  { key: "trend_cooling", label: "休整", cls: "cooling" },
  { key: "expectation_priced_in", label: "过热预警", cls: "priced" },
  { key: "falsified", label: "已剔除(冷却中)", cls: "falsified" },
  { key: "bottom_clearance", label: "观察池", cls: "" },
];

function cycleBadge(stage, label) {
  const meta = CYCLE_STAGE_META.find((m) => m.key === stage) || { cls: "" };
  return `<span class="cycle-badge ${meta.cls}">${escapeHtml(label || stage || "-")}</span>`;
}

function fmtPct(v, digits = 1) {
  if (v === undefined || v === null || Number.isNaN(Number(v))) return "-";
  const num = Number(v) * 100;
  return `${num >= 0 ? "+" : ""}${num.toFixed(digits)}%`;
}

function fmtPctPlain(v, digits = 0) {
  if (v === undefined || v === null || Number.isNaN(Number(v))) return "-";
  return `${(Number(v) * 100).toFixed(digits)}%`;
}

function fmtPctPts(v, digits = 1) {
  if (v === undefined || v === null || Number.isNaN(Number(v))) return "-";
  const num = Number(v);
  return `${num >= 0 ? "+" : ""}${num.toFixed(digits)}pct`;
}

function renderCycleRadar() {
  const root = $("page-cycle-radar");
  if (!root) return;
  const data = app.cycleRadar || {};
  const metaEl = $("cycleRadarMeta");
  if (metaEl) {
    const f10Src = data.f10_data_source ? ` | F10 ${data.f10_data_source}` : "";
    const v4Src = data.v4_ready_date ? ` | 新闻数据自 ${data.e1_data_start || "-"}，${data.v4_ready_date} 起判断` : "";
    metaEl.textContent = data.exists
      ? `V4 评估日期 ${data.as_of_date} | 赛道 ${data.total_tracks}${v4Src} | 全市场MA60宽度 ${fmtPctPlain(data.mkt_breadth60, 1)}${f10Src} | 更新 ${data.generated_at || "-"}`
      : "尚未生成 L1 行业周期快照，请点击「立即刷新周期雷达」。";
  }

  const stageBar = $("cycleStageBar");
  if (stageBar) {
    const counts = data.stage_counts || {};
    stageBar.innerHTML = [
      `<button type="button" class="cycle-stage-chip ${app.cycleRadarFilter.stage === "ALL" ? "active" : ""}" data-cycle-stage="ALL"><div>全部赛道</div><div class="chip-count">${data.total_tracks || 0}</div></button>`,
      ...CYCLE_STAGE_META.map((m) => `
        <button type="button" class="cycle-stage-chip ${app.cycleRadarFilter.stage === m.key ? "active" : ""}" data-cycle-stage="${m.key}">
          <div>${escapeHtml((data.stage_labels || {})[m.key] || m.label)}</div>
          <div class="chip-count">${counts[m.key] || 0}</div>
        </button>
      `),
    ].join("");
  }

  const renderBoard = (id, rows) => {
    const el = $(id);
    if (!el) return;
    if (!rows || !rows.length) {
      el.innerHTML = `<tr><td colspan="5">暂无符合条件的赛道</td></tr>`;
      return;
    }
    el.innerHTML = rows.slice(0, 12).map((row) => {
      const m = row.market || {};
      const pos = row.positioning || {};
      const rs20Lead = m.rs20_vs_lead ?? m.rs20;
      const rs60Lead = m.rs60_vs_lead ?? m.rs60;
      const crowd3y = m.crowd_pct_3y ?? m.crowd_pct_250d;
      const posPx = m.rel_px_pct_5y ?? m.px_pct_3y;
      const pbTxt = m.pb_pct_5y !== null && m.pb_pct_5y !== undefined ? ` · PB5Y ${fmtPctPlain(m.pb_pct_5y)}` : "";
      const instTxt = pos.has_data && pos.positioning_label ? ` · ${escapeHtml(pos.positioning_label)}` : "";
      const watchBadge = row.is_watched ? `<span class="cycle-badge watched">L2已深跟</span>` : `<button type="button" class="mini-button" data-promote-watch="${escapeHtml(row.name)}">加入L2深跟</button>`;
      return `
        <tr>
          <td><strong>${escapeHtml(row.name)}</strong><br><small>${escapeHtml(row.archetype)} · ${escapeHtml(row.expectation_rung || "-")}</small></td>
          <td>${cycleBadge(row.stage, row.stage_label)}<br><small>${row.weeks_in_stage || 0}w</small></td>
          <td>中军 ${fmtPct(rs20Lead)}<br><small>300 ${fmtPct(m.rs20_vs_csi300)} · 60D ${fmtPct(rs60Lead)}</small></td>
          <td><small>相对5Y位 ${fmtPctPlain(posPx)} / 相对拥挤 ${fmtPctPlain(crowd3y)}${pbTxt}${instTxt}</small><br><small>${escapeHtml(row.reason || "")}</small></td>
          <td>${watchBadge}</td>
        </tr>
      `;
    }).join("");
  };

  const boards = data.boards || {};
  const v4 = data.v4_boards || null;
  if (v4 && v4.reversal) {
    const rv = v4.reversal || {};
    const withNote = (rows, fn) => (rows || []).map((r) => ({ ...r, reason: fn(r) }));
    const tierTxt = (r) => (r.tier ? `${r.tier}档 · ` : "") + (r.market_state_label ? `${r.market_state_label} · ` : "");
    const chg = (r) => tierTxt(r) + ((r.changes && r.changes.length) ? r.changes.join("；") : (r.reason || ""));
    renderBoard("cycleEarlyBody", withNote([...(rv.expectation_expansion || []), ...(rv.early_inflection || [])], chg));
    renderBoard("cycleExpansionBody", withNote([...(rv.trend_sustaining || []), ...(rv.trend_cooling || [])], chg));
    const strength = withNote(v4.strength || [], (r) => (r.is_second_accel ? "二次加速 · " : "高位强势，不算反转 · ") + chg(r));
    const removed = withNote((v4.removed || []).slice(0, 6), (r) => `剔除：${r.falsification_reason || r.reason || ""}`);
    renderBoard("cycleCoolingBody", [...strength, ...removed]);
    renderBoard("cyclePricedBody", withNote(v4.overheat || [], (r) => ((r.overheat || {}).symptoms || []).join("、") || (r.reason || "")));
  } else {
    renderBoard("cycleEarlyBody", boards.early_inflection || []);
    renderBoard("cycleExpansionBody", boards.expansion_sustaining || []);
    renderBoard("cycleCoolingBody", [...(boards.cooling || []), ...(boards.falsified || []).slice(0, 4)]);
    renderBoard("cyclePricedBody", boards.priced_in || []);
  }

  const allBody = $("cycleAllBody");
  if (allBody) {
    const st = app.cycleRadarFilter.stage;
    const arc = app.cycleRadarFilter.archetype;
    const q = (app.cycleRadarFilter.query || "").trim().toLowerCase();
    const rows = (data.tracks || []).filter((row) => {
      if (st !== "ALL" && row.stage !== st) return false;
      if (arc !== "ALL" && String(row.archetype || "").toLowerCase() !== arc) return false;
      if (q) {
        const hitName = String(row.name || "").toLowerCase().includes(q);
        const hitLeader = (row.core_leaders || []).some((ld) => String(ld.name || "").toLowerCase().includes(q) || String(ld.code || "").includes(q));
        if (!hitName && !hitLeader) return false;
      }
      return true;
    });
    if (!rows.length) {
      allBody.innerHTML = `<tr><td colspan="9">暂无匹配赛道</td></tr>`;
    } else {
      allBody.innerHTML = rows.map((row) => {
        const m = row.market || {};
        const f = row.f10 || {};
        const pos = row.positioning || {};
        const rs20Lead = m.rs20_vs_lead ?? m.rs20;
        const rs60Lead = m.rs60_vs_lead ?? m.rs60;
        const crowd3y = m.crowd_pct_3y ?? m.crowd_pct_250d;
        const relPx5 = m.rel_px_pct_5y ?? m.px_pct_3y;
        const pbText = m.pb_median !== null && m.pb_median !== undefined
          ? `PB ${Number(m.pb_median).toFixed(1)}(${fmtPctPlain(m.pb_pct_5y)})`
          : `绝3Y ${fmtPctPlain(m.px_pct_3y)}`;
        const posBadge = pos.has_data && pos.positioning_label
          ? ` · ${escapeHtml(pos.positioning_label)}${pos.fund_overweight_ratio ? `(${Number(pos.fund_overweight_ratio).toFixed(1)}x)` : ""}`
          : "";
        const gmTxt = f.gm_applicable === false ? "毛利-" : `毛利${fmtPctPts(f.agg_gm_change ?? f.median_gm_change)}`;
        const capTxt = f.capex_applicable === false ? "CapEx-" : `CapEx${fmtPct(f.agg_capex_yoy ?? f.median_capex_yoy)}`;
        const npTxt = f.agg_np_yoy !== null && f.agg_np_yoy !== undefined
          ? `整利${fmtPct(f.agg_np_yoy)}${f.leader_median_np_yoy !== null && f.leader_median_np_yoy !== undefined ? `/领${fmtPct(f.leader_median_np_yoy)}` : ""}`
          : `营${fmtPct(f.agg_rev_yoy ?? f.median_rev_yoy)}`;
        const leadersHtml = (row.core_leaders || []).slice(0, 3).map((ld) => {
          const capTxt = ld.mcap_yi ? `${Number(ld.mcap_yi).toFixed(0)}亿 ` : "";
          const metaParts = [];
          if (ld.zygc_pct !== null && ld.zygc_pct !== undefined) metaParts.push(`主营${Number(ld.zygc_pct).toFixed(0)}%`);
          else if (ld.purity_pct !== null && ld.purity_pct !== undefined) metaParts.push(`纯度${Number(ld.purity_pct).toFixed(0)}%`);
          if (ld.csi_weight_pct) metaParts.push(`CSI${Number(ld.csi_weight_pct).toFixed(1)}%`);
          if (ld.corr_self !== null && ld.corr_self !== undefined) metaParts.push(`ρ=${Number(ld.corr_self).toFixed(2)}`);
          if (ld.purity_tag) metaParts.push(ld.purity_tag);
          const tip = metaParts.length ? ` title="${escapeHtml(metaParts.join(" · "))}"` : "";
          const badge = ld.purity_tag && ld.purity_tag !== "行业龙头" ? `·${ld.purity_tag}` : "";
          return `<span${tip}>${escapeHtml(ld.name)}(${capTxt}${fmtPct(ld.rs20)}${escapeHtml(badge)})</span>`;
        }).join("、") || "-";
        const pSum = row.purity_summary || {};
        const blockedNames = (pSum.blocked_mega_caps || []).slice(0, 3).map((b) => b.name).filter(Boolean);
        const poolTip = blockedNames.length ? ` title="已剔除擦边大票: ${escapeHtml(blockedNames.join("、"))}"` : "";
        const actionHtml = row.is_watched
          ? `<span class="cycle-badge watched">L2自选池</span>`
          : `<button type="button" class="mini-button" data-promote-watch="${escapeHtml(row.name)}">加入L2深跟</button>`;
        return `
          <tr>
            <td><strong>${escapeHtml(row.name)}</strong><br><small${poolTip}>${escapeHtml(row.archetype)} · ${row.code_count || 0}股${pSum.mode === "purity_v41" ? " · 提纯" : ""}</small></td>
            <td>${cycleBadge(row.stage, row.stage_label)}<br><small>${row.weeks_in_stage || 0}w · ${row.sort_score?.toFixed?.(1) ?? "-"}</small></td>
            <td><small>${escapeHtml(row.expectation_rung_label || row.expectation_rung || "-")}</small></td>
            <td>${fmtPct(rs20Lead)} / ${fmtPct(rs60Lead)}<br><small>300: ${fmtPct(m.rs20_vs_csi300)} / ${fmtPct(m.rs60_vs_csi300)}</small></td>
            <td>${fmtPct(m.leader_rs20)}<br><small>8W胜 ${m.win_weeks_8w ?? 0}w · MA60 ${fmtPctPlain(m.breadth_ma60)}</small></td>
            <td>相对5Y ${fmtPctPlain(relPx5)} / 拥挤 ${fmtPctPlain(crowd3y)}<br><small>${escapeHtml(pbText)}${posBadge}</small></td>
            <td><small>${escapeHtml(f.f10_role_label || "-")}<br>${escapeHtml(npTxt)} · ${escapeHtml(gmTxt)} · ${escapeHtml(capTxt)}</small></td>
            <td><small>${leadersHtml}</small></td>
            <td>${actionHtml}</td>
          </tr>
        `;
      }).join("");
    }
  }
}

document.addEventListener("click", (event) => {
  const stageChip = event.target.closest("[data-cycle-stage]");
  if (stageChip) {
    app.cycleRadarFilter.stage = stageChip.dataset.cycleStage || "ALL";
    renderCycleRadar();
    return;
  }
  const promoteBtn = event.target.closest("[data-promote-watch]");
  if (promoteBtn) {
    const trackName = promoteBtn.dataset.promoteWatch;
    promoteBtn.disabled = true;
    api("/api/cycle-radar/watch", { method: "POST", body: JSON.stringify({ track_name: trackName }) })
      .then((res) => {
        toast(`已加入 L2 深跟：${res.industry_name}`);
        return loadAll();
      })
      .catch((err) => toast(err.message))
      .finally(() => { promoteBtn.disabled = false; });
    return;
  }
  const refreshRadarBtn = event.target.closest("#cycleRadarRefreshBtn");
  if (refreshRadarBtn) {
    refreshRadarBtn.disabled = true;
    toast("正在刷新 L1 行业周期雷达...");
    api("/api/cycle-radar/refresh", { method: "POST", body: JSON.stringify({ sync_bars: false }) })
      .then((res) => {
        app.cycleRadar = res.radar || app.cycleRadar;
        renderCycleRadar();
        toast(`周期雷达刷新完成 (${res.summary?.as_of_date || "-"})`);
      })
      .catch((err) => toast(err.message))
      .finally(() => { refreshRadarBtn.disabled = false; });
  }
});

["cycleArchetypeFilter", "cycleSearchInput"].forEach((id) => {
  const el = $(id);
  if (!el) return;
  const handler = () => {
    app.cycleRadarFilter.archetype = $("cycleArchetypeFilter")?.value || "ALL";
    app.cycleRadarFilter.query = $("cycleSearchInput")?.value || "";
    renderCycleRadar();
  };
  el.addEventListener("input", handler);
  el.addEventListener("change", handler);
});

startApp().catch((error) => toast(error.message));

