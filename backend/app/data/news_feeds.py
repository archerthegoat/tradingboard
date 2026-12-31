"""Live News & Macro Calendar Aggregation Pipeline (RSS + Longbridge CLI).

Collects untrusted external macro news and US economic calendar items from:
- Official RSS feeds (Federal Reserve press releases, CNBC Economy, CNBC Top News)
- Longbridge CLI `finance-calendar macrodata` (US Tier-1/2 releases within +/- 72h)
- Longbridge CLI `news <SYMBOL>.US` (SPY / QQQ market headlines within 72h)

Security & resilience:
- Hard size limit (`MAX_RSS_BYTES`) and case-insensitive DOCTYPE/ENTITY guard BEFORE XML parsing.
- Resilient `_decode_cli_json` scanner skips update banners printed before or after JSON output.
- Every candidate item is sanitized and validated individually via `NewsBriefInput`; one invalid
  or privacy-lint-failing item is dropped cleanly without aborting the rest of the batch.
- Partial source failures are isolated into `errors` so healthy sources still flow through.
"""

from __future__ import annotations

import html
import logging
import re
import xml.etree.ElementTree as ET
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import urlparse

import httpx
from pydantic import ValidationError

from app.data.longbridge import _decode_cli_json, run_cli
from app.domain import macro_zh
from app.screens import news as news_screen
from app.screens.news import (
    MAX_SOURCE_URL_LEN,
    MAX_SUMMARY_LEN,
    MAX_TITLE_LEN,
    NewsBriefInput,
    NewsCatalystType,
    NewsPillar,
    NewsProvenance,
    PreparedNewsBrief,
    _sanitize_text,
)

MAX_RSS_BYTES = 1_500_000
FEED_WINDOW_HOURS = 72
_RSS_TIMEOUT_SECONDS = 20.0
_MAX_ERROR_LEN = 240
logger = logging.getLogger(__name__)

RSS_FALLBACK_URLS: dict[str, tuple[str, ...]] = {
    "FED_PRESS": ("https://www.federalreserve.gov/feeds/press_monetary.xml",),
}

RSS_FEEDS: tuple[tuple[str, str, str, NewsCatalystType, NewsProvenance], ...] = (
    (
        "FED_PRESS",
        "Federal Reserve",
        "https://www.federalreserve.gov/feeds/press_all.xml",
        "policy",
        "fact",
    ),
    (
        "CNBC_ECON",
        "CNBC Economy",
        "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=20910258",
        "macro",
        "fact",
    ),
    (
        "CNBC_TOP",
        "CNBC Top News",
        "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100003114",
        "macro",
        "mixed",
    ),
)

_LOW_SIGNAL_AUCTION_RE = re.compile(
    r"bill\s+auction|4\s*-?\s*w(?:eek)?|8\s*-?\s*w(?:eek)?|13\s*-?\s*w(?:eek)?|"
    r"26\s*-?\s*w(?:eek)?|52\s*-?\s*w(?:eek)?|accepted\s+bids|total\s+competitive",
    re.IGNORECASE,
)

_TIER1_MACRO_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?<![a-z0-9])(?:fomc|fed|federal reserve)(?![a-z0-9])", re.IGNORECASE),
    re.compile(r"(?<![a-z0-9])cpi(?![a-z0-9])", re.IGNORECASE),
    re.compile(r"(?<![a-z0-9])pce(?![a-z0-9])", re.IGNORECASE),
    re.compile(r"(?<![a-z0-9])(?:nfp|non-?farm|payrolls?)(?![a-z0-9])", re.IGNORECASE),
    re.compile(r"(?<![a-z0-9])gdp(?![a-z0-9])", re.IGNORECASE),
    re.compile(r"(?<![a-z0-9])ppi(?![a-z0-9])", re.IGNORECASE),
    re.compile(r"(?<![a-z0-9])ism(?![a-z0-9])", re.IGNORECASE),
    re.compile(r"retail\s+sales", re.IGNORECASE),
    re.compile(r"jobless\s+claims", re.IGNORECASE),
    re.compile(r"(?<![a-z0-9])unemployment(?![a-z0-9])", re.IGNORECASE),
    re.compile(r"(?:10-?year\s+note|30-?year\s+bond)", re.IGNORECASE),
)

