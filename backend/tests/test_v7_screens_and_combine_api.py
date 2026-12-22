"""TradingBoard v7.0 Phase 2 (w2) integration & unit tests:
1. `main.py` news router registration & non-blocking startup snapshot warm
   (`memo.preload_persisted_snapshots`).
2. Hot-path GARCH elimination + `/api/screens/volatility` (`vrp_series`, `implied_daily_move_pct`,
   11 `core_anchors`, `rotation_verdict`) + `/api/screens/market` (`spy_qqq_structure` & breadth
   extreme spans) + deterministic Chinese PCA verdict (`quant_math_api.py`).
3. `/api/screens/sectors` (`INTERNAL_FALLBACK_LOOKBACK=5`, tolerant `large_net_5d` +
   `large_net_5d_days`, `large_net_pct_dv`, `prev_1w_rel_1m` & `prev_1w_rel_3m`) +
   `/api/screens/breadth` (`spx_close` alignment & `top_divergence_dates`).
4. `/api/screens/valuation` & `/api/screens/quick-fact/{symbol}` (`plan`/`portfolio` scoping with
   `'watch'` fallback, `list_bucket`, live `watchlist_triggers`, 14d `recent_briefs`,
   `primary_multiple_rule`).
5. `GET /api/strategies/{id}/signal` (`memo.cached_response` + 0-peek clamp),
   `GET /api/strategies/combine` (EW / Inv-Vol / ERC, strict 0-peek OOS enforcement),
   `GET /api/screens/research-inbox` (graceful unconfigured, JSON loading, symlink traversal block),
   and 3-Layer `GET /api/screens/radar` (`daily_verdict`, `warning_events` + `pattern_kind`,
   promoted combiner, 0-peek `top_dev_watchlist`, `macro_catalysts`, Layer 3 `watchlist_alerts`).
"""

from __future__ import annotations

import json
import math
import sqlite3
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import db
from app import main as main_mod
from app.data import fmp, longbridge, store
from app.deps import get_now, get_read_conn
from app.domain import events as ev_domain
from app.domain import quant_math as qm
from app.domain import strategy_spec as sp
from app.domain import strategy_validation as sv
from app.domain import verify_core
from app.domain.bars import Bar
from app.main import app
from app.screens import breadth as breadth_screen_mod
from app.screens import market as market_screen_mod
from app.screens import memo
from app.screens import quant_math_api as qm_api
from app.screens import sectors as sectors_screen_mod
from app.screens import volatility as vol_screen_mod
from app.screens._strategies_bundle import load_strategy_market_bundle
from app.screens._strategies_models import spec_to_full_dict
from app.universe import BASKET_MEMBERS
from tests.test_strategies_api_cli import _insert_synthetic_promotable_trial
from tests.test_v6_w4b_qualify_and_loop_b import _good_strategy_spec, _seed_rich_dev_db
from tests.test_valuation_screen import _seed_symbol as _seed_val_symbol
from tests.test_valuation_screen import _synthetic_fundamentals

NOW = datetime(2026, 12, 16, 15, 0, tzinfo=UTC)


def _trading_days(n: int, *, end_day: date = date(2026, 12, 15)) -> list[str]:
    days: list[str] = []
    cur = end_day
    while len(days) < n:
        if cur.weekday() < 5:
            days.append(cur.isoformat())
        else:
            pass
        cur -= timedelta(days=1)
    days.reverse()
    return days


def _seed_bars(
    conn: sqlite3.Connection,
    symbol: str,
    days: list[str],
    closes: list[float],
    *,
    kind: str = "etf",
    volume: float = 1_500_000.0,
) -> None:
    store.upsert_instrument(conn, symbol, kind, symbol)
    bars = [
        Bar(
            date=d,
            open=round(c * 0.998, 4),
            high=round(c * 1.006, 4),
            low=round(c * 0.994, 4),
            close=round(c, 4),
            volume=volume,
        )
        for d, c in zip(days, closes, strict=True)
    ]
    store.upsert_bars(conn, symbol, bars, "synthetic", NOW.isoformat(timespec="seconds"))


@pytest.fixture
def isolated_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "v7_w2.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    monkeypatch.setenv("TB_AGENT_TOKEN", "agent-v7-w2-secret")
    monkeypatch.setenv("TB_HUMAN_TOKEN", "human-v7-w2-secret")
    monkeypatch.delenv("TB_RESEARCH_INBOX_DIR", raising=False)
    db.reset_init_cache()
    memo.clear()
    app.dependency_overrides[get_now] = lambda: NOW
    db.init_db(db_file)
    with TestClient(app) as client:
        yield client, db_file
    app.dependency_overrides.clear()
    memo.clear()
    db.reset_init_cache()


# ---------------------------------------------------------------------------
# 1. Main Router Registration (`news`) & Non-Blocking Startup Snapshot Warm
# ---------------------------------------------------------------------------


def test_main_registers_news_router_and_startup_snapshot_warm(
    isolated_client: tuple[TestClient, Path],
    monkeypatch: pytest.MonkeyPatch,
):
    client, db_file = isolated_client
    headers = {"Authorization": "Bearer agent-v7-w2-secret", "X-TB-Actor": "agent"}

    # POST + GET /api/news/briefs via main app
    post_res = client.post(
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
                    "title": "FOMC 维持利率区间并更新经济预测",
                    "summary": "点阵图中位数较上次会议上移 25bp，强调数据依赖。",
                    "tags": ["fomc", "rates"],
                    "source_name": "FederalReserve",
                    "source_url": "https://example.org/fomc-statement",
                    "published_at": "2026-12-15T19:00:00Z",
                }
            ]
        },
    )
    assert post_res.status_code == 200, post_res.text
    assert post_res.json()["inserted"] == 1

    get_res = client.get("/api/news/briefs", params={"scope": "macro"})
    assert get_res.status_code == 200
    assert get_res.json()["count"] == 1
    assert get_res.json()["items"][0]["title"].startswith("FOMC")

    # POST /api/news/metrics via main app
    metric_res = client.post(
        "/api/news/metrics",
        headers=headers,
        json={
            "metrics": [
                {
                    "series": "NEWS_MACRO_STRESS",
                    "obs_date": "2026-12-15",
                    "value": 4.0,
                    "source": "grokbot",
                }
            ]
        },
    )
    assert metric_res.status_code == 200, metric_res.text
    assert metric_res.json()["written"] == 1

    # Startup warm skip logic: under pytest or TB_DISABLE_STARTUP_WARM=1 -> True
    assert main_mod._should_skip_startup_warm() is True
    monkeypatch.setenv("TB_DISABLE_STARTUP_WARM", "1")
    assert main_mod._should_skip_startup_warm() is True

    # Persist a snapshot in SQLite, clear RAM memo, then invoke `_run_startup_snapshot_warm`
    conn_rw = db.connect(db_file, readonly=False)
    try:
        builds = 0

        def _build() -> dict[str, Any]:
            nonlocal builds
            builds += 1
            return {"hello": "warmed", "n": builds}

        entry = memo.remember_entry(conn_rw, "market:warmtest", _build)
        assert builds == 1
        assert memo.save_persisted_snapshot(conn_rw, "market:warmtest", entry) is True
    finally:
        conn_rw.close()

    memo.clear()
    assert memo.stats() == (0, 0)

    loaded = main_mod._run_startup_snapshot_warm()
    assert loaded >= 1
    assert memo.stats()[0] >= 1

    conn_ro = db.connect(db_file, readonly=True)
    try:

        class _FakeReq:
            headers = {"accept-encoding": "identity"}

        resp = memo.cached_response(
            _FakeReq(),  # type: ignore[arg-type]
            conn_ro,
            "market:warmtest",
            lambda: (_ for _ in ()).throw(AssertionError("should hit preloaded RAM cache")),
        )
        assert resp.status_code == 200
        assert json.loads(resp.body)["hello"] == "warmed"
    finally:
        conn_ro.close()


