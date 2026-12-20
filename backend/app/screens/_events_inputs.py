"""Event catalog builders, bounded sector-fundamental cache, and lazy `load_event_inputs`."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
import threading
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from app.data import baskets as data_baskets
from app.data import fred as fred_data
from app.data import shiller as shiller_data
from app.data import store
from app.domain import events as ev
from app.domain import market as market_domain
from app.domain import plumbing as plumbing_domain
from app.domain import risk
from app.domain import sector_fundamentals as sec_fund
from app.domain.bars import Bar
from app.domain.calendar import AvailRule
from app.domain.market import Series
from app.screens import memo
from app.screens import sectors as sectors_screen
from app.screens._events_models import (
    CHANNEL_MEMBERS,
    EVENT_SECTOR_ETFS,
    SERIES_META,
    SPX_MEMBERS_PATH,
    SPX_SECTORS_PATH,
    STATE_META,
    STATE_RULES,
    CatalogItem,
)
from app.universe import (
    BASKET_MEMBERS,
    INDUSTRY_PROXY_LABELS,
    INDUSTRY_PROXY_MEMBERS,
    SECTOR_FUNDAMENTAL_GROUPS,
    XL,
)


def _facade_attr(name: str, default: Any) -> Any:
    """Resolve `name` from the `app.screens.events` facade if loaded (preserves monkeypatches)."""
    facade = sys.modules.get("app.screens.events")
    if facade is not None and hasattr(facade, name):
        return getattr(facade, name)
    else:
        return default


_SECTOR_FUND_CACHE_MAX = 64


_SECTOR_FUND_CACHE_LOCK = threading.Lock()


_SECTOR_FUND_CACHE: OrderedDict[tuple[object, ...], Series] = OrderedDict()

_SECTOR_FUND_CACHE_EPOCH = 0
_SECTOR_FUND_KEY_LOCKS_GUARD = threading.Lock()
_SECTOR_FUND_KEY_LOCKS: dict[tuple[object, ...], tuple[threading.RLock, int]] = {}


class _SectorFundSeriesSnapshot(BaseModel):
    points: list[tuple[str, float]]


def _acquire_sector_fund_key_lock(key: tuple[object, ...]) -> threading.RLock:
    with _SECTOR_FUND_KEY_LOCKS_GUARD:
        entry = _SECTOR_FUND_KEY_LOCKS.get(key)
        if entry is None:
            lock = threading.RLock()
            _SECTOR_FUND_KEY_LOCKS[key] = (lock, 1)
        else:
            lock, cnt = entry
            _SECTOR_FUND_KEY_LOCKS[key] = (lock, cnt + 1)
    lock.acquire()
    return lock


def _release_sector_fund_key_lock(key: tuple[object, ...], lock: threading.RLock) -> None:
    lock.release()
    with _SECTOR_FUND_KEY_LOCKS_GUARD:
        entry = _SECTOR_FUND_KEY_LOCKS.get(key)
        if entry is not None:
            cur_lock, cnt = entry
            if cnt <= 1:
                _SECTOR_FUND_KEY_LOCKS.pop(key, None)
            else:
                _SECTOR_FUND_KEY_LOCKS[key] = (cur_lock, cnt - 1)
        else:
            pass


def clear_sector_fundamental_cache() -> None:
    """Clear the bounded in-process sector-fundamental series cache (used by tests)."""
    global _SECTOR_FUND_CACHE_EPOCH
    with _SECTOR_FUND_CACHE_LOCK:
        _SECTOR_FUND_CACHE.clear()
        _SECTOR_FUND_CACHE_EPOCH += 1


def _db_file_path(conn: sqlite3.Connection) -> str:
    row = conn.execute("PRAGMA database_list").fetchone()
    if row is None or not row[2]:
        return ""
    else:
        return str(Path(row[2]).resolve())


@dataclass(frozen=True)
class EventInputs:
    benchmark_spx: Series
    series: dict[str, Series]
    states: dict[str, risk.History]
    cadences: dict[str, ev.Cadence]
    avail_rules: dict[str, AvailRule]
    state_members: dict[str, tuple[str, ...]]
    target_prices: dict[str, Series] | None = None

    def benchmark_for(self, target_symbol: str) -> Series:
        sym = target_symbol.strip().upper() or ev.DEFAULT_TARGET_SYMBOL
        if self.target_prices is not None and sym in self.target_prices:
            return self.target_prices[sym]
        elif sym in self.series:
            return self.series[sym]
        elif sym == ev.DEFAULT_TARGET_SYMBOL:
            return self.benchmark_spx
        else:
            return []


def _spx_sector_members_map() -> dict[str, list[str]]:
    """Map each standard GICS `XL*` sector to its S&P 500 constituent list from static JSON."""
    if not SPX_SECTORS_PATH.is_file():
        return {}
    else:
        pass
    loaded = json.loads(SPX_SECTORS_PATH.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict):
        return {}
    else:
        pass
    spx_allowed: set[str] | None = None
    if SPX_MEMBERS_PATH.is_file():
        raw_spx = json.loads(SPX_MEMBERS_PATH.read_text(encoding="utf-8"))
        if isinstance(raw_spx, list):
            spx_allowed = {s.strip().upper() for s in raw_spx if isinstance(s, str) and s.strip()}
        else:
            pass
    else:
        pass
    by_sector: dict[str, list[str]] = {}
    for sym, sec in loaded.items():
        if isinstance(sym, str) and isinstance(sec, str) and sec in XL:
            clean_sym = sym.strip().upper()
            if spx_allowed is None or clean_sym in spx_allowed:
                by_sector.setdefault(sec, []).append(clean_sym)
            else:
                pass
        else:
            pass
    return by_sector


def _sector_fundamental_constituents(conn: sqlite3.Connection, group_sym: str) -> list[str]:
    """Resolve US-GAAP constituents for a sector/industry fundamental aggregate group."""
    sym = group_sym.strip().upper()
    if sym in XL:
        static_map = _spx_sector_members_map()
        members = static_map.get(sym, [])
        if members:
            return members
        else:
            return [str(h["asset"]).strip().upper() for h in store.get_holdings(conn, sym)]
    elif sym in (proxy_members := _facade_attr("INDUSTRY_PROXY_MEMBERS", INDUSTRY_PROXY_MEMBERS)):
        return list(proxy_members[sym])
    elif sym in BASKET_MEMBERS:
        return list(BASKET_MEMBERS[sym])
    else:
        return []


def _sector_fundamental_label(sym: str) -> str:
    if sym in INDUSTRY_PROXY_LABELS:
        return f"{sym}（{INDUSTRY_PROXY_LABELS[sym]}）"
    elif sym in sectors_screen.LABELS:
        return f"{sym}（{sectors_screen.LABELS[sym]}）"
    else:
        return sym


def catalog_items() -> list[CatalogItem]:
    items = [
        CatalogItem(key=key, label=label, kind="series", group=group, cadence=cadence)
        for key, label, cadence, group in SERIES_META
    ]
    for sym in EVENT_SECTOR_ETFS:
        items.append(
            CatalogItem(
                key=f"SECTOR_REL_1M:{sym}",
                label=f"{sym} 相对 SPY 1月超额（点时）",
                kind="series",
                group="sector",
                cadence="daily",
            )
        )
        items.append(
            CatalogItem(
                key=f"SECTOR_REL_3M:{sym}",
                label=f"{sym} 相对 SPY 3月超额（点时）",
                kind="series",
                group="sector",
                cadence="daily",
            )
        )
        items.append(
            CatalogItem(
                key=f"SECTOR_RVOL_5D:{sym}",
                label=f"{sym} 5日相对成交量（点时）",
                kind="series",
                group="sector",
                cadence="daily",
            )
        )
    for sym in SECTOR_FUNDAMENTAL_GROUPS:
        lbl = _sector_fundamental_label(sym)
        items.append(
            CatalogItem(
                key=f"SECTOR_PE:{sym}",
                label=f"{lbl} 整体 TTM 市盈率 PE（点时聚合）",
                kind="series",
                group="sector_fundamental",
                cadence="daily",
            )
        )
        items.append(
            CatalogItem(
                key=f"SECTOR_DEBT_EQUITY:{sym}",
                label=f"{lbl} 整体资产负债杠杆 Debt/Equity（点时聚合）",
                kind="series",
                group="sector_fundamental",
                cadence="daily",
            )
        )
        items.append(
            CatalogItem(
                key=f"SECTOR_NET_DEBT_EBITDA:{sym}",
                label=f"{lbl} 整体净债务/EBITDA（点时聚合）",
                kind="series",
                group="sector_fundamental",
                cadence="daily",
            )
        )
        items.append(
            CatalogItem(
                key=f"SECTOR_GROSS_MARGIN:{sym}",
                label=f"{lbl} 整体 TTM 毛利率 %（点时聚合）",
                kind="series",
                group="sector_fundamental",
                cadence="daily",
            )
        )
    for key, label, group in STATE_META:
        items.append(CatalogItem(key=key, label=label, kind="state", group=group, cadence="daily"))
    return items


def catalog_keys() -> tuple[frozenset[str], frozenset[str]]:
    items = catalog_items()
    series_keys = frozenset(
        item.key
        for item in items
        if item.kind == "series"
        and ev.is_series_ineligible(item.key) is None
        and item.key not in fred_data.EVENTS_INELIGIBLE_KEYS
    )
    state_keys = frozenset(item.key for item in items if item.kind == "state")
    return series_keys, state_keys


def _merge_bars(primary: list[Bar], legacy: Sequence[Bar] | None) -> list[Bar]:
    """Merge read-only legacy bars underneath main DB bars (main DB wins on overlap)."""
    if not legacy:
        return primary
    else:
        pass
    by_date: dict[str, Bar] = {b.date: b for b in legacy}
    for b in primary:
        by_date[b.date] = b
    return [by_date[d] for d in sorted(by_date)]


def load_event_inputs(
    conn: sqlite3.Connection,
    *,
    legacy_bars: Mapping[str, Sequence[Bar]] | None = None,
    needed_readings: frozenset[str] | None = None,
    target_symbol: str = ev.DEFAULT_TARGET_SYMBOL,
    extra_targets: Sequence[str] | None = None,
    include_regime_channels: bool = True,
) -> EventInputs:
    """Load point-in-time market, channel, valuation, and sector series (+ optional RO legacy).

    When `needed_readings` is provided, lazily queries ONLY the required SQLite series/states
    (plus `(CHANNEL_TREND, CHANNEL_CREDIT)` when `include_regime_channels=True`).
    """
    bar_cache: dict[str, list[Bar]] = {}
    fred_cache: dict[str, Series] = {}
    leg = legacy_bars or {}

    def get_bars(symbol: str) -> list[Bar]:
        if symbol not in bar_cache:
            bar_cache[symbol] = _merge_bars(store.get_bars(conn, symbol), leg.get(symbol))
        else:
            pass
        return bar_cache[symbol]

    def closes(symbol: str) -> Series:
        return [(b.date, b.close) for b in get_bars(symbol)]

    def fred(key: str) -> Series:
        if key not in fred_cache:
            fred_cache[key] = store.get_series(conn, key)
        else:
            pass
        return fred_cache[key]

    def cboe_series(cboe_key: str, fallback_key: str) -> Series:
        pts = fred(cboe_key)
        if pts:
            return pts
        else:
            return fred(fallback_key)

    def scaled(s: Series, factor: float) -> Series:
        return [(d, v * factor) for d, v in s]

    spx = closes("SPX")

    def _vix_ratio() -> Series:
        vix_s = closes("VIX")
        vix3m_fred = fred("VIX3M")
        vix3m_cboe = cboe_series("CBOE_VIX3M", "VIX3M")
        if vix3m_cboe and (not vix3m_fred or vix3m_cboe[-1][0] >= vix3m_fred[-1][0]):
            vix3m_use = vix3m_cboe
        else:
            vix3m_use = vix3m_fred
        return market_domain.ratio(vix_s, vix3m_use)

    series_builders: dict[str, Any] = {
        "SPX": lambda: spx,
        "NDX": lambda: closes("NDX"),
        "DJI": lambda: closes("DJI"),
        "RUT": lambda: closes("RUT"),
        "IWM": lambda: closes("IWM"),
        "RSP": lambda: closes("RSP"),
        "VIX": lambda: closes("VIX"),
        "VIX_RATIO": _vix_ratio,
        "VIX9D": lambda: cboe_series("CBOE_VIX9D", "VIX9D"),
        "VIX3M": lambda: cboe_series("CBOE_VIX3M", "VIX3M"),
        "VIX6M": lambda: cboe_series("CBOE_VIX6M", "VIX6M"),
        "VXN": lambda: cboe_series("CBOE_VXN", "VXN"),
        "SKEW": lambda: cboe_series("CBOE_SKEW", "SKEW"),
        "RUT_NDX": lambda: scaled(market_domain.ratio(closes("RUT"), closes("NDX")), 100.0),
        "DXY": lambda: closes("DXY"),
        "USDJPY": lambda: closes("USDJPY"),
        "MOVE": lambda: closes("MOVE"),
        "HY_OAS": lambda: fred("HY_OAS"),
        "BAA10Y": lambda: fred("BAA10Y"),
        "AAA10Y": lambda: fred("AAA10Y"),
        "BAA_AAA": lambda: market_domain.spread(fred("BAA10Y"), fred("AAA10Y")),
        "HYG_IEF": lambda: market_domain.ratio(closes("HYG"), closes("IEF")),
        "SPX_CAPE": lambda: fred(shiller_data.SERIES_KEY),
        "SPX_ERP": lambda: ev.compute_point_in_time_spx_erp(
            fred(shiller_data.SERIES_KEY),
            fred("REAL10Y"),
        ),
        "REAL10Y": lambda: fred("REAL10Y"),
        "US3M": lambda: closes("US3M"),
        "US2Y": lambda: fred("US2Y"),
        "US10Y": lambda: closes("US10Y"),
        "US30Y": lambda: closes("US30Y"),
        "CURVE": lambda: market_domain.spread(closes("US10Y"), closes("US3M")),
        "CURVE_2Y": lambda: market_domain.spread(closes("US10Y"), fred("US2Y")),
        "GOLD": lambda: closes("GOLD"),
        "SILVER": lambda: closes("SILVER"),
        "COPPER": lambda: closes("COPPER"),
        "WTI": lambda: closes("WTI"),
        "COPPER_GOLD": lambda: scaled(
            market_domain.ratio(closes("COPPER"), closes("GOLD")), 1000.0
        ),
        "RSP_EXCESS": lambda: market_domain.rolling_excess(closes("RSP"), closes("SPY"), 21),
        "SMH_EXCESS": lambda: market_domain.rolling_excess(closes("SMH"), closes("SPY"), 21),
        "XLK_EXCESS": lambda: market_domain.rolling_excess(closes("XLK"), closes("SPY"), 21),
        "XLI_EXCESS": lambda: market_domain.rolling_excess(closes("XLI"), closes("SPY"), 21),
        "DJI_EXCESS": lambda: market_domain.rolling_excess(closes("DJI"), closes("SPY"), 21),
    }

    if needed_readings is None:
        req_channels: set[str] = set(CHANNEL_MEMBERS.keys())
        req_state_rules: set[str] = set(STATE_RULES.keys())
        req_series: set[str] = set(series_builders.keys())
    else:
        req_channels = {
            k[8:].lower()
            for k in needed_readings
            if k.startswith("CHANNEL_") and k[8:].lower() in CHANNEL_MEMBERS
        }
        if include_regime_channels:
            req_channels.update({"trend", "credit"})
        else:
            pass
        req_state_rules = {k for k in needed_readings if k in STATE_RULES}
        series_to_state_rule = {s_key: st_key for st_key, (s_key, _) in STATE_RULES.items()}
        for ch_name in req_channels:
            for member_key in CHANNEL_MEMBERS[ch_name]:
                st_rule = series_to_state_rule.get(member_key)
                if st_rule is not None:
                    req_state_rules.add(st_rule)
                else:
                    pass
        req_series = {k for k in needed_readings if k in series_builders}
        req_series.add("SPX")
        for st_key in req_state_rules:
            req_series.add(STATE_RULES[st_key][0])
        if "credit" in req_channels:
            req_series.add("BAA10Y")
        else:
            pass
        norm_tgt = target_symbol.strip().upper() or ev.DEFAULT_TARGET_SYMBOL
        if norm_tgt in series_builders:
            req_series.add(norm_tgt)
        else:
            pass
        for sym in extra_targets or ():
            s_up = sym.strip().upper()
            if s_up in series_builders:
                req_series.add(s_up)
            else:
                pass

    series: dict[str, Series] = {key: series_builders[key]() for key in sorted(req_series)}

    cadences: dict[str, ev.Cadence] = {key: cad for key, _, cad, _ in SERIES_META}
    avail_rules: dict[str, AvailRule] = {
        "BAA10Y": fred_data.SPECS["BAA10Y"].avail_rule,
        "AAA10Y": fred_data.SPECS["AAA10Y"].avail_rule,
        "BAA_AAA": fred_data.SPECS["BAA10Y"].avail_rule,
        "SPX_CAPE": shiller_data.AVAIL_RULE,
        "SPX_ERP": "t1",
    }

    # Build point-in-time sector features lazily for requested sector keys (or all if unspecified).
    sector_syms = (
        sorted(
            {
                key.split(":", 1)[1]
                for key in needed_readings
                if key.startswith(("SECTOR_REL_1M:", "SECTOR_REL_3M:", "SECTOR_RVOL_5D:"))
            }
        )
        if needed_readings is not None
        else list(EVENT_SECTOR_ETFS)
    )
    spy_for_sector = closes("SPY") if sector_syms else []
    for sym in sector_syms:
        bars = get_bars(sym)
        sym_closes = [(b.date, b.close) for b in bars]
        sym_vols = [(b.date, b.volume) for b in bars]
        rel1m_key = f"SECTOR_REL_1M:{sym}"
        rel3m_key = f"SECTOR_REL_3M:{sym}"
        rvol_key = f"SECTOR_RVOL_5D:{sym}"
        if needed_readings is None or rel1m_key in needed_readings:
            series[rel1m_key] = ev.compute_point_in_time_sector_rel(sym_closes, spy_for_sector, 21)
            cadences[rel1m_key] = "daily"
        else:
            pass
        if needed_readings is None or rel3m_key in needed_readings:
            series[rel3m_key] = ev.compute_point_in_time_sector_rel(sym_closes, spy_for_sector, 63)
            cadences[rel3m_key] = "daily"
        else:
            pass
        if needed_readings is None or rvol_key in needed_readings:
            series[rvol_key] = ev.compute_point_in_time_rvol(sym_vols, 5, 20)
            cadences[rvol_key] = "daily"
        else:
            pass

    def target_closes(symbol: str) -> Series:
        direct = closes(symbol)
        if direct:
            return direct
        elif symbol in BASKET_MEMBERS:
            synth = data_baskets.basket_bars(conn, symbol)
            if not synth:
                return []
            else:
                return [(b.date, b.close) for b in synth]
        else:
            return []

    norm_target = target_symbol.strip().upper() or ev.DEFAULT_TARGET_SYMBOL
    target_prices: dict[str, Series] = {"SPX": spx}
    targets_to_load: list[str] = []
    if norm_target != "SPX":
        targets_to_load.append(norm_target)
    else:
        pass
    for extra in extra_targets or ():
        norm_extra = extra.strip().upper()
        if norm_extra and norm_extra != "SPX" and norm_extra not in targets_to_load:
            targets_to_load.append(norm_extra)
        else:
            pass
    for t_sym in targets_to_load:
        target_prices[t_sym] = target_closes(t_sym)

    # Lazily compute point-in-time sector/industry SEC fundamental aggregates ONLY when requested.
    if needed_readings is not None:
        req_fund_metrics: dict[str, set[sec_fund.SectorFundamentalMetric]] = {}
        for key in needed_readings:
            parsed_fund = sec_fund.parse_sector_fundamental_key(key)
            if parsed_fund is not None:
                metric_name, grp_sym = parsed_fund
                req_fund_metrics.setdefault(grp_sym, set()).add(metric_name)
            else:
                pass
        if req_fund_metrics:
            fund_calendar = sorted(
                {d for d, _ in spx} | {d for d, _ in target_prices.get(norm_target, ())}
            )
            group_members: dict[str, list[str]] = {
                grp: _facade_attr(
                    "_sector_fundamental_constituents", _sector_fundamental_constituents
                )(conn, grp)
                for grp in req_fund_metrics
            }
            metric_to_prefix = {v: k for k, v in sec_fund.METRIC_PREFIX_TO_KEY.items()}
            db_path_key = _db_file_path(conn) if legacy_bars is None else ""
            cal_sig = (
                fund_calendar[0] if fund_calendar else "",
                fund_calendar[-1] if fund_calendar else "",
                len(fund_calendar),
                hashlib.sha256("\n".join(fund_calendar).encode("ascii")).hexdigest()[:16],
            )

            missing_by_grp: dict[str, set[sec_fund.SectorFundamentalMetric]] = {}
            group_fingerprints: dict[tuple[str, bool], tuple[object, ...]] = {}
            with _SECTOR_FUND_CACHE_LOCK:
                cur_epoch = _SECTOR_FUND_CACHE_EPOCH

            def _memo_sf_key(
                g_sym: str,
                m_nm: str,
                mem_list: Sequence[str],
                fp_val: tuple[object, ...],
            ) -> str:
                sig_raw = json.dumps(
                    [g_sym, m_nm, list(mem_list), list(cal_sig), list(fp_val)],
                    sort_keys=True,
                )
                sig_hash = hashlib.sha256(sig_raw.encode("utf-8")).hexdigest()[:20]
                return f"sector-fund:v1:e{cur_epoch}:{g_sym}:{m_nm}:{sig_hash}"

            for grp_sym, metrics_set in req_fund_metrics.items():
                members = group_members.get(grp_sym, [])
                for m_name in metrics_set:
                    if db_path_key:
                        need_b = m_name == "pe"
                        fp_key = (grp_sym, need_b)
                        if fp_key not in group_fingerprints:
                            group_fingerprints[fp_key] = store.sector_fundamental_fingerprint(
                                conn, members, include_bars=need_b
                            )
                        else:
                            pass
                        cache_key = (
                            db_path_key,
                            grp_sym,
                            m_name,
                            tuple(members),
                            cal_sig,
                            group_fingerprints[fp_key],
                        )
                        with _SECTOR_FUND_CACHE_LOCK:
                            hit = _SECTOR_FUND_CACHE.get(cache_key)
                            if hit is not None:
                                _SECTOR_FUND_CACHE.move_to_end(cache_key)
                            else:
                                pass
                        if hit is not None:
                            full_key = f"{metric_to_prefix[m_name]}{grp_sym}"
                            series[full_key] = list(hit)
                            cadences[full_key] = "daily"
                            continue
                        else:
                            pass
                    else:
                        pass
                    missing_by_grp.setdefault(grp_sym, set()).add(m_name)

            if missing_by_grp:
                # Coalesce concurrent requests (e.g. `/timeline` + `/co-occurrence`) on the same
                # sector-fundamental group so heavy SEC EDGAR aggregation runs once, and persist
                # through `memo.remember` (`screen_snapshots`) so warm/restarted views stay <200ms.
                sf_flight_key: tuple[object, ...] | None = (
                    (db_path_key, tuple(sorted(missing_by_grp.keys())), cal_sig)
                    if db_path_key
                    else None
                )
                flight_lock = (
                    _acquire_sector_fund_key_lock(sf_flight_key)
                    if sf_flight_key is not None
                    else None
                )
                try:
                    # Re-check L1 RAM cache after acquiring single-flight lock.
                    if db_path_key:
                        still_missing: dict[str, set[sec_fund.SectorFundamentalMetric]] = {}
                        for grp_sym, metrics_set in missing_by_grp.items():
                            members = group_members.get(grp_sym, [])
                            for m_name in metrics_set:
                                fp = group_fingerprints.get((grp_sym, m_name == "pe"))
                                if fp is not None:
                                    cache_key = (
                                        db_path_key,
                                        grp_sym,
                                        m_name,
                                        tuple(members),
                                        cal_sig,
                                        fp,
                                    )
                                    with _SECTOR_FUND_CACHE_LOCK:
                                        hit2 = _SECTOR_FUND_CACHE.get(cache_key)
                                        if hit2 is not None:
                                            _SECTOR_FUND_CACHE.move_to_end(cache_key)
                                        else:
                                            pass
                                    if hit2 is not None:
                                        full_key = f"{metric_to_prefix[m_name]}{grp_sym}"
                                        series[full_key] = list(hit2)
                                        cadences[full_key] = "daily"
                                        continue
                                    else:
                                        pass
                                else:
                                    pass
                                still_missing.setdefault(grp_sym, set()).add(m_name)
                        missing_by_grp = still_missing
                    else:
                        pass

                    if missing_by_grp:
                        # Check SQLite `screen_snapshots` via `memo.remember` for single metrics,
                        # or batch-compute all remaining missing metrics once.
                        if db_path_key and len(missing_by_grp) == 1:
                            only_grp, only_metrics = next(iter(missing_by_grp.items()))
                            if len(only_metrics) == 1:
                                only_m = next(iter(only_metrics))
                                only_members = group_members.get(only_grp, [])
                                only_fp = group_fingerprints.get((only_grp, only_m == "pe"))
                                if only_fp is not None:
                                    mkey = _memo_sf_key(only_grp, only_m, only_members, only_fp)

                                    def _build_single_sf() -> _SectorFundSeriesSnapshot:
                                        persisted = memo.load_persisted_snapshot(conn, mkey)
                                        if persisted is not None:
                                            try:
                                                return (
                                                    _SectorFundSeriesSnapshot.model_validate_json(
                                                        persisted.json_bytes
                                                    )
                                                )
                                            except ValueError:
                                                pass
                                        else:
                                            pass
                                        f_by_s = (
                                            store.list_financial_facts_for_symbols(
                                                conn,
                                                only_members,
                                                concepts=sec_fund.concepts_for_metrics(
                                                    frozenset({only_m})
                                                ),
                                            )
                                            if only_members
                                            else {}
                                        )
                                        s_by_s = (
                                            store.list_edgar_submissions(conn, only_members)
                                            if only_members
                                            else {}
                                        )
                                        b_by_s = (
                                            {m: get_bars(m) for m in only_members}
                                            if only_m == "pe"
                                            else {}
                                        )
                                        c_map = sec_fund.compute_sector_fundamental_series(
                                            calendar=fund_calendar,
                                            constituents=only_members,
                                            bars_by_symbol=b_by_s,
                                            facts_by_symbol=f_by_s,
                                            submissions_by_symbol=s_by_s,
                                            metrics=frozenset({only_m}),
                                        )
                                        return _SectorFundSeriesSnapshot(
                                            points=list(c_map.get(only_m, ()))
                                        )

                                    snap_obj = memo.remember_entry(
                                        conn,
                                        mkey,
                                        _build_single_sf,
                                        require_value=True,
                                        persist=True,
                                    ).value
                                    pts_single = list(snap_obj.points)
                                    full_key = f"{metric_to_prefix[only_m]}{only_grp}"
                                    series[full_key] = pts_single
                                    cadences[full_key] = "daily"
                                    c_key = (
                                        db_path_key,
                                        only_grp,
                                        only_m,
                                        tuple(only_members),
                                        cal_sig,
                                        only_fp,
                                    )
                                    with _SECTOR_FUND_CACHE_LOCK:
                                        _SECTOR_FUND_CACHE[c_key] = list(pts_single)
                                        _SECTOR_FUND_CACHE.move_to_end(c_key)
                                        while len(_SECTOR_FUND_CACHE) > _SECTOR_FUND_CACHE_MAX:
                                            _SECTOR_FUND_CACHE.popitem(last=False)
                                    missing_by_grp = {}
                                else:
                                    pass
                            else:
                                pass
                        else:
                            pass
                    else:
                        pass

                    if missing_by_grp:
                        all_constituents = sorted(
                            {m for grp in missing_by_grp for m in group_members.get(grp, ())}
                        )
                        all_req_metrics = frozenset(
                            m for metrics_set in missing_by_grp.values() for m in metrics_set
                        )
                        facts_by_sym = (
                            store.list_financial_facts_for_symbols(
                                conn,
                                all_constituents,
                                concepts=sec_fund.concepts_for_metrics(all_req_metrics),
                            )
                            if all_constituents
                            else {}
                        )
                        subs_by_sym = (
                            store.list_edgar_submissions(conn, all_constituents)
                            if all_constituents
                            else {}
                        )
                        pe_members = sorted(
                            {
                                m
                                for grp, metrics_set in missing_by_grp.items()
                                if "pe" in metrics_set
                                for m in group_members.get(grp, ())
                            }
                        )
                        bars_by_sym = {m: get_bars(m) for m in pe_members}
                        for grp_sym, metrics_set in missing_by_grp.items():
                            members = group_members.get(grp_sym, [])
                            computed_map = sec_fund.compute_sector_fundamental_series(
                                calendar=fund_calendar,
                                constituents=members,
                                bars_by_symbol=bars_by_sym,
                                facts_by_symbol=facts_by_sym,
                                submissions_by_symbol=subs_by_sym,
                                metrics=frozenset(metrics_set),
                            )
                            for m_name, pts in computed_map.items():
                                full_key = f"{metric_to_prefix[m_name]}{grp_sym}"
                                series[full_key] = pts
                                cadences[full_key] = "daily"
                                if db_path_key:
                                    need_b = m_name == "pe"
                                    fp = group_fingerprints.get((grp_sym, need_b))
                                    if fp is not None:
                                        cache_key = (
                                            db_path_key,
                                            grp_sym,
                                            m_name,
                                            tuple(members),
                                            cal_sig,
                                            fp,
                                        )
                                        with _SECTOR_FUND_CACHE_LOCK:
                                            _SECTOR_FUND_CACHE[cache_key] = list(pts)
                                            _SECTOR_FUND_CACHE.move_to_end(cache_key)
                                            while len(_SECTOR_FUND_CACHE) > _SECTOR_FUND_CACHE_MAX:
                                                _SECTOR_FUND_CACHE.popitem(last=False)
                                        mkey = _memo_sf_key(grp_sym, m_name, members, fp)
                                        memo.remember_entry(
                                            conn,
                                            mkey,
                                            lambda p=list(pts): _SectorFundSeriesSnapshot(points=p),
                                            require_value=True,
                                            persist=True,
                                        )
                                    else:
                                        pass
                                else:
                                    pass
                    else:
                        pass
                finally:
                    if sf_flight_key is not None and flight_lock is not None:
                        _release_sector_fund_key_lock(sf_flight_key, flight_lock)
                    else:
                        pass
            else:
                pass
        else:
            pass
    else:
        pass

    # Replay ONLY requested risk reading histories and channel states strictly point-in-time.
    rule_histories: dict[str, risk.History] = {}
    states: dict[str, risk.History] = {}
    state_members: dict[str, tuple[str, ...]] = {}
    for state_key, (series_key, rule_fn) in STATE_RULES.items():
        if state_key not in req_state_rules:
            continue
        else:
            pass
        hist = risk.history(rule_fn, series.get(series_key, []))
        rule_histories[series_key] = hist
        states[state_key] = hist
        cadences[state_key] = "daily"
        state_members[state_key] = (series_key,)

    if req_channels:
        calendar = [d for d, _ in spx]
        member_lists = {
            ch: (list(keys) if ch in req_channels else []) for ch, keys in CHANNEL_MEMBERS.items()
        }
        replayed = risk.replay(rule_histories, member_lists, calendar)
        for ch_key in sorted(req_channels):
            reading_keys = CHANNEL_MEMBERS[ch_key]
            state_key = f"CHANNEL_{ch_key.upper()}"
            ch_hist: risk.History = [(day.date, day.channels[ch_key]) for day in replayed]
            if ch_key == "credit":
                ch_hist = ev.fill_credit_channel_with_baa10y(
                    ch_hist,
                    series.get("BAA10Y", []),
                    avail_rule=fred_data.SPECS["BAA10Y"].avail_rule,
                )
            else:
                pass
            states[state_key] = ch_hist
            cadences[state_key] = "daily"
            state_members[state_key] = reading_keys
    else:
        pass

    return EventInputs(
        benchmark_spx=spx,
        series=series,
        states=states,
        cadences=cadences,
        avail_rules=avail_rules,
        state_members=state_members,
        target_prices=target_prices,
    )


def _collect_needed_readings(
    spec: ev.EventSpec, refs: Mapping[str, ev.EventSpec]
) -> frozenset[str]:
    readings: set[str] = set()
    seen: set[str] = set()
    stack = [spec]
    while stack:
        cur = stack.pop()
        if cur.key in seen:
            continue
        else:
            pass
        seen.add(cur.key)
        for cond in cur.conditions:
            if cond.kind == "event_ref":
                ref_spec = refs.get(cond.reading)
                if ref_spec is not None:
                    stack.append(ref_spec)
                else:
                    pass
            else:
                readings.add(cond.reading)
    return frozenset(readings)


_MACRO_INDEX_CACHE_MAX = 8
_MACRO_INDEX_CACHE_LOCK = threading.Lock()
_MACRO_INDEX_CACHE: OrderedDict[
    tuple[str, memo.Stamp], tuple[market_domain.PointInTimeMacroIndex, str | None]
] = OrderedDict()
_MACRO_INDEX_BUILD_LOCKS_GUARD = threading.Lock()
_MACRO_INDEX_BUILD_LOCKS: dict[tuple[str, memo.Stamp], tuple[threading.RLock, int]] = {}


def _acquire_key_lock(
    guard: threading.Lock,
    table: dict[Any, tuple[threading.RLock, int]],
    key: Any,
) -> threading.RLock:
    with guard:
        entry = table.get(key)
        if entry is None:
            lock = threading.RLock()
            table[key] = (lock, 1)
        else:
            lock, cnt = entry
            table[key] = (lock, cnt + 1)
    lock.acquire()
    return lock


def _release_key_lock(
    guard: threading.Lock,
    table: dict[Any, tuple[threading.RLock, int]],
    key: Any,
    lock: threading.RLock,
) -> None:
    lock.release()
    with guard:
        entry = table.get(key)
        if entry is not None:
            _, cnt = entry
            if cnt <= 1:
                table.pop(key, None)
            else:
                table[key] = (lock, cnt - 1)
        else:
            pass


def _load_macro_index_for_co_occurrence(
    conn: sqlite3.Connection,
) -> tuple[market_domain.PointInTimeMacroIndex, str | None]:
    db_path = memo._db_file(conn)
    cache_key: tuple[str, memo.Stamp] | None = None
    if db_path:
        cache_key = (db_path, memo._stamp(conn, db_path))
        with _MACRO_INDEX_CACHE_LOCK:
            hit = _MACRO_INDEX_CACHE.get(cache_key)
            if hit is not None:
                _MACRO_INDEX_CACHE.move_to_end(cache_key)
                return hit
            else:
                pass
    else:
        pass

    flight_lock = (
        _acquire_key_lock(_MACRO_INDEX_BUILD_LOCKS_GUARD, _MACRO_INDEX_BUILD_LOCKS, cache_key)
        if cache_key is not None
        else None
    )
    try:
        if cache_key is not None:
            with _MACRO_INDEX_CACHE_LOCK:
                hit2 = _MACRO_INDEX_CACHE.get(cache_key)
                if hit2 is not None:
                    _MACRO_INDEX_CACHE.move_to_end(cache_key)
                    return hit2
                else:
                    pass
        else:
            pass

        bar_syms = [
            "SPX",
            "SPY",
            "QQQ",
            "RSP",
            "VIX",
            "HYG",
            "IEF",
            "US10Y",
            "MOVE",
            "USDJPY",
        ]
        closes_map = store.batch_closes(conn, bar_syms)
        spx = closes_map.get("SPX", [])
        vix3m_cboe = store.get_series(conn, "CBOE_VIX3M")
        vix3m_fred = store.get_series(conn, "VIX3M")
        if vix3m_cboe and (not vix3m_fred or vix3m_cboe[-1][0] >= vix3m_fred[-1][0]):
            vix3m = vix3m_cboe
        else:
            vix3m = vix3m_fred

        skew_cboe = store.get_series(conn, "CBOE_SKEW")
        skew_fb = store.get_series(conn, "SKEW")
        if skew_cboe and (not skew_fb or skew_cboe[-1][0] >= skew_fb[-1][0]):
            skew = skew_cboe
        else:
            skew = skew_fb

        sofr_rows = plumbing_domain.compute_sofr_iorb_spread(
            store.get_series(conn, "SOFR"),
            store.get_series(conn, "IOER"),
            store.get_series(conn, "IORB"),
            as_of=None,
        )
        sofr_5d = plumbing_domain.compute_rolling_median([(d, v) for d, v, _ in sofr_rows])

        idx = market_domain.PointInTimeMacroIndex(
            spx=spx,
            spy=closes_map.get("SPY", []),
            qqq=closes_map.get("QQQ", []),
            rsp=closes_map.get("RSP", []),
            vix=closes_map.get("VIX", []),
            vix3m=vix3m,
            skew=skew,
            hy_oas=store.get_series(conn, "HY_OAS"),
            baa10y=store.get_series(conn, "BAA10Y"),
            hyg_ief=market_domain.ratio(closes_map.get("HYG", []), closes_map.get("IEF", [])),
            us10y=closes_map.get("US10Y", []),
            real10y=store.get_series(conn, "REAL10Y"),
            move=closes_map.get("MOVE", []),
            usdjpy=closes_map.get("USDJPY", []),
            sofr_iorb_5d_series=sofr_5d,
        )
        spx_as_of = spx[-1][0] if spx else None
        built = (idx, spx_as_of)
        if cache_key is not None:
            with _MACRO_INDEX_CACHE_LOCK:
                _MACRO_INDEX_CACHE[cache_key] = built
                _MACRO_INDEX_CACHE.move_to_end(cache_key)
                while len(_MACRO_INDEX_CACHE) > _MACRO_INDEX_CACHE_MAX:
                    _MACRO_INDEX_CACHE.popitem(last=False)
        else:
            pass
        return built
    finally:
        if cache_key is not None and flight_lock is not None:
            _release_key_lock(
                _MACRO_INDEX_BUILD_LOCKS_GUARD,
                _MACRO_INDEX_BUILD_LOCKS,
                cache_key,
                flight_lock,
            )
        else:
            pass
