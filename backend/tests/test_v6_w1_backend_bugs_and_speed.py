"""Wave 1 Backend Slice regression, migration, pool, caching, and NumPy equivalence tests.

100% offline synthetic fixtures (zero network, zero touches to real `data/tradingboard.sqlite`).
Covers:
- B1: `breadth.CONSTITUENT_BAR_LIMIT == 520` gives full 252-day `ma200` and `net_new_high_52w`.
- B3: Protocol-version split-brain fix (`latest_trial` legacy fallback while promotion & OOS
  gates stay strictly locked fail-closed to `strategy-proto-v1.2`), plus ETag/304 caching on
  `/api/strategies/trials` and `/api/events/trials`.
- B5: Fast, batched, memo-cached `quick-fact` peer multiples with exact parity vs `analyze_symbol`
  and zero N+1 peer `analyze_symbol` calls.
- B6: `classify_business_model` distinguishes missing EPS (`None`) from unprofitable (`<= 0`).
- Migration #25 (`financial_facts` `WITHOUT ROWID` + `financial_concepts`): exact row-for-row
  v24 -> v25 upgrade fidelity, upsert PK stability, and fresh `schema_latest.sql` structural parity.
- Thread-local read-only SQLite connection pool (reuse, inode invalidation, WAL safety, pragmas).
- NumPy vectorized `stretch_scorecard` and `compute_breadth_history` exact equivalence (`< 1e-12`).
- `tb warm` warming `events_trials`, `strategies_trials`, `macro_charts`, and top tearsheets.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sqlite3
import sys
from collections import deque
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db
from app.cli import warm as warm_cli
from app.data import store
from app.deps import get_now
from app.domain import breadth as dom_breadth
from app.domain import edgar_facts as ef
from app.domain import market as dom_market
from app.domain import sectors as dom_sectors
from app.domain import share_basis as sb
from app.domain import strategy_spec as sp
from app.domain import valuation as dom_val
from app.domain import verify_core
from app.domain.bars import Bar
from app.main import app
from app.screens import breadth as breadth_screen_mod
from app.screens import memo
from app.screens import strategies as strat_screen

NOW = datetime(2026, 12, 15, 16, 0, tzinfo=UTC)


def _trading_days(count: int, end_day: date = date(2026, 12, 14)) -> list[str]:
    days: list[str] = []
    cur = end_day
    while len(days) < count:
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
    kind: str = "stock",
    name: str | None = None,
    volume: float = 10_000_000.0,
) -> None:
    store.upsert_instrument(conn, symbol, kind, name or symbol)
    bars = [
        Bar(d, c * 0.999, c * 1.01, c * 0.99, c, volume) for d, c in zip(days, closes, strict=True)
    ]
    store.upsert_bars(conn, symbol, bars, "synthetic", "2026-12-15T00:00:00+00:00")


def _seed_sec_facts(
    conn: sqlite3.Connection,
    symbol: str,
    as_of_day: str,
    *,
    q_rev: float = 15_000_000_000.0,
    q_ni: float = 3_000_000_000.0,
    shares: float = 1_000_000_000.0,
) -> None:
    cik = f"0000{abs(hash(symbol)) % 900000 + 100000}"
    end_anchor = date.fromisoformat(as_of_day) - timedelta(days=30)
    facts: list[ef.FinancialFact] = []
    for q in range(8):
        q_end = end_anchor - timedelta(days=91 * (7 - q))
        q_start = q_end - timedelta(days=89)
        filed = q_end + timedelta(days=20)
        accn = f"0001-{symbol}-Q{q:02d}"
        s_iso, e_iso, f_iso = q_start.isoformat(), q_end.isoformat(), filed.isoformat()
        for concept, val, unit, st in (
            ("Revenues", q_rev, "USD", s_iso),
            ("GrossProfit", q_rev * 0.6, "USD", s_iso),
            ("OperatingIncomeLoss", q_ni * 1.25, "USD", s_iso),
            ("NetIncomeLoss", q_ni, "USD", s_iso),
            ("EarningsPerShareDiluted", q_ni / shares, "USD/shares", s_iso),
            ("NetCashProvidedByUsedInOperatingActivities", q_ni * 1.3, "USD", s_iso),
            ("PaymentsToAcquirePropertyPlantAndEquipment", q_ni * 0.15, "USD", s_iso),
            ("WeightedAverageNumberOfDilutedSharesOutstanding", shares, "shares", s_iso),
            ("StockholdersEquity", q_rev * 2.0, "USD", ""),
            ("CashCashEquivalentsAndShortTermInvestments", q_rev * 1.2, "USD", ""),
            ("LongTermDebt", q_rev * 0.8, "USD", ""),
            ("EntityCommonStockSharesOutstanding", shares, "shares", ""),
        ):
            tax = "dei" if concept == "EntityCommonStockSharesOutstanding" else "us-gaap"
            facts.append(
                ef.FinancialFact(
                    symbol, cik, tax, concept, st, e_iso, val, unit, "10-Q", accn, f_iso
                )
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
        checked_at="2026-12-15T00:00:00+00:00",
        facts_synced_accn=facts[-1].accn,
        facts_synced_at="2026-12-15T00:00:00+00:00",
    )


@pytest.fixture
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "v6_w1.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    db.reset_init_cache()
    memo.clear()
    strat_screen.clear_strategy_dev_cache()
    app.dependency_overrides[get_now] = lambda: NOW
    db.init_db(db_file)
    yield db_file
    app.dependency_overrides.clear()
    memo.clear()
    strat_screen.clear_strategy_dev_cache()
    db.reset_init_cache()


# ---------------------------------------------------------------------------
# 1. B1 — Breadth constituent bar limit covers full 252-day MA200 & 52w H/L
# ---------------------------------------------------------------------------


def test_b1_breadth_constituent_bar_limit_populates_full_252_day_history(
    isolated_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert breadth_screen_mod.CONSTITUENT_BAR_LIMIT == 520
    days = _trading_days(520)
    syms = [f"B1S{i:02d}" for i in range(20)]
    conn = db.connect(isolated_env)
    try:
        _seed_bars(conn, "SPY", days, [400.0 + 0.1 * i for i in range(len(days))], kind="etf")
        for idx, sym in enumerate(syms):
            closes = [100.0 + (0.08 + 0.01 * (idx % 5)) * i for i in range(len(days))]
            _seed_bars(conn, sym, days, closes, kind="stock")
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()

    monkeypatch.setattr(breadth_screen_mod, "_spx_constituents", lambda: tuple(syms))
    with TestClient(app) as client:
        resp = client.get("/api/screens/breadth")
        assert resp.status_code == 200
        hist = resp.json()["history"]
        assert len(hist) == dom_breadth.HISTORY_DAYS == 252
        assert all(pt["gate_passed"] is True for pt in hist)
        assert all(pt["above_ema20_pct"] is not None for pt in hist)
        assert all(pt["above_ma50_pct"] is not None for pt in hist)
        assert all(pt["above_ma200_pct"] is not None for pt in hist)
        assert all(pt["net_new_high_52w"] is not None for pt in hist)


# ---------------------------------------------------------------------------
# 2. B3 — Protocol-version split-brain fix + fail-closed v1.2 promotion gate
# ---------------------------------------------------------------------------


def _sample_spec_dict(symbol: str = "SPY", window: int = 50) -> dict:
    return {
        "schema_version": "strategy/1",
        "name": f"B3 {symbol} SMA{window}",
        "description": "Synthetic strategy for B3 protocol tests",
        "category": "trend_following",
        "objective_enum": "risk_adjusted",
        "return_basis": "total_return",
        "universe": {"symbols": [symbol]},
        "regime": {
            "mode": "signal",
            "signal": {
                "type": "primitive",
                "kind": "close_above_sma",
                "symbol": symbol,
                "window": window,
            },
            "exposure_ladder": [0.0, 1.0],
        },
        "sizing": {"mode": "equal_weight"},
        "execution": {"fill_convention": "next_open", "cash_yield": "US3M"},
    }


def test_b3_legacy_latest_trial_hydration_keeps_promotion_strictly_v1_2_and_caches_trials(
    isolated_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TB_HUMAN_TOKEN", "human-b3-secret")
    monkeypatch.setenv("TB_AGENT_TOKEN", "agent-b3-secret")
    monkeypatch.setenv("TB_OOS_PEEK_POLICY", "human_only")

    days = _trading_days(1200)
    conn = db.connect(isolated_env)
    try:
        _seed_bars(conn, "SPY", days, [350.0 + 0.12 * i for i in range(len(days))], kind="etf")
        store.replace_dividends(
            conn, "SPY", days[0], days[-1], [(days[100], 1.0)], "synthetic", "2026-12-15T00:00:00Z"
        )
        store.upsert_series(
            conn, "US3M", [(d, 3.5) for d in days], "synthetic", "2026-12-15T00:00:00Z"
        )

        # Strategy 1: ONLY a legacy strategy-proto-v1.1 promotable trial
        spec_legacy = sp.parse_strategy_spec(_sample_spec_dict("SPY", 50))
        sh_legacy = spec_legacy.spec_hash()
        def_legacy = verify_core.canonical_json(strat_screen.spec_to_full_dict(spec_legacy))
        s_legacy = store.create_strategy_version(
            conn,
            key="b3_legacy_only",
            spec_hash=sh_legacy,
            definition_json=def_legacy,
            created_at="2026-10-01T00:00:00+00:00",
            status="backtested",
        )

        # Strategy 2: Legacy v1.0 trial AND newer v1.2 explore trial
        spec_both = sp.parse_strategy_spec(_sample_spec_dict("SPY", 100))
        sh_both = spec_both.spec_hash()
        def_both = verify_core.canonical_json(strat_screen.spec_to_full_dict(spec_both))
        s_both = store.create_strategy_version(
            conn,
            key="b3_upgraded_v12",
            spec_hash=sh_both,
            definition_json=def_both,
            created_at="2026-10-02T00:00:00+00:00",
            status="backtested",
        )

        py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
        fam = "strategy:risk_adjusted:EQUITY_SPX"
        lin_v11_exp = {
            "refs": [],
            "event_trials_watermark_id": 0,
            "event_trials_head_hash": None,
            "event_families": [],
            "strategy_family_trials_incl": 1,
            "n_trials_lineage": 1,
            "strategy_family_peeks_before": 0,
            "event_families_peeks_before": 0,
            "lineage_peeks_before": 0,
            "oos_start": verify_core.FINAL_OOS_START,
            "oos_scored_start": None,
            "embargo_sessions": 21,
        }
        store.insert_strategy_trial(
            conn,
            fields={
                "created_at": "2026-10-01T00:30:00+00:00",
                "engine_version": sp.STRATEGY_VERSION,
                "protocol_version": "strategy-proto-v1.1",
                "spec_hash": sh_legacy,
                "spec_json": def_legacy,
                "hypothesis_family": fam,
                "objective_enum": "risk_adjusted",
                "mode": "explore",
                "actor": "agent",
                "actor_id": "bot",
                "strategy_id": int(s_legacy["id"]),
                "data_fingerprint": "a" * 64,
                "data_tier": "tradeable_etf",
                "survivorship_unverified": 0,
                "dev_start": "2019-01-02",
                "dev_end": "2022-11-30",
                "oos_start": verify_core.FINAL_OOS_START,
                "oos_end": None,
                "n_sessions_dev": 900,
                "n_sessions_oos": None,
                "stat_obs": 1.4,
                "p_value": 0.01,
                "n_perm": 2000,
                "perm_seed": "seed-v11-exp",
                "is_first_for_hash": 1,
                "fdr_m": None,
                "fdr_threshold": None,
                "fdr_pass": None,
                "dev_pass": 1,
                "oos_pass": None,
                "oos_peek_count": 0,
                "verdict": "pass_dev",
                "evidence_grade": None,
                "lineage_json": verify_core.canonical_json(lin_v11_exp),
                "python_version": py_ver,
                "report_json": verify_core.canonical_json(
                    {
                        "verdict": "pass_dev",
                        "spec_hash": sh_legacy,
                        "mode": "explore",
                        "hypothesis_family": fam,
                    }
                ),
            },
        )
        lin_v11_prom = {
            **lin_v11_exp,
            "oos_scored_start": "2023-01-03",
        }
        store.insert_strategy_trial(
            conn,
            fields={
                "created_at": "2026-10-01T01:00:00+00:00",
                "engine_version": sp.STRATEGY_VERSION,
                "protocol_version": "strategy-proto-v1.1",
                "spec_hash": sh_legacy,
                "spec_json": def_legacy,
                "hypothesis_family": fam,
                "objective_enum": "risk_adjusted",
                "mode": "promote_check",
                "actor": "human",
                "actor_id": "tester",
                "strategy_id": int(s_legacy["id"]),
                "data_fingerprint": "a" * 64,
                "data_tier": "tradeable_etf",
                "survivorship_unverified": 0,
                "dev_start": "2019-01-02",
                "dev_end": "2022-11-30",
                "oos_start": verify_core.FINAL_OOS_START,
                "oos_end": "2026-12-01",
                "n_sessions_dev": 900,
                "n_sessions_oos": 700,
                "stat_obs": 1.4,
                "p_value": 0.01,
                "n_perm": 2000,
                "perm_seed": "seed-v11",
                "is_first_for_hash": 0,
                "fdr_m": 1,
                "fdr_threshold": 0.10,
                "fdr_pass": 1,
                "dev_pass": 1,
                "oos_pass": 1,
                "oos_peek_count": 1,
                "verdict": "promotable",
                "evidence_grade": "dev_significant_oos_consistent",
                "lineage_json": verify_core.canonical_json(lin_v11_prom),
                "python_version": py_ver,
                "report_json": verify_core.canonical_json(
                    {
                        "verdict": "promotable",
                        "spec_hash": sh_legacy,
                        "mode": "promote_check",
                        "hypothesis_family": fam,
                    }
                ),
            },
        )
        lin_v10 = {
            "refs": [],
            "event_trials_watermark_id": 0,
            "event_trials_head_hash": None,
            "event_families": [],
            "strategy_family_trials_incl": 1,
            "n_trials_lineage": 1,
            "strategy_family_peeks_before": 1,
            "event_families_peeks_before": 0,
            "lineage_peeks_before": 1,
            "oos_start": verify_core.FINAL_OOS_START,
            "oos_scored_start": None,
            "embargo_sessions": sp.effective_embargo_sessions_for_protocol(
                spec_both, "strategy-proto-v1.0"
            ),
        }
        store.insert_strategy_trial(
            conn,
            fields={
                "created_at": "2026-10-02T01:00:00+00:00",
                "engine_version": sp.STRATEGY_VERSION,
                "protocol_version": "strategy-proto-v1.0",
                "spec_hash": sh_both,
                "spec_json": def_both,
                "hypothesis_family": fam,
                "objective_enum": "risk_adjusted",
                "mode": "explore",
                "actor": "agent",
                "actor_id": "bot",
                "strategy_id": int(s_both["id"]),
                "data_fingerprint": "b" * 64,
                "data_tier": "tradeable_etf",
                "survivorship_unverified": 0,
                "dev_start": "2019-01-02",
                "dev_end": "2022-11-30",
                "oos_start": verify_core.FINAL_OOS_START,
                "oos_end": None,
                "n_sessions_dev": 900,
                "n_sessions_oos": None,
                "stat_obs": 0.9,
                "p_value": 0.08,
                "n_perm": 2000,
                "perm_seed": "seed-v10",
                "is_first_for_hash": 1,
                "fdr_m": None,
                "fdr_threshold": None,
                "fdr_pass": None,
                "dev_pass": 0,
                "oos_pass": None,
                "oos_peek_count": 1,
                "verdict": "fail_dev",
                "evidence_grade": None,
                "lineage_json": verify_core.canonical_json(lin_v10),
                "python_version": py_ver,
                "report_json": verify_core.canonical_json(
                    {
                        "verdict": "fail_dev",
                        "spec_hash": sh_both,
                        "mode": "explore",
                        "hypothesis_family": fam,
                    }
                ),
            },
        )
        lin_v12 = store.compute_strategy_lineage_snapshot(
            conn,
            spec_json=def_both,
            hypothesis_family=fam,
            protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
            spec_hash=sh_both,
            is_new_first_for_hash=True,
            oos_start=verify_core.FINAL_OOS_START,
            oos_scored_start=None,
        )
        store.insert_strategy_trial(
            conn,
            fields={
                "created_at": "2026-12-01T01:00:00+00:00",
                "engine_version": sp.STRATEGY_VERSION,
                "protocol_version": sp.STRATEGY_PROTOCOL_VERSION,
                "spec_hash": sh_both,
                "spec_json": def_both,
                "hypothesis_family": fam,
                "objective_enum": "risk_adjusted",
                "mode": "explore",
                "actor": "agent",
                "actor_id": "bot",
                "strategy_id": int(s_both["id"]),
                "data_fingerprint": "c" * 64,
                "data_tier": "tradeable_etf",
                "survivorship_unverified": 0,
                "dev_start": "2019-01-02",
                "dev_end": "2022-11-30",
                "oos_start": verify_core.FINAL_OOS_START,
                "oos_end": None,
                "n_sessions_dev": 900,
                "n_sessions_oos": None,
                "stat_obs": 1.3,
                "p_value": 0.02,
                "n_perm": 2000,
                "perm_seed": "seed-v12",
                "is_first_for_hash": 1,
                "fdr_m": None,
                "fdr_threshold": None,
                "fdr_pass": None,
                "dev_pass": 1,
                "oos_pass": None,
                "oos_peek_count": 1,
                "verdict": "pass_dev",
                "evidence_grade": None,
                "lineage_json": verify_core.canonical_json(lin_v12),
                "python_version": py_ver,
                "report_json": verify_core.canonical_json(
                    {
                        "verdict": "pass_dev",
                        "spec_hash": sh_both,
                        "mode": "explore",
                        "hypothesis_family": fam,
                        "n_sessions_dev": 900,
                        "min_trl_sessions": 400.0,
                        "min_trl_passed": True,
                        "regime_collapse_detected": False,
                    }
                ),
            },
        )
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()

    with TestClient(app) as client:
        # 1) List hydration populates legacy `latest_trial` while keeping promotion strictly locked!
        r_list = client.get("/api/strategies")
        assert r_list.status_code == 200
        by_key = {it["key"]: it for it in r_list.json()["items"]}

        leg = by_key["b3_legacy_only"]
        assert leg["latest_trial"] is not None
        assert leg["latest_trial"]["protocol_version"] == "strategy-proto-v1.1"
        assert leg["latest_trial"]["verdict"] == "promotable"
        assert leg["promotable_trial_id"] is None
        assert leg["promote_eligible"] is False

        upg = by_key["b3_upgraded_v12"]
        assert upg["latest_trial"] is not None
        assert upg["latest_trial"]["protocol_version"] == sp.STRATEGY_PROTOCOL_VERSION
        assert upg["latest_trial"]["verdict"] == "pass_dev"

        # 2) Single GET /api/strategies/{id} matches list hydration
        r_one = client.get(f"/api/strategies/{leg['id']}")
        assert r_one.status_code == 200
        assert r_one.json()["latest_trial"]["protocol_version"] == "strategy-proto-v1.1"
        assert r_one.json()["promotable_trial_id"] is None

        # 3) Attempting to promote legacy-only strategy MUST FAIL CLOSED (HTTP 409)
        r_prom = client.post(
            f"/api/strategies/{leg['id']}/promote",
            headers={"X-TB-Human-Token": "human-b3-secret"},
        )
        assert r_prom.status_code == 409

        # 4) GET /api/strategies/trials returns all versions by default + caches with ETag/304,
        #    while explicit ?protocol_version=strategy-proto-v1.2 filters strictly to v1.2,
        #    and live FDR stays strictly isolated to v1.2 (1 family / 1 v1.2 spec).
        r_tr = client.get("/api/strategies/trials")
        assert r_tr.status_code == 200
        assert "etag" in r_tr.headers
        body_tr = r_tr.json()
        assert len(body_tr["trials"]) == 4
        assert {t["protocol_version"] for t in body_tr["trials"]} == {
            "strategy-proto-v1.0",
            "strategy-proto-v1.1",
            "strategy-proto-v1.2",
        }
        assert body_tr["chain_valid"] is True, body_tr["chain_errors"]
        assert body_tr["fdr_m_families"] == 1
        assert (
            client.get(
                "/api/strategies/trials", headers={"If-None-Match": r_tr.headers["etag"]}
            ).status_code
            == 304
        )
        r_tr_v12 = client.get(
            "/api/strategies/trials", params={"protocol_version": sp.STRATEGY_PROTOCOL_VERSION}
        )
        assert r_tr_v12.status_code == 200
        assert len(r_tr_v12.json()["trials"]) == 1
        assert r_tr_v12.json()["trials"][0]["protocol_version"] == sp.STRATEGY_PROTOCOL_VERSION

        # 5) GET /api/events/trials caches with ETag/304 cleanly too
        r_ev_tr = client.get("/api/events/trials")
        assert r_ev_tr.status_code == 200
        assert "etag" in r_ev_tr.headers
        assert (
            client.get(
                "/api/events/trials", headers={"If-None-Match": r_ev_tr.headers["etag"]}
            ).status_code
            == 304
        )


# ---------------------------------------------------------------------------
# 3. B5 — Quick-Fact lightweight peer multiples parity & zero peer analyze_symbol
# ---------------------------------------------------------------------------


def test_b5_quick_fact_skips_peer_analyze_symbol_and_matches_exact_multiples(
    isolated_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    days = _trading_days(620)
    conn = db.connect(isolated_env)
    try:
        _seed_bars(conn, "US10Y", days, [4.25] * len(days), kind="rate")
        for sym, base, rev, ni in (
            ("AAPL", 180.0, 90e9, 25e9),
            ("MSFT", 380.0, 65e9, 22e9),
            ("NVDA", 120.0, 35e9, 18e9),
            ("AVGO", 160.0, 14e9, 4e9),
        ):
            _seed_bars(
                conn,
                sym,
                days,
                [base + 0.15 * i for i in range(len(days))],
                kind="stock",
                name=f"{sym} Inc.",
            )
            _seed_sec_facts(conn, sym, days[-1], q_rev=rev, q_ni=ni)
        store.bump_generation(conn)
        conn.commit()

        # Verify exact parity between compute_quick_multiples and analyze_symbol for MSFT
        msft_bars = store.get_bars(conn, "MSFT")
        msft_facts = store.get_financial_facts(conn, "MSFT")
        msft_sub = store.get_edgar_submission(conn, "MSFT")
        basis = sb.infer_share_basis(msft_facts, latest_bar_date=msft_bars[-1].date)
        bundle = ef.facts_to_valuation_fundamentals(
            msft_facts,
            as_of=None,
            submission=dict(msft_sub) if msft_sub is not None else None,
            share_basis=basis,
        )
        full = dom_val.analyze_symbol(
            symbol="MSFT",
            name="MSFT Inc.",
            bars=msft_bars,
            fundamentals=bundle.fundamentals,
            share_basis=basis,
        )
        fast_pe, fast_ev_sales = dom_val.compute_quick_multiples(
            latest_bar=msft_bars[-1],
            listed_days=len(msft_bars),
            fundamentals=bundle.fundamentals,
            share_basis=basis,
        )
        assert fast_pe == full.ttm_pe
        assert fast_ev_sales == full.ev_sales_ttm
    finally:
        conn.close()

    # Verify HTTP /api/screens/quick-fact/AAPL calls analyze_symbol ONLY ONCE (never on peers!)
    analyze_calls: list[str] = []
    orig_analyze = dom_val.analyze_symbol

    def spy_analyze(*args, **kwargs):
        analyze_calls.append(str(kwargs.get("symbol", "")))
        return orig_analyze(*args, **kwargs)

    monkeypatch.setattr(dom_val, "analyze_symbol", spy_analyze)
    with TestClient(app) as client:
        r = client.get("/api/screens/quick-fact/AAPL")
        assert r.status_code == 200
        body = r.json()
        assert analyze_calls == ["AAPL"]
        assert len(body["checkup_chips"]) == 4
        assert any(c["status"] == "pass" for c in body["checkup_chips"])
        peers_by_sym = {p["symbol"]: p for p in body["auto_peers"]}
        assert "MSFT" in peers_by_sym
        assert peers_by_sym["MSFT"]["pe"] == pytest.approx(round(full.ttm_pe or 0.0, 2))
        assert peers_by_sym["MSFT"]["ev_sales"] == pytest.approx(round(full.ev_sales_ttm or 0.0, 2))


# ---------------------------------------------------------------------------
# 4. B6 — Mature stocks with missing EPS must NOT be misclassified as "new"
# ---------------------------------------------------------------------------


def test_b6_classify_business_model_distinguishes_missing_eps_from_unprofitable() -> None:
    # Mature stock with all-None EPS falls through cleanly to growth / cycle / saas_capex
    m_growth, reason_g = dom_val.classify_business_model(
        listed_days=1000,
        eps_ttm=None,
        eps_fy1=None,
        eps_fy2=None,
        revenue_yoy_pct=None,
        capex_to_revenue_pct=None,
        sector="Technology",
        industry="Consumer Electronics",
    )
    assert m_growth == "growth"
    assert "暂缺" in reason_g

    m_cycle, _ = dom_val.classify_business_model(
        listed_days=1000,
        eps_ttm=None,
        eps_fy1=None,
        eps_fy2=None,
        revenue_yoy_pct=None,
        capex_to_revenue_pct=None,
        sector="Energy",
        industry="Oil & Gas Integrated",
    )
    assert m_cycle == "cycle"

    m_saas, _ = dom_val.classify_business_model(
        listed_days=1000,
        eps_ttm=None,
        eps_fy1=None,
        eps_fy2=None,
        revenue_yoy_pct=25.0,
        capex_to_revenue_pct=6.0,
        sector="Technology",
        industry="Software - Infrastructure",
    )
    assert m_saas == "saas_capex"

    # Genuinely unprofitable mature stock (known EPS <= 0) STILL classifies as "new"
    m_loss, _ = dom_val.classify_business_model(
        listed_days=1000,
        eps_ttm=-0.5,
        eps_fy1=None,
        eps_fy2=None,
        revenue_yoy_pct=10.0,
        capex_to_revenue_pct=5.0,
        sector="Technology",
        industry="Software",
    )
    assert m_loss == "new"

    # Newly listed (< 2y) STILL classifies as "new" even when EPS is missing
    m_ipo, _ = dom_val.classify_business_model(
        listed_days=200,
        eps_ttm=None,
        eps_fy1=None,
        eps_fy2=None,
        revenue_yoy_pct=None,
        capex_to_revenue_pct=None,
        sector="Technology",
        industry="Consumer Electronics",
    )
    assert m_ipo == "new"


# ---------------------------------------------------------------------------
# 5. Migration #24 -> #25 Fidelity & Fresh `schema_latest.sql` Structural Parity
# ---------------------------------------------------------------------------


def test_migration_24_to_25_preserves_financial_facts_row_for_row_and_matches_fresh_schema(
    tmp_path: Path,
) -> None:
    v24_file = tmp_path / "v24_upgrade.sqlite"
    raw = sqlite3.connect(v24_file)
    try:
        raw.executescript(db.SCHEMA.read_text(encoding="utf-8"))
        for idx, script in enumerate(db.MIGRATIONS[:24], start=1):
            raw.executescript(f"BEGIN; {script} PRAGMA user_version = {idx}; COMMIT;")
        assert raw.execute("PRAGMA user_version").fetchone()[0] == 24

        seed_rows = [
            (
                "AAPL",
                "0000320193",
                "us-gaap",
                "Revenues",
                "2025-07-01",
                "2025-09-30",
                95e9,
                "USD",
                "10-K",
                "0001-25-001",
                "2025-11-01",
            ),
            (
                "AAPL",
                "0000320193",
                "us-gaap",
                "Revenues",
                "2025-07-01",
                "2025-09-30",
                95.5e9,
                "USD",
                "10-K/A",
                "0001-25-002",
                "2025-11-15",
            ),
            (
                "AAPL",
                "0000320193",
                "dei",
                "EntityCommonStockSharesOutstanding",
                "",
                "2025-10-18",
                15.1e9,
                "shares",
                "10-K",
                "0001-25-001",
                "2025-11-01",
            ),
            (
                "SYN_IFRS",
                "0000999999",
                "ifrs-full",
                "Revenues",
                "2025-01-01",
                "2025-12-31",
                12e9,
                "USD",
                "20-F",
                "0009-25-001",
                "2026-03-01",
            ),
        ]
        raw.executemany(
            "INSERT INTO financial_facts ("
            "symbol, cik, taxonomy, concept, start_date, end_date, value, unit, form, accn, filed"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            seed_rows,
        )
        raw.commit()
    finally:
        raw.close()

    # Upgrade v24 -> v30 via normal db.connect (and verify idempotency)
    conn = db.connect(v24_file)
    try:
        db._ensure_schema(conn, memory=False)
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 32
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []

        ddl = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'financial_facts'"
        ).fetchone()[0]
        assert "WITHOUT ROWID" in ddl.upper()

        # Exact row-for-row fidelity via store APIs (including PIT as_of & multi-taxonomy filter)
        aapl_all = store.get_financial_facts(conn, "AAPL")
        assert len(aapl_all) == 3
        aapl_pit = store.get_financial_facts(conn, "AAPL", as_of="2025-11-05")
        assert len(aapl_pit) == 2
        assert all(f.filed <= "2025-11-05" for f in aapl_pit)

        rev_map = store.list_financial_facts_for_symbols(
            conn, ["AAPL", "SYN_IFRS"], concepts=["Revenues"]
        )
        assert len(rev_map["AAPL"]) == 2
        assert len(rev_map["SYN_IFRS"]) == 1
        assert rev_map["SYN_IFRS"][0].taxonomy == "ifrs-full"

        # Upsert with updated `filed` on existing PK MUST update in-place (zero duplicate rows!)
        store.upsert_financial_facts(
            conn,
            [
                ef.FinancialFact(
                    "AAPL",
                    "0000320193",
                    "us-gaap",
                    "Revenues",
                    "2025-07-01",
                    "2025-09-30",
                    96.0e9,
                    "USD",
                    "10-K",
                    "0001-25-001",
                    "2025-11-02",
                )
            ],
        )
        conn.commit()
        aapl_after = store.get_financial_facts(conn, "AAPL")
        assert len(aapl_after) == 3
        updated = next(f for f in aapl_after if f.accn == "0001-25-001" and f.concept == "Revenues")
        assert updated.value == pytest.approx(96.0e9)
        assert updated.filed == "2025-11-02"

        # Verify 100% structural parity between upgraded DB and fresh `schema_latest.sql` DB
        fresh = db.connect(":memory:")
        try:

            def _schema_snap(c: sqlite3.Connection):
                ver = c.execute("PRAGMA user_version").fetchone()[0]
                gen = store.read_generation(c)
                objs = c.execute(
                    "SELECT type, name, tbl_name, sql FROM sqlite_master "
                    "WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%' "
                    "ORDER BY type, name"
                ).fetchall()
                return ver, gen, [tuple(r) for r in objs]

            assert _schema_snap(fresh) == _schema_snap(conn)
        finally:
            fresh.close()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 6. SQLite Thread-Local Read Pool & Pragmas Safety
# ---------------------------------------------------------------------------


def test_sqlite_read_pool_reuses_conn_handles_inode_change_and_enforces_pragmas(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert db.READ_MMAP_BYTES == 1073741824
    db_file = tmp_path / "pool_test.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    db.reset_init_cache()
    try:
        rw = db.connect(db_file, readonly=False)
        try:
            assert rw.execute("PRAGMA synchronous").fetchone()[0] == 1  # NORMAL
            assert rw.execute("PRAGMA foreign_keys").fetchone()[0] == 1
            store.upsert_instrument(rw, "SPY", "etf", "SPY")
            rw.commit()
        finally:
            rw.close()

        # Sequential borrows on same thread reuse the exact same pooled read connection!
        gen1 = db.get_read_conn()
        c1 = next(gen1)
        assert c1.execute("PRAGMA query_only").fetchone()[0] == 1
        assert c1.execute("SELECT COUNT(*) FROM instruments").fetchone()[0] == 1
        with pytest.raises(StopIteration):
            next(gen1)

        gen2 = db.get_read_conn()
        c2 = next(gen2)
        assert c2 is c1
        with pytest.raises(StopIteration):
            next(gen2)

        # Delete & recreate DB file at same path (new inode) -> pool MUST NOT reuse stale FD!
        db_file.unlink()
        for suffix in ("-wal", "-shm"):
            side = Path(str(db_file) + suffix)
            if side.exists():
                side.unlink()
            else:
                pass
        db.init_db(db_file)

        gen3 = db.get_read_conn()
        c3 = next(gen3)
        assert c3 is not c1
        assert c3.execute("SELECT COUNT(*) FROM instruments").fetchone()[0] == 0
        with pytest.raises(StopIteration):
            next(gen3)

        db.optimize_db(db_file)
    finally:
        db.reset_init_cache()


# ---------------------------------------------------------------------------
# 7. NumPy Vectorization Equivalence (`stretch_scorecard` & `compute_breadth_history`)
# ---------------------------------------------------------------------------


def _ref_compute_breadth_history(
    constituents: list[str],
    bars_by_symbol: dict[str, list[Bar]],
    session_dates: list[str],
    limit: int = dom_breadth.HISTORY_DAYS,
) -> list[dom_breadth.BreadthHistoryPoint]:
    target_days = list(session_dates[-limit:])
    wanted = set(target_days)
    last_day = target_days[-1]
    total = len(constituents)
    aligned = {d: 0 for d in target_days}
    e20 = {d: 0 for d in target_days}
    a20 = {d: 0 for d in target_days}
    e50 = {d: 0 for d in target_days}
    a50 = {d: 0 for d in target_days}
    e200 = {d: 0 for d in target_days}
    a200 = {d: 0 for d in target_days}
    e52 = {d: 0 for d in target_days}
    h52 = {d: 0 for d in target_days}
    l52 = {d: 0 for d in target_days}
    alpha20 = 2.0 / (dom_breadth.EMA20_WINDOW + 1)
    for sym in constituents:
        pts = [b for b in bars_by_symbol.get(sym, ()) if b.date <= last_day]
        ema_val = 0.0
        prefix = [0.0]
        max_dq: deque[tuple[int, float]] = deque()
        min_dq: deque[tuple[int, float]] = deque()
        for i, bar in enumerate(pts):
            close = bar.close
            ema_val = close if i == 0 else alpha20 * close + (1.0 - alpha20) * ema_val
            prefix.append(prefix[-1] + close)
            while max_dq and max_dq[-1][1] <= bar.high:
                max_dq.pop()
            max_dq.append((i, bar.high))
            if max_dq[0][0] <= i - dom_breadth.HIGH_LOW_WINDOW:
                max_dq.popleft()
            else:
                pass
            while min_dq and min_dq[-1][1] >= bar.low:
                min_dq.pop()
            min_dq.append((i, bar.low))
            if min_dq[0][0] <= i - dom_breadth.HIGH_LOW_WINDOW:
                min_dq.popleft()
            else:
                pass
            if bar.date not in wanted:
                continue
            else:
                pass
            n = i + 1
            aligned[bar.date] += 1
            if n >= dom_breadth.EMA20_WINDOW:
                e20[bar.date] += 1
                if close > ema_val:
                    a20[bar.date] += 1
                else:
                    pass
            else:
                pass
            if n >= dom_breadth.MA50_WINDOW:
                e50[bar.date] += 1
                if (
                    close
                    > (prefix[n] - prefix[n - dom_breadth.MA50_WINDOW]) / dom_breadth.MA50_WINDOW
                ):
                    a50[bar.date] += 1
                else:
                    pass
            else:
                pass
            if n >= dom_breadth.MA200_WINDOW:
                e200[bar.date] += 1
                if (
                    close
                    > (prefix[n] - prefix[n - dom_breadth.MA200_WINDOW]) / dom_breadth.MA200_WINDOW
                ):
                    a200[bar.date] += 1
                else:
                    pass
            else:
                pass
            if n >= dom_breadth.HIGH_LOW_WINDOW:
                e52[bar.date] += 1
                if bar.high >= max_dq[0][1]:
                    h52[bar.date] += 1
                else:
                    pass
                if bar.low <= min_dq[0][1]:
                    l52[bar.date] += 1
                else:
                    pass
            else:
                pass
    out: list[dom_breadth.BreadthHistoryPoint] = []
    for d in target_days:
        cov = dom_breadth._coverage(total, aligned[d])
        if not cov.gate_passed:
            out.append(
                dom_breadth.BreadthHistoryPoint(d, cov.coverage_pct, False, None, None, None, None)
            )
            continue
        else:
            pass
        p20 = (
            round(100.0 * a20[d] / e20[d], 2)
            if dom_breadth._metric_gate_ok(e20[d], total)
            else None
        )
        p50 = (
            round(100.0 * a50[d] / e50[d], 2)
            if dom_breadth._metric_gate_ok(e50[d], total)
            else None
        )
        p200 = (
            round(100.0 * a200[d] / e200[d], 2)
            if dom_breadth._metric_gate_ok(e200[d], total)
            else None
        )
        net = h52[d] - l52[d] if dom_breadth._metric_gate_ok(e52[d], total) else None
        out.append(dom_breadth.BreadthHistoryPoint(d, cov.coverage_pct, True, p20, p50, p200, net))
    return out


def test_numpy_breadth_history_matches_reference_exactly() -> None:
    rng = random.Random(20261215)
    days = _trading_days(520)
    syms = [f"EQ{i:02d}" for i in range(30)]
    bars_map: dict[str, list[Bar]] = {}
    for idx, sym in enumerate(syms):
        p = 50.0 + idx * 3.0
        seq: list[Bar] = []
        # Include 1 short-history symbol and 1 gap day to test eligibility boundaries
        start_i = 280 if idx == 0 else 0
        for i in range(start_i, len(days)):
            if idx == 1 and i == 400:
                continue
            else:
                pass
            p *= math.exp(rng.gauss(0.0002, 0.015))
            seq.append(Bar(days[i], p, p * 1.012, p * 0.988, p, 1e6))
        bars_map[sym] = seq

    ref = _ref_compute_breadth_history(syms, bars_map, days[-252:], limit=252)
    vec = dom_breadth.compute_breadth_history(syms, bars_map, days[-252:], limit=252)
    assert vec == ref


def test_numpy_stretch_scorecard_matches_exact_formulas_within_1e_12() -> None:
    import statistics

    rng = random.Random(20261215)
    days = _trading_days(800)
    spy_vals = [400.0]
    for _ in range(len(days) - 1):
        spy_vals.append(spy_vals[-1] * math.exp(rng.gauss(0.0003, 0.009)))
    spy = list(zip(days, spy_vals, strict=True))

    for trial_idx, base_price in enumerate((10.0, 250.0, 5000.0)):
        vals = [base_price]
        for _ in range(len(days) - 1):
            vals.append(vals[-1] * math.exp(rng.gauss(0.0004, 0.014 + 0.002 * trial_idx)))
        # Insert an early invalid hole outside trailing 200d window to exercise mask boundaries
        corrupted = list(vals)
        corrupted[100] = -5.0
        series = list(zip(days, corrupted, strict=True))

        sc = dom_sectors.stretch_scorecard(series, spy)
        last = vals[-1]
        ma50 = statistics.fmean(vals[-50:])
        ma200 = statistics.fmean(vals[-200:])
        sd200 = statistics.pstdev(vals[-200:])
        lrets = [math.log(vals[i] / vals[i - 1]) for i in range(len(vals) - 60, len(vals))]
        sd20 = statistics.stdev(lrets[-20:])
        sd60 = statistics.stdev(lrets)

        assert abs((sc.ext50_pct or 0.0) - round((last / ma50 - 1.0) * 100.0, 2)) < 1e-12
        assert abs((sc.ext200_pct or 0.0) - round((last / ma200 - 1.0) * 100.0, 2)) < 1e-12
        assert abs((sc.sigma_200d or 0.0) - round((last - ma200) / sd200, 2)) < 1e-12
        assert abs((sc.rv20_pct or 0.0) - round(sd20 * math.sqrt(252.0) * 100.0, 2)) < 1e-12
        assert abs((sc.rv20_rv60_ratio or 0.0) - round(sd20 / sd60, 3)) < 1e-12
        # Verify exact match with domain.market.rolling_excess
        ref_ex = dom_market.rolling_excess(
            [(d, v) for d, v in series if v > 0.0], spy, dom_sectors.STRETCH_REL63_WINDOW
        )
        assert abs((sc.rel63_pct or 0.0) - round(ref_ex[-1][1], 2)) < 1e-12


# ---------------------------------------------------------------------------
# 8. `tb warm` Warms Trials, Macro Charts & Bounded Top Strategy Tearsheets
# ---------------------------------------------------------------------------


def test_tb_warm_warms_trials_macro_charts_and_top_strategy_tearsheets(isolated_env: Path) -> None:
    days = _trading_days(1600)
    conn = db.connect(isolated_env)
    try:
        _seed_bars(conn, "SPY", days, [350.0 + 0.1 * i for i in range(len(days))], kind="etf")
        _seed_bars(conn, "XLK", days, [150.0 + 0.12 * i for i in range(len(days))], kind="etf")
        store.replace_dividends(
            conn, "SPY", days[0], days[-1], [(days[100], 0.5)], "synthetic", "2026-12-15T00:00:00Z"
        )
        store.upsert_series(
            conn, "US3M", [(d, 3.0) for d in days], "synthetic", "2026-12-15T00:00:00Z"
        )
        spec = sp.parse_strategy_spec(_sample_spec_dict("SPY", 50))
        s_row = store.create_strategy_version(
            conn,
            key="warm_bt_strat",
            spec_hash=spec.spec_hash(),
            definition_json=json.dumps(strat_screen.spec_to_full_dict(spec)),
            created_at="2026-12-01T00:00:00+00:00",
            status="backtested",
        )
        sid = int(s_row["id"])
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()

    with TestClient(app) as tc:
        ns = argparse.Namespace(base="http://testserver", timeout=30.0, format="json")
        _, data, warnings, all_ok = warm_cli.run_warm(ns, client=tc)

    assert all_ok is True
    assert warnings == []
    names = {s["screen"] for s in data["screens"]}
    assert "events_trials" in names
    assert "strategies_trials" in names
    assert "macro_charts" in names
    assert f"strategy_tearsheet_{sid}" in names
    ts_entry = next(s for s in data["screens"] if s["screen"] == f"strategy_tearsheet_{sid}")
    assert ts_entry["ok"] is True and ts_entry["status"] == 200
