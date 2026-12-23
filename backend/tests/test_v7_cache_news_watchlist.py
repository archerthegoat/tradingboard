"""Comprehensive offline unit & integration tests for TradingBoard v7.0 Phase 1 (w1a):
1. Migration #27 (user_version=27) exact parity vs schema_latest.sql, frozen chains, & PIT triggers.
2. 100x Cache/Snapshot Engine (memo.py, screen_snapshots, dossier/simulations caching, tb warm,
   find_promotable_strategy_trial v1.2|v1.3 fix, and post-deploy warm in deploy-linux.sh).
3. Watchlist plan+portfolio sync, watchlist_triggers CRUD/lint, & `tb watchlist sync-tv` CLI.
4. GrokBot dual-lane news router (`screens/news.py`: POST/GET briefs, POST PIT metrics).
5. Flow Core Promotion (custom sector basket members in core `daily_flow_plan`).
"""

from __future__ import annotations

import argparse
import gzip
import json
import sqlite3
import stat
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import cli as tb_cli
from app import db
from app.actions import watchlist as watchlist_act
from app.actions.pipeline import datasets as pipeline_datasets
from app.cli import schemas as cli_schemas
from app.cli import warm as warm_cli
from app.cli import watchlist as wl_cli
from app.data import store
from app.deps import get_now
from app.domain import strategy_spec as sp
from app.domain import verify_core
from app.domain.bars import Bar
from app.main import app as main_app
from app.screens import memo
from app.screens import news as news_screen
from app.universe import BASKET_MEMBERS, CORE_INDEX_FLOW_ETFS, SECTOR_ETFS
from tests.test_v6_w4b_qualify_and_loop_b import _good_strategy_spec

REPO_ROOT = Path(__file__).resolve().parents[2]
DEPLOY_SCRIPT = REPO_ROOT / "scripts" / "deploy-linux.sh"
NOW = datetime(2026, 12, 17, 15, 30, tzinfo=UTC)  # 10:30 ET


def _seed_bars(conn: sqlite3.Connection, symbol: str, count: int = 40, kind: str = "etf") -> None:
    store.upsert_instrument(conn, symbol, kind, symbol)
    start = datetime(2026, 9, 1, tzinfo=UTC).date()
    bars: list[Bar] = []
    cur = start
    while len(bars) < count:
        if cur.weekday() < 5:
            px = 100.0 + len(bars) * 0.25
            bars.append(Bar(cur.isoformat(), px, px + 0.5, px - 0.5, px, 1_000_000.0))
        else:
            pass
        cur += timedelta(days=1)
    store.upsert_bars(conn, symbol, bars, "synthetic", NOW.isoformat(timespec="seconds"))


def _build_news_app(db_file: Path) -> FastAPI:
    mini = FastAPI()
    mini.include_router(news_screen.router)
    mini.include_router(watchlist_act.router)
    mini.dependency_overrides[get_now] = lambda: NOW
    return mini


@pytest.fixture
def isolated_env(tmp_path: Path, monkeypatch):
    db_file = tmp_path / "v7_w1a.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    monkeypatch.setenv("TB_AGENT_TOKEN", "agent-secret-v7")
    monkeypatch.delenv("TB_HUMAN_TOKEN", raising=False)
    monkeypatch.delenv("TB_WRITE_TOKEN", raising=False)
    db.reset_init_cache()
    memo.clear()
    main_app.dependency_overrides[get_now] = lambda: NOW
    db.init_db(db_file)
    yield db_file
    main_app.dependency_overrides.clear()
    memo.clear()
    db.reset_init_cache()


# ---------------------------------------------------------------------------
# 1. Migration #27 Exact Parity, Live Upgrade v26->v27 & NEWS_* PIT Triggers
# ---------------------------------------------------------------------------


