# -*- coding: utf-8 -*-
"""
静态公网站点构建器（GitHub Pages / Cloudflare Pages / iOS PWA 专用）
===================================================================
借鉴 GitHub 高星开源简报项目（TrendRadar / daily_stock_analysis）的零成本架构：
  - 将最新热点与行情构建为纯静态公网目录 `docs/`（含 PWA 图标、manifest 与离线 Service Worker）：
      docs/index.html            01–06 盘前热点驾驶舱（自动每 3 分钟拉 ./api/live.json 无刷新更新）
      docs/briefing.html         杂志风每日精编简报（可一键切回驾驶舱）
      docs/api/live.json         结构化实时数据快照
      docs/manifest.webmanifest  iPhone Safari「添加到主屏幕」配置
      docs/sw.js                 弱网/离线兜底缓存 Service Worker
      docs/apple-touch-icon.png  180x180 iOS 桌面图标
      docs/icon-512.png          512x512 PWA 图标
      docs/.nojekyll             关闭 GitHub Pages Jekyll 解析

用法：
  .venv/bin/python build_public_site.py --from-cache   # 秒级基于今日最新本地数据生成 docs/
  .venv/bin/python build_public_site.py --fast         # 先执行 5 秒高频快刷新，再导出 docs/（适合 GitHub Actions 定时跑）
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from briefing_renderer import render_briefing_html
from cockpit_builder import render_cockpit_html
from config import BASE_DIR
from live_server import LiveBriefingEngine
from pwa_assets import write_pwa_assets


def build_site(out_dir: Path, run_fast: bool = False) -> dict:
    engine = LiveBriefingEngine()
    if run_fast or not engine.payload.get("hotspots"):
        engine.fast_refresh()
        # 同步将最新内存 payload 回写至当日 output/，便于 GitHub Actions 跨次缓存复用
        from datetime import datetime
        from config import OUTPUT_DIR, TZ
        day_dir = OUTPUT_DIR / datetime.now(TZ).strftime("%Y-%m-%d")
        day_dir.mkdir(parents=True, exist_ok=True)
        (day_dir / "dashboard_payload.json").write_text(
            json.dumps(engine.payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    state = engine.get_cockpit_state()
    from datetime import datetime
    from config import TZ
    state.setdefault("meta", {})["generatedAt"] = datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S")
    out_dir.mkdir(parents=True, exist_ok=True)
    api_dir = out_dir / "api"
    api_dir.mkdir(parents=True, exist_ok=True)

    # 1. PWA icons + manifest + Service Worker + .nojekyll
    write_pwa_assets(out_dir, start_url="./")
    (out_dir / ".nojekyll").write_text("", encoding="utf-8")

    # 2. Live JSON endpoint (static file polled by index.html every 3 minutes)
    (api_dir / "live.json").write_text(
        json.dumps(state, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )

    # 3. Main Cockpit (static cloud polling mode -> ./api/live.json & ./briefing.html)
    cockpit_html = render_cockpit_html(state, poll_mode="static")
    (out_dir / "index.html").write_text(cockpit_html, encoding="utf-8")

    # 4. Magazine Briefing (with PWA meta + link back to ./index.html)
    brief_html = render_briefing_html(engine.payload)
    pwa_head = (
        '<meta name="apple-mobile-web-app-capable" content="yes">'
        '<meta name="apple-mobile-web-app-title" content="盘前热点">'
        '<link rel="manifest" href="./manifest.webmanifest">'
        '<link rel="apple-touch-icon" href="./apple-touch-icon.png">'
    )
    brief_html = brief_html.replace("<title>", pwa_head + "<title>", 1)
    top_nav = (
        '<div style="max-width:920px;margin:0 auto 14px;padding:10px 14px;border:1px solid #d5d0c3;'
        'border-radius:10px;background:#ffffff;display:flex;justify-content:space-between;align-items:center;'
        'flex-wrap:wrap;gap:8px;font-size:12.5px;">'
        '<span>🟢 云端同步简报 · 最近更新 ' + str(state["meta"].get("generatedAt") or "—") + '</span>'
        '<span style="display:flex;gap:10px;">'
        '<a href="./index.html" style="font-weight:600;color:#1F5FD0;text-decoration:none;">← 返回 01–06 驾驶舱</a>'
        '<a href="./briefing.html" style="font-weight:600;color:#14171C;text-decoration:none;">刷新 ↻</a>'
        '</span></div>'
        '<script>setTimeout(function(){location.reload();},180000);</script>'
    )
    brief_html = brief_html.replace('<div class="page">', top_nav + '<div class="page">', 1)
    (out_dir / "briefing.html").write_text(brief_html, encoding="utf-8")

    return {
        "out_dir": str(out_dir),
        "hotspots": state["meta"].get("hotspotCount", 0),
        "events": state["meta"].get("eventCount", 0),
        "generated_at": state["meta"].get("generatedAt", ""),
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="构建免费静态公网 PWA 站点（docs/）")
    ap.add_argument("--out", default=str(BASE_DIR / "docs"), help="输出目录（默认 docs/）")
    ap.add_argument("--fast", action="store_true", help="先执行一次 5 秒高频快刷新再生成站点")
    ap.add_argument("--from-cache", action="store_true", help="直接用本地最新缓存生成站点")
    args = ap.parse_args()

    info = build_site(Path(args.out), run_fast=args.fast and not args.from_cache)
    print(f"[build_public_site] 已生成静态公网 PWA 站点：{info['out_dir']}")
    print(f"  热点数：{info['hotspots']} ｜ 事件数：{info['events']} ｜ 时间：{info['generated_at']}")


if __name__ == "__main__":
    main()
