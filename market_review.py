# -*- coding: utf-8 -*-
"""
交易日盘面复盘与消息面热点对比模块
==================================
综合 GitHub 开源 A 股复盘 Skill 体系中结构最完整的四维框架：
  1. quantskills/skill-market-daily-review：交易日校验 → 指数/量能 → 市场广度 → 行业/概念轮动 → 资金流 → 风险提示
  2. quantskills/skill-b6-limitup-pool + simonlin1212/vibe-astock：涨停/跌停/炸板/封板率、连板天梯、涨停行业聚类、情绪周期定性（全部基于程序确定性计算，不编造数字）
  3. aifinlab/FinClaw (a-share-index-analysis)：六大宽基指数 + 主力/超大单资金流向
  4. 消息面 24h 热点 vs 盘面实况对比：识别「主线共振」「预期差/背离」「利空承压」「盘面暗线/资金先行」

仅做公开盘面统计与信息交叉比对，不构成任何投资或买卖建议。
"""
from __future__ import annotations

import html
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from typing import Any

import requests

from config import HTTP, TZ
from enhancers import bias_consistency
from processor import Hotspot, summarize_sectors

_INDICES_URL = (
    "https://push2.eastmoney.com/api/qt/ulist.np/get"
    "?fltt=2&fields=f2,f3,f4,f6,f12,f14,f104,f105,f106"
    "&secids=1.000001,0.399001,0.399006,1.000688,1.000300,1.000852"
)
_FFLOW_URL = (
    "https://push2.eastmoney.com/api/qt/stock/fflow/kline/get"
    "?lmt=1&klt=101&fields1=f1,f2,f3,f7&fields2=f51,f52,f53,f54,f55,f56&secid={secid}"
)
_IND_BOARDS_URL = (
    "https://push2.eastmoney.com/api/qt/clist/get"
    "?pn={pn}&pz=100&po=1&np=1&fltt=2&invt=2&fid=f3&fs=m:90+t:2+f:!50"
    "&fields=f12,f14,f3,f62,f104,f105,f128,f136"
)
_CONCEPT_BOARDS_URL = (
    "https://push2.eastmoney.com/api/qt/clist/get"
    "?pn=1&pz=100&po=1&np=1&fltt=2&invt=2&fid=f3&fs=m:90+t:3+f:!50"
    "&fields=f12,f14,f3,f62,f104,f105,f128,f136"
)
_ZT_POOL_URL = (
    "https://push2ex.eastmoney.com/getTopicZTPool"
    "?ut=7eea3edcaed734bea9cbfc24409ed989&dpt=wz.ztzt&Pageindex=0&pagesize=200&sort=fbt:asc&date={ymd}"
)
_DT_POOL_URL = (
    "https://push2ex.eastmoney.com/getTopicDTPool"
    "?ut=7eea3edcaed734bea9cbfc24409ed989&dpt=wz.ztzt&Pageindex=0&pagesize=200&sort=fund:asc&date={ymd}"
)
_ZB_POOL_URL = (
    "https://push2ex.eastmoney.com/getTopicZBPool"
    "?ut=7eea3edcaed734bea9cbfc24409ed989&dpt=wz.ztzt&Pageindex=0&pagesize=200&sort=fbt:asc&date={ymd}"
)
_YEST_ZT_POOL_URL = (
    "https://push2ex.eastmoney.com/getYesterdayZTPool"
    "?ut=7eea3edcaed734bea9cbfc24409ed989&dpt=wz.ztzt&Pageindex=0&pagesize=200&sort=zs:desc&date={ymd}"
)
_LHB_DETAIL_URL = (
    "https://datacenter-web.eastmoney.com/api/data/v1/get"
    "?sortColumns=BILLBOARD_NET_AMT,TRADE_DATE&sortTypes=-1,-1&pageSize=40&pageNumber=1"
    "&reportName=RPT_DAILYBILLBOARD_DETAILSNEW&columns=ALL"
    "&filter=(TRADE_DATE%3D%27{trade_date}%27)"
)
_LHB_INST_URL = (
    "https://datacenter-web.eastmoney.com/api/data/v1/get"
    "?sortColumns=NET_BUY_AMT&sortTypes=-1&pageSize=30&pageNumber=1"
    "&reportName=RPT_ORGANIZATION_TRADE_DETAILS&columns=ALL"
    "&filter=(TRADE_DATE%3D%27{trade_date}%27)"
)
_SINA_HY_URL = "https://vip.stock.finance.sina.com.cn/q/view/newSinaHy.php"
_SINA_CONCEPT_URL = "https://money.finance.sina.com.cn/q/view/newFLJK.php?param=class"

_META_CONCEPTS = {
    "昨日涨停", "昨日连板", "昨日触板", "昨日涨停_含一字", "昨日连板_含一字",
    "ST股", "百元股", "融资融券", "深股通", "沪股通", "富时罗素", "标普概念",
    "MSCI中国", "中证500", "转债标的", "机构重仓", "HS300_", "上证50_", "创业板综",
    "沪企改革", "内资昨日", "标准普尔", "深成500", "中证1000", "专精特新",
    "科创50", "三板精选", "恒大概念", "次新股", "其它行业",
}
_SINA_SKIP_INDS = {"次新股", "其它行业"}

_LEVEL_SUFFIX_RE = re.compile(r"[ⅠⅡⅢⅣ]+$")

# 22 类消息面板块 -> 东财/新浪行业与概念板块关键词映射（用于消息面与盘面交叉比对）
SECTOR_TO_BOARD_KEYWORDS: dict[str, list[str]] = {
    "半导体/芯片": ["半导体", "芯片", "集成电路", "存储", "光刻", "封装", "电子器件", "海思"],
    "人工智能/算力": ["算力", "AI", "人工智能", "软件", "IT服务", "计算机", "光模块", "CPO", "通信", "电子", "电子信息"],
    "新能源/光伏": ["光伏", "风电", "电网", "电力设备", "电源设备", "发电设备", "电力行业"],
    "锂电/储能": ["电池", "储能", "锂", "能源金属"],
    "新能源汽车/智驾": ["汽车", "乘用车", "商用车", "汽车零部件", "无人驾驶", "智能驾驶", "汽车制造"],
    "医药生物": ["医药", "医疗", "中药", "化学制药", "生物制品", "创新药", "CXO", "生物制药", "医疗器械"],
    "消费/白酒": ["白酒", "食品", "饮料", "酿酒", "零售", "旅游", "家电", "家居", "商贸", "百货", "乳业", "商业百货", "酒店旅游", "食品行业"],
    "房地产/建材": ["房地产", "建材", "水泥", "装修", "物业", "建筑建材"],
    "金融（银行券商保险）": ["银行", "证券", "保险", "多元金融", "券商", "金融行业"],
    "军工/国防": ["军工", "国防", "航天", "航空装备", "航海装备", "兵装", "飞机制造", "船舶制造"],
    "有色金属/黄金": ["有色", "黄金", "贵金属", "工业金属", "小金属", "稀土", "铜", "铝"],
    "能源（煤炭石油）": ["煤炭", "石油", "油气", "燃气", "石化", "油服", "石油行业", "煤炭行业"],
    "机器人": ["机器人", "自动化", "电机", "机械", "减速器"],
    "低空经济": ["低空", "无人机", "通用航空", "飞行汽车"],
    "数据要素/数字经济": ["数据", "数字经济", "国资云", "信创", "软件开发"],
    "国企改革/并购重组": ["国企改革", "央企", "中字头", "并购重组"],
    "基建/机械": ["基建", "建筑", "工程机械", "轨交", "水利", "公路桥梁", "机械行业"],
    "农业/养殖": ["农林牧渔", "养殖", "种植", "种子", "饲料", "猪肉", "农业"],
    "量子科技/网络安全": ["量子", "网络安全", "信息安全", "信创", "密码", "软件"],
    "商业航天/卫星": ["商业航天", "航天", "卫星", "航空航天"],
    "脑机接口/前沿生物": ["脑机", "基因", "生物", "医疗器械"],
    "宏观流动性/利率汇率": [],  # 宏观层面无直接单一行情板块，对照宽基指数与主力流向
}