# ---------------------------------------------------------------------------
# 2. Volatility (VRP, Implied Move, 11 Core Anchors), Market (SPY/QQQ) & PCA Verdict
# ---------------------------------------------------------------------------


def test_volatility_vrp_core_anchors_market_structure_and_pca_verdict(
    isolated_client: tuple[TestClient, Path],
    monkeypatch: pytest.MonkeyPatch,
):
    client, db_file = isolated_client
    days = _trading_days(280)

    # Spy GARCH MLE calls to prove zero SLSQP fits on hot UI market & volatility screens.
    garch_calls = 0
    orig_garch = qm.fit_garch11_mle

    def _spy_garch(*args: Any, **kwargs: Any):
        nonlocal garch_calls
        garch_calls += 1
        return orig_garch(*args, **kwargs)

    monkeypatch.setattr(qm, "fit_garch11_mle", _spy_garch)

    constituents = ("SYN_A", "SYN_B", "SYN_C", "SYN_D")
    monkeypatch.setattr(market_screen_mod, "_spx_members", lambda: list(constituents))
    monkeypatch.setattr(breadth_screen_mod, "_spx_constituents", lambda: constituents)

    conn = db.connect(db_file, readonly=False)
    try:
        # Seed SPX, VIX, and all 11 core anchors + QQQ with distinct returns & volatility
        spx_closes = [
            4500.0 * math.exp(0.0004 * i + 0.012 * math.sin(i * 0.25)) for i in range(280)
        ]
        _seed_bars(conn, "SPX", days, spx_closes, kind="index")
        vix_closes = [16.0 + 4.0 * math.sin(i * 0.15) for i in range(280)]
        _seed_bars(conn, "VIX", days, vix_closes, kind="index")

        anchor_drifts = {
            "SPY": 0.0006,
            "QQQ": 0.0009,
            "IWM": 0.0002,
            "EEM": 0.0003,
            "TLT": -0.0002,
            "IEF": 0.00005,
            "HYG": 0.00015,
            "GLD": 0.0005,
            "USO": -0.0004,
            "DBC": -0.0001,
            "UUP": 0.0001,
        }
        for idx_a, (sym, _label, _cls) in enumerate(vol_screen_mod.CORE_ANCHOR_SPEC):
            drift = anchor_drifts[sym]
            # Make TLT move oppositely to SPY for clean negative hedge correlation in PCA
            phase = math.pi if sym in {"TLT", "IEF"} else (idx_a * 0.35)
            amp = 0.018 if sym in {"QQQ", "USO", "IWM"} else 0.010
            closes = [
                100.0 * math.exp(drift * i + amp * math.sin(i * 0.28 + phase)) for i in range(280)
            ]
            _seed_bars(conn, sym, days, closes, kind="etf")

        # Seed 4 synthetic SPX constituents that rally (100% > SMA50 -> overbought_gt80)
        # then drop sharply (0% > SMA50 -> oversold_lt20) to trigger breadth extreme spans!
        for sym in constituents:
            c_prices: list[float] = []
            for i in range(280):
                if i < 160:
                    c_prices.append(100.0 + i * 0.6)
                elif i < 220:
                    c_prices.append(196.0 - (i - 160) * 1.4)
                else:
                    c_prices.append(112.0 + (i - 220) * 1.2)
            _seed_bars(conn, sym, days, c_prices, kind="stock")

        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()

    # 1. GET /api/screens/volatility
    vol_res = client.get("/api/screens/volatility")
    assert vol_res.status_code == 200, vol_res.text
    vol_body = vol_res.json()
    assert garch_calls == 0

    expected_move = round(vix_closes[-1] / 16.0, 2)
    assert vol_body["implied_daily_move_pct"] == pytest.approx(expected_move, abs=0.01)

    vrp = vol_body["vrp_series"]
    assert len(vrp) >= 200
    last_vrp = vrp[-1]
    assert last_vrp["date"] == days[-1]
    assert last_vrp["vrp"] == pytest.approx(last_vrp["vix"] - last_vrp["rv20"], abs=0.05)

    anchors = vol_body["core_anchors"]
    assert [a["symbol"] for a in anchors] == [s for s, _, _ in vol_screen_mod.CORE_ANCHOR_SPEC]
    assert len(anchors) == 11
    for anc in anchors:
        assert anc["ret_1m_pct"] is not None
        assert anc["ret_6m_pct"] is not None
        assert anc["max_dd_1y_pct"] is not None and anc["max_dd_1y_pct"] <= 0.0
        assert anc["rv20_pct"] is not None and anc["rv20_pct"] > 0.0
        assert len(anc["rv20_series"]) >= 200
    assert isinstance(vol_body["rotation_verdict"], str) and len(vol_body["rotation_verdict"]) > 6

    # 2. GET /api/screens/market -> spy_qqq_structure & 0 GARCH calls
    mkt_res = client.get("/api/screens/market")
    assert mkt_res.status_code == 200, mkt_res.text
    assert garch_calls == 0
    struct = mkt_res.json()["spy_qqq_structure"]
    assert struct is not None
    for key in ("spy", "qqq"):
        idx_obj = struct[key]
        assert len(idx_obj["dates"]) == 252
        assert len(idx_obj["closes"]) == 252
        assert len(idx_obj["sma20"]) == 252
        assert len(idx_obj["sma50"]) == 252
        assert len(idx_obj["sma200"]) == 252
        kl = idx_obj["key_levels"]
        assert kl["close"] is not None
        assert kl["sma20"] is not None
        assert kl["sma50"] is not None
        assert kl["sma200"] is not None
        assert kl["high_52w"] >= kl["low_52w"]

    spans = struct["breadth_extreme_spans"]
    span_kinds = {sp_item["kind"] for sp_item in spans}
    assert "overbought_gt80" in span_kinds
    assert "oversold_lt20" in span_kinds

    # 3. Cross-asset PCA verdict (both GET /api/math/cross-asset-profile and POST /api/math/pca)
    profile_res = client.get("/api/math/cross-asset-profile", params={"window": 126})
    assert profile_res.status_code == 200, profile_res.text
    p_body = profile_res.json()
    verdict = p_body["pca_verdict"]
    assert verdict is not None
    assert verdict["verdict_level"] in {"red", "amber", "green"}
    assert "PC1" in verdict["verdict_headline"]
    assert verdict["spy_tlt_corr"] is not None
    assert isinstance(verdict["spy_tlt_hedge_label"], str) and verdict["spy_tlt_hedge_label"]
    # Also mirrored inside `pca` dict
    assert p_body["pca"]["verdict_level"] == verdict["verdict_level"]
    assert p_body["pca"]["verdict_headline"] == verdict["verdict_headline"]

    pca_post = client.post(
        "/api/math/pca",
        json={"symbols": ["SPY", "QQQ", "IWM", "TLT", "GLD"], "window": 126},
    )
    assert pca_post.status_code == 200, pca_post.text
    pca_json = pca_post.json()["pca"]
    assert pca_json["verdict_level"] in {"red", "amber", "green"}
    assert "PC1" in pca_json["verdict_headline"]
    assert pca_json["spy_tlt_corr"] is not None

    # Direct threshold check for red / amber / green deterministic verdict
    from types import SimpleNamespace

    v_red = qm_api._compute_pca_verdict(
        SimpleNamespace(
            pc1_explained_pct=62.0,
            n_eff_shannon=1.6,
            n_eff_pr=1.6,
            absorption_ratio=0.82,
            n_assets=9,
        ),
        corr_symbols=["SPY", "TLT"],
        corr_matrix=[[1.0, 0.45], [0.45, 1.0]],
    )
    v_amber = qm_api._compute_pca_verdict(
        SimpleNamespace(
            pc1_explained_pct=41.0,
            n_eff_shannon=3.1,
            n_eff_pr=3.1,
            absorption_ratio=0.68,
            n_assets=9,
        ),
        corr_symbols=["SPY", "TLT"],
        corr_matrix=[[1.0, 0.05], [0.05, 1.0]],
    )
    v_green = qm_api._compute_pca_verdict(
        SimpleNamespace(
            pc1_explained_pct=24.0,
            n_eff_shannon=5.0,
            n_eff_pr=5.0,
            absorption_ratio=0.48,
            n_assets=9,
        ),
        corr_symbols=["SPY", "TLT"],
        corr_matrix=[[1.0, -0.35], [-0.35, 1.0]],
    )
    assert (v_red.verdict_level, v_amber.verdict_level, v_green.verdict_level) == (
        "red",
        "amber",
        "green",
    )
    assert "失效" in v_red.spy_tlt_hedge_label
    assert "有效" in v_green.spy_tlt_hedge_label


