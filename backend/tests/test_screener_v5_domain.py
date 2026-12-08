"""Pure-domain tests for Institutional Screener v5 + Weekly Delta (100% synthetic, zero I/O).

Covers:
- Param registry completeness & strict validation (bool/NaN/Inf/unit-confusion guards)
- Hand calculations & split invariance for `ann_vol_63d` and `max_single_day_gap_pct`
- Golden v4 identity under default parameters & global rank/score invariance under active filters
- `+28%` single-day gap blocked by `max_single_day_gap_pct=15`
- Point-in-time SEC `financial_facts` (`filed > as_of` never leaks; YTD cash-flow de-cumulation)
- 3-tier PIT market cap chain (SEC split-aligned -> FMP quarter -> valuation_snapshot; no profile)
- `exclude_sectors` & `exclude_subindustries` (fail-closed missing metadata + transparent warnings)
- Fail-closed bucket accounting invariant & `>10%` missing-data warning
- `per_sector_cap=3` releasing slots for next-ranked sectors & featured picks only from survivors
- `weekly_delta` classification accuracy (`new_weekly_entrants`, `sustained_leaders`,
  `pullback_ready`, `dropped_from_top`) + fast-path vs slow-path parity
- `with_valuation_brief=True` one-way isolation (zero feedback into ranks/scores)
"""

from __future__ import annotations

import math
from dataclasses import fields, replace
from datetime import date, timedelta

import pytest

from app.domain import momentum as mom
from app.domain.bars import Bar
from app.domain.edgar_facts import FinancialFact, facts_to_valuation_fundamentals
from app.domain.momentum import (
    DEFAULT_PARAMS,
    MOMENTUM_VERSION,
    SCREENER_VERSION,
    ScanParams,
    SymbolTags,
    ann_vol_63d,
    max_single_day_gap_pct,
    validate_params,
)
from app.domain.screener import (
    META_PARAMS,
    POST_SCORE_PARAMS,
    PRE_SCORE_PARAMS,
    SymbolFundamentalInputs,
    resolve_pit_metrics,
    screen,
)
from tests.test_momentum_domain import _coverage, _flat_spy, _range_bars, _trading_days, _trend_bars


def _make_sec_quarters(
    symbol: str,
    quarters: list[tuple[str, str, str, float, float, float]],
    *,
    cik: str = "0000000001",
    ytd_ocf: bool = False,
) -> list[FinancialFact]:
    """Build synthetic SEC 10-Q/10-K facts from `(start, end, filed, rev, ocf, shares)` tuples."""
    facts: list[FinancialFact] = []
    cum_ocf = 0.0
    fy_start = quarters[0][0] if quarters else ""
    for idx, (start_d, end_d, filed_d, rev, ocf, shares) in enumerate(quarters, start=1):
        form = "10-K" if idx == 4 else "10-Q"
        accn = f"0001-{idx:04d}"
        facts.append(
            FinancialFact(
                symbol=symbol,
                cik=cik,
                taxonomy="us-gaap",
                concept="Revenues",
                start_date=start_d,
                end_date=end_d,
                value=rev,
                unit="USD",
                form=form,
                accn=accn,
                filed=filed_d,
            )
        )
        facts.append(
            FinancialFact(
                symbol=symbol,
                cik=cik,
                taxonomy="us-gaap",
                concept="NetIncomeLoss",
                start_date=start_d,
                end_date=end_d,
                value=rev * 0.2,
                unit="USD",
                form=form,
                accn=accn,
                filed=filed_d,
            )
        )
        facts.append(
            FinancialFact(
                symbol=symbol,
                cik=cik,
                taxonomy="us-gaap",
                concept="WeightedAverageNumberOfDilutedSharesOutstanding",
                start_date=start_d,
                end_date=end_d,
                value=shares,
                unit="shares",
                form=form,
                accn=accn,
                filed=filed_d,
            )
        )
        if ytd_ocf:
            cum_ocf += ocf
            ocf_start = fy_start
            ocf_val = cum_ocf
        else:
            ocf_start = start_d
            ocf_val = ocf
        facts.append(
            FinancialFact(
                symbol=symbol,
                cik=cik,
                taxonomy="us-gaap",
                concept="NetCashProvidedByUsedInOperatingActivities",
                start_date=ocf_start,
                end_date=end_d,
                value=ocf_val,
                unit="USD",
                form=form,
                accn=accn,
                filed=filed_d,
            )
        )
    return facts


def _recent_4q_schedule(
    as_of: str, *, q4_filed_offset_days: int = -10
) -> list[tuple[str, str, str]]:
    """Return 4 consecutive quarterly `(start, end, filed)` dates ending 40 days before `as_of`."""
    as_of_dt = date.fromisoformat(as_of)
    q4_end = as_of_dt - timedelta(days=40)
    q3_end = q4_end - timedelta(days=91)
    q2_end = q3_end - timedelta(days=91)
    q1_end = q2_end - timedelta(days=91)
    q1_start = q1_end - timedelta(days=90)
    q2_start = q1_end + timedelta(days=1)
    q3_start = q2_end + timedelta(days=1)
    q4_start = q3_end + timedelta(days=1)
    return [
        (q1_start.isoformat(), q1_end.isoformat(), (q1_end + timedelta(days=25)).isoformat()),
        (q2_start.isoformat(), q2_end.isoformat(), (q2_end + timedelta(days=25)).isoformat()),
        (q3_start.isoformat(), q3_end.isoformat(), (q3_end + timedelta(days=25)).isoformat()),
        (
            q4_start.isoformat(),
            q4_end.isoformat(),
            (as_of_dt + timedelta(days=q4_filed_offset_days)).isoformat(),
        ),
    ]


def test_scan_params_registry_covers_every_field_exhaustively():
    all_fields = frozenset(f.name for f in fields(ScanParams))
    assert PRE_SCORE_PARAMS.isdisjoint(POST_SCORE_PARAMS)
    assert PRE_SCORE_PARAMS.isdisjoint(META_PARAMS)
    assert POST_SCORE_PARAMS.isdisjoint(META_PARAMS)
    assert all_fields == PRE_SCORE_PARAMS | POST_SCORE_PARAMS | META_PARAMS


@pytest.mark.parametrize(
    "bad_kwargs",
    [
        {"min_market_cap": 0.0},
        {"min_market_cap": 10.0},  # millions-vs-USD confusion guard
        {"min_market_cap": -1e9},
        {"min_market_cap": math.nan},
        {"min_market_cap": math.inf},
        {"min_market_cap": True},
        {"max_ann_vol": 0.55},  # fraction-vs-percent confusion guard
        {"max_ann_vol": 1.0},
        {"max_ann_vol": 500.1},
        {"max_ann_vol": math.nan},
        {"max_single_day_gap_pct": 0.0},
        {"max_single_day_gap_pct": -5.0},
        {"max_single_day_gap_pct": 200.1},
        {"max_single_day_gap_pct": math.inf},
        {"max_atr_pct": 0.0},
        {"max_atr_pct": 50.1},
        {"min_ttm_revenue": -1.0},
        {"min_ttm_revenue": math.nan},
        {"per_sector_cap": 0},
        {"per_sector_cap": -2},
        {"per_sector_cap": True},
        {"delta_lookback_sessions": 0},
        {"delta_lookback_sessions": 61},
        {"delta_lookback_sessions": True},
        {"exclude_sectors": ("",)},
        {"exclude_subindustries": ("   ",)},
    ],
)
def test_validate_params_rejects_invalid_v5_inputs(bad_kwargs):
    with pytest.raises(ValueError):
        validate_params(ScanParams(**bad_kwargs))