@dataclass
class BoardItem:
    code: str
    name: str
    change_pct: float
    net_inflow_yi: float | None = None
    up_count: int = 0
    down_count: int = 0
    leader_name: str = ""
    leader_pct: float = 0.0


@dataclass
class LimitUpStock:
    code: str
    name: str
    change_pct: float
    boards: int
    first_time: str
    broken_times: int
    industry: str
    sealed_fund_yi: float


@dataclass
class MarketReview:
    ok: bool
    status: str
    trade_date: str
    fetched_at: datetime
    indices: list[dict[str, Any]] = field(default_factory=list)
    turnover_yi: float = 0.0
    up_count: int = 0
    down_count: int = 0
    flat_count: int = 0
    main_net_yi: float = 0.0
    super_large_yi: float = 0.0
    large_yi: float = 0.0
    zt_count: int = 0
    dt_count: int = 0
    zb_count: int = 0
    seal_rate: float = 0.0
    max_board: int = 0
    board_ladder: list[dict[str, Any]] = field(default_factory=list)
    zt_industries: list[dict[str, Any]] = field(default_factory=list)
    sentiment_score: float = 50.0
    sentiment_cycle: str = "震荡分化"
    ind_gainers: list[BoardItem] = field(default_factory=list)
    ind_losers: list[BoardItem] = field(default_factory=list)
    ind_inflow: list[BoardItem] = field(default_factory=list)
    ind_outflow: list[BoardItem] = field(default_factory=list)
    concept_gainers: list[BoardItem] = field(default_factory=list)
    all_industries: list[BoardItem] = field(default_factory=list)
    all_concepts: list[BoardItem] = field(default_factory=list)
    zt_stocks: list[LimitUpStock] = field(default_factory=list)
    has_board_flow: bool = True
    board_source: str = "东方财富"
    index_ok: bool = True   # 指数/涨跌家数/成交额是否取到
    flow_ok: bool = True    # 两市主力资金是否取到
    # 类开盘啦免费短线接力指标（东方财富公开接口：昨日涨停溢价、连板晋级率、龙虎榜）
    prev_zt_count: int = 0
    prev_zt_up_count: int = 0
    prev_zt_avg_pct: float | None = None
    prev_zt_win_rate: float | None = None
    promotion_rates: dict[str, Any] = field(default_factory=dict)
    lhb_ok: bool = False
    lhb_top_buy: list[dict[str, Any]] = field(default_factory=list)
    lhb_inst_buy: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class SectorComparison:
    sector: str
    news_count: int
    news_max_score: float
    news_bias: str
    matched_boards: list[str]
    avg_change_pct: float | None
    total_net_inflow_yi: float | None
    zt_hits: int
    relation: str
    note: str


@dataclass
class HiddenLineItem:
    board_name: str
    kind: str
    change_pct: float
    net_inflow_yi: float | None
    leader_name: str
    news_count: int
    note: str


def _sf(v: Any, default: float = 0.0) -> float:
    try:
        if v is None or v == "-" or v == "":
            return default
        return float(v)
    except (TypeError, ValueError):
        return default


def _si(v: Any, default: int = 0) -> int:
    try:
        if v is None or v == "-" or v == "":
            return default
        return int(float(v))
    except (TypeError, ValueError):
        return default


def _fmt_hhmm(raw_int: Any) -> str:
    s = str(_si(raw_int)).zfill(6)
    return f"{s[:2]}:{s[2:4]}" if len(s) >= 4 else "—"


def _clean_ind_name(name: str) -> str:
    return _LEVEL_SUFFIX_RE.sub("", name.strip())


def _get_json(url: str, timeout: float = 10.0) -> dict[str, Any]:
    headers = {
        "User-Agent": HTTP["user_agent"],
        "Accept": "application/json,*/*",
        "Connection": "close",
    }
    urls = [url]
    if "https://push2.eastmoney.com/" in url:
        urls.append(url.replace("https://push2.eastmoney.com/", "https://push2delay.eastmoney.com/", 1))

    last_exc: Exception | None = None
    for attempt in range(2):
        for target_url in urls:
            for trust_env in (False, True):
                sess = requests.Session()
                sess.trust_env = trust_env
                try:
                    r = sess.get(target_url, headers=headers, timeout=timeout)
                    r.raise_for_status()
                    return r.json()
                except (requests.RequestException, ValueError) as exc:
                    last_exc = exc
                    continue
        if attempt == 0:
            time.sleep(0.35)
    assert last_exc is not None
    raise last_exc


def _fetch_indices_and_breadth(timeout: float) -> tuple[list[dict[str, Any]], float, int, int, int]:
    data = _get_json(_INDICES_URL, timeout=timeout)
    diff = (data.get("data") or {}).get("diff") or []
    indices: list[dict[str, Any]] = []
    sh_amt = sz_amt = 0.0
    up = dn = fl = 0
    for row in diff:
        code = str(row.get("f12") or "")
        name = str(row.get("f14") or "")
        amt = _sf(row.get("f6"))
        u = _si(row.get("f104"))
        d = _si(row.get("f105"))
        f = _si(row.get("f106"))
        indices.append({
            "code": code,
            "name": name,
            "price": _sf(row.get("f2")),
            "change_pct": _sf(row.get("f3")),
            "change_val": _sf(row.get("f4")),
            "amount_yi": round(amt / 1e8, 1) if amt > 0 else 0.0,
        })
        if code == "000001":
            sh_amt = amt
            up += u
            dn += d
            fl += f
        elif code == "399001":
            sz_amt = amt
            up += u
            dn += d
            fl += f
    return indices, round((sh_amt + sz_amt) / 1e8, 1), up, dn, fl


