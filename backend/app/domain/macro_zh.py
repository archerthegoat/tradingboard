"""Pure zero-I/O Layer 1 US macro indicator Chinese dictionary and KV helpers.

Strictly zero I/O, zero network/HTTP, zero database imports.
Provides:
- 44+ Tier-1/2 US macro release mappings (longest-first regex matching) preserving
  periodicity and revision modifiers (`MoM/环比`, `YoY/同比`, `QoQ/季环比`,
  `Prelim/初值`, `Final/终值`, `Rev/修正值`, `SA/季调`, `(Feb)` -> `(2月)`).
- `format_macro_kv_zh(raw_kv)` formatting Longbridge `data_kv` pairs as
  `前值 X · 预期 Y · 公布值 Z` (omitting missing keys).
- `parse_macro_kv(text)` extracting `(previous, estimate, actual)` from both Chinese
  (`前值/预期/公布值`) and legacy English (`Previous/Estimate|Forecast/Actual`) text.
"""

from __future__ import annotations

import html
import re

_HTML_TAG_RE = re.compile(r"<[^>]+>")
_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]")
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_LATIN_WORD_RE = re.compile(r"[A-Za-z]{2,}")
_COUNTRY_PREFIX_RE = re.compile(
    r"^\s*(?:United\s+States|U\.S\.A\.|U\.S\.|US)\s*[,:\-–—]?\s+",
    re.IGNORECASE,
)