def test_migration_27_exact_parity_upgrade_preservation_and_pit_triggers():
    # A. Exact structural parity: v0->v27 incremental migrations == fresh schema_latest.sql.
    c_mig = sqlite3.connect(":memory:")
    c_snap = sqlite3.connect(":memory:")
    try:
        c_mig.executescript(db.SCHEMA.read_text(encoding="utf-8"))
        for i, stmt in enumerate(db.MIGRATIONS, start=1):
            c_mig.executescript(stmt)
            c_mig.execute(f"PRAGMA user_version = {i}")
        c_snap.executescript(db.SCHEMA_LATEST.read_text(encoding="utf-8"))

        assert c_mig.execute("PRAGMA user_version").fetchone()[0] == 31
        assert c_snap.execute("PRAGMA user_version").fetchone()[0] == 31
        assert len(db.MIGRATIONS) == 31

        q = (
            "SELECT type, name, tbl_name, sql FROM sqlite_master "
            "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
        )
        assert c_mig.execute(q).fetchall() == c_snap.execute(q).fetchall()
    finally:
        c_mig.close()
        c_snap.close()

    # B. Live upgrade v26 -> v27 preserves watchlist rows, freshness rows, & idempotency.
    c_up = sqlite3.connect(":memory:")
    c_up.row_factory = sqlite3.Row
    try:
        c_up.executescript(db.SCHEMA.read_text(encoding="utf-8"))
        for i, stmt in enumerate(db.MIGRATIONS[:26], start=1):
            c_up.executescript(stmt)
            c_up.execute(f"PRAGMA user_version = {i}")
        assert c_up.execute("PRAGMA user_version").fetchone()[0] == 26

        store.upsert_instrument(c_up, "SPX", "index", "S&P 500")
        store.upsert_instrument(c_up, "NVDA", "stock", "NVIDIA")
        store.insert_watchlist(c_up, "SPX", "index", False, "2026-12-01T00:00:00Z")
        store.insert_watchlist(c_up, "NVDA", "watch", False, "2026-12-01T00:00:00Z")
        store.upsert_freshness(
            c_up,
            dataset_key="SPY",
            dataset_group="bars",
            source="yahoo",
            as_of="2026-12-16",
            sla_sessions=1,
            state="ok",
            last_error=None,
            updated_at="2026-12-16T22:00:00Z",
        )
        c_up.commit()

        db._ensure_schema(c_up, memory=True)
        db._ensure_schema(c_up, memory=True)
        assert c_up.execute("PRAGMA user_version").fetchone()[0] == 31
        assert c_up.execute("PRAGMA foreign_key_check").fetchall() == []

        wl_rows = [
            (r["symbol"], r["list"])
            for r in c_up.execute("SELECT symbol, list FROM watchlist ORDER BY rowid").fetchall()
        ]
        assert wl_rows == [("SPX", "index"), ("NVDA", "watch")]

        # Widened CHECK accepts 'plan' & 'portfolio' and rejects invalid list keys.
        store.upsert_instrument(c_up, "MSFT", "stock", "Microsoft")
        store.upsert_instrument(c_up, "AMD", "stock", "AMD")
        store.insert_watchlist(c_up, "MSFT", "portfolio", False, "2026-12-17T00:00:00Z")
        store.insert_watchlist(c_up, "AMD", "plan", False, "2026-12-17T00:00:00Z")
        with pytest.raises(sqlite3.IntegrityError):
            store.insert_watchlist(c_up, "BAD", "holding", False, "2026-12-17T00:00:00Z")

        # Widened dataset_freshness accepts 'news' group.
        store.upsert_freshness(
            c_up,
            dataset_key="NEWS_BRIEFS",
            dataset_group="news",
            source="grokbot",
            as_of="2026-12-17",
            sla_sessions=1,
            state="ok",
            last_error=None,
            updated_at="2026-12-17T05:00:00Z",
        )

        # C. PIT Anti-Revision Triggers on `series_points` for `NEWS_*` rows > 2 days old.
        old_day = c_up.execute("SELECT date('now', '-5 days')").fetchone()[0]
        today_day = c_up.execute("SELECT date('now')").fetchone()[0]
        store.upsert_series(
            c_up, "NEWS_RISK_COUNT", [(old_day, 3.0), (today_day, 5.0)], "grokbot", "t0"
        )
        store.upsert_series(c_up, "VIX", [(old_day, 15.0)], "cboe", "t0")
        store.upsert_series(c_up, "NEWSPAPER", [(old_day, 1.0)], "other", "t0")
        c_up.commit()

        # >2d NEWS_* UPDATE & DELETE MUST abort.
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            c_up.execute(
                "UPDATE series_points SET value = 99.0 WHERE series = ? AND date = ?",
                ("NEWS_RISK_COUNT", old_day),
            )
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            c_up.execute(
                "DELETE FROM series_points WHERE series = ? AND date = ?",
                ("NEWS_RISK_COUNT", old_day),
            )

        # Today's NEWS_* row and non-NEWS_* rows remain editable & deletable.
        c_up.execute(
            "UPDATE series_points SET value = 6.0 WHERE series = ? AND date = ?",
            ("NEWS_RISK_COUNT", today_day),
        )
        c_up.execute(
            "UPDATE series_points SET value = 16.0 WHERE series = ? AND date = ?",
            ("VIX", old_day),
        )
        c_up.execute(
            "UPDATE series_points SET value = 2.0 WHERE series = ? AND date = ?",
            ("NEWSPAPER", old_day),
        )
        c_up.commit()
    finally:
        c_up.close()


# ---------------------------------------------------------------------------
# 2. 100x Cache/Snapshot Engine, WAL Checkpoint Immunity & Pre-Gzipped Delivery
# ---------------------------------------------------------------------------


