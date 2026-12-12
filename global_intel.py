# -*- coding: utf-8 -*-
"""
全球事件雷达与前瞻日历模块
==========================
借鉴 GitHub 开源金融与全球事件热点 Skill 体系的核心特色：
  1. tradermonty/claude-trading-skills (economic-calendar-fetcher)：未来 5 天全球高影响宏观/央行/科技/地缘事件前瞻日历
  2. RKiding/Awesome-finance-skills (alphaear-news)：Polymarket 真金白银预测市场赔率（宏观/金融/地缘 24h 成交量 Top 事件）
  3. koala73/worldmonitor：全球跨区域事件态势感知（零 API Key 公开源，失败优雅降级，不编造数据）

仅做公开信息汇总与市场隐含概率展示，不构成任何投资或买卖建议。
"""
from __future__ import annotations

import html
import json
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any

import requests

from config import HTTP, TZ

_WSCN_CAL_URL = "https://api-one-wscn.awtmt.com/apiv1/finance/macrodatas"
_POLY_EVENTS_URL = "https://gamma-api.polymarket.com/events"
_POLY_TAGS = [
    ("economy", "宏观/央行"),
    ("finance", "金融/资产"),
    ("geopolitics", "地缘/全球"),
]


@dataclass
class CalendarEvent:
    time_str: str
    country: str
    importance: int
    title: str
    previous: str = ""
    forecast: str = ""


@dataclass
class PredictionMarket:
    category: str
    title: str
    leading_outcome: str
    probability_pct: float
    volume_24h_usd: float
    url: str = ""


@dataclass
class GlobalIntel:
    ok: bool
    status: str
    fetched_at: datetime
    calendar_events: list[CalendarEvent] = field(default_factory=list)
    prediction_markets: list[PredictionMarket] = field(default_factory=list)


def _http_get(url: str, params: dict[str, Any] | None = None, timeout: float = 7.0, prefer_proxy: bool = False) -> requests.Response:
    headers = {"User-Agent": HTTP["user_agent"], "Accept": "application/json,*/*", "Connection": "close"}
    order = (True, False) if prefer_proxy else (False, True)
    last_exc: Exception | None = None
    for trust_env in order:
        sess = requests.Session()
        sess.trust_env = trust_env
        try:
            r = sess.get(url, params=params, headers=headers, timeout=timeout)
            r.raise_for_status()
            return r
        except requests.RequestException as exc:
            last_exc = exc
            continue
    assert last_exc is not None
    raise last_exc


def fetch_global_calendar(days_ahead: int = 5, min_importance: int = 3, limit: int = 12, timeout: float = 7.0) -> list[CalendarEvent]:
    """抓取未来 N 天全球高影响宏观/政策/科技/地缘财经日历（华尔街见闻公开接口）。"""
    now_ts = int(time.time())
    r = _http_get(
        _WSCN_CAL_URL,
        params={"start": now_ts, "end": now_ts + days_ahead * 86400},
        timeout=timeout,
        prefer_proxy=False,
    )
    items = (r.json().get("data") or {}).get("items") or []
    events: list[CalendarEvent] = []
    seen_titles: set[str] = set()
    for it in items:
        imp = int(it.get("importance") or 0)
        if imp < min_importance:
            continue
        title = str(it.get("title") or "").strip()
        if not title or title in seen_titles:
            continue
        seen_titles.add(title)
        ts = int(it.get("public_date") or 0)
        dt_str = datetime.fromtimestamp(ts, TZ).strftime("%m-%d %H:%M") if ts > 0 else "待定"
        events.append(CalendarEvent(
            time_str=dt_str,
            country=str(it.get("country") or "全球").strip() or "全球",
            importance=imp,
            title=title,
            previous=str(it.get("previous") or "").strip(),
            forecast=str(it.get("forecast") or "").strip(),
        ))
    # 优先按重要性降序、时间升序保留最具影响力的前 N 条，再按时间顺序呈现
    events.sort(key=lambda e: (-e.importance, e.time_str))
    selected = events[:limit]
    selected.sort(key=lambda e: (e.time_str, -e.importance))
    return selected


