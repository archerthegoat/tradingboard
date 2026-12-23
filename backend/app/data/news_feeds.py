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
import json
import re
import xml.etree.ElementTree as ET
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import urlparse

import httpx
from pydantic import ValidationError

from app.data.longbridge import run_cli
from app.screens import news as news_screen
from app.screens.news import (
    MAX_SOURCE_URL_LEN,
    MAX_SUMMARY_LEN,
    MAX_TITLE_LEN,
    NewsBriefInput,
    NewsCatalystType,
    NewsPillar,
    NewsProvenance,
    _sanitize_text,
)

MAX_RSS_BYTES = 1_500_000
FEED_WINDOW_HOURS = 72
_RSS_TIMEOUT_SECONDS = 20.0
_MAX_ERROR_LEN = 240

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
    re.compile(r"(?<![a-z0-9])(?:treasury|auction)(?![a-z0-9])", re.IGNORECASE),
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
            "User-Agent": "TradingBoard/2.0",
            "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml;q=0.9",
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
    return any(pat.search(text) is not None for pat in _TIER1_MACRO_PATTERNS)


def _decode_cli_json(text: str) -> object:
    """Decode JSON dict/list from Longbridge CLI output, skipping banners before or after."""
    decoder = json.JSONDecoder()
    candidates: list[tuple[object, int]] = []
    length = len(text)
    pos = 0
    while pos < length:
        next_obj = text.find("{", pos)
        next_arr = text.find("[", pos)
        if next_obj == -1 and next_arr == -1:
            break
        elif next_obj == -1:
            idx = next_arr
        elif next_arr == -1:
            idx = next_obj
        else:
            idx = min(next_obj, next_arr)

        try:
            decoded, end_pos = decoder.raw_decode(text, idx)
        except json.JSONDecodeError:
            pos = idx + 1
            continue

        if isinstance(decoded, (dict, list)):
            candidates.append((decoded, end_pos - idx))
            pos = end_pos
        else:
            pos = idx + 1

    if not candidates:
        raise ValueError("Longbridge CLI 输出中未找到有效 JSON 对象或数组")
    else:
        best_obj, _ = max(candidates, key=lambda pair: pair[1])
        return best_obj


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
    cutoff_utc = now_utc - timedelta(hours=max(0, int(max_age_hours)))

    entries = [elem for elem in root.iter() if _local_name(elem.tag) in ("item", "entry")]
    out: list[NewsBriefInput] = []
    for entry in entries:
        if len(out) >= limit:
            break
        else:
            pass
        raw_title = _extract_entry_text(entry, ("title",))
        title = _truncate(_clean_untrusted(raw_title), MAX_TITLE_LEN)
        if not title:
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
        summary = _truncate(_clean_untrusted(raw_summary), MAX_SUMMARY_LEN)
        if not summary:
            summary = _truncate(title, MAX_SUMMARY_LEN)
        else:
            pass

        raw_link = _extract_entry_link(entry)
        safe_url = _safe_https_url(raw_link)
        combined_text = f"{title} {summary}"
        codes = _canonical_event_codes(combined_text)
        tags = ["rss", *codes]
        importance = 3 if (catalyst_type == "policy" or _is_tier1_macro(combined_text)) else 2

        try:
            brief = NewsBriefInput(
                scope="macro",
                symbol=None,
                pillar=_derive_pillar(combined_text),
                catalyst_type=catalyst_type,
                sentiment=0,
                importance=importance,
                title=title,
                summary=summary,
                tags=tags,
                source_name=source_name,
                source_url=safe_url,
                published_at=_to_utc_iso(pub_dt),
                provenance=provenance,
            )
        except ValidationError:
            continue
        out.append(brief)
    return out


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


def _format_calendar_data_kv(raw_kv: object) -> str:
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
        if key_clean in ("previous", "estimate", "actual") and val_clean:
            values[key_clean] = val_clean
        else:
            pass
    ordered_labels = (
        ("previous", "Previous"),
        ("estimate", "Estimate"),
        ("actual", "Actual"),
    )
    parts = [f"{label}: {values[key]}" for key, label in ordered_labels if key in values]
    return " · ".join(parts)


