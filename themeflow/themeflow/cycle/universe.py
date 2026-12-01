from __future__ import annotations

import csv
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from themeflow.cycle.models import CycleArchetype, TrackDefinition
from themeflow.cycle.purity import TrackPurityResolver
from themeflow.opportunity.models import WatchStatus
from themeflow.opportunity.watch_registry import WatchRegistry

_INDEX_PREFIXES = ("399", "395", "880", "999", "899", "900", "200")
_SKIP_INDUSTRIES = {"综合类", "其他商业", "其他建材", "商贸代理"}

# V4 D1: archetypes live in configs/cycle_archetypes.json (single source of truth).
# This fallback is used only when the config file is missing (e.g. unit tests).
_FALLBACK_SECULAR = frozenset({
    "人工智能", "物理AI", "商业航天", "创新药", "AI电力缺口，自建电厂",
    "半导体", "IT设备", "互联网", "软件服务", "通信设备", "元器件",
    "医疗保健", "生物制药", "航空", "电器仪表", "光通信",
    "存储芯片", "先进封装", "算力租赁", "液冷服务", "PCB概念", "减速器",
    "工业母机", "CXO概念", "减肥药", "飞行汽车", "可控核变", "铜缆连接",
    "影视音像", "出版业", "广告包装", "文教休闲",
})
_FALLBACK_DEFENSIVE = frozenset({
    "银行", "保险", "水力发电", "水务", "供气供热", "路桥", "公路",
    "港口", "机场", "铁路", "公共交通", "电信运营",
})
# Kept for backward compatibility with external imports.
SECULAR_TRACKS = _FALLBACK_SECULAR

CORE_HIGH_PURITY_CHAINS = (
    "猪肉", "鸡肉", "光通信", "存储芯片", "先进封装", "PCB概念",
    "算力租赁", "液冷服务", "铜缆连接", "减速器", "工业母机",
    "特高压", "虚拟电厂", "CXO概念", "减肥药", "稀土永磁",
    "锂矿", "航运概念", "飞行汽车", "可控核变",
)

# V4 D7: each watched industry = Playbook companies (core) + at most one high-purity pool,
# capped by lagged float market cap (see MarketStructureEngine). No whole broad industries/concepts.
WATCHED_PURITY_MAP: dict[str, tuple[tuple[str, str], ...]] = {
    "猪肉": (("concept", "猪肉"),),
    "创新药": (("concept", "创新药"),),
    "人工智能": (("concept", "华为算力"),),
    "商业航天": (("concept", "商业航天"),),
    "物理AI": (("concept", "减速器"),),
    # 电力 is a composite of three pure power industries (no cap)
    "电力": (("industry", "火力发电"), ("industry", "水力发电"), ("industry", "新型电力")),
    # AI电力缺口: Playbook companies only
    "AI电力缺口，自建电厂": (),
}
WATCHED_MAX_CODES: dict[str, int] = {
    "创新药": 60,
    "人工智能": 60,
    "商业航天": 60,
    "物理AI": 60,
}
WATCHED_DEFAULT_MAX_CODES = 60
# Backward-compatible alias
WATCHED_EXPANSION_MAP = WATCHED_PURITY_MAP

EXTRA_ALIASES: dict[str, tuple[str, ...]] = {
    "猪肉": ("生猪", "养猪", "猪周期", "能繁母猪"),
    "鸡肉": ("肉鸡", "白羽鸡", "黄羽鸡", "禽养殖", "鸡苗"),
    "创新药": ("生物医药", "新药", "创新药物", "医药研发"),
    "人工智能": ("AI", "AI算力", "大模型", "AI应用"),
    "物理AI": ("具身智能", "人形机器人", "机器人"),
    "商业航天": ("卫星互联网", "低轨卫星", "火箭发射", "商业火箭"),
    "AI电力缺口，自建电厂": ("AI电力", "燃气轮机", "变压器", "电网设备", "算力电力"),
    "电力": ("火力发电", "水力发电", "新型电力", "绿电"),
}

