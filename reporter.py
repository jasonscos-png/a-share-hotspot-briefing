# -*- coding: utf-8 -*-
"""
结构化报告生成（Markdown + HTML）
==================================
严格按需求输出四个区块：热点总览 / 按影响度排序的热点列表 / 风险提示 / 摘要小结。
HTML 为浅底深字研报风、纯 CSS 无内联 JS（避免脚本语法错误导致整页失效）。
"""
from __future__ import annotations

import html
from datetime import datetime
from pathlib import Path

from config import MIN_HOTSPOT_SCORE, OUTPUT_DIR, REPORT_TOP_N, SCORE_TIERS, TZ, WINDOW_HOURS
from enhancers import annotate_trend, hot_keywords, render_hot_keywords_html, render_hot_keywords_markdown
from fetchers import FetchResult
from global_intel import GlobalIntel, render_global_intel_html, render_global_intel_markdown
from market_review import MarketReview, compare_hotspots_vs_market, render_review_html, render_review_markdown
from market_snapshot import MarketSnapshot, render_snapshot_html, render_snapshot_markdown
from processor import Hotspot, make_summary, summarize_sectors


def _fmt_time(dt: datetime | None) -> str:
    return dt.astimezone(TZ).strftime("%m-%d %H:%M") if dt else "时间未标注"


def _tier(score: float) -> str:
    if score >= SCORE_TIERS["high"]:
        return "高"
    if score >= SCORE_TIERS["medium"]:
        return "中"
    return "低"