def test_memo_caps_pinning_wal_checkpoint_immunity_and_snapshot_persistence(
    isolated_env: Path, monkeypatch
):
    assert memo.MAX_ENTRIES == 512
    assert memo.MAX_BYTES == 256 * 1024 * 1024

    conn_rw = db.connect(isolated_env, readonly=False)
    conn_ro_1 = db.connect(isolated_env, readonly=True)
    conn_ro_2 = db.connect(isolated_env, readonly=True)
    try:
        # 1. WAL checkpoints (PASSIVE & TRUNCATE) do NOT invalidate RAM cache across conns.
        builds = 0

        def _build_market() -> dict[str, Any]:
            nonlocal builds
            builds += 1
            return {"screen": "market", "n": builds, "pad": "x" * 2048}

        e1 = memo.remember_entry(conn_ro_1, "market", _build_market)
        assert builds == 1
        assert e1.pinned is True
        assert e1.gzip_bytes and gzip.decompress(e1.gzip_bytes) == e1.json_bytes

        # Cross-connection hit with identical DB-global stamp.
        e2 = memo.remember_entry(conn_ro_2, "market", _build_market)
        assert e2 is e1 and builds == 1

        # Run PASSIVE and TRUNCATE WAL checkpoints; cache MUST stay hot!
        conn_rw.execute("PRAGMA wal_checkpoint(PASSIVE)")
        conn_rw.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        e3 = memo.remember_entry(conn_ro_1, "market", _build_market)
        assert e3 is e1 and builds == 1

        # 2. Persist snapshot -> clear RAM -> cached_response hits SQLite with 0 builds!
        saved = memo.save_persisted_snapshot(conn_rw, "market", e1)
        assert saved is True
        # Query-only connection gracefully refuses snapshot write.
        assert memo.save_persisted_snapshot(conn_ro_1, "market", e1) is False

        memo.clear()
        assert memo.stats() == (0, 0)

        class _FakeReq:
            def __init__(self, headers: dict[str, str]) -> None:
                self.headers = headers

        resp_gz = memo.cached_response(
            _FakeReq({"accept-encoding": "gzip, deflate"}),  # type: ignore[arg-type]
            conn_ro_1,
            "market",
            _build_market,
        )
        assert builds == 1  # Served directly from screen_snapshots without rebuilding!
        assert resp_gz.status_code == 200
        assert resp_gz.headers["content-encoding"] == "gzip"
        assert resp_gz.headers["vary"] == "Accept-Encoding"
        assert resp_gz.headers["cache-control"] == memo.SCREEN_CACHE_CONTROL
        assert json.loads(gzip.decompress(resp_gz.body))["screen"] == "market"

        # Identity client gets raw uncompressed JSON; matching ETag gets 304.
        resp_id = memo.cached_response(
            _FakeReq({"accept-encoding": "identity"}),  # type: ignore[arg-type]
            conn_ro_1,
            "market",
            _build_market,
        )
        assert "content-encoding" not in resp_id.headers
        assert json.loads(resp_id.body)["screen"] == "market"

        resp_304 = memo.cached_response(
            _FakeReq({"if-none-match": resp_gz.headers["etag"]}),  # type: ignore[arg-type]
            conn_ro_1,
            "market",
            _build_market,
        )
        assert resp_304.status_code == 304

        # Bumping generation invalidates both RAM and persisted snapshot.
        store.bump_generation(conn_rw)
        conn_rw.commit()
        resp_fresh = memo.cached_response(
            _FakeReq({"accept-encoding": "identity"}),  # type: ignore[arg-type]
            conn_ro_1,
            "market",
            _build_market,
        )
        assert builds == 2
        assert json.loads(resp_fresh.body)["n"] == 2

        # 3. Pinned core screens survive drilldown eviction flood.
        memo.clear()
        monkeypatch.setattr(memo, "MAX_ENTRIES", 4)
        memo.remember(conn_ro_1, "market", lambda: {"k": "market"})
        memo.remember(conn_ro_1, "screen_radar", lambda: {"k": "radar"})
        for idx in range(12):
            memo.remember(conn_ro_1, f"valuation:history:SYM{idx}", lambda i=idx: {"sym": i})
        count, _ = memo.stats()
        assert count == 4
        assert memo.peek(conn_ro_1, "market")[0] is True
        assert memo.peek(conn_ro_1, "screen_radar")[0] is True
        assert memo.peek(conn_ro_1, "valuation:history:SYM0")[0] is False
    finally:
        conn_ro_1.close()
        conn_ro_2.close()
        conn_rw.close()


def test_find_promotable_strategy_trial_accepts_v12_and_v13_when_protocol_none():
    conn = db.connect(":memory:")
    try:
        spec_obj = _good_strategy_spec(name="V13 Promotable Lookup")
        parsed = sp.parse_strategy_spec(spec_obj)
        spec_json = json.dumps(spec_obj, sort_keys=True)
        sh = parsed.spec_hash().lower()
        fam = "strategy:risk_adjusted:EQUITY_SPX"
        fp = "2" * 64
        eng_ver = sp.engine_version_for_spec(parsed)

        for idx, proto_ver in enumerate(("strategy-proto-v1.2", "strategy-proto-v1.3"), start=1):
            lin = store.compute_strategy_lineage_snapshot(
                conn,
                spec_json=spec_json,
                hypothesis_family=fam,
                spec_hash=sh,
                is_new_first_for_hash=True,
                protocol_version=proto_ver,
            )
            rep = {
                "engine_version": eng_ver,
                "protocol_version": proto_ver,
                "spec_hash": sh,
                "hypothesis_family": fam,
                "objective_enum": "risk_adjusted",
                "mode": "promote_check",
                "data_fingerprint": fp,
                "data_tier": "tradeable_etf",
                "survivorship_unverified": False,
                "dev_start": "2016-06-01",
                "dev_end": "2022-11-30",
                "oos_start": verify_core.FINAL_OOS_START,
                "oos_end": "2026-11-30",
                "n_sessions_dev": 1500,
                "n_sessions_oos": 800,
                "embargo_sessions": int(lin["embargo_sessions"]),
                "stat_obs_stage_a": 1.3,
                "p_family": 0.01,
                "fdr_m": 1,
                "fdr_threshold": 0.05,
                "verdict": "promotable",
                "dev_pass": True,
                "fdr_pass": True,
                "oos_pass": True,
                "oos_peek_count": 1,
                "evidence_grade": "dev_significant_oos_consistent",
            }
            store.insert_strategy_trial(
                conn,
                fields={
                    "created_at": f"2026-12-0{idx}T00:00:00+00:00",
                    "engine_version": eng_ver,
                    "protocol_version": proto_ver,
                    "spec_hash": sh,
                    "spec_json": spec_json,
                    "hypothesis_family": fam,
                    "objective_enum": "risk_adjusted",
                    "mode": "promote_check",
                    "actor": "human",
                    "actor_id": "tester",
                    "strategy_id": None,
                    "data_fingerprint": fp,
                    "data_tier": "tradeable_etf",
                    "survivorship_unverified": 0,
                    "dev_start": "2016-06-01",
                    "dev_end": "2022-11-30",
                    "oos_start": verify_core.FINAL_OOS_START,
                    "oos_end": "2026-11-30",
                    "n_sessions_dev": 1500,
                    "n_sessions_oos": 800,
                    "stat_obs": 1.3,
                    "p_value": 0.01,
                    "n_perm": 1000,
                    "perm_seed": "42",
                    "is_first_for_hash": 1,
                    "fdr_m": 1,
                    "fdr_threshold": 0.05,
                    "fdr_pass": 1,
                    "dev_pass": 1,
                    "oos_pass": 1,
                    "oos_peek_count": 1,
                    "verdict": "promotable",
                    "evidence_grade": "dev_significant_oos_consistent",
                    "lineage_json": verify_core.canonical_json(lin),
                    "python_version": "3.12",
                    "report_json": verify_core.canonical_json(rep),
                },
            )
            conn.commit()

        # Default `protocol_version=None` MUST match latest v1.3 trial!
        found_latest = store.find_promotable_strategy_trial(conn, spec_hash=sh)
        assert found_latest is not None
        assert found_latest["protocol_version"] == "strategy-proto-v1.3"
        # Explicit protocol filter still selects exact version.
        found_v12 = store.find_promotable_strategy_trial(
            conn, spec_hash=sh, protocol_version="strategy-proto-v1.2"
        )
        assert found_v12 is not None
        assert found_v12["protocol_version"] == "strategy-proto-v1.2"
    finally:
        conn.close()


