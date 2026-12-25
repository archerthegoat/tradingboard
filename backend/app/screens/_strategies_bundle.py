"""MarketDataBundle loader, Dev FP cache, read context, and `target_exposure/1` builder."""

from __future__ import annotations

import json
import math
import sqlite3
import threading
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

from app.data import store
from app.domain import calendar as cal
from app.domain import events as ev
from app.domain import strategy_engine as eng
from app.domain import strategy_spec as sp
from app.domain import strategy_validation as sv
from app.domain import total_return as tr
from app.domain import verify_core
from app.domain.bars import Bar
from app.screens import events as events_screen
from app.screens import memo
from app.screens._strategies_models import (
    OOS_STATUS_ENUMS,
    VERDICT_ENUMS,
    TargetExposureSignalResponse,
    validate_optional_iso_day,
)

_DEV_FP_CACHE_MAX = 256


_DEV_FP_CACHE_LOCK = threading.Lock()


_DevFpCacheKey = tuple[str, memo.Stamp, str, int]


_DevFpCacheVal = tuple[str, str, str | None, str | None]


_DEV_FP_CACHE: OrderedDict[_DevFpCacheKey, _DevFpCacheVal] = OrderedDict()


@dataclass(frozen=True)
class _DevStageBMetrics:
    """Hydrated Stage B Dev risk/return metrics for legacy reports missing modern fields."""

    mdd_strat_dev_stage_b_frac: float | None
    cagr_a_stage_b_pct: float | None
    ulcer_a_stage_b_pct: float | None
    total_sharpe_stage_b: float | None
    excess_ir_stage_b: float | None


_DEV_STAGE_B_CACHE_MAX = 256
_DEV_STAGE_B_CACHE_LOCK = threading.Lock()
_DevStageBCacheKey = tuple[str, memo.Stamp, str, str]
_DEV_STAGE_B_CACHE: OrderedDict[_DevStageBCacheKey, _DevStageBMetrics | None] = OrderedDict()


def clear_strategy_dev_cache() -> None:
    """Clear bounded in-process Dev fingerprint & Stage B caches (tests & invalidation)."""
    with _DEV_FP_CACHE_LOCK:
        _DEV_FP_CACHE.clear()
    with _DEV_STAGE_B_CACHE_LOCK:
        _DEV_STAGE_B_CACHE.clear()


def _invalidate_strategy_caches(conn: sqlite3.Connection) -> None:
    """Drop cached strategy list/item views (and cross-table event/radar views) after writes."""
    memo.invalidate(conn, "strategies")
    memo.invalidate(conn, "strategy")
    memo.invalidate(conn, "events")
    memo.invalidate(conn, "screen_radar")
    memo.invalidate(conn, "search_index")
    clear_strategy_dev_cache()


def _strategies_db_watermark(conn: sqlite3.Connection) -> tuple[int, str, str, str, int, str]:
    """Cheap index-backed watermark guarding against direct out-of-band & DDL mutations."""
    sv_row = conn.execute("PRAGMA schema_version").fetchone()
    schema_ver = int(sv_row[0]) if sv_row is not None else 0
    row = conn.execute(
        "SELECT "
        "(SELECT COUNT(*) FROM strategies), "
        "(SELECT COALESCE(MAX(updated_at), '') FROM strategies), "
        "(SELECT COALESCE(MAX(id), 0) FROM strategy_trials), "
        "(SELECT COALESCE(MAX(id), 0) FROM event_trials), "
        "(SELECT COALESCE(MAX(id), 0) FROM simulation_runs)"
    ).fetchone()
    if row is None:
        return (0, "", "0", "0", schema_ver, "0")
    else:
        return (int(row[0]), str(row[1]), str(row[2]), str(row[3]), schema_ver, str(row[4]))


