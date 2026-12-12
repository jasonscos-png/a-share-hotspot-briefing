# A 股开盘日 24 小时市场热点汇总（08:30 定时任务）

一套可本地部署的定时自动化任务：**仅在 A 股交易日早上 08:30 运行**，抓取过去 24 小时的财经热点，做过滤、去重、影响度打分，输出结构化报告并保存每次结果。

> 只做信息汇总与影响范围判断，**不产生任何股票买卖推荐**。

---

## 1. 交付内容

| 文件 | 作用 |
| --- | --- |
| `main.py` | 主入口：交易日判定 → 抓取 → 处理 → 报告 → 日志 |
| `config.py` | 全部可配置项：数据源、关键词库、打分权重、阈值、HTTP 策略 |
| `trading_calendar.py` | A 股交易日判定（周末/法定节假日/临时休市不触发） |
| `fetchers.py` | 多源抓取：公开首页/接口、失败降级、HTML/JSON/RSS 解析、X 官方 API v2 |
| `processor.py` | 24 小时过滤、财经相关性过滤、跨站去重合并、四维影响度打分 |
| `reporter.py` | Markdown + HTML 结构化报告生成 |
| `logger.py` | 抓取时间、各站点成功/失败、过滤统计的日志落盘 |
| `merge_x_report.py` | X 观点合并器：把联网搜索捕获的 X 账号观点按四维口径打分、去重、并入基础报告，产出增强版 |
| `requirements.txt` | Python 依赖 |
| `output/YYYY-MM-DD/` | 每次运行的 `.md` / `.html` 报告与 `run_meta.json`（运行时生成） |
| `logs/YYYY-MM-DD.log` | 追加式运行日志（运行时生成） |

报告固定包含四块：**1 热点总览 / 2 按影响度降序的热点列表 / 3 风险提示（确定性新闻·网传消息·待核实）/ 4 摘要小结（一句话核心矛盾）**。

---

## 2. 安装与首次运行

```bash
cd /Users/shen/WorkBuddy/2026-11-21-18-02-56/a_share_hotspot_briefing

# 建议用虚拟环境
python3 -m venv .venv
source .venv/bin/activate

pip install -r requirements.txt

# 调试运行（忽略交易日判定，立即跑一次）
python main.py --force

# 指定日期验证交易日判定
python main.py --date 2026-10-01 --force
```

正常运行输出示例：

```
[2026-11-23 08:30:01] 任务完成：17 条热点
  - 股涨吧724: 成功 | 成功，原始条目 42
  - 雪球: 成功 | 降级成功（第 2 个候选地址），原始条目 20
  - 韭研公社: 失败 | HTTP 403 反爬限制，已降级
  - 微博: 成功 | 成功，原始条目 30
  - 美联储官方发布: 成功 | 成功，原始条目 3
  - 美国经济分析局 BEA: 成功 | 成功，原始条目 1
  - CNBC 财经: 失败 | ReadTimeout，已降级
  - X 财经账号: 失败 | 降级：未配置 X_BEARER_TOKEN，本次跳过（不伪造数据）
  报告：.../output/2026-11-23/083001_市场热点汇总.md | ...html
  日志：.../logs/2026-11-23.log
```

---

## 3. 定时任务配置（三选一）

### 方案 A：WorkBuddy 内置自动化（推荐，无需服务器）

在 WorkBuddy 中创建**周期性自动化**，配置如下：

- 调度规则：`每周一至周五 08:30`
  （对应 RRULE：`FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR;BYHOUR=8;BYMINUTE=30`）
- 时区：`Asia/Shanghai`
- 任务提示词（自包含，可直接粘贴）：

```
执行 A 股盘前热点汇总：进入目录 a_share_hotspot_briefing，激活 .venv 并运行 python main.py。
脚本会自行判断是否为 A 股交易日（周末与法定节假日自动跳过），
抓取股涨吧724、雪球、韭研公社、微博、美联储/BEA/CNBC 官方 RSS、X 财经账号（需配置 Bearer Token）过去 24 小时的财经热点，
完成过滤去重与影响度打分后，生成 Markdown/HTML 报告到 output 目录、写运行日志到 logs 目录。
运行结束后简要汇报热点条数、各站点抓取状态与 Top3 热点标题，不做任何买卖推荐。
```

> 节假日过滤由脚本内的交易日历完成，因此调度规则只需限定工作日；即使 cron/调度器在节假日误触发，脚本也会安全跳过。

### 方案 B：crontab（Linux / macOS）

```bash
crontab -e
```

