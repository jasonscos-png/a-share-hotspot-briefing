# -*- coding: utf-8 -*-
"""
信息清洗、去重、影响度打分与实体映射
====================================
处理链路：时间窗口过滤 → 财经相关性过滤 → 跨站去重合并 → 四维影响度打分 → 板块/标的映射 → 摘要生成

影响度四维（对应需求）：
  market       对 A 股大盘 / 行业板块影响大小
  policy       政策级别（顶层 > 部委/监管 > 地方/行业 > 无），并识别政策"增量"信号
  capital      资金关注度
  authenticity 信息真实性（站点基础可信度 + 跨源交叉验证 - 网传标记扣分）

本模块只做信息汇总与影响范围判断，不产生任何买卖 / 仓位建议。
"""
from __future__ import annotations

import difflib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterable

from config import (
    BASE_DIR, CAPITAL_MARKERS, CAPITAL_MARKERS_EN, DEDUP_JACCARD, DEDUP_SEQ_RATIO,
    EXCLUDE_STRONG, EXCLUDE_STRONG_EN, EXCLUDE_WEAK, FINANCE_HARD, FINANCE_HARD_EN,
    FINANCE_SOFT, FINANCE_SOFT_EN, NEGATIVE_MARKERS, NEGATIVE_MARKERS_EN, NOISE_MARKERS,
    NOISE_MARKERS_EN, POLICY_INCREMENT, POLICY_INCREMENT_EN, POLICY_TIERS, POLICY_TIERS_EN,
    POSITIVE_MARKERS, POSITIVE_MARKERS_EN, RELEVANCE_MIN, RUMOR_DISCOUNT, RUMOR_MARKERS,
    RUMOR_MARKERS_EN, SCORE_TIERS, SCORE_WEIGHTS, SECTOR_MAP, SECTOR_MAP_EN, STOCK_ALIAS,
    SYSTEMIC_MARKERS, SYSTEMIC_MARKERS_EN, TZ, WINDOW_HOURS,
)
from enhancers import detect_events, recency_factor
from fetchers import RawItem

_PUNCT_RE = re.compile(r"[\s\W_]+", re.UNICODE)
_CODE_RE = re.compile(r"(?<![0-9])\b([0-9]{6})\b")

# 中英词典合并：X 英文推文与中文快讯走同一套过滤/打分逻辑。
# 英文词统一以小写登记，_hits 做大小写不敏感匹配。
FINANCE_HARD_ALL = FINANCE_HARD + FINANCE_HARD_EN
FINANCE_SOFT_ALL = FINANCE_SOFT + FINANCE_SOFT_EN
EXCLUDE_STRONG_ALL = EXCLUDE_STRONG + EXCLUDE_STRONG_EN
NOISE_ALL = NOISE_MARKERS + NOISE_MARKERS_EN
RUMOR_ALL = RUMOR_MARKERS + RUMOR_MARKERS_EN
SYSTEMIC_ALL = SYSTEMIC_MARKERS + SYSTEMIC_MARKERS_EN
CAPITAL_ALL = CAPITAL_MARKERS + CAPITAL_MARKERS_EN
POSITIVE_ALL = POSITIVE_MARKERS + POSITIVE_MARKERS_EN
NEGATIVE_ALL = NEGATIVE_MARKERS + NEGATIVE_MARKERS_EN
INCREMENT_ALL = POLICY_INCREMENT + POLICY_INCREMENT_EN
TIERS_ALL = POLICY_TIERS + POLICY_TIERS_EN

# 板块映射合并：同名板块把英文词追加进去
SECTOR_ALL: dict[str, list[str]] = {k: list(v) for k, v in SECTOR_MAP.items()}
for _sector, _words in SECTOR_MAP_EN.items():
    SECTOR_ALL.setdefault(_sector, []).extend(_words)


# ---------------------------------------------------------------- 数据结构
@dataclass
class Hotspot:
    title: str
    content: str
    sources: list[dict] = field(default_factory=list)   # [{name, url}]
    published_at: datetime | None = None
    time_unknown: bool = False
    cluster_size: int = 1
    keywords: list[str] = field(default_factory=list)
    sectors: list[str] = field(default_factory=list)
    stocks: list[str] = field(default_factory=list)
    score: float = 0.0
    score_detail: dict[str, float] = field(default_factory=dict)
    market_level: str = "个股/局部"
    direction: str = "中性观察"
    policy_level: str = "无明确政策"
    category: str = "待核实"      # 确定性新闻 / 网传消息 / 待核实
    credibility_label: str = "低"
    credibility_score: float = 0.0
    impact_judgement: str = ""
    event_types: list[str] = field(default_factory=list)   # 事件类型（并购重组/监管处罚/流动性…）


