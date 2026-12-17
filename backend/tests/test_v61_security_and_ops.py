"""v6.1 Track A comprehensive security, 0-peek OOS oracle, tier-map, and Linux ops tests.

Verifies:
1. Both 0-peek OOS oracles are permanently closed:
   - `GET /api/strategies/{id}/signal` & `tb strategy signal` physically truncate before
     `FINAL_OOS_START` for unpromoted strategies (bit-identical under 10x OOS mutation and across
     distinct OOS `as_of` dates), while promoted+verified strategies evaluate OOS/live dates.
   - `GET /api/events/{id}/co-occurrence` physically truncates `<= dev_cutoff` for unpromoted events
     (zero OOS triggers or OOS macro dates leaked) and reveals OOS only once promoted.
   - `tb event-backtest --as-of <OOS_DATE>` caps `evaluate_live_prompt` at `backtest_cutoff` so
     `live.triggered` never leaks OOS values.
2. `tier-map.yaml` classifies `scripts/mode_b_worker.py`, `scripts/mode_b_runner.sh`,
   `scripts/scan_agent_issues.py`, `.github/ISSUE_TEMPLATE/agent_task.yml`, and `ops/research/**`
   as `gate_infra`, and `backend/app/schema_latest.sql`, `backend/app/actions/**`,
   `backend/app/screens/radar.py`, `backend/app/screens/_strategies_*.py`,
   `backend/app/screens/_events_*.py`, `backend/app/screens/quant_math_api.py`, and
   `backend/app/cli/{events,strategies,qualify,ops_cmd,transport}.py` as `T1`, blocking Mode B
   bot PRs and excluding `backend/app/schema_latest.sql` in `scripts/scan_agent_issues.py`.
3. Dual-token write-gate hardening:
   - Under default `TB_OOS_PEEK_POLICY=human_only`, legacy `TB_WRITE_TOKEN` is rejected (`403`) on
     privileged routes (HTTP + CLI) while remaining backward-compatible on standard writes.
   - `TB_AGENT_TOKEN` is blocked (`403`) on `/api/strategies/{id}/unpublish`,
     `/api/events/{id}/unpublish`, `DELETE /api/valuation/dossiers/{symbol}?purge=true`, and any
     `POST /api/strategies` or `POST /api/events` that would silently auto-unpublish a promoted
     strategy, published event, or published composite dependent event.
   - `TB_AGENT_TOKEN` retains standard `PUT` dossier, soft archive (`purge=false`), and non-promoted
     draft creation permissions.
4. Production deploy safety & systemd hardening:
   - `scripts/deploy-linux.sh` executes `make backup` + offline `init_db()` + `chmod 600` (`.env`
     & SQLite DB) BEFORE `systemctl restart`, aborts before restart if offline migration fails, and
     defaults to `HEALTH_RETRIES=60` with `--max-time 15`.
   - `ops/systemd/refresh-job.sh` uses a lockfile (`data/logs/refresh.lock`) to prevent overlapping
     refresh/catchup/weekly runs and wires non-fatal post-bars dividend sync before `make backup`.
   - All 4 core systemd service templates enforce BLAS thread caps, `MemoryMax`, and sandboxing.
"""

from __future__ import annotations

import fcntl
import importlib.util
import json
import math
import os
import stat
import subprocess
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import db, deps
from app.cli import main as cli_main
from app.data import store
from app.domain import events_validation as ev_val
from app.domain import strategy_spec as sp
from app.domain import verify_core
from app.domain.bars import Bar
from app.main import app
from app.screens import memo
from app.screens import strategies as strat_screen

REPO_ROOT = Path(__file__).resolve().parents[2]
DEPLOY_SCRIPT = REPO_ROOT / "scripts" / "deploy-linux.sh"
REFRESH_SCRIPT = REPO_ROOT / "ops" / "systemd" / "refresh-job.sh"
NOW = datetime(2026, 12, 1, 15, 0, tzinfo=UTC)
AGENT_TOKEN = "tb-v61-track-a-agent-token"
HUMAN_TOKEN = "tb-v61-track-a-human-token"
LEGACY_TOKEN = "tb-v61-track-a-legacy-token"


def _load_script_module(name: str, path: Path) -> Any:
    if name in sys.modules:
        return sys.modules[name]
    else:
        pass
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _weekdays(start: date, count: int) -> list[str]:
    out: list[str] = []
    cur = start
    while len(out) < count:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        else:
            pass
        cur += timedelta(days=1)
    return out