def _extract_leading_outcome(ev: dict[str, Any]) -> tuple[str, float]:
    """从 Polymarket 单选/多选子市场中提取当前概率最高的主流选项。"""
    markets = ev.get("markets") or []
    best_label = ""
    best_prob = -1.0

    for m in markets:
        if m.get("closed"):
            continue
        try:
            prices = json.loads(m.get("outcomePrices") or "[]")
            outcomes = json.loads(m.get("outcomes") or "[]")
        except (TypeError, ValueError):
            continue
        if not prices or not outcomes:
            continue

        if len(markets) == 1:
            # 二元或单项市场：取概率最高的一侧
            for out_name, p_raw in zip(outcomes, prices):
                p = float(p_raw) * 100.0
                if p > best_prob:
                    best_prob = p
                    best_label = str(out_name)
        else:
            # 多选项市场：取各子市场 "Yes" 概率最高者
            yes_p = float(prices[0]) * 100.0
            label = str(m.get("groupItemTitle") or m.get("question") or outcomes[0]).strip()
            if yes_p > best_prob:
                best_prob = yes_p
                best_label = label

    if best_prob < 0:
        return "—", 0.0
    return best_label[:36], round(best_prob, 1)


def fetch_polymarket_signals(limit_per_tag: int = 4, timeout: float = 8.0) -> list[PredictionMarket]:
    """抓取 Polymarket 宏观/金融/地缘板块 24h 成交量最高的实时预测市场赔率。"""
    results: list[PredictionMarket] = []
    seen_slugs: set[str] = set()

    for tag, cat_cn in _POLY_TAGS:
        try:
            r = _http_get(
                _POLY_EVENTS_URL,
                params={
                    "active": "true",
                    "closed": "false",
                    "tag_slug": tag,
                    "limit": 8,
                    "order": "volume24hr",
                    "ascending": "false",
                },
                timeout=timeout,
                prefer_proxy=True,
            )
            evs = r.json() if isinstance(r.json(), list) else []
        except Exception:
            continue

        added = 0
        for ev in evs:
            slug = str(ev.get("slug") or "")
            title = str(ev.get("title") or "").strip()
            if not title or slug in seen_slugs:
                continue
            vol24 = float(ev.get("volume24hr") or 0.0)
            if vol24 < 5000:
                continue
            outcome, prob = _extract_leading_outcome(ev)
            if prob <= 0:
                continue
            seen_slugs.add(slug)
            results.append(PredictionMarket(
                category=cat_cn,
                title=title[:72],
                leading_outcome=outcome,
                probability_pct=prob,
                volume_24h_usd=round(vol24, 0),
                url=f"https://polymarket.com/event/{slug}" if slug else "",
            ))
            added += 1
            if added >= limit_per_tag:
                break

    results.sort(key=lambda m: -m.volume_24h_usd)
    return results[:10]


def fetch_global_intel(timeout: float = 8.0) -> GlobalIntel:
    """并发拉取全球前瞻财经日历与 Polymarket 预测市场概率。"""
    now = datetime.now(TZ)
    cal_events: list[CalendarEvent] = []
    poly_items: list[PredictionMarket] = []
    errors: list[str] = []

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_cal = pool.submit(fetch_global_calendar, 5, 3, 12, timeout)
        f_poly = pool.submit(fetch_polymarket_signals, 4, timeout)
        try:
            cal_events = f_cal.result()
        except Exception as exc:
            errors.append(f"财经日历:{type(exc).__name__}")
        try:
            poly_items = f_poly.result()
        except Exception as exc:
            errors.append(f"Polymarket:{type(exc).__name__}")

    ok = bool(cal_events or poly_items)
    if not errors and ok:
        status = f"成功（财经日历 {len(cal_events)} 条 ｜ Polymarket {len(poly_items)} 条）"
    elif ok:
        status = f"部分成功（日历 {len(cal_events)} / 预测市场 {len(poly_items)}；跳过：{','.join(errors)}）"
    else:
        status = f"获取失败（{','.join(errors) or '无数据'}）"

    return GlobalIntel(
        ok=ok,
        status=status,
        fetched_at=now,
        calendar_events=cal_events,
        prediction_markets=poly_items,
    )


