"""Wave A1 unit & regression tests: per-key memo locks, strategies/sectors/events latency,
tb warm expansion, and bit-exact parity of every fast path.

100% synthetic offline fixtures (zero network, zero touches to production DB).
"""

from __future__ import annotations

import argparse
import math
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.cli import warm as warm_cli
from app.data import baskets as data_baskets
from app.data import longbridge, store
from app.data.baskets import materialize_baskets
from app.db import connect, init_db, reset_init_cache
from app.deps import get_now
from app.domain import sector_fundamentals as sec_fund
from app.domain import strategy_validation as sv
from app.domain.bars import Bar
from app.domain.edgar_facts import FinancialFact
from app.main import app
from app.screens import events as events_screen
from app.screens import memo
from app.screens import sectors as sectors_screen
from app.screens import strategies as strategies_screen
from app.universe import BASKET_MEMBERS, INDUSTRY_PROXY_MEMBERS

NOW_THU_OPEN = datetime(2026, 11, 5, 15, 0, tzinfo=UTC)  # Thu 10:00 ET
NOW_THU_CLOSED = datetime(2026, 11, 5, 21, 5, tzinfo=UTC)  # Thu 16:05 ET
NOW_THU_FINAL = datetime(2026, 11, 5, 22, 5, tzinfo=UTC)  # Thu 17:05 ET
NOW_FRI_PRE = datetime(2026, 11, 6, 20, 55, tzinfo=UTC)  # Fri 15:55 ET
NOW_FRI_POST = datetime(2026, 11, 6, 21, 5, tzinfo=UTC)  # Fri 16:05 ET


def _trading_days(n: int, start: str = "2020-01-02") -> list[str]:
    cur = date.fromisoformat(start)
    out: list[str] = []
    while len(out) < n:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        else:
            pass
        cur += timedelta(days=1)
    return out


def _seed_bars(
    conn: sqlite3.Connection,
    symbol: str,
    days: list[str],
    closes: list[float],
    *,
    kind: str = "etf",
    volume: float = 2_000_000.0,
    fetched_at: str = "2026-11-05T22:00:00+00:00",
) -> None:
    store.upsert_instrument(conn, symbol, kind, symbol)
    bars = [
        Bar(d, c * 0.999, c * 1.005, c * 0.995, c, volume)
        for d, c in zip(days, closes, strict=True)
    ]
    store.upsert_bars(conn, symbol, bars, "synthetic", fetched_at)


def _seed_sec_facts(
    conn: sqlite3.Connection,
    symbol: str,
    as_of_day: str,
    *,
    shares: float = 1_000_000_000.0,
    q_rev: float = 10_000_000_000.0,
    q_ni: float = 2_000_000_000.0,
    synced_at: str = "2026-11-05T22:00:00+00:00",
) -> None:
    cik = f"0000{abs(hash(symbol)) % 900000 + 100000}"
    end_anchor = date.fromisoformat(as_of_day) - timedelta(days=35)
    facts: list[FinancialFact] = []
    for q in range(10):
        q_end = end_anchor - timedelta(days=91 * (9 - q))
        q_start = q_end - timedelta(days=89)
        filed = q_end + timedelta(days=25)
        accn = f"0001-{symbol}-Q{q:02d}"
        s_iso, e_iso, f_iso = q_start.isoformat(), q_end.isoformat(), filed.isoformat()
        for concept, val, unit, st in (
            ("Revenues", q_rev, "USD", s_iso),
            ("NetIncomeLoss", q_ni, "USD", s_iso),
            ("OperatingIncomeLoss", q_ni * 1.25, "USD", s_iso),
            ("NetCashProvidedByUsedInOperatingActivities", q_ni * 1.3, "USD", s_iso),
            ("PaymentsToAcquirePropertyPlantAndEquipment", q_ni * 0.2, "USD", s_iso),
            ("WeightedAverageNumberOfDilutedSharesOutstanding", shares, "shares", s_iso),
            ("EntityCommonStockSharesOutstanding", shares, "shares", ""),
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
        entity_name=f"{symbol} Corp",
        sic="3571",
        sic_description="Tech",
        latest_form="10-Q",
        latest_accn=facts[-1].accn,
        latest_filed=facts[-1].filed,
        is_ifrs_20f=False,
        checked_at=synced_at,
        facts_synced_accn=facts[-1].accn,
        facts_synced_at=synced_at,
    )


