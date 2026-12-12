# -*- coding: utf-8 -*-
"""
市场盘面与情绪温度快照（A股核心指数 + 港美外盘 + 黄金/原油/离岸人民币）
========================================================================
借鉴开源 A 股投研 Skill 的盘面脉搏模块，优先读取东方财富公开行情接口，
失败时自动降级至腾讯公开行情接口。只做客观盘面数据展示，不构成投资建议。
"""
from __future__ import annotations

import html
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime

import requests

from config import HTTP, TZ

_EM_URL = (
    "https://push2.eastmoney.com/api/qt/ulist.np/get"
    "?fltt=2&fields=f2,f3,f4,f6,f12,f14,f104,f105,f106"
    "&secids=1.000001,0.399001,0.399006,1.000688,100.HSI,100.SPX,100.NDX,100.DJIA,133.USDCNH,101.GC00Y,102.CL00Y"
)
_QQ_URL = "https://qt.gtimg.cn/q=sh000001,sz399001,sz399006,sh000688,hkHSI,usINX,usIXIC,usDJI"
_YAHOO_RISK_SYMBOLS = [
    ("^VIX", "VIX", "VIX恐慌指数", "全球风险温度"),
    ("^TNX", "US10Y", "美债10Y收益率(%)", "全球风险温度"),
    ("DX-Y.NYB", "DXY", "美元指数", "全球风险温度"),
    ("BTC-USD", "BTC", "比特币(USD)", "全球风险温度"),
]

_A_SHARE_CODES = {"000001", "399001", "399006", "000688"}
_QQ_GROUPS = {
    "000001": ("上证指数", "A股"),
    "399001": ("深证成指", "A股"),
    "399006": ("创业板指", "A股"),
    "000688": ("科创50", "A股"),
    "HSI": ("恒生指数", "港美外盘与宏观"),
    "INX": ("标普500", "港美外盘与宏观"),
    "IXIC": ("纳斯达克", "港美外盘与宏观"),
    "DJI": ("道琼斯", "港美外盘与宏观"),
}


@dataclass
class IndexQuote:
    code: str
    name: str
    group: str
    price: float
    change_pct: float
    change_val: float
    amount: float = 0.0
    up_count: int = 0
    down_count: int = 0
    flat_count: int = 0


@dataclass
class MarketSnapshot:
    ok: bool
    status: str
    fetched_at: datetime
    quotes: list[IndexQuote] = field(default_factory=list)
    a_share_turnover_yi: float = 0.0
    a_share_up: int = 0
    a_share_down: int = 0
    a_share_flat: int = 0
    mood_label: str = "暂无数据"
    global_regime: str = ""
    vix_level: float | None = None
    us10y_level: float | None = None


def _safe_float(val: object, default: float = 0.0) -> float:
    try:
        if val is None or val == "-" or val == "":
            return default
        return float(val)
    except (TypeError, ValueError):
        return default


def _safe_int(val: object, default: int = 0) -> int:
    try:
        if val is None or val == "-" or val == "":
            return default
        return int(float(val))
    except (TypeError, ValueError):
        return default


def _compute_mood(up: int, down: int) -> str:
    total = up + down
    if total <= 0:
        return "暂无涨跌家数"
    ratio = up / total
    if ratio >= 0.65:
        return "普涨偏暖"
    if ratio >= 0.52:
        return "结构偏暖"
    if ratio >= 0.45:
        return "震荡分化"
    if ratio >= 0.32:
        return "结构偏弱"
    return "普跌偏冷"


def _get_json_or_text(url: str, timeout: float) -> requests.Response:
    headers = {"User-Agent": HTTP["user_agent"], "Accept": "*/*", "Connection": "close"}
    urls = [url]
    if "https://push2.eastmoney.com/" in url:
        urls.append(url.replace("https://push2.eastmoney.com/", "https://push2delay.eastmoney.com/", 1))
    last_exc: Exception | None = None
    for target_url in urls:
        for trust_env in (False, True):
            sess = requests.Session()
            sess.trust_env = trust_env
            try:
                resp = sess.get(target_url, headers=headers, timeout=timeout)
                resp.raise_for_status()
                return resp
            except requests.RequestException as exc:
                last_exc = exc
                continue
    assert last_exc is not None
    raise last_exc