def _fetch_main_flow(timeout: float) -> tuple[float, float, float, str]:
    main_net = super_large = large = 0.0
    flow_date = ""
    for secid in ("1.000001", "0.399001"):
        data = _get_json(_FFLOW_URL.format(secid=secid), timeout=timeout)
        klines = (data.get("data") or {}).get("klines") or []
        if not klines:
            continue
        parts = klines[-1].split(",")
        if len(parts) >= 6:
            flow_date = parts[0].replace("-", "")
            main_net += _sf(parts[1]) / 1e8
            large += _sf(parts[4]) / 1e8
            super_large += _sf(parts[5]) / 1e8
    return round(main_net, 1), round(super_large, 1), round(large, 1), flow_date


def _parse_sina_board_dict(url: str, timeout: float) -> dict[str, str]:
    headers = {
        "User-Agent": HTTP["user_agent"],
        "Referer": "https://finance.sina.com.cn/",
        "Connection": "close",
    }
    last_exc: Exception | None = None
    for trust_env in (False, True):
        sess = requests.Session()
        sess.trust_env = trust_env
        try:
            r = sess.get(url, headers=headers, timeout=timeout)
            r.raise_for_status()
            txt = r.content.decode("gb18030", errors="ignore")
            m = re.search(r"=\s*(\{.*\})", txt, re.S)
            if not m:
                raise ValueError(f"Sina payload missing JSON object: {url}")
            data = json.loads(m.group(1))
            if isinstance(data, dict):
                return data
            raise ValueError(f"Sina payload not dict: {url}")
        except (requests.RequestException, ValueError) as exc:
            last_exc = exc
            continue
    assert last_exc is not None
    raise last_exc


def _fetch_sina_boards(timeout: float) -> tuple[list[BoardItem], list[BoardItem]]:
    """新浪财经行业/概念板块降级源（无单板块主力净流入字段，net_inflow_yi=None）。"""
    def _to_items(raw_dict: dict[str, str], skip_names: set[str], is_concept: bool = False) -> list[BoardItem]:
        items: list[BoardItem] = []
        seen: set[str] = set()
        for val in raw_dict.values():
            if not isinstance(val, str) or "," not in val:
                continue
            parts = val.split(",")
            if len(parts) < 13:
                continue
            code = parts[0].strip()
            name = parts[1].strip()
            if not name or name in skip_names:
                continue
            if is_concept and ("含一字" in name or name.startswith("ST") or "ST股" in name):
                continue
            if name in seen:
                continue
            seen.add(name)
            items.append(BoardItem(
                code=code,
                name=name,
                change_pct=round(_sf(parts[5]), 2),
                net_inflow_yi=None,
                up_count=0,
                down_count=0,
                leader_name=parts[12].strip(),
                leader_pct=round(_sf(parts[9]), 2),
            ))
        items.sort(key=lambda b: -b.change_pct)
        return items

    ind_dict = _parse_sina_board_dict(_SINA_HY_URL, timeout=timeout)
    industries = _to_items(ind_dict, _SINA_SKIP_INDS, is_concept=False)
    try:
        con_dict = _parse_sina_board_dict(_SINA_CONCEPT_URL, timeout=timeout)
        concepts = _to_items(con_dict, _META_CONCEPTS, is_concept=True)
    except Exception:
        concepts = []
    return industries, concepts


def _fetch_boards(timeout: float) -> tuple[list[BoardItem], list[BoardItem], bool, str]:
    try:
        ind_raw: list[dict[str, Any]] = []
        total = 0
        for pn in range(1, 7):
            # _get_json 内部已含主备域名与重试，这里最多补试 1 次以防总耗时过长
            data: dict[str, Any] = {}
            for attempt in range(2):
                try:
                    data = _get_json(_IND_BOARDS_URL.format(pn=pn), timeout=min(timeout, 5.0)).get("data") or {}
                    break
                except Exception:
                    if attempt == 1 or pn == 1:
                        raise
                    time.sleep(0.4)
            batch = data.get("diff") or []
            if not batch:
                break
            ind_raw.extend(batch)
            total = _si(data.get("total"))
            if len(ind_raw) >= total or len(batch) < 100:
                break
            time.sleep(0.15)
        # 完整性校验：按涨幅降序分页，若只拿到前几页，「领跌/资金流出」榜单会严重失真 → 视为失败并降级到新浪
        if total and len(ind_raw) < total * 0.95:
            raise ValueError(f"Eastmoney industries incomplete: {len(ind_raw)}/{total}")

        seen_base: set[str] = set()
        industries: list[BoardItem] = []
        for row in ind_raw:
            name = str(row.get("f14") or "").strip()
            if not name:
                continue
            base = _clean_ind_name(name)
            if base in seen_base:
                continue
            seen_base.add(base)
            industries.append(BoardItem(
                code=str(row.get("f12") or ""),
                name=base,
                change_pct=_sf(row.get("f3")),
                net_inflow_yi=round(_sf(row.get("f62")) / 1e8, 2),
                up_count=_si(row.get("f104")),
                down_count=_si(row.get("f105")),
                leader_name=str(row.get("f128") or ""),
                leader_pct=_sf(row.get("f136")),
            ))

        if not industries:
            raise ValueError("Eastmoney industries empty")

        try:
            con_raw = (_get_json(_CONCEPT_BOARDS_URL, timeout=timeout).get("data") or {}).get("diff") or []
        except Exception:
            con_raw = []
        concepts: list[BoardItem] = []
        for row in con_raw:
            name = str(row.get("f14") or "").strip()
            if not name or name in _META_CONCEPTS or "含一字" in name:
                continue
            concepts.append(BoardItem(
                code=str(row.get("f12") or ""),
                name=name,
                change_pct=_sf(row.get("f3")),
                net_inflow_yi=round(_sf(row.get("f62")) / 1e8, 2),
                up_count=_si(row.get("f104")),
                down_count=_si(row.get("f105")),
                leader_name=str(row.get("f128") or ""),
                leader_pct=_sf(row.get("f136")),
            ))
        return industries, concepts, True, "东方财富"
    except Exception:
        sina_ind, sina_con = _fetch_sina_boards(timeout=timeout)
        return sina_ind, sina_con, False, "新浪财经"


def _fetch_topic_pools(target_ymd: str, timeout: float) -> tuple[str, int, int, int, list[LimitUpStock]]:
    """抓取涨停/跌停/炸板池；若当日暂无数据（盘前或休市），自动回溯最近 5 天寻找最近交易日。"""
    base_dt = datetime.strptime(target_ymd, "%Y%m%d")
    for offset in range(6):
        ymd = (base_dt - timedelta(days=offset)).strftime("%Y%m%d")
        zt_payload = _get_json(_ZT_POOL_URL.format(ymd=ymd), timeout=timeout)
        zt_data = zt_payload.get("data")
        if zt_data and isinstance(zt_data, dict) and zt_data.get("pool"):
            qdate = str(zt_data.get("qdate") or ymd)
            zt_tc = _si(zt_data.get("tc") or len(zt_data["pool"]))
            dt_data = _get_json(_DT_POOL_URL.format(ymd=qdate), timeout=timeout).get("data") or {}
            zb_data = _get_json(_ZB_POOL_URL.format(ymd=qdate), timeout=timeout).get("data") or {}
            dt_tc = _si(dt_data.get("tc") or len(dt_data.get("pool") or []))
            zb_tc = _si(zb_data.get("tc") or len(zb_data.get("pool") or []))
            stocks: list[LimitUpStock] = []
            for p in zt_data["pool"]:
                stocks.append(LimitUpStock(
                    code=str(p.get("c") or ""),
                    name=str(p.get("n") or ""),
                    change_pct=round(_sf(p.get("zdp")), 2),
                    boards=max(1, _si(p.get("lbc"), 1)),
                    first_time=_fmt_hhmm(p.get("fbt")),
                    broken_times=_si(p.get("zbc")),
                    industry=_clean_ind_name(str(p.get("hybk") or "未分类")),
                    sealed_fund_yi=round(_sf(p.get("fund")) / 1e8, 2),
                ))
            return qdate, zt_tc, dt_tc, zb_tc, stocks
    return target_ymd, 0, 0, 0, []