def fetch_longbridge_macro_calendar(
    now: datetime,
    *,
    run: Callable[[list[str]], str] | None = None,
    limit: int = 20,
) -> list[NewsBriefInput]:
    """Fetch US macro calendar events within +/- 72h from Longbridge CLI."""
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
    win_start = now_utc - timedelta(hours=FEED_WINDOW_HOURS)
    win_end = now_utc + timedelta(hours=FEED_WINDOW_HOURS)
    root_day = str(decoded.get("date") or "")

    candidates: list[tuple[int, float, datetime, NewsBriefInput]] = []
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
            title = _truncate(_clean_untrusted(info.get("content")), MAX_TITLE_LEN)
            if not title:
                continue
            else:
                pass

            kv_summary = _format_calendar_data_kv(info.get("data_kv"))
            summary_raw = (
                f"{title} — {kv_summary}" if kv_summary else f"US 宏观数据日程：{title}"
            )
            summary = _truncate(_clean_untrusted(summary_raw), MAX_SUMMARY_LEN)

            codes = _canonical_event_codes(title)
            is_tier1 = _is_tier1_macro(title) or bool(codes)
            importance = 3 if is_tier1 else 2
            tags = ["calendar", *codes]

            try:
                brief = NewsBriefInput(
                    scope="macro",
                    symbol=None,
                    pillar=_derive_pillar(title),
                    catalyst_type="macro",
                    sentiment=0,
                    importance=importance,
                    title=title,
                    summary=summary,
                    tags=tags,
                    source_name="Longbridge Calendar",
                    source_url=None,
                    published_at=_to_utc_iso(pub_dt),
                    provenance="fact",
                )
            except ValidationError:
                continue
            dist_sec = abs((pub_dt - now_utc).total_seconds())
            candidates.append((-importance, dist_sec, pub_dt, brief))

    candidates.sort(key=lambda row: (row[0], row[1], row[2]))
    return [row[3] for row in candidates[:limit]]


def fetch_longbridge_market_news(
    now: datetime,
    *,
    symbols: tuple[str, ...] = ("SPY", "QQQ"),
    run: Callable[[list[str]], str] | None = None,
    limit_per_symbol: int = 8,
) -> list[NewsBriefInput]:
    """Fetch recent market-proxy headlines (e.g. SPY/QQQ) from Longbridge CLI."""
    if limit_per_symbol <= 0:
        return []
    else:
        pass
    runner = run_cli if run is None else run
    now_utc = now.replace(tzinfo=UTC) if now.tzinfo is None else now.astimezone(UTC)
    cutoff_utc = now_utc - timedelta(hours=FEED_WINDOW_HOURS)
    out: list[NewsBriefInput] = []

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
            title = _truncate(_clean_untrusted(row.get("title")), MAX_TITLE_LEN)
            if not title:
                continue
            else:
                pass
            pub_dt = _parse_datetime_any(row.get("published_at"))
            if pub_dt is None or pub_dt < cutoff_utc:
                continue
            else:
                pass
            safe_url = _safe_https_url(row.get("url"))
            summary = _truncate(
                _clean_untrusted(f"{sym_clean} 关联市场快讯：{title}"),
                MAX_SUMMARY_LEN,
            )
            codes = _canonical_event_codes(title)
            tags = ["longbridge", sym_clean.lower(), *codes]
            importance = 3 if _is_tier1_macro(title) else 2
            try:
                brief = NewsBriefInput(
                    scope="macro",
                    symbol=None,
                    pillar=_derive_pillar(title),
                    catalyst_type="macro",
                    sentiment=0,
                    importance=importance,
                    title=title,
                    summary=summary,
                    tags=tags,
                    source_name="Longbridge News",
                    source_url=safe_url,
                    published_at=_to_utc_iso(pub_dt),
                    provenance="mixed",
                )
            except ValidationError:
                continue
            out.append(brief)
            kept += 1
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


def _collect_rss_feeds(
    http: httpx.Client,
    now: datetime,
    collected: list[NewsBriefInput],
    errors: list[str],
) -> None:
    for feed_key, source_name, url, catalyst_type, provenance in RSS_FEEDS:
        try:
            raw_bytes = _read_rss_bytes_limited(http, url, MAX_RSS_BYTES)
            items = parse_rss_xml(
                raw_bytes,
                source_name=source_name,
                catalyst_type=catalyst_type,
                provenance=provenance,
                now=now,
            )
            collected.extend(items)
        except Exception as exc:
            errors.append(_format_source_error(feed_key, exc))


def collect_live_news_briefs(
    now: datetime,
    *,
    rss_http: httpx.Client | None = None,
    run_lb: Callable[[list[str]], str] | None = None,
) -> tuple[list[NewsBriefInput], list[str]]:
    """Aggregate all live news/calendar sources with per-source error isolation and dedup."""
    collected: list[NewsBriefInput] = []
    errors: list[str] = []

    try:
        collected.extend(fetch_longbridge_macro_calendar(now, run=run_lb))
    except Exception as exc:
        errors.append(_format_source_error("LB_CALENDAR", exc))

    for sym in ("SPY", "QQQ"):
        try:
            collected.extend(fetch_longbridge_market_news(now, symbols=(sym,), run=run_lb))
        except Exception as exc:
            errors.append(_format_source_error(f"LB_NEWS_{sym}", exc))

    if rss_http is None:
        with client() as owned_http:
            _collect_rss_feeds(owned_http, now, collected, errors)
    else:
        _collect_rss_feeds(rss_http, now, collected, errors)

    deduped: list[NewsBriefInput] = []
    seen_hashes: set[str] = set()
    for item in collected:
        dh = item.dedup_hash or news_screen.compute_brief_dedup_hash(
            item.scope,
            item.symbol,
            item.published_at,
            item.title,
        )
        if dh in seen_hashes:
            continue
        else:
            seen_hashes.add(dh)
            deduped.append(item)

    return deduped, errors
