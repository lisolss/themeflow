# ThemeFlow GUI 刷新与筛选数据一致性设计

**日期：** 2026-07-13  
**状态：** 已实施并完成验证；2026-07-15 根据二波物化快照架构再次对齐。  
**范围：** ThemeFlow 本地 GUI 的刷新、筛选、数据版本、文件读写和缓存一致性

> **后续演进：** 本设计中的 official/discovery 服务端筛选分页、generation/revision 原子提交、stale 面板、原子 JSONL、缓存头和 capability handshake 均已实施。2026-07-15 起，`source=second_wave` 不再按本设计中的请求时重算路径执行，而是只读取 `data/runtime/second_wave/latest.json` 物化快照；当前实现以 `docs/superpowers/specs/2026-07-14-second-wave-materialized-screening-design.md` 为准。


## 1. 实施前背景（已解决）

ThemeFlow GUI 当前由静态 HTML/JavaScript 前端和 Python `ThreadingHTTPServer` 后端组成。页面顶部刷新先请求 dashboard，再并行请求 radar、review、backtest、status、tasks 等接口。各接口独立扫描磁盘报告目录，因此一次刷新可能混合多个时间点的数据。

已确认的问题包括：

1. 二波质量门槛修改后，顶部刷新不携带当前门槛，但输入框仍保留原值。
2. 正式信号在后端读取前 50 条、dashboard 返回前 30 条后才在前端筛选，导致 P0/P1/P2/P4 结果不完整。
3. 二波门槛的 `input` 和 `change` 会产生重叠请求，旧响应可能覆盖新响应。
4. 顶部刷新不会重新请求当前题材详情。
5. 正式信号表可能展示盘中信号，却仍显示日报来源。
6. dashboard、radar、review、status 和二波筛选没有统一的数据版本提交规则。
7. `signals.jsonl` 使用非原子覆盖写入，读取端会静默跳过写入中的不完整行。
8. 可选接口失败时继续显示旧数据，但具体面板没有明确的 stale 标记。
9. 静态资源和 API 缺少明确缓存策略，前端没有校验后端能力版本。

## 2. 目标

实施完成后必须满足：

- 页面显示的筛选条件与后端实际使用的筛选条件完全一致。
- 只有最后一次筛选请求可以更新页面。
- 正式信号筛选针对当前来源的全部信号执行，而不是针对截断子集执行。
- 页面明确展示总数、筛选后数量、当前页范围和数据来源 revision。
- 顶部刷新会重新获取当前题材详情。
- 一次刷新只在关键 source revision 一致时整体提交；不一致时自动重试一次，仍不一致则对应面板 fail closed。
- 文件读取不会把写入中的部分 JSONL 当成有效完整结果。
- 接口失败时保留旧数据，但面板必须显示 stale、失败接口和最后成功时间。
- 浏览器不会因静态资源缓存或旧后端进程而静默混用不兼容版本。

## 3. 非目标

本轮不做：

- 重写全部 GUI 为 React/Vue 等框架。
- 把所有 GUI 数据合并成一个超大 `/api/ui-snapshot` 响应。
- 改变正式信号、二波策略或人工复核的业务规则。
- 改变报告目录结构或删除 JSON/JSONL 事实账本。
- 对历史 review queue 做新的业务过滤定义；只增加来源元数据和 stale 标识。

## 4. 总体方案

采用“服务端筛选分页 + 前端原子提交 + revision 校验”的渐进方案。

### 4.1 服务端信号查询

新增 `GuiSignalService` 和 `GET /api/signals`：

查询参数：

- `source`: `official`、`discovery`、`second_wave`
- `priority`: `ALL`、`P0`、`P1`、`P2`、`P4`
- `page`: 从 1 开始
- `page_size`: 默认 50，最大 200

响应：

```json
{
  "source": "official",
  "priority": "P4",
  "page": 1,
  "page_size": 50,
  "total_count": 204,
  "filtered_count": 197,
  "rows": [],
  "source_revision": {
    "date": "2026-07-13",
    "slot": "09-35",
    "path": "...",
    "revision": "..."
  },
  "generated_at": "..."
}
```

规则：

- official 必须读取当前正式信号源的全部 JSONL 行，然后去重、筛选、分页。
- discovery 从当前 snapshot 的全部 theme discovery candidates 中筛选、分页。
- second_wave 使用当前 active screening 的完整筛选结果；如果当前实现只保留 80 条，后端必须移除该预截断，分页后再摘要。
- `total_count` 是该 source 的全量去重数量。
- `filtered_count` 是应用 priority 后的数量。
- 只对当前页调用 `_signal_summary`，避免把全部重型 evidence payload 发送到浏览器。
- 非法参数返回 400，而不是静默回退。

Dashboard 仍可保留首页预览，但 `signals_count` 必须反映当前正式信号全量去重数量。信号中心不再使用 `dashboard.signals` 作为正式列表。

### 4.2 前端筛选状态

新增状态：

