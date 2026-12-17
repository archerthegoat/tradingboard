"""Stateless Valuation Studio API, `tb valuation facts/calc` CLI, and archival tests."""

import json
import sqlite3
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.actions.refresh import refresh_fundamentals
from app.cli import main as cli_main
from app.data import store
from app.db import connect
from app.deps import get_now
from app.domain import valuation as v
from app.domain.bars import Bar
from app.main import app
from tests.test_cli_snapshots import ENVELOPE, _cli

NOW = datetime(2026, 11, 6, 15, 0, tzinfo=UTC)
FIRST = date(2021, 1, 4)


def _trading_days(n: int) -> list[str]:
    out: list[str] = []
    cur = FIRST
    while len(out) < n:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        cur += timedelta(days=1)
    return out


DAYS = _trading_days(1300)
LAST = DAYS[-1]


def _dump(path: Path) -> list[str]:
    conn = sqlite3.connect(path)
    try:
        return list(conn.iterdump())
    finally:
        conn.close()


@pytest.fixture
def db_path(tmp_path, monkeypatch) -> Path:
    path = tmp_path / "valuation.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(path))
    connect(path).close()
    return path


@pytest.fixture
def client(db_path):
    app.dependency_overrides[get_now] = lambda: NOW
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _seed_symbol(
    conn: sqlite3.Connection,
    symbol: str,
    closes: list[float],
    fundamentals_payload: dict | None,
    *,
    in_watchlist: bool = True,
    dates_slice: list[str] | None = None,
) -> None:
    store.upsert_instrument(conn, symbol, "stock", f"{symbol} Corp")
    if in_watchlist:
        store.insert_watchlist(conn, symbol, "watch", False, "t")
    bar_dates = dates_slice if dates_slice is not None else DAYS[-len(closes) :]
    store.upsert_bars(
        conn,
        symbol,
        [Bar(d, c, c, c, c, 2e6) for d, c in zip(bar_dates, closes, strict=True)],
        "fmp",
        "t",
    )
    if fundamentals_payload is not None:
        store.replace_fundamentals(conn, symbol, fundamentals_payload, f"{LAST}T22:00:00+00:00")


def _synthetic_fundamentals(
    *,
    sector: str,
    industry: str,
    currency: str = "USD",
    is_adr: bool = False,
    shares: float = 1e9,
    profile_mcap: float | None = None,
    eps_q: float = 1.25,
    eps_fy: tuple[float, float] = (6.0, 7.0),
    rev_q_start: float = 20e9,
    rev_q_end: float = 25e9,
    gm_start: float = 0.40,
    gm_end: float = 0.55,
    net_margin_start: float = 0.15,
    net_margin_end: float = 0.25,
    peak_last_4q_net_margin: float | None = None,
    fcf_q: float = 4e9,
    ocf_q: float = 5e9,
    sbc_q: float = 0.4e9,
    capex_q: float = -1.0e9,
    equity: float = 40e9,
    net_debt: float = -5e9,
    cash: float = 15e9,
    total_debt: float = 10e9,
) -> dict:
    q_count = 20
    q_dates = [date(2021, 3, 31) + timedelta(days=91 * i) for i in range(q_count)]
    inc = []
    cf = []
    bs = []
    for i, d in enumerate(q_dates):
        frac = i / max(1, q_count - 1)
        rev = rev_q_start + (rev_q_end - rev_q_start) * frac
        gm = gm_start + (gm_end - gm_start) * frac
        if peak_last_4q_net_margin is not None and i >= q_count - 4:
            nm = peak_last_4q_net_margin
        else:
            nm = net_margin_start + (net_margin_end - net_margin_start) * frac
        ni = rev * nm
        inc.append(
            {
                "date": d.isoformat(),
                "filingDate": (d + timedelta(days=20)).isoformat(),
                "period": f"Q{(i % 4) + 1}",
                "revenue": rev,
                "grossProfit": rev * gm,
                "ebitda": rev * (nm + 0.08),
                "netIncome": ni,
                "epsDiluted": ni / shares,
                "weightedAverageShsOutDil": shares,
                "reportedCurrency": currency,
            }
        )
        cf.append(
            {
                "date": d.isoformat(),
                "filingDate": (d + timedelta(days=20)).isoformat(),
                "freeCashFlow": fcf_q,
                "operatingCashFlow": ocf_q,
                "stockBasedCompensation": sbc_q,
                "capitalExpenditure": capex_q,
            }
        )
        bs.append(
            {
                "date": d.isoformat(),
                "filingDate": (d + timedelta(days=20)).isoformat(),
                "netDebt": net_debt,
                "totalDebt": total_debt,
                "cashAndShortTermInvestments": cash,
                "totalStockholdersEquity": equity,
                "netReceivables": rev * 0.12,
            }
        )
    fy1 = (date.fromisoformat(LAST) + timedelta(days=120)).isoformat()
    fy2 = (date.fromisoformat(LAST) + timedelta(days=485)).isoformat()
    return {
        "income_quarter": inc,
        "cashflow_quarter": cf,
        "balance_quarter": bs,
        "profile": [
            {
                "companyName": "Synthetic Corp",
                "sector": sector,
                "industry": industry,
                "beta": 1.0,
                "currency": currency,
                "isAdr": is_adr,
                "price": 100.0,
                "marketCap": profile_mcap if profile_mcap is not None else 100.0 * shares,
            }
        ],
        "estimates": [
            {
                "date": fy1,
                "epsAvg": eps_fy[0],
                "revenueAvg": rev_q_end * 4.2,
                "numAnalystsEps": 18,
            },
            {
                "date": fy2,
                "epsAvg": eps_fy[1],
                "revenueAvg": rev_q_end * 4.8,
                "numAnalystsEps": 16,
            },
        ],
        "price_target": [{"targetLow": 100.0, "targetMedian": 135.0, "targetHigh": 170.0}],
    }


