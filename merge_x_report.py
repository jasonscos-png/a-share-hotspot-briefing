# -*- coding: utf-8 -*-
"""
X 观点合并器：把联网搜索捕获的 X 财经账号观点，合并进 Python 脚本生成的基础报告。

背景
----
X（推特）域名在本环境不可直连，官方 API 需付费 Bearer Token。真实 X 原帖改由
FxTwitter 公开镜像 API v2 抓取并进入基础报告；此外这些账号的公开发言会被媒体/聚合站
转载，自动化运行时用「联网搜索」捕获这些转载，写入 x_search_results.json。
本脚本按与基础报告相同的四维影响度标准对联网资讯打分、去重、合并，
产出增强版报告（x_enhanced_市场热点汇总.md 与配套 .html），并明确区分「真实原帖」与「媒体转述」。

用法
----
    .venv/bin/python merge_x_report.py \
        --base output/2026-12-04/082624_市场热点汇总.md \
        --xjson output/2026-12-04/x_search_results.json \
        --out  output/2026-12-04/x_enhanced_市场热点汇总.md

打分口径与主程序 processor.py 一致：市场影响35% / 政策25% / 资金25% / 真实性15%，
其中"信息真实性"用账号可信度（官方机构>媒体>学者>舆情）。仅做信息影响范围判断，
不含任何买卖建议。
"""
from __future__ import annotations

import argparse
import difflib
import html
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from briefing_renderer import curate_hotspots, render_briefing_html, render_briefing_markdown
from config import DEDUP_JACCARD, DEDUP_SEQ_RATIO, SCORE_TIERS, SCORE_WEIGHTS
from dashboard import save_dashboard
from enhancers import detect_events
# 中英合并词典与分词工具（直接复用 processor，保证与基础报告口径一致）
from processor import (
    CAPITAL_ALL, INCREMENT_ALL, NEGATIVE_ALL, POSITIVE_ALL, RUMOR_ALL,
    SECTOR_ALL, SYSTEMIC_ALL, TIERS_ALL, _hits, _norm, _tokens,
)

TITLE_RE = re.compile(r"^###\s+\d+\.\s+(.+?)\s*$", re.M)
SCORE_RE = re.compile(r"影响度：([\d.]+)/100")
SEP = "-" * 60


@dataclass
class Hotspot:
    title: str
    score: float
    block: str          # 该热点在报告里的完整文本块
    is_x: bool = False
    account: str = ""
    sectors: list[str] = field(default_factory=list)


def _tier(score: float) -> str:
    if score >= SCORE_TIERS["high"]:
        return "高"
    if score >= SCORE_TIERS["medium"]:
        return "中"
    return "低"


def parse_base(path: Path) -> tuple[str, list[Hotspot], str]:
    """解析基础报告：返回（头部总览区、热点块列表、列表之后的尾部区）。"""
    text = path.read_text(encoding="utf-8")
    matches = list(TITLE_RE.finditer(text))
    if not matches:
        # 数据源全部失败时，基础报告的列表为空（无 ### N. 条目）。
        # 此时仍保留总览与风险提示/小结，热点列表交给联网资讯填充，不伪造基础热点。
        m2 = re.search(r"\n##\s*2\.", text)
        head = text[: m2.start()] if m2 else text
        m3 = re.search(r"\n##\s*3\.", text)
        tail = text[m3.start():] if m3 else ""
        return head, [], tail

    head = text[: matches[0].start()]

    # 尾部 = 最后一个热点块之后（风险提示、小结等），从"## 3."之后提取。
    # 必须先定位尾部，否则最后一个热点块会连同风险提示/小结一起被吞入列表，造成重复。
    tail_marker = re.search(r"\n##\s*3\.", text[matches[-1].end():])
    tail_start = len(text)
    tail = ""
    if tail_marker:
        tail_start = matches[-1].end() + tail_marker.start()
        tail = text[tail_start:]

    spots: list[Hotspot] = []
    for i, m in enumerate(matches):
        start = m.start()
        end = matches[i + 1].start() if i + 1 < len(matches) else tail_start
        block = text[start:end].rstrip()
        sm = SCORE_RE.search(block)
        score = float(sm.group(1)) if sm else 0.0
        spots.append(Hotspot(title=m.group(1).strip(), score=score, block=block))
    return head, spots, tail