def _fetch_yesterday_zt_and_promotion(
    qdate: str, today_zt_stocks: list[LimitUpStock], timeout: float,
) -> tuple[int, int, float | None, float | None, dict[str, Any]]:
    """抓取昨日涨停今日表现（平均溢价、红盘率）并精确计算连板晋级率（总体/1进2/2进3/3进4+）。"""
    payload = _get_json(_YEST_ZT_POOL_URL.format(ymd=qdate), timeout=min(timeout, 6.0))
    pool = (payload.get("data") or {}).get("pool") or []
    if not pool:
        return 0, 0, None, None, {}

    today_zt_codes = {s.code for s in today_zt_stocks if s.code}
    zdps: list[float] = []
    up_cnt = 0
    buckets: dict[str, list[int]] = {
        "overall": [0, 0],
        "1to2": [0, 0],
        "2to3": [0, 0],
        "3plus": [0, 0],
    }
    for row in pool:
        code = str(row.get("c") or "")
        zdp = row.get("zdp")
        if isinstance(zdp, (int, float)):
            zdps.append(float(zdp))
            if float(zdp) > 0:
                up_cnt += 1
        ylbc = max(1, _si(row.get("ylbc"), 1))
        promoted = 1 if code in today_zt_codes else 0
        buckets["overall"][1] += 1
        buckets["overall"][0] += promoted
        if ylbc == 1:
            buckets["1to2"][1] += 1
            buckets["1to2"][0] += promoted
        elif ylbc == 2:
            buckets["2to3"][1] += 1
            buckets["2to3"][0] += promoted
        else:
            buckets["3plus"][1] += 1
            buckets["3plus"][0] += promoted

    total = len(pool)
    avg_pct = round(sum(zdps) / len(zdps), 2) if zdps else None
    win_rate = round(up_cnt / len(zdps) * 100.0, 1) if zdps else None
    promo: dict[str, Any] = {}
    for key, (hit, den) in buckets.items():
        promo[key] = {
            "hit": hit,
            "total": den,
            "rate": round(hit / den * 100.0, 1) if den > 0 else None,
        }
    return total, up_cnt, avg_pct, win_rate, promo


def _fetch_lhb(trade_date_fmt: str, timeout: float) -> tuple[bool, list[dict[str, Any]], list[dict[str, Any]]]:
    """抓取东方财富公开龙虎榜：净买入 Top 6 与机构席位净买入 Top 6（按代码去重）。"""
    top_buy: list[dict[str, Any]] = []
    inst_buy: list[dict[str, Any]] = []
    ok = False

    try:
        raw = _get_json(_LHB_DETAIL_URL.format(trade_date=trade_date_fmt), timeout=min(timeout, 6.0))
        rows = (raw.get("result") or {}).get("data") or []
        by_code: dict[str, dict[str, Any]] = {}
        for r in rows:
            code = str(r.get("SECURITY_CODE") or "").strip()
            name = str(r.get("SECURITY_NAME_ABBR") or "").strip()
            if not code or not name:
                continue
            net = _sf(r.get("BILLBOARD_NET_AMT"))
            if net <= 0:
                continue
            prev = by_code.get(code)
            if prev is None or net > prev["_net_raw"]:
                raw_exp = str(r.get("EXPLAIN") or "").strip()
                tag = raw_exp.split("，")[0].split(",")[0] if raw_exp else ""
                by_code[code] = {
                    "code": code,
                    "name": name,
                    "change_pct": round(_sf(r.get("CHANGE_RATE")), 2),
                    "net_buy_yi": round(net / 1e8, 2),
                    "seat_tag": tag,
                    "_net_raw": net,
                }
        ranked = sorted(by_code.values(), key=lambda x: -x["_net_raw"])[:6]
        for item in ranked:
            item.pop("_net_raw", None)
        top_buy = ranked
        if rows:
            ok = True
    except Exception:
        pass

    try:
        raw_i = _get_json(_LHB_INST_URL.format(trade_date=trade_date_fmt), timeout=min(timeout, 6.0))
        rows_i = (raw_i.get("result") or {}).get("data") or []
        by_code_i: dict[str, dict[str, Any]] = {}
        for r in rows_i:
            code = str(r.get("SECURITY_CODE") or "").strip()
            name = str(r.get("SECURITY_NAME_ABBR") or "").strip()
            if not code or not name:
                continue
            net = _sf(r.get("NET_BUY_AMT"))
            if net <= 0:
                continue
            prev = by_code_i.get(code)
            if prev is None or net > prev["_net_raw"]:
                by_code_i[code] = {
                    "code": code,
                    "name": name,
                    "change_pct": round(_sf(r.get("CHANGE_RATE")), 2),
                    "buy_times": _si(r.get("BUY_TIMES")),
                    "sell_times": _si(r.get("SELL_TIMES")),
                    "net_buy_yi": round(net / 1e8, 2),
                    "_net_raw": net,
                }
        ranked_i = sorted(by_code_i.values(), key=lambda x: -x["_net_raw"])[:6]
        for item in ranked_i:
            item.pop("_net_raw", None)
        inst_buy = ranked_i
        if rows_i:
            ok = True
    except Exception:
        pass

    return ok, top_buy, inst_buy


def _compute_sentiment_cycle(
    up: int, down: int, zt: int, dt: int, seal_rate: float, max_board: int,
) -> tuple[float, str]:
    up_ratio = up / max(1, up + down)
    zt_ratio = zt / max(1, zt + dt) if (zt + dt) > 0 else 0.5
    score = (
        up_ratio * 35.0
        + zt_ratio * 30.0
        + (seal_rate / 100.0) * 20.0
        + min(1.0, max_board / 6.0) * 15.0
    )
    score = round(max(0.0, min(100.0, score)), 1)
    if score >= 75:
        label = "高潮强盛"
    elif score >= 60:
        label = "活跃偏暖"
    elif score >= 45:
        label = "震荡分化"
    elif score >= 30:
        label = "退潮分歧"
    else:
        label = "冰点承压"
    return score, label