def test_dossier_simulations_memo_cached_and_tb_warm_persists_snapshots(isolated_env: Path):
    conn = db.connect(isolated_env)
    _seed_bars(conn, "SPY", 60)
    _seed_bars(conn, "XLK", 60)
    conn.commit()
    conn.close()

    names = [name for name, _ in warm_cli.WARM_ENDPOINTS]
    paths = dict(warm_cli.WARM_ENDPOINTS)
    assert paths["macro_charts_max"] == "/api/screens/macro-charts?range=MAX"
    assert paths["dossiers"] == "/api/valuation/dossiers"
    assert paths["simulations"] == "/api/simulations"
    assert names[-1] == "status"

    with TestClient(main_app) as tc:
        # Dossiers & simulations GET endpoints carry memo ETag & SWR Cache-Control.
        r_dos = tc.get("/api/valuation/dossiers")
        assert r_dos.status_code == 200
        assert r_dos.headers["cache-control"] == memo.SCREEN_CACHE_CONTROL
        assert r_dos.headers.get("etag")
        r_dos_304 = tc.get(
            "/api/valuation/dossiers", headers={"If-None-Match": r_dos.headers["etag"]}
        )
        assert r_dos_304.status_code == 304

        r_sim = tc.get("/api/simulations")
        assert r_sim.status_code == 200
        assert r_sim.headers["cache-control"] == memo.SCREEN_CACHE_CONTROL
        assert r_sim.headers.get("etag")

        # Run `tb warm --persist-snapshots` and verify `screen_snapshots` populated.
        ns = argparse.Namespace(
            base="http://testserver", timeout=30.0, format="json", persist_snapshots=True
        )
        as_of, data, warnings, all_ok = warm_cli.run_warm(ns, client=tc)
        assert all_ok is True
        assert warnings == []
        assert as_of is not None
        assert len(data["screens"]) == len(warm_cli.WARM_ENDPOINTS)

        ro = db.connect(isolated_env, readonly=True)
        try:
            snap_count = ro.execute("SELECT COUNT(*) FROM screen_snapshots").fetchone()[0]
            assert snap_count >= 10
        finally:
            ro.close()

        # Simulate server restart by clearing RAM cache -> GET market hits persisted snapshot!
        memo.clear()
        r_mkt = tc.get("/api/screens/market", headers={"Accept-Encoding": "gzip"})
        assert r_mkt.status_code == 200
        assert r_mkt.headers.get("content-encoding") == "gzip"
        assert r_mkt.headers.get("cache-control") == memo.SCREEN_CACHE_CONTROL


def test_deploy_linux_runs_post_health_tb_warm_and_keeps_warm_failure_non_fatal(tmp_path: Path):
    def _run_case(uv_warm_rc: int) -> tuple[subprocess.CompletedProcess[str], list[str]]:
        case_dir = tmp_path / f"case_{uv_warm_rc}"
        repo = case_dir / "repo"
        (repo / "frontend").mkdir(parents=True)
        (repo / "backend").mkdir(parents=True)
        log_file = case_dir / "calls.log"
        stubs = case_dir / "bin"
        stubs.mkdir()

        def _mk(name: str, body: str) -> None:
            p = stubs / name
            p.write_text(body, encoding="utf-8")
            p.chmod(p.stat().st_mode | stat.S_IXUSR)

        _mk(
            "git",
            f"""#!/usr/bin/env bash
echo "git $*" >> "{log_file}"
case "$1" in
  status) printf '' ;;
  rev-parse)
    if [ "$2" = "--abbrev-ref" ]; then echo "main"; else echo "abc1234"; fi ;;
  *) exit 0 ;;
esac
""",
        )
        _mk(
            "systemctl",
            f"""#!/usr/bin/env bash
echo "systemctl $*" >> "{log_file}"
if [ "$1" = "is-active" ]; then echo "inactive"; exit 3; fi
exit 0
""",
        )
        _mk("make", f'#!/usr/bin/env bash\necho "make $*" >> "{log_file}"\nexit 0\n')
        _mk("npm", f'#!/usr/bin/env bash\necho "npm $*" >> "{log_file}"\nexit 0\n')
        _mk("curl", f'#!/usr/bin/env bash\necho "curl $*" >> "{log_file}"\nexit 0\n')
        _mk(
            "uv",
            f"""#!/usr/bin/env bash
echo "uv $*" >> "{log_file}"
if [[ "$*" == *"tb warm"* ]]; then
  exit {uv_warm_rc}
fi
exit 0
""",
        )
        env = {
            "PATH": f"{stubs}:/usr/bin:/bin",
            "HOME": str(case_dir),
            "TB_REPO_ROOT": str(repo),
            "TB_GIT_BIN": str(stubs / "git"),
            "TB_SYSTEMCTL_BIN": str(stubs / "systemctl"),
            "TB_MAKE_BIN": str(stubs / "make"),
            "TB_NPM_BIN": str(stubs / "npm"),
            "TB_CURL_BIN": str(stubs / "curl"),
            "TB_UV_BIN": str(stubs / "uv"),
            "TB_USE_SUDO": "0",
            "TB_HEALTH_RETRIES": "2",
            "TB_HEALTH_SLEEP": "0",
            "TB_REFRESH_WAIT_SECONDS": "0",
            "TB_REFRESH_POLL_SECONDS": "1",
        }
        res = subprocess.run(
            ["/bin/bash", str(DEPLOY_SCRIPT)], env=env, capture_output=True, text=True
        )
        return res, log_file.read_text(encoding="utf-8").splitlines()

    ok_res, ok_calls = _run_case(0)
    assert ok_res.returncode == 0, ok_res.stderr
    assert "DEPLOY PASS" in ok_res.stdout
    idx_curl = next(i for i, c in enumerate(ok_calls) if c.startswith("curl "))
    idx_warm = next(i for i, c in enumerate(ok_calls) if "tb warm" in c)
    assert idx_curl < idx_warm
    assert "--persist-snapshots" in ok_calls[idx_warm]

    warn_res, _ = _run_case(1)
    assert warn_res.returncode == 0, warn_res.stderr
    assert "DEPLOY PASS" in warn_res.stdout
    assert "non-fatal" in warn_res.stderr


