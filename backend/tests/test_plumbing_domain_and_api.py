"""100% synthetic offline tests for macro funding/credit/leverage plumbing (Wave 2C-1).

Covers FRED registry/units/lags, `upsert_series` append-only preservation, `IOER -> IORB`
zero-gap splice, `is_period_end_window`, three-valued mechanical `funding_state`, expanding
percentiles anti-lookahead, `NFCILEVERAGE` sign contract, no-net-liquidity guard, and
API/`tb snapshot` parity. Never touches real `data/tradingboard.sqlite`.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.actions import refresh
from app.cli import main as cli_main
from app.data import fred, freshness, store
from app.db import connect
from app.deps import get_now
from app.domain import calendar as cal
from app.domain import plumbing
from app.domain.bars import Bar
from app.main import app
from app.screens import events as events_screen
from app.screens import memo

NOW = datetime(2026, 12, 4, 22, 0, tzinfo=UTC)  # Fri 2026-12-04 17:00 ET (session complete)


def _nyse_days(count: int, end_day: date = date(2026, 12, 4)) -> list[str]:
    out: list[str] = []
    cur = end_day
    while len(out) < count:
        if cal.is_nyse_trading_day(cur):
            out.append(cur.isoformat())
        cur -= timedelta(days=1)
    out.reverse()
    return out


def _wednesdays(count: int, end_wed: date = date(2026, 12, 2)) -> list[str]:
    return [(end_wed - timedelta(days=7 * (count - 1 - i))).isoformat() for i in range(count)]


def _fridays(count: int, end_fri: date = date(2026, 11, 27)) -> list[str]:
    return [(end_fri - timedelta(days=7 * (count - 1 - i))).isoformat() for i in range(count)]


def test_fred_registry_units_lags_eligibility_and_forbidden_exclusions():
    required_plumbing = {
        "SOFR": ("%", "daily", "t1", False),
        "IORB": ("%", "daily", "t0", False),
        "IOER": ("%", "daily", "t0", False),
        "RPONTSYD": ("bn_usd", "daily", "t1", False),
        "RRPONTSYD": ("bn_usd", "daily", "t1", False),
        "WRESBAL": ("mn_usd", "weekly", "h41_wed_to_fri", False),
        "WALCL": ("mn_usd", "weekly", "h41_wed_to_fri", False),
        "WDTGAL": ("mn_usd", "weekly", "h41_wed_to_fri", False),
        "BAA10Y": ("%", "daily", "t1", True),
        "ANFCI": ("z_score", "weekly", "nfci_fri_to_wed", False),
        "NFCILEVERAGE": ("z_score", "weekly", "nfci_fri_to_wed", False),
    }
    for key, (unit, cadence, avail_rule, eligible) in required_plumbing.items():
        spec = fred.SPECS[key]
        assert fred.SERIES[key] == key
        assert spec.unit == unit
        assert spec.cadence == cadence
        assert spec.avail_rule == avail_rule
        assert spec.events_eligible is eligible

    # Explicitly rejected series must never enter FRED registry.
    for forbidden in ("WTREGEN", "TEDRATE", "EFFR"):
        assert forbidden not in fred.SPECS
        assert forbidden not in fred.SERIES

    # Contract: zero overlap between ineligible FRED keys and /events series allowlist.
    eligible_catalog, _ = events_screen.catalog_keys()
    assert fred.EVENTS_INELIGIBLE_KEYS.isdisjoint(eligible_catalog)
    assert "BAA10Y" in eligible_catalog


def test_fred_parse_csv_omits_dots_and_rejects_html():
    csv_text = (
        "observation_date,BAA10Y\n2026-12-01,1.52\n2026-12-02,.\n2026-12-03,\n2026-12-04,1.55\n"
    )
    assert fred.parse_csv(csv_text) == [("2026-12-01", 1.52), ("2026-12-04", 1.55)]

    with pytest.raises(ValueError, match="header"):
        fred.parse_csv("<html><body>503 Service Unavailable</body></html>")


def test_refresh_series_preserves_old_hy_oas_and_skips_complete_ioer():
    conn = connect(":memory:")
    try:
        # Pre-seed >3y HY_OAS history (2018) and complete IOER (2008-10-09..2021-07-28).
        store.upsert_series(
            conn,
            "HY_OAS",
            [("2018-01-02", 3.4), ("2026-12-01", 3.1)],
            "fred",
            "t0",
        )
        store.upsert_series(
            conn,
            "IOER",
            [("2008-10-09", 0.75), ("2021-07-28", 0.15)],
            "fred",
            "t0",
        )
        conn.commit()

        seen_ids: list[str] = []

        def handler(req: httpx.Request) -> httpx.Response:
            sid = req.url.params["id"]
            seen_ids.append(sid)
            if sid == "BAMLH0A0HYM2":
                # Simulate FRED's 3-year window returning ONLY recent rows
                return httpx.Response(
                    200,
                    text="observation_date,BAMLH0A0HYM2\n2026-12-02,3.15\n2026-12-03,3.18\n",
                )
            if sid == "BAA10Y":
                assert req.url.params["cosd"] == "1986-01-01"
            return httpx.Response(200, text=f"observation_date,{sid}\n2026-12-03,1.25\n")

        http = httpx.Client(base_url="https://fred.test", transport=httpx.MockTransport(handler))
        try:
            results = {r.symbol: r for r in refresh.refresh_series(conn, http, NOW)}
        finally:
            http.close()

        # 1. Complete IOER must NOT issue an HTTP request yet still appears in results.
        assert "IOER" not in seen_ids
        assert results["IOER"].status == "unchanged"

        # 2. Old 2018 HY_OAS row MUST remain intact (upsert_series never deletes).
        hy_rows = dict(store.get_series(conn, "HY_OAS"))
        assert hy_rows["2018-01-02"] == pytest.approx(3.4)
        assert hy_rows["2026-12-03"] == pytest.approx(3.18)

        # 3. Complete IOER is never flagged stale in 2026 freshness evaluation.
        snap = freshness.evaluate_freshness(conn, NOW, include_spx=False)
        ioer_item = next(it for it in snap.all_items if it.key == "IOER")
        assert ioer_item.state == "ok"
        assert ioer_item.lag_sessions == 0
    finally:
        conn.close()


def test_causal_availability_rules_holidays_and_expected_obs():
    # T+0: same day
    assert cal.available_on("2026-12-04", "t0") == "2026-12-04"
    # T+1: Fri 12/04 -> Mon 12/07; Thu 12/03 -> Fri 12/04
    assert cal.available_on("2026-12-04", "t1") == "2026-12-07"
    assert cal.available_on("2026-12-03", "t1") == "2026-12-04"
    assert cal.expected_obs_date("2026-12-04", "t1") == "2026-12-03"
    # Columbus Day 2026-10-12 (bond closed, NYSE open): Fri 10/09 T+1 -> Tue 10/13
    assert cal.available_on("2026-10-09", "t1") == "2026-10-13"
    assert cal.expected_obs_date("2026-10-12", "t1") == "2026-10-08"
    # H.4.1 normal Wed 12/02 -> Thu 16:30 release -> Fri 12/04 (+2d)
    assert cal.available_on("2026-12-02", "h41_wed_to_fri") == "2026-12-04"
    assert cal.expected_obs_date("2026-12-04", "h41_wed_to_fri") == "2026-12-02"
    # H.4.1 Thanksgiving week Wed 2026-11-25 -> Thu holiday -> Fri 16:30 -> Mon 2026-11-30
    assert cal.available_on("2026-11-25", "h41_wed_to_fri") == "2026-11-30"
    assert cal.expected_obs_date("2026-11-27", "h41_wed_to_fri") == "2026-11-18"
    # NFCI family Fri 2026-11-27 -> Wed 2026-12-02 (+5d)
    assert cal.available_on("2026-11-27", "nfci_fri_to_wed") == "2026-12-02"
    assert cal.expected_obs_date("2026-12-01", "nfci_fri_to_wed") == "2026-11-20"
    assert cal.expected_obs_date("2026-12-02", "nfci_fri_to_wed") == "2026-11-27"


def test_ioer_to_iorb_zero_gap_splice_and_same_date_fomc_alignment():
    ioer = [("2021-07-27", 0.15), ("2021-07-28", 0.15), ("2021-07-29", 9.99)]
    iorb = [("2021-07-28", 8.88), ("2021-07-29", 0.15), ("2021-07-30", 0.40)]
    # FOMC hikes IORB on 2021-07-30 to 0.40 and SOFR moves to 0.40 on 2021-07-30.
    sofr = [("2021-07-27", 0.05), ("2021-07-28", 0.06), ("2021-07-29", 0.07), ("2021-07-30", 0.40)]

    spliced, sources = plumbing.splice_admin_rate(ioer, iorb)
    assert spliced == [
        ("2021-07-27", 0.15),
        ("2021-07-28", 0.15),
        ("2021-07-29", 0.15),
        ("2021-07-30", 0.40),
    ]
    assert sources["2021-07-28"] == "IOER"
    assert sources["2021-07-29"] == "IORB"

    # As of 2021-07-30 close, only 2021-07-29 SOFR is causally visible (T+1 = 07-30);
    # 07-30 SOFR is NOT visible until Mon 2021-08-02.
    spread_fri = plumbing.compute_sofr_iorb_spread(sofr, ioer, iorb, as_of="2021-07-30")
    assert spread_fri == [
        ("2021-07-27", -10.0, "IOER"),
        ("2021-07-28", -9.0, "IOER"),
        ("2021-07-29", -8.0, "IORB"),
    ]
    # On Mon 2021-08-02, 07-30 SOFR (0.40) pairs with 07-30 IORB (0.40) -> 0.0 bp.
    spread_mon = plumbing.compute_sofr_iorb_spread(sofr, ioer, iorb, as_of="2021-08-02")
    assert spread_mon[-1] == ("2021-07-30", 0.0, "IORB")

    # Exact float boundary: (4.45 - 4.40) * 100 == 5.0 bp (not 4.9999999...)
    exact = plumbing.compute_sofr_iorb_spread(
        [("2026-12-03", 4.45)], [], [("2026-12-03", 4.40)], as_of="2026-12-04"
    )
    assert exact == [("2026-12-03", 5.0, "IORB")]


def test_period_end_window_month_quarter_year_and_tax_dates():
    assert plumbing.is_period_end_window("2026-06-30") == (True, "quarter_end")
    assert plumbing.is_period_end_window("2026-06-29") == (True, "quarter_end")
    assert plumbing.is_period_end_window("2026-12-30") == (True, "year_end")
    assert plumbing.is_period_end_window("2026-01-02") == (True, "year_end")
    assert plumbing.is_period_end_window("2026-05-29") == (True, "month_end")
    # Sep 2019 repo crisis: Sep 15 was Sun -> anchor Mon 2019-09-16 -> includes 16th & 17th
    assert plumbing.is_period_end_window("2019-09-16") == (True, "tax_date")
    assert plumbing.is_period_end_window("2019-09-17") == (True, "tax_date")
    assert plumbing.is_period_end_window("2026-04-15") == (True, "tax_date")
    # Ordinary mid-month non-tax day
    assert plumbing.is_period_end_window("2026-05-12") == (False, None)


def test_funding_state_mechanical_rules_and_missing_unknown_precedence():
    # 1. Ample: 5d median <= 0, non-period-end SRF == 0, intact buffers
    st, _ = plumbing.classify_funding_state(
        sofr_iorb_5d_median_bp=-1.0,
        srf_takeup_bn=0.0,
        is_period_end=False,
        rrp_buffer_bn=120.0,
        reserves_tn=3.2,
        reserves_declining=False,
    )
    assert st == "ample"

    # 2. Quarter-end SRF spike excluded -> remains ample
    st_qe, reasons_qe = plumbing.classify_funding_state(
        sofr_iorb_5d_median_bp=-0.5,
        srf_takeup_bn=3.5,
        is_period_end=True,
        rrp_buffer_bn=120.0,
        reserves_tn=3.2,
        reserves_declining=False,
    )
    assert st_qe == "ample"
    assert "period_end_srf_excluded" in reasons_qe

    # 3. Tightening via 0 < median <= 5bp (exact boundary 5.0 stays tightening)
    st_t1, _ = plumbing.classify_funding_state(
        sofr_iorb_5d_median_bp=5.0,
        srf_takeup_bn=0.0,
        is_period_end=False,
        rrp_buffer_bn=120.0,
        reserves_tn=3.2,
        reserves_declining=False,
    )
    assert st_t1 == "tightening"

    # 4. Tightening via RRP < 50bn AND reserves declining
    st_t2, reasons_t2 = plumbing.classify_funding_state(
        sofr_iorb_5d_median_bp=-1.0,
        srf_takeup_bn=0.0,
        is_period_end=False,
        rrp_buffer_bn=35.0,
        reserves_tn=3.1,
        reserves_declining=True,
    )
    assert st_t2 == "tightening"
    assert "rrp_lt_50bn_and_reserves_declining_13w" in reasons_t2

    # 5. Stressed via 5d median > 5bp (even if RRP missing -> stressed never hidden by unknown)
    st_s1, _ = plumbing.classify_funding_state(
        sofr_iorb_5d_median_bp=6.0,
        srf_takeup_bn=0.0,
        is_period_end=False,
        rrp_buffer_bn=None,
        reserves_tn=None,
        reserves_declining=None,
    )
    assert st_s1 == "stressed"

    # 6. Stressed via non-period-end SRF > 0.5bn
    st_s2, _ = plumbing.classify_funding_state(
        sofr_iorb_5d_median_bp=0.0,
        srf_takeup_bn=0.75,
        is_period_end=False,
        rrp_buffer_bn=120.0,
        reserves_tn=3.2,
        reserves_declining=False,
    )
    assert st_s2 == "stressed"

    # 7. Missing core or buffer input -> unknown (never falsely ample, never zero-filled)
    for kw in (
        dict(
            sofr_iorb_5d_median_bp=None,
            srf_takeup_bn=0.0,
            is_period_end=False,
            rrp_buffer_bn=100.0,
            reserves_tn=3.2,
            reserves_declining=False,
        ),
        dict(
            sofr_iorb_5d_median_bp=-1.0,
            srf_takeup_bn=None,
            is_period_end=False,
            rrp_buffer_bn=100.0,
            reserves_tn=3.2,
            reserves_declining=False,
        ),
        dict(
            sofr_iorb_5d_median_bp=-1.0,
            srf_takeup_bn=0.0,
            is_period_end=False,
            rrp_buffer_bn=None,
            reserves_tn=3.2,
            reserves_declining=False,
        ),
        dict(
            sofr_iorb_5d_median_bp=-1.0,
            srf_takeup_bn=0.0,
            is_period_end=False,
            rrp_buffer_bn=20.0,
            reserves_tn=3.2,
            reserves_declining=None,
        ),
    ):
        st_u, _ = plumbing.classify_funding_state(**kw)
        assert st_u == "unknown"


def test_nfci_leverage_sign_contract_matches_fred_historical_anchors():
    # Empirically verified FRED historical anchors:
    # 2008-11 (+3.00) & 2020-03 (+0.76) -> tight / deleveraging stress (>0)
    # 2006-06 (-0.53) & 2021-11 (-0.45) -> loose / debt expansion (<0)
    assert plumbing.classify_nfci_leverage_sign(3.00) == "tight_stress"
    assert plumbing.classify_nfci_leverage_sign(0.76) == "tight_stress"
    assert plumbing.classify_nfci_leverage_sign(-0.53) == "loose_expansion"
    assert plumbing.classify_nfci_leverage_sign(-0.45) == "loose_expansion"
    assert plumbing.classify_nfci_leverage_sign(0.0) == "neutral"
    assert plumbing.classify_nfci_leverage_sign(None) == "unknown"


def test_expanding_percentile_and_panel_anti_lookahead_and_no_net_liquidity():
    days = _nyse_days(300, date(2026, 12, 4))
    weds = _wednesdays(60, date(2026, 12, 2))
    fris = _fridays(60, date(2026, 11, 27))
    as_of = "2026-11-18"  # mid-November cutoff

    base_raw = {
        "SOFR": [(d, 4.35 + (i % 5) * 0.005) for i, d in enumerate(days)],
        "IORB": [(d, 4.40) for d in days],
        "IOER": [],
        "RPONTSYD": [(d, 0.0) for d in days],
        "RRPONTSYD": [(d, 90.0 + (i % 10)) for i, d in enumerate(days)],
        "WRESBAL": [(d, 3_200_000.0 + i * 2_000.0) for i, d in enumerate(weds)],
        "WALCL": [(d, 6_800_000.0) for d in weds],
        "WDTGAL": [(d, 750_000.0) for d in weds],
        "BAA10Y": [(d, 1.40 + (i % 20) * 0.02) for i, d in enumerate(days)],
        "ANFCI": [(d, -0.40 + (i % 6) * 0.03) for i, d in enumerate(fris)],
        "NFCILEVERAGE": [(d, -0.45 + (i % 5) * 0.04) for i, d in enumerate(fris)],
    }

    # Corrupt all rows whose causal availability is AFTER `as_of` with extreme spikes.
    corrupted = {}
    for key, pts in base_raw.items():
        rule = fred.SPECS[key].avail_rule
        corrupted[key] = [
            (d, 999_999.0 if cal.available_on(d, rule) > as_of else v) for d, v in pts
        ]

    panel_clean = plumbing.build_plumbing_panel(base_raw, as_of=as_of)
    panel_corrupt = plumbing.build_plumbing_panel(corrupted, as_of=as_of)
    assert panel_clean == panel_corrupt

    # Verify unit conversion: Millions USD -> Trillions USD
    assert panel_clean.summary.reserves_tn is not None
    assert 3.0 < panel_clean.summary.reserves_tn < 4.0

    # Verify stale inputs degrade funding_state to unknown
    stale_raw = {
        **base_raw,
        "SOFR": base_raw["SOFR"][:-20],  # 20 sessions stale
    }
    panel_stale = plumbing.build_plumbing_panel(stale_raw, as_of="2026-12-04")
    assert panel_stale.summary.funding_state == "unknown"
    assert "SOFR_IORB_BP" in panel_stale.summary.stale_inputs

    # Structural guard: zero `net_liq*` symbols in domain/plumbing.py
    assert not any("net_liq" in name.lower() for name in dir(plumbing))


def test_api_market_volatility_and_cli_plumbing_contract_parity(
    tmp_path: Path, monkeypatch, capsys
):
    db_path = tmp_path / "plumbing.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))
    memo.clear()

    days = _nyse_days(280, date(2026, 12, 4))
    weds = _wednesdays(60, date(2026, 12, 2))
    fris = _fridays(60, date(2026, 11, 27))
    stamp = NOW.isoformat(timespec="seconds")

    conn = connect(db_path)
    try:
        for sym, val in (("SPX", 6000.0), ("SPY", 600.0), ("VIX", 15.0)):
            store.upsert_instrument(conn, sym, "index" if sym != "SPY" else "etf", sym)
            store.upsert_bars(
                conn, sym, [Bar(d, val, val, val, val, 1e6) for d in days], "synthetic", stamp
            )

        store.upsert_series(conn, "SOFR", [(d, 4.38) for d in days[:-1]], "fred", stamp)
        store.upsert_series(conn, "IORB", [(d, 4.40) for d in days], "fred", stamp)
        store.upsert_series(conn, "RPONTSYD", [(d, 0.0) for d in days[:-1]], "fred", stamp)
        store.upsert_series(conn, "RRPONTSYD", [(d, 85.5) for d in days[:-1]], "fred", stamp)
        store.upsert_series(conn, "WRESBAL", [(d, 3_250_000.0) for d in weds], "fred", stamp)
        store.upsert_series(conn, "WALCL", [(d, 6_800_000.0) for d in weds], "fred", stamp)
        store.upsert_series(conn, "WDTGAL", [(d, 720_000.0) for d in weds], "fred", stamp)
        store.upsert_series(conn, "BAA10Y", [(d, 1.62) for d in days[:-1]], "fred", stamp)
        store.upsert_series(conn, "ANFCI", [(d, -0.35) for d in fris], "fred", stamp)
        store.upsert_series(conn, "NFCILEVERAGE", [(d, -0.45) for d in fris], "fred", stamp)
        conn.commit()
    finally:
        conn.close()

    app.dependency_overrides[get_now] = lambda: NOW
    try:
        with TestClient(app) as client:
            mkt = client.get("/api/screens/market").json()
            vol = client.get("/api/screens/volatility").json()
    finally:
        app.dependency_overrides.clear()
        memo.clear()

    required_plumbing_keys = {
        "as_of",
        "funding_state",
        "sofr_iorb_bp",
        "sofr_iorb_5d_median_bp",
        "is_period_end_window",
        "srf_takeup_bn",
        "rrp_buffer_bn",
        "reserves_tn",
        "baa10y_pct",
        "anfci",
        "nfci_leverage",
        "evidence_status",
        "predictive_validity",
    }
    plumb = mkt["plumbing"]
    assert required_plumbing_keys <= set(plumb)
    assert plumb["as_of"] == "2026-12-04"
    assert plumb["funding_state"] == "ample"
    assert plumb["sofr_iorb_bp"] == pytest.approx(-2.0)
    assert plumb["sofr_iorb_5d_median_bp"] == pytest.approx(-2.0)
    assert plumb["srf_takeup_bn"] == pytest.approx(0.0)
    assert plumb["rrp_buffer_bn"] == pytest.approx(85.5)
    assert plumb["reserves_tn"] == pytest.approx(3.25)
    assert plumb["baa10y_pct"] == pytest.approx(1.62)
    assert plumb["anfci"] == pytest.approx(-0.35)
    assert plumb["nfci_leverage"] == pytest.approx(-0.45)
    assert plumb["evidence_status"] == "descriptive_only"
    assert plumb["predictive_validity"] == "NO-GO"

    # Page 3 summary MUST equal Page 1 plumbing bit-for-bit
    fcl = vol["funding_credit_leverage"]
    assert fcl["summary"] == plumb
    assert fcl["leverage_legend"]["sign_state"] == "loose_expansion"
    assert "正值" in fcl["leverage_legend"]["positive_meaning"]
    assert "负值" in fcl["leverage_legend"]["negative_meaning"]
    # Zero net_liq keys in either response
    assert "net_liq" not in json.dumps(mkt).lower()
    assert "net_liq" not in json.dumps(vol).lower()

    # COT note explicitly discloses Tuesday holdings / Friday release -> Monday available
    assert "周二" in mkt["positioning"]["note"]
    assert "周五" in mkt["positioning"]["note"]
    assert "周一" in mkt["positioning"]["note"]

    # CLI `tb snapshot market --format json` matches HTTP plumbing scalars bit-for-bit + dual enum
    rc = cli_main(["snapshot", "market", "--format", "json", "--db", str(db_path)], now=NOW)
    out = capsys.readouterr().out
    assert rc == 0
    cli_mkt = json.loads(out)
    assert {
        k: v for k, v in cli_mkt["data"]["plumbing"].items() if k != "funding_state_enum"
    } == plumb
    assert cli_mkt["data"]["plumbing"]["funding_state_enum"]["code"] == plumb["funding_state"]

    # CLI `tb snapshot volatility --format json` matches HTTP summary scalars & omits heavy history
    rc_v = cli_main(["snapshot", "volatility", "--format", "json", "--db", str(db_path)], now=NOW)
    out_v = capsys.readouterr().out
    assert rc_v == 0
    cli_vol = json.loads(out_v)
    assert {
        k: v
        for k, v in cli_vol["data"]["funding_credit_leverage"]["summary"].items()
        if k != "funding_state_enum"
    } == plumb
    assert (
        cli_vol["data"]["funding_credit_leverage"]["summary"]["funding_state_enum"]["code"]
        == plumb["funding_state"]
    )
    assert all("history" not in s for s in cli_vol["data"]["funding_credit_leverage"]["series"])
