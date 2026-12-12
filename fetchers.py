# -*- coding: utf-8 -*-
"""
四站点抓取器（含反爬降级）
==========================
设计原则：
  1. 只访问公开首页 / 公开接口，单页单次请求；
  2. 失败按 candidate_urls 顺序降级，不重试超过 1 次，不暴力翻页；
  3. 同时兼容 HTML 信息流、JSON 接口、页面内嵌 JSON（Next.js / __INITIAL_STATE__）；
  4. 任何站点失败都只影响该站点，整体任务继续，结果写入 FetchResult 供日志使用。
"""
from __future__ import annotations

import json
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import quote, urljoin, urlparse
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup

from config import (FX_API, HTTP, MAX_ITEMS_PER_SOURCE, RSS_API, TZ, WINDOW_HOURS,
                    X_API, X_ACCOUNTS)

# ---------------------------------------------------------------- 数据结构
@dataclass
class RawItem:
    source_key: str
    source_name: str
    title: str
    url: str
    content: str = ""
    published_at: datetime | None = None
    time_text: str = ""
    # 账号级元数据（X 源使用）：发布账号显示名与该账号的可信度。
    # 打分时优先取账号可信度，而非站点兜底值；为空时行为与旧站点一致。
    author: str = ""
    author_reliability: float | None = None


@dataclass
class FetchResult:
    source_key: str
    source_name: str
    ok: bool
    status: str
    used_url: str = ""
    degraded: bool = False        # 是否发生过降级
    items: list[RawItem] = field(default_factory=list)


# ---------------------------------------------------------------- 时间解析
_RELATIVE_RE = re.compile(r"(\d+)\s*(分钟|分|小时|时|天|日)前")
_NUM_RE = re.compile(r"^\d{10,13}$")


def parse_time(value: Any, now: datetime | None = None) -> tuple[datetime | None, str]:
    """把各种常见时间表示解析为带时区的 datetime。返回 (时间, 原始文本)。"""
    now = now or datetime.now(TZ)
    if value is None:
        return None, ""
    text = str(value).strip()
    if not text:
        return None, ""

    # 1) Unix 时间戳（秒 / 毫秒）
    if _NUM_RE.match(text):
        ts = int(text)
        if ts > 10_000_000_000:      # 毫秒
            ts //= 1000
        try:
            return datetime.fromtimestamp(ts, TZ), text
        except (ValueError, OSError, OverflowError):
            return None, text

    # 2) 相对时间："3分钟前" / "2小时前" / "1天前"
    m = _RELATIVE_RE.search(text)
    if m:
        n = int(m.group(1))
        unit = m.group(2)
        delta = {"分钟": timedelta(minutes=n), "分": timedelta(minutes=n),
                 "小时": timedelta(hours=n), "时": timedelta(hours=n),
                 "天": timedelta(days=n), "日": timedelta(days=n)}[unit]
        return now - delta, text

    # 3) 中文口语："今天 09:10" / "昨天 21:30"
    cn = re.search(r"(今天|昨日|昨天)\s*(\d{1,2}):(\d{2})", text)
    if cn:
        base = now.date() if cn.group(1) == "今天" else now.date() - timedelta(days=1)
        return datetime(base.year, base.month, base.day, int(cn.group(2)), int(cn.group(3)), tzinfo=TZ), text

    # 4) 仅时分秒（如 18:07:21）：按今天补全日期
    hms = re.fullmatch(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", text)
    if hms:
        return datetime(now.year, now.month, now.day, int(hms.group(1)), int(hms.group(2)),
                        int(hms.group(3) or 0), tzinfo=TZ), text

    # 5) ISO 8601（带时区 / 不带时区）
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=TZ)
        return dt.astimezone(TZ), text
    except ValueError:
        pass

    # 6) 常见中文日期格式
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M",
                "%Y-%m-%d", "%m-%d %H:%M", "%m月%d日 %H:%M"):
        try:
            dt = datetime.strptime(text, fmt)
            if "%Y" not in fmt:
                year = now.year - 1 if (dt.month == 12 and now.month == 1) else now.year
                dt = dt.replace(year=year)
            return dt.replace(tzinfo=TZ), text
        except ValueError:
            continue

    return None, text


# ---------------------------------------------------------------- 网络容错
def _request_with_proxy_fallback(session: requests.Session, method: str, url: str, *,
                                 timeout: float | None = None, headers: dict | None = None,
                                 **kwargs: Any) -> requests.Response:
    """
    先按会话的网络环境（可能含 HTTP(S)_PROXY）请求；若出现连接/超时/SSL 类故障，
    用同一请求绕过环境代理直连重试一次。只做一次直连兜底，不改变请求内容、不绕过登录墙。
    """
    try:
        return session.request(method, url, timeout=timeout, headers=headers, **kwargs)
    except (requests.ConnectionError, requests.Timeout):
        if not session.trust_env:
            raise
        direct = requests.Session()
        direct.trust_env = False
        return direct.request(method, url, timeout=timeout, headers=headers, **kwargs)


def _get_with_proxy_fallback(session: requests.Session, url: str, *, timeout: float | None = None,
                             headers: dict | None = None, **kwargs: Any) -> requests.Response:
    return _request_with_proxy_fallback(session, "GET", url, timeout=timeout,
                                        headers=headers, **kwargs)


def _fetch_http2_bytes(url: str, ua: str, timeout: float) -> bytes:
    """
    抓取强制 HTTP/2 的公开 feed（CNBC）。实测该 CDN 对 HTTP/1.1 返回 403/超时，
    对 HTTP/2 正常。优先用系统 curl（稳定、无额外依赖），失败再尝试 httpx[http2]。
    两者都只请求公开的 feed URL，不登录、不绕过权限。
    """
    accept = "application/rss+xml, application/xml, text/xml, */*"
    try:
        proc = subprocess.run(
            ["curl", "--http2", "--noproxy", "*", "-fsS", "--max-time", str(int(timeout)),
             "-A", ua, "-H", f"Accept: {accept}", url],
            capture_output=True, timeout=timeout + 5, check=False,
        )
        if proc.returncode == 0 and proc.stdout:
            return proc.stdout
    except (OSError, subprocess.TimeoutExpired):
        pass
    try:
        import httpx
        with httpx.Client(http2=True, timeout=timeout) as client:
            resp = client.get(url, headers={"User-Agent": ua, "Accept": accept})
            resp.raise_for_status()
            return resp.content
    except Exception as exc:
        raise RuntimeError(f"HTTP/2 抓取失败：{type(exc).__name__}") from exc


