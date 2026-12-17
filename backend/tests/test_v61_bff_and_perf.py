"""v6.1 Wave 2 Integration tests: War-Room BFFs, 0-peek OOS isolation, Valuation River prices,
memo caching, and sectors cold-start single-scan exact parity.

Covers:
1. `GET /api/screens/radar` (market_summary 4 pillars + anchors, active_events 1Y price series &
   trigger_dates, promoted_strategies target_exposure/1 + 90d recent_signal_trace, backlog_counts,
   `memo` cache hit + `memo.clear()` invalidation).
2. Strict 0-peek OOS isolation on `/api/screens/radar` & `build_event_recent_series`:
   - Unpromoted draft strategies & tampered/unverified `status='promoted'` strategies are excluded
     and emit zero OOS signal trace (`_build_recent_signal_trace(..., promoted_verified=False)`).
   - Unpromoted draft events are excluded from `active_events`, and `build_event_recent_series`
     strictly clamps all dates to `< verify_core.FINAL_OOS_START` (`2022-12-01`).
3. `GET /api/screens/search-index`: compact gzipped payload (`< 25 KB` with 500+ SPX universe),
   full stocks/etfs/strategies/events coverage, `memo` caching + invalidation.
4. `ValuationMultipleHistoryResponse.prices`: 1:1 alignment with `dates`, exact closes on valid
   sessions, `None` when missing, point-in-time `as_of` clamping.
5. `valuation.read_valuation_facts`: `memo` caching & invalidation via `memo.clear()` and
   `memo.invalidate(conn, "valuation")`.
6. `sectors.read_screen` cold-start optimization: `<= 1` `financial_facts` SQL query on cold
   `_TIER_CACHE` miss + bit-exact output parity vs unoptimized baseline (`include_cost_gp=True,
   include_da=True` and `build_screen_baskets(..., preloaded_facts=None)`).
"""

from __future__ import annotations

import gzip
import json
import sqlite3
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.data import baskets as data_baskets
from app.data import store
from app.db import connect
from app.deps import get_now, get_read_conn
from app.domain import constituent_tier as ct
from app.domain import edgar_facts as ef
from app.domain import events as ev
from app.domain import screener as scr
from app.domain import strategy_spec as sp
from app.domain import strategy_validation as sv
from app.domain import verify_core
from app.domain.bars import Bar
from app.main import app
from app.screens import memo
from app.screens import radar as radar_screen
from app.screens import sectors as sectors_screen
from app.screens import valuation as valuation_screen
from app.screens._strategies_bundle import load_strategy_market_bundle
from app.universe import BASKET_MEMBERS
from tests.test_strategies_api_cli import _insert_synthetic_promotable_trial
from tests.test_v5_d4_dossier_grounding import _seed_stock_fundamentals_8q
from tests.test_v6_w4b_qualify_and_loop_b import _good_strategy_spec, _seed_rich_dev_db

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)


def _seed_daily_bars(
    conn: sqlite3.Connection,
    symbol: str,
    *,
    n_days: int = 300,
    start_price: float = 100.0,
    daily_step: float = 0.1,
    kind: str = "stock",
    end_day: date = date(2026, 12, 15),
) -> list[Bar]:
    """Deterministic weekday synthetic bars ending on or before `end_day`."""
    days: list[date] = []
    cur = end_day
    while len(days) < n_days:
        if cur.weekday() < 5:
            days.append(cur)
        else:
            pass
        cur -= timedelta(days=1)
    days.reverse()
    bars: list[Bar] = []
    for idx, d in enumerate(days):
        close = round(start_price + idx * daily_step, 4)
        bars.append(
            Bar(
                date=d.isoformat(),
                open=round(close * 0.998, 4),
                high=round(close * 1.005, 4),
                low=round(close * 0.995, 4),
                close=close,
                volume=2_000_000.0,
            )
        )
    stamp = NOW.isoformat(timespec="seconds")
    store.upsert_instrument(conn, symbol, kind, symbol)
    store.upsert_bars(conn, symbol, bars, "synthetic", stamp)
    return bars


def _make_client(conn: sqlite3.Connection) -> TestClient:
    app.dependency_overrides[get_read_conn] = lambda: conn
    app.dependency_overrides[get_now] = lambda: NOW
    return TestClient(app)


