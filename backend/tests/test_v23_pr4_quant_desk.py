"""Targeted tests for v23 PR 4: retired Events/MC, `series_core`, and `production_signals/2`."""

from __future__ import annotations

import ast
import sqlite3
from pathlib import Path

from fastapi.testclient import TestClient

from app import db
from app.domain import pillars_production as pp
from app.domain import series_core
from app.main import app
from app.screens import pillars as pillars_screen

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_series_core_pure_and_relocated_primitives() -> None:
    path = REPO_ROOT / "backend" / "app" / "domain" / "series_core.py"
    src = path.read_text(encoding="utf-8")
    tree = ast.parse(src)
    imports = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.add(node.module)
        else:
            pass
    assert "random" not in imports
    assert "numpy" not in imports
    # Exclude module docstring when checking that no code references adjclose.
    code_body = src.split('"""', 2)[2]
    assert "adjclose" not in code_body
    assert series_core.reading_root("VIX_RATIO") == "VOL_VIX"
    assert series_core.reading_root("HY_OAS") == "CREDIT"
    assert series_core.is_series_ineligible("SOFR") is not None
    assert series_core.is_series_ineligible("SPX") is None
    assert "买入" in series_core.FORBIDDEN_PROMPT_WORDS
    assert series_core._precompute_rolling_drawdowns([100.0, 120.0, 90.0], 2)[-1] == -25.0


def test_retired_events_and_mc_routes_absent_and_404() -> None:
    paths = set(app.openapi()["paths"].keys())
    for gone in (
        "/api/events",
        "/api/events/trials",
        "/api/events/radar",
        "/api/simulations",
        "/api/simulations/compare",
        "/api/math/monte-carlo/preview",
    ):
        assert gone not in paths
    client = TestClient(app)
    assert client.get("/api/events").status_code == 404
    assert client.get("/api/simulations").status_code == 404
    assert client.get("/api/math/monte-carlo/preview").status_code == 404


def test_sqlite_historical_tables_preserved_intact(tmp_path: Path) -> None:
    db_path = tmp_path / "keep_tables.sqlite"
    db.init_db(db_path)
    conn = sqlite3.connect(db_path)
    try:
        tables = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        assert {
            "events",
            "event_trials",
            "strategies",
            "strategy_trials",
            "cs_forward_ledger",
            "cs_scores",
            "cs_factor_eval",
        } <= tables
    finally:
        conn.close()


def test_production_signals_v2_descriptive_only_and_sector_cs_ranks(tmp_path: Path) -> None:
    # 1. Pure rank_tier_a_sectors_f1_f2 honest empty fallback + deterministic ranking
    empty_cs = pp.rank_tier_a_sectors_f1_f2(f1_scores={}, f2_scores={}, as_of=None)
    assert empty_cs.status == "insufficient_data"
    assert empty_cs.top_symbols == ()

    ranked = pp.rank_tier_a_sectors_f1_f2(
        f1_scores={"XLK": (1.4, 10), "XLF": (0.8, 8), "XLU": (-0.6, 2), "XLE": (0.2, 6)},
        f2_scores={"XLK": (0.4, 7), "XLF": (0.6, 8), "XLU": (-0.4, 3), "XLE": (0.0, 5)},
        as_of="2026-12-29",
    )
    assert ranked.status == "ok"
    assert ranked.top_symbols == ("XLK", "XLF", "XLE")
    assert ranked.items[0].symbol == "XLK"
    assert ranked.items[0].combined_z == 0.9

    # 2. HTTP / Screen response stays descriptive_only=True with zero exposure until v1.6 promoted
    db_path = tmp_path / "ps_v2.sqlite"
    db.init_db(db_path)
    conn = db.connect(db_path, readonly=False)
    try:
        conn.execute(
            "INSERT INTO cs_scores "
            "(as_of, tier, symbol, factor_id, raw, z_sector_neutral, rank_pct, decile) "
            "VALUES ('2026-12-29', 'A', 'XLK', 'F1_MOM', 0.25, 1.4, 0.95, 10), "
            "('2026-12-29', 'A', 'XLK', 'F2_LOW_RISK', 0.12, 0.4, 0.70, 7)"
        )
        conn.commit()
        res = pillars_screen.build_production_signals(conn)
        assert res.schema_version == "tb.production_signals/2"
        assert res.descriptive_only is True
        assert res.evidence_status == "candidate_unpromoted"
        assert res.p1_tail_overlay.haircut is None
        assert res.composition.p1_haircut is None
        assert res.composition.p2_target_exposure is None
        assert res.composition.effective_equity_budget is None
        assert res.composition.combined_exposure_pct is None
        assert res.sector_cs_ranks.status == "ok"
        assert res.sector_cs_ranks.top_symbols == ["XLK"]
        for it in res.p2_index_cta.items:
            assert it.target_exposure is None
            assert it.effective_exposure is None
    finally:
        conn.close()