# ---------------------------------------------------------------- robots 检查
def _robots_allows(session: requests.Session, homepage: str, target: str, ua: str,
                   source: dict | None = None) -> tuple[bool, str]:
    """
    读取公开 robots.txt 并判断目标 URL 是否允许抓取；读取失败按'未声明'放行。

    精细例外：robots_exempt 中为站点列出"公开信息流"所需的明确 URL 前缀
    （首页、网站自身前端在用的公开分页/热搜接口），仅这些前缀放行；
    其余深层路径仍严格按 robots 判断，杜绝"表面白名单、实际爬全站"。
    """
    if not HTTP["respect_robots"]:
        return True, ""

    if source:
        prefixes = HTTP.get("robots_exempt", {}).get(source.get("key"), [])
        if prefixes:
            norm_target = urlparse(target)
            target_base = f"{norm_target.scheme}://{norm_target.netloc}{norm_target.path}"
            target_full = target_base + (f"?{norm_target.query}" if norm_target.query else "")
            for prefix in prefixes:
                p = urlparse(prefix)
                prefix_base = f"{p.scheme}://{p.netloc}{p.path}".rstrip("/")
                # 前缀匹配：接口带查询参数或路径后缀时同样视为豁免范围内的公开信息流
                if target_base.rstrip("/") == prefix_base or target_full.startswith(prefix_base):
                    return True, "公开信息流白名单（首页/公开接口）"

    robots_url = urljoin(homepage, "/robots.txt")
    try:
        r = session.get(robots_url, timeout=HTTP["timeout"], headers={"User-Agent": ua})
        if r.status_code != 200:
            return True, ""
        rp = RobotFileParser()
        rp.parse(r.text.splitlines())
        allowed = rp.can_fetch(ua, target)
        return allowed, "" if allowed else "robots.txt 明确禁止该路径，已跳过"
    except Exception:
        return True, ""   # 读不到 robots.txt 不代表禁止，避免误判


# ---------------------------------------------------------------- JSON 递归抽取
_TITLE_KEYS = ("title", "headline", "word", "name", "question", "text", "content", "desc", "description", "summary")
_BODY_KEYS = ("content", "text", "description", "summary", "body", "note", "intro")
_URL_KEYS = ("url", "link", "href", "target_url", "uri", "article_url")
_TIME_KEYS = ("created_at", "published_at", "publish_time", "pub_time", "time", "date", "timestamp", "created", "mtime")


def _first_str(obj: dict, keys: Iterable[str], max_len: int = 500) -> str:
    for k in keys:
        v = obj.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()[:max_len]
    return ""


def _extract_from_json(data: Any, source: dict, now: datetime) -> list[RawItem]:
    """递归遍历 JSON，抽取同时含'文本'与'时间/链接'线索的对象。"""
    items: list[RawItem] = []

    def walk(node: Any, depth: int = 0) -> None:
        if len(items) >= MAX_ITEMS_PER_SOURCE or depth > 12:
            return
        if isinstance(node, dict):
            title = _first_str(node, _TITLE_KEYS, 160)
            # 标题至少 6 个字符，且不能是纯数字/纯符号
            if len(title) >= 6 and len(re.sub(r"[\W\d_]", "", title)) >= 3:
                body = _first_str(node, _BODY_KEYS, 500)
                raw_time = ""
                for k in _TIME_KEYS:
                    if node.get(k) not in (None, ""):
                        raw_time = str(node[k])
                        break
                published, time_text = parse_time(raw_time, now)
                url = _first_str(node, _URL_KEYS, 300)
                items.append(RawItem(
                    source_key=source["key"], source_name=source["name"],
                    title=title,
                    url=url if url.startswith("http") else source["homepage"],
                    content=body if body != title else "",
                    published_at=published, time_text=time_text,
                ))
            for v in node.values():
                walk(v, depth + 1)
        elif isinstance(node, list):
            for v in node:
                walk(v, depth + 1)

    walk(data)
    return items


# ---------------------------------------------------------------- HTML 解析
def _extract_from_html(html: str, source: dict, base_url: str, now: datetime) -> list[RawItem]:
    soup = BeautifulSoup(html, "html.parser")

    # 先看页面内嵌 JSON（Next.js / Vue 初始化状态），信息往往比可见 DOM 更完整
    items: list[RawItem] = []
    for script in soup.find_all("script"):
        txt = script.string or script.get_text() or ""
        if not txt.strip():
            continue
        candidate = ""
        if script.get("id") == "__NEXT_DATA__" or script.get("type") == "application/json":
            candidate = txt.strip()
        elif "window." in txt and "=" in txt:
            m = re.search(r"=\s*(\{.*\}|\[.*\])\s*;", txt, re.S)
            if m:
                candidate = m.group(1)
        if candidate:
            try:
                items.extend(_extract_from_json(json.loads(candidate), source, now))
            except Exception:
                pass
    if items:
        return _dedup_raw(items)[:MAX_ITEMS_PER_SOURCE]

    # 再按候选选择器找列表容器；至少命中 3 个节点才认为选择器有效
    nodes: list[Any] = []
    for selector in source["selectors"]:
        try:
            found = soup.select(selector)
        except Exception:
            continue
        if len(found) >= 3:
            nodes = found
            break

    # 最终降级：通用 <a> 链接抽取（只取有实质文本的链接）
    if not nodes:
        nodes = soup.find_all("a")

    items = []
    for node in nodes[: MAX_ITEMS_PER_SOURCE * 3]:
        if len(items) >= MAX_ITEMS_PER_SOURCE:
            break
        # 标题来源优先级：
        #   1) 容器内的标题标签 h1~h4（鼓掌快讯的标题在 h2，容器内 <a> 只是"复制"按钮）
        #   2) 容器内最长且实质有效的 <a> 文本
        #   3) node 自身就是 <a> 时取其文本（通用降级路径）
        title = ""
        if hasattr(node, "find"):
            for tag in ("h1", "h2", "h3", "h4"):
                heading = node.find(tag)
                if heading is not None:
                    candidate = heading.get_text(" ", strip=True).strip()
                    if len(candidate) >= 6:
                        title = candidate[:160]
                        break
        if not title and hasattr(node, "find_all"):
            anchors = [x.get("title") or x.get_text(" ", strip=True) for x in node.find_all("a")]
            anchors = [x.strip() for x in anchors if x and x.strip()]
            if anchors:
                title = max(anchors, key=len)[:160]
        if not title and getattr(node, "name", None) == "a":
            title = (node.get("title") or node.get_text(" ", strip=True) or "").strip()[:160]

        if len(title) < 6 or len(re.sub(r"[\W\d_]", "", title)) < 3:
            continue

        # 链接：优先容器内真正的 http 链接；无详情链接的站点退化为首页 + data-aid 锚点，
        # 保证每条仍有可追溯地址，而不是丢弃整条。
        url = source["homepage"]
        if getattr(node, "name", None) == "a":
            href = node.get("href") or ""
            candidate_url = urljoin(base_url, href) if href else ""
            if candidate_url.startswith("http"):
                url = candidate_url
        elif hasattr(node, "find_all"):
            for anchor in node.find_all("a"):
                href = anchor.get("href") or ""
                candidate_url = urljoin(base_url, href) if href else ""
                if candidate_url.startswith("http"):
                    url = candidate_url
                    break
        if url == source["homepage"] and hasattr(node, "get") and node.get("data-aid"):
            url = f"{source['homepage']}#aid-{node.get('data-aid')}"

        # 时间：优先 <time datetime>，其次容器内文本中的日期/相对时间
        raw_time = ""
        tnode = node.find("time") if hasattr(node, "find") else None
        if tnode is not None:
            raw_time = tnode.get("datetime") or tnode.get_text(" ", strip=True)
        # 站点专属时间节点（如鼓掌财经的 .ptime）
        if not raw_time and source.get("time_selector") and hasattr(node, "select_one"):
            tnode2 = node.select_one(source["time_selector"])
            if tnode2 is not None:
                raw_time = tnode2.get("datetime") or tnode2.get_text(" ", strip=True)
        if not raw_time and hasattr(node, "get_text"):
            text = node.get_text(" ", strip=True)
            tm = re.search(r"(\d{4}[-/]\d{1,2}[-/]\d{1,2}[^ ]*\s*\d{1,2}:\d{2}|\d{1,2}[-/]\d{1,2}\s*\d{1,2}:\d{2}|\d+\s*(?:分钟|小时|天)前)", text)
            if tm:
                raw_time = tm.group(1)
        published, time_text = parse_time(raw_time, now)

        # 正文：优先站点专属内容节点（避开"复制/分享"等按钮噪声）
        content = ""
        if source.get("content_selector") and hasattr(node, "select_one"):
            cnode = node.select_one(source["content_selector"])
            if cnode is not None:
                content = cnode.get_text(" ", strip=True)[:500]
        if not content and hasattr(node, "get_text"):
            content = node.get_text(" ", strip=True)[:500]
        items.append(RawItem(
            source_key=source["key"], source_name=source["name"],
            title=title, url=url,
            content=content if content != title else "",
            published_at=published, time_text=time_text,
        ))

    return _dedup_raw(items)[:MAX_ITEMS_PER_SOURCE]


