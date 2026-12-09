"""Offline deterministic tests for Valuation Workbench v3.2 Slice B1:
1. Net-debt zero-fill elimination across CalcSpec, calculate_scenarios, analyze_symbol, and API.
2. Pure multiple_price_bands() model dispatch, cycle trap & >30% N/A suppression, negative-EV /
   non-positive implied equity honesty, and <=0.5% share-basis identity (10:1 & 1:10 splits).
3. Gated secondary 3x3 Reverse DCF sensitivity range, SBC-adjusted FCF implied growth, and
   trailing 3Y revenue CAGR expectation gap (growth / saas_capex, positive FCF, known net_debt).
4. Point-in-time `as_of` truncation invariance under 10x future bar/filing mutation.
5. Blocked-word hygiene and CLI enum / schema contract parity.

100% synthetic symbols (`STOCK_GROWTH`, `STOCK_CYCLE`, `STOCK_SAAS`, `STOCK_NEW`, `STOCK_SPLIT`,
`STOCK_REV_SPLIT`, `STOCK_NO_DEBT`); zero network I/O and zero real holdings.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta
from pathlib import Path
from typing import get_args

import pytest
from fastapi.testclient import TestClient

from app.cli import contracts as cli_contracts
from app.cli import main as cli_main
from app.cli import schemas as cli_schemas
from app.db import connect
from app.deps import get_now
from app.domain import dossier as d
from app.domain import edgar_facts as ef
from app.domain import events as ev_domain
from app.domain import share_basis as sb
from app.domain import valuation as v
from app.domain.bars import Bar
from app.main import app
from tests.test_valuation_multiple_history import _build_split_edgar_facts, _weekdays
from tests.test_valuation_screen import (
    LAST,
    NOW,
    _seed_four_archetypes,
    _seed_symbol,
    _synthetic_fundamentals,
)

EXTRA_BANNED_TERMS_ZH: tuple[str, ...] = (
    "顺风",
    "逆风",
    "买点",
    "择时买",
    "击球区",
    "flow_regime_adj",
)


def _bars(dates: list[str], closes: list[float]) -> list[Bar]:
    return [Bar(day, c, c, c, c, 2_000_000.0) for day, c in zip(dates, closes, strict=True)]


def _dump(path: Path) -> list[str]:
    conn = sqlite3.connect(path)
    try:
        return list(conn.iterdump())
    finally:
        conn.close()


def _collect_strings(obj: object) -> list[str]:
    if isinstance(obj, str):
        return [obj]
    if isinstance(obj, dict):
        out: list[str] = []
        for val in obj.values():
            out.extend(_collect_strings(val))
        return out
    if isinstance(obj, (list, tuple)):
        out = []
        for item in obj:
            out.extend(_collect_strings(item))
        return out
    return []


def _assert_text_hygiene(texts: list[str]) -> None:
    all_banned_zh = (
        *ev_domain.FORBIDDEN_PROMPT_WORDS,
        *d.FORBIDDEN_TEXT_WORDS_ZH,
        *EXTRA_BANNED_TERMS_ZH,
    )
    for txt in texts:
        for word in all_banned_zh:
            assert word not in txt, f"Banned term {word!r} leaked in {txt!r}"
        for label, pat in (*d.FORBIDDEN_TEXT_REGEXES_EN, *d.FORBIDDEN_REVIEW_NOTE_REGEXES_EN):
            assert not pat.search(txt), f"Banned regex {label!r} leaked in {txt!r}"


def _build_quarterly_fundamentals(
    *,
    sector: str = "Technology",
    industry: str = "Consumer Electronics",
    q_count: int = 20,
    start_year: int = 2021,
    shares: float = 1e9,
    rev_q_start: float = 18e9,
    rev_q_end: float = 26e9,
    gm_start: float = 0.44,
    gm_end: float = 0.48,
    net_margins: list[float] | None = None,
    fcf_q: float = 1.25e9,
    ocf_q: float = 2.0e9,
    sbc_q: float = 0.25e9,
    capex_q: float = -1.0e9,
    equity: float = 40e9,
    net_debt: float | None = -5e9,
    cash: float | None = 15e9,
    total_debt: float | None = 10e9,
    eps_fy: tuple[float, float] = (6.0, 7.0),
) -> dict:
    ends = ((3, 31), (6, 30), (9, 30), (12, 31))
    inc = []
    cf = []
    bs = []
    for i in range(q_count):
        yr = start_year + i // 4
        q_i = i % 4
        em, ed = ends[q_i]
        end_dt = date(yr, em, ed)
        if q_i == 0:
            start_dt = date(yr, 1, 1)
        else:
            pm, pd = ends[q_i - 1]
            start_dt = date(yr, pm, pd) + timedelta(days=1)
        filed_dt = end_dt + timedelta(days=25)
        frac = i / max(1, q_count - 1)
        rev = rev_q_start + (rev_q_end - rev_q_start) * frac
        gm = gm_start + (gm_end - gm_start) * frac
        nm = net_margins[i] if net_margins is not None else (0.18 + 0.04 * frac)
        ni = rev * nm
        inc.append(
            {
                "date": end_dt.isoformat(),
                "periodStart": start_dt.isoformat(),
                "filingDate": filed_dt.isoformat(),
                "period": f"Q{q_i + 1}",
                "revenue": rev,
                "grossProfit": rev * gm,
                "ebitda": rev * (max(nm, 0.0) + 0.08),
                "netIncome": ni,
                "epsDiluted": ni / shares,
                "weightedAverageShsOutDil": shares,
                "reportedCurrency": "USD",
            }
        )
        cf.append(
            {
                "date": end_dt.isoformat(),
                "periodStart": start_dt.isoformat(),
                "filingDate": filed_dt.isoformat(),
                "freeCashFlow": fcf_q,
                "operatingCashFlow": ocf_q,
                "stockBasedCompensation": sbc_q,
                "capitalExpenditure": capex_q,
            }
        )
        bs_row: dict[str, object] = {
            "date": end_dt.isoformat(),
            "filingDate": filed_dt.isoformat(),
            "totalStockholdersEquity": equity,
            "netReceivables": rev * 0.12,
        }
        if net_debt is not None:
            bs_row["netDebt"] = net_debt
        if total_debt is not None:
            bs_row["totalDebt"] = total_debt
        if cash is not None:
            bs_row["cashAndShortTermInvestments"] = cash
        bs.append(bs_row)

    last_end = date.fromisoformat(inc[-1]["date"])
    return {
        "income_quarter": inc,
        "cashflow_quarter": cf,
        "balance_quarter": bs,
        "profile": [
            {
                "companyName": "Synthetic B1 Corp",
                "sector": sector,
                "industry": industry,
                "beta": 1.0,
                "currency": "USD",
                "isAdr": False,
                "price": 120.0,
                "marketCap": 120.0 * shares,
            }
        ],
        "estimates": [
            {
                "date": (last_end + timedelta(days=180)).isoformat(),
                "epsAvg": eps_fy[0],
                "revenueAvg": rev_q_end * 4.2,
                "numAnalystsEps": 16,
            },
            {
                "date": (last_end + timedelta(days=545)).isoformat(),
                "epsAvg": eps_fy[1],
                "revenueAvg": rev_q_end * 4.8,
                "numAnalystsEps": 14,
            },
        ],
        "price_target": [{"targetLow": 100.0, "targetMedian": 135.0, "targetHigh": 170.0}],
    }


@pytest.fixture
def db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "valuation_v32.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(path))
    connect(path).close()
    return path


@pytest.fixture
def client(db_path: Path):
    app.dependency_overrides[get_now] = lambda: NOW
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def test_net_debt_zero_fill_eliminated_across_calc_and_api_and_domain(client, db_path):
    # 1. CalcSpec defaults net_debt to None; forward_pe & pb do NOT require net_debt.
    pe_spec = v.CalcSpec(method="forward_pe", price=100.0, eps=5.0, bear=16.0, base=20.0, bull=24.0)
    assert pe_spec.net_debt is None
    assert v.calculate_scenarios(pe_spec).scenarios[1].target_price == pytest.approx(100.0)

    pb_spec = v.CalcSpec(
        method="pb", price=60.0, book_value_per_share=20.0, bear=2.0, base=3.0, bull=4.0
    )
    assert pb_spec.net_debt is None
    assert v.calculate_scenarios(pb_spec).scenarios[1].target_price == pytest.approx(60.0)

    # Non-finite net_debt is rejected even on forward_pe/pb.
    with pytest.raises(ValueError, match="net_debt"):
        v.calculate_scenarios(
            v.CalcSpec(
                method="forward_pe",
                price=100.0,
                eps=5.0,
                net_debt=float("nan"),
                bear=16.0,
                base=20.0,
                bull=24.0,
            )
        )

    # 2. EV & DCF methods MUST reject net_debt=None (never silently zero-fill).
    for bad_spec in (
        v.CalcSpec(
            method="ev_sales", price=100.0, revenue=20e9, shares=1e9, bear=4.0, base=6.0, bull=8.0
        ),
        v.CalcSpec(
            method="ev_ebitda", price=100.0, ebitda=10e9, shares=1e9, bear=8.0, base=10.0, bull=12.0
        ),
        v.CalcSpec(
            method="faded_dcf",
            price=100.0,
            fcf=5e9,
            shares=1e9,
            discount_rate=10.0,
            terminal_growth=3.0,
            bear=5.0,
            base=10.0,
            bull=15.0,
        ),
    ):
        with pytest.raises(ValueError, match="net_debt"):
            v.calculate_scenarios(bad_spec)

    # 3. API POST /api/valuation/calc returns 422 when net_debt is omitted (standalone & DB).
    for body in (
        {
            "method": "ev_sales",
            "price": 100.0,
            "revenue": 20e9,
            "shares": 1e9,
            "bear": 4.0,
            "base": 6.0,
            "bull": 8.0,
        },
        {
            "method": "faded_dcf",
            "price": 100.0,
            "fcf": 5e9,
            "shares": 1e9,
            "discount_rate": 10.0,
            "bear": 5.0,
            "base": 10.0,
            "bull": 15.0,
        },
    ):
        resp = client.post("/api/valuation/calc", json=body)
        assert resp.status_code == 422
        assert "net_debt" in resp.text

    # Seed a DB symbol missing netDebt/totalDebt/cash; hydrating must NOT zero-fill net_debt!
    conn = connect(db_path)
    f_no_debt = _build_quarterly_fundamentals(net_debt=None, total_debt=None, cash=None)
    dates = _weekdays(date(2021, 1, 4), 1260)
    _seed_symbol(
        conn,
        "STOCK_NO_DEBT",
        [100.0 + 0.03 * i for i in range(1260)],
        f_no_debt,
        dates_slice=dates,
    )
    conn.commit()
    conn.close()

    resp_hydrated = client.post(
        "/api/valuation/calc",
        json={
            "method": "ev_sales",
            "symbol": "STOCK_NO_DEBT",
            "bear": 4.0,
            "base": 6.0,
            "bull": 8.0,
        },
    )
    assert resp_hydrated.status_code == 422
    assert "net_debt" in resp_hydrated.text

    # 4. analyze_symbol MUST NOT zero-fill net_debt in Reverse DCF; levered != zero-debt!
    bars = _bars(dates, [120.0 + 0.02 * i for i in range(1260)])
    as_of = dates[-1]
    facts_no_debt = v.analyze_symbol(
        symbol="STOCK_NO_DEBT",
        name="No Debt Field Corp",
        bars=bars,
        fundamentals=f_no_debt,
        risk_free=4.3,
        as_of=as_of,
    )
    assert facts_no_debt.net_debt is None
    assert facts_no_debt.reverse_dcf_growth_pct is None
    assert facts_no_debt.reverse_dcf_range.eligible is False
    assert facts_no_debt.reverse_dcf_range.ineligible_reason is not None
    assert "严禁补零" in facts_no_debt.reverse_dcf_range.ineligible_reason
    assert any("严禁补零" in lim for lim in facts_no_debt.limitations)

    f_zero_debt = _build_quarterly_fundamentals(net_debt=0.0, total_debt=10e9, cash=10e9)
    f_levered = _build_quarterly_fundamentals(net_debt=40e9, total_debt=50e9, cash=10e9)
    facts_zero = v.analyze_symbol(
        symbol="STOCK_GROWTH",
        name="Zero Debt Corp",
        bars=bars,
        fundamentals=f_zero_debt,
        risk_free=4.3,
        as_of=as_of,
    )
    facts_lev = v.analyze_symbol(
        symbol="STOCK_GROWTH",
        name="Levered Corp",
        bars=bars,
        fundamentals=f_levered,
        risk_free=4.3,
        as_of=as_of,
    )
    assert facts_zero.reverse_dcf_growth_pct is not None
    assert facts_lev.reverse_dcf_growth_pct is not None
    assert facts_lev.reverse_dcf_growth_pct > facts_zero.reverse_dcf_growth_pct
    assert (
        facts_lev.reverse_dcf_range.base_implied_growth_pct is not None
        and facts_zero.reverse_dcf_range.base_implied_growth_pct is not None
        and facts_lev.reverse_dcf_range.base_implied_growth_pct
        > facts_zero.reverse_dcf_range.base_implied_growth_pct
    )


def test_share_basis_identity_invariant_across_all_metrics_and_splits():
    # 1. Direct identity check on all 5 PriceBandMetricKey values.
    price = 125.0
    shares = 2e9
    mcap = price * shares
    ni_ttm = 10e9
    equity = 50e9
    rev_ttm = 40e9
    net_debt = -15e9
    norm_earnings = 8e9

    direct_cases: tuple[tuple[v.PriceBandMetricKey, float], ...] = (
        ("pe", mcap / ni_ttm),
        ("pb", mcap / equity),
        ("ps", mcap / rev_ttm),
        ("ev_sales", (mcap + net_debt) / rev_ttm),
        ("normalized_pe", mcap / norm_earnings),
    )
    for metric, cur_mult in direct_cases:
        reconstructed = v.multiple_to_price(
            metric,
            cur_mult,
            shares=shares,
            ni_ttm=ni_ttm,
            equity=equity,
            rev_ttm=rev_ttm,
            net_debt=net_debt,
            normalized_earnings=norm_earnings,
        )
        assert reconstructed is not None
        assert abs(reconstructed - price) / price <= 0.005, (metric, reconstructed, price)

    # 2. Full analyze_symbol check across 10:1 forward split AND 1:10 reverse split (EDGAR ASC 260).
    for sym, ratio, base_sh, start_px in (
        ("STOCK_SPLIT", 10.0, 1_000_000_000.0, 20.0),
        ("STOCK_REV_SPLIT", 0.1, 10_000_000_000.0, 200.0),
    ):
        facts_edgar, q_ranges = _build_split_edgar_facts(
            sym, split_index=12, split_ratio=ratio, base_shares=base_sh
        )
        # Span 5 years of split-adjusted bars through the latest filing date.
        last_filed = date.fromisoformat(q_ranges[-1][2])
        all_days = _weekdays(date(2021, 1, 4), 1400)
        bar_days = [d_str for d_str in all_days if d_str <= last_filed.isoformat()][-1260:]
        closes = [start_px * (0.75 + 0.55 * (i / len(bar_days))) for i in range(len(bar_days))]
        bars = _bars(bar_days, closes)

        share_report = sb.infer_share_basis(facts_edgar, latest_bar_date=bar_days[-1])
        assert share_report.status == "verified"
        assert len(share_report.events) == 1

        bundle = ef.facts_to_valuation_fundamentals(
            facts_edgar, as_of=bar_days[-1], share_basis=share_report
        )
        built = bundle.fundamentals

        for model_override in ("growth", "cycle", "saas_capex"):
            res = v.analyze_symbol(
                symbol=sym,
                name=f"{sym} Corp",
                bars=bars,
                fundamentals=built,
                risk_free=4.2,
                as_of=bar_days[-1],
                model_override=model_override,
                share_basis=share_report,
            )
            assert res.price is not None and res.shares is not None
            assert res.shares == pytest.approx(base_sh * ratio)
            assert res.price_bands.primary_metric is not None
            assert res.price_bands.primary_independent_quarters is not None
            assert res.price_bands.primary_independent_quarters >= 8

            norm_earn = (
                res.revenue_ttm * (res.normalized_net_margin_pct / 100.0)
                if res.revenue_ttm is not None and res.normalized_net_margin_pct is not None
                else None
            )
            ni_val = (
                sum(float(r["netIncome"]) for r in built["income_quarter"][-4:])
                if len(built["income_quarter"]) >= 4
                else None
            )
            eq_val = (
                float(built["balance_quarter"][-1]["totalStockholdersEquity"])
                if built["balance_quarter"]
                else None
            )
            for band in res.price_bands.bands:
                if band.suppressed or band.current_multiple is None:
                    continue
                assert band.p20_price is not None
                assert band.median_price is not None
                assert band.p80_price is not None
                assert band.p20_price <= band.median_price <= band.p80_price
                assert band.independent_quarters >= 8
                reconstructed = v.multiple_to_price(
                    band.metric,
                    band.current_multiple,
                    shares=res.shares,
                    ni_ttm=ni_val,
                    equity=eq_val,
                    rev_ttm=res.revenue_ttm,
                    net_debt=res.net_debt,
                    normalized_earnings=norm_earn,
                )
                assert reconstructed is not None
                rel_err = abs(reconstructed - res.price) / res.price
                assert rel_err <= 0.005, (
                    sym,
                    model_override,
                    band.metric,
                    reconstructed,
                    res.price,
                )


def test_model_dispatch_and_cycle_peak_trap_and_censored_pe_suppression():
    dates = _weekdays(date(2021, 1, 4), 1260)
    as_of = dates[-1]

    # 1. Growth model -> PE (primary) + PS
    f_growth = _build_quarterly_fundamentals(sector="Technology", industry="Consumer Electronics")
    bars_growth = _bars(dates, [100.0 + 0.04 * i for i in range(1260)])
    g = v.analyze_symbol(
        symbol="STOCK_GROWTH",
        name="Growth Co",
        bars=bars_growth,
        fundamentals=f_growth,
        risk_free=4.3,
        as_of=as_of,
    )
    assert g.active_model == "growth"
    assert [b.metric for b in g.price_bands.bands] == ["pe", "ps"]
    assert g.price_bands.primary_metric == "pe"
    assert g.price_bands.bands[0].is_primary is True
    assert g.price_bands.bands[1].is_primary is False

    # 2. Cycle model with peak_low_pe_trap=True (all quarters profitable -> pe N/A <= 30%):
    #    PB primary, PS active, normalized_pe active, RAW PE SUPPRESSED!
    cycle_margins = [0.06] * 16 + [0.24] * 4
    f_cycle_trap = _build_quarterly_fundamentals(
        sector="Technology",
        industry="Semiconductor Memory",
        rev_q_start=10e9,
        rev_q_end=25e9,
        gm_start=0.20,
        gm_end=0.62,
        net_margins=cycle_margins,
        equity=30e9,
        eps_fy=(18.0, 12.0),
    )
    bars_trap = _bars(dates, [40.0 + 0.01 * i for i in range(1100)] + [140.0] * 160)
    ct = v.analyze_symbol(
        symbol="STOCK_CYCLE",
        name="Cycle Trap Co",
        bars=bars_trap,
        fundamentals=f_cycle_trap,
        risk_free=4.3,
        as_of=as_of,
    )
    assert ct.active_model == "cycle"
    assert ct.peak_low_pe_trap is True
    assert [b.metric for b in ct.price_bands.bands] == ["pb", "ps", "normalized_pe", "pe"]
    by_m = {b.metric: b for b in ct.price_bands.bands}
    assert ct.price_bands.primary_metric == "pb"
    assert by_m["pb"].is_primary is True and by_m["pb"].suppressed is False
    assert by_m["pb"].position_zone == "above_p80"
    assert by_m["ps"].suppressed is False and by_m["ps"].median_price is not None
    # Raw PE suppressed due to peak_low_pe_trap!
    assert by_m["pe"].suppressed is True
    assert by_m["pe"].p20_price is None
    assert by_m["pe"].median_price is None
    assert by_m["pe"].p80_price is None
    assert by_m["pe"].position_zone is None
    assert by_m["pe"].suppression_reason is not None
    assert "高峰低 PE 陷阱" in by_m["pe"].suppression_reason
    # Normalized PE remains active and reflects normalized earnings (NOT inflated peak EPS!).
    assert by_m["normalized_pe"].suppressed is False
    assert by_m["normalized_pe"].median_price is not None
    assert by_m["normalized_pe"].median_price < ct.price  # Peak price sits well above norm median

    # 3. Cycle with >30% PE N/A share (8 loss quarters) -> raw PE & normalized_pe both suppressed!
    censored_margins = [0.08] * 6 + [-0.15] * 8 + [0.10] * 6
    f_cycle_censored = _build_quarterly_fundamentals(
        sector="Materials",
        industry="Steel",
        rev_q_start=15e9,
        rev_q_end=18e9,
        gm_start=0.28,
        gm_end=0.30,
        net_margins=censored_margins,
        equity=45e9,
        eps_fy=(4.0, 4.5),
    )
    bars_censored = _bars(dates, [50.0 + 0.01 * i for i in range(1260)])
    cc = v.analyze_symbol(
        symbol="STOCK_CYCLE",
        name="Censored Cycle Co",
        bars=bars_censored,
        fundamentals=f_cycle_censored,
        risk_free=4.3,
        as_of=as_of,
    )
    assert cc.active_model == "cycle"
    cc_by = {b.metric: b for b in cc.price_bands.bands}
    assert cc_by["pe"].na_ratio_pct is not None and cc_by["pe"].na_ratio_pct > 30.0
    assert cc_by["pe"].suppressed is True
    assert cc_by["pe"].p20_price is None and cc_by["pe"].median_price is None
    assert cc_by["pe"].suppression_reason is not None and "截尾" in cc_by["pe"].suppression_reason
    assert cc_by["normalized_pe"].suppressed is True
    assert cc_by["normalized_pe"].p20_price is None
    assert cc.price_bands.primary_metric == "pb"
    assert cc_by["pb"].suppressed is False and cc_by["pb"].p20_price is not None

    # 4. SaaS/CapEx -> EV/Sales primary + PS; missing net_debt falls back primary to PS!
    f_saas = _build_quarterly_fundamentals(
        sector="Technology",
        industry="Software - Infrastructure",
        rev_q_start=5e9,
        rev_q_end=15e9,
        gm_start=0.76,
        gm_end=0.80,
        fcf_q=3.5e9,
        net_debt=-5e9,
    )
    saas = v.analyze_symbol(
        symbol="STOCK_SAAS",
        name="SaaS Co",
        bars=bars_growth,
        fundamentals=f_saas,
        risk_free=4.3,
        as_of=as_of,
    )
    assert saas.active_model == "saas_capex"
    assert [b.metric for b in saas.price_bands.bands] == ["ev_sales", "ps"]
    assert saas.price_bands.primary_metric == "ev_sales"

    f_saas_no_nd = _build_quarterly_fundamentals(
        sector="Technology",
        industry="Software - Infrastructure",
        rev_q_start=5e9,
        rev_q_end=15e9,
        gm_start=0.76,
        gm_end=0.80,
        fcf_q=3.5e9,
        net_debt=None,
        total_debt=None,
        cash=None,
    )
    saas_no_nd = v.analyze_symbol(
        symbol="STOCK_SAAS",
        name="SaaS No ND Co",
        bars=bars_growth,
        fundamentals=f_saas_no_nd,
        risk_free=4.3,
        as_of=as_of,
    )
    assert saas_no_nd.price_bands.primary_metric == "ps"
    assert saas_no_nd.price_bands.bands[0].metric == "ev_sales"
    assert saas_no_nd.price_bands.bands[0].p20_price is None
    assert (
        saas_no_nd.price_bands.bands[0].basis_note is not None
        and "严禁补零" in saas_no_nd.price_bands.bands[0].basis_note
    )

    # 5. New / early-growth (< 200 days) -> PS + EV/Sales, honest None primary.
    f_new = _build_quarterly_fundamentals(
        sector="Technology",
        industry="Software - Application",
        q_count=8,
        start_year=2024,
        net_margins=[-0.15] * 8,
        fcf_q=-0.5e9,
        eps_fy=(-0.4, -0.1),
    )
    bars_new = _bars(dates[-150:], [30.0] * 150)
    nw = v.analyze_symbol(
        symbol="STOCK_NEW",
        name="New Co",
        bars=bars_new,
        fundamentals=f_new,
        risk_free=4.3,
        as_of=as_of,
    )
    assert nw.active_model == "new"
    assert [b.metric for b in nw.price_bands.bands] == ["ps", "ev_sales"]
    assert nw.price_bands.primary_metric is None
    assert all(b.p20_price is None for b in nw.price_bands.bands)


def test_ev_sales_negative_ev_and_non_positive_implied_equity_return_null():
    # 1. Direct helper: missing net_debt or implied equity <= 0 returns None (never negative/0).
    assert v.multiple_to_price("ev_sales", 3.0, shares=1e9, rev_ttm=10e9, net_debt=None) is None
    assert v.multiple_to_price("ev_sales", 1.0, shares=1e9, rev_ttm=10e9, net_debt=10e9) is None
    assert v.multiple_to_price("ev_sales", 1.0, shares=1e9, rev_ttm=10e9, net_debt=15e9) is None

    # 2. Negative current EV (net cash > market cap): EV/Sales price band strictly None!
    dates = _weekdays(date(2021, 1, 4), 1260)
    f_neg_ev = _build_quarterly_fundamentals(
        sector="Technology",
        industry="Software - Infrastructure",
        rev_q_start=5e9,
        rev_q_end=15e9,
        net_debt=-200e9,  # Massive net cash > 100B mcap
        cash=210e9,
        total_debt=10e9,
    )
    bars = _bars(dates, [80.0 + 0.01 * i for i in range(1260)])
    res_neg = v.analyze_symbol(
        symbol="STOCK_SAAS",
        name="Negative EV Co",
        bars=bars,
        fundamentals=f_neg_ev,
        risk_free=4.3,
        as_of=dates[-1],
    )
    evs_band = next(b for b in res_neg.price_bands.bands if b.metric == "ev_sales")
    assert evs_band.p20_price is None
    assert evs_band.median_price is None
    assert evs_band.p80_price is None
    assert evs_band.basis_note is not None and "企业价值非正" in evs_band.basis_note
    assert res_neg.price_bands.primary_metric == "ps"

    # 3. High leverage: p20 * rev_ttm < net_debt -> p20_price is None, median/p80 positive!
    pe_empty = v.MultipleBandSeries(
        "pe",
        v.MULTIPLE_LABELS["pe"],
        v.MultipleBandStats(
            None, None, None, None, None, 0, 0, 1000, v.NaReasonCounts(0, 1000, 0, 0)
        ),
        (None,) * 1000,
    )
    ps_ok = v.MultipleBandSeries(
        "ps",
        v.MULTIPLE_LABELS["ps"],
        v.MultipleBandStats(2.0, 1.5, 2.0, 2.5, 50.0, 1000, 16, 0, v.NaReasonCounts(0, 0, 0, 0)),
        (2.0,) * 1000,
    )
    ev_lev = v.MultipleBandSeries(
        "ev_sales",
        v.MULTIPLE_LABELS["ev_sales"],
        v.MultipleBandStats(5.0, 2.0, 4.0, 6.0, 60.0, 1000, 16, 0, v.NaReasonCounts(0, 0, 0, 0)),
        (5.0,) * 1000,
    )
    bands_lev = v.multiple_price_bands(
        active_model="saas_capex",
        pe_series=pe_empty,
        pb_series=pe_empty,
        ps_series=ps_ok,
        ev_sales_series=ev_lev,
        price=20.0,
        shares=1e9,
        ni_ttm=None,
        rev_ttm=10e9,
        equity=None,
        net_debt=30e9,  # EV = 50B -> p20 EV = 20B < 30B debt (implied equity -10B -> None!)
        ev=50e9,
        total_window_days=1000,
    )
    ev_item = bands_lev.bands[0]
    assert ev_item.metric == "ev_sales"
    assert ev_item.p20_price is None
    assert ev_item.median_price == pytest.approx(10.0)
    assert ev_item.p80_price == pytest.approx(30.0)
    assert ev_item.basis_note is not None and "非正" in ev_item.basis_note
    # Primary falls back cleanly to complete `ps` band rather than an incomplete `ev_sales` band.
    assert bands_lev.primary_metric == "ps"


def test_reverse_dcf_range_gating_grid_sbc_and_expectation_gap():
    # 1. Eligible growth stock: 3x3 grid monotonicity, SBC adjustment, and 3Y CAGR expectation gap.
    r = v.compute_reverse_dcf_range(
        active_model="growth",
        price=120.0,
        fcf_ttm=4.5e9,
        net_debt=-10e9,
        shares=1e9,
        sbc_ttm=0.8e9,
        revenue_cagr_3y_pct=14.0,
    )
    assert r.eligible is True
    assert r.ineligible_reason is None
    assert len(r.grid) == 9
    by_cell = {
        (c.discount_rate_pct, c.terminal_growth_pct): c.implied_start_growth_pct for c in r.grid
    }
    assert set(by_cell) == {(w, tg) for w in (8.0, 10.0, 12.0) for tg in (2.0, 3.0, 4.0)}
    assert all(val is not None for val in by_cell.values())

    # Monotonicity: higher WACC => higher implied growth; higher terminal => lower implied growth.
    assert by_cell[(8.0, 3.0)] < by_cell[(10.0, 3.0)] < by_cell[(12.0, 3.0)]  # type: ignore[operator]
    assert by_cell[(10.0, 4.0)] < by_cell[(10.0, 3.0)] < by_cell[(10.0, 2.0)]  # type: ignore[operator]
    assert r.base_implied_growth_pct == by_cell[(10.0, 3.0)]
    assert r.min_implied_growth_pct == by_cell[(8.0, 4.0)]
    assert r.max_implied_growth_pct == by_cell[(12.0, 2.0)]

    # SBC-adjusted FCF is smaller, so implied growth MUST be strictly higher than unadjusted base.
    assert r.sbc_adjusted_fcf_ttm == pytest.approx(3.7e9)
    assert (
        r.sbc_adjusted_implied_growth_pct is not None
        and r.base_implied_growth_pct is not None
        and r.sbc_adjusted_implied_growth_pct > r.base_implied_growth_pct
    )
    assert r.revenue_cagr_3y_pct == pytest.approx(14.0)
    assert r.expectation_gap_pp == pytest.approx(round(r.base_implied_growth_pct - 14.0, 2))

    # 2. SBC >= FCF => honest negative/zero sbc_adjusted_fcf_ttm and None SBC implied growth.
    r_sbc_heavy = v.compute_reverse_dcf_range(
        active_model="saas_capex",
        price=100.0,
        fcf_ttm=2e9,
        net_debt=0.0,
        shares=1e9,
        sbc_ttm=2.5e9,
        revenue_cagr_3y_pct=20.0,
    )
    assert r_sbc_heavy.eligible is True
    assert r_sbc_heavy.sbc_adjusted_fcf_ttm == pytest.approx(-0.5e9)
    assert r_sbc_heavy.sbc_adjusted_implied_growth_pct is None

    # 3. Model, FCF, net_debt, and EV gating.
    for kwargs in (
        dict(active_model="cycle", price=100.0, fcf_ttm=8e9, net_debt=-5e9, shares=1e9),
        dict(active_model="new", price=50.0, fcf_ttm=2e9, net_debt=-5e9, shares=1e9),
        dict(active_model="growth", price=100.0, fcf_ttm=-1e9, net_debt=-5e9, shares=1e9),
        dict(active_model="growth", price=100.0, fcf_ttm=8e9, net_debt=None, shares=1e9),
        dict(active_model="growth", price=50.0, fcf_ttm=8e9, net_debt=-60e9, shares=1e9),
    ):
        gated = v.compute_reverse_dcf_range(**kwargs)  # type: ignore[arg-type]
        assert gated.eligible is False
        assert gated.ineligible_reason is not None
        assert gated.grid == ()
        assert gated.base_implied_growth_pct is None
        assert gated.min_implied_growth_pct is None
        assert gated.max_implied_growth_pct is None

    # 4. Trailing 3Y revenue CAGR exactness & skipped-quarter guard.
    f_16q = _build_quarterly_fundamentals(
        q_count=16, start_year=2022, rev_q_start=10e9, rev_q_end=16e9
    )
    inc_16 = f_16q["income_quarter"]
    rev_3y = sum(r["revenue"] for r in inc_16[:4])
    rev_now = sum(r["revenue"] for r in inc_16[-4:])
    expected_cagr = round(((rev_now / rev_3y) ** (1.0 / 3.0) - 1.0) * 100.0, 2)
    assert v.compute_revenue_cagr_3y_pct(inc_16) == pytest.approx(expected_cagr)

    # Fewer than 16 quarters -> None.
    assert v.compute_revenue_cagr_3y_pct(inc_16[1:]) is None

    # Skipped 1-year gap in the middle -> span > 1140 days -> strictly None!
    inc_gapped = _build_quarterly_fundamentals(q_count=20, start_year=2021)["income_quarter"]
    inc_with_hole = inc_gapped[:4] + inc_gapped[8:]  # 16 rows spanning 4 years instead of 3!
    assert len(inc_with_hole) == 16
    assert v.compute_revenue_cagr_3y_pct(inc_with_hole) is None


def test_point_in_time_truncation_invariance_under_10x_future_mutation():
    dates = _weekdays(date(2020, 1, 2), 1500)
    as_of = dates[1259]
    f_clean = _build_quarterly_fundamentals(q_count=24, start_year=2020)
    bars_clean = _bars(dates, [90.0 + 0.04 * i for i in range(len(dates))])

    # Mutate ALL bars and filings after `as_of` by 10x!
    bars_mutated = [
        Bar(b.date, b.open * 10, b.high * 10, b.low * 10, b.close * 10, b.volume)
        if b.date > as_of
        else b
        for b in bars_clean
    ]
    f_mutated = {
        **f_clean,
        "income_quarter": [
            {
                **r,
                "revenue": r["revenue"] * 10.0,
                "netIncome": r["netIncome"] * 10.0,
                "grossProfit": r["grossProfit"] * 10.0,
                "epsDiluted": r["epsDiluted"] * 10.0,
            }
            if str(r["filingDate"]) > as_of
            else dict(r)
            for r in f_clean["income_quarter"]
        ],
        "cashflow_quarter": [
            {
                **r,
                "freeCashFlow": r["freeCashFlow"] * 10.0,
                "stockBasedCompensation": r["stockBasedCompensation"] * 10.0,
            }
            if str(r["filingDate"]) > as_of
            else dict(r)
            for r in f_clean["cashflow_quarter"]
        ],
        "balance_quarter": [
            {
                **r,
                "totalStockholdersEquity": r["totalStockholdersEquity"] * 10.0,
                "netDebt": r["netDebt"] * 10.0,
            }
            if str(r["filingDate"]) > as_of
            else dict(r)
            for r in f_clean["balance_quarter"]
        ],
    }

    for mod in ("growth", "cycle", "saas_capex"):
        r1 = v.analyze_symbol(
            symbol="STOCK_GROWTH",
            name="PIT Corp",
            bars=bars_clean,
            fundamentals=f_clean,
            risk_free=4.2,
            as_of=as_of,
            model_override=mod,
        )
        r2 = v.analyze_symbol(
            symbol="STOCK_GROWTH",
            name="PIT Corp",
            bars=bars_mutated,
            fundamentals=f_mutated,
            risk_free=4.2,
            as_of=as_of,
            model_override=mod,
        )
        assert r1.price_bands == r2.price_bands
        assert r1.reverse_dcf_range == r2.reverse_dcf_range
        assert r1 == r2


def test_blocked_word_hygiene_and_enum_literal_parity(capsys, db_path):
    # 1. Exhaustive Literal parity for newly added enum registries.
    for val in get_args(v.PriceBandMetricKey):
        assert cli_contracts.coded("price_band_metric", val) is not None
    for val in get_args(v.PriceBandZone):
        assert cli_contracts.coded("price_band_zone", val) is not None

    # 2. Seed all 4 archetypes + missing-net-debt symbol and audit every emitted string.
    _seed_four_archetypes(db_path)
    conn = connect(db_path)
    f_no_nd = _synthetic_fundamentals(
        sector="Technology",
        industry="Software - Infrastructure",
        rev_q_start=5e9,
        rev_q_end=15e9,
    )
    for row in f_no_nd["balance_quarter"]:
        row.pop("netDebt", None)
        row.pop("totalDebt", None)
        row.pop("cashAndShortTermInvestments", None)
    _seed_symbol(conn, "STOCK_NO_DEBT", [100.0 + 0.02 * i for i in range(1260)], f_no_nd)
    conn.commit()
    conn.close()

    code_j = cli_main(["valuation", "facts", "--db", str(db_path), "--format", "json"], now=NOW)
    out_j, err_j = capsys.readouterr()
    assert (code_j, err_j) == (0, "")
    payload = json.loads(out_j)
    for row in payload["data"]["rows"]:
        _assert_text_hygiene(_collect_strings(row["price_bands"]))
        _assert_text_hygiene(_collect_strings(row["reverse_dcf_range"]))

    code_md = cli_main(["valuation", "facts", "--db", str(db_path), "--format", "md"], now=NOW)
    out_md, err_md = capsys.readouterr()
    assert (code_md, err_md) == (0, "")
    _assert_text_hygiene([out_md])


def test_api_and_cli_valuation_facts_v32_fields_and_markdown(client, db_path, capsys):
    _seed_four_archetypes(db_path)
    # Also seed a 25x P/FCF growth name so all 9 reverse DCF cells & expectation gap solve.
    conn = connect(db_path)
    f_dcf_growth = _synthetic_fundamentals(
        sector="Technology",
        industry="Consumer Electronics",
        rev_q_start=18e9,
        rev_q_end=26e9,
        fcf_q=1.25e9,
        ocf_q=1.8e9,
        sbc_q=0.25e9,
        net_debt=-5e9,
    )
    _seed_symbol(conn, "STOCK_DCF", [110.0 + 0.02 * i for i in range(1260)], f_dcf_growth)
    conn.commit()
    conn.close()
    before = _dump(db_path)

    resp = client.get("/api/screens/valuation")
    assert resp.status_code == 200
    body = resp.json()
    by = {r["symbol"]: r for r in body["rows"]}

    # STOCK_GROWTH: PE primary band + eligible Reverse DCF 3x3 range + 3Y CAGR.
    g = by["STOCK_GROWTH"]
    assert g["price_bands"]["primary_metric"] == "pe"
    assert g["price_bands"]["primary_independent_quarters"] >= 8
    assert g["reverse_dcf_range"]["eligible"] is True
    assert len(g["reverse_dcf_range"]["grid"]) == 9
    assert g["reverse_dcf_range"]["revenue_cagr_3y_pct"] is not None

    # STOCK_DCF: full 3x3 solved Reverse DCF range + expectation gap pp.
    gd = by["STOCK_DCF"]
    assert gd["reverse_dcf_range"]["eligible"] is True
    assert gd["reverse_dcf_range"]["base_implied_growth_pct"] is not None
    assert gd["reverse_dcf_range"]["sbc_adjusted_implied_growth_pct"] is not None
    assert gd["reverse_dcf_range"]["expectation_gap_pp"] is not None

    # STOCK_CYCLE: PB primary band, raw PE suppressed, Reverse DCF strictly ineligible!
    cyc = by["STOCK_CYCLE"]
    assert cyc["price_bands"]["primary_metric"] == "pb"
    cyc_bands = {b["metric"]: b for b in cyc["price_bands"]["bands"]}
    assert cyc_bands["pe"]["suppressed"] is True
    assert cyc_bands["pe"]["p20_price"] is None
    assert cyc_bands["normalized_pe"]["suppressed"] is False
    assert cyc["reverse_dcf_growth_pct"] is None
    assert cyc["reverse_dcf_range"]["eligible"] is False

    # STOCK_SAAS: EV/Sales primary band + eligible Reverse DCF range.
    saas = by["STOCK_SAAS"]
    assert saas["price_bands"]["primary_metric"] == "ev_sales"
    assert saas["reverse_dcf_range"]["eligible"] is True

    # STOCK_NEW: Reverse DCF ineligible, honest empty price bands (<200 days).
    nw = by["STOCK_NEW"]
    assert nw["price_bands"]["primary_metric"] is None
    assert nw["reverse_dcf_growth_pct"] is None
    assert nw["reverse_dcf_range"]["eligible"] is False

    # CLI JSON conforms strictly to `tb schema valuation facts`, and Markdown renders new sections.
    code_j = cli_main(["valuation", "facts", "--db", str(db_path), "--format", "json"], now=NOW)
    out_j, err_j = capsys.readouterr()
    assert (code_j, err_j) == (0, "")
    parsed = json.loads(out_j)
    row_g = next(r for r in parsed["data"]["rows"] if r["symbol"] == "STOCK_GROWTH")
    assert row_g["price_bands"]["primary_metric_enum"]["code"] == "pe"
    assert row_g["price_bands"]["primary_position_zone_enum"]["code"] in set(
        get_args(v.PriceBandZone)
    )
    assert cli_schemas.build_command_schema("valuation facts")["x-schema-version"] == (
        "tb.valuation.facts/1"
    )

    code_md = cli_main(["valuation", "facts", "--db", str(db_path), "--format", "md"], now=NOW)
    out_md, err_md = capsys.readouterr()
    assert (code_md, err_md) == (0, "")
    assert "5 年自身历史估值价格带" in out_md
    assert "价格带抑制" in out_md
    assert "反向 DCF 隐含起步增速（次级参考" in out_md
    assert "预期差" in out_md
    assert "暂不适用" in out_md

    # Strictly read-only!
    assert _dump(db_path) == before
    assert body["as_of"] == LAST