# Canonical Tier-1/2 US macro indicator dictionary (49 explicit entries covering all 44+
# blueprint releases across inflation, employment, monetary/treasury, growth/PMI, and housing).
# Ordered longest-first at module load time so specific phrases (e.g. Core CPI, Core PCE,
# Core Retail Sales) always beat shorter prefixes (CPI, PCE, Retail Sales).
_RAW_MACRO_ZH_ENTRIES: tuple[tuple[str, str, str], ...] = (
    # --- 通胀 (10) ---
    (
        "Core CPI",
        r"(?<![A-Za-z0-9])Core\s+(?:CPI|Consumer\s+Price\s+Index)(?![A-Za-z0-9])",
        "核心 CPI",
    ),
    (
        "CPI",
        r"(?<![A-Za-z0-9])(?:CPI|Consumer\s+Price\s+Index)(?![A-Za-z0-9])",
        "CPI 消费者物价指数",
    ),
    (
        "Core PCE Price Index",
        r"(?<![A-Za-z0-9])Core\s+(?:PCE(?:\s+Price\s+Index)?|Personal\s+Consumption\s+Expenditures?(?:\s+Price\s+Index)?)(?![A-Za-z0-9])",
        "核心 PCE 物价指数",
    ),
    (
        "PCE Price Index",
        r"(?<![A-Za-z0-9])(?:PCE(?:\s+Price\s+Index)?|Personal\s+Consumption\s+Expenditures?(?:\s+Price\s+Index)?)(?![A-Za-z0-9])",
        "PCE 物价指数",
    ),
    (
        "Core PPI",
        r"(?<![A-Za-z0-9])Core\s+(?:PPI|Producer\s+Price\s+Index)(?![A-Za-z0-9])",
        "核心 PPI",
    ),
    (
        "PPI",
        r"(?<![A-Za-z0-9])(?:PPI|Producer\s+Price\s+Index)(?![A-Za-z0-9])",
        "PPI 生产者物价指数",
    ),
    (
        "Import Price Index",
        r"(?<![A-Za-z0-9])Import\s+Price(?:\s+Index)?(?![A-Za-z0-9])",
        "进口物价指数",
    ),
    (
        "Export Price Index",
        r"(?<![A-Za-z0-9])Export\s+Price(?:\s+Index)?(?![A-Za-z0-9])",
        "出口物价指数",
    ),
    (
        "Michigan 1Y Inflation Expectations",
        r"(?<![A-Za-z0-9])(?:Michigan\s+)?1\s*(?:-?\s*Y(?:ear)?|yr)\s+Inflation\s+Expectations?(?![A-Za-z0-9])",
        "密歇根 1 年通胀预期",
    ),
    (
        "Michigan 5Y Inflation Expectations",
        r"(?<![A-Za-z0-9])(?:Michigan\s+)?5\s*(?:-?\s*Y(?:ear)?|yr)\s+Inflation\s+Expectations?(?![A-Za-z0-9])",
        "密歇根 5 年通胀预期",
    ),
    # --- 就业 (8) ---
    (
        "Nonfarm Payrolls",
        r"(?<![A-Za-z0-9])(?:Non[\s-]?Farm\s+Payrolls?|NFP)(?![A-Za-z0-9])",
        "非农就业人数 (NFP)",
    ),
    (
        "Private Payrolls",
        r"(?<![A-Za-z0-9])(?:Non[\s-]?Farm\s+)?Private\s+Payrolls?(?![A-Za-z0-9])",
        "私营部门就业",
    ),
    (
        "Unemployment Rate",
        r"(?<![A-Za-z0-9])Unemployment\s+Rate(?![A-Za-z0-9])",
        "失业率",
    ),
    (
        "Average Hourly Earnings",
        r"(?<![A-Za-z0-9])Average\s+Hourly\s+Earnings(?![A-Za-z0-9])",
        "平均时薪",
    ),
    (
        "Initial Jobless Claims",
        r"(?<![A-Za-z0-9])Initial\s+Jobless\s+Claims(?![A-Za-z0-9])",
        "初请失业金人数",
    ),
    (
        "Continuing Jobless Claims",
        r"(?<![A-Za-z0-9])Continuing\s+Jobless\s+Claims(?![A-Za-z0-9])",
        "续请失业金人数",
    ),
    (
        "JOLTS Job Openings",
        r"(?<![A-Za-z0-9])JOLTS\s+Job\s+Openings(?![A-Za-z0-9])",
        "JOLTS 职位空缺",
    ),
    (
        "ADP Employment Change",
        r"(?<![A-Za-z0-9])ADP\s+(?:Employment\s+Change|Non[\s-]?Farm\s+Employment(?:\s+Change)?)(?![A-Za-z0-9])",
        "ADP 小非农就业",
    ),
    # --- 货币/国债 (10) ---
    (
        "FOMC Interest Rate Decision",
        r"(?<![A-Za-z0-9])(?:FOMC|Fed(?:eral\s+Reserve)?)\s+Interest\s+Rate\s+Decision(?![A-Za-z0-9])",
        "美联储 FOMC 利率决议",
    ),
    (
        "FOMC Minutes",
        r"(?<![A-Za-z0-9])(?:FOMC|Fed(?:eral\s+Reserve)?)\s+(?:Meeting\s+)?Minutes(?![A-Za-z0-9])",
        "FOMC 会议纪要",
    ),
    (
        "Fed Chair Powell",
        r"(?<![A-Za-z0-9])(?:Fed\s+Chair\s+)?Powell\s+(?:Speaks?|Speech|Testimony|Press\s+Conference)(?![A-Za-z0-9])|(?<![A-Za-z0-9])Fed\s+Chair\s+Powell(?![A-Za-z0-9])",
        "鲍威尔讲话",
    ),
    (
        "Fed Balance Sheet",
        r"(?<![A-Za-z0-9])(?:Fed(?:eral\s+Reserve)?)\s+Balance\s+Sheet(?![A-Za-z0-9])",
        "美联储资产负债表",
    ),
    (
        "2Y Treasury Auction",
        r"(?<![A-Za-z0-9])2[\s-]*(?:Y|Year|Yr)(?:\s+Note)?\s+(?:Treasury\s+)?Auction(?![A-Za-z0-9])",
        "2 年期美债拍卖",
    ),
    (
        "5Y Treasury Auction",
        r"(?<![A-Za-z0-9])5[\s-]*(?:Y|Year|Yr)(?:\s+Note)?\s+(?:Treasury\s+)?Auction(?![A-Za-z0-9])",
        "5 年期美债拍卖",
    ),
    (
        "10Y Treasury Auction",
        r"(?<![A-Za-z0-9])10[\s-]*(?:Y|Year|Yr)(?:\s+Note)?\s+(?:Treasury\s+)?Auction(?![A-Za-z0-9])",
        "10 年期美债拍卖",
    ),
    (
        "30Y Treasury Auction",
        r"(?<![A-Za-z0-9])30[\s-]*(?:Y|Year|Yr)(?:\s+Bond)?\s+(?:Treasury\s+)?Auction(?![A-Za-z0-9])",
        "30 年期美债拍卖",
    ),
    (
        "Fed Budget/Treasury Statement",
        r"(?<![A-Za-z0-9])(?:Monthly\s+)?(?:Federal|Fed)\s+Budget(?:\s+Balance|\s+Statement)?(?![A-Za-z0-9])|(?<![A-Za-z0-9])(?:Monthly\s+)?Treasury\s+Statement(?![A-Za-z0-9])",
        "美国财政预算收支",
    ),
    (
        "TIC Net Long-Term Flows",
        r"(?<![A-Za-z0-9])TIC\s+Net\s+Long[\s-]?Term\s+(?:TIC\s+)?Flows(?![A-Za-z0-9])|(?<![A-Za-z0-9])TIC\s+Flows(?![A-Za-z0-9])",
        "国际资本流动 (TIC)",
    ),
    # --- 增长/景气 (12) ---
    (
        "GDP",
        r"(?<![A-Za-z0-9])(?:GDP|Gross\s+Domestic\s+Product)(?:\s+Growth\s+Rate|\s+Price\s+Index)?(?![A-Za-z0-9])",
        "美国 GDP 增速",
    ),
    (
        "Core Retail Sales",
        r"(?<![A-Za-z0-9])Core\s+Retail\s+Sales(?![A-Za-z0-9])",
        "核心零售销售",
    ),
    (
        "Retail Sales",
        r"(?<![A-Za-z0-9])Retail\s+Sales(?![A-Za-z0-9])",
        "零售销售",
    ),
    (
        "ISM Manufacturing PMI",
        r"(?<![A-Za-z0-9])ISM\s+(?:Manufacturing|Mfg)\s+PMI(?![A-Za-z0-9])",
        "ISM 制造业 PMI",
    ),
    (
        "ISM Services PMI",
        r"(?<![A-Za-z0-9])ISM\s+(?:Services|Non[\s-]?Manufacturing)\s+PMI(?![A-Za-z0-9])",
        "ISM 服务业 PMI",
    ),
    (
        "S&P Global Manufacturing PMI",
        r"(?<![A-Za-z0-9])S&P\s+Global\s+(?:Manufacturing|Mfg)\s+PMI(?![A-Za-z0-9])",
        "标普全球制造业 PMI",
    ),
    (
        "S&P Global Services PMI",
        r"(?<![A-Za-z0-9])S&P\s+Global\s+Services\s+PMI(?![A-Za-z0-9])",
        "标普全球服务业 PMI",
    ),
    (
        "Durable Goods Orders",
        r"(?<![A-Za-z0-9])(?:Core\s+)?Durable\s+Goods\s+Orders(?![A-Za-z0-9])",
        "耐用品订单",
    ),
    (
        "Industrial Production",
        r"(?<![A-Za-z0-9])Industrial\s+Production(?![A-Za-z0-9])",
        "工业产出",
    ),
    (
        "Capacity Utilization",
        r"(?<![A-Za-z0-9])Capacity\s+Utilization(?:\s+Rate)?(?![A-Za-z0-9])",
        "产能利用率",
    ),
    (
        "Factory Orders",
        r"(?<![A-Za-z0-9])Factory\s+Orders(?![A-Za-z0-9])",
        "工厂订单",
    ),
    (
        "Wholesale Inventories",
        r"(?<![A-Za-z0-9])Wholesale\s+Inventories(?![A-Za-z0-9])",
        "批发库存",
    ),
    # --- 地产/信心/贸易 (11) ---
    (
        "Housing Starts",
        r"(?<![A-Za-z0-9])Housing\s+Starts(?![A-Za-z0-9])",
        "新屋开工",
    ),
    (
        "Building Permits",
        r"(?<![A-Za-z0-9])Building\s+Permits(?![A-Za-z0-9])",
        "营建许可",
    ),
    (
        "Existing Home Sales",
        r"(?<![A-Za-z0-9])Existing\s+Home\s+Sales(?![A-Za-z0-9])",
        "成屋销售",
    ),
    (
        "New Home Sales",
        r"(?<![A-Za-z0-9])New\s+Home\s+Sales(?![A-Za-z0-9])",
        "新屋销售",
    ),
    (
        "Pending Home Sales",
        r"(?<![A-Za-z0-9])Pending\s+Home\s+Sales(?![A-Za-z0-9])",
        "成屋签约销售",
    ),
    (
        "Case-Shiller Home Price",
        r"(?<![A-Za-z0-9])(?:S&P\s*/?\s*)?Case[\s-]Shiller\s+Home\s+Price(?:\s+Index)?(?![A-Za-z0-9])",
        "凯斯-席勒房价指数",
    ),
    (
        "CB Consumer Confidence",
        r"(?<![A-Za-z0-9])(?:CB|Conference\s+Board)\s+Consumer\s+Confidence(?:\s+Index)?(?![A-Za-z0-9])",
        "谘商会消费者信心",
    ),
    (
        "Consumer Sentiment",
        r"(?<![A-Za-z0-9])(?:Michigan\s+|UoM\s+)?Consumer\s+Sentiment(?:\s+Index)?(?![A-Za-z0-9])",
        "密歇根消费者信心",
    ),
    (
        "Trade Balance",
        r"(?<![A-Za-z0-9])Trade\s+Balance(?![A-Za-z0-9])",
        "贸易帐",
    ),
    (
        "Philadelphia Fed Mfg",
        r"(?<![A-Za-z0-9])(?:Philadelphia|Philly)\s+Fed\s+(?:Manufacturing|Mfg)(?:\s+(?:Index|Survey))?(?![A-Za-z0-9])",
        "费城联储制造业指数",
    ),
    (
        "Empire State Mfg",
        r"(?<![A-Za-z0-9])(?:NY\s+)?Empire\s+State\s+(?:Manufacturing|Mfg)(?:\s+(?:Index|Survey))?(?![A-Za-z0-9])",
        "纽约联储制造业指数",
    ),
)

