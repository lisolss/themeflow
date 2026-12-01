# ThemeFlow Cycle V4.2（中军提纯 + 认知缺陷整改）评审（v1）

- **状态**: DRAFT（讨论中）
- **项目**: themeflow
- **议题**: cycle-v42-review
- **版本**: v1
- **前序版本**: 无
- **日期**: 2026-11-28
- **关联代码**: `themeflow/cycle/{purity,positioning,market_structure,f10_gauge,state_v4,evidence,v4_glue,universe,engine}.py`、`configs/{track_purity_anchors,cycle_indicators,cycle_archetypes}.json`
- **关联数据**: `F:\share\trade_data\{market,f10,info}`（只读）；`data/cycle/f10_native_cache_v4.json`（只读复制件用于本次验证，未写回生产）

> 执行人：Claude（只读评审）。本次评审未修改任何生产代码/配置，未在线上 `data/cycle` 跑 `run-daily`。实测在 `C:\share\trade\themeflow\.review_v42\`（评审临时目录，已在本轮结束时删除）中搭建独立项目根，`configs/`、`data/opportunity/{watch_registry.json,playbooks/}`、`data/cycle/{zygc_cache.json,csi_cons/,supplement_bars/,hf/}` 从生产只读复制（不含任何修改），`data/cycle/f10_native_cache_v4.json` 直接复制生产当天已生成的缓存（内容由只读 F10 源文件生成，复制本身不构成改动）；`market_root`/`info_root`/`f10_root` 均指向 `F:\share\trade_data\*`（只读访问，未写入）。

---

## 0. 三条结论（先给结论，依据见下文）

### 结论一：V4.2 不能直接冻结为 13 周前瞻版本，需先修 3 项，另有 2 项建议延后

| 项 | 问题 | 性质 | 处理意见 |
|---|---|---|---|
| **① 必须先修** | `params_hash` 只覆盖 E1 参数 + 4 个状态常量 + hf 配置，**不含** `position_gate`/`certainty_overheat`/`v3_overheat`/`f10_endorsement` 里硬编码的全部新阈值，也不含 `track_purity_anchors.json`、`cycle_archetypes.json` 的内容哈希 | 不是未来函数，是"冻结"机制的漏洞：13 周内任何人改这些阈值或配置，`params_hash` 不变，前瞻结果会被静默污染 | 必须修：把指纹改为同时覆盖这些文件/常量的内容哈希（方案见 §3.1） |
| **② 必须先修** | `STATE_SCHEMA` 仍是 `"cycle_track_states_v4p1"`，未随 V4.2 升级；11-27 21:31 那次真实运行能从 2025-01-01 整段重放（`seeded_history:true`，99 个评估日），说明重放不是靠 schema 版本号触发的（机制不明，复核见 §2.6），**偶然性太大** | 明显误伤风险：下一次任何原因导致 `track_states.json` 被判定"需要重播"，都会悄悄把 V4.1 之前的状态历史抹掉，且事后无法从 schema 标签分辨"这是 V4.2 规则产出的状态"还是"遗留状态" | 必须修：升级 `STATE_SCHEMA` 为 `cycle_track_states_v4p2`，并在本次评审通过后做**一次**有意识的 `--reseed`（而不是依赖意外触发） |
| **③ 必须先修** | 11-27 21:31 的那次重放，触发原因是 `scripts/scheduler_common.ps1` 缺函数导致当天两次计划任务崩溃（0x1），随后一个"补数脚本"意外带起了 `run-daily`，且该脚本本身的科创板日线同步 361 个**全部失败**（`xt.yangzhu.vip` 的 SSL 报错，与 V4.2 逻辑无关）。也就是说冻结版的首份快照，是在计划任务链路本身故障、且补数失败的情况下产生的 | 不是 V4.2 代码缺陷，但**直接影响"冻结版本是否可信"** | 必须先修计划任务链路（`scheduler_common.ps1` 缺函数问题），确认连续两天正常跑通后，再重新产生一份"干净"的冻结快照，不要用 11-27 21:31 这份带病快照作为 13 周起点 |
| 建议延后 | `position_gate` 引入 5 年相对位置后，周期型行业绝对价格上限从 50% 放宽到 78%，成长型从 65% 放宽到 82%；今天的 110 个赛道里实测有 3 个（医药商业、化纤、农药化肥）在绝对位置 55%~73% 的情况下，仅因相对位置不贵而满足门槛，其中"医药商业"已经在今天的"景气延续"榜上 | 方向性政策取舍，不是 bug；但偏离"周期行业必须从真正低位抄底"的原始设计意图，需要观察而非立即改 | 建议延后：先按 V4.2 跑，13 周内重点盯"相对位置通过但绝对位置高"的新进入案例，若误伤明显再收紧 |
| 建议延后 | "公募机构持仓筹码"（`positioning.py`）目前只是展示字段，**没有接入** `position_gate`/`certainty_overheat`/`step_track` 任何判断逻辑，与交接文档"新增筹码维度"的描述容易让人误以为已经在用 | 文档与实现不一致，非功能缺陷 | 建议延后：先在交接文档里把"仅展示，未参与判断"写清楚，不急于接入决策 |

### 结论二：13 周前瞻从哪一周起算

**不把 2026-W48（11-27 21:31 那份带病快照）计入 13 周**。理由：①上面结论一③；②该快照用的是 99 周全历史重放，而不是"从这周开始冻结往前走"的自然起点，`entry_date`/`weeks_in_stage` 全部被这次重放重写，与"从这周起 13 周不回看"的前瞻定义冲突。

建议：完成结论一的 3 项必须修复后，**在确认连续 2 个交易日计划任务正常运行**（即不再有 0x1 崩溃或补数脚本误触发）的那个周五，产生新的 `2026-W<N>.json` 作为第 1 周，13 周评估日期从那天起算 + 13 周。如果本周（11-27 所在周）之外的下一个周五（12-04）能够正常跑通，就用 2026-W49 作为起点；连续失败则顺延。

### 结论三：如果要改代码，方案列在第 3 节，等你确认后再动

本次评审**未修改任何生产文件**。第 3 节给出结论一 3 项的具体改法草案，需要你确认后才会动手实施。

---

## 1. PIT 复核（A 项）——结论：未发现明显未来函数

| 检查点 | 代码位置 | 结论 |
|---|---|---|
| F10 `bvps` 回填的可用日期 | `f10_gauge.py::_parse_quarter_folder`（balance.csv 回填分支）与 `_norm_ann_date` | `bvps` 与 `rev/np/gm` 等字段共用同一条 `avail`（经 D9 "最晚不超过法定截止日+30天"保护），没有单独开后门让 `bvps` 提前可见 |
| `market_structure.py` 构造 `pb_mat` | `compute_all` 里 `bisect.bisect_left(dates, av_d)` 定位起点，`e_t` 取下一条记录的生效起点或 `T` | 严格区间 `[s_t, e_t)`，`s_t` 由 `avail_date` 决定，不含未来；`raw_px_ff`（未复权 VWAP/收盘前向填充 ≤10 日）用于分子，与分母 PIT 对齐 |
| `positioning.py` 披露窗边界 | `quarter_available_date`：Q1→04-25、Q2→07-25、Q3→10-25、Q4→次年01-25 | 与中国证监会季报/定期报告披露时限一致（上市满15个交易日等惯例口径），`evaluate_track` 过滤 `available_date<=as_of_date` 严格 PIT |
| `engine.py` 历史重放 / `run_backtest_pit` 中 `member_codes_by_t`/`leader_codes_by_t` | `engine.py:396-398`（历史预热循环）、`459-462`（当日评估）、`1055-1057`（`run_backtest_pit`） | 三处均按 `t_idx` 取当日成分/龙头，**不是**只用最新一天成分套用到历史——这是本次确认通过的关键项，之前 V3 回测被 Gemini 和此前 Claude 复核指出过的"未来成分股"问题，在 V4.1/V4.2 里已经修复且保持 |
| `purity.py::resolve_track` 的 `is_backtest` 开关 | `is_backtest=True` 时跳过 `get_csi_weights`（不注入 2026 年中证指数权重），只用 PIT ZYGC + Layer 2 滞后相关性 | 多年历史回测不会被"今天的指数成分"污染 |
| `purity.py::get_zygc_purity_pit` | `avail` 取 `rep.get("available_date") <= as_of_date` 的最后一条 | PIT 正确 |

**已知局限（非本次新增，不建议现在处理）**：`universe.py` 的行业/概念静态分类（`big_table.csv`）、白名单/黑名单（`track_purity_anchors.json`）本身都是"今天"的快照，多年历史回测里相当于"用今天认定的行业归属套用到历史各年"。这是 V3 时代就存在的已知限制，V4.1/V4.2 没有解决也没有加重，建议记录为已知限制，不纳入本次必须修复范围。

---

## 2. 门槛审查（B 项）——逐项结论

> 以下判断只看规则是否讲得通、会不会误伤，不按历史收益调参（遵照任务要求）。

### 2.1 `position_gate`：5 年相对位置 + PB（§结论一已列为"建议延后"观察项）

代码（`state_v4.py`）：
```python
eff_crowd = min(crowd, 0.50) if (rel_turnover is not None and rel_turnover < 0.80) else crowd
val_bonus = 0.05 if (pb_pct is not None and pb_pct <= 0.25) else 0.0
# CYCLICAL: rel_px<=0.55+bonus and px<=0.78 and eff_crowd<=0.65（无 rel_px 时退回 px<=0.50, crowd<=0.60）
# SECULAR : rel_px<=0.68+bonus and px<=0.82 and eff_crowd<=0.78（无 rel_px 时退回 px<=0.65, crowd<=0.78）
```
**实测**（2026-11-27，110 个标准行业+自选赛道的真实快照）：3 个赛道在绝对价格 3 年分位 55%~73% 的情况下，仅凭相对位置不贵就通过了门槛，其中"医药商业"已经处于今天的"景气延续"：

| 赛道 | 类型 | 绝对3年位置 | 相对5年位置 | 3年拥挤度 | PB 5年分位 |
|---|---|---|---|---|---|
| 医药商业 | cyclical | 73.4% | 39.6% | 32.9% | 7.0% |
| 化纤 | cyclical | 70.7% | 57.8% | 0.1% | 12.2% |
| 农药化肥 | cyclical | 58.7% | 60.0% | 12.1% | 11.6% |

这三个案例的 PB 分位都很低（7%~12%），说明"相对不贵"确实对应着账面估值便宜，设计逻辑能自洽（可能是从更深的坑里刚反弹，账面便宜但价格已离最低点较远）。但这确实改变了"周期行业必须是真正的绝对低位"这条原方案（r3 4.2）写定的硬约束，建议作为前瞻期的观察重点，而不是立即收紧或放行。

### 2.2 `rel_turnover<0.80` 拥挤封顶——结论：讲得通，未发现误伤

`eff_crowd = min(crowd, 0.50)` 只在换手强度明显低于全市场均值（<0.80倍）时生效，封顶值 0.50 仍属于"中等"而非"强制判定为低拥挤"，没有看到会把真正拥挤的行业错误放行的路径（拥挤度的另一个输入轴——绝对价格位置——不受这条规则影响）。

### 2.3 `certainty_overheat` 的非底部护栏——结论：讲得通

`not_at_bottom = pxv>=0.40 or rel_px>=0.45`，`gate = not_at_bottom and (pxv>=0.65 or cv>=0.75)`。即在真正的底部（绝对和相对位置都很低）即使换手量很大也不会被误判为"过热"，这是对 V4.1 报告里提到的"塑料、专用机械在 0%~9% 位置被误报过热"问题的直接修复，逻辑自洽。

### 2.4 E1 的 `min_industry_events=2` 与噪声过滤——结论：讲得通，实测影响有限

- **噪声过滤**：`_UNIVERSAL_PR_NOISE_RE`（摘帽、回购、股权激励等公司治理模板新闻）+ `_COMPANY_NOISE_RE`（仅当类别为"公司"时，股东增减持/质押/互动易问答等噤声）+ `_TAPE_RECAP_RE`（纯盘面复盘，如"涨停潮""龙虎榜"，除非同时含真实催化词才保留）。实测 2026-11-27 当天过滤 `company_noise=1244`、`tape_recap=328` 条，量级与交接文档的 1,576 条一致。
- **`min_industry_events=2` 行业事实底线**：要求至少 2 条"非纯公司事件"（景气/政策/业绩类）独立事件，防止纯公司层面传闻堆出"行业互证"。实测：在 2026-11-27 这一天的 110 个赛道上，**加不加这条底线，判定结果完全一样**（82 个赛道满足 `abs_ok` 的绝对条件，有无底线都是 82，0 个赛道因此改变判定）。说明这条规则目前是"沉默底线"，没有实际咬人，也没有看到会误伤的路径——留着无害，起作用时才会体现。

### 2.5 统一预期阶梯（`derive_unified_rung`）——结论：讲得通

用去重后的干净 E1 事件计数替代旧 `leading_info.py` 对 `relevance>=1` 未去重信号的独立正则扫描，L4/L3/L2/L1 四级判定全部基于传入的 PIT 数据（`e1`/`f10`），未发现引入未来函数或循环依赖。

### 2.6 `spread` 晋级放宽——结论：讲得通，但有一处行为需要澄清

`cur_fams>=3 and cur_cats>=3` 这条"已达饱和广度"分支，确实解决了"最强反转信号反而卡死在反转预期、永远升不到反转确认"的问题（因为后续来源家族/类型数不再增长，不代表扩散变慢，可能是因为一开始已经很广）。逻辑自洽，无异议。

### 2.7 `CHAIN_SPECIFIC_ALIASES`——结论：覆盖完整，无遗漏

`CORE_HIGH_PURITY_CHAINS`（20 个细分链）与 `CHAIN_SPECIFIC_ALIASES` 的键完全对应（逐一核对无遗漏），且 `_aliases_for` 对所有 `source_kind=="chain"` 的赛道一律跳过 `sector_clusters.json` 的宽泛父行业标签继承，不存在"只隔离了列在字典里的几个、漏了其余链"的风险。

### 2.8 CapEx 方向按行业类型分治（成长/周期）——结论：讲得通

`f10_endorsement` 与 `v3_overheat` 都已按 `archetype` 分支：成长型 CapEx 扩张记为利好、收缩记为警示；周期型反过来；且 `v3_overheat` 的 `supply_top`（产能顶过热）现在**只对周期型**生效（`is_cyclical_capex` 判定），不会再把光通信这类成长行业的扩产误判为"产能过热"——与交接文档描述一致。

---

## 3. 技术方案（结论一 3 项的改法草案，仅为方案，未实施）

### 3.1 指纹覆盖范围扩大

把 `engine.py` 里的 `frozen` 字典扩展为：
```python
frozen = {
    "e1": dict(evidence.p),
    "state": {...},                      # 现有 4 个常量
    "hf": {...},                          # 现有
    "gate_consts": {                      # 新增：把 state_v4.py 硬编码的数值字面量搬成命名常量后在此列出
        "cyclical_px": 0.50, "cyclical_crowd": 0.60, "cyclical_rel_px": 0.55, "cyclical_abs_px_cap": 0.78,
        "secular_px": 0.65, "secular_crowd": 0.78, "secular_rel_px": 0.68, "secular_abs_px_cap": 0.82,
        "defensive_px": 0.40, "defensive_crowd": 0.60, "defensive_rel_px": 0.55,
        "pb_block": 0.85, "pb_bonus_thr": 0.25, "pb_bonus": 0.05,
        "rel_turn_floor": 0.80, "rel_turn_cap": 0.50,
        "overheat_not_bottom_px": 0.40, "overheat_not_bottom_relpx": 0.45,
        "overheat_gate_px": 0.65, "overheat_gate_crowd": 0.75,
    },
    "config_files_sha256": {             # 新增：内容哈希，任何改动都会变
        "track_purity_anchors.json": "<sha256>",
        "cycle_archetypes.json": "<sha256>",
        "cycle_indicators.json": "<sha256>",
        "mcap_scale_overrides.json": "<sha256>",
    },
}
```
`gate_consts` 需要先把 `state_v4.py` 里硬编码的数字字面量提成模块级命名常量（现状是直接写在 if 表达式里），这是本项改动里唯一动代码逻辑之外的地方（只是把字面量提出来命名，不改变数值和判断逻辑）。

### 3.2 `STATE_SCHEMA` 升级

`v4_glue.py::STATE_SCHEMA` 从 `"cycle_track_states_v4p1"` 改为 `"cycle_track_states_v4p2"`。改完后第一次 `run-daily` 会自动触发一次性重放（`_load_states` 的 schema 比对会不匹配），这正是本项希望的"有意识的一次重放"，不需要额外传 `--reseed`。

### 3.3 查清 11-27 21:31 意外重放的触发原因

需要先读 `scripts/scheduler_common.ps1` 当前内容、对比 `backups/20261127_pre_scheduler_fix/scripts/` 里的旧版本，以及触发 `run-daily` 的那个"补数脚本"的实际调用参数，确认它是否传了 `--reseed`，或者 `_load_states()` 为什么会判定现有 `track_states.json` 不可用。这一步只是诊断，不改代码；诊断结果会决定 3.2 的升级是否需要额外防呆（例如让 `run-daily` 在非计划内调用时默认不重放）。

---

## 4. 实测核验依据（供复核，均可按本节方法复现）

- **环境**：本机 `.venv-runtime` 之外的云端沙箱直连 `C:\share\trade\themeflow`（文件读取）与设备端只读/可写 Python 执行（`run_python_on_device[_with_write]`），未使用网络同步（`sync_hf=False`，无 akshare 网络调用）。
- **临时项目根**：`C:\share\trade\themeflow\.review_v42\`（评审结束已删除），内含从生产只读复制的 `configs/{track_purity_anchors,cycle_archetypes,cycle_indicators,mcap_scale_overrides}.json`、`data/opportunity/{watch_registry.json,playbooks/}`、`data/cycle/{zygc_cache.json,csi_cons/,supplement_bars/,hf/,f10_native_cache_v4.json}`；`market_root/info_root/f10_root` 均为默认值指向 `F:\share\trade_data\*`（只读）。
- **拼接方式**：把 `themeflow/cycle/{models,purity,universe,market_structure,f10_gauge,leading_info,state_machine,hf_indicators,positioning,evidence,state_v4,weekly_delta,maintenance,v4_glue,engine}.py` 原样拼接为单文件（仅删包内 `from themeflow.` import 行），在设备端 `exec`，不依赖 `.venv-runtime` 启动。
- **运行记录**：
  - `build_universe(as_of_date="2026-11-27")`：0.4s，110 个赛道，7 个自选全部激活 V4.1 纯度模型（`has_purity_model=True`），商业航天概念池 535→50（与交接文档一致）。
  - `F10Gauge._ensure_loaded()` 用生产当天缓存：1.2s 加载 5,588 只股票三表，`data_source=native_f10_3stmt`，0 错误。
  - `run_daily(as_of_date="2026-11-27", seed_from_date="2026-07-03", force_reseed=True, use_llm=False, sync_hf=False)`：148.8s，22 个评估周，**`params_hash=bc52c3280fc09481`，与生产 11-27 21:31 实际写入的 `data/cycle/l1_radar_latest.json`/`forward_log/2026-W48.json` 完全一致**——证明本次临时环境与生产用的是同一套 V4.2 代码+配置，复现有效。
  - `e1_filtered_noise={'company_noise': 1244, 'tape_recap': 328}`，`benchmark_mode=standard_industries_only`（84 个互斥标准行业），`purity_version=v4.1-purity-2026-11-27`。
  - 阶段分布（22 周历史重放后的 2026-11-27 快照）：观察池94 / 反转预期4 / 反转确认3 / 景气延续5 / 休整2 / 过热预警1 / 已剔除1。
  - 反转榜（14个，含反转预期/确认/延续/休整四类）与强势榜（1个）、过热榜（19个）**两两无交集**，三榜互斥检查通过。
  - `min_industry_events` 开关对照：82/82（有无该底线判定结果一致，见 §2.4）。
  - `position_gate` 相对位置放宽实测影响：3 个赛道（见 §2.1 表格）。

### 未完成的验证（受限于单次工具调用 275 秒上限，建议后续补做）

- 未做完整 2018-2026（约 430 周）历史结构检查（反转榜周中位数全周期分布、10 个已知案例命中率、白酒等反例在榜周数）。本次只验证了 2026-07-03~11-27（22 周）区间，当周（11-27）反转榜 14 个，在目标 8~25 区间内，但样本太小不足以下全局结论。
- 未验证新增的"公募机构持仓"维度（`positioning.py`）的实际数据质量（本次临时环境未复制 `fund_holdings_cache.json`），但已从代码确认该维度目前不参与任何判断（§结论一表格最后一项）。

---

## 5. 待确认 / 遗留问题

1. 结论一的 3 项修复方案（§3）是否按此思路实施？是否需要调整 `gate_consts` 的具体取值清单？
2. `STATE_SCHEMA` 升级后，是否需要同时清理 `data/cycle/track_cards/` 下的旧卡片（避免新旧阶段标签混杂）？
3. 是否需要我继续补做 2018-2026 全周期结构检查（预计需要多次设备端调用，每次 ≤275 秒，共约 15-20 次调用）？
4. `scripts/scheduler_common.ps1` 的函数缺失问题，是否已经另行修复（本次评审未检查该文件当前内容，只读到了巡检报告的结论）？