def render_markdown(
    hotspots: list[Hotspot], results: list[FetchResult], stats: dict[str, int],
    now: datetime, trading_reason: str, snapshot: MarketSnapshot | None = None,
    review: MarketReview | None = None, hot_rows: list[dict] | None = None,
    global_intel: GlobalIntel | None = None,
) -> str:
    summary = make_summary(hotspots, stats)
    high = sum(1 for h in hotspots if h.score >= SCORE_TIERS["high"])
    medium = sum(1 for h in hotspots if SCORE_TIERS["medium"] <= h.score < SCORE_TIERS["high"])
    low = len(hotspots) - high - medium
    cross = sum(1 for h in hotspots if h.cluster_size > 1)
    line = "-" * 60

    out = [
        "# 【24小时市场热点汇总（开盘日早8:30）】",
        "",
        f"> 生成时间：{now.strftime('%Y-%m-%d %H:%M:%S')} 北京时间 ｜ "
        f"数据窗口：过去 {WINDOW_HOURS} 小时 ｜ 交易日判定：{trading_reason}",
        "",
        "## 1. 热点总览",
        "",
        f"- 有效热点：**{len(hotspots)}** 条（抓取原始 {sum(len(r.items) for r in results)} 条 → "
        f"财经相关 {stats.get('kept', 0)} 条 → 去重 {stats.get('clusters', 0)} 条 → "
        f"影响度≥{MIN_HOTSPOT_SCORE} 保留 {stats.get('after_score_filter', len(hotspots))} 条）",
        f"- 影响度分布：高影响 {high} 条 ｜ 中影响 {medium} 条 ｜ 低影响 {low} 条",
        f"- 多源交叉验证：{cross} 条；时间未标注：{stats.get('time_unknown', 0)} 条",
        f"- 来源分布：{'、'.join(f'{r.source_name} {len(r.items)} 条' for r in results)}",
        f"- 展示口径：下方列表按影响度展示前 {min(REPORT_TOP_N, len(hotspots))} 条，风险提示按分类完整统计",
        "",
        "| 站点 | 状态 | 说明 | 实际使用地址 |",
        "| --- | --- | --- | --- |",
    ]
    for r in results:
        out.append(
            f"| {r.source_name} | {'成功' if r.ok else '失败'}{'（降级）' if r.degraded else ''} "
            f"| {r.status} | {r.used_url or '—'} |"
        )

    if snapshot is not None:
        out.append(render_snapshot_markdown(snapshot).rstrip())

    sector_rows = summarize_sectors(hotspots, top_n=10)
    if sector_rows:
        out += [
            "",
            "### 板块热度聚合（Top 10）",
            "",
            "| 板块 | 热点条数 | 最高/均分 | 情绪倾向 | 多源验证 | 代表事件 |",
            "| --- | ---: | ---: | --- | ---: | --- |",
        ]
        for sr in sector_rows:
            rep_t = sr["top_title"].replace("|", "｜")[:46]
            out.append(
                f"| {sr['sector']} | {sr['count']} | {sr['max_score']} / {sr['avg_score']} | "
                f"{sr['bias']} | {sr['cross_verified']} | {rep_t} |"
            )

    if hot_rows:
        out.append(render_hot_keywords_markdown(hot_rows))

    if review is not None:
        comparisons, hidden_lines = compare_hotspots_vs_market(hotspots, review)
        out.append(render_review_markdown(review, comparisons, hidden_lines).rstrip())

    if global_intel is not None and global_intel.ok:
        out.append(render_global_intel_markdown(global_intel).rstrip())

    out += ["", line, "", "## 2. 热点列表（按影响度从高到低）", ""]
    if not hotspots:
        out.append("_本时段未获取到符合筛选条件的有效热点。_")
    for i, h in enumerate(hotspots[:REPORT_TOP_N], 1):
        d = h.score_detail
        src = "；".join(f"{s['name']}" for s in h.sources)
        src_urls = " ".join(f"[{s['name']}]({s['url']})" for s in h.sources[:3])
        out += [
            f"### {i}. {h.title}",
            "",
            f"- **影响度：{h.score}/100（{_tier(h.score)}）** ｜ 可信度：{h.credibility_label}（{h.credibility_score}） ｜ 分类：**{h.category}**",
            f"- **事件简述**：{h.content[:220]}（时间：{_fmt_time(h.published_at)}）",
            f"- **来源**：{src} ｜ 链接：{src_urls}",
            f"- **影响判断**：{h.impact_judgement}",
            f"- **涉及板块/标的**：板块：{'、'.join(h.sectors) or '未识别'}；标的：{'、'.join(h.stocks) or '未识别'}（仅为信息关联，非推荐）",
            f"- **四维打分**：市场影响 {d['market']} ｜ 政策级别 {d['policy']}（{h.policy_level}） ｜ 资金关注 {d['capital']} ｜ 信息真实性 {d['authenticity']}",
            f"- **事件类型/时效**：{'、'.join(h.event_types) or '无明确事件类型'} ｜ 时间衰减系数 {d.get('recency', 1.0)}",
            "",
        ]

    out += [line, "", "## 3. 风险提示", ""]
    for category, note in [
        ("确定性新闻", "来自官方或主流财经渠道、且时间可确认；仍需注意政策落地节奏与市场预期差。"),
        ("网传消息", "命中网传/传闻类关键词，已做整体降权处理；未经权威渠道证实前不应作为决策依据。"),
        ("待核实", "来自社区/社交媒体或时间未标注，可信度有限，需与公告、权威媒体交叉验证。"),
    ]:
        group = [h for h in hotspots if h.category == category]
        out += [f"### {category}（{len(group)} 条）", "", f"_{note}_", ""]
        if not group:
            out.append("_无_")
        for h in group[:12]:
            out.append(f"- [{h.credibility_label}·{h.credibility_score}] {h.title[:70]}（影响度 {h.score}）")
        if len(group) > 12:
            out.append(f"- ……另有 {len(group) - 12} 条")
        out.append("")

    out += [line, "", "## 4. 摘要小结", "", f"**一句话总结：{summary}**", ""]
    out += [
        "> 说明：本报告仅做公开信息汇总与影响范围判断，不构成任何股票买卖推荐或投资建议。",
        "> 数据源受限时已采用公开首页/接口降级策略，未做暴力抓取；被反爬拦截的站点已在总览表中标注。",
        "",
    ]
    return "\n".join(out)