def _clear_overrides() -> None:
    app.dependency_overrides.clear()


def _seed_promoted_strategy_with_verified_trial(
    conn: sqlite3.Connection,
    *,
    key: str = "v61_promoted_spy",
) -> tuple[int, str]:
    """Insert a strategy + genuine chain-valid verified OOS trial so `promoted_verified=True`."""
    spec_dict = _good_strategy_spec()
    spec_dict["name"] = "标普趋势防守 v61"
    spec = sp.parse_strategy_spec(spec_dict)
    spec_hash = spec.spec_hash()
    bundle, _, _ = load_strategy_market_bundle(conn, spec)
    fp = sv.compute_strategy_data_fingerprint(
        spec,
        bundle,
        oos_start=verify_core.FINAL_OOS_START,
    )
    t_explore = (NOW - timedelta(minutes=2)).isoformat(timespec="seconds")
    t_promote = (NOW - timedelta(minutes=1)).isoformat(timespec="seconds")
    now_iso = NOW.isoformat(timespec="seconds")
    def_json = json.dumps(spec_dict, sort_keys=True)
    row = store.create_strategy_version(
        conn,
        key=key,
        spec_hash=spec_hash,
        definition_json=def_json,
        created_at=t_explore,
        status="draft",
    )
    sid = int(row["id"])
    _insert_synthetic_promotable_trial(
        conn,
        spec=spec,
        strategy_id=sid,
        data_fp=fp,
        created_at_explore=t_explore,
        created_at_promote=t_promote,
        oos_end="2024-11-01",
    )
    store.update_strategy_status(conn, sid, "promoted", now_iso)
    conn.commit()
    return sid, spec_hash


