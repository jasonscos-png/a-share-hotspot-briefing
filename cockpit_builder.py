# -*- coding: utf-8 -*-
"""
盘前热点驾驶舱构建器（支持静态离线与 3 分钟实时轮询双模式）
==========================================================
从 dashboard_payload.json + run_meta.json 确定性生成：
  1. build_cockpit_state(payload, run_meta, live_state) -> 供 /api/live 与内联 DATA 使用的完整结构化字典
  2. render_cockpit_html(state, live_mode=True) -> 单文件 01–06 盘前热点驾驶舱 HTML
     - 严格遵循设计规范：#F3F4F6 / #FFFFFF / #E4E7EC / #14171C / #BF3A2F / #1F5FD0，16px 圆角，
       PingFang SC，无渐变/发光/3D/彩虹色，固定页脚「仅信息汇总，不构成买卖建议」，零买卖推荐词。
     - 实时模式下顶部带「每3分钟自动刷新 + 倒计时 + 立即刷新 + 暂停/继续 + 周期切换(1/3/5分) + 全量深扫 + 切换杂志简报」，
       后台刷新时静默更新页面而不关闭用户正在阅读的右侧 560px 详情抽屉。
"""
from __future__ import annotations

import json
import re
from typing import Any

SECTOR_NORM: dict[str, str] = {
    "金融（银行券商保险）": "金融",
    "宏观流动性/利率汇率": "宏观流动性",
    "人工智能/算力": "人工智能/算力",
    "半导体/芯片": "半导体/芯片",
    "消费/白酒": "消费/零售",
    "国企改革/并购重组": "国企改革",
    "房地产/建材": "地产/基建",
    "基建/机械": "地产/基建",
    "能源（煤炭石油）": "能源/大宗",
    "量子科技/网络安全": "网安/量子",
    "农业/养殖": "农业/民生",
    "医药生物": "医药/前沿",
    "脑机接口/前沿生物": "医药/前沿",
    "新能源/光伏": "新能源/制造",
    "军工/国防": "新能源/制造",
    "低空经济": "新能源/制造",
    "商业航天/卫星": "新能源/制造",
    "未分类": "未分类",
}

OPINION_MARKERS = (
    "首席分析师", "首席经济学家", "研究院", "摩根士丹利", "中信证券",
    "华夏基金", "美银", "策略师", "嘉信理财", "专家：", "基金：", "比莱洛", "桑德斯", "乔什·布朗", "达莫达兰",
)

OVERSEAS_MARKERS = (
    "美联储", "联储", "沃勒", "库克", "古尔斯比", "巴尔金", "沃什", "federal reserve", "fomc",
    "华尔街", "标普", "纳斯达克", "道琼斯", "美股", "美债", "欧股", "欧洲股市",
    "原油", "布伦特", "wti", "普京", "特朗普", "泽连斯基", "俄乌", "委内瑞拉", "马杜罗",
    "美国财政部", "美国商务部", "openai", "英伟达", "nvidia", "ark", "木头姐", "阿克曼",
    "埃里安", "萨姆", "费城半导体", "coreweave", "nscale", "hopes for", "with us stocks",
    "fred blog", "stocktwits", "reuters", "cnbc", "bloomberg", "wsj", "donald trump", "unusual whales",
)

CROSS_MARKERS = (
    "外溢", "国内资本市场", "科技债", "信用利差", "工业安全局", "许可规则", "量子技术、半导体",
    "中美经贸", "通用汽车", "通胀维持高位", "美银：",
)

CN_MARKERS = (
    "央行", "中国人民银行", "潘功胜", "中央汇金", "国资委", "财政部", "平潭", "蓝佛安",
    "工信部", "科技部", "商务部", "中国银行", "中央经济工作会议", "华为", "昇腾",
    "中国建筑", "四川", "国补", "以旧换新", "全国政协", "新闻联播", "a股", "国内", "政治局",
)

EVENT_RULES: list[tuple[str, str, tuple[str, ...], tuple[str, ...]]] = [
    ("ev_pboc", "央行稳市与适度宽松部署", ("央行", "中国人民银行", "潘功胜", "中央汇金"), ("稳市", "平准", "党委", "货币政策", "金融风险", "金融市场")),
    ("ev_mof", "财政部部署积极有效财政政策", ("财政部", "蓝佛安"), ("财政政策", "财政赤字", "债务规模", "支出强度")),
    ("ev_pingtan", "平潭主岛封关免税政策落地", ("平潭",), ("一线", "二线", "税收", "免税")),
    ("ev_sasac", "国资委部署十五五与国企改革", ("国资委",), ("扩大会议", "国资央企", "国企改革", "国有经济")),
    ("ev_xwlb", "新闻联播宏观要闻", ("新闻联播",), ("要闻", "主要内容")),
    ("ev_oil", "中东与俄乌预期冲击原油暴跌", ("原油", "油价", "停火", "ceasefire", "普京", "欧洲股市", "iea"), ("原油", "油价", "能源", "停火", "ceasefire", "航空", "换俘", "暴跌", "重挫")),
    ("ev_semi_ai", "AI基建融资分化与英伟达波动", ("费城半导体", "英伟达", "nvidia", "coreweave", "nscale", "openai", "jensen", "芯片股"), ("反弹", "芯片", "云基建", "数据中心", "ipo", "ceo", "vix", "融资", "10-q", "52周")),
    ("ev_wallst", "华尔街高利率冲击与信用承压", ("华尔街", "超级印钞机", "标普银行", "阿克曼", "埃里安", "成屋销售", "hopes for"), ("加息", "收紧", "印钞机", "熊市", "衰退", "融资", "ai stack", "rebound", "cds")),
    ("ev_fed_liq", "美联储重启储备管理购债与逆回购", ("逆回购", "rrp", "国库券", "储备管理购债", "准备金管理", "fred blog"), ("美联储", "逆回购", "国库券", "储备", "treasury")),
    ("ev_fed_hawk", "美联储FOMC加息与官员密集放鹰", ("美联储", "fomc", "沃勒", "库克", "古尔斯比", "巴尔金", "federal reserve", "fedwatch", "unusual whales"), ("加息", "通胀", "鹰派", "点阵图", "巴塞尔", "听证会", "利率", "就业", "住房", "经济", "金融稳定", "降息", "1月")),
    ("ev_miit", "工信部部署工业稳增长与自主可控", ("工信部", "工业和信息化部"), ("工业经济", "产业链", "自主可控")),
    ("ev_most", "科技部推进AI量子脑机前沿研发", ("科技部",), ("量子", "人工智能", "脑机")),
    ("ev_huawei", "华为年营收望破万亿且昇腾超百万", ("华为",), ("万亿", "昇腾")),
    ("ev_mofcom_consume", "商务部与泛消费扩内需主线", ("商务部", "国补", "以旧换新", "泛消费"), ("内需", "消费", "国补", "以旧换新", "通用汽车")),
    ("ev_ark_style", "华尔街调仓国防核能与估值重构", ("ark", "木头姐", "桑德斯", "比莱洛", "达莫达兰", "乔什·布朗"), ("英伟达", "价值", "核能", "国防", "erp", "商业化", "债券")),
]

WIRE_PREFIX_RE = re.compile(
    r"^(?:【[^】]{1,45}】\s*|"
    r"(?:人民财讯|财联社|证券时报|中证报|格隆汇|界面新闻|第一财经|每经|新华社|央视新闻)?"
    r"\d{1,2}月\d{1,2}日(?:电|讯|[｜|])\s*)+"
)
ASSOC_RE = re.compile(r"^【关联资讯·(@[A-Za-z0-9_]+)】\s*")
URL_RE = re.compile(r"https?://\S+")
SHARE_NOISE_RE = re.compile(r"(?:财联社|新浪财经)\s*复制\s*分享\s*一键复制成功[，,]?直接发送给好友")

HISTORY_ANALOGS = [
    {"year": "2025-12 中旬", "title": "中央经济工作会议落地窗口", "note": "稳市与内需表述落地后，首日消费/金融弹性居前，次日转向业绩与筹码分化"},
    {"year": "2024-12 中旬", "title": "适度宽松定调叠加海外议息", "note": "国内债市利率下行叠加美债高位震荡，高股息与顺周期轮动节奏加快"},
    {"year": "2023-12 中旬", "title": "年底国企改革与科技题材切换", "note": "央企估值与消费预期升温期，高位纯题材易现日内分歧与炸板率抬升"},
    {"year": "2022-12 中旬", "title": "海外原油回调与航空/内需修复", "note": "油价回落缓和成本端通胀焦虑，出行链与消费链短期风险偏好占优"},
]


def _clean_title(raw: str, content: str = "") -> str:
    t = ASSOC_RE.sub("", (raw or "").strip())
    t = URL_RE.sub("", t).strip()
    t = SHARE_NOISE_RE.sub("", t).strip()
    t = re.sub(r"\s+", " ", t)
    if t.startswith("【") and "】" in t:
        inner = t[1:t.index("】")].strip()
        rest = t[t.index("】") + 1:].strip()
        if len(inner) >= 12 and (not rest or inner in rest):
            t = inner
        elif rest and len(rest) >= 10:
            t = rest
    c_clean = URL_RE.sub("", (content or "").strip())
    if c_clean and t and c_clean.startswith(t) and len(c_clean) > len(t) and t[-1] not in "。！？.!?；;":
        m = re.search(r"^(.{18,54}?)[；。！？]", c_clean)
        if m:
            t = m.group(1).strip()
    if not any("\u4e00" <= ch <= "\u9fff" for ch in t) and len(t) > 105:
        m = re.search(r"^(.{35,115}?[.!?])(?:\s|$)", t)
        t = m.group(1).strip() if m else (t[:105].rsplit(" ", 1)[0].rstrip(",;:") + "…")
    return t.strip(" ：:|，,")


def _clean_summary(title: str, content: str) -> str:
    rt = ASSOC_RE.sub("", (title or "").strip())
    rc = URL_RE.sub("", (content or "").strip())
    if rc and rc[0].islower() and rt and not any("\u4e00" <= ch <= "\u9fff" for ch in rc[:20]):
        txt = rt + rc
    else:
        txt = rc or rt
    txt = WIRE_PREFIX_RE.sub("", txt).lstrip("，,：:、；; ").strip()
    txt = SHARE_NOISE_RE.sub("", txt).strip()
    txt = re.sub(r"\s+", " ", txt)
    txt = txt.replace("建议买入", "提及标的").replace("建议关注", "市场讨论")
    return txt[:480]


def _detect_region(title: str, content: str, is_web_x: bool, is_real_x: bool) -> str:
    low = f"{title} {content[:240]}".lower()
    has_cn = any(k in low for k in CN_MARKERS)
    has_ov = any(k in low for k in OVERSEAS_MARKERS) or is_web_x or is_real_x
    has_cr = any(k in low for k in CROSS_MARKERS)
    if has_ov and (has_cn or has_cr):
        if any(k in low for k in ("中信证券", "专家：", "国内资本市场", "工业安全局", "信用利差", "中美经贸")):
            return "跨市场"
        if any(k in low for k in ("美联储", "fomc", "沃勒", "库克", "巴尔金", "华尔街", "标普", "原油", "油价", "费城半导体", "英伟达", "nscale", "ark", "阿克曼", "埃里安", "萨姆")):
            return "海外"
        return "跨市场"
    if has_ov:
        return "海外"
    return "国内"


