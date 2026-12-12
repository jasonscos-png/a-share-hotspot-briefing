# -*- coding: utf-8 -*-
"""
全局配置文件
============
所有可调参数集中在这里，便于按实际站点结构 / 个人偏好调整而无需改动业务代码。
注意：本文件只包含规则与词典，不包含任何行情或事件数据（数据全部在运行时抓取）。
"""
from pathlib import Path
from zoneinfo import ZoneInfo

# ---------------------------------------------------------------- 基础路径与时区
BASE_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = BASE_DIR / "output"      # 每次运行的报告落盘目录
LOG_DIR = BASE_DIR / "logs"           # 运行日志目录
TZ = ZoneInfo("Asia/Shanghai")        # 全部时间统一按北京时间处理

WINDOW_HOURS = 24                     # 只抓取过去 24 小时内产生的信息
MAX_ITEMS_PER_SOURCE = 60             # 单站点最多保留条目，避免 feeds 过大
RUMOR_DISCOUNT = 0.65                 # 命中"网传/传闻"关键词时的总分折扣系数

# ---------------------------------------------------------------- HTTP 抓取策略
# 反爬降级原则：只请求公开首页/公开接口，单页单次，限速，不破解验证码、不轮换代理暴力抓取。
HTTP = {
    "user_agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "timeout": 12,                    # 单次请求超时（秒）
    "retries": 1,                     # 失败后最多重试 1 次，指数退避
    "retry_backoff": 2,               # 退避基数（秒）
    "delay_between_sources": 1.5,     # 站点之间限速（秒）
    # 默认严格尊重 robots.txt。
    # robots_exempt 是精细例外：名单内站点仅放行"公开信息流"所需的明确 URL 前缀
    # （首页 + 网站自身前端在用的公开分页/热搜接口），不访问无关深层页面、不破解验证码、
    # 不轮换代理暴力抓取。需要新增站点时把它的 URL 前缀加进来即可，其余仍严格按 robots。
    "respect_robots": True,
    "robots_exempt": {
        "guzhang724": ["https://724.guzhang.com"],           # 首页 + 公开分页接口 /index
        "wallstreetcn": ["https://api-one-wscn.awtmt.com/apiv1/content/lives"],  # 公开 7x24 快讯 API
        "eastmoney724": ["https://np-listapi.eastmoney.com/comm/web/getFastNewsList"],  # 公开 7x24 快讯 API
        "weibo": ["https://weibo.com/ajax/side/hotSearch",   # 公开热搜接口
                  "https://weibo.com/ajax/statuses/hot_band"],
        "cnbc_rss": ["https://www.cnbc.com/id/10000664/device/rss/rss.html"],  # 公开 RSS feed
    },
    "page_delay": 0.3,                # 分页之间的限速（秒）
    "max_pages_per_source": 26,       # 单站点最多翻页数（股涨 24 小时约需 15-22 页 × 100 条）
    "max_workers": 4,                 # 多站点有界并发抓数（同站点内仍保持串行限速）
    # 本机/沙箱环境代理对部分站点会间歇性 SSL timeout 或 502（实测 cnbc.com 走代理超时、
    # 直连约 1 秒）。这里只列出明确直连更稳的源；fetchers 另有"代理失败后直连重试一次"兜底。
    "direct_connection_sources": ["cnbc_rss"],
}

# ---------------------------------------------------------------- X（Twitter）数据源
# 现实约束（2026 年）：X 已于 2026-02 取消免费 API，改为按量付费（读一条推文约 $0.005、
# 用户查询约 $0.01），必须持有 Bearer Token；免登录的 Nitter 镜像已于 2026-09 被法律关停。
# 因此本源设计为"凭证驱动 + 无凭证明确降级"：绝不绕过登录墙、不用爬虫库、不伪造数据。
#
# 凭证二选一（优先级：环境变量 > 凭证文件）：
#   1) 环境变量 X_BEARER_TOKEN
#   2) 项目根目录 x_credentials.json，格式 {"bearer_token": "AAAA..."}（已加入 .gitignore 建议）
# 未配置时本源在报告中明确标注"未配置凭证，已跳过"，不影响其他站点。
X_API = {
    "api_base": "https://api.x.com/2",
    "token_env": "X_BEARER_TOKEN",
    "credentials_file": "x_credentials.json",
    "max_tweets_per_account": 10,     # 每账号拉取条数（API 允许 5~100）；27 账号 × 10 ≈ $1.6/次
    "exclude": "retweets,replies",    # 排除转推与回复，只看原创观点/新闻
    "request_delay": 0.2,             # 账号之间的限速（秒），避免触发 429
}

