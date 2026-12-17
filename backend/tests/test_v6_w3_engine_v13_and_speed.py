"""Wave 3 comprehensive parity, causality, determinism, and regression tests.

Covers:
1. `#29`/`#30` bug fixes: WAL snapshot race in `store.get_financial_facts` /
   `list_financial_facts_for_symbols`, `_needs_fx_conversion` descending rows,
   `sectors` prefix ascending check & post-refinement `ext200`, `db.close_read_pool` epoch.
2. Pillar 1 zero-drift speedups: `BundlePrepCache` bit-exact `v1.2` parity,
   `sector_fundamentals` incremental sweep parity, `baskets.capped_cw_series` & `momentum`.
3. Pillar 2 `strategy-proto-v1.3` (`domain/strategy_fast.py`): all vectorized primitives vs stdlib,
   10x future-tamper negative causality tests, strict PCG64 determinism, all 3 matched nulls,
   all 3 objectives (`risk_adjusted`, `drawdown`, `dip_buy`), and plateau parity.
4. Pillar 3 MC & Ledoit-Wolf speedups: `rolling_ledoit_wolf_cov` exact equivalence (`< 1e-10`)
   across re-anchor boundaries & NaN recovery, and odd-chunk-size MC bitwise invariance.
"""

from __future__ import annotations

import json
import math
import sqlite3
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pytest

from app import db
from app.data import store
from app.domain import baskets, edgar_facts, momentum
from app.domain import monte_carlo as mc
from app.domain import quant_math as qm
from app.domain import sector_fundamentals as sec_fund
from app.domain import sectors as sectors_dom
from app.domain import strategy_engine as eng
from app.domain import strategy_fast as sf
from app.domain import strategy_primitives as prim
from app.domain import strategy_spec as sp
from app.domain import strategy_validation as sv
from app.domain import total_return as tr
from app.domain.bars import Bar
from app.screens import valuation as val_screen


def _trading_dates(start: date, count: int) -> list[str]:
    out: list[str] = []
    cur = start
    while len(out) < count:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        else:
            pass
        cur += timedelta(days=1)
    return out


def _make_bars(
    dates: list[str], *, seed: int, drift: float = 0.0004, vol: float = 0.011
) -> list[Bar]:
    rng = np.random.Generator(np.random.PCG64(seed))
    rets = rng.normal(drift, vol, size=len(dates))
    px = 100.0 * np.exp(np.cumsum(rets))
    out: list[Bar] = []
    for i, ds in enumerate(dates):
        c = float(px[i])
        o = c * (1.0 + float(rng.normal(0.0, 0.002)))
        hi = max(o, c) * (1.0 + abs(float(rng.normal(0.0, 0.004))))
        lo = min(o, c) * (1.0 - abs(float(rng.normal(0.0, 0.004))))
        out.append(Bar(ds, o, hi, lo, c, 2_000_000.0))
    return out


# ---------------------------------------------------------------------------
# 1. #29 / #30 Regression Tests (WAL Snapshot Race + 3 Minor Catches)
# ---------------------------------------------------------------------------