@dataclass
class _StrategyReadContext:
    """Request-local shared cache deduplicating SQLite reads across strategy rows."""

    bars_by_symbol: dict[str, list[Bar]] = field(default_factory=dict)
    dividends_by_symbol: dict[str, list[tuple[str, float]]] = field(default_factory=dict)
    coverage_by_symbol: dict[str, tuple[str, str, str] | None] = field(default_factory=dict)
    instrument_kinds: dict[str, str | None] = field(default_factory=dict)
    us3m_series: list[tuple[str, float]] | None = None
    us3m_bars: list[Bar] | None = None
    event_watermark_id: int | None = None
    latest_event_specs: (
        tuple[dict[str, ev.EventSpec], dict[str, int], dict[tuple[str, int], ev.EventSpec]] | None
    ) = None
    latest_trials_by_hash: dict[str, sqlite3.Row | None] | None = None
    promotable_trials_by_hash: dict[str, sqlite3.Row | None] | None = None

    def get_bars(self, conn: sqlite3.Connection, symbol: str) -> list[Bar]:
        if symbol not in self.bars_by_symbol:
            self.bars_by_symbol[symbol] = store.get_bars(conn, symbol)
        else:
            pass
        return self.bars_by_symbol[symbol]

    def preload_symbols(
        self,
        conn: sqlite3.Connection,
        symbols: Sequence[str],
        *,
        need_dividends: bool,
        need_us3m: bool,
    ) -> None:
        missing_bars = [s for s in dict.fromkeys(symbols) if s not in self.bars_by_symbol]
        if missing_bars:
            for sym in missing_bars:
                self.bars_by_symbol[sym] = []
            rows = conn.execute(
                "SELECT symbol, date, open, high, low, close, volume FROM daily_bars "
                "WHERE symbol IN (SELECT DISTINCT value FROM json_each(?)) "
                "ORDER BY symbol, date",
                (json.dumps(missing_bars),),
            )
            for r in rows:
                self.bars_by_symbol[str(r[0])].append(Bar(r[1], r[2], r[3], r[4], r[5], r[6]))
        else:
            pass

        missing_kinds = [s for s in dict.fromkeys(symbols) if s not in self.instrument_kinds]
        if missing_kinds:
            for sym in missing_kinds:
                self.instrument_kinds[sym] = None
            krows = conn.execute(
                "SELECT symbol, kind FROM instruments "
                "WHERE symbol IN (SELECT DISTINCT value FROM json_each(?))",
                (json.dumps(missing_kinds),),
            )
            for kr in krows:
                self.instrument_kinds[str(kr[0])] = str(kr[1]) if kr[1] is not None else None
        else:
            pass

        if need_dividends:
            missing_divs = [s for s in dict.fromkeys(symbols) if s not in self.dividends_by_symbol]
            if missing_divs:
                for sym in missing_divs:
                    self.dividends_by_symbol[sym] = []
                    self.coverage_by_symbol[sym] = None
                drows = conn.execute(
                    "SELECT symbol, ex_date, cash_amount FROM dividends "
                    "WHERE symbol IN (SELECT DISTINCT value FROM json_each(?)) "
                    "ORDER BY symbol, ex_date",
                    (json.dumps(missing_divs),),
                )
                for dr in drows:
                    self.dividends_by_symbol[str(dr[0])].append((str(dr[1]), float(dr[2])))
                crows = conn.execute(
                    "SELECT symbol, synced_from, synced_to, source FROM dividend_coverage "
                    "WHERE symbol IN (SELECT DISTINCT value FROM json_each(?))",
                    (json.dumps(missing_divs),),
                )
                for cr in crows:
                    self.coverage_by_symbol[str(cr[0])] = (
                        str(cr[1]),
                        str(cr[2]),
                        str(cr[3]),
                    )
            else:
                pass
        else:
            pass

        if need_us3m:
            if self.us3m_series is None:
                self.us3m_series = store.get_series(conn, "US3M")
            else:
                pass
            if self.us3m_bars is None:
                self.us3m_bars = self.get_bars(conn, "US3M")
            else:
                pass
        else:
            pass

    def get_dividends(
        self, conn: sqlite3.Connection, symbol: str, *, end_date: str | None = None
    ) -> list[tuple[str, float]]:
        if symbol not in self.dividends_by_symbol:
            self.dividends_by_symbol[symbol] = store.get_dividends(conn, symbol)
        else:
            pass
        all_divs = self.dividends_by_symbol[symbol]
        if end_date is None:
            return all_divs
        else:
            return [(d, amt) for d, amt in all_divs if d <= end_date]

    def get_dividend_coverage(
        self, conn: sqlite3.Connection, symbol: str
    ) -> tuple[str, str, str] | None:
        if symbol not in self.coverage_by_symbol:
            self.coverage_by_symbol[symbol] = store.get_dividend_coverage(conn, symbol)
        else:
            pass
        return self.coverage_by_symbol[symbol]

    def get_instrument_kind(self, conn: sqlite3.Connection, symbol: str) -> str | None:
        if symbol not in self.instrument_kinds:
            self.instrument_kinds[symbol] = store.instrument_kind(conn, symbol)
        else:
            pass
        return self.instrument_kinds[symbol]

    def get_us3m_series(self, conn: sqlite3.Connection) -> list[tuple[str, float]]:
        if self.us3m_series is None:
            self.us3m_series = store.get_series(conn, "US3M")
        else:
            pass
        return self.us3m_series

    def get_us3m_bars(self, conn: sqlite3.Connection) -> list[Bar]:
        if self.us3m_bars is None:
            self.us3m_bars = self.get_bars(conn, "US3M")
        else:
            pass
        return self.us3m_bars

    def get_event_watermark_id(self, conn: sqlite3.Connection) -> int:
        if self.event_watermark_id is None:
            tail = conn.execute("SELECT id FROM event_trials ORDER BY id DESC LIMIT 1").fetchone()
            self.event_watermark_id = int(tail["id"]) if tail is not None else 0
        else:
            pass
        return self.event_watermark_id

    def get_latest_event_specs(
        self, conn: sqlite3.Connection
    ) -> tuple[dict[str, ev.EventSpec], dict[str, int], dict[tuple[str, int], ev.EventSpec]]:
        if self.latest_event_specs is None:
            self.latest_event_specs = events_screen._latest_specs_and_versions(conn)
        else:
            pass
        return self.latest_event_specs

    def preload_strategy_trials(
        self,
        conn: sqlite3.Connection,
        spec_hashes: Sequence[str],
        *,
        chain_ok: bool,
    ) -> None:
        unique = list(dict.fromkeys(spec_hashes))
        latest_current: dict[str, sqlite3.Row | None] = {h: None for h in unique}
        latest_any: dict[str, sqlite3.Row | None] = {h: None for h in unique}
        prom_map: dict[str, sqlite3.Row | None] = {h: None for h in unique}
        if unique:
            all_rows = conn.execute(
                "SELECT * FROM strategy_trials "
                "WHERE spec_hash IN (SELECT DISTINCT value FROM json_each(?)) "
                "ORDER BY id DESC",
                (json.dumps(unique),),
            ).fetchall()
            for tr_row in all_rows:
                sh = str(tr_row["spec_hash"])
                is_active_proto = (
                    str(tr_row["protocol_version"]) in sp.ACTIVE_WRITE_PROTOCOL_VERSIONS
                )
                if latest_any.get(sh) is None:
                    latest_any[sh] = tr_row
                else:
                    pass
                if is_active_proto and latest_current.get(sh) is None:
                    latest_current[sh] = tr_row
                else:
                    pass
                if (
                    chain_ok
                    and is_active_proto
                    and prom_map.get(sh) is None
                    and str(tr_row["oos_start"]) == verify_core.FINAL_OOS_START
                    and str(tr_row["verdict"]) == "promotable"
                    and str(tr_row["mode"]) == "promote_check"
                    and tr_row["dev_pass"] == 1
                    and tr_row["fdr_pass"] == 1
                    and tr_row["oos_pass"] == 1
                    and str(tr_row["data_tier"]) == "tradeable_etf"
                    and tr_row["survivorship_unverified"] == 0
                    and str(tr_row["evidence_grade"]) == "dev_significant_oos_consistent"
                ):
                    prom_map[sh] = tr_row
                else:
                    pass
        else:
            pass
        self.latest_trials_by_hash = {
            h: (latest_current[h] if latest_current[h] is not None else latest_any[h])
            for h in unique
        }
        self.promotable_trials_by_hash = prom_map