def _dedup_raw(items: list[RawItem]) -> list[RawItem]:
    """站点内粗去重：同一 URL 或同一标题只保留一条。"""
    seen_url, seen_title, out = set(), set(), []
    for it in items:
        key_url = it.url.split("?")[0]
        key_title = re.sub(r"\s+", "", it.title)
        if key_title in seen_title or (key_url and key_url in seen_url):
            continue
        seen_title.add(key_title)
        if key_url:
            seen_url.add(key_url)
        out.append(it)
    return out


# ---------------------------------------------------------------- 股涨分页抓取
def _item_from_guzhang_json(d: dict, source: dict, now: datetime) -> RawItem | None:
    """把股涨 /index 分页接口返回的一条 dict 转为 RawItem。"""
    title = (d.get("title") or "").strip()[:160]
    if len(title) < 6:
        return None
    content = (d.get("content") or "").strip()[:500]
    url = d.get("url") or f"{source['homepage']}#aid-{d.get('aid', '')}"
    # ptime_show 是 Unix 秒；ptime 是格式化字符串，两者都兼容
    raw_time = d.get("ptime_show") or d.get("ptime") or d.get("ctime")
    published, time_text = parse_time(raw_time, now)
    return RawItem(
        source_key=source["key"], source_name=source["name"],
        title=title, url=url,
        content=content if content != title else "",
        published_at=published, time_text=time_text,
    )


def _fetch_guzhang_paginated(source: dict, session: requests.Session, now: datetime) -> FetchResult:
    """
    股涨专用：首页解析初始条目与游标，然后 POST /index 逐页回溯到 24 小时前。
    每页 100 条，按 ptime_show 游标翻页；遇到无新增或超时窗口即停止。
    """
    result = FetchResult(source_key=source["key"], source_name=source["name"], ok=False,
                         status="未开始")
    ua = HTTP["user_agent"]
    homepage = source["homepage"]
    allowed, reason = _robots_allows(session, homepage, homepage, ua, source)
    if not allowed:
        result.status = reason
        return result

    all_items: list[RawItem] = []
    seen_keys: set[str] = set()
    cursor: int | None = None
    pages = 0

    def absorb(items: list[RawItem]) -> int:
        """按规范化标题去重（同一新闻的多来源转发视为一条），返回新增条数。"""
        added = 0
        for it in items:
            key = re.sub(r"[\s\W_]+", "", it.title.lower())
            if not key or key in seen_keys:
                continue
            seen_keys.add(key)
            all_items.append(it)
            added += 1
        return added

    try:
        # 1) 首页：HTML 解析初始条目 + 提取最小 ptime 作为游标
        resp = _get_with_proxy_fallback(session, homepage, timeout=HTTP["timeout"], headers={
            "User-Agent": ua, "Accept-Language": "zh-CN,zh;q=0.9"})
        if resp.status_code in (403, 429, 418):
            result.status = f"HTTP {resp.status_code} 反爬限制"
            return result
        resp.raise_for_status()
        html = resp.text
        if "json" in resp.headers.get("Content-Type", ""):
            try:
                decoded = resp.json()
                html = decoded if isinstance(decoded, str) else html
            except Exception:
                pass
        soup = BeautifulSoup(html, "html.parser")
        nodes = soup.select(".recent-news-item")
        if not nodes:
            result.status = "首页未找到快讯列表节点"
            return result
        first_items = []
        for n in nodes:
            it = _item_from_html_node(n, source, homepage, now)
            if it:
                first_items.append(it)
        absorb(first_items)
        # 首页游标：所有 .ptime 中最小值（Unix 秒）
        times = []
        for n in nodes:
            t = n.select_one(".ptime")
            if t and t.get_text(strip=True).isdigit():
                times.append(int(t.get_text(strip=True)))
        cursor = min(times) if times else None

        # 2) 分页：POST /index，逐页回溯到 24 小时窗口边界
        endpoint = source.get("page_endpoint", f"{homepage}/index")
        window_start = int((now - timedelta(hours=WINDOW_HOURS)).timestamp())
        max_pages = int(source.get("max_pages", HTTP.get("max_pages_per_source", 20)))
        hard_cap = max_pages * 100  # 安全上限，防止异常情况下无限翻页
        while cursor and pages < max_pages and len(all_items) < hard_cap and cursor >= window_start:
            try:
                presp = _request_with_proxy_fallback(
                    session, "POST", endpoint,
                    headers={"User-Agent": ua, "Content-Type": "application/json"},
                    data=json.dumps({"stime": str(cursor)}),
                    timeout=HTTP["timeout"],
                )
                data = presp.json().get("data", [])
            except Exception:
                break
            if not data:
                break
            dicts = [d for d in data if isinstance(d, dict)]
            batch = [x for x in (_item_from_guzhang_json(d, source, now) for d in dicts) if x]
            absorb(batch)
            pages += 1
            times = [int(d["ptime_show"]) for d in dicts if str(d.get("ptime_show", "")).isdigit()]
            if not times:
                break
            new_cursor = min(times)
            # 游标必须向前（时间更早）推进，否则视为无更多历史数据
            if new_cursor >= cursor:
                break
            cursor = new_cursor
            time.sleep(HTTP.get("page_delay", 0.3))

        result.ok = True
        result.degraded = False
        result.used_url = homepage
        result.status = (f"成功（公开分页接口，翻 {pages} 页），原始条目 {len(all_items)}")
        result.items = all_items[:hard_cap]
    except Exception as exc:
        result.ok = bool(all_items)
        result.status = f"{'部分成功' if all_items else '失败'}：{type(exc).__name__}，条目 {len(all_items)}"
        result.items = all_items
    return result


