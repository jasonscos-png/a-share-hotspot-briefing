# -*- coding: utf-8 -*-
"""
金融市场与全球事件可视化驾驶舱（Single-File Interactive Visual Dashboard）
==========================================================================
借鉴 GitHub 开源可视化看板 Skill 的设计体系：
  1. open-design/plugins (Trading Analysis Dashboard & FlowAI Bento Grid)：
     左侧固定导航栏 + 顶部行情跑马灯 + Bento 卡片网格 + 日/夜主题一键切换（精致浅色研报风 / 华尔街暗黑终端风）
  2. SentiSenseApp / dalglpet/marketpulse（零外部 CDN 依赖、100% 本地离线可打开）：
     纯内联 SVG 情绪温度半圆仪表盘、涨跌广度双向柱、领涨/领跌行业双向柱状图、连板天梯视觉阶梯、Polymarket 概率进度条
  3. awesome-claude-corporate-skills / single-html-dashboard：
     内嵌结构化 JSON 数据源 + 客户端即时搜索（⌘K / Ctrl+K）、按影响度分级/分类/板块/事件类型筛选、多维度排序

仅作公开金融与全球事件信息的可视化展示，不构成任何投资或买卖建议。
"""
from __future__ import annotations

import html
import json
import math
from pathlib import Path
from typing import Any


def _svg_sentiment_gauge(score: float, label: str) -> str:
    """渲染 0-100 情绪周期半圆 SVG 仪表盘。"""
    s = max(0.0, min(100.0, float(score)))
    # 半圆弧：从 180° 到 0°（左到右）
    angle_deg = 180.0 - (s / 100.0) * 180.0
    rad = math.radians(angle_deg)
    cx, cy, r = 110.0, 96.0, 74.0
    nx = cx + (r - 12.0) * math.cos(rad)
    ny = cy - (r - 12.0) * math.sin(rad)
    arc_len = math.pi * r
    dash = (s / 100.0) * arc_len
    color = "#ef4444" if s >= 65 else ("#f59e0b" if s >= 45 else "#10b981")
    return (
        f'<svg viewBox="0 0 220 118" class="gauge-svg" aria-label="情绪温度仪表盘">'
        f'<defs><linearGradient id="gArc" x1="0%" y1="0%" x2="100%" y2="0%">'
        f'<stop offset="0%" stop-color="#10b981"/><stop offset="50%" stop-color="#f59e0b"/>'
        f'<stop offset="100%" stop-color="#ef4444"/></linearGradient></defs>'
        f'<path d="M 36 96 A 74 74 0 0 1 184 96" fill="none" stroke="var(--track)" stroke-width="14" stroke-linecap="round"/>'
        f'<path d="M 36 96 A 74 74 0 0 1 184 96" fill="none" stroke="url(#gArc)" stroke-width="14" '
        f'stroke-linecap="round" stroke-dasharray="{dash:.1f} {arc_len:.1f}"/>'
        f'<line x1="{cx}" y1="{cy}" x2="{nx:.1f}" y2="{ny:.1f}" stroke="{color}" stroke-width="3" stroke-linecap="round"/>'
        f'<circle cx="{cx}" cy="{cy}" r="5.5" fill="{color}"/>'
        f'<text x="{cx}" y="74" text-anchor="middle" class="gauge-num">{s:.1f}</text>'
        f'<text x="{cx}" y="114" text-anchor="middle" class="gauge-lbl">{html.escape(label)}</text>'
        f'</svg>'
    )


def _svg_industry_bars(gainers: list[dict], losers: list[dict]) -> str:
    """渲染领涨 Top6 vs 领跌 Top6 行业水平双向柱状图（纯 SVG）。"""
    g = gainers[:6]
    l = losers[:6]
    if not g and not l:
        return '<div class="empty-box">暂无行业涨跌数据</div>'

    max_abs = max(
        [abs(float(x.get("change_pct") or 0.0)) for x in g + l] + [1.0]
    )
    rows = g + list(reversed(l))
    # 去重（盘前可能全为 0.0 导致 g 与 l 相同）
    seen: set[str] = set()
    uniq: list[dict] = []
    for item in rows:
        nm = str(item.get("name") or "")
        if nm and nm not in seen:
            seen.add(nm)
            uniq.append(item)

    row_h = 26
    pad_t = 8
    h = pad_t + len(uniq) * row_h + 12
    mid_x = 240
    half_w = 155
    parts = [f'<svg viewBox="0 0 480 {h}" class="ind-svg" aria-label="行业强弱柱状图">']
    parts.append(f'<line x1="{mid_x}" y1="4" x2="{mid_x}" y2="{h-6}" stroke="var(--line)" stroke-width="1.2"/>')

    for idx, b in enumerate(uniq):
        y = pad_t + idx * row_h
        chg = float(b.get("change_pct") or 0.0)
        nm = html.escape(str(b.get("name") or "")[:9])
        w = max(2.0, abs(chg) / max_abs * half_w) if abs(chg) > 0.001 else 2.0
        if chg >= 0:
            bx = mid_x + 2
            col = "#dc2626" if chg > 0 else "#64748b"
            tx = bx + w + 5
            anchor = "start"
            lx = mid_x - 8
            l_anchor = "end"
        else:
            bx = mid_x - 2 - w
            col = "#059669"
            tx = bx - 5
            anchor = "end"
            lx = mid_x + 8
            l_anchor = "start"
        parts.append(
            f'<text x="{lx}" y="{y+16}" text-anchor="{l_anchor}" class="svg-lbl">{nm}</text>'
            f'<rect x="{bx:.1f}" y="{y+5}" width="{w:.1f}" height="14" rx="3" fill="{col}" opacity="0.88"/>'
            f'<text x="{tx:.1f}" y="{y+16}" text-anchor="{anchor}" class="svg-val" fill="{col}">{chg:+.2f}%</text>'
        )
    parts.append("</svg>")
    return "".join(parts)