def score_x_item(item: dict) -> tuple[float, dict]:
    """按四维口径给单条 X 观点打分，返回（影响度, 明细）。"""
    text = f"{item.get('text', '')} {item.get('source_name', '')}"
    reliability = float(item.get("reliability") or 55)

    # 1) 市场/板块影响
    systemic = _hits(text, SYSTEMIC_ALL)
    sector_hits = []
    for sector, words in SECTOR_ALL.items():
        n = len(_hits(text, words))
        if n:
            sector_hits.append((sector, n))
    market = min(100.0, 30.0 + len(systemic) * 12.0 + len(sector_hits) * 8.0)
    if any(w in text for w in ("暴跌", "崩盘", "熊市", "加息", "降息", "救市", "流动性")):
        market += 8.0
    market = min(100.0, market)

    # 2) 政策级别
    policy_tier = 0
    for tier, words in TIERS_ALL:
        if _hits(text, words) and tier > policy_tier:
            policy_tier = tier
    inc = _hits(text, INCREMENT_ALL)
    policy = {4: 90.0, 3: 76.0, 2: 60.0, 1: 45.0}.get(policy_tier, 22.0)
    if inc:
        policy = min(100.0, policy + 6.0)

    # 3) 资金关注度
    cap = _hits(text, CAPITAL_ALL)
    capital = min(95.0, 22.0 + len(cap) * 14.0)
    if reliability >= 84:       # 权威机构/大媒体发声，市场关注度高
        capital += 6.0
    capital = min(100.0, capital)

    # 4) 信息真实性（账号可信度为主，网传词降权）
    rumor = _hits(text, RUMOR_ALL)
    authenticity = reliability - len(rumor) * 18.0
    authenticity = max(0.0, min(100.0, authenticity))

    detail = {
        "market": round(market, 1), "policy": round(policy, 1),
        "capital": round(capital, 1), "authenticity": round(authenticity, 1),
        "policy_tier": policy_tier, "sectors": [s for s, _ in sector_hits],
    }
    score = (
        market * SCORE_WEIGHTS["market"] + policy * SCORE_WEIGHTS["policy"]
        + capital * SCORE_WEIGHTS["capital"] + authenticity * SCORE_WEIGHTS["authenticity"]
    )
    return round(score, 1), detail


def make_x_block(item: dict, score: float, d: dict) -> str:
    acct = item.get("account", "")
    text = item.get("text", "").strip()
    src = item.get("source_name") or "联网搜索转载"
    url = item.get("url") or ""
    ptime = item.get("published_at") or "时间未标注"
    src_md = f"[{src}]({url})" if url else src
    tier_label = {4: "顶层（中央/国务院）", 3: "部委/监管级", 2: "地方/行业级", 1: "倡议/指导级"}.get(d["policy_tier"], "无明确政策层级")
    sectors = "、".join(d["sectors"]) if d["sectors"] else "未识别"
    pos, neg = _hits(text, POSITIVE_ALL), _hits(text, NEGATIVE_ALL)
    direction = "偏积极" if len(pos) > len(neg) else ("偏谨慎" if neg else "中性观察")
    cred = "高" if d["authenticity"] >= 70 else ("中" if d["authenticity"] >= 50 else "低")
    return (
        f"### 【关联资讯·{acct}】{text[:60]}\n\n"
        f"- **影响度：{score}/100（{_tier(score)}）** ｜ 可信度：{cred}（{d['authenticity']}） ｜ 分类：**联网资讯（非 X 原帖，需交叉验证）**\n"
        f"- **事件简述**：{text}（时间：{ptime}）\n"
        f"- **来源**：主题关联账号 {acct}（其本人/机构公开发言经媒体转述，无法确认为 X 平台原帖）｜ 资讯来源：{src_md}\n"
        f"- **影响判断**：联网检索的公开资讯，政策层级为{tier_label}，方向{direction}；来源可信度计入真实性维度。仅作信息影响范围判断，不含买卖建议。\n"
        f"- **涉及板块/标的**：板块：{sectors}；标的：未识别（仅为信息关联，非推荐）\n"
        f"- **四维打分**：市场影响 {d['market']} ｜ 政策级别 {d['policy']}（{tier_label}） ｜ 资金关注 {d['capital']} ｜ 信息真实性 {d['authenticity']}\n"
    )


def _is_duplicate_of_base(x_text: str, base_norms: list[str], base_toks: list[set[str]]) -> bool:
    """用词元 Jaccard + 序列相似度 + 前缀包含，替代简单前 24 字子串比对。"""
    lead = x_text[:80]
    nt_short = _norm(x_text[:24])
    nt_lead = _norm(lead)
    xt = _tokens(lead)
    for bn, bt in zip(base_norms, base_toks):
        if nt_short and (nt_short in bn or bn in nt_short):
            return True
        if xt and bt:
            jaccard = len(xt & bt) / len(xt | bt)
            if jaccard >= DEDUP_JACCARD:
                return True
        if nt_lead and bn:
            la, lb = len(nt_lead), len(bn)
            if min(la, lb) / max(la, lb) >= 0.45:
                if difflib.SequenceMatcher(None, nt_lead, bn).ratio() >= DEDUP_SEQ_RATIO:
                    return True
    return False