def test_sidecar_allowlist_blocks_retired_and_allows_quant_cs() -> None:
    import sys

    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    else:
        pass
    from sidecar import tb_client

    def _allowed(method: str, path: str, ring: int) -> bool:
        table = tb_client.RING0_ALLOWLIST if ring == 0 else tb_client.RING1_ALLOWLIST
        return any(m == method and pat.match(path) for m, pat in table)

    assert _allowed("GET", "/api/quant/cross-section", 0)
    assert _allowed("GET", "/api/quant/factors", 0)
    assert not _allowed("GET", "/api/events", 0)
    assert not _allowed("GET", "/api/simulations", 0)
    assert not _allowed("GET", "/api/math/monte-carlo/preview", 0)
    assert not _allowed("POST", "/api/events", 1)
    assert not _allowed("POST", "/api/simulations", 1)


def test_is_pillar_promoted_v16_requires_promotable_verdict(tmp_path: Path) -> None:
    db_path = tmp_path / "prom_v16.sqlite"
    db.init_db(db_path)
    conn = db.connect(db_path, readonly=False)
    try:
        spec_hash_fail = "a" * 64
        spec_hash_ok = "b" * 64
        conn.execute(
            "INSERT INTO strategies "
            "(key, version, spec_hash, status, definition_json, created_at, updated_at) "
            "VALUES ('p1_macro_4pillar_overlay', 1, ?, 'draft', '{}', "
            "'2026-12-29T00:00:00Z', '2026-12-29T00:00:00Z')",
            (spec_hash_fail,),
        )
        conn.execute(
            "INSERT INTO strategy_trials ("
            "created_at, engine_version, protocol_version, spec_hash, spec_json, "
            "hypothesis_family, objective_enum, mode, actor, data_fingerprint, "
            "data_tier, survivorship_unverified, dev_start, dev_end, oos_start, "
            "is_first_for_hash, dev_pass, verdict, lineage_json, python_version, "
            "report_json, row_hash"
            ") VALUES ('2026-12-29T00:00:00Z', 'strategy-v3.0', 'strategy-proto-v1.6', ?, '{}', "
            "'macro_tail', 'drawdown', 'explore', 'agent', 'fp1', "
            "'tradeable_etf', 0, '2015-01-01', '2022-11-30', '2022-12-01', "
            "1, 0, 'fail_dev', '{}', '3.12', "
            '\'{"dsr": {"dsr": 0.42, "n_trials_total": 19}}\', ?)',
            (spec_hash_fail, "1" * 64),
        )
        # Drop trigger on disposable test DB to simulate promoted row whose v1.6 rerun failed.
        conn.execute("DROP TRIGGER IF EXISTS trg_strategies_promote_requires_trial_update")
        conn.execute(
            "UPDATE strategies SET status = 'promoted' WHERE key = 'p1_macro_4pillar_overlay'"
        )
        conn.commit()
        assert pillars_screen._is_pillar_promoted_v16(conn, "p1_macro_4pillar_overlay") is False

        conn.execute(
            "INSERT INTO strategies "
            "(key, version, spec_hash, status, definition_json, created_at, updated_at) "
            "VALUES ('p2_spx_qqq_tsmom', 1, ?, 'draft', '{}', "
            "'2026-12-29T00:00:00Z', '2026-12-29T00:00:00Z')",
            (spec_hash_ok,),
        )
        conn.execute(
            "INSERT INTO strategy_trials ("
            "created_at, engine_version, protocol_version, spec_hash, spec_json, "
            "hypothesis_family, objective_enum, mode, actor, data_fingerprint, "
            "data_tier, survivorship_unverified, dev_start, dev_end, oos_start, "
            "p_value, is_first_for_hash, fdr_pass, dev_pass, oos_pass, oos_peek_count, "
            "verdict, evidence_grade, lineage_json, python_version, report_json, "
            "prev_row_hash, row_hash"
            ") VALUES ('2026-12-29T00:01:00Z', 'strategy-v3.0', 'strategy-proto-v1.6', ?, '{}', "
            "'tsmom', 'risk_adjusted', 'promote_check', 'human', 'fp2', "
            "'tradeable_etf', 0, '2015-01-01', '2022-11-30', '2022-12-01', "
            "0.01, 1, 1, 1, 1, 1, "
            "'promotable', 'dev_significant_oos_consistent', '{}', '3.12', '{}', ?, ?)",
            (spec_hash_ok, "1" * 64, "2" * 64),
        )
        conn.execute("UPDATE strategies SET status = 'promoted' WHERE key = 'p2_spx_qqq_tsmom'")
        conn.commit()
        assert pillars_screen._is_pillar_promoted_v16(conn, "p2_spx_qqq_tsmom") is True
    finally:
        conn.close()