def test_validate_params_accepts_upward_gap_limit_up_to_200():
    validate_params(ScanParams(max_single_day_gap_pct=150.0))
    validate_params(ScanParams(max_single_day_gap_pct=200.0))


def test_ann_vol_63d_and_max_single_day_gap_hand_calc_and_split_invariance():
    days = _trading_days(140)
    # Insufficient bars -> None
    assert ann_vol_63d([Bar(d, 100.0, 101.0, 99.0, 100.0, 1e6) for d in days[:63]]) is None
    assert (
        max_single_day_gap_pct([Bar(d, 100.0, 101.0, 99.0, 100.0, 1e6) for d in days[:126]]) is None
    )

    # Exact hand-calc ann_vol_63d on alternating +2% / -2% log steps.
    closes = [100.0]
    for i in range(63):
        step = 0.02 if i % 2 == 0 else -0.02
        closes.append(closes[-1] * math.exp(step))
    vol_bars = [Bar(days[i], c, c * 1.01, c * 0.99, c, 1e6) for i, c in enumerate(closes)]
    rets = [0.02 if i % 2 == 0 else -0.02 for i in range(63)]
    mu = sum(rets) / 63.0
    expected_vol = math.sqrt(sum((r - mu) ** 2 for r in rets) / 62.0) * math.sqrt(252.0) * 100.0
    got_vol = ann_vol_63d(vol_bars)
    assert got_vol == pytest.approx(expected_vol, rel=1e-12)

    # Split invariance on ann_vol_63d
    for scale in (4.0, 0.25):
        scaled = [
            Bar(b.date, b.open * scale, b.high * scale, b.low * scale, b.close * scale, b.volume)
            for b in vol_bars
        ]
        assert ann_vol_63d(scaled) == pytest.approx(got_vol, rel=1e-12)

    # max_single_day_gap_pct: old +40% gap outside 126 sessions ignored; +28% inside captured.
    gap_bars = [Bar(d, 100.0, 101.0, 99.0, 100.0, 1e6) for d in days]
    # Day 5 is older than trailing 126 sessions (140 - 126 = 14) -> ignored.
    gap_bars[5] = Bar(days[5], 140.0, 141.0, 139.0, 100.0, 1e6)
    # Day 100 has +28% overnight gap vs day 99 close=100.0.
    gap_bars[100] = Bar(days[100], 128.0, 130.0, 127.0, 129.0, 1e6)
    gap_bars[101] = Bar(days[101], 129.0, 130.0, 128.0, 129.0, 1e6)
    for idx in range(102, len(gap_bars)):
        gap_bars[idx] = Bar(days[idx], 129.0, 130.0, 128.0, 129.0, 1e6)

    got_gap = max_single_day_gap_pct(gap_bars)
    assert got_gap == pytest.approx(28.0, rel=1e-12)

    # Split invariance on max_single_day_gap_pct
    for scale in (5.0, 0.2):
        scaled = [
            Bar(b.date, b.open * scale, b.high * scale, b.low * scale, b.close * scale, b.volume)
            for b in gap_bars
        ]
        assert max_single_day_gap_pct(scaled) == pytest.approx(28.0, rel=1e-12)

    # Corrupted OHLC inside 126-session window -> None (fail-closed)
    bad = [*gap_bars[:-1], Bar(days[-1], 0.0, 130.0, 128.0, 129.0, 1e6)]
    assert max_single_day_gap_pct(bad) is None
    bad_inv = [*gap_bars[:-1], Bar(days[-1], 129.0, 127.0, 130.0, 129.0, 1e6)]
    assert max_single_day_gap_pct(bad_inv) is None


def test_default_v5_matches_v4_bit_for_bit_and_active_filters_preserve_v4_scores():
    days = _trading_days(280)
    as_of = days[-1]
    spy = _flat_spy(days)
    cov = _coverage(as_of)

    bars_map = {
        "STOCK_GROWTH": _range_bars(days, daily_growth=0.0048, wiggle=0.004, range_pct=2.2),
        "STOCK_CYCLE": _range_bars(days, daily_growth=0.0036, wiggle=0.006, range_pct=3.5),
        "STOCK_BIO_PRE": _range_bars(days, daily_growth=0.0022, wiggle=0.012, range_pct=5.2),
    }
    tags = {
        "STOCK_GROWTH": SymbolTags(
            "SECTOR_A", (), "SECTOR_A", (), True, False, True, ("SECTOR_A",)
        ),
        "STOCK_CYCLE": SymbolTags("SECTOR_B", (), None, (), False, False, False, ()),
        "STOCK_BIO_PRE": SymbolTags("SECTOR_C", (), None, (), False, False, False, ()),
    }

    v4_res = mom.scan(
        ["STOCK_GROWTH", "STOCK_CYCLE", "STOCK_BIO_PRE"],
        bars_map,
        spy,
        tags,
        ["SECTOR_A"],
        [],
        {},
        cov,
        as_of=as_of,
        params=DEFAULT_PARAMS,
    )
    v5_res = screen(
        symbols=["STOCK_GROWTH", "STOCK_CYCLE", "STOCK_BIO_PRE"],
        bars_by_symbol=bars_map,
        benchmark_bars=spy,
        tags_by_symbol=tags,
        strong_xl=["SECTOR_A"],
        strong_themes=[],
        earnings_by_symbol={},
        earnings_coverage=cov,
        as_of=as_of,
        params=DEFAULT_PARAMS,
    )

    assert v5_res.version == MOMENTUM_VERSION == "v4"
    assert v5_res.screener_version == SCREENER_VERSION == "v5"
    assert v5_res.coverage.survivorship_bias_disclosed is True
    assert [c.symbol for c in v5_res.candidates] == [c.symbol for c in v4_res.candidates]
    for c5, c4 in zip(v5_res.candidates, v4_res.candidates, strict=True):
        assert (c5.rank, c5.score, c5.z_composite, c5.z_63d, c5.z_126d, c5.z_252d) == (
            c4.rank,
            c4.score,
            c4.z_composite,
            c4.z_63d,
            c4.z_126d,
            c4.z_252d,
        )
        assert (c5.adr20_pct, c5.atr14_pct, c5.streak_days, c5.pullback_ready) == (
            c4.adr20_pct,
            c4.atr14_pct,
            c4.streak_days,
            c4.pullback_ready,
        )

    # Filtering by max_atr_pct must NOT alter any survivor's v4 global rank, score, or Z-score.
    filtered = screen(
        symbols=["STOCK_GROWTH", "STOCK_CYCLE", "STOCK_BIO_PRE"],
        bars_by_symbol=bars_map,
        benchmark_bars=spy,
        tags_by_symbol=tags,
        strong_xl=["SECTOR_A"],
        strong_themes=[],
        earnings_by_symbol={},
        earnings_coverage=cov,
        as_of=as_of,
        params=ScanParams(max_atr_pct=4.0),
    )
    assert [c.symbol for c in filtered.candidates] == ["STOCK_GROWTH", "STOCK_CYCLE"]
    assert filtered.coverage.excluded_by_vol_or_gap == 1
    v4_by_sym = {c.symbol: c for c in v4_res.candidates}
    for c in filtered.candidates:
        ref = v4_by_sym[c.symbol]
        assert (c.rank, c.score, c.z_composite) == (ref.rank, ref.score, ref.z_composite)