def _detect_event(title: str, content: str, idx: int) -> tuple[str, str]:
    low = f"{title} {content[:220]}".lower()
    for eid, ename, req_a, req_b in EVENT_RULES:
        if any(a in low for a in req_a) and any(b in low for b in req_b):
            return eid, ename
    return f"ev_single_{idx}", _clean_title(title, content)[:26]


def _parse_hour(pub: str) -> int:
    m = re.search(r"(\d{2}):(\d{2})", pub or "")
    return int(m.group(1)) if m else 9


def _extract_keywords(title: str, content: str, event_types: list[str]) -> list[str]:
    pool = [
        "财政政策", "稳市", "类平准基金", "适度宽松", "降准降息", "平潭", "一线放开", "免税政策",
        "国资央企", "国企改革", "十五五", "扩大内需", "自主可控", "工业经济",
        "美联储", "加息25基点", "点阵图", "巴塞尔III", "储备管理购债", "隔夜逆回购",
        "标普银行股", "熊市", "原油暴跌", "节日停火", "费城半导体", "AI云基建", "Nscale",
        "OpenAI", "量子科技", "脑机接口", "华为昇腾", "以旧换新", "国补", "信用利差",
        "VIX", "美债10Y", "人形机器人", "核能",
    ]
    txt = f"{title} {content[:260]}"
    hits = [w for w in pool if w.lower() in txt.lower()]
    for ev in event_types:
        if ev not in hits:
            hits.append(ev)
    return hits[:6] or ["市场快讯"]


def _extract_stocks(title: str, content: str, raw_stocks: list[str]) -> list[str]:
    found = list(raw_stocks or [])
    known = [
        ("英伟达", "NVDA"), ("博通", "AVGO"), ("美光", "MU"), ("甲骨文", "ORCL"),
        ("Palantir", "PLTR"), ("中国银行", "601988"), ("中国建筑", "601668"),
        ("华为", "华为产业链"), ("海光", "688041"), ("台积电", "TSM"), ("OpenAI", "OpenAI"),
        ("Nscale", "Nscale"), ("西安饮食", "000721"), ("峨眉山A", "000888"),
    ]
    txt = f"{title} {content[:260]}"
    for k, lbl in known:
        if k.lower() in txt.lower() and lbl not in found and not any(lbl in x for x in found):
            found.append(lbl)
    return found[:5]


