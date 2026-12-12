# -*- coding: utf-8 -*-
"""
模型增强模块（参考 GitHub 上 A 股事件驱动 / 舆情热点系统的通用做法）
================================================================
1. 事件类型识别（event-driven taxonomy）：并购重组、增减持、业绩预告、监管处罚、出口管制、流动性等，
   给出事件极性（利好/利空/中性）与基础加分，弥补纯关键词计数的方向判断粗糙问题。
2. 时间衰减（time decay）：影响度按「最新进展距今时长」做半衰期调整，越新的热点权重越高。
3. 热词热度榜（TrendRadar 风格）：按影响度加权聚合跨来源热词，并与上一次存档对比标记「新晋/上升」。
4. 消息面情绪方向一致率（校准指标）：消息面倾向与当日板块真实涨跌是否同向，量化「消息→盘面」的可预测程度。

仅做公开信息整理与统计，不产生任何买卖建议。
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

# ---------------------------------------------------------------- 1. 事件类型
# name -> (关键词, 极性 +1利好/-1利空/0中性, 对「市场影响」维度的基础加分)
EVENT_TAXONOMY: dict[str, tuple[list[str], int, float]] = {
    "稳市政策": (["稳市", "平准基金", "中央汇金", "国家队", "证金", "印花税", "融资保证金", "中长期资金入市"], 1, 6.0),
    "开放免税政策": (["一线放开", "二线管住", "封关运作", "免征进口关税", "免税政策", "自由贸易港", "零关税", "进出口税收政策"], 1, 5.0),
    "流动性宽松": (["降准", "降息", "mlf", "逆回购", "买断式", "购买政府债券", "央行购债", "适度宽松", "rate cut", "easing"], 1, 5.0),
    "流动性收紧": (["加息", "缩表", "收紧", "紧缩", "鹰派", "rate hike", "tightening", "hawkish"], -1, 5.0),
    "并购重组": (["并购", "重组", "收购", "要约", "借壳", "资产注入", "吸收合并", "换股合并", "merger", "acquisition", "takeover"], 1, 6.0),
    "增持回购": (["增持", "回购", "举牌", "股权激励", "员工持股", "buyback", "repurchase"], 1, 4.0),
    "减持解禁": (["减持", "解禁", "套现", "lock-up", "lockup"], -1, 4.0),
    "业绩利好": (["业绩预增", "预增", "扭亏", "超预期", "盈利预增", "beat expectations", "beats estimates"], 1, 4.0),
    "业绩利空": (["业绩预亏", "预亏", "预减", "首亏", "不及预期", "业绩下滑", "亏损扩大", "misses estimates", "profit warning"], -1, 4.0),
    "订单合同": (["中标", "大额订单", "重大合同", "签订合同", "获得订单", "框架协议"], 1, 4.0),
    "评级上调": (["上调评级", "上调目标价", "调高评级", "upgrade", "raises price target"], 1, 3.0),
    "评级下调": (["下调评级", "下调目标价", "调低评级", "downgrade", "cuts price target"], -1, 3.0),
    "涨价提价": (["涨价", "提价", "价格上调", "供不应求"], 1, 3.0),
    "新品技术突破": (["新品发布", "产品发布", "发布会", "技术突破", "量产", "首发", "流片", "首款", "投产", "研发成功"], 1, 3.0),
    "监管处罚": (["立案", "处罚", "警示函", "问询函", "退市", "*st", "风险警示", "被调查", "罚款", "暂停上市", "终止上市", "investigation", "subpoena"], -1, 5.0),
    "出口管制制裁": (["出口管制", "制裁", "加征关税", "对等关税", "关税战", "实体清单", "禁令", "贸易战", "限制出口", "反倾销", "export control", "sanction", "tariff"], -1, 5.0),
    "风险事件": (["暴雷", "爆雷", "违约", "事故", "爆炸", "火灾", "破产", "跑路", "坍塌", "停产", "召回", "default", "bankruptcy"], -1, 5.0),
    "地缘冲突与航运": (["地缘", "冲突", "停火", "战争", "空袭", "导弹", "霍尔木兹", "红海", "航运", "领空", "opec", "geopolitical", "ceasefire", "airstrike", "hormuz", "shipping", "airspace"], -1, 5.0),
    "全球央行动态": (["日本央行", "欧洲央行", "英国央行", "植田", "拉加德", "fomc", "点阵图", "boj", "ecb", "bank of england", "bank of japan"], 0, 5.0),
    "融资发行": (["ipo", "定增", "配股", "可转债", "募资", "过会", "上市申请"], 0, 2.0),
}

_ASCII_WORD = re.compile(r"^[a-z0-9\-\* ]+$")


def _match(text_low: str, word: str) -> bool:
    w = word.lower()
    if _ASCII_WORD.match(w) and not w.startswith("*"):
        return re.search(r"(?<![a-z0-9])" + re.escape(w) + r"(?![a-z0-9])", text_low) is not None
    return w in text_low


def detect_events(text: str) -> tuple[list[str], int, float]:
    """返回（事件类型列表, 净极性, 市场影响加分[封顶 8]）。"""
    low = text.lower()
    found: list[tuple[str, int, float]] = []
    for name, (words, polarity, bonus) in EVENT_TAXONOMY.items():
        if any(_match(low, w) for w in words):
            found.append((name, polarity, bonus))
    found.sort(key=lambda x: -x[2])
    top = found[:3]
    net = sum(p for _, p, _ in top)
    bonus = min(8.0, sum(b for _, _, b in top[:2]))
    return [n for n, _, _ in top], net, bonus


# ---------------------------------------------------------------- 2. 时间衰减
RECENCY_HALF_LIFE_H = 8.0   # 半衰期：8 小时
RECENCY_BASE = 0.90         # 24h 末端约 0.925，当下约 1.10，8h 约 1.00，整体均值接近 1，不改变入选量级
RECENCY_SPAN = 0.20
RECENCY_UNKNOWN = 0.95      # 时间未知：略降权（真实性维度另有扣分）


def recency_factor(latest: datetime | None, now: datetime) -> float:
    if latest is None:
        return RECENCY_UNKNOWN
    if latest.tzinfo is None:
        latest = latest.replace(tzinfo=now.tzinfo)
    age_h = max(0.0, (now - latest).total_seconds() / 3600.0)
    return RECENCY_BASE + RECENCY_SPAN * (0.5 ** (age_h / RECENCY_HALF_LIFE_H))


# ---------------------------------------------------------------- 3. 热词热度榜
_STOP = set("""
今日 昨日 今天 表示 公司 市场 相关 进行 发布 消息 记者 日电 据悉 影响 公告 同比 增长 下降 目前 此前 预计 认为
指出 其中 以及 通过 已经 同时 继续 目前 将于 将在 本周 本月 今年 明年 去年 日前 此外 对于 可能 或将 有望 称
我们 他们 一个 这一 这些 美国 中国 12月 11月 年内 数据 报告 公司称 大涨 大跌 上涨 下跌 收盘 开盘 报道
时间 来源 链接 事件 简述 事件简述 投资 资金 方面 情况 表现 水平 同日 近日 当日 全球 国内 国际 机构 分析
财讯 传达 学习 精神 贯彻 落实 部署 召开 会议 强调 指出 推动 促进 持续 发展 建设 深入 推进 加快 全面
""".split())
_EN_STOP = {"https", "http", "with", "that", "this", "from", "have", "will", "been", "were", "their", "after", "about", "more", "than", "into", "said", "says", "over", "amid", "year", "week"}
_DIGIT_RE = re.compile(r"^[\d\.\-%]+$")


def hot_keywords(hotspots: list, top_n: int = 15, min_count: int = 3) -> list[dict]:
    """按影响度加权的跨热点热词榜。hotspots 为 processor.Hotspot 列表。"""
    try:
        import jieba  # type: ignore
        import jieba.analyse as _ja  # type: ignore
        _ja.extract_tags("init")   # 触发 IDF 词典加载
        _idf = _ja.default_tfidf.idf_freq
        _median = _ja.default_tfidf.median_idf
    except Exception:
        return []
    weight: dict[str, float] = {}
    count: dict[str, int] = {}
    for h in hotspots:
        text = f"{h.title} {h.content[:120]}"
        seen: set[str] = set()
        for w in jieba.lcut(re.sub(r"\s+", " ", text)):
            w = w.strip()
            if len(w) < 2 or w in _STOP or _DIGIT_RE.match(w) or not re.search(r"[\u4e00-\u9fa5A-Za-z]", w):
                continue
            if w.isascii() and (len(w) < 4 or w.lower() in _EN_STOP):
                continue
            # IDF 过滤：「显示/经济/发展/企业」这类通用词 IDF 低（<5.6），剔除；未登录专有词取中位数 IDF（视为专有）
            if _idf.get(w, _median) < 5.6:
                continue
            seen.add(w)
        w_h = (h.score / 100.0) * (1.0 + 0.3 * (h.cluster_size - 1))
        for w in seen:
            weight[w] = weight.get(w, 0.0) + w_h * min(1.5, _idf.get(w, _median) / 8.0)   # 越专有权重越高
            count[w] = count.get(w, 0) + 1
    rows = [
        {"word": w, "count": count[w], "heat": round(weight[w], 2)}
        for w in weight if count[w] >= min_count
    ]
    rows.sort(key=lambda r: (-r["heat"], -r["count"]))
    return rows[:top_n]


def annotate_trend(rows: list[dict], out_root: Path, today: str) -> list[dict]:
    """对比上一个有存档的日期，标记 新晋 / 升温 / 持平 / 降温。同时落盘今日榜单。"""
    prev: dict[str, float] = {}
    prev_date = ""
    if out_root.exists():
        for d in sorted((p for p in out_root.iterdir() if p.is_dir() and p.name < today), reverse=True):
            f = d / "hot_keywords.json"
            if f.exists():
                try:
                    prev = {r["word"]: float(r["heat"]) for r in json.loads(f.read_text(encoding="utf-8"))["rows"]}
                    prev_date = d.name
                    break
                except Exception:
                    continue
    for r in rows:
        if not prev:
            r["trend"] = "—"
        elif r["word"] not in prev:
            r["trend"] = "新晋"
        else:
            ratio = r["heat"] / max(prev[r["word"]], 0.01)
            r["trend"] = "升温" if ratio >= 1.25 else "降温" if ratio <= 0.8 else "持平"
        r["prev_date"] = prev_date
    try:
        day_dir = out_root / today
        day_dir.mkdir(parents=True, exist_ok=True)
        (day_dir / "hot_keywords.json").write_text(
            json.dumps({"date": today, "rows": rows}, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception:
        pass
    return rows


def render_hot_keywords_markdown(rows: list[dict]) -> str:
    if not rows:
        return ""
    prev_date = next((r.get("prev_date") for r in rows if r.get("prev_date")), "")
    note = f"（趋势对比：{prev_date}）" if prev_date else "（暂无上一期存档，趋势列为 —）"
    out = ["", f"### 热词热度榜 Top {len(rows)}{note}", "",
           "| 排名 | 热词 | 命中热点数 | 加权热度 | 趋势 |", "| ---: | --- | ---: | ---: | --- |"]
    for i, r in enumerate(rows, 1):
        out.append(f"| {i} | {r['word']} | {r['count']} | {r['heat']} | {r.get('trend', '—')} |")
    return "\n".join(out)


def render_hot_keywords_html(rows: list[dict]) -> str:
    if not rows:
        return ""
    import html as _h
    chips = "".join(
        f"<span class='pill {'ok' if r.get('trend') in ('新晋', '升温') else 'warn' if r.get('trend') == '降温' else 'info'}'>"
        f"{_h.escape(r['word'])} · {r['heat']}{(' ' + r['trend']) if r.get('trend') not in (None, '—') else ''}</span> "
        for r in rows
    )
    return f"<div class='subblock'><h3>热词热度榜</h3><p>{chips}</p></div>"


# ---------------------------------------------------------------- 4. 情绪方向一致率
def bias_consistency(comparisons: list) -> dict:
    """消息面情绪方向（偏积极/偏谨慎）与对应板块当日平均涨跌是否同向。"""
    rows = [c for c in comparisons if c.avg_change_pct is not None and c.news_bias in ("偏积极", "偏谨慎")]
    hit = sum(
        1 for c in rows
        if (c.news_bias == "偏积极" and c.avg_change_pct > 0) or (c.news_bias == "偏谨慎" and c.avg_change_pct < 0)
    )
    n = len(rows)
    return {"hit": hit, "total": n, "rate": round(hit / n * 100.0, 1) if n else None}