def _seed_oos_oracle_db(db_path: Path, *, oos_mut_mult: float = 1.0) -> list[str]:
    """Seed a multi-year Dev + OOS synthetic DB with optional extreme OOS mutation."""
    days = _weekdays(date(2016, 1, 4), 2600)
    oos_idx = next(i for i, d in enumerate(days) if d >= verify_core.FINAL_OOS_START)
    dev_starts = [240 + i * 200 for i in range(7) if 240 + i * 200 + 80 < oos_idx]
    oos_starts = [
        oos_idx + 30 + i * 150 for i in range(4) if oos_idx + 30 + i * 150 + 80 < len(days)
    ]

    dxy_vals = [100.0] * len(days)
    boost_days: set[int] = set()
    for st in dev_starts:
        for k in range(12):
            if st + k < len(days):
                dxy_vals[st + k] = 160.0
            else:
                pass
        for k in range(1, 64):
            if st + k < len(days):
                boost_days.add(st + k)
            else:
                pass
    for st in oos_starts:
        for k in range(12):
            if st + k < len(days):
                dxy_vals[st + k] = 160.0
            else:
                pass
        for k in range(1, 64):
            if st + k < len(days):
                boost_days.add(st + k)
            else:
                pass

    spx_bars: list[Bar] = []
    spy_bars: list[Bar] = []
    dxy_bars: list[Bar] = []
    vix_bars: list[Bar] = []
    us3m_pts: list[tuple[str, float]] = []
    px = 1000.0
    for idx, day in enumerate(days):
        is_oos = day >= verify_core.FINAL_OOS_START
        pos = idx % 90
        daily_ret = (0.0045 if pos < 50 else -0.0038) + 0.001 * math.sin(idx * 0.7)
        if idx in boost_days:
            daily_ret += 0.0018
        else:
            pass
        px = max(50.0, px * (1.0 + daily_ret))
        eff_px = px * oos_mut_mult if is_oos else px
        if is_oos and oos_mut_mult != 1.0:
            # Flip OOS trend & spike DXY on every OOS day so any OOS leak shows up immediately.
            eff_px = max(10.0, 50.0 + (idx % 5) * 2.0)
            dxy_v = 240.0
            us3m_v = 19.5
        else:
            dxy_v = dxy_vals[idx]
            us3m_v = 3.0
        spx_bars.append(
            Bar(
                day,
                round(eff_px, 4),
                round(eff_px * 1.005, 4),
                round(eff_px * 0.995, 4),
                round(eff_px, 4),
                2e6,
            )
        )
        spy_px = eff_px / 10.0
        spy_bars.append(
            Bar(
                day,
                round(spy_px, 4),
                round(spy_px * 1.005, 4),
                round(spy_px * 0.995, 4),
                round(spy_px, 4),
                5e6,
            )
        )
        dxy_bars.append(Bar(day, dxy_v, dxy_v + 0.5, dxy_v - 0.5, dxy_v, 1e6))
        vix_bars.append(Bar(day, 15.0, 16.0, 14.0, 15.0, 0.0))
        us3m_pts.append((day, us3m_v))

    conn = db.connect(db_path)
    try:
        stamp = NOW.isoformat(timespec="seconds")
        store.upsert_instrument(conn, "SPX", "index", "S&P 500")
        store.upsert_bars(conn, "SPX", spx_bars, "synthetic", stamp)
        store.upsert_instrument(conn, "SPY", "etf", "S&P 500 ETF")
        store.upsert_bars(conn, "SPY", spy_bars, "synthetic", stamp)
        store.upsert_instrument(conn, "DXY", "index", "US Dollar Index")
        store.upsert_bars(conn, "DXY", dxy_bars, "synthetic", stamp)
        store.upsert_instrument(conn, "VIX", "index", "VIX")
        store.upsert_bars(conn, "VIX", vix_bars, "synthetic", stamp)
        store.upsert_instrument(conn, "HYG", "etf", "HYG")
        store.upsert_bars(
            conn, "HYG", [Bar(d, 80.0, 80.0, 80.0, 80.0, 2e7) for d in days], "synthetic", stamp
        )
        store.upsert_instrument(conn, "IEF", "etf", "IEF")
        store.upsert_bars(
            conn, "IEF", [Bar(d, 95.0, 95.0, 95.0, 95.0, 2e7) for d in days], "synthetic", stamp
        )
        store.upsert_instrument(conn, "STOCK_V61", "stock", "Synth V61 Corp")
        store.upsert_bars(
            conn,
            "STOCK_V61",
            [Bar(d, 120.0, 121.0, 119.0, 120.0, 2e6) for d in days[-60:]],
            "synthetic",
            stamp,
        )
        store.insert_watchlist(conn, "STOCK_V61", "watch", False, stamp)
        store.upsert_series(conn, "HY_OAS", [(d, 3.0) for d in days], "synthetic", stamp)
        store.upsert_series(conn, "REAL10Y", [(d, 1.1) for d in days], "synthetic", stamp)
        store.upsert_series(conn, "US3M", us3m_pts, "synthetic", stamp)
        div_rows = [
            (
                days[i],
                99.0 if (days[i] >= verify_core.FINAL_OOS_START and oos_mut_mult != 1.0) else 0.35,
            )
            for i in range(60, len(days), 63)
        ]
        store.replace_dividends(conn, "SPY", days[0], days[-1], div_rows, "synthetic", stamp)
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()
    return days


def _strategy_spec_dict() -> dict[str, Any]:
    return {
        "schema_version": "strategy/1",
        "name": "V61 Zero-Peek Strategy",
        "description": "Synthetic strategy for Track A OOS oracle and write-gate verification.",
        "category": "trend_following",
        "objective_enum": "risk_adjusted",
        "return_basis": "total_return",
        "universe": {"symbols": ["SPY"]},
        "regime": {
            "mode": "signal",
            "signal": {
                "type": "primitive",
                "kind": "close_above_sma",
                "symbol": "SPY",
                "window": 20,
            },
            "exposure_ladder": [0.0, 1.0],
        },
        "sizing": {"mode": "single_asset", "max_single_weight": 1.0},
        "stops": {"mode": "atr_trail", "atr_window": 14, "k_atr": 3.0},
        "execution": {
            "fill_convention": "next_open",
            "cash_yield": "US3M",
            "commission_bps": 1.0,
            "spread_bps": 2.0,
            "slippage_bps": 3.0,
        },
    }


def _event_spec_dict(key: str = "v61_dxy_pulse", threshold: float = 130.0) -> dict[str, Any]:
    return {
        "key": key,
        "name": "V61 美元高位脉冲",
        "rationale": "用于验证 0-peek OOS 隔离与写入权限收敛",
        "conditions": [{"kind": "value", "reading": "DXY", "op": "ge", "threshold": threshold}],
        "gate": {
            "metric": "return",
            "direction": "better",
            "primary_horizon": 63,
            "min_samples": 100,
            "min_spread_pp": 1.5,
            "min_independent_episodes": 4,
        },
        "prompt_active": "美元高位脉冲成立",
        "prompt_inactive": "美元高位脉冲未成立",
        "control_mode": "non_triggered",
        "invalidation_conditions": ["样本外超额收益转负"],
    }


