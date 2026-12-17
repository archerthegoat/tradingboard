"""Wave C1 unit & integration tests:
1. 2-Plane 4-Pillar Descriptive Telemetry + Slow-Cycle Footnote (`domain/market.py`)
2. 252-day Breadth History expansion (`domain/breadth.py`, `/api/screens/breadth`)
3. Multi-Year Interactive Macro Charts, Honest Fed Balance Sheet, 36-ETF Cross-Asset Scoreboard
   (single-window GARCH + memo cache), & Daily Vol Drilldown (`/api/screens/macro-charts*`)
4. Historical Co-Occurrence Lookup Table with PIT causality & unpromoted OOS redaction
   (`/api/events/{event_id}/co-occurrence`)
5. Zero-404 Global Quick Fact & Auto-Peers Fallback (`/api/screens/quick-fact/{symbol}`)

100% synthetic offline fixtures (zero network, zero production DB touches).
"""

from __future__ import annotations

import json
import math
import random
import sqlite3
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.data import store
from app.db import connect, init_db, reset_init_cache
from app.deps import get_now
from app.domain import breadth as breadth_domain
from app.domain import calendar as cal
from app.domain import events_validation as ev_val
from app.domain import market as market_domain
from app.domain import quant_math as qm
from app.domain.bars import Bar
from app.domain.edgar_facts import FinancialFact
from app.main import app
from app.screens import breadth as breadth_screen_mod
from app.screens import events as events_screen
from app.screens import market as market_screen_mod
from app.screens import memo

NOW = datetime(2026, 11, 30, 15, 0, tzinfo=UTC)


def _nyse_days(count: int, end_day: date = date(2026, 11, 20)) -> list[str]:
    out: list[str] = []
    cur = end_day
    while len(out) < count:
        if cal.is_nyse_trading_day(cur):
            out.append(cur.isoformat())
        else:
            pass
        cur -= timedelta(days=1)
    out.reverse()
    return out


def _wednesdays(count: int, end_day: date = date(2026, 11, 18)) -> list[str]:
    cur = end_day
    while cur.weekday() != 2:
        cur -= timedelta(days=1)
    out = [(cur - timedelta(days=7 * i)).isoformat() for i in range(count)]
    out.reverse()
    return out


def _seed_bars(
    conn: sqlite3.Connection,
    symbol: str,
    days: list[str],
    closes: list[float],
    *,
    kind: str = "etf",
    name: str | None = None,
    volume: float = 2_000_000.0,
) -> None:
    store.upsert_instrument(conn, symbol, kind, name or symbol)
    bars = [
        Bar(d, c * 0.998, c * 1.008, c * 0.992, c, volume)
        for d, c in zip(days, closes, strict=True)
    ]
    store.upsert_bars(conn, symbol, bars, "synthetic", "2026-11-20T22:00:00+00:00")


def _seed_sec_facts(
    conn: sqlite3.Connection,
    symbol: str,
    as_of_day: str,
    *,
    shares: float = 1_000_000_000.0,
    q_rev: float = 25_000_000_000.0,
    q_gp: float = 12_000_000_000.0,
    q_ni: float = 5_000_000_000.0,
    q_cfo: float = 6_000_000_000.0,
    q_capex: float = 1_000_000_000.0,
    cash: float = 20_000_000_000.0,
    debt: float = 10_000_000_000.0,
) -> None:
    cik = f"0000{abs(hash(symbol)) % 899999 + 100000}"
    end_anchor = date.fromisoformat(as_of_day) - timedelta(days=35)
    facts: list[FinancialFact] = []
    for q in range(16):
        q_end = end_anchor - timedelta(days=91 * (15 - q))
        q_start = q_end - timedelta(days=89)
        filed = q_end + timedelta(days=25)
        accn = f"0001-{symbol}-Q{q:02d}"
        s_iso, e_iso, f_iso = q_start.isoformat(), q_end.isoformat(), filed.isoformat()
        scale = 1.0 + 0.02 * q
        for concept, val, unit, st in (
            ("Revenues", q_rev * scale, "USD", s_iso),
            ("GrossProfit", q_gp * scale, "USD", s_iso),
            ("NetIncomeLoss", q_ni * scale, "USD", s_iso),
            ("OperatingIncomeLoss", q_ni * 1.25 * scale, "USD", s_iso),
            ("NetCashProvidedByUsedInOperatingActivities", q_cfo * scale, "USD", s_iso),
            ("PaymentsToAcquirePropertyPlantAndEquipment", q_capex * scale, "USD", s_iso),
            ("WeightedAverageNumberOfDilutedSharesOutstanding", shares, "shares", s_iso),
            ("EntityCommonStockSharesOutstanding", shares, "shares", ""),
            ("CashAndCashEquivalentsAtCarryingValue", cash, "USD", ""),
            ("LongTermDebt", debt, "USD", ""),
            ("StockholdersEquity", 60_000_000_000.0, "USD", ""),
        ):
            tax = "dei" if concept == "EntityCommonStockSharesOutstanding" else "us-gaap"
            facts.append(
                FinancialFact(symbol, cik, tax, concept, st, e_iso, val, unit, "10-Q", accn, f_iso)
            )
    store.upsert_financial_facts(conn, facts)
    store.upsert_edgar_submission(
        conn,
        symbol=symbol,
        cik=cik,
        entity_name=f"{symbol} Inc.",
        sic="3571",
        sic_description="Electronic Computers",
        latest_form="10-Q",
        latest_accn=facts[-1].accn,
        latest_filed=facts[-1].filed,
        is_ifrs_20f=False,
        checked_at="2026-11-20T22:00:00+00:00",
        facts_synced_accn=facts[-1].accn,
        facts_synced_at="2026-11-20T22:00:00+00:00",
    )


