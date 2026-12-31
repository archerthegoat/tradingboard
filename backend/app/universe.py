"""Instruments fixed in code: the index list, symbols tracked for the dashboard and sector pages,
and the first-run watch list."""

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal

SectorAssetClass = Literal["etf", "basket"]
ThemeMemberRole = Literal["pure_play", "supply_chain", "ecosystem_giant"]
THEME_MEMBER_ROLES: tuple[ThemeMemberRole, ...] = ("pure_play", "supply_chain", "ecosystem_giant")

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
    ("XRT", "零售消费", "etf"),
    ("XME", "金属矿业", "etf"),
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
_XL_SET: frozenset[str] = frozenset(XL)
SPX_SECTORS_PATH: Path = Path(__file__).resolve().parent / "data" / "spx_sectors.json"


@lru_cache(maxsize=4)
def _cached_spx_sectors(path: Path) -> tuple[tuple[str, str], ...]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ()
    if not isinstance(raw, dict):
        return ()
    else:
        return tuple(
            (str(sym).strip().upper(), str(etf).strip().upper())
            for sym, etf in raw.items()
            if isinstance(sym, str)
            and isinstance(etf, str)
            and str(sym).strip()
            and str(etf).strip().upper() in _XL_SET
        )


def load_spx_sectors() -> dict[str, str]:
    """Load curated static GICS 11-sector (`XL*`) mapping from `app/data/spx_sectors.json`."""
    return dict(_cached_spx_sectors(SPX_SECTORS_PATH))


@dataclass(frozen=True, slots=True)
class ThemeBasketSpec:
    """Dual-track Sector Model v2 custom basket with 3-role exposure taxonomy.

    Hard invariants:
    - `pure_play` tickers are 100% globally mutually exclusive across all custom baskets.
    - `index_members` (`pure_play + supply_chain`) drive bar synthesis, weighting, and coverage.
    - `ecosystem_giant` cross-references ALWAYS carry `0.0%` index weight (display/watch only).
    """

    symbol: str
    label: str
    cluster: str
    pure_play: tuple[str, ...]
    supply_chain: tuple[str, ...]
    ecosystem_giant: tuple[str, ...]
    description: str = ""
    purity_note: str | None = None

    @property
    def index_members(self) -> tuple[str, ...]:
        return (*self.pure_play, *self.supply_chain)

    @property
    def all_members(self) -> tuple[str, ...]:
        return (*self.pure_play, *self.supply_chain, *self.ecosystem_giant)


