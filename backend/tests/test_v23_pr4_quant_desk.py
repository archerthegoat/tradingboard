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