def _seed_four_archetypes(path: Path) -> str:
    """Seed STOCK_GROWTH, STOCK_CYCLE (peak trap), STOCK_SAAS, STOCK_NEW, plus US10Y & earnings."""
    conn = connect(path)
    store.upsert_instrument(conn, "US10Y", "rate", None)
    store.upsert_bars(conn, "US10Y", [Bar(LAST, 4.3, 4.3, 4.3, 4.3, None)], "fmp", "t")
    store.upsert_instrument(conn, "SPY", "etf", None)
    store.upsert_bars(conn, "SPY", [Bar(LAST, 500.0, 500.0, 500.0, 500.0, 1e7)], "fmp", "t")

    # 1. STOCK_GROWTH: steady profitable compounder
    f_growth = _synthetic_fundamentals(
        sector="Technology",
        industry="Consumer Electronics",
        rev_q_start=20e9,
        rev_q_end=24e9,
        gm_start=0.44,
        gm_end=0.46,
        net_margin_start=0.20,
        net_margin_end=0.22,
        eps_fy=(6.0, 7.0),
    )
    _seed_symbol(conn, "STOCK_GROWTH", [100.0 + 0.02 * i for i in range(1260)], f_growth)

    # 2. STOCK_CYCLE: peak PB & peak margin + optically low forward PE vs normalized PE -> RED TRAP
    cycle_closes = [40.0 + 0.01 * i for i in range(1100)] + [140.0] * 160
    f_cycle = _synthetic_fundamentals(
        sector="Technology",
        industry="Semiconductor Memory",
        rev_q_start=10e9,
        rev_q_end=25e9,
        gm_start=0.20,
        gm_end=0.62,
        net_margin_start=0.05,
        net_margin_end=0.08,
        peak_last_4q_net_margin=0.22,
        eps_fy=(16.0, 12.0),  # Peak forward PE = 140/16 = 8.75x vs normalized PE >> 15x!
        equity=30e9,
    )
    _seed_symbol(conn, "STOCK_CYCLE", cycle_closes, f_cycle)

    # 3. STOCK_SAAS: high growth software + positive FCF -> Rule of 40
    f_saas = _synthetic_fundamentals(
        sector="Technology",
        industry="Software - Infrastructure",
        rev_q_start=5e9,
        rev_q_end=15e9,
        gm_start=0.76,
        gm_end=0.80,
        net_margin_start=0.08,
        net_margin_end=0.14,
        fcf_q=3.5e9,
        ocf_q=4.0e9,
        eps_fy=(2.5, 3.5),
    )
    _seed_symbol(conn, "STOCK_SAAS", [80.0 + 0.01 * i for i in range(1260)], f_saas)

    # 4. STOCK_NEW: recently listed (<2y) & cash-burning -> cash runway, PE suppressed
    f_new = _synthetic_fundamentals(
        sector="Technology",
        industry="Software - Application",
        rev_q_start=1e9,
        rev_q_end=3e9,
        net_margin_start=-0.20,
        net_margin_end=-0.15,
        eps_q=-0.5,
        eps_fy=(-0.4, -0.1),
        fcf_q=-0.5e9,
        ocf_q=-0.4e9,
        cash=6.0e9,
        total_debt=1.0e9,
    )
    _seed_symbol(conn, "STOCK_NEW", [30.0] * 180, f_new, dates_slice=DAYS[-180:])

    # Seed estimate_snapshots for STOCK_GROWTH (30d upward revision + 90d upward revision)
    fy1_end = f_growth["estimates"][0]["date"]
    day_last = date.fromisoformat(LAST)
    for delta_d, eps_v in ((90, 5.0), (30, 5.5), (0, 6.0)):
        snap_d = (day_last - timedelta(days=delta_d)).isoformat()
        store.upsert_estimate_snapshots(
            conn,
            "STOCK_GROWTH",
            snap_d,
            [{"date": fy1_end, "epsAvg": eps_v, "revenueAvg": 100e9, "numAnalystsEps": 18}],
            f"{snap_d}T22:00:00+00:00",
        )

    # Seed earnings calendar (STOCK_GROWTH inside 14d blackout)
    earn_soon = (day_last + timedelta(days=5)).isoformat()
    store.replace_earnings(conn, [("STOCK_GROWTH", earn_soon)], f"{LAST}T22:00:00+00:00")
    conn.commit()
    conn.close()
    return LAST


