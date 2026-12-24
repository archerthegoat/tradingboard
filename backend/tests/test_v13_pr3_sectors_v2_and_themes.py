"""Unit tests for PR 3 Backend Track A:
1. Migration #30 (`user_version=30`) schema_latest parity, live v29->v30 upgrade, FK & CHECK guards.
2. Sector Model v2 dual-track taxonomy (8 official ETFs + 10 3-role baskets, 100% pure_play
   mutual exclusivity, zero ETF-vs-basket duplication, CIBR/XRT/XME & legacy CYBERSEC/RETAIL).
3. 3-Role Exposure Engine: `ecosystem_giant` 0.0% non-dilution + cached live hit (zero rebuild).
4. DB-backed Theme Service & API (`GET /api/themes`, `PUT /api/themes/{symbol}/members`, 409).
5. `DXY` in `rates_carry` four-pillar evaluation (backward compat, level/21d alert, PIT causal).
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import db
from app.data import baskets as data_baskets
from app.data import holdings_free, store
from app.data import themes as themes_data
from app.deps import get_now
from app.domain import edgar_facts as ef
from app.domain import market as market_domain
from app.domain.bars import Bar
from app.main import app
from app.screens import memo
from app.screens import sectors as sectors_screen_mod
from app.universe import (
    BASKET_ALL_MEMBERS,
    BASKET_MEMBERS,
    BASKET_ROLE_MEMBERS,
    EVENT_TARGET_SYMBOLS,
    LEGACY_THEME_BASKETS,
    NON_STOCK_UNIVERSE,
    RETIRED_HOLDINGS_ETFS,
    RETIRED_THEME_ETFS,
    SECTOR_ETFS,
    THEME_BASKET_SPECS,
    THEME_CLUSTERS,
    THEMES,
    TRACKED,
)

NOW = datetime(2026, 12, 18, 22, 0, tzinfo=UTC)


def _trading_days(count: int, start: str = "2026-08-03") -> list[str]:
    out: list[str] = []
    cur = date.fromisoformat(start)
    while len(out) < count:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        else:
            pass
        cur += timedelta(days=1)
    return out


def _bars(days: list[str], closes: list[float], *, volume: float = 2_000_000.0) -> list[Bar]:
    return [Bar(d, c, c * 1.01, c * 0.99, c, volume) for d, c in zip(days, closes, strict=True)]


def _seed_bars(
    conn: sqlite3.Connection,
    symbol: str,
    bars: list[Bar],
    *,
    kind: str = "stock",
    fetched_at: str = "2026-12-18T21:00:00+00:00",
) -> None:
    store.upsert_instrument(conn, symbol, kind, symbol)
    store.upsert_bars(conn, symbol, bars, "yahoo", fetched_at)


def _seed_shares(
    conn: sqlite3.Connection,
    symbol: str,
    shares: float,
    *,
    end_date: str = "2026-06-30",
    filed: str = "2026-07-15",
) -> None:
    store.upsert_financial_facts(
        conn,
        [
            ef.FinancialFact(
                symbol=symbol,
                cik="0000000001",
                taxonomy="dei",
                concept=ef.COVER_PAGE_SHARES_CONCEPT,
                start_date="",
                end_date=end_date,
                value=shares,
                unit="shares",
                form="10-Q",
                accn=f"accn-{symbol}",
                filed=filed,
            )
        ],
    )


@pytest.fixture
def isolated_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "pr3-sectors-v2.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))
    monkeypatch.delenv("TB_WRITE_TOKEN", raising=False)
    monkeypatch.delenv("TB_AGENT_TOKEN", raising=False)
    monkeypatch.delenv("TB_HUMAN_TOKEN", raising=False)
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
# 1. Migration #30 Parity, Live v29 -> v30 Upgrade & Constraints
# ---------------------------------------------------------------------------


def test_migration_30_schema_parity_live_upgrade_and_constraints() -> None:
    # A. Structural byte-for-byte parity between v0..v30 migrations and fresh schema_latest.sql.
    c_mig = sqlite3.connect(":memory:")
    c_snap = sqlite3.connect(":memory:")
    try:
        c_mig.executescript(db.SCHEMA.read_text(encoding="utf-8"))
        for i, stmt in enumerate(db.MIGRATIONS, start=1):
            c_mig.executescript(f"BEGIN; {stmt} PRAGMA user_version = {i}; COMMIT;")
        c_snap.executescript(db.SCHEMA_LATEST.read_text(encoding="utf-8"))

        assert len(db.MIGRATIONS) == 32
        assert c_mig.execute("PRAGMA user_version").fetchone()[0] == 32
        assert c_snap.execute("PRAGMA user_version").fetchone()[0] == 32

        q = (
            "SELECT type, name, tbl_name, sql FROM sqlite_master "
            "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
        )
        assert c_mig.execute(q).fetchall() == c_snap.execute(q).fetchall()
    finally:
        c_mig.close()
        c_snap.close()

    # B. Live v29 -> v30 upgrade preserves basket_constituents (default role='pure_play').
    c_up = sqlite3.connect(":memory:")
    c_up.row_factory = sqlite3.Row
    try:
        c_up.executescript(db.SCHEMA.read_text(encoding="utf-8"))
        for i, stmt in enumerate(db.MIGRATIONS[:29], start=1):
            c_up.executescript(f"BEGIN; {stmt} PRAGMA user_version = {i}; COMMIT;")
        assert c_up.execute("PRAGMA user_version").fetchone()[0] == 29

        c_up.execute(
            "INSERT INTO basket_constituents (basket, asset, name, weight, as_of, fetched_at) "
            "VALUES ('MEM', 'MU', 'Micron', 25.0, '2026-12-18', '2026-12-18T21:00:00Z')"
        )
        c_up.commit()

        db._ensure_schema(c_up, memory=True)
        db._ensure_schema(c_up, memory=True)
        assert c_up.execute("PRAGMA user_version").fetchone()[0] == 32
        assert c_up.execute("PRAGMA foreign_key_check").fetchall() == []

        bc_row = c_up.execute(
            "SELECT basket, asset, weight, role FROM basket_constituents WHERE basket = 'MEM'"
        ).fetchone()
        assert bc_row is not None
        assert (bc_row["asset"], float(bc_row["weight"]), bc_row["role"]) == (
            "MU",
            25.0,
            "pure_play",
        )

        # CHECK constraint rejects invalid role; CASCADE deletes members when definition deleted.
        c_up.execute(
            "INSERT INTO theme_definitions "
            "(symbol, label, asset_class, cluster, active, sort_order, updated_at) "
            "VALUES ('TESTB', 'Test Basket', 'basket', 'ai_infra', 1, 99, '2026-12-18T22:00:00Z')"
        )
        with pytest.raises(sqlite3.IntegrityError):
            c_up.execute(
                "INSERT INTO theme_members (theme_symbol, member_symbol, role, added_at) "
                "VALUES ('TESTB', 'AAPL', 'invalid_role', '2026-12-18T22:00:00Z')"
            )
        c_up.execute(
            "INSERT INTO theme_members (theme_symbol, member_symbol, role, added_at) "
            "VALUES ('TESTB', 'AAPL', 'ecosystem_giant', '2026-12-18T22:00:00Z')"
        )
        c_up.execute("DELETE FROM theme_definitions WHERE symbol = 'TESTB'")
        assert (
            c_up.execute(
                "SELECT COUNT(*) FROM theme_members WHERE theme_symbol = 'TESTB'"
            ).fetchone()[0]
            == 0
        )
    finally:
        c_up.close()


# ---------------------------------------------------------------------------
# 2. Sector Model v2 Dual-Track Taxonomy & Pure-Play Exclusivity Invariants
# ---------------------------------------------------------------------------


def test_sector_model_v2_taxonomy_exclusivity_and_holdings_sources() -> None:
    expected_etfs = {"SMH", "IGV", "CIBR", "XRT", "XME", "XBI", "ITA", "KRE"}
    expected_baskets = {
        "MEM",
        "OPTX",
        "SERV",
        "AIPOWER",
        "AIDC",
        "QUANTUM",
        "ORBITAL",
        "ROBOTICS",
        "FINTECH",
        "DEFENSE_TECH",
    }
    assert len(THEME_BASKET_SPECS) == 10
    assert set(BASKET_MEMBERS) == expected_baskets
    assert set(THEMES) == expected_etfs | expected_baskets
    assert set(THEME_CLUSTERS) == set(THEMES)
    # Zero ETF-vs-basket theme duplication.
    assert (expected_etfs & expected_baskets) == set()
    assert (set(SECTOR_ETFS) & set(BASKET_MEMBERS)) == set()

    # Global 100% pure_play mutual exclusivity across all 10 custom baskets.
    pure_play_owners: dict[str, str] = {}
    for spec in THEME_BASKET_SPECS:
        # Intra-basket uniqueness across all 3 roles.
        combined = (*spec.pure_play, *spec.supply_chain, *spec.ecosystem_giant)
        assert len(combined) == len(set(combined)), f"Intra-basket dup in {spec.symbol}"
        # BASKET_MEMBERS strictly excludes ecosystem_giant.
        assert BASKET_MEMBERS[spec.symbol] == (*spec.pure_play, *spec.supply_chain)
        assert not (set(BASKET_MEMBERS[spec.symbol]) & set(spec.ecosystem_giant))
        assert BASKET_ALL_MEMBERS[spec.symbol] == combined
        for sym in spec.pure_play:
            assert sym not in pure_play_owners, (
                f"Duplicate pure_play {sym} in {pure_play_owners[sym]} and {spec.symbol}"
            )
            pure_play_owners[sym] = spec.symbol

    # CIBR/XRT/XME tracked & configured for free holdings; legacy CYBERSEC/RETAIL preserved.
    tracked_syms = {sym for sym, _, _ in TRACKED}
    assert {"CIBR", "XRT", "XME"}.issubset(tracked_syms)
    assert "CIBR" not in RETIRED_THEME_ETFS
    assert "CIBR" not in RETIRED_HOLDINGS_ETFS
    assert "CIBR" not in holdings_free.UNSUPPORTED_HOLDINGS_ISSUERS
    assert "CIBR" in holdings_free.SEC_NPORT_SPECS
    assert {"XRT", "XME"}.issubset(set(holdings_free.SSGA_ETFS))
    assert set(LEGACY_THEME_BASKETS) == {"CYBERSEC", "RETAIL"}
    assert {"CYBERSEC", "RETAIL"}.issubset(EVENT_TARGET_SYMBOLS)
    assert {"CYBERSEC", "RETAIL"}.issubset(NON_STOCK_UNIVERSE)


# ---------------------------------------------------------------------------
# 3. 3-Role Non-Dilution + Materialized Cache Hit (Zero Rebuild on 0% Giants)
# ---------------------------------------------------------------------------


def test_ecosystem_giant_zero_weight_non_dilution_and_cached_live_hit(
    isolated_client: tuple[TestClient, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, db_path = isolated_client
    days = _trading_days(40)
    serv_index = BASKET_MEMBERS["SERV"]
    serv_giants = BASKET_ROLE_MEMBERS["SERV"]["ecosystem_giant"]
    assert serv_giants == ("NVDA", "ANET")

    conn = db.connect(db_path)
    try:
        _seed_bars(
            conn, "SPY", _bars(days, [500.0 + 0.1 * i for i in range(len(days))]), kind="etf"
        )
        for idx, sym in enumerate(serv_index):
            _seed_bars(
                conn, sym, _bars(days, [100.0 + (idx + 1) * 0.4 * i for i in range(len(days))])
            )
            _seed_shares(conn, sym, shares=(5.0 - 0.3 * idx) * 100_000_000.0)
        # Seed extreme giant bars + giant SEC shares: must NEVER affect SERV bar levels/weights.
        for g_sym in serv_giants:
            _seed_bars(
                conn,
                g_sym,
                _bars(days, [200.0 + (20.0 * i if i > 20 else 0.0) for i in range(len(days))]),
            )
            _seed_shares(conn, g_sym, shares=25_000_000_000.0)
        conn.commit()

        built_with_giants = data_baskets.build_basket(conn, "SERV")
        assert built_with_giants is not None
        assert built_with_giants.weighting_mode == "capped_cw"
        assert built_with_giants.configured_count == len(serv_index)
        assert built_with_giants.bar_coverage_count == len(serv_index)
        assert set(built_with_giants.latest_weights) == set(serv_index)
        assert not (set(built_with_giants.latest_weights) & set(serv_giants))
        assert sum(built_with_giants.latest_weights.values()) == pytest.approx(1.0, abs=1e-6)

        updated = data_baskets.materialize_baskets(conn, "2026-12-18T22:00:00+00:00")
        assert updated >= 1
        # Idempotent second materialization returns 0.
        assert data_baskets.materialize_baskets(conn, "2026-12-18T22:05:00+00:00") == 0

        stored_rows = data_baskets.get_basket_constituents(conn, "SERV")
        by_asset = {str(r["asset"]): (float(r["weight"]), str(r["role"])) for r in stored_rows}
        assert set(by_asset) == set(BASKET_ALL_MEMBERS["SERV"])
        for g_sym in serv_giants:
            assert by_asset[g_sym] == (0.0, "ecosystem_giant")
        assert sum(w for w, _ in by_asset.values()) == pytest.approx(100.0, abs=0.05)

        # CRITICAL PITFALL CHECK: `_load_single_basket_live` MUST hit cache with 0 rebuilds!
        rebuild_calls = 0
        orig_build = data_baskets.build_basket

        def _spy_build(*args: Any, **kwargs: Any):
            nonlocal rebuild_calls
            rebuild_calls += 1
            return orig_build(*args, **kwargs)

        monkeypatch.setattr(data_baskets, "build_basket", _spy_build)
        live_loaded = sectors_screen_mod._load_single_basket_live(conn, "SERV", bar_limit=520)
        assert live_loaded is not None
        assert live_loaded.weighting_mode == "capped_cw"
        assert rebuild_calls == 0
    finally:
        conn.close()

    # Drawer returns all 3 roles with ecosystem_giant at 0.0% and non-diluted 100% weight sum.
    memo.clear()
    detail = client.get("/api/screens/sector", params={"symbol": "SERV"}).json()
    assert detail["holdings_mode"] == "custom_basket"
    assert detail["holdings_weight_sum_pct"] == pytest.approx(100.0, abs=0.05)
    by_sym = {h["symbol"]: h for h in detail["holdings"]}
    assert set(by_sym) == set(BASKET_ALL_MEMBERS["SERV"])
    for sym in BASKET_ROLE_MEMBERS["SERV"]["pure_play"]:
        assert by_sym[sym]["role"] == "pure_play"
        assert by_sym[sym]["weight"] > 0.0
    for sym in BASKET_ROLE_MEMBERS["SERV"]["supply_chain"]:
        assert by_sym[sym]["role"] == "supply_chain"
        assert by_sym[sym]["weight"] > 0.0
    for g_sym in serv_giants:
        assert by_sym[g_sym]["role"] == "ecosystem_giant"
        assert by_sym[g_sym]["weight"] == 0.0
        assert by_sym[g_sym]["is_theme_anchor"] is False


# ---------------------------------------------------------------------------
# 4. DB-Backed Theme Service & API (`GET /api/themes`, `PUT /api/themes/{sym}/members`)
# ---------------------------------------------------------------------------


def test_themes_api_seed_read_edit_409_conflict_and_memo_invalidation(
    isolated_client: tuple[TestClient, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, db_path = isolated_client

    # GET /api/themes returns all 18 active themes with roles and metadata.
    r_list = client.get("/api/themes")
    assert r_list.status_code == 200
    themes_payload = r_list.json()["themes"]
    assert len(themes_payload) == 18
    by_sym = {t["symbol"]: t for t in themes_payload}
    assert by_sym["CIBR"]["asset_class"] == "etf"
    assert by_sym["XRT"]["asset_class"] == "etf"
    assert by_sym["XME"]["asset_class"] == "etf"
    assert by_sym["SERV"]["asset_class"] == "basket"
    assert by_sym["FINTECH"]["cluster"] == "cyclical_bio"
    assert by_sym["DEFENSE_TECH"]["cluster"] == "cyclical_bio"
    assert any(
        m["symbol"] == "NVDA" and m["role"] == "ecosystem_giant" for m in by_sym["SERV"]["members"]
    )

    # Auth guard enforced when TB_AGENT_TOKEN is configured.
    monkeypatch.setenv("TB_AGENT_TOKEN", "secret-agent-tok")
    r_unauth = client.put(
        "/api/themes/SERV/members",
        json={"members": [{"symbol": "VRT", "role": "pure_play"}]},
    )
    assert r_unauth.status_code in (401, 403)
    hdrs = {"X-TB-Agent-Token": "secret-agent-tok"}

    # Rejects official ETF (400), unknown theme (404), dup member (400), 0 index members (400).
    assert (
        client.put(
            "/api/themes/SMH/members",
            json={"members": [{"symbol": "NVDA", "role": "pure_play"}]},
            headers=hdrs,
        ).status_code
        == 400
    )
    assert (
        client.put(
            "/api/themes/NO_SUCH_THEME/members",
            json={"members": [{"symbol": "VRT", "role": "pure_play"}]},
            headers=hdrs,
        ).status_code
        == 404
    )
    assert (
        client.put(
            "/api/themes/SERV/members",
            json={"members": [{"symbol": "NVDA", "role": "ecosystem_giant"}]},
            headers=hdrs,
        ).status_code
        == 400
    )
    assert (
        client.put(
            "/api/themes/SERV/members",
            json={
                "members": [
                    {"symbol": "VRT", "role": "pure_play"},
                    {"symbol": "VRT", "role": "supply_chain"},
                ]
            },
            headers=hdrs,
        ).status_code
        == 400
    )

    # HTTP 409 on global pure_play conflict (`MU` already pure_play in `MEM`!).
    r_409 = client.put(
        "/api/themes/OPTX/members",
        json={
            "members": [
                {"symbol": "COHR", "role": "pure_play"},
                {"symbol": "MU", "role": "pure_play"},
            ]
        },
        headers=hdrs,
    )
    assert r_409.status_code == 409
    assert "MU" in r_409.json()["detail"]
    assert "MEM" in r_409.json()["detail"]

    # Cross-referencing `MU` as `supply_chain` in `OPTX` IS allowed (only pure_play is exclusive).
    r_sc_ok = client.put(
        "/api/themes/OPTX/members",
        json={
            "members": [
                {"symbol": "COHR", "role": "pure_play"},
                {"symbol": "LITE", "role": "pure_play"},
                {"symbol": "MU", "role": "supply_chain"},
            ]
        },
        headers=hdrs,
    )
    assert r_sc_ok.status_code == 200
    assert any(
        m["symbol"] == "MU" and m["role"] == "supply_chain" for m in r_sc_ok.json()["members"]
    )

    # Adding a brand-new US ticker `NEWCO` upserts it into `instruments`, bumps generation,
    # invalidates memo, and persists!
    conn = db.connect(db_path)
    gen_before = store.read_generation(conn)
    conn.close()

    r_ok = client.put(
        "/api/themes/SERV/members",
        json={
            "members": [
                {"symbol": "VRT", "role": "pure_play"},
                {"symbol": "SMCI", "role": "pure_play"},
                {"symbol": "NEWCO", "role": "pure_play", "note": "液冷新标的"},
                {"symbol": "DELL", "role": "supply_chain"},
                {"symbol": "NVDA", "role": "ecosystem_giant"},
            ]
        },
        headers=hdrs,
    )
    assert r_ok.status_code == 200
    upd = r_ok.json()
    assert upd["symbol"] == "SERV"
    assert upd["added_symbols"] == ["NEWCO"]
    assert set(upd["removed_symbols"]) == {"MOD", "HPE", "NVT", "ANET"}
    assert upd["generation"] == gen_before + 1

    # Idempotent seeding MUST NEVER overwrite user edits!
    conn = db.connect(db_path)
    try:
        assert themes_data.ensure_default_themes_seeded(conn, "2026-12-18T23:00:00Z") == 0
        assert store.instrument(conn, "NEWCO") is not None
        assert store.instrument_kind(conn, "NEWCO") == "stock"
    finally:
        conn.close()

    # Subsequent GET /api/themes and GET /api/screens/sector?symbol=SERV reflect the DB edit.
    after_serv = next(
        t for t in client.get("/api/themes").json()["themes"] if t["symbol"] == "SERV"
    )
    assert [m["symbol"] for m in after_serv["members"]] == ["VRT", "SMCI", "NEWCO", "DELL", "NVDA"]
    drawer_serv = client.get("/api/screens/sector", params={"symbol": "SERV"}).json()
    assert {h["symbol"] for h in drawer_serv["holdings"]} == {
        "VRT",
        "SMCI",
        "NEWCO",
        "DELL",
        "NVDA",
    }


# ---------------------------------------------------------------------------
# 5. `DXY` in `rates_carry` Pillar (Backward Compat, Alert Rules, PIT Causal)
# ---------------------------------------------------------------------------


def test_dxy_in_rates_carry_pillar_backward_compat_alerts_and_market_screen(
    isolated_client: tuple[TestClient, Path],
) -> None:
    client, db_path = isolated_client
    days = _trading_days(30, start="2026-10-15")
    base_kwargs: dict[str, Any] = {
        "as_of": days[-1],
        "spx": [(d, 5800.0) for d in days],
        "spy": [(d, 580.0) for d in days],
        "qqq": [(d, 500.0) for d in days],
        "rsp": [(d, 180.0) for d in days],
        "vix": [(d, 15.0) for d in days],
        "vix3m": [(d, 17.5) for d in days],
        "skew": [(d, 128.0) for d in days],
        "hy_oas": [(d, 3.2) for d in days],
        "hyg_ief": [(d, 0.82) for d in days],
        "us10y": [(d, 4.1) for d in days],
        "real10y": [(d, 1.8) for d in days],
        "move": [(d, 90.0) for d in days],
        "usdjpy": [(d, 152.0) for d in days],
    }

    # 1. Omitted `dxy=()` preserves prior `rates_state == "normal"` and emits unknown DXY metric.
    snap_omitted = market_domain.evaluate_four_pillars(**base_kwargs)
    assert snap_omitted.rates_carry.state == "normal"
    dxy_m0 = next(m for m in snap_omitted.rates_carry.metrics if m.key == "DXY")
    assert dxy_m0.label == "美元指数 DXY"
    assert dxy_m0.value is None
    assert dxy_m0.state == "unknown"

    # 2. Calm DXY (103.5, flat) -> DXY normal, rates_carry normal.
    snap_normal = market_domain.evaluate_four_pillars(**base_kwargs, dxy=[(d, 103.5) for d in days])
    dxy_m1 = next(m for m in snap_normal.rates_carry.metrics if m.key == "DXY")
    assert dxy_m1.value == 103.5
    assert dxy_m1.state == "normal"
    assert snap_normal.rates_carry.state == "normal"

    # 3. Level breach (>= 108.0) -> DXY alert, rates_carry alert.
    snap_lvl = market_domain.evaluate_four_pillars(**base_kwargs, dxy=[(d, 108.2) for d in days])
    dxy_m2 = next(m for m in snap_lvl.rates_carry.metrics if m.key == "DXY")
    assert dxy_m2.state == "alert"
    assert snap_lvl.rates_carry.state == "alert"

    # 4. 21d surge >= +4.0% (even below 108.0: 100.0 -> 104.5) -> DXY alert.
    surge_dxy = [(d, 100.0 if idx < len(days) - 1 else 104.5) for idx, d in enumerate(days)]
    snap_surge = market_domain.evaluate_four_pillars(**base_kwargs, dxy=surge_dxy)
    dxy_m3 = next(m for m in snap_surge.rates_carry.metrics if m.key == "DXY")
    assert dxy_m3.state == "alert"
    assert snap_surge.rates_carry.state == "alert"

    # 5. Strict causal truncation: evaluating as_of = days[-2] ignores days[-1] surge!
    snap_pit = market_domain.evaluate_four_pillars(
        **{**base_kwargs, "as_of": days[-2]}, dxy=surge_dxy
    )
    dxy_pit = next(m for m in snap_pit.rates_carry.metrics if m.key == "DXY")
    assert dxy_pit.value == 100.0
    assert dxy_pit.state == "normal"

    # 6. End-to-end `/api/screens/market` wires `DXY` into `four_pillars.rates_carry.metrics`.
    conn = db.connect(db_path)
    try:
        _seed_bars(conn, "SPX", _bars(days, [5800.0] * len(days)), kind="index")
        _seed_bars(conn, "SPY", _bars(days, [580.0] * len(days)), kind="etf")
        _seed_bars(conn, "DXY", _bars(days, [104.25] * len(days)), kind="index")
        _seed_bars(conn, "US10Y", _bars(days, [4.2] * len(days)), kind="rate")
        conn.commit()
    finally:
        conn.close()
    memo.clear()
    mkt = client.get("/api/screens/market").json()
    rates_metrics = {m["key"]: m for m in mkt["four_pillars"]["rates_carry"]["metrics"]}
    assert "DXY" in rates_metrics
    assert rates_metrics["DXY"]["value"] == pytest.approx(104.25)
    assert rates_metrics["DXY"]["state"] == "normal"
