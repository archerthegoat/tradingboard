"""Offline synthetic unit tests for `domain.constituent_tier` (`tier-v1`).

100% synthetic symbols and fixtures (zero real holdings, zero network, zero touches to real DB).
"""

from __future__ import annotations

import itertools
import math
from datetime import date, timedelta

import pytest

from app.domain import constituent_tier as ct
from app.domain import edgar_facts as ef
from app.domain import screener as scr
from app.domain.bars import Bar


def _trading_dates(n: int, start: str = "2024-01-02") -> list[str]:
    cur = date.fromisoformat(start)
    out: list[str] = []
    while len(out) < n:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        cur += timedelta(days=1)
    return out


def _make_bars(
    dates: list[str],
    closes: list[float],
    *,
    volume: float = 1_000_000.0,
) -> list[Bar]:
    return [Bar(d, c, c * 1.01, c * 0.99, c, volume) for d, c in zip(dates, closes, strict=True)]


def _make_spx_benchmarks(
    *,
    as_of: str = "2026-12-01",
    p25: float = 22.7e9,
    p75: float = 93.0e9,
    vol_p75: float = 46.0,
    vol_p90: float = 69.0,
    turn_p90: float = 0.02,
    status: ct.BenchmarkStatus = "ok",
) -> ct.SpxCrossSectionBenchmarks:
    return ct.SpxCrossSectionBenchmarks(
        as_of=as_of,
        status=status,
        spx_total=500,
        mcap_valid_count=480 if status == "ok" else 400,
        vol_valid_count=490 if status == "ok" else 400,
        turnover_valid_count=480 if status == "ok" else 400,
        mcap_coverage_ratio=0.96 if status == "ok" else 0.80,
        vol_coverage_ratio=0.98 if status == "ok" else 0.80,
        turnover_coverage_ratio=0.96 if status == "ok" else 0.80,
        spx_mcap_p25=p25 if status == "ok" else None,
        spx_mcap_p75=p75 if status == "ok" else None,
        spx_vol63_p75=vol_p75 if status == "ok" else None,
        spx_vol63_p90=vol_p90 if status == "ok" else None,
        spx_turnover20_p90=turn_p90 if status == "ok" else None,
    )


def _sec_4q_facts(
    symbol: str,
    *,
    rev_q: float = 2_000_000_000.0,
    ni_q: float = 300_000_000.0,
    opinc_q: float | None = 400_000_000.0,
    ocf_q: float | None = 500_000_000.0,
    capex_q: float | None = 100_000_000.0,
    shares: float = 100_000_000.0,
    cover_shares: float | None = None,
    form: str = "10-Q",
) -> list[ef.FinancialFact]:
    quarters = [
        ("2025-10-01", "2025-12-31", "2026-02-01", "0001-26-0001"),
        ("2026-01-01", "2026-03-31", "2026-05-01", "0001-26-0002"),
        ("2026-04-01", "2026-06-30", "2026-08-01", "0001-26-0003"),
        ("2026-07-01", "2026-09-30", "2026-11-01", "0001-26-0004"),
    ]
    out: list[ef.FinancialFact] = []
    for s, e, filed, accn in quarters:
        out.append(
            ef.FinancialFact(
                symbol, "0000000001", "us-gaap", "Revenues", s, e, rev_q, "USD", form, accn, filed
            )
        )
        out.append(
            ef.FinancialFact(
                symbol,
                "0000000001",
                "us-gaap",
                "NetIncomeLoss",
                s,
                e,
                ni_q,
                "USD",
                form,
                accn,
                filed,
            )
        )
        out.append(
            ef.FinancialFact(
                symbol,
                "0000000001",
                "us-gaap",
                "WeightedAverageNumberOfDilutedSharesOutstanding",
                s,
                e,
                shares,
                "shares",
                form,
                accn,
                filed,
            )
        )
        if opinc_q is not None:
            out.append(
                ef.FinancialFact(
                    symbol,
                    "0000000001",
                    "us-gaap",
                    "OperatingIncomeLoss",
                    s,
                    e,
                    opinc_q,
                    "USD",
                    form,
                    accn,
                    filed,
                )
            )
        if ocf_q is not None:
            out.append(
                ef.FinancialFact(
                    symbol,
                    "0000000001",
                    "us-gaap",
                    "NetCashProvidedByUsedInOperatingActivities",
                    s,
                    e,
                    ocf_q,
                    "USD",
                    form,
                    accn,
                    filed,
                )
            )
        if capex_q is not None:
            out.append(
                ef.FinancialFact(
                    symbol,
                    "0000000001",
                    "us-gaap",
                    "PaymentsToAcquirePropertyPlantAndEquipment",
                    s,
                    e,
                    capex_q,
                    "USD",
                    form,
                    accn,
                    filed,
                )
            )
    if cover_shares is not None:
        out.append(
            ef.FinancialFact(
                symbol,
                "0000000001",
                "dei",
                ef.COVER_PAGE_SHARES_CONCEPT,
                "",
                "2026-10-25",
                cover_shares,
                "shares",
                form,
                "0001-26-0004",
                "2026-11-01",
            )
        )
    return out


# --- 1. Kleene 3-valued logic & SIC financial branch ----------------------------------------


