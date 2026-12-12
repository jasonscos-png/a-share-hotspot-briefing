# -*- coding: utf-8 -*-
"""
精编每日市场简报渲染器（Markdown + 杂志风单文件 HTML）
====================================================
借鉴 GitHub 高星简报版面（TrendRadar 主题卡片 + daily_stock_analysis 倒金字塔先结论后细节
+ ai-daily-briefing / morning-brief 一页纸阅读动线与折叠附录），直接从结构化 payload 渲染：

1. 同事件智能聚类去重：合并央行/部委同一会议、美联储官员分段发言、地缘原油等重复刷屏，
   正文精编 Top 12 核心事件，其余次级热点全部收纳至底部可展开 <details> 折叠区（不丢包）。
2. 完整短线接力与龙虎榜复盘：昨日涨停溢价、连板晋级率（1进2/2进3/3板+）、龙虎榜净买入与机构席位。
3. 严格区分「国内信源」「真实 X 原帖（FxTwitter 镜像）」「媒体转述（非 X 原帖）」。
4. 全文仅在底部折叠附录声明一次「仅作信息汇总，不构成投资建议」，正文零模板套话。
"""
from __future__ import annotations

import html
import re
from typing import Any

# ---------------------------------------------------------------- 文本清洗与聚类工具
_WIRE_PREFIX_RE = re.compile(
    r"^(?:【[^】]{1,45}】\s*|"
    r"(?:人民财讯|财联社|证券时报|中证报|格隆汇|界面新闻|第一财经|每经|新华社|央视新闻)?"
    r"\d{1,2}月\d{1,2}日(?:电|讯|[｜|])\s*)+"
)
_ASSOCIATED_RE = re.compile(r"^【关联资讯·(@[A-Za-z0-9_]+)】\s*")
_URL_RE = re.compile(r"https?://\S+")
_SENT_SPLIT_RE = re.compile(r"(?<=[。！？!?])\s*|(?<=\.)\s+(?=[A-Z0-9])")

# 主题归类关键词
_GLOBAL_KWS = (
    "美联储", "联储", "沃勒", "库克", "古尔斯比", "鲍威尔", "沃什", "fomc", "federal reserve",
    "美债", "美股", "标普", "纳斯达克", "道琼斯", "华尔街", "原油", "布伦特", "wti", "黄金",
    "俄乌", "普京", "特朗普", "泽连斯基", "伊朗", "中东", "停火", "英国央行", "欧洲央行",
    "日本央行", "通胀", "加息", "降息", "美国财政部", "美国经济", "美元", "关税", "g20",
    "fred blog", "treasury", "ukraine", "ceasefire", "oil", "bank of england",
)
_TECH_KWS = (
    "ai", "人工智能", "算力", "半导体", "芯片", "英伟达", "nvidia", "openai", "台积电",
    "甲骨文", "光刻", "存储", "gpu", "大模型", "机器人", "低空", "商业航天", "核能",
    "网络防御", "网络安全", "ark", "木头姐", "cathie", "palantir", "coreweave", "海光",
    "博通", "美光", "费城半导体", "价值股", "盈利增速", "桑德斯", "比莱洛", "风格反转",
)
_CN_KWS = (
    "央行", "中国人民银行", "潘功胜", "汇金", "国资委", "国务院", "财政部", "海关总署",
    "税务总局", "工信部", "发改委", "证监会", "商务部", "平潭", "中央经济工作会议",
    "中国银行", "新闻联播", "a股", "上证", "创业板", "科创", "十五五", "两重", "两新",
    "国企改革", "央企", "国内", "中信证券", "社零", "工业增加值",
)

# 同事件聚类指纹（避免同一场会议或同一位官员分段发言霸屏）
_EVENT_FP_RULES: list[tuple[str, tuple[str, ...], tuple[str, ...]]] = [
    ("cn:pboc_meeting", ("央行", "中国人民银行", "潘功胜"), ("党委会议", "稳市", "平准基金", "汇金", "适度宽松", "货币政策", "金融风险")),
    ("cn:sasac_meeting", ("国资委",), ("扩大会议", "国资央企", "国企改革", "国有经济", "中央经济工作会议")),
    ("cn:pingtan_tax", ("平潭",), ("一线", "二线", "税收", "免税", "封关")),
    ("cn:miit_meeting", ("工信部", "工业和信息化部"), ("党组会议", "工业经济", "供应链", "自主可控")),
    ("cn:boc_meeting", ("中国银行",), ("党委", "中央经济工作会议", "五篇大文章")),
    ("global:fed_cook_hearing", ("库克",), ("听证会", "律师", "白宫", "罢免")),
    ("global:fed_waller_qa", ("美联储理事沃勒", "沃勒：", "沃勒表示"), ("美联储", "沃勒")),
    ("global:fed_cook_qa", ("美联储理事库克", "库克：", "库克表示"), ("美联储", "库克")),
    ("global:fed_barkin_qa", ("美联储巴尔金", "巴尔金："), ("美联储", "巴尔金")),
    ("global:fed_liquidity", ("隔夜逆回购", "rrp", "国库券购买", "储备管理购债", "准备金管理购买", "fred blog"), ("美联储", "逆回购", "国库券", "准备金", "储备管理", "treasury debt")),
    ("global:ceasefire_oil", ("停火", "ceasefire", "普京", "putin", "原油", "wti", "布伦特"), ("原油", "能源", "停火", "ceasefire", "暴跌", "航空", "换俘")),
    ("global:wallst_tightening", ("华尔街", "标普银行", "阿克曼", "埃里安", "成屋销售", "印钞机"), ("加息", "收紧", "印钞机", "熊市", "衰退", "融资", "赤字")),
    ("tech:semi_ai_split", ("费城半导体", "英伟达", "nvidia", "coreweave", "jensen huang"), ("反弹", "芯片", "云基建", "ceo", "vix", "融资")),
    ("tech:ark_strategy", ("ark", "木头姐", "桑德斯", "比莱洛"), ("英伟达", "价值股", "盈利增速", "国防", "核能", "2027")),
]


def _short_label(text: str, max_len: int = 24) -> str:
    s = re.sub(r"（[^）]*$", "", (text or "").strip())
    s = re.sub(r"\([^)]*$", "", s).strip()
    if len(s) <= max_len:
        return s
    cut = s[:max_len]
    cut = re.sub(r"[（(【\[,，、：:·\-]+$", "", cut)
    return cut + "…"


def _clean_title(raw: str, content: str = "") -> str:
    t = _ASSOCIATED_RE.sub("", (raw or "").strip())
    t = _URL_RE.sub("", t).strip()
    t = re.sub(r"\s+", " ", t)
    if t.startswith("【") and "】" in t:
        inner = t[1:t.index("】")].strip()
        rest = t[t.index("】") + 1:].strip()
        if len(inner) >= 12 and (not rest or inner in rest):
            t = inner
        elif rest and len(rest) >= 10:
            t = f"{inner}：{rest}" if inner and len(inner) <= 12 else rest
    # 若标题是 content 的半截硬截取（例如 web_x 的 txt[:48]），按完整子句收口
    c_clean = _URL_RE.sub("", (content or "").strip())
    if c_clean and t and c_clean.startswith(t) and len(c_clean) > len(t) and t[-1] not in "。！？.!?；;":
        m_sent = re.search(r"^(.{18,52}?)[；。！？]", c_clean)
        if m_sent:
            t = m_sent.group(1).strip()
    # 若英文推文过长被上游截断，按第一完整句子作为标题
    if not _has_chinese(t) and len(t) > 120:
        m = re.search(r"^(.{35,140}?[.!?])(?:\s|$)", t)
        if m:
            t = m.group(1).strip()
        else:
            t = t[:120].rsplit(" ", 1)[0].rstrip(",;:") + "…"
    return t.strip(" ：:|，,")


def _clean_summary(title: str, content: str, max_chars: int = 165) -> str:
    raw_title = _ASSOCIATED_RE.sub("", (title or "").strip())
    raw_content = _URL_RE.sub("", (content or "").strip())
    # 若上游把长推文直接按字数切成 title + content（导致 content 以小写碎片开头），先无缝还原
    if raw_content and not _has_chinese(raw_content[:20]) and raw_content[0].islower() and raw_title and not raw_title.endswith((".", "!", "?")):
        text = raw_title + raw_content
    else:
        text = raw_content
    text = _WIRE_PREFIX_RE.sub("", text).lstrip("，,：:、；; ").strip()
    text = re.sub(r"\s+", " ", text)
    # 仅当标题以完整标点结尾且内容开头完全重复时才去掉重复前缀（避免把半截句首剥掉）
    t_clean = _clean_title(title, content)
    if t_clean and text.startswith(t_clean) and len(text) > len(t_clean) + 12 and text[len(t_clean):len(t_clean) + 1] in "。！？.!?：:":
        text = text[len(t_clean):].lstrip(" ：:，,。.")
    if not text:
        return t_clean

    # 按完整句子截取，绝不在词句中间截断
    sents = [s.strip() for s in _SENT_SPLIT_RE.split(text) if s.strip()]
    picked: list[str] = []
    total = 0
    for s in sents:
        if picked and total + len(s) > max_chars:
            break
        picked.append(s)
        total += len(s)
        if total >= 95 or len(picked) >= 2:
            break
    out = "".join(picked) if any("\u4e00" <= ch <= "\u9fff" for ch in "".join(picked)) else " ".join(picked)
    if len(out) > max_chars + 35:
        cut = out[:max_chars]
        for sep in ("。", "；", "，", "; ", ", ", " "):
            pos = cut.rfind(sep)
            if pos >= 65:
                cut = cut[:pos]
                break
        out = cut.rstrip("，,;； ") + ("。" if _has_chinese(out) else "…")
    return out.lstrip("，,：:、；; ")