def _seed_events_published_and_draft(conn: sqlite3.Connection) -> tuple[int, int]:
    """Seed one published event (triggers in Dev + OOS) and one draft unpromoted event."""
    now_iso = NOW.isoformat(timespec="seconds")
    pub_def = {
        "key": "v61_pub_vix_spike",
        "name": "波动率抬升预警",
        "rationale": "VIX 高位压力测试事件",
        "category": "volatility_tail",
        "target_symbol": "SPX",
        "conditions": [{"kind": "value", "reading": "VIX", "op": "gt", "threshold": 30.0}],
        "gate": {
            "metric": "return",
            "direction": "worse",
            "primary_horizon": 63,
            "min_samples": 100,
            "min_spread_pp": 1.5,
        },
        "prompt_active": "波动率抬升区间",
        "prompt_inactive": "波动率平稳区间",
        "invalidation_conditions": ["样本不足"],
    }
    draft_def = {
        "key": "v61_draft_vix_spike",
        "name": "草稿事件严禁泄露OOS",
        "rationale": "草稿事件测试 OOS 截断",
        "category": "volatility_tail",
        "target_symbol": "SPX",
        "conditions": [{"kind": "value", "reading": "VIX", "op": "gt", "threshold": 28.0}],
        "gate": {
            "metric": "return",
            "direction": "worse",
            "primary_horizon": 63,
            "min_samples": 100,
            "min_spread_pp": 1.5,
        },
        "prompt_active": "草稿激活",
        "prompt_inactive": "草稿平稳",
        "invalidation_conditions": ["样本不足"],
    }
    pub_row = store.insert_event_version(
        conn,
        key="v61_pub_vix_spike",
        definition_json=json.dumps(pub_def, sort_keys=True),
        updated_at=now_iso,
    )
    pub_id = int(pub_row["id"])
    pub_spec = ev.spec_from_dict(pub_def)
    pub_hash = ev.compute_spec_hash(pub_spec, referenced_events={})
    t_ev_exp = (NOW - timedelta(minutes=6)).isoformat(timespec="seconds")
    t_ev_prom = (NOW - timedelta(minutes=5)).isoformat(timespec="seconds")
    store.insert_event_trial(
        conn,
        fields={
            "created_at": t_ev_exp,
            "events_version": ev.EVENTS_VERSION,
            "spec_hash": pub_hash,
            "spec_json": json.dumps(pub_def, sort_keys=True),
            "hypothesis_family": "v61_vol_fam",
            "mode": "explore",
            "actor": "human",
            "actor_id": None,
            "event_id": pub_id,
            "data_fingerprint": "fp_v61_pub",
            "dev_start": "2016-06-01",
            "dev_end": "2022-11-30",
            "oos_start": verify_core.FINAL_OOS_START,
            "oos_end": None,
            "primary_horizon": 63,
            "direction": -1,
            "n_episodes_dev": 10,
            "n_episodes_oos": None,
            "stat_obs": -2.4,
            "p_value": 0.01,
            "n_perm": 5000,
            "perm_seed": "b" * 64,
            "is_first_for_hash": 1,
            "fdr_m": None,
            "fdr_threshold": None,
            "fdr_pass": None,
            "dev_pass": 1,
            "oos_pass": None,
            "oos_peek_count": 0,
            "verdict": "pass_dev",
            "report_json": json.dumps(
                {
                    "verdict": "pass_dev",
                    "spec_hash": pub_hash,
                    "mode": "explore",
                    "hypothesis_family": "v61_vol_fam",
                }
            ),
        },
    )
    store.insert_event_trial(
        conn,
        fields={
            "created_at": t_ev_prom,
            "events_version": ev.EVENTS_VERSION,
            "spec_hash": pub_hash,
            "spec_json": json.dumps(pub_def, sort_keys=True),
            "hypothesis_family": "v61_vol_fam",
            "mode": "promote_check",
            "actor": "human",
            "actor_id": None,
            "event_id": pub_id,
            "data_fingerprint": "fp_v61_pub",
            "dev_start": "2016-06-01",
            "dev_end": "2022-11-30",
            "oos_start": verify_core.FINAL_OOS_START,
            "oos_end": "2024-11-01",
            "primary_horizon": 63,
            "direction": -1,
            "n_episodes_dev": 10,
            "n_episodes_oos": 4,
            "stat_obs": -2.4,
            "p_value": 0.01,
            "n_perm": 5000,
            "perm_seed": "b" * 64,
            "is_first_for_hash": 0,
            "fdr_m": 1,
            "fdr_threshold": verify_core.FDR_ALPHA,
            "fdr_pass": 1,
            "dev_pass": 1,
            "oos_pass": 1,
            "oos_peek_count": 1,
            "verdict": "promotable",
            "report_json": json.dumps(
                {
                    "verdict": "promotable",
                    "spec_hash": pub_hash,
                    "mode": "promote_check",
                    "hypothesis_family": "v61_vol_fam",
                }
            ),
        },
    )
    conn.execute("UPDATE events SET status = 'published' WHERE id = ?", (pub_id,))
    draft_row = store.insert_event_version(
        conn,
        key="v61_draft_vix_spike",
        definition_json=json.dumps(draft_def, sort_keys=True),
        updated_at=now_iso,
    )
    draft_id = int(draft_row["id"])
    conn.commit()
    return pub_id, draft_id


def _seed_macro_extras(conn: sqlite3.Connection) -> None:
    """Seed HY_OAS, US10Y, and watchlist metadata so radar & search-index have rich market data."""
    now_iso = NOW.isoformat(timespec="seconds")
    spy_rows = store.get_bars(conn, "SPY")
    dates = [b.date for b in spy_rows]
    hy_pts = [(d, 3.6 + (idx % 20) * 0.05) for idx, d in enumerate(dates[-600:])]
    us10y_pts = [(d, 4.1 + (idx % 15) * 0.02) for idx, d in enumerate(dates[-600:])]
    store.upsert_series(conn, "HY_OAS", hy_pts, source="fred", fetched_at=now_iso)
    store.upsert_series(conn, "US10Y", us10y_pts, source="fred", fetched_at=now_iso)
    store.upsert_instrument(conn, "NVDA", "stock", "NVIDIA Corp.")
    store.insert_watchlist(conn, "NVDA", "watch", False, now_iso)


# ---------------------------------------------------------------------------
# 1 & 2. GET /api/screens/radar — Payload, Memo Cache & 0-Peek OOS Isolation
# ---------------------------------------------------------------------------