def _item_from_html_node(node: Any, source: dict, base_url: str, now: datetime) -> RawItem | None:
    """从单个 HTML 列表节点构造 RawItem（供股涨分页首页复用）。"""
    title = ""
    if hasattr(node, "find"):
        for tag in ("h1", "h2", "h3", "h4"):
            h = node.find(tag)
            if h is not None:
                cand = h.get_text(" ", strip=True).strip()
                if len(cand) >= 6:
                    title = cand[:160]
                    break
    if not title and hasattr(node, "find_all"):
        anchors = [x.get("title") or x.get_text(" ", strip=True) for x in node.find_all("a")]
        anchors = [x.strip() for x in anchors if x and x.strip()]
        if anchors:
            title = max(anchors, key=len)[:160]
    if not title and getattr(node, "name", None) == "a":
        title = (node.get("title") or node.get_text(" ", strip=True) or "").strip()[:160]
    if len(title) < 6 or len(re.sub(r"[\W\d_]", "", title)) < 3:
        return None
    url = source["homepage"]
    if getattr(node, "name", None) == "a":
        href = node.get("href") or ""
        u = urljoin(base_url, href) if href else ""
        if u.startswith("http"):
            url = u
    elif hasattr(node, "find_all"):
        for anchor in node.find_all("a"):
            href = anchor.get("href") or ""
            u = urljoin(base_url, href) if href else ""
            if u.startswith("http"):
                url = u
                break
    if url == source["homepage"] and hasattr(node, "get") and node.get("data-aid"):
        url = f"{source['homepage']}#aid-{node.get('data-aid')}"
    raw_time = ""
    tnode = node.find("time") if hasattr(node, "find") else None
    if tnode is not None:
        raw_time = tnode.get("datetime") or tnode.get_text(" ", strip=True)
    if not raw_time and source.get("time_selector") and hasattr(node, "select_one"):
        t2 = node.select_one(source["time_selector"])
        if t2 is not None:
            raw_time = t2.get("datetime") or t2.get_text(" ", strip=True)
    published, time_text = parse_time(raw_time, now)
    content = ""
    if source.get("content_selector") and hasattr(node, "select_one"):
        c = node.select_one(source["content_selector"])
        if c is not None:
            content = c.get_text(" ", strip=True)[:500]
    if not content and hasattr(node, "get_text"):
        content = node.get_text(" ", strip=True)[:500]
    return RawItem(source_key=source["key"], source_name=source["name"], title=title, url=url,
                   content=content if content != title else "",
                   published_at=published, time_text=time_text)


# ---------------------------------------------------------------- 微博热搜 JSON 抓取
def _fetch_weibo_json(source: dict, session: requests.Session, now: datetime) -> FetchResult:
    """微博公开热搜接口：解析 realtime / band_list，构造 RawItem 后走财经关键词过滤。"""
    result = FetchResult(source_key=source["key"], source_name=source["name"], ok=False,
                         status="未开始")
    ua = HTTP["user_agent"]
    all_items: list[RawItem] = []
    used_url = ""
    for idx, url in enumerate(source["candidate_urls"]):
        allowed, reason = _robots_allows(session, source["homepage"], url, ua, source)
        if not allowed:
            result.status = reason
            continue
        try:
            resp = _get_with_proxy_fallback(session, url,
                                            headers={"User-Agent": ua, "Referer": "https://weibo.com/"},
                                            timeout=HTTP["timeout"])
            if resp.status_code in (403, 429, 418):
                result.status = f"HTTP {resp.status_code} 反爬限制，已降级"
                continue
            resp.raise_for_status()
            data = resp.json()
        except Exception as exc:
            result.status = f"请求失败：{type(exc).__name__}"
            continue
        if not data.get("ok"):
            continue
        # 从配置的 JSON 路径取出热搜列表
        records: list[dict] = []
        for path in source.get("json_paths", ["data.realtime"]):
            node: Any = data
            for key in path.split("."):
                node = node.get(key, {}) if isinstance(node, dict) else {}
            if isinstance(node, list):
                records.extend([x for x in node if isinstance(x, dict)])
        for d in records:
            word = (d.get("word") or d.get("name") or "").strip()
            if not word or len(word) < 4:
                continue
            note = (d.get("note") or d.get("label_name") or "").strip()
            title = f"{word}｜{note}" if note and note != word else word
            category = d.get("category") or ""
            all_items.append(RawItem(
                source_key=source["key"], source_name=source["name"],
                title=title[:160],
                url=f"https://s.weibo.com/weibo?q={quote(word)}",
                content=(f"微博热搜：{word}。{note}。" + (f" 分类：{category}" if category else ""))[:500],
                published_at=now, time_text="抓取时刻（热搜榜实时）",  # 热搜榜为实时榜单，无单条发布时间
            ))
        used_url = url
        if all_items:
            break
    result.ok = bool(all_items)
    result.used_url = used_url
    result.degraded = used_url != source["candidate_urls"][0]
    result.status = (f"成功（公开热搜接口），原始条目 {len(all_items)}" if all_items
                     else result.status or "公开接口无有效热搜数据")
    result.items = all_items
    return result


