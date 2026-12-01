# Windows Scheduler Status Repair Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让 GUI 准确识别由正确 Windows 账户安装的四个 ThemeFlow 计划任务，并防止安装、状态、卸载脚本再次发生任务清单漂移。

**Architecture:** PowerShell 侧新增公共任务规格脚本，三个生命周期脚本统一消费同一份规格；Python GUI 保留现有 subprocess 边界，只扩展查询账户元数据并让健康判断忽略禁用任务。系统任务在代码测试通过后由 `lisol` 原位重建，现有行为通过导出 XML 和触发器对比保护。

**Tech Stack:** Python 3.11、unittest、Windows PowerShell 5.1、ScheduledTasks module、原生 JavaScript GUI。

---

### Task 1: 备份现有任务并添加失败测试

**Files:**
- Modify: `C:\share\trade\themeflow\tests\test_scheduler.py`
- Modify: `C:\share\trade\themeflow\tests\test_gui_service.py`
- Create: `C:\share\trade\themeflow\reports\gui\scheduler_backup\2026-07-13\*.xml`

- [ ] 导出 PreMarket、Intraday、PostMarket XML 和归一化摘要。
- [ ] 添加测试：状态脚本模拟所有任务存在时必须返回四个名称。
- [ ] 添加测试：卸载公共任务集合必须包含 LLMPreReview。
- [ ] 添加测试：scheduler payload 暴露 queried_by。
- [ ] 添加测试：disabled 任务未安装不影响健康状态。
- [ ] 运行目标测试，确认因缺少公共规格、身份元数据和 enabled-aware 逻辑而失败。

### Task 2: 统一 PowerShell 任务规格

**Files:**
- Create: `C:\share\trade\themeflow\scripts\scheduler_common.ps1`
- Modify: `C:\share\trade\themeflow\scripts\install_scheduler.ps1`
- Modify: `C:\share\trade\themeflow\scripts\scheduler_status.ps1`
- Modify: `C:\share\trade\themeflow\scripts\uninstall_scheduler.ps1`

- [ ] 实现 `Read-ThemeFlowSchedulerConfig`。
- [ ] 实现 `Convert-ThemeFlowDaysOfWeek`。
- [ ] 实现 `Get-ThemeFlowTaskSpecs`，返回四个任务的 Key、Name、Task、DefaultScript、DefaultTimes、Days。
- [ ] 安装脚本使用公共规格，保持现有 Register-ScheduledTask 参数不变。
- [ ] 状态脚本使用公共规格，输出四个任务及 `queried_by`，捕获逐任务错误。
- [ ] 卸载脚本使用公共规格，确保禁用或已删除配置项仍能由默认规格清理。
- [ ] 运行 PowerShell 契约测试并确认通过。

### Task 3: 修复 GUI 状态语义

**Files:**
- Modify: `C:\share\trade\themeflow\themeflow\gui\service.py`
- Modify: `C:\share\trade\themeflow\themeflow\gui\static\app.js`
- Modify: `C:\share\trade\themeflow\tests\test_gui_service.py`

- [ ] `_scheduler_installation_status` 解析 rows 与 `queried_by` 元数据。
- [ ] `_scheduler_status` 返回 queried_by，并保持现有 tasks/install scripts 字段兼容。
- [ ] installation_summary 与 `_scheduler_health` 只统计 enabled 任务。
- [ ] 前端自动计划区展示查询账户和 status_error。
- [ ] 运行 GUI 目标测试，确认四任务全装为 ok、禁用任务缺失仍为 ok。

### Task 4: 回归验证

**Files:**
- Test: `C:\share\trade\themeflow\tests\test_scheduler.py`
- Test: `C:\share\trade\themeflow\tests\test_gui_service.py`

- [ ] 运行 scheduler 与 GUI 目标测试。
- [ ] 运行完整 unittest discovery。
- [ ] 执行 `scheduler_status.ps1`，确认当前 lisol 视角为 3 installed + 1 missing，且 queried_by 正确。

### Task 5: 原位重建 Windows 任务并验收

**Files:**
- Use: `C:\share\trade\themeflow\scripts\install_scheduler.ps1`
- Verify: `C:\share\trade\themeflow\reports\gui\scheduler_backup\2026-07-13\`

- [ ] 以 lisol 执行安装脚本。
- [ ] 确认四个任务存在且 Ready。
- [ ] 对比三个旧任务的 Action、WorkingDirectory、Triggers、MultipleInstances、ExecutionTimeLimit。
- [ ] 手动运行 LLMPreReview 并确认输出及 LastTaskResult=0；若外部 LLM 未配置，允许业务结果为跳过，但任务进程必须成功完成。
- [ ] 停止 CodexSandboxOffline GUI，并由 lisol 启动 `Start-ThemeFlow.ps1`。
- [ ] 请求 `/api/system-status`，确认 Windows 计划任务为 4/4、ok。

### Task 6: 最终审查

- [ ] 检查没有更改盘前、盘中、盘后业务脚本。
- [ ] 检查没有扩大计划任务 ACL 或赋权给沙箱账户。
- [ ] 检查测试输出无失败。
- [ ] 汇总备份路径、变更文件、系统任务状态和任何剩余限制。
