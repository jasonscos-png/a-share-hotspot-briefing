# -*- coding: utf-8 -*-
"""
A 股热点准实时本地服务（双层刷新：每 3 分钟高频快刷新 + 每 30 分钟深度全量扫描）
==========================================================================
用途：
  突破静态 file:// HTML 的浏览器 CORS 跨域限制，同时避免每 3 分钟全量翻页抓取导致的限流与任务撞车：
  1. 高频准实时层（默认每 180 秒 / 3 分钟，单次约 3–5 秒）：
     - 东方财富实时行情快照 + Yahoo Finance VIX/美债10Y/美元/BTC
     - 交易日盘面复盘 + 类开盘啦免费短线接力（昨涨停均溢价、连板晋级率、龙虎榜机构净买）
     - 华尔街见闻 7x24 + 东方财富 7x24 第 1 页 + 股涨吧 724 第 1 页增量快讯（绝不翻 26 页）
  2. 深度全量层（默认每 1800 秒 / 30 分钟，或手动点击「全量深扫」）：
     - 后台线程调用 main.py --force 与 merge_x_report.py，完整刷新 FxTwitter 27 账号、BBC/Fed/CNBC、日历与 Polymarket

路由：
  GET  /              盘前热点驾驶舱（01–06 实时版，每 3 分钟自动无刷新同步）
  GET  /briefing      杂志风每日精编简报（实时版，可一键返回驾驶舱）
  GET  /api/live      当前最新结构化 JSON
  POST /api/refresh   ?mode=fast 立即触发高频快刷新；?mode=deep 后台触发全量深扫
  GET  /health        服务健康检查

启动：
  .venv/bin/python live_server.py --port 8765 --interval 180
"""
from __future__ import annotations

import argparse
import base64
import copy
import json
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import requests

from briefing_renderer import render_briefing_html
from cockpit_builder import build_cockpit_state, render_cockpit_html
from config import BASE_DIR, HTTP, OUTPUT_DIR, SCORE_TIERS, SOURCES, TZ
from fetchers import _fetch_eastmoney_724, _fetch_guzhang_paginated, _fetch_wscn_live
from market_review import compare_hotspots_vs_market, fetch_market_review, review_to_dict
from market_snapshot import fetch_market_snapshot
from processor import Hotspot, _norm, process
from pwa_assets import build_manifest_json, build_service_worker_js, generate_icon_png


def _find_latest_day_dir() -> Path | None:
    if not OUTPUT_DIR.exists():
        return None
    dirs = sorted((p for p in OUTPUT_DIR.iterdir() if p.is_dir() and (p / "dashboard_payload.json").exists()), reverse=True)
    return dirs[0] if dirs else None


def _dict_to_hotspot(d: dict[str, Any]) -> Hotspot:
    return Hotspot(
        title=str(d.get("title") or ""),
        content=str(d.get("content") or ""),
        sources=list(d.get("sources") or []),
        score=float(d.get("score") or 0.0),
        score_detail=dict(d.get("score_detail") or {}),
        market_level=str(d.get("market_level") or "个股/局部"),
        direction=str(d.get("direction") or "中性观察"),
        policy_level=str(d.get("policy_level") or "无明确政策"),
        category=str(d.get("category") or "待核实"),
        credibility_label=str(d.get("credibility_label") or "中"),
        credibility_score=float(d.get("credibility_score") or 50.0),
        impact_judgement=str(d.get("impact_judgement") or ""),
        sectors=list(d.get("sectors") or []),
        stocks=list(d.get("stocks") or []),
        event_types=list(d.get("event_types") or []),
    )