def resolve_universe_tiers_and_survivorship(
    conn: sqlite3.Connection,
    spec: sp.StrategySpec,
    *,
    ctx: _StrategyReadContext | None = None,
) -> tuple[dict[str, tr.DataTier], tr.DataTier, bool]:
    """Classify each universe & defensive symbol from `instruments.kind` (fail-closed)."""
    tiers: dict[str, tr.DataTier] = {}
    survivorship_unverified = False
    tier_syms = (
        (*spec.universe.symbols, spec.execution.defensive_asset)
        if spec.execution.defensive_asset is not None
        else spec.universe.symbols
    )
    for sym in tier_syms:
        kind = (
            ctx.get_instrument_kind(conn, sym)
            if ctx is not None
            else store.instrument_kind(conn, sym)
        )
        if kind == "etf":
            tiers[sym] = "tradeable_etf"
        elif kind == "stock":
            tiers[sym] = "tradeable_etf"
            survivorship_unverified = True
        else:
            tiers[sym] = "untradeable_index"
    agg_tier = sv.resolve_strategy_data_tier(tiers)
    return tiers, agg_tier, survivorship_unverified


def _collect_spec_event_ref_tuples(spec: sp.StrategySpec) -> list[tuple[str, str, str, str]]:
    """Return sorted unique `(event_key, event_version, event_spec_hash, events_version)` refs."""
    raw_refs: dict[tuple[str, str, str, str], None] = {}
    for node in store._collect_spec_primitives(spec):
        if node.kind == "event_ref" and node.event_key is not None:
            raw_refs[
                (
                    node.event_key,
                    str(node.event_version or ""),
                    str(node.event_spec_hash or ""),
                    str(node.events_version or ""),
                )
            ] = None
            if node.exit_event_ref is not None:
                ex = node.exit_event_ref
                raw_refs[
                    (ex.event_key, ex.event_version, ex.event_spec_hash, ex.events_version)
                ] = None
            else:
                pass
        else:
            pass
    return sorted(raw_refs.keys())


def _resolve_event_spec_and_meta(
    conn: sqlite3.Connection,
    *,
    event_key: str,
    event_version: str,
    event_spec_hash: str,
    events_version: str,
    latest_specs: Mapping[str, ev.EventSpec],
    by_kv: Mapping[tuple[str, int], ev.EventSpec],
    require_ledger: bool,
) -> tuple[ev.EventSpec, dict[str, ev.EventSpec], sp.EventOrthogonalityMeta] | None:
    """Resolve pinned upstream event definition + orthogonality metadata from ledger/store."""
    trial_row = conn.execute(
        "SELECT spec_json, hypothesis_family FROM event_trials "
        "WHERE events_version = ? AND spec_hash = ? ORDER BY id ASC LIMIT 1",
        (events_version, event_spec_hash),
    ).fetchone()

    ev_spec: ev.EventSpec | None = None
    fam_name: str | None = None
    if trial_row is not None:
        fam_name = str(trial_row["hypothesis_family"])
        try:
            parsed = ev.spec_from_dict(json.loads(str(trial_row["spec_json"])))
        except (ValueError, json.JSONDecodeError):
            parsed = None
        if parsed is not None and parsed.key == event_key:
            ev_spec = parsed
        else:
            return None
    elif not require_ledger:
        cand = by_kv.get((event_key, int(event_version))) if event_version.isdigit() else None
        if cand is None:
            cand = latest_specs.get(event_key)
        else:
            pass
        if cand is None:
            return None
        else:
            ev_spec = cand
            fam_name = f"unregistered:{cand.key}"
    else:
        return None

    # Resolve transitive sub-event definitions (if any) and verify hash matches pinned hash.
    sub_refs: dict[str, ev.EventSpec] = dict(latest_specs)
    try:
        actual_hash = ev.compute_spec_hash(ev_spec, referenced_events=sub_refs)
    except ValueError:
        return None
    if actual_hash != event_spec_hash:
        return None
    else:
        pass

    roots = ev.spec_reading_roots(ev_spec, referenced_events=sub_refs)
    cat = ev_spec.category or ev.infer_event_category(ev_spec.conditions)
    meta = sp.EventOrthogonalityMeta(
        event_key=ev_spec.key,
        category=cat,
        hypothesis_family=fam_name or f"unregistered:{ev_spec.key}",
        reading_roots=roots,
    )
    return ev_spec, sub_refs, meta


def _check_upstream_events_not_drifted(
    conn: sqlite3.Connection,
    spec: sp.StrategySpec,
) -> tuple[bool, str | None]:
    """Verify pinned `event_ref`s exist in `event_trials`, pass Dev+FDR, and have not drifted."""
    ref_tuples = _collect_spec_event_ref_tuples(spec)
    if not ref_tuples:
        return True, None
    else:
        pass
    tail = conn.execute("SELECT id FROM event_trials ORDER BY id DESC LIMIT 1").fetchone()
    wm_id = int(tail["id"]) if tail is not None else 0
    latest_specs, latest_versions, by_kv = events_screen._latest_specs_and_versions(conn)
    for ek, ever_str, esh, evs_ver in ref_tuples:
        resolved = _resolve_event_spec_and_meta(
            conn,
            event_key=ek,
            event_version=ever_str,
            event_spec_hash=esh,
            events_version=evs_ver,
            latest_specs=latest_specs,
            by_kv=by_kv,
            require_ledger=True,
        )
        if resolved is None:
            return False, f"上游引用事件 {ek}（{esh[:12]}）缺少匹配账本定义或哈希漂移"
        else:
            pass
        if not store._upstream_event_has_verified_dev_fdr(
            conn,
            event_spec_hash=esh,
            events_version=evs_ver,
            watermark_id=wm_id,
        ):
            return False, f"上游引用事件 {ek}（{esh[:12]}）未通过 Dev + FDR 校验"
        else:
            pass
        latest_ver = latest_versions.get(ek)
        if latest_ver is not None and str(latest_ver) != str(ever_str):
            return (
                False,
                f"上游引用事件 {ek} 版本已漂移（锁定 v{ever_str}，库内最新 v{latest_ver}）",
            )
        else:
            pass
    return True, None


