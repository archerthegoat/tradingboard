"""Comprehensive offline unit & integration tests for TradingBoard v8.0 Wave 1 (Migration #28):
1. Migration #28 (user_version=28) exact parity vs schema_latest.sql, v27->v28 live upgrade,
   preserved frozen ledger chains & NEWS_* immutability triggers, and new table CHECK gates.
2. Store CRUD for watchlist_triggers updates/batches, pinned_portfolio_presets, sector_playbooks,
   and valuation_dossiers pending_review/decide lifecycle.
3. Watchlist Triggers HTTP API (new metrics, PATCH, transactional POST /batch) & privacy/auth.
4. CLI `tb watchlist triggers {list|add|patch|rm}` (`--db`, `--api`, `--dry-run`, `--format md`).
5. Buy-Side Research pending_review dossier flow (`PUT submit_as_pending`, `GET /pending`,
   `POST /{symbol}/decide`) with strict anti-hallucination grounding & memo invalidation.
6. Sector Playbooks HTTP API (`GET/PUT /api/research/playbooks`, `POST .../decide`).
"""

from __future__ import annotations

import copy
import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import cli as tb_cli
from app import db
from app.cli.transport import ApiClient
from app.data import store
from app.deps import get_now
from app.domain.bars import Bar
from app.domain.edgar_facts import FinancialFact
from app.main import app as main_app
from app.screens import memo

NOW = datetime(2026, 12, 18, 15, 30, tzinfo=UTC)
AUTH_HEADERS = {"X-TB-Agent-Token": "agent-secret-v8"}


def _seed_bars(
    conn: sqlite3.Connection,
    symbol: str,
    *,
    close_px: float = 150.0,
    count: int = 35,
    kind: str = "stock",
) -> None:
    store.upsert_instrument(conn, symbol, kind, symbol)
    start = datetime(2026, 10, 1, tzinfo=UTC).date()
    bars: list[Bar] = []
    cur = start
    while len(bars) < count:
        if cur.weekday() < 5:
            bars.append(
                Bar(cur.isoformat(), close_px, close_px + 1.0, close_px - 1.0, close_px, 1e6)
            )
        else:
            pass
        cur += timedelta(days=1)
    store.upsert_bars(conn, symbol, bars, "synthetic", NOW.isoformat(timespec="seconds"))


def _seed_grounded_stock(conn: sqlite3.Connection, symbol: str = "STOCK_V8") -> None:
    """Seed minimal synthetic bars + SEC facts so grounding verification sees live metrics."""
    _seed_bars(conn, symbol, close_px=150.0, count=40, kind="stock")
    facts = [
        (
            "us-gaap",
            "Revenues",
            "2026-07-01",
            "2026-09-30",
            5_500_000_000.0,
            "USD",
            "10-Q",
            "0001-26-001",
            "2026-10-25",
        ),
        (
            "us-gaap",
            "Revenues",
            "2026-04-01",
            "2026-06-30",
            5_500_000_000.0,
            "USD",
            "10-Q",
            "0001-26-002",
            "2026-07-25",
        ),
        (
            "us-gaap",
            "Revenues",
            "2026-01-01",
            "2026-03-31",
            5_500_000_000.0,
            "USD",
            "10-Q",
            "0001-26-003",
            "2026-04-25",
        ),
        (
            "us-gaap",
            "Revenues",
            "2025-10-01",
            "2025-12-31",
            5_500_000_000.0,
            "USD",
            "10-K",
            "0001-26-004",
            "2026-02-10",
        ),
        (
            "us-gaap",
            "GrossProfit",
            "2026-07-01",
            "2026-09-30",
            3_300_000_000.0,
            "USD",
            "10-Q",
            "0001-26-001",
            "2026-10-25",
        ),
        (
            "us-gaap",
            "GrossProfit",
            "2026-04-01",
            "2026-06-30",
            3_300_000_000.0,
            "USD",
            "10-Q",
            "0001-26-002",
            "2026-07-25",
        ),
        (
            "us-gaap",
            "GrossProfit",
            "2026-01-01",
            "2026-03-31",
            3_300_000_000.0,
            "USD",
            "10-Q",
            "0001-26-003",
            "2026-04-25",
        ),
        (
            "us-gaap",
            "GrossProfit",
            "2025-10-01",
            "2025-12-31",
            3_300_000_000.0,
            "USD",
            "10-K",
            "0001-26-004",
            "2026-02-10",
        ),
        (
            "us-gaap",
            "NetIncomeLoss",
            "2026-07-01",
            "2026-09-30",
            1_500_000_000.0,
            "USD",
            "10-Q",
            "0001-26-001",
            "2026-10-25",
        ),
        (
            "us-gaap",
            "NetIncomeLoss",
            "2026-04-01",
            "2026-06-30",
            1_500_000_000.0,
            "USD",
            "10-Q",
            "0001-26-002",
            "2026-07-25",
        ),
        (
            "us-gaap",
            "NetIncomeLoss",
            "2026-01-01",
            "2026-03-31",
            1_500_000_000.0,
            "USD",
            "10-Q",
            "0001-26-003",
            "2026-04-25",
        ),
        (
            "us-gaap",
            "NetIncomeLoss",
            "2025-10-01",
            "2025-12-31",
            1_500_000_000.0,
            "USD",
            "10-K",
            "0001-26-004",
            "2026-02-10",
        ),
        (
            "us-gaap",
            "CommonStockSharesOutstanding",
            "",
            "2026-09-30",
            1_000_000_000.0,
            "shares",
            "10-Q",
            "0001-26-001",
            "2026-10-25",
        ),
    ]
    store.upsert_financial_facts(
        conn,
        [
            FinancialFact(
                symbol=symbol,
                cik="0000123456",
                taxonomy=tax,
                concept=concept,
                start_date=sd,
                end_date=ed,
                value=val,
                unit=unit,
                form=form,
                accn=accn,
                filed=filed,
            )
            for tax, concept, sd, ed, val, unit, form, accn, filed in facts
        ],
    )
    conn.commit()