def test_gap_28pct_blocked_and_pit_sec_filings_never_leak_and_fail_closed_accounting():
    days = _trading_days(280)
    as_of = days[-1]
    spy = _flat_spy(days)
    cov = _coverage(as_of)

    # STOCK_GROWTH: smooth leader, large cap ($30B), TTM rev $4B, positive YTD OCF.
    growth_bars = _range_bars(
        days, start_price=100.0, daily_growth=0.0046, wiggle=0.003, range_pct=2.0
    )
    # STOCK_CYCLE: +28% overnight gap 20 sessions ago -> blocked by max_single_day_gap=15.
    cycle_bars = list(
        _range_bars(days, start_price=80.0, daily_growth=0.0038, wiggle=0.004, range_pct=2.5)
    )
    prev_c = cycle_bars[-21].close
    gapped = cycle_bars[-20]
    cycle_bars[-20] = Bar(
        gapped.date, prev_c * 1.28, prev_c * 1.30, prev_c * 1.26, gapped.close, gapped.volume
    )
    # STOCK_BIO_PRE: only SEC facts are filed AFTER as_of (+2 days) -> MUST NOT LEAK!
    bio_bars = _range_bars(days, start_price=60.0, daily_growth=0.0030, wiggle=0.004, range_pct=2.5)
    # STOCK_NEG_OCF: filed <= as_of with negative TTM OCF -> excluded_by_fundamental.
    neg_ocf_bars = _range_bars(
        days, start_price=70.0, daily_growth=0.0025, wiggle=0.004, range_pct=2.5
    )
    # STOCK_SMALL: filed <= as_of with $2B mcap (< $10B) -> excluded_by_market_cap.
    small_bars = _range_bars(
        days, start_price=50.0, daily_growth=0.0020, wiggle=0.004, range_pct=2.5
    )

    sched_ok = _recent_4q_schedule(as_of, q4_filed_offset_days=-5)
    sched_future = _recent_4q_schedule(as_of, q4_filed_offset_days=+2)

    growth_sh = 30_000_000_000.0 / growth_bars[-1].close
    cycle_sh = 25_000_000_000.0 / cycle_bars[-1].close
    bio_sh = 15_000_000_000.0 / bio_bars[-1].close
    neg_sh = 20_000_000_000.0 / neg_ocf_bars[-1].close
    small_sh = 2_000_000_000.0 / small_bars[-1].close

    fundamentals = {
        "STOCK_GROWTH": SymbolFundamentalInputs(
            financial_facts=_make_sec_quarters(
                "STOCK_GROWTH",
                [(s, e, f, 1e9, 250e6, growth_sh) for s, e, f in sched_ok],
                ytd_ocf=True,
            ),
            edgar_submission={"sic_description": "ELECTRONIC COMPUTERS"},
        ),
        "STOCK_CYCLE": SymbolFundamentalInputs(
            financial_facts=_make_sec_quarters(
                "STOCK_CYCLE",
                [(s, e, f, 800e6, 150e6, cycle_sh) for s, e, f in sched_ok],
                ytd_ocf=True,
            ),
            edgar_submission={"sic_description": "INDUSTRIAL MACHINERY"},
        ),
        "STOCK_BIO_PRE": SymbolFundamentalInputs(
            financial_facts=_make_sec_quarters(
                "STOCK_BIO_PRE",
                [(s, e, f, 500e6, 100e6, bio_sh) for s, e, f in sched_future],
                ytd_ocf=False,
            ),
            # Undated profile.marketCap MUST NEVER bypass PIT market cap gate!
            legacy_fundamentals={
                "profile": [{"marketCap": 99_000_000_000.0, "industry": "Biotechnology"}]
            },
        ),
        "STOCK_NEG_OCF": SymbolFundamentalInputs(
            financial_facts=_make_sec_quarters(
                "STOCK_NEG_OCF",
                [(s, e, f, 400e6, -50e6, neg_sh) for s, e, f in sched_ok],
                ytd_ocf=True,
            ),
            edgar_submission={"sic_description": "SOFTWARE"},
        ),
        "STOCK_SMALL": SymbolFundamentalInputs(
            financial_facts=_make_sec_quarters(
                "STOCK_SMALL",
                [(s, e, f, 300e6, 60e6, small_sh) for s, e, f in sched_ok],
                ytd_ocf=False,
            ),
            edgar_submission={"sic_description": "SOFTWARE"},
        ),
    }

    syms = ["STOCK_GROWTH", "STOCK_CYCLE", "STOCK_BIO_PRE", "STOCK_NEG_OCF", "STOCK_SMALL"]
    bars_map = {
        "STOCK_GROWTH": growth_bars,
        "STOCK_CYCLE": cycle_bars,
        "STOCK_BIO_PRE": bio_bars,
        "STOCK_NEG_OCF": neg_ocf_bars,
        "STOCK_SMALL": small_bars,
    }
    tags = {
        s: SymbolTags("SECTOR_A", (), "SECTOR_A", (), True, False, True, ("SECTOR_A",))
        for s in syms
    }

    res = screen(
        symbols=syms,
        bars_by_symbol=bars_map,
        benchmark_bars=spy,
        tags_by_symbol=tags,
        strong_xl=["SECTOR_A"],
        strong_themes=[],
        earnings_by_symbol={},
        earnings_coverage=cov,
        as_of=as_of,
        params=ScanParams(
            min_market_cap=10_000_000_000.0,
            max_single_day_gap_pct=15.0,
            min_ttm_revenue=500_000_000.0,
            require_positive_ocf=True,
        ),
        fundamentals_by_symbol=fundamentals,
    )

    assert [c.symbol for c in res.candidates] == ["STOCK_GROWTH"]
    c = res.candidates[0]
    assert c.mcap_source == "sec_facts"
    assert c.market_cap == pytest.approx(30_000_000_000.0, rel=1e-6)
    assert c.ttm_revenue == pytest.approx(4_000_000_000.0, rel=1e-6)
    assert c.ttm_ocf == pytest.approx(1_000_000_000.0, rel=1e-6)

    # Exact single-bucket fail-closed accounting:
    # STOCK_BIO_PRE -> missing_data (Q4 filed > as_of -> TTM missing; profile.marketCap banned)
    # STOCK_SMALL -> excluded_by_market_cap ($2B < $10B)
    # STOCK_CYCLE -> excluded_by_vol_or_gap (+28% > 15%)
    # STOCK_NEG_OCF -> excluded_by_fundamental (OCF = -$200M <= 0)
    assert res.coverage.excluded_by_missing_data == 1
    assert res.coverage.excluded_by_market_cap == 1
    assert res.coverage.excluded_by_vol_or_gap == 1
    assert res.coverage.excluded_by_fundamental == 1
    assert (
        res.coverage.excluded_by_missing_data
        + res.coverage.excluded_by_market_cap
        + res.coverage.excluded_by_vol_or_gap
        + res.coverage.excluded_by_fundamental
        + res.coverage.excluded_by_sector_or_subindustry
        + res.coverage.excluded_by_sector_cap
        + len(res.candidates)
    ) == 5
    # 1 / 5 = 20% > 10% -> missing-data warning MUST fire!
    assert any("超过 10%" in w for w in res.warnings)