# ---------------------------------------------------------------------------
# 3. Watchlist `plan + portfolio` Sync, Triggers, & `tb watchlist sync-tv` CLI
# ---------------------------------------------------------------------------


def test_watchlist_stocks_fallback_sync_precedence_triggers_and_cli(
    isolated_env: Path, tmp_path: Path, capsys
):
    conn = db.connect(isolated_env)
    watchlist_act.ensure_fixed(conn, NOW)
    store.upsert_instrument(conn, "AAPL", "stock", "Apple")
    store.insert_watchlist(conn, "AAPL", "watch", False, NOW.isoformat(timespec="seconds"))
    conn.commit()

    # Strict v11 default (`allow_watch_fallback=False`) NEVER silently dumps `'watch'`;
    # explicit `allow_watch_fallback=True` or `lists=("watch",)` preserves legacy fallback.
    assert store.watchlist_stocks(conn) == []
    assert store.watchlist_stocks(conn, allow_watch_fallback=True) == ["AAPL"]
    assert store.watchlist_stocks(conn, lists=("watch",)) == ["AAPL"]
    assert store.watchlist_stocks(conn, lists=("portfolio",)) == []
    conn.close()

    headers = {"X-TB-Agent-Token": "agent-secret-v7"}
    with TestClient(main_app) as client:
        # Reject missing auth token on PUT /api/watchlist/sync.
        unauth = client.put("/api/watchlist/sync", json={"plan": ["NVDA"], "portfolio": ["MSFT"]})
        assert unauth.status_code == 401

        # Reject forbidden holding/shares/cost extra keys (`extra='forbid'`).
        for bad_key in ("holdings", "shares", "cost_basis"):
            bad = client.put(
                "/api/watchlist/sync",
                headers=headers,
                json={"plan": ["NVDA"], "portfolio": ["MSFT"], bad_key: 100},
            )
            assert bad.status_code == 422

        # Enforce `portfolio > plan` precedence (NVDA appears in both -> portfolio only, 0 dupes).
        r_sync = client.put(
            "/api/watchlist/sync",
            headers=headers,
            json={
                "plan": ["NVDA", "AMD", "amd"],
                "portfolio": ["MSFT", "NVDA"],
                "prune": False,
            },
        )
        assert r_sync.status_code == 200
        body = r_sync.json()
        assert body["portfolio"] == ["MSFT", "NVDA"]
        assert body["plan"] == ["AMD"]
        assert set(body["added"]) == {"MSFT", "NVDA", "AMD"}
        assert body["pruned"] == []

        # Once `plan`/`portfolio` is non-empty, default `watchlist_stocks` skips `'watch'`.
        ro = db.connect(isolated_env, readonly=True)
        try:
            assert store.watchlist_stocks(ro) == ["MSFT", "NVDA", "AMD"]
            assert store.watchlist_stocks(ro, lists=("watch",)) == ["AAPL"]
        finally:
            ro.close()

        # Prune removes legacy `'watch'` / removed symbols, NEVER `'index'` rows.
        r_prune = client.put(
            "/api/watchlist/sync",
            headers=headers,
            json={"plan": ["AMD"], "portfolio": ["MSFT"], "prune": True},
        )
        assert r_prune.status_code == 200
        assert set(r_prune.json()["pruned"]) == {"AAPL", "NVDA"}
        ro2 = db.connect(isolated_env, readonly=True)
        try:
            idx_row = store.watchlist_entry(ro2, "SPX")
            assert idx_row is not None and idx_row["list"] == "index"
        finally:
            ro2.close()

        # Watchlist triggers CRUD + privacy lint.
        r_unauth_tr = client.post(
            "/api/watchlist/triggers",
            json={"symbol": "MSFT", "metric": "price", "op": "lt", "value": 380.0},
        )
        assert r_unauth_tr.status_code == 401

        bad_local = f"check /{'Users'}/alice/notes.md"
        for bad_note in ("我的持仓成本价 300", "建议加仓买入", bad_local):
            r_bad_note = client.post(
                "/api/watchlist/triggers",
                headers=headers,
                json={
                    "symbol": "MSFT",
                    "metric": "price",
                    "op": "lt",
                    "value": 380.0,
                    "note": bad_note,
                },
            )
            assert r_bad_note.status_code == 422

        r_tr = client.post(
            "/api/watchlist/triggers",
            headers=headers,
            json={
                "symbol": "msft",
                "metric": "pe_pct_5y",
                "op": "le",
                "value": 30.0,
                "note": "5年估值分位回落至30%以下复核",
            },
        )
        assert r_tr.status_code == 201
        tr_item = r_tr.json()
        assert tr_item["symbol"] == "MSFT"
        assert tr_item["active"] is True
        tr_id = tr_item["id"]

        r_tr_list = client.get("/api/watchlist/triggers", params={"symbol": "MSFT"})
        assert r_tr_list.status_code == 200
        assert r_tr_list.headers["cache-control"] == memo.SCREEN_CACHE_CONTROL
        assert [it["id"] for it in r_tr_list.json()["items"]] == [tr_id]

        r_del = client.delete(f"/api/watchlist/triggers/{tr_id}", headers=headers)
        assert r_del.status_code == 204
        assert client.delete(f"/api/watchlist/triggers/{tr_id}", headers=headers).status_code == 404

    # CLI `tb watchlist sync-tv` parsing & execution against --db + schema validation.
    plan_txt = tmp_path / "plan.txt"
    port_txt = tmp_path / "portfolio.txt"
    plan_txt.write_text(
        "###AI INFRA\nNASDAQ:NVDA,NASDAQ:AVGO\n###CORE\nNYSE:BRK.B,NASDAQ:MSFT\n",
        encoding="utf-8",
    )
    port_txt.write_text("###PORTFOLIO\nNASDAQ:MSFT,NASDAQ:META\n", encoding="utf-8")

    assert wl_cli.parse_tradingview_file(plan_txt) == ["NVDA", "AVGO", "BRK.B", "MSFT"]
    assert wl_cli.parse_tradingview_file(port_txt) == ["MSFT", "META"]

    rc_dry = tb_cli.main(
        [
            "watchlist",
            "sync-tv",
            "--db",
            str(isolated_env),
            "--plan",
            str(plan_txt),
            "--portfolio",
            str(port_txt),
            "--dry-run",
        ],
        now=NOW,
    )
    assert rc_dry == 0
    dry_out = json.loads(capsys.readouterr().out)
    assert dry_out["command"] == "watchlist sync-tv"
    assert dry_out["dry_run"] is True
    assert dry_out["data"]["portfolio"] == ["MSFT", "META"]
    assert dry_out["data"]["plan"] == ["NVDA", "AVGO", "BRK.B"]

    rc_live = tb_cli.main(
        [
            "watchlist",
            "sync-tv",
            "--db",
            str(isolated_env),
            "--plan",
            str(plan_txt),
            "--portfolio",
            str(port_txt),
            "--prune",
        ],
        now=NOW,
    )
    assert rc_live == 0
    live_out = json.loads(capsys.readouterr().out)
    assert live_out["schema_version"] == "tb.watchlist.sync_tv/1"
    assert live_out["data"]["portfolio"] == ["MSFT", "META"]
    assert live_out["data"]["plan"] == ["NVDA", "AVGO", "BRK.B"]
    assert "AMD" in live_out["data"]["pruned"]

    # Schema doc resolves cleanly offline.
    schema_doc = cli_schemas.build_command_schema("watchlist sync-tv")
    assert schema_doc["x-schema-version"] == "tb.watchlist.sync_tv/1"