def _sample_dossier_payload(
    symbol: str = "STOCK_V8",
    *,
    title: str = "Synthetic V8 Active Dossier",
    base_multiple: float = 20.0,
    base_eps: float = 8.0,
    gross_margin_current: float = 60.0,
) -> dict[str, Any]:
    return {
        "schema_version": "dossier/1",
        "symbol": symbol,
        "title": title,
        "source_label": "v8-analyst",
        "research_as_of": "2026-11-20",
        "review_by": "2027-02-15",
        "business_model": "growth",
        "thesis": {
            "summary": "Durable recurring platform expansion with sustained software gross margin.",
            "pillars": [
                {
                    "id": "P1",
                    "title": "Gross margin durability",
                    "detail": "Software mix holds TTM gross margin near 60%.",
                    "evidence": ["E1"],
                },
                {
                    "id": "P2",
                    "title": "Enterprise retention",
                    "detail": "Multi-year contracts anchor forward earnings visibility.",
                    "evidence": ["E2"],
                },
            ],
            "variant_perception": (
                "Operating leverage supports FY2 EPS ahead of baseline estimates."
            ),
        },
        "runway": {
            "horizon_months": 12,
            "drivers": [
                {
                    "metric": "gross_margin_pct",
                    "label": "TTM Gross Margin",
                    "current": gross_margin_current,
                    "target": 62.0,
                    "unit": "%",
                    "by": "FY2027",
                    "evidence": ["E1"],
                }
            ],
            "catalysts": [
                {
                    "window_start": "2027-01-20",
                    "window_end": "2027-01-31",
                    "label": "Q4 Earnings Release",
                    "skew": "binary",
                    "links": ["base", "bull"],
                    "evidence": ["E2"],
                }
            ],
        },
        "peers": {
            "basis": "forward_pe",
            "rows": [
                {
                    "symbol": "PEER_EXT",
                    "role": "adjacent",
                    "rationale": "External software peer outside TB coverage.",
                    "authored_metrics": {
                        "ev_sales": {
                            "value": 8.0,
                            "as_of": "2026-11-20",
                            "evidence": "E2",
                        }
                    },
                }
            ],
        },
        "valuation": {
            "method": "forward_pe",
            "target_horizon": "2027-11-30",
            "capital_structure": "live",
            "pinned": None,
            "scenarios": {
                "bear": {
                    "probability": 0.25,
                    "multiple": 15.0,
                    "driver_value": 6.5,
                    "driver_label": "FY2 EPS",
                    "narrative": "Demand slows to 15x bear multiple.",
                },
                "base": {
                    "probability": 0.50,
                    "multiple": base_multiple,
                    "driver_value": base_eps,
                    "driver_label": "FY2 EPS",
                    "narrative": "Base execution supports target forward multiple.",
                },
                "bull": {
                    "probability": 0.25,
                    "multiple": 26.0,
                    "driver_value": 9.5,
                    "driver_label": "FY2 EPS",
                    "narrative": "Faster mix shift lifts FY2 EPS to 9.5 at 26x.",
                },
            },
        },
        "triggers": [
            {
                "id": "T1",
                "effect": "invalidate",
                "check": {
                    "kind": "metric",
                    "metric": "gross_margin_ttm_pct",
                    "op": "lt",
                    "value": 55.0,
                },
                "label": "TTM 毛利率跌破 55%",
                "review_note": "复核核心护城河与定价能力假设",
            }
        ],
        "evidence": [
            {
                "id": "E1",
                "kind": "filing",
                "title": "Q3 2026 Form 10-Q",
                "publisher": "SEC EDGAR",
                "as_of": "2026-10-25",
            },
            {
                "id": "E2",
                "kind": "transcript",
                "title": "Q3 2026 Earnings Call Transcript",
                "publisher": "Company IR",
                "as_of": "2026-10-26",
            },
        ],
        "limitations": ["Synthetic unit-test fixture for Migration #28 workflow validation."],
    }


@pytest.fixture
def v8_env(tmp_path: Path, monkeypatch):
    db_file = tmp_path / "v8_w1.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    monkeypatch.setenv("TB_AGENT_TOKEN", "agent-secret-v8")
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
# 1. Migration #28 Exact Parity, Live Upgrade v27->v28 & Constraint Checks
# ---------------------------------------------------------------------------