def test_stateless_valuation_screen_four_models_and_zero_legacy_personal_fields(client, db_path):
    _seed_four_archetypes(db_path)
    before = _dump(db_path)

    resp = client.get("/api/screens/valuation")
    assert resp.status_code == 200
    body = resp.json()
    assert body["version"] == v.VALUATION_VERSION == "v2.0"
    assert body["as_of"] == LAST
    assert body["risk_free"] == pytest.approx(4.3)
    assert len(body["rows"]) == 4

    by = {r["symbol"]: r for r in body["rows"]}
    # Confirm ALL legacy personal strategy fields are gone from the payload.
    for row in body["rows"]:
        for forbidden in ("play", "ladder", "decision", "role", "invalidation", "snapshot_date"):
            assert forbidden not in row

    # 1. STOCK_GROWTH
    g = by["STOCK_GROWTH"]
    assert g["active_model"] == "growth" and g["suggested_model"] == "growth"
    assert g["forward_pe_fy1"] is not None and g["pe_5y"]["median"] is not None
    assert g["fcf_yield_pct"] is not None and g["sbc_to_mcap_pct"] is not None
    assert g["eps_revisions"]["rev_30d"]["direction"] == "上修"
    assert g["eps_revisions"]["rev_90d"]["direction"] == "上修"
    assert g["earnings_status"] == "blackout" and g["days_to_earnings"] == 5

    # 2. STOCK_CYCLE -> Peak Low-PE Trap MUST be flagged red!
    cyc = by["STOCK_CYCLE"]
    assert cyc["active_model"] == "cycle"
    assert cyc["pb_5y"]["percentile_5y"] is not None and cyc["pb_5y"]["percentile_5y"] >= 75.0
    assert cyc["gross_margin_5y_pct"] is not None and cyc["gross_margin_5y_pct"] >= 75.0
    assert cyc["normalized_pe"] is not None
    assert cyc["peak_low_pe_trap"] is True
    assert (
        cyc["peak_low_pe_trap_reason"] is not None
        and "高峰低 PE 陷阱" in cyc["peak_low_pe_trap_reason"]
    )

    # 3. STOCK_SAAS -> EV/NTM Sales & Rule of 40
    saas = by["STOCK_SAAS"]
    assert saas["active_model"] == "saas_capex"
    assert saas["ev_ntm_sales"] is not None and saas["rule_of_40"] is not None
    assert saas["ev_ebitda_ttm"] is not None and saas["p_ocf_ttm"] is not None

    # 4. STOCK_NEW -> cash runway computed, meaningless PE suppressed
    new = by["STOCK_NEW"]
    assert new["active_model"] == "new"
    assert new["ttm_pe"] is None and new["forward_pe_fy1"] is None
    assert new["cash_runway_quarters"] == pytest.approx(12.0)
    assert new["cash_runway_months"] == pytest.approx(36.0)

    # Reading valuation screen MUST write zero rows to SQLite!
    assert _dump(db_path) == before
    # Legacy rebuild route is removed from OpenAPI and rejected on POST.
    assert "/api/valuation/rebuild" not in app.openapi()["paths"]
    assert client.post("/api/valuation/rebuild").status_code in {404, 405}