def _dossier_payload(symbol: str = "STOCK_V61") -> dict[str, Any]:
    return {
        "schema_version": "dossier/1",
        "symbol": symbol,
        "title": "V61 Security Dossier",
        "source_label": "trading-assistant",
        "research_as_of": "2026-11-20",
        "review_by": "2027-02-15",
        "business_model": "growth",
        "thesis": {
            "summary": "Synthetic dossier proving agent PUT allowed while purge requires human.",
            "pillars": [
                {
                    "id": "P1",
                    "title": "Core demand",
                    "detail": "Synthetic recurring demand.",
                    "evidence": ["E1"],
                }
            ],
            "variant_perception": "Synthetic variant perception.",
        },
        "runway": {
            "horizon_months": 12,
            "drivers": [
                {
                    "metric": "revenue_growth_pct",
                    "label": "Revenue YoY",
                    "current": 15.0,
                    "target": 18.0,
                    "unit": "%",
                    "by": "FY2027",
                    "evidence": ["E1"],
                }
            ],
            "catalysts": [],
        },
        "peers": {"basis": "forward_pe", "rows": []},
        "valuation": {
            "method": "forward_pe",
            "target_horizon": "2027-11-30",
            "capital_structure": "live",
            "pinned": None,
            "scenarios": {
                "bear": {
                    "probability": 0.25,
                    "multiple": 15.0,
                    "driver_value": 6.0,
                    "driver_label": "FY2 EPS",
                    "narrative": "Bear.",
                },
                "base": {
                    "probability": 0.50,
                    "multiple": 20.0,
                    "driver_value": 8.0,
                    "driver_label": "FY2 EPS",
                    "narrative": "Base.",
                },
                "bull": {
                    "probability": 0.25,
                    "multiple": 25.0,
                    "driver_value": 9.0,
                    "driver_label": "FY2 EPS",
                    "narrative": "Bull.",
                },
            },
        },
        "triggers": [
            {
                "id": "T1",
                "effect": "invalidate",
                "check": {"kind": "manual", "check_by": "2027-02-01"},
                "label": "Manual check",
                "review_note": "Review.",
            }
        ],
        "evidence": [
            {
                "id": "E1",
                "kind": "filing",
                "title": "Synthetic 10-Q",
                "publisher": "SEC EDGAR",
                "as_of": "2026-11-20",
            }
        ],
        "limitations": ["Synthetic fixture."],
    }


def _client_for_db(db_path: Path, now: datetime = NOW) -> TestClient:
    def _override_conn():
        c = db.connect(db_path)
        try:
            yield c
        finally:
            c.close()

    def _override_read_conn():
        c = db.connect(db_path, readonly=True)
        try:
            yield c
        finally:
            c.close()

    app.dependency_overrides[deps.get_conn] = _override_conn
    app.dependency_overrides[deps.get_read_conn] = _override_read_conn
    app.dependency_overrides[deps.get_now] = lambda: now
    memo.clear()
    return TestClient(app)


def _clear_auth_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in (
        deps.AGENT_TOKEN_ENV,
        deps.HUMAN_TOKEN_ENV,
        deps.LEGACY_WRITE_TOKEN_ENV,
        deps.OOS_PEEK_POLICY_ENV,
        "TB_ACTOR",
        "TB_ACTOR_ID",
        "TRADINGBOARD_API_URL",
    ):
        monkeypatch.delenv(var, raising=False)
    deps._reset_legacy_write_token_warning()


def _insert_promotable_strategy_trial(conn: Any, spec: sp.StrategySpec, strategy_id: int) -> None:
    spec_json = json.dumps(strat_screen.spec_to_full_dict(spec), ensure_ascii=False)
    spec_hash = spec.spec_hash()
    fam = store._derive_expected_family_from_resolved_refs(spec, [])
    lin_exp = store.compute_strategy_lineage_snapshot(
        conn,
        spec_json=spec_json,
        hypothesis_family=fam,
        protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
        spec_hash=spec_hash,
        is_new_first_for_hash=True,
        oos_start=verify_core.FINAL_OOS_START,
        oos_scored_start=None,
    )
    exp_rep = {
        "verdict": "pass_dev",
        "spec_hash": spec_hash,
        "mode": "explore",
        "hypothesis_family": fam,
        "data_fingerprint": "fp-v61",
        "dev_pass": True,
        "fdr_pass": None,
        "oos_pass": None,
        "p_family": 0.01,
        "oos": None,
    }
    store.insert_strategy_trial(
        conn,
        fields={
            "created_at": "2026-11-29T10:00:00Z",
            "engine_version": sp.STRATEGY_VERSION,
            "protocol_version": sp.STRATEGY_PROTOCOL_VERSION,
            "spec_hash": spec_hash,
            "spec_json": spec_json,
            "hypothesis_family": fam,
            "objective_enum": spec.objective_enum,
            "mode": "explore",
            "actor": "human",
            "actor_id": None,
            "strategy_id": strategy_id,
            "data_fingerprint": "fp-v61",
            "data_tier": "tradeable_etf",
            "survivorship_unverified": 0,
            "dev_start": "2016-01-04",
            "dev_end": "2022-10-31",
            "oos_start": verify_core.FINAL_OOS_START,
            "oos_end": None,
            "n_sessions_dev": 1500,
            "n_sessions_oos": 0,
            "stat_obs": 1.25,
            "p_value": 0.01,
            "n_perm": 500,
            "perm_seed": "a" * 64,
            "is_first_for_hash": 1,
            "fdr_m": None,
            "fdr_threshold": None,
            "fdr_pass": None,
            "dev_pass": 1,
            "oos_pass": None,
            "oos_peek_count": 0,
            "verdict": "pass_dev",
            "evidence_grade": None,
            "lineage_json": json.dumps(lin_exp, ensure_ascii=False),
            "python_version": "3.12.0",
            "report_json": json.dumps(exp_rep, ensure_ascii=False),
        },
    )
    lin_prom = store.compute_strategy_lineage_snapshot(
        conn,
        spec_json=spec_json,
        hypothesis_family=fam,
        protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
        spec_hash=spec_hash,
        is_new_first_for_hash=False,
        oos_start=verify_core.FINAL_OOS_START,
        oos_scored_start="2022-12-01",
    )
    prom_rep = {
        "verdict": "promotable",
        "spec_hash": spec_hash,
        "mode": "promote_check",
        "hypothesis_family": fam,
        "data_fingerprint": "fp-v61",
        "dev_pass": True,
        "fdr_pass": True,
        "oos_pass": True,
        "p_family": 0.01,
    }
    store.insert_strategy_trial(
        conn,
        fields={
            "created_at": "2026-11-30T10:00:00Z",
            "engine_version": sp.STRATEGY_VERSION,
            "protocol_version": sp.STRATEGY_PROTOCOL_VERSION,
            "spec_hash": spec_hash,
            "spec_json": spec_json,
            "hypothesis_family": fam,
            "objective_enum": spec.objective_enum,
            "mode": "promote_check",
            "actor": "human",
            "actor_id": None,
            "strategy_id": strategy_id,
            "data_fingerprint": "fp-v61",
            "data_tier": "tradeable_etf",
            "survivorship_unverified": 0,
            "dev_start": "2016-01-04",
            "dev_end": "2022-10-31",
            "oos_start": verify_core.FINAL_OOS_START,
            "oos_end": "2025-12-15",
            "n_sessions_dev": 1500,
            "n_sessions_oos": 600,
            "stat_obs": 1.25,
            "p_value": 0.01,
            "n_perm": 500,
            "perm_seed": "b" * 64,
            "is_first_for_hash": 0,
            "fdr_m": 1,
            "fdr_threshold": 0.10,
            "fdr_pass": 1,
            "dev_pass": 1,
            "oos_pass": 1,
            "oos_peek_count": 1,
            "verdict": "promotable",
            "evidence_grade": "dev_significant_oos_consistent",
            "lineage_json": json.dumps(lin_prom, ensure_ascii=False),
            "python_version": "3.12.0",
            "report_json": json.dumps(prom_rep, ensure_ascii=False),
        },
    )