def render_dashboard_html(payload: dict[str, Any]) -> str:
    """将结构化看板数据渲染为单文件交互式 HTML 驾驶舱。"""
    e = html.escape
    meta = payload.get("meta") or {}
    snap = payload.get("snapshot") or {}
    review = payload.get("review") or {}
    gintel = payload.get("global_intel") or {}
    sectors = payload.get("sectors") or []
    hot_kw = payload.get("hot_keywords") or []
    hotspots = payload.get("hotspots") or []
    sources = payload.get("sources") or []
    summary_text = str(payload.get("summary") or "")

    title = f"A股与全球事件热点可视化看板 · {meta.get('date', '')}"
    quotes = snap.get("quotes") or []

    # 1) 顶部行情跑马灯 + 分组行情卡片
    ticker_items = []
    for q in quotes:
        chg = float(q.get("change_pct") or 0.0)
        cls = "up" if chg > 0 else ("dn" if chg < 0 else "flat")
        sign = "+" if chg > 0 else ""
        ticker_items.append(
            f'<span class="tick {cls}"><b>{e(str(q.get("name","")))}</b> '
            f'{float(q.get("price") or 0):,.2f} <i>{sign}{chg:.2f}%</i></span>'
        )
    ticker_html = "".join(ticker_items) or '<span class="tick">行情数据暂未获取</span>'

    # 2) 资产分组卡片（A股 / 港美外盘与宏观 / 全球风险温度）
    quote_cards_html = ""
    for grp_name in ("A股", "港美外盘与宏观", "全球风险温度"):
        grp_q = [q for q in quotes if q.get("group") == grp_name]
        if not grp_q:
            continue
        cards = []
        for q in grp_q:
            chg = float(q.get("change_pct") or 0.0)
            cls = "up" if chg > 0 else ("dn" if chg < 0 else "flat")
            sign = "+" if chg > 0 else ""
            amt = float(q.get("amount") or 0.0)
            sub = f"成交 {amt/1e8:,.0f}亿" if amt > 0 else e(str(q.get("code") or ""))
            cards.append(
                f'<div class="qcard {cls}">'
                f'<div class="qtop"><span>{e(str(q.get("name","")))}</span><small>{sub}</small></div>'
                f'<div class="qmid"><b class="qpx">{float(q.get("price") or 0):,.2f}</b>'
                f'<span class="qchg">{sign}{chg:.2f}%</span></div>'
                f'</div>'
            )
        quote_cards_html += (
            f'<div class="qgrp"><div class="qgrp-title">{e(grp_name)}</div>'
            f'<div class="qgrid">{"".join(cards)}</div></div>'
        )

    # 3) 情绪仪表盘 & 盘面复盘
    rev_ok = bool(review.get("ok"))
    sent_score = float(review.get("sentiment_score") or 50.0)
    sent_cycle = str(review.get("sentiment_cycle") or "暂无")
    gauge_svg = _svg_sentiment_gauge(sent_score, f"{sent_cycle} ({review.get('trade_date','')})") if rev_ok else '<div class="empty-box">暂无复盘数据</div>'
    ind_svg = _svg_industry_bars(review.get("ind_gainers") or [], review.get("ind_losers") or []) if rev_ok else ""

    # 涨跌广度条
    bd = review.get("breadth") or {}
    up_n = int(bd.get("up") or snap.get("a_share_up") or 0)
    dn_n = int(bd.get("down") or snap.get("a_share_down") or 0)
    fl_n = int(bd.get("flat") or snap.get("a_share_flat") or 0)
    tot_bd = max(1, up_n + dn_n + fl_n)
    up_w = round(up_n / tot_bd * 100, 1)
    dn_w = round(dn_n / tot_bd * 100, 1)

    lp = review.get("limit_pool") or {}
    cf = review.get("capital_flow_yi") or {}
    main_net = cf.get("main_net")
    turnover = review.get("turnover_yi") or snap.get("a_share_turnover_yi")
    main_net_str = f"{float(main_net):+.1f}亿" if main_net is not None else "—"
    turnover_str = f"{float(turnover):,.1f}亿" if turnover else "—"

    # 连板天梯
    ladder_html = ""
    for row in (lp.get("board_ladder") or []):
        reps = "".join(f'<span class="chip">{e(r)}</span>' for r in (row.get("reps") or []))
        ladder_html += (
            f'<div class="ladder-row">'
            f'<span class="ladder-tier">{e(str(row.get("tier","")))} <b>{row.get("count",0)}</b></span>'
            f'<div class="ladder-chips">{reps}</div></div>'
        )
    if not ladder_html:
        ladder_html = '<div class="empty-box">暂无连板数据</div>'

    # 4) 消息面 vs 盘面共振对比表
    comps = review.get("hotspot_vs_market_comparison") or []
    comp_rows_html = ""
    for c in comps:
        rel = str(c.get("relation") or "")
        r_cls = "ok" if "主线共振" in rel else ("bad" if ("背离" in rel or "利空" in rel) else ("info" if "宏观" in rel else "warn"))
        chg = c.get("avg_change_pct")
        flw = c.get("total_net_inflow_yi")
        chg_s = f"{float(chg):+.2f}%" if chg is not None else "—"
        chg_cls = "up" if (chg is not None and float(chg) > 0) else ("dn" if (chg is not None and float(chg) < 0) else "")
        flw_s = f"{float(flw):+.1f}" if flw is not None else "—"
        comp_rows_html += (
            f'<tr>'
            f'<td><b>{e(str(c.get("sector","")))}</b><div class="sub">{c.get("news_count",0)}条 · {e(str(c.get("news_bias","")))}</div></td>'
            f'<td>{e("/".join(c.get("matched_boards") or []))}</td>'
            f'<td class="num {chg_cls}">{chg_s}</td>'
            f'<td class="num">{flw_s}</td>'
            f'<td class="num">{c.get("zt_hits",0)}</td>'
            f'<td><span class="pill {r_cls}">{e(rel)}</span></td>'
            f'<td class="sub">{e(str(c.get("note","")))}</td>'
            f'</tr>'
        )

    bc = review.get("bias_consistency") or {}
    bc_badge = (
        f'<span class="pill {"ok" if (bc.get("rate") or 0) >= 60 else "warn"}">'
        f'情绪方向一致率 {bc.get("hit",0)}/{bc.get("total",0)}（{bc.get("rate",0)}%）</span>'
        if bc.get("total") else ""
    )

    # 盘面暗线
    hiddens = review.get("hidden_lines") or []
    hidden_html = ""
    for h in hiddens:
        flw_p = f" · 主力 {float(h['net_inflow_yi']):+.1f}亿" if h.get("net_inflow_yi") is not None else ""
        ldr_p = f" · 领涨 {e(str(h.get('leader_name')))}" if h.get("leader_name") else ""
        hidden_html += (
            f'<div class="hidden-item">'
            f'<div class="hi-head"><b>{e(str(h.get("board_name","")))}</b>'
            f'<span class="up">{float(h.get("change_pct") or 0):+.2f}%</span></div>'
            f'<div class="sub">{e(str(h.get("kind","")))}{flw_p}{ldr_p} · 24h关联消息仅 {h.get("news_count",0)} 条</div>'
            f'</div>'
        )

    # 5) 板块热度聚合条形矩阵
    max_sec_cnt = max([int(s.get("count") or 0) for s in sectors] + [1])
    sec_bars_html = ""
    for s in sectors[:10]:
        cnt = int(s.get("count") or 0)
        pct = round(cnt / max_sec_cnt * 100, 1)
        bias = str(s.get("bias") or "")
        b_cls = "ok" if bias == "偏积极" else ("bad" if bias == "偏谨慎" else "warn")
        sec_bars_html += (
            f'<div class="sec-row">'
            f'<div class="sec-meta"><b>{e(str(s.get("sector","")))}</b>'
            f'<span class="pill {b_cls}">{e(bias)}</span>'
            f'<span class="sub">最高 {s.get("max_score",0)} · 多源 {s.get("cross_verified",0)}</span></div>'
            f'<div class="sec-bar-wrap"><div class="sec-bar"><i style="width:{pct}%"></i></div><b>{cnt}条</b></div>'
            f'</div>'
        )

    # 6) 热词趋势云
    kw_chips = []
    for r in hot_kw[:15]:
        tr = str(r.get("trend") or "—")
        t_cls = "ok" if tr in ("新晋", "升温") else ("bad" if tr == "降温" else "info")
        tr_badge = f' <em>{e(tr)}</em>' if tr != "—" else ""
        kw_chips.append(
            f'<button class="kw-chip {t_cls}" data-kw="{e(str(r.get("word","")))}" title="点击筛选包含该词的热点">'
            f'<b>{e(str(r.get("word","")))}</b> <small>{r.get("heat",0)}</small>{tr_badge}</button>'
        )
    kw_html = "".join(kw_chips) or '<span class="sub">暂无热词数据</span>'

    # 7) 全球前瞻日历 & Polymarket 赔率雷达
    cal_html = ""
    for ev in (gintel.get("calendar_events") or []):
        imp = int(ev.get("importance") or 3)
        stars = "★" * min(5, max(1, imp))
        pf = " / ".join(x for x in (ev.get("previous") or "", ev.get("forecast") or "") if x)
        pf_html = f'<span class="sub">前值/预期：{e(pf)}</span>' if pf else ""
        cal_html += (
            f'<div class="tl-item">'
            f'<div class="tl-time">{e(str(ev.get("time_str","")))}</div>'
            f'<div class="tl-dot {"hot" if imp >= 4 else ""}"></div>'
            f'<div class="tl-body">'
            f'<div class="tl-head"><span class="pill {"bad" if imp >= 4 else "warn"}">{e(str(ev.get("country","全球")))} {stars}</span>'
            f'<b>{e(str(ev.get("title","")))}</b></div>{pf_html}</div>'
            f'</div>'
        )
    if not cal_html:
        cal_html = '<div class="empty-box">暂无前瞻财经日历数据</div>'

    poly_html = ""
    for pm in (gintel.get("prediction_markets") or []):
        prob = float(pm.get("probability_pct") or 0.0)
        vol = float(pm.get("volume_24h_usd") or 0.0)
        u = str(pm.get("url") or "")
        t_link = f'<a href="{e(u)}" target="_blank" rel="noopener">{e(str(pm.get("title","")))}</a>' if u else e(str(pm.get("title","")))
        poly_html += (
            f'<div class="poly-item">'
            f'<div class="poly-top"><span class="pill info">{e(str(pm.get("category","")))}</span>'
            f'<span class="poly-title">{t_link}</span>'
            f'<span class="sub">24h ${vol:,.0f}</span></div>'
            f'<div class="poly-bar-row">'
            f'<span class="poly-out">{e(str(pm.get("leading_outcome","")))}</span>'
            f'<div class="poly-track"><i style="width:{min(100.0, prob):.1f}%"></i></div>'
            f'<b class="poly-pct">{prob:.1f}%</b></div>'
            f'</div>'
        )
    if not poly_html:
        poly_html = '<div class="empty-box">暂无 Polymarket 赔率数据</div>'

    # 8) 数据源状态表
    src_rows = "".join(
        f'<tr><td><b>{e(str(s.get("name","")))}</b></td>'
        f'<td><span class="pill {"ok" if s.get("ok") else "bad"}">{"成功" if s.get("ok") else "降级/跳过"}</span></td>'
        f'<td class="sub">{e(str(s.get("status","")))}</td></tr>'
        for s in sources
    )

    # 9) 嵌入客户端交互数据（严格转义 </script> 防止注入）
    client_hotspots = []
    sector_options: set[str] = set()
    event_options: set[str] = set()
    for idx, h in enumerate(hotspots, 1):
        secs = h.get("sectors") or []
        evs = h.get("event_types") or []
        for s in secs:
            sector_options.add(s)
        for ev_t in evs:
            event_options.add(ev_t)
        client_hotspots.append({
            "rank": idx,
            "title": h.get("title", ""),
            "content": h.get("content", ""),
            "score": float(h.get("score") or 0.0),
            "tier": h.get("tier", "低"),
            "category": h.get("category", "待核实"),
            "cred_label": h.get("credibility_label", ""),
            "cred_score": float(h.get("credibility_score") or 0.0),
            "direction": h.get("direction", "中性观察"),
            "policy_level": h.get("policy_level", ""),
            "market_level": h.get("market_level", ""),
            "impact": h.get("impact_judgement", ""),
            "sectors": secs,
            "stocks": h.get("stocks") or [],
            "events": evs,
            "detail": h.get("score_detail") or {},
            "sources": (h.get("sources") or [])[:3],
            "time": h.get("published_at") or "时间未标注",
            "is_web_x": bool(h.get("is_web_x")),
            "account": h.get("account") or "",
        })

    json_blob = json.dumps(client_hotspots, ensure_ascii=False).replace("</", "<\\/")
    sec_opts_html = '<option value="">全部板块</option>' + "".join(
        f'<option value="{e(s)}">{e(s)}</option>' for s in sorted(sector_options)
    )
    ev_opts_html = '<option value="">全部事件类型</option>' + "".join(
        f'<option value="{e(ev_t)}">{e(ev_t)}</option>' for ev_t in sorted(event_options)
    )

    regime_str = str(snap.get("global_regime") or "数据待更新")
    us10y_val = snap.get("us10y_level")
    us10y_str = f"US10Y {float(us10y_val):.2f}%" if us10y_val is not None else ""
    trading_badge = (
        '<span class="pill warn">休市日（非交易日强制生成）</span>'
        if meta.get("is_holiday") else '<span class="pill ok">A股交易日</span>'
    )

    return f"""<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{e(title)}</title>
<style>
:root {{
  --bg:#f4f5f7; --surface:#ffffff; --surface-2:#f8f9fb; --ink:#111827; --ink-2:#374151;
  --muted:#6b7280; --line:#e5e7eb; --track:#e5e7eb; --accent:#c81e1e; --accent-soft:#fef2f2;
  --up:#dc2626; --dn:#059669; --warn:#d97706; --info:#2563eb;
  --ok-bg:#ecfdf5; --ok-fg:#047857; --bad-bg:#fef2f2; --bad-fg:#b91c1c;
  --warn-bg:#fffbeb; --warn-fg:#b45309; --info-bg:#eff6ff; --info-fg:#1d4ed8;
  --shadow:0 1px 3px rgba(15,23,42,.06),0 1px 2px rgba(15,23,42,.04);
}}
[data-theme="dark"] {{
  --bg:#0b1120; --surface:#111827; --surface-2:#1e293b; --ink:#f3f4f6; --ink-2:#d1d5db;
  --muted:#9ca3af; --line:#1f2937; --track:#334155; --accent:#f87171; --accent-soft:rgba(248,113,113,.12);
  --up:#f87171; --dn:#34d399; --warn:#fbbf24; --info:#60a5fa;
  --ok-bg:rgba(16,185,129,.15); --ok-fg:#34d399; --bad-bg:rgba(239,68,68,.15); --bad-fg:#f87171;
  --warn-bg:rgba(245,158,11,.15); --warn-fg:#fbbf24; --info-bg:rgba(59,130,246,.15); --info-fg:#60a5fa;
  --shadow:0 4px 16px rgba(0,0,0,.35);
}}
* {{ box-sizing:border-box; }}
html {{ scroll-behavior:smooth; }}
body {{ margin:0; background:var(--bg); color:var(--ink); font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","SF Pro Display","Microsoft YaHei",sans-serif; font-size:14px; line-height:1.55; }}
a {{ color:var(--info); text-decoration:none; }} a:hover {{ text-decoration:underline; }}

/* 顶部行情条 */
.ticker-bar {{ position:sticky; top:0; z-index:40; background:var(--surface); border-bottom:1px solid var(--line); padding:7px 16px; display:flex; align-items:center; gap:14px; overflow-x:auto; white-space:nowrap; box-shadow:var(--shadow); }}
.ticker-brand {{ font-weight:800; font-size:13px; color:var(--accent); letter-spacing:.4px; padding-right:10px; border-right:1px solid var(--line); flex:none; }}
.tick {{ font-size:12px; color:var(--ink-2); padding:2px 8px; border-radius:6px; background:var(--surface-2); border:1px solid var(--line); }}
.tick b {{ color:var(--ink); font-weight:600; }}
.tick i {{ font-style:normal; font-weight:700; margin-left:4px; }}
.tick.up i, .up {{ color:var(--up); }} .tick.dn i, .dn {{ color:var(--dn); }} .tick.flat i {{ color:var(--muted); }}
.theme-btn {{ margin-left:auto; flex:none; border:1px solid var(--line); background:var(--surface-2); color:var(--ink); border-radius:8px; padding:4px 10px; font-size:12px; cursor:pointer; font-weight:600; }}
.theme-btn:hover {{ border-color:var(--accent); }}

/* 主框架：左侧固定导航 + 右侧 Bento 画布 */
.shell {{ display:grid; grid-template-columns:210px 1fr; max-width:1440px; margin:0 auto; gap:20px; padding:20px; }}
.sidebar {{ position:sticky; top:56px; height:fit-content; background:var(--surface); border:1px solid var(--line); border-radius:14px; padding:16px 12px; box-shadow:var(--shadow); }}
.nav-title {{ font-size:11px; text-transform:uppercase; letter-spacing:.8px; color:var(--muted); font-weight:700; padding:0 10px 8px; }}
.nav-link {{ display:flex; align-items:center; gap:8px; padding:8px 10px; border-radius:8px; color:var(--ink-2); font-size:13px; font-weight:500; margin-bottom:2px; }}
.nav-link:hover {{ background:var(--surface-2); color:var(--ink); text-decoration:none; }}
.nav-meta {{ margin-top:14px; padding-top:12px; border-top:1px solid var(--line); font-size:11.5px; color:var(--muted); padding-left:8px; line-height:1.6; }}

main {{ min-width:0; display:flex; flex-direction:column; gap:18px; }}
.card {{ background:var(--surface); border:1px solid var(--line); border-radius:14px; padding:20px 22px; box-shadow:var(--shadow); }}
.card-head {{ display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:10px; margin-bottom:14px; }}
.card-head h2 {{ margin:0; font-size:16px; font-weight:700; display:flex; align-items:center; gap:8px; }}
.card-head h2::before {{ content:""; width:4px; height:16px; border-radius:3px; background:var(--accent); display:inline-block; }}
.sub {{ font-size:12px; color:var(--muted); }}
.num {{ text-align:right; font-variant-numeric:tabular-nums; font-weight:600; }}

/* Hero 标题与 KPI */
.hero {{ background:linear-gradient(135deg,var(--surface) 0%,var(--surface-2) 100%); }}
.hero-top {{ display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:12px; margin-bottom:12px; }}
.hero h1 {{ margin:0; font-size:22px; letter-spacing:-.2px; }}
.summary-banner {{ background:var(--accent-soft); border:1px solid var(--line); border-left:4px solid var(--accent); border-radius:10px; padding:12px 14px; font-size:13.5px; font-weight:500; color:var(--ink); margin-bottom:16px; }}
.kpi-grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(160px,1fr)); gap:12px; }}
.kpi {{ background:var(--surface-2); border:1px solid var(--line); border-radius:12px; padding:13px 15px; }}
.kpi .klbl {{ font-size:11.5px; color:var(--muted); margin-bottom:4px; }}
.kpi .kval {{ font-size:22px; font-weight:800; line-height:1.15; font-variant-numeric:tabular-nums; }}
.kpi .ksub {{ font-size:11.5px; color:var(--muted); margin-top:4px; }}

/* Bento 网格 */
.bento-2 {{ display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:18px; }}
.bento-3-2 {{ display:grid; grid-template-columns:1.25fr 1fr; gap:18px; }}

/* 行情卡片 */
.qgrp {{ margin-bottom:14px; }} .qgrp:last-child {{ margin-bottom:0; }}
.qgrp-title {{ font-size:12px; font-weight:700; color:var(--muted); margin-bottom:8px; }}
.qgrid {{ display:grid; grid-template-columns:repeat(auto-fill,minmax(155px,1fr)); gap:10px; }}
.qcard {{ background:var(--surface-2); border:1px solid var(--line); border-radius:10px; padding:10px 12px; border-top:3px solid var(--muted); }}
.qcard.up {{ border-top-color:var(--up); }} .qcard.dn {{ border-top-color:var(--dn); }}
.qtop {{ display:flex; justify-content:space-between; font-size:11.5px; color:var(--muted); margin-bottom:4px; }}
.qmid {{ display:flex; align-items:baseline; justify-content:space-between; gap:6px; }}
.qpx {{ font-size:16px; font-variant-numeric:tabular-nums; }}
.qchg {{ font-size:12.5px; font-weight:700; }}
.qcard.up .qchg {{ color:var(--up); }} .qcard.dn .qchg {{ color:var(--dn); }}

/* SVG 仪表盘与图表 */
.gauge-wrap {{ display:grid; grid-template-columns:220px 1fr; gap:16px; align-items:center; }}
.gauge-svg {{ width:100%; max-width:220px; display:block; margin:0 auto; }}
.gauge-num {{ font-size:26px; font-weight:800; fill:var(--ink); }}
.gauge-lbl {{ font-size:12px; font-weight:600; fill:var(--muted); }}
.ind-svg {{ width:100%; display:block; }}
.svg-lbl {{ font-size:11.5px; fill:var(--ink-2); }}
.svg-val {{ font-size:11px; font-weight:700; font-variant-numeric:tabular-nums; }}

.breadth-bar {{ height:10px; border-radius:99px; background:var(--track); overflow:hidden; display:flex; margin:8px 0; }}
.breadth-bar .b-up {{ background:var(--up); }} .breadth-bar .b-dn {{ background:var(--dn); }}
.mini-stats {{ display:grid; grid-template-columns:repeat(2,1fr); gap:8px; margin-top:10px; }}
.mini-stat {{ background:var(--surface-2); border:1px solid var(--line); border-radius:8px; padding:8px 10px; }}
.mini-stat span {{ display:block; font-size:11px; color:var(--muted); }}
.mini-stat b {{ font-size:15px; }}

/* 连板天梯 */
.ladder-row {{ display:flex; align-items:flex-start; gap:10px; padding:7px 0; border-bottom:1px dashed var(--line); }}
.ladder-row:last-child {{ border-bottom:none; }}
.ladder-tier {{ width:98px; flex:none; font-size:12px; font-weight:700; color:var(--accent); }}
.ladder-tier b {{ background:var(--accent-soft); padding:1px 6px; border-radius:10px; margin-left:4px; }}
.ladder-chips {{ display:flex; flex-wrap:wrap; gap:6px; }}
.chip {{ font-size:12px; background:var(--surface-2); border:1px solid var(--line); padding:2px 8px; border-radius:6px; color:var(--ink-2); }}

/* 板块热条 & 热词云 */
.sec-row {{ margin-bottom:10px; }}
.sec-meta {{ display:flex; align-items:center; gap:8px; font-size:12.5px; margin-bottom:4px; }}
.sec-bar-wrap {{ display:flex; align-items:center; gap:8px; font-size:12px; }}
.sec-bar {{ flex:1; height:7px; border-radius:4px; background:var(--track); overflow:hidden; }}
.sec-bar i {{ display:block; height:100%; background:linear-gradient(90deg,var(--info),var(--accent)); border-radius:4px; }}
.kw-cloud {{ display:flex; flex-wrap:wrap; gap:8px; }}
.kw-chip {{ border:1px solid var(--line); background:var(--surface-2); color:var(--ink); border-radius:99px; padding:5px 12px; font-size:12.5px; cursor:pointer; transition:.15s; }}
.kw-chip:hover {{ transform:translateY(-1px); border-color:var(--accent); }}
.kw-chip.ok em {{ color:var(--ok-fg); font-style:normal; font-weight:700; margin-left:4px; }}
.kw-chip.bad em {{ color:var(--bad-fg); font-style:normal; font-weight:700; margin-left:4px; }}
.kw-chip small {{ color:var(--muted); margin-left:4px; }}

/* 表格与标签 */
.table-wrap {{ overflow-x:auto; }}
table {{ width:100%; border-collapse:collapse; font-size:12.5px; }}
th,td {{ padding:9px 10px; border-bottom:1px solid var(--line); text-align:left; vertical-align:middle; }}
th {{ background:var(--surface-2); color:var(--muted); font-weight:600; white-space:nowrap; }}
.pill {{ display:inline-block; padding:2px 8px; border-radius:99px; font-size:11.5px; font-weight:600; white-space:nowrap; }}
.pill.ok {{ background:var(--ok-bg); color:var(--ok-fg); }}
.pill.bad {{ background:var(--bad-bg); color:var(--bad-fg); }}
.pill.warn {{ background:var(--warn-bg); color:var(--warn-fg); }}
.pill.info {{ background:var(--info-bg); color:var(--info-fg); }}

/* 暗线网格 */
.hidden-grid {{ display:grid; grid-template-columns:repeat(auto-fill,minmax(240px,1fr)); gap:10px; margin-top:12px; }}
.hidden-item {{ background:var(--surface-2); border:1px solid var(--line); border-radius:10px; padding:10px 12px; }}
.hi-head {{ display:flex; justify-content:space-between; font-size:13px; margin-bottom:3px; }}

/* 时间轴日历 & Polymarket */
.tl-item {{ display:grid; grid-template-columns:86px 14px 1fr; gap:10px; padding:8px 0; border-bottom:1px dashed var(--line); align-items:start; }}
.tl-item:last-child {{ border-bottom:none; }}
.tl-time {{ font-size:12px; color:var(--muted); font-variant-numeric:tabular-nums; font-weight:600; }}
.tl-dot {{ width:8px; height:8px; border-radius:50%; background:var(--info); margin-top:6px; }}
.tl-dot.hot {{ background:var(--accent); box-shadow:0 0 0 3px var(--accent-soft); }}
.tl-head {{ display:flex; flex-wrap:wrap; align-items:center; gap:6px; font-size:13px; }}
.poly-item {{ padding:10px 0; border-bottom:1px dashed var(--line); }}
.poly-item:last-child {{ border-bottom:none; }}
.poly-top {{ display:flex; flex-wrap:wrap; align-items:center; gap:8px; margin-bottom:6px; font-size:13px; }}
.poly-title {{ font-weight:600; flex:1; }}
.poly-bar-row {{ display:flex; align-items:center; gap:10px; font-size:12px; }}
.poly-out {{ min-width:120px; max-width:170px; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; color:var(--ink-2); }}
.poly-track {{ flex:1; height:8px; border-radius:99px; background:var(--track); overflow:hidden; }}
.poly-track i {{ display:block; height:100%; background:linear-gradient(90deg,var(--info),#8b5cf6); border-radius:99px; }}
.poly-pct {{ width:46px; text-align:right; color:var(--info); font-variant-numeric:tabular-nums; }}

/* 交互式热点流控件 */
.toolbar {{ display:flex; flex-wrap:wrap; gap:8px; align-items:center; margin-bottom:14px; background:var(--surface-2); padding:10px 12px; border-radius:10px; border:1px solid var(--line); }}
.search-in {{ flex:1 1 220px; padding:7px 11px; border:1px solid var(--line); border-radius:8px; background:var(--surface); color:var(--ink); font-size:13px; }}
.sel {{ padding:7px 9px; border:1px solid var(--line); border-radius:8px; background:var(--surface); color:var(--ink); font-size:12.5px; }}
.fbtn {{ border:1px solid var(--line); background:var(--surface); color:var(--ink-2); padding:6px 11px; border-radius:8px; font-size:12.5px; cursor:pointer; font-weight:600; }}
.fbtn.active {{ background:var(--accent); color:#fff; border-color:var(--accent); }}
.hot-card {{ border:1px solid var(--line); border-left:4px solid var(--muted); border-radius:12px; padding:14px 16px; margin-bottom:11px; background:var(--surface); transition:.15s; }}
.hot-card.t-high {{ border-left-color:var(--up); }} .hot-card.t-mid {{ border-left-color:var(--warn); }}
.hc-top {{ display:flex; align-items:flex-start; gap:10px; }}
.hc-rank {{ font-size:12px; font-weight:800; color:var(--muted); min-width:24px; padding-top:2px; }}
.hc-title {{ flex:1; font-size:14.5px; font-weight:700; margin:0; }}
.hc-score {{ font-size:18px; font-weight:800; color:var(--accent); font-variant-numeric:tabular-nums; white-space:nowrap; }}
.hc-score small {{ font-size:11px; color:var(--muted); font-weight:400; }}
.hc-tags {{ display:flex; flex-wrap:wrap; gap:6px; margin:8px 0; }}
.hc-body {{ font-size:13px; color:var(--ink-2); margin:6px 0 8px; }}
.hc-bars {{ display:grid; grid-template-columns:repeat(4,1fr); gap:8px; margin-top:8px; }}
.hb {{ font-size:11px; color:var(--muted); }}
.hb-tr {{ height:5px; border-radius:3px; background:var(--track); overflow:hidden; margin-top:3px; }}
.hb-tr i {{ display:block; height:100%; background:var(--accent); }}
.empty-box {{ padding:20px; text-align:center; color:var(--muted); font-size:13px; background:var(--surface-2); border-radius:10px; }}
footer {{ text-align:center; font-size:12px; color:var(--muted); padding:10px 0 24px; }}

@media (max-width: 980px) {{
  .shell {{ grid-template-columns:1fr; padding:12px; }}
  .sidebar {{ position:static; display:flex; flex-wrap:wrap; gap:6px; padding:10px; }}
  .nav-title, .nav-meta {{ display:none; }}
  .bento-2, .bento-3-2, .gauge-wrap {{ grid-template-columns:1fr; }}
  .hc-bars {{ grid-template-columns:repeat(2,1fr); }}
}}
</style>
</head>
<body>
<div class="ticker-bar">
  <span class="ticker-brand">A-SHARE &amp; GLOBAL PULSE</span>
  {ticker_html}
  <button class="theme-btn" id="themeBtn" onclick="toggleTheme()">🌙 暗黑终端</button>
</div>

<div class="shell">
  <aside class="sidebar">
    <div class="nav-title">驾驶舱导航</div>
    <a class="nav-link" href="#overview">📌 核心总览</a>
    <a class="nav-link" href="#markets">📈 全球行情与风险温度</a>
    <a class="nav-link" href="#review">🔥 交易日盘面复盘</a>
    <a class="nav-link" href="#comparison">⚖️ 消息面 vs 盘面共振</a>
    <a class="nav-link" href="#sectors">🧭 板块热度与热词趋势</a>
    <a class="nav-link" href="#global">🌍 全球日历与赔率雷达</a>
    <a class="nav-link" href="#feed">📰 交互式热点信息流</a>
    <a class="nav-link" href="#sources">🛰️ 数据源与声明</a>
    <div class="nav-meta">
      生成时间：{e(str(meta.get('generated_at','')))}<br>
      数据口径：过去 24 小时<br>
      快捷键：<code>⌘K</code> / <code>Ctrl+K</code> 检索<br>
      离线可用 · 零外部依赖
    </div>
  </aside>

  <main>
    <!-- 1. Hero & KPI -->
    <section class="card hero" id="overview">
      <div class="hero-top">
        <div>
          <h1>A 股与全球事件 24h 热点可视化驾驶舱</h1>
          <div class="sub">北京时间 {e(str(meta.get('generated_at','')))} ｜ 交易日判定：{e(str(meta.get('trading_reason','')))}</div>
        </div>
        <div>{trading_badge} <span class="pill info">{e(regime_str)}</span></div>
      </div>
      <div class="summary-banner">{e(summary_text)}</div>
      <div class="kpi-grid">
        <div class="kpi"><div class="klbl">有效热点（基础 / 合并）</div><div class="kval">{meta.get('base_total',0)} / {meta.get('merged_total',0)}</div><div class="ksub">高影响 {meta.get('high_count',0)} ｜ 中 {meta.get('mid_count',0)} ｜ 低 {meta.get('low_count',0)}</div></div>
        <div class="kpi"><div class="klbl">X 真实原帖 / 联网转述</div><div class="kval">{meta.get('x_original',0)} / {meta.get('web_x_count',0)}</div><div class="ksub">FxTwitter 镜像原帖 + 媒体转述</div></div>
        <div class="kpi"><div class="klbl">A股情绪周期（{e(str(review.get('trade_date','—')))}）</div><div class="kval">{sent_score:.1f}<small style="font-size:12px;color:var(--muted)">/100</small></div><div class="ksub">{e(sent_cycle)} ｜ 封板率 {lp.get('seal_rate',0)}%</div></div>
        <div class="kpi"><div class="klbl">两市成交 / 主力净流</div><div class="kval" style="font-size:18px">{turnover_str}</div><div class="ksub">主力净流向 {main_net_str}</div></div>
        <div class="kpi"><div class="klbl">全球风险温度 / 利率锚</div><div class="kval" style="font-size:16px">{e(regime_str.split('（')[0])}</div><div class="ksub">VIX {snap.get('vix_level','—')} ｜ {e(us10y_str)}</div></div>
      </div>
    </section>

    <!-- 2. 全球行情与风险温度 -->
    <section class="card" id="markets">
      <div class="card-head">
        <h2>全球跨市场行情与风险温度</h2>
        <span class="sub">来源：{e(str(snap.get('status','')))}</span>
      </div>
      {quote_cards_html or '<div class="empty-box">暂无行情数据</div>'}
    </section>

    <!-- 3. 交易日盘面复盘（情绪仪表盘 + 行业强弱柱状图 + 连板天梯） -->
    <section class="card" id="review">
      <div class="card-head">
        <h2>交易日盘面复盘（{e(str(review.get('trade_date','—')))}）</h2>
        <span class="sub">板块源：{e(str(review.get('board_source','—')))} ｜ 最高 {lp.get('max_board',0)} 板</span>
      </div>
      <div class="bento-2">
        <div>
          <div class="gauge-wrap">
            {gauge_svg}
            <div>
              <div class="sub">涨跌广度（涨 <b class="up">{up_n}</b> / 跌 <b class="dn">{dn_n}</b> / 平 {fl_n}）</div>
              <div class="breadth-bar"><div class="b-up" style="width:{up_w}%"></div><div class="b-dn" style="width:{dn_w}%"></div></div>
              <div class="mini-stats">
                <div class="mini-stat"><span>涨停 / 跌停</span><b><span class="up">{lp.get('zt_count',0)}</span> / <span class="dn">{lp.get('dt_count',0)}</span></b></div>
                <div class="mini-stat"><span>炸板 / 封板率</span><b>{lp.get('zb_count',0)} / {lp.get('seal_rate',0)}%</b></div>
                <div class="mini-stat"><span>两市成交额</span><b>{turnover_str}</b></div>
                <div class="mini-stat"><span>两市主力净流</span><b>{main_net_str}</b></div>
              </div>
            </div>
          </div>
          <div style="margin-top:16px">
            <div class="qgrp-title">连板天梯（高度与梯队结构）</div>
            {ladder_html}
          </div>
        </div>
        <div>
          <div class="qgrp-title">领涨 vs 领跌行业强弱分布（%）</div>
          {ind_svg}
        </div>
      </div>
    </section>

    <!-- 4. 消息面 vs 盘面共振矩阵 -->
    <section class="card" id="comparison">
      <div class="card-head">
        <h2>消息面 24h 热点 vs 盘面实况对比（共振 · 预期差 · 盘面暗线）</h2>
        {bc_badge}
      </div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>消息面热点板块</th><th>对应盘面行业</th><th class="num">平均涨跌</th><th class="num">主力净流(亿)</th><th class="num">涨停</th><th>共振/背离判定</th><th>盘面印证</th></tr></thead>
          <tbody>{comp_rows_html or '<tr><td colspan="7" class="empty-box">暂无对比数据</td></tr>'}</tbody>
        </table>
      </div>
      {f'<div style="margin-top:14px"><div class="qgrp-title">盘面暗线（消息面低曝光、盘面资金先行板块）</div><div class="hidden-grid">{hidden_html}</div></div>' if hidden_html else ''}
    </section>

    <!-- 5. 板块热度 + 热词趋势云 -->
    <div class="bento-2" id="sectors">
      <section class="card">
        <div class="card-head"><h2>板块热度聚合（Top 10）</h2><span class="sub">按 24h 有效热点条数与多源验证排序</span></div>
        {sec_bars_html or '<div class="empty-box">暂无板块聚合数据</div>'}
      </section>
      <section class="card">
        <div class="card-head"><h2>热词热度趋势雷达（点击筛选下方热点）</h2><span class="sub">IDF 过滤通用词 · 跨日新晋/升温对比</span></div>
        <div class="kw-cloud">{kw_html}</div>
      </section>
    </div>

    <!-- 6. 全球重大事件前瞻 + Polymarket 真金白银赔率 -->
    <div class="bento-2" id="global">
      <section class="card">
        <div class="card-head"><h2>全球重大事件前瞻（未来 5 天高影响日历）</h2><span class="sub">华尔街见闻全球宏观日历 ≥★★★</span></div>
        {cal_html}
      </section>
      <section class="card">
        <div class="card-head"><h2>全球预测市场赔率雷达（Polymarket）</h2><span class="sub">真金白银 24h 成交量 Top 隐含概率</span></div>
        {poly_html}
      </section>
    </div>

    <!-- 7. 交互式热点信息流 -->
    <section class="card" id="feed">
      <div class="card-head">
        <h2>交互式热点信息流（按影响度降序，含联网补充资讯）</h2>
        <span class="sub" id="feedCount">加载中…</span>
      </div>
      <div class="toolbar">
        <input class="search-in" id="qSearch" type="search" placeholder="搜索标题、内容、板块、事件或账号… (⌘K / Ctrl+K)">
        <button class="fbtn active" data-tier="">全部</button>
        <button class="fbtn" data-tier="高">高影响</button>
        <button class="fbtn" data-tier="中">中影响</button>
        <button class="fbtn" data-tier="低">低影响</button>
        <select class="sel" id="catSel">
          <option value="">全部分类</option>
          <option value="确定性新闻">确定性新闻</option>
          <option value="联网资讯">联网资讯（非X原帖）</option>
          <option value="待核实">待核实</option>
          <option value="网传消息">网传消息</option>
        </select>
        <select class="sel" id="secSel">{sec_opts_html}</select>
        <select class="sel" id="evSel">{ev_opts_html}</select>
        <select class="sel" id="sortSel">
          <option value="score">按影响度降序</option>
          <option value="cred">按可信度降序</option>
          <option value="recency">按时效衰减降序</option>
        </select>
      </div>
      <div id="feedList"></div>
    </section>

    <!-- 8. 数据源与合规声明 -->
    <section class="card" id="sources">
      <div class="card-head"><h2>信源抓取状态与诚实性声明</h2><span class="sub">零编造 · 区分 X 镜像原帖与媒体转述</span></div>
      <div class="table-wrap"><table><thead><tr><th>信源</th><th>状态</th><th>说明</th></tr></thead><tbody>{src_rows}</tbody></table></div>
      <p class="sub" style="margin-top:12px">
        诚实性说明：本看板中 X 平台真实原帖经 FxTwitter 公开镜像 API 读取（共 {meta.get('x_original',0)} 条）；标注「联网资讯（非 X 原帖）」者为经联网搜索获取的公开媒体/机构转述资料（共 {meta.get('web_x_count',0)} 条），不作为 X 原帖统计。
      </p>
    </section>

    <footer>本可视化看板仅作公开市场数据、财经资讯与预测市场隐含概率的客观整理与交叉展示，不构成任何股票买卖推荐或投资建议。市场有风险，决策需谨慎。</footer>
  </main>
</div>

<script>
const HOTSPOTS = {json_blob};
let state = {{ tier: "", q: "", cat: "", sec: "", ev: "", sort: "score" }};

function esc(s) {{
  return String(s ?? "").replace(/[&<>"']/g, m => ({{ "&":"&amp;","<":"&lt;",">":"&gt;","\\"":"&quot;","'":"&#39;" }}[m]));
}}

function renderFeed() {{
  let list = HOTSPOTS.filter(h => {{
    if (state.tier && h.tier !== state.tier) return false;
    if (state.cat) {{
      if (state.cat === "联网资讯") {{ if (!h.is_web_x && !h.category.includes("联网")) return false; }}
      else if (h.category !== state.cat) return false;
    }}
    if (state.sec && !(h.sectors || []).includes(state.sec)) return false;
    if (state.ev && !(h.events || []).includes(state.ev)) return false;
    if (state.q) {{
      const hay = (h.title + " " + h.content + " " + (h.sectors||[]).join(" ") + " " + (h.events||[]).join(" ") + " " + h.account).toLowerCase();
      if (!hay.includes(state.q.toLowerCase())) return false;
    }}
    return true;
  }});

  list.sort((a, b) => {{
    if (state.sort === "cred") return (b.cred_score - a.cred_score) || (b.score - a.score);
    if (state.sort === "recency") return ((b.detail.recency||1) - (a.detail.recency||1)) || (b.score - a.score);
    return b.score - a.score;
  }});

  document.getElementById("feedCount").textContent = `当前显示 ${{list.length}} / ${{HOTSPOTS.length}} 条热点`;
  const box = document.getElementById("feedList");
  if (!list.length) {{
    box.innerHTML = '<div class="empty-box">没有匹配当前筛选条件的热点，请清空搜索词或放宽筛选。</div>';
    return;
  }}

  box.innerHTML = list.map((h, i) => {{
    const tCls = h.tier === "高" ? "t-high" : (h.tier === "中" ? "t-mid" : "t-low");
    const cCls = h.category === "确定性新闻" ? "ok" : (h.category.includes("网传") ? "bad" : (h.is_web_x ? "info" : "warn"));
    const dCls = h.direction === "偏积极" ? "ok" : (h.direction === "偏谨慎" ? "bad" : "warn");
    const evs = (h.events || []).map(x => `<span class="pill info">${{esc(x)}}</span>`).join("");
    const secs = (h.sectors || []).map(x => `<span class="chip">${{esc(x)}}</span>`).join("");
    const srcs = (h.sources || []).map(s => s.url ? `<a href="${{esc(s.url)}}" target="_blank" rel="noopener">${{esc(s.name)}}</a>` : esc(s.name)).join(" · ");
    const d = h.detail || {{}};
    return `<article class="hot-card ${{tCls}}">
      <div class="hc-top">
        <span class="hc-rank">#${{String(i+1).padStart(2,'0')}}</span>
        <h3 class="hc-title">${{esc(h.title)}}</h3>
        <span class="hc-score">${{h.score.toFixed(1)}}<small>/100</small></span>
      </div>
      <div class="hc-tags">
        <span class="pill ${{cCls}}">${{esc(h.category)}}</span>
        <span class="pill ${{dCls}}">${{esc(h.direction)}}</span>
        ${{evs}}
        ${{secs}}
        <span class="sub" style="margin-left:auto">${{esc(h.time)}} ｜ 可信度 ${{esc(h.cred_label)}} (${{h.cred_score}})</span>
      </div>
      <div class="hc-body">${{esc(h.content)}}</div>
      <div class="sub">来源：${{srcs || '—'}} ｜ ${{esc(h.impact)}}</div>
      <div class="hc-bars">
        <div class="hb">市场影响 <b>${{d.market ?? 0}}</b><div class="hb-tr"><i style="width:${{Math.min(100,d.market||0)}}%"></i></div></div>
        <div class="hb">政策级别 <b>${{d.policy ?? 0}}</b><div class="hb-tr"><i style="width:${{Math.min(100,d.policy||0)}}%"></i></div></div>
        <div class="hb">资金关注 <b>${{d.capital ?? 0}}</b><div class="hb-tr"><i style="width:${{Math.min(100,d.capital||0)}}%"></i></div></div>
        <div class="hb">信息真实性 <b>${{d.authenticity ?? 0}}</b><div class="hb-tr"><i style="width:${{Math.min(100,d.authenticity||0)}}%"></i></div></div>
      </div>
    </article>`;
  }}).join("");
}}

document.querySelectorAll(".fbtn").forEach(btn => {{
  btn.addEventListener("click", () => {{
    document.querySelectorAll(".fbtn").forEach(b => b.classList.remove("active"));
    btn.classList.add("active");
    state.tier = btn.dataset.tier || "";
    renderFeed();
  }});
}});
document.getElementById("qSearch").addEventListener("input", e => {{ state.q = e.target.value.trim(); renderFeed(); }});
document.getElementById("catSel").addEventListener("change", e => {{ state.cat = e.target.value; renderFeed(); }});
document.getElementById("secSel").addEventListener("change", e => {{ state.sec = e.target.value; renderFeed(); }});
document.getElementById("evSel").addEventListener("change", e => {{ state.ev = e.target.value; renderFeed(); }});
document.getElementById("sortSel").addEventListener("change", e => {{ state.sort = e.target.value; renderFeed(); }});

document.querySelectorAll(".kw-chip").forEach(chip => {{
  chip.addEventListener("click", () => {{
    const kw = chip.dataset.kw || "";
    const inp = document.getElementById("qSearch");
    inp.value = kw;
    state.q = kw;
    renderFeed();
    document.getElementById("feed").scrollIntoView({{ behavior: "smooth" }});
  }});
}});

document.addEventListener("keydown", e => {{
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {{
    e.preventDefault();
    document.getElementById("qSearch").focus();
    document.getElementById("feed").scrollIntoView({{ behavior: "smooth" }});
  }}
}});

function toggleTheme() {{
  const root = document.documentElement;
  const next = root.getAttribute("data-theme") === "dark" ? "light" : "dark";
  root.setAttribute("data-theme", next);
  document.getElementById("themeBtn").textContent = next === "dark" ? "☀️ 浅色研报" : "🌙 暗黑终端";
}}

renderFeed();
</script>
</body>
</html>
"""


def save_dashboard(payload: dict[str, Any], out_path: Path) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(render_dashboard_html(payload), encoding="utf-8")
    return out_path
