"""TB-S3 tests: v3.1 Core Sectors v2 API (`GET /api/screens/sectors`, `GET /api/screens/sector`)
and `tb snapshot sectors` CLI contract extensions.

100% synthetic offline fixtures (zero real holdings, zero network, zero touches to real SQLite).
Covers:
- Top-level & `SectorRow` additive contract (`tier_version`, `basket_version`, `resilience_version`,
  `pullback_window`, `cluster`, `weighting_mode`, `median_1w/1m/3m`, `skew_gap_1w/1m`,
  `hype_share_1w`, `is_local_hype`, `spec_spread_1w`, `breadth_ema20_pct`, `breadth_sma50_pct`,
  `leader_count`, `spec_count`, `flow_coverage`).
- Flow coverage `>= 70%` partial-sum gate vs `< 70%` fail-closed `None` with honest `X/N` display.
- `SectorDetail` & `HoldingRow` (`holdings_mode` custom_basket/curated_proxy/issuer_official,
  `purity_note`, `tier`/`scale`/`confidence`/`flags`/`is_theme_anchor`, `adv20`/`adr20_pct`/
  `vol63_pct`, `rel_1w`/`rel_vs_sector_1m`, `d_atr`/`s50`/`rr`/`resilience_status`/reclaim dates/
  `event_gap_flag`, and `large_net_pct_dv` honesty guards).
- Fail-closed SPX `< 90%` benchmark coverage & missing SPX `pullback_window` (never mimics SPY).
- Strict `as_of` point-in-time invariance (future bars, filings, and flows never leak) and zero DB
  writes on read paths.
"""

from __future__ import annotations

import math
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.cli import snapshots as cli_snapshots
from app.data import longbridge, store
from app.data.fmp import Holding
from app.db import connect
from app.deps import get_now
from app.domain import baskets as domain_baskets
from app.domain import constituent_tier, resilience
from app.domain.bars import Bar
from app.domain.edgar_facts import FinancialFact
from app.main import app
from app.screens import memo
from app.screens import sectors as sectors_screen_mod
from app.universe import BASKET_MEMBERS, BASKET_PURITY_NOTES, INDUSTRY_PROXY_MEMBERS, THEME_CLUSTERS

NOW = datetime(2026, 11, 6, 15, 0, tzinfo=UTC)


def _trading_days(n: int, start: str = "2024-06-03") -> list[str]:
    cur = date.fromisoformat(start)
    out: list[str] = []
    while len(out) < n:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        cur += timedelta(days=1)
    return out


def _bars_from_closes(
    days: list[str],
    closes: list[float],
    *,
    volume: float | None = 5_000_000.0,
    spread_pct: float = 0.01,
) -> list[Bar]:
    out: list[Bar] = []
    for d, c in zip(days, closes, strict=True):
        hi = c * (1.0 + spread_pct)
        lo = c * (1.0 - spread_pct)
        out.append(Bar(d, c, hi, lo, c, volume))
    return out


def _seed_bars(
    conn,
    symbol: str,
    bars: list[Bar],
    *,
    kind: str = "stock",
    name: str | None = None,
) -> None:
    store.upsert_instrument(conn, symbol, kind, name or symbol)
    store.upsert_bars(conn, symbol, bars, "synthetic", "2026-11-06T00:00:00+00:00")