def test_migration_28_exact_parity_live_upgrade_and_frozen_trigger_preservation():
    # A. Exact structural parity: v0->v28 incremental migrations == fresh schema_latest.sql.
    c_mig = sqlite3.connect(":memory:")
    c_snap = sqlite3.connect(":memory:")
    try:
        c_mig.executescript(db.SCHEMA.read_text(encoding="utf-8"))
        for i, stmt in enumerate(db.MIGRATIONS, start=1):
            c_mig.executescript(f"BEGIN; {stmt} PRAGMA user_version = {i}; COMMIT;")
        c_snap.executescript(db.SCHEMA_LATEST.read_text(encoding="utf-8"))

        assert c_mig.execute("PRAGMA user_version").fetchone()[0] == 35
        assert c_snap.execute("PRAGMA user_version").fetchone()[0] == 35
        assert len(db.MIGRATIONS) == 35

        q = (
            "SELECT type, name, tbl_name, sql FROM sqlite_master "
            "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
        )
        assert c_mig.execute(q).fetchall() == c_snap.execute(q).fetchall()
    finally:
        c_mig.close()
        c_snap.close()

    # B. Live upgrade v27 -> v28 preserves rows, frozen chains/triggers, & enables new constraints.
    c_up = sqlite3.connect(":memory:")
    c_up.row_factory = sqlite3.Row
    try:
        c_up.executescript(db.SCHEMA.read_text(encoding="utf-8"))
        for i, stmt in enumerate(db.MIGRATIONS[:27], start=1):
            c_up.executescript(f"BEGIN; {stmt} PRAGMA user_version = {i}; COMMIT;")
        assert c_up.execute("PRAGMA user_version").fetchone()[0] == 27

        # Seed existing v27 rows in watchlist_triggers and valuation_dossiers.
        c_up.execute(
            "INSERT INTO watchlist_triggers "
            "(symbol, metric, op, value, note, active, created_at, updated_at) "
            "VALUES ('MSFT', 'price', 'lt', 390.0, 'pre-v28 trigger', 1, "
            "'2026-12-10T00:00:00Z', '2026-12-10T00:00:00Z')"
        )
        c_up.execute(
            "INSERT INTO valuation_dossiers ("
            "symbol, version, status, schema_version, content_json, content_sha256, "
            "source_label, research_as_of, published_at, price_at_publish, price_as_of_at_publish"
            ") VALUES ('MSFT', 1, 'active', 'dossier/1', '{}', ?, 'legacy', "
            "'2026-11-20', '2026-12-01T00:00:00Z', 400.0, '2026-11-28')",
            ("a" * 64,),
        )
        c_up.commit()

        frozen_q = (
            "SELECT type, name, tbl_name, sql FROM sqlite_master "
            "WHERE tbl_name IN ("
            "'event_trials', 'strategy_trials', 'strategies', 'screening_audit', 'series_points'"
            ") ORDER BY type, name"
        )
        frozen_before = [tuple(r) for r in c_up.execute(frozen_q).fetchall()]

        # Apply Migration #28..#32 first and verify all 5 ledgers/triggers stayed byte-identical.
        for i, stmt in enumerate(db.MIGRATIONS[27:32], start=28):
            c_up.executescript(f"BEGIN; {stmt} PRAGMA user_version = {i}; COMMIT;")
        assert c_up.execute("PRAGMA user_version").fetchone()[0] == 32
        assert [tuple(r) for r in c_up.execute(frozen_q).fetchall()] == frozen_before

        # Apply Migration #33..#34 (proto-v1.4/v1.5 & inconclusive_underpowered) idempotently.
        db._ensure_schema(c_up, memory=True)
        db._ensure_schema(c_up, memory=True)
        assert c_up.execute("PRAGMA user_version").fetchone()[0] == 35
        assert c_up.execute("PRAGMA foreign_key_check").fetchall() == []

        # Non-strategy ledgers & NEWS_* triggers remain byte-identical to v27.
        frozen_after = [tuple(r) for r in c_up.execute(frozen_q).fetchall()]
        unchanged_tables = {"event_trials", "screening_audit", "series_points"}
        assert [r for r in frozen_after if r[2] in unchanged_tables] == [
            r for r in frozen_before if r[2] in unchanged_tables
        ]
        # strategy_trials & strategies retain every object name/type and add proto-v1.4 cleanly.
        assert [(r[0], r[1], r[2]) for r in frozen_after] == [
            (r[0], r[1], r[2]) for r in frozen_before
        ]
        after_sql_by_name = {r[1]: r[3] for r in frozen_after}
        assert "strategy-proto-v1.4" in after_sql_by_name["strategy_trials"]
        assert "strategy-proto-v1.5" in after_sql_by_name["strategy_trials"]
        assert "inconclusive_underpowered" in after_sql_by_name["strategy_trials"]
        assert "strategy-proto-v1.4" in after_sql_by_name["trg_strategy_trials_append_only_insert"]
        assert "strategy-proto-v1.5" in after_sql_by_name["trg_strategy_trials_append_only_insert"]
        assert (
            "strategy-proto-v1.4"
            in after_sql_by_name["trg_strategies_promote_requires_trial_insert"]
        )
        assert (
            "strategy-proto-v1.5"
            in after_sql_by_name["trg_strategies_promote_requires_trial_insert"]
        )
        assert (
            "strategy-proto-v1.4"
            in after_sql_by_name["trg_strategies_promote_requires_trial_update"]
        )
        assert (
            "strategy-proto-v1.5"
            in after_sql_by_name["trg_strategies_promote_requires_trial_update"]
        )

        # Preserved watchlist_triggers row + widened CHECK accepts new metrics & rejects bad ones.
        tr_rows = c_up.execute(
            "SELECT symbol, metric, value, note FROM watchlist_triggers"
        ).fetchall()
        assert [tuple(r) for r in tr_rows] == [("MSFT", "price", 390.0, "pre-v28 trigger")]
        for new_metric in ("ma200_pct", "dd_52w_pct", "ret_1d_pct"):
            c_up.execute(
                "INSERT INTO watchlist_triggers "
                "(symbol, metric, op, value, note, active, created_at, updated_at) "
                "VALUES ('NVDA', ?, 'le', -5.0, '', 1, "
                "'2026-12-18T00:00:00Z', '2026-12-18T00:00:00Z')",
                (new_metric,),
            )
        with pytest.raises(sqlite3.IntegrityError):
            c_up.execute(
                "INSERT INTO watchlist_triggers "
                "(symbol, metric, op, value, note, active, created_at, updated_at) "
                "VALUES ('NVDA', 'bad_metric', 'le', 1.0, '', 1, "
                "'2026-12-18T00:00:00Z', '2026-12-18T00:00:00Z')"
            )

        # Preserved valuation_dossiers row + partial unique index allows multiple pending/rejected
        # while blocking a second active row for the same symbol.
        dos_rows = c_up.execute(
            "SELECT symbol, version, status, delta_summary_json, critic_json, "
            "trigger_reason, reviewed_at, review_note "
            "FROM valuation_dossiers"
        ).fetchall()
        assert [tuple(r) for r in dos_rows] == [("MSFT", 1, "active", None, None, None, None, None)]

        c_up.execute(
            "INSERT INTO valuation_dossiers ("
            "symbol, version, status, schema_version, content_json, content_sha256, "
            "source_label, research_as_of, published_at, "
            "delta_summary_json, critic_json, trigger_reason"
            ") VALUES ('MSFT', 2, 'pending_review', 'dossier/1', '{}', ?, 'ai', "
            "'2026-12-17', '2026-12-18T00:00:00Z', "
            "'{\"base_delta\": 5.0}', '{\"score\": 88}', 'earnings_update')",
            ("b" * 64,),
        )
        c_up.execute(
            "INSERT INTO valuation_dossiers ("
            "symbol, version, status, schema_version, content_json, content_sha256, "
            "source_label, research_as_of, published_at"
            ") VALUES ('MSFT', 3, 'pending_review', 'dossier/1', '{}', ?, 'ai', "
            "'2026-12-17', '2026-12-18T01:00:00Z')",
            ("c" * 64,),
        )
        with pytest.raises(sqlite3.IntegrityError):
            c_up.execute(
                "INSERT INTO valuation_dossiers ("
                "symbol, version, status, schema_version, content_json, content_sha256, "
                "source_label, research_as_of, published_at"
                ") VALUES ('MSFT', 4, 'active', 'dossier/1', '{}', ?, 'ai', "
                "'2026-12-17', '2026-12-18T02:00:00Z')",
                ("d" * 64,),
            )

        # pinned_portfolio_presets CHECK constraints.
        preset = store.upsert_pinned_portfolio_preset(
            c_up,
            preset_key="default",
            strategy_ids=[1, 2, 3],
            weighting="erc",
            rebalance="monthly",
            cov_window=126,
            actor="agent",
            updated_at="2026-12-18T12:00:00Z",
        )
        assert preset["preset_key"] == "default"
        assert json.loads(preset["strategy_ids_json"]) == [1, 2, 3]
        assert store.get_pinned_portfolio_preset(c_up, "default")["weighting"] == "erc"
        with pytest.raises(sqlite3.IntegrityError):
            store.upsert_pinned_portfolio_preset(
                c_up,
                preset_key="bad_cov",
                strategy_ids=[1],
                weighting="equal_weight",
                rebalance="weekly",
                cov_window=30,
                updated_at="2026-12-18T12:00:00Z",
            )
        with pytest.raises(sqlite3.IntegrityError):
            store.upsert_pinned_portfolio_preset(
                c_up,
                preset_key="bad_w",
                strategy_ids=[1],
                weighting="max_sharpe",
                rebalance="weekly",
                cov_window=126,
                updated_at="2026-12-18T12:00:00Z",
            )
        with pytest.raises(sqlite3.IntegrityError):
            c_up.execute(
                "INSERT INTO pinned_portfolio_presets ("
                "preset_key, strategy_ids_json, weighting, rebalance, cov_window, actor, updated_at"
                ") VALUES ("
                "'bad_json', 'not-json', 'erc', 'monthly', 126, 'agent', '2026-12-18T00:00:00Z'"
                ")"
            )

        # sector_playbooks CHECK constraints + version bump on upsert.
        pb1 = store.upsert_sector_playbook(
            c_up,
            sector_key="SMH",
            title="Semiconductors Cycle Framework",
            primary_multiple="forward_pe",
            secondary_drivers_json='["WFE spend", "HBM utilization"]',
            peer_symbols_json='["NVDA", "AVGO", "TSM"]',
            thesis_md="Capacity discipline and AI accelerator demand drive secular margins.",
            three_proofs_json=(
                '{"demand": "datacenter capex", "supply": "foundry lead times", '
                '"margin": "GM > 60%"}'
            ),
            status="pending_review",
            actor="agent",
            updated_at="2026-12-18T10:00:00Z",
        )
        assert pb1["version"] == 1
        pb2 = store.upsert_sector_playbook(
            c_up,
            sector_key="SMH",
            title="Semiconductors Cycle Framework v2",
            primary_multiple="forward_pe",
            secondary_drivers_json='["WFE spend"]',
            peer_symbols_json='["NVDA", "AVGO"]',
            thesis_md="Updated cycle evidence.",
            three_proofs_json='{"demand": "confirmed"}',
            status="pending_review",
            actor="agent",
            updated_at="2026-12-18T11:00:00Z",
        )
        assert pb2["version"] == 2
        with pytest.raises(sqlite3.IntegrityError):
            c_up.execute(
                "INSERT INTO sector_playbooks ("
                "sector_key, title, primary_multiple, secondary_drivers_json, peer_symbols_json, "
                "thesis_md, three_proofs_json, status, version, actor, updated_at"
                ") VALUES ("
                "'BAD', 't', 'pe', '[]', '[]', 'm', '{}', 'invalid_status', 1, 'agent', 't'"
                ")"
            )
    finally:
        c_up.close()