def load_strategy_market_bundle(
    conn: sqlite3.Connection,
    spec: sp.StrategySpec,
    *,
    as_of: str | None = None,
    max_bar_date_exclusive: str | None = None,
    event_cutoff: str | None = None,
    require_event_ledger: bool = True,
    ctx: _StrategyReadContext | None = None,
) -> tuple[eng.MarketDataBundle, tr.DataTier, bool]:
    """Load point-in-time `MarketDataBundle` from SQLite without touching post-cutoff rows."""
    req_syms = sp.referenced_symbols(spec)
    bars_by_sym: dict[str, list[Bar]] = {}
    divs_by_sym: dict[str, dict[str, float]] = {}
    cov_by_sym: dict[str, tr.DividendCoverageWindow | None] = {}

    for sym in req_syms:
        raw_bars = ctx.get_bars(conn, sym) if ctx is not None else store.get_bars(conn, sym)
        filtered: list[Bar] = []
        for b in raw_bars:
            if (as_of is not None and b.date > as_of) or (
                max_bar_date_exclusive is not None and b.date >= max_bar_date_exclusive
            ):
                continue
            else:
                filtered.append(b)
        bars_by_sym[sym] = filtered

        if spec.return_basis == "total_return":
            raw_divs = (
                ctx.get_dividends(conn, sym, end_date=as_of)
                if ctx is not None
                else store.get_dividends(conn, sym, end_date=as_of)
            )
            divs_by_sym[sym] = {
                d: amt
                for d, amt in raw_divs
                if max_bar_date_exclusive is None or d < max_bar_date_exclusive
            }
            raw_cov = (
                ctx.get_dividend_coverage(conn, sym)
                if ctx is not None
                else store.get_dividend_coverage(conn, sym)
            )
            if raw_cov is None:
                cov_by_sym[sym] = None
            else:
                c_from, c_to, _ = raw_cov
                eff_to = c_to
                if as_of is not None and eff_to > as_of:
                    eff_to = as_of
                else:
                    pass
                if max_bar_date_exclusive is not None and eff_to >= max_bar_date_exclusive:
                    eff_to = (
                        date.fromisoformat(max_bar_date_exclusive)
                        .fromordinal(date.fromisoformat(max_bar_date_exclusive).toordinal() - 1)
                        .isoformat()
                    )
                else:
                    pass
                if c_from > eff_to:
                    cov_by_sym[sym] = None
                else:
                    cov_by_sym[sym] = tr.DividendCoverageWindow(
                        synced_from=c_from, synced_to=eff_to
                    )
        else:
            divs_by_sym[sym] = {}
            cov_by_sym[sym] = None

    us3m_fixings: list[tuple[str, float]] = []
    if spec.execution.cash_yield == "US3M":
        us3m_by_date: dict[str, float] = {}
        raw_us3m_series = (
            ctx.get_us3m_series(conn) if ctx is not None else store.get_series(conn, "US3M")
        )
        for d, v in raw_us3m_series:
            if (as_of is not None and d > as_of) or (
                max_bar_date_exclusive is not None and d >= max_bar_date_exclusive
            ):
                continue
            else:
                val = float(v)
                if math.isfinite(val):
                    us3m_by_date[d] = val
                else:
                    pass
        raw_us3m_bars = ctx.get_us3m_bars(conn) if ctx is not None else store.get_bars(conn, "US3M")
        for b in raw_us3m_bars:
            if (as_of is not None and b.date > as_of) or (
                max_bar_date_exclusive is not None and b.date >= max_bar_date_exclusive
            ):
                continue
            else:
                close_val = float(b.close)
                if math.isfinite(close_val):
                    us3m_by_date[b.date] = close_val
                else:
                    pass
        us3m_fixings = sorted(us3m_by_date.items())
    else:
        pass

    symbol_tiers, agg_tier, survivorship_unverified = resolve_universe_tiers_and_survivorship(
        conn, spec, ctx=ctx
    )

    # Resolve & causally evaluate any referenced upstream events strictly <= effective cutoff.
    event_timelines: dict[str, dict[str, str | None]] = {}
    event_metadata: dict[str, sp.EventOrthogonalityMeta] = {}
    ref_tuples = _collect_spec_event_ref_tuples(spec)
    if ref_tuples:
        common_dates_set: set[str] | None = None
        for sym in req_syms:
            s_dates = {b.date for b in bars_by_sym.get(sym, ())}
            if common_dates_set is None:
                common_dates_set = s_dates
            else:
                common_dates_set &= s_dates
        eval_cal = sorted(common_dates_set) if common_dates_set else []
        eff_ev_cut = event_cutoff if event_cutoff is not None else as_of
        if eff_ev_cut is not None:
            eval_cal = [d for d in eval_cal if d <= eff_ev_cut]
        else:
            pass

        latest_specs, _, by_kv = (
            ctx.get_latest_event_specs(conn)
            if ctx is not None
            else events_screen._latest_specs_and_versions(conn)
        )
        resolved_entries: list[
            tuple[str, ev.EventSpec, dict[str, ev.EventSpec], sp.EventOrthogonalityMeta]
        ] = []
        needed_readings: set[str] = set()
        for ek, ever_str, esh, evs_ver in ref_tuples:
            res = _resolve_event_spec_and_meta(
                conn,
                event_key=ek,
                event_version=ever_str,
                event_spec_hash=esh,
                events_version=evs_ver,
                latest_specs=latest_specs,
                by_kv=by_kv,
                require_ledger=require_event_ledger,
            )
            if res is None:
                continue
            else:
                ev_spec, sub_refs, meta = res
                event_metadata[ek] = meta
                resolved_entries.append((ek, ev_spec, sub_refs, meta))
                needed_readings.update(events_screen._collect_needed_readings(ev_spec, sub_refs))

        if resolved_entries and eval_cal:
            series_keys, _ = events_screen.catalog_keys()
            ev_inputs = events_screen.load_event_inputs(
                conn,
                needed_readings=frozenset(needed_readings),
                include_regime_channels=False,
            )
            # Physically truncate all upstream series & states strictly <= eff_ev_cut.
            if eff_ev_cut is not None:
                cut_series = {
                    k: [(d, v) for d, v in pts if d <= eff_ev_cut]
                    for k, pts in ev_inputs.series.items()
                }
                cut_states = {
                    k: [(d, st) for d, st in pts if d <= eff_ev_cut]
                    for k, pts in ev_inputs.states.items()
                }
            else:
                cut_series = ev_inputs.series
                cut_states = ev_inputs.states

            for ek, ev_spec, sub_refs, _ in resolved_entries:
                try:
                    statuses, _ = ev.evaluate_event_series(
                        ev_spec,
                        calendar=eval_cal,
                        series=cut_series,
                        states=cut_states,
                        cadences=ev_inputs.cadences,
                        avail_rules=ev_inputs.avail_rules,
                        eligible_series=series_keys,
                        state_members=ev_inputs.state_members,
                        referenced_events=sub_refs,
                        as_of=eff_ev_cut or eval_cal[-1],
                    )
                except ValueError:
                    continue
                event_timelines[ek] = {d: st for d, st in statuses}
        else:
            pass
    else:
        pass

    # Load strictly causal macro series ONLY when `strategy/3` references `series_*` primitives.
    req_macro = sp.referenced_macro_series(spec)
    macro_series: dict[str, list[tuple[str, float]]] = {}
    macro_avail_rules: dict[str, cal.AvailRule] = {}
    macro_cadences: dict[str, Literal["daily", "weekly", "monthly"]] = {}
    if req_macro:
        macro_inputs = events_screen.load_event_inputs(
            conn,
            needed_readings=frozenset(req_macro),
            include_regime_channels=False,
        )
        for mk in req_macro:
            rule = sp.MACRO_SERIES_DEFAULT_AVAIL_RULES[mk]
            cad = sp.MACRO_SERIES_DEFAULT_CADENCES[mk]
            macro_avail_rules[mk] = rule
            macro_cadences[mk] = cad
            raw_pts = macro_inputs.series.get(mk, [])
            if not raw_pts:
                raw_pts = store.get_series(conn, mk)
            else:
                pass
            cut_pts: list[tuple[str, float]] = []
            for obs_d, raw_v in raw_pts:
                fv = float(raw_v)
                if not math.isfinite(fv):
                    continue
                else:
                    pass
                avail_d = cal.available_on(obs_d, rule)
                if as_of is not None and (obs_d > as_of or avail_d > as_of):
                    continue
                else:
                    pass
                if max_bar_date_exclusive is not None and (
                    obs_d >= max_bar_date_exclusive or avail_d >= max_bar_date_exclusive
                ):
                    continue
                else:
                    pass
                cut_pts.append((obs_d, fv))
            macro_series[mk] = cut_pts
    else:
        pass

    bundle = eng.MarketDataBundle(
        bars_by_symbol=bars_by_sym,
        dividends_by_symbol=divs_by_sym,
        coverage_by_symbol=cov_by_sym,
        us3m_fixings=tuple(us3m_fixings),
        event_timelines=event_timelines,
        event_metadata=event_metadata,
        symbol_data_tiers=symbol_tiers,
        macro_series=macro_series,
        macro_avail_rules=macro_avail_rules,
        macro_cadences=macro_cadences,
    )
    return bundle, agg_tier, survivorship_unverified