# 27 个账号按内容性质分四档可信度（0-100），用于"信息真实性"维度打分：
#   官方机构（央行/统计局）> 主流财经媒体 > 专业分析师/学者 > 数据与舆情账号
X_ACCOUNTS = [
    # ① 官方机构：一手政策/数据发布，可信度最高
    {"username": "FederalReserve", "name": "美联储官方", "group": "官方机构", "reliability": 92},
    {"username": "stlouisfed", "name": "圣路易斯联储", "group": "官方机构", "reliability": 90},
    {"username": "BEA_News", "name": "美国经济分析局", "group": "官方机构", "reliability": 90},
    {"username": "BLS_gov", "name": "美国劳工统计局", "group": "官方机构", "reliability": 90},
    # ② 主流财经媒体：新闻属性强，需交叉验证但来源可靠
    {"username": "Bloomberg", "name": "彭博社", "group": "财经媒体", "reliability": 88},
    {"username": "ReutersBiz", "name": "路透商业", "group": "财经媒体", "reliability": 88},
    {"username": "FT", "name": "金融时报", "group": "财经媒体", "reliability": 86},
    {"username": "business", "name": "彭博商业周刊", "group": "财经媒体", "reliability": 84},
    {"username": "CNBC", "name": "CNBC", "group": "财经媒体", "reliability": 84},
    {"username": "WSJMarkets", "name": "华尔街日报市场", "group": "财经媒体", "reliability": 84},
    {"username": "MarketWatch", "name": "MarketWatch", "group": "财经媒体", "reliability": 82},
    {"username": "WSJChinese", "name": "华尔街日报中文", "group": "财经媒体", "reliability": 82},
    {"username": "FTChinese", "name": "金融时报中文", "group": "财经媒体", "reliability": 82},
    {"username": "cnbcfastmoney", "name": "CNBC 快财经", "group": "财经媒体", "reliability": 78},
    # ③ 经济学家 / 策略师：专业但为主观观点，需交叉验证
    {"username": "elerianm", "name": "Mohamed El-Erian", "group": "经济学家", "reliability": 76},
    {"username": "Claudia_Sahm", "name": "Claudia Sahm", "group": "经济学家", "reliability": 76},
    {"username": "AswathDamodaran", "name": "Aswath Damodaran", "group": "经济学家", "reliability": 76},
    {"username": "LizAnnSonders", "name": "Liz Ann Sonders", "group": "策略师", "reliability": 74},
    {"username": "LynAldenContact", "name": "Lyn Alden", "group": "策略师", "reliability": 72},
    {"username": "charliebilello", "name": "Charlie Bilello", "group": "策略师", "reliability": 72},
    {"username": "BespokeInvest", "name": "Bespoke Investment", "group": "策略师", "reliability": 70},
    {"username": "ReformedBroker", "name": "Josh Brown", "group": "财经评论", "reliability": 68},
    {"username": "CathieDWood", "name": "Cathie Wood", "group": "投资人观点", "reliability": 66},
    {"username": "BillAckman", "name": "Bill Ackman", "group": "投资人观点", "reliability": 64},
    # ④ 数据 / 舆情账号：资金流与市场情绪，网传高发，默认降权
    {"username": "unusual_whales", "name": "Unusual Whales", "group": "资金流数据", "reliability": 62},
    {"username": "Stocktwits", "name": "Stocktwits", "group": "市场情绪", "reliability": 55},
    {"username": "10kdiver", "name": "10kdiver", "group": "市场情绪", "reliability": 55},
]

# ---------------------------------------------------------------- X 公开镜像接口（FxTwitter API v2）
# 背景：X 官方 API 已全面付费，且 x.com 域名在本环境不可直连。FxTwitter/FxEmbed 提供公开的
# API v2 端点 GET /2/profile/{handle}/statuses，可读取账号原创推文（含作者/时间/原文/链接），
# 无需凭证。它是第三方公开镜像，不是官方 API，可能存在延迟；报告中需如实标注来源。
FX_API = {
    "base": "https://api.fxtwitter.com/2",
    "timeout": 15,                # 单次请求超时（秒）
    "retries": 2,                 # 失败重试次数
    "count": 40,                  # 每账号拉取条数（上限 100）
    "per_account_cap": 10,        # 过滤后每账号最多保留原创条数
    "request_delay": 0.25,        # 账号之间限速（秒），27 账号约 7 秒
}