MACRO_ZH_ENTRIES: tuple[tuple[str, str], ...] = tuple(
    (label, zh)
    for label, _, zh in sorted(
        _RAW_MACRO_ZH_ENTRIES,
        key=lambda row: len(row[0]),
        reverse=True,
    )
)

_COMPILED_INDICATORS: tuple[tuple[str, re.Pattern[str], str], ...] = tuple(
    (label, re.compile(pattern, re.IGNORECASE), zh)
    for label, pattern, zh in sorted(
        _RAW_MACRO_ZH_ENTRIES,
        key=lambda row: (len(row[0]), len(row[1])),
        reverse=True,
    )
)

_MONTH_MAP: dict[str, str] = {
    "jan": "1月",
    "january": "1月",
    "feb": "2月",
    "february": "2月",
    "mar": "3月",
    "march": "3月",
    "apr": "4月",
    "april": "4月",
    "may": "5月",
    "jun": "6月",
    "june": "6月",
    "jul": "7月",
    "july": "7月",
    "aug": "8月",
    "august": "8月",
    "sep": "9月",
    "sept": "9月",
    "september": "9月",
    "oct": "10月",
    "october": "10月",
    "nov": "11月",
    "november": "11月",
    "dec": "12月",
    "december": "12月",
}

_MODIFIER_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"(?<![A-Za-z0-9])MoM(?![A-Za-z0-9])|(?<![A-Za-z0-9])m/m(?![A-Za-z0-9])", re.I),
        "环比",
    ),
    (
        re.compile(r"(?<![A-Za-z0-9])YoY(?![A-Za-z0-9])|(?<![A-Za-z0-9])y/y(?![A-Za-z0-9])", re.I),
        "同比",
    ),
    (
        re.compile(r"(?<![A-Za-z0-9])QoQ(?![A-Za-z0-9])|(?<![A-Za-z0-9])q/q(?![A-Za-z0-9])", re.I),
        "季环比",
    ),
    (re.compile(r"(?<![A-Za-z0-9])(?:Preliminary|Prelim\.?)(?![A-Za-z0-9])", re.I), "初值"),
    (re.compile(r"(?<![A-Za-z0-9])Final(?![A-Za-z0-9])", re.I), "终值"),
    (re.compile(r"(?<![A-Za-z0-9])(?:Revised|Rev\.?)(?![A-Za-z0-9])", re.I), "修正值"),
    (re.compile(r"(?<![A-Za-z0-9])SA(?![A-Za-z0-9])", re.I), "季调"),
)