_CANONICAL_CODE_PATTERNS: tuple[tuple[str, tuple[re.Pattern[str], ...]], ...] = (
    (
        "fomc",
        (
            re.compile(r"(?<![a-z0-9])fomc(?![a-z0-9])", re.IGNORECASE),
            re.compile(
                r"(?<![a-z0-9])fed(?:eral reserve)?\s+(?:rate|decision|meeting|policy)(?![a-z0-9])",
                re.IGNORECASE,
            ),
            re.compile(r"interest\s+rate\s+decision", re.IGNORECASE),
        ),
    ),
    (
        "cpi",
        (
            re.compile(r"(?<![a-z0-9])cpi(?![a-z0-9])", re.IGNORECASE),
            re.compile(r"consumer\s+price\s+index", re.IGNORECASE),
        ),
    ),
    (
        "pce",
        (
            re.compile(r"(?<![a-z0-9])pce(?![a-z0-9])", re.IGNORECASE),
            re.compile(r"personal\s+consumption\s+expenditures?", re.IGNORECASE),
        ),
    ),
    (
        "nfp",
        (
            re.compile(
                r"(?<![a-z0-9])(?:nfp|non-?farm\s+payrolls?|payrolls?)(?![a-z0-9])",
                re.IGNORECASE,
            ),
        ),
    ),
)

_PILLAR_RULES: tuple[tuple[NewsPillar, re.Pattern[str]], ...] = (
    (
        "rates",
        re.compile(
            r"(?<![a-z0-9])(?:fomc|fed|federal reserve|powell|cpi|pce|ppi|inflation|"
            r"treasury|yields?|rate cut|rate hike|dot plot|monetary policy|t-bill|bond|auction)"
            r"(?![a-z0-9])",
            re.IGNORECASE,
        ),
    ),
    (
        "credit",
        re.compile(
            r"(?<![a-z0-9])(?:credit|spreads?|high yield|default|bankrupt\w*|downgrade|"
            r"liquidity|repo|collateral|bank(?:s|ing)?|loans?|debt)(?![a-z0-9])",
            re.IGNORECASE,
        ),
    ),
    (
        "vol",
        re.compile(
            r"(?<![a-z0-9])(?:vix|volatility|sell-?off|crash|panic|hedg\w*|options?|"
            r"gamma|tail risk|circuit breaker)(?![a-z0-9])",
            re.IGNORECASE,
        ),
    ),
    (
        "trend",
        re.compile(
            r"(?:s&p\s*500|(?<![a-z0-9])(?:nasdaq|dow|rally|bull|bear|earnings|gdp|nfp|"
            r"payrolls?|jobs?|unemployment|retail sales|ism|pmi|consumer)(?![a-z0-9]))",
            re.IGNORECASE,
        ),
    ),
)


def client() -> httpx.Client:
    """Create a read-only HTTP client for public RSS feeds."""
    return httpx.Client(
        headers={
            "User-Agent": (
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 TradingBoard/2.0"
            ),
            "Accept": (
                "application/rss+xml, application/atom+xml, application/xml, "
                "text/xml;q=0.9, */*;q=0.8"
            ),
        },
        follow_redirects=True,
        timeout=_RSS_TIMEOUT_SECONDS,
    )


def _truncate(text: str, max_len: int) -> str:
    if len(text) <= max_len:
        return text
    else:
        return text[: max_len - 1].rstrip() + "…"


def _clean_untrusted(raw: object) -> str:
    if raw is None:
        return ""
    else:
        return _sanitize_text(html.unescape(str(raw)))


def _safe_https_url(raw: object) -> str | None:
    if raw is None:
        return None
    else:
        pass
    cleaned = str(raw).strip()
    if not cleaned or len(cleaned) > MAX_SOURCE_URL_LEN:
        return None
    else:
        pass
    if any(ch.isspace() for ch in cleaned):
        return None
    else:
        pass
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() != "https" or not parsed.netloc:
        return None
    else:
        return cleaned