@pytest.fixture
def isolated_db(tmp_path: Path, monkeypatch) -> Path:
    db_file = tmp_path / "v5_a1.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    reset_init_cache()
    memo.clear()
    sectors_screen._clear_tier_cache()
    events_screen.clear_sector_fundamental_cache()
    strategies_screen.clear_strategy_dev_cache()
    app.dependency_overrides[get_now] = lambda: NOW_THU_OPEN
    init_db(db_file)
    yield db_file
    app.dependency_overrides.clear()
    memo.clear()
    sectors_screen._clear_tier_cache()
    events_screen.clear_sector_fundamental_cache()
    strategies_screen.clear_strategy_dev_cache()
    reset_init_cache()


# ---------------------------------------------------------------------------
# 1. Per-Key Single-Flight Cache Lock (`memo.py`)
# ---------------------------------------------------------------------------


def test_memo_per_key_lock_slow_key_a_does_not_block_key_b_and_same_key_coalesces(
    isolated_db: Path,
):
    a_entered = threading.Event()
    release_a = threading.Event()
    a_calls = 0
    b_calls = 0
    calls_lock = threading.Lock()

    def build_a() -> dict[str, int]:
        nonlocal a_calls
        with calls_lock:
            a_calls += 1
        a_entered.set()
        assert release_a.wait(timeout=5.0)
        return {"key": 1, "calls": a_calls}

    def build_b() -> dict[str, int]:
        nonlocal b_calls
        with calls_lock:
            b_calls += 1
        return {"key": 2, "calls": b_calls}

    def run_a(_: int) -> dict[str, int]:
        c = connect(isolated_db, readonly=True)
        try:
            return memo.remember(c, "slow-key-a", build_a)
        finally:
            c.close()

    def run_b() -> tuple[dict[str, int], float]:
        assert a_entered.wait(timeout=5.0)
        t0 = time.perf_counter()
        c = connect(isolated_db, readonly=True)
        try:
            val = memo.remember(c, "fast-key-b", build_b)
        finally:
            c.close()
        return val, time.perf_counter() - t0

    with ThreadPoolExecutor(max_workers=7) as pool:
        f_a_list = [pool.submit(run_a, i) for i in range(6)]
        f_b = pool.submit(run_b)
        # Key B MUST finish promptly while Key A is still paused on `release_a`!
        b_val, b_elapsed = f_b.result(timeout=2.0)
        assert b_val == {"key": 2, "calls": 1}
        assert b_elapsed < 0.5
        assert not release_a.is_set()

        # Now release Key A and verify all 6 concurrent misses coalesced into 1 build.
        release_a.set()
        a_results = [f.result(timeout=5.0) for f in f_a_list]

    assert a_results == [{"key": 1, "calls": 1}] * 6
    assert a_calls == 1
    assert b_calls == 1
    # All per-key locks must be cleanly released after waiters exit.
    with memo._LOCKS_GUARD:
        assert memo._KEY_LOCKS == {}
        assert memo._KEY_LOCK_REFS == {}


def test_memo_clear_while_key_in_flight_preserves_single_flight(isolated_db: Path):
    entered = threading.Event()
    release = threading.Event()
    calls = 0

    def build_slow() -> dict[str, int]:
        nonlocal calls
        calls += 1
        entered.set()
        assert release.wait(timeout=5.0)
        return {"v": calls}

    def worker() -> dict[str, int]:
        c = connect(isolated_db, readonly=True)
        try:
            return memo.remember(c, "inflight-key", build_slow)
        finally:
            c.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(worker)
        assert entered.wait(timeout=5.0)
        memo.clear()
        f2 = pool.submit(worker)
        time.sleep(0.03)
        release.set()
        r1 = f1.result(timeout=5.0)
        r2 = f2.result(timeout=5.0)

    assert r1 == {"v": 1}
    assert r2 == {"v": 1}
    assert calls == 1
    with memo._LOCKS_GUARD:
        assert memo._KEY_LOCKS == {}
        assert memo._KEY_LOCK_REFS == {}


# ---------------------------------------------------------------------------
# 2. Strategies Caching, Mutation Invalidation, Dev FP Cache & Bar Dedup
# ---------------------------------------------------------------------------


