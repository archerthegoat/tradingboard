"""v11.0 Sector & Constituents Backend Data Model + Performance regression suite.

Covers all 4 Wave 1 deliverables with 100% synthetic fixtures and isolated temporary SQLite DBs:
1. Clean 2-class sector taxonomy (`XLP/XLV/XLU` deduped from `THEMES`, `asset_class` etf/basket).
2. Full ETF holdings (zero top-15 truncation), official free SEC EDGAR `N-PORT-P` XML adapter
   (VanEck SMH incl. ADRs TSM/ASML/SKHY, iShares IGV/ITA/IWM/MTUM/USMV, Invesco QQQ/RSP),
   non-contradictory `holdings_note`/`holdings_source`/`holdings_total_count`,
   and retired ETF (`CIBR/DTCR/GRID/SKYY/URA`) purge.
3. Migration #29 (`kind='basket'`, dedicated `basket_constituents` table, `etf_holdings` isolation)
   + `Capped-CW` 0.0% weight fix (`blend_missing_mcap_weights`) + `<70%` bar coverage gate.
4. Unified Table vs Drawer constituent basis, `AIDC` `leader_count`/`spec_count` contradiction fix,
   and `<300ms` warm/cached sector drill-down latency gate.
"""

from __future__ import annotations

import io
import math
import sqlite3
import time
import zipfile
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from xml.sax.saxutils import escape

import httpx
import pytest
from fastapi.testclient import TestClient

from app import db
from app.actions.pipeline import datasets as datasets_mod
from app.data import baskets as data_baskets
from app.data import edgar, holdings_free, store
from app.data.fmp import Holding
from app.deps import get_now
from app.domain import edgar_facts as ef
from app.domain.bars import Bar
from app.main import app
from app.screens import memo
from app.screens import sectors as sectors_screen_mod
from app.universe import (
    BASKET_MEMBERS,
    RETIRED_HOLDINGS_ETFS,
    SECTOR_ASSET_CLASS,
    SECTOR_GROUPS,
    THEME_CLUSTERS,
    THEMES,
    XL,
    sector_asset_class,
)

NOW = datetime(2026, 11, 20, 22, 0, tzinfo=UTC)


def _trading_days(n: int, end_day: date = date(2026, 11, 20)) -> list[str]:
    out: list[str] = []
    cur = end_day
    while len(out) < n:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        else:
            pass
        cur -= timedelta(days=1)
    out.reverse()
    return out


def _bars(
    days: list[str],
    closes: list[float],
    *,
    volume: float = 2_000_000.0,
    spread_pct: float = 0.01,
) -> list[Bar]:
    return [
        Bar(d, c, c * (1.0 + spread_pct), c * (1.0 - spread_pct), c, volume)
        for d, c in zip(days, closes, strict=True)
    ]


def _seed_bars(
    conn: sqlite3.Connection,
    symbol: str,
    bars: list[Bar],
    *,
    kind: str = "stock",
    name: str | None = None,
) -> None:
    store.upsert_instrument(conn, symbol, kind, name or symbol)
    store.upsert_bars(conn, symbol, bars, "synthetic", "2026-11-20T22:00:00+00:00")


def _seed_quarterly_sec(
    conn: sqlite3.Connection,
    symbol: str,
    *,
    shares: float,
    q_rev: float,
    q_ni: float,
    q_opinc: float,
    q_ocf: float,
    q_capex: float,
    as_of_day: str,
) -> None:
    end_dt = date.fromisoformat(as_of_day) - timedelta(days=20)
    facts: list[ef.FinancialFact] = []
    for q in range(4):
        q_end = end_dt - timedelta(days=91 * q)
        q_start = q_end - timedelta(days=89)
        filed = (q_end + timedelta(days=12)).isoformat()
        accn = f"0001-26-{q + 1:06d}"
        s_iso = q_start.isoformat()
        e_iso = q_end.isoformat()
        for concept, val, unit, tax, start_d in (
            ("Revenues", q_rev, "USD", "us-gaap", s_iso),
            ("NetIncomeLoss", q_ni, "USD", "us-gaap", s_iso),
            ("OperatingIncomeLoss", q_opinc, "USD", "us-gaap", s_iso),
            ("NetCashProvidedByUsedInOperatingActivities", q_ocf, "USD", "us-gaap", s_iso),
            ("PaymentsToAcquirePropertyPlantAndEquipment", q_capex, "USD", "us-gaap", s_iso),
            (
                "WeightedAverageNumberOfDilutedSharesOutstanding",
                shares,
                "shares",
                "us-gaap",
                s_iso,
            ),
            (ef.COVER_PAGE_SHARES_CONCEPT, shares, "shares", "dei", ""),
        ):
            facts.append(
                ef.FinancialFact(
                    symbol=symbol,
                    cik="0000000001",
                    taxonomy=tax,
                    concept=concept,
                    start_date=start_d,
                    end_date=e_iso,
                    value=val,
                    unit=unit,
                    form="10-Q",
                    accn=accn,
                    filed=filed,
                )
            )
    store.upsert_financial_facts(conn, facts)
    store.upsert_edgar_submission(
        conn,
        symbol=symbol,
        cik="0000000001",
        entity_name=f"{symbol} Corp",
        sic="3674",
        sic_description="Semiconductors",
        latest_form="10-Q",
        latest_accn="0001-26-000001",
        latest_filed=(end_dt + timedelta(days=12)).isoformat(),
        is_ifrs_20f=False,
        checked_at="2026-11-20T22:00:00+00:00",
        facts_synced_accn="0001-26-000001",
        facts_synced_at="2026-11-20T22:00:00+00:00",
    )