_MONTH_PAREN_RE = re.compile(
    r"\(\s*(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t|tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\s*\)",
    re.IGNORECASE,
)

_QUARTER_RE = re.compile(r"(?<![A-Za-z0-9])(Q[1-4])(?![A-Za-z0-9])", re.IGNORECASE)
_KV_VALUE_TOKEN = r"([-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:\s*(?:%|[KMBT]))?|--|—)"
_KV_VALUE_END = (
    r"(?=$|[\s,，·|;；、)）]|(?:\.(?!\d))|"
    r"(?:前值|预期|公布值|Previous|Estimate|Forecast|Actual))"
)
_KV_PREV_RE = re.compile(
    rf"(?:前值|(?<![A-Za-z])Previous)\s*[:：]?\s*{_KV_VALUE_TOKEN}{_KV_VALUE_END}",
    re.IGNORECASE,
)
_KV_EST_RE = re.compile(
    rf"(?:预期|(?<![A-Za-z])(?:Estimate|Forecast))\s*[:：]?\s*{_KV_VALUE_TOKEN}{_KV_VALUE_END}",
    re.IGNORECASE,
)
_KV_ACT_RE = re.compile(
    rf"(?:公布值|(?<![A-Za-z])Actual)\s*[:：]?\s*{_KV_VALUE_TOKEN}{_KV_VALUE_END}",
    re.IGNORECASE,
)


