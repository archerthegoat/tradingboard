"""v18 A1 cache-scope regression & static guard tests.

Verifies:
1. `store.read_watchlist_generation` / `bump_watchlist_generation` are isolated from `generation`.
2. `memo.is_watchlist_scoped` boundary-matches wl-scoped namespaces, forces `persist=False`,
   and leaves `market`, `production_signals`, `screen_radar:core`, and `valuation_row:` warm.
3. Static guard: every `backend/app/screens/*.py` module reading `watchlist` or
   `watchlist_triggers` either uses no memo cache or only caches wl-scoped namespaces
   (or explicitly splits core vs wl like `radar.py` and `valuation.py`).
4. End-to-end API proof: `PUT /api/watchlist/sync` and trigger CRUD keep `generation` unchanged,
   increment `watchlist_generation`, preserve `market` / `production-signals` / `screen_radar:core`
   RAM entries and ETags with zero rebuilds, keep `valuation_row:` warm for unchanged symbols,
   and update `radar` / `valuation` / `triggers` accurately while core `daily_verdict` stays
   independent of watchlist alert count.
"""

from __future__ import annotations

import ast
import re
import time
from collections.abc import Generator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db
from app.actions import watchlist as watchlist_act
from app.data import store
from app.deps import get_now
from app.domain.bars import Bar
from app.main import app as main_app
from app.screens import market as market_screen
from app.screens import memo
from app.screens import pillars as pillars_screen
from app.screens import radar as radar_screen
from app.screens import valuation as valuation_screen

REPO_ROOT = Path(__file__).resolve().parents[2]
SCREENS_DIR = REPO_ROOT / "backend" / "app" / "screens"
WATCHLIST_ACTIONS_PATH = REPO_ROOT / "backend" / "app" / "actions" / "watchlist.py"

AGENT_HEADERS = {"X-TB-Agent-Token": "agent-v18-secret"}


def _seed_synthetic_bars(conn, symbol: str, *, days: int = 280, base: float = 100.0) -> None:
    cur = date(2025, 10, 1)
    bars: list[Bar] = []
    px = base
    while len(bars) < days:
        if cur.weekday() < 5:
            px = round(px * (1.0 + 0.0012 * (1 if len(bars) % 3 != 0 else -1)), 4)
            bars.append(
                Bar(
                    date=cur.isoformat(),
                    open=round(px * 0.995, 4),
                    high=round(px * 1.01, 4),
                    low=round(px * 0.99, 4),
                    close=px,
                    volume=1_000_000,
                )
            )
        else:
            pass
        cur += timedelta(days=1)
    store.upsert_bars(
        conn,
        symbol,
        bars,
        source="synthetic",
        fetched_at="2026-12-18T15:00:00+00:00",
    )


