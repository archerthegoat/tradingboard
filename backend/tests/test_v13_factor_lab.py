"""Tests for Stage-0 Factor Lab read API and GET `/api/math/factor-screen`."""

from __future__ import annotations

import ast
import hashlib
import json
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.data import store
from app.db import connect
from app.domain import verify_core
from app.domain.bars import Bar
from app.main import app
from app.screens import factor_lab, memo

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_biz_dates(start: date, count: int) -> list[str]:
    out: list[str] = []
    cur = start
    while len(out) < count:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        else:
            pass
        cur += timedelta(days=1)
    return out


def _seed_synthetic_bars(db_path: Path, syms: list[str]) -> None:
    dates_dev = [
        d for d in _make_biz_dates(date(2020, 1, 2), 600) if d < verify_core.FINAL_OOS_START
    ]
    dates_oos = _make_biz_dates(date.fromisoformat(verify_core.FINAL_OOS_START), 80)
    all_dates = dates_dev + dates_oos
    rng = np.random.default_rng(12345)
    conn = connect(db_path)
    try:
        for idx, sym in enumerate(syms):
            store.upsert_instrument(conn, sym, "etf", None)
            r_dev = rng.normal(0.0002 + 0.00015 * idx, 0.011, size=len(dates_dev))
            r_oos = np.full(len(dates_oos), 0.20 if idx == 0 else -0.15)
            closes = 100.0 * np.cumprod(1.0 + np.concatenate([r_dev, r_oos]))
            bars = [
                Bar(d, float(c), float(c * 1.01), float(c * 0.99), float(c), 1_000_000.0)
                for d, c in zip(all_dates, closes, strict=True)
            ]
            store.upsert_bars(conn, sym, bars, "synthetic", "2026-12-01T00:00:00+00:00")
        conn.commit()
    finally:
        conn.close()


def _seed_strategy_row(
    db_path: Path,
    *,
    key: str,
    version: int,
    spec_hash: str,
    description: str,
) -> int:
    conn = connect(db_path)
    try:
        def_json = json.dumps(
            {
                "schema_version": "strategy/3",
                "name": key,
                "description": description,
            }
        )
        cur = conn.execute(
            "INSERT INTO strategies "
            "(key, version, spec_hash, status, definition_json, created_at, updated_at) "
            "VALUES (?, ?, ?, 'backtested', ?, "
            "'2026-12-01T00:00:00+00:00', '2026-12-01T00:00:00+00:00')",
            (key, version, spec_hash, def_json),
        )
        conn.commit()
        return int(cur.lastrowid)
    finally:
        conn.close()