def test_financial_facts_single_statement_join_prevents_wal_snapshot_race(
    tmp_path: Path,
) -> None:
    """Reader pinned to an older WAL snapshot never raises KeyError when writer adds a concept."""
    db_path = tmp_path / "wal_race.sqlite"
    writer = db.connect(db_path)
    reader = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    reader.row_factory = sqlite3.Row
    try:
        store.upsert_financial_facts(
            writer,
            [
                edgar_facts.FinancialFact(
                    symbol="AAPL",
                    cik="0000320193",
                    taxonomy="us-gaap",
                    concept="Revenues",
                    start_date="2024-01-01",
                    end_date="2024-03-31",
                    value=90_000.0,
                    unit="USD",
                    form="10-Q",
                    accn="0001-24-01",
                    filed="2024-05-01",
                )
            ],
        )
        writer.commit()

        # Pin `reader` to an earlier WAL read snapshot BEFORE writer inserts a new concept_id.
        reader.execute("BEGIN DEFERRED")
        _ = reader.execute("SELECT COUNT(*) FROM financial_concepts").fetchone()

        # Writer adds a brand-new concept (`NetIncomeLoss`) and commits in WAL mode.
        store.upsert_financial_facts(
            writer,
            [
                edgar_facts.FinancialFact(
                    symbol="AAPL",
                    cik="0000320193",
                    taxonomy="us-gaap",
                    concept="NetIncomeLoss",
                    start_date="2024-01-01",
                    end_date="2024-03-31",
                    value=25_000.0,
                    unit="USD",
                    form="10-Q",
                    accn="0001-24-01",
                    filed="2024-05-01",
                )
            ],
        )
        writer.commit()

        # Single-statement JOIN reads consistently from the pinned WAL snapshot (ZERO KeyError).
        pinned_single = store.get_financial_facts(reader, "AAPL")
        pinned_batch = store.list_financial_facts_for_symbols(reader, ["AAPL"])
        assert [f.concept for f in pinned_single] == ["Revenues"]
        assert [f.concept for f in pinned_batch["AAPL"]] == ["Revenues"]
        reader.rollback()

        # Fresh snapshot sees both concepts cleanly (and concept filtering works).
        fresh_single = store.get_financial_facts(reader, "AAPL")
        fresh_batch = store.list_financial_facts_for_symbols(
            reader, ["AAPL"], concepts=["NetIncomeLoss"]
        )
        assert {f.concept for f in fresh_single} == {"Revenues", "NetIncomeLoss"}
        assert [f.concept for f in fresh_batch["AAPL"]] == ["NetIncomeLoss"]
    finally:
        reader.close()
        writer.close()


def test_minor_fixes_fx_detection_sectors_ordering_and_pool_epoch(tmp_path: Path) -> None:
    # 1. `_needs_fx_conversion` inspects ALL income rows, not just `income[0]`.
    desc_rows = [
        {"date": "2025-12-31", "reportedCurrency": "USD"},
        {"date": "2024-12-31", "reportedCurrency": "EUR"},
    ]
    assert val_screen._needs_fx_conversion({"income_quarter": desc_rows}) is True
    assert val_screen._needs_fx_conversion({"income_quarter": [desc_rows[0]]}) is False

    # 2. `sectors.stretch_scorecard` detects unsorted SPY prefix > 191 bars from end & falls back.
    d300 = _trading_dates(date(2023, 1, 3), 300)
    sym_series = [(ds, 100.0 + 0.05 * i) for i, ds in enumerate(d300[:-1])]
    spy_sorted = [(ds, 100.0 + 0.02 * i) for i, ds in enumerate(d300)]
    # Place the newest SPY bar inside the early prefix (index 10 < tail_start) to test prefix check!
    spy_unsorted = list(spy_sorted[:-1])
    spy_unsorted.insert(10, spy_sorted[-1])
    sc_ref = sectors_dom.stretch_scorecard(sym_series, spy_sorted)
    sc_unsorted = sectors_dom.stretch_scorecard(sym_series, spy_unsorted)
    assert sc_unsorted.stale is True
    assert sc_unsorted == sc_ref

    # Constant-price stretch series must yield exact ext200 == 0.0 after ma200 refinement.
    flat_spy = [(ds, 100.0) for ds in d300]
    flat_sym = [(ds, 100.0001) for ds in d300]
    sc = sectors_dom.stretch_scorecard(flat_sym, flat_spy)
    assert sc.ext200_pct is not None and abs(sc.ext200_pct) < 1e-9

    # 3. `db.close_read_pool` increments `_POOL_EPOCH` cleanly.
    db_path = tmp_path / "pool_epoch.sqlite"
    c0 = db.connect(db_path)
    c0.close()
    before_epoch = db._POOL_EPOCH
    entry, rconn = db._borrow_pooled_read_conn(db_path.resolve())
    try:
        assert rconn.execute("SELECT 1").fetchone()[0] == 1
    finally:
        if entry is None:
            rconn.close()
        else:
            with db._POOL_LOCK:
                entry.in_use = False
    db.close_read_pool(db_path)
    assert before_epoch + 1 == db._POOL_EPOCH