def _make_strategy_payload(key: str, symbols: list[str], window: int = 50) -> dict[str, object]:
    return {
        "key": key,
        "spec": {
            "schema_version": "strategy/1",
            "name": f"Test {key}",
            "description": "Synthetic strategy",
            "category": "trend_following",
            "objective_enum": "risk_adjusted",
            "return_basis": "total_return",
            "universe": {"symbols": symbols},
            "regime": {
                "mode": "signal",
                "signal": {
                    "type": "primitive",
                    "kind": "close_above_sma",
                    "symbol": symbols[0],
                    "window": window,
                },
                "exposure_ladder": [0.0, 1.0],
            },
            "sizing": {"mode": "equal_weight"},
            "execution": {"fill_convention": "next_open", "cash_yield": "US3M"},
        },
    }


def _seed_strategy_market_data(db_file: Path) -> None:
    conn = connect(db_file)
    days = _trading_days(1100, start="2019-01-02")
    for idx, sym in enumerate(("SPY", "QQQ", "TLT", "GLD")):
        closes = [
            100.0 * math.exp(0.0002 * i + 0.01 * math.sin(0.2 * i + idx)) for i in range(len(days))
        ]
        _seed_bars(conn, sym, days, closes, kind="etf")
        store.replace_dividends(
            conn,
            sym,
            days[0],
            days[-1],
            [(days[100], 0.5)],
            "synthetic",
            "2026-11-05T22:00:00+00:00",
        )
    store.upsert_series(
        conn, "US3M", [(d, 3.0) for d in days], "synthetic", "2026-11-05T22:00:00+00:00"
    )
    store.bump_generation(conn)
    conn.commit()
    conn.close()


def test_strategies_cached_etag_304_invalidation_and_bar_fp_dedup(isolated_db: Path, monkeypatch):
    _seed_strategy_market_data(isolated_db)

    with TestClient(app) as client:
        s1 = client.post("/api/strategies", json=_make_strategy_payload("s_spy", ["SPY"], 50))
        assert s1.status_code == 201
        s2 = client.post(
            "/api/strategies", json=_make_strategy_payload("s_multi", ["SPY", "QQQ", "TLT"], 60)
        )
        assert s2.status_code == 201
        s3 = client.post(
            "/api/strategies", json=_make_strategy_payload("s_gld", ["SPY", "GLD"], 40)
        )
        assert s3.status_code == 201
        sid1 = s1.json()["id"]

        memo.clear()
        strategies_screen.clear_strategy_dev_cache()

        get_bars_calls: list[str] = []
        orig_get_bars = store.get_bars

        def spy_get_bars(conn: sqlite3.Connection, symbol: str):
            get_bars_calls.append(symbol)
            return orig_get_bars(conn, symbol)

        fp_calls = 0
        orig_fp = sv.compute_strategy_data_fingerprint

        def spy_fp(*args, **kwargs):
            nonlocal fp_calls
            fp_calls += 1
            return orig_fp(*args, **kwargs)

        monkeypatch.setattr(store, "get_bars", spy_get_bars)
        monkeypatch.setattr(sv, "compute_strategy_data_fingerprint", spy_fp)

        # 1) Cold GET /api/strategies: batched preload avoids per-strategy SPY/QQQ/TLT/GLD scans.
        r1 = client.get("/api/strategies")
        assert r1.status_code == 200
        assert len(r1.json()["items"]) == 3
        etag1 = r1.headers.get("etag")
        assert etag1 is not None
        assert fp_calls == 3
        # SPY/QQQ/TLT/GLD loaded in ONE batched query, not 3x per strategy!
        assert sum(1 for sym in get_bars_calls if sym in {"SPY", "QQQ", "TLT", "GLD"}) == 0

        # 2) Warm hit + ETag 304 + explicit ?limit=200 shares exact cache entry.
        r_304 = client.get("/api/strategies", headers={"If-None-Match": etag1})
        assert r_304.status_code == 304
        r_lim = client.get("/api/strategies?limit=200")
        assert r_lim.status_code == 200
        assert r_lim.headers.get("etag") == etag1
        assert fp_calls == 3

        # 3) Different list filter (`include_archived=true`) and single GET /{id} reuse Dev FP!
        r_arch_view = client.get("/api/strategies?include_archived=true")
        assert r_arch_view.status_code == 200
        assert fp_calls == 3

        r_one = client.get(f"/api/strategies/{sid1}")
        assert r_one.status_code == 200
        etag_one = r_one.headers.get("etag")
        assert etag_one is not None
        assert fp_calls == 3
        assert (
            client.get(f"/api/strategies/{sid1}", headers={"If-None-Match": etag_one}).status_code
            == 304
        )

        # 4) Mutations MUST invalidate cached responses immediately (no stale status!).
        arch = client.post(f"/api/strategies/{sid1}/archive")
        assert arch.status_code == 200
        assert arch.json()["status"] == "archived"

        r_after_arch = client.get("/api/strategies")
        assert r_after_arch.status_code == 200
        assert [it["id"] for it in r_after_arch.json()["items"]] != [sid1]
        assert all(it["id"] != sid1 for it in r_after_arch.json()["items"])

        r_one_after = client.get(f"/api/strategies/{sid1}")
        assert r_one_after.status_code == 200
        assert r_one_after.json()["status"] == "archived"


