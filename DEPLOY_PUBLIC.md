# 免费公网部署 & iPhone 桌面 App（PWA）上线指南

本项目已完成 **PWA（渐进式 Web 应用）** 改造，内置 `manifest.webmanifest`、iOS `180×180` 桌面图标、`sw.js` 离线兜底缓存，以及 **3 套零成本公网部署方案**（无需支付苹果开发者 99 美元/年费，也无需过 App Store 金融资讯审核）。

---

## 📱 iPhone 变身“类原生 App”（部署完公网 HTTPS 后只需 10 秒）
1. 用 **iPhone 自带 Safari 浏览器**打开你部署好的公网 HTTPS 地址；
2. 点击底部中间的 **分享按钮（方框向上箭头）** → 往下滑点 **「添加到主屏幕」**；
3. 桌面就会出现 **「盘前热点」** 图标，点击后**全屏无地址栏运行**，每 3 分钟自动静默刷新，地铁弱网时自动展示最近一次缓存快照。

---

## 🏆 方案 1（最推荐 · 永久免费、零信用卡、电脑关机也能看）：GitHub Actions + GitHub Pages
> 借鉴 `TrendRadar` / `daily_stock_analysis` 的成熟架构。交易时段每 5 分钟云端自动更新 `docs/api/live.json`，前端每 3 分钟自动拉取最新快照。

1. 在 GitHub 新建一个仓库（例如 `a-share-hotspot-briefing`），在本项目目录下推送代码：
   ```bash
   cd /Users/shen/WorkBuddy/2026-11-21-18-02-56/a_share_hotspot_briefing
   git init
   git add .
   git commit -m "init: live A-share hotspot cockpit + PWA"
   git branch -M main
   git remote add origin https://github.com/<你的用户名>/a-share-hotspot-briefing.git
   git push -u origin main
   ```
2. 进入 GitHub 仓库 → **Settings → Pages** → **Source** 选择 **`GitHub Actions`**。
3. 进入 **Actions → Publish Live A-Share Cockpit** → 点击 **Run workflow** 触发首次构建（约 1–2 分钟）。
4. 完成后即可通过 `https://<你的用户名>.github.io/a-share-hotspot-briefing/` 全球 7×24 免费访问！

---

## ☁️ 方案 2（免费云端动态 Python 后端 · 随时手机点“立即刷新”）：Hugging Face Spaces（Docker）
> 免费 2 vCPU / 16GB RAM、免绑信用卡，直接运行完整 `live_server.py`（支持 3 分钟后端定时刷新 + 手机手动点“立即刷新” + “全量深扫”）。

1. 登录 [huggingface.co/spaces](https://huggingface.co/spaces) → **Create new Space** → SDK 选 **Docker（Blank）** → Hardware 选免费 **CPU basic**。
2. 将本项目文件（含根目录 `Dockerfile`）推送到该 Space 仓库。
3. （可选私密保护）在 Space **Settings → Variables and secrets** 添加 `LIVE_ACCESS_TOKEN=你的口令`，即可启用访问密码。
4. 构建完成后直接访问分配的 `https://<用户名>-<space名>.hf.space/`（同样支持 iPhone Safari「添加到主屏幕」）。
5. 备选：也可以在 [render.com](https://render.com) 直接导入仓库识别 `render.yaml` 一键部署。

---

## ⚡ 方案 3（国内网络零海外限流 · 1 条命令把本机 18765 穿透到公网）：Cloudflare Tunnel
> 如果你本机 Mac 经常开机，国内直连东方财富/新浪/股涨吧速度最快（5 秒刷完且无海外 IP 限流）。

1. 安装免费工具：`brew install cloudflared`
2. 保持本机 `live_server.py` 运行，再开一个终端执行：
   ```bash
   cloudflared tunnel --url http://127.0.0.1:18765
   ```
3. 终端会立刻输出一个免费 HTTPS 公网域名 `https://xxxx.trycloudflare.com`，手机用 4G/5G 即可直接访问本机实时驾驶舱（如需加密码，启动前执行 `LIVE_ACCESS_TOKEN=你的口令 .venv/bin/python live_server.py`）。