def _md_links_to_html(text: str) -> str:
    """将 Markdown `[label](url)` 转为安全 HTML 链接，其余文本做转义。"""
    e = html.escape
    parts: list[str] = []
    pos = 0
    for m in re.finditer(r"\[([^\]]+)\]\((https?://[^)\s]+|/[^)\s]+)\)", text):
        parts.append(e(text[pos:m.start()]))
        parts.append(f"<a href='{e(m.group(2))}' target='_blank' rel='noopener'>{e(m.group(1))}</a>")
        pos = m.end()
    parts.append(e(text[pos:]))
    return "".join(parts)


def _parse_md_tables_and_bullets(md_section: str) -> str:
    """把总览区的列表与 Markdown 表格转为紧凑 HTML。"""
    e = html.escape
    lines = md_section.splitlines()
    out: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i].rstrip()
        if line.startswith("### "):
            out.append(f"<h3>{e(line[4:])}</h3>")
            i += 1
        elif line.startswith("#### "):
            out.append(f"<h4>{e(line[5:])}</h4>")
            i += 1
        elif line.startswith("| ") and i + 1 < len(lines) and lines[i + 1].lstrip().startswith("| ---"):
            headers = [c.strip() for c in line.strip("| ").split("|")]
            i += 2  # 跳过分隔行
            rows = []
            while i < len(lines) and lines[i].lstrip().startswith("| "):
                cells = [c.strip() for c in lines[i].strip("| ").split("|")]
                rows.append(cells)
                i += 1
            th_html = "".join(f"<th>{e(h)}</th>" for h in headers)
            bold_pat = re.compile(r"\*\*(.+?)\*\*")
            tr_html = "".join(
                "<tr>" + "".join(
                    "<td>" + bold_pat.sub(r"<b>\1</b>", _md_links_to_html(c)) + "</td>"
                    for c in row
                ) + "</tr>"
                for row in rows
            )
            out.append(f"<table><thead><tr>{th_html}</tr></thead><tbody>{tr_html}</tbody></table>")
        elif line.startswith("- "):
            items_html = []
            while i < len(lines) and lines[i].startswith("- "):
                item_txt = lines[i][2:]
                item_txt = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", _md_links_to_html(item_txt))
                items_html.append(f"<li>{item_txt}</li>")
                i += 1
            out.append(f"<ul class='meta-list'>{''.join(items_html)}</ul>")
        else:
            i += 1
    return "\n".join(out)