# ---------------------------------------------------------------- 海外官方 RSS 配置
# 背景：用户提供的 27 个 X 账号中，官方机构与主流媒体的信息大多有公开 RSS 一手发布，
# 且比推文更权威、更稳定。当前环境 X 全域名不可达、普通账号无 API 权限，故用 RSS 兜底
# 覆盖这部分信息。RSS 仅取公开 feed，不登录、不抓取付费内容，符合合规边界。
# 实测（2026-11-22）：美联储/BEA/CNBC 可用；WSJ、MarketWatch 市场频道 feed 已停更（2025 年），
# 故不纳入。周末/周一早盘窗口海外机构多不发稿，属正常空窗，程序如实呈现不伪造。
RSS_API = {
    "timeout": 18,                # 海外站点较慢，超时放宽到 18 秒
    "request_delay": 0.6,         # feed 之间的限速（秒）
    "max_items_per_feed": 40,     # 单个 feed 最多保留条数（足够覆盖 24 小时）
}

# ---------------------------------------------------------------- 数据源定义
# candidate_urls 按优先级排列：第一个失败自动降级到下一个（公开首页信息流）。
# bootstrap_url：先访问一次建立会话 Cookie（雪球等站点需要），失败不影响后续尝试。
SOURCES = [
    {
        "key": "guzhang724",
        "name": "股涨吧724",
        "homepage": "https://724.guzhang.com",
        "candidate_urls": ["https://724.guzhang.com"],
        "bootstrap_url": None,
        # 分页模式：首页解析出游标后，POST 公开接口 /index 逐页回溯，直到覆盖 24 小时
        "fetch_mode": "paginate_post",
        "page_endpoint": "https://724.guzhang.com/index",
        "selectors": [".recent-news-item", ".news-list li", ".list-item", ".news-item", "article"],
        "time_selector": ".ptime",       # 该站点时间节点为 Unix 秒级时间戳
        "content_selector": ".news-content",  # 正文节点，避开"复制/分享"按钮噪声
        "reliability": 72,            # 站点基础可信度（0-100），用于真实性打分
        "kind": "财经快讯站",
        "enabled": True,
        "note": "robots 声明 Disallow /，已加入 robots_exempt；通过首页+公开分页接口覆盖完整 24 小时",
    },
    {
        "key": "wallstreetcn",
        "name": "华尔街见闻 7x24",
        "homepage": "https://wallstreetcn.com/live/global",
        "candidate_urls": ["https://api-one-wscn.awtmt.com/apiv1/content/lives"],
        "bootstrap_url": None,
        "fetch_mode": "wscn_live",
        "channels": ["a-stock-channel", "global-channel"],
        "max_pages_per_channel": 3,
        "page_limit": 50,
        "reliability": 80,            # 主流财经快讯，覆盖 A 股与全球宏观
        "kind": "财经快讯站",
        "enabled": True,
        "note": "公开 7x24 快讯 API（A股频道 + 全球频道），时效性与宏观覆盖强",
    },
    {
        "key": "eastmoney724",
        "name": "东方财富 7x24 快讯",
        "homepage": "https://kuaixun.eastmoney.com/",
        "candidate_urls": ["https://np-listapi.eastmoney.com/comm/web/getFastNewsList"],
        "bootstrap_url": None,
        "fetch_mode": "eastmoney_724",
        "fast_column": "102",
        "max_pages": 4,
        "page_size": 50,
        "reliability": 78,            # 主流国内财经门户快讯
        "kind": "财经快讯站",
        "enabled": True,
        "note": "公开 7x24 快讯接口，覆盖 A 股盘面异动、政策与上市公司快讯",
    },
    {
        "key": "xueqiu",
        "name": "雪球",
        "homepage": "https://xueqiu.com/",
        "candidate_urls": [
            "https://xueqiu.com/statuses/hot/list.json",  # 公开热门接口（可能需 Cookie，失败即降级）
            "https://xueqiu.com/",                        # 降级：公开首页信息流
        ],
        "bootstrap_url": "https://xueqiu.com/",
        "selectors": [".status__content", ".timeline__item", ".feed-item", "article"],
        "cookie_file": "xueqiu_cookies.json",   # 可选：已登录会话的 Cookie（requests 格式 JSON 列表）
        "reliability": 58,            # 投资者社区观点为主，需与其他来源交叉验证
        "kind": "投资者社区",
        "enabled": True,
        "note": "热门接口需登录；未配置 Cookie 时自动降级到公开首页（内容较少），请自行确认符合其服务条款",
    },
    {
        "key": "jiuyangongshe",
        "name": "韭研公社",
        "homepage": "https://www.jiuyangongshe.com/",
        "candidate_urls": [
            "https://www.jiuyangongshe.com/",
            "https://jiuyangongshe.com/",
        ],
        "bootstrap_url": None,
        "selectors": [".article-item", ".post-item", ".feed-item", "article"],
        "reliability": 58,            # 研究观点/舆情，非一手来源
        "kind": "投资者研究社区",
        "enabled": True,
        "note": "首页为 SSR 页面，选择器全部落空时自动降级为通用链接抽取",
    },
    {
        "key": "weibo",
        "name": "微博",
        "homepage": "https://weibo.com/",
        "candidate_urls": [
            "https://weibo.com/ajax/statuses/hot_band",   # 公开热搜接口（含 category 分类）
            "https://weibo.com/ajax/side/hotSearch",      # 降级：侧栏热搜接口
        ],
        "bootstrap_url": None,
        "fetch_mode": "json_api",     # 直接解析 JSON 热搜列表，再走财经关键词过滤
        "json_paths": ["data.band_list", "data.realtime"],
        "selectors": [".realtimehot tr", ".card-wrap", ".feed-item", "li"],
        "reliability": 40,            # 舆情/网传高发，默认低可信度，必须经关键词与交叉验证
        "kind": "社交媒体舆情",
        "enabled": True,
        "note": "robots 声明 Disallow /，已加入 robots_exempt：仅抓两个公开热搜 JSON 接口",
    },
    # ---- 海外官方/媒体 RSS（覆盖 X 账号中机构与媒体的一手发布）----
    {
        "key": "fed_rss",
        "name": "美联储官方发布",
        "homepage": "https://www.federalreserve.gov/",
        "candidate_urls": ["https://www.federalreserve.gov/feeds/press_all.xml"],
        "bootstrap_url": None,
        "fetch_mode": "rss",
        "reliability": 92,        # 央行一手发布，可信度最高
        "kind": "海外官方机构",
        "enabled": True,
        "note": "对应 @FederalReserve；公开 RSS，一手政策发布；周末多不发稿",
    },
    {
        "key": "bea_rss",
        "name": "美国经济分析局 BEA",
        "homepage": "https://www.bea.gov/",
        "candidate_urls": ["https://apps.bea.gov/rss/rss.xml"],
        "bootstrap_url": None,
        "fetch_mode": "rss",
        "reliability": 90,        # 官方统计机构，GDP/贸易数据一手来源
        "kind": "海外官方机构",
        "enabled": True,
        "note": "对应 @BEA_News；公开 RSS；发布频率低，工作日偶有数据",
    },
    {
        "key": "cnbc_rss",
        "name": "CNBC 财经",
        "homepage": "https://www.cnbc.com/",
        "candidate_urls": ["https://www.cnbc.com/id/10000664/device/rss/rss.html"],
        "bootstrap_url": None,
        "fetch_mode": "rss",
        "http2": True,            # 该 CDN 对 HTTP/1.1 返回 403/超时，必须走 HTTP/2
        "reliability": 84,        # 主流财经媒体
        "kind": "海外财经媒体",
        "enabled": True,
        "note": "对应 @CNBC；公开 RSS；HTTP/2 抓取；工作日有稿，周末空窗",
    },
    {
        "key": "bbc_world",
        "name": "BBC 全球要闻",
        "homepage": "https://www.bbc.com/news/world",
        "candidate_urls": ["https://feeds.bbci.co.uk/news/world/rss.xml"],
        "bootstrap_url": None,
        "fetch_mode": "rss",
        "reliability": 82,        # 国际主流媒体，覆盖全球地缘与突发事件
        "kind": "全球事件媒体",
        "enabled": True,
        "note": "借鉴 worldmonitor；公开 RSS；覆盖全球地缘冲突、外交与重大突发事件",
    },
    {
        "key": "bbc_business",
        "name": "BBC 全球财经",
        "homepage": "https://www.bbc.com/news/business",
        "candidate_urls": ["https://feeds.bbci.co.uk/news/business/rss.xml"],
        "bootstrap_url": None,
        "fetch_mode": "rss",
        "reliability": 84,        # 国际主流财经媒体
        "kind": "海外财经媒体",
        "enabled": True,
        "note": "公开 RSS；覆盖欧美亚央行、能源供应链与跨国产业热点",
    },
    {
        "key": "x_fxtwitter",
        "name": "X 财经账号（公开镜像）",
        "homepage": "https://x.com/",
        "candidate_urls": [],
        "bootstrap_url": None,
        "fetch_mode": "fxtwitter_api",
        "reliability": 70,        # 兜底值；实际以每个账号的 reliability 为准
        "kind": "海外财经资讯/观点",
        "enabled": True,
        "note": "对应 27 个 X 账号；FxTwitter API v2 公开接口读取原创推文；真实 X 原帖，非官方 API",
    },
    {
        "key": "x",
        "name": "X 财经账号（官方 API）",
        "homepage": "https://x.com/",
        "candidate_urls": [],
        "bootstrap_url": None,
        "fetch_mode": "x_api",        # 官方 API v2：凭证驱动，无凭证时明确降级
        "reliability": 70,            # 兜底值；实际以每个账号的 reliability 为准
        "kind": "海外财经资讯/观点",
        "enabled": True,
        "note": "27 个财经账号；官方 API 需 X_BEARER_TOKEN，无凭证自动跳过；非买卖建议",
    },
]