def test_kleene_3x3x3_truth_table_plus_revenue_clause():
    # Verify every combination of (NI, OpInc, FCF) in {pos, nonpos, None} with Rev healthy vs weak.
    states: list[tuple[float | None, ct.Tri]] = [
        (100.0, "false"),
        (-10.0, "true"),
        (None, "unknown"),
    ]
    for (ni, ni_t), (op, op_t), (fcf, fcf_t) in itertools.product(states, states, states):
        # Case A: healthy revenue (> 2% of MCap -> rev_weak = false)
        expected_healthy = ct.tri_and(ct.tri_or(ni_t, op_t), fcf_t)
        actual_healthy = ct.evaluate_fund_weak(
            ni_ttm=ni,
            opinc_ttm=op,
            fcf_ttm=fcf,
            rev_ttm=5e9,
            mcap20d=50e9,
            is_financial=False,
        )
        assert actual_healthy == expected_healthy

        # Case B: weak revenue (<= 2% of MCap -> rev_weak = true) MUST always yield true
        actual_weak_rev = ct.evaluate_fund_weak(
            ni_ttm=ni,
            opinc_ttm=op,
            fcf_ttm=fcf,
            rev_ttm=0.5e9,
            mcap20d=50e9,
            is_financial=False,
        )
        assert actual_weak_rev == "true"

        # Case C: missing revenue (rev_weak = unknown)
        expected_no_rev = ct.tri_or(expected_healthy, "unknown")
        actual_no_rev = ct.evaluate_fund_weak(
            ni_ttm=ni,
            opinc_ttm=op,
            fcf_ttm=fcf,
            rev_ttm=None,
            mcap20d=50e9,
            is_financial=False,
        )
        assert actual_no_rev == expected_no_rev


def test_financial_sic_branch_vs_nonfinancial_strict_kleene():
    bm = _make_spx_benchmarks()
    # Synthetic profitable bank (SIC 6021) omits OpInc and CapEx/FCF.
    bank = ct.ConstituentMetrics(
        symbol="STOCK_BANK_L",
        as_of="2026-12-01",
        mcap20d=200e9,
        adv20=800e6,
        turnover20=0.004,
        vol63_pct=28.0,
        ttm_revenue=60e9,
        ttm_net_income=15e9,
        ttm_operating_income=None,
        ttm_fcf=None,
        sic=6021,
        is_financial=True,
        fundamentals_status="sec_10kq",
    )
    res_bank = ct.classify_constituent(bank, bm)
    assert res_bank.tier == "leader"
    assert res_bank.fundamentals_method == "financial_ni"
    assert res_bank.fund_weak is False
    assert res_bank.confidence == "high"
    assert "data_lag_or_unknown" not in res_bank.flags

    # Bank omitting Revenues still evaluates NI_TTM <= 0 cleanly.
    bank_no_rev = ct.ConstituentMetrics(
        symbol="STOCK_BANK_NOREV",
        as_of="2026-12-01",
        mcap20d=200e9,
        adv20=800e6,
        turnover20=0.004,
        vol63_pct=28.0,
        ttm_revenue=None,
        ttm_net_income=12e9,
        ttm_operating_income=None,
        ttm_fcf=None,
        sic=6022,
        is_financial=True,
        fundamentals_status="sec_10kq",
    )
    assert ct.classify_constituent(bank_no_rev, bm).tier == "leader"

    # Unprofitable high-vol bank -> speculative.
    weak_bank = ct.ConstituentMetrics(
        symbol="STOCK_BANK_WEAK",
        as_of="2026-12-01",
        mcap20d=12e9,
        adv20=200e6,
        turnover20=0.016,
        vol63_pct=75.0,
        ttm_revenue=3e9,
        ttm_net_income=-500e6,
        ttm_operating_income=None,
        ttm_fcf=None,
        sic=6021,
        is_financial=True,
        fundamentals_status="sec_10kq",
    )
    assert ct.classify_constituent(weak_bank, bm).tier == "speculative"

    # REIT (SIC 6798) attaches explicit `reit_ni_caveat`.
    reit = ct.ConstituentMetrics(
        symbol="STOCK_REIT_M",
        as_of="2026-12-01",
        mcap20d=45e9,
        adv20=250e6,
        turnover20=0.005,
        vol63_pct=24.0,
        ttm_revenue=6e9,
        ttm_net_income=2e9,
        sic=6798,
        is_financial=True,
        is_reit=True,
        fundamentals_status="sec_10kq",
    )
    res_reit = ct.classify_constituent(reit, bm)
    assert res_reit.tier == "core_mid"
    assert "reit_ni_caveat" in res_reit.flags

    # Non-financial with NI > 0 but BOTH OpInc and FCF missing MUST NOT fall back to NI-only:
    # Kleene returns unknown -> market fallback Spec_mkt.
    nonfin_sparse = ct.ConstituentMetrics(
        symbol="STOCK_NONFIN_SPARSE",
        as_of="2026-12-01",
        mcap20d=150e9,
        adv20=4.5e9,
        turnover20=0.03,  # >= SPX_P90 (0.02)
        vol63_pct=75.0,  # >= SPX_P90 (69)
        ttm_revenue=20e9,
        ttm_net_income=1e9,
        ttm_operating_income=None,
        ttm_fcf=None,
        sic=3674,
        is_financial=False,
        fundamentals_status="sec_10kq",
    )
    res_sparse = ct.classify_constituent(nonfin_sparse, bm)
    assert res_sparse.fundamentals_method == "market_fallback"
    assert res_sparse.tier == "speculative"
    assert "data_lag_or_unknown" in res_sparse.flags


# --- 2. Proposal synthetic archetypes -------------------------------------------------------