def _latest_common_bar_date(
    conn: sqlite3.Connection,
    spec: sp.StrategySpec,
    *,
    ctx: _StrategyReadContext | None = None,
) -> str | None:
    """Return latest common trading date across all referenced symbols of `spec`."""
    req_syms = sp.referenced_symbols(spec)
    common: set[str] | None = None
    for sym in req_syms:
        raw_bars = ctx.get_bars(conn, sym) if ctx is not None else store.get_bars(conn, sym)
        dates = {b.date for b in raw_bars}
        if common is None:
            common = dates
        else:
            common &= dates
    return max(common) if common else None


def _compute_dev_cutoff_from_bars(
    conn: sqlite3.Connection,
    spec: sp.StrategySpec,
    *,
    as_of: str | None = None,
    oos_start: str = verify_core.FINAL_OOS_START,
    ctx: _StrategyReadContext | None = None,
) -> tuple[str, int]:
    """Compute `(dev_scored_end, n_purge)` strictly from pre-OOS daily bars."""
    req_syms = sp.referenced_symbols(spec)
    bars_only: dict[str, list[Bar]] = {}
    for sym in req_syms:
        raw_bars = ctx.get_bars(conn, sym) if ctx is not None else store.get_bars(conn, sym)
        bars_only[sym] = [
            b for b in raw_bars if b.date < oos_start and (as_of is None or b.date <= as_of)
        ]
    mini_bundle = eng.MarketDataBundle(bars_by_symbol=bars_only)
    return sv.resolve_dev_scored_cutoff(spec, mini_bundle, oos_start=oos_start)


