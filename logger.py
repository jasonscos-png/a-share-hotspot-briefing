# -*- coding: utf-8 -*-
"""
运行日志
========
每次执行记录：抓取时间、窗口、交易日判定、各站点成功/失败与降级情况、过滤统计、产出文件。
日志按天追加写入 logs/YYYY-MM-DD.log，同时输出机器可读的 run_meta.json。
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from config import LOG_DIR, OUTPUT_DIR, TZ, WINDOW_HOURS
from fetchers import FetchResult


def build_run_meta(
    now: datetime,
    trading: bool,
    trading_reason: str,
    results: list[FetchResult],
    filter_stats: dict[str, int],
    hotspot_count: int,
    output_files: list[str],
    forced: bool = False,
) -> dict:
    return {
        "run_at": now.isoformat(),
        "timezone": "Asia/Shanghai",
        "window_hours": WINDOW_HOURS,
        "trading_day": trading,
        "trading_day_reason": trading_reason,
        "forced_run": forced,
        "sites": [
            {
                "site": r.source_name,
                "ok": r.ok,
                "degraded": r.degraded,
                "status": r.status,
                "used_url": r.used_url,
                "raw_items": len(r.items),
            }
            for r in results
        ],
        "filter_stats": filter_stats,
        "hotspot_count": hotspot_count,
        "output_files": output_files,
    }


def write_log(meta: dict) -> Path:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    now = datetime.fromisoformat(meta["run_at"])
    day_dir = OUTPUT_DIR / now.strftime("%Y-%m-%d")
    day_dir.mkdir(parents=True, exist_ok=True)

    # 机器可读元信息
    (day_dir / "run_meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # 人类可读日志（按天追加）
    log_path = LOG_DIR / f"{now.strftime('%Y-%m-%d')}.log"
    lines = [
        "",
        "=" * 72,
        f"[{meta['run_at']}] 任务执行",
        f"  交易日：{'是' if meta['trading_day'] else '否'}（{meta['trading_day_reason']}）"
        + ("  [强制运行]" if meta["forced_run"] else ""),
        f"  数据窗口：过去 {meta['window_hours']} 小时",
    ]
    for s in meta["sites"]:
        flag = "成功" if s["ok"] else "失败"
        deg = " / 已降级" if s["degraded"] else ""
        lines.append(f"  站点 {s['site']}：{flag}{deg} | {s['status']} | 原始 {s['raw_items']} 条")
    f = meta["filter_stats"]
    lines.append(
        f"  过滤统计：保留 {f.get('kept', 0)} / 过旧 {f.get('too_old', 0)} / "
        f"无关 {f.get('irrelevant', 0)} / 时间未知 {f.get('time_unknown', 0)} / "
        f"合并后热点 {f.get('clusters', 0)}"
    )
    lines.append(f"  产出：{', '.join(meta['output_files']) or '无'}")
    lines.append("=" * 72)

    with log_path.open("a", encoding="utf-8") as fp:
        fp.write("\n".join(lines) + "\n")
    return log_path