def test_proposal_synthetic_archetypes():
    bm = _make_spx_benchmarks()

    # STOCK_MEGA_VOL ($700B profitable + HighVol -> leader⚡, NEVER downgraded)
    mega_vol = ct.classify_constituent(
        ct.ConstituentMetrics(
            symbol="STOCK_MEGA_VOL",
            as_of="2026-12-01",
            mcap20d=700e9,
            adv20=15e9,
            turnover20=0.021,
            vol63_pct=78.0,
            ttm_revenue=120e9,
            ttm_net_income=50e9,
            ttm_operating_income=60e9,
            ttm_fcf=45e9,
            fundamentals_status="sec_10kq",
        ),
        bm,
    )
    assert mega_vol.tier == "leader"
    assert mega_vol.scale == "L"
    assert "high_vol" in mega_vol.flags

    # STOCK_CORE_LEADER ($200B steady profitable -> leader)
    core_leader = ct.classify_constituent(
        ct.ConstituentMetrics(
            symbol="STOCK_CORE_LEADER",
            as_of="2026-12-01",
            mcap20d=200e9,
            adv20=2e9,
            turnover20=0.01,
            vol63_pct=25.0,
            ttm_revenue=80e9,
            ttm_net_income=20e9,
            ttm_operating_income=24e9,
            ttm_fcf=18e9,
            fundamentals_status="sec_10kq",
        ),
        bm,
    )
    assert core_leader.tier == "leader"
    assert core_leader.scale == "L"
    assert core_leader.flags == ()

    # STOCK_GROWTH_MID ($40B profitable mid-cap -> core_mid)
    growth_mid = ct.classify_constituent(
        ct.ConstituentMetrics(
            symbol="STOCK_GROWTH_MID",
            as_of="2026-12-01",
            mcap20d=40e9,
            adv20=400e6,
            turnover20=0.01,
            vol63_pct=42.0,
            ttm_revenue=8e9,
            ttm_net_income=1.2e9,
            ttm_operating_income=1.5e9,
            ttm_fcf=1.0e9,
            fundamentals_status="sec_10kq",
        ),
        bm,
    )
    assert growth_mid.tier == "core_mid"
    assert growth_mid.scale == "M"
    assert growth_mid.flags == ()

    # STOCK_HYPE_LARGE ($30B unprofitable + neg FCF + HighVol -> speculative 🔥·M)
    hype_large = ct.classify_constituent(
        ct.ConstituentMetrics(
            symbol="STOCK_HYPE_LARGE",
            as_of="2026-12-01",
            mcap20d=30e9,
            adv20=1.2e9,
            turnover20=0.04,
            vol63_pct=85.0,
            ttm_revenue=2e9,
            ttm_net_income=-800e6,
            ttm_operating_income=-600e6,
            ttm_fcf=-1.1e9,
            fundamentals_status="sec_10kq",
        ),
        bm,
    )
    assert hype_large.tier == "speculative"
    assert hype_large.scale == "M"

    # STOCK_SPEC_MICRO ($3B pre-revenue + HighVol -> speculative 🔥·u)
    spec_micro = ct.classify_constituent(
        ct.ConstituentMetrics(
            symbol="STOCK_SPEC_MICRO",
            as_of="2026-12-01",
            mcap20d=3e9,
            adv20=150e6,
            turnover20=0.05,
            vol63_pct=110.0,
            ttm_revenue=20e6,  # <= 0.02 * 3B = 60M
            ttm_net_income=-200e6,
            ttm_operating_income=-180e6,
            ttm_fcf=-210e6,
            fundamentals_status="sec_10kq",
        ),
        bm,
    )
    assert spec_micro.tier == "speculative"
    assert spec_micro.scale == "u"
    assert spec_micro.base_scale == "S"
    assert spec_micro.is_micro is True

    # STOCK_DISTRESS_L ($250B loss + neg FCF + LowVol -> core_mid ◐)
    distress_l = ct.classify_constituent(
        ct.ConstituentMetrics(
            symbol="STOCK_DISTRESS_L",
            as_of="2026-12-01",
            mcap20d=250e9,
            adv20=1.5e9,
            turnover20=0.006,
            vol63_pct=35.0,
            ttm_revenue=50e9,
            ttm_net_income=-3e9,
            ttm_operating_income=-2e9,
            ttm_fcf=-4e9,
            fundamentals_status="sec_10kq",
        ),
        bm,
    )
    assert distress_l.tier == "core_mid"
    assert distress_l.scale == "L"
    assert distress_l.flags == ("fund_weak_low_vol",)

    # STOCK_ADR_LEADER (Scale L, unknown SEC, low turnover, even with HighVol -> leader⚡ⓘ)
    adr_leader = ct.classify_constituent(
        ct.ConstituentMetrics(
            symbol="STOCK_ADR_LEADER",
            as_of="2026-12-01",
            mcap20d=350e9,
            adv20=1.4e9,
            turnover20=0.004,  # < SPX_P90
            vol63_pct=72.0,  # HighVol
            fundamentals_status="unknown",
        ),
        bm,
    )
    assert adr_leader.tier == "leader"
    assert adr_leader.scale == "L"
    assert adr_leader.confidence == "low"
    assert adr_leader.fundamentals_method == "market_fallback"
    assert set(adr_leader.flags) == {"data_lag_or_unknown", "high_vol"}


# --- 3. Hysteresis monotonicity, fold invariance & SPX coverage gate ------------------------