@pytest.fixture
def isolated_v18(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Generator[tuple[TestClient, Path], None, None]:
    db_file = tmp_path / "v18_cache_scope.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    monkeypatch.setenv("TB_AGENT_TOKEN", "agent-v18-secret")
    monkeypatch.delenv("TB_HUMAN_TOKEN", raising=False)
    monkeypatch.delenv("TB_WRITE_TOKEN", raising=False)
    memo.clear()
    fixed_now = datetime(2026, 12, 18, 15, 0, tzinfo=UTC)
    main_app.dependency_overrides[get_now] = lambda: fixed_now

    conn = db.connect(db_file)
    try:
        watchlist_act.ensure_fixed(conn, fixed_now)
        for sym, base in (
            ("SPY", 500.0),
            ("QQQ", 430.0),
            ("SPX", 5100.0),
            ("TLT", 95.0),
            ("GLD", 220.0),
            ("XLK", 210.0),
            ("SYNA", 120.0),
            ("SYNB", 85.0),
            ("SYNC", 64.0),
            ("SYND", 142.0),
        ):
            if sym == "SPX":
                kind = "index"
            elif sym in ("SPY", "QQQ", "TLT", "GLD", "XLK"):
                kind = "etf"
            else:
                kind = "stock"
            store.upsert_instrument(conn, sym, kind, f"Synth {sym}")
            _seed_synthetic_bars(conn, sym, days=280, base=base)
        store.upsert_series(
            conn,
            "US10Y",
            [("2026-12-17", 4.15), ("2026-12-18", 4.18)],
            source="fred",
            fetched_at=fixed_now.isoformat(timespec="seconds"),
        )
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()

    with TestClient(main_app) as client:
        yield client, db_file

    main_app.dependency_overrides.clear()
    memo.clear()


def test_watchlist_generation_counter_isolated_from_global_generation(tmp_path: Path) -> None:
    db_file = tmp_path / "gen_test.sqlite"
    conn = db.connect(db_file)
    try:
        gen_init = store.read_generation(conn)
        assert store.read_watchlist_generation(conn) == 0
        g1 = store.bump_generation(conn)
        assert g1 == gen_init + 1
        assert store.read_watchlist_generation(conn) == 0

        w1 = store.bump_watchlist_generation(conn)
        w2 = store.bump_watchlist_generation(conn)
        conn.commit()
        assert (w1, w2) == (1, 2)
        assert store.read_watchlist_generation(conn) == 2
        assert store.read_generation(conn) == g1
    finally:
        conn.close()


def test_memo_watchlist_scoping_boundaries_and_no_persist(tmp_path: Path) -> None:
    for key in (
        "valuation:facts:s=*:o=:a=",
        "valuation:s=SYNA:o=:a=",
        "valuation:quick-fact:SYNA:wm=1",
        "valuation:history:SYNA:a=latest",
        "watchlist:triggers:sym=:act=1",
        "search_index",
        "search_index:v1:s=0:0:e=0:0",
        "status:freshness",
        "quick-fact:SYNA",
        "screen_radar:wl:v8:w=x",
        "screen_radar:wl:http:v8:s=0:e=0:c=0:w=0",
        "dossier:view:SYNA:arch=0:as_of=",
        "instruments_snapshot:v1:s=SYNA",
    ):
        assert memo.is_watchlist_scoped(key) is True, f"expected wl-scoped: {key}"

    for key in (
        "valuation_row:SYNA:o=:a=",
        "valuation_row:__shared__:a=",
        "screen_radar:core:v8:s=0:e=0:c=0",
        "screen_radar",
        "market",
        "production_signals:http:v1:ewm=0",
        "breadth",
        "volatility",
        "sectors",
        "momentum",
        "events:list",
        "strategies:list",
        "macro-charts:r=1y",
    ):
        assert memo.is_watchlist_scoped(key) is False, f"expected NOT wl-scoped: {key}"

    db_file = tmp_path / "memo_wl.sqlite"
    memo.clear()
    conn = db.connect(db_file)
    try:
        store.bump_generation(conn)
        conn.commit()

        core_entry = memo.remember_entry(
            conn, "market", lambda: {"ok": True}, require_value=False, persist=True
        )
        radar_core = memo.remember(conn, "screen_radar:core:v8:test", lambda: {"core": 1})
        val_row = memo.remember(conn, "valuation_row:SYNA:o=:a=", lambda: {"sym": "SYNA"})
        wl_entry = memo.remember_entry(
            conn,
            "valuation:facts:s=SYNA:o=:a=",
            lambda: {"wl": 0},
            require_value=False,
            persist=True,
        )
        assert wl_entry.value == {"wl": 0}
        assert core_entry.value == {"ok": True}

        # wl-scoped keys must NEVER persist into screen_snapshots.
        snap_wl = conn.execute(
            "SELECT COUNT(*) FROM screen_snapshots WHERE key = ?",
            ("valuation:facts:s=SYNA:o=:a=",),
        ).fetchone()
        assert snap_wl is not None and int(snap_wl[0]) == 0
        snap_core = conn.execute(
            "SELECT COUNT(*) FROM screen_snapshots WHERE key = ?",
            ("market",),
        ).fetchone()
        assert snap_core is not None and int(snap_core[0]) == 1

        # Bumping watchlist_generation misses wl-scoped keys while keeping core/row hits intact.
        store.bump_watchlist_generation(conn)
        conn.commit()

        assert memo.peek(conn, "valuation:facts:s=SYNA:o=:a=")[0] is False
        assert memo.peek(conn, "market")[0] is True
        hit_core, val_core = memo.peek(conn, "screen_radar:core:v8:test")
        assert hit_core is True and val_core is radar_core
        hit_row, val_row_after = memo.peek(conn, "valuation_row:SYNA:o=:a=")
        assert hit_row is True and val_row_after is val_row
    finally:
        conn.close()
        memo.clear()


def test_static_guard_screens_using_watchlist_are_wl_scoped() -> None:
    wl_pattern = re.compile(
        r"store\.watchlist_|store\.list_watchlist_triggers|store\.count_watchlist_bucket"
        r"|(?:FROM|JOIN)\s+watchlist(?:_triggers)?\b"
    )
    # Screens explicitly splitting generation-scoped core/per-symbol caches from wl-scoped layers.
    explicit_split_allowlist: dict[str, tuple[str, ...]] = {
        "radar.py": (
            "screen_radar:core:",
            "screen_radar:wl:",
            "search_index:",
            "instruments_snapshot:",
        ),
        "valuation.py": ("valuation_row:", "valuation:"),
        "quick_fact.py": ("valuation:quick-fact:v3:",),
    }
    checked_modules: list[str] = []
    for path in sorted(SCREENS_DIR.glob("*.py")):
        src = path.read_text(encoding="utf-8")
        if wl_pattern.search(src) is None:
            continue
        else:
            pass
        checked_modules.append(path.name)
        tree = ast.parse(src, filename=path.name)
        memo_calls = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "memo"
            and node.func.attr in ("remember", "remember_entry", "remember_obj", "cached_response")
        ]
        if not memo_calls:
            continue
        else:
            pass
        if path.name in explicit_split_allowlist:
            required_prefixes = explicit_split_allowlist[path.name]
            for pref in required_prefixes:
                assert pref in src, f"{path.name} missing split cache prefix {pref!r}"
            continue
        else:
            pass
        # Any other screen using watchlist must pass only wl-scoped cache key literals.
        for call in memo_calls:
            key_arg = call.args[2] if call.func.attr == "cached_response" else call.args[1]
            assert isinstance(key_arg, ast.Constant) and isinstance(key_arg.value, str), (
                f"{path.name}:{call.lineno} uses non-literal cache key without allowlist"
            )
            assert memo.is_watchlist_scoped(key_arg.value), (
                f"{path.name}:{call.lineno} caches watchlist data under non-wl key "
                f"{key_arg.value!r}"
            )

    assert "radar.py" in checked_modules
    assert "valuation.py" in checked_modules

    # Guard actions/watchlist.py against global generation bumps or wildcard/radar-core wipes.
    wl_act_src = WATCHLIST_ACTIONS_PATH.read_text(encoding="utf-8")
    assert "memo.invalidate(conn, None)" not in wl_act_src
    assert 'memo.invalidate(conn, "screen_radar")' not in wl_act_src
    act_tree = ast.parse(wl_act_src, filename="watchlist.py")
    bump_funcs: list[str] = []
    for node in act_tree.body:
        if isinstance(node, ast.FunctionDef):
            for sub in ast.walk(node):
                if (
                    isinstance(sub, ast.Call)
                    and isinstance(sub.func, ast.Attribute)
                    and sub.func.attr == "bump_generation"
                ):
                    bump_funcs.append(node.name)
                else:
                    pass
        else:
            pass
    assert bump_funcs == ["seed_initial"], f"unexpected bump_generation sites: {bump_funcs}"