def test_radar_bff_payload_memo_cache_and_zero_peek_oos_isolation(tmp_path: Path):
    memo.clear()
    db_path = tmp_path / "radar_bff.sqlite"
    _seed_rich_dev_db(db_path)
    conn = connect(db_path)
    try:
        _seed_macro_extras(conn)
        pub_ev_id, draft_ev_id = _seed_events_published_and_draft(conn)
        promoted_id, _ = _seed_promoted_strategy_with_verified_trial(conn)

        # Draft strategy (must NEVER appear in promoted_strategies)
        draft_spec = _good_strategy_spec()
        draft_spec["name"] = "草稿策略严禁泄露"
        draft_spec["regime"]["signal"]["window"] = 30
        parsed_draft = sp.parse_strategy_spec(draft_spec)
        draft_row = store.create_strategy_version(
            conn,
            key="v61_draft_strat",
            spec_hash=parsed_draft.spec_hash(),
            definition_json=json.dumps(draft_spec, sort_keys=True),
            created_at=NOW.isoformat(timespec="seconds"),
            status="draft",
        )
        draft_sid = int(draft_row["id"])

        # Unverified strategy CANNOT be promoted even via raw SQL (DB trigger defense-in-depth)
        # and stays in dev_strategies (never promoted_strategies).
        tampered_spec = _good_strategy_spec()
        tampered_spec["name"] = "未核验伪晋升策略"
        tampered_spec["regime"]["signal"]["window"] = 40
        parsed_tampered = sp.parse_strategy_spec(tampered_spec)
        tampered_row = store.create_strategy_version(
            conn,
            key="v61_tampered_promoted",
            spec_hash=parsed_tampered.spec_hash(),
            definition_json=json.dumps(tampered_spec, sort_keys=True),
            created_at=NOW.isoformat(timespec="seconds"),
            status="draft",
        )
        tampered_sid = int(tampered_row["id"])
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("UPDATE strategies SET status = 'promoted' WHERE id = ?", (tampered_sid,))
        conn.commit()

        client = _make_client(conn)
        try:
            r1 = client.get("/api/screens/radar")
            assert r1.status_code == 200, r1.text
            body = r1.json()
            assert body["schema_version"] == "tb.radar/1"
            assert body["as_of"] is not None
            assert body["oos_start"] == verify_core.FINAL_OOS_START
            assert body["chain_valid"] is True

            # Market summary: 4 pillars + anchor snapshots & sparklines
            ms = body["market_summary"]
            assert len(ms["pillars"]) >= 4
            anchor_keys = {a["key"] for a in ms["anchors"]}
            assert {"SPX", "VIX", "HY_OAS", "US10Y"} <= anchor_keys
            spx_anchor = next(a for a in ms["anchors"] if a["key"] == "SPX")
            assert spx_anchor["value"] is not None
            assert len(spx_anchor["sparkline"]) >= 2

            # Active events: ONLY published event present, draft excluded
            active_ev_ids = [item["event"]["event_id"] for item in body["active_events"]]
            assert pub_ev_id in active_ev_ids
            assert draft_ev_id not in active_ev_ids
            pub_item = next(
                item for item in body["active_events"] if item["event"]["event_id"] == pub_ev_id
            )
            ps = pub_item["price_series"]
            assert len(ps["dates"]) == len(ps["closes"])
            assert 2 <= len(ps["dates"]) <= 252
            assert len(pub_item["price_trace"]) == len(ps["dates"])
            assert len(pub_item["trigger_dates"]) >= 1

            # Promoted strategies: ONLY verified promoted_id present; draft & tampered EXCLUDED!
            promoted_ids = [item["strategy"]["id"] for item in body["promoted_strategies"]]
            assert promoted_ids == [promoted_id]
            assert draft_sid not in promoted_ids
            assert tampered_sid not in promoted_ids

            p_item = body["promoted_strategies"][0]
            assert p_item["signal"]["schema_version"] == "target_exposure/1"
            assert p_item["signal"]["complete"] is True
            trace = p_item["recent_signal_trace"]
            assert trace is not None
            assert trace["primary_symbol"] == "SPY"
            assert 2 <= len(trace["points"]) <= 90
            first_pt = trace["points"][0]
            assert set(first_pt.keys()) >= {"date", "close", "stop_level_raw", "exposure"}

            # Backlog counts accurately reflect promoted vs dev strategies & published events
            bc = body["backlog_counts"]
            assert bc["promoted_strategies"] == 1
            assert bc["dev_strategies"] == 2  # draft + unverified tampered
            assert bc["published_events"] == 1

            # Direct guard: `_build_recent_signal_trace` with `promoted_verified=False` -> None
            promoted_spec = sp.parse_strategy_spec(_good_strategy_spec())
            assert (
                radar_screen._build_recent_signal_trace(
                    conn,
                    spec=promoted_spec,
                    promoted_verified=False,
                    ctx=radar_screen._StrategyReadContext(),
                )
                is None
            )

            # Direct guard: `build_event_recent_series` on an UNPROMOTED event clamps < OOS
            draft_ps, draft_trigs, draft_eps, draft_trace = radar_screen.build_event_recent_series(
                conn,
                event_id=draft_ev_id,
            )
            assert len(draft_ps.dates) >= 2
            assert all(d < verify_core.FINAL_OOS_START for d in draft_ps.dates)
            assert all(d < verify_core.FINAL_OOS_START for d in draft_trigs)
            assert all(d < verify_core.FINAL_OOS_START for d in draft_eps)
            assert all(pt.date < verify_core.FINAL_OOS_START for pt in draft_trace)

            # Memo caching check: cache entry exists, second GET hits cache
            entries_before, bytes_before = memo.stats()
            assert entries_before >= 1 and bytes_before > 0
            r2 = client.get("/api/screens/radar")
            assert r2.status_code == 200
            assert r2.json() == body

            # Mutating DB + `memo.clear()` reflects fresh count cleanly
            extra_spec = _good_strategy_spec()
            extra_spec["regime"]["signal"]["window"] = 50
            parsed_extra = sp.parse_strategy_spec(extra_spec)
            store.create_strategy_version(
                conn,
                key="v61_extra_draft",
                spec_hash=parsed_extra.spec_hash(),
                definition_json=json.dumps(extra_spec, sort_keys=True),
                created_at=NOW.isoformat(timespec="seconds"),
                status="draft",
            )
            conn.commit()
            memo.clear()
            r3 = client.get("/api/screens/radar")
            assert r3.status_code == 200
            assert r3.json()["backlog_counts"]["dev_strategies"] == 3
        finally:
            _clear_overrides()
    finally:
        conn.close()
        memo.clear()