# ---------------------------------------------------------------- 工具函数
def _norm(text: str) -> str:
    return _PUNCT_RE.sub("", text.lower())


def _tokens(text: str) -> set[str]:
    """优先用 jieba 分词；未安装时退化为字符二元组，保证零额外依赖也能去重。"""
    norm = _norm(text)
    if not norm:
        return set()
    try:
        import jieba  # type: ignore

        return set(w for w in jieba.lcut(norm) if len(w) >= 2)
    except Exception:
        return {norm[i:i + 2] for i in range(len(norm) - 1)}


def _hits(text: str, words: Iterable[str]) -> list[str]:
    """
    返回文中命中的关键词列表（去重、保序）。

    中文词直接子串匹配；英文（ASCII）词按「单词边界」匹配，避免短词误伤：
      如 'nfl' 会子串命中 'inflation'、'ai' 命中 'said'、'ev' 命中 'never'。
    含空格的英文短语（如 'rate cut'）边界只需落在首尾，内部按普通子串。
    """
    low = text.lower()
    hits: list[str] = []
    for w in words:
        key = w.lower() if w.isascii() else w
        if not w.isascii():
            matched = key in low
        elif " " in key:
            # 短语：首尾加边界，防止 'inflation' 被 'flat' 之类嵌入
            matched = re.search(r"(?<![a-z0-9])" + re.escape(key) + r"(?![a-z0-9])", low) is not None
        else:
            matched = re.search(r"(?<![a-z0-9])" + re.escape(key) + r"(?![a-z0-9])", low) is not None
        if matched:
            hits.append(w)
    return hits


def _load_stock_alias() -> dict[str, str]:
    """允许用户用 stock_alias.json 覆盖内置标的词典。"""
    alias = dict(STOCK_ALIAS)
    path = Path(BASE_DIR) / "stock_alias.json"
    if path.exists():
        try:
            alias.update(json.loads(path.read_text(encoding="utf-8")))
        except Exception:
            pass
    return alias


# ---------------------------------------------------------------- 过滤
def filter_items(raw_items: list[RawItem], now: datetime | None = None) -> tuple[list[RawItem], dict[str, int]]:
    """
    时间窗口 + 财经相关性过滤。
    时间未知的条目不丢弃，但标记出来、在打分中降权，并在风险提示区单独列示。
    """
    now = now or datetime.now(TZ)
    cutoff = now - timedelta(hours=WINDOW_HOURS)
    stats = {"too_old": 0, "future": 0, "irrelevant": 0, "kept": 0, "time_unknown": 0}
    kept: list[RawItem] = []

    for it in raw_items:
        # 时间过滤
        if it.published_at is None:
            pass  # 保留但标记
        elif it.published_at > now + timedelta(minutes=10):
            stats["future"] += 1
            continue
        elif it.published_at < cutoff:
            stats["too_old"] += 1
            continue

        text = f"{it.title} {it.content}"
        if _hits(text, EXCLUDE_STRONG_ALL) or _hits(text, NOISE_ALL):
            stats["irrelevant"] += 1
            continue

        hard = _hits(text, FINANCE_HARD_ALL)
        soft = _hits(text, FINANCE_SOFT_ALL)
        weak_neg = _hits(text, EXCLUDE_WEAK)
        relevance = len(hard) * 2 + len(soft) * 0.5 - len(weak_neg) * 2
        if len(hard) < 1 or relevance < RELEVANCE_MIN:
            stats["irrelevant"] += 1
            continue

        stats["kept"] += 1
        if it.published_at is None:
            stats["time_unknown"] += 1
        kept.append(it)

    return kept, stats