def _write_exec(path: Path, content: str) -> Path:
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


# ---------------------------------------------------------------------------
# 1. Both 0-Peek OOS Oracles Closed (`signal`, `co-occurrence`, `event-backtest`)
# ---------------------------------------------------------------------------


def test_oos_oracle_1_strategy_signal_zero_leak_for_draft_and_open_for_promoted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _clear_auth_env(monkeypatch)
    db_clean = tmp_path / "sig_clean.sqlite"
    db_mut = tmp_path / "sig_mut.sqlite"
    days = _seed_oos_oracle_db(db_clean, oos_mut_mult=1.0)
    _seed_oos_oracle_db(db_mut, oos_mut_mult=10.0)
    oos_day_1 = next(d for d in days if d >= "2023-06-01")
    oos_day_2 = next(d for d in days if d >= "2024-06-01")

    spec_dict = _strategy_spec_dict()
    try:
        c_clean = _client_for_db(db_clean)
        s_clean = c_clean.post("/api/strategies", json={"key": "v61_sig", "spec": spec_dict}).json()
        sid_clean = int(s_clean["id"])
        sig_clean_none = c_clean.get(f"/api/strategies/{sid_clean}/signal").json()
        sig_clean_oos1 = c_clean.get(
            f"/api/strategies/{sid_clean}/signal", params={"as_of": oos_day_1}
        ).json()
        sig_clean_oos2 = c_clean.get(
            f"/api/strategies/{sid_clean}/signal", params={"as_of": oos_day_2}
        ).json()

        c_mut = _client_for_db(db_mut)
        s_mut = c_mut.post("/api/strategies", json={"key": "v61_sig", "spec": spec_dict}).json()
        sid_mut = int(s_mut["id"])
        sig_mut_oos2 = c_mut.get(
            f"/api/strategies/{sid_mut}/signal", params={"as_of": oos_day_2}
        ).json()

        # Draft NEVER evaluates any date >= FINAL_OOS_START and is bit-exact under 10x OOS mutation!
        for payload in (sig_clean_none, sig_clean_oos1, sig_clean_oos2, sig_mut_oos2):
            assert payload["complete"] is True
            assert payload["data_as_of"] is not None
            assert payload["data_as_of"] < verify_core.FINAL_OOS_START
            assert payload["actionable"] is False
        assert verify_core.canonical_json(sig_clean_oos2) == verify_core.canonical_json(
            sig_mut_oos2
        )
        assert verify_core.canonical_json(sig_clean_oos1) == verify_core.canonical_json(
            sig_clean_oos2
        )

        # CLI `tb strategy signal --as-of <OOS>` matches HTTP byte-for-byte with zero OOS leak.
        rc_cli = cli_main(
            [
                "strategy",
                "signal",
                "--spec",
                str(sid_clean),
                "--as-of",
                oos_day_2,
                "--db",
                str(db_clean),
            ],
            now=NOW,
        )
        assert rc_cli == 0
        cli_sig = json.loads(capsys.readouterr().out)["data"]
        assert verify_core.canonical_json(cli_sig) == verify_core.canonical_json(sig_clean_oos2)

        # Once promoted & verified, OOS evaluation opens up legitimately.
        parsed = sp.parse_strategy_spec(spec_dict)
        conn = db.connect(db_clean)
        try:
            _insert_promotable_strategy_trial(conn, parsed, sid_clean)
            conn.commit()
        finally:
            conn.close()
        monkeypatch.setenv(deps.HUMAN_TOKEN_ENV, HUMAN_TOKEN)
        c_prom = _client_for_db(db_clean, now=datetime.fromisoformat(f"{oos_day_2}T18:00:00+00:00"))
        r_prom = c_prom.post(
            f"/api/strategies/{sid_clean}/promote",
            headers={"X-TB-Human-Token": HUMAN_TOKEN},
        )
        assert r_prom.status_code == 200, r_prom.text
        sig_promoted = c_prom.get(
            f"/api/strategies/{sid_clean}/signal", params={"as_of": oos_day_2}
        ).json()
        assert sig_promoted["data_as_of"] == oos_day_2
        assert sig_promoted["trial"]["promoted"] is True
        assert sig_promoted["actionable"] is True
    finally:
        app.dependency_overrides.clear()
        memo.clear()