def fetch_market_review(target_date: str | None = None, timeout: float = 8.0) -> MarketReview:
    """并发拉取 A 股交易日盘面复盘全量数据（指数、资金、涨跌停梯队、行业/概念轮动）。"""
    now = datetime.now(TZ)
    ymd = target_date.replace("-", "") if target_date else now.strftime("%Y%m%d")
    indices: list[dict[str, Any]] = []
    turnover_yi = 0.0
    up = dn = fl = 0
    main_net = super_large = large = 0.0
    flow_date = ""
    industries: list[BoardItem] = []
    concepts: list[BoardItem] = []
    has_board_flow = True
    board_source = "东方财富"
    qdate, zt_tc, dt_tc, zb_tc, zt_stocks = ymd, 0, 0, 0, []
    errors: list[str] = []

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_idx = pool.submit(_fetch_indices_and_breadth, timeout)
        f_flow = pool.submit(_fetch_main_flow, timeout)
        f_bds = pool.submit(_fetch_boards, timeout)
        f_pool = pool.submit(_fetch_topic_pools, ymd, timeout)

        try:
            indices, turnover_yi, up, dn, fl = f_idx.result()
        except Exception as exc:
            errors.append(f"指数:{type(exc).__name__}")
        try:
            main_net, super_large, large, flow_date = f_flow.result()
        except Exception as exc:
            errors.append(f"资金:{type(exc).__name__}")
        try:
            industries, concepts, has_board_flow, board_source = f_bds.result()
        except Exception as exc:
            errors.append(f"板块:{type(exc).__name__}")
        try:
            qdate, zt_tc, dt_tc, zb_tc, zt_stocks = f_pool.result()
        except Exception as exc:
            errors.append(f"涨跌停:{type(exc).__name__}")

    if not (indices or zt_stocks or industries):
        return MarketReview(
            ok=False, status=f"盘面复盘获取失败：{'/'.join(errors) or '无数据'}",
            trade_date=ymd, fetched_at=now,
        )

    seal_rate = round(zt_tc / (zt_tc + zb_tc) * 100.0, 1) if (zt_tc + zb_tc) > 0 else 0.0
    max_board = max((s.boards for s in zt_stocks), default=0)

    # 连板天梯分组
    ladder_groups: dict[str, list[LimitUpStock]] = {"4板及以上": [], "3板": [], "2板": [], "首板": []}
    ind_counts: dict[str, int] = {}
    for s in zt_stocks:
        ind_counts[s.industry] = ind_counts.get(s.industry, 0) + 1
        if s.boards >= 4:
            ladder_groups["4板及以上"].append(s)
        elif s.boards == 3:
            ladder_groups["3板"].append(s)
        elif s.boards == 2:
            ladder_groups["2板"].append(s)
        else:
            ladder_groups["首板"].append(s)

    board_ladder = []
    for tier_name, lst in ladder_groups.items():
        if not lst:
            continue
        lst_sorted = sorted(lst, key=lambda x: (-x.boards, -x.sealed_fund_yi, x.first_time))
        reps = [
            f"{x.name}({x.boards}板·{x.industry})" if x.boards >= 2 else f"{x.name}({x.industry})"
            for x in lst_sorted[:6]
        ]
        board_ladder.append({"tier": tier_name, "count": len(lst), "reps": reps})

    zt_industries = [
        {"industry": k, "count": v}
        for k, v in sorted(ind_counts.items(), key=lambda kv: -kv[1])[:6]
    ]

    sent_score, sent_cycle = _compute_sentiment_cycle(up, dn, zt_tc, dt_tc, seal_rate, max_board)
    ind_gainers = sorted(industries, key=lambda b: -b.change_pct)[:8]
    ind_losers = sorted(industries, key=lambda b: b.change_pct)[:8]
    flow_boards = [b for b in industries if b.net_inflow_yi is not None]
    ind_inflow = sorted(flow_boards, key=lambda b: -(b.net_inflow_yi or 0.0))[:5]
    ind_outflow = sorted(flow_boards, key=lambda b: (b.net_inflow_yi or 0.0))[:5]
    concept_gainers = sorted(concepts, key=lambda b: -b.change_pct)[:8]

    if not errors:
        status_str = (
            "成功（东方财富盘面复盘）"
            if board_source == "东方财富"
            else "成功（东方财富指数/资金/涨跌停 + 新浪财经板块）"
        )
    else:
        status_str = f"部分成功（板块:{board_source}；跳过：{','.join(errors)}）"

    trade_date_fmt = f"{qdate[:4]}-{qdate[4:6]}-{qdate[6:8]}" if len(qdate) == 8 else (flow_date or ymd)

    # 并发补拉类开盘啦免费短线接力数据（昨日涨停溢价/连板晋级率 + 龙虎榜机构/净买入）
    prev_zt_count = prev_zt_up = 0
    prev_zt_avg_pct: float | None = None
    prev_zt_win_rate: float | None = None
    promotion_rates: dict[str, Any] = {}
    lhb_ok = False
    lhb_top_buy: list[dict[str, Any]] = []
    lhb_inst_buy: list[dict[str, Any]] = []
    if len(qdate) == 8:
        with ThreadPoolExecutor(max_workers=2) as extra_pool:
            f_yzt = extra_pool.submit(_fetch_yesterday_zt_and_promotion, qdate, zt_stocks, timeout)
            f_lhb = extra_pool.submit(_fetch_lhb, trade_date_fmt, timeout)
            try:
                prev_zt_count, prev_zt_up, prev_zt_avg_pct, prev_zt_win_rate, promotion_rates = f_yzt.result()
            except Exception:
                pass
            try:
                lhb_ok, lhb_top_buy, lhb_inst_buy = f_lhb.result()
            except Exception:
                pass

    return MarketReview(
        ok=bool(indices or zt_stocks or industries),
        status=status_str,
        trade_date=trade_date_fmt,
        fetched_at=now,
        indices=indices,
        turnover_yi=turnover_yi,
        up_count=up,
        down_count=dn,
        flat_count=fl,
        main_net_yi=main_net,
        super_large_yi=super_large,
        large_yi=large,
        zt_count=zt_tc,
        dt_count=dt_tc,
        zb_count=zb_tc,
        seal_rate=seal_rate,
        max_board=max_board,
        board_ladder=board_ladder,
        zt_industries=zt_industries,
        sentiment_score=sent_score,
        sentiment_cycle=sent_cycle,
        ind_gainers=ind_gainers,
        ind_losers=ind_losers,
        ind_inflow=ind_inflow,
        ind_outflow=ind_outflow,
        concept_gainers=concept_gainers,
        all_industries=industries,
        all_concepts=concepts,
        zt_stocks=zt_stocks,
        has_board_flow=has_board_flow,
        board_source=board_source,
        index_ok=bool(indices),
        flow_ok=not any(e.startswith("资金") for e in errors),
        prev_zt_count=prev_zt_count,
        prev_zt_up_count=prev_zt_up,
        prev_zt_avg_pct=prev_zt_avg_pct,
        prev_zt_win_rate=prev_zt_win_rate,
        promotion_rates=promotion_rates,
        lhb_ok=lhb_ok,
        lhb_top_buy=lhb_top_buy,
        lhb_inst_buy=lhb_inst_buy,
    )