def _seed_quarterly_sec(
    conn,
    symbol: str,
    *,
    shares: float,
    q_rev: float,
    q_ni: float,
    q_opinc: float,
    q_ocf: float,
    q_capex: float,
    as_of_day: str,
    sic: str = "3571",
    num_quarters: int = 8,
) -> None:
    """Seed strictly sequential 10-Q quarterly facts + cover-page shares filed <= `as_of_day`."""
    end_anchor = date.fromisoformat(as_of_day) - timedelta(days=40)
    cik = f"0000{abs(hash(symbol)) % 900000 + 100000}"
    facts: list[FinancialFact] = []
    for q in range(num_quarters):
        q_end = end_anchor - timedelta(days=91 * (num_quarters - 1 - q))
        q_start = q_end - timedelta(days=89)
        filed = q_end + timedelta(days=25)
        accn = f"0001-{symbol}-Q{q:02d}"
        s_iso = q_start.isoformat()
        e_iso = q_end.isoformat()
        f_iso = filed.isoformat()
        facts.extend(
            [
                FinancialFact(
                    symbol,
                    cik,
                    "us-gaap",
                    "Revenues",
                    s_iso,
                    e_iso,
                    q_rev,
                    "USD",
                    "10-Q",
                    accn,
                    f_iso,
                ),
                FinancialFact(
                    symbol,
                    cik,
                    "us-gaap",
                    "NetIncomeLoss",
                    s_iso,
                    e_iso,
                    q_ni,
                    "USD",
                    "10-Q",
                    accn,
                    f_iso,
                ),
                FinancialFact(
                    symbol,
                    cik,
                    "us-gaap",
                    "OperatingIncomeLoss",
                    s_iso,
                    e_iso,
                    q_opinc,
                    "USD",
                    "10-Q",
                    accn,
                    f_iso,
                ),
                FinancialFact(
                    symbol,
                    cik,
                    "us-gaap",
                    "NetCashProvidedByUsedInOperatingActivities",
                    s_iso,
                    e_iso,
                    q_ocf,
                    "USD",
                    "10-Q",
                    accn,
                    f_iso,
                ),
                FinancialFact(
                    symbol,
                    cik,
                    "us-gaap",
                    "PaymentsToAcquirePropertyPlantAndEquipment",
                    s_iso,
                    e_iso,
                    q_capex,
                    "USD",
                    "10-Q",
                    accn,
                    f_iso,
                ),
                FinancialFact(
                    symbol,
                    cik,
                    "us-gaap",
                    "WeightedAverageNumberOfDilutedSharesOutstanding",
                    s_iso,
                    e_iso,
                    shares,
                    "shares",
                    "10-Q",
                    accn,
                    f_iso,
                ),
                FinancialFact(
                    symbol,
                    cik,
                    "dei",
                    "EntityCommonStockSharesOutstanding",
                    "",
                    e_iso,
                    shares,
                    "shares",
                    "10-Q",
                    accn,
                    f_iso,
                ),
            ]
        )
    store.upsert_financial_facts(conn, facts)
    store.upsert_edgar_submission(
        conn,
        symbol=symbol,
        cik=cik,
        entity_name=f"{symbol} Corp",
        sic=sic,
        sic_description="Synthetic Tech",
        latest_form="10-Q",
        latest_accn=facts[-1].accn,
        latest_filed=facts[-1].filed,
        is_ifrs_20f=False,
        checked_at="2026-11-06T00:00:00+00:00",
        facts_synced_accn=facts[-1].accn,
        facts_synced_at="2026-11-06T00:00:00+00:00",
    )


@pytest.fixture
def env(tmp_path: Path, monkeypatch) -> tuple[TestClient, Path]:
    db_path = tmp_path / "tb_s3.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))
    memo.clear()
    sectors_screen_mod._clear_tier_cache()
    app.dependency_overrides[get_now] = lambda: NOW
    with TestClient(app) as client:
        yield client, db_path
    app.dependency_overrides.clear()
    memo.clear()
    sectors_screen_mod._clear_tier_cache()


def _seed_synthetic_spx_universe(
    conn,
    days: list[str],
    *,
    count: int = 20,
) -> list[str]:
    """Seed `count` synthetic SPX benchmark stocks spanning MCap $20B-$300B and Vol 15%-45%."""
    syms: list[str] = []
    n = len(days)
    as_of = days[-1]
    for idx in range(count):
        sym = f"SYNPX{idx:02d}"
        syms.append(sym)
        # Deterministic smooth oscillations with differentiated realized volatility.
        amp = 0.005 + 0.0012 * idx
        closes = [100.0 * math.exp(0.0002 * i + amp * math.sin(0.9 * i + idx)) for i in range(n)]
        _seed_bars(conn, sym, _bars_from_closes(days, closes, volume=8_000_000.0))
        # Market cap spans $25B up to $215B at close ~100 -> shares 250M to 2.15B.
        shares = 250_000_000.0 + idx * 100_000_000.0
        _seed_quarterly_sec(
            conn,
            sym,
            shares=shares,
            q_rev=12_000_000_000.0,
            q_ni=2_000_000_000.0,
            q_opinc=2_500_000_000.0,
            q_ocf=2_800_000_000.0,
            q_capex=400_000_000.0,
            as_of_day=as_of,
        )
    return syms