def test_oos_oracle_2_event_co_occurrence_and_event_backtest_cli_zero_oos_leak(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _clear_auth_env(monkeypatch)
    db_clean = tmp_path / "ev_clean.sqlite"
    db_mut = tmp_path / "ev_mut.sqlite"
    days = _seed_oos_oracle_db(db_clean, oos_mut_mult=1.0)
    _seed_oos_oracle_db(db_mut, oos_mut_mult=10.0)
    oos_day_1 = next(d for d in days if d >= "2023-06-01")
    oos_day_2 = next(d for d in days if d >= "2024-06-01")

    spec = _event_spec_dict()
    try:
        c_clean = _client_for_db(db_clean)
        ev_clean = c_clean.post("/api/events", json=spec).json()
        co_clean = c_clean.get(f"/api/events/{ev_clean['id']}/co-occurrence").json()

        c_mut = _client_for_db(db_mut)
        ev_mut = c_mut.post("/api/events", json=spec).json()
        co_mut = c_mut.get(f"/api/events/{ev_mut['id']}/co-occurrence").json()

        assert co_clean["oos_redacted"] is True
        assert co_mut["oos_redacted"] is True
        assert len(co_clean["historical_triggers"]) > 0
        assert all(t["split"] == "dev" for t in co_clean["historical_triggers"])
        assert all(
            t["trigger_date"] < ev_val.FINAL_OOS_START for t in co_clean["historical_triggers"]
        )
        assert all(t["split"] == "dev" for t in co_mut["historical_triggers"])
        assert [t["trigger_date"] for t in co_clean["historical_triggers"]] == [
            t["trigger_date"] for t in co_mut["historical_triggers"]
        ]
    finally:
        app.dependency_overrides.clear()
        memo.clear()

    # CLI `tb event-backtest --as-of <OOS_DATE>` must cap `live` at Dev cutoff (0 OOS leak!).
    spec_path = tmp_path / "draft_ev.json"
    spec_path.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")

    rc1 = cli_main(
        ["event-backtest", "--spec", str(spec_path), "--as-of", oos_day_1, "--db", str(db_clean)],
        now=NOW,
    )
    assert rc1 == 0
    out1 = json.loads(capsys.readouterr().out)

    rc2 = cli_main(
        ["event-backtest", "--spec", str(spec_path), "--as-of", oos_day_2, "--db", str(db_clean)],
        now=NOW,
    )
    assert rc2 == 0
    out2 = json.loads(capsys.readouterr().out)

    rc_mut = cli_main(
        ["event-backtest", "--spec", str(spec_path), "--as-of", oos_day_2, "--db", str(db_mut)],
        now=NOW,
    )
    assert rc_mut == 0
    out_mut = json.loads(capsys.readouterr().out)

    for payload in (out1, out2, out_mut):
        live = payload["data"]["live"]
        assert live["as_of"] is not None
        assert live["as_of"] < ev_val.FINAL_OOS_START
        assert live["data_as_of"] is not None
        assert live["data_as_of"] < ev_val.FINAL_OOS_START
    # Identical `live` despite 10x OOS DXY=240 spike AND across distinct OOS `--as-of` dates!
    assert out1["data"]["live"] == out2["data"]["live"]
    assert out2["data"]["live"] == out_mut["data"]["live"]


# ---------------------------------------------------------------------------
# 2. `tier-map.yaml` Governance Protection for Mode B & Auth-Critical T1 Files
# ---------------------------------------------------------------------------


def test_tier_map_classifies_mode_b_research_as_gate_infra_and_auth_screens_as_t1(
    tmp_path: Path,
) -> None:
    land = _load_script_module("tb_v61_land", REPO_ROOT / "scripts" / "land.py")
    guard = _load_script_module("tb_v61_guard", REPO_ROOT / "scripts" / "check_bot_pr_guard.py")
    tmap = land.parse_tier_map(REPO_ROOT / "tier-map.yaml")

    for gate_path in (
        "scripts/mode_b_worker.py",
        "scripts/mode_b_runner.sh",
        "scripts/scan_agent_issues.py",
        ".github/ISSUE_TEMPLATE/agent_task.yml",
        "ops/research/loop_b_runner.py",
        "ops/research/nested/policy.py",
    ):
        assert land.classify_paths([gate_path], tmap) == ("T1", True), gate_path

    for t1_path in (
        "backend/app/schema_latest.sql",
        "backend/app/actions/refresh.py",
        "backend/app/actions/massive_refresh.py",
        "backend/app/actions/pipeline/sync.py",
        "backend/app/screens/radar.py",
        "backend/app/screens/_strategies_routes.py",
        "backend/app/screens/_strategies_bundle.py",
        "backend/app/screens/_strategies_tearsheet.py",
        "backend/app/screens/_events_routes.py",
        "backend/app/screens/_events_views.py",
        "backend/app/screens/quant_math_api.py",
        "backend/app/cli/events.py",
        "backend/app/cli/strategies.py",
        "backend/app/cli/qualify.py",
        "backend/app/cli/ops_cmd.py",
        "backend/app/cli/transport.py",
    ):
        assert land.classify_paths([t1_path], tmap) == ("T1", False), t1_path

    # End-to-end bot-pr-guard proof: agent/* PR editing worker or _strategies_routes MUST block.
    repo = tmp_path / "guard_repo"
    repo.mkdir()

    def _git(*args: str) -> None:
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True)

    _git("init", "-b", "main")
    _git("config", "user.email", "test@example.com")
    _git("config", "user.name", "Test")
    (repo / "tier-map.yaml").write_text(
        (REPO_ROOT / "tier-map.yaml").read_text(encoding="utf-8"), encoding="utf-8"
    )
    (repo / "scripts").mkdir()
    (repo / "scripts" / "mode_b_worker.py").write_text("X = 1\n", encoding="utf-8")
    (repo / "backend" / "app" / "screens").mkdir(parents=True)
    (repo / "backend" / "app" / "screens" / "_strategies_routes.py").write_text(
        "Y = 1\n", encoding="utf-8"
    )
    guarded_t1_paths = (
        "backend/app/schema_latest.sql",
        "backend/app/screens/radar.py",
        "backend/app/cli/events.py",
        "backend/app/cli/strategies.py",
    )
    for rel_path in guarded_t1_paths:
        target = repo / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("# FIXME: protected T1 file\nBASE = 1\n", encoding="utf-8")
    _git("add", ".")
    _git("commit", "-m", "chore: init")
    _git("checkout", "-b", "agent/issue-99", "main")
    (repo / "scripts" / "mode_b_worker.py").write_text("X = 2\n", encoding="utf-8")
    (repo / "backend" / "app" / "screens" / "_strategies_routes.py").write_text(
        "Y = 2\n", encoding="utf-8"
    )
    _git("add", ".")
    _git("commit", "-m", "feat: attempt bypass")

    report = guard.evaluate_pr_guard(
        repo,
        base_ref="main",
        head_ref_commit="agent/issue-99",
        head_branch="agent/issue-99",
        pr_body="Fixes #99",
        repo_slug="archerthegoat/tradingboard",
        issue_fetcher=lambda n: {
            "number": n,
            "user": {"id": 122831462, "login": "owner"},
            "labels": [{"name": "agent-ok"}],
        },
    )
    assert report["status"] == "BLOCKED"
    assert any(
        "forbidden gate_infra path: scripts/mode_b_worker.py" in v for v in report["violations"]
    )
    assert any(
        "forbidden T1 path: backend/app/screens/_strategies_routes.py" in v
        for v in report["violations"]
    )

    # Individual PR-guard regression check for each schema / OOS-gating T1 file.
    for idx, rel_path in enumerate(guarded_t1_paths, start=101):
        branch = f"agent/issue-{idx}"
        _git("checkout", "-b", branch, "main")
        (repo / rel_path).write_text("# modified by bot\nBASE = 2\n", encoding="utf-8")
        _git("add", rel_path)
        _git("commit", "-m", f"feat: touch {rel_path}")
        pr_report = guard.evaluate_pr_guard(
            repo,
            base_ref="main",
            head_ref_commit=branch,
            head_branch=branch,
            pr_body=f"Fixes #{idx}",
            repo_slug="archerthegoat/tradingboard",
            issue_fetcher=lambda n: {
                "number": n,
                "user": {"id": 122831462, "login": "owner"},
                "labels": [{"name": "agent-ok"}],
            },
        )
        assert pr_report["status"] == "BLOCKED", rel_path
        assert any(f"forbidden T1 path: {rel_path}" in v for v in pr_report["violations"]), rel_path

    # Mode B scanner MUST exclude `backend/app/schema_latest.sql` (hot-file lock + T1) and all 4.
    scanner = _load_script_module("tb_v61_scanner", REPO_ROOT / "scripts" / "scan_agent_issues.py")
    assert "backend/app/schema_latest.sql" in scanner.HOT_FILE_LOCK_PATHS
    for rel_path in guarded_t1_paths:
        assert scanner.is_bot_safe_path(rel_path, tmap, land, guard) is False, rel_path
    _git("checkout", "main")
    assert scanner._scan_todo_shortcuts(repo, ["backend/app/schema_latest.sql"], tmap, land) == []
    scan_report = scanner.scan_repository(repo, limit=50, skip_oxlint=True)
    scanned_paths = {cand["path"] for cand in scan_report["candidates"]}
    for rel_path in guarded_t1_paths:
        assert rel_path not in scanned_paths, rel_path