def compare_hotspots_vs_market(
    hotspots: list[Hotspot],
    review: MarketReview | None,
    top_n: int = 10,
) -> tuple[list[SectorComparison], list[HiddenLineItem]]:
    """
    将 24h 消息面热点（按板块聚合）与交易日实际盘面表现（行业涨跌、主力资金、涨停分布）逐一比对，
    识别「主线共振」「预期差/背离」「利空共振」及「盘面暗线（消息少但盘面强）」。
    """
    if not review or not review.ok:
        return [], []

    news_sectors = summarize_sectors(hotspots, top_n=top_n)
    all_news_counts = {r["sector"]: r["count"] for r in summarize_sectors(hotspots, top_n=30)}
    comparisons: list[SectorComparison] = []
    covered_board_names: set[str] = set()

    sh_idx = next((x for x in review.indices if x["code"] == "000001"), None)
    cyb_idx = next((x for x in review.indices if x["code"] == "399006"), None)

    for ns in news_sectors:
        sec_name = ns["sector"]
        kws = SECTOR_TO_BOARD_KEYWORDS.get(sec_name, [])
        if not kws:
            idx_note = ""
            if sh_idx and cyb_idx:
                idx_note = f"上证 {sh_idx['change_pct']:+.2f}% / 创业板 {cyb_idx['change_pct']:+.2f}%；两市主力净流向 {(f'{review.main_net_yi:+.1f} 亿' if review.flow_ok else '—（数据源暂不可用）')}"
            comparisons.append(SectorComparison(
                sector=sec_name,
                news_count=ns["count"],
                news_max_score=ns["max_score"],
                news_bias=ns["bias"],
                matched_boards=["宽基指数/市场风险偏好"],
                avg_change_pct=None,
                total_net_inflow_yi=review.main_net_yi if review.flow_ok else None,
                zt_hits=0,
                relation="宏观锚定（影响大盘风险偏好）",
                note=idx_note or "宏观流动性主线锚定市场整体估值与风格切换",
            ))
            continue

        matched = [
            b for b in review.all_industries
            if any(k.lower() in b.name.lower() for k in kws)
        ]
        if not matched:
            matched = [
                b for b in (review.all_concepts or review.concept_gainers)
                if any(k.lower() in b.name.lower() for k in kws)
            ]

        # 按盘面资金流/涨幅取前 3 个映射行业
        if review.has_board_flow:
            matched.sort(key=lambda b: (-abs(b.net_inflow_yi or 0.0), -b.change_pct))
        else:
            matched.sort(key=lambda b: (-b.change_pct, b.name))
        top_matched = matched[:3]
        for b in top_matched:
            covered_board_names.add(b.name)

        zt_hits = sum(
            1 for s in review.zt_stocks
            if any(k.lower() in s.industry.lower() for k in kws)
        )

        if not top_matched:
            comparisons.append(SectorComparison(
                sector=sec_name,
                news_count=ns["count"],
                news_max_score=ns["max_score"],
                news_bias=ns["bias"],
                matched_boards=["暂无直接行业映射"],
                avg_change_pct=None,
                total_net_inflow_yi=None,
                zt_hits=zt_hits,
                relation="主题映射待观察",
                note=f"对应涨停 {zt_hits} 只，建议结合具体个股公告观察",
            ))
            continue

        avg_chg = round(sum(b.change_pct for b in top_matched) / len(top_matched), 2)
        flow_vals = [b.net_inflow_yi for b in top_matched if b.net_inflow_yi is not None]
        tot_flow = round(sum(flow_vals), 2) if flow_vals else None
        flow_pos = tot_flow is not None and tot_flow > 0

        if avg_chg >= 0.3 or (avg_chg >= 0.0 and flow_pos):
            relation = "主线共振（消息热+盘面强）"
        elif avg_chg >= -0.3 and ((flow_pos and zt_hits >= 4) or (tot_flow is None and zt_hits >= 5)):
            relation = "局部共振（涨停活跃/资金承接）"
        elif ns["bias"] == "偏谨慎" and avg_chg <= -0.3:
            relation = "利空共振（消息谨慎+盘面承压）"
        elif avg_chg <= -0.5:
            relation = "预期差/背离（消息热但盘面弱）"
        else:
            relation = "震荡分化（消息热、盘面拉锯）"

        best_b = max(top_matched, key=lambda b: b.change_pct)
        note = (
            f"代表「{best_b.name}」{best_b.change_pct:+.2f}%"
            + (f"（领涨股 {best_b.leader_name}）" if best_b.leader_name else "")
            + (f"，对应涨停 {zt_hits} 只" if zt_hits else "")
        )
        comparisons.append(SectorComparison(
            sector=sec_name,
            news_count=ns["count"],
            news_max_score=ns["max_score"],
            news_bias=ns["bias"],
            matched_boards=[b.name for b in top_matched],
            avg_change_pct=avg_chg,
            total_net_inflow_yi=tot_flow,
            zt_hits=zt_hits,
            relation=relation,
            note=note,
        ))

    # 盘面暗线 / 资金先行：盘面涨幅、主力净流入靠前或大盘调整日逆势抗跌，但并未进入消息面 Top5 的行业
    top5_news_sectors = {r["sector"] for r in news_sectors[:5]}
    hidden_lines: list[HiddenLineItem] = []
    seen_hidden: set[str] = set()

    def _mapped_news_count(board_name: str) -> tuple[int, bool]:
        max_cnt = 0
        in_top5 = False
        for sec, kws in SECTOR_TO_BOARD_KEYWORDS.items():
            if kws and any(k.lower() in board_name.lower() for k in kws):
                c = all_news_counts.get(sec, 0)
                if c > max_cnt:
                    max_cnt = c
                if sec in top5_news_sectors:
                    in_top5 = True
        return max_cnt, in_top5

    candidates: list[tuple[BoardItem, str]] = (
        [(b, "涨幅领涨") for b in review.ind_gainers[:8]]
        + [(b, "主力净流入") for b in review.ind_inflow[:5]]
    )
    for b, kind in candidates:
        if b.name in seen_hidden:
            continue
        is_up = b.change_pct >= 0.3
        is_flow = b.net_inflow_yi is not None and b.net_inflow_yi >= 3.0
        is_antidrop = bool(sh_idx and sh_idx["change_pct"] <= -1.0 and b.change_pct >= -0.2)
        if not (is_up or is_flow or is_antidrop):
            continue
        eff_kind = "逆势抗跌" if (is_antidrop and not is_up and not is_flow) else kind
        ncount, in_top5 = _mapped_news_count(b.name)
        if in_top5 and b.name in covered_board_names:
            continue
        seen_hidden.add(b.name)
        hidden_lines.append(HiddenLineItem(
            board_name=b.name,
            kind=eff_kind,
            change_pct=b.change_pct,
            net_inflow_yi=b.net_inflow_yi,
            leader_name=b.leader_name,
            news_count=ncount,
            note=f"{eff_kind}，但过去24h关联消息仅 {ncount} 条，属于盘面资金先行/轮动暗线",
        ))
        if len(hidden_lines) >= 6:
            break

    return comparisons, hidden_lines