# ---------------------------------------------------------------------------
# 3. Sectors Weekly Bucket, Materialized Fast Path, Batched Flows & Diag Parity
# ---------------------------------------------------------------------------


def test_sectors_weekly_bucket_avoids_intraday_rebuilds_and_flips_on_friday_close(
    isolated_db: Path, monkeypatch
):
    # Intraday / post-close / post-final within Thu & Fri morning share ONE bucket.
    b_thu_open = sectors_screen._sectors_session_bucket(NOW_THU_OPEN)
    b_thu_closed = sectors_screen._sectors_session_bucket(NOW_THU_CLOSED)
    b_thu_final = sectors_screen._sectors_session_bucket(NOW_THU_FINAL)
    b_fri_pre = sectors_screen._sectors_session_bucket(NOW_FRI_PRE)
    b_fri_post = sectors_screen._sectors_session_bucket(NOW_FRI_POST)
    assert b_thu_open == b_thu_closed == b_thu_final == b_fri_pre
    assert b_fri_post != b_fri_pre

    conn = connect(isolated_db)
    days = _trading_days(80, start="2026-07-01")
    _seed_bars(conn, "SPY", days, [100.0 + 0.1 * i for i in range(len(days))])
    _seed_bars(conn, "XLK", days, [100.0 + 0.2 * i for i in range(len(days))])
    conn.commit()
    conn.close()

    build_calls = 0
    orig_build = sectors_screen._build_sectors_screen

    def spy_build(*args, **kwargs):
        nonlocal build_calls
        build_calls += 1
        return orig_build(*args, **kwargs)

    monkeypatch.setattr(sectors_screen, "_build_sectors_screen", spy_build)

    cur_now = [NOW_THU_OPEN]
    app.dependency_overrides[get_now] = lambda: cur_now[0]
    with TestClient(app) as client:
        assert client.get("/api/screens/sectors").status_code == 200
        assert build_calls == 1

        # Crossing 16:00 ET & 17:00 ET on Thursday MUST NOT trigger cold rebuilds!
        cur_now[0] = NOW_THU_CLOSED
        assert client.get("/api/screens/sectors").status_code == 200
        cur_now[0] = NOW_THU_FINAL
        assert client.get("/api/screens/sectors").status_code == 200
        cur_now[0] = NOW_FRI_PRE
        assert client.get("/api/screens/sectors").status_code == 200
        assert build_calls == 1

        # Crossing Friday 16:00 ET flips weekly bar completeness -> refreshes cleanly.
        cur_now[0] = NOW_FRI_POST
        assert client.get("/api/screens/sectors").status_code == 200
        assert build_calls == 2