# ---------------------------------------------------------------------------
# 3. `human_only` Legacy Token Rejection + Hardened Write Gates
# ---------------------------------------------------------------------------


def test_human_only_rejects_legacy_write_token_and_blocks_agent_unpublish_overwrite_purge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_auth_env(monkeypatch)
    db_path = tmp_path / "gates.sqlite"
    _seed_oos_oracle_db(db_path, oos_mut_mult=1.0)
    client = _client_for_db(db_path)

    try:
        # (A) Legacy TB_WRITE_TOKEN under default `human_only`: standard writes OK, privileged 403!
        monkeypatch.setenv(deps.LEGACY_WRITE_TOKEN_ENV, LEGACY_TOKEN)
        leg_hdr = {"X-TB-Write-Token": LEGACY_TOKEN, "X-TB-Actor": "human"}

        assert (
            client.post(
                "/api/watchlist",
                json={"symbol": "STOCK_LEG_OK", "kind": "stock"},
                headers={"X-TB-Write-Token": LEGACY_TOKEN},
            ).status_code
            == 201
        )
        ev_draft = client.post("/api/events", json=_event_spec_dict("v61_leg_ev"), headers=leg_hdr)
        assert ev_draft.status_code == 200
        ev_leg_id = int(ev_draft.json()["id"])
        st_draft = client.post(
            "/api/strategies",
            json={"key": "v61_leg_st", "spec": _strategy_spec_dict()},
            headers=leg_hdr,
        )
        assert st_draft.status_code == 201
        st_leg_id = int(st_draft.json()["id"])

        assert client.post(f"/api/events/{ev_leg_id}/publish", headers=leg_hdr).status_code == 403
        assert client.post(f"/api/events/{ev_leg_id}/unpublish", headers=leg_hdr).status_code == 403
        assert (
            client.post(f"/api/strategies/{st_leg_id}/promote", headers=leg_hdr).status_code == 403
        )
        assert (
            client.post(f"/api/strategies/{st_leg_id}/unpublish", headers=leg_hdr).status_code
            == 403
        )
        assert (
            client.delete(
                "/api/valuation/dossiers/STOCK_V61?purge=true", headers=leg_hdr
            ).status_code
            == 403
        )
        with pytest.raises(deps.HTTPException) as exc_cli:
            deps.enforce_cli_human_privilege(
                action="events publish", actor="human", explicit_actor=True
            )
        assert exc_cli.value.status_code == 403

        # (B) Dual-token mode: agent PUT/soft-archive allowed; purge/unpublish/overwrite -> 403!
        monkeypatch.delenv(deps.LEGACY_WRITE_TOKEN_ENV, raising=False)
        monkeypatch.setenv(deps.AGENT_TOKEN_ENV, AGENT_TOKEN)
        monkeypatch.setenv(deps.HUMAN_TOKEN_ENV, HUMAN_TOKEN)
        agent_hdr = {"X-TB-Agent-Token": AGENT_TOKEN}
        human_hdr = {"X-TB-Human-Token": HUMAN_TOKEN}

        # Dossier PUT + soft archive succeed for agent; purge=true -> 403 for agent, 204 for human!
        assert (
            client.put(
                "/api/valuation/dossiers/STOCK_V61",
                json=_dossier_payload("STOCK_V61"),
                headers=agent_hdr,
            ).status_code
            == 201
        )
        assert (
            client.delete("/api/valuation/dossiers/STOCK_V61", headers=agent_hdr).status_code == 204
        )
        assert (
            client.delete(
                "/api/valuation/dossiers/STOCK_V61?purge=true", headers=agent_hdr
            ).status_code
            == 403
        )
        assert (
            client.delete(
                "/api/valuation/dossiers/STOCK_V61?purge=true", headers=human_hdr
            ).status_code
            == 204
        )

        # Promote strategy -> agent CANNOT unpublish NOR overwrite key with a new draft!
        parsed_st = sp.parse_strategy_spec(_strategy_spec_dict())
        conn = db.connect(db_path)
        try:
            _insert_promotable_strategy_trial(conn, parsed_st, st_leg_id)
            conn.commit()
        finally:
            conn.close()
        assert (
            client.post(f"/api/strategies/{st_leg_id}/promote", headers=human_hdr).status_code
            == 200
        )
        assert (
            client.post(f"/api/strategies/{st_leg_id}/unpublish", headers=agent_hdr).status_code
            == 403
        )
        assert (
            client.post(
                "/api/strategies",
                json={"key": "v61_leg_st", "spec": _strategy_spec_dict()},
                headers=agent_hdr,
            ).status_code
            == 403
        )
        assert client.get(f"/api/strategies/{st_leg_id}").json()["status"] == "promoted"

        # Human CAN overwrite promoted strategy key (auto-unpublishing v1) or unpublish directly.
        r_st_v2 = client.post(
            "/api/strategies",
            json={"key": "v61_leg_st", "spec": _strategy_spec_dict()},
            headers=human_hdr,
        )
        assert r_st_v2.status_code == 201
        assert client.get(f"/api/strategies/{st_leg_id}").json()["status"] == "unpublished"

        # Published event + published composite parent: agent CANNOT unpublish OR overwrite either!
        child_ev = client.post(
            "/api/events", json=_event_spec_dict("v61_child_ev", threshold=130.0), headers=agent_hdr
        ).json()
        parent_payload = _event_spec_dict("v61_parent_ev")
        parent_payload["conditions"] = [
            {"kind": "event_ref", "reading": "v61_child_ev", "op": "is_true"}
        ]
        parent_ev = client.post("/api/events", json=parent_payload, headers=agent_hdr).json()
        conn2 = db.connect(db_path)
        try:
            conn2.execute(
                "UPDATE events SET status = 'published' WHERE id IN (?, ?)",
                (ev_leg_id, int(parent_ev["id"])),
            )
            conn2.commit()
        finally:
            conn2.close()
        memo.clear()

        assert (
            client.post(f"/api/events/{ev_leg_id}/unpublish", headers=agent_hdr).status_code == 403
        )
        assert (
            client.post(
                "/api/events",
                json=_event_spec_dict("v61_leg_ev", threshold=140.0),
                headers=agent_hdr,
            ).status_code
            == 403
        )
        # Updating child of published parent composite event also fails 403 for agent!
        assert (
            client.post(
                "/api/events",
                json=_event_spec_dict("v61_child_ev", threshold=145.0),
                headers=agent_hdr,
            ).status_code
            == 403
        )
        assert client.get(f"/api/events/{ev_leg_id}").json()["status"] == "published"
        assert client.get(f"/api/events/{parent_ev['id']}").json()["status"] == "published"
        assert int(child_ev["version"]) == 1

        # Human CAN unpublish and overwrite published events.
        assert (
            client.post(f"/api/events/{ev_leg_id}/unpublish", headers=human_hdr).status_code == 200
        )
        assert (
            client.post(
                "/api/events",
                json=_event_spec_dict("v61_child_ev", threshold=145.0),
                headers=human_hdr,
            ).status_code
            == 200
        )
        assert client.get(f"/api/events/{parent_ev['id']}").json()["status"] == "unpublished"
    finally:
        app.dependency_overrides.clear()
        memo.clear()