# ---------------------------------------------------------------------------
# 4. GrokBot Dual-Lane News Router (`screens/news.py`)
# ---------------------------------------------------------------------------


def test_grokbot_news_briefs_and_pit_metrics_router(isolated_env: Path):
    mini = _build_news_app(isolated_env)
    headers = {"X-TB-Agent-Token": "agent-secret-v7"}

    with TestClient(mini) as client:
        # Unauthenticated POST rejected.
        unauth = client.post(
            "/api/news/briefs",
            json={
                "briefs": [
                    {
                        "scope": "macro",
                        "catalyst_type": "policy",
                        "sentiment": -1,
                        "importance": 3,
                        "title": "Fed signals higher for longer",
                        "summary": "Minutes show sticky core services inflation.",
                        "source_name": "GrokBot",
                        "published_at": "2026-12-17T10:00:00Z",
                    }
                ]
            },
        )
        assert unauth.status_code == 401

        # Reject non-https URL, oversize title/summary, position/prompt words, and local paths.
        bad_cases: list[dict[str, Any]] = [
            {"source_url": "http://example.com/news"},
            {"source_url": "javascript:alert(1)"},
            {"title": "A" * 201},
            {"summary": "B" * 601},
            {"summary": "当前持仓比例偏高需要减仓"},
            {"title": f"leaked /{'home'}/user/file"},
            {"summary": "建议买入该股票"},
        ]
        for overrides in bad_cases:
            base_item: dict[str, Any] = {
                "scope": "macro",
                "pillar": "rates",
                "catalyst_type": "policy",
                "sentiment": 0,
                "importance": 2,
                "title": "Valid headline",
                "summary": "Valid objective summary.",
                "source_name": "GrokBot",
                "source_url": "https://example.com/ok",
                "published_at": "2026-12-17T10:00:00Z",
            }
            base_item.update(overrides)
            r_bad = client.post("/api/news/briefs", headers=headers, json={"briefs": [base_item]})
            assert r_bad.status_code == 422, (
                f"Expected 422 for {overrides!r}, got {r_bad.status_code}"
            )

        # Seed an already-expired brief row to verify automatic pruning during ingest.
        conn_seed = db.connect(isolated_env)
        store.upsert_news_briefs(
            conn_seed,
            [
                {
                    "dedup_hash": "e" * 64,
                    "scope": "macro",
                    "symbol": None,
                    "pillar": "cross",
                    "catalyst_type": "macro",
                    "sentiment": 0,
                    "importance": 1,
                    "title": "Expired item",
                    "summary": "Old summary",
                    "tags_json": "[]",
                    "source_name": "GrokBot",
                    "source_url": None,
                    "published_at": "2026-01-01T00:00:00Z",
                    "ingested_at": "2026-01-01T00:00:00Z",
                    "expires_at": "2026-04-01T00:00:00Z",
                }
            ],
        )
        conn_seed.commit()
        conn_seed.close()

        # Ingest valid batch with HTML tags & zero-width chars -> sanitized cleanly, expired pruned.
        payload = {
            "briefs": [
                {
                    "scope": "macro",
                    "pillar": "rates",
                    "catalyst_type": "policy",
                    "sentiment": -1,
                    "importance": 3,
                    "title": "<b>FOMC</b>\u200b maintains restrictive dot plot",
                    "summary": "<script>alert(1)</script>Median 2027 dot shifted up 25bp.",
                    "tags": ["fomc", "rates", "FOMC"],
                    "source_name": "GrokBot",
                    "source_url": "https://federalreserve.gov/release",
                    "published_at": "2026-12-17T12:00:00Z",
                },
                {
                    "scope": "ticker",
                    "symbol": "nvda",
                    "pillar": "trend",
                    "catalyst_type": "earnings",
                    "sentiment": 1,
                    "importance": 2,
                    "title": "NVDA datacenter backlog expands",
                    "summary": "Supply chain checks indicate strong rack shipments.",
                    "tags": ["ai", "semis"],
                    "source_name": "GrokBot",
                    "source_url": "https://example.com/nvda",
                    "published_at": "2026-12-16T20:00:00Z",
                },
            ]
        }
        r1 = client.post("/api/news/briefs", headers=headers, json=payload)
        assert r1.status_code == 200
        d1 = r1.json()
        assert d1["inserted"] == 2
        assert d1["updated"] == 0
        assert d1["pruned"] == 1

        # Re-posting identical batch is 100% idempotent (0 inserted, 2 updated).
        r2 = client.post("/api/news/briefs", headers=headers, json=payload)
        assert r2.status_code == 200
        assert r2.json()["inserted"] == 0
        assert r2.json()["updated"] == 2

        # GET /api/news/briefs filtering + memo caching + sanitization check.
        g_all = client.get("/api/news/briefs", params={"hours": 72})
        assert g_all.status_code == 200
        assert g_all.headers["cache-control"] == memo.SCREEN_CACHE_CONTROL
        assert g_all.headers.get("etag")
        items = g_all.json()["items"]
        assert len(items) == 2
        assert "<" not in items[0]["title"] and "\u200b" not in items[0]["title"]
        assert "<script>" not in items[0]["summary"]
        assert items[0]["tags"] == ["fomc", "rates"]

        g_macro = client.get(
            "/api/news/briefs", params={"scope": "macro", "pillar": "rates", "min_importance": 3}
        )
        assert g_macro.json()["count"] == 1
        assert g_macro.json()["items"][0]["scope"] == "macro"

        g_nvda = client.get("/api/news/briefs", params={"symbol": "NVDA"})
        assert g_nvda.json()["count"] == 1
        assert g_nvda.json()["items"][0]["symbol"] == "NVDA"

        # Lane 2: POST /api/news/metrics (enforces NEWS_ prefix and blocks >2d backfill).
        r_bad_prefix = client.post(
            "/api/news/metrics",
            headers=headers,
            json={"metrics": [{"series": "VIX_FAKE", "obs_date": "2026-12-17", "value": 20.0}]},
        )
        assert r_bad_prefix.status_code == 422

        r_backfill = client.post(
            "/api/news/metrics",
            headers=headers,
            json={
                "metrics": [{"series": "NEWS_RISK_SPIKE", "obs_date": "2026-12-14", "value": 4.0}]
            },
        )
        assert r_backfill.status_code == 422
        assert "today_ny - 2d" in r_backfill.json()["detail"]

        r_ok_m = client.post(
            "/api/news/metrics",
            headers=headers,
            json={
                "metrics": [
                    {"series": "NEWS_MACRO_RISK_CNT", "obs_date": "2026-12-17", "value": 3.0},
                    {"series": "NEWS_MACRO_RISK_CNT", "obs_date": "2026-12-16", "value": 2.0},
                    {"series": "NEWS_MACRO_RISK_CNT", "obs_date": "2026-12-15", "value": 1.0},
                ]
            },
        )
        assert r_ok_m.status_code == 200
        assert r_ok_m.json()["written"] == 3
        assert r_ok_m.json()["series"] == ["NEWS_MACRO_RISK_CNT"]

        ro = db.connect(isolated_env, readonly=True)
        try:
            pts = store.get_series(ro, "NEWS_MACRO_RISK_CNT")
            assert pts == [
                ("2026-12-15", 1.0),
                ("2026-12-16", 2.0),
                ("2026-12-17", 3.0),
            ]
            fresh = store.list_freshness(ro)
            assert fresh["NEWS_MACRO_RISK_CNT"]["dataset_group"] == "news"
            assert fresh["NEWS_BRIEFS"]["dataset_group"] == "news"
        finally:
            ro.close()