def _clean_kv_text(raw: object) -> str:
    if raw is None:
        return ""
    else:
        pass
    unescaped = html.unescape(str(raw))
    no_html = _HTML_TAG_RE.sub(" ", unescaped)
    no_zw = _ZERO_WIDTH_RE.sub("", no_html)
    no_ctrl = _CONTROL_CHAR_RE.sub(" ", no_zw)
    return " ".join(no_ctrl.split())


def has_cjk(text: str) -> bool:
    """Return True when `text` contains at least one CJK Unified Ideograph."""
    return _CJK_RE.search(text) is not None


def has_latin_word(text: str) -> bool:
    """Return True when `text` contains an ASCII alphabetic word of length >= 2."""
    return _LATIN_WORD_RE.search(text) is not None


def localize_macro_title(raw_title: str) -> tuple[str, bool]:
    """Translate a US macro calendar indicator title deterministically via Layer 1 dict.

    Returns `(localized_title, matched_dict)`:
    - When a canonical indicator matches, returns the Chinese title with preserved modifiers
      (`环比`, `同比`, `季环比`, `初值`, `终值`, `修正值`, `季调`, `(2月)`) and `True`.
    - When no canonical indicator matches, returns `(raw_title, False)`.
    """
    cleaned = _clean_kv_text(raw_title)
    if not cleaned:
        return "", False
    else:
        pass
    if has_cjk(cleaned) and not has_latin_word(cleaned):
        return cleaned, True
    else:
        pass

    working = _COUNTRY_PREFIX_RE.sub("", cleaned)
    matched_zh: str | None = None
    matched_label: str | None = None
    matched_span: tuple[int, int] | None = None

    for label, pattern, zh in _COMPILED_INDICATORS:
        hit = pattern.search(working)
        if hit is not None:
            matched_zh = zh
            matched_label = label
            matched_span = hit.span()
            break
        else:
            pass

    if matched_zh is None or matched_span is None:
        return cleaned, False
    else:
        pass

    # Distinguish "Core Durable Goods Orders" without adding a separate dict key.
    matched_slice = working[matched_span[0] : matched_span[1]]
    if matched_label == "Durable Goods Orders" and re.match(r"(?i)^core\s+", matched_slice):
        matched_zh = "核心耐用品订单"
    else:
        pass

    remainder = f"{working[: matched_span[0]]} {working[matched_span[1] :]}"
    modifiers: list[str] = []

    for mod_re, mod_zh in _MODIFIER_PATTERNS:
        if mod_re.search(remainder) is not None:
            modifiers.append(mod_zh)
            remainder = mod_re.sub(" ", remainder)
        else:
            pass

    month_suffixes: list[str] = []
    for m_hit in _MONTH_PAREN_RE.finditer(remainder):
        m_zh = _MONTH_MAP.get(m_hit.group(1).lower())
        if m_zh is not None:
            month_suffixes.append(f"({m_zh})")
        else:
            pass
    remainder = _MONTH_PAREN_RE.sub(" ", remainder)

    quarter_suffixes: list[str] = []
    for q_hit in _QUARTER_RE.finditer(remainder):
        quarter_suffixes.append(q_hit.group(1).upper())
    remainder = _QUARTER_RE.sub(" ", remainder)

    # Collapse punctuation/separators left after consuming indicator & modifiers.
    tail = re.sub(r"\(\s*\)", " ", remainder)
    tail = re.sub(r"^[\s,;:|\-–—/]+|[\s,;:|\-–—/]+$", "", tail)
    tail = " ".join(tail.split())

    parts: list[str] = [matched_zh]
    if quarter_suffixes:
        parts.extend(quarter_suffixes)
    else:
        pass
    if modifiers:
        parts.extend(modifiers)
    else:
        pass
    if month_suffixes:
        parts.extend(month_suffixes)
    else:
        pass
    if tail:
        parts.append(tail)
    else:
        pass
    return " ".join(parts), True