def render_review_markdown(
    review: MarketReview | None,
    comparisons: list[SectorComparison],
    hidden_lines: list[HiddenLineItem],
) -> str:
    """生成交易日盘面复盘与消息面热点对比 Markdown 区块。"""
    if not review or not review.ok:
        msg = review.status if review else "未抓取"
        return f"\n### 交易日盘面复盘\n\n_暂无盘面复盘数据（{msg}）。_\n"

    flow_sign = "+" if review.main_net_yi > 0 else ""
    lines = [
        "",
        f"### 交易日盘面复盘（{review.trade_date} · 情绪周期：{review.sentiment_cycle}）",
        "",
        f"- **情绪与涨跌停温度**：综合情绪分 **{review.sentiment_score}/100（{review.sentiment_cycle}）** ｜ "
        f"涨停 **{review.zt_count}** 家 / 跌停 **{review.dt_count}** 家 / 炸板 **{review.zb_count}** 家"
        f"（封板率 **{review.seal_rate}%**） ｜ 最高连板 **{review.max_board} 板**",
        (f"- **量能与主力资金**：两市成交额 **{review.turnover_yi:,.1f} 亿元** ｜ 涨 **{review.up_count}** / 跌 **{review.down_count}** / 平 {review.flat_count} ｜ "
         if review.index_ok else "- **量能与主力资金**：两市成交额/涨跌家数 **—（东财指数接口本次被限流，未取到，不以 0 代替）** ｜ ")
        + (f"主力净流向 **{flow_sign}{review.main_net_yi:,.1f} 亿元**（超大单 {review.super_large_yi:+.1f} 亿 / 大单 {review.large_yi:+.1f} 亿）"
           if review.flow_ok else "主力净流向 **—（接口本次被限流，未取到）**"),
    ]
    if review.zt_industries:
        zt_top = "、".join(f"{x['industry']}({x['count']})" for x in review.zt_industries)
        lines.append(f"- **涨停行业集中度**：{zt_top}")

    if review.indices:
        lines += [
            "",
            "| 宽基指数 | 最新点位 | 涨跌幅 | 涨跌额 | 成交额(亿) |",
            "| --- | ---: | ---: | ---: | ---: |",
        ]
        for ix in review.indices:
            amt = f"{ix['amount_yi']:,.1f}" if ix["amount_yi"] > 0 else "—"
            lines.append(
                f"| {ix['name']} ({ix['code']}) | {ix['price']:,.2f} | "
                f"{ix['change_pct']:+.2f}% | {ix['change_val']:+.2f} | {amt} |"
            )

    if review.board_ladder:
        lines += ["", "#### 连板天梯（高度与梯队结构）", ""]
        for row in review.board_ladder:
            lines.append(f"- **{row['tier']}（{row['count']} 家）**：{'、'.join(row['reps'])}")

    if review.ind_gainers or review.ind_losers:
        lines += [
            "",
            "#### 行业板块强弱与资金流向",
            "",
            f"- **领涨行业 Top5**：{'、'.join(f'{b.name}({b.change_pct:+.2f}%)' for b in review.ind_gainers[:5])}",
            f"- **领跌行业 Top5**：{'、'.join(f'{b.name}({b.change_pct:+.2f}%)' for b in review.ind_losers[:5])}",
        ]
        if review.ind_inflow:
            lines.append(f"- **主力净流入 Top5**：{'、'.join(f'{b.name}({b.net_inflow_yi:+.1f}亿)' for b in review.ind_inflow[:5])}")
        if review.ind_outflow:
            lines.append(f"- **主力净流出 Top5**：{'、'.join(f'{b.name}({b.net_inflow_yi:+.1f}亿)' for b in review.ind_outflow[:5])}")
        if not review.has_board_flow:
            lines.append(f"- **板块行情源**：{review.board_source}（单板块主力净流向暂缺，两市总体主力净流向见上方）")
    if review.concept_gainers:
        lines.append(
            f"- **领涨概念 Top5**：{'、'.join(f'{b.name}({b.change_pct:+.2f}%)' for b in review.concept_gainers[:5])}"
        )

    if comparisons:
        lines += [
            "",
            "### 消息面热点 vs 盘面实况对比（共振 · 预期差 · 盘面暗线）",
            "",
            "| 消息面热点板块 | 24h条数(均偏) | 对应盘面行业 | 板块平均涨跌 | 主力净流向(亿) | 涨停 | 共振/背离判定 | 盘面印证 |",
            "| --- | --- | --- | ---: | ---: | ---: | --- | --- |",
        ]
        for c in comparisons:
            chg_s = f"{c.avg_change_pct:+.2f}%" if c.avg_change_pct is not None else "—"
            flw_s = f"{c.total_net_inflow_yi:+.1f}" if c.total_net_inflow_yi is not None else "—"
            lines.append(
                f"| {c.sector} | {c.news_count}条({c.news_bias}) | {'/'.join(c.matched_boards)} | "
                f"{chg_s} | {flw_s} | {c.zt_hits} | **{c.relation}** | {c.note} |"
            )

    if comparisons:
        bc = bias_consistency(comparisons)
        if bc["total"]:
            tip = "消息面情绪对盘面方向具备参考价值" if bc["rate"] >= 60 else "盘面更多由预期差/资金风格驱动，消息面情绪仅作辅助参考"
            lines += ["", f"- **消息面情绪方向一致率**：{bc['hit']}/{bc['total']}（{bc['rate']}%）——{tip}"]

    if hidden_lines:
        lines += ["", "#### 盘面暗线（消息面低曝光、盘面资金先行板块）", ""]
        for hl in hidden_lines:
            flw_part = f" ｜ 主力 {hl.net_inflow_yi:+.1f} 亿" if hl.net_inflow_yi is not None else ""
            ldr = f"，领涨股 {hl.leader_name}" if hl.leader_name else ""
            lines.append(
                f"- **{hl.board_name}**（{hl.change_pct:+.2f}%{flw_part}{ldr}）：{hl.note}"
            )
    lines.append("")
    return "\n".join(lines)


