"""Tests for v2.4.1 read-path pragmas, Memo v2 (generation/LRU/single-flight/ETag), and tb warm."""

import argparse
import hashlib
import sqlite3
import stat
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.cli import warm as warm_cli
from app.data import freshness, store
from app.db import connect, reset_init_cache
from app.deps import get_now
from app.domain import market as market_domain
from app.domain.bars import Bar
from app.main import IMMUTABLE_ASSETS_CACHE_CONTROL, app, mount_frontend
from app.screens import memo
from app.screens.sectors import DETAIL_BAR_LIMIT
from app.screens.status import STATUS_STALE_PREVIEW_LIMIT
from tests.test_market_screen import NOW, dates

REPO_ROOT = Path(__file__).resolve().parents[2]
REFRESH_SCRIPT = REPO_ROOT / "ops" / "systemd" / "refresh-job.sh"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _seed_bars(conn: sqlite3.Connection, symbol: str, closes: list[float], kind: str = "etf"):
    store.upsert_instrument(conn, symbol, kind, symbol)
    bars = [Bar(d, v, v, v, v, 1000.0) for d, v in zip(dates(len(closes)), closes, strict=True)]
    store.upsert_bars(conn, symbol, bars, "fmp", "2026-11-06T22:00:00+00:00")


@pytest.fixture
def env_db(tmp_path, monkeypatch):
    db_file = tmp_path / "perf.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    reset_init_cache()
    memo.clear()
    app.dependency_overrides[get_now] = lambda: NOW
    yield db_file
    app.dependency_overrides.clear()
    memo.clear()
    reset_init_cache()


def test_read_connection_enforces_query_only_and_get_routes_never_write(env_db):
    conn = connect(env_db)
    _seed_bars(conn, "SPY", [100.0 + i * 0.1 for i in range(60)])
    _seed_bars(conn, "XLK", [100.0 + i * 0.2 for i in range(60)])
    _seed_bars(conn, "CRWV", [10.0, 20.0, 30.0], kind="stock")
    _seed_bars(conn, "NBIS", [10.0, 15.0, 20.0], kind="stock")
    _seed_bars(conn, "ORCL", [10.0, 20.0, 25.0], kind="stock")
    conn.commit()
    conn.close()

    # Readonly connection refuses writes mechanically via PRAGMA query_only = ON.
    ro = connect(env_db, readonly=True)
    try:
        assert ro.execute("PRAGMA query_only").fetchone()[0] == 1
        with pytest.raises(sqlite3.OperationalError):
            ro.execute("INSERT INTO meta (key, value) VALUES ('illegal', '1')")
    finally:
        ro.close()

    with TestClient(app) as client:
        # Force lifespan init first, then snapshot SHA256 before hitting every GET endpoint.
        before_sha = _sha256(env_db)
        before_gen = store.read_generation(connect(env_db, readonly=True))
        for url in (
            "/api/status",
            "/api/status/stale",
            "/api/screens/market",
            "/api/screens/breadth",
            "/api/screens/volatility",
            "/api/screens/sectors",
            "/api/screens/sector?symbol=XLK&period=day",
            "/api/screens/momentum?sector_scope=all&only_pullback=false&top_n=0",
            "/api/screens/valuation",
            "/api/screens/watchlist",
            "/api/screens/risk-signals",
            "/api/screens/risk-signals/events/panic_washout",
            "/api/screens/risk-signals/lab/event?event_id=panic_washout",
            "/api/screens/risk-signals/lab/overlay?target=SPY&rule=macro_red",
            "/api/quant/cross-section?tier=A",
            "/api/quant/factors?tier=A",
        ):
            r = client.get(url)
            assert r.status_code == 200, f"{url} returned {r.status_code}: {r.text}"
        after_gen = store.read_generation(connect(env_db, readonly=True))
        assert after_gen == before_gen
        assert _sha256(env_db) == before_sha


