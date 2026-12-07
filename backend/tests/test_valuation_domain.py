"""Deterministic unit tests for stateless valuation v2.0 domain engine (zero I/O)."""

from datetime import date, timedelta

import pytest

from app.domain import valuation as v
from app.domain.bars import Bar


def _days(count: int, start: date = date(2020, 1, 2)) -> list[str]:
    out: list[str] = []
    cur = start
    while len(out) < count:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        cur += timedelta(days=1)
    return out


def _bars(dates: list[str], closes: list[float]) -> list[Bar]:
    return [Bar(d, c, c, c, c, 1e6) for d, c in zip(dates, closes, strict=True)]


def test_legacy_personal_strategy_presets_are_completely_removed():
    assert v.VALUATION_VERSION == "v2.0"
    for forbidden in ("BANDS", "CYCLICAL", "EPS_TRAP", "NO_EARNINGS_BAND", "ADR", "band_for"):
        assert not hasattr(v, forbidden)


def test_percentiles_and_history_stats():
    assert v.percentile([5.0, 1.0, 3.0, 2.0, 4.0], 0.2) == pytest.approx(1.8)
    hist = [10.0] * 100 + [20.0] * 100 + [30.0] * 50
    stats = v.history_stats(hist, current=25.0)
    assert stats.current == 25.0
    assert stats.p20 == pytest.approx(10.0)
    assert stats.median == pytest.approx(20.0)
    assert stats.p80 == pytest.approx(25.0, abs=5.1)
    assert stats.percentile_5y == pytest.approx(80.0)
    assert stats.sample_days == 250

    short = v.history_stats([15.0] * 150, current=15.0)
    assert short.median is None and short.percentile_5y is None and short.sample_days == 150
    assert v.percentile_rank(hist, None) is None
    assert v.percentile_rank(hist, -5.0) is None


def test_adr_generic_helpers():
    assert v.adr_usd(10.0, 5.0, 32.0) == pytest.approx(10.0 * 5.0 / 32.0)
    assert v.listed_shares(1.947e12, 375.44) == pytest.approx(1.947e12 / 375.44)
    assert v.listed_shares(None, 100.0) is None
    assert v.listed_shares(100.0, 0.0) is None
    assert v.infer_adr_share_scale(5.19e9, 5.19e9) == 1.0
    assert v.infer_adr_share_scale(25.95e9, 5.19e9) == 5.0
    assert v.infer_adr_share_scale(8.0e9, 5.19e9) is None


def test_capm_dcf_fade_and_reverse_dcf():
    assert v.discount_rate(4.84, 1.0) == pytest.approx(9.34)
    assert v.discount_rate(4.84, 2.37) == 12.0
    assert v.discount_rate(4.0, 0.5) == 8.0
    assert v.cash_flow_path(100.0, 10.0) == pytest.approx([110, 121, 133.1, 146.41, 161.051])
    assert v.growth_fade(60.0, 1) == pytest.approx(60.0)
    assert v.growth_fade(60.0, 5) == pytest.approx(v.TERMINAL_GROWTH)
    assert v.dcf_per_share(100.0, 0.0, 10.0, 0.0, 1.0, terminal=0.0) == pytest.approx(1000.0)
    assert v.dcf_per_share(100.0, 0.0, 10.0, 200.0, 4.0, terminal=0.0) == pytest.approx(200.0)

    px = v.dcf_faded_per_share(100.0, 12.0, 10.0, 200.0, 4.0)
    assert v.reverse_dcf(px, 100.0, 10.0, 200.0, 4.0) == pytest.approx(12.0, abs=0.1)
    assert v.reverse_dcf(px, -5.0, 10.0, 200.0, 4.0) is None
    assert v.reverse_dcf(1e9, 100.0, 10.0, 200.0, 4.0) is None