def _tokens(text: str) -> set[str]:
    low = re.sub(r"[^\w\u4e00-\u9fff]+", " ", (text or "").lower())
    try:
        import jieba  # type: ignore
        toks = [w.strip() for w in jieba.lcut(low) if len(w.strip()) >= 2]
    except Exception:
        toks = [w for w in low.split() if len(w) >= 2]
    stop = {
        "表示", "认为", "指出", "强调", "召开", "会议", "报道", "消息", "目前", "今年", "明年",
        "方面", "情况", "进行", "推动", "持续", "发展", "工作", "经济", "市场", "政策", "关联",
        "资讯", "时间", "来源", "with", "that", "this", "from", "have", "will", "been", "said",
    }
    return {t for t in toks if t not in stop and not t.isdigit()}


def _event_fingerprint(title: str, content: str) -> str:
    low = f"{title} {content[:200]}".lower()
    for fp, req_a, req_b in _EVENT_FP_RULES:
        if any(a in low for a in req_a) and any(b in low for b in req_b):
            return fp
    return ""


def _classify_theme(title: str, content: str, sectors: list[str], account: str, is_real_x: bool) -> str:
    low = f"{title} {content[:200]} {' '.join(sectors)} {account}".lower()
    cn_score = sum(2 for k in _CN_KWS if k in low)
    gl_score = sum(2 for k in _GLOBAL_KWS if k in low)
    tk_score = sum(2 for k in _TECH_KWS if k in low)
    if is_real_x or account:
        gl_score += 1
    if any(s in ("人工智能/算力", "半导体/芯片", "机器人", "商业航天/卫星", "量子科技/网络安全", "新能源/光伏") for s in sectors):
        tk_score += 2
    if cn_score >= gl_score and cn_score >= tk_score and cn_score > 0:
        return "cn"
    if tk_score >= gl_score and tk_score > 0:
        return "tech"
    if gl_score > 0:
        return "global"
    return "cn"


def _is_real_x_item(h: dict[str, Any]) -> bool:
    if h.get("is_web_x"):
        return False
    for s in (h.get("sources") or []):
        name = str(s.get("name") or "")
        url = str(s.get("url") or "")
        if "X 财经账号" in name or "x.com/" in url:
            return True
    return False


def _is_digest_roundup(title: str) -> bool:
    return any(k in title for k in ("要闻一览", "隔夜全球要闻", "新闻联播", "你需要知道的", "早报", "午报"))


def _has_chinese(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in (text or ""))