def test_memo_single_flight_runs_builder_once_under_8_concurrent_requests(env_db):
    conn = connect(env_db)
    conn.commit()
    conn.close()

    calls = 0
    calls_lock = threading.Lock()
    barrier = threading.Barrier(8)

    def slow_build() -> dict[str, int]:
        nonlocal calls
        with calls_lock:
            calls += 1
        time.sleep(0.08)
        return {"answer": 42}

    def worker(_: int) -> dict[str, int]:
        c = connect(env_db, readonly=True)
        try:
            barrier.wait(timeout=5.0)
            return memo.remember(c, "single-flight-test", slow_build)
        finally:
            c.close()

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(worker, range(8)))

    assert results == [{"answer": 42}] * 8
    assert calls == 1


def test_memo_generation_bump_and_session_day_rollover_invalidate_cache(env_db):
    conn = connect(env_db)
    conn.commit()
    conn.close()

    builds = 0

    def build() -> dict[str, int]:
        nonlocal builds
        builds += 1
        return {"n": builds}

    ro = connect(env_db, readonly=True)
    try:
        # Same generation + same NY session bucket -> cache hit.
        day_open = memo.ny_session_day(datetime(2026, 11, 6, 15, 0, tzinfo=UTC))  # 10:00 ET
        assert memo.remember(ro, "gen-test", build, session_day=day_open) == {"n": 1}
        assert memo.remember(ro, "gen-test", build, session_day=day_open) == {"n": 1}
        assert builds == 1

        # Crossing 16:00 ET market close partitions the cache cleanly.
        day_closed = memo.ny_session_day(datetime(2026, 11, 6, 21, 5, tzinfo=UTC))  # 16:05 ET
        assert day_closed != day_open
        assert memo.remember(ro, "gen-test", build, session_day=day_closed) == {"n": 2}
        assert builds == 2

        # Explicit generation bump invalidates even on the exact same session bucket.
        rw = connect(env_db, readonly=False)
        try:
            g0 = store.read_generation(rw)
            g1 = store.bump_generation(rw)
            rw.commit()
            assert g1 == g0 + 1
        finally:
            rw.close()

        assert memo.remember(ro, "gen-test", build, session_day=day_closed) == {"n": 3}
        assert builds == 3
    finally:
        ro.close()


def test_memo_lru_respects_entry_and_byte_caps(env_db, monkeypatch):
    conn = connect(env_db)
    conn.commit()
    conn.close()

    monkeypatch.setattr(memo, "MAX_ENTRIES", 3)
    monkeypatch.setattr(memo, "MAX_BYTES", 500)
    ro = connect(env_db, readonly=True)
    try:
        for i in range(6):
            memo.remember(ro, f"k-{i}", lambda idx=i: {"idx": idx, "pad": "x" * 60})
        entries, total_bytes = memo.stats()
        assert entries <= 3
        assert total_bytes <= 500
    finally:
        ro.close()


def test_etag_304_gzip_and_watchlist_generation_invalidation(env_db):
    conn = connect(env_db)
    _seed_bars(conn, "SPY", [100.0 + i * 0.1 for i in range(60)])
    _seed_bars(conn, "XLK", [100.0 + i * 0.2 for i in range(60)])
    conn.commit()
    conn.close()

    with TestClient(app) as client:
        r1 = client.get("/api/screens/sectors")
        assert r1.status_code == 200
        etag = r1.headers.get("etag")
        assert etag is not None

        r2 = client.get("/api/screens/sectors", headers={"If-None-Match": etag})
        assert r2.status_code == 304
        assert r2.headers.get("etag") == etag

        # Check GZip negotiation on large screen payloads.
        rgz = client.get("/api/screens/market", headers={"Accept-Encoding": "gzip"})
        assert rgz.status_code == 200
        assert rgz.headers.get("content-encoding") == "gzip"

        # Status reports live generation/cache; mutating watchlist bumps watchlist_generation only.
        s1 = client.get("/api/status").json()
        assert s1["as_of"] is not None
        assert s1["cache_entries"] >= 2
        gen_before = s1["generation"]
        wl_conn = connect(env_db)
        try:
            wl_before = store.read_watchlist_generation(wl_conn)
        finally:
            wl_conn.close()

        add = client.post("/api/watchlist", json={"symbol": "TESTSYM", "kind": "stock"})
        assert add.status_code == 201
        s2 = client.get("/api/status").json()
        assert s2["generation"] == gen_before
        wl_conn = connect(env_db)
        try:
            assert store.read_watchlist_generation(wl_conn) == wl_before + 1
        finally:
            wl_conn.close()