def render_global_intel_markdown(intel: GlobalIntel | None) -> str:
    if not intel or not intel.ok:
        return ""
    lines: list[str] = []
    if intel.calendar_events:
        lines += [
            "",
            "### 全球重大事件前瞻（未来 5 天高影响财经/地缘日历）",
            "",
            "| 北京时间 | 国家/地区 | 重要度 | 事件 / 指标 | 前值 / 预期 |",
            "| --- | --- | --- | --- | --- |",
        ]
        for ev in intel.calendar_events:
            stars = "★" * min(5, max(1, ev.importance))
            pf = " / ".join(x for x in (ev.previous, ev.forecast) if x) or "—"
            t_clean = ev.title.replace("|", "｜")
            lines.append(f"| {ev.time_str} | {ev.country} | {stars} | {t_clean} | {pf} |")

    if intel.prediction_markets:
        lines += [
            "",
            "### 全球预测市场赔率雷达（Polymarket 真金白银隐含概率）",
            "",
            "| 类别 | 全球宏观 / 地缘 / 金融事件 | 主流预期选项 | 隐含概率 | 24h成交额(USD) |",
            "| --- | --- | --- | ---: | ---: |",
        ]
        for pm in intel.prediction_markets:
            t_clean = pm.title.replace("|", "｜")
            t_cell = f"[{t_clean}]({pm.url})" if pm.url else t_clean
            lines.append(
                f"| {pm.category} | {t_cell} | {pm.leading_outcome.replace('|', '｜')} | "
                f"**{pm.probability_pct:.1f}%** | \\${pm.volume_24h_usd:,.0f} |"
            )
    lines.append("")
    return "\n".join(lines)


def render_global_intel_html(intel: GlobalIntel | None) -> str:
    if not intel or not intel.ok:
        return ""
    e = html.escape
    parts: list[str] = []
    if intel.calendar_events:
        rows = ""
        for ev in intel.calendar_events:
            stars = "★" * min(5, max(1, ev.importance))
            pf = " / ".join(x for x in (ev.previous, ev.forecast) if x) or "—"
            rows += (
                f"<tr><td>{e(ev.time_str)}</td><td>{e(ev.country)}</td>"
                f"<td><span class='pill {'bad' if ev.importance >= 4 else 'warn'}'>{stars}</span></td>"
                f"<td>{e(ev.title)}</td><td class='muted'>{e(pf)}</td></tr>"
            )
        parts.append(
            "<div class='subblock'><h3>全球重大事件前瞻（未来 5 天高影响财经/地缘日历）</h3>"
            "<table><thead><tr><th>北京时间</th><th>国家/地区</th><th>重要度</th><th>事件 / 指标</th><th>前值 / 预期</th></tr></thead>"
            f"<tbody>{rows}</tbody></table></div>"
        )

    if intel.prediction_markets:
        rows = ""
        for pm in intel.prediction_markets:
            t_html = f"<a href='{e(pm.url)}' target='_blank' rel='noopener'>{e(pm.title)}</a>" if pm.url else e(pm.title)
            rows += (
                f"<tr><td><span class='pill info'>{e(pm.category)}</span></td>"
                f"<td>{t_html}</td><td>{e(pm.leading_outcome)}</td>"
                f"<td><b>{pm.probability_pct:.1f}%</b></td><td>${pm.volume_24h_usd:,.0f}</td></tr>"
            )
        parts.append(
            "<div class='subblock'><h3>全球预测市场赔率雷达（Polymarket 隐含概率）</h3>"
            "<table><thead><tr><th>类别</th><th>全球事件</th><th>主流预期</th><th>隐含概率</th><th>24h成交额(USD)</th></tr></thead>"
            f"<tbody>{rows}</tbody></table></div>"
        )
    return "".join(parts)


def global_intel_to_dict(intel: GlobalIntel) -> dict[str, Any]:
    return {
        "ok": intel.ok,
        "status": intel.status,
        "fetched_at": intel.fetched_at.isoformat(),
        "calendar_events": [asdict(ev) for ev in intel.calendar_events],
        "prediction_markets": [asdict(pm) for pm in intel.prediction_markets],
    }