def test_scale_hysteresis_invariant_and_direct_l_to_s_transition():
    # Degenerate compressed SPX distribution where 0.8 * P75 < M_in: clamping must preserve order.
    compressed_bm = _make_spx_benchmarks(p25=25e9, p75=28e9)
    th = ct.resolve_scale_thresholds(compressed_bm)
    assert th is not None
    assert th.l_in >= th.l_out >= th.m_in > th.m_out

    bm = _make_spx_benchmarks(p25=25e9, p75=100e9)
    th2 = ct.resolve_scale_thresholds(bm)
    assert th2 is not None
    assert th2.l_in == pytest.approx(100e9)
    assert th2.l_out == pytest.approx(80e9)
    assert th2.m_in == pytest.approx(25e9)
    assert th2.m_out == pytest.approx(20e9)

    def _m(mcap: float, vol: float = 30.0) -> ct.ConstituentMetrics:
        return ct.ConstituentMetrics(
            symbol="STOCK_HYST",
            as_of="2026-12-01",
            mcap20d=mcap,
            adv20=200e6,
            turnover20=200e6 / mcap,
            vol63_pct=vol,
            ttm_revenue=max(mcap * 0.2, 1e9),
            ttm_net_income=1e9,
            ttm_operating_income=1.2e9,
            ttm_fcf=1e9,
            fundamentals_status="sec_10kq",
        )

    # Cold start at $85B is M; with prior L it holds L (>= 80B).
    assert ct.classify_constituent(_m(85e9), bm, prior=None).scale == "M"
    assert ct.classify_constituent(_m(85e9), bm, prior=ct.PriorTierState("L", False)).scale == "L"

    # Prior L dropping to $22B (< L_out and < M_in, but >= M_out=20B) gets M's buffer.
    assert ct.classify_constituent(_m(22e9), bm, prior=ct.PriorTierState("L", False)).scale == "M"

    # Prior L crashing straight to $15B (< M_out=20B) drops directly to S in one step.
    res_crash = ct.classify_constituent(_m(15e9), bm, prior=ct.PriorTierState("L", False))
    assert res_crash.base_scale == "S"
    assert res_crash.scale == "S"
    assert res_crash.is_micro is False

    # Stateless micro sub-band `u`: dropping below $5.8B toggles `u` with zero hysteresis.
    res_micro = ct.classify_constituent(_m(5.0e9), bm, prior=ct.PriorTierState("S", False))
    assert res_micro.base_scale == "S"
    assert res_micro.scale == "u"
    assert res_micro.is_micro is True

    # HighVol hysteresis: 55% is False on cold start (< 69%), True if previously HighVol (>= 46%).
    assert ct.classify_constituent(_m(50e9, vol=55.0), bm, prior=None).high_vol is False
    assert (
        ct.classify_constituent(_m(50e9, vol=55.0), bm, prior=ct.PriorTierState("M", True)).high_vol
        is True
    )
    assert (
        ct.classify_constituent(_m(50e9, vol=44.0), bm, prior=ct.PriorTierState("M", True)).high_vol
        is False
    )


def test_monthly_replay_fold_start_convergence_and_churn():
    spx_syms = [f"SPX_{i:02d}" for i in range(20)]
    rebalance_dates = [f"2026-{m:02d}-01" for m in range(1, 13)]

    metrics_by_date: dict[str, dict[str, ct.ConstituentMetrics]] = {}
    for m_idx, rdate in enumerate(rebalance_dates):
        day_map: dict[str, ct.ConstituentMetrics] = {}
        for i, sym in enumerate(spx_syms):
            # Spread MCaps from $15B to $205B; symbol 10 crosses cleanly above L_in at month 6.
            base_mcap = (15.0 + i * 10.0) * 1e9
            if sym == "SPX_10" and m_idx >= 5:
                base_mcap = 180e9
            day_map[sym] = ct.ConstituentMetrics(
                symbol=sym,
                as_of=rdate,
                mcap20d=base_mcap,
                adv20=300e6,
                turnover20=300e6 / base_mcap,
                vol63_pct=20.0 + i * 2.5,
                ttm_revenue=base_mcap * 0.25,
                ttm_net_income=base_mcap * 0.03,
                ttm_operating_income=base_mcap * 0.04,
                ttm_fcf=base_mcap * 0.03,
                fundamentals_status="sec_10kq",
            )
        metrics_by_date[rdate] = day_map

    full_replay = ct.replay_monthly_tiers(rebalance_dates, metrics_by_date, spx_syms)
    late_replay = ct.replay_monthly_tiers(rebalance_dates[3:], metrics_by_date, spx_syms)

    # Different start dates converge to the exact same final tiers at 2026-12-01.
    final_full = {k: (v.tier, v.scale) for k, v in full_replay.steps[-1].results.items()}
    final_late = {k: (v.tier, v.scale) for k, v in late_replay.steps[-1].results.items()}
    assert final_full == final_late
    assert full_replay.mean_tier_churn_rate is not None
    assert full_replay.mean_tier_churn_rate < 0.10


