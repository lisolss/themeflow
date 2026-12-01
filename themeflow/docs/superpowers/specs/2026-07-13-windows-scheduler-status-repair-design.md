# Windows 计划任务状态修复设计

**日期：** 2026-07-13

## 目标

修复 GUI 将 Windows 计划任务显示为异常的问题，同时保持现有盘前、盘中、盘后任务的脚本、触发时间和运行行为不变，并补齐 LLM 预复核任务。

## 已确认根因

1. 当前 GUI 由 `DESKTOP-LLJ6JNH\CodexSandboxOffline` 运行，无法读取由 `DESKTOP-LLJ6JNH\lisol` 注册的任务，API 因而误报 0/4。
2. Windows 实际只有 PreMarket、Intraday、PostMarket 三个任务，配置要求的 LLMPreReview 尚未注册。
3. `scheduler_status.ps1` 和 `uninstall_scheduler.ps1` 仍硬编码旧的三个任务；安装、查询、卸载定义发生漂移。
4. GUI 健康计算把所有配置任务计入总数，禁用任务也可能造成错误告警；状态结果未暴露查询账户。

## 设计

- 新增 `scripts/scheduler_common.ps1`，统一 PowerShell 侧配置加载、任务名称、脚本、默认时间和工作日转换。
- 安装、状态、卸载脚本全部调用公共任务定义，不再维护独立任务列表。
- 状态脚本输出 `queried_by`，每个任务保留 installed/state/last/next/result 字段；查询异常返回 error，而不是静默吞掉。
- Python GUI 将查询元数据合并到 scheduler payload；健康判断只计算 `enabled=true` 的任务。
- 前端自动计划区展示查询账户和查询错误，现有任务卡片字段保持不变。
- 通过 Python 单元测试执行 PowerShell 状态脚本的模拟查询，验证四个任务均被覆盖；验证禁用任务不影响健康状态。

## 运维修复

- 修改前导出三个已有任务 XML。
- 代码测试通过后，以 `lisol` 执行安装脚本，使用 `-Force` 原位更新三个任务并新增 LLMPreReview。
- 对比更新前后的三个已有任务：Action、WorkingDirectory、Triggers、MultipleInstances、ExecutionTimeLimit 必须保持一致。
- 停止沙箱账户 GUI，由 `lisol` 从 `Start-ThemeFlow.ps1` 重新启动。

## 验收

- 四个任务均已安装且 Ready。
- 三个已有任务上次成功结果和触发时间不被破坏。
- LLMPreReview 触发时间为工作日 09:05、15:55。
- GUI API 返回 scheduler installed=4, missing=0, unknown=0，健康状态 ok。
- 目标测试与完整测试通过。