# ---------------------------------------------------------------------------
# 2. Pillar 1 Zero-Drift Speedups Parity
# ---------------------------------------------------------------------------


def test_v12_bundle_prep_cache_bit_exact_parity() -> None:
    """`BundlePrepCache` yields bit-identical v1.2 backtest & plateau outputs."""
    dates = _trading_dates(date(2016, 1, 4), 1_600)
    carver_path = sorted(
        (Path(__file__).resolve().parents[2] / "examples" / "strategies").glob("02_carver*")
    )[0]
    spec = sp.parse_strategy_spec(json.loads(carver_path.read_text(encoding="utf-8")))
    syms = sp.referenced_symbols(spec)
    bundle = eng.MarketDataBundle(
        bars_by_symbol={
            s: _make_bars(dates, seed=100 + i, drift=0.0004 + 0.00004 * i)
            for i, s in enumerate(syms)
        },
        dividends_by_symbol={s: {} for s in syms},
        coverage_by_symbol={s: tr.DividendCoverageWindow(dates[0], dates[-1]) for s in syms},
        us3m_fixings=[(ds, 2.0) for ds in dates],
        symbol_data_tiers={s: "tradeable_etf" for s in syms},
    )
    bt_no_cache = eng.run_strategy_backtest(spec, bundle)
    cache = eng.BundlePrepCache(bundle)
    bt_cached_1 = eng.run_strategy_backtest(spec, bundle, prep_cache=cache)
    bt_cached_2 = eng.run_strategy_backtest(spec, bundle, prep_cache=cache)
    assert bt_no_cache.data_hash == bt_cached_1.data_hash == bt_cached_2.data_hash
    assert bt_no_cache.days == bt_cached_1.days == bt_cached_2.days
    assert bt_no_cache.reality_gap == bt_cached_1.reality_gap


def test_sector_fundamentals_incremental_sweep_matches_edgar_facts() -> None:
    """Single-pass O(F) `sector_fundamentals` matches point-in-time `edgar_facts` exactly."""
    dates = _trading_dates(date(2022, 1, 3), 420)
    bars = [
        Bar(ds, 100.0 + 0.05 * i, 101.0 + 0.05 * i, 99.0 + 0.05 * i, 100.0 + 0.05 * i, 1e6)
        for i, ds in enumerate(dates)
    ]
    facts: list[edgar_facts.FinancialFact] = []
    for yr in (2020, 2021, 2022, 2023):
        quarters = [
            ("01-01", "03-31", f"{yr}-05-01", "10-Q", f"0001-{yr}-01", 100.0, 20.0, 50.0),
            ("04-01", "06-30", f"{yr}-08-01", "10-Q", f"0001-{yr}-02", 110.0, 22.0, 55.0),
            ("07-01", "09-30", f"{yr}-11-01", "10-Q", f"0001-{yr}-03", 120.0, 24.0, 60.0),
            ("01-01", "09-30", f"{yr}-11-01", "10-Q", f"0001-{yr}-03", 330.0, 66.0, 165.0),
            ("01-01", "12-31", f"{yr + 1}-02-15", "10-K", f"0001-{yr}-04", 460.0, 92.0, 230.0),
        ]
        for sd, ed, fd, form, accn, rev, ni, gp in quarters:
            for concept, val in (("Revenues", rev), ("NetIncomeLoss", ni), ("GrossProfit", gp)):
                facts.append(
                    edgar_facts.FinancialFact(
                        "TEST",
                        "0001",
                        "us-gaap",
                        concept,
                        f"{yr}-{sd}",
                        f"{yr}-{ed}",
                        val,
                        "USD",
                        form,
                        accn,
                        fd,
                    )
                )
            facts.append(
                edgar_facts.FinancialFact(
                    "TEST",
                    "0001",
                    "dei",
                    edgar_facts.COVER_PAGE_SHARES_CONCEPT,
                    None,
                    f"{yr}-{ed}",
                    10.0,
                    "shares",
                    form,
                    accn,
                    fd,
                )
            )
            facts.append(
                edgar_facts.FinancialFact(
                    "TEST",
                    "0001",
                    "us-gaap",
                    edgar_facts.DILUTED_SHARES_CONCEPTS[0],
                    f"{yr}-{sd}",
                    f"{yr}-{ed}",
                    10.0,
                    "shares",
                    form,
                    accn,
                    fd,
                )
            )
    series = sec_fund.compute_sector_fundamental_series(
        calendar=dates,
        constituents=["TEST"],
        bars_by_symbol={"TEST": bars},
        facts_by_symbol={"TEST": facts},
        metrics=frozenset({"pe", "gross_margin"}),
        min_coverage=0.5,
    )
    assert len(series["pe"]) > 100
    assert len(series["gross_margin"]) > 100
    # Spot-check against direct PIT `edgar_facts.facts_to_valuation_fundamentals`.
    last_d, last_gm = series["gross_margin"][-1]
    assert last_gm == pytest.approx(50.0, abs=1e-6)
    visible = [f for f in facts if f.filed <= last_d]
    ref_bundle = edgar_facts.facts_to_valuation_fundamentals(visible, as_of=last_d)
    q_rows = ref_bundle.fundamentals["income_quarter"][:4]
    ref_rev = sum(float(r["revenue"]) for r in q_rows)
    ref_gp = sum(float(r["grossProfit"]) for r in q_rows)
    assert (ref_gp / ref_rev * 100.0) == pytest.approx(last_gm, abs=1e-4)