# ---------------------------------------------------------------------------
# 3. Sectors (Lookback=5, Tolerant 5D Flow, %DV, 1W Deltas) & Breadth (SPX + Top Divergence)
# ---------------------------------------------------------------------------


def test_sectors_lookback_tolerant_flow_velocity_and_breadth_divergence(
    isolated_client: tuple[TestClient, Path],
    monkeypatch: pytest.MonkeyPatch,
):
    client, db_file = isolated_client
    days = _trading_days(220)
    conn = db.connect(db_file, readonly=False)
    try:
        # SPY flat at 100
        _seed_bars(conn, "SPY", days, [100.0] * len(days), kind="etf", volume=10_000_000.0)
        # XLK outperforms strongly in last 1M & 3M so rel_1m, rel_3m, prev_1w_rel_1m, prev_1w_rel_3m
        # are all well-defined and distinct
        xlk_closes = [100.0 + (0.1 * i if i < 195 else 19.5 + 0.5 * (i - 195)) for i in range(220)]
        _seed_bars(conn, "XLK", days, xlk_closes, kind="etf", volume=2_000_000.0)
        # XLE has only 2 days of flow -> large_net_5d MUST stay None with large_net_5d_days == 2
        _seed_bars(conn, "XLE", days, [100.0 + 0.05 * i for i in range(220)], kind="etf")

        # Seed XLK constituents ending 1 session BEFORE SPY (`days[:-1]`) to verify
        # INTERNAL_FALLBACK_LOOKBACK=5 keeps breadth_ema20_pct & median_1w populated!
        xlk_members = ("SYN_T1", "SYN_T2", "SYN_T3")
        monkeypatch.setattr(
            sectors_screen_mod,
            "_spx_members",
            lambda: list(xlk_members),
        )
        monkeypatch.setattr(
            sectors_screen_mod,
            "_spx_sector_members_map",
            lambda: {"XLK": list(xlk_members)},
        )
        store.replace_holdings(
            conn,
            "XLK",
            [
                fmp.Holding("SYN_T1", "Tech One", 40.0, days[-2]),
                fmp.Holding("SYN_T2", "Tech Two", 35.0, days[-2]),
                fmp.Holding("SYN_T3", "Tech Three", 25.0, days[-2]),
            ],
            NOW.isoformat(timespec="seconds"),
        )
        for m_idx, m_sym in enumerate(xlk_members):
            m_closes = [100.0 + (0.2 + 0.05 * m_idx) * i for i in range(len(days) - 1)]
            _seed_bars(conn, m_sym, days[:-1], m_closes, kind="stock", volume=1_000_000.0)

        # Tolerant 5D flow on XLK: 3 of last 5 sessions present (2 missing days) -> sum returned!
        for d, net_in in ((days[-5], 500_000.0), (days[-3], 400_000.0), (days[-1], 600_000.0)):
            store.upsert_flow(
                conn,
                "XLK",
                longbridge.Flow(d, net_in + 100_000.0, 100_000.0, 0, 0, 0, 0),
                "t",
            )
        # XLE: only 2 of last 5 sessions -> fails >=3 tolerance, large_net_5d is None
        for d in (days[-2], days[-1]):
            store.upsert_flow(
                conn,
                "XLE",
                longbridge.Flow(d, 300_000.0, 100_000.0, 0, 0, 0, 0),
                "t",
            )

        # Custom basket (e.g. QUANTUM): seed all members with bars + 3/5 days of flow ->
        # verifies large_net, large_net_5d, large_net_5d_days, large_net_pct_dv on custom baskets!
        q_members = BASKET_MEMBERS["QUANTUM"]
        for m_sym in q_members:
            _seed_bars(
                conn,
                m_sym,
                days,
                [50.0 + 0.1 * i for i in range(len(days))],
                kind="stock",
                volume=500_000.0,
            )
            for d in (days[-5], days[-3], days[-1]):
                store.upsert_flow(
                    conn,
                    m_sym,
                    longbridge.Flow(d, 250_000.0, 50_000.0, 0, 0, 0, 0),
                    "t",
                )

        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()

    sec_res = client.get("/api/screens/sectors")
    assert sec_res.status_code == 200, sec_res.text
    sec_body = sec_res.json()
    rows_by_sym = {r["symbol"]: r for g in sec_body["groups"] for r in g["rows"]}

    xlk = rows_by_sym["XLK"]
    assert xlk["breadth_ema20_pct"] == pytest.approx(100.0)
    assert xlk["median_1w"] is not None
    assert xlk["large_net"] == pytest.approx(600_000.0)
    assert xlk["large_net_5d"] == pytest.approx(1_500_000.0)
    assert xlk["large_net_5d_days"] == 3
    assert xlk["large_net_pct_dv"] is not None and xlk["large_net_pct_dv"] > 0.0
    assert xlk["prev_1w_rel_1m"] is not None
    assert xlk["prev_1w_rel_3m"] is not None

    xle = rows_by_sym["XLE"]
    assert xle["large_net"] == pytest.approx(200_000.0)
    assert xle["large_net_5d"] is None
    assert xle["large_net_5d_days"] == 2
    assert xle["large_net_pct_dv"] is not None

    quantum = rows_by_sym["QUANTUM"]
    assert quantum["large_net"] == pytest.approx(200_000.0 * len(q_members))
    assert quantum["large_net_5d"] == pytest.approx(600_000.0 * len(q_members))
    assert quantum["large_net_5d_days"] == 3
    assert quantum["large_net_pct_dv"] is not None and quantum["large_net_pct_dv"] > 0.0

    # Breadth: aligned spx_close + top_divergence_dates (SPX at 63d high while sma50_pct >= 5pp
    # below its 63d peak).
    b_days = _trading_days(180)
    b_constituents = tuple(f"BRD_{i:02d}" for i in range(10))
    monkeypatch.setattr(breadth_screen_mod, "_spx_constituents", lambda: b_constituents)

    conn = db.connect(db_file, readonly=False)
    try:
        # SPX steadily makes new highs across the entire 180-session window
        spx_up = [4000.0 + 5.0 * i for i in range(len(b_days))]
        _seed_bars(conn, "SPX", b_days, spx_up, kind="index")
        _seed_bars(conn, "SPY", b_days, [p / 10.0 for p in spx_up], kind="etf")

        # 10/10 constituents rally until day 165 (breadth = 100%), then 5 of them break below SMA50
        # on the final sessions (breadth drops to 50% < 55%, >= 12pp below 100% 63d peak while SPX
        # hits fresh 63d highs — triggering structural narrowing divergence!).
        for idx_c, sym in enumerate(b_constituents):
            if idx_c < 5:
                c_vals = [
                    100.0 + 0.5 * i if i < 170 else 185.0 - 5.0 * (i - 170) for i in range(180)
                ]
            else:
                c_vals = [100.0 + 0.5 * i for i in range(180)]
            _seed_bars(conn, sym, b_days, c_vals, kind="stock")

        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()

    brd_res = client.get("/api/screens/breadth")
    assert brd_res.status_code == 200, brd_res.text
    brd_body = brd_res.json()
    hist = brd_body["history"]
    assert len(hist) >= 60
    assert hist[-1]["date"] == b_days[-1]
    assert hist[-1]["spx_close"] == pytest.approx(spx_up[-1], abs=0.01)
    assert len(brd_body["top_divergence_dates"]) >= 1
    assert brd_body["top_divergence_dates"][-1] >= b_days[170]


