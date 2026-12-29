"""Per-dataset freshness SLA evaluator, quarantine ledger, and FRED rate cross-check.

Matches the `/api/status` `freshness` contract (`expected_session`, fixed 5 `groups`,
and `stale[]` listing only out-of-SLA, quarantined, or missing items).
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Literal

import httpx

from app.data import cboe, cftc, edgar, fred, holdings_free, shiller, squeezemetrics, store, yahoo
from app.domain.bars import NEW_YORK, is_session_complete
from app.domain.calendar import (
    expected_obs_date,
    is_nyse_trading_day,
    nyse_holidays,
)
from app.domain.calendar import (
    previous_trading_day as _previous_trading_day,
)
from app.domain.market import CROSS_ASSET_36_SPEC
from app.universe import BASKET_MEMBERS, INDEX, TRACKED

SPX_MEMBERS = Path(__file__).resolve().parent / "spx_members.json"

GroupKey = Literal["bars", "macro", "iv", "positioning", "fundamentals"]
ItemState = Literal["ok", "stale", "quarantined", "missing", "not_applicable"]
GroupState = Literal["ok", "late"]

_NON_SEC_EXPLICIT_FUNDAMENTAL_SYMBOLS: frozenset[str] = frozenset({"YCA.L", "SKHY"})
_FOREIGN_EXCHANGE_SUFFIXES: tuple[str, ...] = (
    ".L",
    ".TO",
    ".KS",
    ".HK",
    ".T",
    ".PA",
    ".DE",
    ".AS",
    ".SW",
    ".AX",
)


def _is_non_sec_foreign_ticker(symbol: str) -> bool:
    upper = symbol.strip().upper()
    if upper in _NON_SEC_EXPLICIT_FUNDAMENTAL_SYMBOLS:
        return True
    else:
        return any(upper.endswith(suffix) for suffix in _FOREIGN_EXCHANGE_SUFFIXES)


GROUP_LABELS: dict[GroupKey, str] = {
    "bars": "日线",
    "macro": "宏观",
    "iv": "期权IV",
    "positioning": "期货持仓(CFTC)",
    "fundamentals": "财报",
}

SLA_BARS_DAILY = 1
SLA_DIVIDENDS_WEEKLY = 7
SLA_FRED_DAILY = 2
SLA_FRED_WEEKLY = 7
# Monthly causal release (`monthly_next_15th`) spans ~53 NYSE sessions if DataHub lags 1 day
# past the 15th of M+1; 65 sessions provides ~12 trading-day grace before marking stale.
SLA_SHILLER_MONTHLY = 65
SLA_SQUEEZEMETRICS = 2
SLA_FF_FUT_STRIP = 2
SLA_NEWS_BRIEFS = 1
SLA_CBOE_IV = 1
SLA_CFTC_WEEKLY = 8
SLA_HOLDINGS_WEEKLY = 10
# Quarterly SEC N-PORT-P: ~90d quarter + 60d filing lag spans ~105-110 NYSE sessions.
SLA_HOLDINGS_SEC_NPORT = 110
SLA_FUNDAMENTALS_EDGAR = 1
# Legacy FMP or pre-EDGAR fundamentals stay informational so unconfigured SEC doesn't fail EOD.
SLA_FUNDAMENTALS_LEGACY = 100

# Supplemental best-effort datasets whose transient upstream failures should never fail daily EOD.
NON_BLOCKING_SUPPLEMENTAL_KEYS: frozenset[str] = frozenset(
    {shiller.SERIES_KEY, *squeezemetrics.SERIES, "FF_FUT_STRIP"}
)

RATE_BASIS_ALERT_BP = 15.0
RATE_CROSSCHECK_FRED: dict[str, str] = {
    "US3M": "DGS3MO",
    "US10Y": "DGS10",
    "US30Y": "DGS30",
}

FRED_WEEKLY_KEYS = fred.WEEKLY_KEYS


def _nyse_holidays(year: int) -> frozenset[date]:
    return nyse_holidays(year)


FRED_DISCONTINUED_KEYS = fred.DISCONTINUED_KEYS
CORE_BAR_SYMBOLS: tuple[str, ...] = tuple(
    dict.fromkeys(
        [sym for sym, _, _ in INDEX]
        + [sym for sym, _, _ in TRACKED if sym not in yahoo.MACRO_BAR_SYMBOLS]
    )
)
MACRO_BAR_LIST: tuple[str, ...] = tuple(
    sym for sym, _, _ in TRACKED if sym in yahoo.MACRO_BAR_SYMBOLS
)
CROSS_ASSET_DIVIDEND_SYMBOLS: tuple[str, ...] = tuple(sym for sym, _ in CROSS_ASSET_36_SPEC)


def _dividend_coverage_map(
    conn: sqlite3.Connection, symbols: tuple[str, ...]
) -> dict[str, tuple[str, str, str]]:
    """Batch-read `(synced_from, synced_to, source)` from `dividend_coverage` for `symbols`."""
    if not symbols:
        return {}
    else:
        pass
    placeholders = ",".join("?" for _ in symbols)
    try:
        rows = conn.execute(
            f"SELECT symbol, synced_from, synced_to, source FROM dividend_coverage "
            f"WHERE symbol IN ({placeholders})",
            symbols,
        ).fetchall()
    except sqlite3.OperationalError:
        return {}
    return {str(r[0]): (str(r[1]), str(r[2]), str(r[3])) for r in rows}


def _bars_min_max_map(
    conn: sqlite3.Connection, symbols: tuple[str, ...]
) -> dict[str, tuple[str | None, str | None]]:
    """Indexed `MIN(date), MAX(date)` span per symbol without calling `store.get_bars`."""
    if not symbols:
        return {}
    else:
        pass
    out: dict[str, tuple[str | None, str | None]] = {sym: (None, None) for sym in symbols}
    cur = conn.cursor()
    cur.row_factory = None
    try:
        for sym in symbols:
            first_row = cur.execute(
                "SELECT date FROM daily_bars WHERE symbol = ? ORDER BY date ASC LIMIT 1",
                (sym,),
            ).fetchone()
            if first_row is None:
                continue
            else:
                pass
            last_row = cur.execute(
                "SELECT date FROM daily_bars WHERE symbol = ? ORDER BY date DESC LIMIT 1",
                (sym,),
            ).fetchone()
            out[sym] = (str(first_row[0]), str(last_row[0]) if last_row is not None else None)
    finally:
        cur.close()
    return out


@dataclass(frozen=True)
class FreshnessGroup:
    key: GroupKey
    label: str
    fresh: int
    total: int
    state: GroupState


@dataclass(frozen=True)
class FreshnessItem:
    key: str
    group: GroupKey
    as_of: str | None
    lag_sessions: int | None
    sla_sessions: int
    state: ItemState
    source: str
    last_error: str | None


@dataclass(frozen=True)
class FreshnessSnapshot:
    expected_session: str | None
    groups: list[FreshnessGroup]
    stale: list[FreshnessItem]
    all_items: list[FreshnessItem]
    includes_spx: bool = True


def _active_spx_universe() -> frozenset[str]:
    """Return active SPX constituents plus custom basket members (excludes retired tickers)."""
    members: set[str] = {
        member for group_members in BASKET_MEMBERS.values() for member in group_members
    }
    if SPX_MEMBERS.is_file():
        loaded = json.loads(SPX_MEMBERS.read_text())
        for raw in loaded:
            if isinstance(raw, str) and raw.strip():
                members.add(raw.strip().upper())
            else:
                pass
    else:
        pass
    return frozenset(members)


def sla_for_bar_symbol(symbol: str, source: str | None) -> int:
    """Return expected SLA in NYSE trading sessions for a `daily_bars` symbol and source."""
    upper = symbol.strip().upper()
    if source == "fred" and upper in fred.MACRO_BAR_SERIES:
        if upper in fred.MACRO_BAR_WEEKLY_SYMBOLS:
            return SLA_FRED_WEEKLY
        else:
            return SLA_FRED_DAILY
    else:
        return SLA_BARS_DAILY


def check_rate_basis_divergence(
    yahoo_rate: float | None, fred_rate: float | None, *, max_bp: float = RATE_BASIS_ALERT_BP
) -> float | None:
    """Return divergence in basis points when Yahoo yield differs from FRED DGS by > `max_bp`."""
    if yahoo_rate is None or fred_rate is None:
        return None
    else:
        pass
    diff_bp = abs(yahoo_rate - fred_rate) * 100.0
    if diff_bp > max_bp:
        return round(diff_bp, 2)
    else:
        return None


def latest_us_session(now: datetime) -> str:
    """Latest completed regular NYSE session date (`YYYY-MM-DD`) as of `now`."""
    ny_today = now.astimezone(NEW_YORK).date()
    candidate = _previous_trading_day(ny_today)
    if is_session_complete(candidate.isoformat(), now):
        return candidate.isoformat()
    else:
        return _previous_trading_day(candidate - timedelta(days=1)).isoformat()


def _calendar_session_lag(older_iso: str, expected_iso: str) -> int:
    older = date.fromisoformat(older_iso)
    expected = date.fromisoformat(expected_iso)
    if older >= expected:
        return 0
    else:
        pass
    count = 0
    cur = older + timedelta(days=1)
    while cur <= expected:
        if is_nyse_trading_day(cur):
            count += 1
        else:
            pass
        cur += timedelta(days=1)
    return count


def compute_session_lag(
    as_of: str | None, expected_session: str | None, spy_sessions: list[str]
) -> int | None:
    """Count completed NYSE trading sessions strictly between `as_of` and `expected_session`."""
    _ = spy_sessions
    if as_of is None or expected_session is None:
        return None
    else:
        pass
    if as_of >= expected_session:
        return 0
    else:
        return _calendar_session_lag(as_of, expected_session)


def _expected_session(spy_sessions: list[str], now: datetime) -> str:
    calendar_expected = latest_us_session(now)
    if spy_sessions and spy_sessions[-1] > calendar_expected:
        return spy_sessions[-1]
    else:
        return calendar_expected


def _classify_item(
    *,
    key: str,
    group: GroupKey,
    as_of: str | None,
    source: str,
    sla_sessions: int,
    expected: str,
    spy_sessions: list[str],
    recorded: dict[str, dict[str, object]],
    keep_error_at_zero_lag: bool = False,
    within_expected_release: bool = False,
) -> FreshnessItem:
    rec = recorded.get(key)
    rec_state = str(rec["state"]) if rec and rec.get("state") else None
    rec_err = str(rec["last_error"]) if rec and rec.get("last_error") else None
    rec_source = str(rec["source"]) if rec and rec.get("source") else source

    lag = compute_session_lag(as_of, expected, spy_sessions)
    if rec_state == "quarantined":
        return FreshnessItem(
            key=key,
            group=group,
            as_of=as_of,
            lag_sessions=lag,
            sla_sessions=sla_sessions,
            state="quarantined",
            source=rec_source,
            last_error=rec_err,
        )
    elif as_of is None:
        return FreshnessItem(
            key=key,
            group=group,
            as_of=None,
            lag_sessions=None,
            sla_sessions=sla_sessions,
            state="missing",
            source=rec_source,
            last_error=rec_err,
        )
    else:
        assert lag is not None
        if lag > sla_sessions and not within_expected_release:
            return FreshnessItem(
                key=key,
                group=group,
                as_of=as_of,
                lag_sessions=lag,
                sla_sessions=sla_sessions,
                state="stale",
                source=source,
                last_error=rec_err,
            )
        else:
            return FreshnessItem(
                key=key,
                group=group,
                as_of=as_of,
                lag_sessions=lag,
                sla_sessions=sla_sessions,
                state="ok",
                source=source,
                last_error=rec_err if (lag > 0 or keep_error_at_zero_lag) else None,
            )


def evaluate_freshness(
    conn: sqlite3.Connection,
    now: datetime,
    *,
    include_spx: bool = True,
) -> FreshnessSnapshot:
    """Evaluate freshness across all 5 canonical groups using actual DB contents and ledger."""
    # Read only the last 5 SPY bar dates via primary key seek (never deserializing 8,000+ bars).
    recent_spy_dates = [
        str(r[0])
        for r in conn.execute(
            "SELECT date FROM daily_bars WHERE symbol = 'SPY' ORDER BY date DESC LIMIT 5"
        ).fetchall()
    ]
    spy_sessions = [d for d in reversed(recent_spy_dates) if is_session_complete(d, now)]
    expected = _expected_session(spy_sessions, now)
    recorded = store.list_freshness(conn)

    # 1. Daily bars (core tracked equities/ETFs/indices + watchlist + stored SPX symbols).
    bar_symbols: list[str] = list(CORE_BAR_SYMBOLS)
    for row in store.watchlist_rows(conn):
        sym = str(row["symbol"])
        if sym not in yahoo.MACRO_BAR_SYMBOLS and sym not in bar_symbols:
            bar_symbols.append(sym)
        else:
            pass
    if include_spx:
        active_spx = _active_spx_universe()
        seen_bars = set(bar_symbols)
        candidates = sorted(active_spx - seen_bars - yahoo.MACRO_BAR_SYMBOLS)
        if candidates:
            present_rows = conn.execute(
                "WITH cand (symbol) AS (SELECT value FROM json_each(?1)) "
                "SELECT c.symbol FROM cand AS c "
                "WHERE EXISTS ("
                "  SELECT 1 FROM daily_bars AS b "
                "  WHERE b.symbol = c.symbol "
                "    AND b.source NOT IN ('basket', 'basket-v2:capped_cw')"
                ") ORDER BY c.symbol",
                (json.dumps(candidates),),
            ).fetchall()
            for row in present_rows:
                sym = str(row[0])
                bar_symbols.append(sym)
                seen_bars.add(sym)
        else:
            pass
    else:
        pass

    bar_meta = store.bars_as_of_map(conn, bar_symbols)
    div_cov_meta = _dividend_coverage_map(conn, CROSS_ASSET_DIVIDEND_SYMBOLS)
    div_bar_spans = _bars_min_max_map(conn, CROSS_ASSET_DIVIDEND_SYMBOLS)
    macro_bar_meta = store.bars_as_of_map(conn, list(MACRO_BAR_LIST))
    fred_meta = store.series_as_of_map(conn, list(fred.SERIES))
    shiller_meta = store.series_as_of_map(conn, [shiller.SERIES_KEY])
    sm_meta = store.series_as_of_map(conn, list(squeezemetrics.SERIES))
    cboe_meta = store.series_as_of_map(conn, list(cboe.SERIES))
    cot_meta = store.cot_as_of_map(conn)
    holdings_meta = store.etf_holdings_as_of_map(conn, list(holdings_free.SUPPORTED_ETFS))
    watch_stocks = store.watchlist_stocks(conn, allow_watch_fallback=True)
    fund_meta = store.fundamentals_as_of_map(conn, watch_stocks)
    edgar_subs = store.list_edgar_submissions(conn, watch_stocks)
    edgar_filed = store.financial_facts_max_filed_map(conn, watch_stocks)

    items: list[FreshnessItem] = []

    for sym in bar_symbols:
        as_of, src = bar_meta.get(sym, (None, None))
        items.append(
            _classify_item(
                key=sym,
                group="bars",
                as_of=as_of,
                source=src or "yahoo",
                sla_sessions=SLA_BARS_DAILY,
                expected=expected,
                spy_sessions=spy_sessions,
                recorded=recorded,
            )
        )

    for sym in CROSS_ASSET_DIVIDEND_SYMBOLS:
        div_key = f"DIV_{sym}"
        cov = div_cov_meta.get(sym)
        bar_min, _ = div_bar_spans.get(sym, (None, None))
        if cov is None:
            items.append(
                FreshnessItem(
                    key=div_key,
                    group="bars",
                    as_of=None,
                    lag_sessions=None,
                    sla_sessions=SLA_DIVIDENDS_WEEKLY,
                    state="missing",
                    source="yahoo",
                    last_error="缺少分红覆盖记录（dividend_coverage 为空）",
                )
            )
        else:
            synced_from, synced_to, div_src = cov
            lag = compute_session_lag(synced_to, expected, spy_sessions)
            if bar_min is not None and synced_from > bar_min:
                items.append(
                    FreshnessItem(
                        key=div_key,
                        group="bars",
                        as_of=synced_to,
                        lag_sessions=lag,
                        sla_sessions=SLA_DIVIDENDS_WEEKLY,
                        state="stale",
                        source=div_src or "yahoo",
                        last_error=(
                            f"分红覆盖起点晚于日线起点（cov={synced_from} > bar_min={bar_min}）"
                        ),
                    )
                )
            else:
                items.append(
                    _classify_item(
                        key=div_key,
                        group="bars",
                        as_of=synced_to,
                        source=div_src or "yahoo",
                        sla_sessions=SLA_DIVIDENDS_WEEKLY,
                        expected=expected,
                        spy_sessions=spy_sessions,
                        recorded=recorded,
                    )
                )

    for sym in MACRO_BAR_LIST:
        as_of, src = macro_bar_meta.get(sym, (None, None))
        items.append(
            _classify_item(
                key=sym,
                group="macro",
                as_of=as_of,
                source=src or "yahoo",
                sla_sessions=sla_for_bar_symbol(sym, src),
                expected=expected,
                spy_sessions=spy_sessions,
                recorded=recorded,
            )
        )

    for key in fred.SERIES:
        spec = fred.SPECS[key]
        as_of, src = fred_meta.get(key, (None, None))
        if spec.discontinued_after is not None:
            if as_of is not None and as_of >= spec.discontinued_after:
                items.append(
                    FreshnessItem(
                        key=key,
                        group="macro",
                        as_of=as_of,
                        lag_sessions=0,
                        sla_sessions=SLA_FRED_DAILY,
                        state="ok",
                        source=src or "fred",
                        last_error=None,
                    )
                )
            else:
                items.append(
                    _classify_item(
                        key=key,
                        group="macro",
                        as_of=None,
                        source=src or "fred",
                        sla_sessions=SLA_FRED_DAILY,
                        expected=expected,
                        spy_sessions=spy_sessions,
                        recorded=recorded,
                    )
                )
            continue
        else:
            pass
        if key in FRED_WEEKLY_KEYS:
            sla = SLA_FRED_WEEKLY
            exp_obs = expected_obs_date(expected, spec.avail_rule)
            within_release = as_of is not None and as_of >= exp_obs
        elif src == "cnbc":
            sla = SLA_BARS_DAILY
            within_release = False
        else:
            sla = SLA_FRED_DAILY
            exp_obs = expected_obs_date(expected, spec.avail_rule)
            within_release = as_of is not None and as_of >= exp_obs
        items.append(
            _classify_item(
                key=key,
                group="macro",
                as_of=as_of,
                source=src or "fred",
                sla_sessions=sla,
                expected=expected,
                spy_sessions=spy_sessions,
                recorded=recorded,
                within_expected_release=within_release,
            )
        )

    if shiller.SERIES_KEY in shiller_meta or shiller.SERIES_KEY in recorded:
        sh_as_of, sh_src = shiller_meta.get(shiller.SERIES_KEY, (None, None))
        sh_exp = expected_obs_date(expected, shiller.AVAIL_RULE)
        items.append(
            _classify_item(
                key=shiller.SERIES_KEY,
                group="macro",
                as_of=sh_as_of,
                source=sh_src or shiller.SOURCE,
                sla_sessions=SLA_SHILLER_MONTHLY,
                expected=expected,
                spy_sessions=spy_sessions,
                recorded=recorded,
                within_expected_release=sh_as_of is not None and sh_as_of >= sh_exp,
            )
        )
    else:
        pass

    for sm_key in squeezemetrics.SERIES:
        if sm_key in sm_meta or sm_key in recorded:
            sm_as_of, sm_src = sm_meta.get(sm_key, (None, None))
            items.append(
                _classify_item(
                    key=sm_key,
                    group="macro",
                    as_of=sm_as_of,
                    source=sm_src or squeezemetrics.SOURCE,
                    sla_sessions=SLA_SQUEEZEMETRICS,
                    expected=expected,
                    spy_sessions=spy_sessions,
                    recorded=recorded,
                )
            )
        else:
            pass

    ff_row = conn.execute(
        "SELECT MAX(date), MAX(source) FROM series_points WHERE series LIKE 'FF_FUT_%'"
    ).fetchone()
    ff_as_of = str(ff_row[0])[:10] if ff_row is not None and ff_row[0] else None
    ff_src = str(ff_row[1]) if ff_row is not None and ff_row[1] else "yahoo_zq"
    if ff_as_of is not None or "FF_FUT_STRIP" in recorded:
        items.append(
            _classify_item(
                key="FF_FUT_STRIP",
                group="macro",
                as_of=ff_as_of,
                source=ff_src,
                sla_sessions=SLA_FF_FUT_STRIP,
                expected=expected,
                spy_sessions=spy_sessions,
                recorded=recorded,
            )
        )
    else:
        pass

    news_as_of: str | None = None
    now_utc_iso = (
        (now if now.tzinfo is not None else now.replace(tzinfo=UTC))
        .astimezone(UTC)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )
    try:
        news_row = conn.execute(
            "SELECT MAX(published_at) FROM news_briefs WHERE published_at <= ?",
            (now_utc_iso,),
        ).fetchone()
        if news_row is not None and news_row[0]:
            news_as_of = str(news_row[0]).strip()[:10] or None
        else:
            pass
    except sqlite3.OperationalError:
        news_as_of = None
    rec_news = recorded.get("NEWS_BRIEFS")
    if news_as_of is None and rec_news is not None and rec_news.get("as_of"):
        news_as_of = str(rec_news["as_of"]).strip()[:10] or None
    else:
        pass
    if news_as_of is not None or rec_news is not None:
        news_src = str(rec_news["source"]) if rec_news and rec_news.get("source") else "rss_lb"
        items.append(
            _classify_item(
                key="NEWS_BRIEFS",
                group="macro",
                as_of=news_as_of,
                source=news_src,
                sla_sessions=SLA_NEWS_BRIEFS,
                expected=expected,
                spy_sessions=spy_sessions,
                recorded=recorded,
            )
        )
    else:
        pass

    for key in cboe.SERIES:
        as_of, src = cboe_meta.get(key, (None, None))
        items.append(
            _classify_item(
                key=key,
                group="iv",
                as_of=as_of,
                source=src or "cboe",
                sla_sessions=SLA_CBOE_IV,
                expected=expected,
                spy_sessions=spy_sessions,
                recorded=recorded,
            )
        )

    for contract in cftc.CONTRACTS:
        as_of = cot_meta.get(contract)
        items.append(
            _classify_item(
                key=f"COT_{contract}",
                group="positioning",
                as_of=as_of,
                source="cftc",
                sla_sessions=SLA_CFTC_WEEKLY,
                expected=expected,
                spy_sessions=spy_sessions,
                recorded=recorded,
            )
        )

    for etf in holdings_free.SUPPORTED_ETFS:
        h_key = f"HOLDINGS_{etf}"
        if etf not in holdings_meta and h_key not in recorded:
            continue
        else:
            pass
        h_src = holdings_free.issuer_source(etf) or "issuer"
        items.append(
            _classify_item(
                key=h_key,
                group="positioning",
                as_of=holdings_meta.get(etf),
                source=h_src,
                sla_sessions=(
                    SLA_HOLDINGS_SEC_NPORT if h_src == "sec_nport" else SLA_HOLDINGS_WEEKLY
                ),
                expected=expected,
                spy_sessions=spy_sessions,
                recorded=recorded,
            )
        )

    for sym in watch_stocks:
        unsynced_edgar = False
        fund_key = f"FUND_{sym}"
        rec_fund = recorded.get(fund_key)
        if sym in edgar_subs:
            sub = edgar_subs[sym]
            checked_day = str(sub["checked_at"])[:10] if sub.get("checked_at") else None
            if (
                str(sub.get("cik") or "") == edgar.NON_SEC_CIK
                or str(sub.get("latest_form") or "") == edgar.NOT_APPLICABLE_FORM
            ):
                items.append(
                    FreshnessItem(
                        key=fund_key,
                        group="fundamentals",
                        as_of=checked_day,
                        lag_sessions=0 if checked_day is not None else None,
                        sla_sessions=SLA_FUNDAMENTALS_LEGACY,
                        state="not_applicable",
                        source="edgar",
                        last_error=None,
                    )
                )
                continue
            elif sub.get("is_ifrs_20f"):
                f_as_of = checked_day
                f_src = "edgar"
                f_sla = SLA_FUNDAMENTALS_LEGACY
            elif sub.get("latest_accn") and sub.get("facts_synced_accn") != sub.get("latest_accn"):
                f_as_of = str(sub["latest_filed"])[:10] if sub.get("latest_filed") else None
                f_src = "edgar"
                f_sla = SLA_FUNDAMENTALS_EDGAR
                unsynced_edgar = True
            else:
                f_as_of = checked_day
                f_src = "edgar"
                f_sla = SLA_FUNDAMENTALS_EDGAR
        elif sym in edgar_filed:
            f_as_of = edgar_filed[sym]
            f_src = "edgar"
            f_sla = SLA_FUNDAMENTALS_LEGACY
        elif sym in fund_meta:
            f_as_of = fund_meta.get(sym)
            f_src = "fmp"
            f_sla = SLA_FUNDAMENTALS_LEGACY
        elif (
            rec_fund is not None and str(rec_fund.get("state") or "") == "not_applicable"
        ) or _is_non_sec_foreign_ticker(sym):
            items.append(
                FreshnessItem(
                    key=fund_key,
                    group="fundamentals",
                    as_of=str(rec_fund["as_of"]) if rec_fund and rec_fund.get("as_of") else None,
                    lag_sessions=None,
                    sla_sessions=SLA_FUNDAMENTALS_LEGACY,
                    state="not_applicable",
                    source="edgar",
                    last_error=None,
                )
            )
            continue
        else:
            f_as_of = None
            f_src = "fmp"
            f_sla = SLA_FUNDAMENTALS_LEGACY
        items.append(
            _classify_item(
                key=fund_key,
                group="fundamentals",
                as_of=f_as_of,
                source=f_src,
                sla_sessions=f_sla,
                expected=expected,
                spy_sessions=spy_sessions,
                recorded=recorded,
                keep_error_at_zero_lag=unsynced_edgar,
            )
        )

    groups: list[FreshnessGroup] = []
    for gkey in ("bars", "macro", "iv", "positioning", "fundamentals"):
        g_items = [it for it in items if it.group == gkey and it.state != "not_applicable"]
        total = len(g_items)
        fresh = sum(1 for it in g_items if it.state == "ok")
        state: GroupState = "ok" if fresh == total else "late"
        groups.append(
            FreshnessGroup(
                key=gkey,
                label=GROUP_LABELS[gkey],
                fresh=fresh,
                total=total,
                state=state,
            )
        )

    stale = [it for it in items if it.state not in {"ok", "not_applicable"}]
    return FreshnessSnapshot(
        expected_session=expected,
        groups=groups,
        stale=stale,
        all_items=items,
        includes_spx=include_spx,
    )


def has_sla_breach(
    snapshot: FreshnessSnapshot,
    *,
    check_groups: tuple[GroupKey, ...] = ("bars", "macro", "iv", "positioning"),
    exclude_keys: frozenset[str] = frozenset(),
) -> bool:
    """True when any dataset in `check_groups` (excluding `exclude_keys`) is out of SLA."""
    allowed = set(check_groups)
    return any(item.group in allowed and item.key not in exclude_keys for item in snapshot.stale)


def persist_freshness(
    conn: sqlite3.Connection,
    snapshot: FreshnessSnapshot,
    now: datetime,
    *,
    prune_stale_keys: bool = False,
) -> None:
    """Write all evaluated freshness items into `dataset_freshness` in the current transaction.

    When `prune_stale_keys=True` on a full (`includes_spx=True`) snapshot, removes obsolete
    ledger entries for retired symbols without touching historical `daily_bars`.
    """
    updated_at = now.isoformat(timespec="seconds")
    for item in snapshot.all_items:
        store.upsert_freshness(
            conn,
            dataset_key=item.key,
            dataset_group=item.group,
            source=item.source,
            as_of=item.as_of,
            sla_sessions=item.sla_sessions,
            state=item.state,
            last_error=item.last_error,
            updated_at=updated_at,
        )
    if prune_stale_keys and snapshot.includes_spx:
        store.prune_freshness_except(conn, {item.key for item in snapshot.all_items})
    else:
        pass


def _group_for_key(key: str) -> GroupKey:
    if (
        key in yahoo.MACRO_BAR_SYMBOLS
        or key in fred.SERIES
        or key == shiller.SERIES_KEY
        or key in squeezemetrics.SERIES
        or key in ("FF_FUT_STRIP", "NEWS_BRIEFS")
    ):
        return "macro"
    elif key in cboe.SERIES:
        return "iv"
    elif key.startswith("COT_") or key.startswith("HOLDINGS_"):
        return "positioning"
    elif key.startswith("FUND_"):
        return "fundamentals"
    else:
        return "bars"


def _default_source_for_key(key: str) -> str:
    if key == shiller.SERIES_KEY:
        return shiller.SOURCE
    elif key in squeezemetrics.SERIES:
        return squeezemetrics.SOURCE
    elif key == "FF_FUT_STRIP":
        return "yahoo_zq"
    elif key == "NEWS_BRIEFS":
        return "rss_lb"
    elif key in fred.SERIES:
        return "fred"
    elif key in cboe.SERIES:
        return "cboe"
    elif key.startswith("COT_"):
        return "cftc"
    elif key.startswith("HOLDINGS_"):
        etf = key.removeprefix("HOLDINGS_")
        return holdings_free.issuer_source(etf) or "issuer"
    elif key.startswith("FUND_"):
        return "edgar"
    else:
        return "yahoo"


def _default_sla_for_key(key: str) -> int:
    if key == shiller.SERIES_KEY:
        return SLA_SHILLER_MONTHLY
    elif key in squeezemetrics.SERIES:
        return SLA_SQUEEZEMETRICS
    elif key == "FF_FUT_STRIP":
        return SLA_FF_FUT_STRIP
    elif key == "NEWS_BRIEFS":
        return SLA_NEWS_BRIEFS
    elif key.startswith("DIV_"):
        return SLA_DIVIDENDS_WEEKLY
    elif key in fred.SERIES:
        return SLA_FRED_WEEKLY if key in FRED_WEEKLY_KEYS else SLA_FRED_DAILY
    elif key in cboe.SERIES:
        return SLA_CBOE_IV
    elif key.startswith("COT_"):
        return SLA_CFTC_WEEKLY
    elif key.startswith("HOLDINGS_"):
        etf = key.removeprefix("HOLDINGS_")
        h_src = holdings_free.issuer_source(etf) or "issuer"
        return SLA_HOLDINGS_SEC_NPORT if h_src == "sec_nport" else SLA_HOLDINGS_WEEKLY
    elif key.startswith("FUND_"):
        return SLA_FUNDAMENTALS_EDGAR
    else:
        return SLA_BARS_DAILY


def record_fetch_errors(
    conn: sqlite3.Connection,
    results: list,
    now: datetime,
) -> None:
    """Persist fetch error messages into `dataset_freshness` without clobbering quarantines."""
    existing = store.list_freshness(conn)
    updated_at = now.isoformat(timespec="seconds")
    for res in results:
        key = str(res.symbol)
        if key.startswith("DIV_"):
            continue
        else:
            pass
        rec = existing.get(key)
        if rec and rec.get("state") == "quarantined":
            continue
        else:
            pass
        if res.status == "failed" and res.message:
            store.upsert_freshness(
                conn,
                dataset_key=key,
                dataset_group=str(rec["dataset_group"]) if rec else _group_for_key(key),
                source=(
                    str(rec["source"])
                    if rec and rec.get("source")
                    else _default_source_for_key(key)
                ),
                as_of=str(rec["as_of"]) if rec and rec.get("as_of") else None,
                sla_sessions=(int(rec["sla_sessions"]) if rec else _default_sla_for_key(key)),
                state=str(rec["state"]) if rec and rec.get("state") else "stale",
                last_error=str(res.message),
                updated_at=updated_at,
            )
        elif res.status in {"updated", "revised", "unchanged"} and rec and rec.get("last_error"):
            store.upsert_freshness(
                conn,
                dataset_key=key,
                dataset_group=str(rec["dataset_group"]),
                source=str(rec["source"]) if rec.get("source") else _default_source_for_key(key),
                as_of=str(rec["as_of"]) if rec.get("as_of") else None,
                sla_sessions=int(rec["sla_sessions"]),
                state="ok",
                last_error=None,
                updated_at=updated_at,
            )
        else:
            pass


def cross_check_fred_rates(
    conn: sqlite3.Connection,
    fred_http: httpx.Client,
    *,
    max_bp: float = RATE_BASIS_ALERT_BP,
) -> list[dict[str, object]]:
    """Compare stored Yahoo yields (`US3M/US10Y/US30Y`) against FRED `DGS*` on the same date."""
    alerts: list[dict[str, object]] = []
    recent_map = store.recent_bars(conn, list(RATE_CROSSCHECK_FRED), limit=15)
    for sym, series_id in RATE_CROSSCHECK_FRED.items():
        bars = recent_map.get(sym, [])
        if not bars:
            continue
        else:
            pass
        start = (date.fromisoformat(bars[-1].date) - timedelta(days=10)).isoformat()
        try:
            points = fred.fetch_series(fred_http, series_id, start)
        except (httpx.HTTPError, ValueError):
            continue
        by_day = {b.date: b.close for b in bars}
        matched = [(d, by_day[d], v) for d, v in points if d in by_day]
        if not matched:
            continue
        else:
            pass
        day, y_val, f_val = max(matched, key=lambda item: item[0])
        div_bp = check_rate_basis_divergence(y_val, f_val, max_bp=max_bp)
        if div_bp is not None:
            alerts.append(
                {
                    "symbol": sym,
                    "fred_series": series_id,
                    "date": day,
                    "yahoo_yield": y_val,
                    "fred_yield": f_val,
                    "divergence_bp": div_bp,
                }
            )
        else:
            pass
    return alerts