def test_spx_coverage_gate_90pct_and_r7_quantile():
    # R-7 linear quantile check on fixed values [10, 20, 30, 40, 50]
    assert ct.quantile_linear([50.0, 10.0, 40.0, 20.0, 30.0], 0.25) == pytest.approx(20.0)
    assert ct.quantile_linear([50.0, 10.0, 40.0, 20.0, 30.0], 0.75) == pytest.approx(40.0)
    assert ct.quantile_linear([10.0, 20.0, 30.0, 40.0], 0.25) == pytest.approx(17.5)

    spx_syms = [f"S_{i:03d}" for i in range(100)]

    def _build_map(valid_n: int) -> dict[str, ct.ConstituentMetrics]:
        out: dict[str, ct.ConstituentMetrics] = {}
        for i, sym in enumerate(spx_syms):
            if i < valid_n:
                out[sym] = ct.ConstituentMetrics(
                    symbol=sym,
                    as_of="2026-12-01",
                    mcap20d=(10.0 + i) * 1e9,
                    adv20=100e6,
                    turnover20=0.005 + i * 0.0001,
                    vol63_pct=20.0 + i * 0.5,
                )
            else:
                out[sym] = ct.ConstituentMetrics(
                    symbol=sym,
                    as_of="2026-12-01",
                    mcap20d=None,
                    adv20=100e6,
                    turnover20=None,
                    vol63_pct=25.0,
                )
        return out

    bm_89 = ct.compute_spx_benchmarks(_build_map(89), spx_syms, as_of="2026-12-01")
    assert bm_89.status == "insufficient_universe"
    assert bm_89.spx_mcap_p75 is None

    bm_90 = ct.compute_spx_benchmarks(_build_map(90), spx_syms, as_of="2026-12-01")
    assert bm_90.status == "ok"
    assert bm_90.spx_mcap_p25 is not None and bm_90.spx_mcap_p75 is not None


# --- 4. Theme anchors (`中军`) --------------------------------------------------------------


def test_theme_anchors_neutral_for_frontier_speculative_basket():
    bm = _make_spx_benchmarks()
    # 5-stock frontier theme where every member is speculative (institutional_eligible empty).
    specs = [
        ("STOCK_FRONTIER_ANCHOR", 8e9, 450e6),
        ("STOCK_FRONTIER_B", 5e9, 300e6),
        ("STOCK_FRONTIER_C", 4e9, 120e6),
        ("STOCK_FRONTIER_D", 2e9, 80e6),  # < $100M ADV20 -> ineligible
        ("STOCK_FRONTIER_E", 1.5e9, 40e6),
    ]
    raw_results = [
        ct.classify_constituent(
            ct.ConstituentMetrics(
                symbol=sym,
                as_of="2026-12-01",
                mcap20d=mcap,
                adv20=adv,
                turnover20=adv / mcap,
                vol63_pct=110.0,
                ttm_revenue=mcap * 0.005,
                ttm_net_income=-100e6,
                ttm_operating_income=-90e6,
                ttm_fcf=-120e6,
                fundamentals_status="sec_10kq",
            ),
            bm,
        )
        for sym, mcap, adv in specs
    ]
    assert all(r.tier == "speculative" for r in raw_results)
    anchored = ct.assign_theme_anchors(raw_results)
    # Frontier fallback selects ONLY top 1 liquid member as frontier_elastic (NOT is_theme_anchor).
    assert anchored["STOCK_FRONTIER_ANCHOR"].is_theme_anchor is False
    assert anchored["STOCK_FRONTIER_ANCHOR"].anchor_kind == "frontier_elastic"
    for sym in ("STOCK_FRONTIER_B", "STOCK_FRONTIER_C", "STOCK_FRONTIER_D", "STOCK_FRONTIER_E"):
        assert anchored[sym].is_theme_anchor is False
        assert anchored[sym].anchor_kind is None

    # Small all-speculative basket (N <= 4) also surfaces only top 1 frontier_elastic.
    small_anchored = ct.assign_theme_anchors(raw_results[:3])
    assert sum(r.is_theme_anchor for r in small_anchored.values()) == 0
    assert [s for s, r in small_anchored.items() if r.anchor_kind == "frontier_elastic"] == [
        "STOCK_FRONTIER_ANCHOR"
    ]