# ---------------------------------------------------------------------------
# 4. Production Deploy Offline Migration + `flock` + Hardened Systemd Templates
# ---------------------------------------------------------------------------


def _make_v61_deploy_sandbox(
    tmp_path: Path, *, uv_fail: bool = False
) -> tuple[Path, Path, dict[str, str]]:
    repo = tmp_path / "repo"
    (repo / "frontend").mkdir(parents=True)
    (repo / "backend").mkdir(parents=True)
    (repo / "data").mkdir(parents=True)
    env_file = repo / ".env"
    env_file.write_text("TB_HUMAN_TOKEN=synthetic\n", encoding="utf-8")
    env_file.chmod(0o644)
    db_file = repo / "data" / "tradingboard.sqlite"
    db_file.write_bytes(b"SQLite format 3\x00")
    db_file.chmod(0o644)

    log_file = tmp_path / "deploy_calls.log"
    stubs = tmp_path / "bin"
    stubs.mkdir()

    _write_exec(
        stubs / "git",
        f"""#!/usr/bin/env bash
echo "git $*" >> "{log_file}"
case "$1" in
  status) printf '' ;;
  rev-parse)
    if [ "$2" = "--abbrev-ref" ]; then echo "main"; else
      if [ -f "{tmp_path}/pulled" ]; then echo "new9999"; else echo "old1111"; fi
    fi ;;
  fetch) exit 0 ;;
  pull) touch "{tmp_path}/pulled"; exit 0 ;;
esac
""",
    )
    _write_exec(
        stubs / "systemctl",
        f"""#!/usr/bin/env bash
echo "systemctl $*" >> "{log_file}"
if [ "$1" = "is-active" ]; then echo "inactive"; exit 3; fi
exit 0
""",
    )
    _write_exec(
        stubs / "make",
        f'#!/usr/bin/env bash\necho "make $*" >> "{log_file}"\nexit 0\n',
    )
    _write_exec(
        stubs / "npm",
        f'#!/usr/bin/env bash\necho "npm $*" >> "{log_file}"\nexit 0\n',
    )
    _write_exec(
        stubs / "uv",
        f'#!/usr/bin/env bash\necho "uv $*" >> "{log_file}"\nexit {1 if uv_fail else 0}\n',
    )
    _write_exec(
        stubs / "curl",
        f'#!/usr/bin/env bash\necho "curl $*" >> "{log_file}"\nexit 0\n',
    )

    env = {
        "PATH": f"{stubs}:/usr/bin:/bin",
        "HOME": str(tmp_path),
        "TB_REPO_ROOT": str(repo),
        "TB_GIT_BIN": str(stubs / "git"),
        "TB_SYSTEMCTL_BIN": str(stubs / "systemctl"),
        "TB_MAKE_BIN": str(stubs / "make"),
        "TB_NPM_BIN": str(stubs / "npm"),
        "TB_UV_BIN": str(stubs / "uv"),
        "TB_CURL_BIN": str(stubs / "curl"),
        "TB_USE_SUDO": "0",
        "TB_HEALTH_SLEEP": "0",
        "TB_REFRESH_WAIT_SECONDS": "0",
        "TB_REFRESH_POLL_SECONDS": "1",
    }
    return repo, log_file, env