def _load_dev_vix_series(
    conn: sqlite3.Connection,
    *,
    max_date_inclusive: str,
) -> list[tuple[str, float]] | None:
    """Load strictly Dev-only (`<= max_date_inclusive` and `< FINAL_OOS_START`) VIX observations."""
    vix_map: dict[str, float] = {}
    for d_str, raw_v in store.get_series(conn, "VIX"):
        if d_str <= max_date_inclusive and d_str < verify_core.FINAL_OOS_START:
            fval = float(raw_v)
            if math.isfinite(fval) and fval > 0.0:
                vix_map[d_str] = fval
            else:
                pass
        else:
            pass
    for bar in store.get_bars(conn, "VIX"):
        if bar.date <= max_date_inclusive and bar.date < verify_core.FINAL_OOS_START:
            fval = float(bar.close)
            if math.isfinite(fval) and fval > 0.0:
                vix_map[bar.date] = fval
            else:
                pass
        else:
            pass
    return sorted(vix_map.items()) if vix_map else None


def _compute_dev_sim_data_hash(
    conn: sqlite3.Connection,
    spec: sp.StrategySpec,
    *,
    dev_bundle: eng.MarketDataBundle | None = None,
    ctx: _StrategyReadContext | None = None,
) -> str | None:
    """Compute exact `bt.data_hash` matching `POST /api/simulations` (`split='dev_only'`)."""
    has_events = bool(sp.referenced_event_keys(spec))
    if not has_events and dev_bundle is not None:
        sim_bundle = dev_bundle
    else:
        dev_last = (date.fromisoformat(verify_core.FINAL_OOS_START) - timedelta(days=1)).isoformat()
        sim_bundle, _, _ = load_strategy_market_bundle(
            conn,
            spec,
            as_of=None,
            max_bar_date_exclusive=verify_core.FINAL_OOS_START,
            event_cutoff=dev_last,
            require_event_ledger=False,
            ctx=ctx,
        )
    req_syms = sp.referenced_symbols(spec)
    if not req_syms:
        return None
    else:
        pass
    for sym in req_syms:
        if not sim_bundle.bars_by_symbol.get(sym):
            return None
        else:
            pass
    anchor_date = max(sim_bundle.bars_by_symbol[sym][0].date for sym in req_syms)
    end_date = min(sim_bundle.bars_by_symbol[sym][-1].date for sym in req_syms)
    if anchor_date > end_date:
        return None
    else:
        return sim_bundle.compute_data_hash(spec, anchor_date=anchor_date, end_date=end_date)


def _cached_dev_fingerprint(
    conn: sqlite3.Connection,
    spec: sp.StrategySpec,
    *,
    spec_hash: str,
    wm_id: int,
    ctx: _StrategyReadContext | None = None,
    db_path: str | None = None,
    db_stamp: memo.Stamp | None = None,
) -> tuple[str, str, str | None, str | None]:
    """Compute or retrieve immutable Dev `(dev_end, dev_fp, latest_common_date, sim_dev_hash)`."""
    eff_path = memo._db_file(conn) if db_path is None else db_path
    cache_key: _DevFpCacheKey | None = None
    if eff_path:
        eff_stamp = memo._stamp(conn, eff_path) if db_stamp is None else db_stamp
        cache_key = (eff_path, eff_stamp, spec_hash, wm_id)
        with _DEV_FP_CACHE_LOCK:
            hit = _DEV_FP_CACHE.get(cache_key)
            if hit is not None:
                _DEV_FP_CACHE.move_to_end(cache_key)
                return hit
            else:
                pass
    else:
        pass

    latest_common = _latest_common_bar_date(conn, spec, ctx=ctx)
    dev_end, _ = _compute_dev_cutoff_from_bars(conn, spec, ctx=ctx)
    dev_bundle, _, _ = load_strategy_market_bundle(
        conn,
        spec,
        max_bar_date_exclusive=verify_core.FINAL_OOS_START,
        event_cutoff=dev_end,
        require_event_ledger=True,
        ctx=ctx,
    )
    dev_fp = sv.compute_strategy_data_fingerprint(
        spec,
        dev_bundle,
        oos_start=verify_core.FINAL_OOS_START,
        dev_end_date=dev_end,
    )
    sim_dev_hash = _compute_dev_sim_data_hash(conn, spec, dev_bundle=dev_bundle, ctx=ctx)
    result: _DevFpCacheVal = (dev_end, dev_fp, latest_common, sim_dev_hash)
    if cache_key is not None:
        with _DEV_FP_CACHE_LOCK:
            _DEV_FP_CACHE[cache_key] = result
            _DEV_FP_CACHE.move_to_end(cache_key)
            while len(_DEV_FP_CACHE) > _DEV_FP_CACHE_MAX:
                _DEV_FP_CACHE.popitem(last=False)
    else:
        pass
    return result


def _finite_opt(val: float | None) -> float | None:
    if val is None or isinstance(val, bool) or not math.isfinite(float(val)):
        return None
    else:
        return float(val)