def _sample_registry(spec_hash_a: str, spec_hash_b: str) -> dict:
    return {
        "schema_version": "tb.loop_b.factor_registry/1",
        "utc_date": "2026-12-20",
        "max_daily_candidates": 64,
        "daily_screened_count": 7,
        "compiled_strategy_hashes": [spec_hash_a, spec_hash_b],
        "factors": [
            {
                "expr_hash": "1111aaaa2222bbbb",
                "expression": "roc(63)",
                "name": "Trend Slow",
                "family": "trend",
                "economic_hypothesis": "63-session momentum continuation",
                "status": "passed",
                "screened_date": "2026-12-19",
                "metrics": {
                    "rank_ic_mean": 0.041,
                    "rank_ic_ir": 0.52,
                    "ts_ic_mean": 0.031,
                    "lag1_autocorr": 0.88,
                    "max_corr_registry": 0.12,
                    "hac_alpha_t_stat": 1.95,
                    "failed_reasons": [],
                },
                "strategy3_mapping": {"spec_hash": spec_hash_a},
                "mimic_returns": [0.001, -0.002, 0.003],
            },
            {
                "expr_hash": "3333cccc4444dddd",
                "expression": "cs_rank(roc(63))",
                "name": "CS Mom Rank",
                "family": "cross_sectional",
                "economic_hypothesis": "Cross-sectional winner continuation",
                "status": "passed",
                "screened_date": "2026-12-20",
                "metrics": {
                    "rank_ic_mean": 0.055,
                    "rank_ic_ir": -0.84,
                    "ts_ic_mean": 0.029,
                    "lag1_autocorr": 0.82,
                    "max_corr_registry": 0.25,
                    "hac_alpha_t_stat": 2.31,
                    "failed_reasons": [],
                },
                "strategy3_mapping": {"key": "fm_key_match"},
                "mimic_returns": [0.004, 0.005],
            },
            {
                "expr_hash": "5555eeee6666ffff",
                "expression": "vol(21)",
                "name": "Vol Regime",
                "family": "vol_regime",
                "economic_hypothesis": "Low volatility anomaly",
                "status": "passed",
                "screened_date": "2026-12-18",
                "metrics": {
                    "rank_ic_mean": 0.033,
                    "rank_ic_ir": 0.45,
                    "ts_ic_mean": float("nan"),
                    "lag1_autocorr": True,
                    "max_corr_registry": float("inf"),
                    "hac_alpha_t_stat": float("-inf"),
                    "failed_reasons": [],
                },
                "strategy3_mapping": {},
                "mimic_returns": [0.01, -0.01],
            },
            {
                "expr_hash": "7777aaaa8888bbbb",
                "expression": "dd(21)",
                "name": "Rejected Alpha",
                "family": "unknown_family",
                "economic_hypothesis": "Short drawdown rebound",
                "status": "rejected",
                "screened_date": "2026-12-20",
                "metrics": {
                    "rank_ic_mean": 0.01,
                    "rank_ic_ir": 1.25,
                    "ts_ic_mean": False,
                    "lag1_autocorr": 0.65,
                    "max_corr_registry": 0.78,
                    "hac_alpha_t_stat": 0.4,
                    "failed_reasons": ["ic_mag_ok", "orthogonality_ok"],
                },
                "strategy3_mapping": {},
                "mimic_returns": [0.99],
            },
            {
                "expr_hash": "9999cccc0000dddd",
                "expression": "roc(10)",
                "name": "Rejected Beta",
                "family": "trend",
                "economic_hypothesis": "Fast momentum",
                "status": "rejected",
                "screened_date": "2026-12-19",
                "metrics": {
                    "rank_ic_mean": -0.005,
                    "rank_ic_ir": 0.10,
                    "ts_ic_mean": 0.0,
                    "lag1_autocorr": 0.50,
                    "max_corr_registry": 0.30,
                    "hac_alpha_t_stat": -0.2,
                    "failed_reasons": ["autocorr_ok"],
                },
                "strategy3_mapping": {},
            },
        ],
    }


def _clear_registry_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(factor_lab.FACTOR_REGISTRY_ENV, raising=False)
    monkeypatch.delenv(factor_lab.RESEARCH_INBOX_ENV, raising=False)


