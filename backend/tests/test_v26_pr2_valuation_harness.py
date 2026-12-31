"""Comprehensive offline tests for v26 PR 2 (`feat/v26-2-valuation-harness-core`).

Covers (`BARE_IF_LIMIT = 0`, `user_version = 36`, 0 migrations, 100% synthetic fixtures):
1. Pure stdlib AST/layer purity on `backend/app/domain/valuation_harness.py` & `BARE_IF_LIMIT = 0`.
2. All 6 deterministic archetypes (`FINANCIAL`, `REIT_UTILITY`, `CYCLICAL_CAPEX` w/ `fabless` /
   `balanced` / `foundry_idm`, `HYPER_GROWTH_UNPROFITABLE`, `INFLECTION_COMPOUNDER`,
   `MATURE_COMPOUNDER`) + `INSUFFICIENT_DATA` fail-closed + raw EDGAR SIC text immunity.
3. Exact financial math:
   - Blume Beta (`0.67 * beta_raw + 0.33`) 2Y/1Y/default & leverage-adjusted WACC (`[6%, 16%]`).
   - Dechow-Sloan-Soliman Equity Duration & `+-100bp` shock (`GGM 16.7y / -14.3%`,
     2-stage `74.7% TV / -17.7% / +25.2%`).
   - Forward P/E `170x -> 25x` compression (`46.7%` 5Y flat, `61.4%` 5Y 10% TSR, `21.1%` 10Y flat).
   - Bogle/Mauboussin Log TSR (`P/S 10x -> 30x` w/ `25%` rev CAGR: 1Y `+275%`, `83.1%`/`16.9%`;
     3Y `+485.9%`, `62.1%`/`37.9%`) & 4-pillar bubble verdict.
   - `FCF <= 0` 10Y Revenue->OpMargin Fade FCFF (SBC strictly expensed, sales-to-capital
     reinvestment, `g_term <= min(US10Y, 3.0%)`, `WACC > g_term + 0.5%`), `FINANCIAL` Excess-Return
     closed-form identity (`BVPS_0 * justified_PB`), `CYCLICAL_CAPEX` 5Y mid-cycle normalization,
     and strict `PEG` regime gating.
4. `GET /api/valuation/harness/{symbol}`: `tb.valuation_harness/1`, stateless overrides, `422`
   validation, zero SQLite writes inside `GET`, `memo.remember_obj` caching, strict `<= as_of`
   PIT anti-lookahead across bars/US10Y/facts/dividends/estimates/catalysts, and backward compat.
5. Zero-scraper SEC `8-K` / `8-K/A` item extraction (`2.02`, `1.01`, `2.01`, `2.05/2.06`, `5.02`,
   `7.01/8.01`) & opt-in `"news"` scope in `refresh_single_symbols` (4h TTL dedup + CLI offline
   graceful fallback).
"""

from __future__ import annotations

import ast
import json
import math
import sqlite3
import sys
from dataclasses import asdict
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.actions.pipeline.datasets import refresh_fundamentals_edgar
from app.actions.pipeline.orchestrator import refresh_single_symbols
from app.data import edgar, store
from app.db import MIGRATIONS, connect
from app.deps import get_now
from app.domain import dossier as dossier_domain
from app.domain import edgar_facts as ef
from app.domain import valuation_harness as vh
from app.domain.bars import Bar
from app.main import app
from app.screens import memo
from tests.test_v4_domain_purity import check_v4_numerical_domain_ast

REPO_ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 11, 6, 15, 0, tzinfo=UTC)


def _weekdays(start: date, count: int) -> list[str]:
    out: list[str] = []
    cur = start
    while len(out) < count:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        else:
            pass
        cur += timedelta(days=1)
    return out


def _bars(dates: list[str], closes: list[float]) -> list[Bar]:
    return [
        Bar(day, px, px * 1.01, px * 0.99, px, 1_000_000.0)
        for day, px in zip(dates, closes, strict=True)
    ]