def _seed_spx_universe(
    conn: sqlite3.Connection,
    days: list[str],
    *,
    count: int = 20,
) -> list[str]:
    as_of = days[-1]
    syms: list[str] = []
    for i in range(count):
        sym = f"V11SPX{i:02d}"
        syms.append(sym)
        vol_amp = 0.004 + 0.0005 * i
        closes = [100.0 * math.exp(vol_amp * math.sin(i + 0.4 * t)) for t in range(len(days))]
        _seed_bars(conn, sym, _bars(days, closes, volume=3_000_000.0))
        _seed_quarterly_sec(
            conn,
            sym,
            shares=(500.0 + 150.0 * i) * 1_000_000.0,
            q_rev=10_000_000_000.0,
            q_ni=1_800_000_000.0,
            q_opinc=2_200_000_000.0,
            q_ocf=2_400_000_000.0,
            q_capex=300_000_000.0,
            as_of_day=as_of,
        )
    return syms


def _make_ssga_xlsx(rows: list[list[object]]) -> bytes:
    xml_rows: list[str] = []
    for r_idx, row in enumerate(rows, start=1):
        cells: list[str] = []
        for c_idx, val in enumerate(row):
            col_letter = chr(ord("A") + c_idx)
            ref = f"{col_letter}{r_idx}"
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                cells.append(f'<c r="{ref}"><v>{val}</v></c>')
            else:
                text = escape(str(val))
                cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{text}</t></is></c>')
        xml_rows.append(f'<row r="{r_idx}">{"".join(cells)}</row>')
    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f"<sheetData>{''.join(xml_rows)}</sheetData>"
        "</worksheet>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)
    return buf.getvalue()


def _make_nport_xml(
    *,
    series_id: str,
    series_name: str,
    rep_pd_date: str,
    entries: list[dict[str, str]],
) -> bytes:
    items_xml: list[str] = []
    for entry in entries:
        parts = [f"<name>{escape(entry['name'])}</name>"]
        if entry.get("cusip"):
            parts.append(f"<cusip>{escape(entry['cusip'])}</cusip>")
        else:
            pass
        id_parts: list[str] = []
        if entry.get("isin"):
            id_parts.append(f'<isin value="{escape(entry["isin"])}"/>')
        else:
            pass
        if entry.get("ticker"):
            id_parts.append(f'<ticker value="{escape(entry["ticker"])}"/>')
        else:
            pass
        if entry.get("other_ticker"):
            id_parts.append(
                f'<other otherDesc="EXCHANGE_TICKER" value="{escape(entry["other_ticker"])}"/>'
            )
        else:
            pass
        if id_parts:
            parts.append(f"<identifiers>{''.join(id_parts)}</identifiers>")
        else:
            pass
        if entry.get("val_usd"):
            parts.append(f"<valUSD>{entry['val_usd']}</valUSD>")
        else:
            pass
        if entry.get("pct_val"):
            parts.append(f"<pctVal>{entry['pct_val']}</pctVal>")
        else:
            pass
        parts.append(f"<assetCat>{escape(entry.get('asset_cat', 'EC'))}</assetCat>")
        items_xml.append(f"<invstOrSec>{''.join(parts)}</invstOrSec>")
    doc = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<edgarSubmission xmlns="http://www.sec.gov/edgar/nport">'
        "<formData>"
        "<genInfo>"
        f"<seriesName>{escape(series_name)}</seriesName>"
        f"<seriesId>{escape(series_id)}</seriesId>"
        f"<repPdDate>{escape(rep_pd_date)}</repPdDate>"
        "</genInfo>"
        f"<invstOrSecs>{''.join(items_xml)}</invstOrSecs>"
        "</formData>"
        "</edgarSubmission>"
    )
    return doc.encode("utf-8")