def test_pit_market_cap_tiers_split_alignment_and_profile_ban():
    days = _trading_days(260)
    as_of = days[-1]
    bars = _range_bars(days, start_price=50.0, daily_growth=0.001, wiggle=0.002, range_pct=1.0)
    close_now = bars[-1].close

    # Tier 1 with 2:1 ASC 260 split restatement -> pre-split shares scaled 2x to match split close.
    sched = _recent_4q_schedule(as_of, q4_filed_offset_days=-5)
    split_facts = [
        # Accompanying NetIncomeLoss rows (real 10-Q/10-K always report NI/Rev alongside shares).
        FinancialFact(
            "STOCK_SPLIT",
            "1",
            "us-gaap",
            "NetIncomeLoss",
            sched[0][0],
            sched[0][1],
            500e6,
            "USD",
            "10-Q",
            "old-1",
            sched[0][2],
        ),
        FinancialFact(
            "STOCK_SPLIT",
            "1",
            "us-gaap",
            "NetIncomeLoss",
            sched[1][0],
            sched[1][1],
            520e6,
            "USD",
            "10-Q",
            "old-2",
            sched[1][2],
        ),
        FinancialFact(
            "STOCK_SPLIT",
            "1",
            "us-gaap",
            "NetIncomeLoss",
            sched[3][0],
            sched[3][1],
            550e6,
            "USD",
            "10-K",
            "new-2",
            sched[3][2],
        ),
        # Two comparative periods restated 2:1 in a later filing -> verified 2:1 split event.
        FinancialFact(
            "STOCK_SPLIT",
            "1",
            "us-gaap",
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            sched[0][0],
            sched[0][1],
            50e6,
            "shares",
            "10-Q",
            "old-1",
            sched[0][2],
        ),
        FinancialFact(
            "STOCK_SPLIT",
            "1",
            "us-gaap",
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            sched[0][0],
            sched[0][1],
            100e6,
            "shares",
            "10-Q",
            "new-1",
            sched[2][2],
        ),
        FinancialFact(
            "STOCK_SPLIT",
            "1",
            "us-gaap",
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            sched[1][0],
            sched[1][1],
            50e6,
            "shares",
            "10-Q",
            "old-2",
            sched[1][2],
        ),
        FinancialFact(
            "STOCK_SPLIT",
            "1",
            "us-gaap",
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            sched[1][0],
            sched[1][1],
            100e6,
            "shares",
            "10-Q",
            "new-1",
            sched[2][2],
        ),
        FinancialFact(
            "STOCK_SPLIT",
            "1",
            "us-gaap",
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            sched[3][0],
            sched[3][1],
            100e6,
            "shares",
            "10-K",
            "new-2",
            sched[3][2],
        ),
    ]
    pit_t1_post = resolve_pit_metrics(
        target_date=as_of,
        close_at_date=close_now,
        bars_le_date=bars,
        inputs=SymbolFundamentalInputs(financial_facts=split_facts),
    )
    assert pit_t1_post.mcap_source == "sec_facts"
    assert pit_t1_post.market_cap == pytest.approx(close_now * 100e6, rel=1e-9)

    # Pre-split PIT date (`sched[1][2]`): only 50M shares filed, scaled 2x to match split close.
    pit_t1_pre = resolve_pit_metrics(
        target_date=sched[1][2],
        close_at_date=close_now,
        bars_le_date=bars,
        inputs=SymbolFundamentalInputs(financial_facts=split_facts),
    )
    assert pit_t1_pre.mcap_source == "sec_facts"
    assert pit_t1_pre.market_cap == pytest.approx(close_now * 100e6, rel=1e-9)

    # Tier 2 (FMP quarterly shares) — acceptedDate/filingDate <= as_of without double-splitting.
    fmp_inputs = SymbolFundamentalInputs(
        legacy_fundamentals={
            "income_quarter": [
                {"date": sched[3][1], "filingDate": sched[3][2], "weightedAverageShsOutDil": 200e6}
            ]
        }
    )
    pit_t2 = resolve_pit_metrics(
        target_date=as_of, close_at_date=close_now, bars_le_date=bars, inputs=fmp_inputs
    )
    assert pit_t2.mcap_source == "fmp_quarter"
    assert pit_t2.market_cap == pytest.approx(close_now * 200e6, rel=1e-9)

    # Tier 3 (valuation_snapshots): prefers split-invariant `snap_mcap / close(snap_day)` even when
    # raw pre-split `shares` is also present in the snapshot payload.
    snap_day = days[-15]
    snap_close = bars[-15].close
    snap_inputs = SymbolFundamentalInputs(
        valuation_snapshots=[
            {
                "reported_date": snap_day,
                "created_at": f"{snap_day}T00:00:00+00:00",
                "payload": {
                    "market_cap": snap_close * 150e6,
                    "price": snap_close,
                    "shares": 75e6,  # simulated stale pre-2:1-split raw share count
                },
            }
        ]
    )
    pit_t3 = resolve_pit_metrics(
        target_date=as_of, close_at_date=close_now, bars_le_date=bars, inputs=snap_inputs
    )
    assert pit_t3.mcap_source == "valuation_snapshot"
    assert pit_t3.market_cap == pytest.approx(close_now * 150e6, rel=1e-9)

    # Profile-only marketCap is STRICTLY BANNED from gating!
    profile_only = SymbolFundamentalInputs(
        legacy_fundamentals={"profile": [{"marketCap": 500_000_000_000.0, "price": close_now}]}
    )
    pit_none = resolve_pit_metrics(
        target_date=as_of, close_at_date=close_now, bars_le_date=bars, inputs=profile_only
    )
    assert pit_none.market_cap is None and pit_none.mcap_source is None