def render_html(
    hotspots: list[Hotspot], results: list[FetchResult], stats: dict[str, int],
    now: datetime, trading_reason: str, snapshot: MarketSnapshot | None = None,
    review: MarketReview | None = None, hot_rows: list[dict] | None = None,
    global_intel: GlobalIntel | None = None,
) -> str:
    e = html.escape
    summary = make_summary(hotspots, stats)
    high = sum(1 for h in hotspots if h.score >= SCORE_TIERS["high"])
    medium = sum(1 for h in hotspots if SCORE_TIERS["medium"] <= h.score < SCORE_TIERS["high"])
    low = len(hotspots) - high - medium
    cross = sum(1 for h in hotspots if h.cluster_size > 1)

    site_rows = "".join(
        f"<tr><td>{e(r.source_name)}</td>"
        f"<td><span class='pill {'ok' if r.ok else 'bad'}'>{'成功' if r.ok else '失败'}{'·降级' if r.degraded else ''}</span></td>"
        f"<td>{e(r.status)}</td><td class='muted'>{e(r.used_url or '—')}</td></tr>"
        for r in results
    )

    cards = []
    tier_class = {"高": "high", "中": "mid", "低": "low"}
    for i, h in enumerate(hotspots[:REPORT_TOP_N], 1):
        tier = _tier(h.score)
        tier_cls = tier_class[tier]
        d = h.score_detail
        src_links = "、".join(
            f"<a href='{e(s['url'])}' target='_blank' rel='noopener'>{e(s['name'])}</a>"
            for s in h.sources[:3]
        )
        sectors = e("、".join(h.sectors) or "未识别")
        stocks = e("、".join(h.stocks) or "未识别")
        cards.append(f"""
        <article class="hot t-{tier_cls}">
          <div class="hot-head">
            <span class="rank">{i:02d}</span>
            <h3>{e(h.title)}</h3>
            <span class="score">{h.score}<small>/100</small></span>
          </div>
          <div class="bars">
            <div class="bar-row"><span>市场影响</span><div class="track"><i style="width:{d['market']}%"></i></div><b>{d['market']}</b></div>
            <div class="bar-row"><span>政策级别</span><div class="track"><i style="width:{d['policy']}%"></i></div><b>{d['policy']}</b></div>
            <div class="bar-row"><span>资金关注</span><div class="track"><i style="width:{d['capital']}%"></i></div><b>{d['capital']}</b></div>
            <div class="bar-row"><span>信息真实性</span><div class="track"><i style="width:{d['authenticity']}%"></i></div><b>{d['authenticity']}</b></div>
          </div>
          <dl class="detail">
            <dt>事件简述</dt><dd>{e(h.content[:220])}<span class="muted">（{e(_fmt_time(h.published_at))}）</span></dd>
            <dt>来源</dt><dd>{src_links}</dd>
            <dt>影响判断</dt><dd>{e(h.impact_judgement)}</dd>
            <dt>事件类型</dt><dd>{e('、'.join(h.event_types) or '无明确事件类型')}<span class="muted">（时间衰减系数 {d.get('recency', 1.0)}）</span></dd>
            <dt>板块/标的</dt><dd>板块：{sectors}；标的：{stocks}<span class="muted">（仅为信息关联，非推荐）</span></dd>
            <dt>可信度</dt><dd><span class="pill { 'ok' if h.category=='确定性新闻' else 'warn' if h.category=='待核实' else 'bad' }">{e(h.category)}</span>
              {e(h.credibility_label)} {h.credibility_score} ｜ 影响层级 {e(h.market_level)} ｜ {e(h.policy_level)}</dd>
          </dl>
        </article>""")
    cards_html = "".join(cards) or "<p class='muted'>本时段未获取到符合筛选条件的有效热点。</p>"

    risk_blocks = []
    for category, note, cls in [
        ("确定性新闻", "来自官方或主流财经渠道且时间可确认；仍需注意政策落地节奏与市场预期差。", "ok"),
        ("网传消息", "命中网传/传闻关键词，已整体降权；未经权威证实前不应作为决策依据。", "bad"),
        ("待核实", "来自社区/社交媒体或时间未标注，需与公告、权威媒体交叉验证。", "warn"),
    ]:
        group = [h for h in hotspots if h.category == category]
        lis = "".join(
            f"<li>[{e(h.credibility_label)}·{h.credibility_score}] {e(h.title[:70])} "
            f"<span class='muted'>(影响度 {h.score})</span></li>" for h in group[:10]
        ) or "<li class='muted'>无</li>"
        if len(group) > 10:
            lis += f"<li class='muted'>……另有 {len(group)-10} 条</li>"
        risk_blocks.append(
            f"<div class='risk-block'><h4><span class='pill {cls}'>{category}</span> "
            f"<span class='muted'>{len(group)} 条</span></h4><p class='note'>{note}</p><ul>{lis}</ul></div>"
        )

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>24小时市场热点汇总 {now.strftime('%Y-%m-%d')}</title>
<style>
:root{{--bg:#f5f6f8;--card:#fff;--ink:#1f2430;--muted:#7b8494;--line:#e6e9ef;
--accent:#b3261e;--mid:#c77700;--low:#6b7280;--ok:#1b7f5a;--bad:#b3261e;--warn:#b26a00;}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--ink);
font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;line-height:1.65}}
.wrap{{max-width:1080px;margin:0 auto;padding:28px 20px 60px}}
header{{background:linear-gradient(135deg,#fff,#f0f2f6);border:1px solid var(--line);
border-radius:14px;padding:26px 28px;margin-bottom:22px}}
h1{{margin:0 0 8px;font-size:26px;letter-spacing:.3px}}
.meta{{color:var(--muted);font-size:13px}}
section{{background:var(--card);border:1px solid var(--line);border-radius:14px;
padding:22px 26px;margin-bottom:20px}}
h2{{font-size:18px;margin:0 0 16px;padding-left:10px;border-left:4px solid var(--accent)}}
.metrics{{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin-bottom:18px}}
.metric{{background:#fafbfc;border:1px solid var(--line);border-radius:10px;padding:14px 16px}}
.metric b{{display:block;font-size:24px;color:var(--accent);line-height:1.2}}
.metric span{{font-size:12px;color:var(--muted)}}
table{{width:100%;border-collapse:collapse;font-size:13px}}
th,td{{text-align:left;padding:9px 10px;border-bottom:1px solid var(--line);vertical-align:top}}
th{{background:#fafbfc;color:var(--muted);font-weight:600}}
.muted{{color:var(--muted);font-size:12px}}
.pill{{display:inline-block;padding:2px 9px;border-radius:20px;font-size:12px;font-weight:600}}
.pill.ok{{background:#e7f4ee;color:var(--ok)}}.pill.bad{{background:#fbe9e8;color:var(--bad)}}
.pill.warn{{background:#fdf1dc;color:var(--warn)}}.pill.info{{background:#e8effd;color:#1d4ed8}}
.subblock h4{{font-size:13px;margin:14px 0 6px;color:var(--ink)}}
.meta-list{{margin:6px 0 10px;padding-left:18px;font-size:13px}}.meta-list li{{margin-bottom:4px}}
.hot{{border:1px solid var(--line);border-radius:12px;padding:16px 18px;margin-bottom:14px;background:#fff}}
.hot.t-high{{border-left:4px solid var(--accent)}}.hot.t-mid{{border-left:4px solid var(--mid)}}
.hot.t-low{{border-left:4px solid var(--low)}}
.subblock{{margin-top:20px;padding-top:16px;border-top:1px solid var(--line)}}
.subblock h3{{font-size:15px;margin:0 0 12px;color:var(--ink)}}
.breadth{{display:flex;flex-wrap:wrap;align-items:center;gap:12px;background:#fafbfc;border:1px solid var(--line);border-radius:10px;padding:10px 14px;margin-bottom:12px;font-size:13px}}
.btrack{{flex:1 1 160px;height:7px;background:#e8ecef;border-radius:4px;overflow:hidden}}
.btrack i{{display:block;height:100%;background:linear-gradient(90deg,#1b7f5a,#b3261e)}}
.qgrid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(160px,1fr));gap:10px}}
.qcard{{border:1px solid var(--line);border-radius:10px;padding:10px 12px;background:#fafbfc}}
.qcard.up{{border-top:3px solid #b3261e}}.qcard.dn{{border-top:3px solid #1b7f5a}}.qcard.flat{{border-top:3px solid #6b7280}}
.qname{{font-size:12px;color:var(--muted);margin-bottom:2px}}.qpx{{font-size:17px;font-weight:700;color:var(--ink)}}
.qcard.up .qchg{{color:#b3261e;font-weight:600;font-size:13px}}.qcard.dn .qchg{{color:#1b7f5a;font-weight:600;font-size:13px}}.qcard.flat .qchg{{color:#6b7280;font-size:13px}}
.qmeta{{font-size:11px;color:var(--muted);margin-top:2px}}
.hot-head{{display:flex;align-items:baseline;gap:10px;margin-bottom:10px}}
.rank{{color:var(--muted);font-size:13px;font-weight:700}}
.hot-head h3{{font-size:16px;margin:0;flex:1}}
.score{{font-size:20px;font-weight:700;color:var(--accent)}}
.score small{{font-size:11px;color:var(--muted);font-weight:400}}
.bars{{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:6px 18px;margin-bottom:12px}}
.bar-row{{display:flex;align-items:center;gap:8px;font-size:12px;color:var(--muted)}}
.bar-row span{{width:64px;flex:none}}.bar-row b{{width:26px;text-align:right;color:var(--ink)}}
.track{{flex:1;height:6px;background:#eef0f4;border-radius:4px;overflow:hidden}}
.track i{{display:block;height:100%;background:var(--accent);border-radius:4px}}
dl.detail{{display:grid;grid-template-columns:76px 1fr;gap:6px 10px;margin:0;font-size:13px}}
dt{{color:var(--muted)}}dd{{margin:0}}a{{color:#2a5a9e;text-decoration:none}}a:hover{{text-decoration:underline}}
.risk-block{{margin-bottom:18px}}.risk-block h4{{margin:0 0 4px;font-size:14px}}
.risk-block ul{{margin:6px 0 0;padding-left:20px;font-size:13px}}.risk-block li{{margin-bottom:4px}}
.note{{font-size:12px;color:var(--muted);margin:0}}
.summary{{background:#fdf6f5;border:1px solid #f0d9d6;border-radius:10px;padding:16px 18px;font-size:15px;font-weight:600}}
footer{{text-align:center;color:var(--muted);font-size:12px;padding:10px 0 0}}
</style></head><body><div class="wrap">
<header>
  <h1>【24小时市场热点汇总（开盘日早8:30）】</h1>
  <div class="meta">生成时间：{now.strftime('%Y-%m-%d %H:%M:%S')} 北京时间 ｜ 数据窗口：过去 {WINDOW_HOURS} 小时 ｜ 交易日判定：{e(trading_reason)}</div>
</header>
<section><h2>1. 热点总览</h2>
  <div class="metrics">
    <div class="metric"><b>{len(hotspots)}</b><span>有效热点（影响度≥{MIN_HOTSPOT_SCORE}）</span></div>
    <div class="metric"><b>{high}</b><span>高影响</span></div>
    <div class="metric"><b>{medium} / {low}</b><span>中影响 / 低影响</span></div>
    <div class="metric"><b>{cross}</b><span>多源交叉验证</span></div>
    <div class="metric"><b>{stats.get('time_unknown',0)}</b><span>时间未标注</span></div>
  </div>
  <p class="muted">抓取原始 {sum(len(r.items) for r in results)} 条 → 财经相关 {stats.get('kept',0)} 条 → 去重 {stats.get('clusters',0)} 条 → 保留 {stats.get('after_score_filter',len(hotspots))} 条；下方列表展示前 {min(REPORT_TOP_N,len(hotspots))} 条，风险提示按分类完整统计。</p>
  <table><thead><tr><th>站点</th><th>状态</th><th>说明</th><th>实际使用地址</th></tr></thead>
  <tbody>{site_rows}</tbody></table>
  {render_snapshot_html(snapshot) if snapshot is not None else ''}
  {_render_sector_table_html(hotspots)}
  {render_hot_keywords_html(hot_rows or [])}
  {render_review_html(review, *compare_hotspots_vs_market(hotspots, review)) if review is not None else ''}
  {render_global_intel_html(global_intel) if global_intel is not None else ''}
</section>
<section><h2>2. 热点列表（按影响度从高到低）</h2>{cards_html}</section>
<section><h2>3. 风险提示</h2>{''.join(risk_blocks)}</section>
<section><h2>4. 摘要小结</h2><div class="summary">一句话总结：{e(summary)}</div></section>
<footer>本报告仅做公开信息汇总与影响范围判断，不构成任何股票买卖推荐或投资建议。市场有风险，投资需谨慎。</footer>
</div></body></html>"""


def _render_sector_table_html(hotspots: list[Hotspot]) -> str:
    e = html.escape
    rows = summarize_sectors(hotspots, top_n=10)
    if not rows:
        return ""
    trs = "".join(
        f"<tr><td><b>{e(r['sector'])}</b></td><td>{r['count']}</td>"
        f"<td>{r['max_score']} / {r['avg_score']}</td>"
        f"<td><span class='pill {'ok' if r['bias']=='偏积极' else ('bad' if r['bias']=='偏谨慎' else 'warn')}'>{e(r['bias'])}</span></td>"
        f"<td>{r['cross_verified']}</td><td class='muted'>{e(r['top_title'][:52])}</td></tr>"
        for r in rows
    )
    return (
        "<div class='subblock'><h3>板块热度聚合（Top 10）</h3>"
        "<table><thead><tr><th>板块</th><th>条数</th><th>最高/均分</th><th>情绪倾向</th><th>多源验证</th><th>代表事件</th></tr></thead>"
        f"<tbody>{trs}</tbody></table></div>"
    )


def save_reports(
    hotspots: list[Hotspot], results: list[FetchResult], stats: dict[str, int],
    now: datetime, trading_reason: str, snapshot: MarketSnapshot | None = None,
    review: MarketReview | None = None, global_intel: GlobalIntel | None = None,
) -> list[Path]:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    day_dir = OUTPUT_DIR / now.strftime("%Y-%m-%d")
    day_dir.mkdir(parents=True, exist_ok=True)
    stamp = now.strftime("%H%M%S")
    md_path = day_dir / f"{stamp}_市场热点汇总.md"
    html_path = day_dir / f"{stamp}_市场热点汇总.html"

    hot_rows = annotate_trend(hot_keywords(hotspots), OUTPUT_DIR, now.strftime("%Y-%m-%d"))
    md_path.write_text(render_markdown(hotspots, results, stats, now, trading_reason, snapshot=snapshot, review=review, hot_rows=hot_rows, global_intel=global_intel), encoding="utf-8")
    html_path.write_text(render_html(hotspots, results, stats, now, trading_reason, snapshot=snapshot, review=review, hot_rows=hot_rows, global_intel=global_intel), encoding="utf-8")
    return [md_path, html_path]