def _populate_breadth(snap: MarketSnapshot) -> None:
    by_code = {q.code: q for q in snap.quotes}
    sh = by_code.get("000001")
    sz = by_code.get("399001")
    amt = (sh.amount if sh else 0.0) + (sz.amount if sz else 0.0)
    snap.a_share_turnover_yi = round(amt / 1e8, 1) if amt > 0 else 0.0
    snap.a_share_up = (sh.up_count if sh else 0) + (sz.up_count if sz else 0)
    snap.a_share_down = (sh.down_count if sh else 0) + (sz.down_count if sz else 0)
    snap.a_share_flat = (sh.flat_count if sh else 0) + (sz.flat_count if sz else 0)
    snap.mood_label = _compute_mood(snap.a_share_up, snap.a_share_down)


def _fetch_one_yahoo(symbol: str, code: str, name: str, group: str, timeout: float = 5.0) -> IndexQuote | None:
    from urllib.parse import quote

    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{quote(symbol, safe='')}?range=2d&interval=1d"
    headers = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
        "Accept": "application/json,*/*",
        "Connection": "close",
    }
    for trust_env in (True, False):
        sess = requests.Session()
        sess.trust_env = trust_env
        try:
            r = sess.get(url, headers=headers, timeout=timeout)
            r.raise_for_status()
            res = ((r.json().get("chart") or {}).get("result") or [None])[0]
            if not res:
                continue
            meta = res.get("meta") or {}
            px = _safe_float(meta.get("regularMarketPrice"))
            prev = _safe_float(meta.get("chartPreviousClose") or meta.get("previousClose"))
            if px <= 0:
                continue
            chg_val = round(px - prev, 3) if prev > 0 else 0.0
            chg_pct = round((px - prev) / prev * 100.0, 2) if prev > 0 else 0.0
            return IndexQuote(
                code=code, name=name, group=group,
                price=round(px, 2), change_pct=chg_pct, change_val=round(chg_val, 2),
            )
        except Exception:
            continue
    return None


def _enrich_global_risk_gauges(snap: MarketSnapshot, timeout: float = 5.0) -> None:
    """补充 VIX / 美债10Y / 美元指数 / BTC 并判定全球宏观风险偏好（借鉴 news-aggregator-skill / market-intel）。"""
    risk_quotes: list[IndexQuote] = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = [pool.submit(_fetch_one_yahoo, sym, code, name, grp, timeout) for sym, code, name, grp in _YAHOO_RISK_SYMBOLS]
        for fut in futs:
            try:
                q = fut.result()
                if q is not None:
                    risk_quotes.append(q)
            except Exception:
                continue
    if not risk_quotes:
        return
    snap.quotes.extend(risk_quotes)
    by_code = {q.code: q for q in snap.quotes}
    vix = by_code.get("VIX")
    tnx = by_code.get("US10Y")
    spx = by_code.get("SPX") or by_code.get("INX")
    snap.vix_level = vix.price if vix else None
    snap.us10y_level = tnx.price if tnx else None

    if vix:
        if vix.price >= 28.0 or (vix.price >= 22.0 and spx and spx.change_pct <= -1.0):
            snap.global_regime = f"Risk-Off 避险升温（VIX {vix.price:.2f}）"
        elif vix.price >= 20.0:
            snap.global_regime = f"谨慎波动（VIX {vix.price:.2f}）"
        elif vix.price < 15.0 and (not spx or spx.change_pct >= -0.3):
            snap.global_regime = f"Risk-On 风险偏好偏暖（VIX {vix.price:.2f}）"
        else:
            snap.global_regime = f"中性震荡（VIX {vix.price:.2f}）"