# ---------------------------------------------------------------------------
# 4. Valuation (`plan`/`portfolio` + fallback, `list_bucket`, triggers, briefs, multiple rule)
# ---------------------------------------------------------------------------


def test_valuation_plan_portfolio_scoping_triggers_briefs_and_multiple_rule(
    isolated_client: tuple[TestClient, Path],
):
    client, db_file = isolated_client
    stamp = NOW.isoformat(timespec="seconds")

    conn = db.connect(db_file, readonly=False)
    try:
        # 1. Profitable growth stock in `plan` -> primary_multiple_rule == "PE"
        f_profit = _synthetic_fundamentals(
            sector="Technology",
            industry="Software",
            eps_fy=(5.0, 6.0),
            rev_q_start=5e9,
            rev_q_end=6e9,
        )
        _seed_val_symbol(conn, "VAL_PROF", [100.0] * 1260, f_profit, in_watchlist=False)
        store.insert_watchlist(conn, "VAL_PROF", "plan", False, stamp)

        # 2. Unprofitable growth stock in `portfolio` -> primary_multiple_rule == "EV/Sales"
        f_unprof = _synthetic_fundamentals(
            sector="Technology",
            industry="Software - Infrastructure",
            eps_fy=(-1.2, -0.5),
            rev_q_start=2e9,
            rev_q_end=2.5e9,
            net_margin_start=-0.15,
            net_margin_end=-0.10,
            fcf_q=-0.2e9,
            eps_q=-0.3,
        )
        _seed_val_symbol(conn, "VAL_UNPROF", [50.0] * 1260, f_unprof, in_watchlist=False)
        store.insert_watchlist(conn, "VAL_UNPROF", "portfolio", False, stamp)

        # 3. Cyclical stock in `watch` (must be EXCLUDED from default screen while plan/portfolio
        #    are non-empty, and resolves to `PB` when queried explicitly!)
        f_cycle = _synthetic_fundamentals(
            sector="Energy",
            industry="Oil & Gas E&P",
            eps_fy=(4.0, 3.5),
            rev_q_start=7e9,
            rev_q_end=7.5e9,
        )
        _seed_val_symbol(conn, "VAL_CYCLE", [80.0] * 1260, f_cycle, in_watchlist=False)
        store.insert_watchlist(conn, "VAL_CYCLE", "watch", False, stamp)

        # Active watchlist triggers on VAL_PROF: one hit (price <= 105), one not hit (price < 80)
        store.create_watchlist_trigger(
            conn,
            symbol="VAL_PROF",
            metric="price",
            op="le",
            value=105.0,
            note="估值观察价位",
            created_at=stamp,
        )
        store.create_watchlist_trigger(
            conn,
            symbol="VAL_PROF",
            metric="price",
            op="lt",
            value=80.0,
            note="深度回撤观察位",
            created_at=stamp,
        )

        # Ticker news briefs: one recent (2d old -> included) and one stale (20d old -> excluded)
        store.upsert_news_briefs(
            conn,
            [
                {
                    "dedup_hash": "a" * 64,
                    "scope": "ticker",
                    "symbol": "VAL_PROF",
                    "pillar": None,
                    "catalyst_type": "guidance",
                    "sentiment": 1,
                    "importance": 3,
                    "title": "VAL_PROF 上调年度营收指引",
                    "summary": "云端需求增速保持高位，年度指引上调 4%。",
                    "tags_json": json.dumps(["guidance"]),
                    "source_name": "Newswire",
                    "source_url": "https://example.org/val-prof-recent",
                    "published_at": "2026-12-14T14:00:00Z",
                    "ingested_at": stamp,
                    "expires_at": "2027-03-14T14:00:00Z",
                },
                {
                    "dedup_hash": "b" * 64,
                    "scope": "ticker",
                    "symbol": "VAL_PROF",
                    "pillar": None,
                    "catalyst_type": "earnings",
                    "sentiment": 0,
                    "importance": 2,
                    "title": "VAL_PROF 旧季报回顾",
                    "summary": "超过 14 天前的历史简报不应出现在近 14 日列表。",
                    "tags_json": json.dumps(["old"]),
                    "source_name": "Newswire",
                    "source_url": "https://example.org/val-prof-old",
                    "published_at": "2026-11-20T14:00:00Z",
                    "ingested_at": stamp,
                    "expires_at": "2027-02-20T14:00:00Z",
                },
            ],
        )
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()

    # Default `/api/screens/valuation` -> strictly scoped to `plan` + `portfolio` (excludes `watch`)
    val_res = client.get("/api/screens/valuation")
    assert val_res.status_code == 200, val_res.text
    rows = {r["symbol"]: r for r in val_res.json()["rows"]}
    assert set(rows.keys()) == {"VAL_PROF", "VAL_UNPROF"}
    assert rows["VAL_PROF"]["list_bucket"] == "plan"
    assert rows["VAL_PROF"]["primary_multiple_rule"] == "PE"
    assert rows["VAL_UNPROF"]["list_bucket"] == "portfolio"
    assert rows["VAL_UNPROF"]["primary_multiple_rule"] == "EV/Sales"

    # Triggers evaluated live
    trigs = rows["VAL_PROF"]["active_triggers"]
    assert len(trigs) == 2
    by_note = {t["note"]: t for t in trigs}
    assert by_note["估值观察价位"]["triggered"] is True
    assert by_note["估值观察价位"]["current_value"] == pytest.approx(100.0)
    assert by_note["深度回撤观察位"]["triggered"] is False

    # 14d recent briefs attached (20d old excluded)
    briefs = rows["VAL_PROF"]["recent_briefs"]
    assert len(briefs) == 1
    assert briefs[0]["title"].startswith("VAL_PROF 上调")

    # Quick-fact detail inherits list_bucket, primary_multiple_rule, active_triggers, recent_briefs
    qf_res = client.get("/api/screens/quick-fact/VAL_PROF")
    assert qf_res.status_code == 200, qf_res.text
    qf = qf_res.json()
    assert qf["list_bucket"] == "plan"
    assert qf["primary_multiple_rule"] == "PE"
    assert len(qf["active_triggers"]) == 2
    assert len(qf["recent_briefs"]) == 1

    # Cyclical symbol resolves primary_multiple_rule == "PB"
    cyc_res = client.get("/api/screens/valuation", params={"symbols": "VAL_CYCLE"})
    assert cyc_res.status_code == 200
    cyc_row = cyc_res.json()["rows"][0]
    assert cyc_row["list_bucket"] == "watch"
    assert cyc_row["primary_multiple_rule"] == "PB"

    # When `plan` & `portfolio` are empty, `/api/screens/valuation` falls back to `'watch'`
    conn = db.connect(db_file, readonly=False)
    try:
        conn.execute("DELETE FROM watchlist WHERE list IN ('plan', 'portfolio')")
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()

    fb_res = client.get("/api/screens/valuation")
    assert fb_res.status_code == 200
    fb_rows = fb_res.json()["rows"]
    assert [r["symbol"] for r in fb_rows] == ["VAL_CYCLE"]
    assert fb_rows[0]["list_bucket"] == "watch"