def test_per_sector_cap_3_frees_slots_and_exclude_subindustries_warns_fail_closed():
    days = _trading_days(280)
    as_of = days[-1]
    spy = _flat_spy(days)
    cov = _coverage(as_of)

    # 5 stocks in SECTOR_A ranked #1..#5, plus 2 in SECTOR_B ranked #6..#7.
    syms = ["STOCK_A1", "STOCK_A2", "STOCK_A3", "STOCK_A4", "STOCK_A5", "STOCK_B1", "STOCK_B2"]
    rates = [0.0052, 0.0049, 0.0046, 0.0043, 0.0040, 0.0032, 0.0028]
    bars_map = {
        sym: _trend_bars(
            days,
            daily_growth=rate,
            wiggle=0.004,
            pullback_drop_pct=3.0 if sym == "STOCK_A4" else (2.4 if sym == "STOCK_B1" else 0.0),
            pullback_volume=600_000.0,
        )
        for sym, rate in zip(syms, rates, strict=True)
    }
    tags = {
        sym: SymbolTags(
            "SECTOR_A" if sym.startswith("STOCK_A") else "SECTOR_B",
            (),
            "SECTOR_A" if sym.startswith("STOCK_A") else None,
            (),
            sym.startswith("STOCK_A"),
            False,
            sym.startswith("STOCK_A"),
            ("SECTOR_A",) if sym.startswith("STOCK_A") else (),
        )
        for sym in syms
    }

    capped = screen(
        symbols=syms,
        bars_by_symbol=bars_map,
        benchmark_bars=spy,
        tags_by_symbol=tags,
        strong_xl=["SECTOR_A"],
        strong_themes=[],
        earnings_by_symbol={},
        earnings_coverage=cov,
        as_of=as_of,
        params=ScanParams(per_sector_cap=3, top_n=5),
    )
    assert [c.symbol for c in capped.candidates] == [
        "STOCK_A1",
        "STOCK_A2",
        "STOCK_A3",
        "STOCK_B1",
        "STOCK_B2",
    ]
    assert [c.final_rank for c in capped.candidates] == [1, 2, 3, 4, 5]
    assert [c.rank for c in capped.candidates] == [1, 2, 3, 6, 7]
    assert capped.coverage.excluded_by_sector_cap == 2
    # STOCK_A4 was pullback_ready in global Top 10, but excluded by sector cap -> NEVER featured!
    assert [p.symbol for p in capped.featured_picks] == ["STOCK_B1"]

    # Exclude sector & subindustry with missing metadata -> fail-closed + explicit warning.
    sub_inputs = {
        "STOCK_A1": SymbolFundamentalInputs(
            edgar_submission={"sic_description": "BIOLOGICAL PRODUCTS"}
        ),
        "STOCK_A2": SymbolFundamentalInputs(edgar_submission={"sic_description": "SEMICONDUCTORS"}),
        "STOCK_B1": SymbolFundamentalInputs(
            legacy_fundamentals={"profile": [{"industry": "Industrial Equipment"}]}
        ),
        # STOCK_A3, STOCK_A4, STOCK_A5, STOCK_B2 lack subindustry metadata -> fail-closed!
    }
    sub_res = screen(
        symbols=syms,
        bars_by_symbol=bars_map,
        benchmark_bars=spy,
        tags_by_symbol=tags,
        strong_xl=["SECTOR_A"],
        strong_themes=[],
        earnings_by_symbol={},
        earnings_coverage=cov,
        as_of=as_of,
        params=ScanParams(exclude_sectors=("SECTOR_B",), exclude_subindustries=("biological",)),
        fundamentals_by_symbol=sub_inputs,
    )
    assert [c.symbol for c in sub_res.candidates] == ["STOCK_A2"]
    assert sub_res.coverage.excluded_by_sector_or_subindustry == 3  # SECTOR_B (2) + STOCK_A1 (1)
    assert sub_res.coverage.excluded_by_missing_data == 3  # STOCK_A3, STOCK_A4, STOCK_A5
    assert any("子行业元数据缺失" in w for w in sub_res.warnings)


def test_weekly_delta_classification_dropped_reasons_fast_slow_parity_and_brief_isolation():
    days = _trading_days(285)
    as_of = days[-1]
    spy = _flat_spy(days)
    cov = _coverage(as_of)

    # STOCK_GROWTH: steady #1 leader on both prior_as_of (T-5) and as_of (T), with pullback at T.
    growth_bars = _trend_bars(
        days, daily_growth=0.0052, wiggle=0.003, pullback_drop_pct=3.0, pullback_volume=600_000.0
    )
    # STOCK_CYCLE: steady #2 on both T-5 and T -> sustained_leader.
    cycle_bars = _trend_bars(days, daily_growth=0.0040, wiggle=0.004)
    # STOCK_FADE: strong through T-6 (#3), then drops sharply in last 5 days -> dropped_from_top.
    fade_base = _trend_bars(days[:-5], daily_growth=0.0034, wiggle=0.004)
    fade_tail: list[Bar] = []
    px = fade_base[-1].close
    for d in days[-5:]:
        px *= 0.94
        fade_tail.append(Bar(d, px, px + 0.2, px - 0.2, px, 1_000_000.0))
    fade_bars = fade_base + fade_tail
    # STOCK_SURGE: slower through T-6 (#4, outside Top 3), surges in last 5 sessions -> new_entrant!
    surge_base = _trend_bars(days[:-5], daily_growth=0.0022, wiggle=0.004)
    surge_tail: list[Bar] = []
    px = surge_base[-1].close
    for d in days[-5:]:
        px *= 1.055
        surge_tail.append(Bar(d, px, px + 0.2, px - 0.2, px, 1_000_000.0))
    surge_bars = surge_base + surge_tail

    syms = ["STOCK_GROWTH", "STOCK_CYCLE", "STOCK_FADE", "STOCK_SURGE"]
    bars_map = {
        "STOCK_GROWTH": growth_bars,
        "STOCK_CYCLE": cycle_bars,
        "STOCK_FADE": fade_bars,
        "STOCK_SURGE": surge_bars,
    }
    tags = {
        s: SymbolTags("SECTOR_A", (), "SECTOR_A", (), True, False, True, ("SECTOR_A",))
        for s in syms
    }

    res_top3 = screen(
        symbols=syms,
        bars_by_symbol=bars_map,
        benchmark_bars=spy,
        tags_by_symbol=tags,
        strong_xl=["SECTOR_A"],
        strong_themes=[],
        earnings_by_symbol={},
        earnings_coverage=cov,
        as_of=as_of,
        params=ScanParams(top_n=3, delta_lookback_sessions=5),
    )

    wd = res_top3.weekly_delta
    assert wd.insufficient_history is False
    assert wd.prior_as_of == days[-6]
    assert wd.effective_top_n == 3
    assert [e.symbol for e in wd.sustained_leaders] == ["STOCK_GROWTH", "STOCK_CYCLE"]
    assert [e.symbol for e in wd.new_weekly_entrants] == ["STOCK_SURGE"]
    assert [e.symbol for e in wd.pullback_ready] == ["STOCK_GROWTH"]
    assert [d.symbol for d in wd.dropped_from_top] == ["STOCK_FADE"]
    assert wd.dropped_from_top[0].drop_reason == "rank_below_top"
    assert wd.dropped_from_top[0].current_rank == 4

    by_sym = {c.symbol: c for c in res_top3.candidates}
    assert by_sym["STOCK_GROWTH"].weekly_status == "sustained_leader"
    assert by_sym["STOCK_CYCLE"].weekly_status == "sustained_leader"
    assert by_sym["STOCK_SURGE"].weekly_status == "new_entrant"

    # Fast-path vs slow-path parity: a non-binding slow-path filter (`max_ann_vol=400`) produces
    # the EXACT same weekly_delta membership & ranks as the fast path!
    slow_same = screen(
        symbols=syms,
        bars_by_symbol=bars_map,
        benchmark_bars=spy,
        tags_by_symbol=tags,
        strong_xl=["SECTOR_A"],
        strong_themes=[],
        earnings_by_symbol={},
        earnings_coverage=cov,
        as_of=as_of,
        params=ScanParams(top_n=3, delta_lookback_sessions=5, max_ann_vol=400.0),
    )
    assert slow_same.weekly_delta == res_top3.weekly_delta

    # One-way valuation_brief isolation: enabling with_valuation_brief NEVER changes candidates.
    sched = _recent_4q_schedule(as_of, q4_filed_offset_days=-5)
    fund_map = {
        "STOCK_GROWTH": SymbolFundamentalInputs(
            financial_facts=_make_sec_quarters(
                "STOCK_GROWTH", [(s, e, f, 1e9, 250e6, 100e6) for s, e, f in sched]
            )
        )
    }
    brief_on = screen(
        symbols=syms,
        bars_by_symbol=bars_map,
        benchmark_bars=spy,
        tags_by_symbol=tags,
        strong_xl=["SECTOR_A"],
        strong_themes=[],
        earnings_by_symbol={},
        earnings_coverage=cov,
        as_of=as_of,
        params=ScanParams(top_n=3, delta_lookback_sessions=5, with_valuation_brief=True),
        fundamentals_by_symbol=fund_map,
    )
    assert [(c.symbol, c.rank, c.score, c.final_rank) for c in brief_on.candidates] == [
        (c.symbol, c.rank, c.score, c.final_rank) for c in res_top3.candidates
    ]
    assert "STOCK_GROWTH" in brief_on.valuation_briefs
    assert brief_on.valuation_briefs["STOCK_GROWTH"].revenue_ttm == pytest.approx(4e9, rel=1e-6)
    assert brief_on.valuation_briefs["STOCK_GROWTH"].ocf_ttm == pytest.approx(1e9, rel=1e-6)
    assert "STOCK_FADE" not in brief_on.valuation_briefs  # excluded by top_n=3 -> never computed