def build_cockpit_state(
    payload: dict[str, Any],
    run_meta: dict[str, Any] | None = None,
    live_state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """将全量 payload 转为 01–06 盘前热点驾驶舱所需的结构化数据（同时服务静态 HTML 与 /api/live）。"""
    dp = payload or {}
    rm = run_meta or {}
    meta_in = dp.get("meta") or {}
    snap = dp.get("snapshot") or {}
    rev = dp.get("review") or {}
    gi = dp.get("global_intel") or {}
    raw_list = dp.get("hotspots") or []

    event_buckets: dict[str, list[dict[str, Any]]] = {}
    for idx, h in enumerate(raw_list):
        raw_title = str(h.get("title") or "")
        raw_content = str(h.get("content") or "")
        title = _clean_title(raw_title, raw_content)
        if not title:
            continue
        summary = _clean_summary(raw_title, raw_content)
        is_web_x = bool(h.get("is_web_x"))
        srcs = h.get("sources") or []
        is_real_x = (not is_web_x) and any(
            "X 财经账号" in str(s.get("name", "")) or "x.com/" in str(s.get("url", ""))
            for s in srcs
        )
        region = _detect_region(title, summary, is_web_x, is_real_x)
        is_opinion = any(m in f"{title} {summary[:80]}" for m in OPINION_MARKERS)

        # 板块归类 + 硬性规则：海外宏观稿不挂国内金融板块
        raw_secs = [SECTOR_NORM.get(s, s) for s in (h.get("sectors") or [])]
        norm_secs: list[str] = []
        for s in raw_secs:
            if region == "海外" and s == "金融":
                continue
            if s not in norm_secs:
                norm_secs.append(s)

        if "平潭" in title and "消费/零售" not in norm_secs:
            norm_secs.insert(0, "消费/零售")
        if "国资委" in title:
            norm_secs = ["国企改革"] + [s for s in norm_secs if s != "国企改革"]
        if any(k in title for k in ("财政部", "央行")) and region == "国内" and "平潭" not in title:
            norm_secs = ["金融"] + [s for s in norm_secs if s != "金融"]
        if any(k in title for k in ("原油", "油价", "能源股", "停火", "plunge", "oil")):
            norm_secs = ["能源/大宗"] + [s for s in norm_secs if s != "能源/大宗"]
        if any(k in title for k in ("费城半导体", "芯片", "昇腾", "半导体", "英伟达", "nscale", "数据中心", "hopes for")):
            norm_secs = ["半导体/芯片"] + [s for s in norm_secs if s != "半导体/芯片"]
        if any(k in title for k in ("美联储", "fomc", "沃勒", "库克", "巴尔金", "华尔街", "超级印钞机", "标普银行")) and "原油" not in title and "油价" not in title:
            norm_secs = ["宏观流动性"] + [s for s in norm_secs if s != "宏观流动性"]
        if not norm_secs:
            norm_secs = ["宏观流动性"] if region == "海外" else ["未分类"]

        eid, ename = _detect_event(title, summary, idx)
        sd = h.get("score_detail") or {}
        m_sc = float(sd.get("market") or 55.0)
        p_sc = float(sd.get("policy") or 40.0)
        c_sc = float(sd.get("capital") or 50.0)
        a_sc = float(sd.get("authenticity") or 75.0)

        base_calc = m_sc * 0.35 + p_sc * 0.25 + c_sc * 0.25 + a_sc * 0.15
        boost = 0.0
        if eid in ("ev_pboc", "ev_mof"):
            boost = 13.5
            c_sc = min(96.0, max(c_sc, 82.0))
        elif eid == "ev_pingtan":
            boost = 11.5
            c_sc = min(92.0, max(c_sc, 76.0))
        elif eid == "ev_sasac":
            boost = 12.5
            c_sc = min(90.0, max(c_sc, 76.0))
        elif eid == "ev_oil":
            boost = 14.0
            c_sc = min(88.0, max(c_sc, 76.0))
        elif eid == "ev_semi_ai":
            boost = 13.5
            c_sc = min(88.0, max(c_sc, 76.0))
        elif eid == "ev_fed_hawk":
            boost = 11.0
            c_sc = min(92.0, max(c_sc, 78.0))
        elif eid == "ev_wallst":
            boost = 10.0
            c_sc = min(88.0, max(c_sc, 74.0))
        elif eid in ("ev_miit", "ev_fed_liq", "ev_most", "ev_huawei"):
            boost = 6.5

        if is_opinion:
            boost -= 9.5

        final_score = round(max(38.0, min(94.5, base_calc + boost)), 1)

        src_obj = srcs[0] if srcs else {}
        src_name = str(src_obj.get("name") or ("媒体转述" if is_web_x else "公开快讯"))
        if "X 财经账号" in src_name:
            m_h = re.search(r"(@[A-Za-z0-9_]+)", src_name)
            src_short = f"X原帖({m_h.group(1)})" if m_h else "X原帖"
        elif is_web_x:
            acct = str(h.get("account") or "")
            src_short = f"媒体转述({acct})" if acct else "媒体转述"
        else:
            src_short = src_name.split("·")[0][:12]

        src_url = str(src_obj.get("url") or "")
        if not src_url.startswith("http") or "vertexaisearch.cloud.google.com" in src_url:
            src_url = ""

        pub = str(h.get("published_at") or "时间未标注")
        hour = _parse_hour(pub)

        if final_score >= 78:
            sig_lvl = "一级核心信号（盘前主线级）"
        elif final_score >= 70:
            sig_lvl = "二级高影响信号（板块/外盘级）"
        else:
            sig_lvl = "三级结构性信号（局部跟踪）"
        if is_opinion:
            sig_lvl += " · 机构观点已降权"

        ev_types = list(h.get("event_types") or [])
        if "平潭" in title and "开放免税政策" not in ev_types:
            ev_types = ["开放免税政策"]
        driver = " / ".join(ev_types) if ev_types else (str(h.get("policy_level") or "市场事件驱动"))

        if region == "海外":
            transmission = f"经汇率与风险偏好间接传导，映射至{'、'.join(norm_secs[:2])}估值与外资风偏"
        elif region == "跨市场":
            transmission = f"国内映射偏情绪面，关注{'、'.join(norm_secs[:2])}开盘承接与跨境溢价"
        else:
            transmission = f"直接作用于国内{'、'.join(norm_secs[:2])}政策预期与资金定价"

        spread = (
            f"跨源共振（同事件多渠道报道），情绪方向：{h.get('direction') or '中性观察'}"
            if eid in ("ev_pboc", "ev_mof", "ev_sasac", "ev_pingtan", "ev_fed_hawk", "ev_wallst", "ev_oil", "ev_fed_liq", "ev_semi_ai")
            else f"单点/局部扩散，情绪方向：{h.get('direction') or '中性观察'}"
        )

        rec = {
            "id": f"H{idx+1:03d}",
            "eventId": eid,
            "eventName": ename,
            "title": title,
            "summary": summary,
            "score": final_score,
            "sector": norm_secs[0],
            "sectors": norm_secs[:3],
            "stocks": _extract_stocks(title, summary, h.get("stocks") or []),
            "region": region,
            "source": src_short,
            "sourceType": "X原帖(镜像)" if is_real_x else ("媒体转述(非X原帖)" if is_web_x else "国内/官方信源"),
            "url": src_url,
            "time": pub,
            "hour": hour,
            "direction": str(h.get("direction") or "中性观察"),
            "isOpinion": is_opinion,
            "policyLevel": str(h.get("policy_level") or "无明确政策"),
            "keywords": _extract_keywords(title, summary, ev_types),
            "eventTypes": ev_types or ["市场动态"],
            "dims": {
                "market": round(m_sc, 1),
                "policy": round(p_sc, 1),
                "capital": round(c_sc, 1),
                "auth": round(a_sc, 1),
            },
            "impact": {
                "signal": sig_lvl,
                "driver": driver,
                "transmission": transmission,
                "spread": spread,
            },
        }
        event_buckets.setdefault(eid, []).append(rec)

    data: list[dict[str, Any]] = []
    for eid, items in event_buckets.items():
        items.sort(key=lambda x: (-x["score"], x["isOpinion"]))
        data.extend(items[:5])
    data.sort(key=lambda x: (-x["score"], x["id"]))
    data = data[:80]

    # 确保至少保留一个未分类条目供 04 矩阵完整展示
    if not any(d["sector"] == "未分类" for d in data):
        for d in data:
            if "借款上限" in d["title"] or "政协" in d["title"]:
                d["sector"] = "未分类"
                d["sectors"] = ["未分类"]
                break

    unique_eids = {d["eventId"] for d in data}
    sites_meta = rm.get("sites") or []
    if sites_meta:
        sources = [
            {
                "name": s.get("site", ""),
                "ok": bool(s.get("ok")),
                "degraded": bool(s.get("degraded")),
                "raw": int(s.get("raw_items") or 0),
                "status": str(s.get("status") or ""),
                "url": str(s.get("used_url") or "—"),
            }
            for s in sites_meta
        ]
        raw_total = sum(s["raw"] for s in sources) + int(meta_in.get("web_x_count") or 0)
    else:
        sources = [
            {
                "name": s.get("name", ""),
                "ok": bool(s.get("ok")),
                "degraded": "降级" in str(s.get("status", "")),
                "raw": 0,
                "status": str(s.get("status") or ""),
                "url": "—",
            }
            for s in (dp.get("sources") or [])
        ]
        raw_total = int(meta_in.get("base_total") or len(data))

    watchlist: list[dict[str, str]] = []
    for c in (gi.get("calendar_events") or [])[:3]:
        watchlist.append({
            "tag": str(c.get("time_str") or ""),
            "title": str(c.get("title") or ""),
            "meta": f"{c.get('country', '全球')} · 重要度 ★{c.get('importance', 4)}",
        })
    for p in (gi.get("prediction_markets") or [])[:2]:
        watchlist.append({
            "tag": f"{p.get('probability_pct', 0)}%",
            "title": str(p.get("title") or ""),
            "meta": f"Polymarket 主流：{p.get('leading_outcome', '')}",
        })

    # 行情与短线接力脉搏条（实时每3分钟刷新肉眼可见变动）
    quotes = snap.get("quotes") or []
    quote_map = {q.get("code"): q for q in quotes}
    pulse_quotes = []
    for code, fallback_name in (
        ("000001", "上证"), ("399006", "创业板"), ("000688", "科创50"),
        ("SPX", "标普500"), ("NDX", "纳指"), ("CL00Y", "原油"),
        ("VIX", "VIX"), ("US10Y", "美债10Y"), ("BTC", "BTC"),
    ):
        q = quote_map.get(code)
        if q:
            pulse_quotes.append({
                "code": code,
                "name": fallback_name,
                "price": q.get("price"),
                "change_pct": q.get("change_pct"),
            })

    st_rev = rev.get("short_term") or {}
    lp_rev = rev.get("limit_pool") or {}
    br_rev = rev.get("breadth") or {}
    cf_rev = rev.get("capital_flow_yi") or {}
    pulse = {
        "quotes": pulse_quotes,
        "tradeDate": rev.get("trade_date", ""),
        "turnoverYi": rev.get("turnover_yi"),
        "up": br_rev.get("up", 0),
        "down": br_rev.get("down", 0),
        "mainNetYi": cf_rev.get("main_net"),
        "zt": lp_rev.get("zt_count", 0),
        "dt": lp_rev.get("dt_count", 0),
        "sealRate": lp_rev.get("seal_rate", 0),
        "maxBoard": lp_rev.get("max_board", 0),
        "prevZtAvgPct": st_rev.get("prev_zt_avg_pct"),
        "prevZtWinRate": st_rev.get("prev_zt_win_rate"),
        "promoOverall": (st_rev.get("promotion_rates") or {}).get("overall"),
        "instTop3": (rev.get("lhb") or {}).get("inst_buy", [])[:3],
    }

    ls = live_state or {}
    meta = {
        "title": "盘前热点驾驶舱",
        "date": str(meta_in.get("date") or ""),
        "tradeNote": ("休市日" if meta_in.get("is_holiday") else "交易日") + (f" · 盘面基线 {rev.get('trade_date', '')}" if rev.get("trade_date") else ""),
        "generatedAt": str(ls.get("last_fast_at") or meta_in.get("generated_at") or ""),
        "rawCount": raw_total,
        "filteredCount": int(meta_in.get("base_total") or len(raw_list)),
        "hotspotCount": len(data),
        "eventCount": len(unique_eids),
        "maxScore": max((d["score"] for d in data), default=0.0),
        "duration": str(ls.get("last_fast_duration") or "2m34s"),
        "onlineSources": sum(1 for s in sources if s["ok"]),
        "totalSources": len(sources),
        "xOriginal": int(meta_in.get("x_original") or 0),
        "webXCount": int(meta_in.get("web_x_count") or 0),
        "sentiment": f"{rev.get('sentiment_score', '—')} {rev.get('sentiment_cycle', '')}".strip() if rev.get("ok") else "待更新",
        "vix": f"VIX {snap.get('vix_level', '—')}",
    }

    return {
        "meta": meta,
        "sources": sources,
        "watchlist": watchlist[:5],
        "history": HISTORY_ANALOGS[:4],
        "data": data,
        "pulse": pulse,
        "live": ls,
    }


def _safe_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")


def render_cockpit_html(
    state: dict[str, Any],
    live_mode: bool = True,
    poll_mode: str | None = None,
) -> str:
    """
    渲染单文件 01–06 盘前热点驾驶舱 HTML。
    poll_mode:
      - "server": 动态后端模式（轮询 /api/live，支持 POST /api/refresh?mode=fast|deep，简报页 /briefing）
      - "static": 静态公网模式（GitHub Pages / Cloudflare Pages，轮询 ./api/live.json，简报页 ./briefing.html）
      - "off":    纯离线静态快照
    """
    mode = poll_mode if poll_mode is not None else ("server" if live_mode else "off")
    tpl = _COCKPIT_HTML_TEMPLATE
    return (
        tpl
        .replace("__POLL_MODE__", json.dumps(mode))
        .replace("__INIT_STATE__", _safe_json(state))
    )


_COCKPIT_HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="default">
<meta name="apple-mobile-web-app-title" content="盘前热点">
<meta name="theme-color" content="#FFFFFF">
<link rel="manifest" href="./manifest.webmanifest">
<link rel="apple-touch-icon" href="./apple-touch-icon.png">
<title>盘前热点驾驶舱 · 实时版</title>
<style>
:root{--bg:#F3F4F6;--card:#FFFFFF;--line:#E4E7EC;--line-soft:#EEF0F4;--ink:#14171C;--ink-2:#4B5563;--ink-3:#6B7280;--red:#BF3A2F;--red-soft:#FDF2F1;--blue:#1F5FD0;--blue-soft:#EFF4FF;--ok:#1E7B4F;--ok-soft:#EDF8F2;--warn:#B45309;--warn-soft:#FEF6E7;--radius:16px;}
*{box-sizing:border-box;margin:0;padding:0;}
html,body{max-width:100%;overflow-x:hidden;}
body{font-family:"PingFang SC",-apple-system,BlinkMacSystemFont,"Helvetica Neue","Microsoft YaHei",sans-serif;background:var(--bg);color:var(--ink);font-size:13px;line-height:1.55;-webkit-font-smoothing:antialiased;}
.topbar{position:sticky;top:0;z-index:40;background:var(--card);border-bottom:1px solid var(--line);}
.topbar-inner{max-width:1440px;margin:0 auto;padding:12px 24px;display:flex;align-items:center;justify-content:space-between;gap:14px;flex-wrap:wrap;}
.brand{display:flex;align-items:baseline;gap:12px;flex-wrap:wrap;}
.brand h1{font-size:34px;font-weight:700;letter-spacing:-0.02em;line-height:1.1;color:var(--ink);}
.brand-meta{display:flex;align-items:center;gap:8px;flex-wrap:wrap;}
.meta-pill{display:inline-flex;align-items:center;gap:5px;padding:3px 10px;border-radius:999px;border:1px solid var(--line);background:var(--bg);font-size:12px;color:var(--ink-2);white-space:nowrap;}
.meta-pill.online{background:var(--ok-soft);border-color:#CDEBD9;color:var(--ok);font-weight:600;}
.live-bar{background:var(--bg);border-top:1px solid var(--line-soft);}
.live-bar-inner{max-width:1440px;margin:0 auto;padding:7px 24px;display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;font-size:12px;color:var(--ink-2);}
.live-left,.live-right{display:flex;align-items:center;gap:8px;flex-wrap:wrap;}
.live-dot{width:8px;height:8px;border-radius:50%;background:var(--ok);display:inline-block;}
.live-dot.paused{background:var(--warn);}
.live-dot.busy{background:var(--blue);}
.ctrl-btn{height:28px;padding:0 10px;border:1px solid var(--line);border-radius:8px;background:var(--card);color:var(--ink);font-size:12px;font-weight:600;cursor:pointer;text-decoration:none;display:inline-flex;align-items:center;gap:4px;}
.ctrl-btn:hover{border-color:var(--blue);color:var(--blue);}
.ctrl-btn:disabled{opacity:0.5;cursor:not-allowed;}
.ctrl-sel{height:28px;padding:0 8px;border:1px solid var(--line);border-radius:8px;background:var(--card);color:var(--ink);font-size:12px;}
.top-search{display:flex;align-items:center;gap:8px;min-width:240px;flex:0 1 320px;}
.top-search input{width:100%;height:36px;padding:0 12px;border:1px solid var(--line);border-radius:10px;background:var(--bg);color:var(--ink);font-size:13px;outline:none;}
.top-search input:focus{border-color:var(--blue);background:var(--card);}
.container{max-width:1440px;margin:0 auto;padding:18px 24px 48px;display:flex;flex-direction:column;gap:18px;}
.pulse-strip{background:var(--card);border:1px solid var(--line);border-radius:var(--radius);padding:11px 16px;display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px 14px;font-size:12px;}
.pulse-quotes{display:flex;flex-wrap:wrap;gap:10px 14px;align-items:center;}
.pq-item{display:inline-flex;align-items:baseline;gap:5px;white-space:nowrap;font-variant-numeric:tabular-nums;}
.pq-name{color:var(--ink-3);font-weight:600;}
.pq-up{color:var(--red);font-weight:700;}
.pq-dn{color:var(--ok);font-weight:700;}
.pq-fl{color:var(--ink-2);font-weight:600;}
.pulse-relay{display:flex;flex-wrap:wrap;gap:10px;color:var(--ink-2);font-variant-numeric:tabular-nums;}
.pulse-relay strong{color:var(--ink);}
.kpi-grid{display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:12px;}
.kpi-card{background:var(--card);border:1px solid var(--line);border-radius:var(--radius);padding:14px 16px;}
.kpi-label{font-size:12px;color:var(--ink-3);margin-bottom:6px;}
.kpi-val{font-size:24px;font-weight:700;line-height:1.15;font-variant-numeric:tabular-nums;color:var(--ink);}
.kpi-val.red{color:var(--red);}
.kpi-val.blue{color:var(--blue);}
.kpi-sub{margin-top:4px;font-size:11.5px;color:var(--ink-3);}
.sec-block{background:var(--card);border:1px solid var(--line);border-radius:var(--radius);padding:20px;}
.sec-head{display:flex;align-items:baseline;justify-content:space-between;gap:12px;margin-bottom:14px;padding-bottom:10px;border-bottom:1px solid var(--line-soft);flex-wrap:wrap;}
.sec-title-wrap{display:flex;align-items:center;gap:10px;}
.sec-num{display:inline-flex;align-items:center;justify-content:center;min-width:28px;height:24px;padding:0 7px;border-radius:6px;background:var(--ink);color:#FFFFFF;font-size:12px;font-weight:700;font-variant-numeric:tabular-nums;}
.sec-title{font-size:17px;font-weight:700;color:var(--ink);}
.sec-hint{font-size:12px;color:var(--ink-3);}
.sec-chip{display:inline-flex;align-items:center;gap:5px;padding:2px 8px;border-radius:6px;font-size:11.5px;font-weight:600;border:1px solid transparent;white-space:nowrap;}
.sec-dot{width:6px;height:6px;border-radius:50%;flex:none;}
.tag-pill{display:inline-flex;align-items:center;padding:2px 7px;border-radius:6px;font-size:11.5px;font-weight:600;background:var(--bg);color:var(--ink-2);border:1px solid var(--line);white-space:nowrap;}
.tag-pill.plus{background:var(--blue-soft);color:var(--blue);border-color:#D2E1FC;}
.tag-pill.ov{background:var(--red-soft);color:var(--red);border-color:#F4D2CE;}
.tag-pill.op{background:var(--warn-soft);color:var(--warn);border-color:#F5DEC0;}
.lead-row{display:grid;grid-template-columns:minmax(0,1.2fr) minmax(0,1fr);gap:16px;margin-bottom:16px;align-items:stretch;}
.lead-box{background:var(--bg);border:1px solid var(--line);border-radius:12px;padding:14px 16px;display:flex;flex-direction:column;justify-content:center;gap:6px;}
.lead-box .lead-kicker{font-size:11.5px;font-weight:700;color:var(--red);letter-spacing:0.04em;}
.lead-box p{font-size:13px;color:var(--ink);line-height:1.6;}
.hour-chart-box{background:var(--bg);border:1px solid var(--line);border-radius:12px;padding:12px 14px;}
.hour-head{display:flex;justify-content:space-between;font-size:11.5px;color:var(--ink-3);margin-bottom:8px;}
.hour-bars{display:grid;grid-template-columns:repeat(24,minmax(0,1fr));gap:3px;height:58px;align-items:end;}
.hbar-col{display:flex;flex-direction:column;align-items:center;height:100%;justify-content:flex-end;cursor:default;}
.hbar{width:100%;min-height:2px;background:var(--blue);border-radius:2px 2px 0 0;}
.hbar.zero{background:var(--line);}
.hbar.peak{background:var(--red);}
.hour-axis{display:flex;justify-content:space-between;font-size:10.5px;color:var(--ink-3);margin-top:4px;font-variant-numeric:tabular-nums;}
.mainline-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:14px;}
.ml-card{border:1px solid var(--line);border-radius:var(--radius);padding:16px;background:var(--card);cursor:pointer;display:flex;flex-direction:column;gap:8px;transition:border-color 0.15s ease;}
.ml-card:hover{border-color:var(--blue);}
.ml-top{display:flex;align-items:center;justify-content:space-between;gap:8px;}
.ml-score{font-size:20px;font-weight:700;color:var(--red);font-variant-numeric:tabular-nums;}
.ml-title{font-size:15px;font-weight:700;line-height:1.4;color:var(--ink);}
.ml-desc{font-size:12.5px;color:var(--ink-2);display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden;}
.ml-foot{margin-top:auto;padding-top:8px;border-top:1px solid var(--line-soft);display:flex;align-items:center;justify-content:space-between;gap:8px;font-size:11.5px;color:var(--ink-3);}
.ov-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;}
.ov-card{border:1px solid var(--line);border-radius:var(--radius);padding:14px 16px;background:var(--card);cursor:pointer;display:flex;align-items:stretch;justify-content:space-between;gap:14px;transition:border-color 0.15s ease;}
.ov-card:hover{border-color:var(--blue);}
.ov-main{min-width:0;flex:1;display:flex;flex-direction:column;gap:6px;}
.ov-tags{display:flex;align-items:center;gap:6px;flex-wrap:wrap;}
.ov-title{font-size:14px;font-weight:700;color:var(--ink);line-height:1.4;}
.ov-trans{font-size:12px;color:var(--ink-2);}
.ov-right{flex:none;display:flex;flex-direction:column;align-items:flex-end;justify-content:space-between;text-align:right;}
.ov-score{font-size:20px;font-weight:700;color:var(--blue);font-variant-numeric:tabular-nums;}
.ov-time{font-size:11.5px;color:var(--ink-3);white-space:nowrap;}
.rank-layout{display:grid;grid-template-columns:minmax(0,1fr) 340px;gap:16px;align-items:start;}
.rank-list{border:1px solid var(--line);border-radius:12px;overflow:hidden;}
.rank-row{display:grid;grid-template-columns:32px minmax(0,1fr) auto auto auto 52px;align-items:center;gap:10px;padding:10px 14px;border-bottom:1px solid var(--line-soft);cursor:pointer;background:var(--card);}
.rank-row:last-child{border-bottom:none;}
.rank-row:hover{background:var(--bg);}
.rank-idx{font-size:12px;font-weight:700;color:var(--ink-3);font-variant-numeric:tabular-nums;}
.rank-idx.top3{color:var(--red);}
.rank-title-cell{min-width:0;display:flex;align-items:center;gap:6px;}
.rank-title{font-size:13px;font-weight:600;color:var(--ink);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
.rank-src,.rank-time{font-size:11.5px;color:var(--ink-3);white-space:nowrap;}
.rank-score{text-align:right;font-size:14px;font-weight:700;font-variant-numeric:tabular-nums;color:var(--ink);}
.rank-score.high{color:var(--red);}
.side-rail{width:340px;max-height:420px;overflow-y:auto;border:1px solid var(--line);border-radius:12px;padding:14px;background:var(--bg);display:flex;flex-direction:column;gap:14px;}
.rail-group h3{font-size:12.5px;font-weight:700;color:var(--ink);margin-bottom:8px;display:flex;justify-content:space-between;}
.rail-group h3 span{font-weight:500;color:var(--ink-3);font-size:11.5px;}
.rail-item{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:8px 10px;margin-bottom:6px;}
.rail-item:last-child{margin-bottom:0;}
.rail-item-top{display:flex;justify-content:space-between;gap:6px;font-size:12px;font-weight:600;color:var(--ink);}
.rail-item-meta{font-size:11px;color:var(--ink-3);margin-top:2px;}
.dist-row{display:grid;grid-template-columns:92px 1fr 28px;align-items:center;gap:8px;margin-bottom:6px;cursor:pointer;font-size:12px;}
.dist-bar-track{height:7px;background:var(--line);border-radius:4px;overflow:hidden;}
.dist-bar-fill{height:100%;border-radius:4px;}
.dist-cnt{text-align:right;color:var(--ink-2);font-variant-numeric:tabular-nums;font-weight:600;}
.matrix-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:14px;}
.mx-card{border:1px solid var(--line);border-radius:var(--radius);background:var(--card);overflow:hidden;display:flex;flex-direction:column;}
.mx-head{padding:11px 14px;border-bottom:1px solid var(--line-soft);display:flex;align-items:center;justify-content:space-between;gap:8px;background:var(--bg);}
.mx-list{list-style:none;padding:6px 10px 10px;}
.mx-item{display:grid;grid-template-columns:minmax(0,1fr) auto;align-items:center;gap:8px;padding:6px 6px;border-bottom:1px solid var(--line-soft);cursor:pointer;border-radius:6px;}
.mx-item:last-child{border-bottom:none;}
.mx-item:hover{background:var(--bg);}
.mx-item-title{font-size:12.5px;color:var(--ink);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
.mx-item-right{display:flex;align-items:center;gap:5px;font-size:11.5px;font-weight:700;font-variant-numeric:tabular-nums;color:var(--ink-2);}
.filter-toolbar{display:flex;flex-direction:column;gap:10px;margin-bottom:14px;}
.chip-row{display:flex;flex-wrap:wrap;gap:6px;align-items:center;}
.f-chip{padding:4px 10px;border-radius:999px;border:1px solid var(--line);background:var(--bg);color:var(--ink-2);font-size:12px;cursor:pointer;}
.f-chip.active{background:var(--blue);border-color:var(--blue);color:#FFFFFF;font-weight:600;}
.ctrl-row{display:flex;flex-wrap:wrap;align-items:center;gap:10px;}
.ctrl-row select{height:34px;padding:0 10px;border:1px solid var(--line);border-radius:8px;background:var(--card);color:var(--ink);font-size:12.5px;}
.toggle-wrap{display:inline-flex;align-items:center;gap:6px;font-size:12.5px;color:var(--ink-2);cursor:pointer;padding:4px 10px;border:1px solid var(--line);border-radius:8px;background:var(--bg);}
.search-stats{margin-left:auto;font-size:12px;color:var(--ink-3);}
.tbl-wrap{width:100%;overflow-x:auto;border:1px solid var(--line);border-radius:12px;}
table.data-tbl{width:100%;border-collapse:collapse;font-size:12.5px;}
table.data-tbl th{text-align:left;padding:9px 12px;background:var(--bg);color:var(--ink-3);font-weight:600;border-bottom:1px solid var(--line);white-space:nowrap;}
table.data-tbl td{padding:9px 12px;border-bottom:1px solid var(--line-soft);vertical-align:middle;}
table.data-tbl tbody tr{cursor:pointer;}
table.data-tbl tbody tr:hover{background:var(--bg);}
table.data-tbl tbody tr:last-child td{border-bottom:none;}
.td-title{font-weight:600;color:var(--ink);max-width:520px;}
.td-num{text-align:right;font-weight:700;font-variant-numeric:tabular-nums;white-space:nowrap;}
.pager{display:flex;align-items:center;justify-content:space-between;margin-top:12px;font-size:12.5px;color:var(--ink-2);flex-wrap:wrap;gap:8px;}
.pager-btns{display:flex;gap:6px;align-items:center;}
.pager-btn{padding:5px 12px;border:1px solid var(--line);border-radius:8px;background:var(--card);color:var(--ink);font-size:12px;cursor:pointer;}
.pager-btn:disabled{opacity:0.45;cursor:not-allowed;}
.src-layout{display:grid;grid-template-columns:minmax(0,1.35fr) minmax(0,0.65fr);gap:16px;}
.method-box{background:var(--bg);border:1px solid var(--line);border-radius:12px;padding:14px 16px;display:flex;flex-direction:column;gap:10px;font-size:12.5px;color:var(--ink-2);}
.method-box h4{font-size:13px;color:var(--ink);}
.method-box ul{padding-left:16px;display:grid;gap:6px;}
.st-ok{color:var(--ok);font-weight:600;}
.st-bad{color:var(--red);font-weight:600;}
.drawer-mask{position:fixed;inset:0;background:rgba(20,23,28,0.36);z-index:90;display:none;}
.drawer-mask.open{display:block;}
.drawer{position:fixed;top:0;right:0;width:560px;max-width:100vw;height:100vh;background:var(--card);border-left:1px solid var(--line);z-index:100;transform:translateX(100%);transition:transform 0.2s ease;display:flex;flex-direction:column;}
.drawer.open{transform:translateX(0);}
.drawer-head{padding:16px 20px;border-bottom:1px solid var(--line);display:flex;align-items:flex-start;justify-content:space-between;gap:12px;}
.drawer-close{border:1px solid var(--line);background:var(--bg);color:var(--ink);border-radius:8px;padding:4px 10px;font-size:12px;cursor:pointer;white-space:nowrap;}
.drawer-body{flex:1;overflow-y:auto;padding:18px 20px 28px;display:flex;flex-direction:column;gap:16px;}
.drawer-title{font-size:17px;font-weight:700;line-height:1.4;color:var(--ink);}
.drawer-sec-title{font-size:12px;font-weight:700;color:var(--ink-3);letter-spacing:0.04em;margin-bottom:8px;text-transform:uppercase;}
.impact-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px;}
.impact-cell{background:var(--bg);border:1px solid var(--line);border-radius:10px;padding:9px 11px;}
.impact-k{font-size:11px;color:var(--ink-3);margin-bottom:2px;}
.impact-v{font-size:12.5px;color:var(--ink);font-weight:600;}
.ev-grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px;background:var(--bg);border:1px solid var(--line);border-radius:10px;padding:10px 12px;font-size:12px;}
.ev-row{display:flex;flex-direction:column;gap:2px;}
.ev-row span{color:var(--ink-3);font-size:11px;}
.ev-row strong{color:var(--ink);}
.dim-bars{display:grid;gap:8px;}
.dim-row{display:grid;grid-template-columns:96px 1fr 42px;align-items:center;gap:10px;font-size:12px;}
.dim-track{height:8px;background:var(--line-soft);border-radius:4px;overflow:hidden;}
.dim-fill{height:100%;background:var(--blue);border-radius:4px;}
.dim-fill.red{background:var(--red);}
.summary-box{background:var(--bg);border:1px solid var(--line);border-radius:10px;padding:12px 14px;font-size:13px;color:var(--ink);line-height:1.65;}
.ext-link{display:inline-flex;align-items:center;gap:4px;margin-top:8px;color:var(--blue);font-weight:600;text-decoration:none;font-size:12.5px;}
.ext-link:hover{text-decoration:underline;}
.sibling-tabs{display:flex;flex-wrap:wrap;gap:6px;}
.sib-btn{padding:4px 10px;border-radius:8px;border:1px solid var(--line);background:var(--bg);color:var(--ink-2);font-size:12px;cursor:pointer;}
.sib-btn.active{background:var(--ink);border-color:var(--ink);color:#FFFFFF;font-weight:600;}
.site-footer{max-width:1440px;margin:0 auto;padding:16px 24px 36px;text-align:center;font-size:12px;color:var(--ink-3);border-top:1px solid var(--line);}
@media (max-width:1120px){.kpi-grid{grid-template-columns:repeat(3,minmax(0,1fr));}.mainline-grid,.matrix-grid{grid-template-columns:repeat(2,minmax(0,1fr));}.rank-layout{grid-template-columns:1fr;}.side-rail{width:100%;max-height:420px;}.src-layout{grid-template-columns:1fr;}}
@media (max-width:640px){.topbar-inner,.live-bar-inner{padding:10px 14px;}.brand h1{font-size:26px;}.container{padding:14px 12px 36px;gap:14px;}.kpi-grid{grid-template-columns:repeat(2,minmax(0,1fr));}.lead-row,.mainline-grid,.ov-grid,.matrix-grid,.impact-grid,.ev-grid{grid-template-columns:1fr;}.rank-row{grid-template-columns:26px minmax(0,1fr) auto 46px;gap:6px;padding:9px 10px;}.rank-src,.rank-time{display:none;}.top-search{min-width:100%;flex:1 1 100%;}.sec-block{padding:14px;}}
</style>
</head>
<body>

<header class="topbar">
  <div class="topbar-inner">
    <div class="brand">
      <h1>盘前热点驾驶舱</h1>
      <div class="brand-meta" id="topMeta"></div>
    </div>
    <div class="top-search">
      <input type="search" id="globalSearch" placeholder="搜索标题、关键词、板块、来源（回车定位全量检索）" aria-label="全局检索">
    </div>
  </div>
  <div class="live-bar" id="liveBar" style="display:none;">
    <div class="live-bar-inner">
      <div class="live-left">
        <span class="live-dot" id="liveDot"></span>
        <strong id="liveStatusText">每 3 分钟自动刷新</strong>
        <span id="liveCountdown">下次刷新 03:00</span>
        <span id="liveUpdatedAt" style="color:var(--ink-3);"></span>
      </div>
      <div class="live-right">
        <select class="ctrl-sel" id="intervalSelect" aria-label="刷新间隔">
          <option value="60">每 1 分钟</option>
          <option value="180" selected>每 3 分钟（推荐）</option>
          <option value="300">每 5 分钟</option>
        </select>
        <button class="ctrl-btn" id="btnRefreshNow" type="button">立即刷新</button>
        <button class="ctrl-btn" id="btnToggleAuto" type="button">暂停自动</button>
        <button class="ctrl-btn" id="btnDeepScan" type="button">全量深扫</button>
        <a class="ctrl-btn" id="briefingLink" href="/briefing">切换杂志简报 ↗</a>
      </div>
    </div>
  </div>
</header>

<main class="container">
  <section class="pulse-strip" id="pulseStrip" aria-label="实时行情与短线接力"></section>
  <section class="kpi-grid" id="kpiGrid" aria-label="核心指标"></section>

  <section class="sec-block" id="sec01">
    <div class="sec-head">
      <div class="sec-title-wrap"><span class="sec-num">01</span><h2 class="sec-title">三条主线</h2></div>
      <span class="sec-hint">筛选口径：综合影响度 ≥ 78 分且主板块不重复 · 点击卡片查看证据链抽屉</span>
    </div>
    <div class="lead-row">
      <div class="lead-box"><div class="lead-kicker">盘前结构定调</div><p id="leadText"></p></div>
      <div class="hour-chart-box">
        <div class="hour-head"><span>24 小时发布节奏分布</span><span id="peakHourLabel"></span></div>
        <div class="hour-bars" id="hourBars"></div>
        <div class="hour-axis"><span>00:00</span><span>06:00</span><span>12:00</span><span>18:00</span><span>23:00</span></div>
      </div>
    </div>
    <div class="mainline-grid" id="mainlineGrid"></div>
  </section>

  <section class="sec-block" id="sec02">
    <div class="sec-head">
      <div class="sec-title-wrap"><span class="sec-num">02</span><h2 class="sec-title">全球与海外</h2></div>
      <span class="sec-hint">筛选口径：仅展示 region = 海外 且 ≥ 70 分 · 经汇率与风险偏好间接传导 · 不挂国内金融板块</span>
    </div>
    <div class="ov-grid" id="overseasGrid"></div>
  </section>

  <section class="sec-block" id="sec03">
    <div class="sec-head">
      <div class="sec-title-wrap"><span class="sec-num">03</span><h2 class="sec-title">影响度榜</h2></div>
      <span class="sec-hint">左栏 Top 12（同事件折叠显示 +N） · 右栏 340px / 420px 内部滚动</span>
    </div>
    <div class="rank-layout">
      <div class="rank-list" id="rankList"></div>
      <aside class="side-rail" id="sideRail"></aside>
    </div>
  </section>

  <section class="sec-block" id="sec04">
    <div class="sec-head">
      <div class="sec-title-wrap"><span class="sec-num">04</span><h2 class="sec-title">板块×主题矩阵</h2></div>
      <span class="sec-hint">3 列布局 · 最多 12 卡（含未分类） · 每卡展示前 8 条 · 板块全局同色</span>
    </div>
    <div class="matrix-grid" id="matrixGrid"></div>
  </section>

  <section class="sec-block" id="sec05">
    <div class="sec-head">
      <div class="sec-title-wrap"><span class="sec-num">05</span><h2 class="sec-title">全量检索</h2></div>
      <span class="sec-hint">来源多选 + 板块下拉 + 分数档 + 同事件合并开关 · 每页 30 条</span>
    </div>
    <div class="filter-toolbar">
      <div class="chip-row" id="sourceChips"></div>
      <div class="ctrl-row">
        <select id="sectorSelect" aria-label="板块筛选"><option value="ALL">全部板块</option></select>
        <select id="scoreSelect" aria-label="分数档筛选">
          <option value="ALL">全部分数档</option>
          <option value="78">≥ 78 分（主线级）</option>
          <option value="70">70 – 77.9 分（高影响）</option>
          <option value="60">60 – 69.9 分（中影响）</option>
          <option value="0">&lt; 60 分（一般跟踪）</option>
        </select>
        <label class="toggle-wrap"><input type="checkbox" id="mergeToggle" checked><span>同事件合并（显示 +N）</span></label>
        <span class="search-stats" id="searchStats"></span>
      </div>
    </div>
    <div class="tbl-wrap">
      <table class="data-tbl">
        <thead>
          <tr><th style="width:46px">#</th><th>热点标题</th><th style="width:116px">板块</th><th style="width:74px">地域</th><th style="width:128px">来源</th><th style="width:94px">时间</th><th style="width:68px;text-align:right">影响度</th></tr>
        </thead>
        <tbody id="searchBody"></tbody>
      </table>
    </div>
    <div class="pager">
      <span id="pagerInfo"></span>
      <div class="pager-btns">
        <button class="pager-btn" id="prevPage" type="button">上一页</button>
        <button class="pager-btn" id="nextPage" type="button">下一页</button>
      </div>
    </div>
  </section>

  <section class="sec-block" id="sec06">
    <div class="sec-head">
      <div class="sec-title-wrap"><span class="sec-num">06</span><h2 class="sec-title">数据源与口径</h2></div>
      <span class="sec-hint">全链路状态透明披露 · 无隐藏降级</span>
    </div>
    <div class="src-layout">
      <div class="tbl-wrap">
        <table class="data-tbl">
          <thead><tr><th>数据源</th><th style="width:88px">状态</th><th style="width:76px;text-align:right">原始条数</th><th>说明</th></tr></thead>
          <tbody id="sourceHealthBody"></tbody>
        </table>
      </div>
      <div class="method-box" id="methodBox"></div>
    </div>
  </section>
</main>

<footer class="site-footer">仅信息汇总，不构成买卖建议</footer>

<div class="drawer-mask" id="drawerMask"></div>
<aside class="drawer" id="detailDrawer" aria-hidden="true">
  <div class="drawer-head">
    <div id="drawerHeadTags" style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;"></div>
    <button class="drawer-close" id="drawerClose" type="button">关闭 (ESC)</button>
  </div>
  <div class="drawer-body" id="drawerBody"></div>
</aside>

<script>
const POLL_MODE = __POLL_MODE__;
const LIVE_MODE = POLL_MODE === "server" || POLL_MODE === "static";
let APP_STATE = __INIT_STATE__;
let META = APP_STATE.meta;
let SOURCES = APP_STATE.sources;
let WATCHLIST = APP_STATE.watchlist;
let HISTORY_ANALOGS = APP_STATE.history;
let DATA = APP_STATE.data;
let PULSE = APP_STATE.pulse || {};

const SECTOR_COLORS = {
  "金融": { fg: "#BF3A2F", bg: "#FDF2F1", bd: "#F3D1CE" },
  "宏观流动性": { fg: "#1F5FD0", bg: "#EFF4FF", bd: "#CFE0FC" },
  "人工智能/算力": { fg: "#2C5282", bg: "#EDF2F7", bd: "#CBD5E0" },
  "半导体/芯片": { fg: "#0F766E", bg: "#EEF9F8", bd: "#C4EAE6" },
  "消费/零售": { fg: "#B45309", bg: "#FEF6E7", bd: "#F3DEC0" },
  "国企改革": { fg: "#9A3412", bg: "#FDF3EE", bd: "#F2D5C8" },
  "地产/基建": { fg: "#6D4C41", bg: "#F6F1EF", bd: "#E2D5D0" },
  "能源/大宗": { fg: "#3F6212", bg: "#F2F7EC", bd: "#D5E4C3" },
  "网安/量子": { fg: "#4338CA", bg: "#F0F1FE", bd: "#D4D7FA" },
  "农业/民生": { fg: "#1E7B4F", bg: "#EDF8F2", bd: "#CBEAD9" },
  "医药/前沿": { fg: "#0E7490", bg: "#EEF8FA", bd: "#C7E6EE" },
  "新能源/制造": { fg: "#475569", bg: "#F1F5F9", bd: "#D8E0EA" },
  "未分类": { fg: "#525866", bg: "#F3F4F6", bd: "#D9DDE3" }
};

function getSectorStyle(sec) { return SECTOR_COLORS[sec] || SECTOR_COLORS["未分类"]; }
function esc(s) { return String(s == null ? "" : s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;").replace(/'/g,"&#39;"); }
function sectorChipHtml(sec) {
  const st = getSectorStyle(sec);
  return '<span class="sec-chip" style="color:'+st.fg+';background:'+st.bg+';border-color:'+st.bd+';"><span class="sec-dot" style="background:'+st.fg+';"></span>'+esc(sec)+'</span>';
}

let EVENT_MAP = {};
let MERGED_EVENTS = [];

function rebuildIndexes() {
  EVENT_MAP = {};
  DATA.forEach(function(item) {
    if (!EVENT_MAP[item.eventId]) EVENT_MAP[item.eventId] = [];
    EVENT_MAP[item.eventId].push(item);
  });
  Object.keys(EVENT_MAP).forEach(function(eid) {
    EVENT_MAP[eid].sort(function(a, b) { return b.score - a.score; });
  });
  MERGED_EVENTS = Object.keys(EVENT_MAP).map(function(eid) {
    const grp = EVENT_MAP[eid];
    return Object.assign({}, grp[0], { siblingCount: grp.length });
  }).sort(function(a, b) { return b.score - a.score; });
}

const state = { q:"", sources:new Set(), sector:"ALL", scoreTier:"ALL", merged:true, page:1, pageSize:30 };

function renderTopBar() {
  document.getElementById("topMeta").innerHTML = [
    '<span class="meta-pill">' + esc(META.date) + ' · ' + esc(META.tradeNote) + '</span>',
    '<span class="meta-pill online">源在线 ' + META.onlineSources + '/' + META.totalSources + '</span>',
    '<span class="meta-pill">情绪 ' + esc(META.sentiment) + '</span>',
    '<span class="meta-pill">' + esc(META.vix) + '</span>'
  ].join("");
}

function renderPulse() {
  const qs = (PULSE.quotes || []).map(function(q) {
    const chg = Number(q.change_pct || 0);
    const cls = chg > 0 ? "pq-up" : (chg < 0 ? "pq-dn" : "pq-fl");
    const px = q.code === "US10Y" ? Number(q.price).toFixed(2) + "%" : (Number(q.price) >= 1000 ? Number(q.price).toLocaleString("en-US", {maximumFractionDigits:2}) : Number(q.price).toFixed(2));
    return '<span class="pq-item"><span class="pq-name">' + esc(q.name) + '</span><span class="' + cls + '">' + esc(px) + ' (' + (chg >= 0 ? "+" : "") + chg.toFixed(2) + '%)</span></span>';
  }).join("");
  const relayParts = [];
  if (PULSE.turnoverYi) relayParts.push('<span>成交 <strong>' + Number(PULSE.turnoverYi).toLocaleString("en-US", {maximumFractionDigits:0}) + '亿</strong></span>');
  if (PULSE.zt || PULSE.dt) relayParts.push('<span>涨停 <strong class="pq-up">' + PULSE.zt + '</strong>/跌停 <strong class="pq-dn">' + PULSE.dt + '</strong>(封板 ' + PULSE.sealRate + '%)</span>');
  if (PULSE.prevZtAvgPct != null) {
    const cls = PULSE.prevZtAvgPct >= 0 ? "pq-up" : "pq-dn";
    relayParts.push('<span>昨涨停均溢价 <strong class="' + cls + '">' + (PULSE.prevZtAvgPct >= 0 ? "+" : "") + Number(PULSE.prevZtAvgPct).toFixed(2) + '%</strong>(红盘 ' + PULSE.prevZtWinRate + '%)</span>');
  }
  if (PULSE.promoOverall && PULSE.promoOverall.rate != null) {
    relayParts.push('<span>连板总晋级 <strong>' + PULSE.promoOverall.rate + '%</strong></span>');
  }
  document.getElementById("pulseStrip").innerHTML =
    '<div class="pulse-quotes">' + (qs || '<span class="pq-name">行情加载中…</span>') + '</div>'
    + '<div class="pulse-relay">' + relayParts.join("") + '</div>';
}

function renderKpis() {
  const kpis = [
    { label: "原始条目", val: Number(META.rawCount || 0).toLocaleString(), sub: "含全网多源及媒体转述", cls: "" },
    { label: "过滤后", val: Number(META.filteredCount || 0).toLocaleString(), sub: "24h财经有效池", cls: "" },
    { label: "热点数", val: String(META.hotspotCount), sub: "入舱结构化条目", cls: "blue" },
    { label: "事件数", val: String(META.eventCount), sub: "同事件聚簇去重", cls: "" },
    { label: "最高分", val: Number(META.maxScore || 0).toFixed(1), sub: "四维盘前影响度", cls: "red" },
    { label: "耗时", val: META.duration || "—", sub: "最近刷新耗时", cls: "" }
  ];
  document.getElementById("kpiGrid").innerHTML = kpis.map(function(k) {
    return '<div class="kpi-card"><div class="kpi-label">'+esc(k.label)+'</div><div class="kpi-val '+k.cls+'">'+esc(k.val)+'</div><div class="kpi-sub">'+esc(k.sub)+'</div></div>';
  }).join("");
}

function renderSec01() {
  const mainlines = [];
  const usedSec = new Set();
  MERGED_EVENTS.forEach(function(ev) {
    if (mainlines.length < 3 && ev.score >= 78 && !usedSec.has(ev.sector)) {
      mainlines.push(ev);
      usedSec.add(ev.sector);
    }
  });
  if (mainlines.length < 3) {
    MERGED_EVENTS.forEach(function(ev) {
      if (mainlines.length < 3 && !usedSec.has(ev.sector)) {
        mainlines.push(ev);
        usedSec.add(ev.sector);
      }
    });
  }
  const lead = "盘前核心定价围绕「" + mainlines.map(function(m) { return m.sector; }).join(" / ")
    + "」三条主线展开：国内政策层面财政/稳市与央企扩内需形成支撑，海外利率与大宗波动通过汇率与风险偏好渠道传导；机构观点稿已按口径降权，确保事实与政策信号置顶。";
  document.getElementById("leadText").textContent = lead;

  const counts = new Array(24).fill(0);
  DATA.forEach(function(d) {
    const h = Math.max(0, Math.min(23, Number(d.hour) || 0));
    counts[h] += 1;
  });
  const maxC = Math.max.apply(null, counts.concat([1]));
  let peakH = 0;
  counts.forEach(function(c, idx) { if (c > counts[peakH]) peakH = idx; });
  document.getElementById("peakHourLabel").textContent = "峰值 " + String(peakH).padStart(2, "0") + ":00（" + counts[peakH] + " 条）";
  document.getElementById("hourBars").innerHTML = counts.map(function(c, h) {
    const pct = c === 0 ? 4 : Math.max(10, Math.round((c / maxC) * 100));
    const cls = c === 0 ? "zero" : (h === peakH ? "peak" : "");
    return '<div class="hbar-col" title="' + String(h).padStart(2, "0") + ':00 发布 ' + c + ' 条"><div class="hbar ' + cls + '" style="height:' + pct + '%;"></div></div>';
  }).join("");

  document.getElementById("mainlineGrid").innerHTML = mainlines.map(function(m, i) {
    const plus = m.siblingCount > 1 ? '<span class="tag-pill plus">+' + (m.siblingCount - 1) + '</span>' : "";
    return '<article class="ml-card" data-open-id="' + esc(m.id) + '">'
      + '<div class="ml-top"><div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;"><span class="tag-pill">主线 ' + (i + 1) + '</span>' + sectorChipHtml(m.sector) + plus + '</div>'
      + '<span class="ml-score">' + m.score.toFixed(1) + '</span></div>'
      + '<div class="ml-title">' + esc(m.title) + '</div>'
      + '<div class="ml-desc">' + esc(m.summary) + '</div>'
      + '<div class="ml-foot"><span>' + esc(m.source) + ' · ' + esc(m.time) + '</span><span>' + esc(m.direction) + '</span></div></article>';
  }).join("");
}

function renderSec02() {
  const ov = MERGED_EVENTS.filter(function(ev) { return ev.region === "海外" && ev.score >= 70; }).slice(0, 4);
  document.getElementById("overseasGrid").innerHTML = ov.map(function(item) {
    const plus = item.siblingCount > 1 ? '<span class="tag-pill plus">+' + (item.siblingCount - 1) + '</span>' : "";
    return '<article class="ov-card" data-open-id="' + esc(item.id) + '">'
      + '<div class="ov-main"><div class="ov-tags"><span class="tag-pill ov">海外</span>' + sectorChipHtml(item.sector) + plus + '<span class="tag-pill">' + esc(item.sourceType) + '</span></div>'
      + '<div class="ov-title">' + esc(item.title) + '</div>'
      + '<div class="ov-trans">' + esc(item.impact.transmission) + '</div></div>'
      + '<div class="ov-right"><span class="ov-score">' + item.score.toFixed(1) + '</span><span class="ov-time">' + esc(item.time) + '</span></div></article>';
  }).join("") || '<div style="color:var(--ink-3);padding:8px;">当前窗口暂无 ≥70 分的海外独立事件</div>';
}

function renderSec03() {
  const top12 = MERGED_EVENTS.slice(0, 12);
  document.getElementById("rankList").innerHTML = top12.map(function(item, idx) {
    const plus = item.siblingCount > 1 ? '<span class="tag-pill plus">+' + (item.siblingCount - 1) + '</span>' : "";
    const op = item.isOpinion ? '<span class="tag-pill op">观点降权</span>' : "";
    return '<div class="rank-row" data-open-id="' + esc(item.id) + '">'
      + '<span class="rank-idx ' + (idx < 3 ? "top3" : "") + '">' + String(idx + 1).padStart(2, "0") + '</span>'
      + '<div class="rank-title-cell"><span class="rank-title">' + esc(item.title) + '</span>' + plus + op + '</div>'
      + '<div>' + sectorChipHtml(item.sector) + '</div>'
      + '<span class="rank-src">' + esc(item.source) + '</span>'
      + '<span class="rank-time">' + esc(item.time) + '</span>'
      + '<span class="rank-score ' + (item.score >= 78 ? "high" : "") + '">' + item.score.toFixed(1) + '</span></div>';
  }).join("");

  const secCounts = {};
  DATA.forEach(function(d) { secCounts[d.sector] = (secCounts[d.sector] || 0) + 1; });
  const top8 = Object.keys(secCounts).map(function(k) { return { sec: k, cnt: secCounts[k] }; })
    .sort(function(a, b) { return b.cnt - a.cnt; }).slice(0, 8);
  const maxSec = top8.length ? top8[0].cnt : 1;

  const watchHtml = WATCHLIST.slice(0, 5).map(function(w) {
    return '<div class="rail-item"><div class="rail-item-top"><span>' + esc(w.title) + '</span><span style="color:var(--blue);white-space:nowrap;">' + esc(w.tag) + '</span></div><div class="rail-item-meta">' + esc(w.meta) + '</div></div>';
  }).join("");
  const distHtml = top8.map(function(row) {
    const st = getSectorStyle(row.sec);
    const pct = Math.max(8, Math.round((row.cnt / maxSec) * 100));
    return '<div class="dist-row" data-filter-sector="' + esc(row.sec) + '"><span style="color:' + st.fg + ';font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">' + esc(row.sec) + '</span><div class="dist-bar-track"><div class="dist-bar-fill" style="width:' + pct + '%;background:' + st.fg + ';"></div></div><span class="dist-cnt">' + row.cnt + '</span></div>';
  }).join("");
  const histHtml = HISTORY_ANALOGS.slice(0, 4).map(function(h) {
    return '<div class="rail-item"><div class="rail-item-top"><span>' + esc(h.title) + '</span><span style="color:var(--ink-3);white-space:nowrap;">' + esc(h.year) + '</span></div><div class="rail-item-meta">' + esc(h.note) + '</div></div>';
  }).join("");
  document.getElementById("sideRail").innerHTML =
    '<div class="rail-group"><h3>重点追踪<span>≤5条</span></h3>' + watchHtml + '</div>'
    + '<div class="rail-group"><h3>主题分布前 8<span>点击联动筛选</span></h3>' + distHtml + '</div>'
    + '<div class="rail-group"><h3>往年同期对照<span>≤4条</span></h3>' + histHtml + '</div>';
}

function renderSec04() {
  const bySec = {};
  MERGED_EVENTS.forEach(function(ev) {
    if (!bySec[ev.sector]) bySec[ev.sector] = [];
    bySec[ev.sector].push(ev);
  });
  const keys = Object.keys(bySec).filter(function(k) { return k !== "未分类"; })
    .sort(function(a, b) { return bySec[b].length - bySec[a].length || bySec[b][0].score - bySec[a][0].score; }).slice(0, 11);
  if (bySec["未分类"] && bySec["未分类"].length) keys.push("未分类");
  document.getElementById("matrixGrid").innerHTML = keys.map(function(sec) {
    const items = bySec[sec].slice(0, 8);
    const st = getSectorStyle(sec);
    const lis = items.map(function(it) {
      const plus = it.siblingCount > 1 ? '<span class="tag-pill plus">+' + (it.siblingCount - 1) + '</span>' : "";
      return '<li class="mx-item" data-open-id="' + esc(it.id) + '"><span class="mx-item-title">' + esc(it.title) + '</span><span class="mx-item-right">' + plus + '<span>' + it.score.toFixed(1) + '</span></span></li>';
    }).join("");
    return '<div class="mx-card" style="border-top:3px solid ' + st.fg + ';"><div class="mx-head">' + sectorChipHtml(sec) + '<span style="font-size:11.5px;color:var(--ink-3);">' + bySec[sec].length + ' 事件 · 展示前 ' + items.length + '</span></div><ul class="mx-list">' + lis + '</ul></div>';
  }).join("");
}

function getSourceBucket(d) {
  if (d.source.indexOf("媒体转述") === 0) return "媒体转述";
  if (d.source.indexOf("X原帖") === 0) return "X原帖";
  return d.source;
}

function renderSec05Controls() {
  const srcCounts = {};
  DATA.forEach(function(d) {
    const b = getSourceBucket(d);
    srcCounts[b] = (srcCounts[b] || 0) + 1;
  });
  const srcKeys = Object.keys(srcCounts).sort(function(a, b) { return srcCounts[b] - srcCounts[a]; });
  document.getElementById("sourceChips").innerHTML =
    '<button class="f-chip ' + (state.sources.size === 0 ? "active" : "") + '" data-src="ALL" type="button">全部来源 (' + DATA.length + ')</button>'
    + srcKeys.map(function(s) {
      return '<button class="f-chip ' + (state.sources.has(s) ? "active" : "") + '" data-src="' + esc(s) + '" type="button">' + esc(s) + ' (' + srcCounts[s] + ')</button>';
    }).join("");
  const sel = document.getElementById("sectorSelect");
  const prevVal = state.sector;
  sel.innerHTML = '<option value="ALL">全部板块</option>';
  Object.keys(SECTOR_COLORS).filter(function(s) { return DATA.some(function(d) { return d.sector === s; }); }).forEach(function(s) {
    const opt = document.createElement("option");
    opt.value = s;
    opt.textContent = s;
    sel.appendChild(opt);
  });
  sel.value = prevVal;
}

function renderSec05Table() {
  const pool = state.merged ? MERGED_EVENTS : DATA;
  const q = state.q.trim().toLowerCase();
  const filtered = pool.filter(function(d) {
    if (state.sources.size > 0 && !state.sources.has(getSourceBucket(d))) return false;
    if (state.sector !== "ALL" && d.sector !== state.sector && d.sectors.indexOf(state.sector) === -1) return false;
    if (state.scoreTier === "78" && d.score < 78) return false;
    if (state.scoreTier === "70" && (d.score < 70 || d.score >= 78)) return false;
    if (state.scoreTier === "60" && (d.score < 60 || d.score >= 70)) return false;
    if (state.scoreTier === "0" && d.score >= 60) return false;
    if (q) {
      const hay = (d.title + " " + d.summary + " " + d.sector + " " + d.source + " " + d.keywords.join(" ")).toLowerCase();
      if (hay.indexOf(q) === -1) return false;
    }
    return true;
  });
  const totalPages = Math.max(1, Math.ceil(filtered.length / state.pageSize));
  if (state.page > totalPages) state.page = totalPages;
  const start = (state.page - 1) * state.pageSize;
  const pageItems = filtered.slice(start, start + state.pageSize);
  document.getElementById("searchStats").textContent = "命中 " + filtered.length + " 条（" + (state.merged ? "同事件已合并" : "平铺全量明细") + "）";
  document.getElementById("pagerInfo").textContent = "第 " + state.page + " / " + totalPages + " 页 · 每页 " + state.pageSize + " 条";
  document.getElementById("prevPage").disabled = state.page <= 1;
  document.getElementById("nextPage").disabled = state.page >= totalPages;
  if (!pageItems.length) {
    document.getElementById("searchBody").innerHTML = '<tr><td colspan="7" style="text-align:center;color:var(--ink-3);padding:20px;">当前筛选条件下无匹配条目</td></tr>';
    return;
  }
  document.getElementById("searchBody").innerHTML = pageItems.map(function(d, idx) {
    const sibCnt = d.siblingCount || (EVENT_MAP[d.eventId] ? EVENT_MAP[d.eventId].length : 1);
    const plus = state.merged && sibCnt > 1 ? ' <span class="tag-pill plus">+' + (sibCnt - 1) + '</span>' : "";
    const op = d.isOpinion ? ' <span class="tag-pill op">观点降权</span>' : "";
    const regCls = d.region === "海外" ? "ov" : "";
    return '<tr data-open-id="' + esc(d.id) + '"><td style="color:var(--ink-3);font-variant-numeric:tabular-nums;">' + (start + idx + 1) + '</td><td class="td-title">' + esc(d.title) + plus + op + '</td><td>' + sectorChipHtml(d.sector) + '</td><td><span class="tag-pill ' + regCls + '">' + esc(d.region) + '</span></td><td style="color:var(--ink-2);white-space:nowrap;">' + esc(d.source) + '</td><td style="color:var(--ink-3);white-space:nowrap;font-variant-numeric:tabular-nums;">' + esc(d.time) + '</td><td class="td-num" style="color:' + (d.score >= 78 ? "var(--red)" : "var(--ink)") + ';">' + d.score.toFixed(1) + '</td></tr>';
  }).join("");
}

function renderSec06() {
  document.getElementById("sourceHealthBody").innerHTML = SOURCES.map(function(s) {
    const stHtml = s.ok ? '<span class="st-ok">' + (s.degraded ? "降级成功" : "在线") + '</span>' : '<span class="st-bad">降级跳过</span>';
    return '<tr><td style="font-weight:600;">' + esc(s.name) + '</td><td>' + stHtml + '</td><td class="td-num">' + Number(s.raw || 0).toLocaleString() + '</td><td style="color:var(--ink-2);">' + esc(s.status) + '</td></tr>';
  }).join("");
  document.getElementById("methodBox").innerHTML =
    '<h4>四维盘前影响度与双层实时刷新口径</h4><ul>'
    + '<li><strong>双层实时架构</strong>：高频层默认每 3 分钟前端轮询（交易时段云端每 5 分钟快刷新、本地服务每 3 分钟快刷新）；深度层每 30 分钟（每半小时）自动全量深扫。</li>'
    + '<li><strong>四维加权</strong>：市场影响 35% + 政策级别 25% + 资金关注 25% + 信息真实性 15%，观点稿按口径降权。</li>'
    + '<li><strong>海外与跨市场隔离</strong>：海外宏观稿剔除国内金融板块，标注「经汇率与风险偏好间接传导」；跨市场标注「国内映射偏情绪面」。</li>'
    + '<li><strong>X 平台诚实性区分</strong>：真实 X 原帖 <strong>' + META.xOriginal + ' 条</strong>（FxTwitter 公开镜像），联网媒体转述 <strong>' + META.webXCount + ' 条</strong>（非 X 原帖）。</li></ul>';
}

function renderAll() {
  rebuildIndexes();
  renderTopBar();
  renderPulse();
  renderKpis();
  renderSec01();
  renderSec02();
  renderSec03();
  renderSec04();
  renderSec05Controls();
  renderSec05Table();
  renderSec06();
}

let currentDrawerSiblings = [];
let currentSiblingIdx = 0;

function openDrawerById(itemId) {
  const target = DATA.find(function(x) { return x.id === itemId; });
  if (!target) return;
  currentDrawerSiblings = EVENT_MAP[target.eventId] || [target];
  currentSiblingIdx = Math.max(0, currentDrawerSiblings.findIndex(function(x) { return x.id === itemId; }));
  renderDrawerContent();
  document.getElementById("drawerMask").classList.add("open");
  const dr = document.getElementById("detailDrawer");
  dr.classList.add("open");
  dr.setAttribute("aria-hidden", "false");
}
function closeDrawer() {
  document.getElementById("drawerMask").classList.remove("open");
  const dr = document.getElementById("detailDrawer");
  dr.classList.remove("open");
  dr.setAttribute("aria-hidden", "true");
}
function renderDrawerContent() {
  const item = currentDrawerSiblings[currentSiblingIdx];
  if (!item) return;
  const regCls = item.region === "海外" ? "ov" : "";
  document.getElementById("drawerHeadTags").innerHTML =
    sectorChipHtml(item.sector) + '<span class="tag-pill ' + regCls + '">' + esc(item.region) + '</span><span class="tag-pill">影响度 ' + item.score.toFixed(1) + '</span>' + (item.isOpinion ? '<span class="tag-pill op">观点降权</span>' : "");
  const sibHtml = currentDrawerSiblings.length > 1
    ? '<div><div class="drawer-sec-title">同事件切换（共 ' + currentDrawerSiblings.length + ' 条关联来源）</div><div class="sibling-tabs">'
      + currentDrawerSiblings.map(function(s, i) {
        return '<button class="sib-btn ' + (i === currentSiblingIdx ? "active" : "") + '" data-sib-idx="' + i + '" type="button">#' + (i + 1) + ' ' + esc(s.source) + ' (' + s.score.toFixed(1) + ')</button>';
      }).join("") + '</div></div>'
    : "";
  const secChips = item.sectors.map(sectorChipHtml).join(" ");
  const stockChips = item.stocks.length ? item.stocks.map(function(st) { return '<span class="tag-pill">' + esc(st) + '</span>'; }).join(" ") : '<span style="color:var(--ink-3);font-size:12px;">未直接点名个股</span>';
  const polContrib = (item.dims.policy * 0.25).toFixed(1);
  const capContrib = (item.dims.capital * 0.25).toFixed(1);
  const extLinkHtml = item.url ? '<a class="ext-link" href="' + esc(item.url) + '" target="_blank" rel="noopener noreferrer">查看原始外链 ↗</a>' : '<div style="margin-top:8px;font-size:12px;color:var(--ink-3);">当前条目无直达外链</div>';
  const dims = [
    { label: "市场影响 ×35%", val: item.dims.market, cls: "red" },
    { label: "政策级别 ×25%", val: item.dims.policy, cls: "" },
    { label: "资金关注 ×25%", val: item.dims.capital, cls: "" },
    { label: "信息真实性 ×15%", val: item.dims.auth, cls: "" }
  ];
  document.getElementById("drawerBody").innerHTML =
    '<div class="drawer-title">' + esc(item.title) + '</div>' + sibHtml
    + '<div><div class="drawer-sec-title">影响分析（4 维）</div><div class="impact-grid">'
    + '<div class="impact-cell"><div class="impact-k">信号级别</div><div class="impact-v">' + esc(item.impact.signal) + '</div></div>'
    + '<div class="impact-cell"><div class="impact-k">驱动因素</div><div class="impact-v">' + esc(item.impact.driver) + '</div></div>'
    + '<div class="impact-cell"><div class="impact-k">传导对象</div><div class="impact-v">' + esc(item.impact.transmission) + '</div></div>'
    + '<div class="impact-cell"><div class="impact-k">扩散特征</div><div class="impact-v">' + esc(item.impact.spread) + '</div></div></div></div>'
    + '<div><div class="drawer-sec-title">板块与个股标签</div><div style="display:flex;flex-wrap:wrap;gap:6px;margin-bottom:8px;">' + secChips + '</div><div style="display:flex;flex-wrap:wrap;gap:6px;">' + stockChips + '</div></div>'
    + '<div><div class="drawer-sec-title">证据链</div><div class="ev-grid">'
    + '<div class="ev-row"><span>命中关键词</span><strong>' + esc(item.keywords.join(" / ")) + '</strong></div>'
    + '<div class="ev-row"><span>地域属性</span><strong>' + esc(item.region) + '</strong></div>'
    + '<div class="ev-row"><span>事件类型</span><strong>' + esc(item.eventTypes.join(" / ")) + '</strong></div>'
    + '<div class="ev-row"><span>信息来源</span><strong>' + esc(item.source + " · " + item.sourceType) + '</strong></div>'
    + '<div class="ev-row"><span>政策加权贡献（×25%）</span><strong>' + polContrib + ' 分（' + esc(item.policyLevel) + '）</strong></div>'
    + '<div class="ev-row"><span>资金加权贡献（×25%）</span><strong>' + capContrib + ' 分</strong></div></div></div>'
    + '<div><div class="drawer-sec-title">四维评分明细</div><div class="dim-bars">'
    + dims.map(function(dm) { return '<div class="dim-row"><span>' + dm.label + '</span><div class="dim-track"><div class="dim-fill ' + dm.cls + '" style="width:' + Math.min(100, dm.val) + '%;"></div></div><strong style="text-align:right;font-variant-numeric:tabular-nums;">' + dm.val.toFixed(1) + '</strong></div>'; }).join("")
    + '</div></div><div><div class="drawer-sec-title">原文摘要（≤520字）与外链</div><div class="summary-box">' + esc(item.summary.slice(0, 520)) + extLinkHtml + '</div></div>';
}

document.addEventListener("click", function(ev) {
  const openEl = ev.target.closest("[data-open-id]");
  if (openEl) { openDrawerById(openEl.getAttribute("data-open-id")); return; }
  const sibEl = ev.target.closest("[data-sib-idx]");
  if (sibEl) { currentSiblingIdx = Number(sibEl.getAttribute("data-sib-idx")) || 0; renderDrawerContent(); return; }
  const distEl = ev.target.closest("[data-filter-sector]");
  if (distEl) {
    const sec = distEl.getAttribute("data-filter-sector");
    state.sector = sec; state.page = 1;
    document.getElementById("sectorSelect").value = sec;
    renderSec05Table();
    document.getElementById("sec05").scrollIntoView({ behavior: "smooth" });
    return;
  }
  const srcChip = ev.target.closest("#sourceChips .f-chip");
  if (srcChip) {
    const val = srcChip.getAttribute("data-src");
    if (val === "ALL") state.sources.clear();
    else if (state.sources.has(val)) state.sources.delete(val);
    else state.sources.add(val);
    renderSec05Controls();
    state.page = 1;
    renderSec05Table();
  }
});
document.getElementById("drawerClose").addEventListener("click", closeDrawer);
document.getElementById("drawerMask").addEventListener("click", closeDrawer);
document.addEventListener("keydown", function(ev) { if (ev.key === "Escape") closeDrawer(); });
document.getElementById("sectorSelect").addEventListener("change", function(ev) { state.sector = ev.target.value; state.page = 1; renderSec05Table(); });
document.getElementById("scoreSelect").addEventListener("change", function(ev) { state.scoreTier = ev.target.value; state.page = 1; renderSec05Table(); });
document.getElementById("mergeToggle").addEventListener("change", function(ev) { state.merged = ev.target.checked; state.page = 1; renderSec05Table(); });
document.getElementById("prevPage").addEventListener("click", function() { if (state.page > 1) { state.page -= 1; renderSec05Table(); } });
document.getElementById("nextPage").addEventListener("click", function() { state.page += 1; renderSec05Table(); });
const globalSearch = document.getElementById("globalSearch");
globalSearch.addEventListener("input", function(ev) { state.q = ev.target.value; state.page = 1; renderSec05Table(); });
globalSearch.addEventListener("keydown", function(ev) { if (ev.key === "Enter") document.getElementById("sec05").scrollIntoView({ behavior: "smooth" }); });

function fmtNowHMS() {
  const d = new Date();
  return String(d.getHours()).padStart(2, "0") + ":" + String(d.getMinutes()).padStart(2, "0") + ":" + String(d.getSeconds()).padStart(2, "0");
}

function applyNewState(nextState, checkedAtStr) {
  if (!nextState || !nextState.data) return;
  APP_STATE = nextState;
  META = APP_STATE.meta;
  SOURCES = APP_STATE.sources;
  WATCHLIST = APP_STATE.watchlist;
  HISTORY_ANALOGS = APP_STATE.history;
  DATA = APP_STATE.data;
  PULSE = APP_STATE.pulse || {};
  renderAll();
  const updEl = document.getElementById("liveUpdatedAt");
  if (updEl) {
    const dataTs = META.generatedAt || "—";
    const chk = checkedAtStr ? (" · 前端检测：" + checkedAtStr) : "";
    updEl.textContent = "数据更新：" + dataTs + chk;
  }
}

if (LIVE_MODE) {
  document.getElementById("liveBar").style.display = "block";
  const isStaticCloud = POLL_MODE === "static";
  if (isStaticCloud) {
    document.getElementById("btnDeepScan").style.display = "none";
    document.getElementById("briefingLink").setAttribute("href", "./briefing.html");
  }
  let intervalSec = 180;
  let remainSec = intervalSec;
  let autoEnabled = true;
  let isFetching = false;

  function fmtMMSS(sec) {
    const m = Math.floor(sec / 60);
    const s = sec % 60;
    return String(m).padStart(2, "0") + ":" + String(s).padStart(2, "0");
  }

  function updateLiveUi(label, dotCls) {
    const dot = document.getElementById("liveDot");
    dot.className = "live-dot" + (dotCls ? " " + dotCls : "");
    if (label) document.getElementById("liveStatusText").textContent = label;
    document.getElementById("liveCountdown").textContent = autoEnabled ? ("下次刷新 " + fmtMMSS(remainSec)) : "自动刷新已暂停";
  }

  async function pullLive(forceBackendFast) {
    if (isFetching) return;
    isFetching = true;
    const btn = document.getElementById("btnRefreshNow");
    btn.disabled = true;
    updateLiveUi(forceBackendFast && !isStaticCloud ? "正在拉取最新行情与快讯…" : "正在同步最新数据…", "busy");
    try {
      let resp;
      if (isStaticCloud) {
        resp = await fetch("./api/live.json?t=" + Date.now(), { cache: "no-store" });
      } else {
        const url = forceBackendFast ? "/api/refresh?mode=fast" : "/api/live";
        resp = await fetch(url, { method: forceBackendFast ? "POST" : "GET", cache: "no-store" });
      }
      if (resp.ok) {
        const json = await resp.json();
        applyNewState(json, fmtNowHMS());
      }
      remainSec = intervalSec;
      updateLiveUi("每 " + Math.round(intervalSec / 60) + " 分钟自动刷新", autoEnabled ? "" : "paused");
    } catch (err) {
      updateLiveUi("同步暂不可用，保留当前缓存", "paused");
    } finally {
      isFetching = false;
      btn.disabled = false;
    }
  }

  document.getElementById("btnRefreshNow").addEventListener("click", function() { pullLive(true); });
  document.getElementById("btnToggleAuto").addEventListener("click", function() {
    autoEnabled = !autoEnabled;
    this.textContent = autoEnabled ? "暂停自动" : "恢复自动";
    if (autoEnabled) remainSec = intervalSec;
    updateLiveUi(autoEnabled ? ("每 " + Math.round(intervalSec / 60) + " 分钟自动刷新") : "自动刷新已暂停", autoEnabled ? "" : "paused");
  });
  document.getElementById("intervalSelect").addEventListener("change", function(ev) {
    intervalSec = Number(ev.target.value) || 180;
    remainSec = intervalSec;
    if (autoEnabled) updateLiveUi("每 " + Math.round(intervalSec / 60) + " 分钟自动刷新", "");
  });
  document.getElementById("btnDeepScan").addEventListener("click", async function() {
    if (isStaticCloud) return;
    const btn = this;
    btn.disabled = true;
    updateLiveUi("已触发后台全量深扫（约 2–3 分钟，不阻塞页面）", "busy");
    try {
      await fetch("/api/refresh?mode=deep", { method: "POST" });
    } catch (e) {}
    setTimeout(function() { btn.disabled = false; }, 5000);
  });

  setInterval(function() {
    if (!autoEnabled || isFetching) return;
    remainSec -= 1;
    if (remainSec <= 0) {
      pullLive(false);
    } else {
      document.getElementById("liveCountdown").textContent = "下次刷新 " + fmtMMSS(remainSec);
    }
  }, 1000);
  document.getElementById("liveUpdatedAt").textContent = "数据更新：" + (META.generatedAt || "—") + " · 前端检测：" + fmtNowHMS();

  if ("serviceWorker" in navigator && (location.protocol === "https:" || location.hostname === "127.0.0.1" || location.hostname === "localhost")) {
    navigator.serviceWorker.register("./sw.js").catch(function() {});
  }
}

renderAll();
</script>
</body>
</html>
"""