def test_deploy_linux_backup_offline_migration_chmod600_and_60_retries(tmp_path: Path) -> None:
    script_text = DEPLOY_SCRIPT.read_text(encoding="utf-8")
    assert 'HEALTH_RETRIES="${TB_HEALTH_RETRIES:-60}"' in script_text
    assert 'HEALTH_TIMEOUT="${TB_HEALTH_TIMEOUT:-15}"' in script_text

    repo, log_file, env = _make_v61_deploy_sandbox(tmp_path / "ok", uv_fail=False)
    res = subprocess.run(["/bin/bash", str(DEPLOY_SCRIPT)], env=env, capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    assert "DEPLOY PASS: old1111 -> new9999" in res.stdout
    assert "(http://127.0.0.1:4200/api/screens/market HTTP 200 on attempt 1/60)" in res.stdout

    calls = log_file.read_text(encoding="utf-8").splitlines()
    idx_build = next(i for i, c in enumerate(calls) if c == "npm run build")
    idx_backup = next(i for i, c in enumerate(calls) if c == "make backup")
    idx_migrate = next(
        i for i, c in enumerate(calls) if c.startswith("uv run python -c ") and "init_db" in c
    )
    idx_restart = next(
        i for i, c in enumerate(calls) if c == "systemctl restart tradingboard-server.service"
    )
    idx_curl = next(i for i, c in enumerate(calls) if c.startswith("curl "))
    assert idx_build < idx_backup < idx_migrate < idx_restart < idx_curl
    assert "--max-time 15" in calls[idx_curl]

    # Sensitive files `.env` and SQLite DB tightened to 0600!
    assert stat.S_IMODE((repo / ".env").stat().st_mode) == 0o600
    assert stat.S_IMODE((repo / "data" / "tradingboard.sqlite").stat().st_mode) == 0o600

    # Offline migration failure MUST abort BEFORE restarting live server!
    _, fail_log, fail_env = _make_v61_deploy_sandbox(tmp_path / "fail", uv_fail=True)
    res_fail = subprocess.run(
        ["/bin/bash", str(DEPLOY_SCRIPT)], env=fail_env, capture_output=True, text=True
    )
    assert res_fail.returncode != 0
    assert "systemctl restart" not in fail_log.read_text(encoding="utf-8")


def test_refresh_job_flock_lock_and_nonfatal_dividends_and_hardened_systemd_templates(
    tmp_path: Path,
) -> None:
    # 1. Verify all 4 systemd templates have thread caps, MemoryMax, and sandboxing directives.
    templates = {
        "tradingboard-server.service.tmpl": "MemoryMax=3G",
        "tradingboard-refresh.service.tmpl": "MemoryMax=2G",
        "tradingboard-refresh-catchup.service.tmpl": "MemoryMax=2G",
        "tradingboard-refresh-weekly.service.tmpl": "MemoryMax=2G",
    }
    for fname, expected_mem in templates.items():
        text = (REPO_ROOT / "ops" / "systemd" / fname).read_text(encoding="utf-8")
        for required in (
            "Environment=OPENBLAS_NUM_THREADS=1",
            "Environment=OMP_NUM_THREADS=1",
            "Environment=MKL_NUM_THREADS=1",
            expected_mem,
            "NoNewPrivileges=true",
            "ProtectSystem=strict",
            "PrivateTmp=true",
            "UMask=0077",
            "ReadWritePaths=__REPO__/data",
            "TimeoutStartSec=",
            "TimeoutStopSec=",
        ):
            assert required in text, f"{fname} missing {required}"

    # 2. EOD post-bars dividends sync runs after refresh-spx and before backup, non-fatally!
    repo = tmp_path / "repo"
    (repo / "data" / "logs").mkdir(parents=True)
    stubs = tmp_path / "bin"
    stubs.mkdir()
    calls_log = tmp_path / "refresh_calls.log"
    _write_exec(
        stubs / "make",
        f'#!/usr/bin/env bash\necho "make $*" >> "{calls_log}"\nexit 0\n',
    )
    _write_exec(
        stubs / "uv",
        f"""#!/usr/bin/env bash
echo "uv $*" >> "{calls_log}"
if [[ "$*" == *"--dividends"* ]]; then
  exit 1
fi
exit 0
""",
    )
    log_file = repo / "data" / "logs" / "refresh.log"
    lock_file = repo / "data" / "logs" / "refresh.lock"
    base_env = {
        "PATH": f"{stubs}:/usr/bin:/bin",
        "HOME": str(tmp_path),
        "TB_REPO_ROOT": str(repo),
        "TB_REFRESH_LOG": str(log_file),
        "TB_REFRESH_LOCK": str(lock_file),
        "TB_MAKE_BIN": str(stubs / "make"),
        "TB_UV_BIN": str(stubs / "uv"),
        "TB_SKIP_WARM": "1",
    }
    res_eod = subprocess.run(
        ["/bin/bash", str(REFRESH_SCRIPT)], env=base_env, capture_output=True, text=True
    )
    assert res_eod.returncode == 0, res_eod.stderr
    eod_calls = calls_log.read_text(encoding="utf-8").splitlines()
    idx_spx = next(i for i, c in enumerate(eod_calls) if c.startswith("make refresh-spx"))
    idx_div = next(i for i, c in enumerate(eod_calls) if "scripts.refresh --dividends" in c)
    idx_bk = next(i for i, c in enumerate(eod_calls) if c == "make backup")
    assert idx_spx < idx_div < idx_bk
    assert "WARN: dividends sync exited with 1 (non-fatal; daily bars preserved)" in (
        log_file.read_text(encoding="utf-8")
    )

    # 3. Active lock on `data/logs/refresh.lock` blocks overlapping catchup/eod runs!
    calls_log.write_text("", encoding="utf-8")
    lock_fd = os.open(str(lock_file), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        res_overlap = subprocess.run(
            ["/bin/bash", str(REFRESH_SCRIPT)],
            env={**base_env, "TB_REFRESH_MODE": "catchup"},
            capture_output=True,
            text=True,
        )
        assert res_overlap.returncode == 0
        assert calls_log.read_text(encoding="utf-8").strip() == ""
        assert "WARN: refresh lock busy" in log_file.read_text(encoding="utf-8")
    finally:
        fcntl.flock(lock_fd, fcntl.LOCK_UN)
        os.close(lock_fd)