def _recent_8q_schedule(
    as_of: str, *, q8_filed_offset_days: int = -10
) -> list[tuple[str, str, str]]:
    """Return 8 consecutive quarterly `(start, end, filed)` dates ending 40 days before `as_of`."""
    as_of_dt = date.fromisoformat(as_of)
    ends: list[date] = [as_of_dt - timedelta(days=40)]
    for _ in range(7):
        ends.append(ends[-1] - timedelta(days=91))
    ends.reverse()
    out: list[tuple[str, str, str]] = []
    for idx, q_end in enumerate(ends):
        q_start = q_end - timedelta(days=90) if idx == 0 else ends[idx - 1] + timedelta(days=1)
        filed = (
            (as_of_dt + timedelta(days=q8_filed_offset_days)).isoformat()
            if idx == 7
            else (q_end + timedelta(days=25)).isoformat()
        )
        out.append((q_start.isoformat(), q_end.isoformat(), filed))
    return out


def _make_full_sec_quarters(
    symbol: str,
    quarters: list[tuple[str, str, str, float, float, float, float, float, float]],
    *,
    accn_prefix: str = "0002",
) -> list[FinancialFact]:
    """Build synthetic SEC 10-Q facts `(start, end, filed, rev, gp, ni, ocf, capex, shares)`."""
    facts: list[FinancialFact] = []
    for idx, (s, e, f, rev, gp, ni, ocf, capex, sh) in enumerate(quarters, start=1):
        accn = f"{accn_prefix}-{idx:04d}"
        for concept, val, unit in (
            ("Revenues", rev, "USD"),
            ("GrossProfit", gp, "USD"),
            ("NetIncomeLoss", ni, "USD"),
            ("NetCashProvidedByUsedInOperatingActivities", ocf, "USD"),
            ("PaymentsToAcquirePropertyPlantAndEquipment", capex, "USD"),
            ("WeightedAverageNumberOfDilutedSharesOutstanding", sh, "shares"),
        ):
            facts.append(
                FinancialFact(
                    symbol=symbol,
                    cik="0000000001",
                    taxonomy="us-gaap",
                    concept=concept,
                    start_date=s,
                    end_date=e,
                    value=val,
                    unit=unit,
                    form="10-Q",
                    accn=accn,
                    filed=f,
                )
            )
    return facts