def _cached_dev_stage_b_metrics(
    conn: sqlite3.Connection,
    spec: sp.StrategySpec,
    *,
    spec_hash: str,
    dev_end_hint: str | None = None,
    ctx: _StrategyReadContext | None = None,
    db_path: str | None = None,
    db_stamp: memo.Stamp | None = None,
) -> _DevStageBMetrics | None:
    """Compute or retrieve strictly Dev-only Stage B MDD, Benchmark A CAGR/Ulcer, and Sharpe/IR.

    Used to hydrate legacy stored strategy reports that predate `mdd_strat_dev_stage_b_frac`,
    `cagr_a_stage_b_pct`, `ulcer_a_stage_b_pct`, or `total_sharpe_stage_b` without mutating SQLite
    or touching any sealed OOS (`>= FINAL_OOS_START`) observations.
    """
    eff_dev_end: str | None = None
    if (
        isinstance(dev_end_hint, str)
        and len(dev_end_hint) >= 10
        and dev_end_hint[:10] < verify_core.FINAL_OOS_START
    ):
        eff_dev_end = dev_end_hint[:10]
    else:
        try:
            eff_dev_end, _ = _compute_dev_cutoff_from_bars(
                conn,
                spec,
                oos_start=verify_core.FINAL_OOS_START,
                ctx=ctx,
            )
        except (ValueError, sp.StrategySpecError):
            return None

    eff_path = memo._db_file(conn) if db_path is None else db_path
    cache_key: _DevStageBCacheKey | None = None
    if eff_path:
        eff_stamp = memo._stamp(conn, eff_path) if db_stamp is None else db_stamp
        cache_key = (eff_path, eff_stamp, spec_hash, eff_dev_end)
        with _DEV_STAGE_B_CACHE_LOCK:
            if cache_key in _DEV_STAGE_B_CACHE:
                _DEV_STAGE_B_CACHE.move_to_end(cache_key)
                return _DEV_STAGE_B_CACHE[cache_key]
            else:
                pass
    else:
        pass

    computed: _DevStageBMetrics | None = None
    try:
        dev_bundle, _, _ = load_strategy_market_bundle(
            conn,
            spec,
            as_of=eff_dev_end,
            max_bar_date_exclusive=verify_core.FINAL_OOS_START,
            event_cutoff=eff_dev_end,
            require_event_ledger=False,
            ctx=ctx,
        )
        bt = eng.run_strategy_backtest(spec, dev_bundle, as_of=eff_dev_end)
        if len(bt.days) >= 3:
            mats = sv._build_market_matrices(spec, dev_bundle, bt)
            end_idx = len(bt.days) - 1
            wb = sv.compute_window_benchmarks(
                spec,
                dev_bundle,
                mats,
                start_idx=2,
                end_idx=end_idx,
                include_uniform_tilt=False,
            )
            r_b_dev = [float(bt.days[k].r_stage_b) for k in range(2, end_idx + 1)]
            _, _, mdd_s_b, _ = sv._curve_drawdown_ulcer_cagr(r_b_dev)
            excess_rf = [r_b_dev[i] - float(mats.c_on[2 + i]) for i in range(len(r_b_dev))]
            active_b = [r_b_dev[i] - float(wb.r_b_bench_b[i]) for i in range(len(r_b_dev))]
            total_hac = sv.compute_hac_sharpe(excess_rf)
            active_hac = sv.compute_hac_sharpe(active_b)
            computed = _DevStageBMetrics(
                mdd_strat_dev_stage_b_frac=_finite_opt(mdd_s_b),
                cagr_a_stage_b_pct=_finite_opt(wb.cagr_a_stage_b_pct),
                ulcer_a_stage_b_pct=_finite_opt(wb.ulcer_a_stage_b_pct),
                total_sharpe_stage_b=_finite_opt(total_hac.sr_ann),
                excess_ir_stage_b=_finite_opt(active_hac.sr_ann),
            )
        else:
            computed = None
    except (ValueError, sp.StrategySpecError):
        computed = None

    if cache_key is not None:
        with _DEV_STAGE_B_CACHE_LOCK:
            _DEV_STAGE_B_CACHE[cache_key] = computed
            _DEV_STAGE_B_CACHE.move_to_end(cache_key)
            while len(_DEV_STAGE_B_CACHE) > _DEV_STAGE_B_CACHE_MAX:
                _DEV_STAGE_B_CACHE.popitem(last=False)
    else:
        pass
    return computed


def _verdict_enum_dict(verdict: str) -> dict[str, str]:
    pair = VERDICT_ENUMS.get(verdict)
    if pair is None:
        return {"code": "error", "label": "执行异常"}
    else:
        return {"code": pair[0], "label": pair[1]}


def _oos_status_enum_dict(trial_row: sqlite3.Row) -> dict[str, str]:
    verdict = str(trial_row["verdict"])
    oos_pass = trial_row["oos_pass"]
    if oos_pass == 1:
        pair = OOS_STATUS_ENUMS["oos_pass"]
    elif verdict == "insufficient_oos":
        pair = OOS_STATUS_ENUMS["insufficient_oos"]
    elif verdict == "fail_oos":
        pair = OOS_STATUS_ENUMS["oos_fail"]
    else:
        pair = OOS_STATUS_ENUMS["not_evaluated"]
    return {"code": pair[0], "label": pair[1]}