def test_tb_schema_production_signals_v2_and_retired_schemas(capsys) -> None:
    import json

    from app.cli import main as cli_main

    assert cli_main(["schema", "production-signals", "--json"]) == 0
    out, err = capsys.readouterr()
    assert err == ""
    doc = json.loads(out)
    assert doc["title"].startswith("tb.production_signals/2") or "tb.production_signals/2" in out

    assert cli_main(["schema", "simulate run", "--json"]) == 11
    capsys.readouterr()
    assert cli_main(["schema", "events qualify", "--json"]) == 11
    capsys.readouterr()


def test_strategy_summary_hydrates_dsr_and_m_without_full_report(tmp_path: Path) -> None:
    import json
    from datetime import UTC, datetime

    from app.screens import _strategies_hydration as hydration
    from tests.test_v23_proto_v16 import _make_single_spec, _spec_json

    db_path = tmp_path / "strat_dsr.sqlite"
    db.init_db(db_path)
    conn = db.connect(db_path, readonly=False)
    try:
        spec = _make_single_spec(name="DSR Summary Test")
        spec_json = _spec_json(spec)
        sh = spec.spec_hash()
        conn.execute(
            "INSERT INTO strategies "
            "(key, version, spec_hash, status, definition_json, created_at, updated_at) "
            "VALUES ('dsr_sum_test', 1, ?, 'draft', ?, "
            "'2026-12-29T00:00:00Z', '2026-12-29T00:00:00Z')",
            (sh, spec_json),
        )
        conn.execute(
            "INSERT INTO strategy_trials ("
            "created_at, engine_version, protocol_version, spec_hash, spec_json, "
            "hypothesis_family, objective_enum, mode, actor, data_fingerprint, "
            "data_tier, survivorship_unverified, dev_start, dev_end, oos_start, "
            "p_value, is_first_for_hash, dev_pass, verdict, lineage_json, python_version, "
            "report_json, row_hash"
            ") VALUES ('2026-12-29T00:00:00Z', 'strategy-v3.0', 'strategy-proto-v1.6', ?, ?, "
            "'fam_dsr', 'drawdown', 'explore', 'agent', 'fp3', "
            "'tradeable_etf', 0, '2015-01-01', '2022-11-30', '2022-12-01', "
            "0.02, 1, 1, 'pass_dev', '{}', '3.12', ?, ?)",
            (sh, spec_json, json.dumps({"dsr": {"dsr": 0.8123, "n_trials_total": 31}}), "3" * 64),
        )
        conn.commit()
        res = hydration._build_list_strategies(
            conn,
            datetime(2026, 12, 29, 12, 0, tzinfo=UTC),
            clean_key="dsr_sum_test",
            status=None,
            include_archived=True,
            limit=20,
            summary=True,
        )
        assert len(res.items) == 1
        it = res.items[0]
        assert it.latest_trial is not None
        assert it.latest_trial.report == {}
        assert it.latest_dsr == 0.8123
        assert it.dsr_m_total_registered == 31
    finally:
        conn.close()