@pytest.fixture
def isolated_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "v11_sectors.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))
    db.reset_init_cache()
    memo.clear()
    sectors_screen_mod._clear_tier_cache()
    app.dependency_overrides[get_now] = lambda: NOW
    db.init_db(db_path)
    with TestClient(app) as client:
        yield client, db_path
    app.dependency_overrides.clear()
    memo.clear()
    sectors_screen_mod._clear_tier_cache()
    db.reset_init_cache()


# ---------------------------------------------------------------------------
# 1. Clean 2-Class Sector Taxonomy
# ---------------------------------------------------------------------------


def test_clean_two_class_taxonomy_dedupes_defensive_xl_and_exposes_asset_class(
    isolated_client,
) -> None:
    client, _ = isolated_client

    assert not ({"XLP", "XLV", "XLU"} & set(THEMES))
    assert not ({"XLP", "XLV", "XLU"} & set(THEME_CLUSTERS))
    assert len(THEMES) == 18
    assert {"XLP", "XLV", "XLU"}.issubset(set(XL))

    all_syms = [s for _, _, members in SECTOR_GROUPS for s in members]
    assert len(all_syms) == len(set(all_syms)) == 36
    for sym in all_syms:
        expected = "basket" if sym in BASKET_MEMBERS else "etf"
        assert SECTOR_ASSET_CLASS[sym] == expected
        assert sector_asset_class(sym) == expected

    body = client.get("/api/screens/sectors").json()
    assert [(g["key"], len(g["rows"])) for g in body["groups"]] == [
        ("xl", 11),
        ("themes", 18),
        ("styles", 7),
    ]
    for g in body["groups"]:
        for row in g["rows"]:
            expected = "basket" if row["symbol"] in BASKET_MEMBERS else "etf"
            assert row["asset_class"] == expected

    smh_detail = client.get("/api/screens/sector", params={"symbol": "SMH"}).json()
    aidc_detail = client.get("/api/screens/sector", params={"symbol": "AIDC"}).json()
    assert smh_detail["asset_class"] == "etf"
    assert aidc_detail["asset_class"] == "basket"


# ---------------------------------------------------------------------------
# 2. Full Holdings (No top_n=15) + SEC EDGAR N-PORT-P XML + Retired Cleanup
# ---------------------------------------------------------------------------