# ---------------------------------------------------------------- 关键词词典
# 硬财经词：至少命中 1 个才进入候选，otherwise 直接丢弃（过滤娱乐/生活类）。
FINANCE_HARD = [
    "政策", "国务院", "中央", "央行", "人民银行", "证监会", "金融监管", "财政部", "发改委",
    "工信部", "商务部", "统计局", "国资委", "美联储", "降准", "降息", "加息", "印花税",
    "关税", "利率", "LPR", "MLF", "逆回购", "CPI", "PPI", "PMI", "GDP", "社融", "信贷",
    "财政", "货币", "宏观", "经济", "A股", "沪指", "上证", "深成指", "创业板", "科创板",
    "北交所", "大盘", "指数", "板块", "涨停", "跌停", "资金", "北向", "外资", "两融",
    "融资余额", "龙虎榜", "成交额", "ETF", "基金", "券商", "机构", "主力", "财报", "业绩",
    "营收", "净利", "年报", "季报", "中报", "公告", "IPO", "定增", "回购", "增持", "减持",
    "解禁", "并购", "重组", "退市", "新股", "上市", "港股", "美股", "原油", "黄金", "人民币",
    "汇率", "大宗商品", "期货", "半导体", "芯片", "新能源", "光伏", "储能", "锂电", "汽车",
    "医药", "白酒", "消费", "地产", "银行", "保险", "军工", "人工智能", "AI", "算力",
    "机器人", "低空经济", "数据要素", "国企改革", "一带一路", "产业链", "供应链", "产能",
    # 宏观/地缘/财政：对 A 股与大宗有传导影响，避免误杀（policy-impact 传导链视角）
    "预算", "财政赤字", "国债", "地方债", "专项债", "税", "通胀", "衰退", "制裁", "出口管制",
    "OPEC", "产油", "减产", "油价", "航运", "港口", "物流", "采购", "订单", "投资", "融资",
    "估值", "股份", "股权", "收购", "出售", "合资", "战略合作", "中标", "签约", "产能",
    "部委", "会议", "会谈", "签署", "协定", "试点", "改革", "监管", "规划", "指数基金",
    "储能", "风电", "核电", "氢能", "卫星", "6G", "通信", "消费电子", "半导体设备",
]