def test_query_symbols_model_overrides_and_validation_errors(client, db_path):
    _seed_four_archetypes(db_path)
    resp = client.get(
        "/api/screens/valuation",
        params={"symbols": "STOCK_GROWTH,STOCK_NEW", "model_overrides": "STOCK_GROWTH=cycle"},
    )
    assert resp.status_code == 200
    rows = resp.json()["rows"]
    assert [r["symbol"] for r in rows] == ["STOCK_GROWTH", "STOCK_NEW"]
    assert rows[0]["suggested_model"] == "growth"
    assert rows[0]["active_model"] == "cycle"
    assert rows[0]["model_overridden"] is True

    assert client.get("/api/screens/valuation", params={"as_of": "2026-1-1"}).status_code == 422
    assert (
        client.get(
            "/api/screens/valuation", params={"model_overrides": "STOCK_GROWTH=bogus"}
        ).status_code
        == 422
    )


def test_generic_adr_fx_conversion_and_unexplained_scale_guard(client, db_path):
    conn = connect(db_path)
    f_adr = _synthetic_fundamentals(
        sector="Technology",
        industry="Semiconductors",
        currency="TWD",
        is_adr=True,
        shares=5e9,
        profile_mcap=100e9,
        eps_fy=(50.0, 60.0),
    )
    _seed_symbol(conn, "STOCK_ADR", [100.0] * 1260, f_adr)
    conn.commit()
    conn.close()

    # Without USDTWD FX bars, refuses to compute distorted TWD multiples.
    no_fx = client.get("/api/screens/valuation", params={"symbols": "STOCK_ADR"}).json()["rows"][0]
    assert no_fx["forward_pe_fy1"] is None
    assert any("USDTWD" in lim for lim in no_fx["limitations"])

    # Add USDTWD = 32 -> 5:1 ADR ratio auto-inferred, USD forward EPS = 50*5/32 = 7.8125.
    conn = connect(db_path)
    store.upsert_instrument(conn, "USDTWD", "fx", None)
    store.upsert_bars(
        conn, "USDTWD", [Bar(d, 32.0, 32.0, 32.0, 32.0, None) for d in DAYS], "fmp", "t"
    )
    store.bump_generation(conn)
    conn.commit()
    conn.close()

    with_fx = client.get("/api/screens/valuation", params={"symbols": "STOCK_ADR"}).json()["rows"][
        0
    ]
    assert with_fx["currency"] == "USD"
    assert with_fx["eps_fy1"] == pytest.approx(50.0 * 5.0 / 32.0, abs=0.01)
    assert with_fx["adr_note"] is not None and "1 ADR = 5" in with_fx["adr_note"]


