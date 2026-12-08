"""Instruments fixed in code: the index list, symbols tracked for the dashboard and sector pages,
and the first-run watch list."""

INDEX = [
    ("SPX", "标普500指数", "index"),
    ("NDX", "纳斯达克100指数", "index"),
    ("VIX", "CBOE 波动率指数", "index"),
]

# Refreshed with the lists but not shown in them.
TRACKED = [
    ("XLK", "科技", "etf"),
    ("XLC", "通信", "etf"),
    ("XLY", "可选消费", "etf"),
    ("XLP", "必选消费", "etf"),
    ("XLE", "能源", "etf"),
    ("XLF", "金融", "etf"),
    ("XLV", "医疗", "etf"),
    ("XLI", "工业", "etf"),
    ("XLB", "材料", "etf"),
    ("XLU", "公用事业", "etf"),
    ("XLRE", "地产", "etf"),
    ("SPY", "标普500 ETF", "etf"),
    ("RSP", "等权标普500 ETF", "etf"),
    ("IWM", "罗素2000 ETF", "etf"),
    ("HYG", "高收益公司债 ETF", "etf"),
    ("IEF", "7-10年美债 ETF", "etf"),
    ("TLT", "20年+美债 ETF", "etf"),
    ("SOXX", "费城半导体 ETF", "etf"),
    ("SMH", "半导体", "etf"),
    ("IGV", "软件", "etf"),
    ("SKYY", "云计算", "etf"),
    ("CIBR", "网络安全", "etf"),
    ("DTCR", "数据中心与数字基础设施", "etf"),
    ("GRID", "电网与电力设备", "etf"),
    ("ITA", "航空国防", "etf"),
    ("XBI", "生物科技", "etf"),
    ("KRE", "区域银行", "etf"),
    ("QQQ", "纳斯达克100 ETF", "etf"),
    ("MTUM", "动量", "etf"),
    ("USMV", "低波动", "etf"),
    ("DJI", "道琼斯工业指数", "index"),
    ("RUT", "罗素2000指数", "index"),
    ("MOVE", "美债波动率", "index"),
    ("DXY", "美元指数", "index"),
    ("US3M", "3个月美债收益率", "rate"),
    ("US10Y", "10年美债收益率", "rate"),
    ("US30Y", "30年美债收益率", "rate"),
    ("GOLD", "黄金", "future"),
    ("SILVER", "白银", "future"),
    ("COPPER", "铜", "future"),
    ("WTI", "WTI 原油", "future"),
    ("USDJPY", "美元兑日元", "fx"),
    ("USDTWD", "美元兑台币", "fx"),
]

XL = ["XLK", "XLC", "XLY", "XLP", "XLE", "XLF", "XLV", "XLI", "XLB", "XLU", "XLRE"]
# Equal-weight baskets. MEM is the US-listed book of the DRAM ETF, not a storage industry list.
# Optical and high-speed interconnect are one row. NeoCloud is the debt-funded rental names.
THEME_BASKETS = [
    ("MEM", "DRAM", ("MU", "SKHY", "SNDK", "WDC", "STX")),
    (
        "OPTX",
        "光通信",
        ("COHR", "LITE", "CIEN", "GLW", "FN", "MRVL", "CRDO", "ALAB", "APH"),
    ),
    (
        "SERV",
        "服务器与配套",
        (
            "DELL",
            "SMCI",
            "HPE",
            "VRT",
            "NVT",
            "MOD",
            "ETN",
            "CEG",
            "VST",
            "NRG",
            "TLN",
            "BE",
            "OKLO",
        ),
    ),
    ("AIDC", "NeoCloud", ("CRWV", "NBIS", "ORCL")),
]
BASKET_MEMBERS = {symbol: members for symbol, _, members in THEME_BASKETS}
BASKET_LABELS = {symbol: label for symbol, label, _ in THEME_BASKETS}
THEMES = [
    "SMH",
    "MEM",
    "OPTX",
    "SERV",
    "SKYY",
    "AIDC",
    "IGV",
    "CIBR",
    "DTCR",
    "GRID",
    "ITA",
    "XBI",
    "KRE",
]
STYLE_ETFS = ["QQQ", "IWM", "RSP", "MTUM", "USMV"]
# SPY is the benchmark, so its relative line is zero. DJI is the Dow, not an ETF.
STYLES = [*STYLE_ETFS, "SPY", "DJI"]
# Sector page groups, benchmarked against SPY.
SECTOR_GROUPS = [
    ("xl", "标准 11 板块", XL),
    ("themes", "科技与 AI 产业链细分", THEMES),
    ("styles", "风格对比", STYLES),
]
SECTOR_ETFS = [s for s in XL + THEMES + STYLE_ETFS if s not in BASKET_MEMBERS]