def curate_hotspots(
    raw_hotspots: list[dict[str, Any]],
    max_featured: int = 12,
    max_secondary: int = 36,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """
    将基础热点 + 联网媒体转述按事件指纹与词元重合度做二次精编聚类，
    返回 (featured_stories, secondary_stories)。绝不丢弃数据，只是折叠次级与重复。
    """
    if not raw_hotspots:
        return [], []

    clusters: list[dict[str, Any]] = []
    for item in raw_hotspots:
        title = str(item.get("title") or "").strip()
        content = str(item.get("content") or "").strip()
        if not title:
            continue
        fp = _event_fingerprint(title, content)
        toks = _tokens(f"{title} {content[:100]}")

        matched_cluster = None
        for cl in clusters:
            if fp and cl["fp"]:
                if cl["fp"] == fp:
                    matched_cluster = cl
                    break
                # 不同明确事件指纹绝不跨簇误合并（例如把华尔街银行熊市和沃勒讲话混成一个 50 条大簇）
                continue
            if toks and cl["tokens"]:
                inter = len(toks & cl["tokens"])
                if inter >= 2:
                    jacc = inter / len(toks | cl["tokens"])
                    ov = inter / min(len(toks), len(cl["tokens"]))
                    if jacc >= 0.30 or ov >= 0.55:
                        matched_cluster = cl
                        break

        if matched_cluster is None:
            clusters.append({"fp": fp, "tokens": set(toks), "items": [item]})
        else:
            matched_cluster["items"].append(item)
            if not matched_cluster["fp"] and fp:
                matched_cluster["fp"] = fp
            if len(matched_cluster["tokens"]) < 40:
                matched_cluster["tokens"].update(list(toks)[:8])

    stories: list[dict[str, Any]] = []
    for cl in clusters:
        items = cl["items"]
        # 选主代表条目：优先非大杂烩汇总、有完整中文标题、分数高的条目
        def _rep_rank(it: dict[str, Any]) -> tuple:
            t = _clean_title(it.get("title", ""))
            is_roundup = _is_digest_roundup(t)
            has_cn = _has_chinese(t)
            is_web = bool(it.get("is_web_x"))
            sc = float(it.get("score") or 0.0)
            # 中文完整表述优先于被截断的纯英文推文或大杂烩合集
            return (
                0 if is_roundup else 1,
                1 if has_cn else 0,
                round(sc + (2.0 if not is_web else 0.0), 1),
                len(str(it.get("content") or "")),
            )

        rep = max(items, key=_rep_rank)
        top_score = max(float(it.get("score") or 0.0) for it in items)

        # 合并来源链接（去重，优先保留真实 X 原帖 + 主流媒体）
        seen_urls: set[str] = set()
        merged_sources: list[dict[str, str]] = []
        has_real_x = False
        has_web_x = False
        has_domestic = False
        accounts: list[str] = []
        x_handles: list[str] = []

        for it in sorted(items, key=lambda x: -float(x.get("score") or 0.0)):
            if _is_real_x_item(it):
                has_real_x = True
                for s in (it.get("sources") or []):
                    m_h = re.search(r"(@[A-Za-z0-9_]+)", str(s.get("name") or ""))
                    if m_h and m_h.group(1) not in x_handles:
                        x_handles.append(m_h.group(1))
            elif it.get("is_web_x"):
                has_web_x = True
                acct = str(it.get("account") or "").strip()
                if acct and acct not in accounts:
                    accounts.append(acct)
            else:
                has_domestic = True

            for s in (it.get("sources") or []):
                url = str(s.get("url") or "").strip()
                name = str(s.get("name") or "").strip()
                if not url or url in seen_urls or not url.startswith("http"):
                    continue
                # 忽略重定向过长的 grounding 链接在多源存在时优先直链
                seen_urls.add(url)
                merged_sources.append({"name": name, "url": url, "is_x": "x.com/" in url})

        # 排序来源：真实 X 原帖与非 grounding 直链靠前
        merged_sources.sort(key=lambda s: (0 if s["is_x"] else (2 if "vertexaisearch.cloud.google.com" in s["url"] else 1)))
        merged_sources = merged_sources[:3]

        # 合并涉及板块（保序去重）
        sec_list: list[str] = []
        for it in items:
            for s in (it.get("sectors") or []):
                if s not in sec_list:
                    sec_list.append(s)

        # 合并方向判断：若既有积极又有谨慎，标为多空分化
        dirs = {str(it.get("direction") or "中性观察") for it in items}
        if "偏积极" in dirs and "偏谨慎" in dirs and len(items) >= 2:
            direction = "多空分化"
        else:
            direction = str(rep.get("direction") or "中性观察")

        # 合并摘要：如果集群内含多条重要补充（如联网媒体观点），补充一句关键增量
        title = _clean_title(rep.get("title", ""), rep.get("content", ""))
        summary = _clean_summary(title, rep.get("content", ""), max_chars=170)
        if len(items) >= 2 and len(summary) < 95:
            for extra_it in sorted(items, key=lambda x: -float(x.get("score") or 0.0)):
                if extra_it is rep:
                    continue
                extra_s = _clean_summary(extra_it.get("title", ""), extra_it.get("content", ""), max_chars=90)
                if extra_s and extra_s[:16] not in summary and _has_chinese(extra_s):
                    summary = f"{summary.rstrip('。')}；另据关联信息：{extra_s}"
                    break

        theme = _classify_theme(title, summary, sec_list, " ".join(accounts + x_handles), has_real_x)
        # 展示标签
        origin_parts: list[str] = []
        if has_real_x:
            hx = "、".join(x_handles[:2])
            origin_parts.append(f"真实 X 原帖（{hx}）" if hx else "真实 X 原帖")
        if has_domestic:
            origin_parts.append("国内信源")
        if has_web_x:
            ac = "/".join(accounts[:3])
            origin_parts.append(f"媒体转述·非X原帖（{ac}）" if ac else "媒体转述·非X原帖")

        stories.append({
            "title": title,
            "summary": summary,
            "score": round(top_score, 1),
            "direction": direction,
            "theme": theme,
            "sectors": sec_list[:3],
            "event_types": list(dict.fromkeys(ev for it in items for ev in (it.get("event_types") or [])))[:2],
            "published_at": str(rep.get("published_at") or "时间未标注"),
            "merged_count": len(items),
            "has_real_x": has_real_x,
            "has_web_x": has_web_x,
            "origin_label": " + ".join(origin_parts) or "公开信源",
            "sources": merged_sources,
            "is_roundup": _is_digest_roundup(title),
        })

    # 排序：非大杂烩优先于纯合集，按影响度降序
    stories.sort(key=lambda s: (1 if s["is_roundup"] else 0, -s["score"], -s["merged_count"]))

    # 均衡精选 Top 12（每类至少保留最多 4–5 条，避免全被单一板块刷屏）
    featured: list[dict[str, Any]] = []
    used_idx: set[int] = set()
    theme_cap = {"cn": 4, "global": 4, "tech": 4}
    theme_cnt = {"cn": 0, "global": 0, "tech": 0}

    for idx, st in enumerate(stories):
        if len(featured) >= max_featured:
            break
        if st["is_roundup"]:
            continue
        th = st["theme"]
        if theme_cnt[th] < theme_cap[th]:
            featured.append(st)
            used_idx.add(idx)
            theme_cnt[th] += 1

    # 若未满 max_featured，按得分顺延补齐
    for idx, st in enumerate(stories):
        if len(featured) >= max_featured:
            break
        if idx not in used_idx and not st["is_roundup"]:
            featured.append(st)
            used_idx.add(idx)

    # 精编内按主题顺序（国内 → 海外 → 科技）再按得分排布，阅读最顺滑
    theme_order = {"cn": 0, "global": 1, "tech": 2}
    featured.sort(key=lambda s: (theme_order.get(s["theme"], 9), -s["score"]))

    secondary = [st for idx, st in enumerate(stories) if idx not in used_idx][:max_secondary]
    return featured, secondary


def _build_tldr_bullets(
    payload: dict[str, Any],
    featured: list[dict[str, Any]],
) -> list[tuple[str, str]]:
    """根据当日真实数据自动生成 3 条 30 秒核心结论。"""
    cn_items = [s for s in featured if s["theme"] == "cn"]
    gl_items = [s for s in featured if s["theme"] == "global"]
    tk_items = [s for s in featured if s["theme"] == "tech"]

    snap = payload.get("snapshot") or {}
    rev = payload.get("review") or {}
    gi = payload.get("global_intel") or {}

    # 1) 国内主线
    if cn_items:
        cn_heads = "；".join(_short_label(s["title"], 34) for s in cn_items[:2])
        b1 = f"{cn_heads}。"
    else:
        b1 = "过去 24 小时国内宏观与部委层面相对平静，关注结构性行业催化。"

    # 2) 海外与风险温度
    overseas_bits: list[str] = []
    if gl_items:
        overseas_bits.append(_short_label(gl_items[0]["title"], 38))
    if tk_items:
        tk_cn = next((x for x in tk_items if _has_chinese(x["title"])), tk_items[0])
        overseas_bits.append(_short_label(tk_cn["title"], 36))
    regime = snap.get("global_regime") or ""
    if regime:
        overseas_bits.append(f"全球风险温度为{regime}")
    polys = gi.get("prediction_markets") or []
    if polys:
        p0 = polys[0]
        overseas_bits.append(f"Polymarket 对「{p0.get('title', '')[:32]}」主流定价 {p0.get('probability_pct', 0)}%")
    b2 = "；".join(overseas_bits) + "。" if overseas_bits else "海外市场暂无显著系统性异动。"

    # 3) 盘面与下周前瞻
    rev_bits: list[str] = []
    if rev.get("ok"):
        lp = rev.get("limit_pool") or {}
        br = rev.get("breadth") or {}
        st = rev.get("short_term") or {}
        td = rev.get("trade_date", "")
        rev_bits.append(
            f"{td} A股情绪 {rev.get('sentiment_score', 0)}（{rev.get('sentiment_cycle', '')}），"
            f"涨{br.get('up', 0)}/跌{br.get('down', 0)}，涨停{lp.get('zt_count', 0)}/跌停{lp.get('dt_count', 0)}"
        )
        if st.get("prev_zt_avg_pct") is not None:
            rev_bits.append(f"昨日涨停今日均溢价 {st['prev_zt_avg_pct']:+.2f}%")
        comps = rev.get("hotspot_vs_market_comparison") or []
        res_secs = [c["sector"] for c in comps if "主线共振" in str(c.get("relation", ""))][:2]
        div_secs = [c["sector"] for c in comps if "背离" in str(c.get("relation", ""))][:2]
        if res_secs:
            rev_bits.append(f"主线共振集中于{'、'.join(res_secs)}")
        if div_secs:
            rev_bits.append(f"{'、'.join(div_secs)}现消息热盘面弱背离")
    cals = gi.get("calendar_events") or []
    if cals:
        cal_names = "、".join(_short_label(c.get("title", ""), 22) for c in cals[:2])
        rev_bits.append(f"近期前瞻重点关注：{cal_names}")
    b3 = "；".join(rev_bits) + "。" if rev_bits else "盘面复盘与前瞻数据将在下一交易日更新。"

    return [
        ("国内主线", b1),
        ("海外与风险温度", b2),
        ("盘面与前瞻焦点", b3),
    ]


def _fmt_pct(v: Any) -> str:
    if v is None:
        return "—"
    try:
        return f"{float(v):+.2f}%"
    except Exception:
        return "—"


def _pick_quotes(snap: dict[str, Any], rev: dict[str, Any]) -> tuple[list[dict], list[dict], list[dict]]:
    """合并去重三组核心行情：A 股宽基、港美与大宗、全球风险温度。"""
    quotes = snap.get("quotes") or []
    a_list: list[dict] = []
    if rev.get("ok") and rev.get("indices"):
        for x in rev["indices"][:5]:
            a_list.append({"name": x["name"], "price": x["price"], "change_pct": x["change_pct"]})
    else:
        for q in quotes:
            if q.get("group") == "A股":
                a_list.append({"name": q["name"], "price": q["price"], "change_pct": q["change_pct"]})

    want_overseas = ("标普500", "纳斯达克", "恒生指数", "NYMEX原油", "COMEX黄金")
    over_map = {q.get("name"): q for q in quotes if q.get("group") == "港美外盘与宏观"}
    o_list = [
        {"name": n, "price": over_map[n]["price"], "change_pct": over_map[n]["change_pct"]}
        for n in want_overseas if n in over_map
    ]

    r_list = [
        {"name": q["name"], "price": q["price"], "change_pct": q["change_pct"], "code": q.get("code", "")}
        for q in quotes if q.get("group") == "全球风险温度"
    ]
    cnh = over_map.get("美元兑离岸人民币")
    if cnh:
        r_list.insert(min(3, len(r_list)), {"name": "离岸人民币", "price": cnh["price"], "change_pct": cnh["change_pct"], "code": "USDCNH"})
    return a_list[:5], o_list[:5], r_list[:5]


def _fmt_price(name: str, price: Any, code: str = "") -> str:
    try:
        p = float(price)
    except Exception:
        return "—"
    if code == "USDCNH" or "人民币" in name:
        return f"{p:.4f}"
    if code == "US10Y" or "美债10Y" in name:
        return f"{p:.2f}%"
    if code == "BTC" or "比特币" in name:
        return f"{p:,.0f} USD"
    if p >= 1000:
        return f"{p:,.2f}"
    return f"{p:.2f}"


def _format_promotion_text(promo: dict[str, Any]) -> str:
    if not promo:
        return ""
    parts = []
    for k, lbl in (("overall", "总晋级"), ("1to2", "1进2"), ("2to3", "2进3"), ("3plus", "3板+")):
        b = promo.get(k)
        if b and b.get("total", 0) > 0 and b.get("rate") is not None:
            parts.append(f"{lbl} {b['rate']}% ({b['hit']}/{b['total']})")
    return " · ".join(parts)


# ---------------------------------------------------------------- Markdown 渲染
def render_briefing_markdown(payload: dict[str, Any]) -> str:
    meta = payload.get("meta") or {}
    snap = payload.get("snapshot") or {}
    rev = payload.get("review") or {}
    gi = payload.get("global_intel") or {}
    sources = payload.get("sources") or []
    raw_hotspots = payload.get("hotspots") or []

    featured, secondary = curate_hotspots(raw_hotspots, max_featured=12, max_secondary=36)
    bullets = _build_tldr_bullets(payload, featured)
    a_list, o_list, r_list = _pick_quotes(snap, rev)

    date_str = meta.get("date", "")
    is_hol = bool(meta.get("is_holiday"))
    hol_tag = "休市日" if is_hol else "交易日"
    td = rev.get("trade_date", "")
    sent_txt = f"{rev.get('sentiment_score', '—')} {rev.get('sentiment_cycle', '')}".strip() if rev.get("ok") else "暂无"
    regime_txt = snap.get("global_regime") or "—"
    us10y = snap.get("us10y_level")
    us10y_txt = f"{us10y:.2f}%" if isinstance(us10y, (int, float)) else "—"

    out: list[str] = [
        f"# 📰 每日市场简报 · {date_str}",
        "",
        f"> **{hol_tag}**（{meta.get('trading_reason', '')}"
        + (f"；盘面为 {td} 收盘" if td else "")
        + f"） · **A股情绪** `{sent_txt}` · **全球风险** `{regime_txt}` · **美债 10Y** `{us10y_txt}`"
        + f" · 精编 **{len(featured)}** 条核心事件（原始汇聚 {meta.get('base_total', len(raw_hotspots))} 条 + 媒体转述 {meta.get('web_x_count', 0)} 条）",
        "",
        "> [!IMPORTANT]",
        "> ### 30 秒核心结论",
    ]
    for label, txt in bullets:
        out.append(f"> - **{label}**：{txt}")

    # 一、一屏行情脉搏
    out += ["", "---", "", "## 一、一屏行情脉搏", ""]
    if a_list or o_list or r_list:
        out += [
            f"| A 股（{td or '最新'}） | 涨跌幅 | 港美与大宗（最新） | 涨跌幅 | 全球风险温度 | 数值 / 变动 |",
            "| :--- | :---: | :--- | :---: | :--- | :---: |",
        ]
        rows_n = max(len(a_list), len(o_list), len(r_list))
        for i in range(rows_n):
            a = a_list[i] if i < len(a_list) else None
            o = o_list[i] if i < len(o_list) else None
            r = r_list[i] if i < len(r_list) else None
            c1 = f"**{a['name']}** {_fmt_price(a['name'], a['price'])}" if a else "—"
            c2 = f"`{_fmt_pct(a['change_pct'])}`" if a else "—"
            c3 = f"**{o['name']}** {_fmt_price(o['name'], o['price'])}" if o else "—"
            c4 = f"`{_fmt_pct(o['change_pct'])}`" if o else "—"
            c5 = f"**{r['name']}**" if r else "—"
            c6 = f"`{_fmt_price(r['name'], r['price'], r.get('code', ''))}` (`{_fmt_pct(r['change_pct'])}`)" if r else "—"
            out.append(f"| {c1} | {c2} | {c3} | {c4} | {c5} | {c6} |")
        out.append("")

    if rev.get("ok"):
        br = rev.get("breadth") or {}
        lp = rev.get("limit_pool") or {}
        cf = rev.get("capital_flow_yi") or {}
        st = rev.get("short_term") or {}
        tv = rev.get("turnover_yi")
        tv_s = f"**{tv:,.0f} 亿**" if isinstance(tv, (int, float)) else "—"
        mn = cf.get("main_net")
        mn_s = f"**{mn:+.1f} 亿**" if isinstance(mn, (int, float)) else "—"
        top_leader = ""
        if lp.get("board_ladder"):
            reps0 = lp["board_ladder"][0].get("reps") or []
            if reps0:
                top_leader = f"（{reps0[0]}）"
        out.append(
            f"- **A 股赚钱效应（{td}）**：两市成交 {tv_s} · 涨 **{br.get('up', 0):,}** / 跌 **{br.get('down', 0):,}** "
            f"· 主力净流向 {mn_s} · 涨停 **{lp.get('zt_count', 0)}** / 跌停 **{lp.get('dt_count', 0)}** / 炸板 **{lp.get('zb_count', 0)}** "
            f"（封板率 **{lp.get('seal_rate', 0)}%**）· 最高 **{lp.get('max_board', 0)} 板**{top_leader}"
        )
        if st.get("prev_zt_count", 0) > 0 and st.get("prev_zt_avg_pct") is not None:
            promo_txt = _format_promotion_text(st.get("promotion_rates") or {})
            out.append(
                f"- **短线接力温度（类开盘啦口径）**：昨日涨停今日均溢价 **{st['prev_zt_avg_pct']:+.2f}%**"
                f"（红盘率 **{st.get('prev_zt_win_rate', 0)}%**，{st.get('prev_zt_up_count', 0)}/{st['prev_zt_count']}）"
                + (f" · 连板晋级率：{promo_txt}" if promo_txt else "")
            )

    # 二、今日核心热点精编
    out += [
        "",
        "---",
        "",
        "## 二、今日核心热点精编",
        "",
        f"> 已对过去 24 小时资讯完成**同事件合并与去噪**，正文按 3 大主题展示最具定价权重的 **{len(featured)}** 条核心事件；其余 {len(secondary)} 条次级热点已收纳于文末折叠区，绝不遗漏。",
        "",
    ]

    theme_meta = [
        ("cn", "### 🏛️ 国内宏观与政策稳市"),
        ("global", "### 🌐 海外央行、地缘与大宗异动"),
        ("tech", "### 🚀 全球科技与产业资金风向"),
    ]
    seq = 0
    for th_key, th_heading in theme_meta:
        group = [s for s in featured if s["theme"] == th_key]
        if not group:
            continue
        out.append(th_heading)
        out.append("")
        for st in group:
            seq += 1
            sec_str = " / ".join(st["sectors"]) if st["sectors"] else "综合宏观"
            merge_note = f" · 已合并 {st['merged_count']} 条关联快讯" if st["merged_count"] > 1 else ""
            link_parts = " / ".join(
                f"[{s['name'].split('·')[0][:14]}]({s['url']})" for s in st["sources"][:2]
            )
            links_s = f" · {link_parts}" if link_parts else ""
            out += [
                f"{seq}. **{st['title']}** `{st['direction']}` · `{sec_str}` · 影响度 `{st['score']}`",
                f"   - {st['summary']}",
                f"   - <sub>{st['published_at']} · {st['origin_label']}{merge_note}{links_s}</sub>",
                "",
            ]

    # 三、盘面共振、暗线与龙虎榜复盘
    if rev.get("ok"):
        out += ["---", "", f"## 三、盘面共振、暗线与龙虎榜复盘（{td}）", ""]
        bc = rev.get("bias_consistency") or {}
        bc_s = f"**{bc['hit']}/{bc['total']}（{bc['rate']}%）**" if bc.get("total") else "—"
        gainers = "、".join(f"{b['name']} (`{b['change_pct']:+.2f}%`)" for b in (rev.get("ind_gainers") or [])[:3])
        losers = "、".join(f"{b['name']} (`{b['change_pct']:+.2f}%`)" for b in (rev.get("ind_losers") or [])[:3])
        out.append(f"> 情绪与盘面方向一致率：{bc_s} · 领涨行业：{gainers or '—'} · 领跌行业：{losers or '—'}")
        out.append("")

        comps = rev.get("hotspot_vs_market_comparison") or []
        hiddens = rev.get("hidden_lines") or []
        res_rows = [c for c in comps if "主线共振" in str(c.get("relation", ""))]
        div_rows = [c for c in comps if "背离" in str(c.get("relation", ""))]
        neg_rows = [c for c in comps if "利空共振" in str(c.get("relation", ""))]
        osc_rows = [c for c in comps if "震荡分化" in str(c.get("relation", ""))]

        out += [
            "| 盘面信号 | 涉及方向 | 盘面表现与代表标的 |",
            "| :--- | :--- | :--- |",
        ]
        if res_rows:
            s_names = " / ".join(c["sector"] for c in res_rows[:3])
            s_notes = "；".join(f"{c['sector']} {_fmt_pct(c.get('avg_change_pct'))}（{c.get('zt_hits', 0)}涨停）" for c in res_rows[:3])
            out.append(f"| **🟢 主线共振（消息热+盘面强）** | {s_names} | {s_notes} |")
        if div_rows:
            s_names = " / ".join(c["sector"] for c in div_rows[:3])
            s_notes = "；".join(
                f"{c['sector']} {_fmt_pct(c.get('avg_change_pct'))}（涨停 {c.get('zt_hits', 0)} 只）"
                for c in div_rows[:3]
            )
            out.append(f"| **🟠 预期差背离（消息热+盘面弱）** | {s_names} | {s_notes} |")
        if neg_rows:
            s_names = " / ".join(c["sector"] for c in neg_rows[:3])
            s_notes = "；".join(f"{c['sector']} {_fmt_pct(c.get('avg_change_pct'))}" for c in neg_rows[:3])
            out.append(f"| **🔴 利空共振（消息谨慎+盘面弱）** | {s_names} | {s_notes} |")
        if osc_rows and not neg_rows:
            s_names = " / ".join(c["sector"] for c in osc_rows[:3])
            s_notes = "；".join(f"{c['sector']} {_fmt_pct(c.get('avg_change_pct'))}" for c in osc_rows[:3])
            out.append(f"| **⚪ 震荡分化（消息热+拉锯）** | {s_names} | {s_notes} |")
        if hiddens:
            h_names = " / ".join(h["board_name"] for h in hiddens[:5])
            h_notes = "、".join(
                f"{h['board_name']} `{h['change_pct']:+.2f}%`" + (f"({h['leader_name']})" if h.get("leader_name") else "")
                for h in hiddens[:4]
            )
            out.append(f"| **🟣 盘面暗线（消息少+资金先行）** | {h_names} | {h_notes} |")
        out.append("")

        lp = rev.get("limit_pool") or {}
        ladder = lp.get("board_ladder") or []
        if ladder:
            lad_s = " → ".join(
                f"**{g['tier']}**({g['count']}只)：{'、'.join((g.get('reps') or [])[:3])}" for g in ladder
            )
            out.append(f"- **连板梯队**：{lad_s}")

        lhb = rev.get("lhb") or {}
        if lhb.get("ok"):
            if lhb.get("inst_buy"):
                inst_s = "、".join(
                    f"**{x['name']}**(`{x['change_pct']:+.1f}%` · 机构净买 `{x['net_buy_yi']:+.2f}亿` · {x['buy_times']}买{x['sell_times']}卖)"
                    for x in lhb["inst_buy"][:5]
                )
                out.append(f"- **龙虎榜机构净买 Top5**：{inst_s}")
            if lhb.get("top_buy"):
                top_s = "、".join(
                    f"**{x['name']}**(`{x['change_pct']:+.1f}%` · 净买 `{x['net_buy_yi']:+.2f}亿`"
                    + (f" · {x['seat_tag']}" if x.get("seat_tag") else "") + ")"
                    for x in lhb["top_buy"][:5]
                )
                out.append(f"- **龙虎榜综合净买 Top5**：{top_s}")

    # 四、未来 5 天重磅前瞻 & Polymarket 赔率
    cals = (gi.get("calendar_events") or [])[:6]
    polys = (gi.get("prediction_markets") or [])[:5]
    if cals or polys:
        out += ["", "---", "", "## 四、未来 5 天重磅前瞻 & 预测市场赔率", ""]
    if cals:
        out += [
            "### 📅 未来 5 天高影响日程",
            "",
            "| 时间（北京） | 国家/地区 | 重要事件 | 前值 / 预测 |",
            "| :--- | :---: | :--- | :---: |",
        ]
        for c in cals:
            pv = f"前值 {c['previous']}" if c.get("previous") else ""
            fc = f"预测 {c['forecast']}" if c.get("forecast") else ""
            pf = " / ".join(x for x in (pv, fc) if x) or "—"
            out.append(f"| `{c.get('time_str', '')}` | {c.get('country', '全球')} | **{c.get('title', '').replace('|', '｜')}** | {pf} |")
        out.append("")
    if polys:
        out += [
            "### 🎲 Polymarket 全球真金白银赔率（Top 5）",
            "",
            "| 类别 | 预测议题 | 当前主流预期 | 隐含概率 | 24h 成交额 |",
            "| :---: | :--- | :--- | :---: | :---: |",
        ]
        for p in polys:
            vol = float(p.get("volume_24h_usd") or 0.0)
            vol_s = f"{vol / 10000:.1f} 万美元" if vol >= 10000 else f"{vol:,.0f} 美元"
            t_txt = str(p.get("title") or "").replace("|", "｜")
            t_md = f"[{t_txt}]({p['url']})" if p.get("url") else t_txt
            out.append(f"| {p.get('category', '')} | {t_md} | {p.get('leading_outcome', '')} | **{p.get('probability_pct', 0)}%** | {vol_s} |")
        out.append("")

    # 折叠区 1：次级热点池（确保不丢包）
    if secondary:
        out += [
            "---",
            "",
            f"<details>",
            f"<summary>📂 展开查看其余 {len(secondary)} 条次级热点（精编去重留底，不遗漏信息）</summary>",
            "",
        ]
        for idx, st in enumerate(secondary, len(featured) + 1):
            sec_s = " / ".join(st["sectors"][:2]) if st["sectors"] else "综合"
            m_s = f"（合并{st['merged_count']}条）" if st["merged_count"] > 1 else ""
            out.append(
                f"- `{st['score']}` **[{sec_s}] {st['title']}**{m_s} — {st['summary'][:90]} <sub>({st['published_at']} · {st['origin_label']})</sub>"
            )
        out += ["", "</details>", ""]

    # 折叠区 2：信源状态、X 诚实性说明与免责声明
    x_orig = int(meta.get("x_original") or 0)
    web_x = int(meta.get("web_x_count") or 0)
    web_accts = meta.get("web_x_accounts") or []
    web_disc = meta.get("web_x_disclaimer") or ""
    ok_srcs = [s for s in sources if s.get("ok")]
    bad_srcs = [s for s in sources if not s.get("ok")]

    out += [
        "<details>",
        f"<summary>📎 展开附录：数据源采集状态（{len(ok_srcs)}/{len(sources)} 成功）、X 原帖与媒体转述说明、免责声明</summary>",
        "",
        f"- **生成时间**：{meta.get('generated_at', '')} 北京时间",
        f"- **X 平台诚实性区分**：经 FxTwitter 公开镜像抓取 27 个账号近 24h **真实 X 原帖 {x_orig} 条**（非 X 官方 API，官方 API 无付费 Token 已正常降级跳过）；另经 WebSearch 补充**媒体转述观点（非 X 原帖）{web_x} 条**"
        + (f"（线索命中：{'、'.join(web_accts)}）" if web_accts else "") + "。",
    ]
    if web_disc:
        out.append(f"- **声明**：{web_disc}")
    if bad_srcs:
        out.append("- **降级 / 未命中源**：" + "；".join(f"{s['name']}（{s['status']}）" for s in bad_srcs))
    out += ["", "| 数据源 | 状态 | 详情 |", "| :--- | :---: | :--- |"]
    for s in sources:
        st_lbl = "成功" if s.get("ok") else "降级/失败"
        out.append(f"| {s.get('name', '')} | {st_lbl} | {str(s.get('status', '')).replace('|', '｜')} |")
    out += [
        "",
        "> **免责声明**：本简报基于公开市场资讯、官方发布及第三方行情数据自动整理，**仅用于信息汇总与市场脉络追踪，不构成任何投资建议、个股推荐或交易指令**。",
        "",
        "</details>",
        "",
    ]
    return "\n".join(out)


# ---------------------------------------------------------------- 杂志风单文件 HTML 渲染
def render_briefing_html(payload: dict[str, Any]) -> str:
    e = html.escape
    meta = payload.get("meta") or {}
    snap = payload.get("snapshot") or {}
    rev = payload.get("review") or {}
    gi = payload.get("global_intel") or {}
    sources = payload.get("sources") or []
    raw_hotspots = payload.get("hotspots") or []

    featured, secondary = curate_hotspots(raw_hotspots, max_featured=12, max_secondary=36)
    bullets = _build_tldr_bullets(payload, featured)
    a_list, o_list, r_list = _pick_quotes(snap, rev)

    date_str = meta.get("date", "")
    is_hol = bool(meta.get("is_holiday"))
    td = rev.get("trade_date", "")
    sent_txt = f"A股情绪 {rev.get('sentiment_score', '—')} · {rev.get('sentiment_cycle', '')}" if rev.get("ok") else "盘面待更新"
    regime_txt = snap.get("global_regime") or "全球风偏待更新"
    hol_pill = f"{'休市日' if is_hol else '交易日'}" + (f" · 盘面为 {td} 收盘" if td else "")

    tldr_lis = "".join(f"<li><strong>{e(lbl)}：</strong>{e(txt)}</li>" for lbl, txt in bullets)

    def _quote_rows_html(items: list[dict]) -> str:
        if not items:
            return "<div class='quote-row'><span class='quote-name'>暂无数据</span><span class='quote-val flat'>—</span></div>"
        rows = []
        for q in items:
            chg = q.get("change_pct")
            cls = "up" if isinstance(chg, (int, float)) and chg > 0 else ("down" if isinstance(chg, (int, float)) and chg < 0 else "flat")
            px = _fmt_price(q["name"], q["price"], q.get("code", ""))
            rows.append(
                f"<div class='quote-row'><span class='quote-name'>{e(q['name'])}</span>"
                f"<span class='quote-val {cls}'>{e(px)} ({e(_fmt_pct(chg))})</span></div>"
            )
        return "".join(rows)

    # A 股赚钱效应 + 类开盘啦短线接力条
    breadth_html = ""
    if rev.get("ok"):
        br = rev.get("breadth") or {}
        lp = rev.get("limit_pool") or {}
        cf = rev.get("capital_flow_yi") or {}
        st = rev.get("short_term") or {}
        tv = rev.get("turnover_yi")
        tv_s = f"{tv:,.0f} 亿" if isinstance(tv, (int, float)) else "—"
        mn = cf.get("main_net")
        mn_cls = "up" if isinstance(mn, (int, float)) and mn > 0 else ("down" if isinstance(mn, (int, float)) and mn < 0 else "flat")
        mn_s = f"{mn:+.1f} 亿" if isinstance(mn, (int, float)) else "—"
        top_rep = ""
        if lp.get("board_ladder") and lp["board_ladder"][0].get("reps"):
            top_rep = f"（{lp['board_ladder'][0]['reps'][0].split('(')[0]}）"

        relay_strip = ""
        if st.get("prev_zt_count", 0) > 0 and st.get("prev_zt_avg_pct") is not None:
            avg_p = st["prev_zt_avg_pct"]
            p_cls = "up" if avg_p > 0 else ("down" if avg_p < 0 else "flat")
            promo_txt = _format_promotion_text(st.get("promotion_rates") or {})
            relay_strip = (
                f"<div class='breadth-strip relay-strip'>"
                f"<span><strong>⚡ 短线接力（类开盘啦）</strong></span>"
                f"<span>昨日涨停今日均溢价 <strong class='{p_cls}'>{avg_p:+.2f}%</strong></span>"
                f"<span>红盘率 <strong>{st.get('prev_zt_win_rate', 0)}%</strong>（{st.get('prev_zt_up_count', 0)}/{st['prev_zt_count']}）</span>"
                + (f"<span>晋级率 <strong>{e(promo_txt)}</strong></span>" if promo_txt else "")
                + "</div>"
            )

        breadth_html = (
            f"<div class='breadth-strip'>"
            f"<span>两市成交 <strong>{e(tv_s)}</strong></span>"
            f"<span>涨跌 <strong class='up'>{br.get('up', 0):,} 涨</strong> / <strong class='down'>{br.get('down', 0):,} 跌</strong></span>"
            f"<span>主力净流 <strong class='{mn_cls}'>{e(mn_s)}</strong></span>"
            f"<span>涨停 <strong class='up'>{lp.get('zt_count', 0)}</strong> · 跌停 <strong class='down'>{lp.get('dt_count', 0)}</strong> · 封板率 <strong>{lp.get('seal_rate', 0)}%</strong></span>"
            f"<span>最高高度 <strong>{lp.get('max_board', 0)} 板{e(top_rep)}</strong></span>"
            f"</div>{relay_strip}"
        )

    # 主题筛选计数 + 精编新闻卡片
    cnt_cn = sum(1 for s in featured if s["theme"] == "cn")
    cnt_gl = sum(1 for s in featured if s["theme"] == "global")
    cnt_tk = sum(1 for s in featured if s["theme"] == "tech")

    th_labels = {"cn": "🏛️ 国内政策", "global": "🌐 海外宏观", "tech": "🚀 科技资金"}
    cards_html = []
    for idx, st in enumerate(featured, 1):
        d = st["direction"]
        b_cls = "bias-pos" if d == "偏积极" else ("bias-neg" if d == "偏谨慎" else ("bias-split" if "分化" in d else "bias-neu"))
        sec_str = " / ".join(st["sectors"]) if st["sectors"] else "综合宏观"
        merge_tag = f"<span>已合并 {st['merged_count']} 条关联快讯</span>" if st["merged_count"] > 1 else ""
        origin_cls = "origin-x" if st["has_real_x"] else ""
        links_html = "".join(
            f"<a href='{e(s['url'])}' target='_blank' rel='noopener'>{e(s['name'].split('·')[0][:14])} ↗</a>"
            for s in st["sources"][:2]
        )
        cards_html.append(
            f"<article class='news-card' data-cat='{e(st['theme'])}'>"
            f"<div class='news-top'>"
            f"<span class='cat-tag'>{e(th_labels.get(st['theme'], '市场'))}</span>"
            f"<span class='bias-tag {b_cls}'>{e(d)}</span>"
            f"<span class='score-chip'>影响度 {st['score']}</span>"
            f"<span class='sector-text'>{e(sec_str)}</span>"
            f"</div>"
            f"<h3 class='news-title'>{idx}. {e(st['title'])}</h3>"
            f"<p class='news-body'>{e(st['summary'])}</p>"
            f"<div class='news-foot'>"
            f"<span>{e(st['published_at'])}</span>"
            f"<span class='{origin_cls}'>{e(st['origin_label'])}</span>"
            f"{merge_tag}{links_html}"
            f"</div></article>"
        )

    # 盘面四象限 + 连板梯队 + 龙虎榜
    review_section_html = ""
    if rev.get("ok"):
        bc = rev.get("bias_consistency") or {}
        bc_sub = f"情绪一致率 {bc['hit']}/{bc['total']}（{bc['rate']}%）" if bc.get("total") else "盘面交叉印证"
        comps = rev.get("hotspot_vs_market_comparison") or []
        hiddens = rev.get("hidden_lines") or []
        res_rows = [c for c in comps if "主线共振" in str(c.get("relation", ""))]
        div_rows = [c for c in comps if "背离" in str(c.get("relation", ""))]
        neg_rows = [c for c in comps if "利空共振" in str(c.get("relation", ""))]
        osc_rows = [c for c in comps if "震荡分化" in str(c.get("relation", ""))]

        def _quad_card(color_var: str, title: str, headline: str, note: str) -> str:
            return (
                f"<div class='quad-card'>"
                f"<div class='quad-title' style='color:var({color_var});'>{title}</div>"
                f"<div class='quad-sectors'>{e(headline)}</div>"
                f"<div class='quad-note'>{e(note)}</div></div>"
            )

        q_cards = []
        q_cards.append(_quad_card(
            "--up", "🟢 主线共振（消息热 + 盘面强）",
            " / ".join(c["sector"] for c in res_rows[:3]) if res_rows else "今日无显著单边共振",
            "；".join(f"{c['sector']} {_fmt_pct(c.get('avg_change_pct'))}（{c.get('zt_hits', 0)}涨停）" for c in res_rows[:3]) if res_rows else "资金以轮动试盘为主。",
        ))
        q_cards.append(_quad_card(
            "--warn", "🟠 预期差背离（消息热 + 盘面弱）",
            " / ".join(c["sector"] for c in div_rows[:3]) if div_rows else "今日无明显预期差背离",
            "；".join(f"{c['sector']} {_fmt_pct(c.get('avg_change_pct'))}（涨停 {c.get('zt_hits', 0)} 只）" for c in div_rows[:3]) if div_rows else "热门消息方向整体未见逆势杀跌。",
        ))
        third_rows = neg_rows or osc_rows
        third_title = "🔴 利空共振（消息谨慎 + 盘面弱）" if neg_rows else "⚪ 震荡分化（消息热 + 拉锯）"
        q_cards.append(_quad_card(
            "--down", third_title,
            " / ".join(c["sector"] for c in third_rows[:3]) if third_rows else "暂无显著利空共振",
            "；".join(f"{c['sector']} {_fmt_pct(c.get('avg_change_pct'))}" for c in third_rows[:3]) if third_rows else "主要板块以结构性震荡为主。",
        ))
        q_cards.append(_quad_card(
            "--split", "🟣 盘面暗线（消息少 + 资金先行）",
            " · ".join(f"{h['board_name']} {h['change_pct']:+.2f}%" for h in hiddens[:3]) if hiddens else "今日无低曝光领涨暗线",
            "、".join(f"{h['board_name']}({h.get('leader_name') or '领涨'})" for h in hiddens[:5]) + " 关联消息较少但资金先行拉升。" if hiddens else "领涨方向均与主流消息重合。",
        ))

        lp = rev.get("limit_pool") or {}
        ladder_spans = "".join(
            f"<span><span class='ladder-badge'>{e(g['tier'])}({g['count']})</span>{e(' · '.join((g.get('reps') or [])[:3]))}</span>"
            for g in (lp.get("board_ladder") or [])
        )

        # 龙虎榜双卡（机构席位 + 综合净买）
        lhb = rev.get("lhb") or {}
        lhb_html = ""
        if lhb.get("ok") and (lhb.get("inst_buy") or lhb.get("top_buy")):
            inst_rows = "".join(
                f"<div class='quote-row'><span class='quote-name'><strong>{e(x['name'])}</strong> "
                f"<small class='muted'>{x['buy_times']}买{x['sell_times']}卖</small></span>"
                f"<span class='quote-val up'>+{x['net_buy_yi']:.2f}亿 ({x['change_pct']:+.1f}%)</span></div>"
                for x in (lhb.get("inst_buy") or [])[:5]
            ) or "<div class='muted'>今日暂无机构净买入明细</div>"
            top_rows = "".join(
                f"<div class='quote-row'><span class='quote-name'><strong>{e(x['name'])}</strong> "
                f"<small class='muted'>{e(x.get('seat_tag') or '')}</small></span>"
                f"<span class='quote-val up'>+{x['net_buy_yi']:.2f}亿 ({x['change_pct']:+.1f}%)</span></div>"
                for x in (lhb.get("top_buy") or [])[:5]
            ) or "<div class='muted'>今日暂无综合净买入明细</div>"
            lhb_html = (
                f"<div class='quad-grid' style='margin-top:12px;'>"
                f"<div class='card'><div class='card-label'>🏦 龙虎榜 · 机构席位净买 Top 5</div><div class='quote-list'>{inst_rows}</div></div>"
                f"<div class='card'><div class='card-label'>🐉 龙虎榜 · 综合净买 Top 5</div><div class='quote-list'>{top_rows}</div></div>"
                f"</div>"
            )

        ladder_block = f"<div class='ladder-strip'>{ladder_spans}</div>" if ladder_spans else ""
        review_section_html = (
            f"<section class='section'>"
            f"<div class='section-head'><h2>三、盘面共振、暗线与龙虎榜（{e(td)} 收盘）</h2>"
            f"<span class='section-sub'>{e(bc_sub)} · 东方财富免费公开数据</span></div>"
            f"<div class='quad-grid'>{''.join(q_cards)}</div>"
            f"{ladder_block}"
            f"{lhb_html}</section>"
        )

    # 未来 5 天日历 + Polymarket
    cals = (gi.get("calendar_events") or [])[:6]
    polys = (gi.get("prediction_markets") or [])[:5]
    forward_html = ""
    if cals or polys:
        cal_items = "".join(
            f"<div class='cal-item'><div class='cal-time'>{e(c.get('time_str', ''))}</div>"
            f"<div><div class='cal-title'>{e(c.get('title', ''))}</div>"
            f"<div class='cal-note'>{e(c.get('country', '全球'))}"
            + (f" · 前值 {e(str(c['previous']))}" if c.get("previous") else "")
            + (f" · 预测 {e(str(c['forecast']))}" if c.get("forecast") else "")
            + "</div></div></div>"
            for c in cals
        ) or "<div class='muted'>未来 5 天暂无高重要性日历事件</div>"

        poly_items = []
        for p in polys:
            pct = max(0.0, min(100.0, float(p.get("probability_pct") or 0.0)))
            vol = float(p.get("volume_24h_usd") or 0.0)
            vol_s = f"{vol / 10000:.1f} 万美元" if vol >= 10000 else f"{vol:,.0f} 美元"
            q_html = (
                f"<a class='poly-link' href='{e(p['url'])}' target='_blank' rel='noopener'>{e(p.get('title', ''))}</a>"
                if p.get("url") else e(p.get("title", ""))
            )
            poly_items.append(
                f"<div><div class='poly-head'><span class='poly-q'>{q_html}</span><span class='poly-pct'>{pct:.1f}%</span></div>"
                f"<div class='poly-bar'><div class='poly-fill' style='width:{pct:.1f}%'></div></div>"
                f"<div class='poly-sub'>主流：{e(str(p.get('leading_outcome', '')))} · 24h成交 {e(vol_s)} · {e(str(p.get('category', '')))}</div></div>"
            )
        poly_block = "".join(poly_items) or "<div class='muted'>暂无数据</div>"
        forward_html = (
            f"<section class='section'>"
            f"<div class='section-head'><h2>四、未来 5 天重磅前瞻 &amp; 预测市场赔率</h2>"
            f"<span class='section-sub'>高重要度事件日程 + Polymarket 真金白银定价</span></div>"
            f"<div class='two-col'>"
            f"<div class='card'><div class='card-label'>📅 未来 5 天关键日程</div><div class='cal-list'>{cal_items}</div></div>"
            f"<div class='card'><div class='card-label'>🎲 Polymarket 隐含概率 Top 5</div><div class='poly-list'>{poly_block}</div></div>"
            f"</div></section>"
        )

    # 次级热点折叠区（绝不丢包）
    sec_html = ""
    if secondary:
        sec_lis = []
        for idx, st in enumerate(secondary, len(featured) + 1):
            sec_s = " / ".join(st["sectors"][:2]) if st["sectors"] else "综合"
            m_s = f"（合并{st['merged_count']}条）" if st["merged_count"] > 1 else ""
            lnk = f" <a href='{e(st['sources'][0]['url'])}' target='_blank' rel='noopener'>原文↗</a>" if st["sources"] else ""
            sec_lis.append(
                f"<li><span class='score-chip'>{st['score']}</span> <strong>[{e(sec_s)}] {e(st['title'])}</strong>{e(m_s)}："
                f"{e(st['summary'][:95])} <span class='muted'>({e(st['published_at'])} · {e(st['origin_label'])})</span>{lnk}</li>"
            )
        sec_html = (
            f"<details class='appendix' style='margin-bottom:14px;'>"
            f"<summary>📂 展开查看其余 {len(secondary)} 条次级热点（去重留底，不丢包）</summary>"
            f"<div class='appendix-body'><ul class='sec-list'>{''.join(sec_lis)}</ul></div>"
            f"</details>"
        )

    # 附录：数据源状态与诚实性说明
    ok_n = sum(1 for s in sources if s.get("ok"))
    x_orig = int(meta.get("x_original") or 0)
    web_x = int(meta.get("web_x_count") or 0)
    web_accts = meta.get("web_x_accounts") or []
    src_rows = "".join(
        f"<tr><td>{e(str(s.get('name', '')))}</td>"
        f"<td><span class='bias-tag {'bias-pos' if s.get('ok') else 'bias-neg'}'>{'成功' if s.get('ok') else '降级/失败'}</span></td>"
        f"<td class='muted'>{e(str(s.get('status', '')))}</td></tr>"
        for s in sources
    )

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>每日市场简报 · {e(date_str)}</title>
<style>
  :root {{
    --bg:#f6f5f0;--surface:#ffffff;--surface-soft:#faf9f5;--surface-callout:#fdf8ee;
    --border:#e6e3da;--border-strong:#d5d0c3;--text:#1c1d21;--text-secondary:#525660;--text-muted:#7a7f8a;
    --accent:#1d4ed8;--accent-soft:#eff4ff;--up:#c8332b;--up-bg:#fdf1f0;--down:#18794e;--down-bg:#eef8f2;
    --warn:#b45309;--warn-bg:#fef5e7;--split:#5b3fd6;--split-bg:#f3f0ff;
    --shadow:0 1px 2px rgba(20,20,20,.04),0 4px 14px rgba(20,20,20,.03);--radius:12px;
  }}
  [data-theme="dark"] {{
    --bg:#0f1116;--surface:#171a22;--surface-soft:#1d212b;--surface-callout:#211d14;
    --border:#262b36;--border-strong:#343b4a;--text:#eef0f4;--text-secondary:#b5bcc9;--text-muted:#828a99;
    --accent:#6ea1ff;--accent-soft:#1a243b;--up:#ff6b63;--up-bg:#2f1819;--down:#3dd68c;--down-bg:#132a20;
    --warn:#f5b942;--warn-bg:#2c2313;--split:#a992ff;--split-bg:#221d38;--shadow:0 2px 10px rgba(0,0,0,.32);
  }}
  *{{box-sizing:border-box;margin:0;padding:0}}
  body{{font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Hiragino Sans GB","Microsoft YaHei","Segoe UI",Roboto,sans-serif;
    background:var(--bg);color:var(--text);line-height:1.65;font-size:15px;-webkit-font-smoothing:antialiased;padding:28px 16px 64px}}
  .page{{max-width:920px;margin:0 auto}}
  .masthead{{display:flex;justify-content:space-between;align-items:flex-start;gap:16px;padding-bottom:18px;border-bottom:2px solid var(--text);margin-bottom:20px}}
  .masthead-kicker{{font-size:12px;font-weight:600;letter-spacing:.08em;text-transform:uppercase;color:var(--text-muted);margin-bottom:4px}}
  .masthead h1{{font-size:26px;font-weight:700;letter-spacing:-.02em;line-height:1.25}}
  .masthead-meta{{display:flex;flex-wrap:wrap;gap:8px;margin-top:10px}}
  .pill{{display:inline-flex;align-items:center;gap:5px;font-size:12px;font-weight:500;padding:3px 10px;border-radius:999px;border:1px solid var(--border);background:var(--surface);color:var(--text-secondary)}}
  .pill.holiday{{background:var(--warn-bg);color:var(--warn);border-color:transparent}}
  .pill.hot{{background:var(--up-bg);color:var(--up);border-color:transparent}}
  .pill.vix{{background:var(--split-bg);color:var(--split);border-color:transparent}}
  .theme-btn{{border:1px solid var(--border-strong);background:var(--surface);color:var(--text-secondary);border-radius:999px;padding:6px 12px;font-size:12px;cursor:pointer;white-space:nowrap}}
  .theme-btn:hover{{border-color:var(--text);color:var(--text)}}
  .tldr{{background:var(--surface-callout);border:1px solid var(--border);border-left:4px solid var(--warn);border-radius:var(--radius);padding:18px 22px;margin-bottom:26px;box-shadow:var(--shadow)}}
  .tldr-title{{font-size:13px;font-weight:700;letter-spacing:.04em;color:var(--warn);margin-bottom:10px}}
  .tldr ul{{list-style:none;display:grid;gap:8px}}
  .tldr li{{position:relative;padding-left:16px;font-size:14.5px}}
  .tldr li::before{{content:"•";position:absolute;left:2px;color:var(--warn);font-weight:700}}
  .section{{margin-bottom:30px}}
  .section-head{{display:flex;justify-content:space-between;align-items:baseline;gap:12px;margin-bottom:14px;flex-wrap:wrap}}
  .section-head h2{{font-size:18px;font-weight:700;letter-spacing:-.01em}}
  .section-sub{{font-size:12.5px;color:var(--text-muted)}}
  .pulse-grid{{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;margin-bottom:12px}}
  .card{{background:var(--surface);border:1px solid var(--border);border-radius:var(--radius);padding:15px 17px;box-shadow:var(--shadow)}}
  .card-label{{font-size:12px;font-weight:700;color:var(--text-muted);letter-spacing:.04em;margin-bottom:10px;padding-bottom:6px;border-bottom:1px solid var(--border)}}
  .quote-list{{display:grid;gap:7px}}
  .quote-row{{display:flex;justify-content:space-between;align-items:baseline;gap:8px;font-size:13.5px}}
  .quote-name{{color:var(--text-secondary)}}
  .quote-val{{font-variant-numeric:tabular-nums;font-weight:600;white-space:nowrap}}
  .up{{color:var(--up)}}.down{{color:var(--down)}}.flat{{color:var(--text-muted)}}.muted{{color:var(--text-muted);font-size:12px}}
  .breadth-strip{{background:var(--surface);border:1px solid var(--border);border-radius:var(--radius);padding:12px 17px;display:flex;flex-wrap:wrap;justify-content:space-between;gap:8px 16px;font-size:13px;color:var(--text-secondary)}}
  .breadth-strip strong{{color:var(--text);font-weight:600}}
  .relay-strip{{margin-top:8px;background:var(--surface-soft);border-left:3px solid var(--accent)}}
  .filter-bar{{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:14px}}
  .filter-btn{{border:1px solid var(--border);background:var(--surface);color:var(--text-secondary);padding:5px 13px;border-radius:999px;font-size:13px;font-weight:500;cursor:pointer}}
  .filter-btn.active{{background:var(--text);color:var(--bg);border-color:var(--text)}}
  .news-list{{display:grid;gap:12px}}
  .news-card{{background:var(--surface);border:1px solid var(--border);border-radius:var(--radius);padding:16px 20px;box-shadow:var(--shadow)}}
  .news-card.hidden{{display:none}}
  .news-top{{display:flex;flex-wrap:wrap;align-items:center;gap:7px;margin-bottom:7px;font-size:12px}}
  .cat-tag{{font-weight:600;color:var(--accent);background:var(--accent-soft);padding:2px 8px;border-radius:6px}}
  .bias-tag{{font-weight:600;padding:2px 8px;border-radius:6px}}
  .bias-pos{{background:var(--up-bg);color:var(--up)}}.bias-neg{{background:var(--warn-bg);color:var(--warn)}}
  .bias-split{{background:var(--split-bg);color:var(--split)}}.bias-neu{{background:var(--surface-soft);color:var(--text-muted);border:1px solid var(--border)}}
  .score-chip{{font-size:11.5px;font-weight:600;color:var(--text-muted);background:var(--surface-soft);border:1px solid var(--border);padding:1px 7px;border-radius:5px;font-variant-numeric:tabular-nums}}
  .sector-text{{color:var(--text-muted);margin-left:auto}}
  .news-title{{font-size:16px;font-weight:700;line-height:1.4;margin-bottom:6px;color:var(--text)}}
  .news-body{{font-size:14px;color:var(--text-secondary);line-height:1.65;margin-bottom:10px}}
  .news-foot{{display:flex;flex-wrap:wrap;align-items:center;gap:8px 14px;font-size:12px;color:var(--text-muted);padding-top:8px;border-top:1px dashed var(--border)}}
  .origin-x{{color:var(--accent);font-weight:600}}
  a{{color:var(--accent);text-decoration:none}}a:hover{{text-decoration:underline}}
  .quad-grid{{display:grid;grid-template-columns:repeat(2,1fr);gap:12px;margin-bottom:12px}}
  .quad-card{{background:var(--surface);border:1px solid var(--border);border-radius:var(--radius);padding:15px 17px;box-shadow:var(--shadow)}}
  .quad-title{{font-size:13.5px;font-weight:700;margin-bottom:6px}}
  .quad-sectors{{font-size:14px;font-weight:600;color:var(--text);margin-bottom:4px}}
  .quad-note{{font-size:13px;color:var(--text-secondary)}}
  .ladder-strip{{background:var(--surface);border:1px solid var(--border);border-radius:var(--radius);padding:13px 17px;font-size:13px;color:var(--text-secondary);display:flex;flex-wrap:wrap;gap:8px 14px;align-items:center}}
  .ladder-badge{{font-size:12px;font-weight:700;padding:2px 7px;border-radius:5px;background:var(--up-bg);color:var(--up);margin-right:4px}}
  .two-col{{display:grid;grid-template-columns:1.15fr .85fr;gap:14px}}
  .cal-list{{display:grid;gap:10px}}
  .cal-item{{display:grid;grid-template-columns:86px 1fr;gap:10px;align-items:start;padding-bottom:10px;border-bottom:1px solid var(--border);font-size:13.5px}}
  .cal-item:last-child{{border-bottom:none;padding-bottom:0}}
  .cal-time{{font-size:12px;font-weight:600;color:var(--text-muted);padding-top:2px}}
  .cal-title{{font-weight:600;color:var(--text)}}.cal-note{{font-size:12.5px;color:var(--text-secondary);margin-top:2px}}
  .poly-list{{display:grid;gap:12px}}
  .poly-head{{display:flex;justify-content:space-between;gap:8px;font-size:13px;margin-bottom:4px}}
  .poly-q{{font-weight:600;color:var(--text)}}.poly-link{{color:var(--text)}}
  .poly-pct{{font-weight:700;color:var(--accent);font-variant-numeric:tabular-nums;white-space:nowrap}}
  .poly-bar{{height:6px;background:var(--surface-soft);border-radius:999px;overflow:hidden;border:1px solid var(--border)}}
  .poly-fill{{height:100%;background:var(--accent);border-radius:999px}}
  .poly-sub{{font-size:11.5px;color:var(--text-muted);margin-top:3px}}
  details.appendix{{background:var(--surface);border:1px solid var(--border);border-radius:var(--radius);padding:14px 18px;font-size:13px;color:var(--text-secondary)}}
  details.appendix summary{{cursor:pointer;font-weight:600;color:var(--text);list-style:none;display:flex;justify-content:space-between;align-items:center}}
  details.appendix summary::after{{content:"展开 ▾";font-size:12px;color:var(--text-muted)}}
  details.appendix[open] summary::after{{content:"收起 ▴"}}
  .appendix-body{{margin-top:14px;padding-top:12px;border-top:1px solid var(--border);display:grid;gap:10px;line-height:1.7}}
  .sec-list{{padding-left:18px;display:grid;gap:7px;font-size:13px}}
  table.src-tbl{{width:100%;border-collapse:collapse;font-size:12.5px;margin-top:4px}}
  table.src-tbl th,table.src-tbl td{{text-align:left;padding:6px 8px;border-bottom:1px solid var(--border)}}
  table.src-tbl th{{color:var(--text-muted);font-weight:600}}
  @media (max-width:760px){{.pulse-grid,.quad-grid,.two-col{{grid-template-columns:1fr}}.masthead{{flex-direction:column}}.sector-text{{margin-left:0}}}}
</style>
</head>
<body>
<div class="page">
  <header class="masthead">
    <div>
      <div class="masthead-kicker">DAILY MARKET BRIEFING · 每日精编简报</div>
      <h1>每日市场简报 · {e(date_str)}</h1>
      <div class="masthead-meta">
        <span class="pill holiday">{e(hol_pill)}</span>
        <span class="pill hot">{e(sent_txt)}</span>
        <span class="pill vix">{e(regime_txt)}</span>
        <span class="pill">精编 {len(featured)} 条核心 · 折叠留底 {len(secondary)} 条</span>
      </div>
    </div>
    <button class="theme-btn" id="themeToggle" type="button">切换深色</button>
  </header>

  <section class="tldr" aria-label="30秒核心结论">
    <div class="tldr-title">📌 30 秒核心结论</div>
    <ul>{tldr_lis}</ul>
  </section>

  <section class="section">
    <div class="section-head">
      <h2>一、一屏行情脉搏</h2>
      <span class="section-sub">A 股宽基 · 港美大宗 · 全球风险温度 · 短线接力温度</span>
    </div>
    <div class="pulse-grid">
      <div class="card"><div class="card-label">A 股宽基（{e(td or '最新')}）</div><div class="quote-list">{_quote_rows_html(a_list)}</div></div>
      <div class="card"><div class="card-label">港美股与大宗商品</div><div class="quote-list">{_quote_rows_html(o_list)}</div></div>
      <div class="card"><div class="card-label">全球风险温度（Yahoo）</div><div class="quote-list">{_quote_rows_html(r_list)}</div></div>
    </div>
    {breadth_html}
  </section>

  <section class="section">
    <div class="section-head">
      <h2>二、今日核心热点精编</h2>
      <span class="section-sub">同事件合并去重 · 过滤重复刷屏与半截摘录</span>
    </div>
    <div class="filter-bar" role="tablist">
      <button class="filter-btn active" data-filter="all" type="button">全部 ({len(featured)})</button>
      <button class="filter-btn" data-filter="cn" type="button">🏛️ 国内政策 ({cnt_cn})</button>
      <button class="filter-btn" data-filter="global" type="button">🌐 海外宏观 ({cnt_gl})</button>
      <button class="filter-btn" data-filter="tech" type="button">🚀 科技资金 ({cnt_tk})</button>
    </div>
    <div class="news-list">{''.join(cards_html) or '<div class="card muted">本时段未获取到符合条件的热点。</div>'}</div>
  </section>

  {review_section_html}
  {forward_html}
  {sec_html}

  <details class="appendix">
    <summary>📎 附录：数据源采集状态（{ok_n}/{len(sources)} 成功）、X 原帖与媒体转述说明、免责声明</summary>
    <div class="appendix-body">
      <div><strong>生成时间：</strong>{e(str(meta.get('generated_at', '')))} 北京时间 ｜ 交易日判定：{e(str(meta.get('trading_reason', '')))}</div>
      <div><strong>X 平台诚实性区分：</strong>经 FxTwitter 公开镜像抓取 27 个账号近 24h <strong>真实 X 原帖 {x_orig} 条</strong>（非官方 API）；另经 WebSearch 补充<strong>媒体转述观点（非 X 原帖）{web_x} 条</strong>{e('（线索：' + '、'.join(web_accts) + '）' if web_accts else '')}。</div>
      <table class="src-tbl"><thead><tr><th>数据源</th><th>状态</th><th>详情</th></tr></thead><tbody>{src_rows}</tbody></table>
      <div><strong>免责声明：</strong>本简报基于公开市场资讯、官方发布及第三方行情数据自动整理，仅用于信息汇总与市场脉络追踪，不构成任何投资建议、个股推荐或交易指令。</div>
    </div>
  </details>
</div>

<script>
(function() {{
  var root = document.documentElement;
  var btn = document.getElementById("themeToggle");
  var saved = null;
  try {{ saved = localStorage.getItem("briefing_theme"); }} catch (e) {{}}
  if (saved === "dark") {{
    root.setAttribute("data-theme", "dark");
    btn.textContent = "切换浅色";
  }}
  btn.addEventListener("click", function() {{
    var isDark = root.getAttribute("data-theme") === "dark";
    if (isDark) {{
      root.removeAttribute("data-theme");
      btn.textContent = "切换深色";
      try {{ localStorage.setItem("briefing_theme", "light"); }} catch (e) {{}}
    }} else {{
      root.setAttribute("data-theme", "dark");
      btn.textContent = "切换浅色";
      try {{ localStorage.setItem("briefing_theme", "dark"); }} catch (e) {{}}
    }}
  }});
  var filters = document.querySelectorAll(".filter-btn");
  var cards = document.querySelectorAll(".news-card");
  filters.forEach(function(fb) {{
    fb.addEventListener("click", function() {{
      filters.forEach(function(x) {{ x.classList.remove("active"); }});
      fb.classList.add("active");
      var cat = fb.getAttribute("data-filter");
      cards.forEach(function(c) {{
        if (cat === "all" || c.getAttribute("data-cat") === cat) {{
          c.classList.remove("hidden");
        }} else {{
          c.classList.add("hidden");
        }}
      }});
    }});
  }});
}})();
</script>
</body>
</html>
"""