def test_v3_quality_screener_filters_pit_columns_and_zero_lookahead():
    # Param validation bounds for the 4 new filters.
    for bad_params in (
        ScanParams(require_positive_net_income="yes"),  # type: ignore[arg-type]
        ScanParams(min_revenue_yoy_pct=-150.0),
        ScanParams(min_revenue_yoy_pct=float("nan")),
        ScanParams(min_gross_margin_pct=120.0),
        ScanParams(max_ttm_pe=0.0),
        ScanParams(max_ttm_pe=-10.0),
        ScanParams(max_ttm_pe=2000.0),
    ):
        with pytest.raises(ValueError):
            validate_params(bad_params)

    days = _trading_days(280)
    as_of = days[-1]
    spy = _flat_spy(days, 500.0)
    sched8 = _recent_8q_schedule(as_of)

    # 4 stocks all pass v4 momentum bars:
    # - QUALITY: profitable, +25% YoY rev growth, 60% gross margin, PE = 25x (close=100)
    # - EXPENSIVE: profitable, +25% YoY, 60% GM, PE = 62.5x (close=250 -> fails max_ttm_pe=40)
    # - LOSSMAKER: negative net income (-1e9/yr -> fails positive NI & max_ttm_pe)
    # - MISSING_8Q: only 4Q of facts (fails min_revenue_yoy_pct as missing_data)
    def _linear_bars(start_p: float, end_p: float) -> list[Bar]:
        n = len(days)
        step = (end_p - start_p) / max(1, n - 1)
        out: list[Bar] = []
        for idx, d in enumerate(days):
            p = start_p + step * idx
            if idx % 7 == 3:
                p *= 0.995
            out.append(Bar(d, p, p * 1.01, p * 0.99, p, 1_000_000.0))
        out[-1] = Bar(days[-1], end_p, end_p * 1.01, end_p * 0.99, end_p, 1_000_000.0)
        return out

    syms = ["QUALITY", "EXPENSIVE", "LOSSMAKER", "MISSING_8Q"]
    bars_map = {
        "QUALITY": _linear_bars(60.0, 100.0),
        "EXPENSIVE": _linear_bars(150.0, 250.0),
        "LOSSMAKER": _linear_bars(60.0, 100.0),
        "MISSING_8Q": _linear_bars(60.0, 100.0),
    }
    tags = {s: SymbolTags("XLK", (), "XLK", (), True, False, True, ("XLK",)) for s in syms}
    cov = _coverage(as_of)

    q_quality = [
        (s, e, f, 2.0e9 if i < 4 else 2.5e9, 1.2e9 if i < 4 else 1.5e9, 1.0e9, 1.2e9, 0.2e9, 1.0e9)
        for i, (s, e, f) in enumerate(sched8)
    ]
    q_loss = [
        (
            s,
            e,
            f,
            2.0e9 if i < 4 else 2.5e9,
            1.2e9 if i < 4 else 1.5e9,
            -0.25e9,
            0.5e9,
            0.1e9,
            1.0e9,
        )
        for i, (s, e, f) in enumerate(sched8)
    ]
    fund_map = {
        "QUALITY": SymbolFundamentalInputs(
            financial_facts=_make_full_sec_quarters("QUALITY", q_quality)
        ),
        "EXPENSIVE": SymbolFundamentalInputs(
            financial_facts=_make_full_sec_quarters("EXPENSIVE", q_quality)
        ),
        "LOSSMAKER": SymbolFundamentalInputs(
            financial_facts=_make_full_sec_quarters("LOSSMAKER", q_loss)
        ),
        "MISSING_8Q": SymbolFundamentalInputs(
            financial_facts=_make_full_sec_quarters("MISSING_8Q", q_quality[4:])
        ),
    }

    # 1. All 4 quality filters active: only QUALITY survives; exact single-bucket accounting holds.
    res = screen(
        symbols=syms,
        bars_by_symbol=bars_map,
        benchmark_bars=spy,
        tags_by_symbol=tags,
        strong_xl=["XLK"],
        strong_themes=[],
        earnings_by_symbol={},
        earnings_coverage=cov,
        as_of=as_of,
        params=ScanParams(
            top_n=20,
            min_market_cap=10e9,
            require_positive_ocf=True,
            require_positive_net_income=True,
            min_revenue_yoy_pct=15.0,
            min_gross_margin_pct=50.0,
            max_ttm_pe=40.0,
        ),
        fundamentals_by_symbol=fund_map,
    )
    assert [c.symbol for c in res.candidates] == ["QUALITY"]
    q_cand = res.candidates[0]
    assert q_cand.ttm_revenue == pytest.approx(10e9, rel=1e-6)
    assert q_cand.ttm_net_income == pytest.approx(4e9, rel=1e-6)
    assert q_cand.revenue_yoy_pct == pytest.approx(25.0, abs=0.05)
    assert q_cand.gross_margin_pct == pytest.approx(60.0, abs=0.05)
    assert q_cand.net_margin_pct == pytest.approx(40.0, abs=0.05)
    assert q_cand.ttm_pe == pytest.approx(25.0, abs=0.05)
    assert q_cand.ttm_ps == pytest.approx(10.0, abs=0.05)
    assert q_cand.ttm_fcf_yield_pct == pytest.approx(4.0, abs=0.05)
    assert res.coverage.excluded_by_missing_data == 1  # MISSING_8Q lacks 8Q YoY
    assert (
        res.coverage.excluded_by_fundamental == 2
    )  # EXPENSIVE (PE 62.5 > 40) + LOSSMAKER (NI < 0)

    # 2. max_ttm_pe alone classifies known loss-making (ttm_net_income <= 0) as fundamental fail,
    # NOT missing_data!
    res_pe_only = screen(
        symbols=["QUALITY", "LOSSMAKER"],
        bars_by_symbol=bars_map,
        benchmark_bars=spy,
        tags_by_symbol=tags,
        strong_xl=["XLK"],
        strong_themes=[],
        earnings_by_symbol={},
        earnings_coverage=cov,
        as_of=as_of,
        params=ScanParams(top_n=20, max_ttm_pe=40.0),
        fundamentals_by_symbol=fund_map,
    )
    assert [c.symbol for c in res_pe_only.candidates] == ["QUALITY"]
    assert res_pe_only.coverage.excluded_by_fundamental == 1
    assert res_pe_only.coverage.excluded_by_missing_data == 0

    # 3. Zero-lookahead: future Q9 filed AFTER `as_of` (+300% rev) must not affect PIT metrics.
    as_of_dt = date.fromisoformat(as_of)
    future_q9 = (
        (date.fromisoformat(sched8[-1][1]) + timedelta(days=1)).isoformat(),
        (date.fromisoformat(sched8[-1][1]) + timedelta(days=91)).isoformat(),
        (as_of_dt + timedelta(days=5)).isoformat(),
        50.0e9,
        45.0e9,
        20.0e9,
        20.0e9,
        1.0e9,
        1.0e9,
    )
    pit_base = resolve_pit_metrics(
        target_date=as_of,
        close_at_date=100.0,
        bars_le_date=bars_map["QUALITY"],
        inputs=fund_map["QUALITY"],
    )
    pit_future = resolve_pit_metrics(
        target_date=as_of,
        close_at_date=100.0,
        bars_le_date=bars_map["QUALITY"],
        inputs=SymbolFundamentalInputs(
            financial_facts=_make_full_sec_quarters("QUALITY", [*q_quality, future_q9])
        ),
    )
    assert pit_future == pit_base