# V4.2: Laser-focused aliases for narrow sub-chains (blocks broad parent sector_clusters.json pollution,
# e.g. prevents 存储芯片 / 先进封装 from inheriting generic '半导体'/'芯片' or 液冷服务 inheriting '服务器')
CHAIN_SPECIFIC_ALIASES: dict[str, tuple[str, ...]] = {
    "猪肉": ("生猪", "养猪", "猪周期", "能繁母猪"),
    "鸡肉": ("肉鸡", "白羽鸡", "黄羽鸡", "禽养殖", "鸡苗"),
    "光通信": ("光模块", "CPO", "CPO概念", "800G光模块", "1.6T光模块", "硅光", "共封装光学", "光芯片"),
    "存储芯片": ("存储", "DRAM", "NAND", "HBM", "闪存", "内存", "存储模组"),
    "先进封装": ("CoWoS", "Chiplet", "封测", "半导体封测", "2.5D封装", "3D封装"),
    "PCB概念": ("PCB", "印制电路板", "覆铜板", "CCL", "HDI", "载板", "ABF载板"),
    "算力租赁": ("智算中心", "AIDC", "GPU租赁", "算力服务", "算力租赁"),
    "液冷服务": ("液冷", "液冷服务器", "浸没式液冷", "冷板式液冷", "数据中心液冷"),
    "铜缆连接": ("铜缆高速连接", "高速铜缆", "DAC", "铜连接", "高速连接器"),
    "减速器": ("谐波减速器", "RV减速器", "行星减速器", "丝杠", "滚珠丝杠", "人形机器人"),
    "工业母机": ("数控机床", "高端机床", "五轴机床", "机床制造"),
    "特高压": ("特高压直流", "特高压交流", "柔性直流", "换流阀", "主网建设"),
    "虚拟电厂": ("电力调度", "微电网", "需求侧响应", "电力交易", "源网荷储"),
    "CXO概念": ("CXO", "CRO", "CDMO", "医药外包", "临床外包"),
    "减肥药": ("GLP-1", "司美格鲁肽", "替尔泊肽", "减重药", "多肽药物"),
    "稀土永磁": ("稀土", "钕铁硼", "磁材", "氧化镨钕", "永磁材料"),
    "锂矿": ("碳酸锂", "锂辉石", "盐湖提锂", "锂盐", "锂资源"),
    "航运概念": ("航运", "集运", "干散货", "油运", "VLCC", "运价", "SCFI", "欧线集运"),
    "飞行汽车": ("低空经济", "eVTOL", "电动垂直起降", "通用航空"),
    "可控核变": ("可控核聚变", "核聚变", "托卡马克", "高温超导磁体", "人造太阳"),
}


def _is_a_share_code(code: str) -> bool:
    text = str(code or "").strip().zfill(6)
    return len(text) == 6 and text.isdigit() and not text.startswith(_INDEX_PREFIXES)


def load_classified_maps(market_root: Path | str) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """Load industry and concept code lists from F:/share/trade_data/market/classified/big_table.csv."""
    path = Path(market_root) / "classified" / "big_table.csv"
    ind_map: dict[str, list[str]] = defaultdict(list)
    con_map: dict[str, list[str]] = defaultdict(list)
    if not path.exists():
        return {}, {}
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            name = str(row.get("c_name") or "").strip()
            code = str(row.get("code") or "").strip().zfill(6)
            typ = str(row.get("type") or "").strip()
            if not name or not _is_a_share_code(code):
                continue
            if typ == "industry":
                ind_map[name].append(code)
            elif typ == "concept":
                con_map[name].append(code)
    return (
        {k: sorted(set(v)) for k, v in ind_map.items()},
        {k: sorted(set(v)) for k, v in con_map.items()},
    )


_CODE_TO_IND_CACHE: dict[int, dict[str, str]] = {}


def _code_to_industry(ind_map: dict[str, list[str]]) -> dict[str, str]:
    key = id(ind_map)
    if key not in _CODE_TO_IND_CACHE:
        _CODE_TO_IND_CACHE.clear()
        _CODE_TO_IND_CACHE[key] = {c: name for name, codes in ind_map.items() for c in codes}
    return _CODE_TO_IND_CACHE[key]


def load_sector_clusters(info_root: Path | str) -> dict[str, list[str]]:
    path = Path(info_root) / "sector_clusters.json"
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def load_archetype_config(project_root: Path | str | None) -> dict[str, str]:
    """Load {track_name: archetype} from configs/cycle_archetypes.json; fall back to built-in sets."""
    if project_root:
        fp = Path(project_root) / "configs" / "cycle_archetypes.json"
        if fp.exists():
            try:
                raw = json.loads(fp.read_text(encoding="utf-8-sig"))
                items = raw.get("tracks", raw) if isinstance(raw, dict) else {}
                out = {str(k): str(v).strip().lower() for k, v in (items or {}).items() if not str(k).startswith("_")}
                if out:
                    return out
            except (OSError, json.JSONDecodeError):
                pass
    out: dict[str, str] = {n: "secular" for n in _FALLBACK_SECULAR}
    out.update({n: "defensive" for n in _FALLBACK_DEFENSIVE})
    return out


def _archetype_for(name: str, arch_map: dict[str, str] | None = None) -> CycleArchetype:
    if arch_map is None:
        arch_map = load_archetype_config(None)
    val = arch_map.get(name, "cyclical")
    try:
        return CycleArchetype(val)
    except ValueError:
        return CycleArchetype.CYCLICAL