# ---------------------------------------------------------------------------
# 2. Watchlist Triggers HTTP API (New Metrics, PATCH, Batch POST) & CLI
# ---------------------------------------------------------------------------


def test_watchlist_triggers_patch_batch_new_metrics_and_cli(v8_env: Path, capsys):
    with TestClient(main_app) as client:
        # Auth enforced on PATCH and batch POST.
        assert client.patch("/api/watchlist/triggers/1", json={"value": 100.0}).status_code == 401
        assert (
            client.post(
                "/api/watchlist/triggers/batch",
                json={
                    "items": [{"symbol": "NVDA", "metric": "ma200_pct", "op": "le", "value": -5.0}]
                },
            ).status_code
            == 401
        )

        # Create using new v8 metric `ma200_pct`.
        r_new = client.post(
            "/api/watchlist/triggers",
            headers=AUTH_HEADERS,
            json={
                "symbol": "nvda",
                "metric": "ma200_pct",
                "op": "le",
                "value": -8.5,
                "note": "跌破 200 日线 8.5% 触发估值复核",
            },
        )
        assert r_new.status_code == 201
        item = r_new.json()
        assert item["symbol"] == "NVDA"
        assert item["metric"] == "ma200_pct"
        assert item["active"] is True
        tid = item["id"]

        # Warm GET cache first, then PATCH and verify cache invalidation.
        r_list1 = client.get("/api/watchlist/triggers", params={"symbol": "NVDA"})
        assert r_list1.status_code == 200
        assert len(r_list1.json()["items"]) == 1

        # Reject empty PATCH, forbidden note word, local path, and extra fields.
        assert (
            client.patch(
                f"/api/watchlist/triggers/{tid}", headers=AUTH_HEADERS, json={}
            ).status_code
            == 422
        )
        assert (
            client.patch(
                f"/api/watchlist/triggers/{tid}",
                headers=AUTH_HEADERS,
                json={"note": "止损卖出清仓"},
            ).status_code
            == 422
        )
        assert (
            client.patch(
                f"/api/watchlist/triggers/{tid}",
                headers=AUTH_HEADERS,
                json={"value": -10.0, "shares": 100},
            ).status_code
            == 422
        )
        assert (
            client.patch(
                "/api/watchlist/triggers/99999", headers=AUTH_HEADERS, json={"value": 1.0}
            ).status_code
            == 404
        )

        r_patch = client.patch(
            f"/api/watchlist/triggers/{tid}",
            headers=AUTH_HEADERS,
            json={"op": "lt", "value": -10.0, "note": "深度回撤复核", "active": False},
        )
        assert r_patch.status_code == 200
        patched = r_patch.json()
        assert patched["op"] == "lt"
        assert patched["value"] == -10.0
        assert patched["note"] == "深度回撤复核"
        assert patched["active"] is False

        # Active-only list is now empty; active_only=false returns updated inactive row.
        assert (
            client.get("/api/watchlist/triggers", params={"symbol": "NVDA"}).json()["items"] == []
        )
        r_all = client.get(
            "/api/watchlist/triggers", params={"symbol": "NVDA", "active_only": "false"}
        )
        assert len(r_all.json()["items"]) == 1
        assert r_all.json()["items"][0]["value"] == -10.0

        # Batch create accepts `triggers`/`items`, rejects >30 & 0, and is atomic on bad note.
        assert (
            client.post(
                "/api/watchlist/triggers/batch", headers=AUTH_HEADERS, json={"items": []}
            ).status_code
            == 422
        )
        too_many = [
            {"symbol": "MSFT", "metric": "ret_1d_pct", "op": "le", "value": -3.0} for _ in range(31)
        ]
        assert (
            client.post(
                "/api/watchlist/triggers/batch", headers=AUTH_HEADERS, json={"items": too_many}
            ).status_code
            == 422
        )
        # One bad trigger in batch rejects entire batch (0 rows inserted).
        bad_batch = [
            {"symbol": "AMD", "metric": "dd_52w_pct", "op": "le", "value": -20.0},
            {
                "symbol": "AMD",
                "metric": "ret_1d_pct",
                "op": "le",
                "value": -5.0,
                "note": "我的持仓成本价",
            },
        ]
        assert (
            client.post(
                "/api/watchlist/triggers/batch", headers=AUTH_HEADERS, json={"triggers": bad_batch}
            ).status_code
            == 422
        )
        assert client.get("/api/watchlist/triggers", params={"symbol": "AMD"}).json()["items"] == []

        r_batch = client.post(
            "/api/watchlist/triggers/batch",
            headers=AUTH_HEADERS,
            json={
                "triggers": [
                    {
                        "symbol": "AMD",
                        "metric": "dd_52w_pct",
                        "op": "le",
                        "value": -20.0,
                        "note": "52周回撤观察",
                    },
                    {
                        "symbol": "AMD",
                        "metric": "ret_1d_pct",
                        "op": "le",
                        "value": -6.0,
                        "note": "单日波动观察",
                    },
                ]
            },
        )
        assert r_batch.status_code == 201
        b_data = r_batch.json()
        assert b_data["created"] == 2
        assert len(b_data["items"]) == 2
        assert {it["metric"] for it in b_data["items"]} == {"dd_52w_pct", "ret_1d_pct"}

    # CLI `tb watchlist triggers {add|list|patch|rm}` against --db + --dry-run + --format md.
    rc_dry = tb_cli.main(
        [
            "watchlist",
            "triggers",
            "add",
            "AVGO",
            "--metric",
            "ret_1d_pct",
            "--op",
            "le",
            "--value",
            "-5.0",
            "--note",
            "单日急跌复核",
            "--db",
            str(v8_env),
            "--dry-run",
        ],
        now=NOW,
    )
    assert rc_dry == 0
    dry_payload = json.loads(capsys.readouterr().out)
    assert dry_payload["command"] == "watchlist triggers add"
    assert dry_payload["dry_run"] is True

    rc_add = tb_cli.main(
        [
            "watchlist",
            "triggers",
            "add",
            "AVGO",
            "--metric",
            "dd_52w_pct",
            "--op",
            "le",
            "--value",
            "-15.0",
            "--note",
            "高位回撤15%复核",
            "--db",
            str(v8_env),
        ],
        now=NOW,
    )
    assert rc_add == 0
    added = json.loads(capsys.readouterr().out)
    assert added["schema_version"] == "tb.watchlist.triggers.add/1"
    cli_tid = added["data"]["id"]

    rc_list = tb_cli.main(
        ["watchlist", "triggers", "list", "--symbol", "AVGO", "--db", str(v8_env)],
        now=NOW,
    )
    assert rc_list == 0
    listed = json.loads(capsys.readouterr().out)
    assert listed["data"]["count"] == 1
    assert listed["data"]["items"][0]["id"] == cli_tid

    rc_patch = tb_cli.main(
        [
            "watchlist",
            "triggers",
            "patch",
            str(cli_tid),
            "--value",
            "-18.0",
            "--inactive",
            "--note",
            "调整至回撤18%复核",
            "--db",
            str(v8_env),
        ],
        now=NOW,
    )
    assert rc_patch == 0
    patched_cli = json.loads(capsys.readouterr().out)
    assert patched_cli["data"]["value"] == -18.0
    assert patched_cli["data"]["active"] is False

    # Default list hides inactive; `--all` shows it; `--format md` renders clean table.
    rc_list_act = tb_cli.main(
        ["watchlist", "triggers", "list", "--symbol", "AVGO", "--db", str(v8_env)],
        now=NOW,
    )
    assert rc_list_act == 0
    assert json.loads(capsys.readouterr().out)["data"]["count"] == 0

    rc_list_md = tb_cli.main(
        [
            "watchlist",
            "triggers",
            "list",
            "--symbol",
            "AVGO",
            "--all",
            "--format",
            "md",
            "--db",
            str(v8_env),
        ],
        now=NOW,
    )
    assert rc_list_md == 0
    md_out = capsys.readouterr().out
    assert "AVGO" in md_out and "停用" in md_out

    rc_rm = tb_cli.main(
        ["watchlist", "triggers", "rm", str(cli_tid), "--db", str(v8_env)],
        now=NOW,
    )
    assert rc_rm == 0
    rm_out = json.loads(capsys.readouterr().out)
    assert rm_out["data"]["deleted"] is True

    # Idempotent replay with `--if-exists` succeeds; without it exits non-zero.
    rc_rm_replay = tb_cli.main(
        ["watchlist", "triggers", "rm", str(cli_tid), "--if-exists", "--db", str(v8_env)],
        now=NOW,
    )
    assert rc_rm_replay == 0
    replay_out = json.loads(capsys.readouterr().out)
    assert replay_out["idempotent_replay"] is True
    assert replay_out["data"]["deleted"] is False

    rc_rm_missing = tb_cli.main(
        ["watchlist", "triggers", "rm", str(cli_tid), "--db", str(v8_env)],
        now=NOW,
    )
    assert rc_rm_missing != 0
    capsys.readouterr()

    # Forbidden words blocked via CLI with validation exit code.
    rc_bad = tb_cli.main(
        [
            "watchlist",
            "triggers",
            "add",
            "AVGO",
            "--metric",
            "price",
            "--op",
            "lt",
            "--value",
            "120",
            "--note",
            "加仓买入",
            "--db",
            str(v8_env),
        ],
        now=NOW,
    )
    assert rc_bad == 10
    capsys.readouterr()

    # Verify `--api` transport path against live FastAPI TestClient.
    with TestClient(main_app) as tc:
        api = ApiClient("http://testserver", agent_token="agent-secret-v8", client=tc)
        from app.cli import watchlist as wl_cli
        from app.cli.transport import ActorContext, CliRuntime

        rt = CliRuntime(
            db_path=None,
            api_url="http://testserver",
            output_format="json",
            compact=False,
            dry_run=False,
            write_token_env=None,
            actor=ActorContext(type="agent", id="v8-test"),
            explicit_db=False,
            explicit_api=True,
        )
        ns_add = tb_cli._parser().parse_args(
            [
                "watchlist",
                "triggers",
                "add",
                "META",
                "--metric",
                "ret_1d_pct",
                "--op",
                "le",
                "--value",
                "-4.5",
            ]
        )
        _, add_api_data, _, _, _ = wl_cli.run_triggers("add", rt, ns_add, NOW, api_client=api)
        api_tid = add_api_data["id"]

        ns_list = tb_cli._parser().parse_args(["watchlist", "triggers", "list", "--symbol", "META"])
        _, list_api_data, _, _, _ = wl_cli.run_triggers("list", rt, ns_list, NOW, api_client=api)
        assert [it["id"] for it in list_api_data["items"]] == [api_tid]

        ns_patch = tb_cli._parser().parse_args(
            ["watchlist", "triggers", "patch", str(api_tid), "--value", "-6.0"]
        )
        _, patch_api_data, _, _, _ = wl_cli.run_triggers("patch", rt, ns_patch, NOW, api_client=api)
        assert patch_api_data["value"] == -6.0

        ns_rm = tb_cli._parser().parse_args(["watchlist", "triggers", "rm", str(api_tid)])
        _, rm_api_data, _, _, _ = wl_cli.run_triggers("rm", rt, ns_rm, NOW, api_client=api)
        assert rm_api_data["deleted"] is True