def test_sectors_materialized_fast_path_batched_flows_and_diag_bit_exact_parity(
    isolated_db: Path, monkeypatch
):
    days = _trading_days(320, start="2025-07-01")
    as_of = days[-1]
    conn = connect(isolated_db)
    _seed_bars(conn, "SPY", days, [400.0 + 0.1 * i for i in range(len(days))], kind="etf")
    _seed_bars(conn, "SPX", days, [4000.0 + i for i in range(len(days))], kind="index")
    _seed_bars(conn, "XLK", days, [200.0 + 0.15 * i for i in range(len(days))], kind="etf")
    store.upsert_flow(
        conn, "XLK", longbridge.Flow(as_of, 800.0, 200.0, 0, 0, 0, 0), "2026-11-05T22:00:00+00:00"
    )

    # Seed custom baskets AIDC & QUANTUM with SEC facts + flows, plus synthetic SPX universe.
    spx_syms: list[str] = []
    for idx in range(20):
        sym = f"SPXSYN{idx:02d}"
        spx_syms.append(sym)
        closes = [
            100.0 * math.exp(0.0003 * i + (0.006 + 0.001 * idx) * math.sin(0.8 * i + idx))
            for i in range(len(days))
        ]
        _seed_bars(conn, sym, days, closes, kind="stock")
        _seed_sec_facts(conn, sym, as_of, shares=300_000_000.0 + idx * 100_000_000.0)

    for b_sym in ("AIDC", "QUANTUM"):
        for idx, m in enumerate(BASKET_MEMBERS[b_sym]):
            closes = [
                50.0 * math.exp(0.0004 * i + 0.015 * math.sin(0.5 * i + idx))
                for i in range(len(days))
            ]
            _seed_bars(conn, m, days, closes, kind="stock")
            _seed_sec_facts(conn, m, as_of, shares=500_000_000.0 + idx * 200_000_000.0)
            store.upsert_flow(
                conn,
                m,
                longbridge.Flow(as_of, 400.0 + idx * 10, 100.0, 0, 0, 0, 0),
                "2026-11-05T22:00:00+00:00",
            )

    materialize_baskets(conn, "2026-11-05T22:30:00+00:00")
    conn.commit()
    conn.close()

    monkeypatch.setattr(sectors_screen, "_spx_members", lambda: spx_syms)
    monkeypatch.setattr(sectors_screen, "_spx_sectors", lambda: {s: "XLK" for s in spx_syms})

    ro = connect(isolated_db, readonly=True)
    try:
        # 1) Build reference using full synthesis + unoptimized reference _compute_row_diagnostics.
        ref_bars, ref_member_bars, ref_built = data_baskets.build_screen_baskets(ro, as_of=None)
        ref_screen = sectors_screen._sectors_screen(
            ro, NOW_THU_OPEN, ref_bars, ref_member_bars, ref_built, as_of=None
        )

        # Also check bit-exact parity of `_compute_row_diagnostics_fast` vs reference.
        spy_bars = ref_bars["SPY"]
        sessions = [b.date for b in spy_bars]
        tier_snap = sectors_screen._tier_universe_snapshot(
            ro, as_of, cut_as_of=None, preloaded_bars=ref_member_bars
        )
        diag_pool = dict(tier_snap.bars_by_symbol)
        diag_pool.update(ref_member_bars)
        precomp = sectors_screen._precompute_diag_cache(diag_pool, spy_bars, sessions, as_of=as_of)
        for members in (BASKET_MEMBERS["AIDC"], BASKET_MEMBERS["QUANTUM"], spx_syms):
            ref_d = sectors_screen._compute_row_diagnostics(
                members, diag_pool, spy_bars, sessions, tier_snap, as_of=as_of
            )
            fast_d = sectors_screen._compute_row_diagnostics_fast(members, precomp, tier_snap)
            assert fast_d == ref_d

        # 2) Live fast path must NOT call `store.large_net_flows` or re-synthesize AIDC/QUANTUM!
        synth_syms: list[str] = []
        orig_build_series = data_baskets.build_basket_series

        def spy_build_series(symbol, *args, **kwargs):
            synth_syms.append(symbol)
            return orig_build_series(symbol, *args, **kwargs)

        flow_n1_calls = 0

        def fail_n1_flows(*args, **kwargs):
            nonlocal flow_n1_calls
            flow_n1_calls += 1
            raise AssertionError("N+1 store.large_net_flows should not be called")

        monkeypatch.setattr(data_baskets, "build_basket_series", spy_build_series)
        monkeypatch.setattr(store, "large_net_flows", fail_n1_flows)

        fast_screen = sectors_screen._build_sectors_screen(ro, NOW_THU_OPEN, as_of=None)
        assert "AIDC" not in synth_syms
        assert "QUANTUM" not in synth_syms
        assert flow_n1_calls == 0
        assert fast_screen.model_dump() == ref_screen.model_dump()
    finally:
        ro.close()

    # 3) If a basket member gets a newer bar without re-materializing, freshness guard falls back!
    rw = connect(isolated_db)
    next_day = (date.fromisoformat(as_of) + timedelta(days=1)).isoformat()
    m0 = BASKET_MEMBERS["AIDC"][0]
    m1 = BASKET_MEMBERS["AIDC"][1]
    for m_sym in (m0, m1):
        store.upsert_bars(
            rw,
            m_sym,
            [Bar(next_day, 60.0, 61.0, 59.0, 60.0, 2_000_000.0)],
            "synthetic",
            "2026-11-06T22:00:00+00:00",
        )
    rw.commit()
    rw.close()

    synth_syms_after: list[str] = []
    monkeypatch.setattr(
        data_baskets,
        "build_basket_series",
        lambda sym, *a, **kw: (synth_syms_after.append(sym), orig_build_series(sym, *a, **kw))[1],
    )
    ro2 = connect(isolated_db, readonly=True)
    try:
        sectors_screen._build_sectors_screen(ro2, NOW_THU_OPEN, as_of=None)
        assert "AIDC" in synth_syms_after
        assert "QUANTUM" not in synth_syms_after
    finally:
        ro2.close()