def _aliases_for(
    name: str,
    clusters: dict[str, list[str]],
    *,
    source_kind: str = "industry",
) -> list[str]:
    aliases: list[str] = [name]
    if source_kind == "chain" or name in CHAIN_SPECIFIC_ALIASES:
        # V4.2 isolation: narrow sub-chains NEVER inherit broad parent sector_clusters.json catch-all tags
        aliases.extend(CHAIN_SPECIFIC_ALIASES.get(name, ()))
        aliases.extend(EXTRA_ALIASES.get(name, ()))
        return list(dict.fromkeys(a for a in aliases if str(a).strip()))

    aliases.extend(EXTRA_ALIASES.get(name, ()))
    for cluster_name, members in clusters.items():
        if name == cluster_name:
            aliases.append(cluster_name)
            aliases.extend(str(m) for m in members)
        elif source_kind == "industry" and name in members:
            # Parent standard industries may aggregate child terms from their cluster
            aliases.append(cluster_name)
            aliases.extend(str(m) for m in members)
    return list(dict.fromkeys(a for a in aliases if str(a).strip()))


def build_track_universe(
    *,
    project_root: Path | str,
    market_root: Path | str,
    info_root: Path | str,
    min_industry_size: int = 10,
    as_of_date: str | None = None,
    is_backtest: bool = False,
) -> dict[str, TrackDefinition]:
    """Build unified L1 standard industry + high-purity chain + L2 watched track universe."""
    proj = Path(project_root)
    ind_map, con_map = load_classified_maps(market_root)
    clusters = load_sector_clusters(info_root)
    arch_map = load_archetype_config(proj)
    purity_resolver = TrackPurityResolver(proj)
    concept_counts: dict[str, int] = defaultdict(int)
    for c_codes in con_map.values():
        for c in c_codes:
            concept_counts[c] += 1
    registry = WatchRegistry(proj / "data" / "opportunity" / "watch_registry.json")

    watched_by_name: dict[str, TrackDefinition] = {}
    for rec in registry.list(include_archived=False):
        if rec.status != WatchStatus.ACTIVE:
            continue
        pb_codes: list[str] = []
        pb_aliases: list[str] = []
        if rec.playbook_version:
            pb_path = proj / "data" / "opportunity" / "playbooks" / rec.industry_id / "versions" / f"{rec.playbook_version}.json"
            if pb_path.exists():
                try:
                    pb_wrap = json.loads(pb_path.read_text(encoding="utf-8-sig"))
                    pb = pb_wrap.get("playbook", pb_wrap) if isinstance(pb_wrap, dict) else {}
                    for comp in pb.get("companies") or []:
                        if isinstance(comp, dict) and _is_a_share_code(str(comp.get("code") or "")):
                            pb_codes.append(str(comp["code"]).zfill(6))
                    for al in pb.get("aliases") or []:
                        text = str(al or "").strip()
                        if text:
                            pb_aliases.append(text)
                    # V4: high-confidence Playbook keywords double as news-matching aliases (E1)
                    for kw in pb.get("keywords") or []:
                        term = str((kw.get("term") if isinstance(kw, dict) else kw) or "").strip()
                        conf = float(kw.get("confidence") or 0.0) if isinstance(kw, dict) else 1.0
                        if term and conf >= 0.9:
                            pb_aliases.append(term)
                except (OSError, json.JSONDecodeError, TypeError, ValueError):
                    pass

        core = list(dict.fromkeys(pb_codes))
        aliases = list(dict.fromkeys(_aliases_for(rec.industry_name, clusters, source_kind="watched") + pb_aliases))

        if purity_resolver.has_track(rec.industry_name):
            # V4.1: three-source purity anchor (CSI + PIT ZYGC + whitelist/blacklist)
            raw_extra: list[str] = []
            if rec.industry_name in ind_map and rec.industry_name not in WATCHED_PURITY_MAP:
                raw_extra.extend(ind_map[rec.industry_name])
            for typ, key in WATCHED_PURITY_MAP.get(rec.industry_name, ()):
                pool = ind_map.get(key, []) if typ == "industry" else con_map.get(key, [])
                raw_extra.extend(pool)
            if not raw_extra and rec.industry_name in con_map:
                raw_extra.extend(con_map[rec.industry_name])

            p_res = purity_resolver.resolve_track(
                rec.industry_name,
                raw_codes=raw_extra,
                playbook_codes=core,
                concept_counts=concept_counts,
                as_of_date=as_of_date,
                is_backtest=is_backtest,
            )
            merged_codes = p_res["candidate_codes"]
            if not merged_codes:
                continue
            max_codes = int(p_res["max_codes"] or 0)
            watched_by_name[rec.industry_name] = TrackDefinition(
                name=rec.industry_name,
                codes=merged_codes,
                archetype=_archetype_for(rec.industry_name, arch_map),
                is_watched=True,
                industry_id=rec.industry_id,
                priority_leader_codes=p_res["anchor_core_codes"],
                aliases=aliases,
                source_kind="watched",
                core_codes=p_res["anchor_core_codes"],
                max_codes=max_codes,
                has_purity_model=True,
                excluded_codes=p_res["excluded_codes"],
                purity_scores=p_res["purity_scores"],
                csi_weights=p_res["csi_weights"],
                zygc_ratios=p_res["zygc_ratios"],
                purity_tags=p_res["purity_tags"],
                playbook_drift=p_res["playbook_drift"],
                raw_pool_count=len(set(core + raw_extra)),
            )
            continue

        # Fallback V4 D7 for newly watched tracks not yet listed in track_purity_anchors.json
        code_to_ind = _code_to_industry(ind_map)
        core_inds = {code_to_ind.get(c) for c in core if code_to_ind.get(c)}
        extra_codes: list[str] = []
        if rec.industry_name in ind_map and rec.industry_name not in WATCHED_PURITY_MAP:
            extra_codes.extend(ind_map[rec.industry_name])
        for typ, key in WATCHED_PURITY_MAP.get(rec.industry_name, ()):
            pool = ind_map.get(key, []) if typ == "industry" else con_map.get(key, [])
            if typ == "concept" and core_inds:
                pool = [c for c in pool if code_to_ind.get(c) in core_inds]
            extra_codes.extend(pool)

        merged_codes = list(dict.fromkeys(core + extra_codes))
        if not merged_codes:
            continue
        has_concept = any(typ == "concept" for typ, _ in WATCHED_PURITY_MAP.get(rec.industry_name, ()))
        max_codes = WATCHED_MAX_CODES.get(rec.industry_name, WATCHED_DEFAULT_MAX_CODES if has_concept else 0)
        if max_codes and len(merged_codes) <= max_codes:
            max_codes = 0
        watched_by_name[rec.industry_name] = TrackDefinition(
            name=rec.industry_name,
            codes=merged_codes,
            archetype=_archetype_for(rec.industry_name, arch_map),
            is_watched=True,
            industry_id=rec.industry_id,
            priority_leader_codes=core,
            aliases=aliases,
            source_kind="watched",
            core_codes=core,
            max_codes=max_codes,
            raw_pool_count=len(merged_codes),
        )

    tracks: dict[str, TrackDefinition] = {}
    for iname, codes in sorted(ind_map.items()):
        if len(codes) < min_industry_size or iname in _SKIP_INDUSTRIES:
            continue
        tracks[iname] = TrackDefinition(
            name=iname,
            codes=codes,
            archetype=_archetype_for(iname, arch_map),
            is_watched=iname in watched_by_name,
            aliases=_aliases_for(iname, clusters),
            source_kind="industry",
            raw_pool_count=len(codes),
        )

    for cname in CORE_HIGH_PURITY_CHAINS:
        codes = con_map.get(cname, [])
        if len(codes) < min_industry_size:
            continue
        if purity_resolver.has_track(cname):
            p_res = purity_resolver.resolve_track(
                cname,
                raw_codes=codes,
                playbook_codes=[],
                concept_counts=concept_counts,
                as_of_date=as_of_date,
                is_backtest=is_backtest,
            )
            merged_codes = p_res["candidate_codes"]
            if len(merged_codes) < 5:
                merged_codes = codes
            tracks[cname] = TrackDefinition(
                name=cname,
                codes=merged_codes,
                archetype=_archetype_for(cname, arch_map),
                is_watched=cname in watched_by_name,
                priority_leader_codes=p_res["anchor_core_codes"],
                aliases=_aliases_for(cname, clusters, source_kind="chain"),
                source_kind="chain",
                core_codes=p_res["anchor_core_codes"],
                max_codes=int(p_res["max_codes"] or 0),
                has_purity_model=True,
                excluded_codes=p_res["excluded_codes"],
                purity_scores=p_res["purity_scores"],
                csi_weights=p_res["csi_weights"],
                zygc_ratios=p_res["zygc_ratios"],
                purity_tags=p_res["purity_tags"],
                raw_pool_count=len(codes),
            )
        else:
            tracks[cname] = TrackDefinition(
                name=cname,
                codes=codes,
                archetype=_archetype_for(cname, arch_map),
                is_watched=cname in watched_by_name,
                aliases=_aliases_for(cname, clusters, source_kind="chain"),
                source_kind="chain",
                raw_pool_count=len(codes),
            )

    for wname, wdef in watched_by_name.items():
        tracks[wname] = wdef

    return tracks