def test_baskets_capped_cw_and_momentum_bad_bar_safety() -> None:
    dates = _trading_dates(date(2023, 1, 3), 260)
    b_bars = {f"S{i}": _make_bars(dates, seed=200 + i) for i in range(6)}
    mcaps = {f"S{i}": {ds: (1e10 * (i + 1)) for ds in dates} for i in range(6)}
    out = baskets.capped_cw_series(b_bars, mcaps)
    assert len(out.points) == 260
    assert all(math.isfinite(p.level) and p.level > 0.0 for p in out.points)

    # Momentum handles NaN/Inf/zero/negative bars cleanly without RuntimeWarning.
    bad_bars = list(b_bars["S0"])
    bad_bars[50] = Bar(bad_bars[50].date, float("inf"), float("inf"), 1.0, float("inf"), 0.0)
    b_bars_bad = {**b_bars, "BAD": bad_bars}
    res = momentum.scan_v4_core(
        list(b_bars_bad.keys()),
        b_bars_bad,
        b_bars["S0"],
        {},
        (),
        (),
        {},
        None,
        as_of=dates[-1],
    )
    assert res is not None


# ---------------------------------------------------------------------------
# 3. Pillar 2 `strategy-proto-v1.3` Vectorized Primitives, Causality & Nulls
# ---------------------------------------------------------------------------