@pytest.fixture
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "v5_c1.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))
    reset_init_cache()
    memo.clear()
    events_screen.clear_sector_fundamental_cache()
    app.dependency_overrides[get_now] = lambda: NOW
    init_db(db_path)
    with TestClient(app) as client:
        yield client, db_path
    app.dependency_overrides.clear()
    memo.clear()
    events_screen.clear_sector_fundamental_cache()
    reset_init_cache()


# ---------------------------------------------------------------------------
# 1. 2-Plane 4-Pillar Descriptive Telemetry + Slow-Cycle Footnote
# ---------------------------------------------------------------------------


def test_four_pillars_surfaces_real10y_move_usdjpy_skew_and_slow_cycle_footnote(
    isolated_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, db_path = isolated_env
    days = _nyse_days(260, date(2026, 11, 20))
    weds = _wednesdays(40, date(2026, 11, 18))
    constituents = [f"SYN{i:02d}" for i in range(20)]
    monkeypatch.setattr(market_screen_mod, "_spx_members", lambda: constituents)

    conn = connect(db_path)
    try:
        _seed_bars(conn, "SPX", days, [5000.0 + i * 2.0 for i in range(260)], kind="index")
        _seed_bars(conn, "SPY", days, [500.0 + i * 0.2 for i in range(260)], kind="etf")
        _seed_bars(conn, "QQQ", days, [440.0 + i * 0.25 for i in range(260)], kind="etf")
        _seed_bars(conn, "RSP", days, [170.0 + i * 0.08 for i in range(260)], kind="etf")
        _seed_bars(conn, "VIX", days, [15.0] * 259 + [28.0], kind="index")
        _seed_bars(conn, "HYG", days, [80.0] * 260, kind="etf")
        _seed_bars(conn, "IEF", days, [95.0] * 260, kind="etf")
        _seed_bars(conn, "US10Y", days, [4.25] * 260, kind="rate")
        _seed_bars(conn, "MOVE", days, [95.0] * 259 + [135.0], kind="index")
        _seed_bars(conn, "USDJPY", days, [152.0] * 255 + [145.0] * 5, kind="fx")
        for idx, sym in enumerate(constituents):
            step = 0.2 if idx < 16 else -0.15
            _seed_bars(conn, sym, days, [80.0 + step * i for i in range(260)], kind="stock")

        store.upsert_series(conn, "CBOE_VIX3M", [(d, 22.0) for d in days], "cboe", "t")
        store.upsert_series(conn, "CBOE_SKEW", [(d, 146.5) for d in days], "cboe", "t")
        store.upsert_series(conn, "HY_OAS", [(d, 3.2) for d in days], "fred", "t")
        # REAL10Y jumps +0.60pp over trailing 63 sessions (ends at 2.40% on T-1)
        real_vals = [1.80] * 200 + [2.40] * 60
        store.upsert_series(conn, "REAL10Y", list(zip(days, real_vals, strict=True)), "fred", "t")
        store.upsert_series(conn, "SOFR", [(d, 4.38) for d in days[:-1]], "fred", "t")
        store.upsert_series(conn, "IORB", [(d, 4.40) for d in days], "fred", "t")
        store.upsert_series(conn, "RPONTSYD", [(d, 0.0) for d in days[:-1]], "fred", "t")
        store.upsert_series(conn, "RRPONTSYD", [(d, 85.0) for d in days[:-1]], "fred", "t")
        store.upsert_series(conn, "WRESBAL", [(d, 3_250_000.0) for d in weds], "fred", "t")
        # Monthly Shiller CAPE with 65 monthly points ending 2026-09-01 (causally available Oct 15)
        cape_pts: list[tuple[str, float]] = []
        y, m = 2021, 5
        for k in range(65):
            cape_pts.append((f"{y:04d}-{m:02d}-01", 25.0 + 0.15 * k))
            m += 1
            if m > 12:
                m = 1
                y += 1
            else:
                pass
        store.upsert_series(conn, "SPX_CAPE", cape_pts, "shiller", "t")
        conn.commit()
    finally:
        conn.close()

    resp = client.get("/api/screens/market")
    assert resp.status_code == 200
    body = resp.json()

    fp = body["four_pillars"]
    assert fp is not None
    assert fp["provenance"] == "descriptive_telemetry"
    assert fp["as_of"] == days[-1]
    assert [p["key"] for p in fp["pillars"]] == [
        "trend_breadth",
        "vol_tail",
        "credit_funding",
        "rates_carry",
    ]

    # Verify ZERO prescriptive/advisory dead wording inside active radar & slow-cycle footnote
    radar_json = json.dumps({"fp": fp, "sc": body["slow_cycle_footnote"]}, ensure_ascii=False)
    for forbidden in ("可以主动做", "保持保守"):
        assert forbidden not in radar_json

    # Pillar 1: trend_breadth
    tb_metrics = {m["key"]: m for m in fp["trend_breadth"]["metrics"]}
    assert tb_metrics["SPY_VS_MA200"]["value"] is not None
    assert tb_metrics["QQQ_VS_MA200"]["value"] is not None
    assert tb_metrics["SPX_ABOVE_50DMA"]["value"] == pytest.approx(80.0)
    assert tb_metrics["SPX_ABOVE_200DMA"]["value"] == pytest.approx(80.0)
    assert tb_metrics["RSP_SPY_1M"]["value"] is not None

    # Pillar 2: vol_tail
    vt_metrics = {m["key"]: m for m in fp["vol_tail"]["metrics"]}
    assert fp["vol_tail"]["state"] == "high"
    assert vt_metrics["VIX"]["value"] == pytest.approx(28.0)
    assert vt_metrics["VIX_RATIO"]["value"] == pytest.approx(28.0 / 22.0, abs=1e-3)
    assert vt_metrics["SKEW"]["value"] == pytest.approx(146.5)
    assert "inverted_tail" in (vt_metrics["TAIL_RISK_STATE"]["detail"] or "")

    # Pillar 3: credit_funding
    cf_metrics = {m["key"]: m for m in fp["credit_funding"]["metrics"]}
    assert cf_metrics["HY_OAS"]["value"] == pytest.approx(3.2)
    assert cf_metrics["HYG_IEF"]["value"] == pytest.approx(80.0 / 95.0, abs=1e-3)
    assert cf_metrics["SOFR_IORB_5D_MEDIAN"]["value"] == pytest.approx(-2.0)
    assert cf_metrics["FUNDING_STATE"]["detail"] == "ample"

    # Pillar 4: rates_carry (previously missing/filtered!)
    rc = fp["rates_carry"]
    rc_metrics = {m["key"]: m for m in rc["metrics"]}
    assert rc["state"] == "high"
    assert rc_metrics["US10Y"]["value"] == pytest.approx(4.25)
    assert rc_metrics["REAL10Y"]["value"] == pytest.approx(2.40)
    assert rc_metrics["DELTA_REAL10Y_63D"]["value"] == pytest.approx(0.60)
    assert rc_metrics["MOVE"]["value"] == pytest.approx(135.0)
    assert rc_metrics["USDJPY"]["value"] == pytest.approx(145.0)
    assert rc_metrics["USDJPY"]["state"] == "high"

    # Slow-cycle footnote: CAPE + SPX ERP tagged non-timing
    sc = body["slow_cycle_footnote"]
    assert sc is not None
    assert sc["provenance"] == "slow_cycle_context"
    assert sc["timing_eligible"] is False
    expected_cape = round(25.0 + 0.15 * 64, 2)
    assert sc["cape"] == pytest.approx(expected_cape)
    assert sc["cape_percentile"] is not None
    assert sc["spx_erp_pct"] == pytest.approx(round(100.0 / expected_cape - 2.40, 2), abs=0.01)


def test_four_pillars_and_slow_cycle_10x_future_shock_invariance() -> None:
    days = _nyse_days(280, date(2026, 11, 20))
    as_of = days[-25]

    base = {
        "spx": [(d, 5000.0 + i) for i, d in enumerate(days)],
        "spy": [(d, 500.0 + 0.1 * i) for i, d in enumerate(days)],
        "qqq": [(d, 440.0 + 0.12 * i) for i, d in enumerate(days)],
        "rsp": [(d, 170.0 + 0.05 * i) for i, d in enumerate(days)],
        "vix": [(d, 15.0 + (i % 4)) for i, d in enumerate(days)],
        "vix3m": [(d, 18.0) for d in days],
        "skew": [(d, 135.0) for d in days],
        "hy_oas": [(d, 3.1 + 0.001 * i) for i, d in enumerate(days)],
        "hyg_ief": [(d, 0.85) for d in days],
        "us10y": [(d, 4.1) for d in days],
        "real10y": [(d, 1.7 + 0.001 * i) for i, d in enumerate(days)],
        "move": [(d, 92.0) for d in days],
        "usdjpy": [(d, 150.0) for d in days],
    }
    shocked = {}
    for key, pts in base.items():
        rule: cal.AvailRule = "t1" if key in {"hy_oas", "real10y"} else "t0"
        shocked[key] = [(d, v * 10.0 if cal.available_on(d, rule) > as_of else v) for d, v in pts]

    fp_clean = market_domain.evaluate_four_pillars(as_of=as_of, **base)
    fp_shock = market_domain.evaluate_four_pillars(as_of=as_of, **shocked)
    assert fp_clean == fp_shock

    cape_clean = [("2026-07-01", 32.0), ("2026-08-01", 33.0), ("2026-10-01", 35.0)]
    cape_shock = [
        (d, 999.0 if cal.available_on(d, "monthly_next_15th") > as_of else v) for d, v in cape_clean
    ]
    sc_clean = market_domain.build_slow_cycle_footnote(cape_clean, base["real10y"], as_of=as_of)
    sc_shock = market_domain.build_slow_cycle_footnote(cape_shock, shocked["real10y"], as_of=as_of)
    assert sc_clean == sc_shock


# ---------------------------------------------------------------------------
# 2. 252d Breadth History Expansion
# ---------------------------------------------------------------------------


def test_breadth_history_expanded_to_252_sessions(
    isolated_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert breadth_domain.HISTORY_DAYS == 252
    client, db_path = isolated_env
    days = _nyse_days(300, date(2026, 11, 20))
    constituents = [f"BRD{i:02d}" for i in range(20)]
    monkeypatch.setattr(breadth_screen_mod, "_spx_constituents", lambda: tuple(constituents))

    conn = connect(db_path)
    try:
        _seed_bars(conn, "SPY", days, [500.0 + 0.1 * i for i in range(300)], kind="etf")
        for idx, sym in enumerate(constituents):
            _seed_bars(
                conn,
                sym,
                days,
                [50.0 + (0.15 if idx < 15 else -0.05) * i for i in range(300)],
                kind="stock",
            )
        conn.commit()
    finally:
        conn.close()

    resp = client.get("/api/screens/breadth")
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["history"]) == 252
    assert body["history"][-1]["date"] == days[-1]
    assert body["history"][0]["date"] == days[-252]


# ---------------------------------------------------------------------------
# 3. Multi-Year Macro Charts, Honest Fed BS, 36-ETF Scoreboard & Vol Drilldown
# ---------------------------------------------------------------------------


def test_macro_charts_ranges_honest_fed_bs_credit_percentiles_and_no_net_liq(
    isolated_env,
) -> None:
    client, db_path = isolated_env
    days = _nyse_days(1350, date(2026, 11, 20))
    weds = _wednesdays(265, date(2026, 11, 18))

    conn = connect(db_path)
    try:
        spx_vals = [
            3500.0 + i * 1.8 - (450.0 if 700 <= i <= 760 else 0.0) for i in range(len(days))
        ]
        vix_vals = [32.0 if 700 <= i <= 760 else 15.0 for i in range(len(days))]
        hy_vals = [5.8 if 700 <= i <= 760 else 3.1 + (i % 15) * 0.04 for i in range(len(days))]
        baa_vals = [2.8 if 700 <= i <= 760 else 1.55 for i in range(len(days))]

        _seed_bars(conn, "SPX", days, spx_vals, kind="index")
        _seed_bars(conn, "VIX", days, vix_vals, kind="index")
        _seed_bars(conn, "US3M", days, [4.5 - 0.0005 * i for i in range(len(days))], kind="rate")
        _seed_bars(conn, "US10Y", days, [3.8 + 0.0004 * i for i in range(len(days))], kind="rate")
        _seed_bars(conn, "US30Y", days, [4.1 + 0.0004 * i for i in range(len(days))], kind="rate")

        store.upsert_series(conn, "CBOE_VIX3M", [(d, 20.0) for d in days], "cboe", "t")
        store.upsert_series(
            conn,
            "US2Y",
            [(d, 4.1 - 0.0002 * i) for i, d in enumerate(days)],
            "fred",
            "t",
        )
        store.upsert_series(conn, "HY_OAS", list(zip(days, hy_vals, strict=True)), "fred", "t")
        store.upsert_series(conn, "BAA10Y", list(zip(days, baa_vals, strict=True)), "fred", "t")
        store.upsert_series(
            conn, "WALCL", [(d, 7_200_000.0 - i * 3_000.0) for i, d in enumerate(weds)], "fred", "t"
        )
        store.upsert_series(
            conn,
            "WRESBAL",
            [(d, 3_300_000.0 - i * 500.0) for i, d in enumerate(weds)],
            "fred",
            "t",
        )
        store.upsert_series(
            conn,
            "WDTGAL",
            [(d, 700_000.0 + (i % 8) * 10_000.0) for i, d in enumerate(weds)],
            "fred",
            "t",
        )
        # RRPONTSYD is in Billions USD (150.0 bn -> 0.15 T)
        store.upsert_series(conn, "RRPONTSYD", [(d, 150.0) for d in days], "fred", "t")
        conn.commit()
    finally:
        conn.close()

    # Structural honest Fed balance sheet guard: ZERO net_liq symbols in domain or screen!
    assert not any("net_liq" in name.lower() for name in dir(market_domain))
    assert not any("net_liq" in name.lower() for name in dir(market_screen_mod))

    counts: dict[str, int] = {}
    for rng in ("3M", "6M", "1Y", "3Y", "5Y", "MAX"):
        res = client.get("/api/screens/macro-charts", params={"range": rng})
        assert res.status_code == 200
        body = res.json()
        assert body["range"] == rng
        assert body["as_of"] == days[-1]
        counts[rng] = len(body["spx_regime"]["dates"])
        # On 3M/6M/1Y/3Y ranges, SMA200 is pre-computed on full history so day 0 is populated!
        if rng in ("3M", "6M", "1Y", "3Y"):
            assert body["spx_regime"]["sma200"][0] is not None
        else:
            assert body["spx_regime"]["sma200"][-1] is not None
        assert len(body["spx_regime"]["regime_zones"]) >= 1
        assert body["spx_regime"]["regime_zones"][0]["start"] == body["spx_regime"]["dates"][0]
        assert body["spx_regime"]["regime_zones"][-1]["end"] == body["spx_regime"]["dates"][-1]
        assert "net_liq" not in res.text.lower()

    assert counts["3M"] < counts["6M"] < counts["1Y"] < counts["3Y"] < counts["5Y"] <= counts["MAX"]

    body_5y = client.get("/api/screens/macro-charts", params={"range": "5Y"}).json()
    yc = body_5y["yield_curve"]
    assert yc["tenors"] == ["3M", "2Y", "5Y", "10Y", "30Y"]
    assert yc["today"][2] is None  # 5Y unseeded -> honestly None (never interpolated!)
    assert yc["today"][0] is not None and yc["today"][1] is not None
    assert yc["today"][3] is not None and yc["today"][4] is not None
    assert yc["ago_1m"][3] is not None and yc["ago_1y"][3] is not None
    assert len(yc["spread_dates"]) > 500
    assert any(v is not None for v in yc["spread_2s10s"])
    assert any(v is not None for v in yc["spread_3m10s"])

    # Credit spreads expanding percentiles monotonic & anti-lookahead
    cs = body_5y["credit_spreads"]
    assert len(cs["dates"]) > 500
    for p20, p50, p80 in zip(cs["hy_oas_p20"], cs["hy_oas_p50"], cs["hy_oas_p80"], strict=True):
        if p20 is not None and p50 is not None and p80 is not None:
            assert p20 <= p50 <= p80
        else:
            pass

    # Honest Fed balance sheet components in $T
    fbs = body_5y["fed_balance_sheet"]
    assert set(fbs) == {"dates", "walcl_t", "wresbal_t", "wdtgal_t", "rrpontsyd_t", "spx_close"}
    assert len(fbs["dates"]) > 100
    latest_walcl = next(v for v in reversed(fbs["walcl_t"]) if v is not None)
    latest_res = next(v for v in reversed(fbs["wresbal_t"]) if v is not None)
    latest_tga = next(v for v in reversed(fbs["wdtgal_t"]) if v is not None)
    latest_rrp = next(v for v in reversed(fbs["rrpontsyd_t"]) if v is not None)
    assert 6.0 < latest_walcl < 8.0
    assert 3.0 < latest_res < 3.5
    assert 0.5 < latest_tga < 1.0
    assert latest_rrp == pytest.approx(0.15)  # 150.0 bn -> 0.15 T

    # Causal 10x future shock invariance on credit expanding quantiles & Fed BS H.4.1
    cutoff = days[-60]
    hy_clean = list(zip(days, hy_vals, strict=True))
    hy_shock = [(d, 99.0 if cal.available_on(d, "t1") > cutoff else v) for d, v in hy_clean]
    assert market_domain.build_credit_spreads_series(
        hy_oas=hy_clean, baa10y=[], as_of=cutoff
    ) == market_domain.build_credit_spreads_series(hy_oas=hy_shock, baa10y=[], as_of=cutoff)


def test_macro_charts_cross_asset_36_single_garch_memo_and_vol_drilldown(
    isolated_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, db_path = isolated_env
    days = _nyse_days(320, date(2026, 11, 20))
    rng = random.Random(20261214)

    conn = connect(db_path)
    try:
        _seed_bars(conn, "SPX", days, [5000.0 + i * 2.0 for i in range(len(days))], kind="index")
        for idx, (sym, _cls) in enumerate(market_domain.CROSS_ASSET_36_SPEC):
            px = 100.0 + idx
            closes = [px]
            for _ in range(len(days) - 1):
                px *= 1.0 + rng.gauss(0.0003, 0.011)
                closes.append(round(px, 4))
            _seed_bars(conn, sym, days, closes, kind="etf")
        conn.commit()
    finally:
        conn.close()

    garch_calls = 0
    real_fit = qm.fit_garch11_mle

    def spy_fit(*args, **kwargs):
        nonlocal garch_calls
        garch_calls += 1
        return real_fit(*args, **kwargs)

    monkeypatch.setattr(qm, "fit_garch11_mle", spy_fit)

    res_5y = client.get("/api/screens/macro-charts", params={"range": "5Y"})
    assert res_5y.status_code == 200
    assert "etag" in res_5y.headers
    body = res_5y.json()
    ca36 = body["cross_asset_36"]
    assert len(ca36) == 36
    assert {r["asset_class"] for r in ca36} == {
        "us_broad",
        "us_sector",
        "rates",
        "credit",
        "precious_metals",
        "commodities_fx",
        "international",
    }
    # Single-window fast GARCH fit: AT MOST 1 call per ETF (never 48 rolling fits!)
    assert garch_calls == 36
    for row in ca36:
        assert row["price"] is not None and row["price"] > 0.0
        assert row["ret_1w"] is not None
        assert row["ret_1m"] is not None
        assert row["ret_3m"] is not None
        assert row["ret_1y"] is not None
        assert row["tsmom_126"] is not None
        assert row["ann_vol"] is not None and row["ann_vol"] > 0.0
        assert row["ewma_vol"] is not None and row["ewma_vol"] > 0.0
        assert row["garch_vol"] is not None and row["garch_vol"] > 0.0
        assert row["max_dd_1y"] is not None and row["max_dd_1y"] <= 0.0
        assert row["vol_regime"] in {"low_vol", "normal_vol", "high_vol", "crisis", "unknown"}

    # Warm ETag -> 304 Not Modified, 0 extra GARCH fits
    res_304 = client.get(
        "/api/screens/macro-charts",
        params={"range": "5Y"},
        headers={"If-None-Match": res_5y.headers["etag"]},
    )
    assert res_304.status_code == 304
    assert garch_calls == 36

    # Switching range to 1Y reuses cached cross_asset_36 panel (0 extra GARCH fits!)
    res_1y = client.get("/api/screens/macro-charts", params={"range": "1Y"})
    assert res_1y.status_code == 200
    assert len(res_1y.json()["cross_asset_36"]) == 36
    assert garch_calls == 36

    # Interactive Vol Drilldown: GET /api/screens/macro-charts/vol/{symbol}?window=252
    vol_res = client.get("/api/screens/macro-charts/vol/SPY", params={"window": 252})
    assert vol_res.status_code == 200
    vol_body = vol_res.json()
    assert vol_body["symbol"] == "SPY"
    assert len(vol_body["dates"]) == 252
    assert len(vol_body["ewma_vol_pct"]) == 252
    assert len(vol_body["rv21_vol_pct"]) == 252
    assert vol_body["garch_latest_pct"] is not None and vol_body["garch_latest_pct"] > 0.0
    assert len(vol_body["regime_zones"]) >= 1
    assert garch_calls == 37  # exactly 1 single-window fit for SPY

    vol_304 = client.get(
        "/api/screens/macro-charts/vol/SPY",
        params={"window": 252},
        headers={"If-None-Match": vol_res.headers["etag"]},
    )
    assert vol_304.status_code == 304
    assert garch_calls == 37

    # Invalid symbol -> 422; valid unseeded symbol -> 200 empty
    assert client.get("/api/screens/macro-charts/vol/bad!sym").status_code == 422
    empty_vol = client.get("/api/screens/macro-charts/vol/UNSEEDED")
    assert empty_vol.status_code == 200
    assert empty_vol.json()["dates"] == []


# ---------------------------------------------------------------------------
# 4. Historical Co-Occurrence Lookup Table (`/api/events/{event_id}/co-occurrence`)
# ---------------------------------------------------------------------------


def _seed_co_occurrence_db(path: Path, *, oos_mut_mult: float = 1.0) -> list[str]:
    conn = connect(path)
    days = _nyse_days(4240, date(2026, 11, 20))
    oos_idx = next(i for i, d in enumerate(days) if d >= ev_val.FINAL_OOS_START)
    dev_starts = (240, 460, 680, 900, 1220, 1440, 1660, 1880, 2240, 2460, 2680, 2900)
    oos_starts = tuple(oos_idx + 40 + 180 * j for j in range(4))
    all_starts = (*dev_starts, *oos_starts)

    rally_days = {k for s in all_starts for k in range(s + 1, s + 64)}
    dxy_vals = [100.0] * len(days)
    for s in all_starts:
        for k in range(s, min(s + 10, len(days))):
            dxy_vals[k] = 160.0

    # First half triggers occur in calm macro regime, mid-window in stressed VIX/HY/MOVE regime
    rng = random.Random(20261214)
    p_spx = 1200.0
    spx_vals: list[float] = []
    vix_vals: list[float] = []
    move_vals: list[float] = []
    hy_vals: list[float] = []
    real_vals: list[float] = []

    for i, d in enumerate(days):
        if i > 0:
            noise = rng.uniform(-0.0003, 0.0003)
            if i in rally_days:
                p_spx *= 1.0022 + noise
            else:
                p_spx *= 1.00025 + noise
        else:
            pass
        eff_spx = p_spx * oos_mut_mult if d >= ev_val.FINAL_OOS_START else p_spx
        spx_vals.append(eff_spx)

        in_stress_era = 1400 <= i <= 2100
        vix_vals.append(30.0 if in_stress_era else 14.0)
        move_vals.append(140.0 if in_stress_era else 88.0)
        hy_vals.append(5.6 if in_stress_era else 3.0)
        real_vals.append(2.4 if in_stress_era else 1.2)

    try:
        _seed_bars(conn, "SPX", days, spx_vals, kind="index")
        _seed_bars(conn, "SPY", days, [v / 10.0 for v in spx_vals], kind="etf")
        _seed_bars(conn, "QQQ", days, [v / 12.0 for v in spx_vals], kind="etf")
        _seed_bars(conn, "RSP", days, [v / 30.0 for v in spx_vals], kind="etf")
        _seed_bars(conn, "DXY", days, dxy_vals, kind="index")
        _seed_bars(conn, "VIX", days, vix_vals, kind="index")
        _seed_bars(conn, "MOVE", days, move_vals, kind="index")
        _seed_bars(conn, "US10Y", days, [4.0] * len(days), kind="rate")
        _seed_bars(conn, "USDJPY", days, [150.0] * len(days), kind="fx")
        _seed_bars(conn, "HYG", days, [82.0] * len(days), kind="etf")
        _seed_bars(conn, "IEF", days, [96.0] * len(days), kind="etf")
        store.upsert_series(conn, "CBOE_VIX3M", [(d, 19.0) for d in days], "cboe", "t")
        store.upsert_series(conn, "CBOE_SKEW", [(d, 132.0) for d in days], "cboe", "t")
        store.upsert_series(conn, "HY_OAS", list(zip(days, hy_vals, strict=True)), "fred", "t")
        store.upsert_series(conn, "REAL10Y", list(zip(days, real_vals, strict=True)), "fred", "t")
        conn.commit()
    finally:
        conn.close()
    return days


def _co_occurrence_event_spec(key: str) -> dict[str, object]:
    return {
        "key": key,
        "name": "美元脉冲共现事件",
        "rationale": "验证历史共现查找表与反 OOS 泄露",
        "target_symbol": "SPX",
        "conditions": [
            {"kind": "value", "reading": "DXY", "op": "ge", "threshold": 130.0},
        ],
        "gate": {
            "metric": "return",
            "direction": "better",
            "primary_horizon": 63,
            "min_samples": 100,
            "min_spread_pp": 1.5,
            "min_independent_episodes": 4,
        },
        "prompt_active": "美元处于脉冲高位",
        "prompt_inactive": "美元常态",
        "control_mode": "non_triggered",
        "invalidation_conditions": ["DXY 回落"],
    }


def test_event_co_occurrence_pit_macro_state_similarity_and_oos_redaction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_clean = tmp_path / "co_clean.sqlite"
    db_mut = tmp_path / "co_mut.sqlite"
    _seed_co_occurrence_db(db_clean, oos_mut_mult=1.0)
    _seed_co_occurrence_db(db_mut, oos_mut_mult=10.0)

    def _run_draft(db_file: Path) -> tuple[dict, int]:
        monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
        reset_init_cache()
        memo.clear()
        app.dependency_overrides[get_now] = lambda: NOW
        with TestClient(app) as client:
            assert client.get("/api/events/999999/co-occurrence").status_code == 404
            r_create = client.post("/api/events", json=_co_occurrence_event_spec("dxy_co_test"))
            assert r_create.status_code == 200
            ev_id = r_create.json()["id"]
            r_co = client.get(f"/api/events/{ev_id}/co-occurrence")
            assert r_co.status_code == 200
            assert "etag" in r_co.headers
            assert (
                client.get(
                    f"/api/events/{ev_id}/co-occurrence",
                    headers={"If-None-Match": r_co.headers["etag"]},
                ).status_code
                == 304
            )
            return r_co.json(), ev_id

    try:
        draft_clean, ev_id = _run_draft(db_clean)
        draft_mut, _ = _run_draft(db_mut)
    finally:
        app.dependency_overrides.clear()

    assert draft_clean["event_key"] == "dxy_co_test"
    assert draft_clean["oos_redacted"] is True
    assert draft_clean["today"]["vol_tail"] == "normal"
    assert draft_clean["today"]["metrics"]["vix"] == pytest.approx(14.0)
    assert draft_clean["today"]["metrics"]["real10y"] == pytest.approx(1.2)

    dev_clean = [t for t in draft_clean["historical_triggers"] if t["split"] == "dev"]
    oos_clean = [t for t in draft_clean["historical_triggers"] if t["split"] == "oos"]
    dev_mut = [t for t in draft_mut["historical_triggers"] if t["split"] == "dev"]
    oos_mut = [t for t in draft_mut["historical_triggers"] if t["split"] == "oos"]
    assert len(dev_clean) == 12
    assert draft_mut["oos_redacted"] is True
    # Zero-OOS-oracle physical truncation: unpromoted drafts MUST emit ZERO OOS trigger dates!
    assert oos_clean == []
    assert oos_mut == []
    assert all(t["split"] == "dev" for t in draft_clean["historical_triggers"])
    assert all(t["split"] == "dev" for t in draft_mut["historical_triggers"])
    assert all(
        t["trigger_date"] < ev_val.FINAL_OOS_START for t in draft_clean["historical_triggers"]
    )
    assert all(t["trigger_date"] < ev_val.FINAL_OOS_START for t in draft_mut["historical_triggers"])

    # Dev triggers bitwise invariant to 10x OOS target price mutation!
    assert [
        (t["trigger_date"], t["fwd_63d_pct"], t["fwd_126d_pct"], t["fwd_252d_pct"], t["outcome"])
        for t in dev_clean
    ] == [
        (t["trigger_date"], t["fwd_63d_pct"], t["fwd_126d_pct"], t["fwd_252d_pct"], t["outcome"])
        for t in dev_mut
    ]

    # Calm-era trigger has higher similarity to calm today than stress-era trigger!
    calm_tr = dev_clean[0]
    stress_tr = next(t for t in dev_clean if t["vol_tail"] == "high")
    assert 0.0 <= stress_tr["similarity_score"] < calm_tr["similarity_score"] <= 1.0
    assert stress_tr["metrics"]["vix"] == pytest.approx(30.0)
    assert stress_tr["metrics"]["hy_oas"] == pytest.approx(5.6)
    assert stress_tr["metrics"]["move"] == pytest.approx(140.0)

    # Promote the event -> OOS forward returns now disclosed!
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_clean))
    human_tok = "c1-co-occ-human-token"
    monkeypatch.setenv("TB_HUMAN_TOKEN", human_tok)
    reset_init_cache()
    memo.clear()
    app.dependency_overrides[get_now] = lambda: NOW
    try:
        with TestClient(app, headers={"X-TB-Human-Token": human_tok}) as client:
            r_exp = client.post(
                "/api/events/trials",
                json={
                    "event_id": ev_id,
                    "hypothesis_family": "co_occ_fam",
                    "mode": "explore",
                    "actor": "agent",
                    "actor_id": "unit",
                },
            )
            assert r_exp.status_code == 200
            assert r_exp.json()["trial"]["verdict"] == "pass_dev"
            r_pro = client.post(
                "/api/events/trials",
                json={
                    "event_id": ev_id,
                    "hypothesis_family": "co_occ_fam",
                    "mode": "promote_check",
                    "actor": "human",
                    "actor_id": "unit",
                },
            )
            assert r_pro.status_code == 200
            assert r_pro.json()["trial"]["verdict"] == "promotable"

            promoted = client.get(f"/api/events/{ev_id}/co-occurrence").json()
    finally:
        app.dependency_overrides.clear()

    assert promoted["oos_redacted"] is False
    oos_promo = [t for t in promoted["historical_triggers"] if t["split"] == "oos"]
    assert len(oos_promo) == 4
    assert any(t["fwd_63d_pct"] is not None for t in oos_promo)
    assert any(t["outcome"] in {"win", "loss"} for t in oos_promo)

    # Point-in-time macro zero-lookahead check: corrupting macro series AFTER calm_tr date
    # leaves calm_tr's historical 4-pillar states & metrics bit-exact!
    first_trig_date = calm_tr["trigger_date"]
    conn = connect(db_clean)
    try:
        macro_idx_before, _ = events_screen._load_macro_index_for_co_occurrence(conn)
        pit_before = macro_idx_before.evaluate(first_trig_date)
        conn.execute(
            "UPDATE daily_bars SET close = close * 10.0 "
            "WHERE symbol IN ('VIX', 'MOVE') AND date > ?",
            (first_trig_date,),
        )
        conn.execute(
            "UPDATE series_points SET value = value * 10.0 "
            "WHERE series IN ('HY_OAS', 'REAL10Y') AND date > ?",
            (first_trig_date,),
        )
        conn.commit()
        macro_idx_after, _ = events_screen._load_macro_index_for_co_occurrence(conn)
        pit_after = macro_idx_after.evaluate(first_trig_date)
    finally:
        conn.close()
    assert pit_before == pit_after