```javascript
signalQuery: {
  source: "official",
  priority: "ALL",
  page: 1,
  pageSize: 50,
  requestId: 0,
  loading: false,
},
signalPage: {
  rows: [],
  total_count: 0,
  filtered_count: 0,
  source_revision: {},
},
```

规则：

- 切换 source 或 priority 时把 page 重置为 1，并请求 `/api/signals`。
- 翻页只更新 page。
- 每次请求递增 `requestId`；响应只有在 requestId 仍为最新值时才能提交。
- 筛选按钮 active 状态完全由 app state 渲染，不依赖初始 HTML class。
- 页面显示“筛选后 X / 总计 Y，当前 A-B”。
- localStorage 只持久化合法 source；priority 和 page 本轮不持久化，浏览器完整重载后回到 ALL/1。

### 4.3 二波质量门槛请求

新增独立请求控制：

```javascript
secondWaveRequestId
secondWaveAbortController
secondWaveAppliedGate
secondWaveQualityGateDirty
```

规则：

- `input` 只做 500ms debounce。
- `change` 先清除 debounce timer，再立即请求。
- 新请求发起前 abort 旧请求。
- 请求 URL 必须由当前三个输入框构造。
- 响应返回 `requested_quality_gate`，前端核对它与当前输入框值相同后才提交。
- 成功提交后更新 `secondWaveAppliedGate` 并把 dirty 设为 false。
- 顶部刷新必须调用同一个 URL 构造函数；不能硬编码无参数 endpoint。
- 结果汇总明确显示“当前结果门槛”，用于与输入框对照。

### 4.4 一次刷新原子提交

`loadAllOnce()` 改为两阶段：

1. 获取 dashboard 作为本轮 expected source revision。
2. 并行获取其他接口和当前 `/api/signals` 页面，但所有结果先放入局部变量。
3. 校验关键 revision：
   - radar source 对 dashboard market state source。
   - official signal page source 对 dashboard active signal source。
   - second-wave screening source对 dashboard active signal source。
   - review queue 增加 `current_signal_source`，对 dashboard active signal source。
   - system status 增加 `active_signal_source` 和 `market_state_source`，分别对 dashboard。
   - 当前 theme detail 增加 `active_signal_source`，对 dashboard active signal source。
4. 如果关键 revision 不一致，整轮重新执行一次。
5. 第二次仍不一致时：
   - dashboard 作为主数据提交。
   - 不一致面板不提交新 payload，保留旧 payload并标记 stale；没有旧 payload时显示空状态。
   - 禁止把已知不一致数据伪装成正常刷新结果。
6. 校验完成后一次性更新 `app`，再调用 `renderAll()`。

刷新采用 generation id。较旧的全局刷新即使最后完成，也不能覆盖较新的刷新。

### 4.5 题材详情刷新

如果 `selectedThemeId` 非空，顶部刷新并行请求当前 `/api/theme-detail`。

题材详情响应增加：

```json
{
  "active_signal_source": {
    "revision": "..."
  }
}
```

只有 revision 与 dashboard active signal source 一致时才提交。失败或不一致时保留旧详情并显示 stale 标识。

### 4.6 面板 stale 状态

新增：

```javascript
panelStatus: {
  dashboard: { stale: false, error: "", lastSuccessAt: "" },
  radar: {},
  signals: {},
  review: {},
  secondWave: {},
  status: {},
  themeDetail: {},
}
```

要求：

- `safeApi` 不再只返回裸 fallback；返回 `{ok, data, error}`。
- 成功后记录 `lastSuccessAt`。
- 失败时保留旧数据，但对应面板显示“刷新失败，当前为上次成功数据”。
- 顶部 runtime meta 汇总 stale 面板名称，而不是只显示数量。
- Dashboard 失败时整轮不提交，页面顶部持续显示刷新失败和原 dashboard 生成时间。

### 4.7 文件原子写入与稳定读取

新增通用 `atomic_write_jsonl(path, rows)`：

1. 在目标目录创建唯一临时文件。
2. 完整写入并 flush。
3. `os.replace()` 替换目标文件。
4. 异常时清理临时文件。

替换 GUI 当前正式信号产物写入路径使用的直接 `write_text()`。

读取侧新增稳定读取：

- stat 文件得到 size/mtime。
- 完整读取并严格解析每一行。
- 再次 stat。
- 若前后 stat 不同，重试一次。
- JSON 解析失败不能静默跳过；返回读取错误。
- GUI 可把读取错误转换为 stale/fail-closed，不把部分结果当完整结果。

保留宽松读取函数给历史兼容场景，但 GUI 当前源查询必须使用稳定严格读取。

### 4.8 缓存和版本能力

服务端响应头：

- API：`Cache-Control: no-store, max-age=0`
- `index.html`：`Cache-Control: no-cache`
- JS/CSS：`Cache-Control: no-cache`
- 增加 `X-ThemeFlow-API-Version`

`/api/version` 增加：

```json
{
  "api_version": "2026-07-13",
  "frontend_version": "2026-07-13",
  "capabilities": [
    "signal_query_v1",
    "refresh_revision_v1",
    "panel_stale_status_v1"
  ]
}
```