def _quarter_ranges(start_year: int, count: int) -> list[tuple[str, str, str]]:
    ends = ((3, 31), (6, 30), (9, 30), (12, 31))
    starts = ((1, 1), (4, 1), (7, 1), (10, 1))
    out: list[tuple[str, str, str]] = []
    for idx in range(count):
        yr = start_year + (idx // 4)
        q = idx % 4
        s_dt = date(yr, starts[q][0], starts[q][1])
        e_dt = date(yr, ends[q][0], ends[q][1])
        f_dt = e_dt + timedelta(days=32)
        out.append((s_dt.isoformat(), e_dt.isoformat(), f_dt.isoformat()))
    return out


def _assert_no_nan_inf_or_forbidden_words(obj: Any, *, check_words: bool = False) -> None:
    if isinstance(obj, float):
        assert math.isfinite(obj), f"Non-finite float leaked: {obj!r}"
    elif isinstance(obj, str):
        if check_words:
            for bad in dossier_domain.FORBIDDEN_TEXT_WORDS_ZH:
                assert bad not in obj, f"Forbidden trading/position word {bad!r} in {obj!r}"
        else:
            pass
    elif isinstance(obj, dict):
        for k, val in obj.items():
            _assert_no_nan_inf_or_forbidden_words(
                val,
                check_words=check_words
                or k in {"archetype_summary", "bubble_headline", "bubble_bullets", "usage_note"},
            )
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            _assert_no_nan_inf_or_forbidden_words(item, check_words=check_words)
    else:
        pass


def _synthetic_statements(
    *,
    quarters: int = 20,
    start_year: int = 2021,
    rev_q_base: float = 250_000_000.0,
    rev_q_growth: float = 0.04,
    gm_pct: float = 72.0,
    op_margin_pct: float = 22.0,
    ni_margin_pct: float = 18.0,
    ocf_margin_pct: float = 26.0,
    capex_pct_rev: float = 4.0,
    sbc_pct_rev: float = 4.0,
    da_pct_rev: float = 3.0,
    shares: float = 100_000_000.0,
    share_q_drift: float = 0.0,
    cash: float = 800_000_000.0,
    total_debt: float | None = 200_000_000.0,
    equity: float = 2_000_000_000.0,
    sector: str | None = None,
) -> dict[str, list[dict[str, object]]]:
    q_ranges = _quarter_ranges(start_year, quarters)
    inc_rows: list[dict[str, object]] = []
    cf_rows: list[dict[str, object]] = []
    bs_rows: list[dict[str, object]] = []

    for idx, (s_day, e_day, f_day) in enumerate(q_ranges):
        rev = rev_q_base * ((1.0 + rev_q_growth) ** idx)
        sh = shares * ((1.0 + share_q_drift) ** idx)
        gp = rev * (gm_pct / 100.0)
        op_inc = rev * (op_margin_pct / 100.0)
        ebitda = op_inc + rev * (da_pct_rev / 100.0)
        ni = rev * (ni_margin_pct / 100.0)
        ocf = rev * (ocf_margin_pct / 100.0)
        capex = -abs(rev * (capex_pct_rev / 100.0))
        fcf = ocf + capex
        sbc = rev * (sbc_pct_rev / 100.0)
        net_debt = (total_debt - cash) if total_debt is not None else None

        inc_rows.append(
            {
                "date": e_day,
                "periodStart": s_day,
                "filingDate": f_day,
                "period": f"Q{(idx % 4) + 1}",
                "reportedCurrency": "USD",
                "revenue": rev,
                "grossProfit": gp,
                "operatingIncome": op_inc,
                "ebitda": ebitda,
                "netIncome": ni,
                "epsDiluted": round(ni / sh, 4),
                "weightedAverageShsOutDil": sh,
                "sharesFiled": f_day,
                "sharesBasisFactor": 1.0,
            }
        )
        cf_rows.append(
            {
                "date": e_day,
                "filingDate": f_day,
                "period": f"Q{(idx % 4) + 1}",
                "reportedCurrency": "USD",
                "operatingCashFlow": ocf,
                "capitalExpenditure": capex,
                "freeCashFlow": fcf,
                "stockBasedCompensation": sbc,
            }
        )
        bs_rows.append(
            {
                "date": e_day,
                "filingDate": f_day,
                "period": f"Q{(idx % 4) + 1}",
                "reportedCurrency": "USD",
                "totalStockholdersEquity": equity * (1.0 + 0.02 * idx),
                "totalDebt": total_debt,
                "cashAndShortTermInvestments": cash,
                "cashAndCashEquivalents": cash,
                "netDebt": net_debt,
                "netReceivables": rev * 0.4,
            }
        )

    prof: dict[str, object] = {
        "companyName": "Synthetic Test Corp",
        "currency": "USD",
        "isAdr": False,
    }
    if sector is not None:
        prof["sector"] = sector
    else:
        pass
    return {
        "income_quarter": inc_rows,
        "cashflow_quarter": cf_rows,
        "balance_quarter": bs_rows,
        "profile": [prof],
        "estimates": [],
        "price_target": [],
    }


def _seed_edgar_facts_in_db(
    conn: sqlite3.Connection,
    sym: str,
    stmts: dict[str, list[dict[str, object]]],
    *,
    cik: str = "0000999001",
    sic: str = "7372",
    sic_desc: str = "Services-Prepackaged Software",
) -> None:
    store.upsert_instrument(conn, sym, "stock", f"{sym} Synthetic Corp")
    facts: list[ef.FinancialFact] = []
    inc_list = stmts["income_quarter"]
    cf_list = stmts["cashflow_quarter"]
    bs_list = stmts["balance_quarter"]
    for idx, (inc, cf, bs) in enumerate(zip(inc_list, cf_list, bs_list, strict=True)):
        s_day = str(inc["periodStart"])
        e_day = str(inc["date"])
        f_day = str(inc["filingDate"])
        accn = f"{cik}-26-{idx + 1:06d}"
        dur_items = (
            ("Revenues", float(inc["revenue"]), "USD"),
            ("GrossProfit", float(inc["grossProfit"]), "USD"),
            ("OperatingIncomeLoss", float(inc["operatingIncome"]), "USD"),
            (
                "DepreciationDepletionAndAmortization",
                float(inc["ebitda"]) - float(inc["operatingIncome"]),
                "USD",
            ),
            ("NetIncomeLoss", float(inc["netIncome"]), "USD"),
            ("EarningsPerShareDiluted", float(inc["epsDiluted"]), "USD/shares"),
            (
                "WeightedAverageNumberOfDilutedSharesOutstanding",
                float(inc["weightedAverageShsOutDil"]),
                "shares",
            ),
            ("NetCashProvidedByUsedInOperatingActivities", float(cf["operatingCashFlow"]), "USD"),
            (
                "PaymentsToAcquirePropertyPlantAndEquipment",
                abs(float(cf["capitalExpenditure"])),
                "USD",
            ),
            ("ShareBasedCompensation", float(cf["stockBasedCompensation"]), "USD"),
        )
        for concept, val, unit in dur_items:
            facts.append(
                ef.FinancialFact(
                    sym, cik, "us-gaap", concept, s_day, e_day, val, unit, "10-Q", accn, f_day
                )
            )
        inst_items: list[tuple[str, float, str]] = [
            ("StockholdersEquity", float(bs["totalStockholdersEquity"]), "USD"),
            (
                "CashCashEquivalentsAndShortTermInvestments",
                float(bs["cashAndShortTermInvestments"]),
                "USD",
            ),
            ("Liabilities", 500_000_000.0, "USD"),
        ]
        if bs.get("totalDebt") is not None:
            td = float(bs["totalDebt"])
            if td == 0.0:
                inst_items.append((ef.DEBT_ZERO_VERIFIED_CONCEPT, 0.0, "USD"))
            else:
                inst_items.append(("LongTermDebtNoncurrent", td, "USD"))
        else:
            pass
        for concept, val, unit in inst_items:
            facts.append(
                ef.FinancialFact(
                    sym, cik, "us-gaap", concept, "", e_day, val, unit, "10-Q", accn, f_day
                )
            )
    store.upsert_financial_facts(conn, facts)
    last_inc = inc_list[-1]
    store.upsert_edgar_submission(
        conn,
        symbol=sym,
        cik=cik,
        entity_name=f"{sym} Synthetic Corp",
        sic=sic,
        sic_description=sic_desc,
        latest_form="10-Q",
        latest_accn=f"{cik}-26-{len(inc_list):06d}",
        latest_filed=str(last_inc["filingDate"]),
        is_ifrs_20f=False,
        checked_at="2026-11-05T00:00:00Z",
        facts_synced_accn=f"{cik}-26-{len(inc_list):06d}",
        facts_synced_at="2026-11-05T00:00:00Z",
    )


# ---------------------------------------------------------------------------
# 1. Pure Stdlib AST Gate, Zero-Migration (`user_version=36`), BARE_IF_LIMIT=0
# ---------------------------------------------------------------------------


def test_pr2_domain_stdlib_purity_zero_migration_and_bare_if_gate() -> None:
    assert len(MIGRATIONS) == 36

    vh_path = REPO_ROOT / "backend" / "app" / "domain" / "valuation_harness.py"
    source = vh_path.read_text(encoding="utf-8")
    assert check_v4_numerical_domain_ast(source, filename="valuation_harness.py") == []

    # Strictly 100% stdlib + app.domain.* (zero numpy/scipy/pandas as well).
    tree = ast.parse(source, filename="valuation_harness.py")
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                assert root in sys.stdlib_module_names or alias.name.startswith("app.domain"), (
                    f"Non-stdlib import in valuation_harness.py: {alias.name}"
                )
        elif isinstance(node, ast.ImportFrom) and node.module:
            root = node.module.split(".")[0]
            assert (
                root in sys.stdlib_module_names
                or root == "__future__"
                or node.module.startswith("app.domain")
            ), f"Non-stdlib from-import in valuation_harness.py: {node.module}"
        else:
            pass

    # Verify BARE_IF_LIMIT = 0 across this test file and all touched PR 2 files.
    checked_paths = (
        vh_path,
        REPO_ROOT / "backend" / "app" / "screens" / "valuation.py",
        REPO_ROOT / "backend" / "app" / "data" / "edgar.py",
        REPO_ROOT / "backend" / "app" / "data" / "news_feeds.py",
        REPO_ROOT / "backend" / "app" / "data" / "store.py",
        REPO_ROOT / "backend" / "app" / "actions" / "pipeline" / "datasets.py",
        REPO_ROOT / "backend" / "app" / "actions" / "pipeline" / "orchestrator.py",
        REPO_ROOT / "sidecar" / "tb_client.py",
        REPO_ROOT / "sidecar" / "tool_harness.py",
        REPO_ROOT / "sidecar" / "context_pack.py",
        Path(__file__),
    )
    for path in checked_paths:
        t = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        bare = [n.lineno for n in ast.walk(t) if isinstance(n, ast.If) and not n.orelse]
        assert bare == [], f"Bare if in {path}: lines {bare}"


# ---------------------------------------------------------------------------
# 2. Textbook Financial Math: 170x->25x Compression, Log TSR, Blume Beta & Duration
# ---------------------------------------------------------------------------


def test_forward_pe_compression_170x_to_25x_exact_math() -> None:
    assert vh.compute_forward_pe_compression_stress(None) is None
    assert vh.compute_forward_pe_compression_stress(39.9) is None
    assert vh.compute_forward_pe_compression_stress(40.0) is not None

    stress = vh.compute_forward_pe_compression_stress(170.0)
    assert stress is not None
    # (170 / 25)**(1/5) - 1 = 46.72% (~46.7%)
    assert stress.required_5y_eps_cagr_flat_at_25x_pct == pytest.approx(46.72, abs=0.05)
    # 1.10 * (170 / 25)**(1/5) - 1 = 61.40% (~61.4%)
    assert stress.required_5y_eps_cagr_10pct_tsr_at_25x_pct == pytest.approx(61.40, abs=0.05)
    # (170 / 25)**(1/10) - 1 = 21.13% (~21.1%)
    assert stress.required_10y_eps_cagr_flat_at_25x_pct == pytest.approx(21.13, abs=0.05)


def test_log_tsr_ps_10x_to_30x_and_equity_duration_exact_math() -> None:
    # 1Y: P/S 10x -> 30x w/ +25% rev growth => price 100 -> 375 (+275%), 83.1% mult / 16.9% fund
    w1 = vh.compute_log_tsr_decomposition(
        horizon="1Y",
        price_start=100.0,
        price_end=375.0,
        mult_start=10.0,
        mult_end=30.0,
        multiple_key="ps",
    )
    assert w1.total_return_pct == pytest.approx(275.0, abs=0.05)
    assert w1.multiple_expansion_share_pct == pytest.approx(83.12, abs=0.1)
    assert w1.fundamental_share_pct == pytest.approx(16.88, abs=0.1)
    assert (w1.multiple_expansion_share_pct or 0.0) + (
        w1.fundamental_share_pct or 0.0
    ) == pytest.approx(100.0, abs=0.05)

    # 3Y: P/S 10x -> 30x w/ 25% rev CAGR (1.25^3) => +485.94%, 62.1% mult / 37.9% fund
    w3 = vh.compute_log_tsr_decomposition(
        horizon="3Y",
        price_start=100.0,
        price_end=100.0 * 3.0 * (1.25**3),
        mult_start=10.0,
        mult_end=30.0,
        multiple_key="ps",
    )
    assert w3.total_return_pct == pytest.approx(485.94, abs=0.1)
    assert w3.multiple_expansion_share_pct == pytest.approx(62.14, abs=0.1)
    assert w3.fundamental_share_pct == pytest.approx(37.86, abs=0.1)

    # GGM Duration (`T=0, r=9%, g=3%`): D_mod = 1/(0.09-0.03) = 16.67y, +100bp shock = -14.29%
    ggm_dur = vh.compute_cashflow_duration([], 1.03, 9.0, 3.0)
    assert ggm_dur.modified_duration_years == pytest.approx(16.67, abs=0.05)
    assert ggm_dur.terminal_value_share_pct == pytest.approx(100.0, abs=0.01)
    assert ggm_dur.rate_shock_plus_100bp_pct == pytest.approx(-14.29, abs=0.05)

    # 2-Stage Hyper-Growth (`10Y @ 25%, g_term=3%, r=9%`): TV 74.66%, +100bp -17.72%, -100bp +25.19%
    cfs_25 = [(1.25**t) for t in range(1, 11)]
    cf_11 = cfs_25[-1] * 1.03
    hg_dur = vh.compute_cashflow_duration(cfs_25, cf_11, 9.0, 3.0)
    assert hg_dur.terminal_value_share_pct == pytest.approx(74.66, abs=0.1)
    assert hg_dur.rate_shock_plus_100bp_pct == pytest.approx(-17.72, abs=0.1)
    assert hg_dur.rate_shock_minus_100bp_pct == pytest.approx(25.19, abs=0.1)


def test_blume_beta_windows_from_daily_bars() -> None:
    dates_2y = _weekdays(date(2024, 10, 1), 505)
    spx_px = [4000.0]
    sym_px = [100.0]
    for idx in range(1, len(dates_2y)):
        r_m = 0.008 if idx % 2 == 0 else -0.006
        r_s = 2.0 * r_m + 0.0002
        spx_px.append(spx_px[-1] * (1.0 + r_m))
        sym_px.append(sym_px[-1] * (1.0 + r_s))

    spx_bars = _bars(dates_2y, spx_px)
    sym_bars = _bars(dates_2y, sym_px)
    b_raw, b_blume, src_2y, n_2y = vh.compute_blume_beta(sym_bars, spx_bars)
    assert src_2y == "ols_blume_2y"
    assert n_2y == 504
    assert b_raw == pytest.approx(2.0, abs=1e-3)
    assert b_blume == pytest.approx(0.67 * 2.0 + 0.33, abs=1e-3)

    # 1Y fallback (`>= 126` aligned returns, `< 378`)
    _, b_1y, src_1y, n_1y = vh.compute_blume_beta(sym_bars[-200:], spx_bars[-200:])
    assert src_1y == "ols_blume_1y"
    assert n_1y == 199
    assert b_1y == pytest.approx(1.67, abs=1e-2)

    # Short history `< 126` aligned returns -> fallback `1.0`
    raw_short, b_short, src_short, _ = vh.compute_blume_beta(sym_bars[-50:], spx_bars[-50:])
    assert raw_short is None
    assert b_short == 1.0
    assert src_short == "default_1.0"


# ---------------------------------------------------------------------------
# 3. All 6 Deterministic Archetypes + DCF Models + Bubble Diagnostics
# ---------------------------------------------------------------------------


def test_all_six_archetypes_dcf_models_and_scorecard_gating() -> None:
    dates = _weekdays(date(2021, 1, 4), 1340)
    spx_bars = _bars(dates, [3800.0 + 1.5 * i for i in range(len(dates))])
    us10y_bars = _bars(dates, [4.20] * len(dates))
    std_bars = _bars(dates, [50.0 + 0.04 * i for i in range(len(dates))])

    # (1) FINANCIAL: suppresses EV/* & false CFO/NI warn; Excess-Return == BVPS * justified_PB
    fin_stmts = _synthetic_statements(
        rev_q_growth=0.02,
        op_margin_pct=30.0,
        ni_margin_pct=25.0,
        ocf_margin_pct=-15.0,  # Negative OCF from loan originations -> triggers raw CFO/NI < 0.70!
        total_debt=50_000_000_000.0,
        equity=4_000_000_000.0,
    )
    res_fin = vh.build_valuation_harness(
        symbol="SYN_BANK",
        name="Synthetic Bank Corp",
        bars=std_bars,
        spx_bars=spx_bars,
        us10y_bars=us10y_bars,
        fundamentals=fin_stmts,
        sic_code="6021",
    )
    assert res_fin.archetype.archetype == "FINANCIAL"
    assert res_fin.dcf_harness.model_family == "excess_return_10y"
    assert res_fin.enterprise_value is None
    assert res_fin.net_debt is None
    assert res_fin.scorecard.ev_sales is None
    assert res_fin.scorecard.ev_ebitda is None
    assert res_fin.scorecard.ev_to_sbc_adj_fcf is None
    assert res_fin.scorecard.quality.cfo_quality_warning is False
    assert res_fin.scorecard.quality.cfo_warning_suppressed is True
    by_key_fin = {m.key: m for m in res_fin.scorecard.metrics}
    assert by_key_fin["ev_sales"].role == "suppressed"
    assert by_key_fin["ev_sales"].warning_code == "BANK_EV_DISTORTION"
    assert by_key_fin["justified_pb"].role == "primary"
    assert res_fin.scorecard.justified_pb is not None
    # Verify exact closed-form Excess-Return identity when ROE and growth are held constant!
    roe_now = res_fin.scorecard.roe_ttm_pct
    assert roe_now is not None
    res_fin_const = vh.build_valuation_harness(
        symbol="SYN_BANK",
        name="Synthetic Bank Corp",
        bars=std_bars,
        spx_bars=spx_bars,
        us10y_bars=us10y_bars,
        fundamentals=fin_stmts,
        xl_sector="XLF",
        overrides=vh.HarnessOverrides(wacc=10.0, g_term=2.5, rev_g_base=2.5, margin_term=roe_now),
    )
    bvps = res_fin_const.dcf_harness.scenarios[1].fair_value_per_share
    raw_bvps = float(fin_stmts["balance_quarter"][-1]["totalStockholdersEquity"]) / float(  # type: ignore[arg-type]
        fin_stmts["income_quarter"][-1]["weightedAverageShsOutDil"]  # type: ignore[arg-type]
    )
    exact_just_pb = (roe_now - 2.5) / (10.0 - 2.5)
    assert bvps == pytest.approx(raw_bvps * exact_just_pb, rel=1e-3)
    _assert_no_nan_inf_or_forbidden_words(asdict(res_fin), check_words=True)

    # (2) REIT_UTILITY: XLRE or high-CapEx/high-yield XLU -> payout_ocf_2stage
    reit_stmts = _synthetic_statements(
        rev_q_growth=0.015,
        op_margin_pct=16.0,
        ni_margin_pct=8.0,
        ocf_margin_pct=38.0,
        capex_pct_rev=28.0,
        sbc_pct_rev=1.0,
    )
    divs = [
        ("2025-03-15", 1.10),
        ("2025-06-15", 1.10),
        ("2025-09-15", 1.10),
        ("2025-12-15", 1.10),
        ("2026-05-15", 99.0),  # Future dividend > effective_as_of (2026-02-20) must be ignored!
    ]
    res_reit = vh.build_valuation_harness(
        symbol="SYN_UTIL",
        name="Synthetic Utility",
        bars=std_bars,
        spx_bars=spx_bars,
        us10y_bars=us10y_bars,
        fundamentals=reit_stmts,
        dividends=divs,
        xl_sector="XLU",
    )
    assert res_reit.archetype.archetype == "REIT_UTILITY"
    assert res_reit.dcf_harness.model_family == "payout_ocf_2stage"
    assert res_reit.scorecard.div_yield_pct is not None and res_reit.scorecard.div_yield_pct >= 2.5
    assert len(res_reit.dcf_harness.scenarios) == 3

    # (3) CYCLICAL_CAPEX: fabless (<8%) vs foundry_idm (>=15%) + peak-margin normalization
    cyc_stmts = _synthetic_statements(
        rev_q_growth=0.05,
        gm_pct=58.0,
        op_margin_pct=20.0,
        ni_margin_pct=16.0,
        capex_pct_rev=22.0,
        sbc_pct_rev=2.0,
    )
    # Spike last 4Q to peak 42% op margin -> normalized_fcff_10y reverts to 5Y median (~20%)!
    for q in cyc_stmts["income_quarter"][-4:]:
        rev_q = float(q["revenue"])  # type: ignore[arg-type]
        q["operatingIncome"] = rev_q * 0.42
        q["netIncome"] = rev_q * 0.35
    res_idm = vh.build_valuation_harness(
        symbol="SYN_MEM",
        name="Synthetic Memory IDM",
        bars=std_bars,
        spx_bars=spx_bars,
        us10y_bars=us10y_bars,
        fundamentals=cyc_stmts,
        xl_sector="XLK",
        theme_memberships=("MEM", "SMH"),
    )
    assert res_idm.archetype.archetype == "CYCLICAL_CAPEX"
    assert res_idm.archetype.capex_profile == "foundry_idm"
    assert res_idm.dcf_harness.model_family == "normalized_fcff_10y"
    assert res_idm.dcf_harness.starting_margin_or_roe_pct == pytest.approx(42.0, abs=0.2)
    assert (res_idm.dcf_harness.steady_state_margin_or_roe_pct or 99.0) < 25.0
    by_key_idm = {m.key: m for m in res_idm.scorecard.metrics}
    assert by_key_idm["ttm_pe"].role == "suppressed"
    assert by_key_idm["ttm_pe"].warning_code == "PEAK_CYCLE_TRAP"
    assert by_key_idm["ev_ebitda"].role == "suppressed"
    assert by_key_idm["ev_ebitda"].warning_code == "PEAK_CYCLE_TRAP"

    fab_stmts = _synthetic_statements(capex_pct_rev=3.5, op_margin_pct=32.0, sbc_pct_rev=3.0)
    res_fab = vh.build_valuation_harness(
        symbol="SYN_FABLESS",
        name="Synthetic Fabless",
        bars=std_bars,
        spx_bars=spx_bars,
        us10y_bars=us10y_bars,
        fundamentals=fab_stmts,
        xl_sector="XLK",
        theme_memberships=("SMH",),
    )
    assert res_fab.archetype.archetype == "CYCLICAL_CAPEX"
    assert res_fab.archetype.capex_profile == "fabless"

    # (4) HYPER_GROWTH_UNPROFITABLE with FCF < 0 & SBC-adj FCF < 0: 10Y Fade FCFF works without 422!
    hyper_stmts = _synthetic_statements(
        rev_q_growth=0.075,
        gm_pct=76.0,
        op_margin_pct=-12.0,
        ni_margin_pct=-14.0,
        ocf_margin_pct=3.0,
        capex_pct_rev=6.0,  # Raw FCF margin = -3% < 0!
        sbc_pct_rev=18.0,  # SBC-adj FCF margin = -21% < 0!
        share_q_drift=0.008,  # >3.2% YoY share dilution!
        total_debt=0.0,
    )
    # Ramp price from $25 -> $180 to trigger P/S expansion froth + extreme base rate + dilution drag
    froth_closes = [25.0 + (155.0 * (i / (len(dates) - 1)) ** 2) for i in range(len(dates))]
    res_hyper = vh.build_valuation_harness(
        symbol="SYN_HYPER",
        name="Synthetic Hyper SaaS",
        bars=_bars(dates, froth_closes),
        spx_bars=spx_bars,
        us10y_bars=us10y_bars,
        fundamentals=hyper_stmts,
        xl_sector="XLK",
        theme_memberships=("IGV",),
    )
    assert res_hyper.archetype.archetype == "HYPER_GROWTH_UNPROFITABLE"
    assert res_hyper.dcf_harness.model_family == "fade_fcff_10y"
    assert res_hyper.dcf_harness.missing_inputs == ()
    assert len(res_hyper.dcf_harness.scenarios) == 3
    sc_bear, sc_base, sc_bull = res_hyper.dcf_harness.scenarios
    assert (
        0.0
        < sc_bear.fair_value_per_share
        <= sc_base.fair_value_per_share
        <= sc_bull.fair_value_per_share
    )
    assert res_hyper.wacc_duration.g_term_pct <= min(res_hyper.wacc_duration.rf_pct, 3.0)
    assert res_hyper.wacc_duration.wacc_pct > res_hyper.wacc_duration.g_term_pct + 0.5
    assert (res_hyper.scorecard.sbc_adj_fcf_ttm or 0.0) < 0.0
    assert res_hyper.scorecard.rule_of_x is not None
    assert "DILUTION_DRAG" in res_hyper.bubble_diagnostics.active_flags
    assert "STRETCHED" in res_hyper.bubble_diagnostics.active_flags
    assert res_hyper.bubble_diagnostics.bubble_verdict in {"frothy", "extreme_bubble"}
    _assert_no_nan_inf_or_forbidden_words(asdict(res_hyper), check_words=True)

    # Verify SBC is NEVER added back: worsening starting GAAP op margin (from heavier SBC expense)
    # strictly lowers Base DCF fair value per share.
    heavier_sbc_stmts = _synthetic_statements(
        rev_q_growth=0.075,
        gm_pct=76.0,
        op_margin_pct=-22.0,
        ni_margin_pct=-24.0,
        ocf_margin_pct=3.0,
        capex_pct_rev=6.0,
        sbc_pct_rev=28.0,
        total_debt=0.0,
    )
    res_heavier_sbc = vh.build_valuation_harness(
        symbol="SYN_HYPER",
        name="Synthetic Hyper SaaS",
        bars=_bars(dates, froth_closes),
        spx_bars=spx_bars,
        us10y_bars=us10y_bars,
        fundamentals=heavier_sbc_stmts,
        xl_sector="XLK",
    )
    assert (
        res_heavier_sbc.dcf_harness.scenarios[1].fair_value_per_share
        < res_hyper.dcf_harness.scenarios[1].fair_value_per_share
    )

    # (5) INFLECTION_COMPOUNDER (PANW/CRWD: raw SIC text ignored when curated XLK/IGV passed)
    infl_stmts = _synthetic_statements(
        rev_q_growth=0.04,
        gm_pct=75.0,
        op_margin_pct=9.5,
        ni_margin_pct=1.2,  # Near-breakeven NI -> TTM P/E > 100x (`BREAKEVEN_SINGULARITY`)
        ocf_margin_pct=32.0,
        capex_pct_rev=3.0,
        sbc_pct_rev=13.0,
        total_debt=0.0,
        sector="COMPUTER PERIPHERAL EQUIPMENT, NEC",  # Deceptive raw SIC text ignored!
    )
    res_infl = vh.build_valuation_harness(
        symbol="SYN_CYBER",
        name="Synthetic Cyber Inflection",
        bars=_bars(dates, [140.0] * len(dates)),
        spx_bars=spx_bars,
        us10y_bars=us10y_bars,
        fundamentals=infl_stmts,
        xl_sector="XLK",
        theme_memberships=("IGV",),
        overrides=vh.HarnessOverrides(
            fwd_eps=0.82
        ),  # Fwd P/E ~ 170.7x -> triggers compression stress!
    )
    assert res_infl.archetype.archetype == "INFLECTION_COMPOUNDER"
    assert res_infl.scorecard.peg is None
    by_key_infl = {m.key: m for m in res_infl.scorecard.metrics}
    assert by_key_infl["ttm_pe"].role == "suppressed"
    assert by_key_infl["ttm_pe"].warning_code == "BREAKEVEN_SINGULARITY"
    assert by_key_infl["peg"].role == "suppressed"
    assert by_key_infl["peg"].warning_code == "PEG_OUT_OF_REGIME"
    comp = res_infl.bubble_diagnostics.expectations_base_rate.forward_pe_compression
    assert comp is not None and comp.required_5y_eps_cagr_flat_at_25x_pct > 46.0

    # (6) MATURE_COMPOUNDER: PEG enabled ONLY when 10% <= g <= 30% and SBC/Rev < 8%
    mat_stmts = _synthetic_statements(
        rev_q_growth=0.035,  # ~14.8% YoY revenue growth
        gm_pct=68.0,
        op_margin_pct=34.0,
        ni_margin_pct=27.0,
        ocf_margin_pct=35.0,
        capex_pct_rev=5.0,
        sbc_pct_rev=3.2,
    )
    res_mat = vh.build_valuation_harness(
        symbol="SYN_MATURE",
        name="Synthetic Mature Compounder",
        bars=std_bars,
        spx_bars=spx_bars,
        us10y_bars=us10y_bars,
        fundamentals=mat_stmts,
        xl_sector="XLK",
    )
    assert res_mat.archetype.archetype == "MATURE_COMPOUNDER"
    assert res_mat.scorecard.peg is not None and res_mat.scorecard.peg > 0.0
    by_key_mat = {m.key: m for m in res_mat.scorecard.metrics}
    assert by_key_mat["peg"].role == "secondary"
    assert by_key_mat["peg"].warning_code is None

    # Push growth > 30% via fwd_eps override -> PEG suppressed even on MATURE_COMPOUNDER!
    eps_ttm_mat = sum(float(q["epsDiluted"]) for q in mat_stmts["income_quarter"][-4:])  # type: ignore[arg-type]
    res_mat_fast = vh.build_valuation_harness(
        symbol="SYN_MATURE",
        name="Synthetic Mature Compounder",
        bars=std_bars,
        spx_bars=spx_bars,
        us10y_bars=us10y_bars,
        fundamentals=mat_stmts,
        xl_sector="XLK",
        overrides=vh.HarnessOverrides(fwd_eps=round(eps_ttm_mat * 1.45, 3)),
    )
    assert res_mat_fast.scorecard.peg is None
    assert {m.key: m for m in res_mat_fast.scorecard.metrics}[
        "peg"
    ].warning_code == "PEG_OUT_OF_REGIME"

    # (7) INSUFFICIENT_DATA fail-closed (missing statements / missing net_debt)
    res_empty = vh.build_valuation_harness(
        symbol="SYN_ETF",
        name="Synthetic ETF",
        bars=std_bars,
        spx_bars=spx_bars,
        us10y_bars=us10y_bars,
        fundamentals={},
    )
    assert res_empty.archetype.archetype == "INSUFFICIENT_DATA"
    assert res_empty.dcf_harness.model_family == "unavailable"
    assert "fundamentals" in res_empty.dcf_harness.missing_inputs
    assert res_empty.bubble_diagnostics.bubble_verdict == "insufficient_data"


def test_financial_fcfe_duration_reverse_dcf_guards_and_override_ordering_invariants() -> None:
    dates = _weekdays(date(2021, 1, 4), 1340)
    spx_bars = _bars(dates, [3800.0 + 1.5 * i for i in range(len(dates))])
    us10y_bars = _bars(dates, [4.20] * len(dates))
    bank_bars = _bars(dates, [100.0] * len(dates))

    # Defect 1 & Defect 2 (A): FINANCIAL (`BVPS_0 = 100, ke = 10%, g = 2.5%`) across
    # ROE = 14% (> ke), ROE = 10% (== ke), and ROE = 8% (< ke, value-destructive growth).
    for target_roe in (14.0, 10.0, 8.0):
        # Set final quarter equity = 100 * shares ($10B on 100M shares => BVPS_0 = $100)
        # and TTM NI = target_roe% * $10B => exact ROE_0 = target_roe%.
        fin_stmts = _synthetic_statements(
            rev_q_base=1_000_000_000.0,
            rev_q_growth=0.0,
            op_margin_pct=target_roe * 3.0,
            ni_margin_pct=target_roe * 2.5,  # 4Q rev = $4B => NI_ttm = target_roe% * $10B
            ocf_margin_pct=-10.0,
            shares=100_000_000.0,
            total_debt=40_000_000_000.0,
            equity=10_000_000_000.0,
        )
        for bs_row in fin_stmts["balance_quarter"]:
            bs_row["totalStockholdersEquity"] = 10_000_000_000.0
        res_bank = vh.build_valuation_harness(
            symbol="SYN_FIN_DUR",
            name="Synthetic Bank Duration Check",
            bars=bank_bars,
            spx_bars=spx_bars,
            us10y_bars=us10y_bars,
            fundamentals=fin_stmts,
            xl_sector="XLF",
            overrides=vh.HarnessOverrides(
                wacc=10.0,
                g_term=2.5,
                rev_g_base=2.5,
                margin_term=target_roe,
            ),
        )
        assert res_bank.archetype.archetype == "FINANCIAL"
        assert res_bank.scorecard.roe_ttm_pct == pytest.approx(target_roe, abs=0.05)

        # True constant-growth FCFE duration = 1 / (0.10 - 0.025) = 13.33y,
        # +100bp shock = -11.76%, -100bp shock = +15.38%, matching sensitivity_grid!
        if target_roe <= 10.0:
            # Value-neutral (ROE == ke) or value-destructive (ROE < ke): Reverse DCF fails closed!
            assert res_bank.dcf_harness.reverse_dcf_implied_yr1_growth_pct is None
            assert res_bank.dcf_harness.reverse_dcf_implied_10y_cagr_pct is None
            assert res_bank.wacc_duration.modified_duration_years == pytest.approx(13.33, abs=0.05)
            assert res_bank.wacc_duration.rate_shock_plus_100bp_pct == pytest.approx(
                -11.76, abs=0.05
            )
            assert res_bank.wacc_duration.rate_shock_minus_100bp_pct == pytest.approx(
                15.38, abs=0.05
            )
        else:
            # At ROE = 14% and price = $153.33 (= exact base FV so dur_g1 == 2.5%), check GGM match
            res_bank_at_fv = vh.build_valuation_harness(
                symbol="SYN_FIN_DUR",
                name="Synthetic Bank Duration Check",
                bars=_bars(dates, [153.3333] * len(dates)),
                spx_bars=spx_bars,
                us10y_bars=us10y_bars,
                fundamentals=fin_stmts,
                xl_sector="XLF",
                overrides=vh.HarnessOverrides(
                    wacc=10.0,
                    g_term=2.5,
                    rev_g_base=2.5,
                    margin_term=target_roe,
                ),
            )
            assert res_bank_at_fv.wacc_duration.modified_duration_years == pytest.approx(
                13.33, abs=0.05
            )
            assert res_bank_at_fv.wacc_duration.rate_shock_plus_100bp_pct == pytest.approx(
                -11.76, abs=0.05
            )
            assert res_bank_at_fv.wacc_duration.rate_shock_minus_100bp_pct == pytest.approx(
                15.38, abs=0.05
            )
            grid = res_bank_at_fv.dcf_harness.sensitivity_grid
            fv_minus = grid[0].base_col_fair_value
            fv_base = grid[1].base_col_fair_value
            fv_plus = grid[2].base_col_fair_value
            assert (fv_plus / fv_base - 1.0) * 100.0 == pytest.approx(
                res_bank_at_fv.wacc_duration.rate_shock_plus_100bp_pct or 0.0, abs=0.05
            )
            assert (fv_minus / fv_base - 1.0) * 100.0 == pytest.approx(
                res_bank_at_fv.wacc_duration.rate_shock_minus_100bp_pct or 0.0, abs=0.05
            )

    # Defect 2 (B): Value-destructive growth on foundry_idm (`S2C=1.2`, `margin_term=2.0` or `8.0`)
    # MUST fail closed `(None, None)` instead of saturating to `+160%` / `+73.9%`.
    idm_stmts = _synthetic_statements(
        rev_q_growth=0.04,
        gm_pct=50.0,
        op_margin_pct=20.0,
        ni_margin_pct=15.0,
        capex_pct_rev=22.0,
        sbc_pct_rev=2.0,
    )
    for bad_m_term in (2.0, 8.0):
        res_bad_idm = vh.build_valuation_harness(
            symbol="SYN_IDM_DESTRUCT",
            name="Synthetic IDM Value Destructive Check",
            bars=_bars(dates, [85.0] * len(dates)),
            spx_bars=spx_bars,
            us10y_bars=us10y_bars,
            fundamentals=idm_stmts,
            xl_sector="XLK",
            theme_memberships=("MEM", "SMH"),
            overrides=vh.HarnessOverrides(margin_term=bad_m_term, wacc=11.0, g_term=2.5),
        )
        assert res_bad_idm.dcf_harness.reverse_dcf_implied_yr1_growth_pct is None
        assert res_bad_idm.dcf_harness.reverse_dcf_implied_10y_cagr_pct is None

    # Accretive ultra-bubble unprofitable hyper-growth (`m_0 = -35%`, `m_term = 24%`) MUST
    # saturate cleanly at `160%` when market EV exceeds `PV(160%)`.
    deep_loss_stmts = _synthetic_statements(
        rev_q_growth=0.08,
        gm_pct=78.0,
        op_margin_pct=-35.0,
        ni_margin_pct=-36.0,
        ocf_margin_pct=-10.0,
        capex_pct_rev=4.0,
        sbc_pct_rev=22.0,
        total_debt=0.0,
    )
    res_ultra = vh.build_valuation_harness(
        symbol="SYN_ULTRA_BUBBLE",
        name="Synthetic Ultra Bubble",
        bars=_bars(dates, [15_000.0] * len(dates)),
        spx_bars=spx_bars,
        us10y_bars=us10y_bars,
        fundamentals=deep_loss_stmts,
        xl_sector="XLK",
        overrides=vh.HarnessOverrides(wacc=11.0),
    )
    assert res_ultra.dcf_harness.reverse_dcf_implied_yr1_growth_pct == 160.0
    assert "BASE_RATE_EXTREME" in res_ultra.bubble_diagnostics.active_flags

    # Defect 4: Extreme valid overrides MUST preserve `bear <= base <= bull` and
    # `low_col <= base_col <= high_col` across ALL 4 DCF model families.
    std_bars = _bars(dates, [60.0] * len(dates))
    mat_stmts = _synthetic_statements(op_margin_pct=22.0, ni_margin_pct=18.0, total_debt=0.0)
    for m_ovr in (1.0, 2.0, 6.0, 55.0, 65.0):
        for g_ovr in (-40.0, 0.0, 25.0, 110.0):
            for sym_case, stmts_case, xl_case, themes_case in (
                ("SYN_FADE_OVR", mat_stmts, "XLK", ()),
                ("SYN_NORM_OVR", idm_stmts, "XLK", ("MEM",)),
                ("SYN_BANK_OVR", _synthetic_statements(equity=4e9), "XLF", ()),
            ):
                res_ovr = vh.build_valuation_harness(
                    symbol=sym_case,
                    name=sym_case,
                    bars=std_bars,
                    spx_bars=spx_bars,
                    us10y_bars=us10y_bars,
                    fundamentals=stmts_case,
                    xl_sector=xl_case,
                    theme_memberships=themes_case,
                    overrides=vh.HarnessOverrides(
                        margin_term=m_ovr,
                        rev_g_base=g_ovr,
                        wacc=11.0,
                        g_term=2.5,
                    ),
                )
                sc0, sc1, sc2 = res_ovr.dcf_harness.scenarios
                assert (
                    sc0.fair_value_per_share <= sc1.fair_value_per_share <= sc2.fair_value_per_share
                ), f"{sym_case} m={m_ovr} g={g_ovr}: {res_ovr.dcf_harness.scenarios}"
                assert (
                    sc0.target_margin_or_roe_pct
                    <= sc1.target_margin_or_roe_pct
                    <= sc2.target_margin_or_roe_pct
                )
                assert sc0.yr1_growth_pct <= sc1.yr1_growth_pct <= sc2.yr1_growth_pct
                for row in res_ovr.dcf_harness.sensitivity_grid:
                    assert (
                        row.low_col_fair_value <= row.base_col_fair_value <= row.high_col_fair_value
                    ), f"{sym_case} m={m_ovr} g={g_ovr} grid row: {row}"

    reit_stmts = _synthetic_statements(
        op_margin_pct=16.0, ni_margin_pct=8.0, ocf_margin_pct=36.0, capex_pct_rev=26.0
    )
    for gt_ovr in (-2.0, -1.5, -0.3, 0.0, 2.8):
        res_reit_ovr = vh.build_valuation_harness(
            symbol="SYN_REIT_OVR",
            name="Synthetic REIT Override Check",
            bars=std_bars,
            spx_bars=spx_bars,
            us10y_bars=us10y_bars,
            fundamentals=reit_stmts,
            xl_sector="XLRE",
            overrides=vh.HarnessOverrides(g_term=gt_ovr, wacc=9.0, rev_g_base=-35.0),
        )
        r0, r1, r2 = res_reit_ovr.dcf_harness.scenarios
        assert r0.fair_value_per_share <= r1.fair_value_per_share <= r2.fair_value_per_share
        for row in res_reit_ovr.dcf_harness.sensitivity_grid:
            assert row.low_col_fair_value <= row.base_col_fair_value <= row.high_col_fair_value

    # Minor Polish (a): `< 8` independent quarters (`quarters=5`) with `>= 300` daily bars
    # MUST keep Pillar 1 `self_5y` unflagged (`median_5y=None`) to match `MultipleBandStats`.
    short_q_stmts = _synthetic_statements(quarters=5, start_year=2025, total_debt=0.0)
    res_short_q = vh.build_valuation_harness(
        symbol="SYN_SHORT_Q",
        name="Synthetic 5Q IPO",
        bars=_bars(dates[-320:], [30.0 + 0.5 * i for i in range(320)]),
        spx_bars=spx_bars[-320:],
        us10y_bars=us10y_bars[-320:],
        fundamentals=short_q_stmts,
        xl_sector="XLK",
    )
    assert res_short_q.bubble_diagnostics.self_5y_expansion.flagged is False
    assert res_short_q.bubble_diagnostics.self_5y_expansion.median_5y is None
    assert res_short_q.bubble_diagnostics.self_5y_expansion.percentile_5y is None


# ---------------------------------------------------------------------------
# 4. HTTP Endpoint: Pure GET, 0 SQLite Writes, 422 Validation, Strict PIT `<= as_of`
# ---------------------------------------------------------------------------


def test_valuation_harness_api_zero_writes_422_overrides_and_strict_pit_causality(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / "harness-api.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))
    app.dependency_overrides[get_now] = lambda: NOW
    memo.clear()

    dates = _weekdays(date(2022, 1, 3), 1220)
    pit_as_of = dates[-40]  # Historical PIT cutoff ~2 months before end of dataset
    stmts = _synthetic_statements(
        quarters=20,
        start_year=2021,
        rev_q_growth=0.04,
        op_margin_pct=11.0,
        ni_margin_pct=6.0,
        sbc_pct_rev=10.0,
        total_debt=0.0,
    )

    conn = connect()
    try:
        store.upsert_instrument(conn, "SPX", "index", "S&P 500")
        store.upsert_instrument(conn, "SPY", "etf", "SPDR S&P 500")
        store.upsert_instrument(conn, "US10Y", "rate", "US 10Y")
        spx_bars_pit = _bars(dates[:-39], [4000.0 + 1.2 * i for i in range(len(dates) - 39)])
        sym_bars_pit = _bars(dates[:-39], [80.0 + 0.05 * i for i in range(len(dates) - 39)])
        us10y_pit = _bars(dates[:-39], [4.10] * (len(dates) - 39))
        store.upsert_bars(conn, "SPX", spx_bars_pit, "synthetic", "2026-09-15T00:00:00Z")
        store.upsert_bars(conn, "SPY", spx_bars_pit, "synthetic", "2026-09-15T00:00:00Z")
        store.upsert_bars(conn, "US10Y", us10y_pit, "synthetic", "2026-09-15T00:00:00Z")

        # Seed only quarters filed <= pit_as_of
        stmts_pit = {
            "income_quarter": [
                r for r in stmts["income_quarter"] if str(r["filingDate"]) <= pit_as_of
            ],
            "cashflow_quarter": [
                r for r in stmts["cashflow_quarter"] if str(r["filingDate"]) <= pit_as_of
            ],
            "balance_quarter": [
                r for r in stmts["balance_quarter"] if str(r["filingDate"]) <= pit_as_of
            ],
            "profile": stmts["profile"],
            "estimates": [],
            "price_target": [],
        }
        _seed_edgar_facts_in_db(conn, "SYN_PIT", stmts_pit)
        store.upsert_bars(conn, "SYN_PIT", sym_bars_pit, "synthetic", "2026-09-15T00:00:00Z")
        store.replace_dividends(
            conn,
            "SYN_PIT",
            dates[0],
            pit_as_of,
            [(dates[-120], 0.25), (dates[-60], 0.25)],
            "synthetic",
            "2026-09-15T00:00:00Z",
        )
        store.upsert_news_briefs(
            conn,
            [
                {
                    "dedup_hash": "a" * 64,
                    "scope": "ticker",
                    "symbol": "SYN_PIT",
                    "pillar": None,
                    "catalyst_type": "earnings",
                    "sentiment": 0,
                    "importance": 3,
                    "title": "SYN_PIT SEC 8-K：Item 2.02 财报业绩",
                    "summary": "SYN_PIT 季度业绩披露。",
                    "tags_json": '["sec-8k","item-2.02"]',
                    "source_name": "SEC 8-K",
                    "source_url": "https://www.sec.gov/Archives/edgar/data/999001/0001/index.htm",
                    "published_at": f"{pit_as_of}T00:00:00Z",
                    "ingested_at": f"{pit_as_of}T01:00:00Z",
                    "expires_at": "2027-06-01T00:00:00Z",
                    "title_en": None,
                    "summary_en": None,
                    "lang": "zh",
                    "translated_at": f"{pit_as_of}T01:00:00Z",
                }
            ],
        )
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()

    def _db_dump() -> list[str]:
        c = sqlite3.connect(db_path)
        try:
            return list(c.iterdump())
        finally:
            c.close()

    try:
        with TestClient(app) as client:
            dump_before = _db_dump()
            r_pit_before = client.get(f"/api/valuation/harness/SYN_PIT?as_of={pit_as_of}")
            assert r_pit_before.status_code == 200
            body_before = r_pit_before.json()
            assert body_before["schema_version"] == "tb.valuation_harness/1"
            assert body_before["archetype"]["archetype"] == "INFLECTION_COMPOUNDER"
            assert body_before["estimates_status"]["status"] == "missing_consensus"
            assert len(body_before["recent_catalysts"]) == 1
            assert body_before["recent_catalysts"][0]["source_name"] == "SEC 8-K"

            # Second identical call hits `memo.remember_obj`, AND override call runs statelessly;
            # BOTH must leave SQLite dump 100% unchanged (0 SQLite writes inside GET!).
            r_cached = client.get(f"/api/valuation/harness/SYN_PIT?as_of={pit_as_of}")
            assert r_cached.status_code == 200
            assert r_cached.json() == body_before

            r_ovr = client.get(
                f"/api/valuation/harness/SYN_PIT?as_of={pit_as_of}&fwd_eps=3.50&wacc=9.5&g_term=2.5"
            )
            assert r_ovr.status_code == 200
            ovr_body = r_ovr.json()
            assert ovr_body["estimates_status"]["status"] == "user_override"
            assert ovr_body["applied_overrides"] == {"fwd_eps": 3.5, "wacc": 9.5, "g_term": 2.5}
            assert ovr_body["scorecard"]["forward_pe"] is not None
            assert _db_dump() == dump_before

            # Strict 422 validation on bad symbol, bad date, bounds & g_term >= wacc - 0.5
            for bad_url in (
                "/api/valuation/harness/BAD!SYM",
                "/api/valuation/harness/SYN_PIT?as_of=not-a-date",
                "/api/valuation/harness/SYN_PIT?fwd_eps=-1.0",
                "/api/valuation/harness/SYN_PIT?fwd_rev=0",
                "/api/valuation/harness/SYN_PIT?wacc=2.0",
                "/api/valuation/harness/SYN_PIT?wacc=8.0&g_term=7.6",  # g_term >= wacc - 0.5
                f"/api/valuation/harness/SYN_PIT?as_of={pit_as_of}&g_term=3.5",  # > 3.0% cap
                "/api/valuation/harness/SYN_PIT?margin_term=90.0",
            ):
                assert client.get(bad_url).status_code == 422, f"Expected 422 for {bad_url}"

            # Backward-compatible legacy endpoints stay 100% functional
            assert client.get("/api/screens/valuation?symbols=SYN_PIT").status_code == 200
            assert client.get("/api/valuation/history/SYN_PIT").status_code == 200
            assert (
                client.post(
                    "/api/valuation/calc",
                    json={
                        "symbol": "SYN_PIT",
                        "method": "ev_sales",
                        "bear": 4.0,
                        "base": 6.0,
                        "bull": 8.0,
                    },
                ).status_code
                == 200
            )

            # Now mutate future data strictly AFTER `pit_as_of` (10x price jump, 9.5% US10Y,
            # massive future revenue filing, future dividend, future consensus, future 8-K)
            conn2 = connect()
            try:
                future_dates = dates[-39:]
                store.upsert_bars(
                    conn2,
                    "SYN_PIT",
                    _bars(future_dates, [999.0] * len(future_dates)),
                    "synthetic",
                    "2026-11-06T00:00:00Z",
                )
                store.upsert_bars(
                    conn2,
                    "SPX",
                    _bars(future_dates, [9000.0] * len(future_dates)),
                    "synthetic",
                    "2026-11-06T00:00:00Z",
                )
                store.upsert_bars(
                    conn2,
                    "US10Y",
                    _bars(future_dates, [9.50] * len(future_dates)),
                    "synthetic",
                    "2026-11-06T00:00:00Z",
                )
                future_filed = future_dates[-1]
                store.upsert_financial_facts(
                    conn2,
                    [
                        ef.FinancialFact(
                            "SYN_PIT",
                            "0000999001",
                            "us-gaap",
                            "Revenues",
                            "2026-07-01",
                            "2026-09-30",
                            99_000_000_000.0,
                            "USD",
                            "10-Q",
                            "0000999001-26-999999",
                            future_filed,
                        ),
                        ef.FinancialFact(
                            "SYN_PIT",
                            "0000999001",
                            "us-gaap",
                            "WeightedAverageNumberOfDilutedSharesOutstanding",
                            "2026-07-01",
                            "2026-09-30",
                            100_000_000.0,
                            "shares",
                            "10-Q",
                            "0000999001-26-999999",
                            future_filed,
                        ),
                    ],
                )
                store.replace_dividends(
                    conn2,
                    "SYN_PIT",
                    dates[0],
                    future_dates[-1],
                    [(dates[-120], 0.25), (dates[-60], 0.25), (future_dates[5], 50.0)],
                    "synthetic",
                    "2026-11-06T00:00:00Z",
                )
                store.upsert_estimate_snapshots(
                    conn2,
                    "SYN_PIT",
                    future_dates[2],
                    [
                        {
                            "date": "2027-12-31",
                            "epsAvg": 88.0,
                            "revenueAvg": 500_000_000_000.0,
                            "numAnalystsEps": 20,
                        }
                    ],
                    "2026-11-06T00:00:00Z",
                    source="yahoo",
                )
                # Defect 3 regression: insert 70 (> 60!) future ticker news briefs PLUS a
                # same-day future timestamp (`2026-11-06T23:30:00Z` > `NOW = 15:00:00Z`).
                # SQL `until_iso` filtering MUST preserve historical `recent_catalysts` (len == 1)
                # and MUST prevent future same-day timestamps from leaking in live mode!
                future_briefs = [
                    {
                        "dedup_hash": f"{idx:064x}",
                        "scope": "ticker",
                        "symbol": "SYN_PIT",
                        "pillar": None,
                        "catalyst_type": "guidance",
                        "sentiment": 0,
                        "importance": 2,
                        "title": f"FUTURE 8-K #{idx} MUST NOT LEAK",
                        "summary": "Future filing.",
                        "tags_json": '["sec-8k"]',
                        "source_name": "SEC 8-K",
                        "source_url": (
                            f"https://www.sec.gov/Archives/edgar/data/999001/{idx:04d}/index.htm"
                        ),
                        "published_at": (
                            f"{future_dates[idx % len(future_dates)]}T{idx % 20:02d}:00:00Z"
                        ),
                        "ingested_at": f"{future_dates[idx % len(future_dates)]}T21:00:00Z",
                        "expires_at": "2027-06-01T00:00:00Z",
                        "title_en": None,
                        "summary_en": None,
                        "lang": "zh",
                        "translated_at": f"{future_dates[idx % len(future_dates)]}T21:00:00Z",
                    }
                    for idx in range(1, 71)
                ]
                future_briefs.append(
                    {
                        "dedup_hash": "f" * 64,
                        "scope": "ticker",
                        "symbol": "SYN_PIT",
                        "pillar": None,
                        "catalyst_type": "sector",
                        "sentiment": 0,
                        "importance": 3,
                        "title": "SAME-DAY FUTURE TIMESTAMP MUST NOT LEAK",
                        "summary": "Published at 23:30Z > NOW 15:00Z.",
                        "tags_json": '["longbridge-news"]',
                        "source_name": "Longbridge",
                        "source_url": "https://example.com/future-same-day",
                        "published_at": "2026-11-06T23:30:00Z",
                        "ingested_at": "2026-11-06T23:31:00Z",
                        "expires_at": "2027-06-01T00:00:00Z",
                        "title_en": None,
                        "summary_en": None,
                        "lang": "zh",
                        "translated_at": "2026-11-06T23:31:00Z",
                    }
                )
                store.upsert_news_briefs(conn2, future_briefs)
                store.bump_generation(conn2)
                conn2.commit()
            finally:
                conn2.close()

            memo.clear()
            r_pit_after = client.get(f"/api/valuation/harness/SYN_PIT?as_of={pit_as_of}")
            assert r_pit_after.status_code == 200
            assert r_pit_after.json() == body_before
            assert len(r_pit_after.json()["recent_catalysts"]) == 1

            # Live mode (`NOW = 2026-11-06T15:00:00Z`) must exclude `2026-11-06T23:30:00Z`!
            r_live = client.get("/api/valuation/harness/SYN_PIT")
            assert r_live.status_code == 200
            live_titles = [c["title"] for c in r_live.json()["recent_catalysts"]]
            assert "SAME-DAY FUTURE TIMESTAMP MUST NOT LEAK" not in live_titles
    finally:
        app.dependency_overrides.clear()
        memo.clear()


# ---------------------------------------------------------------------------
# 5. Zero-Scraper SEC `8-K` Extractor & Opt-In Longbridge Ticker `"news"` Scope
# ---------------------------------------------------------------------------


def test_sec_8k_item_extractor_and_opt_in_longbridge_ticker_news(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / "catalysts.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))

    cik_int = 777123
    cik_str = str(cik_int).zfill(10)

    def _edgar_handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/files/company_tickers.json"):
            return httpx.Response(
                200,
                json={
                    "0": {"cik_str": cik_int, "ticker": "SYMC", "title": "Synthetic Catalyst Corp"}
                },
            )
        elif path.endswith(f"/submissions/CIK{cik_str}.json"):
            return httpx.Response(
                200,
                json={
                    "cik": str(cik_int),
                    "name": "Synthetic Catalyst Corp",
                    "sic": "7372",
                    "sicDescription": "Prepackaged Software",
                    "filings": {
                        "recent": {
                            "form": ["8-K", "8-K/A", "8-K", "8-K", "10-Q"],
                            "accessionNumber": [
                                "0000777123-26-000010",
                                "0000777123-26-000009",
                                "0000777123-26-000008",
                                "0000777123-25-000001",  # > 180d old -> ignored
                                "0000777123-26-000005",
                            ],
                            "filingDate": [
                                "2026-10-28",
                                "2026-09-15",
                                "2026-10-01",
                                "2025-12-01",
                                "2026-08-10",
                            ],
                            "items": [
                                ["2.02", "7.01", "9.01"],  # list format
                                "1.01, 5.02",  # comma-string format
                                ["9.01"],  # exhibit-only wrapper -> ignored
                                ["2.01"],  # >180d old -> ignored
                                [],
                            ],
                            "primaryDocument": [
                                "q3-earnings-8k.htm",
                                "agreement-8ka.htm",
                                "exhibit.htm",
                                "old.htm",
                                "q2-10q.htm",
                            ],
                        }
                    },
                },
            )
        elif path.endswith(f"/api/xbrl/companyfacts/CIK{cik_str}.json"):
            return httpx.Response(
                200,
                json={
                    "cik": cik_int,
                    "entityName": "Synthetic Catalyst Corp",
                    "facts": {
                        "us-gaap": {
                            "Revenues": {
                                "units": {
                                    "USD": [
                                        {
                                            "start": "2026-04-01",
                                            "end": "2026-06-30",
                                            "val": 100_000_000,
                                            "accn": "0000777123-26-000005",
                                            "form": "10-Q",
                                            "filed": "2026-08-10",
                                        }
                                    ]
                                }
                            }
                        }
                    },
                },
            )
        else:
            return httpx.Response(404)

    edgar_http = httpx.Client(
        base_url="https://data.sec.gov", transport=httpx.MockTransport(_edgar_handler)
    )
    limiter = edgar.EdgarRateLimiter(rate_per_sec=10.0, sleeper=lambda _: None)

    conn = connect()
    try:
        store.upsert_instrument(conn, "SYMC", "stock", "Synthetic Catalyst Corp")
        store.upsert_bars(
            conn,
            "SYMC",
            _bars(["2026-11-04", "2026-11-05"], [50.0, 52.0]),
            "synthetic",
            "2026-11-05T00:00:00Z",
        )
        conn.commit()

        res_edgar = refresh_fundamentals_edgar(
            conn, edgar_http, ["SYMC"], NOW, edgar_limiter=limiter
        )
        assert len(res_edgar) == 1
        assert res_edgar[0].status == "updated"

        rows_8k = store.list_news_briefs(conn, scope="ticker", symbol="SYMC", limit=20)
        assert len(rows_8k) == 2
        titles = [str(r["title"]) for r in rows_8k]
        assert any("Item 2.02 财报业绩" in t and "Item 7.01 Reg FD 指引" in t for t in titles)
        assert any(
            "8-K/A" in t and "Item 1.01 重大协议" in t and "Item 5.02 高管变动" in t for t in titles
        )
        assert all(str(r["source_name"]) == "SEC 8-K" for r in rows_8k)

        # Opt-in `"news"` scope: 1st call invokes LB CLI, 2nd call within 4h hits TTL!
        lb_calls: list[list[str]] = []

        def _fake_lb_cli(cmd: list[str]) -> str:
            lb_calls.append(cmd)
            return json.dumps(
                [
                    {
                        "title": "SYMC announces new cloud architecture partnership",
                        "summary": "Expanded enterprise distribution.",
                        "url": "https://example.com/news/symc-1",
                        "published_at": "2026-11-05T18:00:00Z",
                    }
                ]
            )

        r_news_1 = refresh_single_symbols(
            conn,
            ["SYMC"],
            NOW,
            scopes=("news",),
            lb_news_runner=_fake_lb_cli,
        )
        assert r_news_1.results[0].status == "updated"
        assert r_news_1.results[0].news_status == "updated"
        assert r_news_1.results[0].news_count == 1
        assert len(lb_calls) == 1

        # Within 4h TTL (+2 hours) without force -> zero new CLI call!
        r_news_ttl = refresh_single_symbols(
            conn,
            ["SYMC"],
            NOW + timedelta(hours=2),
            scopes=("news",),
            lb_news_runner=_fake_lb_cli,
        )
        assert r_news_ttl.results[0].news_status == "unchanged"
        assert len(lb_calls) == 1

        # Minor Polish (b): Hyphen share-class tickers (`BRK-B`) normalize to `BRK.B.US`!
        store.upsert_instrument(conn, "BRK-B", "stock", "Berkshire Hathaway Class B")
        store.upsert_bars(
            conn,
            "BRK-B",
            _bars(["2026-11-04", "2026-11-05"], [450.0, 452.0]),
            "synthetic",
            "2026-11-05T00:00:00Z",
        )
        conn.commit()
        r_brkb = refresh_single_symbols(
            conn,
            ["BRK-B"],
            NOW,
            scopes=("news",),
            lb_news_runner=_fake_lb_cli,
        )
        assert r_brkb.results[0].news_status == "updated"
        assert lb_calls[-1] == ["news", "BRK.B.US", "--format", "json"]

        # CLI offline (raises OSError) -> graceful non-fatal fallback (`skipped`, never `failed`)!
        def _offline_lb_cli(_cmd: list[str]) -> str:
            raise FileNotFoundError("longbridge binary not installed")

        r_offline = refresh_single_symbols(
            conn,
            ["SYMC"],
            NOW + timedelta(hours=6),
            scopes=("news",),
            lb_news_runner=_offline_lb_cli,
        )
        assert r_offline.results[0].status == "unchanged"
        assert r_offline.results[0].news_status == "skipped"
        assert "已优雅跳过" in (r_offline.results[0].message or "")
    finally:
        edgar_http.close()
        conn.close()
