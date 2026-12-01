# 舰船智能防御体系四大产品交付 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 从四份输入材料生成一份保留原行业论证内容并完成四大标准产品落位的 DOCX，以及一份突出软硬结合和批量装备路线的 PPTX。

**Architecture:** 以原始行业报告 DOCX 为文档基底，保留其正文、表格和原有章节，在末尾增加产品化增强篇、部署架构、批量装备规划和映射附录；PPT 使用 python-pptx 重新编排，以统一深海蓝/军工青视觉和原生形状绘制架构图、流程图、产品矩阵与实施路线。标准产品 PPT 与船舶参考 DOCX/PPT 用于术语、能力边界、产品视觉和行业叙事校准。

**Tech Stack:** Python 3.13, python-docx, python-pptx, lxml, Pillow；PowerShell/Office COM（若本机安装 Office）用于打开性和分页/渲染检查；ZIP/XML 检查 DOCX/PPTX 内部结构。

---

## 文件结构

- Create: `C:\share\trade\themeflow\scripts\build_ship_defense_deliverables.py` — 读取输入材料、生成最终 DOCX/PPTX。
- Create: `C:\share\trade\themeflow\scripts\validate_ship_defense_deliverables.py` — 验证输出存在、关键产品和行业内容完整、DOCX/PPTX ZIP/XML 可读取。
- Create: `C:\share\trade\themeflow\docs\superpowers\specs\2026-07-27-jianchuan-intelligent-defense-integrated-solution-design.md` — 已批准的设计说明。
- Create: `C:\share\trade\themeflow\docs\superpowers\plans\2026-07-27-jianchuan-intelligent-defense-deliverables.md` — 本实施计划。
- Create: `F:\data\舰船智能防御体系四大产品一体化交付\舰船智能防御体系研制-精灵云四大标准产品一体化行业解决方案.docx` — 最终行业解决方案文档。
- Create: `F:\data\舰船智能防御体系四大产品一体化交付\舰船智能防御体系研制-精灵云四大标准产品一体化解决方案汇报.pptx` — 最终汇报 PPT。
- Read-only: `F:\data\舰船智能防御体系研制立项综合论证报告-v1.5(1).docx`。
- Read-only: `F:\data\【方案】精灵云军事智能化解决方案-V16-简.pptx`。
- Read-only: `F:\data\吴信阳---面向船舶领域的协同火力防护和打击场景智能化解决方案技术建议书V2.0-0526.docx`。
- Read-only: `F:\data\吴信阳---面向船舶领域协同火力防护和打击场景智能化解决方案V1-0526pptx.pptx`。

### Task 1: Establish content map and validation contract

**Files:**
- Create: `C:\share\trade\themeflow\scripts\validate_ship_defense_deliverables.py`
- Read: four input files listed above

- [ ] **Step 1: Encode the validation contract before generation**

The validation script must assert:

```python
EXPECTED_PRODUCTS = [
    "Terra 软件工厂",
    "Venus 智能云底座",
    "Jupiter 数据智能平台",
    "Vega 智能无人系统",
]
EXPECTED_INDUSTRY_TERMS = [
    "威胁识别", "防御交战决策", "数字孪生仿真", "训推运维",
    "人在环", "离线再训练", "出海断网", "三段式威胁判定",
]
EXPECTED_BATCH_TERMS = [
    "标准能力包", "行业适配包", "型号部署包", "批量列装", "持续升级",
]
```

The script must read DOCX paragraphs/tables with `python-docx`, read PPTX shape text with `python-pptx`, and fail with a non-zero exit code if any expected term is absent.

- [ ] **Step 2: Add ZIP/XML integrity checks**

Use `zipfile.ZipFile.testzip()` for both output files and confirm these parts exist:

```python
required_docx_parts = {"[Content_Types].xml", "word/document.xml"}
required_pptx_parts = {"[Content_Types].xml", "ppt/presentation.xml", "ppt/slides/slide1.xml"}
```

- [ ] **Step 3: Run the validator before generation**

Run:

```powershell
python C:\share\trade\themeflow\scripts\validate_ship_defense_deliverables.py
```

Expected: FAIL because the two deliverables do not exist yet. This establishes the pre-generation failure state.

### Task 2: Generate the integrated DOCX

**Files:**
- Create: `C:\share\trade\themeflow\scripts\build_ship_defense_deliverables.py`
- Create: `F:\data\舰船智能防御体系四大产品一体化交付\舰船智能防御体系研制-精灵云四大标准产品一体化行业解决方案.docx`

- [ ] **Step 1: Open the original report without modifying it**

Use:

```python
source_doc = Document(r"F:\data\舰船智能防御体系研制立项综合论证报告-v1.5(1).docx")
```

The generator must write to a new output directory and never save over any source file.

- [ ] **Step 2: Add a productization cover note and a page break**

Add a styled note explaining that the original industry demonstration/argumentation body is retained and the following chapters are the “精灵云产品化增强篇”. Do not delete or rewrite the original paragraphs.

- [ ] **Step 3: Append the four-product integrated solution chapter**

Add the following ordered sections and concrete content:

1. `精灵云四大标准产品一体化落地方案`
2. `Terra 软件工厂：装备软件持续研制与快速演进`
3. `Venus 智能云底座：中心云—边缘云—端云协同运行`
4. `Jupiter 数据智能平台：数据治理—模型训推—应用开发闭环`
5. `Vega 智能无人系统：异构无人装备接入与有人/无人协同`
6. `软硬结合的舰船部署架构`
7. `典型作战闭环与产品协同关系`
8. `标准化产品包与型号适配方案`
9. `批量装备实施规划与持续保障`
10. `产品能力—行业需求—指标对应关系附录`