def test_theme_anchors_caps_relative_floor_and_institutional_priority():
    bm = _make_spx_benchmarks()

    def _inst_res(
        sym: str,
        mcap: float,
        adv: float,
        *,
        weak: bool = False,
        vol: float = 28.0,
    ) -> ct.ConstituentTierResult:
        return ct.classify_constituent(
            ct.ConstituentMetrics(
                symbol=sym,
                as_of="2026-12-01",
                mcap20d=mcap,
                adv20=adv,
                turnover20=adv / mcap,
                vol63_pct=vol,
                ttm_revenue=mcap * (0.005 if weak else 0.2),
                ttm_net_income=(-100e6 if weak else mcap * 0.03),
                ttm_operating_income=(-90e6 if weak else mcap * 0.04),
                ttm_fcf=(-120e6 if weak else mcap * 0.03),
                fundamentals_status="sec_10kq",
            ),
            bm,
        )

    # 6-stock theme (len <= 6) MUST cap institutional anchors at 1 (even with 2 strong leaders).
    six_members = [
        _inst_res("STOCK_A", 200e9, 1_500e6),
        _inst_res("STOCK_B", 180e9, 1_400e6),
        _inst_res("STOCK_C", 120e9, 900e6),
        _inst_res("STOCK_D", 60e9, 500e6),
        _inst_res("STOCK_E", 40e9, 300e6),
        _inst_res("STOCK_F", 30e9, 200e6),
    ]
    res_six = ct.assign_theme_anchors(six_members)
    assert [s for s, r in res_six.items() if r.is_theme_anchor] == ["STOCK_A"]
    assert res_six["STOCK_A"].anchor_kind == "institutional"
    assert res_six["STOCK_B"].anchor_kind is None

    # 7-stock theme (len > 6) allows up to 2 institutional anchors meeting relative floor.
    seven_members = [
        *six_members,
        _inst_res("STOCK_G", 25e9, 150e6),
    ]
    res_seven = ct.assign_theme_anchors(seven_members)
    assert [s for s, r in res_seven.items() if r.is_theme_anchor] == ["STOCK_A", "STOCK_B"]
    assert all(res_seven[s].anchor_kind == "institutional" for s in ("STOCK_A", "STOCK_B"))

    # Relative materiality floor blocks #2 member when mcap < 0.25*max or adv < 0.15*max,
    # and excludes fund_weak=True / speculative members without triggering frontier fallback.
    skewed_seven = [
        _inst_res("STOCK_GIANT", 400e9, 2_000e6),
        _inst_res("STOCK_SPEC_BIG", 350e9, 3_000e6, weak=True, vol=90.0),  # speculative
        _inst_res("STOCK_WEAK_LV", 300e9, 1_800e6, weak=True, vol=30.0),  # fund_weak_low_vol
        _inst_res("STOCK_SMALL_CAP", 90e9, 1_000e6),  # < 0.25 * 400B = 100B
        _inst_res("STOCK_LOW_ADV", 200e9, 250e6),  # < 0.15 * 2000M = 300M
        _inst_res("STOCK_TINY_1", 15e9, 120e6),
        _inst_res("STOCK_TINY_2", 12e9, 110e6),
    ]
    res_skew = ct.assign_theme_anchors(skewed_seven)
    assert [s for s, r in res_skew.items() if r.is_theme_anchor] == ["STOCK_GIANT"]
    assert res_skew["STOCK_GIANT"].anchor_kind == "institutional"
    for sym in (
        "STOCK_SPEC_BIG",
        "STOCK_WEAK_LV",
        "STOCK_SMALL_CAP",
        "STOCK_LOW_ADV",
        "STOCK_TINY_1",
        "STOCK_TINY_2",
    ):
        assert res_skew[sym].is_theme_anchor is False
        assert res_skew[sym].anchor_kind is None


# --- 5. Extraction, truncation invariance, 20-F lag, operatingIncome & ADR ratio ------------


def test_extract_constituent_metrics_pit_truncation_operating_income_and_20f():
    dates = _trading_dates(90, start="2026-08-03")
    cutoff = dates[79]  # 80 bars <= cutoff, 10 future bars after cutoff
    closes = [100.0 * math.exp(0.001 * i) for i in range(90)]
    bars_pit = _make_bars(dates[:80], closes[:80], volume=2_000_000.0)
    bars_full = _make_bars(dates, closes[:80] + [999.0] * 10, volume=2_000_000.0)

    facts_pit = _sec_4q_facts("STOCK_CORE", cover_shares=1_000_000_000.0)
    # Append future restatement/filing strictly after `cutoff`
    future_filed = dates[-1]
    facts_full = [
        *facts_pit,
        ef.FinancialFact(
            "STOCK_CORE",
            "0000000001",
            "us-gaap",
            "NetIncomeLoss",
            "2026-07-01",
            "2026-09-30",
            -999_000_000_000.0,
            "USD",
            "10-Q/A",
            "0001-26-9999",
            future_filed,
        ),
    ]

    m_pit = ct.extract_constituent_metrics(
        "STOCK_CORE",
        bars_pit,
        as_of=cutoff,
        inputs=scr.SymbolFundamentalInputs(financial_facts=facts_pit),
    )
    m_full = ct.extract_constituent_metrics(
        "STOCK_CORE",
        bars_full,
        as_of=cutoff,
        inputs=scr.SymbolFundamentalInputs(financial_facts=facts_full),
    )
    assert m_pit == m_full
    assert m_pit.shares_source == "cover_page"
    assert m_pit.ttm_operating_income == pytest.approx(1_600_000_000.0)
    assert m_pit.ttm_fcf == pytest.approx(1_600_000_000.0)
    assert m_pit.fundamentals_status == "sec_10kq"

    # Verify `edgar_facts` additive operatingIncome export (`include_op_da=False` -> None)
    bundle_no_op = ef.facts_to_valuation_fundamentals(
        facts_pit, as_of=cutoff, include_balance=False, include_op_da=False
    )
    assert bundle_no_op.fundamentals["income_quarter"][-1]["operatingIncome"] is None

    # ADR ordinary shares divided by ADR ratio (e.g. 5 ordinary shares per ADR)
    m_adr = ct.extract_constituent_metrics(
        "STOCK_ADR_LEADER",
        bars_pit,
        as_of=cutoff,
        explicit_shares=5_000_000_000.0,
        adr_ratio=5.0,
    )
    expected_mcap = (math.fsum(closes[60:80]) / 20.0) * 1_000_000_000.0
    assert m_adr.mcap20d == pytest.approx(expected_mcap, rel=1e-9)
    assert m_adr.fundamentals_status == "unknown"

    # Fresh 20-F annual filing -> `foreign_lag`; stale 20-F (> 548d) -> `unknown`
    facts_20f = [
        ef.FinancialFact(
            "STOCK_20F",
            "0000000002",
            "ifrs-full",
            "Revenues",
            "2025-01-01",
            "2025-12-31",
            50e9,
            "USD",
            "20-F",
            "0002-26-0001",
            "2026-04-01",
        ),
        ef.FinancialFact(
            "STOCK_20F",
            "0000000002",
            "ifrs-full",
            "NetIncomeLoss",
            "2025-01-01",
            "2025-12-31",
            10e9,
            "USD",
            "20-F",
            "0002-26-0001",
            "2026-04-01",
        ),
        ef.FinancialFact(
            "STOCK_20F",
            "0000000002",
            "ifrs-full",
            "OperatingIncomeLoss",
            "2025-01-01",
            "2025-12-31",
            12e9,
            "USD",
            "20-F",
            "0002-26-0001",
            "2026-04-01",
        ),
        ef.FinancialFact(
            "STOCK_20F",
            "0000000002",
            "ifrs-full",
            "NetCashProvidedByUsedInOperatingActivities",
            "2025-01-01",
            "2025-12-31",
            14e9,
            "USD",
            "20-F",
            "0002-26-0001",
            "2026-04-01",
        ),
        ef.FinancialFact(
            "STOCK_20F",
            "0000000002",
            "ifrs-full",
            "PaymentsToAcquirePropertyPlantAndEquipment",
            "2025-01-01",
            "2025-12-31",
            4e9,
            "USD",
            "20-F",
            "0002-26-0001",
            "2026-04-01",
        ),
    ]
    m_20f = ct.extract_constituent_metrics(
        "STOCK_20F",
        bars_pit,
        as_of=cutoff,
        inputs=scr.SymbolFundamentalInputs(financial_facts=facts_20f),
        explicit_shares=2_000_000_000.0,
    )
    assert m_20f.fundamentals_status == "foreign_lag"
    assert m_20f.ttm_fcf == pytest.approx(10e9)

    facts_20f_stale = [
        ef.FinancialFact(
            "STOCK_20F_OLD",
            "0000000003",
            "ifrs-full",
            "Revenues",
            "2023-01-01",
            "2023-12-31",
            50e9,
            "USD",
            "20-F",
            "0003-24-0001",
            "2024-04-01",
        ),
    ]
    m_20f_stale = ct.extract_constituent_metrics(
        "STOCK_20F_OLD",
        bars_pit,
        as_of=cutoff,
        inputs=scr.SymbolFundamentalInputs(financial_facts=facts_20f_stale),
        explicit_shares=2_000_000_000.0,
    )
    assert m_20f_stale.fundamentals_status == "unknown"