# Custom theme baskets (Sector Model v2 dual-track + 3-role exposure engine).
# Legacy 3-4 letter codes (`MEM`, `OPTX`, `SERV`, `AIDC`) stay backward-compatible; all v3.1+
# baskets use 6+ uppercase characters so they never collide with real US stock/ETF tickers.
THEME_BASKET_SPECS: tuple[ThemeBasketSpec, ...] = (
    ThemeBasketSpec(
        symbol="MEM",
        label="DRAM / 存储",
        cluster="ai_infra",
        pure_play=("MU", "SNDK", "WDC", "STX", "P"),
        supply_chain=("SKHY", "AMKR", "SIMO"),
        ecosystem_giant=("AMAT", "LRCX", "KLAC"),
        description="DRAM、HBM 与企业级存储芯片及封测主控供应链",
        purity_note=(
            "含韩国存储龙头 SKHY 及封测主控供应链；"
            "设备巨头 AMAT/LRCX/KLAC 仅观察展示（0% 指数权重）"
        ),
    ),
    ThemeBasketSpec(
        symbol="OPTX",
        label="光通信",
        cluster="ai_infra",
        pure_play=("COHR", "LITE", "CIEN", "FN", "CRDO", "ALAB"),
        supply_chain=("GLW", "APH", "MRVL"),
        ecosystem_giant=("AVGO", "CSCO"),
        description="高速光模块、光器件与 AI 互联 SerDes/DSP 赛道",
    ),
    ThemeBasketSpec(
        symbol="SERV",
        label="服务器与液冷",
        cluster="ai_infra",
        pure_play=("VRT", "SMCI", "MOD"),
        supply_chain=("DELL", "HPE", "NVT"),
        ecosystem_giant=("NVDA", "ANET"),
        description="AI 机柜散热、液冷基础设施与整机服务器制造",
    ),
    ThemeBasketSpec(
        symbol="AIPOWER",
        label="AI 电力与核电",
        cluster="ai_infra",
        pure_play=("CEG", "VST", "TLN", "OKLO", "BE"),
        supply_chain=("GEV", "ETN", "NRG"),
        ecosystem_giant=("NEE", "SO"),
        description="数据中心基荷电源、独立发电商、核电 SMR 与电气设备",
    ),
    ThemeBasketSpec(
        symbol="AIDC",
        label="NeoCloud",
        cluster="ai_infra",
        pure_play=("CRWV", "NBIS", "IREN", "APLD", "CIFR"),
        supply_chain=("EQIX", "DLR"),
        ecosystem_giant=("ORCL", "MSFT", "AMZN", "GOOGL"),
        description="新一代 AI 算力云与数据中心托管基础设施",
    ),
    ThemeBasketSpec(
        symbol="QUANTUM",
        label="量子计算",
        cluster="software_frontier",
        pure_play=("IONQ", "QBTS", "RGTI", "QUBT", "ARQQ"),
        supply_chain=("KEYS", "FORM"),
        ecosystem_giant=("IBM", "HON", "GOOGL", "MSFT", "NVDA", "AMZN"),
        description="纯量子计算硬件/退火/离子阱及测试测量上游",
    ),
    ThemeBasketSpec(
        symbol="ORBITAL",
        label="商业航天与卫星",
        cluster="software_frontier",
        pure_play=("RKLB", "ASTS", "LUNR", "PL", "RDW"),
        supply_chain=("GSAT", "SATS"),
        ecosystem_giant=("LMT", "NOC", "LHX"),
        description="商业发射、手机直连低轨卫星与太空基础设施",
    ),
    ThemeBasketSpec(
        symbol="ROBOTICS",
        label="机器人与自主系统",
        cluster="software_frontier",
        pure_play=("SYM", "ISRG", "TER", "CGNX", "OUST"),
        supply_chain=("ROK", "ZBRA", "NOVT", "MBLY"),
        ecosystem_giant=("TSLA", "NVDA", "AMZN", "GOOGL"),
        description="仓储/手术/协作机器人、机器视觉与激光雷达自主系统",
    ),
    ThemeBasketSpec(
        symbol="FINTECH",
        label="加密基建与金融科技",
        cluster="cyclical_bio",
        pure_play=("COIN", "HOOD", "SOFI", "AFRM", "NU", "MSTR", "MARA", "CLSK"),
        supply_chain=("PYPL", "TOST", "FISV", "FIS"),
        ecosystem_giant=("V", "MA", "BLK"),
        description="数字资产交易/托管/矿企与新一代消费金融科技平台",
        purity_note="含高贝塔加密矿企与持币标的（MSTR/MARA/CLSK），对比纯支付金融科技走势时须留意加密周期波动",
    ),
    ThemeBasketSpec(
        symbol="DEFENSE_TECH",
        label="国防科技与无人机",
        cluster="cyclical_bio",
        pure_play=("AVAV", "KTOS", "RCAT", "ONDS", "ACHR", "JOBY"),
        supply_chain=("PLTR", "AXON", "DRS", "MRCY"),
        ecosystem_giant=("LMT", "RTX", "NOC", "GD", "LHX"),
        description="无人战术平台、低空 eVTOL 与新一代国防软件/电子系统",
    ),
)

