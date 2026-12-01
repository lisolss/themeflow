const state = {
  includeArchived: false,
  selectedId: null,
  detail: null,
  busyAction: null,
  shadow: null,
  modalResolve: null,
};

const $ = (id) => document.getElementById(id);
const esc = (value) => String(value ?? '').replace(/[&<>'"]/g, (char) => ({'&':'&amp;','<':'&lt;','>':'&gt;',"'":'&#39;','"':'&quot;'}[char]));
const pretty = (value) => esc(JSON.stringify(value, null, 2));

async function request(path, options = {}) {
  const response = await fetch(path, { headers: {'Content-Type': 'application/json'}, ...options });
  const payload = await response.json().catch(() => ({error: `HTTP ${response.status}`}));
  if (!response.ok) throw new Error(payload.error || `HTTP ${response.status}`);
  return payload;
}

function showToast(message, error = false) {
  const node = $('toast');
  node.textContent = message;
  node.className = `toast show ${error ? 'error' : ''}`;
  window.clearTimeout(showToast.timer);
  showToast.timer = window.setTimeout(() => { node.className = 'toast'; }, 4200);
}

/* ------------------------------------------------------------------ *
 * 页内模态框
 * 原先用 window.confirm / window.prompt 取操作人，但原生对话框在部分
 * 浏览器与嵌入式 WebView 中被禁用，会报 "prompt() not support" 或静默
 * 返回空值，导致「确认发布」点了没有任何反应。
 * 这里改为纯 DOM 模态框，不依赖任何原生对话框 API。
 * ------------------------------------------------------------------ */
function closeModal(result) {
  const overlay = $('modalOverlay');
  overlay.classList.remove('show');
  overlay.setAttribute('aria-hidden', 'true');
  const resolve = state.modalResolve;
  state.modalResolve = null;
  if (resolve) resolve(result);
}

function openModal({title, body, confirmText = '确认', cancelText = '取消', danger = false, prompt = null}) {
  const overlay = $('modalOverlay');
  $('modalTitle').textContent = title;
  $('modalBody').innerHTML = body;
  const confirmBtn = $('modalConfirm');
  const cancelBtn = $('modalCancel');
  confirmBtn.textContent = confirmText;
  cancelBtn.textContent = cancelText;
  confirmBtn.className = danger ? 'button danger-solid' : 'button primary';

  const input = $('modalInput');
  const field = $('modalField');
  if (prompt) {
    field.style.display = '';
    $('modalInputLabel').textContent = prompt.label;
    input.value = prompt.value ?? '';
    input.placeholder = prompt.placeholder ?? '';
  } else {
    field.style.display = 'none';
    input.value = '';
  }

  overlay.classList.add('show');
  overlay.setAttribute('aria-hidden', 'false');
  if (prompt) setTimeout(() => { input.focus(); input.select(); }, 30);
  else setTimeout(() => confirmBtn.focus(), 30);

  confirmBtn.onclick = () => {
    if (prompt) {
      const value = input.value.trim();
      if (prompt.required !== false && !value) {
        input.classList.add('invalid');
        showToast('请先填写' + prompt.label, true);
        return;
      }
      input.classList.remove('invalid');
      closeModal({confirmed: true, value});
    } else {
      closeModal({confirmed: true});
    }
  };
  cancelBtn.onclick = () => closeModal({confirmed: false});
  overlay.onclick = (event) => { if (event.target === overlay) closeModal({confirmed: false}); };
  document.onkeydown = (event) => {
    if (!overlay.classList.contains('show')) return;
    if (event.key === 'Escape') closeModal({confirmed: false});
    if (event.key === 'Enter' && event.target === input) confirmBtn.click();
  };
  return new Promise((resolve) => { state.modalResolve = resolve; });
}

const BUSY_MESSAGES = {
  draft: '正在生成 Draft，请勿重复点击，等待 LLM 返回…',
  validate: '正在按 Gate 规则校验 Draft…',
  publish: '正在发布不可变 Playbook 版本…',
  archive: '正在归档…',
  resume: '正在恢复…',
};

function setActionBusy(actionKey, busy) {
  state.busyAction = busy ? actionKey : null;
  document.querySelectorAll('[data-action]').forEach((button) => { button.disabled = Boolean(busy); });
  const node = $('operationStatus');
  if (node) {
    const name = busy ? String(actionKey || '').split(':')[0] : '';
    node.textContent = busy ? (BUSY_MESSAGES[name] || '正在执行操作，请勿重复点击…') : '';
    node.className = busy ? 'operation-status show' : 'operation-status';
  }
}

function statusLabel(status) {
  return ({active:'活跃', archived:'已归档', paused:'已暂停', draft_ready:'Draft就绪', playbook_pending:'待生成剧本'})[status] || status || '-';
}
function statusClass(status) { return `status-pill status-${String(status || '').replaceAll('_','-')}`; }
function shortVersion(value) { return value ? esc(value.split('.').slice(0, 2).join('.')) : '<span class="muted">未发布</span>'; }
function formatTime(value) { return value ? esc(String(value).replace('T', ' ').slice(0, 19)) : '-'; }

const STAGE_LABELS = {
  baseline: '基线', anomaly: '异动', thesis_candidate: '假设候选',
  accumulating_evidence: '证据累积', fundamentally_validated: '基本面确认',
  market_confirmed: '市场确认', crowded: '拥挤', invalidated: '已证伪', expired: '已过期',
};
function stageLabel(stage) { return STAGE_LABELS[stage] || stage || '未知'; }
function stageClass(stage) { return `stage-badge stage-${String(stage || 'unknown').replaceAll('_','-')}`; }

function bar(value, total) {
  const pct = total > 0 ? Math.round((value / total) * 100) : 0;
  return `<div class="bar"><div class="bar-fill" style="width:${pct}%"></div><span>${value}</span></div>`;
}
function countList(counts, renderKey = (k) => k) {
  const entries = Object.entries(counts || {});
  if (!entries.length) return '<div class="muted">无</div>';
  const max = Math.max(...entries.map(([, v]) => v));
  return `<ul class="count-list">${entries.map(([k, v]) =>
    `<li><span class="count-key">${esc(renderKey(k))}</span>${bar(v, max)}</li>`).join('')}</ul>`;
}

function renderValidation(validation) {
  if (!validation) return '';
  const errors = Array.isArray(validation.errors) ? validation.errors : [];
  const warnings = Array.isArray(validation.warnings) ? validation.warnings : [];
  const status = validation.ok ? '通过' : '未通过';
  const items = (values, className) => values.length
    ? `<ul class="${className}">${values.map((value) => `<li>${esc(value)}</li>`).join('')}</ul>`
    : '<div class="muted">无</div>';
  return `<div class="subsection validation-panel"><h3>Gate校验结果 <em>${status}</em></h3>
    <div class="validation-group"><strong>错误</strong>${items(errors, 'validation-errors')}</div>
    <div class="validation-group"><strong>警告</strong>${items(warnings, 'validation-warnings')}</div>
  </div>`;
}

function renderStats(health) {
  const registry = health.watch_registry || {};
  $('activeCount').textContent = registry.active ?? '-';
  $('archivedCount').textContent = registry.archived ?? '-';
  $('telegramStatus').textContent = health.telegram?.status === 'success' ? '正常' : (health.telegram?.status || '-');
  const backfill = health.backfill || {};
  $('backfillStatus').textContent = backfill.remaining_unique_failed_targets === 0 ? '已完成' : `${backfill.remaining_unique_failed_targets} 待处理`;
  $('llmStatus').textContent = health.llm?.status === 'configured' ? '已配置' : (health.llm?.status || '-');
}

function renderShadowSummary() {
  const node = $('shadowSummary');
  if (!node) return;
  const payload = state.shadow || {};
  const counts = payload.stage_counts || {};
  const wouldChange = payload.would_change_count ?? 0;
  const entries = Object.entries(counts);
  if (!entries.length) {
    node.innerHTML = `<div class="shadow-head"><b>影子阶段</b><span class="muted">尚未产生影子结论（等待下一轮 TelegramFetch 写入）</span></div>`;
    return;
  }
  node.innerHTML = `
    <div class="shadow-head">
      <b>影子阶段分布 <em>只读 · 不改变真实状态</em></b>
      <span class="muted">更新于 ${formatTime(payload.generated_at)} · 与 registry 不同者 ${wouldChange} 个</span>
    </div>
    <div class="stage-chips">${entries.map(([stage, n]) =>
      `<span class="${stageClass(stage)}">${esc(stageLabel(stage))} <b>${n}</b></span>`).join('')}</div>
    <div class="muted small">${esc(payload.note || '')}</div>`;
}

function renderRows(payload) {
  const rows = payload.records || [];
  const shadowIndustries = (state.shadow && state.shadow.industries) || {};
  $('listMeta').textContent = `${rows.length} 个行业 · ${state.includeArchived ? '包含归档' : '当前跟踪'}`;
  $('industryRows').innerHTML = rows.length ? rows.map((row) => {
    const shadow = shadowIndustries[row.industry_id] || {};
    const shadowStage = shadow.shadow_stage;
    const differs = shadowStage && shadowStage !== row.opportunity_stage;
    const cyc = row.cycle_summary || {};
    const cycPill = cyc.stage ? `<span class="cycle-stage-pill ${esc(cyc.stage)}">${esc(cyc.stage_label || cyc.stage)}</span>` : '';
    const cycSub = cyc.stage ? `<small>${esc(cyc.expectation_rung || '-')} · 中军RS20 ${fmtSignedPct(cyc.rs20_vs_lead ?? cyc.rs20)} (300 ${fmtSignedPct(cyc.rs20_vs_csi300)}) · 3Y拥挤 ${fmtPlainPct(cyc.crowd_pct_3y)} · ${cyc.weeks_in_stage || 0}w</small>` : '';
    return `
    <tr data-industry-id="${esc(row.industry_id)}">
      <td><button class="link industry-link" data-action="detail" data-id="${esc(row.industry_id)}">${esc(row.industry_name)}</button><small>${esc(row.industry_id)} · ${esc(cyc.archetype || '-')}</small></td>
      <td><span class="${statusClass(row.status)}">${esc(statusLabel(row.status))}</span></td>
      <td>
        <div class="stage-cell">
          ${cycPill || `<span class="${stageClass(row.opportunity_stage)}" title="registry 中的真实阶段">${esc(stageLabel(row.opportunity_stage))}</span>`}
          ${differs && !cycPill ? `<span class="stage-arrow">→</span><span class="${stageClass(shadowStage)}" title="影子推导阶段（仅供核对）">${esc(stageLabel(shadowStage))}</span>` : ''}
        </div>
        ${cycSub}
      </td>
      <td>${shortVersion(row.playbook_version)}${row.draft_available ? '<small>Draft可查看</small>' : ''}</td>
      <td><div>${formatTime(row.last_run_at)}</div><small>下次 ${formatTime(row.next_run_at)}</small></td>
      <td>${row.pending_verification_count ?? 0}</td>
      <td><div class="row-actions">
        <button class="button mini" data-action="detail" data-id="${esc(row.industry_id)}">详情</button>
        ${row.status === 'archived' ? `<button class="button mini" data-action="resume" data-id="${esc(row.industry_id)}">恢复</button>` : `<button class="button mini danger" data-action="archive" data-id="${esc(row.industry_id)}">归档</button>`}
        ${row.status !== 'archived' ? `<button class="button mini" data-action="draft" data-id="${esc(row.industry_id)}">生成Draft</button>` : ''}
      </div></td>
    </tr>`;
  }).join('') : '<tr><td colspan="7" class="empty">暂无行业</td></tr>';
}

function renderStageTimeline(history) {
  if (!history || !history.length) return '<div class="empty">暂无阶段记录</div>';
  const rows = history.slice().reverse();
  return `<ol class="timeline">${rows.map((row) => `
    <li>
      <div class="timeline-head">
        <span class="timeline-time">${formatTime(row.evaluation_as_of)}</span>
        <span class="${stageClass(row.opportunity_stage)}">${esc(stageLabel(row.opportunity_stage))}</span>
        ${row.shadow_stage && row.shadow_stage !== row.opportunity_stage
          ? `<span class="stage-arrow">→</span><span class="${stageClass(row.shadow_stage)}">${esc(stageLabel(row.shadow_stage))}</span>` : ''}
      </div>
      <div class="timeline-reason">${esc(row.change_reason || '-')}</div>
      <div class="timeline-meta">
        <span>证据 ${row.evidence_count ?? 0}</span>
        <span>反证 ${row.counter_evidence_count ?? 0}</span>
        <span>待验证 ${row.pending_verification_count ?? 0}</span>
      </div>
    </li>`).join('')}</ol>`;
}

function renderEvidence(items) {
  if (!items || !items.length) return '<div class="empty">暂无证据</div>';
  return items.slice(0, 20).map((row) => `
    <article class="evidence">
      <div class="evidence-head">
        <span class="tier tier-${esc(row.source_tier || 'x')}">${esc(row.source_tier || '-')}</span>
        <span class="evidence-class">${esc(row.evidence_class || '-')}</span>
        <span class="direction direction-${esc(row.direction || 'unknown')}">${esc(row.direction || 'unknown')}</span>
        <span class="muted">${formatTime(row.published_at || row.available_at)}</span>
      </div>
      <p>${esc(String(row.subject || '').slice(0, 200))}</p>
      <small>${esc(row.source_family || row.source_id || '')}</small>
    </article>`).join('');
}

function renderObservations(observations) {
  if (!observations || !observations.length) return '<div class="empty">暂无观察</div>';
  const analyzed = observations.filter((row) => row.analysis_status === 'analyzed');
  const unavailable = observations.filter((row) => row.analysis_status !== 'analyzed');
  const block = (rows, showClaim) => rows.map((row) => `
    <article class="observation">
      <div>
        <b class="direction direction-${esc(row.analysis?.direction || 'unknown')}">${esc(row.analysis?.direction || row.analysis_status || 'unknown')}</b>
        <span>${formatTime(row.published_at)}</span>
      </div>
      <p>${esc(showClaim ? (row.analysis?.claim || '无结构化结论') : (row.analysis?.research_gap || '分析不可用'))}</p>
      <small>${esc(row.source_id)} · ${esc(row.message_id)}</small>
    </article>`).join('');
  return `
    <div class="subsection"><h3>已分析观察 <em>${analyzed.length}</em></h3>
      ${analyzed.length ? block(analyzed.slice(0, 8), true) : '<div class="empty">暂无</div>'}</div>
    ${unavailable.length ? `<details class="subsection collapsed"><summary>未分析观察 ${unavailable.length}（LLM 不可用或历史回补）</summary>
      ${block(unavailable.slice(0, 10), false)}</details>` : ''}`;
}

function renderTracking(tracking) {
  if (!tracking) return '';
  const obs = tracking.observation_counts || {};
  const ev = tracking.evidence_counts || {};
  const shadow = tracking.shadow || {};
  const registryStage = tracking.registry_stage;
  const shadowStage = shadow.stage;
  const differs = shadowStage && shadowStage !== registryStage;
  return `
    <div class="subsection tracking-panel">
      <h3>持续分析跟踪 <em>聚合视图</em></h3>
      <div class="tracking-grid">
        <div class="tracking-cell"><span>registry 阶段</span><strong class="${stageClass(registryStage)}">${esc(stageLabel(registryStage))}</strong></div>
        <div class="tracking-cell"><span>影子推导阶段</span><strong class="${stageClass(shadowStage)}">${esc(stageLabel(shadowStage))}</strong>
          ${differs ? '<small class="warn-text">与真实阶段不一致</small>' : '<small class="muted">与真实阶段一致</small>'}</div>
        <div class="tracking-cell"><span>验证分</span><strong>${shadow.scores?.validation_score ?? '-'}</strong></div>
        <div class="tracking-cell"><span>独立来源家族</span><strong>${ev.distinct_source_families ?? '-'}</strong></div>
        <div class="tracking-cell"><span>观测总数</span><strong>${obs.total ?? '-'}</strong>
          <small>已分析 ${obs.analyzed ?? 0} / 不可用 ${obs.unavailable ?? 0}</small></div>
        <div class="tracking-cell"><span>证据总数</span><strong>${ev.total ?? '-'}</strong>
          <small>其中反证 ${ev.counter ?? 0}</small></div>
      </div>
      ${shadow.reason ? `<div class="shadow-reason"><b>影子判定理由：</b>${esc(shadow.reason)}</div>` : ''}
      <div class="tracking-lists">
        <div><h4>证据来源家族</h4>${countList(tracking.evidence_by_family)}</div>
        <div><h4>证据等级</h4>${countList(tracking.evidence_by_tier, (k) => 'Tier ' + k)}</div>
        <div><h4>证据类型</h4>${countList(tracking.evidence_by_class)}</div>
        <div><h4>证据方向</h4>${countList(tracking.evidence_by_direction)}</div>
        <div><h4>待验证项状态</h4>${countList(tracking.verification_status_counts)}</div>
      </div>
    </div>
    <div class="subsection"><h3>阶段演进时间线 <em>${(tracking.stage_history || []).length}</em></h3>
      ${renderStageTimeline(tracking.stage_history)}</div>`;
}

function fmtSignedPct(value) {
  if (value === undefined || value === null || Number.isNaN(Number(value))) return '-';
  const num = Number(value) * 100;
  return `${num >= 0 ? '+' : ''}${num.toFixed(1)}%`;
}

function fmtPlainPct(value) {
  if (value === undefined || value === null || Number.isNaN(Number(value))) return '-';
  return `${(Number(value) * 100).toFixed(0)}%`;
}

function fmtPctPts(value) {
  if (value === undefined || value === null || Number.isNaN(Number(value))) return '-';
  const num = Number(value);
  return `${num >= 0 ? '+' : ''}${num.toFixed(1)}pct`;
}

function renderCycleCockpit(data) {
  const cyc = data.cycle;
  const record = data.record || {};
  if (!cyc) {
    return '<div class="cycle-cockpit-card"><div class="muted">暂无 Cycle V3 周期驾驶舱快照（等待盘后运行或刷新）。</div></div>';
  }
  const m = cyc.market || {};
  const f = cyc.f10 || {};
  const pos = cyc.positioning || {};
  const info = cyc.info || {};
  const delta = data.weekly_delta || cyc.weekly_delta || {};
  const rs20Lead = m.rs20_vs_lead ?? m.rs20;
  const rs60Lead = m.rs60_vs_lead ?? m.rs60;
  const crowd3y = m.crowd_pct_3y ?? m.crowd_pct_250d;
  const relPx5 = m.rel_px_pct_5y ?? m.px_pct_3y;
  const gmDisplay = f.gm_applicable === false ? '不适用' : fmtPctPts(f.agg_gm_change ?? f.median_gm_change);
  const capDisplay = f.capex_applicable === false ? '不适用' : fmtSignedPct(f.agg_capex_yoy ?? f.median_capex_yoy);
  const pbSub = m.pb_median !== null && m.pb_median !== undefined
    ? ` · PB ${Number(m.pb_median).toFixed(1)}(${fmtPlainPct(m.pb_pct_5y)})`
    : '';
  const turnSub = m.rel_turnover_ratio ? ` · 相对换手 ${Number(m.rel_turnover_ratio).toFixed(2)}x` : '';
  const posCard = pos.has_data
    ? `<div class="cycle-kpi"><span>公募机构持仓 (${esc(pos.latest_quarter || '-')})</span><strong>${esc(pos.positioning_label || '-')} (${pos.fund_overweight_ratio ? Number(pos.fund_overweight_ratio).toFixed(2) + 'x' : '-'})</strong><small>仓位 ${Number(pos.fund_weight_pct || 0).toFixed(2)}% (环比${pos.fund_weight_qoq_pct !== null && pos.fund_weight_qoq_pct !== undefined ? (pos.fund_weight_qoq_pct >= 0 ? '+' : '') + Number(pos.fund_weight_qoq_pct).toFixed(2) + 'pct' : '-'}) · 3Y分位 ${fmtPlainPct(pos.fund_pct_3y)}</small></div>`
    : '';
  const rungOrder = ['L1_narrative_policy', 'L2_channel_price', 'L3_order_forecast', 'L4_earnings_realized'];
  const curIdx = rungOrder.indexOf(cyc.expectation_rung || '');
  const ladderHtml = [
    { key: 'L1_narrative_policy', text: 'L1 供给/政策/叙事' },
    { key: 'L2_channel_price', text: 'L2 价格/排产/研报' },
    { key: 'L3_order_forecast', text: 'L3 订单/CapEx/预告' },
    { key: 'L4_earnings_realized', text: 'L4 F10业绩兑现' },
  ].map((step, idx) => `<div class="rung-step ${idx <= curIdx ? 'reached' : ''}">${step.text}</div>`).join('');

  const fmtPurity = (ld) => {
    const parts = [];
    if (ld.zygc_pct !== null && ld.zygc_pct !== undefined) parts.push(`营${Number(ld.zygc_pct).toFixed(0)}%`);
    else if (ld.purity_pct !== null && ld.purity_pct !== undefined) parts.push(`纯${Number(ld.purity_pct).toFixed(0)}%`);
    if (ld.csi_weight_pct) parts.push(`CSI${Number(ld.csi_weight_pct).toFixed(1)}%`);
    return parts.length ? parts.join(' / ') : '-';
  };
  const pSum = cyc.purity_summary || {};
  const blockedNote = (pSum.blocked_mega_caps || []).length
    ? `<div class="muted" style="margin-top:6px;font-size:12px;">已拦截擦边/错配大票（前${Math.min(5, pSum.blocked_mega_caps.length)}）：${pSum.blocked_mega_caps.slice(0, 5).map((b) => `${esc(b.name)}(${b.mcap_yi ? Number(b.mcap_yi).toFixed(0) + '亿' : '-'})`).join('、')}</div>`
    : '';
  const leadersHtml = (cyc.core_leaders || []).length
    ? `<table style="margin-top:6px;"><thead><tr><th>代码</th><th>名称</th><th>流通市值(亿)</th><th>20D日均(亿)</th><th>纯度/权重</th><th>相关性(ρ)</th><th>来源锚</th><th>RS20</th><th>RS60</th><th>最新净利YoY</th></tr></thead><tbody>${(cyc.core_leaders || []).map((ld) => `
      <tr><td>${esc(ld.code)}</td><td>${esc(ld.name)}</td><td>${ld.mcap_yi ? Number(ld.mcap_yi).toFixed(0) : '-'}</td><td>${Number(ld.amt20_yi || 0).toFixed(1)}</td><td>${esc(fmtPurity(ld))}</td><td>${ld.corr_self !== null && ld.corr_self !== undefined ? Number(ld.corr_self).toFixed(2) : '-'}</td><td>${esc(ld.purity_tag || '-')}</td><td>${fmtSignedPct(ld.rs20)}</td><td>${fmtSignedPct(ld.rs60)}</td><td>${ld.latest_np_yoy !== null && ld.latest_np_yoy !== undefined ? fmtSignedPct(ld.latest_np_yoy) : '-'}</td></tr>
    `).join('')}</tbody></table>${blockedNote}`
    : '<div class="muted">暂无中军样本</div>';

  const cats = (delta.confirmed_catalysts || []).map((c) => `<li>${esc(c)}</li>`).join('');
  const invs = (delta.invalidator_hits || []).map((c) => `<li style="color:#b91c1c;">${esc(c)}</li>`).join('');

  return `
    <div class="cycle-cockpit-card">
      <div class="cycle-cockpit-head">
        <div>
          <span class="cycle-stage-pill ${esc(cyc.stage)}">${esc(cyc.stage_label || cyc.stage)}</span>
          <strong> · ${esc(cyc.archetype || '-')} · 已持续 ${cyc.weeks_in_stage || 0} 周</strong>
          <div class="muted">${esc(cyc.reason || '')}</div>
        </div>
        <button class="button mini" data-action="delta-review" data-id="${esc(record.industry_id)}">执行周度Delta复核</button>
      </div>
      <div class="rung-ladder">${ladderHtml}</div>
      <div class="cycle-cockpit-grid">
        <div class="cycle-kpi"><span>RS20 / RS60 (vs 中军基准)</span><strong>${fmtSignedPct(rs20Lead)} / ${fmtSignedPct(rs60Lead)}</strong><small>vs 沪深300: ${fmtSignedPct(m.rs20_vs_csi300)} / ${fmtSignedPct(m.rs60_vs_csi300)}</small></div>
        <div class="cycle-kpi"><span>相对5Y位置 / 相对拥挤分位</span><strong>${fmtPlainPct(relPx5)} / ${fmtPlainPct(crowd3y)}</strong><small>绝3Y ${fmtPlainPct(m.px_pct_3y)}${pbSub}${turnSub}</small></div>
        <div class="cycle-kpi"><span>F10 整体/中军 (${esc(f.latest_period || '-')})</span><strong>${esc(f.f10_role_label || '-')}</strong><small>整利${fmtSignedPct(f.agg_np_yoy ?? f.median_np_yoy)} · 领${fmtSignedPct(f.leader_median_np_yoy)} · 毛利${gmDisplay} · 营${fmtSignedPct(f.agg_rev_yoy ?? f.median_rev_yoy)} · CapEx${capDisplay}</small></div>
        <div class="cycle-kpi"><span>中军 vs 尾部 / 8W胜周</span><strong>${fmtSignedPct(m.leader_rs20)} / ${fmtSignedPct(m.tail_rs20)}</strong><small>8W胜周 ${m.win_weeks_8w ?? 0}w · MA60宽度 ${fmtPlainPct(m.breadth_ma60)}</small></div>
        ${posCard}
        <div class="cycle-kpi"><span>L2 研报30D密度 (hyty)</span><strong>${info.report_count_30d ?? 0} 篇 (前30D ${info.report_count_prev30 ?? 0})</strong><small>${info.report_surge ? '研报激增' : '常态'} · 偏多 ${fmtPlainPct(info.report_bull_ratio_30d)}</small></div>
        <div class="cycle-kpi"><span>L2 信号多空比 (30D)</span><strong>${fmtPlainPct(info.signal_bull_ratio_30d)} (前30D ${fmtPlainPct(info.signal_bull_ratio_prev30)})</strong><small>多 ${info.signal_bull_count_30d ?? 0} / 空 ${info.signal_bear_count_30d ?? 0}</small></div>
      </div>
      <div class="cycle-delta-box">
        <div><strong>每周预期 Delta (${esc(delta.week_key || '-')}, ${esc(delta.source || '-')}, 方向: ${esc(delta.delta_direction || '-')})</strong></div>
        <div>${esc(delta.delta_summary || info.belief_summary || '暂无本周 Delta 复核摘要')}</div>
        ${cats ? `<ul>${cats}</ul>` : ''}
        ${invs ? `<ul>${invs}</ul>` : ''}
      </div>
      <div class="subsection"><h3>核心中军微观强弱与基本面锚（纯度×容量×相关性综合甄选 · 不含个股买卖点）</h3>${leadersHtml}</div>
    </div>
  `;
}

function renderDetail(data) {
  state.detail = data;
  const record = data.record || {};
  $('detailTitle').textContent = record.industry_name || '选择一个行业';
  const status = $('detailStatus');
  status.textContent = statusLabel(record.status);
  status.className = statusClass(record.status);
  const draft = data.draft;
  const observations = data.observations || [];
  const pending = data.pending_verifications || [];
  const evidence = data.evidence || [];
  $('detailBody').innerHTML = `
    ${renderCycleCockpit(data)}
    <div class="detail-grid">
      <div><span>Industry ID</span><strong>${esc(record.industry_id)}</strong></div>
      <div><span>Playbook版本</span><strong>${esc(record.playbook_version || '未发布')}</strong></div>
      <div><span>上次运行</span><strong>${formatTime(record.last_run_at)}</strong></div>
      <div><span>下次运行</span><strong>${formatTime(record.next_run_at)}</strong></div>
      <div><span>OpportunityStage</span><strong class="${stageClass(record.opportunity_stage)}">${esc(stageLabel(record.opportunity_stage))}</strong></div>
      <div><span>ThemeState</span><strong>${esc(record.theme_state || 'unknown')}</strong></div>
    </div>
    <div class="detail-actions">
      <button class="button" data-action="draft" data-id="${esc(record.industry_id)}">重新生成Draft</button>
      <button class="button" data-action="validate" data-id="${esc(record.industry_id)}">校验Draft</button>
      <button class="button primary" data-action="publish" data-id="${esc(record.industry_id)}">确认发布</button>
    </div>
    ${renderValidation(data.validation)}
    ${renderTracking(data.tracking)}
    ${renderObservations(observations)}
    <div class="subsection"><h3>证据明细 <em>${evidence.length}</em></h3>${renderEvidence(evidence)}</div>
    <div class="subsection"><h3>PendingVerification <em>${pending.length}</em></h3>${pending.length ? pending.slice(0, 8).map((row) => `<div class="pending"><span class="${statusClass(row.status)}">${esc(row.status)}</span><p>${esc(row.claim)}</p></div>`).join('') : '<div class="empty">暂无待验证假设</div>'}</div>
    <div class="subsection"><h3>Draft / Gate</h3>${draft ? `<details><summary>${esc(draft.draft_id || '当前 Draft')} · ${esc(draft.model || '-')}</summary><pre>${pretty(draft.draft_payload || draft)}</pre></details>` : '<div class="empty">尚未生成 Draft</div>'}</div>`;
}

async function loadList() {
  const payload = await request(`/api/industries?include_archived=${state.includeArchived}`);
  renderRows(payload);
  if (state.selectedId) {
    try { renderDetail(await request(`/api/industries/${encodeURIComponent(state.selectedId)}`)); } catch (_) { state.selectedId = null; }
  }
}
async function loadHealth() { renderStats(await request('/api/health')); }
async function loadShadow() {
  try { state.shadow = await request('/api/shadow-stages'); } catch (_) { state.shadow = null; }
  renderShadowSummary();
}
async function refresh() {
  try { await Promise.all([loadHealth(), loadShadow(), loadList()]); } catch (error) { showToast(error.message, true); }
}
async function selectIndustry(id) {
  state.selectedId = id;
  try { renderDetail(await request(`/api/industries/${encodeURIComponent(id)}`)); } catch (error) { showToast(error.message, true); }
}

async function confirmAndRun(name, id, record) {
  const label = {draft: '重新生成 Draft', validate: '校验 Draft', archive: '归档', resume: '恢复'}[name] || name;
  const detailText = {
    draft: '将调用 LLM 生成新的 Playbook Draft，可能需要数十秒。',
    validate: '将按 Gate 规则校验当前 Draft，不会修改任何状态。',
    archive: '归档后该行业不再参与持续跟踪，可随时恢复。',
    resume: '恢复后重新参与持续跟踪。',
  }[name] || '';
  const answers = await openModal({
    title: `${label} — 确认`,
    body: `<p>行业：<b>${esc(record?.industry_name || id)}</b></p><p class="muted">${esc(detailText)}</p>`,
    confirmText: `确认${label}`,
    danger: name === 'archive',
  });
  if (!answers?.confirmed) return null;
  return request(`/api/industries/${encodeURIComponent(id)}/${name}`, {method:'POST', body:'{}'});
}

async function action(name, id) {
  if (state.busyAction) { showToast('请勿重复点击，当前操作正在处理中', true); return; }
  const record = state.detail?.record;
  setActionBusy(`${name}:${id}`, true);
  try {
    let result;
    if (name === 'publish') {
      // 先用页内模态框做风险确认并取操作人，完全不依赖 window.confirm/prompt
      const answers = await openModal({
        title: '确认发布 Playbook',
        body: `<p>发布后将创建<b>不可变</b>的 Playbook 版本，并写入版本账本。</p>
               <p class="muted">行业：<b>${esc(record?.industry_name || id)}</b>　Draft：${esc(state.detail?.draft?.draft_id || record?.draft_id || '-')}</p>
               <p class="muted">发布前会再次执行 Gate 校验；校验不通过将被拒绝。</p>`,
        confirmText: '确认发布',
        prompt: {label: '操作人标识', value: 'gui', placeholder: '例如 gui / lisol', required: true},
      });
      if (!answers?.confirmed) return;
      result = await request(`/api/industries/${encodeURIComponent(id)}/publish`, {
        method: 'POST',
        body: JSON.stringify({confirmed: true, operator: answers.value}),
      });
      showToast('发布成功：' + (result.playbook_version || ''));
    } else {
      result = await confirmAndRun(name, id, record);
      if (result === null) return;
      showToast(name === 'draft' ? 'Draft生成完成' : name === 'validate' ? (result.ok ? 'Gate校验通过' : 'Gate校验未通过') : '操作完成', !result.ok && name === 'validate');
    }
    if (name === 'validate') { renderDetail({...state.detail, validation: result}); return; }
    await refresh();
    if (id) await selectIndustry(id);
  } catch (error) {
    showToast(error.message, true);
  } finally {
    setActionBusy(null, false);
  }
}

$('refreshBtn').addEventListener('click', refresh);
$('archivedToggle').addEventListener('change', (event) => { state.includeArchived = event.target.checked; refresh(); });
$('addForm').addEventListener('submit', async (event) => {
  event.preventDefault();
  const name = $('industryName').value.trim();
  if (!name) return;
  try {
    const result = await request('/api/industries', {method:'POST', body: JSON.stringify({industry_name:name})});
    $('industryName').value = '';
    $('addMessage').textContent = `${result.industry_name} 已加入 WatchRegistry，可继续生成 Draft。`;
    showToast('行业已添加');
    await refresh();
    await selectIndustry(result.industry_id);
  } catch (error) { $('addMessage').textContent = error.message; showToast(error.message, true); }
});
$('industryRows').addEventListener('click', (event) => {
  const button = event.target.closest('[data-action]');
  if (!button) return;
  const id = button.dataset.id;
  if (button.dataset.action === 'detail') selectIndustry(id); else action(button.dataset.action, id);
});
$('detailBody').addEventListener('click', (event) => {
  const button = event.target.closest('[data-action]');
  if (!button) return;
  if (button.dataset.action === 'delta-review') {
    const id = button.dataset.id;
    button.disabled = true;
    showToast('正在执行周度 Delta 复核...');
    request(`/api/industries/${encodeURIComponent(id)}/delta-review`, { method: 'POST', body: JSON.stringify({ use_llm: true }) })
      .then(() => { showToast('周度 Delta 复核完成'); return refresh(); })
      .catch((error) => showToast(error.message, true))
      .finally(() => { button.disabled = false; });
    return;
  }
  action(button.dataset.action, button.dataset.id);
});
refresh();