def _local_name(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[-1].lower()
    else:
        return tag.lower()


def _to_utc_iso(dt: datetime) -> str:
    utc_dt = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    return utc_dt.isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse_datetime_any(raw: object) -> datetime | None:
    if raw is None:
        return None
    else:
        pass
    text = str(raw).strip()
    if not text:
        return None
    else:
        pass

    # Try ISO-8601 first (handles `Z` suffix and bare `YYYY-MM-DD`).
    iso_candidate = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    try:
        dt = datetime.fromisoformat(iso_candidate)
        return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    except ValueError:
        pass

    # Fall back to RFC-2822 (standard RSS `<pubDate>` format).
    try:
        dt_rfc = parsedate_to_datetime(text)
    except (TypeError, ValueError):
        return None
    if dt_rfc is None:
        return None
    else:
        return dt_rfc.replace(tzinfo=UTC) if dt_rfc.tzinfo is None else dt_rfc.astimezone(UTC)


def _derive_pillar(text: str) -> NewsPillar:
    for pillar, pattern in _PILLAR_RULES:
        if pattern.search(text) is not None:
            return pillar
        else:
            pass
    return "cross"


def _canonical_event_codes(text: str) -> list[str]:
    codes: list[str] = []
    for code, patterns in _CANONICAL_CODE_PATTERNS:
        if any(pat.search(text) is not None for pat in patterns):
            codes.append(code)
        else:
            pass
    return codes


def _is_tier1_macro(text: str) -> bool:
    if _LOW_SIGNAL_AUCTION_RE.search(text) is not None:
        return False
    else:
        return any(pat.search(text) is not None for pat in _TIER1_MACRO_PATTERNS)


def _classify_macro_importance(
    text: str,
    *,
    is_policy: bool = False,
    has_codes: bool = False,
) -> int:
    if _LOW_SIGNAL_AUCTION_RE.search(text) is not None:
        return 1
    elif is_policy or has_codes or _is_tier1_macro(text):
        return 3
    else:
        return 2


def _extract_entry_text(entry: ET.Element, names: tuple[str, ...]) -> str:
    by_name: dict[str, str] = {}
    for child in entry:
        key = _local_name(child.tag)
        if key not in by_name:
            text_val = "".join(child.itertext())
            if text_val.strip():
                by_name[key] = text_val
            else:
                pass
        else:
            pass
    for name in names:
        found = by_name.get(name)
        if found:
            return found
        else:
            pass
    return ""


def _extract_entry_link(entry: ET.Element) -> str | None:
    fallback_href: str | None = None
    for child in entry:
        if _local_name(child.tag) != "link":
            continue
        else:
            pass
        text_link = (child.text or "").strip()
        if text_link:
            return text_link
        else:
            pass
        href = (child.attrib.get("href") or "").strip()
        if href:
            rel = (child.attrib.get("rel") or "alternate").strip().lower()
            if rel == "alternate":
                return href
            elif fallback_href is None:
                fallback_href = href
            else:
                pass
        else:
            pass
    return fallback_href


def _parse_rss_xml_prepared(
    raw_bytes: bytes,
    *,
    source_name: str,
    catalyst_type: NewsCatalystType,
    provenance: NewsProvenance,
    now: datetime,
    max_age_hours: int = FEED_WINDOW_HOURS,
    limit: int = 12,
) -> list[PreparedNewsBrief]:
    """Safely parse RSS 2.0 / Atom XML bytes into `PreparedNewsBrief` items."""
    if len(raw_bytes) > MAX_RSS_BYTES:
        raise ValueError(f"RSS 响应体积超过上限 {MAX_RSS_BYTES} 字节（实际 {len(raw_bytes)}）")
    else:
        pass

    lowered = raw_bytes.lower()
    lowered_compact = lowered.replace(b"\x00", b"")
    if (
        b"<!doctype" in lowered
        or b"<!entity" in lowered
        or b"<!doctype" in lowered_compact
        or b"<!entity" in lowered_compact
    ):
        raise ValueError("RSS XML 拒绝包含 DOCTYPE 或 ENTITY 声明")
    else:
        pass

    if limit <= 0:
        return []
    else:
        pass

    try:
        root = ET.fromstring(raw_bytes)
    except ET.ParseError as exc:
        raise ValueError(f"RSS XML 解析失败：{exc}") from exc

    now_utc = now.replace(tzinfo=UTC) if now.tzinfo is None else now.astimezone(UTC)
    now_iso = _to_utc_iso(now_utc)
    cutoff_utc = now_utc - timedelta(hours=max(0, int(max_age_hours)))

    entries = [elem for elem in root.iter() if _local_name(elem.tag) in ("item", "entry")]
    out: list[PreparedNewsBrief] = []
    for entry in entries:
        if len(out) >= limit:
            break
        else:
            pass
        raw_title = _extract_entry_text(entry, ("title",))
        orig_title = _truncate(_clean_untrusted(raw_title), MAX_TITLE_LEN)
        if not orig_title:
            continue
        else:
            pass

        raw_date = _extract_entry_text(entry, ("pubdate", "published", "updated", "date"))
        pub_dt = _parse_datetime_any(raw_date)
        if pub_dt is None or pub_dt < cutoff_utc:
            continue
        else:
            pass

        raw_summary = _extract_entry_text(entry, ("description", "summary", "content", "encoded"))
        orig_summary = _truncate(_clean_untrusted(raw_summary), MAX_SUMMARY_LEN)
        if not orig_summary:
            orig_summary = _truncate(orig_title, MAX_SUMMARY_LEN)
        else:
            pass

        pub_iso = _to_utc_iso(pub_dt)
        dh = news_screen.compute_brief_dedup_hash("macro", None, pub_iso, orig_title)
        raw_link = _extract_entry_link(entry)
        safe_url = _safe_https_url(raw_link)
        combined_text = f"{orig_title} {orig_summary}"
        codes = _canonical_event_codes(combined_text)
        tags = ["rss", *codes]
        importance = _classify_macro_importance(
            combined_text,
            is_policy=(catalyst_type == "policy"),
        )
        title_zh, dict_hit = macro_zh.localize_macro_title(orig_title)
        display_title = _truncate(
            _clean_untrusted(title_zh if dict_hit else orig_title), MAX_TITLE_LEN
        )

        try:
            brief = NewsBriefInput(
                scope="macro",
                symbol=None,
                pillar=_derive_pillar(combined_text),
                catalyst_type=catalyst_type,
                sentiment=0,
                importance=importance,
                title=display_title,
                summary=orig_summary,
                tags=tags,
                source_name=source_name,
                source_url=safe_url,
                published_at=pub_iso,
                dedup_hash=dh,
                provenance=provenance,
            )
        except ValidationError:
            continue
        if dict_hit:
            out.append(
                PreparedNewsBrief(
                    brief=brief,
                    dedup_hash=dh,
                    title_en=orig_title,
                    summary_en=orig_summary,
                    lang="zh",
                    translated_at=now_iso,
                    dict_covered=True,
                )
            )
        else:
            is_zh = macro_zh.has_cjk(orig_title)
            out.append(
                PreparedNewsBrief(
                    brief=brief,
                    dedup_hash=dh,
                    title_en=None if is_zh else orig_title,
                    summary_en=None if is_zh else orig_summary,
                    lang="zh" if is_zh else "en",
                    translated_at=None,
                    dict_covered=False,
                )
            )
    return out


def parse_rss_xml(
    raw_bytes: bytes,
    *,
    source_name: str,
    catalyst_type: NewsCatalystType,
    provenance: NewsProvenance,
    now: datetime,
    max_age_hours: int = FEED_WINDOW_HOURS,
    limit: int = 12,
) -> list[NewsBriefInput]:
    """Safely parse RSS 2.0 / Atom XML bytes into validated `NewsBriefInput` items."""
    prepared = _parse_rss_xml_prepared(
        raw_bytes,
        source_name=source_name,
        catalyst_type=catalyst_type,
        provenance=provenance,
        now=now,
        max_age_hours=max_age_hours,
        limit=limit,
    )
    return [entry.brief for entry in prepared]


def _parse_calendar_timestamp(
    info: dict[str, object],
    *,
    fallback_day: str,
) -> datetime | None:
    raw_ts = info.get("datetime")
    if raw_ts is not None and not isinstance(raw_ts, bool):
        ts_text = str(raw_ts).strip()
        if ts_text:
            try:
                ts_val = float(ts_text)
                return datetime.fromtimestamp(ts_val, tz=UTC)
            except (ValueError, TypeError, OverflowError, OSError):
                pass
        else:
            pass
    else:
        pass

    day_str = fallback_day.strip()[:10]
    if len(day_str) != 10:
        return None
    else:
        pass
    time_str = str(info.get("date") or "").strip()
    if re.fullmatch(r"\d{2}:\d{2}", time_str):
        iso_str = f"{day_str}T{time_str}:00Z"
    elif re.fullmatch(r"\d{2}:\d{2}:\d{2}", time_str):
        iso_str = f"{day_str}T{time_str}Z"
    else:
        iso_str = f"{day_str}T00:00:00Z"
    return _parse_datetime_any(iso_str)


def _format_calendar_data_kv_en(raw_kv: object) -> str:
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
        key_clean = _clean_untrusted(pair.get("key")).lower()
        val_clean = _clean_untrusted(pair.get("value"))
        if key_clean in ("previous", "estimate", "forecast", "actual") and val_clean:
            canon_key = "estimate" if key_clean == "forecast" else key_clean
            values[canon_key] = val_clean
        else:
            pass
    ordered_labels = (
        ("previous", "Previous"),
        ("estimate", "Estimate"),
        ("actual", "Actual"),
    )
    parts = [f"{label}: {values[key]}" for key, label in ordered_labels if key in values]
    return " · ".join(parts)


def _format_calendar_data_kv(raw_kv: object) -> str:
    return macro_zh.format_macro_kv_zh(raw_kv)


def _fetch_longbridge_macro_calendar_prepared(
    now: datetime,
    *,
    run: Callable[[list[str]], str] | None = None,
    limit: int = 20,
) -> list[PreparedNewsBrief]:
    """Fetch US macro calendar events within +/- 72h with Layer 1 Chinese localization."""
    if limit <= 0:
        return []
    else:
        pass
    runner = run_cli if run is None else run
    raw_text = runner(["finance-calendar", "macrodata", "--format", "json"])
    decoded = _decode_cli_json(raw_text)
    if not isinstance(decoded, dict):
        raise ValueError("Longbridge macrodata 返回结构无效（期望 JSON 对象）")
    else:
        pass

    day_blocks = decoded.get("list")
    if not isinstance(day_blocks, list):
        return []
    else:
        pass

    now_utc = now.replace(tzinfo=UTC) if now.tzinfo is None else now.astimezone(UTC)
    now_iso = _to_utc_iso(now_utc)
    win_start = now_utc - timedelta(hours=FEED_WINDOW_HOURS)
    win_end = now_utc + timedelta(hours=FEED_WINDOW_HOURS)
    root_day = str(decoded.get("date") or "")

    candidates: list[tuple[int, float, datetime, PreparedNewsBrief]] = []
    for block in day_blocks:
        if not isinstance(block, dict):
            continue
        else:
            pass
        block_day = str(block.get("date") or root_day)
        infos = block.get("infos")
        if not isinstance(infos, list):
            continue
        else:
            pass
        for info in infos:
            if not isinstance(info, dict):
                continue
            else:
                pass
            market = str(info.get("market") or "").strip().upper()
            if market != "US":
                continue
            else:
                pass
            pub_dt = _parse_calendar_timestamp(info, fallback_day=block_day)
            if pub_dt is None or pub_dt < win_start or pub_dt > win_end:
                continue
            else:
                pass
            orig_title = _truncate(_clean_untrusted(info.get("content")), MAX_TITLE_LEN)
            if not orig_title:
                continue
            else:
                pass
            try:
                news_screen._lint_untrusted_text("title", orig_title)
            except ValueError:
                continue

            pub_iso = _to_utc_iso(pub_dt)
            # Critical idempotency invariant: hash original English title BEFORE localization.
            dedup_hash = news_screen.compute_brief_dedup_hash("macro", None, pub_iso, orig_title)

            kv_en = _format_calendar_data_kv_en(info.get("data_kv"))
            kv_zh = macro_zh.format_macro_kv_zh(info.get("data_kv"))
            orig_summary_raw = (
                f"{orig_title} — {kv_en}" if kv_en else f"US macro calendar: {orig_title}"
            )
            orig_summary = _truncate(_clean_untrusted(orig_summary_raw), MAX_SUMMARY_LEN)

            title_zh, dict_hit = macro_zh.localize_macro_title(orig_title)
            display_title = _truncate(
                _clean_untrusted(title_zh if dict_hit else orig_title), MAX_TITLE_LEN
            )
            zh_summary_raw = (
                f"{display_title} — {kv_zh}" if kv_zh else f"美东宏观数据日程：{display_title}"
            )
            display_summary = _truncate(_clean_untrusted(zh_summary_raw), MAX_SUMMARY_LEN)

            codes = _canonical_event_codes(orig_title)
            importance = _classify_macro_importance(orig_title, has_codes=bool(codes))
            tags = ["calendar", *codes]

            try:
                brief = NewsBriefInput(
                    scope="macro",
                    symbol=None,
                    pillar=_derive_pillar(orig_title),
                    catalyst_type="macro",
                    sentiment=0,
                    importance=importance,
                    title=display_title,
                    summary=display_summary,
                    tags=tags,
                    source_name="长桥宏观日程",
                    source_url=None,
                    published_at=pub_iso,
                    dedup_hash=dedup_hash,
                    provenance="fact",
                )
            except ValidationError:
                continue

            if dict_hit:
                prepared = PreparedNewsBrief(
                    brief=brief,
                    dedup_hash=dedup_hash,
                    title_en=orig_title,
                    summary_en=orig_summary,
                    lang="zh",
                    translated_at=now_iso,
                    dict_covered=True,
                )
            else:
                is_zh = macro_zh.has_cjk(orig_title)
                prepared = PreparedNewsBrief(
                    brief=brief,
                    dedup_hash=dedup_hash,
                    title_en=None if is_zh else orig_title,
                    summary_en=None if is_zh else orig_summary,
                    lang="zh" if is_zh else "en",
                    translated_at=None,
                    dict_covered=False,
                )
            dist_sec = abs((pub_dt - now_utc).total_seconds())
            candidates.append((-importance, dist_sec, pub_dt, prepared))

    candidates.sort(key=lambda row: (row[0], row[1], row[2]))
    return [row[3] for row in candidates[:limit]]


def fetch_longbridge_macro_calendar(
    now: datetime,
    *,
    run: Callable[[list[str]], str] | None = None,
    limit: int = 20,
) -> list[NewsBriefInput]:
    """Fetch US macro calendar events within +/- 72h from Longbridge CLI."""
    prepared = _fetch_longbridge_macro_calendar_prepared(now, run=run, limit=limit)
    return [entry.brief for entry in prepared]


def _fetch_longbridge_market_news_prepared(
    now: datetime,
    *,
    symbols: tuple[str, ...] = ("SPY", "QQQ"),
    run: Callable[[list[str]], str] | None = None,
    limit_per_symbol: int = 8,
) -> list[PreparedNewsBrief]:
    """Fetch recent market-proxy headlines (e.g. SPY/QQQ) as `PreparedNewsBrief` items."""
    if limit_per_symbol <= 0:
        return []
    else:
        pass
    runner = run_cli if run is None else run
    now_utc = now.replace(tzinfo=UTC) if now.tzinfo is None else now.astimezone(UTC)
    now_iso = _to_utc_iso(now_utc)
    cutoff_utc = now_utc - timedelta(hours=FEED_WINDOW_HOURS)
    out: list[PreparedNewsBrief] = []

    for sym in symbols:
        sym_clean = sym.strip().upper()
        if not sym_clean:
            continue
        else:
            pass
        raw_text = runner(["news", f"{sym_clean}.US", "--format", "json"])
        decoded = _decode_cli_json(raw_text)
        if not isinstance(decoded, list):
            raise ValueError(f"Longbridge news {sym_clean} 返回结构无效（期望 JSON 数组）")
        else:
            pass
        kept = 0
        for row in decoded:
            if kept >= limit_per_symbol:
                break
            else:
                pass
            if not isinstance(row, dict):
                continue
            else:
                pass
            orig_title = _truncate(_clean_untrusted(row.get("title")), MAX_TITLE_LEN)
            if not orig_title:
                continue
            else:
                pass
            pub_dt = _parse_datetime_any(row.get("published_at"))
            if pub_dt is None or pub_dt < cutoff_utc:
                continue
            else:
                pass
            pub_iso = _to_utc_iso(pub_dt)
            dedup_hash = news_screen.compute_brief_dedup_hash("macro", None, pub_iso, orig_title)
            safe_url = _safe_https_url(row.get("url"))
            title_zh, dict_hit = macro_zh.localize_macro_title(orig_title)
            display_title = _truncate(
                _clean_untrusted(title_zh if dict_hit else orig_title), MAX_TITLE_LEN
            )
            orig_summary = _truncate(
                _clean_untrusted(f"{sym_clean} 关联市场快讯：{orig_title}"),
                MAX_SUMMARY_LEN,
            )
            summary = _truncate(
                _clean_untrusted(f"{sym_clean} 关联市场快讯：{display_title}"),
                MAX_SUMMARY_LEN,
            )
            codes = _canonical_event_codes(orig_title)
            tags = ["longbridge", sym_clean.lower(), *codes]
            importance = _classify_macro_importance(orig_title)
            try:
                brief = NewsBriefInput(
                    scope="macro",
                    symbol=None,
                    pillar=_derive_pillar(orig_title),
                    catalyst_type="macro",
                    sentiment=0,
                    importance=importance,
                    title=display_title,
                    summary=summary,
                    tags=tags,
                    source_name="Longbridge News",
                    source_url=safe_url,
                    published_at=pub_iso,
                    dedup_hash=dedup_hash,
                    provenance="mixed",
                )
            except ValidationError:
                continue
            if dict_hit:
                out.append(
                    PreparedNewsBrief(
                        brief=brief,
                        dedup_hash=dedup_hash,
                        title_en=orig_title,
                        summary_en=orig_summary,
                        lang="zh",
                        translated_at=now_iso,
                        dict_covered=True,
                    )
                )
            else:
                is_zh = macro_zh.has_cjk(orig_title)
                out.append(
                    PreparedNewsBrief(
                        brief=brief,
                        dedup_hash=dedup_hash,
                        title_en=None if is_zh else orig_title,
                        summary_en=None if is_zh else orig_summary,
                        lang="zh" if is_zh else "en",
                        translated_at=None,
                        dict_covered=False,
                    )
                )
            kept += 1
    return out


def fetch_longbridge_market_news(
    now: datetime,
    *,
    symbols: tuple[str, ...] = ("SPY", "QQQ"),
    run: Callable[[list[str]], str] | None = None,
    limit_per_symbol: int = 8,
) -> list[NewsBriefInput]:
    """Fetch recent market-proxy headlines (e.g. SPY/QQQ) from Longbridge CLI."""
    prepared = _fetch_longbridge_market_news_prepared(
        now, symbols=symbols, run=run, limit_per_symbol=limit_per_symbol
    )
    return [entry.brief for entry in prepared]


_TICKER_EARNINGS_RE = re.compile(
    r"\b(?:earnings?|eps|revenue|q[1-4]|quarter(?:ly)?|results?|beat|miss)\b|财报|业绩|营收|利润",
    re.IGNORECASE,
)
_TICKER_GUIDANCE_RE = re.compile(
    r"\b(?:guidance|outlook|forecast|raises?|cuts?|backlog|rpo|contract|deal|partnership)\b|指引|展望|订单|协议",
    re.IGNORECASE,
)
_TICKER_RISK_RE = re.compile(
    r"\b(?:sec|doj|ftc|probe|lawsuit|antitrust|tariff|downgrade|recall|breach|layoffs?|restructur\w*)\b|调查|诉讼|反垄断|下调|裁员",
    re.IGNORECASE,
)


def _classify_ticker_news_catalyst(text: str) -> tuple[NewsCatalystType, int]:
    if _TICKER_EARNINGS_RE.search(text) is not None:
        return "earnings", 2
    elif _TICKER_GUIDANCE_RE.search(text) is not None:
        return "guidance", 2
    elif _TICKER_RISK_RE.search(text) is not None:
        return "risk", 2
    else:
        return "sector", 1


def fetch_longbridge_ticker_news_prepared(
    symbol: str,
    now: datetime,
    *,
    run: Callable[[list[str]], str] | None = None,
    limit: int = 8,
    window_hours: int = 24 * 30,
) -> list[PreparedNewsBrief]:
    """Fetch recent single-ticker headlines via `longbridge news <SYM>.US --format json`."""
    sym_clean = symbol.strip().upper()
    if not sym_clean or limit <= 0:
        return []
    else:
        pass
    runner = run_cli if run is None else run
    now_utc = now.replace(tzinfo=UTC) if now.tzinfo is None else now.astimezone(UTC)
    cutoff_utc = now_utc - timedelta(hours=window_hours)
    lb_ticker = f"{sym_clean.replace('-', '.')}.US"
    raw_text = runner(["news", lb_ticker, "--format", "json"])
    decoded = _decode_cli_json(raw_text)
    if not isinstance(decoded, list):
        raise ValueError(f"Longbridge news {sym_clean} 返回结构无效（期望 JSON 数组）")
    else:
        pass

    out: list[PreparedNewsBrief] = []
    seen_hashes: set[str] = set()
    for row in decoded:
        if len(out) >= limit:
            break
        elif not isinstance(row, dict):
            continue
        else:
            pass
        orig_title = _truncate(_clean_untrusted(row.get("title")), MAX_TITLE_LEN)
        if not orig_title:
            continue
        else:
            pass
        pub_dt = _parse_datetime_any(row.get("published_at"))
        if pub_dt is None or pub_dt < cutoff_utc or pub_dt > now_utc + timedelta(minutes=5):
            continue
        else:
            pass
        clamped_pub = min(pub_dt, now_utc)
        pub_iso = _to_utc_iso(clamped_pub)
        dedup_hash = news_screen.compute_brief_dedup_hash("ticker", sym_clean, pub_iso, orig_title)
        if dedup_hash in seen_hashes:
            continue
        else:
            seen_hashes.add(dedup_hash)
        safe_url = _safe_https_url(row.get("url"))
        raw_desc = _clean_untrusted(row.get("summary") or row.get("description") or "")
        summary = _truncate(
            raw_desc if raw_desc else f"{sym_clean} 个股快讯：{orig_title}",
            MAX_SUMMARY_LEN,
        )
        cat_type, importance = _classify_ticker_news_catalyst(f"{orig_title} {raw_desc}")
        tags = ["longbridge", "ticker-news", sym_clean.lower()]
        try:
            brief = NewsBriefInput(
                scope="ticker",
                symbol=sym_clean,
                pillar=None,
                catalyst_type=cat_type,
                sentiment=0,
                importance=importance,
                title=orig_title,
                summary=summary,
                tags=tags,
                source_name="Longbridge News",
                source_url=safe_url,
                published_at=pub_iso,
                dedup_hash=dedup_hash,
                provenance="mixed",
            )
        except ValidationError:
            continue
        is_zh = macro_zh.has_cjk(orig_title)
        out.append(
            PreparedNewsBrief(
                brief=brief,
                dedup_hash=dedup_hash,
                title_en=None if is_zh else orig_title,
                summary_en=None if is_zh else summary,
                lang="zh" if is_zh else "en",
                translated_at=None,
                dict_covered=False,
            )
        )
    return out


def _read_rss_bytes_limited(http: httpx.Client, url: str, max_bytes: int = MAX_RSS_BYTES) -> bytes:
    with http.stream("GET", url) as resp:
        resp.raise_for_status()
        chunks: list[bytes] = []
        total = 0
        for chunk in resp.iter_bytes():
            total += len(chunk)
            if total > max_bytes:
                raise ValueError(f"RSS 响应体积超过上限 {max_bytes} 字节")
            else:
                chunks.append(chunk)
        return b"".join(chunks)


def _format_source_error(label: str, exc: Exception) -> str:
    msg = _clean_untrusted(f"{label}: {type(exc).__name__}: {exc}")
    return _truncate(msg, _MAX_ERROR_LEN)


def _collect_rss_feeds_prepared(
    http: httpx.Client,
    now: datetime,
    collected: list[PreparedNewsBrief],
    errors: list[str],
) -> None:
    for feed_key, source_name, url, catalyst_type, provenance in RSS_FEEDS:
        candidate_urls = (url, *RSS_FALLBACK_URLS.get(feed_key, ()))
        last_exc: Exception | None = None
        for idx, candidate_url in enumerate(candidate_urls):
            try:
                raw_bytes = _read_rss_bytes_limited(http, candidate_url, MAX_RSS_BYTES)
                items = _parse_rss_xml_prepared(
                    raw_bytes,
                    source_name=source_name,
                    catalyst_type=catalyst_type,
                    provenance=provenance,
                    now=now,
                )
                collected.extend(items)
                last_exc = None
                break
            except httpx.HTTPStatusError as exc:
                last_exc = exc
                status = exc.response.status_code
                has_next = idx + 1 < len(candidate_urls)
                if status in (403, 404) and has_next:
                    logger.warning(
                        "RSS feed %s returned HTTP %s from %s; trying fallback %s",
                        feed_key,
                        status,
                        candidate_url,
                        candidate_urls[idx + 1],
                    )
                    continue
                else:
                    break
            except Exception as exc:
                last_exc = exc
                break
        if last_exc is not None:
            formatted = _format_source_error(feed_key, last_exc)
            logger.warning("RSS feed %s failed (non-fatal): %s", feed_key, formatted)
            errors.append(formatted)
        else:
            pass


def collect_live_news_briefs_prepared(
    now: datetime,
    *,
    rss_http: httpx.Client | None = None,
    run_lb: Callable[[list[str]], str] | None = None,
) -> tuple[list[PreparedNewsBrief], list[str]]:
    """Aggregate all live sources with original-title `dedup_hash` & Layer 1 metadata."""
    collected: list[PreparedNewsBrief] = []
    errors: list[str] = []

    try:
        collected.extend(_fetch_longbridge_macro_calendar_prepared(now, run=run_lb))
    except Exception as exc:
        errors.append(_format_source_error("LB_CALENDAR", exc))

    for sym in ("SPY", "QQQ"):
        try:
            collected.extend(
                _fetch_longbridge_market_news_prepared(now, symbols=(sym,), run=run_lb)
            )
        except Exception as exc:
            errors.append(_format_source_error(f"LB_NEWS_{sym}", exc))

    if rss_http is None:
        with client() as owned_http:
            _collect_rss_feeds_prepared(owned_http, now, collected, errors)
    else:
        _collect_rss_feeds_prepared(rss_http, now, collected, errors)

    deduped: list[PreparedNewsBrief] = []
    seen_hashes: set[str] = set()
    for entry in collected:
        dh = entry.dedup_hash
        if dh in seen_hashes:
            continue
        else:
            seen_hashes.add(dh)
            deduped.append(entry)

    return deduped, errors


def collect_live_news_briefs(
    now: datetime,
    *,
    rss_http: httpx.Client | None = None,
    run_lb: Callable[[list[str]], str] | None = None,
) -> tuple[list[NewsBriefInput], list[str]]:
    """Aggregate all live news/calendar sources with per-source error isolation and dedup."""
    prepared, errors = collect_live_news_briefs_prepared(now, rss_http=rss_http, run_lb=run_lb)
    return [entry.brief for entry in prepared], errors