def test_watchlist_sync_and_trigger_crud_preserve_core_caches_and_measure_latency(
    isolated_v18: tuple[TestClient, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, db_file = isolated_v18
    counts = {
        "market": 0,
        "pillars": 0,
        "radar_core": 0,
        "val_sym": {},
    }

    orig_market = market_screen.market_screen
    orig_pillars = pillars_screen.build_production_signals
    orig_radar_core = radar_screen._build_radar_core_uncached
    orig_val_sym = valuation_screen._build_symbol_valuation_uncached

    def spy_market(conn):
        counts["market"] += 1
        return orig_market(conn)

    def spy_pillars(conn, *args, **kwargs):
        counts["pillars"] += 1
        return orig_pillars(conn, *args, **kwargs)

    def spy_radar_core(conn, now):
        counts["radar_core"] += 1
        return orig_radar_core(conn, now)

    def spy_val_sym(conn, sym, **kwargs):
        val_map: dict[str, int] = counts["val_sym"]  # type: ignore[assignment]
        val_map[sym] = val_map.get(sym, 0) + 1
        return orig_val_sym(conn, sym, **kwargs)

    monkeypatch.setattr(market_screen, "market_screen", spy_market)
    monkeypatch.setattr(pillars_screen, "build_production_signals", spy_pillars)
    monkeypatch.setattr(radar_screen, "_build_radar_core_uncached", spy_radar_core)
    monkeypatch.setattr(valuation_screen, "_build_symbol_valuation_uncached", spy_val_sym)

    # 1. Seed initial watchlist (SYNA in portfolio, SYNB in plan) & warm all screens.
    r_init = client.put(
        "/api/watchlist/sync",
        headers=AGENT_HEADERS,
        json={"portfolio": ["SYNA"], "plan": ["SYNB"], "watch": [], "prune": True},
    )
    assert r_init.status_code == 200, r_init.text
    init_body = r_init.json()
    gen_base = init_body["generation"]
    wl_gen_0 = init_body["watchlist_generation"]
    assert gen_base >= 1
    assert wl_gen_0 == 1

    r_mkt_1 = client.get("/api/screens/market")
    r_ps_1 = client.get("/api/screens/production-signals")
    r_rad_1 = client.get("/api/screens/radar")
    r_val_1 = client.get("/api/screens/valuation")
    r_idx_1 = client.get("/api/screens/search-index")
    assert all(r.status_code == 200 for r in (r_mkt_1, r_ps_1, r_rad_1, r_val_1, r_idx_1))

    mkt_etag_1 = r_mkt_1.headers["etag"]
    ps_etag_1 = r_ps_1.headers["etag"]
    rad_1 = r_rad_1.json()
    core_headline_1 = rad_1["daily_verdict"]["headline"]
    core_drivers_1 = rad_1["daily_verdict"]["drivers"]

    conn_ro = db.connect(db_file, readonly=True)
    try:
        core_key = radar_screen._radar_core_cache_key(conn_ro)
        day_bucket = memo.ny_session_day(datetime(2026, 12, 18, 15, 0, tzinfo=UTC))
        hit_c1, core_obj_1 = memo.peek(conn_ro, core_key, session_day=day_bucket)
        assert hit_c1 is True
        mkt_hit_1, mkt_obj_1 = memo.peek(conn_ro, "market", session_day=day_bucket)
        assert mkt_hit_1 is True or mkt_obj_1 is None
    finally:
        conn_ro.close()

    # Reset counters after warm-up.
    counts["market"] = 0
    counts["pillars"] = 0
    counts["radar_core"] = 0
    counts["val_sym"] = {}

    # 2. Trigger create (fires immediately: price > 1.0 on SYNA).
    r_tr = client.post(
        "/api/watchlist/triggers",
        headers=AGENT_HEADERS,
        json={"symbol": "SYNA", "metric": "price", "op": "gt", "value": 1.0, "note": "合成提醒"},
    )
    assert r_tr.status_code == 201, r_tr.text
    tr_id = r_tr.json()["id"]

    # 3. Trigger batch create.
    r_batch = client.post(
        "/api/watchlist/triggers/batch",
        headers=AGENT_HEADERS,
        json={
            "items": [
                {"symbol": "SYNB", "metric": "price", "op": "gt", "value": 1.0, "note": "批量提醒"}
            ]
        },
    )
    assert r_batch.status_code == 201, r_batch.text
    batch_body = r_batch.json()
    assert batch_body["generation"] == gen_base
    assert batch_body["watchlist_generation"] == wl_gen_0 + 2
    batch_tr_id = batch_body["items"][0]["id"]

    # 4. Trigger patch & delete.
    r_patch = client.patch(
        f"/api/watchlist/triggers/{batch_tr_id}",
        headers=AGENT_HEADERS,
        json={"value": 99999.0},
    )
    assert r_patch.status_code == 200, r_patch.text
    r_del = client.delete(
        f"/api/watchlist/triggers/{batch_tr_id}",
        headers=AGENT_HEADERS,
    )
    assert r_del.status_code == 204, r_del.text

    # 5. Watchlist sync (move SYNB -> portfolio, add SYNC -> watch, prune SYNA) & time latency.
    t0 = time.perf_counter()
    r_sync = client.put(
        "/api/watchlist/sync",
        headers=AGENT_HEADERS,
        json={
            "portfolio": ["SYNB"],
            "plan": [],
            "watch": ["SYNC"],
            "prune": True,
            "prune_watch": True,
            "prune_buckets": ["portfolio", "plan", "watch"],
        },
    )
    t_sync_ms = (time.perf_counter() - t0) * 1000.0
    assert r_sync.status_code == 200, r_sync.text
    sync_body = r_sync.json()
    assert sync_body["generation"] == gen_base
    assert sync_body["watchlist_generation"] == wl_gen_0 + 5

    # Re-hit core + watchlist screens and time follow-up radar/valuation.
    r_mkt_2 = client.get("/api/screens/market")
    r_ps_2 = client.get("/api/screens/production-signals")
    t1 = time.perf_counter()
    r_rad_2 = client.get("/api/screens/radar")
    t_rad_ms = (time.perf_counter() - t1) * 1000.0
    t2 = time.perf_counter()
    r_val_2 = client.get("/api/screens/valuation")
    t_val_ms = (time.perf_counter() - t2) * 1000.0
    r_tr_list = client.get("/api/watchlist/triggers")
    assert all(r.status_code == 200 for r in (r_mkt_2, r_ps_2, r_rad_2, r_val_2, r_tr_list))

    # Core caches MUST be untouched: identical ETags, identical core object, ZERO rebuilds.
    assert r_mkt_2.headers["etag"] == mkt_etag_1
    assert r_ps_2.headers["etag"] == ps_etag_1
    assert counts["market"] == 0
    assert counts["pillars"] == 0
    assert counts["radar_core"] == 0

    # Per-symbol valuation cache MUST NOT rebuild unchanged SYNB (only newly-seen SYNC builds!).
    val_sym_counts: dict[str, int] = counts["val_sym"]  # type: ignore[assignment]
    assert val_sym_counts.get("SYNB", 0) == 0
    assert val_sym_counts.get("SYNC", 0) >= 1

    conn_ro = db.connect(db_file, readonly=True)
    try:
        hit_c2, core_obj_2 = memo.peek(conn_ro, core_key, session_day=day_bucket)
        assert hit_c2 is True
        assert core_obj_2 is core_obj_1
    finally:
        conn_ro.close()

    # Radar overlay & valuation accurately reflect new watchlist state; core verdict stays pure.
    rad_2 = r_rad_2.json()
    assert [it["symbol"] for it in rad_2["watchlist_overview"]] == ["SYNB"]
    assert [it["symbol"] for it in rad_2["watch_overview"]] == ["SYNC"]
    assert rad_2["daily_verdict"]["headline"] == core_headline_1
    assert rad_2["daily_verdict"]["drivers"] == core_drivers_1
    assert all("观察池触发" not in d for d in rad_2["daily_verdict"]["drivers"])
    assert rad_2["daily_verdict"]["watchlist_alert_count"] == len(rad_2["watchlist_alerts"])
    assert [r["symbol"] for r in r_val_2.json()["rows"]] == ["SYNB"]
    assert [it["id"] for it in r_tr_list.json()["items"]] == [tr_id]

    print(
        f"[v18-a1-bench] sync={t_sync_ms:.2f}ms radar_followup={t_rad_ms:.2f}ms "
        f"valuation_followup={t_val_ms:.2f}ms"
    )