def test_split_basis_alignment_first_trading_days_and_missing_turnover_fail_closed():
    # Verify 10:1 forward split restatement recovers true historical market cap `(P/10) * (S*10)`.
    dates = _trading_dates(90, start="2024-01-02")
    cutoff = dates[79]  # Pre-split date (~April 2024)
    # Bars are retroactively split-adjusted by 1/10 ($100 post-split == $1000 pre-split)
    bars = _make_bars(dates[:80], [100.0] * 80, volume=10_000_000.0)
    pre_split_facts = [
        # Original Q1 2024 filing (filed before cutoff): 1B pre-split shares, $10 EPS
        ef.FinancialFact(
            "STOCK_SPLIT",
            "0000000009",
            "us-gaap",
            "Revenues",
            "2024-01-01",
            "2024-03-31",
            20e9,
            "USD",
            "10-Q",
            "acc-1",
            "2024-04-10",
        ),
        ef.FinancialFact(
            "STOCK_SPLIT",
            "0000000009",
            "us-gaap",
            "NetIncomeLoss",
            "2024-01-01",
            "2024-03-31",
            10e9,
            "USD",
            "10-Q",
            "acc-1",
            "2024-04-10",
        ),
        ef.FinancialFact(
            "STOCK_SPLIT",
            "0000000009",
            "us-gaap",
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            "2024-01-01",
            "2024-03-31",
            1e9,
            "shares",
            "10-Q",
            "acc-1",
            "2024-04-10",
        ),
        ef.FinancialFact(
            "STOCK_SPLIT",
            "0000000009",
            "us-gaap",
            "EarningsPerShareDiluted",
            "2024-01-01",
            "2024-03-31",
            10.0,
            "USD/shares",
            "10-Q",
            "acc-1",
            "2024-04-10",
        ),
        # Comparative restatement filed a year later (post 10:1 split): 10B shares, $1.00 EPS
        ef.FinancialFact(
            "STOCK_SPLIT",
            "0000000009",
            "us-gaap",
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            "2024-01-01",
            "2024-03-31",
            10e9,
            "shares",
            "10-Q",
            "acc-2",
            "2025-04-10",
        ),
        ef.FinancialFact(
            "STOCK_SPLIT",
            "0000000009",
            "us-gaap",
            "EarningsPerShareDiluted",
            "2024-01-01",
            "2024-03-31",
            1.0,
            "USD/shares",
            "10-Q",
            "acc-2",
            "2025-04-10",
        ),
    ]
    m_split = ct.extract_constituent_metrics(
        "STOCK_SPLIT",
        bars,
        as_of=cutoff,
        inputs=scr.SymbolFundamentalInputs(financial_facts=pre_split_facts),
    )
    # $100 split-adjusted close * (1B * 10 split-basis shares) == $1T true historical market cap!
    assert m_split.mcap20d == pytest.approx(1_000_000_000_000.0, rel=1e-6)

    # First trading days by month
    assert ct.first_trading_days_by_month(
        ["2026-01-05", "2026-01-02", "2026-02-02", "2026-02-10", "2026-03-02"]
    ) == ("2026-01-02", "2026-02-02", "2026-03-02")

    # Missing turnover with unknown fundamentals -> fail-closed `tier == "unknown"`
    bm = _make_spx_benchmarks()
    res_no_turn = ct.classify_constituent(
        ct.ConstituentMetrics(
            symbol="STOCK_NO_VOL",
            as_of="2026-12-01",
            mcap20d=200e9,
            adv20=None,
            turnover20=None,
            vol63_pct=30.0,
            fundamentals_status="unknown",
        ),
        bm,
    )
    assert res_no_turn.tier == "unknown"
    assert res_no_turn.scale == "L"
    assert "data_lag_or_unknown" in res_no_turn.flags