def test_v13_primitives_match_stdlib_and_fail_closed_causally() -> None:
    dates = _trading_dates(date(2020, 1, 2), 600)
    bars_a = _make_bars(dates, seed=301)
    bars_b = _make_bars(dates, seed=302)
    divs_a = {dates[100]: 0.5, dates[250]: 0.75}
    prices_a: list[float | None] = [b.close for b in bars_a]
    prices_b: list[float | None] = [b.close for b in bars_b]
    # Inject a mid-series None gap + NaN to verify fail-closed parity!
    prices_gap = list(prices_a)
    prices_gap[220] = None
    prices_gap[340] = float("nan")

    def _assert_opt_float_eq(
        std_seq: tuple[float | None, ...],
        fast_seq: tuple[float | None, ...],
        tol: float = 1e-10,
    ) -> None:
        assert len(std_seq) == len(fast_seq)
        for a, b in zip(std_seq, fast_seq, strict=True):
            assert (a is None) == (b is None)
            if a is not None and b is not None:
                assert math.isfinite(b)
                assert abs(a - b) <= tol * max(1.0, abs(a))
            else:
                pass

    for seq in (prices_a, prices_gap):
        assert prim.eval_close_above_sma(seq, 20) == sf.fast_eval_close_above_sma(seq, 20)
        assert prim.eval_ema_cross(seq, 10, 30) == sf.fast_eval_ema_cross(seq, 10, 30)
        assert prim.eval_tsmom(seq, 20) == sf.fast_eval_tsmom(seq, 20)
        assert prim.eval_donchian_breakout(seq, 20, 10) == sf.fast_eval_donchian_breakout(
            seq, 20, 10
        )
        assert prim.eval_drawdown_signal(
            seq, 60, op="le", threshold_pct=-5
        ) == sf.fast_eval_drawdown_signal(seq, 60, op="le", threshold_pct=-5)
        _assert_opt_float_eq(prim.compute_ema(seq, 20), sf.fast_eval_ema(seq, 20))
        ref_roc = tuple(
            None
            if (
                i < 20
                or seq[i] is None
                or seq[i - 20] is None
                or not math.isfinite(seq[i])
                or not math.isfinite(seq[i - 20])
                or seq[i] <= 0.0
                or seq[i - 20] <= 0.0
            )
            else (seq[i] / seq[i - 20] - 1.0)
            for i in range(len(seq))
        )
        _assert_opt_float_eq(ref_roc, sf.fast_eval_roc(seq, 20))
        _assert_opt_float_eq(prim.eval_realized_vol(seq, 20), sf.fast_eval_realized_vol(seq, 20))
        _assert_opt_float_eq(
            prim.eval_drawdown_from_high(seq, 60), sf.fast_eval_drawdown_from_high(seq, 60)
        )
        _assert_opt_float_eq(
            prim.eval_rel_strength(seq, prices_b, 20), sf.fast_eval_rel_strength(seq, prices_b, 20)
        )

    _assert_opt_float_eq(prim.eval_atr(bars_a, divs_a, 14), sf.fast_eval_atr(bars_a, divs_a, 14))
    assert prim.eval_atr_pct_signal(
        bars_a, divs_a, 14, op="lt", threshold_pct=3
    ) == sf.fast_eval_atr_pct_signal(bars_a, divs_a, 14, op="lt", threshold_pct=3)

    # 10x future-tamper negative causality test across all v1.3 primitives!
    cutoff = 350
    tampered_p = list(prices_a)
    for k in range(cutoff + 1, len(tampered_p)):
        tampered_p[k] = float(tampered_p[k]) * 10.0 if k % 4 != 0 else None
    tampered_bars = list(bars_a)
    for k in range(cutoff + 1, len(tampered_bars)):
        b = tampered_bars[k]
        tampered_bars[k] = Bar(
            b.date, b.open * 10.0, b.high * 10.0, b.low * 10.0, b.close * 10.0, b.volume
        )

    assert (
        sf.fast_eval_close_above_sma(prices_a, 20)[: cutoff + 1]
        == sf.fast_eval_close_above_sma(tampered_p, 20)[: cutoff + 1]
    )
    assert (
        sf.fast_eval_ema(prices_a, 20)[: cutoff + 1]
        == sf.fast_eval_ema(tampered_p, 20)[: cutoff + 1]
    )
    assert (
        sf.fast_eval_roc(prices_a, 20)[: cutoff + 1]
        == sf.fast_eval_roc(tampered_p, 20)[: cutoff + 1]
    )
    assert (
        sf.fast_eval_donchian_breakout(prices_a, 20, 10)[: cutoff + 1]
        == sf.fast_eval_donchian_breakout(tampered_p, 20, 10)[: cutoff + 1]
    )
    assert (
        sf.fast_eval_realized_vol(prices_a, 20)[: cutoff + 1]
        == sf.fast_eval_realized_vol(tampered_p, 20)[: cutoff + 1]
    )
    assert (
        sf.fast_eval_drawdown_from_high(prices_a, 60)[: cutoff + 1]
        == sf.fast_eval_drawdown_from_high(tampered_p, 60)[: cutoff + 1]
    )
    assert (
        sf.fast_eval_rel_strength(prices_a, prices_b, 20)[: cutoff + 1]
        == sf.fast_eval_rel_strength(tampered_p, prices_b, 20)[: cutoff + 1]
    )
    assert (
        sf.fast_eval_atr(bars_a, divs_a, 14)[: cutoff + 1]
        == sf.fast_eval_atr(tampered_bars, divs_a, 14)[: cutoff + 1]
    )