def test_sector_detail_windowing_preserves_exact_tail_moving_averages(env_db):
    n = 600
    spy_vals = [100.0 + i * 0.05 for i in range(n)]
    xlk_vals = [100.0 + i * 0.12 + (i % 7) * 0.3 for i in range(n)]
    conn = connect(env_db)
    _seed_bars(conn, "SPY", spy_vals)
    _seed_bars(conn, "XLK", xlk_vals)
    conn.commit()
    conn.close()

    expected_days = dates(n)
    expected_closes = list(zip(expected_days, xlk_vals, strict=True))
    full_ma200 = market_domain.moving_average(expected_closes, 200)
    full_ratio = market_domain.ratio(
        expected_closes, list(zip(expected_days, spy_vals, strict=True))
    )

    with TestClient(app) as client:
        body = client.get("/api/screens/sector", params={"symbol": "XLK", "period": "day"}).json()

    assert len(body["candles"]) == DETAIL_BAR_LIMIT["day"]
    assert body["candles"][0]["time"] == expected_days[-DETAIL_BAR_LIMIT["day"]]
    assert body["candles"][-1]["time"] == expected_days[-1]
    assert body["ma_long"][-1]["time"] == full_ma200[-1][0]
    assert body["ma_long"][-1]["value"] == pytest.approx(full_ma200[-1][1])
    assert body["ratio"][-1]["value"] == pytest.approx(full_ratio[-1][1])