# ---------------------------------------------------------------- 华尔街见闻 7x24
def _fetch_wscn_live(source: dict, session: requests.Session, now: datetime) -> FetchResult:
    """读取华尔街见闻公开 7x24 快讯 API（A股频道 + 全球频道），覆盖过去 24 小时。"""
    result = FetchResult(source["key"], source["name"], False, "未开始")
    ua = HTTP["user_agent"]
    base_url = source["candidate_urls"][0]
    allowed, reason = _robots_allows(session, source["homepage"], base_url, ua, source)
    if not allowed:
        result.status = reason
        return result

    channels = source.get("channels") or ["a-stock-channel", "global-channel"]
    max_pages = int(source.get("max_pages_per_channel", 3))
    limit = int(source.get("page_limit", 50))
    cutoff = now - timedelta(hours=WINDOW_HOURS)

    seen_ids: set[str] = set()
    items: list[RawItem] = []
    pages_fetched = 0
    for ch in channels:
        cursor = ""
        for page in range(max_pages):
            params: dict[str, Any] = {"channel": ch, "limit": limit}
            if cursor:
                params["cursor"] = cursor
            try:
                resp = _get_with_proxy_fallback(
                    session, base_url, params=params, timeout=HTTP["timeout"],
                    headers={"User-Agent": ua, "Accept": "application/json"},
                )
                if resp.status_code in (403, 429, 418):
                    result.status = f"HTTP {resp.status_code} 反爬限制"
                    break
                resp.raise_for_status()
                payload = resp.json()
            except Exception as exc:
                result.status = f"请求失败：{type(exc).__name__}"
                break

            pages_fetched += 1
            data = payload.get("data") or {}
            raw_list = data.get("items") or []
            if not raw_list:
                break

            reached_cutoff = False
            for it in raw_list:
                iid = str(it.get("id") or "")
                body = (it.get("content_text") or "").strip()
                title = (it.get("title") or "").strip()
                if not title and body:
                    first_line = body.splitlines()[0].strip()
                    title = first_line[:100]
                if len(title) < 6:
                    continue

                pub: datetime | None = None
                dt_raw = it.get("display_time")
                if dt_raw is not None:
                    pub, _ = parse_time(str(dt_raw), now)
                if pub and pub < cutoff:
                    reached_cutoff = True
                    continue

                if iid and iid in seen_ids:
                    continue
                if iid:
                    seen_ids.add(iid)

                url = (it.get("uri") or "").strip() or (
                    f"https://wallstreetcn.com/livenews/{iid}" if iid else source["homepage"]
                )
                items.append(RawItem(
                    source_key=source["key"],
                    source_name=source["name"],
                    title=title[:200],
                    url=url,
                    content=(body or title)[:600],
                    published_at=pub,
                    time_text=str(dt_raw or ""),
                ))

            next_cursor = str(data.get("next_cursor") or "").strip()
            if reached_cutoff or not next_cursor:
                break
            time.sleep(HTTP["page_delay"])

    if items or pages_fetched > 0:
        result.ok = True
        result.used_url = base_url
        result.status = f"成功（公开 7x24 快讯，{len(channels)} 频道），原始条目 {len(items)}"
        result.items = items
    else:
        result.status = result.status or "失败：无有效快讯返回"
    return result


# ---------------------------------------------------------------- 东方财富 7x24 快讯
def _fetch_eastmoney_724(source: dict, session: requests.Session, now: datetime) -> FetchResult:
    """读取东方财富公开 7x24 快讯接口，覆盖过去 24 小时。"""
    result = FetchResult(source["key"], source["name"], False, "未开始")
    ua = HTTP["user_agent"]
    base_url = source["candidate_urls"][0]
    allowed, reason = _robots_allows(session, source["homepage"], base_url, ua, source)
    if not allowed:
        result.status = reason
        return result

    fast_col = str(source.get("fast_column", "102"))
    max_pages = int(source.get("max_pages", 4))
    page_size = int(source.get("page_size", 50))
    cutoff = now - timedelta(hours=WINDOW_HOURS)

    seen_codes: set[str] = set()
    items: list[RawItem] = []
    sort_end = ""
    pages_fetched = 0
    for _ in range(max_pages):
        params = {
            "client": "web",
            "biz": "web_724",
            "fastColumn": fast_col,
            "sortEnd": sort_end,
            "pageSize": page_size,
            "req_trace": str(int(time.time() * 1000)),
        }
        try:
            resp = _get_with_proxy_fallback(
                session, base_url, params=params, timeout=HTTP["timeout"],
                headers={"User-Agent": ua, "Accept": "application/json"},
            )
            if resp.status_code in (403, 429, 418):
                result.status = f"HTTP {resp.status_code} 反爬限制"
                break
            resp.raise_for_status()
            payload = resp.json()
        except Exception as exc:
            result.status = f"请求失败：{type(exc).__name__}"
            break

        pages_fetched += 1
        data = payload.get("data") or {}
        raw_list = data.get("fastNewsList") or []
        if not raw_list:
            break

        reached_cutoff = False
        last_sort = ""
        for it in raw_list:
            code = str(it.get("code") or "").strip()
            last_sort = str(it.get("sort") or last_sort)
            title = (it.get("title") or "").strip()
            summary = (it.get("summary") or "").strip()
            if not title and summary:
                title = summary[:100]
            if len(title) < 6:
                continue

            show_time = str(it.get("showTime") or "").strip()
            pub, _ = parse_time(show_time, now)
            if pub and pub < cutoff:
                reached_cutoff = True
                continue

            if code and code in seen_codes:
                continue
            if code:
                seen_codes.add(code)

            url = (it.get("url") or "").strip() or (
                f"https://finance.eastmoney.com/a/{code}.html" if code else source["homepage"]
            )
            items.append(RawItem(
                source_key=source["key"],
                source_name=source["name"],
                title=title[:200],
                url=url,
                content=(summary or title)[:600],
                published_at=pub,
                time_text=show_time,
            ))

        next_end = str(data.get("sortEnd") or last_sort or "").strip()
        if reached_cutoff or not next_end or next_end == sort_end:
            break
        sort_end = next_end
        time.sleep(HTTP["page_delay"])

    if items or pages_fetched > 0:
        result.ok = True
        result.used_url = base_url
        result.status = f"成功（公开 7x24 接口，翻 {pages_fetched} 页），原始条目 {len(items)}"
        result.items = items
    else:
        result.status = result.status or "失败：无有效快讯返回"
    return result