def render_review_html(
    review: MarketReview | None,
    comparisons: list[SectorComparison],
    hidden_lines: list[HiddenLineItem],
) -> str:
    """渲染纯 CSS 交易日盘面复盘与热点对比 HTML 区块。"""
    e = html.escape
    if not review or not review.ok:
        msg = e(review.status if review else "未抓取")
        return f"<div class='subblock'><h3>交易日盘面复盘</h3><p class='muted'>暂无盘面复盘数据（{msg}）。</p></div>"

    cyc_cls = "ok" if review.sentiment_score >= 60 else ("bad" if review.sentiment_score < 40 else "warn")
    ladder_html = "".join(
        f"<li><b>{e(r['tier'])}（{r['count']} 家）</b>：{e('、'.join(r['reps']))}</li>"
        for r in review.board_ladder
    )
    zt_ind_str = "、".join(f"{x['industry']}({x['count']})" for x in review.zt_industries)

    comp_rows = ""
    for c in comparisons:
        chg_s = f"{c.avg_change_pct:+.2f}%" if c.avg_change_pct is not None else "—"
        flw_s = f"{c.total_net_inflow_yi:+.1f}" if c.total_net_inflow_yi is not None else "—"
        rel_cls = "ok" if "主线共振" in c.relation else ("bad" if "背离" in c.relation or "利空" in c.relation else ("info" if "宏观" in c.relation else "warn"))
        comp_rows += (
            f"<tr><td><b>{e(c.sector)}</b></td>"
            f"<td>{c.news_count}条 ({e(c.news_bias)})</td>"
            f"<td>{e('/'.join(c.matched_boards))}</td>"
            f"<td>{e(chg_s)}</td><td>{e(flw_s)}</td><td>{c.zt_hits}</td>"
            f"<td><span class='pill {rel_cls}'>{e(c.relation)}</span></td>"
            f"<td class='muted'>{e(c.note)}</td></tr>"
        )

    bc = bias_consistency(comparisons) if comparisons else {"total": 0}
    bc_html = ""
    if bc["total"]:
        bc_html = f"<p class='muted'>消息面情绪方向一致率：{bc['hit']}/{bc['total']}（{bc['rate']}%）</p>"

    hidden_html = ""
    if hidden_lines:
        lis = []
        for h in hidden_lines:
            flw_part = f" ｜ 主力 {h.net_inflow_yi:+.1f}亿" if h.net_inflow_yi is not None else ""
            ldr_part = f" · {e(h.leader_name)}" if h.leader_name else ""
            lis.append(f"<li><b>{e(h.board_name)}</b>（{h.change_pct:+.2f}%{flw_part}{ldr_part}）：{e(h.note)}</li>")
        hidden_html = f"<h4>盘面暗线（消息面低曝光、盘面资金先行）</h4><ul class='meta-list'>{''.join(lis)}</ul>"

    flow_lis = ""
    if review.ind_inflow:
        flow_lis += f"<li><b>主力净流入 Top5</b>：{e('、'.join(f'{b.name}({b.net_inflow_yi:+.1f}亿)' for b in review.ind_inflow[:5]))}</li>"
    if review.ind_outflow:
        flow_lis += f"<li><b>主力净流出 Top5</b>：{e('、'.join(f'{b.name}({b.net_inflow_yi:+.1f}亿)' for b in review.ind_outflow[:5]))}</li>"
    if not review.has_board_flow:
        flow_lis += f"<li><b>板块数据源</b>：{e(review.board_source)}（单板块主力净流向暂缺，两市总体主力净流向见上方）</li>"

    return (
        f"<div class='subblock'>"
        f"<h3>交易日盘面复盘（{e(review.trade_date)} <span class='pill {cyc_cls}'>{e(review.sentiment_cycle)} {review.sentiment_score}/100</span>）</h3>"
        f"<div class='metrics'>"
        f"<div class='metric'><b>{review.zt_count} / {review.dt_count}</b><span>涨停 / 跌停（炸板 {review.zb_count}）</span></div>"
        f"<div class='metric'><b>{review.seal_rate}%</b><span>封板率（最高 {review.max_board} 板）</span></div>"
        f"<div class='metric'><b>{(f'{review.main_net_yi:+.1f}亿' if review.flow_ok else '—')}</b><span>两市主力净流向</span></div>"
        f"<div class='metric'><b>{(f'{review.turnover_yi:,.0f}亿' if review.index_ok else '—')}</b><span>两市成交额</span></div>"
        f"</div>"
        f"<ul class='meta-list'>"
        f"<li><b>涨停行业集中度</b>：{e(zt_ind_str or '暂无')}</li>"
        f"<li><b>领涨行业 Top5</b>：{e('、'.join(f'{b.name}({b.change_pct:+.2f}%)' for b in review.ind_gainers[:5]))}</li>"
        f"<li><b>领跌行业 Top5</b>：{e('、'.join(f'{b.name}({b.change_pct:+.2f}%)' for b in review.ind_losers[:5]))}</li>"
        f"{flow_lis}"
        f"<li><b>领涨概念 Top5</b>：{e('、'.join(f'{b.name}({b.change_pct:+.2f}%)' for b in review.concept_gainers[:5]))}</li>"
        f"</ul>"
        f"<h4>连板天梯</h4><ul class='meta-list ladder'>{ladder_html}</ul>"
        f"</div>"
        f"<div class='subblock'>"
        f"<h3>消息面热点 vs 盘面实况对比（共振 · 预期差 · 盘面暗线）</h3>"
        f"<table><thead><tr><th>消息面热点</th><th>24h热度</th><th>对应行业</th><th>平均涨跌</th><th>主力净流(亿)</th><th>涨停</th><th>判定</th><th>盘面印证</th></tr></thead>"
        f"<tbody>{comp_rows}</tbody></table>"
        f"{bc_html}{hidden_html}"
        f"</div>"
    )


def review_to_dict(
    review: MarketReview,
    comparisons: list[SectorComparison],
    hidden_lines: list[HiddenLineItem],
) -> dict[str, Any]:
    """转为 JSON 可序列化字典用于落盘 market_review.json。"""
    return {
        "ok": review.ok,
        "status": review.status,
        "board_source": review.board_source,
        "has_board_flow": review.has_board_flow,
        "trade_date": review.trade_date,
        "fetched_at": review.fetched_at.isoformat(),
        "sentiment_score": review.sentiment_score,
        "sentiment_cycle": review.sentiment_cycle,
        "turnover_yi": review.turnover_yi if review.index_ok else None,
        "breadth": {"up": review.up_count, "down": review.down_count, "flat": review.flat_count},
        "capital_flow_yi": {
            "main_net": review.main_net_yi if review.flow_ok else None,
            "super_large": review.super_large_yi,
            "large": review.large_yi,
        },
        "limit_pool": {
            "zt_count": review.zt_count,
            "dt_count": review.dt_count,
            "zb_count": review.zb_count,
            "seal_rate": review.seal_rate,
            "max_board": review.max_board,
            "board_ladder": review.board_ladder,
            "zt_industries": review.zt_industries,
        },
        "short_term": {
            "prev_zt_count": review.prev_zt_count,
            "prev_zt_up_count": review.prev_zt_up_count,
            "prev_zt_avg_pct": review.prev_zt_avg_pct,
            "prev_zt_win_rate": review.prev_zt_win_rate,
            "promotion_rates": review.promotion_rates,
        },
        "lhb": {
            "ok": review.lhb_ok,
            "top_buy": review.lhb_top_buy,
            "inst_buy": review.lhb_inst_buy,
        },
        "indices": review.indices,
        "ind_gainers": [asdict(b) for b in review.ind_gainers],
        "ind_losers": [asdict(b) for b in review.ind_losers],
        "ind_inflow": [asdict(b) for b in review.ind_inflow],
        "ind_outflow": [asdict(b) for b in review.ind_outflow],
        "concept_gainers": [asdict(b) for b in review.concept_gainers],
        "hotspot_vs_market_comparison": [asdict(c) for c in comparisons],
        "bias_consistency": bias_consistency(comparisons),
        "hidden_lines": [asdict(h) for h in hidden_lines],
    }