# ---------------------------------------------------------------------------
# 5. Combiner (`GET /api/strategies/combine`), Signal Memo, Research Inbox & 3-Layer Radar
# ---------------------------------------------------------------------------


def _create_strategy(
    conn: sqlite3.Connection,
    *,
    key: str,
    window: int,
    promote: bool,
    with_pass_dev_trial: bool = False,
    seq_idx: int = 0,
    objective: str = "risk_adjusted",
) -> int:
    spec_dict = _good_strategy_spec(name=f"策略 {key}")
    spec_dict["objective_enum"] = objective
    spec_dict["regime"]["signal"]["window"] = window
    spec = sp.parse_strategy_spec(spec_dict)
    spec_hash = spec.spec_hash()
    bundle, _, _ = load_strategy_market_bundle(conn, spec)
    fp = sv.compute_strategy_data_fingerprint(
        spec,
        bundle,
        oos_start=verify_core.FINAL_OOS_START,
    )
    base_ts = NOW - timedelta(minutes=30) + timedelta(minutes=seq_idx * 4)
    t_explore = base_ts.isoformat(timespec="seconds")
    t_promote = (base_ts + timedelta(minutes=1)).isoformat(timespec="seconds")
    row = store.create_strategy_version(
        conn,
        key=key,
        spec_hash=spec_hash,
        definition_json=json.dumps(spec_dict, sort_keys=True),
        created_at=t_explore,
        status="draft",
    )
    sid = int(row["id"])
    if promote:
        _insert_synthetic_promotable_trial(
            conn,
            spec=spec,
            strategy_id=sid,
            data_fp=fp,
            created_at_explore=t_explore,
            created_at_promote=t_promote,
            oos_end="2024-11-01",
        )
        store.update_strategy_status(conn, sid, "promoted", NOW.isoformat(timespec="seconds"))
    elif with_pass_dev_trial:
        spec_json = json.dumps(spec_to_full_dict(spec), ensure_ascii=False)
        tail = conn.execute("SELECT id FROM event_trials ORDER BY id DESC LIMIT 1").fetchone()
        wm_id = int(tail["id"]) if tail is not None else 0
        _, refs, _ = store.extract_and_resolve_spec_event_refs(conn, spec_json, watermark_id=wm_id)
        fam = store._derive_expected_family_from_resolved_refs(spec, refs)
        already_first = store.has_first_strategy_trial_for_hash(conn, spec_hash)
        lin_exp = store.compute_strategy_lineage_snapshot(
            conn,
            spec_json=spec_json,
            hypothesis_family=fam,
            protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
            spec_hash=spec_hash,
            is_new_first_for_hash=(not already_first),
            oos_start=verify_core.FINAL_OOS_START,
            oos_scored_start=None,
        )
        exp_rep = {
            "verdict": "pass_dev",
            "spec_hash": spec_hash,
            "mode": "explore",
            "hypothesis_family": fam,
            "data_fingerprint": fp,
            "evidence_grade": None,
            "oos_end": None,
            "dev_pass": True,
            "fdr_pass": None,
            "oos_pass": None,
            "p_family": 0.01,
            "oos": None,
            "dev_hac_stage_b": {"sr_ann": 1.42},
        }
        store.insert_strategy_trial(
            conn,
            fields={
                "created_at": t_explore,
                "engine_version": sp.STRATEGY_VERSION,
                "protocol_version": sp.STRATEGY_PROTOCOL_VERSION,
                "spec_hash": spec_hash,
                "spec_json": spec_json,
                "hypothesis_family": fam,
                "objective_enum": spec.objective_enum,
                "mode": "explore",
                "actor": "human",
                "actor_id": None,
                "strategy_id": sid,
                "data_fingerprint": fp,
                "data_tier": "tradeable_etf",
                "survivorship_unverified": 0,
                "dev_start": "2017-01-03",
                "dev_end": "2022-10-31",
                "oos_start": verify_core.FINAL_OOS_START,
                "oos_end": None,
                "n_sessions_dev": 1200,
                "n_sessions_oos": 0,
                "stat_obs": 1.42,
                "p_value": 0.01,
                "n_perm": 500,
                "perm_seed": "a" * 64,
                "is_first_for_hash": 0 if already_first else 1,
                "fdr_m": None,
                "fdr_threshold": None,
                "fdr_pass": None,
                "dev_pass": 1,
                "oos_pass": None,
                "oos_peek_count": lin_exp["lineage_peeks_before"],
                "verdict": "pass_dev",
                "evidence_grade": None,
                "lineage_json": json.dumps(lin_exp, ensure_ascii=False),
                "python_version": "3.12.0",
                "report_json": json.dumps(exp_rep, ensure_ascii=False),
            },
        )
    else:
        pass
    return sid