def test_news_metrics_backfill_window_aligns_with_2d_immutability_trigger(isolated_env: Path):
    """Verify `-2d` posts and idempotent re-posts pass Migration #27 triggers while `-3d` -> 422."""
    assert news_screen.MAX_METRIC_BACKFILL_DAYS == 2
    # Anchor at 15:30 UTC on current UTC date so today_ny == today_utc == SQLite date('now').
    today_utc = datetime.now(UTC).date()
    live_now = datetime(today_utc.year, today_utc.month, today_utc.day, 15, 30, tzinfo=UTC)
    d_minus_2 = (today_utc - timedelta(days=2)).isoformat()
    d_minus_3 = (today_utc - timedelta(days=3)).isoformat()

    mini = FastAPI()
    mini.include_router(news_screen.router)
    mini.dependency_overrides[get_now] = lambda: live_now
    headers = {"X-TB-Agent-Token": "agent-secret-v7"}

    with TestClient(mini) as client:
        r_old = client.post(
            "/api/news/metrics",
            headers=headers,
            json={"metrics": [{"series": "NEWS_PIT_ALIGN", "obs_date": d_minus_3, "value": 1.0}]},
        )
        assert r_old.status_code == 422
        assert "today_ny - 2d" in r_old.json()["detail"]

        r_first = client.post(
            "/api/news/metrics",
            headers=headers,
            json={"metrics": [{"series": "NEWS_PIT_ALIGN", "obs_date": d_minus_2, "value": 4.0}]},
        )
        assert r_first.status_code == 200
        assert r_first.json()["written"] == 1

        # Idempotent re-post of -2d updates cleanly without hitting Migration #27 trigger!
        r_repost = client.post(
            "/api/news/metrics",
            headers=headers,
            json={"metrics": [{"series": "NEWS_PIT_ALIGN", "obs_date": d_minus_2, "value": 5.5}]},
        )
        assert r_repost.status_code == 200
        assert r_repost.json()["written"] == 1

        ro = db.connect(isolated_env, readonly=True)
        try:
            assert store.get_series(ro, "NEWS_PIT_ALIGN") == [(d_minus_2, 5.5)]
        finally:
            ro.close()