# 泛财经辅助词：加分但不作为入场门槛
FINANCE_SOFT = [
    "市场", "交易", "股价", "市值", "风险", "收益", "流动性",
    "通缩", "刺激", "扶持", "补贴", "准入", "需求", "经济", "产业", "行业", "公司",
]

# ---- 英文财经词典（供 X 英文推文使用；与中文词典分开，processor 会合并）----
# 硬财经词：宏观/央行/市场/资产，命中至少 1 个才进入候选
FINANCE_HARD_EN = [
    "fed", "federal reserve", "fomc", "ecb", "boj", "pboc", "central bank", "rate cut",
    "rate hike", "interest rate", "inflation", "cpi", "ppi", "gdp", "pce", "recession",
    "payroll", "nonfarm", "unemployment", "jobs report", "monetary policy", "fiscal",
    "treasury", "yield", "bond", "dollar", "currency", "stocks", "equities", "s&p",
    "nasdaq", "dow jones", "wall street", "earnings", "revenue", "ipo", "etf",
    "china", "yuan", "renminbi", "stimulus", "tariff", "sanctions", "export controls",
    "oil", "crude", "opec", "gold", "copper", "commodities", "semiconductor", "chips",
    "nvidia", "artificial intelligence", "earnings season", "bull market", "bear market",
    "selloff", "rally", "volatility", "deficit", "budget", "debt", "liquidity",
    "balance sheet", "quantitative tightening", "mortgage", "property market",
    "real estate", "manufacturing", "pmi", "trade war", "currency markets",
    "geopolitical", "ceasefire", "strait of hormuz", "shipping", "bank of japan",
    "bank of england", "g20", "sovereign debt", "oil supply", "airspace",
]
FINANCE_SOFT_EN = [
    "market", "markets", "investor", "investors", "economy", "economic", "financial",
    "finance", "valuation", "profit", "growth", "bank", "company", "companies",
    "forecast", "outlook", "sentiment", "positioning", "flows",
]