# ---------------------------------------------------------------------------
# 3. GET /api/screens/search-index — Compact Payload, Full Coverage & Memo
# ---------------------------------------------------------------------------


def test_search_index_bff_compact_size_full_coverage_and_memo(tmp_path: Path):
    memo.clear()
    db_path = tmp_path / "search_index.sqlite"
    _seed_rich_dev_db(db_path)
    conn = connect(db_path)
    try:
        _seed_macro_extras(conn)
        _seed_promoted_strategy_with_verified_trial(conn, key="v61_idx_strat")
        _seed_events_published_and_draft(conn)

        client = _make_client(conn)
        try:
            r1 = client.get("/api/screens/search-index")
            assert r1.status_code == 200, r1.text
            raw_bytes = r1.content
            gz_bytes = gzip.compress(raw_bytes)
            # Must remain ultra-compact (< 25 KB gzipped even with full 500+ SPX universe!)
            assert len(gz_bytes) < 25_000, f"search-index gz too large: {len(gz_bytes)} B"

            body = r1.json()
            assert body["schema_version"] == "tb.search_index/1"
            assert body["as_of"] is not None

            # Stocks include SPX universe + watchlist flag
            stock_map = {s["symbol"]: s for s in body["stocks"]}
            assert len(stock_map) >= 400
            assert "NVDA" in stock_map
            assert stock_map["NVDA"]["in_watchlist"] is True
            assert stock_map["NVDA"]["sector"] is not None

            # ETFs include sectors + 36 cross-asset ETFs
            etf_map = {e["symbol"]: e for e in body["etfs"]}
            assert {"XLK", "SMH", "TLT", "GLD", "SPY"} <= set(etf_map.keys())
            assert etf_map["XLK"]["group"] == "xl"
            assert etf_map["SMH"]["group"] == "themes"

            # Strategies & events included with id/key/title|name/status
            strat_keys = {s["key"]: s for s in body["strategies"]}
            assert "v61_idx_strat" in strat_keys
            assert strat_keys["v61_idx_strat"]["status"] == "promoted"

            ev_keys = {e["key"]: e for e in body["events"]}
            assert {"v61_pub_vix_spike", "v61_draft_vix_spike"} <= set(ev_keys.keys())
            assert ev_keys["v61_pub_vix_spike"]["status"] == "published"

            # Memo cache hit & invalidation via memo.clear()
            r2 = client.get("/api/screens/search-index")
            assert r2.status_code == 200
            assert r2.json() == body

            store.upsert_instrument(conn, "PLTR", "stock", "Palantir Technologies")
            store.insert_watchlist(conn, "PLTR", "watch", False, NOW.isoformat(timespec="seconds"))
            memo.clear()
            r3 = client.get("/api/screens/search-index")
            assert r3.status_code == 200
            updated_stocks = {s["symbol"]: s for s in r3.json()["stocks"]}
            assert "PLTR" in updated_stocks
            assert updated_stocks["PLTR"]["in_watchlist"] is True
        finally:
            _clear_overrides()
    finally:
        conn.close()
        memo.clear()