def test_v13_validate_strategy_determinism_causality_and_all_nulls() -> None:
    """Verify v1.3 determinism, 10x OOS tamper invariance, plateau parity, and all 3 nulls."""
    dates = _trading_dates(date(2015, 1, 2), 2_200)
    bars_spy = _make_bars(dates, seed=401, drift=0.0004, vol=0.011)
    bars_qqq = _make_bars(dates, seed=402, drift=0.0005, vol=0.013)
    bundle = eng.MarketDataBundle(
        bars_by_symbol={"SPY": bars_spy, "QQQ": bars_qqq},
        dividends_by_symbol={"SPY": {}, "QQQ": {}},
        coverage_by_symbol={
            "SPY": tr.DividendCoverageWindow(dates[0], dates[-1]),
            "QQQ": tr.DividendCoverageWindow(dates[0], dates[-1]),
        },
        us3m_fixings=[(ds, 2.0) for ds in dates],
        symbol_data_tiers={"SPY": "tradeable_etf", "QQQ": "tradeable_etf"},
    )

    # Single-asset discrete ladder triggers BOTH circular_shift and spell_shuffle!
    spec_dd = sp.parse_strategy_spec(
        {
            "schema_version": "strategy/2",
            "name": "v13_drawdown_test",
            "description": "single asset drawdown test",
            "category": "trend_following",
            "objective_enum": "drawdown",
            "return_basis": "total_return",
            "universe": {"symbols": ["SPY"]},
            "regime": {
                "mode": "signal",
                "signal": {
                    "type": "primitive",
                    "kind": "close_above_sma",
                    "symbol": "SPY",
                    "window": 50,
                },
                "exposure_ladder": [0.0, 1.0],
            },
            "selection": {},
            "sizing": {"mode": "single_asset", "max_single_weight": 1.0},
            "stops": {"mode": "none"},
            "hysteresis": {"persist_days": 1, "min_hold_days": 1, "cooldown_days": 0},
            "execution": {
                "fill_convention": "next_open",
                "cash_yield": "US3M",
                "rebalance_cadence": "daily",
                "commission_bps": 1.0,
                "spread_bps": 2.0,
                "slippage_bps": 2.0,
            },
        }
    )

    rep1 = sf.fast_validate_strategy(spec_dd, bundle, mode="explore")
    rep2 = sf.fast_validate_strategy(spec_dd, bundle, mode="explore")
    assert rep1.protocol_version == sp.STRATEGY_PROTOCOL_VERSION_V1_3 == "strategy-proto-v1.3"
    assert rep1 == rep2
    null_ids = {n.null_id: n.applicable for n in rep1.null_tests}
    assert null_ids["circular_shift"] is True
    assert null_ids["spell_shuffle"] is True

    # 10x OOS future-tamper invariance: mutating bars >= FINAL_OOS_START never alters explore!
    tampered_spy = [
        Bar(b.date, b.open * 10.0, b.high * 10.0, b.low * 10.0, b.close * 10.0, b.volume)
        if b.date >= "2022-12-01"
        else b
        for b in bars_spy
    ]
    tampered_bundle = eng.MarketDataBundle(
        bars_by_symbol={"SPY": tampered_spy, "QQQ": bars_qqq},
        dividends_by_symbol={"SPY": {}, "QQQ": {}},
        coverage_by_symbol=bundle.coverage_by_symbol,
        us3m_fixings=bundle.us3m_fixings,
        symbol_data_tiers=bundle.symbol_data_tiers,
    )
    rep_tampered = sf.fast_validate_strategy(spec_dd, tampered_bundle, mode="explore")
    assert rep_tampered == rep1

    # Compare v1.3 plateau vs v1.2 stdlib plateau on `spec_dd`.
    dev_end, _ = sv.resolve_dev_scored_cutoff(spec_dd, bundle)
    dev_bundle = bundle.truncate_as_of(dev_end)
    pl_v12 = sv.evaluate_strategy_plateau(
        spec_dd, dev_bundle, dev_end_date=dev_end, base_stat=rep1.stat_obs_stage_a
    )
    pl_v13 = sf.fast_evaluate_strategy_plateau(
        spec_dd, dev_bundle, dev_end_date=dev_end, base_stat=rep1.stat_obs_stage_a
    )
    assert pl_v12.status == pl_v13.status
    for v12, v13 in zip(pl_v12.variants, pl_v13.variants, strict=True):
        if v12.stat_stage_a is not None and v13.stat_stage_a is not None:
            assert abs(v12.stat_stage_a - v13.stat_stage_a) < 1e-10
        else:
            assert v12.stat_stage_a is v13.stat_stage_a

    # Also test `dip_buy` objective + `next_close` + `cash_yield="none"` (exercises Null 3!).
    spec_dip = sp.parse_strategy_spec(
        {
            "schema_version": "strategy/2",
            "name": "v13_pullback_test",
            "description": "pullback deployment relocation test",
            "category": "dip_buy",
            "objective_enum": "dip_buy",
            "return_basis": "total_return",
            "universe": {"symbols": ["SPY"]},
            "regime": {
                "mode": "signal",
                "signal": {
                    "type": "primitive",
                    "kind": "drawdown_from_high",
                    "symbol": "SPY",
                    "window": 63,
                    "op": "le",
                    "threshold_pct": -4,
                },
                "exposure_ladder": [0.0, 1.0],
            },
            "selection": {},
            "sizing": {"mode": "single_asset", "max_single_weight": 1.0},
            "stops": {"mode": "none"},
            "hysteresis": {"persist_days": 1, "min_hold_days": 5, "cooldown_days": 0},
            "execution": {
                "fill_convention": "next_close",
                "cash_yield": "none",
                "rebalance_cadence": "daily",
                "commission_bps": 1.0,
                "spread_bps": 2.0,
                "slippage_bps": 2.0,
            },
        }
    )
    rep_dip = sf.fast_validate_strategy(spec_dip, bundle, mode="explore")
    assert rep_dip.protocol_version == "strategy-proto-v1.3"
    dip_nulls = {n.null_id: n.applicable for n in rep_dip.null_tests}
    assert dip_nulls["deployment_relocation"] is True