def test_sectors_screen_v31_additive_fields_hype_diagnostics_and_flow_gate(env, monkeypatch):
    client, db_path = env
    days = _trading_days(290)
    as_of = days[-1]
    conn = connect(db_path)

    # SPY flat benchmark; SPX has a mild -0.5% wiggle (below 2 ATR -> pullback inactive).
    spy_closes = [100.0 + 0.01 * i for i in range(len(days))]
    _seed_bars(conn, "SPY", _bars_from_closes(days, spy_closes), kind="etf")
    _seed_bars(conn, "SPX", _bars_from_closes(days, [c * 50.0 for c in spy_closes]), kind="index")
    _seed_bars(conn, "XLK", _bars_from_closes(days, spy_closes), kind="etf")

    spx_syms = _seed_synthetic_spx_universe(conn, days, count=20)
    monkeypatch.setattr(sectors_screen_mod, "_spx_members", lambda: spx_syms)
    monkeypatch.setattr(sectors_screen_mod, "_spx_sectors", lambda: {s: "XLK" for s in spx_syms})

    # Seed QUANTUM (7 index members): 6 mega-cap profitable leaders staying flat in last 1W,
    # 1 unprofitable ultra-volatile speculative member surging +60% in last 5 sessions!
    q_members = BASKET_MEMBERS["QUANTUM"]
    assert len(q_members) == 7
    for idx, sym in enumerate(q_members):
        if idx < 6:
            # Stable profitable leaders: MCap ~$250B, low vol, flat last week.
            closes = [100.0 + 0.04 * i + 0.15 * math.sin(i + idx) for i in range(len(days))]
            _seed_bars(conn, sym, _bars_from_closes(days, closes, volume=10_000_000.0))
            _seed_quarterly_sec(
                conn,
                sym,
                shares=2_500_000_000.0,
                q_rev=20_000_000_000.0,
                q_ni=4_000_000_000.0,
                q_opinc=5_000_000_000.0,
                q_ocf=5_200_000_000.0,
                q_capex=500_000_000.0,
                as_of_day=as_of,
            )
        else:
            # High-vol speculative member: negative NI/OpInc/FCF, sharp swings + +60% last 5d.
            closes = [10.0 * math.exp(0.06 * math.sin(1.4 * i)) for i in range(len(days) - 5)]
            base_c = closes[-1]
            closes.extend([base_c * (1.0 + 0.12 * step) for step in range(1, 6)])
            _seed_bars(
                conn,
                sym,
                _bars_from_closes(days, closes, volume=4_000_000.0, spread_pct=0.05),
            )
            _seed_quarterly_sec(
                conn,
                sym,
                shares=200_000_000.0,
                q_rev=5_000_000.0,
                q_ni=-80_000_000.0,
                q_opinc=-90_000_000.0,
                q_ocf=-70_000_000.0,
                q_capex=10_000_000.0,
                as_of_day=as_of,
            )

    # Flow coverage test:
    # 1) QUANTUM: 5/7 = 71.4% >= 70% -> large_net sums the 5 members, flow_coverage == "5/7".
    for sym in q_members[:5]:
        for d in days[-5:]:
            store.upsert_flow(conn, sym, longbridge.Flow(d, 500.0, 200.0, 0, 0, 0, 0), "t")
    # 2) MEM (8 index members): 3/8 = 37.5% < 70% -> large_net gated None, coverage "3/8".
    for sym in BASKET_MEMBERS["MEM"]:
        _seed_bars(conn, sym, _bars_from_closes(days, [50.0 + 0.01 * i for i in range(len(days))]))
    for sym in BASKET_MEMBERS["MEM"][:3]:
        store.upsert_flow(conn, sym, longbridge.Flow(as_of, 400.0, 100.0, 0, 0, 0, 0), "t")

    conn.commit()
    conn.close()

    resp = client.get("/api/screens/sectors")
    assert resp.status_code == 200
    body = resp.json()

    assert body["tier_version"] == constituent_tier.TIER_VERSION
    assert body["basket_version"] == domain_baskets.BASKET_VERSION
    assert body["resilience_version"] == resilience.RESILIENCE_VERSION
    assert body["tier_benchmark_status"] == "ok"
    assert "幸存者偏差" in (body["tier_benchmark_warning"] or "")
    assert body["pullback_window"]["active"] is False
    assert body["pullback_window"]["phase"] == "none"

    groups = {g["key"]: g for g in body["groups"]}
    assert list(groups) == ["xl", "themes", "styles"]

    # Cluster scoping: populated for all 17 themes rows, strictly None on xl & styles.
    for row in groups["themes"]["rows"]:
        assert row["cluster"] == THEME_CLUSTERS[row["symbol"]]
    for gkey in ("xl", "styles"):
        for row in groups[gkey]["rows"]:
            assert row["cluster"] is None

    theme_rows = {r["symbol"]: r for r in groups["themes"]["rows"]}
    q_row = theme_rows["QUANTUM"]
    assert q_row["weighting_mode"] == "capped_cw"
    assert q_row["leader_count"] == 6
    assert q_row["spec_count"] == 1
    assert q_row["hype_share_1w"] is not None and q_row["hype_share_1w"] > 0.50
    assert q_row["is_local_hype"] is True
    assert q_row["is_high_beta_theme"] is False
    assert q_row["short_label"] == "量子"
    assert theme_rows["MEM"]["short_label"] == "存储"
    assert theme_rows["ROBOTICS"]["short_label"] == "机器人"
    assert theme_rows["FINTECH"]["short_label"] == "金融科技"
    assert theme_rows["DEFENSE_TECH"]["short_label"] == "国防科技"
    assert q_row["spec_spread_1w"] is not None and q_row["spec_spread_1w"] > 40.0
    assert q_row["skew_gap_1w"] is not None and q_row["skew_gap_1w"] > 5.0
    assert q_row["median_1w"] is not None and abs(q_row["median_1w"]) < 2.0
    assert q_row["breadth_ema20_pct"] is not None
    assert q_row["breadth_sma50_pct"] is not None
    assert q_row["flow_coverage"] == "5/7"
    assert q_row["large_net"] == pytest.approx(5 * 300.0)
    assert q_row["large_net_5d"] == pytest.approx(5 * 5 * 300.0)

    # MEM has no SEC facts -> whole-series EW fallback; 3/8 flows -> gated None + honest "3/8".
    mem_row = theme_rows["MEM"]
    assert mem_row["weighting_mode"] == "equal_weight_fallback"
    assert mem_row["flow_coverage"] == "3/8"
    assert mem_row["large_net"] is None
    assert mem_row["large_net_5d"] is None

    # XLK direct ETF gets SPX GICS sector diagnostics & weighting_mode == "etf".
    xlk_row = {r["symbol"]: r for r in groups["xl"]["rows"]}["XLK"]
    assert xlk_row["weighting_mode"] == "etf"
    assert xlk_row["short_label"] is None
    assert xlk_row["flow_coverage"] is None
    assert xlk_row["median_1w"] is not None
    assert xlk_row["leader_count"] is not None

    # Stale ETF flow older than 1-session lag MUST NOT leak flow_date when large_net is None.
    stale_conn = connect(db_path)
    try:
        store.upsert_flow(
            stale_conn,
            "XLE",
            longbridge.Flow(days[-5], 500.0, 100.0, 0, 0, 0, 0),
            "t",
        )
        _seed_bars(stale_conn, "XLE", _bars_from_closes(days, spy_closes), kind="etf")
        stale_conn.commit()
    finally:
        stale_conn.close()
    memo.clear()
    body_stale = client.get("/api/screens/sectors").json()
    xle_row = {r["symbol"]: r for r in body_stale["groups"][0]["rows"]}["XLE"]
    assert xle_row["large_net"] is None
    assert xle_row["flow_date"] is None

    # CLI snapshot + Markdown smoke verification against the exact same DB.
    conn = connect(db_path)
    try:
        cli_as_of, cli_data, cli_warnings = cli_snapshots.sectors(conn, NOW)
    finally:
        conn.close()
    assert cli_as_of == as_of
    assert cli_data["tier_version"] == "tier-v1"
    assert cli_data["basket_version"] == "basket-v2"
    assert cli_data["resilience_version"] == "resilience-v1"
    assert cli_data["pullback_window"]["active"] is False
    assert any("幸存者偏差" in w for w in cli_warnings)
    md = cli_snapshots.sectors_markdown(
        {
            "as_of": cli_as_of,
            "generated_at": "2026-11-06T15:00:00+00:00",
            "data": cli_data,
            "warnings": cli_warnings,
        }
    )
    assert "大盘回调窗口（SPX）" in md
    assert "大单覆盖" in md
    assert "5/7" in md