# 娱乐/生活强排除词（英文）：命中任意一个直接丢弃
EXCLUDE_STRONG_EN = [
    "celebrity", "hong kong film", "movie", "album", "concert", "sports", "nba",
    "nfl", "world cup", "olympics", "recipe", "fashion", "vacation", "gossip",
]

# 网传/未证实标记（英文）：命中即降权
RUMOR_MARKERS_EN = [
    "rumor", "rumour", "reportedly", "unconfirmed", "speculation", "sources say",
    "people familiar", "according to people", "allegedly", "unverified",
]

# 营销噪声（英文）
NOISE_MARKERS_EN = [
    "subscribe", "follow us", "link in bio", "retweet", "giveaway",
    # 官方账号的防诈骗/安全宣教类推文，非市场信息
    "scammers", "fraud alert", "phishing", "suspicious of unexpected", "protecting yourself",
]

# 系统性影响词（英文）
SYSTEMIC_MARKERS_EN = [
    "federal reserve", "fomc", "interest rate", "recession", "systemic", "liquidity",
    "dollar", "treasury yields", "global markets", "stock market", "financial crisis",
    "stimulus", "tariff", "trade war", "s&p 500", "geopolitical", "ceasefire",
    "bank of japan", "bank of england", "ecb", "g20", "opec",
]

# 政策发布级别（英文）
POLICY_TIERS_EN = [
    (4, ["white house", "congress", "president", "state council", "politburo"]),
    (3, ["federal reserve", "fomc", "treasury", "sec", "ecb", "boj", "pboc",
         "central bank", "commerce department", "labor department"]),
    (2, ["state government", "local government", "regulator", "eu commission"]),
    (1, ["guidance", "proposal", "initiative", "framework"]),
]

# 政策增量信号（英文）
POLICY_INCREMENT_EN = [
    "announced", "unveiled", "introduced", "proposed", "approved", "implemented",
    "raised", "lowered", "expanded", "new", "first", "official", "plan",
]

# 资金关注度（英文）
CAPITAL_MARKERS_EN = [
    "inflows", "outflows", "fund flows", "etf inflows", "institutional investors",
    "short squeeze", "trading volume", "record high", "buyback", "options flow",
    "positioning", "hedge fund", "wall street bet",
]

# 方向词（英文）
POSITIVE_MARKERS_EN = ["support", "boost", "stimulus", "rate cut", "growth", "beat", "record high", "rally", "dovish"]
NEGATIVE_MARKERS_EN = ["rate hike", "tariff", "sanctions", "restriction", "selloff", "hawkish", "recession", "risk", "probe", "fine"]

# 板块映射（英文）
SECTOR_MAP_EN = {
    "半导体/芯片": ["semiconductor", "chips", "nvidia", "amd", "tsmc", "asml"],
    "人工智能/算力": ["artificial intelligence", "ai", "openai", "chatgpt", "data center", "cloud computing"],
    "新能源/光伏": ["solar", "wind power", "renewable energy", "ev", "electric vehicle"],
    "锂电/储能": ["battery", "lithium", "energy storage", "tesla"],
    "医药生物": ["pharma", "biotech", "vaccine", "fda", "drug"],
    "金融（银行券商保险）": ["bank", "banks", "wall street", "jpmorgan", "goldman sachs", "insurance"],
    "有色金属/黄金": ["gold", "copper", "silver", "aluminum", "precious metal"],
    "能源（煤炭石油）": ["oil", "crude", "opec", "natural gas", "energy"],
    "房地产/建材": ["property", "real estate", "housing", "mortgage"],
    "消费/白酒": ["consumer", "retail", "luxury"],
    "军工/国防": ["defense", "military", "pentagon"],
    "宏观/中国资产": ["china", "yuan", "pboc", "a-share", "hong kong"],
    "量子科技/网络安全": ["cybersecurity", "quantum", "encryption", "post-quantum", "palo alto", "crowdstrike", "zscaler"],
    "商业航天/卫星": ["spacex", "aerospace", "satellite", "starlink", "rocket"],
    "脑机接口/前沿生物": ["neuralink", "crispr", "gene editing", "biotechnology"],
    "宏观流动性/利率汇率": ["federal reserve", "fomc", "interest rate", "rate hike", "rate cut",
                      "treasury", "inflation", "cpi", "pce", "payroll", "jobless claims", "dollar", "fed chair"],
}