def _seed_published_warning_events(conn: sqlite3.Connection) -> tuple[int, int]:
    """Seed one risk_warning (`worse`) and one bottom_fishing (`better`) published event."""
    now_iso = NOW.isoformat(timespec="seconds")

    def _insert_pub(
        key: str,
        name: str,
        direction: str,
        cond: dict[str, Any],
        seq_idx: int,
    ) -> int:
        definition = {
            "key": key,
            "name": name,
            "rationale": f"{name} 结构观测",
            "category": "volatility_tail",
            "target_symbol": "SPX",
            "conditions": [cond],
            "gate": {
                "metric": "return",
                "direction": direction,
                "primary_horizon": 63,
                "min_samples": 100,
                "min_spread_pp": 1.5,
            },
            "prompt_active": f"{name}条件触发",
            "prompt_inactive": f"{name}条件未触发",
            "invalidation_conditions": ["样本不足"],
        }
        ev_row = store.insert_event_version(
            conn,
            key=key,
            definition_json=json.dumps(definition, sort_keys=True, ensure_ascii=False),
            updated_at=now_iso,
        )
        ev_id = int(ev_row["id"])
        ev_spec = ev_domain.spec_from_dict(definition)
        ev_hash = ev_domain.compute_spec_hash(ev_spec, referenced_events={})
        t_base = NOW - timedelta(minutes=20) + timedelta(minutes=seq_idx * 4)
        t_exp = t_base.isoformat(timespec="seconds")
        t_pro = (t_base + timedelta(minutes=1)).isoformat(timespec="seconds")
        dir_sign = -1 if direction == "worse" else 1
        fam = f"ev_{key}_fam"
        store.insert_event_trial(
            conn,
            fields={
                "created_at": t_exp,
                "events_version": ev_domain.EVENTS_VERSION,
                "spec_hash": ev_hash,
                "spec_json": json.dumps(definition, sort_keys=True, ensure_ascii=False),
                "hypothesis_family": fam,
                "mode": "explore",
                "actor": "human",
                "actor_id": None,
                "event_id": ev_id,
                "data_fingerprint": f"fp_{key}",
                "dev_start": "2016-06-01",
                "dev_end": "2022-11-30",
                "oos_start": verify_core.FINAL_OOS_START,
                "oos_end": None,
                "primary_horizon": 63,
                "direction": dir_sign,
                "n_episodes_dev": 10,
                "n_episodes_oos": None,
                "stat_obs": -2.4 if dir_sign < 0 else 2.4,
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
                        "spec_hash": ev_hash,
                        "mode": "explore",
                        "hypothesis_family": fam,
                    }
                ),
            },
        )
        store.insert_event_trial(
            conn,
            fields={
                "created_at": t_pro,
                "events_version": ev_domain.EVENTS_VERSION,
                "spec_hash": ev_hash,
                "spec_json": json.dumps(definition, sort_keys=True, ensure_ascii=False),
                "hypothesis_family": fam,
                "mode": "promote_check",
                "actor": "human",
                "actor_id": None,
                "event_id": ev_id,
                "data_fingerprint": f"fp_{key}",
                "dev_start": "2016-06-01",
                "dev_end": "2022-11-30",
                "oos_start": verify_core.FINAL_OOS_START,
                "oos_end": "2024-11-01",
                "primary_horizon": 63,
                "direction": dir_sign,
                "n_episodes_dev": 10,
                "n_episodes_oos": 4,
                "stat_obs": -2.4 if dir_sign < 0 else 2.4,
                "p_value": 0.01,
                "n_perm": 5000,
                "perm_seed": "b" * 64,
                "is_first_for_hash": 0,
                "fdr_m": seq_idx + 1,
                "fdr_threshold": verify_core.FDR_ALPHA,
                "fdr_pass": 1,
                "dev_pass": 1,
                "oos_pass": 1,
                "oos_peek_count": 1,
                "verdict": "promotable",
                "report_json": json.dumps(
                    {
                        "verdict": "promotable",
                        "spec_hash": ev_hash,
                        "mode": "promote_check",
                        "hypothesis_family": fam,
                    }
                ),
            },
        )
        conn.execute("UPDATE events SET status = 'published' WHERE id = ?", (ev_id,))
        return ev_id

    # Seed VIX high on latest day so both conditions trigger today!
    store.upsert_instrument(conn, "VIX", "index", "VIX")
    spy_bars = store.get_bars(conn, "SPY")
    vix_bars = [
        Bar(b.date, 35.0, 36.0, 34.0, 35.0, None)
        if idx >= len(spy_bars) - 5
        else Bar(b.date, 16.0, 17.0, 15.0, 16.0, None)
        for idx, b in enumerate(spy_bars)
    ]
    store.upsert_bars(conn, "VIX", vix_bars, "synthetic", now_iso)
    # Mirror SPX bars from SPY so events_radar can compute price trace
    spx_bars = [
        Bar(b.date, b.open * 10.0, b.high * 10.0, b.low * 10.0, b.close * 10.0, None)
        for b in spy_bars
    ]
    store.upsert_instrument(conn, "SPX", "index", "SPX")
    store.upsert_bars(conn, "SPX", spx_bars, "synthetic", now_iso)

    warn_id = _insert_pub(
        "v7_warn_vix",
        "波动率压力警戒",
        "worse",
        {"kind": "value", "reading": "VIX", "op": "gt", "threshold": 30.0},
        seq_idx=0,
    )
    bot_id = _insert_pub(
        "v7_bot_vix",
        "恐慌情绪极值窗口",
        "better",
        {"kind": "value", "reading": "VIX", "op": "gt", "threshold": 30.0},
        seq_idx=1,
    )
    return warn_id, bot_id