def test_precompute_diag_cache_historical_as_of_older_than_tier_bar_limit_matches_reference():
    """Full `spy_bars` + historical `as_of` older than `TIER_BAR_LIMIT` must NOT null medians."""
    n = sectors_screen.TIER_BAR_LIMIT + 150
    days = _trading_days(n, start="2024-01-02")
    hist_idx = 100  # Strictly older than `n - TIER_BAR_LIMIT` (150)!
    hist_as_of = days[hist_idx]
    spy_bars = [
        Bar(d, 400.0 + 0.1 * i, 401.0 + 0.1 * i, 399.0 + 0.1 * i, 400.0 + 0.1 * i, 2_000_000.0)
        for i, d in enumerate(days)
    ]
    members = ("M01", "M02", "M03")
    member_bars = {
        sym: [
            Bar(
                d,
                100.0 + (0.2 + idx * 0.05) * i,
                101.0 + (0.2 + idx * 0.05) * i,
                99.0 + (0.2 + idx * 0.05) * i,
                100.0 + (0.2 + idx * 0.05) * i,
                1_000_000.0,
            )
            for i, d in enumerate(days)
        ]
        for idx, sym in enumerate(members)
    }
    empty_tier = sectors_screen._TierUniverseSnapshot(
        as_of=hist_as_of,
        benchmarks=sectors_screen._empty_tier_benchmarks(hist_as_of),
        results_by_symbol={},
        bars_by_symbol={},
    )
    precomp = sectors_screen._precompute_diag_cache(member_bars, spy_bars, days, as_of=hist_as_of)
    fast_diag = sectors_screen._compute_row_diagnostics_fast(members, precomp, empty_tier)
    ref_diag = sectors_screen._compute_row_diagnostics(
        members, member_bars, spy_bars, days, empty_tier, as_of=hist_as_of
    )
    assert fast_diag == ref_diag
    assert fast_diag.median_1w is not None
    assert fast_diag.median_1m is not None
    assert fast_diag.median_3m is not None


# ---------------------------------------------------------------------------
# 4. Events Caching, Invalidations & Watch-Only SECTOR_* Deferral
# ---------------------------------------------------------------------------


