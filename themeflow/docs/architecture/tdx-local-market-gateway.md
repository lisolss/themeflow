# TDX 本机行情网关未来方案

日期：2026-07-20
状态：未来设计记录，当前不实施。

## 1. 目的

在文件型动态服务器池稳定运行后，如 ThemeFlow 或其他本机系统需要跨任务复用连接、统一限流、缓存和健康管理，可开发独立的本机 TDX 行情网关。当前 ThemeFlow 和 Qeyes 保持独立，不依赖本方案。

## 2. 启动条件

只有满足以下一项或多项时再启动网关开发：

- 短连接握手成为批量行情的主要耗时；
- 多个 ThemeFlow 任务需要高频共享同一批实时行情；
- 公开服务器对同一公网 IP 的连接数或频率限制明显收紧；
- ThemeFlow 与 Qeyes 都明确同意迁移到统一服务；
- 需要统一观测连接、失败、延迟、缓存命中率和节点切换。

在这些条件出现前，文件型活动池更简单、故障隔离更好。

## 3. 设计原则

- 网关只监听本机回环地址，默认不对局域网暴露。
- 调用方通过稳定 API 使用行情，不共享 `TdxHq_API` 对象。
- 每条 TDX Socket 同一时刻只处理一个协议请求。
- 每服务器连接数和全局并发有明确上限。
- 健康探测必须执行真实报价，不能只做 TCP 探测。
- last-good、自动切换和活动池格式尽量复用当前文件型方案。
- 网关故障不能阻止调用方使用独立直连降级。
- ThemeFlow 和 Qeyes 是否接入分别配置，不强制同时迁移。

## 4. 进程模型

```text
Windows Scheduled Task / Service
    -> TDX Market Gateway process
        -> health manager
        -> connection pool
        -> request scheduler
        -> quote cache
        -> local API
```

网关作为单独 Python 包或 ThemeFlow 子命令启动，但运行时目录、日志和端口独立。推荐最终形态为 Windows 服务或“登录/开机启动”的计划任务，而不是由 GUI 生命周期管理。

## 5. 连接池模型

活动池角色：

- 1 个 primary；
- 2 个 hot standby；
- 5 个 reserve。

每个活动服务器初始维持 1 条连接；只有经过压测证明单连接成为瓶颈后，才允许提高到每服务器 2 条。连接对象包含：

```text
server identity
socket/api instance
state: connecting|ready|leased|cooldown|closed
last_success_at
last_failure_at
consecutive_failures
last_latency_ms
lease lock
heartbeat state
```

连接不会跨线程并发调用。请求调度器从空闲连接队列租借，完成后归还；协议错误时关闭并异步补充。

## 6. 健康与重连

- 连接层：Socket 状态、心跳和服务端关闭检测；
- API 层：真实双市场报价验证；
- 数据层：代码完整性、价格有效性和服务时间合理性；
- 连续失败达到阈值后节点进入 cooldown；
- cooldown 到期后只允许一个半开探测请求；
- 恢复成功后逐步回到 reserve，不直接抢占 primary；
- 全量候选扫描仍使用独立短连接，避免污染业务池。

## 7. 请求调度

### 7.1 批量实时报价

调用方提交代码列表后，网关：

1. 规范化和去重代码；
2. 按协议上限分批；
3. 将批次分散到多个 ready 服务器；
4. 汇总返回并保持调用方输入顺序；
5. 对缺失代码在另一服务器做一次补偿查询；
6. 记录每个代码的来源节点和数据时间。

### 7.2 K 线与分笔

历史类请求按服务器和代码分片，使用独立优先级队列，不能长期占用实时行情连接。必要时为历史下载建立单独的小连接池。

### 7.3 公平性

请求包含 `client_id`，例如 `themeflow`、`qeyes`。调度器使用配额或加权轮询，避免单个系统的大批下载阻塞另一个系统的实时查询。

## 8. 本机 API 草案

优先采用 HTTP/JSON 以降低不同项目和 Python 环境之间的耦合：