def test_combine_signal_memo_and_zero_peek_oos_enforcement(tmp_path: Path):
    memo.clear()
    db_path = tmp_path / "combine_oos.sqlite"
    _seed_rich_dev_db(db_path)

    conn = db.connect(db_path, readonly=False)
    try:
        sid_p1 = _create_strategy(
            conn, key="v7_prom_a", window=20, promote=True, seq_idx=0, objective="risk_adjusted"
        )
        sid_p2 = _create_strategy(
            conn, key="v7_prom_b", window=45, promote=True, seq_idx=1, objective="drawdown"
        )
        sid_dev = _create_strategy(
            conn,
            key="v7_dev_c",
            window=30,
            promote=False,
            with_pass_dev_trial=True,
            seq_idx=2,
            objective="dip_buy",
        )
        store.bump_generation(conn)
        conn.commit()

        app.dependency_overrides[get_read_conn] = lambda: conn
        app.dependency_overrides[get_now] = lambda: NOW
        try:
            client = TestClient(app)

            # 1. Signal endpoint memo + ETag/304 + 0-peek clamp for unpromoted strategy
            sig_prom = client.get(f"/api/strategies/{sid_p1}/signal")
            assert sig_prom.status_code == 200, sig_prom.text
            assert "etag" in sig_prom.headers
            sig_prom_304 = client.get(
                f"/api/strategies/{sid_p1}/signal",
                headers={"If-None-Match": sig_prom.headers["etag"]},
            )
            assert sig_prom_304.status_code == 304

            sig_dev = client.get(f"/api/strategies/{sid_dev}/signal")
            assert sig_dev.status_code == 200
            assert sig_dev.json()["data_as_of"] < verify_core.FINAL_OOS_START

            # 2. Combine input validation
            assert (
                client.get("/api/strategies/combine", params={"ids": str(sid_p1)}).status_code
                == 422
            )
            assert (
                client.get(
                    "/api/strategies/combine",
                    params={"ids": f"{sid_p1},{sid_p1}"},
                ).status_code
                == 422
            )
            assert (
                client.get(
                    "/api/strategies/combine",
                    params={"ids": f"{sid_p1},999999"},
                ).status_code
                == 404
            )

            # 3. Combine 2 promoted_verified strategies -> full_unsealed across all 3 modes
            for weighting in ("equal_weight", "inverse_vol", "erc"):
                comb_res = client.get(
                    "/api/strategies/combine",
                    params={
                        "ids": f"{sid_p1},{sid_p2}",
                        "weighting": weighting,
                        "rebalance": "monthly",
                    },
                )
                assert comb_res.status_code == 200, comb_res.text
                body = comb_res.json()
                assert body["schema_version"] == "tb.strategies.combine/1"
                assert body["split"] == "full_unsealed"
                assert body["all_promoted_verified"] is True
                assert body["weighting"] == weighting
                assert body["common_end"] >= verify_core.FINAL_OOS_START
                assert len(body["dates"]) == body["n_common_sessions"] >= 200
                assert abs(sum(body["latest_weights"].values()) - 1.0) < 1e-3
                assert 0.0 <= body["cash_weight"] <= 1.0
                if weighting == "equal_weight":
                    assert "etag" in comb_res.headers
                    r304 = client.get(
                        "/api/strategies/combine",
                        params={
                            "ids": f"{sid_p1},{sid_p2}",
                            "weighting": "equal_weight",
                            "rebalance": "monthly",
                        },
                        headers={"If-None-Match": comb_res.headers["etag"]},
                    )
                    assert r304.status_code == 304
                else:
                    pass

            # 4. ZERO-PEEK OOS ENFORCEMENT: combining 1 promoted + 1 dev strategy MUST force
            #    `split == "dev_only"` (`< 2022-12-01`) and stay BIT-FOR-BIT INVARIANT when all
            #    2023+ OOS bars are shocked by 10x!
            mixed_before = client.get(
                "/api/strategies/combine",
                params={"ids": f"{sid_p1},{sid_dev}", "weighting": "erc", "rebalance": "weekly"},
            )
            assert mixed_before.status_code == 200, mixed_before.text
            mb_json = mixed_before.json()
            assert mb_json["split"] == "dev_only"
            assert mb_json["all_promoted_verified"] is False
            assert mb_json["common_end"] < verify_core.FINAL_OOS_START
            assert all(d < verify_core.FINAL_OOS_START for d in mb_json["dates"])

            # Shock ALL post-OOS bars by 10x and invalidate cache
            conn.execute(
                "UPDATE daily_bars SET open = open * 10, high = high * 10, "
                "low = low * 10, close = close * 10 WHERE date >= ?",
                (verify_core.FINAL_OOS_START,),
            )
            store.bump_generation(conn)
            conn.commit()
            memo.clear()

            mixed_after = client.get(
                "/api/strategies/combine",
                params={"ids": f"{sid_p1},{sid_dev}", "weighting": "erc", "rebalance": "weekly"},
            )
            assert mixed_after.status_code == 200
            assert mixed_after.json() == mb_json
        finally:
            app.dependency_overrides.clear()
    finally:
        conn.close()