前端初始化先请求 `/api/version`。缺少必需 capability 时：

- 显示“前后端版本不一致，请重启 GUI”。
- 不启用依赖新接口的筛选操作。
- 不静默回退到旧语义。

## 5. 数据流

```mermaid
sequenceDiagram
    participant U as 用户
    participant F as 前端
    participant D as Dashboard API
    participant O as 其他 API
    participant S as Signals API

    U->>F: 点击刷新
    F->>F: generation += 1
    F->>D: GET /api/dashboard
    D-->>F: expected revisions
    par 并行但暂不提交
        F->>O: radar/review/status/backtest/theme detail
        F->>S: source/priority/page
    end
    O-->>F: payload + revisions
    S-->>F: rows + counts + source revision
    F->>F: 校验 revision 和 generation
    alt 全部一致
        F->>F: 一次性提交 app state
    else 首次不一致
        F->>D: 整轮重试一次
    else 再次不一致
        F->>F: dashboard 提交，不一致面板 stale/fail closed
    end
```

## 6. 错误处理

- 参数错误：400，并在相应筛选区显示错误。
- 文件读取中变化：重试一次；仍变化则返回 409 `source_changed_during_read`。
- 文件解析失败：返回 503 `source_unreadable`，前端保留旧数据并标 stale。
- source revision 不符合 expected revision：返回或前端识别为 409 语义，不提交数据。
- abort 的请求不显示错误 toast。
- 真正失败的请求只显示一次明确错误，避免 debounce 产生 toast 风暴。

## 7. 测试策略

### 后端行为测试

- 80 条信号中后 30 条为 P1，查询 P1 必须返回全部 30 条，证明筛选前不截断。
- 分页返回正确 `total_count/filtered_count/page/page_size`。
- official source revision 等于 dashboard active signal source revision。
- review/status/theme detail 暴露可比较 revision。
- JSONL 在读取中变化时重试；连续变化时失败关闭。
- JSONL 中存在坏行时不得返回部分成功。
- atomic JSONL 写入失败时保留原目标文件。
- API 和静态资源包含要求的缓存头和版本头。

### 前端行为测试

由于当前项目没有前端测试框架，本轮增加 Node 原生测试：

- 把请求 URL、revision 比较、latest-request-wins、quality gate 规范化提取到无 DOM 的 `gui_state.js`。
- Node 测试验证顶部刷新使用当前二波门槛。
- Node 测试验证旧 requestId 响应不能覆盖新响应。
- Node 测试验证 source/priority 改变时 page 重置。
- Node 测试验证 revision 不一致面板被标 stale。
- 静态 app 测试继续检查 DOM 接线，但不再把字符串存在当作核心行为证明。

### 集成验证

- 运行 60 个现有 GUI service 测试。
- 运行新增 Python 测试和 Node 测试。
- 运行 `node --check`。
- 启动本地 GUI，查询实际 2026-07-13 信号文件，验证 P4 总数和分页计数一致。
- 在二波门槛连续变化后点击顶部刷新，确认输入值、结果门槛和表格一致。
- 打开题材详情后刷新，确认详情 revision 更新。

## 8. 文件变更边界

预计修改：

- `themeflow/core/archive.py`：新增原子 JSONL 写入。
- `themeflow/cli.py`：正式信号改用原子 JSONL 写入。
- `themeflow/gui/service.py`：稳定读取、GuiSignalService、revision 元数据、全量计数。
- `themeflow/gui/server.py`：新增 signals API、缓存头、版本 capability。
- `themeflow/gui/static/app.js`：刷新 generation、请求时序、服务端分页筛选、详情刷新、stale 状态。
- `themeflow/gui/static/index.html`：分页、计数、结果门槛和 stale UI。
- `themeflow/gui/static/gui_state.js`：可测试的无 DOM 状态函数。
- `tests/test_gui_service.py`：后端和服务端集成测试。
- `tests/test_core.py`：原子 JSONL 测试。
- `tests/test_gui_state.js`：前端请求/一致性行为测试。
- `README.md`、`docs/development_log.md`：运行语义和验证记录。

不计划重构业务算法模块。

## 9. 验收标准

全部条件同时满足才算完成：

1. 自定义二波门槛后点击顶部刷新，输入框、结果门槛和候选状态一致。
2. 连续快速修改门槛，最终页面只展示最后一次条件对应结果。
3. 当前 204 行信号文件的 total_count 不再显示为 50；P4 筛选可遍历全部匹配结果。
4. 正式信号来源标签显示实际 active intraday/daily source。
5. 题材详情在顶部刷新后重新获取，并显示一致 revision。
6. 一次刷新发现 source revision 不一致时不会混合提交。
7. 文件写入中刷新不会显示部分信号列表。
8. 任何使用 fallback 的面板都有明确 stale 标识。
9. 前后端版本不兼容时页面明确要求重启 GUI。
10. 新增测试、现有 GUI 测试和 JavaScript 语法检查全部通过。