def test_sector_detail_pullback_resilience_proxy_mode_and_large_net_pct_dv(env, monkeypatch):
    client, db_path = env
    n = 260
    days = _trading_days(n)
    as_of = days[-1]
    conn = connect(db_path)

    # Construct SPX with a clean pullback: T_H at idx=-20, T_L at idx=-10 (-10%), rebound +6%.
    spx_closes: list[float] = []
    for i in range(n):
        if i < n - 20:
            spx_closes.append(5000.0 + 1.5 * i)
        elif i <= n - 10:
            peak = spx_closes[n - 21]
            step = (i - (n - 20)) + 1
            spx_closes.append(peak * (1.0 - 0.01 * step))
        else:
            trough = spx_closes[n - 10]
            step = i - (n - 10)
            spx_closes.append(trough * (1.0 + 0.006 * step))

    spx_bars = _bars_from_closes(days, spx_closes, spread_pct=0.008)
    spy_bars = _bars_from_closes(days, [c / 10.0 for c in spx_closes], spread_pct=0.008)
    _seed_bars(conn, "SPX", spx_bars, kind="index")
    _seed_bars(conn, "SPY", spy_bars, kind="etf")
    _seed_bars(conn, "SMH", _bars_from_closes(days, [c / 20.0 for c in spx_closes]), kind="etf")

    spx_syms = _seed_synthetic_spx_universe(conn, days, count=20)
    monkeypatch.setattr(sectors_screen_mod, "_spx_members", lambda: spx_syms)

    # Seed FINTECH custom basket (12 index members): test purity_note, held_plus, normal high-alpha
    # RR, event_gap via earnings_calendar, and large_net_pct_dv edge cases.
    fintech_members = BASKET_MEMBERS["FINTECH"]
    t_mid_day = days[n - 12]
    for idx, sym in enumerate(fintech_members):
        if idx == 0:
            # Held+ stock: keeps rising through the SPX drawdown!
            closes = [100.0 + 0.25 * i for i in range(n)]
            vol: float | None = 2_000_000.0
        elif idx == 1:
            # Strong rebounder (RR > 1.5): drops -10% with SPX then rebounds +14%.
            closes = []
            for i in range(n):
                if i < n - 20:
                    closes.append(100.0 + 0.05 * i)
                elif i <= n - 10:
                    peak = closes[n - 21]
                    step = (i - (n - 20)) + 1
                    closes.append(peak * (1.0 - 0.01 * step))
                else:
                    trough = closes[n - 10]
                    step = i - (n - 10)
                    closes.append(trough * (1.0 + 0.014 * step))
            vol = 4_000_000.0
        elif idx == 2:
            # Zero volume -> large_net_pct_dv MUST be None (never div-by-zero or 0.0!).
            closes = [80.0 + 0.05 * i for i in range(n)]
            vol = 0.0
        else:
            closes = [90.0 + 0.05 * i for i in range(n)]
            vol = 3_000_000.0
        _seed_bars(conn, sym, _bars_from_closes(days, closes, volume=vol, spread_pct=0.01))
        _seed_quarterly_sec(
            conn,
            sym,
            shares=2_000_000_000.0 if idx < 3 else 500_000_000.0,
            q_rev=18_000_000_000.0,
            q_ni=3_000_000_000.0,
            q_opinc=3_500_000_000.0,
            q_ocf=3_800_000_000.0,
            q_capex=400_000_000.0,
            as_of_day=as_of,
        )

    # Seed earnings inside [T_H, as_of] for member 1 -> triggers event_gap_flag & "event_gap" flag.
    store.replace_earnings(conn, [(fintech_members[1], t_mid_day)], "2026-11-06T00:00:00+00:00")
    # Seed flows for members 0, 1, 2 (aligned) and stale flow for member 3.
    store.upsert_flow(
        conn, fintech_members[0], longbridge.Flow(as_of, 15_000_000.0, 5_000_000.0, 0, 0, 0, 0), "t"
    )
    store.upsert_flow(
        conn, fintech_members[1], longbridge.Flow(as_of, 8_000_000.0, 4_000_000.0, 0, 0, 0, 0), "t"
    )
    store.upsert_flow(
        conn, fintech_members[2], longbridge.Flow(as_of, 5_000_000.0, 1_000_000.0, 0, 0, 0, 0), "t"
    )
    store.upsert_flow(
        conn,
        fintech_members[3],
        longbridge.Flow(days[-2], 5_000_000.0, 1_000_000.0, 0, 0, 0, 0),
        "t",
    )

    # Also seed bars for 2 SMH proxy members (with empty etf_holdings) to test curated_proxy mode.
    for sym in INDUSTRY_PROXY_MEMBERS["SMH"][:2]:
        _seed_bars(conn, sym, _bars_from_closes(days, [120.0 + 0.1 * i for i in range(n)]))

    conn.commit()
    conn.close()

    # 1) FINTECH custom basket drawer
    resp = client.get("/api/screens/sector", params={"symbol": "FINTECH"})
    assert resp.status_code == 200
    detail = resp.json()
    assert detail["holdings_mode"] == "custom_basket"
    assert detail["purity_note"] == BASKET_PURITY_NOTES["FINTECH"]
    assert detail["holdings_note"] == BASKET_PURITY_NOTES["FINTECH"]
    assert detail["weighting_mode"] == "capped_cw"
    assert detail["flow_coverage"] == f"3/{len(fintech_members)}"
    assert detail["tier_benchmark_status"] == "ok"
    assert detail["pullback_window"]["active"] is True
    assert detail["pullback_window"]["phase"] == "rebound"
    assert detail["pullback_window"]["spx_drawdown_pct"] < -5.0
    assert detail["pullback_window"]["spx_rebound_pct"] > 3.0

    by_sym = {h["symbol"]: h for h in detail["holdings"]}
    h0 = by_sym[fintech_members[0]]
    assert h0["resilience_status"] == "held_plus"
    assert h0["rr"] is None
    assert h0["d_atr"] is not None and h0["d_atr"] >= 0.0
    assert h0["tier"] == "leader"
    assert h0["scale"] == "L"
    assert h0["confidence"] == "high"
    assert h0["adv20"] is not None and h0["adr20_pct"] is not None and h0["vol63_pct"] is not None
    assert h0["rel_1w"] is not None and h0["rel_vs_sector_1m"] is not None
    expected_close_0 = 100.0 + 0.25 * (n - 1)
    expected_pct_dv_0 = round((10_000_000.0 / (expected_close_0 * 2_000_000.0)) * 100.0, 4)
    assert h0["large_net_pct_dv"] == pytest.approx(expected_pct_dv_0)

    h1 = by_sym[fintech_members[1]]
    assert h1["resilience_status"] == "normal"
    assert h1["rr"] is not None and h1["rr"] > 1.5
    assert h1["event_gap_flag"] is True
    assert "event_gap" in h1["flags"]

    # Zero-volume stock MUST have large_net_pct_dv == None (honest fail-closed).
    h2 = by_sym[fintech_members[2]]
    assert h2["large_net"] == pytest.approx(4_000_000.0)
    assert h2["large_net_pct_dv"] is None

    # Stale-flow stock MUST have large_net == None and large_net_pct_dv == None.
    h3 = by_sym[fintech_members[3]]
    assert h3["large_net"] is None
    assert h3["large_net_pct_dv"] is None

    # Strict institutional theme anchors: top 2 liquid eligible leaders for >6-member basket.
    anchors = [h for h in detail["holdings"] if h["is_theme_anchor"]]
    assert len(anchors) == 2
    assert all(h["anchor_kind"] == "institutional" for h in anchors)

    # 2) SMH curated_proxy drawer (no etf_holdings stored, proxy member bars present).
    smh_resp = client.get("/api/screens/sector", params={"symbol": "SMH"})
    assert smh_resp.status_code == 200
    smh = smh_resp.json()
    assert smh["holdings_mode"] == "curated_proxy"
    assert smh["holdings_source"] == "curated_proxy"
    assert len(smh["holdings"]) == len(INDUSTRY_PROXY_MEMBERS["SMH"])
    assert "N-PORT-P" in (smh["holdings_note"] or "")
    assert "代理成分" in (smh["holdings_note"] or "")

    # 3) SMH switches cleanly back to issuer_official when official etf_holdings exist.
    conn = connect(db_path)
    store.replace_holdings(
        conn,
        "SMH",
        [Holding("NVDA", "NVIDIA", 20.0, as_of), Holding("SKHY.KS", "SK Hynix", 5.0, as_of)],
        "t",
    )
    conn.commit()
    conn.close()
    memo.clear()
    smh_official = client.get("/api/screens/sector", params={"symbol": "SMH"}).json()
    assert smh_official["holdings_mode"] == "issuer_official"
    assert [h["symbol"] for h in smh_official["holdings"]] == ["NVDA", "SKHY.KS"]
    assert smh_official["holdings"][1]["us_listed"] is False
    assert smh_official["holdings"][1]["large_net_pct_dv"] is None