# ---------------------------------------------------------------------------
# 4. ValuationMultipleHistoryResponse.prices — Aligned Historical River Prices
# ---------------------------------------------------------------------------


def test_valuation_multiple_history_returns_aligned_prices_for_river(tmp_path: Path):
    memo.clear()
    db_path = tmp_path / "val_river.sqlite"
    conn = connect(db_path)
    try:
        _seed_daily_bars(conn, "NVDA", n_days=400, start_price=100.0, daily_step=0.15)
        _seed_stock_fundamentals_8q(conn, "NVDA")
        bars = store.get_bars(conn, "NVDA")
        bar_close_by_date = {b.date: b.close for b in bars}

        client = _make_client(conn)
        try:
            resp = client.get("/api/valuation/history/NVDA")
            assert resp.status_code == 200, resp.text
            data = resp.json()
            dates = data["dates"]
            prices = data["prices"]
            assert len(dates) > 50
            assert len(prices) == len(dates)
            for d, px in zip(dates, prices, strict=True):
                expected = bar_close_by_date.get(d)
                if expected is not None:
                    assert px == pytest.approx(expected)
                else:
                    assert px is None
        finally:
            _clear_overrides()

        # Point-in-time `as_of` truncation: no dates or prices beyond `as_of`
        cutoff = bars[200].date
        pit = valuation_screen.read_valuation_multiple_history(
            conn, NOW, symbol="NVDA", as_of=cutoff
        )
        assert len(pit.prices) == len(pit.dates)
        assert pit.dates[-1] <= cutoff
        assert pit.prices[-1] == pytest.approx(bar_close_by_date[pit.dates[-1]])
    finally:
        conn.close()
        memo.clear()


# ---------------------------------------------------------------------------
# 5. valuation.read_valuation_facts — Memo Caching & Invalidation
# ---------------------------------------------------------------------------


def test_valuation_read_facts_memo_cache_and_invalidation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    memo.clear()
    db_path = tmp_path / "val_memo.sqlite"
    conn = connect(db_path)
    try:
        _seed_daily_bars(conn, "AAPL", n_days=300, start_price=180.0, daily_step=0.1)
        _seed_stock_fundamentals_8q(conn, "AAPL")
        store.insert_watchlist(conn, "AAPL", "watch", False, NOW.isoformat(timespec="seconds"))

        call_count = 0
        orig_builder = valuation_screen._build_valuation_facts_uncached

        def _counting_builder(*args: Any, **kwargs: Any):
            nonlocal call_count
            call_count += 1
            return orig_builder(*args, **kwargs)

        monkeypatch.setattr(valuation_screen, "_build_valuation_facts_uncached", _counting_builder)

        # First call computes & caches
        res1 = valuation_screen.read_valuation_facts(conn, symbols=["AAPL"], now=NOW)
        assert call_count == 1
        assert len(res1.rows) == 1
        assert res1.rows[0].symbol == "AAPL"

        # Second identical call hits `memo` (0 recomputation)
        res2 = valuation_screen.read_valuation_facts(conn, symbols=["AAPL"], now=NOW)
        assert call_count == 1
        assert res2.model_dump() == res1.model_dump()

        # `memo.clear()` invalidates immediately
        memo.clear()
        res3 = valuation_screen.read_valuation_facts(conn, symbols=["AAPL"], now=NOW)
        assert call_count == 2
        assert res3.model_dump() == res1.model_dump()

        # `memo.invalidate(conn, "valuation")` also invalidates cleanly
        memo.invalidate(conn, "valuation")
        res4 = valuation_screen.read_valuation_facts(conn, symbols=["AAPL"], now=NOW)
        assert call_count == 3
        assert res4.model_dump() == res1.model_dump()
    finally:
        conn.close()
        memo.clear()