def test_events_caching_invalidation_and_radar_watch_only_skips_sector_fundamentals(
    isolated_db: Path, monkeypatch
):
    days = _trading_days(260, start="2025-09-01")
    as_of = days[-1]
    conn = connect(isolated_db)
    _seed_bars(conn, "SPX", days, [5000.0 + i for i in range(len(days))], kind="index")
    _seed_bars(conn, "VIX", days, [16.0] * (len(days) - 3) + [35.0, 36.0, 37.0], kind="index")
    for sym in INDUSTRY_PROXY_MEMBERS["SMH"][:4]:
        _seed_bars(conn, sym, days, [120.0 + 0.1 * i for i in range(len(days))], kind="stock")
        _seed_sec_facts(conn, sym, as_of)
    store.bump_generation(conn)
    conn.commit()
    conn.close()

    with TestClient(app) as client:
        e_vix = client.post(
            "/api/events",
            json={
                "key": "watch_vix_spike",
                "name": "VIX 脉冲观察",
                "rationale": "验证普通观察池事件照常计算",
                "conditions": [{"kind": "value", "reading": "VIX", "op": "ge", "threshold": 30.0}],
                "prompt_active": "VIX 偏高",
                "prompt_inactive": "VIX 正常",
            },
        )
        assert e_vix.status_code == 200
        vix_id = e_vix.json()["id"]

        e_sec = client.post(
            "/api/events",
            json={
                "key": "watch_smh_pe_draft",
                "name": "半导体 PE 观察草稿",
                "rationale": "未发布草稿不应在雷达冷路径触发 500 股财报聚合",
                "conditions": [
                    {"kind": "value", "reading": "SECTOR_PE:SMH", "op": "ge", "threshold": 20.0}
                ],
                "prompt_active": "SMH PE 偏高",
                "prompt_inactive": "SMH PE 正常",
            },
        )
        assert e_sec.status_code == 200

        # 1) GET /api/events and GET /api/events/{id} cache with ETag/304 & invalidate on writes.
        ev_list = client.get("/api/events")
        assert ev_list.status_code == 200
        ev_etag = ev_list.headers.get("etag")
        assert ev_etag is not None
        assert client.get("/api/events", headers={"If-None-Match": ev_etag}).status_code == 304

        ev_one = client.get(f"/api/events/{vix_id}")
        assert ev_one.status_code == 200
        one_etag = ev_one.headers.get("etag")
        assert one_etag is not None
        assert (
            client.get(f"/api/events/{vix_id}", headers={"If-None-Match": one_etag}).status_code
            == 304
        )

        # 2) Radar skips `compute_sector_fundamental_series` for unpromoted watch-only draft,
        # while still evaluating normal VIX watch candidate accurately!
        sec_fund_calls = 0

        def fail_sec_fund(*args, **kwargs):
            nonlocal sec_fund_calls
            sec_fund_calls += 1
            raise AssertionError("Watch-only draft must not trigger sector fundamental aggregation")

        monkeypatch.setattr(sec_fund, "compute_sector_fundamental_series", fail_sec_fund)
        memo.clear()
        radar_res = client.get("/api/events/radar")
        assert radar_res.status_code == 200
        assert sec_fund_calls == 0
        watch_by_key = {w["key"]: w for w in radar_res.json()["watch_pool"]}
        assert watch_by_key["watch_vix_spike"]["triggered_today"] is True
        assert watch_by_key["watch_vix_spike"]["triggered_last_30d"] is True
        assert "watch_smh_pe_draft" in watch_by_key

        # 3) Archiving an event invalidates cached `/api/events` & `/api/events/{id}` immediately!
        arch = client.post(f"/api/events/{vix_id}/archive")
        assert arch.status_code == 200
        assert arch.json()["status"] == "archived"

        ev_list_after = client.get("/api/events")
        assert ev_list_after.status_code == 200
        assert all(ev_item["id"] != vix_id for ev_item in ev_list_after.json()["events"])
        assert client.get(f"/api/events/{vix_id}").json()["status"] == "archived"


# ---------------------------------------------------------------------------
# 5. Expanded `tb warm` Endpoint Order & Execution
# ---------------------------------------------------------------------------


def test_tb_warm_includes_events_strategies_cross_asset_in_smart_order(isolated_db: Path):
    names = [name for name, _ in warm_cli.WARM_ENDPOINTS]
    paths = dict(warm_cli.WARM_ENDPOINTS)
    assert paths["events_radar"] == "/api/events/radar"
    assert paths["events"] == "/api/events"
    assert paths["strategies"] == "/api/strategies"
    assert paths["cross_asset_profile"] == "/api/math/cross-asset-profile?window=252"
    assert names.index("sectors") < names.index("momentum")
    assert names.index("sectors") < names.index("momentum_default")
    assert names[-1] == "status"

    conn = connect(isolated_db)
    days = _trading_days(60, start="2026-08-01")
    _seed_bars(conn, "SPY", days, [100.0 + 0.1 * i for i in range(len(days))])
    _seed_bars(conn, "XLK", days, [100.0 + 0.2 * i for i in range(len(days))])
    conn.commit()
    conn.close()

    with TestClient(app) as tc:
        ns = argparse.Namespace(base="http://testserver", timeout=30.0, format="json")
        as_of, data, warnings, all_ok = warm_cli.run_warm(ns, client=tc)
    assert all_ok is True
    assert warnings == []
    assert as_of is not None
    assert len(data["screens"]) == len(warm_cli.WARM_ENDPOINTS)
    assert all(s["ok"] for s in data["screens"])