def test_fail_closed_when_spx_missing_or_insufficient_universe(env):
    client, db_path = env
    days = _trading_days(80)
    conn = connect(db_path)
    # Seed SPY + QUANTUM bars ONLY (no SPX index bars, no 500 SPX constituents!).
    _seed_bars(conn, "SPY", _bars_from_closes(days, [100.0] * len(days)), kind="etf")
    for idx, sym in enumerate(BASKET_MEMBERS["QUANTUM"]):
        _seed_bars(
            conn, sym, _bars_from_closes(days, [50.0 + 0.1 * i + idx for i in range(len(days))])
        )
    conn.commit()
    conn.close()

    body = client.get("/api/screens/sectors").json()
    # Missing SPX -> pullback_window MUST stay inactive (never falls back to SPY).
    assert body["pullback_window"]["active"] is False
    assert body["pullback_window"]["phase"] == "none"
    # Insufficient SPX universe -> tier fields fail closed to None while price medians run.
    assert body["tier_benchmark_status"] == "insufficient_universe"
    assert "90%" in (body["tier_benchmark_warning"] or "")
    q_row = {r["symbol"]: r for r in body["groups"][1]["rows"]}["QUANTUM"]
    assert q_row["median_1w"] is not None
    assert q_row["breadth_ema20_pct"] is not None
    assert q_row["leader_count"] is None
    assert q_row["spec_count"] is None
    assert q_row["hype_share_1w"] is None
    assert q_row["is_local_hype"] is None
    assert q_row["spec_spread_1w"] is None


