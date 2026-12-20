"""Instruments fixed in code: the index list, symbols tracked for the dashboard and sector pages,
and the first-run watch list."""

from typing import Literal

SectorAssetClass = Literal["etf", "basket"]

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
    ("LQD", "投资级公司债 ETF", "etf"),
    ("SHY", "1-3年美债 ETF", "etf"),
    ("IEF", "7-10年美债 ETF", "etf"),
    ("TLT", "20年+美债 ETF", "etf"),
    ("GLD", "黄金 ETF", "etf"),
    ("SLV", "白银 ETF", "etf"),
    ("USO", "原油 ETF", "etf"),
    ("DBC", "大宗商品 ETF", "etf"),
    ("UUP", "美元指数 ETF", "etf"),
    ("EFA", "发达市场 ETF", "etf"),
    ("EEM", "新兴市场 ETF", "etf"),
    ("EWJ", "日本股票 ETF", "etf"),
    ("VGK", "欧洲股票 ETF", "etf"),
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
# Custom theme baskets (basket-v2 `Capped-CW` with whole-series equal-weight fallback).
# Legacy 3-4 letter codes (`MEM`, `OPTX`, `SERV`, `AIDC`) stay backward-compatible; all v3.1+
# baskets use 6+ uppercase characters so they never collide with real US stock/ETF tickers.
THEME_BASKETS = [
    ("MEM", "DRAM", ("MU", "SKHY", "SNDK", "WDC", "STX")),
    (
        "OPTX",
        "光通信",
        ("COHR", "LITE", "CIEN", "GLW", "FN", "MRVL", "CRDO", "ALAB", "APH"),
    ),
    (
        "SERV",
        "服务器与液冷",
        ("DELL", "SMCI", "HPE", "VRT", "NVT", "MOD"),
    ),
    (
        "AIPOWER",
        "AI 电力与核电",
        ("CEG", "VST", "NRG", "TLN", "ETN", "GEV", "BE", "OKLO"),
    ),
    ("AIDC", "NeoCloud", ("ORCL", "CRWV", "NBIS", "IREN", "APLD", "CIFR")),
    (
        "CYBERSEC",
        "网络安全",
        ("PANW", "CRWD", "FTNT", "ZS", "NET", "OKTA", "S", "TENB", "QLYS", "VRNS"),
    ),
    ("QUANTUM", "量子计算", ("IONQ", "QBTS", "RGTI", "QUBT", "ARQQ")),
    (
        "ORBITAL",
        "商业航天与卫星",
        ("RKLB", "ASTS", "LUNR", "PL", "IRDM", "GSAT", "SATS", "RDW"),
    ),
    (
        "RETAIL",
        "核心消费零售",
        ("AMZN", "WMT", "COST", "HD", "LOW", "TGT", "TJX", "DG"),
    ),
]
BASKET_MEMBERS = {symbol: members for symbol, _, members in THEME_BASKETS}
BASKET_LABELS = {symbol: label for symbol, label, _ in THEME_BASKETS}
BASKET_PURITY_NOTES: dict[str, str] = {
    "RETAIL": "含综合电商龙头 AMZN（含 AWS 云业务），对比纯零售走势时须留意权重影响",
}
THEMES = [
    "SMH",
    "MEM",
    "OPTX",
    "SERV",
    "AIPOWER",
    "AIDC",
    "IGV",
    "CYBERSEC",
    "QUANTUM",
    "ORBITAL",
    "RETAIL",
    "XBI",
    "ITA",
    "KRE",
]
THEME_CLUSTERS: dict[str, str] = {
    "SMH": "ai_infra",
    "MEM": "ai_infra",
    "OPTX": "ai_infra",
    "SERV": "ai_infra",
    "AIPOWER": "ai_infra",
    "AIDC": "ai_infra",
    "IGV": "software_frontier",
    "CYBERSEC": "software_frontier",
    "QUANTUM": "software_frontier",
    "ORBITAL": "software_frontier",
    "RETAIL": "consumer_defense",
    "XBI": "cyclical_bio",
    "ITA": "cyclical_bio",
    "KRE": "cyclical_bio",
}
CLUSTER_LABELS: dict[str, str] = {
    "ai_infra": "AI底座",
    "software_frontier": "软件前沿",
    "consumer_defense": "消费防御",
    "cyclical_bio": "周期国防",
}
# Non-XL themes used by `screens/momentum.py` (now identical to deduplicated `THEMES`, keeping
# `XLP/XLV/XLU` exclusively in `XL` without double-counting into `THEMES` or `strong_themes`).
MOMENTUM_THEMES: list[str] = [s for s in THEMES if s not in XL]
# Retired legacy theme ETFs kept in `TRACKED` and `EVENT_TARGET_SYMBOLS` so historical bars and
# published event backtests remain intact.
RETIRED_THEME_ETFS: tuple[str, ...] = ("SKYY", "CIBR", "DTCR", "GRID")
# Retired ETFs whose stale snapshots must be purged from `etf_holdings` during refresh/migration.
RETIRED_HOLDINGS_ETFS: tuple[str, ...] = ("CIBR", "DTCR", "GRID", "SKYY", "URA")
STYLE_ETFS = ["QQQ", "IWM", "RSP", "MTUM", "USMV"]
# SPY is the benchmark, so its relative line is zero. DJI is the Dow, not an ETF.
STYLES = [*STYLE_ETFS, "SPY", "DJI"]
# Sector page groups, benchmarked against SPY (order kept `xl`, `themes`, `styles` in TB-S2).
SECTOR_GROUPS = [
    ("xl", "标准 11 板块", XL),
    ("themes", "核心赛道", THEMES),
    ("styles", "风格对比", STYLES),
]
CUSTOM_THEME_BASKETS: tuple[str, ...] = tuple(BASKET_MEMBERS.keys())
SECTOR_ETFS = list(dict.fromkeys(s for s in XL + THEMES + STYLE_ETFS if s not in BASKET_MEMBERS))
SECTOR_ASSET_CLASS: dict[str, SectorAssetClass] = {
    sym: ("basket" if sym in BASKET_MEMBERS else "etf")
    for _, _, members in SECTOR_GROUPS
    for sym in members
}


def sector_asset_class(symbol: str) -> SectorAssetClass:
    """Return `'basket'` for custom synthetic theme baskets and `'etf'` for official ETFs/styles."""
    if symbol.strip().upper() in BASKET_MEMBERS:
        return "basket"
    else:
        return "etf"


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
        *RETIRED_THEME_ETFS,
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
        "VIX1D",
        "VVIX",
        "VIX_RATIO",
        "CBOE_VIX9D",
        "CBOE_VIX",
        "CBOE_VIX3M",
        "CBOE_VIX6M",
        "CBOE_VXN",
        "CBOE_SKEW",
        "CBOE_VIX1D",
        "CBOE_VVIX",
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