def test_tb_warm_warms_all_screens_and_refresh_job_invokes_it(env_db, tmp_path):
    conn = connect(env_db)
    _seed_bars(conn, "SPY", [100.0 + i * 0.1 for i in range(60)])
    _seed_bars(conn, "XLK", [100.0 + i * 0.2 for i in range(60)])
    conn.commit()
    conn.close()

    # Exercise `warm_cli.run_warm` offline directly against FastAPI TestClient (httpx.Client).
    with TestClient(app) as tc:
        ns = argparse.Namespace(base="http://testserver", timeout=30.0, format="json")
        as_of, data, warnings, all_ok = warm_cli.run_warm(ns, client=tc)
    assert all_ok is True
    assert warnings == []
    assert as_of is not None
    assert data["generation"] >= 1
    assert len(data["screens"]) == len(warm_cli.WARM_ENDPOINTS)
    assert all(s["ok"] for s in data["screens"])
    warmed_by_name = {s["screen"]: s["path"] for s in data["screens"]}
    assert warmed_by_name["momentum_default"] == "/api/screens/momentum"
    assert warmed_by_name["momentum"].startswith("/api/screens/momentum?")

    # Verify ops/systemd/refresh-job.sh calls TB_UV_BIN warm after backup and stays non-fatal.
    repo = tmp_path / "repo"
    (repo / "data" / "backups").mkdir(parents=True)
    stubs = tmp_path / "bin"
    stubs.mkdir()
    calls_log = tmp_path / "warm_calls.log"
    for name, rc in (("make", 0), ("uv", 1)):
        p = stubs / name
        p.write_text(f'#!/usr/bin/env bash\necho "{name} $*" >> "{calls_log}"\nexit {rc}\n')
        p.chmod(p.stat().st_mode | stat.S_IXUSR)
    res = subprocess.run(
        ["/bin/bash", str(REFRESH_SCRIPT)],
        env={
            "PATH": f"{stubs}:/usr/bin:/bin",
            "HOME": str(tmp_path),
            "TB_REPO_ROOT": str(repo),
            "TB_REFRESH_LOG": str(repo / "data" / "logs" / "refresh.log"),
            "TB_MAKE_BIN": str(stubs / "make"),
            "TB_UV_BIN": str(stubs / "uv"),
            "TB_WARM_BASE": "http://127.0.0.1:4219",
        },
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0
    lines = calls_log.read_text(encoding="utf-8").splitlines()
    assert any(
        "uv run --project" in ln and "tb warm --base http://127.0.0.1:4219" in ln for ln in lines
    )
    assert (
        "WARN: tb warm exited with 1 (non-fatal)"
        in (repo / "data" / "logs" / "refresh.log").read_text()
    )


def test_status_slims_stale_preview_prioritizes_quarantined_and_exposes_full_stale(
    env_db, monkeypatch
):
    monkeypatch.setattr(
        freshness,
        "_active_spx_universe",
        lambda: frozenset({*(f"STK{idx:02d}" for idx in range(25)), "QBAR"}),
    )
    conn = connect(env_db)
    _seed_bars(conn, "SPY", [100.0 + i * 0.1 for i in range(60)])
    # Seed 25 stale bars + 1 quarantined symbol so total stale exceeds STATUS_STALE_PREVIEW_LIMIT.
    old_bar = [Bar("2026-10-01", 10.0, 10.0, 10.0, 10.0, 100.0)]
    for idx in range(25):
        sym = f"STK{idx:02d}"
        store.upsert_instrument(conn, sym, "stock", sym)
        store.upsert_bars(conn, sym, old_bar, "yahoo", "2026-10-01T22:00:00+00:00")
    store.upsert_instrument(conn, "QBAR", "stock", "QBAR")
    store.upsert_bars(conn, "QBAR", old_bar, "yahoo", "2026-10-01T22:00:00+00:00")
    store.upsert_freshness(
        conn,
        dataset_key="QBAR",
        dataset_group="bars",
        source="yahoo",
        as_of="2026-10-01",
        sla_sessions=1,
        state="quarantined",
        last_error="未解释的价格尺度断点",
        updated_at="2026-11-06T22:00:00+00:00",
    )
    conn.commit()
    conn.close()

    with TestClient(app) as client:
        status_resp = client.get("/api/status")
        assert status_resp.status_code == 200
        body = status_resp.json()
        fresh = body["freshness"]
        # Non-bulk-SPX items (macro/iv/positioning/core) + quarantined are NEVER evicted,
        # while bulk SPX stale bars are truncated cleanly!
        assert fresh["stale_total"] >= 26
        assert fresh["stale_truncated"] is True
        assert STATUS_STALE_PREVIEW_LIMIT <= len(fresh["stale"]) < fresh["stale_total"]
        assert sum(1 for it in fresh["stale"] if it["key"].startswith("STK")) < 25
        # Quarantined item must sort ahead of regular stale/missing items so preview never hides it.
        assert fresh["stale"][0]["key"] == "QBAR"
        assert fresh["stale"][0]["state"] == "quarantined"
        preview_groups = {it["group"] for it in fresh["stale"]}
        assert {"macro", "iv", "positioning"} <= preview_groups
        bars_group = next(g for g in fresh["groups"] if g["key"] == "bars")
        assert bars_group["has_quarantined"] is True

        stale_resp = client.get("/api/status/stale")
        assert stale_resp.status_code == 200
        stale_body = stale_resp.json()
        assert stale_body["generation"] == body["generation"]
        assert stale_body["total"] == fresh["stale_total"]
        assert len(stale_body["items"]) == fresh["stale_total"]
        assert stale_body["items"][0]["key"] == "QBAR"


def test_immutable_assets_cache_control_and_index_no_cache(tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text(
        "<!doctype html><html><body>ok</body></html>", encoding="utf-8"
    )
    (dist / "assets" / "app-abc123.js").write_text("console.log('ok');", encoding="utf-8")

    mini = FastAPI()
    mount_frontend(mini, dist)
    with TestClient(mini) as client:
        asset = client.get("/assets/app-abc123.js")
        assert asset.status_code == 200
        assert asset.headers.get("cache-control") == IMMUTABLE_ASSETS_CACHE_CONTROL

        missing = client.get("/assets/does-not-exist.js")
        assert missing.status_code == 404
        assert missing.headers.get("cache-control") != IMMUTABLE_ASSETS_CACHE_CONTROL

        index = client.get("/overview")
        assert index.status_code == 200
        assert index.headers.get("cache-control") == "no-cache"


def test_memo_nested_remember_with_concurrent_inner_has_no_deadlock(env_db):
    """Nested `remember()` calls (e.g. momentum -> sectors) must never AB-BA deadlock."""
    conn = connect(env_db)
    conn.commit()
    conn.close()
    memo.clear()

    outer_entered = threading.Event()
    allow_inner = threading.Event()
    inner_calls = 0

    def build_inner():
        nonlocal inner_calls
        inner_calls += 1
        return {"k": "inner", "n": inner_calls}

    def build_outer():
        outer_entered.set()
        assert allow_inner.wait(timeout=5.0)
        c2 = connect(env_db, readonly=True)
        try:
            inner = memo.remember(c2, "nested_inner", build_inner, session_day="2026-06-01")
        finally:
            c2.close()
        return {"k": "outer", "inner": inner}

    def run_outer():
        c = connect(env_db, readonly=True)
        try:
            return memo.remember(c, "nested_outer", build_outer, session_day="2026-06-01")
        finally:
            c.close()

    def run_inner():
        assert outer_entered.wait(timeout=5.0)
        # Release outer slightly after inner starts waiting on _BUILD_LOCK.
        threading.Timer(0.03, allow_inner.set).start()
        c = connect(env_db, readonly=True)
        try:
            return memo.remember(c, "nested_inner", build_inner, session_day="2026-06-01")
        finally:
            c.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_outer = pool.submit(run_outer)
        f_inner = pool.submit(run_inner)
        outer_res = f_outer.result(timeout=5.0)
        inner_res = f_inner.result(timeout=5.0)

    assert outer_res == {"k": "outer", "inner": {"k": "inner", "n": 1}}
    assert inner_res == {"k": "inner", "n": 1}
    assert inner_calls == 1


def test_memo_oversized_entry_evicts_stale_prior_entry(env_db, monkeypatch):
    """An oversized payload must evict any stale cached entry for the same key."""
    conn = connect(env_db)
    conn.commit()
    memo.clear()

    c = connect(env_db, readonly=True)
    try:
        memo.remember(c, "oversize_key", lambda: {"v": "small"}, session_day="2026-06-01")
        assert len(memo._CACHE) == 1
        # Simulate a DB write bumping meta.generation on the same session_day.
        store.bump_generation(conn)
        conn.commit()
        monkeypatch.setattr(memo, "MAX_BYTES", 32)
        big = memo.remember(c, "oversize_key", lambda: {"v": "x" * 200}, session_day="2026-06-01")
        assert len(big["v"]) == 200
        assert len(memo._CACHE) == 0
        assert memo._total_bytes == 0
    finally:
        c.close()
        conn.close()


def test_refresh_spx_bulk_fast_path_bumps_generation_and_materializes_baskets(env_db):
    """FMP /eod-bulk fast path must still materialize baskets and bump meta.generation."""
    import httpx

    from app.actions import refresh as refresh_action

    conn = connect(env_db)
    spy_days = dates(261)
    latest_day = spy_days[-1]
    store.upsert_instrument(conn, "SPY", "etf", "SPY")
    store.upsert_bars(
        conn,
        "SPY",
        [
            Bar(d, 100.0 + i * 0.1, 100.0 + i * 0.1, 100.0 + i * 0.1, 100.0 + i * 0.1, 1000.0)
            for i, d in enumerate(spy_days)
        ],
        "fmp",
        "2026-11-06T22:00:00+00:00",
    )
    for sym, base in (("CRWV", 50.0), ("NBIS", 40.0), ("ORCL", 120.0)):
        store.upsert_instrument(conn, sym, "stock", sym)
        store.upsert_bars(
            conn,
            sym,
            [
                Bar(d, base + i * 0.1, base + i * 0.1, base + i * 0.1, base + i * 0.1, 1000.0)
                for i, d in enumerate(spy_days[:-1])
            ],
            "fmp",
            "2026-11-05T22:00:00+00:00",
        )
    conn.commit()
    gen_before = store.read_generation(conn)

    bulk_rows = [
        {
            "symbol": "CRWV",
            "date": latest_day,
            "open": 76.0,
            "high": 76.5,
            "low": 75.5,
            "close": 76.0,
            "volume": 1000,
        },
        {
            "symbol": "NBIS",
            "date": latest_day,
            "open": 66.0,
            "high": 66.5,
            "low": 65.5,
            "close": 66.0,
            "volume": 1000,
        },
        {
            "symbol": "ORCL",
            "date": latest_day,
            "open": 146.0,
            "high": 146.5,
            "low": 145.5,
            "close": 146.0,
            "volume": 1000,
        },
    ]
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path.endswith("/eod-bulk"):
            return httpx.Response(200, request=request, json=bulk_rows)
        raise AssertionError(f"Unexpected per-symbol fallback: {request.url}")

    with httpx.Client(
        base_url="https://financialmodelingprep.com/stable",
        params={"apikey": "test"},
        transport=httpx.MockTransport(handler),
    ) as client:
        results = refresh_action.refresh_spx_bars(
            conn,
            client,
            NOW,
            symbols=["CRWV", "NBIS", "ORCL"],
        )

    assert calls == ["/stable/eod-bulk"]
    assert all(r.status == "updated" for r in results)
    assert store.read_generation(conn) > gen_before
    aidc_bars = store.get_bars(conn, "AIDC")
    assert len(aidc_bars) == 261
    assert aidc_bars[-1].date == latest_day
    conn.close()


def test_screen_cache_control_revalidates_without_swr_and_busts_etag_on_payload_change(env_db):
    assert memo.SCREEN_CACHE_CONTROL == "private, no-cache"
    assert "stale-while-revalidate" not in memo.SCREEN_CACHE_CONTROL
    assert "max-age" not in memo.SCREEN_CACHE_CONTROL

    conn = connect(env_db)
    try:
        store.bump_generation(conn)
        conn.commit()
        r1 = memo.cached_response(
            None, conn, "test:reval_screen", lambda: {"version": "v24", "chips": 7}
        )
        assert r1.status_code == 200
        assert r1.headers["cache-control"] == "private, no-cache"
        etag_v24 = r1.headers["etag"]

        from starlette.requests import Request

        req_304 = Request(
            {
                "type": "http",
                "method": "GET",
                "path": "/api/test",
                "headers": [(b"if-none-match", etag_v24.encode("ascii"))],
            }
        )
        r304 = memo.cached_response(
            req_304, conn, "test:reval_screen", lambda: {"version": "v24", "chips": 7}
        )
        assert r304.status_code == 304
        assert r304.headers["cache-control"] == "private, no-cache"
        assert r304.headers["etag"] == etag_v24

        # Simulate a deploy/code change producing a new payload on the exact same DB generation.
        memo.clear()
        r_new = memo.cached_response(
            req_304, conn, "test:reval_screen", lambda: {"version": "v25", "chips": 6}
        )
        assert r_new.status_code == 200
        assert r_new.headers["cache-control"] == "private, no-cache"
        assert r_new.headers["etag"] != etag_v24
        assert b'"v25"' in r_new.body
    finally:
        conn.close()