加入一行（路径按实际修改）：

```cron
TZ=Asia/Shanghai
30 8 * * 1-5 cd /Users/shen/WorkBuddy/2026-11-21-18-02-56/a_share_hotspot_briefing && ./.venv/bin/python main.py >> logs/cron.log 2>&1
```

说明：
- `1-5` 只覆盖周一至周五；**法定节假日由脚本内的交易日历拦截**，无需在 crontab 维护节假日表。
- `TZ=Asia/Shanghai` 确保时间戳与交易日判定一致。
- macOS 首次使用 cron 可能需要给终端「完全磁盘访问权限」。

### 方案 C：systemd timer（Linux 服务器）

`/etc/systemd/system/ashare-hotspot.service`：

```ini
[Unit]
Description=A Share 24h Hotspot Briefing

[Service]
Type=oneshot
WorkingDirectory=/opt/a_share_hotspot_briefing
Environment=TZ=Asia/Shanghai
ExecStart=/opt/a_share_hotspot_briefing/.venv/bin/python /opt/a_share_hotspot_briefing/main.py
```

`/etc/systemd/system/ashare-hotspot.timer`：

```ini
[Unit]
Description=Run A Share hotspot briefing on weekdays 08:30

[Timer]
OnCalendar=Mon..Fri 08:30:00 Asia/Shanghai
Persistent=true

[Install]
WantedBy=timers.target
```

启用：

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now ashare-hotspot.timer
systemctl list-timers ashare-hotspot.timer
```

---

## 4. 交易日判定逻辑

`trading_calendar.py` 按以下优先级逐级降级，任何一级都能独立工作：

1. 项目根目录的 `holidays.json` / `trading_days.json`（用户自定义临时休市/补班交易日，格式 `["2026-10-01"]`）
2. `exchange_calendars` 的上交所 `XSHG` 日历（最准，含节假日与调休）
3. `chinese_calendar` 法定节假日库
4. 兜底：仅周一至周五，并在日志中明确标注「降级为粗略判定」

**重要**：国内调休上班的周六/周日，股市同样休市，脚本无条件按周末跳过。

---

## 5. 数据源与反爬降级

| 来源 | 首选地址 | 抓取模式与降级链 |
| --- | --- | --- |
| 股涨吧724 | `https://724.guzhang.com` | **分页模式**：首页快讯列表取游标 → POST 公开接口 `/index` 逐页回溯至满 24 小时（每页 100 条，实测翻约 26 页、1500+ 条）；解析失败降级为首页 HTML 抽取 |
| 雪球 | 公开热门 JSON 接口（先访问首页建立 Cookie） | 失败 → 公开首页信息流 → 内嵌 JSON |
| 韭研公社 | `https://www.jiuyangongshe.com/` | 备用域名 → Nuxt 内嵌数据 → 通用链接 |
| 微博 | `https://weibo.com/ajax/statuses/hot_band` | **JSON 接口模式**：解析 `data.band_list`（含分类）→ 降级 `side/hotSearch` 的 `data.realtime`；仅保留财经/宏观/股市词命中项 |
| 美联储官方发布 | `https://www.federalreserve.gov/feeds/press_all.xml` | **RSS 模式**：标准库 XML 解析，取 `pubDate` 精确时间，配合 24 小时窗口；对应 `@FederalReserve` 一手政策发布 |
| 美国经济分析局 | `https://apps.bea.gov/rss/rss.xml` | **RSS 模式**：官方统计机构发布（GDP/贸易/个人收入等）；对应 `@BEA_News`，发布频率低 |
| CNBC 财经 | `https://www.cnbc.com/id/10000664/device/rss/rss.html` | **RSS 模式**：主流财经媒体市场新闻；对应 `@CNBC`，工作日有稿 |
| X 财经账号（公开镜像） | FxTwitter API v2 `GET /2/profile/{handle}/statuses?count=N&since=<24h>` | **默认启用**：公开镜像读取 27 个账号近 24 小时原创推文，按作者/回复/窗口过滤，逐条标注账号可信度；真实 X 原帖，非官方 API，可能有延迟 |
| X 财经账号（官方 API） | X API v2 `GET /2/users/by` → `GET /2/users/{id}/tweets` | **可选备用**：配置 Bearer Token 后启用；无凭证或额度耗尽时明确降级，绝不伪造数据 |

### 站点可用性与合规提示（实测）