# ---------------------------------------------------------------------------
# 3. Buy-Side Research Pending Review Dossier Flow & Sector Playbooks API
# ---------------------------------------------------------------------------


def test_dossier_pending_review_grounding_gate_decide_and_memo_invalidation(v8_env: Path):
    conn = db.connect(v8_env)
    _seed_grounded_stock(conn, "STOCK_V8")
    conn.close()

    with TestClient(main_app) as client:
        # 1. Backwards-compatible active publish v1.
        p1 = _sample_dossier_payload(
            "STOCK_V8", title="V1 Active Baseline", base_multiple=20.0, base_eps=8.0
        )
        r_v1 = client.put("/api/valuation/dossiers/STOCK_V8", headers=AUTH_HEADERS, json=p1)
        assert r_v1.status_code == 201
        v1 = r_v1.json()
        assert v1["dossier"]["version"] == 1
        assert v1["dossier"]["status"] == "active"
        assert v1["live"]["targets"]["base"]["target_price"] == pytest.approx(160.0)

        # Warm GET endpoints so we can verify memo invalidation on pending submit & decide.
        r_active_before = client.get("/api/valuation/dossiers/STOCK_V8")
        assert r_active_before.status_code == 200
        assert r_active_before.json()["dossier"]["version"] == 1
        r_pending_empty = client.get("/api/valuation/dossiers/pending")
        assert r_pending_empty.status_code == 200
        assert r_pending_empty.json()["count"] == 0

        # 2. Grounding gate MUST STILL reject hallucinated facts even with submit_as_pending=true!
        hallucinated = _sample_dossier_payload(
            "STOCK_V8", title="Hallucinated Draft", gross_margin_current=90.0
        )
        hallucinated["submit_as_pending"] = True
        r_hall = client.put(
            "/api/valuation/dossiers/STOCK_V8", headers=AUTH_HEADERS, json=hallucinated
        )
        assert r_hall.status_code == 422
        assert r_hall.json()["detail"]["code"] == "dossier_grounding_failed"

        # Privacy lint rejects forbidden words or local paths in delta/critic/trigger_reason.
        bad_meta = _sample_dossier_payload("STOCK_V8", title="Bad Meta Draft", base_multiple=22.0)
        bad_meta["submit_as_pending"] = True
        bad_meta["delta_summary"] = {"note": "建议加仓买入"}
        assert (
            client.put(
                "/api/valuation/dossiers/STOCK_V8", headers=AUTH_HEADERS, json=bad_meta
            ).status_code
            == 422
        )

        bad_path_meta = _sample_dossier_payload(
            "STOCK_V8", title="Bad Path Draft", base_multiple=22.0
        )
        bad_path_meta["submit_as_pending"] = True
        bad_path_meta["trigger_reason"] = f"from /{'Users'}/alice/report.md"
        assert (
            client.put(
                "/api/valuation/dossiers/STOCK_V8", headers=AUTH_HEADERS, json=bad_path_meta
            ).status_code
            == 422
        )

        # 3. Submit valid grounded v2 as pending_review (body flag + review metadata).
        p2 = _sample_dossier_payload(
            "STOCK_V8", title="V2 AI Re-Valuation Draft", base_multiple=22.0, base_eps=8.5
        )
        p2["submit_as_pending"] = True
        p2["delta_summary"] = {"base_multiple_change": "+2.0x", "key_driver": "margin expansion"}
        p2["critic"] = {
            "verdict": "grounded",
            "confidence": 0.86,
            "risks": ["multiple compression"],
        }
        p2["trigger_reason"] = "Q3 10-Q gross margin beat"
        r_v2 = client.put("/api/valuation/dossiers/STOCK_V8", headers=AUTH_HEADERS, json=p2)
        assert r_v2.status_code == 201
        v2 = r_v2.json()
        assert v2["dossier"]["version"] == 2
        assert v2["dossier"]["status"] == "pending_review"
        assert v2["dossier"]["delta_summary"] == p2["delta_summary"]
        assert v2["dossier"]["critic"] == p2["critic"]
        assert v2["dossier"]["trigger_reason"] == "Q3 10-Q gross margin beat"

        # Idempotent re-submission returns 200 without duplicating a row.
        r_v2_dup = client.put("/api/valuation/dossiers/STOCK_V8", headers=AUTH_HEADERS, json=p2)
        assert r_v2_dup.status_code == 200
        assert r_v2_dup.json()["dossier"]["version"] == 2

        # Active v1 MUST remain completely untouched!
        assert client.get("/api/valuation/dossiers/STOCK_V8").json()["dossier"]["version"] == 1
        assert [it["version"] for it in client.get("/api/valuation/dossiers").json()["items"]] == [
            1
        ]

        # 4. Submit v3 via query flag `?submit_as_pending=true` (coexists with v1 & v2).
        p3 = _sample_dossier_payload(
            "STOCK_V8", title="V3 Alternative Pending Draft", base_multiple=19.0, base_eps=7.8
        )
        r_v3 = client.put(
            "/api/valuation/dossiers/STOCK_V8",
            params={"submit_as_pending": "true", "trigger_reason": "macro sensitivity pass"},
            headers=AUTH_HEADERS,
            json=p3,
        )
        assert r_v3.status_code == 201
        assert r_v3.json()["dossier"]["version"] == 3
        assert r_v3.json()["dossier"]["status"] == "pending_review"

        # 5. GET /pending returns v2 & v3 with active_baseline (v1) + target_delta.
        r_pend = client.get("/api/valuation/dossiers/pending")
        assert r_pend.status_code == 200
        pend_body = r_pend.json()
        assert pend_body["count"] == 2
        by_ver = {it["version"]: it for it in pend_body["items"]}
        assert set(by_ver.keys()) == {2, 3}
        v2_pend = by_ver[2]
        assert v2_pend["delta_summary"] == p2["delta_summary"]
        assert v2_pend["critic"] == p2["critic"]
        assert v2_pend["active_baseline"]["version"] == 1
        assert v2_pend["active_baseline"]["base_target"] == pytest.approx(160.0)
        # v2 base target = 22.0 * 8.5 = 187.0 -> delta vs 160.0 = +16.875% (rounds to 16.87).
        assert v2_pend["base_target"] == pytest.approx(187.0)
        assert v2_pend["target_delta"]["base_target_delta_pct"] == pytest.approx(16.87, abs=0.01)

        # 6. POST /api/valuation/dossiers/{symbol}/decide auth, lint, reject/ignore, and approve.
        assert (
            client.post(
                "/api/valuation/dossiers/STOCK_V8/decide",
                json={"version": 3, "action": "reject"},
            ).status_code
            == 401
        )
        assert (
            client.post(
                "/api/valuation/dossiers/STOCK_V8/decide",
                headers=AUTH_HEADERS,
                json={"version": 3, "action": "reject", "note": "buy the dip"},
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/valuation/dossiers/STOCK_V8/decide",
                headers=AUTH_HEADERS,
                json={"version": 99, "action": "approve"},
            ).status_code
            == 404
        )
        # Cannot decide on already-active v1 -> 409 Conflict.
        assert (
            client.post(
                "/api/valuation/dossiers/STOCK_V8/decide",
                headers=AUTH_HEADERS,
                json={"version": 1, "action": "reject"},
            ).status_code
            == 409
        )

        # Ignore v3 -> marked rejected, v1 remains active untouched!
        r_rej = client.post(
            "/api/valuation/dossiers/STOCK_V8/decide",
            headers=AUTH_HEADERS,
            json={"version": 3, "action": "ignore", "note": "假设过于保守，暂不采纳"},
        )
        assert r_rej.status_code == 200
        rej_body = r_rej.json()
        assert rej_body["status"] == "rejected"
        assert rej_body["superseded_version"] is None
        assert rej_body["review_note"] == "假设过于保守，暂不采纳"
        assert rej_body["reviewed_at"]
        assert client.get("/api/valuation/dossiers/STOCK_V8").json()["dossier"]["version"] == 1

        # Re-deciding v3 fails with 409.
        assert (
            client.post(
                "/api/valuation/dossiers/STOCK_V8/decide",
                headers=AUTH_HEADERS,
                json={"version": 3, "action": "approve"},
            ).status_code
            == 409
        )

        # Approve v2 -> supersedes v1, promotes v2 to active, bumps generation, invalidates cache!
        r_app = client.post(
            "/api/valuation/dossiers/STOCK_V8/decide",
            headers=AUTH_HEADERS,
            json={"version": 2, "action": "approve", "note": "核验 10-Q 毛利率后批准生效"},
        )
        assert r_app.status_code == 200
        app_body = r_app.json()
        assert app_body["status"] == "active"
        assert app_body["superseded_version"] == 1
        assert app_body["review_note"] == "核验 10-Q 毛利率后批准生效"
        assert app_body["generation"] >= 2

        # Active GET now serves v2 immediately (cache invalidated); pending is empty.
        r_active_after = client.get("/api/valuation/dossiers/STOCK_V8")
        assert r_active_after.status_code == 200
        assert r_active_after.json()["dossier"]["version"] == 2
        assert r_active_after.json()["dossier"]["reviewed_at"] == app_body["reviewed_at"]
        assert client.get("/api/valuation/dossiers/pending").json()["count"] == 0

        versions_resp = client.get("/api/valuation/dossiers/STOCK_V8/versions").json()
        status_by_ver = {it["version"]: it["status"] for it in versions_resp["versions"]}
        assert status_by_ver == {3: "rejected", 2: "active", 1: "superseded"}