# 娱乐/生活强排除词：命中任意一个直接丢弃
EXCLUDE_STRONG = [
    "八卦", "恋情", "绯闻", "离婚", "结婚", "明星", "偶像", "选秀", "粉丝", "演唱会",
    "综艺", "电视剧", "电影票", "网红", "美妆", "穿搭", "宠物", "菜谱", "旅游攻略",
    "星座", "养生", "高考", "考研", "天气预报", "球赛", "世界杯", "奥运会",
]

# 娱乐/生活弱排除词：每个扣 2 分，需要更多财经词才能抵消
EXCLUDE_WEAK = ["电影", "游戏", "美食", "旅游", "景点", "直播", "带货", "家居装饰"]

# 营销/占位噪声：命中即丢弃，避免推广文案挤占热点位
NOISE_MARKERS = [
    "欢迎点赞转发", "订阅查看", "更多内容可前往", "扫码关注", "点击链接", "广告推广",
    "商务合作", "免责声明", "版权所有", "登录注册", "下载APP", "立即开户",
]

# 网传/未证实标记：命中即归类为"网传消息"并对总分打折
RUMOR_MARKERS = [
    "网传", "据传", "传闻", "疑似", "小作文", "市场传言", "有消息称", "未经证实",
    "不知真假", "网曝", "据说", "传言", "爆料", "网传消息",
]

# 政策发布级别（按政策-impact 方法论：顶层 > 部委/监管 > 地方/行业 > 无）
POLICY_TIERS = [
    (4, ["中共中央", "中央政治局", "国务院", "国常会", "中央经济工作会议", "中央金融委",
         "中央汇金", "政治局会议"]),
    (3, ["央行", "人民银行", "证监会", "财政部", "发改委", "工信部", "商务部", "统计局",
         "金融监管总局", "银保监", "外汇局", "国资委", "美联储", "欧央行", "交易所"]),
    (2, ["省政府", "市政府", "地方政府", "地方试点", "行业协会", "中基协", "证券业协会"]),
    (1, ["协会倡议", "自律公约", "指导意见"]),
]

# 政策"增量"信号：首次/强度提升/范围扩大/工具明确 → 提升政策维度得分
POLICY_INCREMENT = [
    "首次", "出台", "印发", "发布", "实施", "落地", "提高", "扩大", "新增", "上调",
    "下调", "减免", "补贴", "专项贷款", "准入放松", "正式", "获批", "试点扩围",
]

# 系统性影响词：影响全市场而非单一板块
SYSTEMIC_MARKERS = [
    "降准", "降息", "印花税", "全面注册制", "国家队", "平准基金", "中央汇金", "美联储",
    "关税", "系统性风险", "流动性", "大盘", "沪指", "上证指数", "A股", "资本市场",
    "稳增长", "万亿", "刺激计划", "资本市场改革",
]

# 资金关注度词
CAPITAL_MARKERS = [
    "北向", "外资", "融资余额", "两融", "龙虎榜", "涨停潮", "成交额", "放量", "主力资金",
    "净流入", "净流出", "加仓", "减仓", "ETF", "基金发行", "爆款", "热搜", "刷屏",
    "人气", "游资", "机构调研", "席位", "抢筹", "封板",
]

# 方向词：仅用于"影响方向"描述，不做涨跌预测
POSITIVE_MARKERS = ["支持", "鼓励", "减税", "降准", "降息", "补贴", "放宽", "利好", "扶持", "获批", "增长", "超预期"]
NEGATIVE_MARKERS = ["处罚", "监管", "加息", "关税", "限制", "收紧", "退市", "减持", "风险", "下调", "低于预期", "调查"]