# ---------------------------------------------------------------------------
# 5. Flow Core Promotion (`actions/pipeline/datasets.py`)
# ---------------------------------------------------------------------------


def test_daily_flow_plan_promotes_all_us_custom_basket_members_into_core(isolated_env: Path):
    conn = db.connect(isolated_env)
    try:
        watchlist_act.ensure_fixed(conn, NOW)
        ordered, tail = pipeline_datasets.daily_flow_plan(conn, max_symbols=250, ssga_top_n=10)
        ordered_set = set(ordered)

        us_basket_members = {
            m for members in BASKET_MEMBERS.values() for m in members if m != "SKHY"
        }
        assert len(us_basket_members) == 83
        # Every US custom sector basket member MUST be in Core (never in tail, never dropped!).
        assert us_basket_members <= ordered_set
        assert (us_basket_members & tail) == set()
        assert "SKHY" not in ordered_set
        for core_etf in (*CORE_INDEX_FLOW_ETFS, *SECTOR_ETFS):
            if core_etf not in BASKET_MEMBERS:
                assert core_etf in ordered_set and core_etf not in tail
            else:
                pass

        # Even with a tight max_symbols cap, custom basket members remain protected in Core!
        tight_ordered, tight_tail = pipeline_datasets.daily_flow_plan(
            conn, max_symbols=20, ssga_top_n=10
        )
        assert us_basket_members <= set(tight_ordered)
        assert tight_tail == frozenset()
    finally:
        conn.close()


def test_news_briefs_v9_provenance_read_and_write(isolated_env: Path) -> None:
    """v9: optional provenance in POST/GET /api/news/briefs with zero DB migration."""
    mini = _build_news_app(isolated_env)
    headers = {"X-TB-Agent-Token": "agent-secret-v7"}

    with TestClient(mini) as client:
        r_post = client.post(
            "/api/news/briefs",
            headers=headers,
            json={
                "briefs": [
                    {
                        "scope": "macro",
                        "pillar": "rates",
                        "catalyst_type": "policy",
                        "sentiment": 0,
                        "importance": 3,
                        "title": "FOMC holds policy rate steady",
                        "summary": "Official statement keeps target range unchanged.",
                        "source_name": "Federal Reserve",
                        "published_at": "2026-12-18T10:00:00Z",
                    },
                    {
                        "scope": "sector",
                        "symbol": "XLK",
                        "catalyst_type": "sector",
                        "sentiment": -1,
                        "importance": 2,
                        "title": "AI capex rotation chatter intensifies",
                        "summary": "Market desks debate cloud capex pacing.",
                        "source_name": "GrokBot",
                        "published_at": "2026-12-18T09:00:00Z",
                    },
                    {
                        "scope": "macro",
                        "pillar": "credit",
                        "catalyst_type": "macro",
                        "sentiment": -1,
                        "importance": 2,
                        "title": "Credit desk notes wider IG spreads",
                        "summary": "Desk commentary attributes move to issuance.",
                        "source_name": "GrokBot",
                        "published_at": "2026-12-18T08:00:00Z",
                        "provenance": "attribution_hypothesis",
                    },
                ]
            },
        )
        assert r_post.status_code == 200, r_post.text
        post_body = r_post.json()
        assert post_body["provenances"] == [
            "fact",
            "attribution_hypothesis",
            "attribution_hypothesis",
        ]

        r_get = client.get("/api/news/briefs?hours=72")
        assert r_get.status_code == 200, r_get.text
        items_by_title = {it["title"]: it for it in r_get.json()["items"]}
        assert items_by_title["FOMC holds policy rate steady"]["provenance"] == "fact"
        assert (
            items_by_title["AI capex rotation chatter intensifies"]["provenance"]
            == "attribution_hypothesis"
        )
        assert items_by_title["Credit desk notes wider IG spreads"]["provenance"] == "mixed"