def test_sector_playbooks_http_api_lifecycle_auth_and_privacy(
    v8_env: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("TB_HUMAN_TOKEN", "human-secret-v8")
    human_headers = {"X-TB-Human-Token": "human-secret-v8"}
    payload: dict[str, Any] = {
        "title": "AI Infrastructure & Semiconductors Framework",
        "primary_multiple": "forward_pe",
        "secondary_drivers": ["Hyperscaler capex", "CoWoS capacity", "Gross margin cycle"],
        "peer_symbols": ["nvda", "avgo", "NVDA", "tsm"],
        "thesis_md": (
            "## Core Thesis\nAI accelerator spend compounds with disciplined foundry supply."
        ),
        "three_proofs": {
            "demand": "Cloud capex guides raised YoY",
            "supply": "Advanced packaging utilization > 95%",
            "financial": "TTM gross margin remains above 60%",
        },
        "status": "pending_review",
    }

    with TestClient(main_app) as client:
        # Unauthenticated writes blocked.
        assert client.put("/api/research/playbooks/SMH", json=payload).status_code == 401
        assert (
            client.post(
                "/api/research/playbooks/SMH/decide", json={"action": "approve"}
            ).status_code
            == 401
        )

        # Privacy lint rejects forbidden position/directive words & local paths.
        bad_thesis = copy.deepcopy(payload)
        bad_thesis["thesis_md"] = "建议回调加仓，目标权重 15%"
        assert (
            client.put(
                "/api/research/playbooks/SMH", headers=AUTH_HEADERS, json=bad_thesis
            ).status_code
            == 422
        )

        bad_proof = copy.deepcopy(payload)
        bad_proof["three_proofs"] = {"note": f"see /{'Users'}/dev/secret.txt"}
        assert (
            client.put(
                "/api/research/playbooks/SMH", headers=AUTH_HEADERS, json=bad_proof
            ).status_code
            == 422
        )

        # Reject extra forbidden keys (`extra='forbid'`).
        bad_extra = copy.deepcopy(payload)
        bad_extra["holdings"] = 500
        assert (
            client.put(
                "/api/research/playbooks/SMH", headers=AUTH_HEADERS, json=bad_extra
            ).status_code
            == 422
        )

        # Fail-closed Material M2: agent callers MUST NOT directly set status='active' (HTTP 403)!
        active_payload = copy.deepcopy(payload)
        active_payload["status"] = "active"
        for agent_hdrs in (
            AUTH_HEADERS,
            {"Authorization": "Bearer agent-secret-v8"},
            {"X-TB-Human-Token": "human-secret-v8", "X-TB-Actor": "agent"},
            {"X-TB-Human-Token": "human-secret-v8", "X-TB-Agent-Token": "agent-secret-v8"},
        ):
            r_forbid = client.put(
                "/api/research/playbooks/SMH", headers=agent_hdrs, json=active_payload
            )
            assert r_forbid.status_code == 403, (
                f"expected 403 for agent headers={agent_hdrs}, got {r_forbid.status_code}"
            )

        # Create v1 -> upsert v2.
        r1 = client.put("/api/research/playbooks/SMH", headers=AUTH_HEADERS, json=payload)
        assert r1.status_code == 200
        pb1 = r1.json()
        assert pb1["sector_key"] == "SMH"
        assert pb1["version"] == 1
        assert pb1["status"] == "pending_review"
        assert pb1["peer_symbols"] == ["NVDA", "AVGO", "TSM"]
        assert pb1["actor"] == "agent"

        payload_v2 = copy.deepcopy(payload)
        payload_v2["title"] = "AI Infrastructure & Semiconductors Framework v2"
        r2 = client.put("/api/research/playbooks/SMH", headers=AUTH_HEADERS, json=payload_v2)
        assert r2.status_code == 200
        assert r2.json()["version"] == 2

        # GET list and single lookup.
        r_list = client.get("/api/research/playbooks")
        assert r_list.status_code == 200
        assert r_list.json()["count"] == 1
        assert r_list.json()["items"][0]["version"] == 2
        assert client.get("/api/research/playbooks/SMH").json()["title"] == payload_v2["title"]
        assert client.get("/api/research/playbooks/MISSING_KEY").status_code == 404

        # Decide: approve -> active; archive -> hidden unless include_archived=true.
        r_app = client.post(
            "/api/research/playbooks/SMH/decide",
            headers=AUTH_HEADERS,
            json={"action": "approve"},
        )
        assert r_app.status_code == 200
        assert r_app.json()["playbook"]["status"] == "active"

        r_arch = client.post(
            "/api/research/playbooks/SMH/decide",
            headers=AUTH_HEADERS,
            json={"action": "archive"},
        )
        assert r_arch.status_code == 200
        assert r_arch.json()["playbook"]["status"] == "archived"

        assert client.get("/api/research/playbooks").json()["count"] == 0
        assert (
            client.get("/api/research/playbooks", params={"include_archived": "true"}).json()[
                "count"
            ]
            == 1
        )
        assert (
            client.post(
                "/api/research/playbooks/MISSING_KEY/decide",
                headers=AUTH_HEADERS,
                json={"action": "approve"},
            ).status_code
            == 404
        )

        # Human caller with TB_HUMAN_TOKEN CAN directly upsert status='active'.
        r_human_active = client.put(
            "/api/research/playbooks/CLOUD", headers=human_headers, json=active_payload
        )
        assert r_human_active.status_code == 200, r_human_active.text
        pb_h = r_human_active.json()
        assert pb_h["sector_key"] == "CLOUD"
        assert pb_h["status"] == "active"
        assert pb_h["actor"] == "human"
