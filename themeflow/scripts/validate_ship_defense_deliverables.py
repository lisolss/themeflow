from __future__ import annotations

import sys
import zipfile
from pathlib import Path

from docx import Document
from pptx import Presentation

OUTPUT_DIR = Path(r"F:\data\舰船智能防御体系四大产品一体化交付")
DOCX_PATH = OUTPUT_DIR / "舰船智能防御体系研制-精灵云四大标准产品一体化行业解决方案.docx"
PPTX_PATH = OUTPUT_DIR / "舰船智能防御体系研制-精灵云四大标准产品一体化解决方案汇报.pptx"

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
EXPECTED_PPT_TITLES = [
    "封面", "建设背景与海上作战变局", "舰船智能防御面临的核心问题", "项目建设目标",
    "体系总体定位", "总体架构总览", "四大标准产品与体系能力映射", "作战业务闭环",
    "Terra 软件工厂", "Venus 智能云底座", "Jupiter 数据智能平台", "Vega 智能无人系统",
    "中心云—边缘云—端侧部署", "软硬件一体化装备形态", "威胁感知与识别闭环",
    "防御交战决策闭环", "数字孪生与人在环仿真", "无人装备集群协同", "断网抗毁与边缘自治",
    "数据—模型—应用演进闭环", "国产化和安全体系", "标准化产品包与型号适配",
    "批量装备路线", "分阶段建设任务", "预期效能指标", "交付内容和服务边界",
    "合作模式", "方案总结",
]


def docx_text(path: Path) -> str:
    doc = Document(path)
    chunks: list[str] = []
    for paragraph in doc.paragraphs:
        chunks.append(paragraph.text)
    for table in doc.tables:
        for row in table.rows:
            chunks.extend(cell.text for cell in row.cells)
    return "\n".join(chunks)


def pptx_text(path: Path) -> tuple[str, list[str], int]:
    prs = Presentation(path)
    chunks: list[str] = []
    titles: list[str] = []
    for slide in prs.slides:
        slide_text: list[str] = []
        for shape in slide.shapes:
            if hasattr(shape, "text") and shape.text.strip():
                slide_text.append(" ".join(shape.text.split()))
        chunks.extend(slide_text)
        if slide_text:
            titles.append(slide_text[0])
    return "\n".join(chunks), titles, len(prs.slides)


def check_zip(path: Path, required: set[str]) -> list[str]:
    failures: list[str] = []
    try:
        with zipfile.ZipFile(path) as archive:
            if archive.testzip() is not None:
                failures.append(f"{path.name}: ZIP CRC check failed")
            names = set(archive.namelist())
            missing = required - names
            if missing:
                failures.append(f"{path.name}: missing ZIP parts: {sorted(missing)}")
    except zipfile.BadZipFile as exc:
        failures.append(f"{path.name}: invalid ZIP package: {exc}")
    return failures


def main() -> int:
    failures: list[str] = []
    if not DOCX_PATH.exists():
        failures.append(f"Missing DOCX: {DOCX_PATH}")
    if not PPTX_PATH.exists():
        failures.append(f"Missing PPTX: {PPTX_PATH}")
    if failures:
        for failure in failures:
            print(f"FAIL: {failure}")
        return 1

    failures.extend(check_zip(DOCX_PATH, {"[Content_Types].xml", "word/document.xml"}))
    failures.extend(check_zip(PPTX_PATH, {"[Content_Types].xml", "ppt/presentation.xml", "ppt/slides/slide1.xml"}))

    try:
        doc_text = docx_text(DOCX_PATH)
        doc = Document(DOCX_PATH)
    except Exception as exc:
        failures.append(f"DOCX reopen failed: {exc}")
        doc_text = ""
        doc = None

    try:
        ppt_text, ppt_titles, slide_count = pptx_text(PPTX_PATH)
    except Exception as exc:
        failures.append(f"PPTX reopen failed: {exc}")
        ppt_text, ppt_titles, slide_count = "", [], 0

    for product in EXPECTED_PRODUCTS:
        if product not in doc_text:
            failures.append(f"DOCX missing product: {product}")
        if product not in ppt_text:
            failures.append(f"PPTX missing product: {product}")

    for term in EXPECTED_INDUSTRY_TERMS:
        if term not in doc_text:
            failures.append(f"DOCX missing industry term: {term}")

    for term in EXPECTED_BATCH_TERMS:
        if term not in doc_text:
            failures.append(f"DOCX missing batch term: {term}")
        if term not in ppt_text:
            failures.append(f"PPTX missing batch term: {term}")

    for title in EXPECTED_PPT_TITLES:
        if title not in ppt_text:
            failures.append(f"PPTX missing slide title/text: {title}")

    if slide_count < len(EXPECTED_PPT_TITLES):
        failures.append(f"PPTX has {slide_count} slides; expected at least {len(EXPECTED_PPT_TITLES)}")
    if doc is not None and len(doc.paragraphs) <= 407:
        failures.append(f"DOCX has only {len(doc.paragraphs)} paragraphs; expected more than source report's 407 paragraphs")

    if failures:
        for failure in failures:
            print(f"FAIL: {failure}")
        return 1

    print("PASS: deliverables are readable and satisfy content contract")
    print(f"DOCX paragraphs: {len(doc.paragraphs) if doc is not None else 'n/a'}")
    print(f"PPTX slides: {slide_count}")
    print(f"DOCX: {DOCX_PATH}")
    print(f"PPTX: {PPTX_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