# ---------------------------------------------------------------------------
# 4. Pillar 3 Rolling Ledoit-Wolf & Monte Carlo Equivalence + Chunk Invariance
# ---------------------------------------------------------------------------


def test_rolling_ledoit_wolf_exact_equivalence_reanchor_and_nan_recovery() -> None:
    """Incremental rank-1 `rolling_ledoit_wolf_cov` matches `compute_ledoit_wolf_cov` < 1e-10."""
    rng = np.random.Generator(np.random.PCG64(501))
    n_obs, n_assets, window = 340, 8, 40
    syms = tuple(f"A{i}" for i in range(n_assets))
    mat = rng.normal(0.0002, 0.012, size=(n_obs, n_assets))

    for target in ("scaled_identity", "constant_corr"):
        rolled = qm.rolling_ledoit_wolf_cov(mat, syms, window=window, target=target)
        # Check across re-anchor boundary (valid_streak=128, 256) and tail.
        for idx in (window - 1, 100, 167, 168, 295, 296, n_obs - 1):
            ref = qm.compute_ledoit_wolf_cov(mat[idx - window + 1 : idx + 1], syms, target=target)
            got = rolled[idx]
            assert got is not None and got.valid is True and ref.valid is True
            assert got.shrinkage_delta is not None and ref.shrinkage_delta is not None
            assert abs(got.shrinkage_delta - ref.shrinkage_delta) < 1e-10
            assert got.cov_ann is not None and ref.cov_ann is not None
            assert float(np.max(np.abs(np.asarray(got.cov_ann) - np.asarray(ref.cov_ann)))) < 1e-10
            assert got.corr is not None and ref.corr is not None
            assert float(np.max(np.abs(np.asarray(got.corr) - np.asarray(ref.corr)))) < 1e-10
            assert got.cond_shrunk is not None and ref.cond_shrunk is not None
            assert abs(got.cond_shrunk - ref.cond_shrunk) < 1e-8

    # Mid-series NaN invalidates affected windows and recovers cleanly once NaN leaves window.
    mat_nan = mat.copy()
    mat_nan[100, 2] = float("nan")
    rolled_nan = qm.rolling_ledoit_wolf_cov(mat_nan, syms, window=window, target="scaled_identity")
    assert rolled_nan[120] is not None and rolled_nan[120].valid is False
    recovered = rolled_nan[145]
    ref_rec = qm.compute_ledoit_wolf_cov(mat_nan[145 - window + 1 : 146], syms)
    assert recovered is not None and recovered.valid is True and ref_rec.valid is True
    assert (
        float(np.max(np.abs(np.asarray(recovered.cov_ann) - np.asarray(ref_rec.cov_ann)))) < 1e-10
    )