def test_as_of_point_in_time_invariance_and_zero_db_writes(tmp_path: Path, monkeypatch):
    db_path = tmp_path / "pit.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))
    memo.clear()
    sectors_screen_mod._clear_tier_cache()

    days = _trading_days(120)
    cut_idx = 99
    cut_day = days[cut_idx]
    members = BASKET_MEMBERS["QUANTUM"]

    conn = connect(db_path)
    spx_syms = _seed_synthetic_spx_universe(conn, days[: cut_idx + 1], count=15)
    monkeypatch.setattr(sectors_screen_mod, "_spx_members", lambda: spx_syms)

    _seed_bars(
        conn, "SPY", _bars_from_closes(days[: cut_idx + 1], [100.0] * (cut_idx + 1)), kind="etf"
    )
    _seed_bars(
        conn, "SPX", _bars_from_closes(days[: cut_idx + 1], [5000.0] * (cut_idx + 1)), kind="index"
    )
    for idx, sym in enumerate(members):
        _seed_bars(
            conn,
            sym,
            _bars_from_closes(
                days[: cut_idx + 1], [50.0 + 0.1 * i + idx for i in range(cut_idx + 1)]
            ),
        )
        _seed_quarterly_sec(
            conn,
            sym,
            shares=1_000_000_000.0,
            q_rev=10_000_000_000.0,
            q_ni=1_500_000_000.0,
            q_opinc=2_000_000_000.0,
            q_ocf=2_100_000_000.0,
            q_capex=300_000_000.0,
            as_of_day=cut_day,
        )
        store.upsert_flow(conn, sym, longbridge.Flow(cut_day, 200.0, 50.0, 0, 0, 0, 0), "t")
    conn.commit()
    gen_before = store.read_generation(conn)

    screen_before = sectors_screen_mod.read_screen(conn, NOW, as_of=cut_day).model_dump()
    detail_before = sectors_screen_mod._build_sector_detail(
        conn, NOW, "QUANTUM", "day", as_of=cut_day
    ).model_dump()
    assert store.read_generation(conn) == gen_before

    # Append extreme future bars (+300% crash/spike), future SPX crash, future flows,
    # and a future catastrophic SEC 10-Q loss filing AFTER `cut_day`.
    future_days = days[cut_idx + 1 :]
    store.upsert_bars(
        conn,
        "SPY",
        _bars_from_closes(future_days, [100.0] * len(future_days)),
        "synthetic",
        "t2",
    )
    store.upsert_bars(
        conn,
        "SPX",
        _bars_from_closes(future_days, [3000.0] * len(future_days)),
        "synthetic",
        "t2",
    )
    future_filed = future_days[-1]
    future_end = future_days[0]
    future_start = (date.fromisoformat(future_end) - timedelta(days=89)).isoformat()
    for sym in [*spx_syms, *members]:
        store.upsert_bars(
            conn,
            sym,
            _bars_from_closes(future_days, [500.0] * len(future_days)),
            "synthetic",
            "t2",
        )
        store.upsert_flow(
            conn, sym, longbridge.Flow(future_days[-1], 999_999.0, 0.0, 0, 0, 0, 0), "t2"
        )
    # Catastrophic future loss on member[0] filed AFTER cut_day must never leak into cut_day.
    cik0 = f"0000{abs(hash(members[0])) % 900000 + 100000}"
    store.upsert_financial_facts(
        conn,
        [
            FinancialFact(
                members[0],
                cik0,
                "us-gaap",
                "NetIncomeLoss",
                future_start,
                future_end,
                -99_000_000_000.0,
                "USD",
                "10-Q",
                f"0001-{members[0]}-FUT",
                future_filed,
            ),
            FinancialFact(
                members[0],
                cik0,
                "us-gaap",
                "OperatingIncomeLoss",
                future_start,
                future_end,
                -99_000_000_000.0,
                "USD",
                "10-Q",
                f"0001-{members[0]}-FUT",
                future_filed,
            ),
            FinancialFact(
                members[0],
                cik0,
                "us-gaap",
                "NetCashProvidedByUsedInOperatingActivities",
                future_start,
                future_end,
                -99_000_000_000.0,
                "USD",
                "10-Q",
                f"0001-{members[0]}-FUT",
                future_filed,
            ),
        ],
    )
    conn.commit()
    memo.clear()
    sectors_screen_mod._clear_tier_cache()

    screen_after = sectors_screen_mod.read_screen(conn, NOW, as_of=cut_day).model_dump()
    detail_after = sectors_screen_mod._build_sector_detail(
        conn, NOW, "QUANTUM", "day", as_of=cut_day
    ).model_dump()
    conn.close()

    assert screen_after == screen_before
    assert detail_after == detail_before