def test_cover_page_shares_suppressed_at_or_before_unexplained_jump_cutoff():
    # Unexplained 2x diluted share jump between Q3 (2025-03-31) and Q4 (2025-06-30),
    # Q5 (2025-09-30) has revenue/NI but no diluted shares, and a pre-jump cover-page
    # EntityCommonStockSharesOutstanding row is dated 2025-03-31 (<= jump_cutoff).
    q_rows = [
        ("2024-07-01", "2024-09-30", "2024-11-01", 1e9, 0.6e9, 0.2e9, 0.25e9, 0.05e9, 1.0e9),
        ("2024-10-01", "2024-12-31", "2025-02-01", 1e9, 0.6e9, 0.2e9, 0.25e9, 0.05e9, 1.0e9),
        ("2025-01-01", "2025-03-31", "2025-05-01", 1e9, 0.6e9, 0.2e9, 0.25e9, 0.05e9, 1.0e9),
        # Unexplained 2x share jump (1e9 -> 2e9) without ASC 260 restatement!
        ("2025-04-01", "2025-06-30", "2025-08-01", 1e9, 0.6e9, 0.2e9, 0.25e9, 0.05e9, 2.0e9),
    ]
    base_facts = _make_full_sec_quarters("JMPCO", q_rows)
    base_facts.extend(
        [
            FinancialFact(
                symbol="JMPCO",
                cik="0000000001",
                taxonomy="us-gaap",
                concept="Revenues",
                start_date="2025-07-01",
                end_date="2025-09-30",
                value=1.0e9,
                unit="USD",
                form="10-Q",
                accn="0001-25-q5",
                filed="2025-10-10",
            ),
            FinancialFact(
                symbol="JMPCO",
                cik="0000000001",
                taxonomy="us-gaap",
                concept="NetIncomeLoss",
                start_date="2025-07-01",
                end_date="2025-09-30",
                value=0.2e9,
                unit="USD",
                form="10-Q",
                accn="0001-25-q5",
                filed="2025-10-10",
            ),
            FinancialFact(
                symbol="JMPCO",
                cik="0000000001",
                taxonomy="dei",
                concept="EntityCommonStockSharesOutstanding",
                start_date="",
                end_date="2025-03-31",
                value=1.0e9,
                unit="shares",
                form="10-Q",
                accn="0001-25-cover-pre",
                filed="2025-05-01",
            ),
        ]
    )
    bars = [Bar("2025-10-15", 50.0, 51.0, 49.0, 50.0, 1_000_000.0)]
    pit_pre_only = resolve_pit_metrics(
        target_date="2025-10-15",
        close_at_date=50.0,
        bars_le_date=bars,
        inputs=SymbolFundamentalInputs(financial_facts=base_facts),
    )
    assert pit_pre_only.market_cap is None

    # Adding a post-jump cover-page row (> jump_cutoff) resolves market_cap cleanly.
    post_cover = FinancialFact(
        symbol="JMPCO",
        cik="0000000001",
        taxonomy="dei",
        concept="EntityCommonStockSharesOutstanding",
        start_date="",
        end_date="2025-10-05",
        value=2.0e9,
        unit="shares",
        form="10-Q",
        accn="0001-25-q5",
        filed="2025-10-10",
    )
    pit_post = resolve_pit_metrics(
        target_date="2025-10-15",
        close_at_date=50.0,
        bars_le_date=bars,
        inputs=SymbolFundamentalInputs(financial_facts=[*base_facts, post_cover]),
    )
    assert pit_post.market_cap == pytest.approx(100.0e9, rel=1e-6)
    assert pit_post.mcap_source == "sec_facts"


def test_screener_prior_replay_cache_matches_uncached_and_invalidates_on_intervening_filing():
    """Prior-replay SEC bundle cache MUST match uncached PIT resolution & never leak new filings."""
    days = _trading_days(270, date(2024, 11, 1))
    as_of = days[-1]
    between_day = days[-3]  # Strictly inside (prior_as_of, as_of]

    bench_bars = _flat_spy(days)
    bars_a = _trend_bars(days, start_price=100.0, daily_growth=0.0022)
    bars_b = _trend_bars(days, start_price=120.0, daily_growth=0.0020)

    # STEADY: all 4 profitable quarters filed well before prior_as_of -> hits bundle cache cleanly.
    steady_q = [
        ("2024-10-01", "2024-12-31", "2025-02-01", 2.0e9, 1.2e9, 0.4e9, 0.5e9, 0.1e9, 1.0e9),
        ("2025-01-01", "2025-03-31", "2025-05-01", 2.0e9, 1.2e9, 0.4e9, 0.5e9, 0.1e9, 1.0e9),
        ("2025-04-01", "2025-06-30", "2025-08-01", 2.0e9, 1.2e9, 0.4e9, 0.5e9, 0.1e9, 1.0e9),
        ("2025-07-01", "2025-09-30", "2025-11-01", 2.0e9, 1.2e9, 0.4e9, 0.5e9, 0.1e9, 1.0e9),
    ]
    facts_steady = _make_full_sec_quarters("STEADY", steady_q)

    # FLIPCO: negative TTM net income on prior_as_of, then a Q4 filing on `between_day` flips TTM
    # net income positive -> cache MUST invalidate so prior_as_of stays excluded (zero lookahead!).
    flip_q = [
        ("2024-07-01", "2024-09-30", "2024-11-01", 2.0e9, 1.0e9, -1.0e9, 0.3e9, 0.05e9, 1.0e9),
        ("2024-10-01", "2024-12-31", "2025-02-01", 2.0e9, 1.0e9, 0.2e9, 0.3e9, 0.05e9, 1.0e9),
        ("2025-01-01", "2025-03-31", "2025-05-01", 2.0e9, 1.0e9, 0.2e9, 0.3e9, 0.05e9, 1.0e9),
        ("2025-04-01", "2025-06-30", "2025-08-01", 2.0e9, 1.0e9, 0.2e9, 0.3e9, 0.05e9, 1.0e9),
        ("2025-07-01", "2025-09-30", between_day, 2.0e9, 1.0e9, 0.5e9, 0.3e9, 0.05e9, 1.0e9),
    ]
    facts_flip = _make_full_sec_quarters("FLIPCO", flip_q)

    tags = {
        "STEADY": SymbolTags("XLK", (), "XLK", (), True, False, True, ("XLK",)),
        "FLIPCO": SymbolTags("XLK", (), "XLK", (), True, False, True, ("XLK",)),
    }
    params = replace(
        DEFAULT_PARAMS,
        require_positive_net_income=True,
        require_positive_ocf=True,
        min_market_cap=10_000_000_000.0,
        delta_lookback_sessions=5,
    )
    res = screen(
        symbols=("STEADY", "FLIPCO"),
        bars_by_symbol={"STEADY": bars_a, "FLIPCO": bars_b},
        benchmark_bars=bench_bars,
        tags_by_symbol=tags,
        strong_xl=("XLK",),
        strong_themes=(),
        earnings_by_symbol={},
        earnings_coverage=None,
        as_of=as_of,
        params=params,
        fundamentals_by_symbol={
            "STEADY": SymbolFundamentalInputs(financial_facts=facts_steady),
            "FLIPCO": SymbolFundamentalInputs(financial_facts=facts_flip),
        },
    )
    assert {c.symbol for c in res.candidates} == {"STEADY", "FLIPCO"}
    assert [e.symbol for e in res.weekly_delta.sustained_leaders] == ["STEADY"]
    assert [e.symbol for e in res.weekly_delta.new_weekly_entrants] == ["FLIPCO"]

    # Confirm narrow `include_balance=False, include_op_da=False` matches full bundle on key fields.
    full_b = facts_to_valuation_fundamentals(facts_steady, as_of=as_of)
    fast_b = facts_to_valuation_fundamentals(
        facts_steady, as_of=as_of, include_balance=False, include_op_da=False
    )
    assert fast_b.fundamentals["balance_quarter"] == []
    for k in ("date", "revenue", "grossProfit", "netIncome", "weightedAverageShsOutDil"):
        assert [r[k] for r in fast_b.fundamentals["income_quarter"]] == [
            r[k] for r in full_b.fundamentals["income_quarter"]
        ]
    for k in ("date", "operatingCashFlow", "freeCashFlow"):
        assert [r[k] for r in fast_b.fundamentals["cashflow_quarter"]] == [
            r[k] for r in full_b.fundamentals["cashflow_quarter"]
        ]