def fetch_market_snapshot(timeout: float = 8.0) -> MarketSnapshot:
    """抓取 A 股核心指数、涨跌家数情绪及港美/商品/汇率隔夜快照。"""
    now = datetime.now(TZ)
    # 1) 主源：东方财富公开行情接口
    try:
        resp = _get_json_or_text(_EM_URL, timeout=timeout)
        data = resp.json()
        diff = (data.get("data") or {}).get("diff") or []
        quotes: list[IndexQuote] = []
        for row in diff:
            code = str(row.get("f12") or "").strip()
            name = str(row.get("f14") or "").strip()
            if not code or not name:
                continue
            group = "A股" if code in _A_SHARE_CODES else "港美外盘与宏观"
            quotes.append(IndexQuote(
                code=code,
                name=name,
                group=group,
                price=_safe_float(row.get("f2")),
                change_pct=_safe_float(row.get("f3")),
                change_val=_safe_float(row.get("f4")),
                amount=_safe_float(row.get("f6")),
                up_count=_safe_int(row.get("f104")),
                down_count=_safe_int(row.get("f105")),
                flat_count=_safe_int(row.get("f106")),
            ))
        if quotes:
            snap = MarketSnapshot(ok=True, status="成功（东方财富行情）", fetched_at=now, quotes=quotes)
            _populate_breadth(snap)
            _enrich_global_risk_gauges(snap)
            return snap
    except Exception:
        pass

    # 2) 降级源：腾讯公开行情接口
    try:
        resp = _get_json_or_text(_QQ_URL, timeout=timeout)
        quotes = []
        for line in resp.text.splitlines():
            if "~" not in line or "=" not in line:
                continue
            parts = line.split("=", 1)[1].strip().strip('";').split("~")
            if len(parts) < 33:
                continue
            raw_code = parts[2].strip()
            code = raw_code.split(".")[0]
            name_default, group = _QQ_GROUPS.get(code, (parts[1].strip(), "港美外盘与宏观"))
            name = name_default or parts[1].strip()
            price = _safe_float(parts[3])
            change_val = _safe_float(parts[31])
            change_pct = _safe_float(parts[32])
            amount_wan = _safe_float(parts[37]) if len(parts) > 37 else 0.0
            quotes.append(IndexQuote(
                code=code,
                name=name,
                group=group,
                price=price,
                change_pct=change_pct,
                change_val=change_val,
                amount=amount_wan * 1e4 if group == "A股" else 0.0,
            ))
        if quotes:
            snap = MarketSnapshot(ok=True, status="降级成功（腾讯行情）", fetched_at=now, quotes=quotes)
            _populate_breadth(snap)
            _enrich_global_risk_gauges(snap)
            return snap
    except Exception as exc:
        return MarketSnapshot(ok=False, status=f"获取失败：{type(exc).__name__}", fetched_at=now)

    return MarketSnapshot(ok=False, status="获取失败：行情列表为空", fetched_at=now)


def render_snapshot_markdown(snap: MarketSnapshot | None) -> str:
    """渲染市场盘面快照 Markdown 区块。"""
    if not snap or not snap.ok or not snap.quotes:
        msg = snap.status if snap else "未抓取"
        return f"\n### 市场盘面快照（A股情绪温度 & 隔夜外盘）\n\n_暂无盘面行情数据（{msg}）。_\n"

    lines = ["", "### 市场盘面快照（A股情绪温度 & 隔夜外盘）", ""]
    if snap.a_share_up or snap.a_share_down or snap.a_share_turnover_yi:
        breadth_parts = []
        if snap.a_share_turnover_yi > 0:
            breadth_parts.append(f"沪深成交额 **{snap.a_share_turnover_yi:,.1f} 亿元**")
        if snap.a_share_up + snap.a_share_down > 0:
            breadth_parts.append(
                f"涨跌家数 **涨 {snap.a_share_up} / 跌 {snap.a_share_down} / 平 {snap.a_share_flat}**"
                f"（情绪温度：**{snap.mood_label}**）"
            )
        lines.append(f"- A股盘面：{' ｜ '.join(breadth_parts)}（快照时间：{snap.fetched_at:%m-%d %H:%M}，来源：{snap.status}）")
    else:
        lines.append(f"- 快照时间：{snap.fetched_at:%m-%d %H:%M}（来源：{snap.status}）")

    if snap.global_regime:
        tnx_s = f" ｜ 美债10Y **{snap.us10y_level:.2f}%**" if snap.us10y_level is not None else ""
        lines.append(f"- 全球宏观风险温度：**{snap.global_regime}**{tnx_s}")

    lines += [
        "",
        "| 市场 | 指数 / 标的 | 最新点位 | 涨跌幅 | 涨跌额 | 成交额(亿) |",
        "| --- | --- | ---: | ---: | ---: | ---: |",
    ]
    for q in snap.quotes:
        sign = "+" if q.change_pct > 0 else ""
        val_sign = "+" if q.change_val > 0 else ""
        amt_str = f"{q.amount / 1e8:,.1f}" if q.amount > 0 else "—"
        lines.append(
            f"| {q.group} | {q.name} ({q.code}) | {q.price:,.2f} | "
            f"{sign}{q.change_pct:.2f}% | {val_sign}{q.change_val:.2f} | {amt_str} |"
        )
    lines.append("")
    return "\n".join(lines)