def test_http_stateless_calc_hydrates_read_only_and_rejects_bad_inputs(client, db_path):
    _seed_four_archetypes(db_path)
    before = _dump(db_path)

    resp = client.post(
        "/api/valuation/calc",
        json={
            "method": "forward_pe",
            "symbol": "STOCK_GROWTH",
            "bear": 18.0,
            "base": 22.0,
            "bull": 26.0,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["symbol"] == "STOCK_GROWTH" and body["as_of"] == LAST
    assert body["scenarios"][1]["target_price"] == pytest.approx(6.0 * 22.0)
    assert len(body["sensitivity"]) == 3
    assert _dump(db_path) == before

    bad = client.post(
        "/api/valuation/calc",
        json={
            "method": "forward_pe",
            "price": 100.0,
            "eps": 5.0,
            "bear": 30.0,
            "base": 20.0,
            "bull": 25.0,
        },
    )
    assert bad.status_code == 422


def test_cli_valuation_facts_and_calc_json_markdown_symbols_file_and_no_db(
    capsys, db_path, tmp_path
):
    _seed_four_archetypes(db_path)
    before = _dump(db_path)

    # 1. `tb valuation facts --symbols-file` (simulates .local/ watchlist consumption)
    sym_file = tmp_path / "local_watch.txt"
    sym_file.write_text(
        "# external research watchlist\nSTOCK_CYCLE\nSTOCK_GROWTH\n", encoding="utf-8"
    )

    code = cli_main(
        [
            "valuation",
            "facts",
            "--db",
            str(db_path),
            "--symbols-file",
            str(sym_file),
            "--format",
            "json",
        ],
        now=NOW,
    )
    out, err = capsys.readouterr()
    assert (code, err) == (0, "")
    payload = json.loads(out)
    assert set(payload) == ENVELOPE
    assert payload["command"] == "valuation facts"
    assert payload["as_of"] == LAST
    assert [r["symbol"] for r in payload["data"]["rows"]] == ["STOCK_CYCLE", "STOCK_GROWTH"]

    # Markdown output surfaces red Peak Low-PE Trap callout
    code_md = cli_main(
        ["valuation", "facts", "--db", str(db_path), "--symbols", "STOCK_CYCLE", "--format", "md"],
        now=NOW,
    )
    out_md, err_md = capsys.readouterr()
    assert (code_md, err_md) == (0, "")
    assert "# 无状态估值事实表" in out_md and "高峰低 PE 陷阱警示" in out_md

    # 2. `tb valuation calc --spec` hydrated from DB (read-only)
    spec_db = tmp_path / "calc_db.json"
    spec_db.write_text(
        json.dumps(
            {"method": "forward_pe", "symbol": "STOCK_GROWTH", "bear": 15, "base": 20, "bull": 25}
        ),
        encoding="utf-8",
    )
    code_c = cli_main(
        ["valuation", "calc", "--spec", str(spec_db), "--db", str(db_path), "--format", "md"],
        now=NOW,
    )
    out_c, err_c = capsys.readouterr()
    assert (code_c, err_c) == (0, "")
    assert "三情景目标价" in out_c and "敏感性矩阵" in out_c
    assert _dump(db_path) == before

    # 3. Self-contained pure offline `tb valuation calc --spec` works with NO database file!
    spec_offline = tmp_path / "calc_offline.json"
    spec_offline.write_text(
        json.dumps(
            {
                "method": "ev_sales",
                "symbol": "STOCK_SAAS",
                "price": 100.0,
                "revenue": 20e9,
                "net_debt": -5e9,
                "shares": 1e9,
                "bear": 4.0,
                "base": 6.0,
                "bull": 8.0,
            }
        ),
        encoding="utf-8",
    )
    missing_db = tmp_path / "does_not_exist.sqlite"
    code_off = cli_main(
        ["valuation", "calc", "--spec", str(spec_offline), "--db", str(missing_db)],
        now=NOW,
    )
    out_off, err_off = capsys.readouterr()
    assert (code_off, err_off) == (0, "")
    assert not missing_db.exists()
    off_payload = json.loads(out_off)
    assert off_payload["command"] == "valuation calc"
    assert off_payload["data"]["scenarios"][1]["target_price"] == pytest.approx(125.0)

    # 4. Real subprocess entry point `tb valuation facts`
    tb_bin = str(Path(sys.executable).with_name("tb"))
    done = _cli([tb_bin, "valuation", "facts", "--db", str(db_path)], db_path)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)["command"] == "valuation facts"


def test_refresh_fundamentals_archives_estimate_snapshots_and_breaks_on_429(db_path, monkeypatch):
    conn = connect(db_path)
    sample = _synthetic_fundamentals(sector="Technology", industry="Consumer Electronics")

    def _ok_fetch(_http, _symbol, kind):
        return sample[kind]

    monkeypatch.setattr("app.actions.refresh.fmp.fetch_fundamental", _ok_fetch)
    res = refresh_fundamentals(conn, httpx.Client(), ["STOCK_GROWTH"], NOW, force=True)
    assert len(res) == 1 and res[0].status == "updated"
    snaps = store.get_estimate_snapshots(conn, "STOCK_GROWTH")
    assert len(snaps) == 2
    assert snaps[0]["eps_avg"] == pytest.approx(6.0)

    # 429 quota error trips circuit breaker cleanly and preserves existing snapshots.
    req = httpx.Request("GET", "https://example.invalid/income-statement")
    resp_429 = httpx.Response(429, request=req)

    def _429_fetch(_http, _symbol, _kind):
        raise httpx.HTTPStatusError("429", request=req, response=resp_429)

    monkeypatch.setattr("app.actions.refresh.fmp.fetch_fundamental", _429_fetch)
    q_res = refresh_fundamentals(conn, httpx.Client(), ["STOCK_A", "STOCK_B"], NOW, force=True)
    assert len(q_res) == 2
    assert all(r.fmp_quota_limited for r in q_res)
    assert "熔断" in (q_res[1].message or "")
    # Prior snapshots remain intact.
    assert len(store.get_estimate_snapshots(conn, "STOCK_GROWTH")) == 2
    conn.close()