def test_classify_four_business_models_objectively():
    m_growth, _ = v.classify_business_model(
        listed_days=1000,
        eps_ttm=4.0,
        eps_fy1=5.0,
        eps_fy2=6.0,
        revenue_yoy_pct=12.0,
        capex_to_revenue_pct=5.0,
        sector="Technology",
        industry="Consumer Electronics",
    )
    assert m_growth == "growth"

    m_cycle_sec, _ = v.classify_business_model(
        listed_days=1000,
        eps_ttm=8.0,
        eps_fy1=9.0,
        eps_fy2=7.0,
        revenue_yoy_pct=25.0,
        capex_to_revenue_pct=10.0,
        sector="Energy",
        industry="Oil & Gas Integrated",
    )
    assert m_cycle_sec == "cycle"

    m_cycle_mem, _ = v.classify_business_model(
        listed_days=1000,
        eps_ttm=6.0,
        eps_fy1=10.0,
        eps_fy2=8.0,
        revenue_yoy_pct=30.0,
        capex_to_revenue_pct=20.0,
        sector="Technology",
        industry="Semiconductor Memory",
    )
    assert m_cycle_mem == "cycle"

    m_saas, _ = v.classify_business_model(
        listed_days=1000,
        eps_ttm=1.0,
        eps_fy1=1.5,
        eps_fy2=2.2,
        revenue_yoy_pct=28.0,
        capex_to_revenue_pct=6.0,
        sector="Technology",
        industry="Software - Infrastructure",
    )
    assert m_saas == "saas_capex"

    m_new_ipo, _ = v.classify_business_model(
        listed_days=200,
        eps_ttm=2.0,
        eps_fy1=3.0,
        eps_fy2=4.0,
        revenue_yoy_pct=40.0,
        capex_to_revenue_pct=4.0,
        sector="Technology",
        industry="Software",
    )
    assert m_new_ipo == "new"

    m_unprof, _ = v.classify_business_model(
        listed_days=1000,
        eps_ttm=-1.0,
        eps_fy1=-0.5,
        eps_fy2=-0.1,
        revenue_yoy_pct=35.0,
        capex_to_revenue_pct=5.0,
        sector="Technology",
        industry="Software",
    )
    assert m_unprof == "new"


def test_peak_low_pe_trap_flags_cycle_peak_and_clears_trough():
    flagged, reason = v.detect_peak_low_pe_trap(
        pb_5y_pct=88.0,
        gross_margin_5y_pct=91.0,
        pe_5y_pct=18.0,
        forward_pe_fy1=7.5,
        ttm_pe=9.0,
        normalized_pe=18.0,
    )
    assert flagged is True
    assert reason is not None and "高峰低 PE 陷阱警示" in reason and "88.0%" in reason

    # Cycle trough (low PB, low margin, high PE) must NOT trigger peak trap.
    trough_flag, trough_reason = v.detect_peak_low_pe_trap(
        pb_5y_pct=15.0,
        gross_margin_5y_pct=20.0,
        pe_5y_pct=85.0,
        forward_pe_fy1=32.0,
        ttm_pe=40.0,
        normalized_pe=16.0,
    )
    assert trough_flag is False and trough_reason is None

    # High PB + high PE (expensive, not an optically low-PE trap) must NOT trigger.
    exp_flag, _ = v.detect_peak_low_pe_trap(
        pb_5y_pct=90.0,
        gross_margin_5y_pct=80.0,
        pe_5y_pct=82.0,
        forward_pe_fy1=24.0,
        ttm_pe=26.0,
        normalized_pe=20.0,
    )
    assert exp_flag is False


def test_eps_revisions_30d_and_90d_and_honest_missing():
    snaps = [
        {"fiscal_year_end": "2026-12-31", "snapshot_date": "2026-08-01", "eps_avg": 5.0},
        {"fiscal_year_end": "2026-12-31", "snapshot_date": "2026-10-01", "eps_avg": 5.5},
        {"fiscal_year_end": "2026-12-31", "snapshot_date": "2026-11-01", "eps_avg": 6.0},
        # Future snapshot after as_of must be ignored (anti-lookahead!)
        {"fiscal_year_end": "2026-12-31", "snapshot_date": "2026-11-25", "eps_avg": 1.0},
    ]
    rev = v.compute_eps_revisions(snaps, "2026-12-31", as_of="2026-11-05")
    assert rev.rev_30d.direction == "上修"
    assert rev.rev_30d.change_pct == pytest.approx((6.0 - 5.5) / 5.5 * 100.0, abs=0.02)
    assert rev.rev_90d.direction == "上修"
    assert rev.rev_90d.change_pct == pytest.approx(20.0)
    assert rev.note is None

    # Empty snapshots -> honest None, never fabricated.
    empty = v.compute_eps_revisions([], "2026-12-31", as_of="2026-11-05")
    assert empty.rev_30d.direction is None and empty.rev_90d.direction is None
    assert empty.note is not None and "暂无历史一致预期快照" in empty.note