def build_target_exposure_signal(
    conn: sqlite3.Connection,
    *,
    spec: sp.StrategySpec,
    strategy_row: sqlite3.Row | None,
    as_of: str | None,
    now: datetime,
) -> dict[str, Any]:
    """Build exact `target_exposure/1` dict shared byte-for-byte by HTTP & CLI."""
    validated_as_of = validate_optional_iso_day(as_of)
    spec_hash = spec.spec_hash()
    strategy_id_label = (
        f"{strategy_row['key']}_v{strategy_row['version']}"
        if strategy_row is not None
        else f"spec_{spec_hash[:12]}"
    )

    chain_ok, _ = store.verify_strategy_trial_chain(conn)
    trial_payload: dict[str, Any] | None = None
    promoted_verified = False

    if chain_ok:
        prom_trial = store.find_promotable_strategy_trial(conn, spec_hash=spec_hash)
        trial_row = (
            prom_trial
            if prom_trial is not None
            else store.get_latest_strategy_trial_for_hash(conn, spec_hash)
        )
        head_hash = store.get_strategy_ledger_head_hash(conn)
        if trial_row is not None and head_hash is not None:
            refs_ok, _ = _check_upstream_events_not_drifted(conn, spec)
            promoted_verified = bool(
                strategy_row is not None
                and str(strategy_row["status"]) == "promoted"
                and prom_trial is not None
                and refs_ok
            )
            raw_peeks = int(trial_row["oos_peek_count"])
            peeks_clamped = max(0, min(verify_core.MAX_OOS_PEEKS_UNCONTAMINATED, raw_peeks))
            trial_payload = {
                "trial_id": int(trial_row["id"]),
                "ledger_head_hash": sp.format_sha256_prefixed(head_hash),
                "verdict_enum": _verdict_enum_dict(str(trial_row["verdict"])),
                "oos_status_enum": _oos_status_enum_dict(trial_row),
                "evidence_grade": (
                    str(trial_row["evidence_grade"])
                    if trial_row["evidence_grade"] is not None
                    else None
                ),
                "peeks_used": peeks_clamped,
                "promoted": promoted_verified,
                "promoted_at": (
                    str(strategy_row["updated_at"])
                    if promoted_verified and strategy_row is not None
                    else None
                ),
            }
        else:
            pass
    else:
        pass

    # Anti-0-peek OOS oracle guard: unpromoted/unverified strategies NEVER load or evaluate
    # bars, dividends, US3M, or upstream event timelines on or after FINAL_OOS_START.
    if promoted_verified:
        max_bar_date_exclusive: str | None = None
        effective_as_of: str | None = validated_as_of
    else:
        max_bar_date_exclusive = verify_core.FINAL_OOS_START
        dev_last_day = (
            date.fromisoformat(verify_core.FINAL_OOS_START) - timedelta(days=1)
        ).isoformat()
        if validated_as_of is None or validated_as_of >= verify_core.FINAL_OOS_START:
            effective_as_of = dev_last_day
        else:
            effective_as_of = validated_as_of

    bundle, _, _ = load_strategy_market_bundle(
        conn,
        spec,
        as_of=effective_as_of,
        max_bar_date_exclusive=max_bar_date_exclusive,
        event_cutoff=effective_as_of,
        require_event_ledger=True,
    )
    snap = eng.evaluate_strategy_signal(spec, bundle, as_of=effective_as_of)

    ref_day = (
        validated_as_of if validated_as_of is not None else now.astimezone(UTC).date().isoformat()
    )
    if snap.data_as_of is None:
        stale_flag = True
    else:
        from app.cli.envelope import is_stale as is_date_stale

        stale_flag = is_date_stale(snap.data_as_of, ref_day, cadence="daily")

    if snap.complete:
        legs_out: list[dict[str, Any]] = []
        for leg in snap.legs:
            ref_stop_out: dict[str, Any] | None = None
            if leg.reference_stop is not None:
                rs = leg.reference_stop
                ref_stop_out = {
                    "type": rs.type,
                    "level_raw": float(rs.level_raw),
                    "hwm_raw": float(rs.hwm_raw),
                    "trigger_basis": rs.trigger_basis,
                    "price_basis_enum": {
                        "code": rs.price_basis_enum.code,
                        "label": rs.price_basis_enum.label,
                    },
                    "valid_for_session": rs.valid_for_session,
                    "atr_value": float(rs.atr_value),
                    "atr_window": int(rs.atr_window),
                    "k_atr": float(rs.k_atr),
                }
            else:
                pass
            legs_out.append(
                {
                    "symbol": leg.symbol,
                    "weight": float(leg.weight),
                    "prev_weight": (
                        float(leg.prev_weight) if leg.prev_weight is not None else None
                    ),
                    "state": {"code": leg.state.code, "label": leg.state.label},
                    "reason_codes": [
                        {"code": rc.code, "label": rc.label} for rc in leg.reason_codes
                    ],
                    "reference_stop": ref_stop_out,
                }
            )
        sleeve_exp_out: float | None = float(snap.sleeve_exposure or 0.0)
        prev_sleeve_out: float | None = (
            float(snap.prev_sleeve_exposure) if snap.prev_sleeve_exposure is not None else None
        )
        missing_out: list[dict[str, str]] = []
        data_hash_out: str | None = (
            sp.format_sha256_prefixed(snap.data_hash) if snap.data_hash is not None else None
        )
        data_as_of_out: str | None = snap.data_as_of
        signal_session_out: str | None = snap.signal_for_session
        if snap.defensive_allocation is not None:
            def_alloc_out: dict[str, Any] | None = {
                "symbol": snap.defensive_allocation.symbol,
                "weight": float(snap.defensive_allocation.weight),
                "prev_weight": (
                    float(snap.defensive_allocation.prev_weight)
                    if snap.defensive_allocation.prev_weight is not None
                    else None
                ),
            }
        else:
            def_alloc_out = None
    else:
        legs_out = []
        sleeve_exp_out = None
        prev_sleeve_out = None
        missing_out = [{"code": m.code, "label": m.label} for m in snap.missing_reasons]
        if not missing_out:
            fallback = eng.MISSING_REASON_ENUMS["accounting_error"]
            missing_out = [{"code": fallback.code, "label": fallback.label}]
        else:
            pass
        data_hash_out = None
        data_as_of_out = None
        signal_session_out = None
        def_alloc_out = None

    actionable_flag = bool(
        snap.complete
        and trial_payload is not None
        and trial_payload["promoted"] is True
        and not stale_flag
    )

    payload: dict[str, Any] = {
        "schema_version": "target_exposure/1",
        "producer": "tradingboard",
        "engine_version": snap.engine_version,
        "protocol_version": snap.protocol_version,
        "stability": "experimental",
        "strategy_id": strategy_id_label,
        "strategy_spec_hash": sp.format_sha256_prefixed(spec_hash),
        "data_hash": data_hash_out,
        "return_basis": snap.return_basis,
        "return_basis_enum": {
            "code": snap.return_basis_enum.code,
            "label": snap.return_basis_enum.label,
        },
        "data_as_of": data_as_of_out,
        "signal_for_session": signal_session_out,
        "signal_basis": "close",
        "fill_convention": snap.fill_convention,
        "stale": stale_flag,
        "complete": bool(snap.complete),
        "actionable": actionable_flag,
        "missing_reasons": missing_out,
        "sleeve_exposure": sleeve_exp_out,
        "prev_sleeve_exposure": prev_sleeve_out,
        "legs": legs_out,
        "defensive_allocation": def_alloc_out,
        "trial": trial_payload,
        "cost_assumptions": {
            "commission_bps": float(spec.execution.commission_bps),
            "spread_bps": float(spec.execution.spread_bps),
            "slippage_bps": float(spec.execution.slippage_bps),
            "cash_yield": spec.execution.cash_yield,
        },
    }
    # Validate strict schema conformance before emitting across HTTP or CLI.
    TargetExposureSignalResponse.model_validate(payload)
    return payload