def render_snapshot_html(snap: MarketSnapshot | None) -> str:
    """渲染纯 CSS 盘面快照 HTML 卡片网格。"""
    e = html.escape
    if not snap or not snap.ok or not snap.quotes:
        msg = e(snap.status if snap else "未抓取")
        return f"<div class='subblock'><h3>市场盘面快照</h3><p class='muted'>暂无盘面行情数据（{msg}）。</p></div>"

    cards = []
    for q in snap.quotes:
        cls = "up" if q.change_pct > 0 else ("dn" if q.change_pct < 0 else "flat")
        sign = "+" if q.change_pct > 0 else ""
        amt_html = f"<span>成交 {q.amount / 1e8:,.0f}亿</span>" if q.amount > 0 else f"<span>{e(q.group)}</span>"
        cards.append(
            f"<div class='qcard {cls}'>"
            f"<div class='qname'>{e(q.name)}</div>"
            f"<div class='qpx'>{q.price:,.2f}</div>"
            f"<div class='qchg'>{sign}{q.change_pct:.2f}%</div>"
            f"<div class='qmeta'>{amt_html}</div>"
            f"</div>"
        )

    breadth_html = ""
    total_bd = snap.a_share_up + snap.a_share_down
    if total_bd > 0 or snap.a_share_turnover_yi > 0:
        up_pct = round(snap.a_share_up / total_bd * 100, 1) if total_bd > 0 else 50.0
        breadth_html = (
            f"<div class='breadth'>"
            f"<span>沪深成交额 <b>{snap.a_share_turnover_yi:,.1f} 亿元</b></span>"
            f"<span>涨 <b>{snap.a_share_up}</b> / 跌 <b>{snap.a_share_down}</b> / 平 {snap.a_share_flat}</span>"
            f"<span class='pill {'ok' if up_pct >= 52 else ('bad' if up_pct < 45 else 'warn')}'>{e(snap.mood_label)}</span>"
            f"<div class='btrack'><i style='width:{up_pct}%'></i></div>"
            f"</div>"
        )

    regime_html = ""
    if snap.global_regime:
        tnx_s = f" ｜ 美债10Y <b>{snap.us10y_level:.2f}%</b>" if snap.us10y_level is not None else ""
        r_cls = "bad" if "Risk-Off" in snap.global_regime else ("ok" if "Risk-On" in snap.global_regime else "warn")
        regime_html = f"<p class='muted'>全球宏观风险温度：<span class='pill {r_cls}'>{e(snap.global_regime)}</span>{tnx_s}</p>"

    return (
        f"<div class='subblock'>"
        f"<h3>市场盘面快照（A股情绪温度 &amp; 隔夜外盘 <small class='muted'>{e(snap.fetched_at.strftime('%m-%d %H:%M'))} · {e(snap.status)}</small>）</h3>"
        f"{breadth_html}{regime_html}"
        f"<div class='qgrid'>{''.join(cards)}</div>"
        f"</div>"
    )