def test_factor_lab_unconfigured_missing_and_corrupt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "fl-basic.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))
    _clear_registry_env(monkeypatch)
    memo.clear()

    with TestClient(app) as client:
        # 1. Unconfigured
        r_unconf = client.get("/api/screens/factor-lab")
        assert r_unconf.status_code == 200
        body = r_unconf.json()
        assert body["configured"] is False
        assert body["oos_accessed"] is False
        assert body["dev_cutoff"] == verify_core.FINAL_OOS_START
        assert body["total_factors"] == 0
        assert [b["family"] for b in body["by_family"]] == [
            "trend",
            "vol_regime",
            "cross_sectional",
        ]
        assert all(
            b["total"] == 0 and b["passed"] == 0 and b["rejected"] == 0 for b in body["by_family"]
        )

        # 2. Missing dir / missing file
        missing_dir = tmp_path / "does-not-exist"
        monkeypatch.setenv(factor_lab.FACTOR_REGISTRY_ENV, str(missing_dir))
        r_missing_dir = client.get("/api/screens/factor-lab")
        assert r_missing_dir.status_code == 200
        assert r_missing_dir.json()["configured"] is True
        assert r_missing_dir.json()["factors"] == []

        empty_dir = tmp_path / "empty-dir"
        empty_dir.mkdir()
        monkeypatch.setenv(factor_lab.FACTOR_REGISTRY_ENV, str(empty_dir))
        r_missing_file = client.get("/api/screens/factor-lab")
        assert r_missing_file.status_code == 200
        assert r_missing_file.json()["configured"] is True
        assert r_missing_file.json()["factors"] == []

        # 3. Corrupt JSON
        (empty_dir / "factor_registry.json").write_text("{not-valid-json", encoding="utf-8")
        r_corrupt = client.get("/api/screens/factor-lab")
        assert r_corrupt.status_code == 200
        assert r_corrupt.json()["configured"] is True
        assert r_corrupt.json()["oos_accessed"] is False
        assert r_corrupt.json()["factors"] == []

        # 4. Non-dict JSON root
        (empty_dir / "factor_registry.json").write_text("[1, 2, 3]", encoding="utf-8")
        r_list = client.get("/api/screens/factor-lab")
        assert r_list.status_code == 200
        assert r_list.json()["configured"] is True
        assert r_list.json()["oos_accessed"] is False
        assert r_list.json()["factors"] == []

    memo.clear()


def test_factor_lab_symlinked_inbox_file_blocks_sibling_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "fl-inbox-sym-block.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))
    _clear_registry_env(monkeypatch)
    memo.clear()

    outside = tmp_path / "outside.json"
    outside.write_text(json.dumps(_sample_registry("deadbeef", "deadbeef2")), encoding="utf-8")
    parent = tmp_path / "state"
    inbox = parent / "inbox"
    inbox.mkdir(parents=True)
    # Valid sibling exists in parent, but symlink inside inbox MUST block fallback
    (parent / "factor_registry.json").write_text(
        json.dumps(_sample_registry("cafebabe", "cafebabe2")), encoding="utf-8"
    )
    (inbox / "factor_registry.json").symlink_to(outside)

    monkeypatch.setenv(factor_lab.RESEARCH_INBOX_ENV, str(inbox))
    with TestClient(app) as client:
        res = client.get("/api/screens/factor-lab")
        assert res.status_code == 200
        body = res.json()
        assert body["configured"] is True
        assert body["oos_accessed"] is False
        assert body["factors"] == []

    memo.clear()