# ---------------------------------------------------------------------------
# 6. sectors.read_screen Cold-Start Single-Scan & Exact Parity
# ---------------------------------------------------------------------------


def _seed_sectors_cold_start_db(conn: sqlite3.Connection) -> list[str]:
    """Seed bars & EDGAR facts for core ETFs + a sample of basket members for cold-start test."""
    sample_members = sorted({m for members in BASKET_MEMBERS.values() for m in members[:3]})
    core_syms = ["SPY", "SPX", "XLK", "SMH", "QQQ", "IWM", "RSP"]
    all_syms = sorted(set(core_syms + sample_members))
    for idx, sym in enumerate(all_syms):
        _seed_daily_bars(
            conn,
            sym,
            n_days=280,
            start_price=80.0 + (idx % 20) * 5.0,
            daily_step=0.05 + (idx % 5) * 0.01,
            kind="etf" if sym in core_syms else "stock",
        )
    # Seed full fresh quarterly SEC EDGAR facts (2024-12-31..2026-09-30) including CostOfRevenue,
    # GrossProfit, D&A, Revenues, NetIncomeLoss, OperatingIncomeLoss, OCF, Equity & Shares.
    extra_concepts = (
        ("us-gaap", "Revenues", "USD", 10_000_000_000.0),
        ("us-gaap", "CostOfRevenue", "USD", 4_000_000_000.0),
        ("us-gaap", "GrossProfit", "USD", 6_000_000_000.0),
        ("us-gaap", "OperatingIncomeLoss", "USD", 3_200_000_000.0),
        ("us-gaap", "NetIncomeLoss", "USD", 2_500_000_000.0),
        ("us-gaap", "DepreciationAndAmortization", "USD", 450_000_000.0),
        ("us-gaap", "NetCashProvidedByUsedInOperatingActivities", "USD", 3_000_000_000.0),
        ("us-gaap", "StockholdersEquity", "USD", 40_000_000_000.0),
        ("us-gaap", "WeightedAverageNumberOfDilutedSharesOutstanding", "shares", 1_000_000_000.0),
        ("dei", "EntityCommonStockSharesOutstanding", "shares", 1_000_000_000.0),
    )
    q_ends = (
        date(2024, 12, 31),
        date(2025, 3, 31),
        date(2025, 6, 30),
        date(2025, 9, 30),
        date(2025, 12, 31),
        date(2026, 3, 31),
        date(2026, 6, 30),
        date(2026, 9, 30),
    )
    for sym in sample_members:
        extra_facts: list[ef.FinancialFact] = []
        for qi, q_end in enumerate(q_ends):
            q_start = q_end - timedelta(days=90)
            filed = q_end + timedelta(days=30)
            for tax, concept, unit, val in extra_concepts:
                is_instant = concept in ("StockholdersEquity", "EntityCommonStockSharesOutstanding")
                extra_facts.append(
                    ef.FinancialFact(
                        symbol=sym,
                        cik="0000000001",
                        taxonomy=tax,
                        concept=concept,
                        start_date="" if is_instant else q_start.isoformat(),
                        end_date=q_end.isoformat(),
                        value=val if unit == "shares" else val * (1.0 + 0.03 * qi),
                        unit=unit,
                        form="10-Q",
                        accn=f"0000000000-{qi:02d}-extra",
                        filed=filed.isoformat(),
                    )
                )
        store.upsert_financial_facts(conn, extra_facts)
    return sample_members