def test_research_inbox_graceful_empty_parsing_and_symlink_escape_block(
    isolated_client: tuple[TestClient, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    client, _ = isolated_client

    # 1. Unconfigured -> graceful empty response
    r_empty = client.get("/api/screens/research-inbox", params={"days": 7})
    assert r_empty.status_code == 200
    body_empty = r_empty.json()
    assert body_empty["configured"] is False
    assert body_empty["oos_accessed"] is False
    assert body_empty["days"] == []
    assert body_empty["promote_ready_cards"] == []

    # 2. Populated `TB_RESEARCH_INBOX_DIR/inbox/YYYY-MM-DD.json` + symlink escape attempt
    inbox_root = tmp_path / "research_state"
    inbox_dir = inbox_root / "inbox"
    inbox_dir.mkdir(parents=True)
    outside_secret = tmp_path / "outside_secret.json"
    outside_secret.write_text(
        json.dumps(
            {
                "utc_date": "2026-12-16",
                "status": "escaped",
                "promote_ready_cards": [{"name": "SHOULD_NEVER_LOAD"}],
            }
        ),
        encoding="utf-8",
    )
    # Symlink inside inbox/ pointing outside inbox_root MUST be rejected by resolve().is_relative_to
    (inbox_dir / "2026-12-16.json").symlink_to(outside_secret)

    # Valid daily report inside inbox/
    valid_payload = {
        "utc_date": "2026-12-15",
        "status": "completed",
        "generated_at": "2026-12-15T06:00:00Z",
        "run_count": 2,
        "oos_accessed": False,
        "budget": {"spent_usd": 0.42},
        "counts": {"pass_dev": 1},
        "promote_ready_cards": [
            {
                "kind": "strategy",
                "name": "双均线防守动量 v7",
                "spec_hash": "c" * 64,
                "strategy_id": 12,
                "hypothesis_family": "trend_defense",
                "metrics": {
                    "dev_sharpe_b": 1.38,
                    "dev_max_dd_pct": -12.4,
                    "fdr_q": 0.03,
                    "worst_mc_mdd_p95_pct": -18.2,
                    "min_trl_passed": True,
                },
                "human_next_command": "tb strategies promote-check --id 12",
            }
        ],
    }
    (inbox_dir / "2026-12-15.json").write_text(
        json.dumps(valid_payload, ensure_ascii=False), encoding="utf-8"
    )
    # Stale file (>7d old) excluded when days=7
    (inbox_dir / "2026-11-01.json").write_text(
        json.dumps({"utc_date": "2026-11-01", "promote_ready_cards": [{"name": "OLD_CARD"}]}),
        encoding="utf-8",
    )

    monkeypatch.setenv("TB_RESEARCH_INBOX_DIR", str(inbox_root))
    r_ok = client.get("/api/screens/research-inbox", params={"days": 7})
    assert r_ok.status_code == 200, r_ok.text
    b_ok = r_ok.json()
    assert b_ok["configured"] is True
    assert b_ok["oos_accessed"] is False
    assert [d["utc_date"] for d in b_ok["days"]] == ["2026-12-15"]
    assert len(b_ok["promote_ready_cards"]) == 1
    card = b_ok["promote_ready_cards"][0]
    assert card["name"] == "双均线防守动量 v7"
    assert card["metrics"]["dev_sharpe_b"] == pytest.approx(1.38)
    assert card["oos_accessed"] is False
    assert all(c["name"] != "SHOULD_NEVER_LOAD" for c in b_ok["promote_ready_cards"])


def test_three_layer_radar_verdict_combiner_dev_watchlist_zero_peek_and_alerts(tmp_path: Path):
    memo.clear()
    db_path = tmp_path / "radar_v7.sqlite"
    _seed_rich_dev_db(db_path)

    conn = db.connect(db_path, readonly=False)
    try:
        stamp = NOW.isoformat(timespec="seconds")
        # 2 promoted_verified strategies -> triggers portfolio_combiner equal_weight in radar!
        sid_p1 = _create_strategy(
            conn, key="v7_rad_p1", window=20, promote=True, seq_idx=0, objective="risk_adjusted"
        )
        sid_p2 = _create_strategy(
            conn, key="v7_rad_p2", window=45, promote=True, seq_idx=1, objective="drawdown"
        )
        # 1 pass_dev unpromoted strategy -> appears in top_dev_watchlist (strictly < 2022-12-01!)
        sid_dev = _create_strategy(
            conn,
            key="v7_rad_dev1",
            window=30,
            promote=False,
            with_pass_dev_trial=True,
            seq_idx=2,
            objective="dip_buy",
        )
        assert sid_p1 and sid_p2 and sid_dev

        # 2 published warning events (1 risk_warning + 1 bottom_fishing)
        warn_ev_id, bot_ev_id = _seed_published_warning_events(conn)

        # Macro catalysts: 1 recent high-importance (included), 1 low-importance (excluded)
        store.upsert_news_briefs(
            conn,
            [
                {
                    "dedup_hash": "d" * 64,
                    "scope": "macro",
                    "symbol": None,
                    "pillar": "credit",
                    "catalyst_type": "macro",
                    "sentiment": -1,
                    "importance": 3,
                    "title": "高收益债利差周内扩大 35bp",
                    "summary": "信用市场风险溢价上行，一级发行放缓。",
                    "tags_json": json.dumps(["credit"]),
                    "source_name": "MacroWire",
                    "source_url": "https://example.org/hy-oas",
                    "published_at": "2026-12-15T18:00:00Z",
                    "ingested_at": stamp,
                    "expires_at": "2027-03-15T18:00:00Z",
                },
                {
                    "dedup_hash": "e" * 64,
                    "scope": "macro",
                    "symbol": None,
                    "pillar": "rates",
                    "catalyst_type": "macro",
                    "sentiment": 0,
                    "importance": 1,
                    "title": "低重要性例行数据发布",
                    "summary": "importance=1 不应进入 macro_catalysts。",
                    "tags_json": json.dumps(["low"]),
                    "source_name": "MacroWire",
                    "source_url": "https://example.org/low",
                    "published_at": "2026-12-15T18:00:00Z",
                    "ingested_at": stamp,
                    "expires_at": "2027-03-15T18:00:00Z",
                },
            ],
        )

        # Layer 3 watchlist alert stock in `plan`: trigger hit + earnings <= 7d + 72h ticker brief
        f_alert = _synthetic_fundamentals(
            sector="Technology",
            industry="Semiconductors",
            eps_fy=(5.0, 6.0),
            rev_q_start=6e9,
            rev_q_end=7.5e9,
        )
        _seed_val_symbol(
            conn,
            "RAD_ALERT",
            [100.0] * 1260,
            f_alert,
            in_watchlist=False,
            dates_slice=_trading_days(1260),
        )
        store.insert_watchlist(conn, "RAD_ALERT", "plan", False, stamp)
        store.replace_earnings(conn, [("RAD_ALERT", "2026-12-19")], stamp)
        store.create_watchlist_trigger(
            conn,
            symbol="RAD_ALERT",
            metric="price",
            op="le",
            value=105.0,
            note="关键观察阈值",
            created_at=stamp,
        )
        store.upsert_news_briefs(
            conn,
            [
                {
                    "dedup_hash": "f" * 64,
                    "scope": "ticker",
                    "symbol": "RAD_ALERT",
                    "pillar": None,
                    "catalyst_type": "earnings",
                    "sentiment": 0,
                    "importance": 2,
                    "title": "RAD_ALERT 财报前瞻要点",
                    "summary": "市场聚焦毛利率与资本开支指引变化。",
                    "tags_json": json.dumps(["earnings"]),
                    "source_name": "Newswire",
                    "source_url": "https://example.org/rad-alert",
                    "published_at": "2026-12-15T12:00:00Z",
                    "ingested_at": stamp,
                    "expires_at": "2027-03-15T12:00:00Z",
                }
            ],
        )
        store.bump_generation(conn)
        conn.commit()

        app.dependency_overrides[get_read_conn] = lambda: conn
        app.dependency_overrides[get_now] = lambda: NOW
        try:
            client = TestClient(app)
            r1 = client.get("/api/screens/radar")
            assert r1.status_code == 200, r1.text
            body = r1.json()

            # Layer 1: daily_verdict synthesized via domain/radar_synthesis
            verdict = body["daily_verdict"]
            assert verdict is not None
            assert verdict["posture_code"] in {
                "offensive",
                "balanced",
                "cautious",
                "defensive",
            }
            assert isinstance(verdict["headline"], str) and len(verdict["headline"]) > 8
            for forbidden in ("买入", "卖出", "清仓", "满仓", "建议加仓", "建议减仓"):
                assert forbidden not in verdict["headline"]

            # Warning events carry pattern_kind (risk_warning vs bottom_fishing)
            we_by_id = {w["event"]["event_id"]: w for w in body["warning_events"]}
            assert we_by_id[warn_ev_id]["pattern_kind"] == "risk_warning"
            assert we_by_id[bot_ev_id]["pattern_kind"] == "bottom_fishing"

            # Layer 2: Promoted combiner across >= 2 promoted strategies
            assert len(body["promoted_strategies"]) == 2
            assert body["combined_exposure_pct"] is not None
            assert 0.0 <= body["combined_exposure_pct"] <= 100.0
            assert body["cash_weight"] is not None and 0.0 <= body["cash_weight"] <= 1.0
            assert isinstance(body["combined_symbol_weights"], dict)

            # Layer 2b: 0-peek-safe top_dev_watchlist
            dev_wl = body["top_dev_watchlist"]
            assert len(dev_wl) == 1
            d_item = dev_wl[0]
            assert d_item["strategy_id"] == sid_dev
            assert d_item["oos_sealed"] is True
            assert d_item["dev_cutoff_date"] < verify_core.FINAL_OOS_START
            assert d_item["dev_sharpe"] == pytest.approx(1.42)
            assert d_item["primary_symbol"] == "SPY"
            assert d_item["dev_exposure_pct"] is not None
            assert isinstance(d_item["block_badge"], str) and d_item["block_badge"]

            # Macro catalysts: external importance >= 2 within 72h FIRST, then Macro Calendar
            cats = body["macro_catalysts"]
            ext_cats = [c for c in cats if c["source_name"] != "Macro Calendar"]
            cal_cats = [c for c in cats if c["source_name"] == "Macro Calendar"]
            assert len(ext_cats) == 1
            assert cats[0]["title"].startswith("高收益债")
            assert len(cal_cats) >= 2 and all(c["id"] < 0 for c in cal_cats)

            # Layer 3: watchlist_alerts (trigger_hit + earnings_soon + ticker_catalyst)
            alerts = body["watchlist_alerts"]
            alert_kinds = {a["kind"] for a in alerts if a["symbol"] == "RAD_ALERT"}
            assert {"trigger_hit", "earnings_soon", "ticker_catalyst"} <= alert_kinds

            # 0-PEEK PROOF FOR `top_dev_watchlist`: shock all 2023+ OOS bars by 10x ->
            # `top_dev_watchlist` MUST stay BIT-FOR-BIT IDENTICAL!
            conn.execute(
                "UPDATE daily_bars SET open = open * 10, high = high * 10, "
                "low = low * 10, close = close * 10 WHERE date >= ?",
                (verify_core.FINAL_OOS_START,),
            )
            store.bump_generation(conn)
            conn.commit()
            memo.clear()

            r2 = client.get("/api/screens/radar")
            assert r2.status_code == 200
            assert r2.json()["top_dev_watchlist"] == dev_wl
        finally:
            app.dependency_overrides.clear()
    finally:
        conn.close()