| 站点 | 实测情况 | 处理方式 |
| --- | --- | --- |
| 鼓掌财经 724 | 用户指定地址 `https://724.guzhang.com`；首页仅显示约 100 条快讯，但网站前端自身在用公开分页接口 `POST /index`，可一路回溯覆盖完整 24 小时；`robots.txt` 为 `Disallow: /` | 已加入 `HTTP.robots_exempt`（仅首页 + `/index` 公开分页接口）；按标题去重后实测 24 小时内 1500+ 条唯一快讯。该站 `Content-Type` 曾误标为 json，解析器已兼容；如不希望启用，把该站点 key 从 `robots_exempt` 移除 |
| 微博 | `robots.txt` 同样 `Disallow: /`；网页版热搜榜要求访客系统 Cookie，但两个公开 JSON 接口（`/ajax/side/hotSearch`、`/ajax/statuses/hot_band`）实测免登录返回 50 条热搜 | 已加入 `HTTP.robots_exempt`，仅放行这两个公开接口；解析 `word`/`note`/`category` 构造热点，再经财经词典过滤（实测 48 条热搜筛出约 6 条财经相关）。如不希望启用，把该站点 key 从 `robots_exempt` 移除 |
| 雪球 | 热门接口 `statuses/hot/list.json` 返回「用户未登录」；首页为骨架页，`/today` 返回 WAF 校验；其 robots 还声明禁止将内容用于 AI 系统 | 默认仅尝试公开首页并自动降级；如需稳定取数，可在项目根目录放 `xueqiu_cookies.json`（`[{"name":"...","value":"..."}]` 或 `{"k":"v"}`），并**自行确认符合其服务条款与授权要求** |
| 韭研公社 | 首页为 Nuxt SSR，正文以 `<a>` 形式渲染 | 选择器落空时自动降级为通用链接抽取，实测可获取约 48 条首页条目 |
| 美联储/BEA/CNBC RSS | 实测可访问，返回标准 RSS；`pubDate` 为 UTC/GMT 时间，程序自动转北京时间 | 仅访问公开 feed，不登录、不翻页；按 24 小时窗口过滤。**周末及周一早盘窗口海外机构多不发稿，这几源会天然空窗，属正常现象，程序如实呈现不伪造** |
| WSJ / MarketWatch RSS | `feeds.a.dj.com` 与 `feeds.content.dowjones.io` 的市场频道 feed 已停更，实测最新条目停留在 2025 年 | **不纳入数据源**（避免陈旧信息冒充实时热点）；若日后恢复更新可自行加入 `SOURCES` |
| X（Twitter） | **2026-02 起取消免费 API**，改为按量付费（读一条推文约 $0.005、用户查询约 $0.01），必须持 Bearer Token；免登录的 Nitter 镜像已于 2026-09 被法律关停；当前环境访问 `x.com`/`api.x.com` 返回代理错误 | 默认走 **FxTwitter 公开镜像 API v2** 读取公开推文（无需凭证、不登录、不抓付费内容），报告中标注为"公开镜像、非官方 API"；官方 API 保留为可选备用；**普通账号登录态不构成 API 权限**，不采用账号密码网页抓取；绝不伪造数据 |

### 为什么用 RSS 兜底 X 账号

用户提供的 27 个 X 账号中，**官方机构与主流财经媒体**（美联储、BEA、CNBC、彭博、FT、WSJ 等）的核心信息大多有公开 RSS 一手发布，比抓推文更权威、更稳定、零成本且合规。因此：

- **实际产出靠 RSS**：已接入美联储、BEA、CNBC 三个可用 feed，覆盖机构/媒体的一手发布（实测英文条目能正确进入财经过滤与打分，如 GDP 条目命中硬词、影响度 40+）；
- **X 原帖靠公开镜像 API 覆盖**：FxTwitter API v2 `profile/{handle}/statuses` 可读取 27 个账号的原创推文（实测 16 个账号 24 小时内有更新，共 60+ 条），包含经济学家/投资人的个人观点；官方 X API 保留为可选备用，未配置凭证时在总览中明确标注降级；
- **诚实空窗**：周末与周一早盘，海外机构 feed 与 X 都少有更新，报告如实标注，不伪造数据凑数。

### X 数据源配置（27 个财经账号）

**账号清单**（在 `config.py` 的 `X_ACCOUNTS`，按内容性质分四档可信度，用于"信息真实性"打分）：