THEME_BASKETS: list[tuple[str, str, tuple[str, ...]]] = [
    (spec.symbol, spec.label, spec.index_members) for spec in THEME_BASKET_SPECS
]
# `BASKET_MEMBERS` holds strictly `index_members` (`pure_play + supply_chain`), no giants.
BASKET_MEMBERS: dict[str, tuple[str, ...]] = {
    spec.symbol: spec.index_members for spec in THEME_BASKET_SPECS
}
BASKET_ROLE_MEMBERS: dict[str, dict[ThemeMemberRole, tuple[str, ...]]] = {
    spec.symbol: {
        "pure_play": spec.pure_play,
        "supply_chain": spec.supply_chain,
        "ecosystem_giant": spec.ecosystem_giant,
    }
    for spec in THEME_BASKET_SPECS
}
BASKET_ALL_MEMBERS: dict[str, tuple[str, ...]] = {
    spec.symbol: spec.all_members for spec in THEME_BASKET_SPECS
}
BASKET_MEMBER_ROLES: dict[str, dict[str, ThemeMemberRole]] = {
    spec.symbol: {
        **{sym: "pure_play" for sym in spec.pure_play},
        **{sym: "supply_chain" for sym in spec.supply_chain},
        **{sym: "ecosystem_giant" for sym in spec.ecosystem_giant},
    }
    for spec in THEME_BASKET_SPECS
}
BASKET_LABELS: dict[str, str] = {spec.symbol: spec.label for spec in THEME_BASKET_SPECS}
BASKET_PURITY_NOTES: dict[str, str] = {
    spec.symbol: spec.purity_note for spec in THEME_BASKET_SPECS if spec.purity_note is not None
}
# Legacy v3.1 custom baskets retired in favor of official ETFs (`CIBR`, `XRT`), kept in
# `EVENT_TARGET_SYMBOLS` so historical backtests and published event studies remain intact.
LEGACY_THEME_BASKETS: tuple[str, ...] = ("CYBERSEC", "RETAIL")
LEGACY_BASKET_LABELS: dict[str, str] = {
    "CYBERSEC": "网络安全（历史篮子）",
    "RETAIL": "核心消费零售（历史篮子）",
}
THEMES = [
    "SMH",
    "MEM",
    "OPTX",
    "SERV",
    "AIPOWER",
    "AIDC",
    "IGV",
    "CIBR",
    "QUANTUM",
    "ORBITAL",
    "ROBOTICS",
    "XRT",
    "XME",
    "XBI",
    "ITA",
    "KRE",
    "FINTECH",
    "DEFENSE_TECH",
]
THEME_CLUSTERS: dict[str, str] = {
    "SMH": "ai_infra",
    "MEM": "ai_infra",
    "OPTX": "ai_infra",
    "SERV": "ai_infra",
    "AIPOWER": "ai_infra",
    "AIDC": "ai_infra",
    "IGV": "software_frontier",
    "CIBR": "software_frontier",
    "QUANTUM": "software_frontier",
    "ORBITAL": "software_frontier",
    "ROBOTICS": "software_frontier",
    "XRT": "consumer_defense",
    "XME": "cyclical_bio",
    "XBI": "cyclical_bio",
    "ITA": "cyclical_bio",
    "KRE": "cyclical_bio",
    "FINTECH": "cyclical_bio",
    "DEFENSE_TECH": "cyclical_bio",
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
RETIRED_THEME_ETFS: tuple[str, ...] = ("SKYY", "DTCR", "GRID")
# Retired ETFs whose stale snapshots must be purged from `etf_holdings` during refresh/migration.
RETIRED_HOLDINGS_ETFS: tuple[str, ...] = ("DTCR", "GRID", "SKYY", "URA")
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
        *LEGACY_THEME_BASKETS,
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
        "SM_SPX_GEX",
        "SM_SPX_DIX",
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
    | set(LEGACY_THEME_BASKETS)
    | NON_STOCK_SERIES
)