def test_broke_after_trough_and_stale_bar_large_net_pct_dv_honesty(env):
    client, db_path = env
    n = 260
    days = _trading_days(n)
    as_of = days[-1]
    conn = connect(db_path)

    # SPX pullback: T_H at n-20, T_L at n-10 (-10%), rebound +6%.
    spx_closes: list[float] = []
    for i in range(n):
        if i < n - 20:
            spx_closes.append(5000.0 + 1.5 * i)
        elif i <= n - 10:
            peak = spx_closes[n - 21]
            step = (i - (n - 20)) + 1
            spx_closes.append(peak * (1.0 - 0.01 * step))
        else:
            trough = spx_closes[n - 10]
            step = i - (n - 10)
            spx_closes.append(trough * (1.0 + 0.006 * step))

    _seed_bars(conn, "SPX", _bars_from_closes(days, spx_closes, spread_pct=0.008), kind="index")
    _seed_bars(
        conn,
        "SPY",
        _bars_from_closes(days, [c / 10.0 for c in spx_closes], spread_pct=0.008),
        kind="etf",
    )
    _seed_bars(
        conn,
        "XLK",
        _bars_from_closes(days, [c / 20.0 for c in spx_closes], spread_pct=0.008),
        kind="etf",
    )

    # Stock 1: held through [T_H, T_L] then collapsed -15% AFTER T_L -> broke_after_trough!
    broke_closes: list[float] = []
    for i in range(n):
        if i <= n - 10:
            broke_closes.append(100.0 + 0.05 * i)
        else:
            trough_val = broke_closes[n - 10]
            step = i - (n - 10)
            broke_closes.append(trough_val * (1.0 - 0.02 * step))
    _seed_bars(
        conn, "SBROK", _bars_from_closes(days, broke_closes, volume=2_000_000.0, spread_pct=0.01)
    )

    # Stock 2: bar stops at days[-2] (stale bar!) while flow exists on days[-1] -> pct_dv None!
    _seed_bars(
        conn,
        "SSTAL",
        _bars_from_closes(days[:-1], [100.0] * (n - 1), volume=2_000_000.0, spread_pct=0.01),
    )
    store.upsert_flow(
        conn, "SSTAL", longbridge.Flow(as_of, 10_000_000.0, 2_000_000.0, 0, 0, 0, 0), "t"
    )
    store.replace_holdings(
        conn,
        "XLK",
        [
            Holding("SBROK", "Synthetic Broke", 60.0, as_of),
            Holding("SSTAL", "Synthetic Stale", 40.0, as_of),
        ],
        "t",
    )
    conn.commit()
    conn.close()

    detail = client.get("/api/screens/sector", params={"symbol": "XLK"}).json()
    assert detail["holdings_mode"] == "issuer_official"
    by_sym = {h["symbol"]: h for h in detail["holdings"]}

    broke = by_sym["SBROK"]
    assert broke["us_listed"] is True
    assert broke["resilience_status"] == "broke_after_trough"
    assert broke["rr"] is None
    assert broke["d_atr"] is not None and broke["d_atr"] < -1.0

    stale = by_sym["SSTAL"]
    assert stale["us_listed"] is True
    assert stale["large_net"] == pytest.approx(8_000_000.0)
    assert stale["large_net_pct_dv"] is None