# ---------------------------------------------------------------- 去重合并
def deduplicate(items: list[RawItem]) -> list[list[RawItem]]:
    """
    倒排索引 + 并查集聚类：跨站重复热点合并为一个簇，避免重复展示。
    预计算分词集合与规范化串并按词元倒排召回候选对，避免 O(N^2) 重复分词与序列比对。
    """
    n = len(items)
    if n == 0:
        return []

    norms = [_norm(it.title) for it in items]
    tok_sets = [_tokens(it.title) for it in items]

    # 倒排索引：按词元召回共享至少 1 个词的候选对；高频泛词（>max(50, 15%N)）跳过以防桶爆炸
    inv: dict[str, list[int]] = {}
    prefix_buckets: dict[str, list[int]] = {}
    for idx, ts in enumerate(tok_sets):
        for tok in ts:
            inv.setdefault(tok, []).append(idx)
        if len(ts) < 2 and len(norms[idx]) >= 6:
            prefix_buckets.setdefault(norms[idx][:8], []).append(idx)

    max_df = max(50, int(n * 0.15))
    candidates: set[tuple[int, int]] = set()
    for bucket in inv.values():
        if 2 <= len(bucket) <= max_df:
            for a_i in range(len(bucket)):
                ia = bucket[a_i]
                for b_i in range(a_i + 1, len(bucket)):
                    ib = bucket[b_i]
                    candidates.add((ia, ib) if ia < ib else (ib, ia))
    for bucket in prefix_buckets.values():
        if len(bucket) >= 2:
            for a_i in range(len(bucket)):
                ia = bucket[a_i]
                for b_i in range(a_i + 1, len(bucket)):
                    ib = bucket[b_i]
                    candidates.add((ia, ib) if ia < ib else (ib, ia))

    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(x: int, y: int) -> None:
        rx, ry = find(x), find(y)
        if rx != ry:
            parent[ry] = rx

    for i, j in candidates:
        if find(i) == find(j):
            continue
        ta, tb = tok_sets[i], tok_sets[j]
        jaccard = len(ta & tb) / len(ta | tb) if ta and tb else 0.0
        if jaccard >= DEDUP_JACCARD:
            union(i, j)
            continue
        na, nb = norms[i], norms[j]
        if na and nb:
            la, lb = len(na), len(nb)
            if min(la, lb) / max(la, lb) >= 0.5:
                if difflib.SequenceMatcher(None, na, nb).ratio() >= DEDUP_SEQ_RATIO:
                    union(i, j)

    clusters: dict[int, list[RawItem]] = {}
    for i, it in enumerate(items):
        clusters.setdefault(find(i), []).append(it)
    return list(clusters.values())