def render_enhanced_html(
    head: str,
    shown: list[Hotspot],
    tail: str,
    all_spots_count: int,
    base_count: int,
    x_count: int,
    high: int,
    mid: int,
    low: int,
    x_fetched: int,
    summary_text: str,
) -> str:
    """渲染增强版报告配套 HTML（保留市场快照、板块矩阵、真实原帖与媒体转述徽章区分）。"""
    e = html.escape
    meta_match = re.search(r"^>\s*(.+)$", head, re.M)
    meta_line = meta_match.group(1) if meta_match else ""
    overview_body = head.split("## 1. 热点总览", 1)[-1].split(SEP, 1)[0]
    overview_html = _parse_md_tables_and_bullets(overview_body)

    cards_html = []
    for idx, h in enumerate(shown, 1):
        tier = _tier(h.score)
        tier_cls = {"高": "high", "中": "mid", "低": "low"}[tier]
        lines = [ln.strip() for ln in h.block.splitlines() if ln.strip()]
        raw_title = lines[0].lstrip("#").strip() if lines else h.title
        fields: dict[str, str] = {}
        cls_badge = "联网资讯·非 X 原帖" if h.is_x else "基础热点"
        cred_txt = ""
        dim_bars = ""
        for ln in lines[1:]:
            if "分类：" in ln:
                cm = re.search(r"分类：\*\*(.+?)\*\*", ln)
                if cm:
                    cls_badge = cm.group(1)
                km = re.search(r"可信度：([^｜]+)", ln)
                if km:
                    cred_txt = km.group(1).strip()
            elif ln.startswith("- **事件简述**："):
                fields["事件简述"] = ln.split("：", 1)[1]
            elif ln.startswith("- **来源**："):
                fields["来源"] = ln.split("：", 1)[1]
            elif ln.startswith("- **影响判断**："):
                fields["影响判断"] = ln.split("：", 1)[1]
            elif ln.startswith("- **涉及板块/标的**："):
                fields["板块/标的"] = ln.split("：", 1)[1]
            elif ln.startswith("- **四维打分**："):
                dm = re.findall(r"(市场影响|政策级别|资金关注|信息真实性)\s+([\d.]+)", ln)
                if dm:
                    dim_bars = "".join(
                        f"<div class='bar-row'><span>{e(k)}</span>"
                        f"<div class='track'><i style='width:{min(100.0, float(v))}%'></i></div>"
                        f"<b>{e(v)}</b></div>"
                        for k, v in dm
                    )

        badge_cls = "ext" if h.is_x else ("ok" if "确定性" in cls_badge else ("bad" if "网传" in cls_badge else "warn"))
        dl_rows = "".join(
            f"<dt>{e(k)}</dt><dd>{_md_links_to_html(v)}</dd>"
            for k, v in fields.items()
        )
        bars_block = f"<div class='bars'>{dim_bars}</div>" if dim_bars else ""
        cards_html.append(
            f"<article class='hot t-{tier_cls}'>"
            f"<div class='hot-head'><span class='rank'>{idx:02d}</span>"
            f"<h3>{e(raw_title)}</h3>"
            f"<span class='score'>{h.score}<small>/100</small></span></div>"
            f"<div class='badges'><span class='pill {badge_cls}'>{e(cls_badge)}</span>"
            f"<span class='muted'>可信度：{e(cred_txt or '—')}</span></div>"
            f"{bars_block}"
            f"<dl class='detail'>{dl_rows}</dl></article>"
        )

    risk_html = ""
    if "## 3." in tail:
        risk_part = tail.split("## 3.", 1)[1].split("## 4.", 1)[0]
        risk_html = _parse_md_tables_and_bullets(risk_part)

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>增强版 24小时市场热点汇总</title>
<style>
:root{{--bg:#f5f6f8;--card:#fff;--ink:#1f2430;--muted:#687082;--line:#e6e9ef;
--accent:#b3261e;--mid:#c77700;--low:#6b7280;--ok:#1b7f5a;--bad:#b3261e;--warn:#b26a00;--ext:#1d4ed8;}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--ink);
font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;line-height:1.65}}
.wrap{{max-width:1100px;margin:0 auto;padding:28px 20px 60px}}
header{{background:linear-gradient(135deg,#fff,#f0f2f6);border:1px solid var(--line);border-radius:14px;padding:24px 28px;margin-bottom:20px}}
h1{{margin:0 0 8px;font-size:25px}}
.meta{{color:var(--muted);font-size:13px}}
section{{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:22px 26px;margin-bottom:20px}}
h2{{font-size:18px;margin:0 0 16px;padding-left:10px;border-left:4px solid var(--accent)}}
h3{{font-size:15px;margin:18px 0 10px}}
h4{{font-size:13px;margin:12px 0 6px;color:var(--ink)}}
.metrics{{display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:12px;margin-bottom:16px}}
.metric{{background:#fafbfc;border:1px solid var(--line);border-radius:10px;padding:12px 15px}}
.metric b{{display:block;font-size:22px;color:var(--accent);line-height:1.2}}
.metric span{{font-size:12px;color:var(--muted)}}
.meta-list{{margin:8px 0 14px;padding-left:18px;font-size:13px}}.meta-list li{{margin-bottom:4px}}
table{{width:100%;border-collapse:collapse;font-size:13px;margin:10px 0 14px}}
th,td{{text-align:left;padding:8px 10px;border-bottom:1px solid var(--line);vertical-align:top}}
th{{background:#fafbfc;color:var(--muted);font-weight:600}}
.muted{{color:var(--muted);font-size:12px}}
.pill{{display:inline-block;padding:2px 9px;border-radius:20px;font-size:12px;font-weight:600}}
.pill.ok{{background:#e7f4ee;color:var(--ok)}}.pill.bad{{background:#fbe9e8;color:var(--bad)}}
.pill.warn{{background:#fdf1dc;color:var(--warn)}}.pill.ext{{background:#e8effd;color:var(--ext)}}
.hot{{border:1px solid var(--line);border-radius:12px;padding:16px 18px;margin-bottom:14px;background:#fff}}
.hot.t-high{{border-left:4px solid var(--accent)}}.hot.t-mid{{border-left:4px solid var(--mid)}}.hot.t-low{{border-left:4px solid var(--low)}}
.hot-head{{display:flex;align-items:baseline;gap:10px;margin-bottom:6px}}
.rank{{color:var(--muted);font-size:13px;font-weight:700}}
.hot-head h3{{font-size:16px;margin:0;flex:1}}
.score{{font-size:20px;font-weight:700;color:var(--accent)}}.score small{{font-size:11px;color:var(--muted);font-weight:400}}
.badges{{display:flex;align-items:center;gap:10px;margin-bottom:10px}}
.bars{{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:6px 18px;margin-bottom:10px}}
.bar-row{{display:flex;align-items:center;gap:8px;font-size:12px;color:var(--muted)}}
.bar-row span{{width:64px;flex:none}}.bar-row b{{width:30px;text-align:right;color:var(--ink)}}
.track{{flex:1;height:6px;background:#eef0f4;border-radius:4px;overflow:hidden}}
.track i{{display:block;height:100%;background:var(--accent);border-radius:4px}}
dl.detail{{display:grid;grid-template-columns:76px 1fr;gap:6px 10px;margin:0;font-size:13px}}
dt{{color:var(--muted)}}dd{{margin:0}}a{{color:#2a5a9e;text-decoration:none}}a:hover{{text-decoration:underline}}
.summary{{background:#fdf6f5;border:1px solid #f0d9d6;border-radius:10px;padding:16px 18px;font-size:15px;font-weight:600}}
footer{{text-align:center;color:var(--muted);font-size:12px;padding:10px 0 0}}
</style></head><body><div class="wrap">
<header>
  <h1>【增强版 · 24小时市场热点汇总】</h1>
  <div class="meta">{e(meta_line)}</div>
</header>
<section><h2>1. 热点总览</h2>
  <div class="metrics">
    <div class="metric"><b>{all_spots_count}</b><span>合并后热点（基础 {base_count} + 联网 {x_count}）</span></div>
    <div class="metric"><b>{high} / {mid} / {low}</b><span>高 / 中 / 低影响</span></div>
    <div class="metric"><b>{x_fetched}</b><span>X 真实原帖（FxTwitter）</span></div>
    <div class="metric"><b>{len(shown)}</b><span>列表展示 Top 条数</span></div>
  </div>
  {overview_html}
</section>
<section><h2>2. 热点列表（按影响度从高到低，含联网补充资讯）</h2>{''.join(cards_html)}</section>
<section><h2>3. 风险提示</h2>{risk_html}</section>
<section><h2>4. 摘要小结</h2><div class="summary">{e(summary_text)}</div></section>
<footer>本报告仅做公开信息汇总与影响范围判断，不构成任何股票买卖推荐或投资建议。</footer>
</div></body></html>"""


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True, help="基础报告 MD 路径")
    ap.add_argument("--xjson", required=True, help="x_search_results.json 路径")
    ap.add_argument("--out", required=True, help="增强版报告输出路径")
    ap.add_argument("--html", default=None, help="配套 HTML 输出路径（默认同目录同名 .html，传空字符串跳过）")
    ap.add_argument("--top", type=int, default=60, help="列表最多展示条数")
    args = ap.parse_args()

    out_path = Path(args.out)
    html_target = out_path.with_suffix(".html") if args.html is None else (Path(args.html) if args.html else None)
    xdata = json.loads(Path(args.xjson).read_text(encoding="utf-8"))

    # 优先走结构化精编通道（dashboard_payload.json），输出清爽倒金字塔版面且不丢包
    payload_file = out_path.parent / "dashboard_payload.json"
    if not payload_file.exists():
        alt_pf = Path(args.base).parent / "dashboard_payload.json"
        if alt_pf.exists():
            payload_file = alt_pf

    if payload_file.exists():
        dp = json.loads(payload_file.read_text(encoding="utf-8"))
        base_items = [h for h in (dp.get("hotspots") or []) if not h.get("is_web_x")]
        base_norms = [_norm(str(s.get("title", ""))[:60]) for s in base_items]
        base_toks = [_tokens(str(s.get("title", ""))[:60]) for s in base_items]

        x_dash_items: list[dict] = []
        found_accounts: list[str] = []
        for item in xdata.get("items", []):
            txt = str(item.get("text") or "").strip()
            if not txt or "无检索到" in txt:
                continue
            acct = str(item.get("account") or "").strip()
            if acct and acct not in found_accounts:
                found_accounts.append(acct)
            score, detail = score_x_item(item)
            if _is_duplicate_of_base(txt, base_norms, base_toks):
                continue
            ev_types, _, _ = detect_events(txt)
            pos, neg = _hits(txt, POSITIVE_ALL), _hits(txt, NEGATIVE_ALL)
            direction = "偏积极" if len(pos) > len(neg) else ("偏谨慎" if neg else "中性观察")
            cred_val = float(detail.get("authenticity") or 55.0)
            cred_lbl = "极高" if cred_val >= 85 else ("高" if cred_val >= 70 else ("中" if cred_val >= 50 else "低"))
            x_dash_items.append({
                "title": f"【关联资讯·{acct}】{txt[:48]}",
                "content": txt,
                "score": score,
                "tier": _tier(score),
                "category": "联网资讯（非 X 原帖）",
                "credibility_label": cred_lbl,
                "credibility_score": cred_val,
                "direction": direction,
                "policy_level": {4: "顶层（中央/国务院）", 3: "部委/监管级", 2: "地方/行业级", 1: "倡议/指导级"}.get(detail["policy_tier"], "无明确政策层级"),
                "market_level": "联网关联资讯",
                "impact_judgement": f"主题关联账号 {acct} 媒体转述公开资讯（非 X 原帖），方向{direction}。",
                "sectors": detail.get("sectors", []),
                "stocks": [],
                "event_types": ev_types,
                "score_detail": {k: detail[k] for k in ("market", "policy", "capital", "authenticity")},
                "sources": [{"name": item.get("source_name") or "联网媒体转述", "url": item.get("url") or ""}],
                "published_at": item.get("published_at") or "时间未标注",
                "is_web_x": True,
                "account": acct,
            })

        merged_dash = base_items + x_dash_items
        merged_dash.sort(key=lambda h: -float(h.get("score") or 0.0))
        dp["hotspots"] = merged_dash[:140]
        m = dp.setdefault("meta", {})
        m["merged_total"] = len(merged_dash)
        m["web_x_count"] = len(x_dash_items)
        m["web_x_accounts"] = found_accounts
        m["web_x_disclaimer"] = str(xdata.get("disclaimer") or "")
        m["high_count"] = sum(1 for h in merged_dash if float(h.get("score") or 0) >= SCORE_TIERS["high"])
        m["mid_count"] = sum(1 for h in merged_dash if SCORE_TIERS["medium"] <= float(h.get("score") or 0) < SCORE_TIERS["high"])
        m["low_count"] = len(merged_dash) - m["high_count"] - m["mid_count"]

        featured, secondary = curate_hotspots(dp["hotspots"], max_featured=12, max_secondary=36)
        top_title = featured[0]["title"][:60] if featured else "无"
        top_score = featured[0]["score"] if featured else 0
        x_original = int(m.get("x_original") or 0)
        x_fetched = int(xdata.get("x_direct_posts_fetched") or 0) + x_original
        dp["summary"] = (
            f"合并后共 {len(merged_dash)} 条（基础 {len(base_items)} + 联网资讯 {len(x_dash_items)}），"
            f"去重精编 {len(featured)} 条核心事件（折叠留底 {len(secondary)} 条）；"
            f"最高影响事件为「{top_title}」（{top_score}/100）。"
            f"X 平台真实原帖 {x_fetched} 条（公开镜像 API），媒体转述线索命中 {len(found_accounts)} 个账号；"
            f"仅作信息汇总，不构成投资建议。"
        )
        payload_file.write_text(json.dumps(dp, ensure_ascii=False, indent=2), encoding="utf-8")

        out_path.write_text(render_briefing_markdown(dp), encoding="utf-8")
        if html_target is not None:
            html_target.write_text(render_briefing_html(dp), encoding="utf-8")
        dash_path = save_dashboard(dp, out_path.parent / "dashboard_市场热点看板.html")

        print(f"增强版精编简报已生成：{out_path}")
        if html_target is not None:
            print(f"增强版杂志 HTML 已生成：{html_target}")
        print(f"可视化看板已更新：{dash_path}")
        print(f"  基础热点 {len(base_items)} 条 + 联网资讯 {len(x_dash_items)} 条 = 合并 {len(merged_dash)} 条 → 精编核心 {len(featured)} 条 + 折叠留底 {len(secondary)} 条")
        print(f"  X 平台真实原帖数：{x_fetched} 条（公开镜像 API {x_original} 条；x.com 不可直连）")
        print(f"  关联账号线索命中：{len(found_accounts)} 个（均为媒体转述，非 X 原帖）")
        return

    head, spots, tail = parse_base(Path(args.base))

    base_norms = [_norm(s.title[:60]) for s in spots]
    base_toks = [_tokens(s.title[:60]) for s in spots]
    x_spots: list[Hotspot] = []
    x_dash_items: list[dict] = []
    found_accounts: list[str] = []
    x_sector_counts: dict[str, int] = {}
    for item in xdata.get("items", []):
        if not item.get("text") or "无检索到" in item.get("text", ""):
            continue
        found_accounts.append(item.get("account", ""))
        score, detail = score_x_item(item)
        block = make_x_block(item, score, detail)
        if _is_duplicate_of_base(item.get("text", ""), base_norms, base_toks):
            continue
        for sec in detail.get("sectors", []):
            x_sector_counts[sec] = x_sector_counts.get(sec, 0) + 1
        acct = item.get("account", "")
        txt = item.get("text", "").strip()
        ev_types, _, _ = detect_events(txt)
        pos, neg = _hits(txt, POSITIVE_ALL), _hits(txt, NEGATIVE_ALL)
        direction = "偏积极" if len(pos) > len(neg) else ("偏谨慎" if neg else "中性观察")
        cred_val = float(detail.get("authenticity") or 55.0)
        cred_lbl = "极高" if cred_val >= 85 else ("高" if cred_val >= 70 else ("中" if cred_val >= 50 else "低"))
        x_dash_items.append({
            "title": f"【关联资讯·{acct}】{txt[:48]}",
            "content": txt,
            "score": score,
            "tier": _tier(score),
            "category": "联网资讯（非 X 原帖）",
            "credibility_label": cred_lbl,
            "credibility_score": cred_val,
            "direction": direction,
            "policy_level": {4: "顶层（中央/国务院）", 3: "部委/监管级", 2: "地方/行业级", 1: "倡议/指导级"}.get(detail["policy_tier"], "无明确政策层级"),
            "market_level": "联网关联资讯",
            "impact_judgement": f"主题关联账号 {acct} 媒体转述公开资讯（非 X 原帖），方向{direction}，仅作信息参考。",
            "sectors": detail.get("sectors", []),
            "stocks": [],
            "event_types": ev_types,
            "score_detail": {k: detail[k] for k in ("market", "policy", "capital", "authenticity")},
            "sources": [{"name": item.get("source_name") or "联网媒体转述", "url": item.get("url") or ""}],
            "published_at": item.get("published_at") or "时间未标注",
            "is_web_x": True,
            "account": acct,
        })
        x_spots.append(Hotspot(
            title=f"【关联资讯·{acct}】",
            score=score,
            block=block,
            is_x=True,
            account=acct,
            sectors=detail.get("sectors", []),
        ))

    all_spots = spots + x_spots
    all_spots.sort(key=lambda h: -h.score)
    shown = all_spots[: args.top]

    # 重建总览区：补一行 X 搜索说明与增强统计
    high = sum(1 for h in all_spots if h.score >= SCORE_TIERS["high"])
    mid = sum(1 for h in all_spots if SCORE_TIERS["medium"] <= h.score < SCORE_TIERS["high"])
    low = sum(1 for h in all_spots if h.score < SCORE_TIERS["medium"])
    # 基础报告经 FxTwitter 公开镜像 API 抓到的真实 X 原帖数（从数据源状态行读取）
    m_x = re.search(r"X 财经账号（公开镜像）[^\n]*?(\d+)\s*条原创推文", head)
    x_original = int(m_x.group(1)) if m_x else 0
    x_fetched = xdata.get("x_direct_posts_fetched", 0) + x_original
    x_disclaimer = xdata.get("disclaimer", "")
    top_x_sectors = sorted(x_sector_counts.items(), key=lambda kv: -kv[1])[:6]
    x_sec_line = (
        f"- **联网资讯涉及热点板块**：{'、'.join(f'{k}({v})' for k, v in top_x_sectors)}\n"
        if top_x_sectors else ""
    )
    extra = (
        f"\n- **X 平台真实原帖抓取数：{x_fetched} 条**（其中公开镜像 API {x_original} 条）。"
        f"x.com 在本环境不可直连，原帖经 FxTwitter 公开镜像 API 读取（非 X 官方 API，可能有延迟）；"
        f"以下「关联资讯」仍为媒体转述，不是原帖。\n"
        f"- **联网补充资讯（非 X 原帖）**：以 {len(found_accounts)}/{len(xdata.get('items', []))} 个账号为线索，"
        f"检索到其本人/机构经媒体转述的公开财经资讯 {len(x_spots)} 条，"
        f"不能确认为 X 平台发文：{'、'.join(found_accounts)}。\n"
        + x_sec_line
        + (f"- **诚实性声明**：{x_disclaimer}\n" if x_disclaimer else "")
        + f"- 合并后热点合计：**{len(all_spots)}** 条（含联网资讯 {len(x_spots)} 条）；高影响 {high} ｜ 中影响 {mid} ｜ 低影响 {low}\n"
    )
    head = head.replace("------------------------------------------------------------", extra + "\n" + SEP, 1)
    # 基础报告自带「## 2. 热点列表」标题，合并时重建列表，避免重复标题
    head = re.sub(r"\n##\s*2\.\s*热点列表[^\n]*\n", "\n", head, count=1)

    # 组装列表
    list_md = "\n\n".join(h.block for h in shown)
    # 尾部若无"## 3."风险提示，补一个简版
    if "## 3." not in tail:
        tail = (
            "\n\n## 3. 风险提示\n\n"
            "- **确定性新闻**：来自官方发布/主流财经媒体的内容，可信度较高，但仍需以原始公告为准。\n"
            "- **联网补充资讯（非 X 原帖）**：以 X 账号为线索经联网搜索找到的媒体转述资讯，"
            "并非该账号在 X 平台发布的内容，也无法确认发布时间；属观点/舆情，非官方结论，"
            "自媒体与投资人账号主观性强，务必与权威来源交叉验证。\n"
            "- 本报告对重复热点已合并去重，不同来源措辞差异可能导致表述略有出入。\n\n"
            "## 4. 摘要小结\n\n"
            "_一句话小结由自动化运行时结合当日 Top 热点填写。_\n"
        )

    # 基础报告的小结只统计其自身热点，合并后需改写为完整统计口径
    top_title = shown[0].block.splitlines()[0].replace("### ", "", 1).strip()[:60] if shown else "无"
    summary_inner = (
        f"一句话总结：合并后共 {len(all_spots)} 条（基础 {len(spots)} + 联网资讯 {len(x_spots)}），"
        f"高影响 {high} ｜ 中影响 {mid} ｜ 低影响 {low}；最高影响条目为「{top_title}」"
        f"（{shown[0].score if shown else 0}/100）。X 平台真实原帖 {x_fetched} 条（经公开镜像 API，非官方）；"
        f"「关联资讯」为媒体转述、非原帖；本汇总仅作信息影响范围判断，不构成投资建议。"
    )
    summary = f"**{summary_inner}**"
    tail = re.sub(r"\*\*一句话总结：.*?\*\*", summary, tail, count=1, flags=re.S)
    # 风险提示补充非 X 原帖说明（基础报告风险段只覆盖确定性/网传/待核实）
    if "## 3. 风险提示\n" in tail:
        tail = tail.replace(
            "## 3. 风险提示\n",
            "## 3. 风险提示\n\n"
            "- **联网补充资讯（非 X 原帖）**：以 X 账号为线索经联网搜索获得的媒体转述资讯，"
            "不能确认为该账号在 X 平台发文，发布时间以来源标注为准；自媒体与投资人观点主观性强，"
            "务必与权威来源交叉验证。\n",
            1,
        )

    out_path = Path(args.out)
    out = head + "\n## 2. 热点列表（按影响度从高到低，含联网补充资讯）\n\n" + list_md + "\n" + tail
    out += (f"\n\n> 生成说明：x.com 在本环境不可直连；基础报告中的 X 原帖由 FxTwitter 公开镜像 API 读取"
            f"（共 {x_original} 条原创推文，非 X 官方 API，可能有延迟）。报告中「关联资讯」条目为"
            "以 X 账号为线索经联网搜索获取的媒体转述资讯，并非 X 平台原帖。"
            "本文件为信息汇总，不构成投资建议。\n")
    out_path.write_text(out, encoding="utf-8")

    html_target = out_path.with_suffix(".html") if args.html is None else (Path(args.html) if args.html else None)
    if html_target is not None:
        html_doc = render_enhanced_html(
            head=head, shown=shown, tail=tail,
            all_spots_count=len(all_spots), base_count=len(spots), x_count=len(x_spots),
            high=high, mid=mid, low=low, x_fetched=x_fetched, summary_text=summary_inner,
        )
        html_target.write_text(html_doc, encoding="utf-8")

    # 同步刷新增强版可视化驾驶舱（合入联网媒体转述资讯）
    dash_path: Path | None = None
    payload_file = out_path.parent / "dashboard_payload.json"
    if payload_file.exists():
        try:
            dp = json.loads(payload_file.read_text(encoding="utf-8"))
            base_items = [h for h in (dp.get("hotspots") or []) if not h.get("is_web_x")]
            merged_dash = base_items + x_dash_items
            merged_dash.sort(key=lambda h: -float(h.get("score") or 0.0))
            dp["hotspots"] = merged_dash[:80]
            dp["summary"] = summary_inner
            m = dp.setdefault("meta", {})
            m["merged_total"] = len(merged_dash)
            m["web_x_count"] = len(x_dash_items)
            m["high_count"] = sum(1 for h in merged_dash if float(h.get("score") or 0) >= SCORE_TIERS["high"])
            m["mid_count"] = sum(1 for h in merged_dash if SCORE_TIERS["medium"] <= float(h.get("score") or 0) < SCORE_TIERS["high"])
            m["low_count"] = len(merged_dash) - m["high_count"] - m["mid_count"]
            payload_file.write_text(json.dumps(dp, ensure_ascii=False, indent=2), encoding="utf-8")
            dash_path = save_dashboard(dp, out_path.parent / "dashboard_市场热点看板.html")
        except Exception as exc:
            print(f"可视化看板更新跳过：{type(exc).__name__}: {exc}")

    print(f"增强版报告已生成：{args.out}")
    if html_target is not None:
        print(f"增强版 HTML 已生成：{html_target}")
    if dash_path is not None:
        print(f"可视化看板已生成：{dash_path}")
    print(f"  基础热点 {len(spots)} 条 + 联网资讯 {len(x_spots)} 条 = 合并后 {len(all_spots)} 条，展示 Top{args.top}")
    print(f"  X 平台真实原帖数：{x_fetched} 条（公开镜像 API {x_original} 条；x.com 不可直连）")
    print(f"  关联账号线索命中：{len(found_accounts)} 个（均为媒体转述，非 X 原帖）")


if __name__ == "__main__":
    main()