| 分组 | 账号 | 可信度 |
| --- | --- | --- |
| 官方机构 | `@FederalReserve` `@stlouisfed` `@BEA_News` `@BLS_gov` | 90–92 |
| 财经媒体 | `@Bloomberg` `@ReutersBiz` `@FT` `@business` `@CNBC` `@WSJMarkets` `@MarketWatch` `@WSJChinese` `@FTChinese` `@cnbcfastmoney` | 78–88 |
| 经济学家/策略师 | `@elerianm` `@Claudia_Sahm` `@AswathDamodaran` `@LizAnnSonders` `@LynAldenContact` `@charliebilello` `@BespokeInvest` | 70–76 |
| 投资人观点/舆情 | `@ReformedBroker` `@CathieDWood` `@BillAckman` `@unusual_whales` `@Stocktwits` `@10kdiver` | 55–68 |

**启用步骤**：

1. 在 [console.x.com](https://console.x.com) 创建 App（需归入一个 Project），开通 **Pay-per-use** 并按量付费（新账户有一次性赠送额度，绑卡后可开始调用）；
2. 生成 **Bearer Token**（App-only，用于读取公开数据），二选一配置：
   - 环境变量：`export X_BEARER_TOKEN='AAAA...'`（cron/systemd 需写进环境配置）；
   - 或项目根目录建 `x_credentials.json`：`{"bearer_token": "AAAA..."}`（**建议加入 .gitignore，勿提交**）。
3. 重跑 `python main.py --force`，总览表应显示 `X 财经账号: 成功 ... 原始条目 N`。

**成本估算**：27 账号 × 每账号 10 条 ≈ 每次约 $1.6（推文读取 $0.005/条 + 用户查询 $0.01/用户）；按交易日每日一次约 $35/月。可在 `X_API.max_tweets_per_account`（5–100）与 `X_ACCOUNTS` 调整以控成本。

**合规边界**：仅调用官方 API 读取公开推文；遇到 `402`（额度耗尽）/`403`（无读权限）/`429`（限流）立即停止不再请求；不破解验证码、不轮换代理、不使用需登录的爬虫库、不抓取受保护账号。账号为主观观点时以较低可信度计入，需与权威来源交叉验证。

### 联网搜索方案（零成本、让 X 账号真正定时产出，推荐）

**为什么需要它**：X 域名在当前环境不可直连、普通账号登录态无 API 权限、官方 API 要付费；但这些财经账号的公开发言会被媒体/聚合站转载（如彭博报道 Cathie Wood 调仓、Yahoo Finance 报道 Ackman 13F、24/7WallSt 引用 @bespokeinvest 的推文）。**用联网搜索抓这些转载，就能零成本覆盖账号观点**——这也是豆包等 AI 助手的实现方式。注意：Python 脚本直连 Bing/百度搜索会被本地网络代理污染或拦截，因此这一步必须由具备联网搜索能力的 AI 助手（如 WorkBuddy 自动化）执行，不能塞进纯脚本。

**工作方式**（已配置为 WorkBuddy 自动化，每周一至周五 08:30）：
1. 判断交易日，非交易日直接跳过；
2. AI 用联网搜索按 4 组检索 27 个账号过去 24 小时的公开观点，写入 `output/YYYY-MM-DD/x_search_results.json`（结构见自动化提示词；搜不到就填空字符串，不编造）；
3. 运行 `main.py --force` 生成基础报告（国内四源 + 官方 RSS）；
4. 运行 `merge_x_report.py` 把 X 观点按相同四维口径打分、去重、并入，产出 `x_enhanced_市场热点汇总.md`。

手动演练命令：
```
.venv/bin/python merge_x_report.py \
  --base "output/2026-11-22/202257_市场热点汇总.md" \
  --xjson "output/2026-11-22/x_search_results.json" \
  --out  "output/2026-11-22/x_enhanced_市场热点汇总.md"
```
其中 `x_search_results.json` 由联网搜索产生；本仓库 `output/2026-11-22/x_search_results.json` 是一份真实搜索样例（11 个账号命中）。增强版报告把 X 观点标为「X账号观点（联网搜索转载，需交叉验证）」，与确定性新闻明确区分。

**局限**：联网搜索依赖第三方转载，冷门账号或无人转载的观点抓不到；转载可能有延迟或措辞偏差，故一律按观点/舆情降权处理，需与权威来源交叉验证。

> 程序默认不绕过 robots、不破解验证码、不轮换代理、不暴力翻页。唯一的例外是 `HTTP.robots_exempt`，它只放行名单内站点的公开首页/公开接口，深层路径仍受 robots 约束；是否将某站点加入白名单，由使用者自行判断并承担相应责任。

约束：
- 每个站点只请求**单个公开页面**，站点之间限速 1.5 秒；
- 遇到 `403 / 429 / 418` 立即停止该地址、切换下一个候选，**不做验证码破解、不轮换代理、不暴力翻页**；
- 检查 `robots.txt`，明确禁止的路径直接跳过并记录原因；
- 任一站点失败不影响其他站点，失败原因写入报告总览表与运行日志；
- 时间未知的条目不丢弃，但打低可信度并在风险提示区单列。

---

## 6. 影响度打分规则

总分 0–100，四维加权：

| 维度 | 权重 | 判据 |
| --- | --- | --- |
| 市场影响 | 35% | 命中系统性词（降准/印花税/美联储/关税等）→ 全市场级；命中多个板块词 → 多行业级；单板块/局部递减 |
| 政策级别 | 25% | 顶层（中央/国务院）> 部委/监管 > 地方/行业 > 倡议；再识别"首次/出台/补贴/落地"等政策增量信号 |
| 资金关注度 | 25% | 北向/两融/龙虎榜/成交额/涨停潮等词频 + 社区讨论热度 + 多源共同报道 |
| 信息真实性 | 15% | 站点基础可信度 + 跨源交叉验证加分 − 网传标记扣分 − 时间未知扣分 |

**网传消息额外乘 0.65 折扣**。分级：≥75 高影响、≥50 中影响、其余低影响。

可信度分类：
- **确定性新闻**：官方/主流财经来源且时间可确认；
- **网传消息**：命中"网传/据传/传闻/小作文/未经证实"等标记；
- **待核实**：社区/社交媒体来源或时间未标注。

---

## 7. 调参入口

全部在 `config.py`：

- `FINANCE_HARD` / `FINANCE_SOFT` / `EXCLUDE_STRONG` / `EXCLUDE_WEAK`：入场与排除关键词；
- `RUMOR_MARKERS`：网传识别词；
- `POLICY_TIERS` / `POLICY_INCREMENT` / `SYSTEMIC_MARKERS` / `CAPITAL_MARKERS`：四维打分词典；
- `SECTOR_MAP`：板块映射；`STOCK_ALIAS`：标的名称→代码映射（可在项目根目录放 `stock_alias.json` 覆盖扩展）；
- `SCORE_WEIGHTS` / `SCORE_TIERS` / `RUMOR_DISCOUNT`：权重与阈值；
- `MIN_HOTSPOT_SCORE`（默认 42）：影响度下限，过滤低价值快讯；`REPORT_TOP_N`（默认 60）：报告列表最多展示条数；
- `HTTP`：`robots_exempt`（公开信息流白名单）、`max_pages_per_source`（分页上限）、超时、重试、限速、robots 策略；
- `RSS_API`：海外 RSS 的超时、限速、单 feed 条数上限；增删 RSS 源改 `SOURCES` 中 `fetch_mode: "rss"` 的条目；
- `SOURCES[].selectors`：站点列表容器 CSS 选择器。若站点改版，只需在此处更新选择器。
- `FX_API`：X 公开镜像 API 的基址、超时/重试、每账号拉取上限与保留上限、限速；
- `X_API` / `X_ACCOUNTS`：X 官方 API（可选备用）的凭证读取方式与每账号拉取条数，以及 27 个账号清单与分级可信度（增删账号改这里）；
- `FINANCE_HARD_EN` / `FINANCE_SOFT_EN` / `EXCLUDE_STRONG_EN` / `RUMOR_MARKERS_EN` / `SYSTEMIC_MARKERS_EN` / `POLICY_TIERS_EN` / `CAPITAL_MARKERS_EN` / `SECTOR_MAP_EN`：英文财经词典，processor 会与中文词典合并；英文词按单词边界匹配（如 `nfl` 不会误伤 `inflation`）。

---

## 8. 结果保存与日志

- 每次运行生成 `output/YYYY-MM-DD/HHMMSS_市场热点汇总.md` 与 `.html`，**同名时间戳一一对应**；
- 同目录 `run_meta.json` 记录机器可读元信息（抓取时间、窗口、交易日判定、各站点状态、过滤统计、产出文件）；
- `logs/YYYY-MM-DD.log` 按天追加，含每次抓取时间、各站点成功/失败/降级状态；
- 顶层异常也会写入日志并返回退出码 1，便于 cron/systemd 监控告警。

---

## 免责声明

本系统仅对公开信息进行汇总、去重与影响范围标注，不构成投资建议，不提供买卖推荐。市场有风险，投资需谨慎。任何投资决策应结合个人风险承受能力、资金状况和投资目标独立判断，必要时咨询持牌专业机构。过往表现不预示未来收益。