# ---------------------------------------------------------------- 打分
def _score_cluster(cluster: list[RawItem], now: datetime | None = None) -> Hotspot:
    # 代表条目：优先可信度高的站点，其次内容更完整的
    rep = sorted(cluster, key=lambda x: (-_item_reliability(x), -len(x.content)))[0]
    text = f"{rep.title} {rep.content}"

    # ---- 1) 市场/板块影响 ----
    systemic = _hits(text, SYSTEMIC_ALL)
    sector_hits: list[tuple[str, int]] = []
    for sector, words in SECTOR_ALL.items():
        c = len(_hits(text, words))
        if c:
            sector_hits.append((sector, c))
    sector_hits.sort(key=lambda x: -x[1])

    if systemic:
        market = min(98.0, 78.0 + len(systemic) * 4.0)
        market_level = "全市场/系统级"
    elif len(sector_hits) >= 2:
        market = min(90.0, 58.0 + len(sector_hits) * 5.0)
        market_level = "多行业板块"
    elif sector_hits:
        market = 52.0
        market_level = "单一行业板块"
    else:
        market = 30.0
        market_level = "个股/局部"

    # ---- 1b) 事件类型识别：硬催化事件对市场影响维度加分，并提供极性用于方向判断 ----
    event_types, event_polarity, event_bonus = detect_events(text)
    if event_bonus and market < 78.0:
        # 仅对尚未被「系统性词」覆盖的板块/个股级催化加分，且封顶 78（不超过系统级起点），避免与宏观词重复计分
        market = min(78.0, market + event_bonus)

    # ---- 2) 政策级别（含增量识别）----
    policy_tier, policy_label = 0, "无明确政策"
    matched_tier_words: list[str] = []
    for tier, words in TIERS_ALL:
        found = _hits(text, words)
        if found and tier > policy_tier:
            policy_tier, matched_tier_words = tier, found
    if policy_tier:
        policy_label = {4: "顶层（中央/国务院）", 3: "部委/监管级", 2: "地方/行业级", 1: "倡议/指导级"}[policy_tier]
    increment = _hits(text, INCREMENT_ALL)
    policy = {4: 92.0, 3: 74.0, 2: 50.0, 1: 32.0, 0: 12.0}[policy_tier]
    policy += min(8.0, len(increment) * 2.0)   # 政策"增量"信号加分
    policy = min(100.0, policy)

    # ---- 3) 资金关注度 ----
    capital_words = _hits(text, CAPITAL_ALL)
    capital = min(95.0, 22.0 + len(capital_words) * 14.0)
    if len(cluster) > 1:
        capital += 6.0     # 多源同时报道说明关注度高
    if any(x.source_key in ("xueqiu", "jiuyangongshe", "weibo") for x in cluster):
        capital += 5.0     # 投资者社区/舆情讨论热度
    capital = min(100.0, capital)

    # ---- 4) 信息真实性 ----
    rumor_words = _hits(text, RUMOR_ALL)
    # 账号级可信度优先（X 源各账号分级），其余站点沿用站点可信度
    base_reliability = max(_item_reliability(x) for x in cluster)
    distinct_sources = {x.source_key for x in cluster}
    auth = base_reliability + min(20.0, (len(distinct_sources) - 1) * 10.0)
    if rumor_words:
        auth -= 45.0
    time_unknown = any(x.published_at is None for x in cluster)
    if time_unknown:
        auth -= 12.0
    auth = max(5.0, min(100.0, auth))

    # ---- 综合得分 ----
    detail = {
        "market": round(market, 1), "policy": round(policy, 1),
        "capital": round(capital, 1), "authenticity": round(auth, 1),
    }
    total = sum(detail[k] * SCORE_WEIGHTS[k] for k in SCORE_WEIGHTS)
    if rumor_words:
        total *= RUMOR_DISCOUNT   # 网传消息整体降权
    # 时间衰减：以簇内最新进展时间计算半衰期权重（越新越高）
    latest = max((x.published_at for x in cluster if x.published_at is not None), default=None)
    rec = recency_factor(latest, now or datetime.now(TZ))
    detail["recency"] = round(rec, 3)
    total = round(min(100.0, total * rec), 1)

    # ---- 方向：只描述影响倾向，不预测涨跌 ----
    pos, neg = _hits(text, POSITIVE_ALL), _hits(text, NEGATIVE_ALL)
    pos_n = len(pos) + 2 * max(event_polarity, 0)   # 事件极性权重高于普通情绪词
    neg_n = len(neg) + 2 * max(-event_polarity, 0)
    if pos_n > neg_n:
        direction = "偏积极"
    elif neg_n > pos_n:
        direction = "偏谨慎"
    else:
        direction = "中性观察"

    # ---- 可信度分类 ----
    credibility_label = "极高" if auth >= 85 else "高" if auth >= 70 else "中" if auth >= 50 else "低" if auth >= 30 else "极低"
    if rumor_words:
        category = "网传消息"
    elif base_reliability >= 70 and not time_unknown:
        category = "确定性新闻"
    else:
        category = "待核实"

    # ---- 板块 / 标的映射 ----
    sectors = [s for s, _ in sector_hits[:4]]
    alias = _load_stock_alias()
    stocks = [f"{name}({code})" for name, code in alias.items() if name in text]
    codes = [f"代码{code}" for code in _CODE_RE.findall(text) if not any(code in s for s in stocks)]
    stocks.extend(codes[:3])
    stocks = list(dict.fromkeys(stocks))[:4]

    # ---- 影响判断文字 ----
    if market_level == "全市场/系统级":
        scope = "影响全市场流动性/风险偏好"
    elif market_level == "多行业板块":
        scope = f"主要影响 {'、'.join(sectors[:3])} 等板块"
    elif market_level == "单一行业板块":
        scope = f"主要影响 {sectors[0] if sectors else '相关板块'}"
    else:
        scope = "影响范围较局部"
    policy_text = f"，政策层级为{policy_label}" if policy_tier else "，未见明确政策文件"
    extra = "；命中政策增量信号" if increment else ""
    impact = f"倾向于{scope}{policy_text}，方向{direction}{extra}。仅作信息影响范围判断，不含买卖建议。"

    published = [x.published_at for x in cluster if x.published_at is not None]
    return Hotspot(
        title=rep.title,
        content=rep.content or rep.title,
        sources=[{
            "name": f"{x.author}·{x.source_name}" if x.author else x.source_name,
            "url": x.url,
        } for x in cluster],
        published_at=min(published) if published else None,
        time_unknown=time_unknown,
        cluster_size=len(cluster),
        keywords=list(dict.fromkeys(systemic + capital_words + matched_tier_words + rumor_words))[:8],
        sectors=sectors, stocks=stocks,
        score=total, score_detail=detail,
        market_level=market_level, direction=direction, policy_level=policy_label,
        category=category, credibility_label=credibility_label,
        credibility_score=round(auth, 1), impact_judgement=impact,
        event_types=event_types,
    )