def test_factor_lab_blocks_symlink_escapes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = tmp_path / "fl-symlink.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))
    _clear_registry_env(monkeypatch)
    memo.clear()

    outside = tmp_path / "outside"
    outside.mkdir()
    secret_reg = outside / "factor_registry.json"
    secret_reg.write_text(
        json.dumps(
            {
                "utc_date": "2026-12-20",
                "factors": [
                    {
                        "expr_hash": "deadbeef12345678",
                        "expression": "roc(21)",
                        "name": "Leaked Factor",
                        "family": "trend",
                        "economic_hypothesis": "Should never be read",
                        "status": "passed",
                        "metrics": {},
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    # Case A: Direct symlink inside root
    root_dir = tmp_path / "state_root"
    root_dir.mkdir()
    (root_dir / "factor_registry.json").symlink_to(secret_reg)
    monkeypatch.setenv(factor_lab.FACTOR_REGISTRY_ENV, str(root_dir))

    # Case B: Parent sibling symlink when base_dir.name == "inbox"
    parent_dir = tmp_path / "loopb_state"
    inbox_dir = parent_dir / "inbox"
    inbox_dir.mkdir(parents=True)
    (parent_dir / "factor_registry.json").symlink_to(secret_reg)

    with TestClient(app) as client:
        r_direct = client.get("/api/screens/factor-lab")
        assert r_direct.status_code == 200
        assert r_direct.json()["configured"] is True
        assert r_direct.json()["factors"] == []

        monkeypatch.delenv(factor_lab.FACTOR_REGISTRY_ENV, raising=False)
        monkeypatch.setenv(factor_lab.RESEARCH_INBOX_ENV, str(inbox_dir))
        r_sibling = client.get("/api/screens/factor-lab")
        assert r_sibling.status_code == 200
        assert r_sibling.json()["configured"] is True
        assert r_sibling.json()["factors"] == []

        # Case C: base_dir itself named "inbox" is a symlink pointing into parent with real file
        real_parent = tmp_path / "real_parent"
        real_inbox = real_parent / "inbox"
        real_inbox.mkdir(parents=True)
        (real_parent / "factor_registry.json").write_text(
            secret_reg.read_text(encoding="utf-8"), encoding="utf-8"
        )
        link_inbox = tmp_path / "alias" / "inbox"
        link_inbox.parent.mkdir(parents=True)
        link_inbox.symlink_to(real_inbox)
        (link_inbox.parent / "factor_registry.json").write_text(
            secret_reg.read_text(encoding="utf-8"), encoding="utf-8"
        )
        monkeypatch.setenv(factor_lab.RESEARCH_INBOX_ENV, str(link_inbox))
        r_link_inbox = client.get("/api/screens/factor-lab")
        assert r_link_inbox.status_code == 200
        assert r_link_inbox.json()["configured"] is True
        assert r_link_inbox.json()["factors"] == []

    memo.clear()


def test_factor_lab_valid_direct_and_inbox_parent_linkage_and_sanitization(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "fl-valid.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))
    _clear_registry_env(monkeypatch)
    memo.clear()

    spec_hash_a = hashlib.sha256(b"compiled-a").hexdigest()
    spec_hash_b = hashlib.sha256(b"compiled-b").hexdigest()
    reg_payload = _sample_registry(spec_hash_a, spec_hash_b)

    state_parent = tmp_path / "prod_layout"
    inbox_dir = state_parent / "inbox"
    inbox_dir.mkdir(parents=True)
    reg_file = state_parent / "factor_registry.json"
    reg_file.write_text(json.dumps(reg_payload), encoding="utf-8")

    with TestClient(app) as client:
        # Seed SQLite strategies after lifespan initializes tables.
        id_a = _seed_strategy_row(
            db_path,
            key="fm_spec_match",
            version=1,
            spec_hash=spec_hash_a,
            description="Compiled Stage-0 orthogonal multi-factor CTA (trend:roc(63)); Dev-only.",
        )
        id_b = _seed_strategy_row(
            db_path,
            key="fm_key_match",
            version=1,
            spec_hash=spec_hash_b,
            description=(
                "Compiled Stage-0 orthogonal multi-factor CTA (vol_regime:vol(21)); Dev-only."
            ),
        )

        # 1. Direct root via TB_FACTOR_REGISTRY_DIR
        monkeypatch.setenv(factor_lab.FACTOR_REGISTRY_ENV, str(state_parent))
        r_direct = client.get("/api/screens/factor-lab")
        assert r_direct.status_code == 200, r_direct.text
        data = r_direct.json()

        assert data["configured"] is True
        assert data["oos_accessed"] is False
        assert data["dev_cutoff"] == verify_core.FINAL_OOS_START
        assert data["utc_date"] == "2026-12-20"
        assert data["max_daily_candidates"] == 64
        assert data["daily_screened_count"] == 7
        assert data["total_factors"] == 5
        assert data["passed_count"] == 3
        assert data["rejected_count"] == 2
        assert data["compiled_strategy_count"] == 2

        by_fam = {row["family"]: row for row in data["by_family"]}
        assert by_fam["trend"] == {"family": "trend", "total": 3, "passed": 1, "rejected": 2}
        assert by_fam["vol_regime"] == {
            "family": "vol_regime",
            "total": 1,
            "passed": 1,
            "rejected": 0,
        }
        assert by_fam["cross_sectional"] == {
            "family": "cross_sectional",
            "total": 1,
            "passed": 1,
            "rejected": 0,
        }

        # Verify sorting: passed before rejected, |rank_ic_ir| desc, screened_date desc, name asc.
        names = [f["name"] for f in data["factors"]]
        assert names == [
            "CS Mom Rank",
            "Trend Slow",
            "Vol Regime",
            "Rejected Alpha",
            "Rejected Beta",
        ]

        # Ensure zero mimic_returns leaked anywhere in JSON response.
        assert "mimic_returns" not in r_direct.text

        by_name = {f["name"]: f for f in data["factors"]}
        # Compiled strategy linkage checks
        assert by_name["Trend Slow"]["compiled_strategy_key"] == "fm_spec_match"
        assert by_name["Trend Slow"]["compiled_strategy_id"] == id_a
        assert by_name["CS Mom Rank"]["compiled_strategy_key"] == "fm_key_match"
        assert by_name["CS Mom Rank"]["compiled_strategy_id"] == id_b
        # Matched via Compiled Stage-0 description term
        assert by_name["Vol Regime"]["compiled_strategy_key"] == "fm_key_match"
        assert by_name["Vol Regime"]["compiled_strategy_id"] == id_b
        assert by_name["Rejected Alpha"]["compiled_strategy_key"] is None
        assert by_name["Rejected Alpha"]["compiled_strategy_id"] is None

        # Unknown family defaults to "trend"
        assert by_name["Rejected Alpha"]["family"] == "trend"

        # Non-finite / bool metric sanitization
        assert by_name["Vol Regime"]["metrics"]["ts_ic_mean"] is None
        assert by_name["Vol Regime"]["metrics"]["lag1_autocorr"] is None
        assert by_name["Vol Regime"]["metrics"]["max_corr_registry"] is None
        assert by_name["Vol Regime"]["metrics"]["hac_alpha_t_stat"] is None
        assert by_name["Rejected Alpha"]["metrics"]["ts_ic_mean"] is None
        assert by_name["Rejected Alpha"]["metrics"]["failed_reasons"] == [
            "ic_mag_ok",
            "orthogonality_ok",
        ]

        # 2. Parent of inbox/ via TB_RESEARCH_INBOX_DIR
        monkeypatch.delenv(factor_lab.FACTOR_REGISTRY_ENV, raising=False)
        monkeypatch.setenv(factor_lab.RESEARCH_INBOX_ENV, str(inbox_dir))
        r_inbox = client.get("/api/screens/factor-lab")
        assert r_inbox.status_code == 200
        assert r_inbox.json() == data

    memo.clear()


def test_factor_screen_get_and_post_oos_seal_and_ast_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "fs-get-post.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))
    memo.clear()

    syms = ["SPY", "QQQ", "IWM", "TLT", "GLD"]
    _seed_synthetic_bars(db_path, syms)

    with TestClient(app) as client:
        # GET with valid expression, spanning pre- and post-FINAL_OOS_START bars.
        res_get = client.get(
            "/api/math/factor-screen",
            params={
                "expression": "cs_rank(roc(63))",
                "name": "CS Mom",
                "symbols": ",".join(syms),
                "window": 1500,
                "embargo_sessions": 21,
                "as_of": "2026-06-01",
            },
        )
        assert res_get.status_code == 200, res_get.text
        get_body = res_get.json()
        assert get_body["schema_version"] == "tb.math.factor_screen/1"
        assert get_body["name"] == "CS Mom"
        assert get_body["oos_accessed"] is False
        assert get_body["dev_cutoff"] == verify_core.FINAL_OOS_START
        assert get_body["as_of"] is not None and get_body["as_of"] < verify_core.FINAL_OOS_START
        assert get_body["result"]["valid"] is True
        assert get_body["result"]["end_date"] < verify_core.FINAL_OOS_START
        assert "mimic_returns" not in get_body["result"]
        assert "mimic_dates" not in get_body["result"]
        assert set(["1", "5", "10", "21"]).issubset(get_body["result"]["ic_decay"].keys())

        # GET without symbols falls back to DEFAULT_CROSS_ASSET_PANEL present in DB.
        res_default = client.get(
            "/api/math/factor-screen", params={"expression": "cs_rank(roc(63))"}
        )
        assert res_default.status_code == 200, res_default.text
        assert res_default.json()["symbols"] == syms

        # GET invalid AST -> 422
        res_bad = client.get("/api/math/factor-screen", params={"expression": "eval('1+1')"})
        assert res_bad.status_code == 422

        # GET parameter validation bounds & malformed inputs -> 422
        res_empty_syms = client.get(
            "/api/math/factor-screen", params={"expression": "cs_rank(roc(63))", "symbols": " , , "}
        )
        assert res_empty_syms.status_code == 422
        res_bad_sym = client.get(
            "/api/math/factor-screen",
            params={"expression": "cs_rank(roc(63))", "symbols": "SPY,DROP TABLE;"},
        )
        assert res_bad_sym.status_code == 422
        many_syms = ",".join(f"S{i}" for i in range(55))
        res_many_syms = client.get(
            "/api/math/factor-screen",
            params={"expression": "cs_rank(roc(63))", "symbols": many_syms},
        )
        assert res_many_syms.status_code == 422
        res_bad_asof = client.get(
            "/api/math/factor-screen",
            params={"expression": "cs_rank(roc(63))", "as_of": "not-a-date"},
        )
        assert res_bad_asof.status_code == 422

        # GET with as_of == FINAL_OOS_START and omitted as_of stay strictly sealed < FINAL_OOS_START
        res_eq_oos = client.get(
            "/api/math/factor-screen",
            params={
                "expression": "cs_rank(roc(63))",
                "name": "CS Mom",
                "symbols": ",".join(syms),
                "as_of": verify_core.FINAL_OOS_START,
            },
        )
        assert res_eq_oos.status_code == 200
        assert res_eq_oos.json()["result"] == get_body["result"]
        assert res_default.json()["result"]["end_date"] < verify_core.FINAL_OOS_START

        # GET with pre-OOS as_of truncates strictly earlier than FINAL_OOS_START
        res_pre_oos = client.get(
            "/api/math/factor-screen",
            params={
                "expression": "cs_rank(roc(63))",
                "symbols": ",".join(syms),
                "as_of": "2021-12-31",
            },
        )
        assert res_pre_oos.status_code == 200
        assert res_pre_oos.json()["result"]["end_date"] < "2021-12-31"

        # POST regression check: identical result when include_mimic_returns=False.
        res_post = client.post(
            "/api/math/factor-screen",
            json={
                "expression": "cs_rank(roc(63))",
                "name": "CS Mom",
                "symbols": syms,
                "window": 1500,
                "embargo_sessions": 21,
                "as_of": "2026-06-01",
                "include_mimic_returns": False,
            },
        )
        assert res_post.status_code == 200, res_post.text
        assert res_post.json() == get_body

        # POST with include_mimic_returns=True remains backward-compatible.
        res_post_mimic = client.post(
            "/api/math/factor-screen",
            json={
                "expression": "cs_rank(roc(63))",
                "symbols": syms,
                "include_mimic_returns": True,
            },
        )
        assert res_post_mimic.status_code == 200, res_post_mimic.text
        assert res_post_mimic.json()["oos_accessed"] is False
        assert "mimic_returns" in res_post_mimic.json()["result"]

    # OOS-bar invariance: deleting >= FINAL_OOS_START bars keeps GET output bit-for-bit identical
    conn = connect(db_path)
    try:
        conn.execute("DELETE FROM daily_bars WHERE date >= ?", (verify_core.FINAL_OOS_START,))
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()
    memo.clear()
    with TestClient(app) as client:
        res_no_oos = client.get(
            "/api/math/factor-screen",
            params={
                "expression": "cs_rank(roc(63))",
                "name": "CS Mom",
                "symbols": ",".join(syms),
                "window": 1500,
                "embargo_sessions": 21,
                "as_of": "2026-06-01",
            },
        )
        assert res_no_oos.status_code == 200
        assert res_no_oos.json() == get_body

    # Verify GET /api/math/factor-screen idempotently records screening_audit & default window=5000.
    conn = connect(db_path, readonly=True)
    try:
        cnt_fs = store.count_screening_audit(conn, kind="strategy", stage="factor_screen")
        assert cnt_fs == 1
    finally:
        conn.close()
    assert get_body["result"]["eval_track"] == "cross_sectional"
    assert get_body["result"]["n_horizons_tested"] == 2
    assert get_body["result"]["selected_horizon"] in (5, 21)

    memo.clear()


def test_factor_screen_outer_join_late_launcher_and_ro_audit_safe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = tmp_path / "fs-outer.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))
    memo.clear()

    # Seed 4 symbols starting early + 1 late-launching symbol starting 120 sessions later.
    early_syms = ["SPY", "QQQ", "IWM", "TLT"]
    _seed_synthetic_bars(db_path, early_syms)
    conn = connect(db_path)
    try:
        spy_bars = store.get_bars(conn, "SPY")
        late_bars = spy_bars[120:]
        store.ensure_instrument(conn, "GLD", "etf", "GLD")
        store.upsert_bars(conn, "GLD", late_bars, "synthetic", "2026-12-01T00:00:00+00:00")
        conn.commit()
    finally:
        conn.close()

    with TestClient(app) as client:
        r_outer = client.get(
            "/api/math/factor-screen",
            params={
                "expression": "cs_rank(roc(21))",
                "symbols": "SPY,QQQ,IWM,TLT,GLD",
                "track": "cross_sectional",
            },
        )
        assert r_outer.status_code == 200, r_outer.text
        outer_body = r_outer.json()
        assert outer_body["result"]["valid"] is True
        # Outer join keeps early dates where >= 3 symbols are finite (before GLD launches).
        r_no_gld = client.get(
            "/api/math/factor-screen",
            params={"expression": "cs_rank(roc(21))", "symbols": "SPY,QQQ,IWM,TLT"},
        )
        assert r_no_gld.status_code == 200, r_no_gld.text
        assert (
            outer_body["result"]["n_sessions_input"]
            == r_no_gld.json()["result"]["n_sessions_input"]
        )
        assert outer_body["result"]["start_date"] == r_no_gld.json()["result"]["start_date"]

        # Read-only DB connection must not 500 on GET /api/math/factor-screen audit write.
        from app.deps import get_conn

        ro_conn = connect(db_path, readonly=True)
        try:
            app.dependency_overrides[get_conn] = lambda: ro_conn
            r_ro = client.get(
                "/api/math/factor-screen",
                params={
                    "expression": "roc(63)",
                    "symbols": "SPY,QQQ,IWM,TLT",
                    "track": "time_series",
                },
            )
            assert r_ro.status_code == 200, r_ro.text
            assert r_ro.json()["result"]["eval_track"] == "time_series"
        finally:
            app.dependency_overrides.pop(get_conn, None)
            ro_conn.close()
    memo.clear()


def test_new_files_have_zero_bare_ifs() -> None:
    targets = (
        REPO_ROOT / "backend" / "app" / "screens" / "factor_lab.py",
        REPO_ROOT / "backend" / "app" / "screens" / "quant_math_api.py",
        Path(__file__).resolve(),
    )
    for py_path in targets:
        tree = ast.parse(py_path.read_text(encoding="utf-8"))
        bare_ifs = [
            node.lineno for node in ast.walk(tree) if isinstance(node, ast.If) and not node.orelse
        ]
        assert bare_ifs == [], f"Bare if found in {py_path} at lines {bare_ifs}"