class LiveBriefingEngine:
    """线程安全的双层实时数据引擎。"""

    def __init__(self, fast_interval: int = 180, deep_interval: int = 1800) -> None:
        self.fast_interval = max(30, int(fast_interval))
        self.deep_interval = max(600, int(deep_interval))
        self._data_lock = threading.RLock()
        self._fast_lock = threading.Lock()
        self._deep_lock = threading.Lock()
        self._stop_event = threading.Event()

        self.payload: dict[str, Any] = {}
        self.run_meta: dict[str, Any] = {}
        self.cockpit_state: dict[str, Any] = {}
        self.live_info: dict[str, Any] = {
            "fast_interval_sec": self.fast_interval,
            "deep_interval_sec": self.deep_interval,
            "last_fast_at": "",
            "last_fast_duration": "—",
            "last_fast_status": "已从本地缓存启动",
            "last_deep_at": "",
            "deep_running": False,
            "fast_count": 0,
        }
        self._load_from_disk()

    def _load_from_disk(self) -> None:
        day_dir = _find_latest_day_dir()
        if not day_dir:
            with self._data_lock:
                self.payload = {"meta": {"date": datetime.now(TZ).strftime("%Y-%m-%d")}, "hotspots": [], "sources": []}
                self.cockpit_state = build_cockpit_state(self.payload, {}, self.live_info)
            return

        payload = json.loads((day_dir / "dashboard_payload.json").read_text(encoding="utf-8"))
        rm_path = day_dir / "run_meta.json"
        run_meta = json.loads(rm_path.read_text(encoding="utf-8")) if rm_path.exists() else {}
        with self._data_lock:
            self.payload = payload
            self.run_meta = run_meta
            self.live_info["last_fast_at"] = str((payload.get("meta") or {}).get("generated_at") or "")
            self.cockpit_state = build_cockpit_state(self.payload, self.run_meta, self.live_info)

    def _fetch_fast_wires(self, now: datetime) -> tuple[list, list[str]]:
        """仅抓取最新第 1 页增量快讯（华尔街见闻 + 东财 7x24 第1页 + 股涨吧 第1页），耗时 ~1.5s，不触发限流。"""
        src_map = {s["key"]: s for s in SOURCES}
        raw_items = []
        notes: list[str] = []

        def _run_one(key: str, fn) -> tuple[str, list, str]:
            cfg = copy.deepcopy(src_map.get(key) or {})
            if not cfg:
                return key, [], "未配置"
            cfg["max_pages"] = 1
            sess = requests.Session()
            sess.headers.update({"User-Agent": HTTP["user_agent"], "Accept-Language": "zh-CN,zh;q=0.9"})
            try:
                res = fn(cfg, sess, now)
                return key, list(res.items), f"{cfg['name']}:{len(res.items)}"
            except Exception as exc:
                return key, [], f"{cfg['name']}:跳过({type(exc).__name__})"

        with ThreadPoolExecutor(max_workers=3) as pool:
            futs = [
                pool.submit(_run_one, "wallstreetcn", _fetch_wscn_live),
                pool.submit(_run_one, "eastmoney724", _fetch_eastmoney_724),
                pool.submit(_run_one, "guzhang724", _fetch_guzhang_paginated),
            ]
            for f in futs:
                _, items, note = f.result()
                raw_items.extend(items)
                notes.append(note)
        return raw_items, notes

    def fast_refresh(self) -> dict[str, Any]:
        """高频快刷新：刷新实时行情 + 盘面复盘/接力/龙虎榜 + 3 源第 1 页增量快讯（单飞锁防重入）。"""
        if not self._fast_lock.acquire(blocking=False):
            return self.get_cockpit_state()

        t0 = time.time()
        now = datetime.now(TZ)
        try:
            snap = None
            rev = None
            wire_items = []
            wire_notes: list[str] = []

            with ThreadPoolExecutor(max_workers=3) as pool:
                f_snap = pool.submit(fetch_market_snapshot)
                f_rev = pool.submit(fetch_market_review)
                f_wire = pool.submit(self._fetch_fast_wires, now)
                try:
                    snap = f_snap.result()
                except Exception:
                    snap = None
                try:
                    rev = f_rev.result()
                except Exception:
                    rev = None
                try:
                    wire_items, wire_notes = f_wire.result()
                except Exception:
                    wire_items, wire_notes = [], []

            new_hs_dicts: list[dict[str, Any]] = []
            if wire_items:
                processed, _ = process(wire_items, now)
                for h in processed[:45]:
                    tier_s = "高" if h.score >= SCORE_TIERS["high"] else ("中" if h.score >= SCORE_TIERS["medium"] else "低")
                    new_hs_dicts.append({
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

            with self._data_lock:
                dp = copy.deepcopy(self.payload) if self.payload else {"meta": {}, "hotspots": [], "sources": []}
                existing = list(dp.get("hotspots") or [])
                seen_norms = {_norm(str(x.get("title") or "")[:40]) for x in existing}
                added = 0
                for nh in new_hs_dicts:
                    nk = _norm(nh["title"][:40])
                    if nk and nk not in seen_norms:
                        existing.append(nh)
                        seen_norms.add(nk)
                        added += 1
                existing.sort(key=lambda x: -float(x.get("score") or 0.0))
                dp["hotspots"] = existing[:140]

                if snap is not None and snap.ok:
                    dp["snapshot"] = {
                        "ok": snap.ok,
                        "status": snap.status,
                        "fetched_at": snap.fetched_at.isoformat(),
                        "a_share_turnover_yi": snap.a_share_turnover_yi,
                        "a_share_up": snap.a_share_up,
                        "a_share_down": snap.a_share_down,
                        "a_share_flat": snap.a_share_flat,
                        "mood_label": snap.mood_label,
                        "global_regime": snap.global_regime,
                        "vix_level": snap.vix_level,
                        "us10y_level": snap.us10y_level,
                        "quotes": [asdict(q) for q in snap.quotes],
                    }

                if rev is not None and rev.ok:
                    hs_objs = [_dict_to_hotspot(d) for d in dp["hotspots"][:100]]
                    comps, hiddens = compare_hotspots_vs_market(hs_objs, rev)
                    dp["review"] = review_to_dict(rev, comps, hiddens)

                elapsed = time.time() - t0
                ts_str = now.strftime("%Y-%m-%d %H:%M:%S")
                m = dp.setdefault("meta", {})
                m["generated_at"] = ts_str
                m["merged_total"] = len(dp["hotspots"])

                self.live_info["last_fast_at"] = ts_str
                self.live_info["last_fast_duration"] = f"{elapsed:.1f}s"
                self.live_info["last_fast_status"] = f"成功（新增 {added} 条快讯 · {' / '.join(wire_notes)}）"
                self.live_info["fast_count"] = int(self.live_info.get("fast_count") or 0) + 1

                self.payload = dp
                self.cockpit_state = build_cockpit_state(self.payload, self.run_meta, self.live_info)
                return copy.deepcopy(self.cockpit_state)
        finally:
            self._fast_lock.release()

    def trigger_deep_refresh_async(self) -> bool:
        """异步触发全量深扫（main.py --force + merge_x_report.py），不阻塞高频刷新。"""
        if not self._deep_lock.acquire(blocking=False):
            return False

        def _worker() -> None:
            try:
                with self._data_lock:
                    self.live_info["deep_running"] = True
                py = sys.executable
                subprocess.run([py, str(BASE_DIR / "main.py"), "--force"], cwd=str(BASE_DIR), check=False)
                day_dir = OUTPUT_DIR / datetime.now(TZ).strftime("%Y-%m-%d")
                xjson = day_dir / "x_search_results.json"
                if day_dir.exists() and xjson.exists():
                    base_mds = sorted(day_dir.glob("*_市场热点汇总.md"))
                    base_mds = [p for p in base_mds if not p.name.startswith("x_enhanced_")]
                    if base_mds:
                        subprocess.run(
                            [
                                py, str(BASE_DIR / "merge_x_report.py"),
                                "--base", str(base_mds[-1]),
                                "--xjson", str(xjson),
                                "--out", str(day_dir / "x_enhanced_市场热点汇总.md"),
                            ],
                            cwd=str(BASE_DIR),
                            check=False,
                        )
                self._load_from_disk()
                with self._data_lock:
                    self.live_info["last_deep_at"] = datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S")
            finally:
                with self._data_lock:
                    self.live_info["deep_running"] = False
                self._deep_lock.release()

        threading.Thread(target=_worker, name="deep-refresh", daemon=True).start()
        return True

    def start_schedulers(self) -> None:
        def _fast_loop() -> None:
            while not self._stop_event.wait(self.fast_interval):
                try:
                    self.fast_refresh()
                except Exception as exc:
                    print(f"[live_server] fast_refresh error: {exc}", flush=True)

        def _deep_loop() -> None:
            while not self._stop_event.wait(self.deep_interval):
                try:
                    self.trigger_deep_refresh_async()
                except Exception as exc:
                    print(f"[live_server] deep_refresh error: {exc}", flush=True)

        threading.Thread(target=_fast_loop, name="fast-loop", daemon=True).start()
        threading.Thread(target=_deep_loop, name="deep-loop", daemon=True).start()

    def get_cockpit_state(self) -> dict[str, Any]:
        with self._data_lock:
            return copy.deepcopy(self.cockpit_state)

    def render_cockpit_page(self) -> str:
        with self._data_lock:
            return render_cockpit_html(self.cockpit_state, live_mode=True)

    def render_briefing_page(self) -> str:
        with self._data_lock:
            html_doc = render_briefing_html(self.payload)
        banner = (
            '<div style="max-width:920px;margin:0 auto 14px;padding:10px 14px;border:1px solid #d5d0c3;'
            'border-radius:10px;background:#ffffff;display:flex;justify-content:space-between;align-items:center;'
            'flex-wrap:wrap;gap:8px;font-size:12.5px;">'
            '<span>🟢 实时精编简报（每 3 分钟后台同步 · 最近同步 ' + str(self.live_info.get("last_fast_at") or "—") + '）</span>'
            '<span style="display:flex;gap:8px;">'
            '<a href="/" style="font-weight:600;color:#1d4ed8;text-decoration:none;">← 返回 01–06 实时驾驶舱</a>'
            '<a href="/briefing" style="font-weight:600;color:#1c1d21;text-decoration:none;">刷新本页 ↻</a>'
            '</span></div>'
            '<script>setTimeout(function(){location.reload();},180000);</script>'
        )
        return html_doc.replace('<div class="page">', banner + '<div class="page">', 1)


def make_handler(engine: LiveBriefingEngine):
    manifest_bytes = build_manifest_json("./").encode("utf-8")
    sw_bytes = build_service_worker_js().encode("utf-8")
    icon_180 = generate_icon_png(180)
    icon_512 = generate_icon_png(512)
    access_token = os.environ.get("LIVE_ACCESS_TOKEN", "").strip()

    class Handler(BaseHTTPRequestHandler):
        def _check_auth(self) -> bool:
            if not access_token:
                return True
            auth = self.headers.get("Authorization") or ""
            if auth.startswith("Basic "):
                try:
                    raw = base64.b64decode(auth[6:].strip()).decode("utf-8", errors="ignore")
                    pwd = raw.split(":", 1)[-1]
                    if pwd == access_token:
                        return True
                except Exception:
                    pass
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="Hotspot Cockpit"')
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write("需要访问口令（用户名任意，密码填 LIVE_ACCESS_TOKEN）".encode("utf-8"))
            return False

        def _send(self, code: int, body: bytes, ctype: str, cache: str = "no-store") -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", cache)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            if path == "/health":
                info = {"ok": True, **engine.live_info}
                body = json.dumps(info, ensure_ascii=False).encode("utf-8")
                self._send(200, body, "application/json; charset=utf-8")
                return
            if not self._check_auth():
                return
            if path in ("/", "/cockpit"):
                body = engine.render_cockpit_page().encode("utf-8")
                self._send(200, body, "text/html; charset=utf-8")
            elif path == "/briefing":
                body = engine.render_briefing_page().encode("utf-8")
                self._send(200, body, "text/html; charset=utf-8")
            elif path == "/api/live":
                body = json.dumps(engine.get_cockpit_state(), ensure_ascii=False).encode("utf-8")
                self._send(200, body, "application/json; charset=utf-8")
            elif path == "/manifest.webmanifest":
                self._send(200, manifest_bytes, "application/manifest+json; charset=utf-8", "public, max-age=3600")
            elif path == "/sw.js":
                self._send(200, sw_bytes, "application/javascript; charset=utf-8", "no-cache")
            elif path == "/apple-touch-icon.png":
                self._send(200, icon_180, "image/png", "public, max-age=86400")
            elif path == "/icon-512.png":
                self._send(200, icon_512, "image/png", "public, max-age=86400")
            else:
                self._send(404, b'{"error":"not found"}', "application/json; charset=utf-8")

        def do_POST(self) -> None:
            if not self._check_auth():
                return
            parsed = urlparse(self.path)
            if parsed.path == "/api/refresh":
                qs = parse_qs(parsed.query)
                mode = (qs.get("mode") or ["fast"])[0]
                if mode == "deep":
                    started = engine.trigger_deep_refresh_async()
                    body = json.dumps({"ok": True, "mode": "deep", "started": started}, ensure_ascii=False).encode("utf-8")
                    self._send(200, body, "application/json; charset=utf-8")
                else:
                    state = engine.fast_refresh()
                    body = json.dumps(state, ensure_ascii=False).encode("utf-8")
                    self._send(200, body, "application/json; charset=utf-8")
            else:
                self._send(404, b'{"error":"not found"}', "application/json; charset=utf-8")

        def log_message(self, format: str, *args: Any) -> None:
            return

    return Handler


def main() -> None:
    default_port = int(os.environ.get("PORT", "18765"))
    ap = argparse.ArgumentParser(description="A 股热点准实时本地服务（3 分钟高频 + 30 分钟全量）")
    ap.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"), help="监听地址（默认 127.0.0.1，云端传 0.0.0.0）")
    ap.add_argument("--port", type=int, default=default_port, help="监听端口（默认读取 PORT 或 18765）")
    ap.add_argument("--interval", type=int, default=180, help="高频快刷新间隔秒数（默认 180 秒 = 3 分钟）")
    ap.add_argument("--deep-interval", type=int, default=1800, help="全量深扫间隔秒数（默认 1800 秒 = 30 分钟）")
    args = ap.parse_args()

    engine = LiveBriefingEngine(fast_interval=args.interval, deep_interval=args.deep_interval)
    engine.start_schedulers()

    class ReusableHTTPServer(ThreadingHTTPServer):
        allow_reuse_address = True

    server = ReusableHTTPServer((args.host, args.port), make_handler(engine))
    print(f"[live_server] 已启动：http://{args.host}:{args.port}/ （实时驾驶舱）", flush=True)
    print(f"[live_server] 杂志简报：http://{args.host}:{args.port}/briefing", flush=True)
    print(f"[live_server] 刷新频率：高频每 {args.interval}s / 全量每 {args.deep_interval}s", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[live_server] 正在停止…", flush=True)
    finally:
        engine._stop_event.set()
        server.server_close()


if __name__ == "__main__":
    main()