def _site_reliability(source_key: str) -> float:
    from config import SOURCES

    for s in SOURCES:
        if s["key"] == source_key:
            return float(s["reliability"])
    return 30.0


def _item_reliability(item: RawItem) -> float:
    """单条可信度：X 源按发布账号分级，其他条目回退到站点可信度。"""
    if item.author_reliability is not None:
        return float(item.author_reliability)
    return _site_reliability(item.source_key)


# ---------------------------------------------------------------- 摘要
def make_summary(hotspots: list[Hotspot], stats: dict[str, int]) -> str:
    if not hotspots:
        return "过去 24 小时未获取到符合财经筛选条件的有效热点，建议检查数据源可用性。"
    top = hotspots[0]
    high = sum(1 for h in hotspots if h.score >= SCORE_TIERS["high"])
    cross = sum(1 for h in hotspots if h.cluster_size > 1)
    concerns = "、".join(top.sectors[:2]) if top.sectors else "全市场"
    return (
        f"过去 24 小时市场核心矛盾集中在「{top.title[:42]}」（影响度 {top.score}，{top.market_level}），"
        f"主要牵动 {concerns}；共 {len(hotspots)} 条有效热点、{high} 条高影响、{cross} 条获多源交叉验证，"
        f"方向整体呈{top.direction}，网传与待核实信息仍需盘前二次确认。"
    )


def summarize_sectors(hotspots: list[Hotspot], top_n: int = 10) -> list[dict]:
    """按板块聚合有效热点，输出条数、最高/平均影响度、情绪倾向、多源交叉数与代表事件。"""
    buckets: dict[str, dict] = {}
    for h in hotspots:
        for sec in h.sectors:
            b = buckets.setdefault(sec, {
                "sector": sec,
                "count": 0,
                "scores": [],
                "cross_verified": 0,
                "pos": 0,
                "neg": 0,
                "neutral": 0,
                "top_score": -1.0,
                "top_title": "",
            })
            b["count"] += 1
            b["scores"].append(h.score)
            if h.cluster_size > 1:
                b["cross_verified"] += 1
            if h.direction == "偏积极":
                b["pos"] += 1
            elif h.direction == "偏谨慎":
                b["neg"] += 1
            else:
                b["neutral"] += 1
            if h.score > b["top_score"]:
                b["top_score"] = h.score
                b["top_title"] = h.title

    rows: list[dict] = []
    for b in buckets.values():
        if b["pos"] > b["neg"]:
            bias = "偏积极"
        elif b["neg"] > b["pos"]:
            bias = "偏谨慎"
        else:
            bias = "中性分化"
        scores = b["scores"]
        rows.append({
            "sector": b["sector"],
            "count": b["count"],
            "max_score": round(max(scores), 1),
            "avg_score": round(sum(scores) / len(scores), 1),
            "cross_verified": b["cross_verified"],
            "pos": b["pos"],
            "neg": b["neg"],
            "neutral": b["neutral"],
            "bias": bias,
            "top_title": b["top_title"],
        })
    rows.sort(key=lambda r: (-r["count"], -r["max_score"], -r["avg_score"]))
    return rows[:top_n]


# ---------------------------------------------------------------- 主处理入口
def process(raw_items: list[RawItem], now: datetime | None = None) -> tuple[list[Hotspot], dict[str, int]]:
    now = now or datetime.now(TZ)
    from config import MIN_HOTSPOT_SCORE

    kept, filter_stats = filter_items(raw_items, now)
    clusters = deduplicate(kept)
    hotspots = [_score_cluster(c, now) for c in clusters]
    hotspots.sort(key=lambda h: -h.score)
    # 影响度下限：全量快讯中大量为低价值流水，过滤后才是"热点"
    before = len(hotspots)
    hotspots = [h for h in hotspots if h.score >= MIN_HOTSPOT_SCORE]
    stats = {**filter_stats, "clusters": before, "after_score_filter": len(hotspots)}
    return hotspots, stats