# ---------------------------------------------------------------- X 公开镜像接口（FxTwitter API v2）
def _fetch_fxtwitter_api(source: dict, session: requests.Session, now: datetime) -> FetchResult:
    """
    通过 FxTwitter 公开 API v2 读取 27 个财经账号的原创推文（真实 X 原帖）。
      - GET /2/profile/{handle}/statuses?count=N&since=<24h 起点>
      - 只保留 author 为该账号、非回复、且在 24 小时窗口内的原创内容；
        转推（author 为他人）自动排除，账号可信度按 X_ACCOUNTS 逐条标注。
      - 无凭证、不登录、不抓付费内容；接口不可用时如实降级，不伪造任何推文。
    """
    result = FetchResult(source["key"], source["name"], False, "未开始")
    ua = HTTP["user_agent"]
    headers = {"User-Agent": ua, "Accept": "application/json"}
    window_start = now - timedelta(hours=WINDOW_HOURS)
    since = int(window_start.timestamp())
    all_items: list[RawItem] = []
    ok_accounts = 0
    empty_accounts = 0
    failed_accounts = 0

    for acc in X_ACCOUNTS:
        handle = acc["username"]
        url = f"{FX_API['base']}/profile/{handle}/statuses"
        resp = None
        for attempt in range(FX_API["retries"] + 1):
            try:
                resp = _get_with_proxy_fallback(
                    session, url, timeout=FX_API["timeout"], headers=headers,
                    params={"count": FX_API["count"], "since": since},
                )
                # 上游偶发 404/429/5xx（同一账号隔几秒重试常恢复），限次重试，不暴力请求
                if resp.status_code in (404, 429, 500, 502, 503) and attempt < FX_API["retries"]:
                    time.sleep(HTTP["retry_backoff"] * (attempt + 1))
                    continue
                break
            except Exception:
                if attempt < FX_API["retries"]:
                    time.sleep(HTTP["retry_backoff"] * (attempt + 1))
        if resp is None:
            failed_accounts += 1
            continue
        if resp.status_code == 204:      # 接口明确表示窗口内无新帖
            empty_accounts += 1
            continue
        if resp.status_code != 200:
            failed_accounts += 1
            continue
        try:
            data = resp.json()
        except Exception:
            failed_accounts += 1
            continue
        if data.get("code") != 200 or not isinstance(data.get("results"), list):
            failed_accounts += 1
            continue
        ok_accounts += 1

        kept = 0
        for post in data["results"]:
            if not isinstance(post, dict):
                continue
            author = (post.get("author") or {}).get("screen_name", "")
            if author.lower() != handle.lower():   # 转推/他人回复，不算本人原创
                continue
            if post.get("replying_to"):            # 回复不算原创观点
                continue
            ts = post.get("created_timestamp")
            try:
                published = datetime.fromtimestamp(float(ts), TZ) if ts else parse_time(post.get("created_at"), now)[0]
            except (ValueError, TypeError, OSError, OverflowError):
                published = parse_time(post.get("created_at"), now)[0]
            if published is None or published < window_start:
                continue
            text = re.sub(r"\s+", " ", str(post.get("text") or "")).strip()
            if len(text) < 5:
                continue
            link = str(post.get("url") or f"https://x.com/{handle}/status/{post.get('id', '')}")
            all_items.append(RawItem(
                source_key=source["key"], source_name=source["name"],
                title=text[:200], url=link, content=text[:600],
                published_at=published, time_text=str(post.get("created_at") or ""),
                author=f"{acc['name']}（@{handle}）",
                author_reliability=float(acc["reliability"]),
            ))
            kept += 1
            if kept >= FX_API["per_account_cap"] or len(all_items) >= MAX_ITEMS_PER_SOURCE:
                break
        time.sleep(FX_API["request_delay"])

    result.items = all_items
    result.ok = bool(all_items)
    result.status = (
        f"成功（公开镜像 API，{ok_accounts} 个账号有响应，{len(all_items)} 条原创推文；"
        f"{empty_accounts} 个账号窗口内无新帖，{failed_accounts} 个账号失败/未命中）"
    )
    return result


# ---------------------------------------------------------------- X（Twitter）官方 API v2 抓取
def _load_x_bearer_token() -> tuple[str, str]:
    """
    读取 X API Bearer Token。优先级：环境变量 > 项目根目录凭证文件。
    返回 (token, 来源说明)；未配置返回 ("", 原因)，调用方据此明确降级，绝不伪造数据。
    """
    import os

    from config import BASE_DIR

    token = (os.environ.get(X_API["token_env"]) or "").strip()
    if token:
        return token, f"环境变量 {X_API['token_env']}"

    cred_path = Path(BASE_DIR) / X_API["credentials_file"]
    if cred_path.exists():
        try:
            data = json.loads(cred_path.read_text(encoding="utf-8"))
            token = str(data.get("bearer_token") or "").strip()
            if token:
                return token, f"凭证文件 {X_API['credentials_file']}"
        except Exception:
            pass
    return "", "未配置 X_BEARER_TOKEN / x_credentials.json"