# Curated US-GAAP S&P 500 industry proxy baskets for point-in-time sector/industry SEC aggregates
# where ETF issuers publish no free direct holdings CSV (all members reside in `spx_members.json`).
INDUSTRY_PROXY_MEMBERS: dict[str, tuple[str, ...]] = {
    "SMH": (
        "NVDA",
        "AVGO",
        "AMD",
        "TXN",
        "QCOM",
        "AMAT",
        "LRCX",
        "KLAC",
        "INTC",
        "MU",
        "ADI",
        "NXPI",
        "MCHP",
        "MPWR",
        "ON",
        "SWKS",
        "TER",
        "SNPS",
        "CDNS",
        "MRVL",
    ),
    "IGV": (
        "MSFT",
        "ORCL",
        "CRM",
        "ADBE",
        "INTU",
        "NOW",
        "PLTR",
        "PANW",
        "CRWD",
        "FTNT",
        "ADSK",
        "SNPS",
        "CDNS",
        "WDAY",
        "FICO",
        "PTC",
        "TYL",
        "GEN",
        "GDDY",
        "APP",
        "DDOG",
    ),
    "ITA": (
        "GE",
        "RTX",
        "LMT",
        "BA",
        "GD",
        "NOC",
        "LHX",
        "TDG",
        "HWM",
        "AXON",
        "HII",
        "LDOS",
        "TXT",
    ),
}
INDUSTRY_PROXY_LABELS: dict[str, str] = {
    "SMH": "半导体",
    "IGV": "软件",
    "ITA": "航空国防",
}
SECTOR_FUNDAMENTAL_GROUPS: tuple[str, ...] = (
    *XL,
    *INDUSTRY_PROXY_MEMBERS,
    *BASKET_MEMBERS,
)
EVENT_TARGET_SYMBOLS: frozenset[str] = frozenset(
    {
        "SPX",
        "NDX",
        "DJI",
        "RUT",
        "SPY",
        "SOXX",
        *SECTOR_ETFS,
        *BASKET_MEMBERS,
    }
)
# Core index/credit/rate ETFs captured via Longbridge intraday block/active flow proxy.
CORE_INDEX_FLOW_ETFS = ["SPY", "QQQ", "IWM", "RSP", "HYG", "TLT"]
FLOW_PROXY_KIND = "block_active_flow_proxy"
FLOW_PROXY_LABEL = "盘中大单/主动流向（ETF Block/Active Flow Proxy）"
FLOW_PROXY_DISCLAIMER = (
    "基于长桥盘中大单/主动买卖净分布代理，绝非 ETF 一级市场官方申赎净流入"
    "（Creation/Redemption Flow）。"
)
OFFENSE = ["XLK", "XLY", "XLC", "SMH"]
DEFENSE = ["XLP", "XLU", "XLV"]

# (symbol, kind, holding)
INITIAL_WATCH = [
    ("SMH", "etf", False),
    ("NVDA", "stock", False),
    ("MU", "stock", False),
    ("META", "stock", False),
    ("AMD", "stock", False),
    ("AVGO", "stock", False),
    ("TSLA", "stock", False),
    ("GOOGL", "stock", False),
    ("MRVL", "stock", False),
    ("SOXX", "etf", False),
]

# Macro, volatility, and derived series keys that are never individual US equities.
NON_STOCK_SERIES: frozenset[str] = frozenset(
    {
        "VIX9D",
        "VIX3M",
        "VIX6M",
        "VXN",
        "SKEW",
        "VIX_RATIO",
        "CBOE_VIX9D",
        "CBOE_VIX",
        "CBOE_VIX3M",
        "CBOE_VIX6M",
        "CBOE_VXN",
        "CBOE_SKEW",
        "HY_OAS",
        "BAA10Y",
        "AAA10Y",
        "BAA_AAA",
        "SPX_CAPE",
        "SPX_ERP",
        "HYG_IEF",
        "NFCI",
        "SOFR",
        "REAL10Y",
        "US2Y",
        "CURVE",
        "CURVE_2Y",
        "RUT_NDX",
        "COPPER_GOLD",
        "RSP_EXCESS",
        "SMH_EXCESS",
        "XLK_EXCESS",
        "XLI_EXCESS",
        "DJI_EXCESS",
    }
)
NON_STOCK_UNIVERSE: frozenset[str] = frozenset(
    {sym for sym, _, kind in (*INDEX, *TRACKED) if kind != "stock"}
    | set(BASKET_MEMBERS)
    | NON_STOCK_SERIES
)
