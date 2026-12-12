# -*- coding: utf-8 -*-
"""
主入口：A 股开盘日 08:30 市场热点汇总
=====================================
执行顺序：
  交易日判定 → 四站点抓取（失败自动降级）→ 24 小时过滤/去重/打分 → 报告落盘 → 运行日志

命令行：
  python3 main.py                 # 正常模式：非交易日直接跳过
  python3 main.py --force         # 强制运行（调试用，忽略交易日判定）
  python3 main.py --date 2026-11-21  # 指定日期做交易日判定（调试用）
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from datetime import date, datetime

from briefing_renderer import render_briefing_html, render_briefing_markdown
from config import OUTPUT_DIR, SCORE_TIERS, TZ
from dashboard import save_dashboard
from enhancers import annotate_trend, hot_keywords
from fetchers import FetchResult, fetch_all
from global_intel import fetch_global_intel, global_intel_to_dict
from logger import build_run_meta, write_log
from market_review import compare_hotspots_vs_market, fetch_market_review, review_to_dict
from market_snapshot import fetch_market_snapshot
from processor import make_summary, process, summarize_sectors
from trading_calendar import TradingCalendar


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="A 股开盘日 24 小时市场热点汇总")
    parser.add_argument("--force", action="store_true", help="强制运行，忽略交易日判定（调试用）")
    parser.add_argument("--date", type=str, default=None, help="按指定日期 YYYY-MM-DD 判定交易日（调试用）")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    now = datetime.now(TZ)

    # ---------- 1. 交易日判定：周末与法定节假日不触发 ----------
    cal = TradingCalendar()
    check_day = date.fromisoformat(args.date) if args.date else None
    trading, reason = cal.check(check_day)

    if not trading and not args.force:
        meta = build_run_meta(now, trading, reason, [], {}, 0, [], forced=False)
        log_path = write_log(meta)
        print(f"[{now:%Y-%m-%d %H:%M:%S}] 非交易日（{reason}），任务跳过。日志：{log_path}")
        return 0

    if args.force and not trading:
        reason += "；本次由 --force 强制运行"

    # ---------- 2. 抓取（新闻热点 + 市场盘面快照 + 交易日盘面复盘 + 全球事件雷达）----------
    results: list[FetchResult] = fetch_all()
    snapshot = fetch_market_snapshot()
    review = fetch_market_review(target_date=args.date)
    global_intel = fetch_global_intel()

    # ---------- 3. 过滤 / 去重 / 打分 ----------
    all_raw = [item for r in results for item in r.items]
    hotspots, stats = process(all_raw, now)

    # ---------- 4. 结构化 JSON 落盘 + 精编简报（MD/HTML）+ 可视化看板 ----------
    day_dir = OUTPUT_DIR / now.strftime("%Y-%m-%d")
    day_dir.mkdir(parents=True, exist_ok=True)
    review_dict: dict = {}
    if review.ok:
        comps, hiddens = compare_hotspots_vs_market(hotspots, review)
        review_dict = review_to_dict(review, comps, hiddens)
        rev_path = day_dir / "market_review.json"
        rev_path.write_text(
            json.dumps(review_dict, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    gi_dict: dict = {}
    if global_intel.ok:
        gi_dict = global_intel_to_dict(global_intel)
        gi_path = day_dir / "global_intel.json"
        gi_path.write_text(
            json.dumps(gi_dict, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    # 构建全量结构化 payload（同时驱动精编简报 MD/HTML 与交互式看板，绝不丢包）
    snap_dict = {
        "ok": snapshot.ok,
        "status": snapshot.status,
        "fetched_at": snapshot.fetched_at.isoformat(),
        "a_share_turnover_yi": snapshot.a_share_turnover_yi,
        "a_share_up": snapshot.a_share_up,
        "a_share_down": snapshot.a_share_down,
        "a_share_flat": snapshot.a_share_flat,
        "mood_label": snapshot.mood_label,
        "global_regime": snapshot.global_regime,
        "vix_level": snapshot.vix_level,
        "us10y_level": snapshot.us10y_level,
        "quotes": [asdict(q) for q in snapshot.quotes],
    }
    x_orig = sum(len(r.items) for r in results if r.source_key == "x_fxtwitter")
    high_c = sum(1 for h in hotspots if h.score >= SCORE_TIERS["high"])
    mid_c = sum(1 for h in hotspots if SCORE_TIERS["medium"] <= h.score < SCORE_TIERS["high"])
    low_c = len(hotspots) - high_c - mid_c
    hot_kw_rows = annotate_trend(hot_keywords(hotspots), OUTPUT_DIR, now.strftime("%Y-%m-%d"))
    dash_hotspots = []
    for h in hotspots[:120]:
        tier_s = "高" if h.score >= SCORE_TIERS["high"] else ("中" if h.score >= SCORE_TIERS["medium"] else "低")
        dash_hotspots.append({
            "title": h.title,
            "content": h.content[:320],
            "score": h.score,
            "tier": tier_s,
            "category": h.category,
            "credibility_label": h.credibility_label,
            "credibility_score": h.credibility_score,
            "direction": h.direction,
            "policy_level": h.policy_level,
            "market_level": h.market_level,
            "impact_judgement": h.impact_judgement,
            "sectors": h.sectors,
            "stocks": h.stocks,
            "event_types": h.event_types,
            "score_detail": h.score_detail,
            "sources": h.sources[:3],
            "published_at": h.published_at.astimezone(TZ).strftime("%m-%d %H:%M") if h.published_at else "时间未标注",
            "is_web_x": False,
            "account": "",
        })
    dash_payload = {
        "meta": {
            "date": now.strftime("%Y-%m-%d"),
            "generated_at": now.strftime("%Y-%m-%d %H:%M:%S"),
            "trading_reason": reason,
            "is_holiday": not trading,
            "base_total": len(hotspots),
            "merged_total": len(hotspots),
            "high_count": high_c,
            "mid_count": mid_c,
            "low_count": low_c,
            "x_original": x_orig,
            "web_x_count": 0,
            "web_x_accounts": [],
            "web_x_disclaimer": "",
        },
        "summary": make_summary(hotspots, stats),
        "snapshot": snap_dict,
        "review": review_dict,
        "global_intel": gi_dict,
        "sectors": summarize_sectors(hotspots, top_n=10),
        "hot_keywords": hot_kw_rows,
        "sources": [{"name": r.source_name, "ok": r.ok, "status": r.status} for r in results],
        "hotspots": dash_hotspots,
    }
    (day_dir / "dashboard_payload.json").write_text(
        json.dumps(dash_payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    stamp = now.strftime("%H%M%S")
    md_path = day_dir / f"{stamp}_市场热点汇总.md"
    html_path = day_dir / f"{stamp}_市场热点汇总.html"
    md_path.write_text(render_briefing_markdown(dash_payload), encoding="utf-8")
    html_path.write_text(render_briefing_html(dash_payload), encoding="utf-8")
    dash_path = save_dashboard(dash_payload, day_dir / "dashboard_市场热点看板.html")
    file_names = [str(md_path), str(html_path), str(dash_path)]

    # ---------- 5. 运行日志 ----------
    meta = build_run_meta(now, trading, reason, results, stats, len(hotspots), file_names, args.force)
    log_path = write_log(meta)

    # ---------- 6. 控制台摘要（cron 日志可见） ----------
    print(f"[{now:%Y-%m-%d %H:%M:%S}] 任务完成：{len(hotspots)} 条热点")
    for r in results:
        print(f"  - {r.source_name}: {'成功' if r.ok else '失败'} | {r.status}")
    print(f"  报告：{file_names[0]} | {file_names[1]}")
    if len(file_names) > 2:
        print(f"  看板：{file_names[2]}")
    print(f"  日志：{log_path}")
    if snapshot.ok:
        sh = next((q for q in snapshot.quotes if q.code == "000001"), None)
        sh_str = f"上证 {sh.price:.2f} ({sh.change_pct:+.2f}%) ｜ " if sh else ""
        reg_str = f" ｜ {snapshot.global_regime}" if snapshot.global_regime else ""
        print(f"  盘面：{sh_str}沪深成交额 {snapshot.a_share_turnover_yi:,.1f}亿 ｜ 涨{snapshot.a_share_up}/跌{snapshot.a_share_down}（{snapshot.mood_label}）{reg_str}")
    if global_intel.ok:
        print(f"  全球事件雷达：{global_intel.status}")
    if review.ok:
        yzt_part = (
            f" ｜ 昨涨停均溢价{review.prev_zt_avg_pct:+.2f}%(红盘{review.prev_zt_win_rate}%)"
            if review.prev_zt_avg_pct is not None else ""
        )
        print(
            f"  复盘：{review.trade_date} {review.sentiment_cycle}({review.sentiment_score}/100) ｜ "
            f"涨停{review.zt_count}/跌停{review.dt_count}/炸板{review.zb_count}(封板率{review.seal_rate}%) ｜ "
            f"最高{review.max_board}板 ｜ 主力{review.main_net_yi:+.1f}亿{yzt_part}"
        )
        if review.lhb_ok and review.lhb_inst_buy:
            inst_top = "、".join(
                f"{x['name']}(+{x['net_buy_yi']}亿)" for x in review.lhb_inst_buy[:3]
            )
            print(f"  龙虎榜机构净买：{inst_top}")
        if review.ind_gainers and review.ind_losers:
            print(
                f"  行业：领涨 {'、'.join(f'{b.name}({b.change_pct:+.1f}%)' for b in review.ind_gainers[:3])} ｜ "
                f"领跌 {'、'.join(f'{b.name}({b.change_pct:+.1f}%)' for b in review.ind_losers[:3])}"
            )
    if hotspots:
        print(f"  Top1（影响度 {hotspots[0].score}）：{hotspots[0].title[:60]}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except Exception as exc:
        # 顶层异常也写入日志，便于定时任务监控发现失败
        import traceback

        now = datetime.now(TZ)
        meta = build_run_meta(
            now, False, f"任务异常：{type(exc).__name__}: {exc}", [], {}, 0, [], False
        )
        try:
            write_log(meta)
        except Exception:
            pass
        traceback.print_exc()
        sys.exit(1)