def format_macro_kv_zh(raw_kv: object) -> str:
    """Format Longbridge `data_kv` list into `前值 X · 预期 Y · 公布值 Z`."""
    if not isinstance(raw_kv, list):
        return ""
    else:
        pass
    values: dict[str, str] = {}
    for pair in raw_kv:
        if not isinstance(pair, dict):
            continue
        else:
            pass
        key_clean = _clean_kv_text(pair.get("key")).lower()
        val_clean = _clean_kv_text(pair.get("value"))
        if not val_clean:
            continue
        else:
            pass
        if key_clean == "previous":
            values["previous"] = val_clean
        elif key_clean in ("estimate", "forecast"):
            values["estimate"] = val_clean
        elif key_clean == "actual":
            values["actual"] = val_clean
        else:
            pass
    ordered = (
        ("previous", "前值"),
        ("estimate", "预期"),
        ("actual", "公布值"),
    )
    parts = [f"{label} {values[key]}" for key, label in ordered if key in values]
    return " · ".join(parts)


def _extract_kv_value(pattern: re.Pattern[str], text: str) -> str | None:
    match = pattern.search(text)
    if match is None:
        return None
    else:
        pass
    cleaned = match.group(1).strip().strip(".,;；:：")
    if cleaned:
        return cleaned
    else:
        return None


def parse_macro_kv(text: str) -> tuple[str | None, str | None, str | None]:
    """Parse `(previous, estimate, actual)` from Chinese or legacy English macro summaries."""
    if not text:
        return None, None, None
    else:
        pass
    prev_val = _extract_kv_value(_KV_PREV_RE, text)
    est_val = _extract_kv_value(_KV_EST_RE, text)
    act_val = _extract_kv_value(_KV_ACT_RE, text)
    return prev_val, est_val, act_val