def test_bar_freshness_gate_dedup_replay_state_carry_and_tier_pit_concepts():
    # A3: Stale/delisted bars from 2020 must fail closed when evaluated at 2026-12-01.
    old_dates = _trading_dates(80, start="2020-01-02")
    old_bars = _make_bars(old_dates, [100.0] * 80, volume=1_000_000.0)
    assert ct.compute_mcap20d(old_bars, 500_000_000.0, as_of="2026-12-01") is None
    assert ct.compute_adv20(old_bars, as_of="2026-12-01") is None
    m_stale = ct.extract_constituent_metrics(
        "STOCK_DELISTED",
        old_bars,
        as_of="2026-12-01",
        explicit_shares=500_000_000.0,
    )
    assert m_stale.mcap20d is None
    assert m_stale.adv20 is None
    assert m_stale.vol63_pct is None
    assert m_stale.note == "stale_bars"

    # N5: Duplicate bar dates must be deduplicated so they never shrink the 20-day window.
    short_dates = _trading_dates(19, start="2026-11-02")
    dup_bars = _make_bars(short_dates, [100.0] * 19) + [
        Bar(short_dates[-1], 100.0, 101.0, 99.0, 100.0, 1_000_000.0)
    ]
    assert ct.compute_mcap20d(dup_bars, 100_000_000.0, as_of=short_dates[-1]) is None

    # Hydrogen Nit 1: bool values rejected by `_tri_le_zero` & `evaluate_fund_weak`
    assert (
        ct.evaluate_fund_weak(
            ni_ttm=True,  # type: ignore[arg-type]
            opinc_ttm=True,  # type: ignore[arg-type]
            fcf_ttm=True,  # type: ignore[arg-type]
            rev_ttm=10e9,
            mcap20d=float("nan"),
        )
        == "unknown"
    )

    # M4: Missing symbol in one month carries prior hysteresis state forward (no cold reset),
    # and a non-ok month resets consecutive churn comparison (`tier_churn_rate is None`).
    spx_syms = [f"SPX_{i:02d}" for i in range(10)]

    def _day_metrics(
        as_of: str, s9_mcap: float, drop_s9: bool = False
    ) -> dict[str, ct.ConstituentMetrics]:
        out: dict[str, ct.ConstituentMetrics] = {}
        for i, sym in enumerate(spx_syms):
            if drop_s9 and sym == "SPX_09":
                continue
            mcap = s9_mcap if sym == "SPX_09" else (20.0 + i * 12.0) * 1e9
            out[sym] = ct.ConstituentMetrics(
                symbol=sym,
                as_of=as_of,
                mcap20d=mcap,
                adv20=200e6,
                turnover20=200e6 / mcap,
                vol63_pct=25.0 + i * 2.0,
                ttm_revenue=mcap * 0.25,
                ttm_net_income=mcap * 0.03,
                ttm_operating_income=mcap * 0.04,
                ttm_fcf=mcap * 0.03,
                fundamentals_status="sec_10kq",
            )
        return out

    # SPX_09 starts at $150B (L, since P75 ~$105B), is absent in month 2 (still 9/10=90% ok),
    # and returns in month 3 at $92B (below P75 ~$105B, above 0.8*P75 ~$84B -> must hold L!).
    replay = ct.replay_monthly_tiers(
        ["2026-01-02", "2026-02-02", "2026-03-02"],
        {
            "2026-01-02": _day_metrics("2026-01-02", 150e9),
            "2026-02-02": _day_metrics("2026-02-02", 150e9, drop_s9=True),
            "2026-03-02": _day_metrics("2026-03-02", 92e9),
        },
        spx_syms,
    )
    assert replay.steps[0].results["SPX_09"].scale == "L"
    assert replay.steps[2].results["SPX_09"].scale == "L"

    # M6: `TIER_PIT_CONCEPTS` must be lossless for `extract_constituent_metrics`
    dates = _trading_dates(80, start="2026-08-03")
    bars = _make_bars(dates, [100.0] * 80, volume=1_000_000.0)
    full_facts = _sec_4q_facts("STOCK_CONCEPT", cover_shares=500_000_000.0)
    narrowed_facts = [f for f in full_facts if f.concept in ef.TIER_PIT_CONCEPTS]
    assert len(narrowed_facts) == len(full_facts)
    m_full = ct.extract_constituent_metrics(
        "STOCK_CONCEPT",
        bars,
        as_of=dates[-1],
        inputs=scr.SymbolFundamentalInputs(financial_facts=full_facts),
    )
    m_narrow = ct.extract_constituent_metrics(
        "STOCK_CONCEPT",
        bars,
        as_of=dates[-1],
        inputs=scr.SymbolFundamentalInputs(financial_facts=narrowed_facts),
    )
    assert m_full == m_narrow
    assert "OperatingIncomeLoss" in ef.TIER_PIT_CONCEPTS