def test_tier_universe_snapshot_single_flight_and_bounded_facts_parity(
    isolated_db: Path, monkeypatch
):
    import threading
    import time

    from app.domain import edgar_facts as ef

    conn = connect(isolated_db)
    days = _trading_days(280, start="2025-10-01")
    as_of = days[-1]
    _seed_bars(conn, "SPY", days, [100.0 + 0.1 * i for i in range(len(days))])
    _seed_bars(conn, "TESTCO", days, [50.0 + 0.05 * i for i in range(len(days))])
    # Old 2015 fact + recent facts matching current TTM window
    facts = [
        ef.FinancialFact(
            symbol="TESTCO",
            cik="0000000099",
            taxonomy="us-gaap",
            concept="Revenues",
            start_date="2015-01-01",
            end_date="2015-12-31",
            value=1.0e8,
            unit="USD",
            form="10-K",
            accn="0001-2015",
            filed="2016-02-01",
        ),
        ef.FinancialFact(
            symbol="TESTCO",
            cik="0000000099",
            taxonomy="us-gaap",
            concept="Revenues",
            start_date="2025-01-01",
            end_date="2025-12-31",
            value=9.0e8,
            unit="USD",
            form="10-K",
            accn="0001-2025",
            filed="2026-02-15",
        ),
        ef.FinancialFact(
            symbol="TESTCO",
            cik="0000000099",
            taxonomy="dei",
            concept=ef.COVER_PAGE_SHARES_CONCEPT,
            start_date="2026-03-31",
            end_date="2026-03-31",
            value=1.0e7,
            unit="shares",
            form="10-Q",
            accn="0001-2026q1",
            filed="2026-05-01",
        ),
    ]
    store.upsert_financial_facts(conn, facts)
    conn.commit()
    conn.close()

    monkeypatch.setattr(sectors_screen, "_spx_members", lambda: ["TESTCO"])
    monkeypatch.setattr(sectors_screen, "_spx_sectors", lambda: {"TESTCO": "XLK"})
    sectors_screen._clear_tier_cache()

    # 1) Bounded 4y facts match unbounded facts identically
    ro = connect(isolated_db, readonly=True)
    try:
        unbounded = store.list_financial_facts_for_symbols(
            ro, ["TESTCO"], concepts=ef.TIER_PIT_CONCEPTS
        )
        snap_unbounded = sectors_screen._build_tier_universe_snapshot(
            ro, as_of, cut_as_of=None, preloaded_facts=unbounded
        )
        snap_bounded = sectors_screen._build_tier_universe_snapshot(ro, as_of, cut_as_of=None)
        assert snap_bounded.benchmarks == snap_unbounded.benchmarks
        assert snap_bounded.results_by_symbol == snap_unbounded.results_by_symbol
    finally:
        ro.close()

    # 2) Single-flight coalescing under 4 concurrent threads
    sectors_screen._clear_tier_cache()
    orig_build = sectors_screen._build_tier_universe_snapshot
    call_count = 0
    count_lock = threading.Lock()
    barrier = threading.Barrier(4)

    def _counting_build(*args, **kwargs):
        nonlocal call_count
        with count_lock:
            call_count += 1
        time.sleep(0.05)
        return orig_build(*args, **kwargs)

    monkeypatch.setattr(sectors_screen, "_build_tier_universe_snapshot", _counting_build)
    results = []
    errors = []

    def _worker():
        c = connect(isolated_db, readonly=True)
        try:
            barrier.wait(timeout=5.0)
            results.append(sectors_screen._tier_universe_snapshot(c, as_of, cut_as_of=None))
        except Exception as exc:
            errors.append(exc)
        finally:
            c.close()

    threads = [threading.Thread(target=_worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10.0)

    assert errors == []
    assert len(results) == 4
    assert call_count == 1
    assert all(r is results[0] for r in results)