# 板块映射：一个事件可命中多个板块，输出时最多展示 4 个（按命中次数排序）
SECTOR_MAP = {
    "半导体/芯片": ["半导体", "芯片", "晶圆", "光刻", "存储芯片", "封测", "英伟达"],
    "人工智能/算力": ["人工智能", "AI", "大模型", "算力", "CPO", "光模块", "数据中心", "AIGC"],
    "新能源/光伏": ["光伏", "硅料", "组件", "逆变器", "新能源发电", "风电"],
    "锂电/储能": ["锂电", "锂电池", "储能", "固态电池", "碳酸锂", "负极材料"],
    "新能源汽车/智驾": ["新能源汽车", "车企", "智能驾驶", "自动驾驶", "充电桩", "汽车零部件"],
    "医药生物": ["医药", "创新药", "CXO", "疫苗", "医疗器械", "中药", "集采"],
    "消费/白酒": ["白酒", "食品饮料", "消费", "零售", "免税", "家电"],
    "房地产/建材": ["地产", "房地产", "房企", "楼市", "建材", "家居"],
    "金融（银行券商保险）": ["银行", "券商", "保险", "信托", "金融科技", "支付"],
    "军工/国防": ["军工", "国防", "航空发动机", "卫星", "导弹"],
    "有色金属/黄金": ["黄金", "铜", "铝", "稀土", "锂矿", "贵金属"],
    "能源（煤炭石油）": ["煤炭", "原油", "石油", "油气", "天然气"],
    "机器人": ["机器人", "人形机器人", "减速器", "伺服系统"],
    "低空经济": ["低空经济", "eVTOL", "无人机", "通航"],
    "数据要素/数字经济": ["数据要素", "数据资产", "数字经济", "数据交易所"],
    "国企改革/并购重组": ["国企改革", "央企", "并购重组", "资产注入"],
    "基建/机械": ["基建", "工程机械", "轨交", "水利"],
    "农业/养殖": ["种业", "生猪", "粮食", "农业", "农资"],
    "量子科技/网络安全": ["量子", "量子计算", "网络安全", "后量子", "密码", "数据安全", "信创"],
    "商业航天/卫星": ["商业航天", "航天", "火箭", "星链", "低轨卫星", "SpaceX"],
    "脑机接口/前沿生物": ["脑机接口", "基因编辑", "合成生物", "细胞治疗", "Neuralink"],
    "宏观流动性/利率汇率": ["美联储", "FOMC", "降息", "加息", "美债", "国债收益率", "美元指数", "人民币汇率", "CPI", "PCE", "非农"],
}

# 标的名称 → 代码（仅用于"信息关联"标注，不构成推荐）。
# 默认给少量高频名称；用户可在项目根目录放 stock_alias.json 覆盖/扩展，格式见 README。
STOCK_ALIAS = {
    "贵州茅台": "600519", "五粮液": "000858", "宁德时代": "300750", "比亚迪": "002594",
    "中芯国际": "688981", "寒武纪": "688256", "东方财富": "300059", "中信证券": "600030",
    "招商银行": "600036", "中国平安": "601318", "隆基绿能": "601012", "万科A": "000002",
    "工业富联": "601138", "中际旭创": "300308", "新易盛": "300502", "立讯精密": "002475",
    "海光信息": "688041", "北方华创": "002371", "药明康德": "603259", "恒瑞医药": "600276",
    "紫金矿业": "601899", "中国海油": "600938", "中国神华": "601088", "长江电力": "600900",
    "美的集团": "000333", "三花智控": "002050", "阳光电源": "300274", "赛力斯": "601127",
}

# ---------------------------------------------------------------- 打分权重
# 四维影响度权重之和应为 1.0。市场影响最大，真实性单独作为风险维度并触发总分折扣。
SCORE_WEIGHTS = {
    "market": 0.35,        # 对 A 股大盘/行业板块影响大小
    "policy": 0.25,        # 政策级别
    "capital": 0.25,       # 资金关注度
    "authenticity": 0.15,  # 信息真实性
}

# 影响度分级阈值
# 校准说明：原 high=75 在实测中从未触达（单日最高约 72~75），导致「高影响 0 条」常态化、分级失去区分度；
# 引入时间衰减(均值≈1.0~1.05)后，按近 5 个交易日分布下调为 70（约覆盖前 3%~5% 的热点）。
SCORE_TIERS = {"high": 70, "medium": 50}   # >=70 高，>=50 中，其余低

# 热点筛选与展示：全量快讯可能有上千条，只保留有实质影响者，报告按影响度展示前 N 条
MIN_HOTSPOT_SCORE = 42     # 影响度下限，低于此值视为噪声/低价值快讯，不入报告
REPORT_TOP_N = 60          # 报告热点列表最多展示条数（风险提示区仍按分类完整统计）

# 相关性阈值：finance_hits * 2 - exclude_weak_hits * 2 >= 2 且 finance_hits >= 1
RELEVANCE_MIN = 2

# 去重相似度阈值
DEDUP_JACCARD = 0.55       # 分词 Jaccard
DEDUP_SEQ_RATIO = 0.72     # 字符序列相似度