def _fetch_x_api(source: dict, session: requests.Session, now: datetime) -> FetchResult:
    """
    X 官方 API v2 抓取 27 个财经账号的近期推文：
      1) GET /2/users/by?usernames=a,b,...  批量解析账号名 → id（可跨账号复用，省用户查询费）
      2) GET /2/users/{id}/tweets           逐账号拉最近 N 条原创推文
    风控与降级：
      - 无凭证：直接标注降级，不发起任何网络请求；
      - 402（额度耗尽）/ 403（无读权限）/ 429（限流）：立即停止，不重试、不刷接口；
      - 账号不存在或无推文：跳过该账号，不影响其余账号；
      - 每条推文带账号显示名与账号级可信度，供 processor 打分。
    """
    from config import X_ACCOUNTS

    result = FetchResult(source_key=source["key"], source_name=source["name"], ok=False,
                         status="未开始")
    token, token_src = _load_x_bearer_token()
    if not token:
        result.status = f"降级：{token_src}；X API 需付费 Bearer Token，本次跳过（不伪造数据）"
        return result

    headers = {"Authorization": f"Bearer {token}", "User-Agent": HTTP["user_agent"]}
    base = X_API["api_base"]
    accounts = [a for a in X_ACCOUNTS if a.get("username")]
    max_n = max(5, min(100, int(X_API["max_tweets_per_account"])))
    usernames = [a["username"] for a in accounts]
    result.used_url = f"{base}/2/users/by?usernames=..."

    # ---- 1) 批量解析 username → id ----
    id_by_name: dict[str, str] = {}
    try:
        # X API 单次最多 100 个 username，本清单 27 个可一次取完；仍按 50 分批留余量
        for start in range(0, len(usernames), 50):
            batch = usernames[start:start + 50]
            resp = session.get(
                f"{base}/users/by",
                params={"usernames": ",".join(batch)},
                headers=headers, timeout=HTTP["timeout"],
            )
            if resp.status_code == 402:
                result.status = "降级：X API 额度耗尽（HTTP 402 CreditsDepleted），请充值后重试"
                return result
            if resp.status_code == 403:
                result.status = "降级：X API Token 无读取权限（HTTP 403），请确认 app 已开通按量付费与读权限"
                return result
            if resp.status_code == 429:
                result.status = "降级：X API 触发限流（HTTP 429），已停止请求"
                return result
            resp.raise_for_status()
            payload = resp.json()
            for u in payload.get("data", []):
                if isinstance(u, dict) and u.get("username") and u.get("id"):
                    id_by_name[u["username"].lower()] = str(u["id"])
    except Exception as exc:
        result.status = f"降级：X API 账号解析失败（{type(exc).__name__}）；网络不可达时属预期"
        return result

    if not id_by_name:
        result.status = "降级：X API 未解析到任何账号 id（凭证或网络受限）"
        return result

    # ---- 2) 逐账号拉最近推文 ----
    all_items: list[RawItem] = []
    accounts_ok = 0
    for acc in accounts:
        uid = id_by_name.get(acc["username"].lower())
        if not uid:
            continue
        try:
            resp = session.get(
                f"{base}/users/{uid}/tweets",
                params={
                    "max_results": max_n,
                    "exclude": X_API["exclude"],
                    "tweet.fields": "created_at,text,public_metrics,lang",
                },
                headers=headers, timeout=HTTP["timeout"],
            )
            if resp.status_code in (402, 403, 429):
                result.status = (f"部分成功：X API 在拉取账号 {acc['username']} 时返回 "
                                 f"HTTP {resp.status_code}，已停止后续请求；已取得 {len(all_items)} 条")
                break
            resp.raise_for_status()
            tweets = (resp.json() or {}).get("data", [])
        except Exception:
            continue  # 单账号失败不影响其余账号

        got = 0
        for tw in tweets:
            if not isinstance(tw, dict):
                continue
            text = (tw.get("text") or "").strip()
            if len(text) < 8:
                continue  # 过短（纯表情/单图）无信息价值
            metrics = tw.get("public_metrics") or {}
            # 互动量作为正文补充，仅用于资金/关注度识别，不产生买卖建议
            likes = metrics.get("like_count", 0) or 0
            rts = metrics.get("retweet_count", 0) or 0
            extra = f" 互动：赞 {likes}、转 {rts}。" if (likes or rts) else ""
            published, time_text = parse_time(tw.get("created_at"), now)
            all_items.append(RawItem(
                source_key=source["key"], source_name=source["name"],
                title=text[:160],
                url=f"https://x.com/{acc['username']}/status/{tw.get('id', '')}",
                content=(text + extra)[:500],
                published_at=published, time_text=time_text,
                author=f"@{acc['username']}（{acc['name']}）",
                author_reliability=float(acc.get("reliability", 60)),
            ))
            got += 1
        if got:
            accounts_ok += 1
        time.sleep(X_API["request_delay"])

    result.ok = bool(all_items)
    result.degraded = accounts_ok < len(id_by_name)
    result.status = (
        f"成功（X API v2，凭证来自{token_src}；{accounts_ok}/{len(id_by_name)} 个账号有推文），"
        f"原始条目 {len(all_items)}" if all_items
        else "降级：凭证有效但未取到任何有效推文（可能账号近期无原创或全部过短）"
    )
    result.items = all_items
    return result


# ---------------------------------------------------------------- 海外官方 RSS 抓取
def _fetch_rss(source: dict, session: requests.Session, now: datetime) -> FetchResult:
    """
    抓取公开 RSS feed（美联储 / BEA / CNBC 等），标准库 xml.etree 解析，无需额外依赖。

    设计要点：
      - 仅访问配置中的公开 feed 地址，不登录、不翻页、不抓付费内容；
      - 使用 feed 自带的 pubDate / dc:date 精确时间，配合 24 小时窗口过滤；
      - 各 feed 独立抓取，某个失败只影响自身；时间缺失时诚实标注，不伪造；
      - 复用 RawItem，后续自动进入既有的英文财经过滤与打分链路。
    """
    import xml.etree.ElementTree as ET
    from email.utils import parsedate_to_datetime

    result = FetchResult(source["key"], source["name"], False, "未开始")
    ua = HTTP["user_agent"]
    items: list[RawItem] = []
    seen_urls: set[str] = set()
    timeout = RSS_API["timeout"]
    max_n = RSS_API["max_items_per_feed"]
    window_start = now - timedelta(hours=WINDOW_HOURS)

    for idx, url in enumerate(source["candidate_urls"]):
        try:
            if source.get("http2"):
                # CNBC CDN 必须 HTTP/2：用 curl/httpx 取原始字节，绕过仅支持 HTTP/1.1 的 requests
                raw = _fetch_http2_bytes(url, ua, timeout)
            else:
                resp = _get_with_proxy_fallback(session, url, timeout=timeout,
                                                headers={"User-Agent": ua,
                                                         "Accept": "application/rss+xml, application/xml, text/xml, */*"})
                raw = resp.content
            # 容错：部分 feed 声明的编码与正文不符，用解码后重编码兜底
            try:
                root = ET.fromstring(raw)
            except ET.ParseError:
                root = ET.fromstring(raw.decode("utf-8", errors="replace").encode("utf-8"))
        except Exception as exc:
            result.status = f"失败：{type(exc).__name__}"
            continue

        nodes = root.findall(".//item") or root.findall(
            ".//{http://www.w3.org/2005/Atom}entry")
        for node in nodes:
            title = (node.findtext("title") or
                     node.findtext("{http://www.w3.org/2005/Atom}title") or "").strip()
            link = (node.findtext("link") or "").strip()
            if not link:
                lnode = node.find("{http://www.w3.org/2005/Atom}link")
                link = (lnode.get("href") if lnode is not None else "") or source["homepage"]
            desc = (node.findtext("description") or
                    node.findtext("{http://www.w3.org/2005/Atom}summary") or "").strip()
            # 去掉正文里的 HTML 标签，只留纯文本
            desc = re.sub(r"<[^>]+>", " ", desc)
            desc = re.sub(r"\s+", " ", desc).strip()[:600]

            # 时间：优先 pubDate，其次 dc:date / Atom updated / published
            pub: datetime | None = None
            time_text = ""
            for tag in ("pubDate", "{http://purl.org/dc/elements/1.1/}date",
                        "{http://www.w3.org/2005/Atom}updated",
                        "{http://www.w3.org/2005/Atom}published"):
                tval = node.findtext(tag)
                if tval:
                    time_text = tval.strip()
                    try:
                        pub = parsedate_to_datetime(time_text)
                    except Exception:
                        try:
                            pub = datetime.fromisoformat(time_text.replace("Z", "+00:00"))
                        except Exception:
                            pub = None
                    if pub:
                        break
            if pub and pub.tzinfo is None:
                pub = pub.replace(tzinfo=TZ)
            if pub:
                pub = pub.astimezone(TZ)

            if len(title) < 6 or not link:
                continue
            if link in seen_urls:
                continue
            # 24 小时窗口：有明确时间且过期则跳过；时间缺失则保留并在真实性维度自然降权
            if pub and pub < window_start:
                continue
            seen_urls.add(link)
            items.append(RawItem(
                source_key=source["key"], source_name=source["name"],
                title=title[:200], url=link, content=desc,
                published_at=pub, time_text=time_text,
            ))
            if len(items) >= max_n:
                break

        result.ok = True
        result.used_url = url
        result.status = f"{'成功' if idx == 0 else f'降级成功（第 {idx+1} 个地址）'}，原始条目 {len(items)}"
        result.degraded = idx > 0
        result.items = items
        break  # 首个可用 feed 即成功，无需尝试后续候选

    if not result.ok:
        result.status = result.status or "失败：无可用 feed"
    return result