```text
GET  /health
GET  /v1/servers
POST /v1/quotes
POST /v1/bars
POST /v1/transactions
POST /admin/refresh-servers
```

`POST /v1/quotes` 请求：

```json
{
  "client_id": "themeflow",
  "codes": ["000001", "600519"],
  "timeout_ms": 3000
}
```

响应必须包含：

```text
quotes
requested_count
available_count
server_attempts
source_servers
generated_at
cache_age_ms
partial
```

管理接口只允许本机访问，并使用随机管理 Token 或本机命名管道权限保护。

## 9. 缓存

- 实时报价只做极短 TTL 缓存，交易时段建议 300–1000ms；
- 非交易时段可延长到数秒；
- 相同批次并发请求做 single-flight 合并；
- K 线缓存按代码、周期和结束位置索引；
- 缓存响应明确返回 `cache_age_ms`，调用方可按业务要求拒绝旧数据；
- 不把缓存结果用于健康探测。

## 10. 状态和观测

运行时目录建议：

```text
data/runtime/tdx_gateway/
  server_pool.json
  status.json
  metrics.jsonl
  gateway.lock
  gateway.pid
```

指标至少包括：

- 每节点连接状态和延迟；
- API 请求量、成功率、P50/P95；
- 空行情、协议错误、超时分类；
- 节点切换次数；
- 连接创建/关闭数量；
- 缓存命中率；
- 按 `client_id` 的请求量和失败率；
- 当前排队深度和连接租借时间。

## 11. ThemeFlow 接入

`TdxLive` 后续可新增 provider：

```text
auto|gateway|pytdx
```

`auto` 顺序：

1. 本机网关健康且数据满足新鲜度要求；
2. 文件型动态服务器池直连；
3. 内置服务器列表；
4. 返回明确 unavailable。

这样网关上线、维护或故障时不会阻断现有流程。

## 12. Qeyes 可选接入

Qeyes 当前已有进程内连接池。未来接入必须由 Qeyes 单独实施和验证：

- 第一阶段只让部分实时 quote 走网关；
- 历史下载和特殊接口仍保持原路径；
- 对比一段时间的数据完整性和延迟；
- 确认稳定后再逐步替换；
- 网关不可用时保留 Qeyes 原连接池降级。

网关不能直接导入 Qeyes 代码，也不能写入 Qeyes 配置。

## 13. 安全与资源限制

- 默认绑定 `127.0.0.1`；
- 限制请求体大小和单次代码数量；
- 限制每客户端并发和队列长度；
- 禁止通过 API 传入任意目标 IP，服务器来源由健康管理器控制；
- 日志不记录账户、Token 或完整敏感请求；
- 关闭时停止接收新请求，等待已租借连接归还后再断开；
- 异常退出后由计划任务按退避策略重启。

## 14. 迁移路径

1. 先完成并稳定运行文件型动态服务器池。
2. 抽取服务器探测、状态 schema 和错误分类为可复用模块。
3. 实现只读 `/health` 和 `/v1/servers`。
4. 实现单连接 `/v1/quotes`，ThemeFlow shadow 调用但不消费结果。
5. 对比直连与网关结果、延迟和完整性。
6. 增加多服务器连接租借和批次并发。
7. ThemeFlow `auto` 小流量切换，保留直连 fallback。
8. 评估 Qeyes 是否有必要单独接入。

## 15. 测试要求

- 每连接同一时刻只能被一个请求租借；
- 断线连接不会重新进入空闲队列；
- 节点空行情触发切换；
- 批次聚合保持输入代码顺序；
- 缺失代码在另一节点补偿；
- 相同并发请求 single-flight；
- 客户端配额和公平调度；
- 网关关闭时优雅排空；
- ThemeFlow 在网关不可用时回退直连；
- Qeyes 未启用接入时完全不受影响。

## 16. 当前结论

网关能进一步降低握手成本并统一多系统连接管理，但会增加常驻服务、API、缓存、限流和运维复杂度。当前先实施文件型动态服务器池；只有在短连接性能或多系统重复连接成为明确瓶颈后再开发本方案。