def test_sectors_cold_start_single_financial_facts_scan_and_exact_parity(tmp_path: Path):
    memo.clear()
    sectors_screen._TIER_CACHE.clear()
    db_path = tmp_path / "sectors_cold.sqlite"
    conn = connect(db_path)
    try:
        sample_members = _seed_sectors_cold_start_db(conn)

        # A. Count SQL statements touching `financial_facts` during cold `sectors.read_screen`
        ff_queries: list[str] = []

        def _trace(sql: str) -> None:
            if "financial_facts" in sql.lower():
                ff_queries.append(sql)
            else:
                pass

        conn.set_trace_callback(_trace)
        try:
            screen = sectors_screen.read_screen(conn, NOW)
        finally:
            conn.set_trace_callback(None)

        assert screen.as_of is not None
        assert len(screen.groups) == 3
        assert len(ff_queries) <= 1, (
            f"Expected <= 1 financial_facts SQL scan on cold sectors.read_screen, "
            f"got {len(ff_queries)}: {ff_queries}"
        )

        # B. Exact parity: fast (`include_cost_gp=False, include_da=False`) matches full
        #    (`include_cost_gp=True, include_da=True`) on every tier-consumed field
        #    (revenue, netIncome, operatingIncome, equity, OCF, FCF, diluted shares, latest_filed)
        #    and `extract_constituent_metrics` resolves positive TTM metrics.
        facts_map = store.list_financial_facts_for_symbols(
            conn, sample_members, concepts=ef.TIER_PIT_CONCEPTS
        )
        as_of_d = screen.as_of
        assert as_of_d is not None
        for sym in sample_members[:8]:
            sym_bars = store.get_bars(conn, sym)
            sym_facts = facts_map.get(sym, [])
            full_bundle = ef.facts_to_valuation_fundamentals(
                sym_facts,
                as_of=as_of_d,
                include_cost_gp=True,
                include_da=True,
            )
            fast_bundle = ef.facts_to_valuation_fundamentals(
                sym_facts,
                as_of=as_of_d,
                include_cost_gp=False,
                include_da=False,
            )
            assert fast_bundle.latest_filed == full_bundle.latest_filed
            assert fast_bundle.latest_period_end == full_bundle.latest_period_end
            assert len(fast_bundle.fundamentals["income_quarter"]) == len(
                full_bundle.fundamentals["income_quarter"]
            )
            for f_row, full_row in zip(
                fast_bundle.fundamentals["income_quarter"],
                full_bundle.fundamentals["income_quarter"],
                strict=True,
            ):
                for key in (
                    "date",
                    "revenue",
                    "netIncome",
                    "operatingIncome",
                    "weightedAverageShsOutDil",
                ):
                    assert f_row.get(key) == full_row.get(key)
            assert (
                fast_bundle.fundamentals["balance_quarter"]
                == full_bundle.fundamentals["balance_quarter"]
            )
            assert len(fast_bundle.fundamentals["cashflow_quarter"]) == len(
                full_bundle.fundamentals["cashflow_quarter"]
            )
            for f_cf, full_cf in zip(
                fast_bundle.fundamentals["cashflow_quarter"],
                full_bundle.fundamentals["cashflow_quarter"],
                strict=True,
            ):
                for key in ("date", "operatingCashFlow", "freeCashFlow", "capitalExpenditure"):
                    assert f_cf.get(key) == full_cf.get(key)

            metrics = ct.extract_constituent_metrics(
                sym,
                sym_bars,
                as_of=as_of_d,
                inputs=scr.SymbolFundamentalInputs(financial_facts=tuple(sym_facts)),
            )
            assert metrics.mcap20d is not None and metrics.mcap20d > 0
            assert metrics.ttm_revenue is not None and metrics.ttm_revenue > 0
            assert metrics.ttm_net_income is not None and metrics.ttm_net_income > 0

        # C. Bit-exact parity: `build_screen_baskets(..., preloaded_facts=...)` vs `None`
        b_no_preload, m_no_preload, built_no_preload = data_baskets.build_screen_baskets(
            conn, as_of=as_of_d, preloaded_facts=None
        )
        b_preloaded, m_preloaded, built_preloaded = data_baskets.build_screen_baskets(
            conn, as_of=as_of_d, preloaded_facts=facts_map
        )
        assert b_preloaded == b_no_preload
        assert m_preloaded == m_no_preload
        assert set(built_preloaded.keys()) == set(built_no_preload.keys())
        for b_sym in built_no_preload:
            assert built_preloaded[b_sym].weighting_mode == built_no_preload[b_sym].weighting_mode
            assert built_preloaded[b_sym].latest_weights == built_no_preload[b_sym].latest_weights
            assert built_preloaded[b_sym].bars == built_no_preload[b_sym].bars
    finally:
        conn.close()
        memo.clear()
        sectors_screen._TIER_CACHE.clear()