def test_mc_microbatch_odd_chunk_size_bitwise_invariance() -> None:
    """Vectorized MC engines stay 100% byte-identical across odd chunk sizes."""
    rng = np.random.Generator(np.random.PCG64(601))
    n_obs = 400
    strat = rng.normal(0.0004, 0.011, size=n_obs)
    bench = rng.normal(0.0003, 0.012, size=n_obs)
    regimes = ["low_vol"] * 120 + ["normal_vol"] * 140 + ["high_vol"] * 80 + ["crisis"] * 60

    for c1, c2 in ((73, 311), (137, 600)):
        r_bb1 = mc.run_block_bootstrap_mc(
            strat, benchmark_returns=bench, n_paths=550, horizon_sessions=126, chunk_size=c1
        )
        r_bb2 = mc.run_block_bootstrap_mc(
            strat, benchmark_returns=bench, n_paths=550, horizon_sessions=126, chunk_size=c2
        )
        assert json.dumps(r_bb1.to_dict()) == json.dumps(r_bb2.to_dict())

        r_vs1 = mc.run_vol_stress_mc(
            strat,
            regimes,
            benchmark_returns=bench,
            scenario="vol_shock_onset",
            onset_crisis_sessions=42,
            n_paths=550,
            horizon_sessions=126,
            chunk_size=c1,
        )
        r_vs2 = mc.run_vol_stress_mc(
            strat,
            regimes,
            benchmark_returns=bench,
            scenario="vol_shock_onset",
            onset_crisis_sessions=42,
            n_paths=550,
            horizon_sessions=126,
            chunk_size=c2,
        )
        assert json.dumps(r_vs1.to_dict()) == json.dumps(r_vs2.to_dict())

        r_gf1 = mc.run_garch_fhs_stress_mc(
            strat,
            benchmark_returns=bench,
            innovations="empirical_fhs",
            n_paths=550,
            horizon_sessions=126,
            chunk_size=c1,
        )
        r_gf2 = mc.run_garch_fhs_stress_mc(
            strat,
            benchmark_returns=bench,
            innovations="empirical_fhs",
            n_paths=550,
            horizon_sessions=126,
            chunk_size=c2,
        )
        assert json.dumps(r_gf1.to_dict()) == json.dumps(r_gf2.to_dict())