Each product section must include: positioning, capabilities, industry-report requirement mapping, deployment form, interfaces/dependencies, delivery artifacts, and measurable or source-derived targets.

- [ ] **Step 4: Add tables and diagrams in native DOCX objects**

Create tables for product mapping, deployment matrix, product packages, phased rollout, and acceptance indicators. Add a native-shape-style text diagram using monospace text if drawing shapes is impractical; at minimum include the complete three-level deployment block:

```text
岸基中心云：Venus 中心云 + Jupiter + Terra + 数字孪生
编队边缘云：Venus Edge/Newben + 局部数据智能 + 任务应用
舰载/无人端：Ceres 端云 + 传感器/控制器 + Vega 无人装备
```

- [ ] **Step 5: Apply readable document formatting**

Use Microsoft YaHei for new body text, dark blue chapter headings, blue-gray table headers, light-blue callout cells, 1.15 line spacing, consistent spacing before/after headings, and page numbering in the footer. Keep the original report’s body content intact even if its native style differs.

- [ ] **Step 6: Save the DOCX and run a text-count sanity check**

After saving, reopen with `python-docx` and assert that the output paragraph count is greater than the source count and all four product names plus five batch terms exist.

### Task 3: Generate the integrated PPTX

**Files:**
- Modify: `C:\share\trade\themeflow\scripts\build_ship_defense_deliverables.py`
- Create: `F:\data\舰船智能防御体系四大产品一体化交付\舰船智能防御体系研制-精灵云四大标准产品一体化解决方案汇报.pptx`

- [ ] **Step 1: Create a 16:9 presentation theme**

Set slide size to 13.333 × 7.5 inches. Define:

```python
COLORS = {
    "navy": "071B33",
    "blue": "0B4F78",
    "cyan": "2AA7C9",
    "teal": "1B7F8C",
    "orange": "F28C28",
    "light": "EAF3F7",
    "muted": "9FB5C2",
    "white": "FFFFFF",
}
```

Use `Microsoft YaHei` or `Aptos` for text, with 16:9 widescreen layouts and a consistent footer containing “精灵云 inside | 舰船智能防御体系研制”.

- [ ] **Step 2: Add the 28–32 slide storyline**

Include the following slide titles in order:

1. 封面
2. 建设背景与海上作战变局
3. 舰船智能防御面临的核心问题
4. 项目建设目标
5. 体系总体定位
6. 总体架构总览
7. 四大标准产品与体系能力映射
8. 作战业务闭环
9. Terra 软件工厂
10. Venus 智能云底座
11. Jupiter 数据智能平台
12. Vega 智能无人系统
13. 中心云—边缘云—端侧部署
14. 软硬件一体化装备形态
15. 威胁感知与识别闭环
16. 防御交战决策闭环
17. 数字孪生与人在环仿真
18. 无人装备集群协同
19. 断网抗毁与边缘自治
20. 数据—模型—应用演进闭环
21. 国产化和安全体系
22. 标准化产品包与型号适配
23. 批量装备路线
24. 分阶段建设任务
25. 预期效能指标
26. 交付内容和服务边界
27. 合作模式
28. 方案总结

- [ ] **Step 3: Draw the core diagrams with native PowerPoint shapes**

At minimum, draw:

- center cloud → edge cloud → ship/无人端 three-tier deployment;
- four-product matrix mapped to threat sensing, decision, simulation, evolution and equipment;
- threat recognition → grading → engagement recommendation → human confirmation/pre-authorization → execution → replay/evolution flow;
- standard capability pack → industry adaptation pack → model deployment pack → batch rollout → continuous upgrade roadmap.

- [ ] **Step 4: Add source-grounded metrics and product copy**

Use the industry report’s source-grounded metrics and the standard product deck’s named capabilities. Do not invent company qualifications, customer counts, or military results. When a value is a planning target rather than a source fact, label it as “规划目标/建议值”.

- [ ] **Step 5: Save PPTX and reopen it**

Use `Presentation(output_path)` to confirm all slides load, then assert the 28 slide titles and four product names are present.

### Task 4: Validate, render, and package

**Files:**
- Modify: `C:\share\trade\themeflow\scripts\validate_ship_defense_deliverables.py`
- Output: `F:\data\舰船智能防御体系四大产品一体化交付\...docx` and `...pptx`

- [ ] **Step 1: Run the validator after generation**

Run:

```powershell
python C:\share\trade\themeflow\scripts\validate_ship_defense_deliverables.py
```

Expected: PASS with both output paths, slide count, paragraph count, product terms, industry terms and batch terms.

- [ ] **Step 2: Use Office COM if available to open/save-close both files**

Run a PowerShell check that creates `Word.Application` and `PowerPoint.Application` COM objects, opens each file read-only, records page/slide counts, then closes without saving. If Office COM is unavailable, retain the ZIP/XML and library re-open checks and report that limitation.

- [ ] **Step 3: Inspect layout-sensitive content**

Use PowerPoint COM export to PDF or slide images when available. Inspect at least cover, overall architecture, four product slides, deployment slide, batch roadmap and summary slide. Check that no text box overflows and that key diagrams are readable.

- [ ] **Step 4: Keep only the two requested deliverables in the output directory**

Temporary previews and logs must be placed under `C:\share\trade\themeflow\data\validation` rather than `F:\data\舰船智能防御体系四大产品一体化交付`.

- [ ] **Step 5: Run final self-review**

Check: original source files unchanged; the DOCX has more paragraphs than the source; every PPT title exists; all four products appear in both files; “软硬结合、批量列装、持续升级” are explicit; no placeholder words remain; output names and directory match the approved design.