def test_financial_quality_4q_detects_weak_cfo_and_ar_outpacing_revenue():
    q_dates = [
        "2025-03-31",
        "2025-06-30",
        "2025-09-30",
        "2025-12-31",
        "2026-03-31",
        "2026-06-30",
        "2026-09-30",
        "2026-12-31",
    ]
    income = []
    cashflow = []
    balance = []
    for idx, day in enumerate(q_dates):
        rev = 100.0 if idx < 4 else 110.0  # +10% YoY
        gm_ratio = 0.50 - 0.01 * max(0, idx - 4)  # compressing 50% -> 47%
        ar = 20.0 if idx < 4 else 28.0  # +40% YoY (> +10% + 15pp!)
        income.append(
            {
                "date": day,
                "period": f"Q{(idx % 4) + 1}",
                "revenue": rev,
                "grossProfit": rev * gm_ratio,
                "netIncome": 20.0,
            }
        )
        cashflow.append({"date": day, "operatingCashFlow": 10.0})  # 0.50x NI (< 0.70x)
        balance.append({"date": day, "netReceivables": ar})

    q4 = v.compute_financial_quality(income, cashflow, balance)
    assert len(q4.quarters) == 4
    assert q4.gross_margin_trend == "承压"
    assert q4.ttm_cfo_to_net_income == pytest.approx(0.5)
    assert q4.cfo_quality_warning is True
    assert q4.ar_outpacing_revenue_warning is True
    assert len(q4.notes) == 2


def test_analyze_symbol_is_strictly_point_in_time_with_anti_lookahead():
    dates = _days(600, date(2023, 1, 3))
    as_of = dates[549]
    q_dates = [date(2022, 3, 31) + timedelta(days=91 * i) for i in range(16)]

    def _build_f(extra_future: bool) -> dict:
        inc = [
            {
                "date": d.isoformat(),
                "filingDate": (d + timedelta(days=25)).isoformat(),
                "period": f"Q{(i % 4) + 1}",
                "revenue": 25e9,
                "grossProfit": 15e9,
                "ebitda": 10e9,
                "netIncome": 6e9,
                "epsDiluted": 1.5,
                "weightedAverageShsOutDil": 1e9,
                "reportedCurrency": "USD",
            }
            for i, d in enumerate(q_dates)
        ]
        cf = [
            {
                "date": q["date"],
                "filingDate": q["filingDate"],
                "operatingCashFlow": 7e9,
                "freeCashFlow": 5e9,
                "stockBasedCompensation": 0.5e9,
                "capitalExpenditure": -2e9,
            }
            for q in inc
        ]
        bs = [
            {
                "date": q["date"],
                "filingDate": q["filingDate"],
                "netDebt": -10e9,
                "totalDebt": 5e9,
                "cashAndShortTermInvestments": 15e9,
                "totalStockholdersEquity": 50e9,
                "netReceivables": 4e9,
            }
            for q in inc
        ]
        if extra_future:
            inc.append(
                {
                    **inc[-1],
                    "date": "2026-12-31",
                    "filingDate": "2027-01-25",
                    "revenue": 999e9,
                    "epsDiluted": 50.0,
                }
            )
            cf.append(
                {**cf[-1], "date": "2026-12-31", "filingDate": "2027-01-25", "freeCashFlow": 500e9}
            )
            bs.append(
                {**bs[-1], "date": "2026-12-31", "filingDate": "2027-01-25", "netDebt": 500e9}
            )
        return {
            "income_quarter": inc,
            "cashflow_quarter": cf,
            "balance_quarter": bs,
            "profile": [
                {
                    "companyName": "Growth Co",
                    "sector": "Technology",
                    "industry": "Consumer Electronics",
                    "beta": 1.1,
                }
            ],
            "estimates": [
                {"date": "2026-12-31", "epsAvg": 7.0, "revenueAvg": 120e9, "numAnalystsEps": 25}
            ],
            "price_target": [{"targetLow": 120.0, "targetMedian": 160.0, "targetHigh": 200.0}],
        }

    bars_pre = _bars(dates[:550], [120.0] * 550)
    bars_full = bars_pre + _bars(dates[550:], [999.0] * 50)
    snaps_pre = [{"fiscal_year_end": "2026-12-31", "snapshot_date": "2025-01-10", "eps_avg": 6.5}]
    snaps_full = [
        *snaps_pre,
        {"fiscal_year_end": "2026-12-31", "snapshot_date": "2027-01-01", "eps_avg": 99.0},
    ]

    r1 = v.analyze_symbol(
        symbol="STOCK_GROWTH",
        name="Growth Co",
        bars=bars_pre,
        fundamentals=_build_f(False),
        estimate_snapshots=snaps_pre,
        risk_free=4.2,
        as_of=as_of,
    )
    r2 = v.analyze_symbol(
        symbol="STOCK_GROWTH",
        name="Growth Co",
        bars=bars_full,
        fundamentals=_build_f(True),
        estimate_snapshots=snaps_full,
        risk_free=4.2,
        as_of=as_of,
    )
    assert r1 == r2
    assert r1.active_model == "growth"
    assert r1.forward_pe_fy1 == pytest.approx(120.0 / 7.0, abs=0.05)
    assert r1.fcf_yield_pct == pytest.approx(20e9 / 120e9 * 100.0, abs=0.05)
    assert r1.sbc_to_mcap_pct == pytest.approx(2e9 / 120e9 * 100.0, abs=0.05)