# ---------------------------------------------------------------- 单站点抓取
def fetch_source(source: dict, session: requests.Session) -> FetchResult:
    now = datetime.now(TZ)
    result = FetchResult(source_key=source["key"], source_name=source["name"], ok=False,
                         status="未开始")
    ua = HTTP["user_agent"]

    # 特殊抓取模式分派：分页接口 / JSON 热搜接口
    mode = source.get("fetch_mode")
    if mode == "paginate_post":
        return _fetch_guzhang_paginated(source, session, now)
    if mode == "wscn_live":
        return _fetch_wscn_live(source, session, now)
    if mode == "eastmoney_724":
        return _fetch_eastmoney_724(source, session, now)
    if mode == "json_api":
        return _fetch_weibo_json(source, session, now)
    if mode == "x_api":
        return _fetch_x_api(source, session, now)
    if mode == "fxtwitter_api":
        return _fetch_fxtwitter_api(source, session, now)
    if mode == "rss":
        return _fetch_rss(source, session, now)

    # 建立会话 Cookie（如雪球需要先访问首页），失败不阻断
    if source.get("bootstrap_url"):
        try:
            _get_with_proxy_fallback(session, source["bootstrap_url"], timeout=HTTP["timeout"],
                                     headers={"User-Agent": ua})
        except Exception:
            pass

    for idx, url in enumerate(source["candidate_urls"]):
        allowed, reason = _robots_allows(session, source["homepage"], url, ua, source)
        if not allowed:
            result.status = reason
            continue

        for attempt in range(HTTP["retries"] + 1):
            try:
                resp = _get_with_proxy_fallback(session, url, timeout=HTTP["timeout"], headers={
                    "User-Agent": ua,
                    "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
                    "Accept-Language": "zh-CN,zh;q=0.9",
                })
                if resp.status_code in (403, 429, 418):
                    result.status = f"HTTP {resp.status_code} 反爬限制，已降级"
                    break   # 不硬刚，直接换下一个候选 URL
                resp.raise_for_status()

                ctype = resp.headers.get("Content-Type", "")
                text = resp.text
                if "json" in ctype or text.lstrip().startswith(("{", "[")):
                    try:
                        parsed = resp.json()
                    except Exception:
                        parsed = None
                    if isinstance(parsed, (dict, list)):
                        items = _extract_from_json(parsed, source, now)
                    elif isinstance(parsed, str):
                        # 站点把 HTML 当作 JSON 字符串返回且 Content-Type 误标为 json：
                        # 取 JSON 解码后的字符串再按 HTML 信息流解析（鼓掌 724 即此情况）
                        items = _extract_from_html(parsed, source, url, now)
                    else:
                        items = _extract_from_html(text, source, url, now)
                else:
                    items = _extract_from_html(text, source, url, now)

                result.ok = True
                result.used_url = url
                result.degraded = idx > 0
                whitelist_note = (
                    "（公开信息流白名单）"
                    if source.get("key") in HTTP.get("robots_exempt", {}) else ""
                )
                result.status = (
                    ("成功" if idx == 0 else f"降级成功（第 {idx + 1} 个候选地址）")
                    + whitelist_note + f"，原始条目 {len(items)}"
                )
                result.items = items
                return result

            except requests.RequestException as exc:
                result.status = f"请求失败：{type(exc).__name__}"
                if attempt < HTTP["retries"]:
                    time.sleep(HTTP["retry_backoff"] * (attempt + 1))

    if not result.ok and not result.status.startswith("HTTP"):
        result.status = result.status or "全部候选地址均失败"
    return result


def _run_single_source(src: dict) -> FetchResult:
    """为单个站点构造独立 Session 并执行抓取（用于线程池并发）。"""
    from config import BASE_DIR

    session = requests.Session()
    # 指定源直连：绕开本机代理对部分站点的 SSL timeout / 502
    if src["key"] in HTTP.get("direct_connection_sources", []):
        session.trust_env = False
    # 可选：读取已登录 Cookie（如雪球热门接口），失败不影响降级流程
    cookie_file = src.get("cookie_file")
    if cookie_file:
        path = Path(BASE_DIR) / cookie_file
        if path.exists():
            try:
                cookies = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(cookies, dict):
                    cookies = [{"name": k, "value": v} for k, v in cookies.items()]
                for c in cookies:
                    session.cookies.set(c.get("name", ""), c.get("value", ""),
                                        domain=c.get("domain"))
            except Exception:
                pass
    try:
        return fetch_source(src, session)
    except Exception as exc:  # 兜底：任何站点异常都不能拖垮整批任务
        return FetchResult(src["key"], src["name"], False,
                           f"未预期异常：{type(exc).__name__}: {exc}")


def fetch_all(sources: list[dict] | None = None) -> list[FetchResult]:
    """按有界并发（默认 4 线程）抓取全部启用站点，每个站点独立 Session，按配置顺序返回。"""
    from config import SOURCES

    enabled_sources = [s for s in (sources or SOURCES) if s.get("enabled", True)]
    if not enabled_sources:
        return []
    workers = max(1, min(int(HTTP.get("max_workers", 4)), len(enabled_sources)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(_run_single_source, enabled_sources))