# ---------------------------------------------------------------------------
# 5. Global Quick Fact Endpoint (`/api/screens/quick-fact/{symbol}`)
# ---------------------------------------------------------------------------


def test_quick_fact_zero_404_for_stock_etf_unseeded_and_auto_peers_fallback(
    isolated_env,
) -> None:
    client, db_path = isolated_env
    days = _nyse_days(620, date(2026, 11, 20))
    conn = connect(db_path)
    try:
        _seed_bars(conn, "US10Y", days, [4.2] * len(days), kind="rate")
        # Tech sector stocks (all mapped to XLK in spx_sectors.json)
        _seed_bars(
            conn,
            "AAPL",
            days,
            [180.0 + 0.25 * i for i in range(len(days))],
            kind="stock",
            name="Apple Inc.",
            volume=50_000_000.0,
        )
        _seed_bars(
            conn,
            "MSFT",
            days,
            [380.0 + 0.30 * i for i in range(len(days))],
            kind="stock",
            name="Microsoft Corp.",
            volume=30_000_000.0,
        )
        _seed_bars(
            conn,
            "NVDA",
            days,
            [110.0 + 0.15 * i for i in range(len(days))],
            kind="stock",
            name="NVIDIA Corp.",
            volume=80_000_000.0,
        )
        _seed_bars(
            conn,
            "AVGO",
            days,
            [150.0 + 0.12 * i for i in range(len(days))],
            kind="stock",
            name="Broadcom Inc.",
            volume=20_000_000.0,
        )
        _seed_sec_facts(conn, "AAPL", days[-1])
        _seed_sec_facts(conn, "MSFT", days[-1])
        store.replace_earnings(conn, [("AAPL", "2026-12-05")], "2026-11-20T22:00:00+00:00")

        # Broad ETFs (no SEC fundamentals, no dossier!)
        _seed_bars(
            conn, "SPY", days, [520.0 + 0.20 * i for i in range(len(days))], kind="etf", volume=6e7
        )
        _seed_bars(
            conn, "QQQ", days, [450.0 + 0.22 * i for i in range(len(days))], kind="etf", volume=5e7
        )
        _seed_bars(
            conn, "IWM", days, [210.0 + 0.08 * i for i in range(len(days))], kind="etf", volume=3e7
        )
        conn.commit()
    finally:
        conn.close()

    # Case A: Stock with SEC facts, NO dossier -> technicals, band, RDCF, auto_peers
    r_aapl = client.get("/api/screens/quick-fact/AAPL")
    assert r_aapl.status_code == 200
    assert "etag" in r_aapl.headers
    aapl = r_aapl.json()
    assert aapl["symbol"] == "AAPL"
    assert aapl["kind"] == "stock"
    assert aapl["sector_etf"] == "XLK"
    assert aapl["has_dossier"] is False
    assert aapl["price"] is not None and aapl["price"] > 200.0
    assert aapl["ret_1d_pct"] is not None
    assert aapl["ret_1m_pct"] is not None
    assert aapl["ret_3m_pct"] is not None
    assert aapl["earnings_countdown_days"] == 15
    tech = aapl["technicals"]
    assert all(
        tech[k] is not None
        for k in ("ema20", "ma50", "ma200", "atr14_pct", "dd_52w_pct", "vs_ema20_pct")
    )
    assert len(aapl["checkup_chips"]) == 4
    assert any(c["status"] == "pass" for c in aapl["checkup_chips"])
    assert aapl["valuation_band"] is not None
    assert aapl["valuation_band"]["current"] is not None
    assert aapl["reverse_dcf"] is not None
    assert aapl["reverse_dcf"]["implied_growth_pct"] is not None
    peer_syms = [p["symbol"] for p in aapl["auto_peers"]]
    assert "AAPL" not in peer_syms
    assert {"MSFT", "NVDA", "AVGO"} <= set(peer_syms)
    msft_peer = next(p for p in aapl["auto_peers"] if p["symbol"] == "MSFT")
    assert msft_peer["price"] is not None and msft_peer["ret_1m_pct"] is not None
    assert msft_peer["pe"] is not None and msft_peer["pe"] > 0.0

    # Memo ETag 304 check
    assert (
        client.get(
            "/api/screens/quick-fact/AAPL", headers={"If-None-Match": r_aapl.headers["etag"]}
        ).status_code
        == 304
    )

    # Case B: ETF (SPY) — NEVER 404, no fundamentals, auto_peers from same us_broad class!
    r_spy = client.get("/api/screens/quick-fact/SPY")
    assert r_spy.status_code == 200
    spy = r_spy.json()
    assert spy["symbol"] == "SPY"
    assert spy["kind"] == "etf"
    assert spy["has_dossier"] is False
    assert spy["valuation_band"] is None
    assert spy["reverse_dcf"] is None
    assert spy["technicals"]["ema20"] is not None
    assert spy["technicals"]["ma200"] is not None
    assert any(
        c["key"] == "trend_structure" and c["status"] == "pass" for c in spy["checkup_chips"]
    )
    assert {"QQQ", "IWM"} <= {p["symbol"] for p in spy["auto_peers"]}

    # Case C: Unseeded valid ticker -> STILL 200 (NEVER 404!)
    r_unseeded = client.get("/api/screens/quick-fact/ZZZZ")
    assert r_unseeded.status_code == 200
    u = r_unseeded.json()
    assert u["symbol"] == "ZZZZ"
    assert u["price"] is None
    assert u["has_dossier"] is False
    assert u["valuation_band"] is None
    assert u["reverse_dcf"] is None
    assert u["auto_peers"] == []

    # Case D: Invalid symbol syntax -> 422
    assert client.get("/api/screens/quick-fact/bad!ticker").status_code == 422

    # Case E: Active manual dossier sets has_dossier=True and prefers dossier peers
    conn = connect(db_path)
    try:
        dossier_json = json.dumps(
            {
                "schema_version": "dossier/1",
                "symbol": "AAPL",
                "peers": {
                    "basis": "forward_pe",
                    "rows": [{"symbol": "MSFT", "role": "direct", "rationale": "mega-cap"}],
                },
            }
        )
        conn.execute(
            "INSERT INTO valuation_dossiers "
            "(symbol, version, status, schema_version, content_json, content_sha256, "
            "source_label, research_as_of, published_at, price_at_publish, price_as_of_at_publish) "
            "VALUES (?, 1, 'active', 'dossier/1', ?, ?, 'test', ?, ?, 240.0, ?)",
            ("AAPL", dossier_json, "0" * 64, days[-1], "2026-11-20T22:00:00+00:00", days[-1]),
        )
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()

    r_aapl_dossier = client.get("/api/screens/quick-fact/AAPL")
    assert r_aapl_dossier.status_code == 200
    aapl_d = r_aapl_dossier.json()
    assert aapl_d["has_dossier"] is True
    assert [p["symbol"] for p in aapl_d["auto_peers"]] == ["MSFT"]
    assert math.isfinite(aapl_d["auto_peers"][0]["price"])