def test_stateless_calculate_scenarios_covers_all_five_methods_and_validation():
    pe = v.calculate_scenarios(
        v.CalcSpec(
            method="forward_pe",
            symbol="STOCK_GROWTH",
            price=100.0,
            eps=5.0,
            bear=18.0,
            base=22.0,
            bull=26.0,
        )
    )
    assert pe.implied_metric_value == pytest.approx(20.0)
    assert [s.target_price for s in pe.scenarios] == [90.0, 110.0, 130.0]
    assert [s.upside_pct for s in pe.scenarios] == [-10.0, 10.0, 30.0]
    assert len(pe.sensitivity) == 3
    assert "未写入数据库" in pe.stateless_notice

    pb = v.calculate_scenarios(
        v.CalcSpec(
            method="pb",
            symbol="STOCK_CYCLE",
            price=60.0,
            book_value_per_share=20.0,
            bear=1.5,
            base=2.5,
            bull=3.5,
        )
    )
    assert pb.implied_metric_value == pytest.approx(3.0)
    assert [s.target_price for s in pb.scenarios] == [30.0, 50.0, 70.0]

    evs = v.calculate_scenarios(
        v.CalcSpec(
            method="ev_sales",
            symbol="STOCK_SAAS",
            price=100.0,
            revenue=20e9,
            net_debt=-10e9,
            shares=1e9,
            bear=4.0,
            base=6.0,
            bull=8.0,
        )
    )
    # EV = 100B - 10B = 90B -> 90/20 = 4.5x; base = (20B*6 - (-10B))/1B = 130.0
    assert evs.implied_metric_value == pytest.approx(4.5)
    assert [s.target_price for s in evs.scenarios] == [90.0, 130.0, 170.0]

    eve = v.calculate_scenarios(
        v.CalcSpec(
            method="ev_ebitda",
            symbol="STOCK_SAAS",
            price=100.0,
            ebitda=10e9,
            net_debt=10e9,
            shares=1e9,
            bear=10.0,
            base=12.0,
            bull=14.0,
        )
    )
    assert eve.implied_metric_value == pytest.approx(11.0)
    assert [s.target_price for s in eve.scenarios] == [90.0, 110.0, 130.0]

    dcf = v.calculate_scenarios(
        v.CalcSpec(
            method="faded_dcf",
            symbol="STOCK_GROWTH",
            price=100.0,
            fcf=5e9,
            net_debt=0.0,
            shares=1e9,
            discount_rate=10.0,
            terminal_growth=3.0,
            bear=5.0,
            base=10.0,
            bull=15.0,
        )
    )
    assert dcf.implied_metric_value is not None
    assert (
        dcf.scenarios[0].target_price
        < dcf.scenarios[1].target_price
        < dcf.scenarios[2].target_price
    )
    assert len(dcf.sensitivity) == 3

    with pytest.raises(ValueError, match="bear <= base <= bull"):
        v.calculate_scenarios(
            v.CalcSpec(method="forward_pe", price=100.0, eps=5.0, bear=30.0, base=20.0, bull=25.0)
        )
    with pytest.raises(ValueError, match="discount_rate"):
        v.calculate_scenarios(
            v.CalcSpec(
                method="faded_dcf",
                price=100.0,
                fcf=5e9,
                shares=1e9,
                discount_rate=3.0,
                terminal_growth=3.0,
                bear=5.0,
                base=10.0,
                bull=15.0,
            )
        )
