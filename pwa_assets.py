# -*- coding: utf-8 -*-
"""
纯标准库生成 PWA / iOS 主屏幕图标（180x180 Apple Touch Icon 与 512x512 PNG）与 manifest/sw.js
零第三方图片库依赖（仅用 zlib + struct 写入标准 RGBA PNG）。
"""
from __future__ import annotations

import json
import struct
import zlib
from pathlib import Path


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def generate_icon_png(size: int) -> bytes:
    """生成极简扁平商务风「盘前热点驾驶舱」图标（深墨底 #14171C + 红蓝双柱数据雷达）。"""
    bg = (20, 23, 28, 255)
    card = (255, 255, 255, 255)
    red = (191, 58, 47, 255)
    blue = (31, 95, 208, 255)
    muted = (228, 231, 236, 255)

    pad = int(size * 0.14)
    inner_x0, inner_y0 = pad, pad
    inner_x1, inner_y1 = size - pad, size - pad
    bar_w = max(2, int((inner_x1 - inner_x0) * 0.14))
    gap = max(2, int((inner_x1 - inner_x0) * 0.07))
    base_y = inner_y1 - int(size * 0.12)
    bars = [
        (0.28, muted),
        (0.46, blue),
        (0.68, blue),
        (0.92, red),
    ]
    total_bw = len(bars) * bar_w + (len(bars) - 1) * gap
    start_x = (size - total_bw) // 2
    max_h = int((inner_y1 - inner_y0) * 0.62)

    bar_rects = []
    for i, (ratio, color) in enumerate(bars):
        bx0 = start_x + i * (bar_w + gap)
        bx1 = bx0 + bar_w
        by0 = base_y - int(max_h * ratio)
        bar_rects.append((bx0, by0, bx1, base_y, color))

    # Top accent bar inside white inner frame
    top_h = max(3, int(size * 0.055))
    top_rect = (inner_x0 + int(size * 0.08), inner_y0 + int(size * 0.08), inner_x0 + int(size * 0.36), inner_y0 + int(size * 0.08) + top_h, red)

    rows = []
    for y in range(size):
        row = bytearray([0])  # filter type 0
        for x in range(size):
            px = bg
            if inner_x0 <= x < inner_x1 and inner_y0 <= y < inner_y1:
                px = card
                if top_rect[0] <= x < top_rect[2] and top_rect[1] <= y < top_rect[3]:
                    px = top_rect[4]
                else:
                    for bx0, by0, bx1, by1, col in bar_rects:
                        if bx0 <= x < bx1 and by0 <= y < by1:
                            px = col
                            break
            row.extend(px)
        rows.append(bytes(row))

    raw = b"".join(rows)
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", zlib.compress(raw, level=9))
        + _png_chunk(b"IEND", b"")
    )


def build_manifest_json(start_url: str = "./") -> str:
    return json.dumps(
        {
            "name": "盘前热点驾驶舱 · A股与全球实时简报",
            "short_name": "盘前热点",
            "description": "A股与全球24小时市场热点实时驾驶舱与精编简报（仅信息汇总，不构成买卖建议）",
            "start_url": start_url,
            "display": "standalone",
            "background_color": "#F3F4F6",
            "theme_color": "#FFFFFF",
            "lang": "zh-CN",
            "icons": [
                {"src": "./apple-touch-icon.png", "sizes": "180x180", "type": "image/png"},
                {"src": "./icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"},
            ],
        },
        ensure_ascii=False,
        indent=2,
    )


def build_service_worker_js() -> str:
    return """const CACHE_NAME = "hotspot-cockpit-v2";
const PRECACHE = ["./", "./manifest.webmanifest", "./apple-touch-icon.png"];

self.addEventListener("install", function(ev) {
  ev.waitUntil(
    caches.open(CACHE_NAME).then(function(cache) {
      return cache.addAll(PRECACHE).catch(function() {});
    })
  );
  self.skipWaiting();
});

self.addEventListener("activate", function(ev) {
  ev.waitUntil(
    caches.keys().then(function(keys) {
      return Promise.all(keys.filter(function(k) { return k !== CACHE_NAME; }).map(function(k) { return caches.delete(k); }));
    })
  );
  self.clients.claim();
});

self.addEventListener("fetch", function(ev) {
  if (ev.request.method !== "GET") return;
  if (ev.request.url.indexOf("/api/") !== -1) return;
  ev.respondWith(
    fetch(ev.request).then(function(resp) {
      if (resp && resp.status === 200 && resp.type === "basic") {
        const clone = resp.clone();
        caches.open(CACHE_NAME).then(function(cache) { cache.put(ev.request, clone); });
      }
      return resp;
    }).catch(function() {
      return caches.match(ev.request).then(function(hit) { return hit || caches.match("./"); });
    })
  );
});
"""


def write_pwa_assets(target_dir: Path, start_url: str = "./") -> None:
    target_dir.mkdir(parents=True, exist_ok=True)
    (target_dir / "manifest.webmanifest").write_text(build_manifest_json(start_url), encoding="utf-8")
    (target_dir / "sw.js").write_text(build_service_worker_js(), encoding="utf-8")
    (target_dir / "apple-touch-icon.png").write_bytes(generate_icon_png(180))
    (target_dir / "icon-512.png").write_bytes(generate_icon_png(512))