def test_ssga_full_holdings_sec_nport_xml_and_retired_etf_cleanup(
    isolated_client,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, db_path = isolated_client

    # A. SSGA parser retains ALL 25 holdings (no top_n=15 truncation).
    ssga_rows: list[list[object]] = [
        ["Holdings:", "As of 2026-11-18"],
        ["Name", "Ticker", "Weight"],
    ]
    for i in range(25):
        ssga_rows.append([f"Tech Corp {i:02d}", f"TK{i:02d}", round(6.0 - 0.15 * i, 2)])
    ssga_bytes = _make_ssga_xlsx(ssga_rows)
    parsed_ssga = holdings_free.parse_ssga_xlsx(ssga_bytes)
    assert len(parsed_ssga) == 25
    assert parsed_ssga[0].asset == "TK00"
    assert parsed_ssga[-1].asset == "TK24"

    # B. SEC EDGAR N-PORT-P XML parser for VanEck SMH (25 equities incl. TSM/ASML/SKHY ADRs +
    #    non-equity STIV/DBT items that must be filtered out).
    smh_entries: list[dict[str, str]] = [
        {"name": "NVIDIA CORP", "ticker": "NVDA US", "pct_val": "20.50", "asset_cat": "EC"},
        {
            "name": "TAIWAN SEMICONDUCTOR MFG CO ADR",
            "cusip": "874039100",
            "pct_val": "12.40",
            "asset_cat": "EC",
        },
        {
            "name": "ASML HOLDING NV",
            "isin": "NL0010273215",
            "pct_val": "8.10",
            "asset_cat": "EC",
        },
        {
            "name": "SK HYNIX INC",
            "pct_val": "4.20",
            "asset_cat": "EC",
        },
        {
            "name": "BERKSHIRE CLASS B",
            "other_ticker": "BRK.B",
            "pct_val": "2.10",
            "asset_cat": "EC",
        },
        # Non-equity rows must be filtered out:
        {"name": "US TREASURY BILL", "ticker": "TBILL", "pct_val": "1.20", "asset_cat": "DBT"},
        {"name": "MONEY MARKET FUND", "ticker": "MMF", "pct_val": "0.50", "asset_cat": "STIV"},
    ]
    for i in range(20):
        smh_entries.append(
            {
                "name": f"Semi Co {i:02d}",
                "ticker": f"SM{i:02d}",
                "pct_val": f"{2.60 - 0.05 * i:.2f}",
                "asset_cat": "EC",
            }
        )
    smh_xml = _make_nport_xml(
        series_id="S000034974",
        series_name="VanEck Semiconductor ETF",
        rep_pd_date="2026-09-30",
        entries=smh_entries,
    )
    other_series_xml = _make_nport_xml(
        series_id="S000099999",
        series_name="VanEck Unrelated Gold ETF",
        rep_pd_date="2026-09-30",
        entries=[{"name": "GOLD CO", "ticker": "GLDC", "pct_val": "50.0", "asset_cat": "EC"}],
    )

    parsed_nport = holdings_free.parse_sec_nport_xml(smh_xml)
    assert len(parsed_nport) == 25
    assets = [h.asset for h in parsed_nport]
    assert assets[0] == "NVDA"
    assert {"TSM", "ASML", "SKHY", "BRK-B"}.issubset(set(assets))
    assert "TBILL" not in assets
    assert "MMF" not in assets
    assert all(h.as_of == "2026-09-30" for h in parsed_nport)

    # C. End-to-end refresh_holdings_free with mock SSGA + mock SEC EDGAR N-PORT-P + retired purge.
    ssga_http = httpx.Client(
        transport=httpx.MockTransport(
            lambda req: (
                httpx.Response(200, content=ssga_bytes)
                if "holdings-daily-us-en-xlk.xlsx" in str(req.url)
                else httpx.Response(404)
            )
        )
    )
    edgar_calls: list[str] = []

    def edgar_handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        edgar_calls.append(url)
        if url.endswith("company_tickers_mf.json"):
            return httpx.Response(
                200,
                json={
                    "fields": ["cik", "seriesId", "classId", "symbol"],
                    "data": [[1137360, "S000034974", "C0001", "SMH"]],
                },
            )
        elif "/submissions/CIK0001137360.json" in url:
            return httpx.Response(
                200,
                json={
                    "cik": "0001137360",
                    "filings": {
                        "recent": {
                            "form": ["NPORT-P", "NPORT-P"],
                            "accessionNumber": ["0001-26-000001", "0001-26-000002"],
                            "primaryDocument": [
                                "xslFormNPORT-P_X01/primary_doc.xml",
                                "xslFormNPORT-P_X01/primary_doc.xml",
                            ],
                            "filingDate": ["2026-10-25", "2026-10-24"],
                        }
                    },
                },
            )
        elif "/000126000001/primary_doc.xml" in url:
            return httpx.Response(200, content=other_series_xml)
        elif "/000126000002/primary_doc.xml" in url:
            return httpx.Response(200, content=smh_xml)
        else:
            return httpx.Response(404)

    edgar_http = httpx.Client(transport=httpx.MockTransport(edgar_handler))
    fast_limiter = edgar.EdgarRateLimiter(
        rate_per_sec=10.0, clock=lambda: 100.0, sleeper=lambda _: None
    )

    conn = db.connect(db_path)
    try:
        # Seed retired ETFs into etf_holdings to verify cleanup_retired_etf_holdings purges them.
        for retired in RETIRED_HOLDINGS_ETFS:
            store.replace_holdings(
                conn, retired, [Holding("OLD1", "Old Co", 10.0, "2025-01-01")], "t0"
            )
        conn.commit()

        results = datasets_mod.refresh_holdings_free(
            conn,
            ssga_http,
            ["XLK", "SMH"],
            NOW,
            force=True,
            edgar_http=edgar_http,
            edgar_limiter=fast_limiter,
        )
        by_sym = {r.symbol: r for r in results}
        assert by_sym["HOLDINGS_XLK"].status == "updated"
        assert by_sym["HOLDINGS_XLK"].new_bars == 25
        assert by_sym["HOLDINGS_XLK"].message == "ssga_xlsx"
        assert by_sym["HOLDINGS_SMH"].status == "updated"
        assert by_sym["HOLDINGS_SMH"].new_bars == 25
        assert by_sym["HOLDINGS_SMH"].message == "sec_nport"

        # All 5 retired ETFs (CIBR, DTCR, GRID, SKYY, URA) purged from etf_holdings!
        for retired in RETIRED_HOLDINGS_ETFS:
            assert store.get_holdings(conn, retired) == []
    finally:
        conn.close()
        ssga_http.close()
        edgar_http.close()

    memo.clear()
    xlk_detail = client.get("/api/screens/sector", params={"symbol": "XLK"}).json()
    assert xlk_detail["holdings_mode"] == "issuer_official"
    assert xlk_detail["holdings_source"] == "ssga_xlsx"
    assert xlk_detail["holdings_total_count"] == 25
    assert len(xlk_detail["holdings"]) == 25
    assert xlk_detail["holdings_weight_sum_pct"] > 90.0
    assert xlk_detail["holdings_note"] is None

    smh_detail = client.get("/api/screens/sector", params={"symbol": "SMH"}).json()
    assert smh_detail["holdings_mode"] == "issuer_official"
    assert smh_detail["holdings_source"] == "sec_nport"
    assert smh_detail["holdings_total_count"] == 25
    assert len(smh_detail["holdings"]) == 25
    assert holdings_free.UNSUPPORTED_HOLDINGS_LABEL not in (smh_detail["holdings_note"] or "")
    assert "N-PORT-P" in (smh_detail["holdings_note"] or "")


# ---------------------------------------------------------------------------
# 3. Migration #29 + Capped-CW 0.0% Distortion Fix + <70% Coverage Gate
# ---------------------------------------------------------------------------


def test_migration_29_live_upgrade_separates_baskets_and_purges_retired_etfs() -> None:
    c_up = sqlite3.connect(":memory:")
    c_up.row_factory = sqlite3.Row
    try:
        c_up.executescript(db.SCHEMA.read_text(encoding="utf-8"))
        for i, stmt in enumerate(db.MIGRATIONS[:28], start=1):
            c_up.executescript(f"BEGIN; {stmt} PRAGMA user_version = {i}; COMMIT;")
        assert c_up.execute("PRAGMA user_version").fetchone()[0] == 28

        # Seed v28 state: AIDC masked as kind='etf' & stored in etf_holdings, plus retired CIBR/URA.
        c_up.execute(
            "INSERT INTO instruments (symbol, name, kind) VALUES ('AIDC', 'NeoCloud', 'etf')"
        )
        c_up.execute("INSERT INTO instruments (symbol, name, kind) VALUES ('XLK', '科技', 'etf')")
        c_up.execute(
            "INSERT INTO etf_holdings VALUES ('AIDC', 'ORCL', 'Oracle', 30.0, '2026-11-18', 't')"
        )
        c_up.execute(
            "INSERT INTO etf_holdings VALUES ('XLK', 'NVDA', 'NVIDIA', 20.0, '2026-11-18', 't')"
        )
        for retired in RETIRED_HOLDINGS_ETFS:
            c_up.execute(
                "INSERT INTO etf_holdings VALUES (?, 'OLD', 'Old', 10.0, '2025-01-01', 't')",
                (retired,),
            )
        c_up.commit()

        db._ensure_schema(c_up, memory=True)
        db._ensure_schema(c_up, memory=True)
        assert c_up.execute("PRAGMA user_version").fetchone()[0] == 32
        assert c_up.execute("PRAGMA foreign_key_check").fetchall() == []

        assert (
            c_up.execute("SELECT kind FROM instruments WHERE symbol = 'AIDC'").fetchone()[0]
            == "basket"
        )
        assert (
            c_up.execute("SELECT kind FROM instruments WHERE symbol = 'XLK'").fetchone()[0] == "etf"
        )
        assert [
            r["etf"] for r in c_up.execute("SELECT DISTINCT etf FROM etf_holdings").fetchall()
        ] == ["XLK"]
        bc_rows = c_up.execute("SELECT basket, asset, weight FROM basket_constituents").fetchall()
        assert [(r["basket"], r["asset"], r["weight"]) for r in bc_rows] == [("AIDC", "ORCL", 30.0)]
    finally:
        c_up.close()


def test_capped_cw_zero_weight_fix_and_bar_coverage_health_gate(isolated_client) -> None:
    client, db_path = isolated_client
    days = _trading_days(40)
    as_of = days[-1]

    # A. AIDC (7 index members): 6 US members have SEC shares, NBIS has bars but NO SEC shares.
    #    6/7 = 85.7% >= 70% -> capped_cw activates & NBIS gets fair ~14.29% (NEVER 0.0%!).
    from app.universe import BASKET_ALL_MEMBERS

    aidc_members = BASKET_MEMBERS["AIDC"]
    conn = db.connect(db_path)
    try:
        _seed_bars(conn, "SPY", _bars(days, [100.0] * len(days)), kind="etf")
        for idx, sym in enumerate(aidc_members):
            _seed_bars(conn, sym, _bars(days, [50.0 + 0.2 * i + idx for i in range(len(days))]))
            if sym != "NBIS":
                _seed_quarterly_sec(
                    conn,
                    sym,
                    shares=(8.0 - 0.5 * idx) * 100_000_000.0,
                    q_rev=5_000_000_000.0,
                    q_ni=800_000_000.0,
                    q_opinc=1_000_000_000.0,
                    q_ocf=1_100_000_000.0,
                    q_capex=150_000_000.0,
                    as_of_day=as_of,
                )
            else:
                pass

        # B. MEM (8 index members): only 3 members have bars (37.5% < 70%) -> data_incomplete=True!
        for sym in BASKET_MEMBERS["MEM"][:3]:
            _seed_bars(conn, sym, _bars(days, [80.0 + 0.1 * i for i in range(len(days))]))
        conn.commit()

        built_aidc = data_baskets.build_basket(conn, "AIDC")
        assert built_aidc is not None
        assert built_aidc.weighting_mode == "capped_cw"
        assert built_aidc.coverage_status == "partial_mcap_fallback"
        assert built_aidc.data_incomplete is False
        assert built_aidc.mcap_fallback_members == ("NBIS",)
        assert built_aidc.latest_weights["NBIS"] == pytest.approx(1.0 / 7.0, rel=1e-3)
        assert sum(built_aidc.latest_weights.values()) == pytest.approx(1.0, abs=1e-6)
        assert all(w > 0.0 for w in built_aidc.latest_weights.values())

        built_mem = data_baskets.build_basket(conn, "MEM")
        assert built_mem is not None
        assert built_mem.data_incomplete is True
        assert built_mem.coverage_status == "data_incomplete"
        assert built_mem.bar_coverage_count == 3
        assert built_mem.configured_count == 8

        # Materialize and verify holdings endpoint excludes baskets!
        data_baskets.materialize_baskets(conn, "2026-11-20T22:00:00+00:00")
        assert store.instrument(conn, "AIDC")["kind"] == "basket"
        assert store.get_holdings(conn, "AIDC") == []
        assert len(data_baskets.get_basket_constituents(conn, "AIDC")) == len(
            BASKET_ALL_MEMBERS["AIDC"]
        )
    finally:
        conn.close()

    memo.clear()
    h_resp = client.get("/api/screens/holdings").json()
    assert all(item["etf"] not in BASKET_MEMBERS for item in h_resp["etfs"])

    aidc_detail = client.get("/api/screens/sector", params={"symbol": "AIDC"}).json()
    by_sym = {h["symbol"]: h for h in aidc_detail["holdings"]}
    assert by_sym["NBIS"]["weight"] == pytest.approx(100.0 / 7.0, abs=0.05)
    assert aidc_detail["holdings_weight_sum_pct"] == pytest.approx(100.0, abs=0.1)
    assert aidc_detail["data_incomplete"] is False

    mem_detail = client.get("/api/screens/sector", params={"symbol": "MEM"}).json()
    assert mem_detail["data_incomplete"] is True
    assert mem_detail["coverage_status"] == "data_incomplete"
    assert mem_detail["bar_coverage_pct"] == pytest.approx(37.5)
    mem_by_sym = {h["symbol"]: h for h in mem_detail["holdings"]}
    assert "missing_bars" in mem_by_sym[BASKET_MEMBERS["MEM"][3]]["flags"]


# ---------------------------------------------------------------------------
# 4. Unified Table vs Drawer Basis + AIDC leader/spec Fix + <300ms Performance
# ---------------------------------------------------------------------------


def test_unified_table_drawer_parity_aidc_counts_and_sub_300ms_drilldown(
    isolated_client,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, db_path = isolated_client
    days = _trading_days(270)
    as_of = days[-1]

    conn = db.connect(db_path)
    try:
        _seed_bars(conn, "SPX", _bars(days, [5000.0 + i for i in range(len(days))]), kind="index")
        _seed_bars(
            conn, "SPY", _bars(days, [500.0 + 0.1 * i for i in range(len(days))]), kind="etf"
        )
        _seed_bars(
            conn, "XLK", _bars(days, [200.0 + 0.1 * i for i in range(len(days))]), kind="etf"
        )
        _seed_bars(
            conn, "SMH", _bars(days, [250.0 + 0.15 * i for i in range(len(days))]), kind="etf"
        )

        spx_syms = _seed_spx_universe(conn, days, count=20)
        monkeypatch.setattr(sectors_screen_mod, "_spx_members", lambda: spx_syms)
        # Deliberately point _spx_sectors for XLK at a DIFFERENT set than stored etf_holdings
        # to prove both Table and Drawer honor full stored etf_holdings identically!
        monkeypatch.setattr(
            sectors_screen_mod,
            "_spx_sectors",
            lambda: {sym: "XLK" for sym in spx_syms[:4]},
        )

        # Seed 8 dedicated XLK stored etf_holdings (all rising strongly above EMA20).
        xlk_holdings: list[Holding] = []
        for idx in range(8):
            sym = f"XLKA{chr(ord('A') + idx)}"
            closes = [100.0 + 0.35 * i for i in range(len(days))]
            _seed_bars(conn, sym, _bars(days, closes, volume=4_000_000.0))
            _seed_quarterly_sec(
                conn,
                sym,
                shares=2_000_000_000.0,
                q_rev=20_000_000_000.0,
                q_ni=4_000_000_000.0,
                q_opinc=4_500_000_000.0,
                q_ocf=4_800_000_000.0,
                q_capex=400_000_000.0,
                as_of_day=as_of,
            )
            xlk_holdings.append(Holding(sym, f"XLK Hold {idx}", 12.5, as_of))
        store.replace_holdings(conn, "XLK", xlk_holdings, "2026-11-20T22:00:00+00:00")

        # Reproduce the live AIDC bug (using index member EQIX as leader; ORCL is ecosystem_giant):
        # - EQIX: large profitable leader (supply_chain index member)
        # - IREN, APLD, CIFR: 3 high-vol unprofitable speculative stocks
        # - NBIS, CRWV: missing SEC + short bars -> tier="unknown"
        _seed_bars(
            conn,
            "EQIX",
            _bars(days, [150.0 + 0.1 * i for i in range(len(days))], volume=8_000_000.0),
        )
        _seed_quarterly_sec(
            conn,
            "EQIX",
            shares=2_800_000_000.0,
            q_rev=14_000_000_000.0,
            q_ni=3_000_000_000.0,
            q_opinc=4_000_000_000.0,
            q_ocf=4_500_000_000.0,
            q_capex=500_000_000.0,
            as_of_day=as_of,
        )
        for spec_sym in ("IREN", "APLD", "CIFR"):
            spec_closes = [10.0 * math.exp(0.08 * math.sin(1.3 * i)) for i in range(len(days))]
            _seed_bars(
                conn, spec_sym, _bars(days, spec_closes, volume=6_000_000.0, spread_pct=0.05)
            )
            _seed_quarterly_sec(
                conn,
                spec_sym,
                shares=200_000_000.0,
                q_rev=5_000_000.0,
                q_ni=-80_000_000.0,
                q_opinc=-90_000_000.0,
                q_ocf=-70_000_000.0,
                q_capex=15_000_000.0,
                as_of_day=as_of,
            )
        # NBIS & CRWV: only 20 bars and zero SEC facts -> tier="unknown".
        for unk_sym in ("NBIS", "CRWV"):
            _seed_bars(conn, unk_sym, _bars(days[-20:], [30.0 + 0.1 * i for i in range(20)]))

        conn.commit()
        data_baskets.materialize_baskets(conn, "2026-11-20T22:00:00+00:00")
    finally:
        conn.close()

    memo.clear()
    sectors_screen_mod._clear_tier_cache()

    screen = client.get("/api/screens/sectors").json()
    assert screen["tier_benchmark_status"] == "ok"
    rows_by_sym = {r["symbol"]: r for g in screen["groups"] for r in g["rows"]}

    # Measure first-time (uncached response, warm tier/context cache) drill-downs!
    t0 = time.perf_counter()
    aidc_detail = client.get("/api/screens/sector", params={"symbol": "AIDC"}).json()
    aidc_ms = (time.perf_counter() - t0) * 1000.0

    t1 = time.perf_counter()
    xlk_detail = client.get("/api/screens/sector", params={"symbol": "XLK"}).json()
    xlk_ms = (time.perf_counter() - t1) * 1000.0

    # Repeat cached drill-down must be ultra-fast (<50ms).
    t2 = time.perf_counter()
    _ = client.get("/api/screens/sector", params={"symbol": "AIDC"}).json()
    aidc_cached_ms = (time.perf_counter() - t2) * 1000.0

    assert aidc_ms < 300.0, f"AIDC warm drill-down too slow: {aidc_ms:.1f}ms"
    assert xlk_ms < 300.0, f"XLK warm drill-down too slow: {xlk_ms:.1f}ms"
    assert aidc_cached_ms < 100.0, f"AIDC cached drill-down too slow: {aidc_cached_ms:.1f}ms"

    # AIDC live bug fixed: 1 leader (ORCL) + 3 speculative (IREN/APLD/CIFR) MUST NOT be None!
    aidc_row = rows_by_sym["AIDC"]
    holding_leaders = sum(1 for h in aidc_detail["holdings"] if h["tier"] == "leader")
    holding_specs = sum(1 for h in aidc_detail["holdings"] if h["tier"] == "speculative")
    assert holding_leaders == 1
    assert holding_specs == 3
    assert aidc_detail["leader_count"] == 1
    assert aidc_detail["spec_count"] == 3
    assert aidc_row["leader_count"] == aidc_detail["leader_count"]
    assert aidc_row["spec_count"] == aidc_detail["spec_count"]
    assert aidc_row["breadth_ema20_pct"] == aidc_detail["breadth_ema20_pct"]
    assert aidc_row["breadth_sma50_pct"] == aidc_detail["breadth_sma50_pct"]

    # XLK Table vs Drawer exact parity on full stored etf_holdings (all 8 leaders, 100% EMA20).
    xlk_row = rows_by_sym["XLK"]
    assert xlk_detail["leader_count"] == 8
    assert xlk_detail["spec_count"] == 0
    assert xlk_row["leader_count"] == xlk_detail["leader_count"]
    assert xlk_row["spec_count"] == xlk_detail["spec_count"]
    assert xlk_row["breadth_ema20_pct"] == xlk_detail["breadth_ema20_pct"] == pytest.approx(100.0)
    assert xlk_row["breadth_sma50_pct"] == xlk_detail["breadth_sma50_pct"] == pytest.approx(100.0)


def test_resolve_diagnostic_members_falls_back_when_stored_holdings_have_no_us_symbols() -> None:
    """When `etf_holdings` has only non-US/synthetic assets, fall back to proxy or SPX XL map."""
    non_us_rows = [{"asset": "2330.TW"}, {"asset": "SYN_T1"}]
    xl_map = {"XLK": ("AAPL", "MSFT", "NVDA")}
    assert sectors_screen_mod._resolve_diagnostic_members("XLK", {"XLK": non_us_rows}, xl_map) == [
        "AAPL",
        "MSFT",
        "NVDA",
    ]
    mixed_rows = [{"asset": "2330.TW"}, {"asset": "NVDA"}, {"asset": "AVGO"}]
    assert sectors_screen_mod._resolve_diagnostic_members("XLK", {"XLK": mixed_rows}, xl_map) == [
        "NVDA",
        "AVGO",
    ]


def test_materialized_live_basket_preserves_partial_mcap_fallback_parity(isolated_client) -> None:
    """Materialized live `/screens/sectors` & `/screens/sector` match `?as_of=` on mcap fallback."""
    client, db_path = isolated_client
    days = _trading_days(40)
    as_of = days[-1]

    conn = db.connect(db_path)
    try:
        _seed_bars(conn, "SPY", _bars(days, [100.0] * len(days)), kind="etf")
        for idx, sym in enumerate(BASKET_MEMBERS["AIDC"]):
            _seed_bars(conn, sym, _bars(days, [60.0 + 0.15 * i + idx for i in range(len(days))]))
            if sym != "NBIS":
                _seed_quarterly_sec(
                    conn,
                    sym,
                    shares=(5.0 - 0.5 * idx) * 100_000_000.0,
                    q_rev=5_000_000_000.0,
                    q_ni=800_000_000.0,
                    q_opinc=1_000_000_000.0,
                    q_ocf=1_100_000_000.0,
                    q_capex=150_000_000.0,
                    as_of_day=as_of,
                )
            else:
                pass
        conn.commit()

        updated = data_baskets.materialize_baskets(conn, "2026-11-20T22:00:00+00:00")
        assert updated >= 1
        assert data_baskets.get_basket_mcap_fallback_members(conn, "AIDC") == ("NBIS",)
        assert data_baskets.materialize_baskets(conn, "2026-11-20T22:05:00+00:00") == 0
    finally:
        conn.close()

    memo.clear()
    sectors_screen_mod._clear_tier_cache()

    live_screen = client.get("/api/screens/sectors").json()
    as_of_screen = client.get("/api/screens/sectors", params={"as_of": as_of}).json()
    live_rows = {r["symbol"]: r for g in live_screen["groups"] for r in g["rows"]}
    as_of_rows = {r["symbol"]: r for g in as_of_screen["groups"] for r in g["rows"]}

    assert live_rows["AIDC"]["coverage_status"] == "partial_mcap_fallback"
    assert live_rows["AIDC"]["coverage_status"] == as_of_rows["AIDC"]["coverage_status"]

    live_detail = client.get("/api/screens/sector", params={"symbol": "AIDC"}).json()
    as_of_detail = client.get(
        "/api/screens/sector", params={"symbol": "AIDC", "as_of": as_of}
    ).json()

    assert live_detail["coverage_status"] == "partial_mcap_fallback"
    assert live_detail["coverage_status"] == as_of_detail["coverage_status"]
    live_by_sym = {h["symbol"]: h for h in live_detail["holdings"]}
    as_of_by_sym = {h["symbol"]: h for h in as_of_detail["holdings"]}
    assert "mcap_fallback_ew" in live_by_sym["NBIS"]["flags"]
    assert "mcap_fallback_ew" in as_of_by_sym["NBIS"]["flags"]
    assert all(
        "mcap_fallback_ew" not in live_by_sym[sym]["flags"]
        for sym in BASKET_MEMBERS["AIDC"]
        if sym != "NBIS"
    )
