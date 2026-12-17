"""Integration tests for `/api/events`, Overview prompts, `tb event-backtest`, `tb legacy check`."""

from __future__ import annotations

import json
import os
import random
import sqlite3
import stat
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.cli import main as cli_main
from app.data import store
from app.db import connect
from app.deps import get_now
from app.domain.bars import Bar
from app.main import app

NOW = datetime(2026, 11, 30, 15, 0, tzinfo=UTC)
_EP_STARTS = (0, 125, 250, 375)
_V2_DEV_STARTS = (
    240,
    460,
    680,
    900,
    1220,
    1440,
    1660,
    1880,
    2240,
    2460,
    2680,
    2900,
)


def _trading_days(n: int, start: date = date(2019, 6, 3)) -> list[str]:
    out: list[str] = []
    cur = start
    while len(out) < n:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        cur += timedelta(days=1)
    return out


def _dump(path: Path) -> list[str]:
    conn = sqlite3.connect(path)
    try:
        return list(conn.iterdump())
    finally:
        conn.close()


def _cli(argv: list[str], capsys) -> tuple[int, str, str]:
    code = cli_main(argv, now=NOW)
    out = capsys.readouterr()
    return code, out.out, out.err


@pytest.fixture
def seeded_db(tmp_path: Path, monkeypatch) -> tuple[Path, list[str]]:
    """Seed 600 trading days of SPX + DXY + SPY + XLK with 4 separated passing episodes."""
    path = tmp_path / "events.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(path))
    conn = connect(path)
    days = _trading_days(600)

    # Regime design (4 independent episodes >= 63d apart, 35 days each = 140 complete samples):
    # Trigger episodes: [0..34], [125..159], [250..284], [375..409] + live tail [590..599].
    # SPX rises +0.25%/day during and for 63 sessions after each episode, drifts down otherwise.
    ep_days = {i for s in _EP_STARTS for i in range(s, s + 35)}
    rally_days = {i for s in _EP_STARTS for i in range(s + 1, s + 98)}
    spx_bars: list[Bar] = []
    dxy_bars: list[Bar] = []
    spy_bars: list[Bar] = []
    xlk_bars: list[Bar] = []
    p = 4000.0
    for i, d in enumerate(days):
        if i > 0:
            if i in rally_days:
                p *= 1.0025
            else:
                p *= 0.998
        dxy_val = 107.0 if (i in ep_days or i >= 590) else 100.0
        spx_bars.append(Bar(d, p, p, p, p, 1e8))
        dxy_bars.append(Bar(d, dxy_val, dxy_val, dxy_val, dxy_val, 1e6))
        spy_bars.append(Bar(d, p / 10.0, p / 10.0, p / 10.0, p / 10.0, 5e7))
        xlk_bars.append(
            Bar(d, 200.0 + 0.1 * i, 200.0 + 0.1 * i, 200.0 + 0.1 * i, 200.0 + 0.1 * i, 2e7)
        )

    store.upsert_instrument(conn, "SPX", "index", "标普500")
    store.upsert_instrument(conn, "DXY", "index", "美元指数")
    store.upsert_instrument(conn, "SPY", "etf", "SPY")
    store.upsert_instrument(conn, "XLK", "etf", "XLK")
    store.upsert_bars(conn, "SPX", spx_bars, "fmp", "t")
    store.upsert_bars(conn, "DXY", dxy_bars, "fmp", "t")
    store.upsert_bars(conn, "SPY", spy_bars, "fmp", "t")
    store.upsert_bars(conn, "XLK", xlk_bars, "fmp", "t")
    conn.commit()
    conn.close()
    return path, days


@pytest.fixture
def seeded_v2_db(tmp_path: Path, monkeypatch) -> tuple[Path, list[str]]:
    """Seed ~17y (2010..2026) DB crossing 2022-12-01 for Protocol v2 API publish lifecycle tests."""
    path = tmp_path / "events_v2.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(path))
    conn = connect(path)
    days = _trading_days(4300, start=date(2010, 1, 4))
    oos_idx = next(i for i, d in enumerate(days) if d >= "2022-12-01")
    oos_starts = tuple(oos_idx + 40 + 180 * j for j in range(4))

    dev_rally = {k for s in _V2_DEV_STARTS for k in range(s + 1, s + 64)}
    oos_rally = {k for s in oos_starts for k in range(s + 1, s + 64)}
    trig_days = {
        k for s in (*_V2_DEV_STARTS, *oos_starts) for k in range(s, min(s + 12, len(days)))
    }

    rng = random.Random(20261207)
    spx_bars: list[Bar] = []
    dxy_bars: list[Bar] = []
    hyg_bars: list[Bar] = []
    ief_bars: list[Bar] = []
    spy_bars: list[Bar] = []
    xlk_bars: list[Bar] = []
    hy_oas_pts: list[tuple[str, float]] = []
    p = 1200.0
    for i, d in enumerate(days):
        if i > 0:
            noise = rng.uniform(-0.0005, 0.0005)
            if i in dev_rally or i in oos_rally:
                p *= 1.0022 + noise
            else:
                p *= 1.00025 + noise
        else:
            pass
        is_trig = i in trig_days or i >= len(days) - 10
        dxy_v = 160.0 if is_trig else 100.0
        spx_bars.append(Bar(d, p, p, p, p, 1e8))
        dxy_bars.append(Bar(d, dxy_v, dxy_v, dxy_v, dxy_v, 1e6))
        hyg_bars.append(Bar(d, 80.0, 80.0, 80.0, 80.0, 2e7))
        ief_bars.append(Bar(d, 95.0, 95.0, 95.0, 95.0, 2e7))
        spy_bars.append(Bar(d, p / 10.0, p / 10.0, p / 10.0, p / 10.0, 5e7))
        xlk_bars.append(
            Bar(d, 200.0 + 0.05 * i, 200.0 + 0.05 * i, 200.0 + 0.05 * i, 200.0 + 0.05 * i, 2e7)
        )
        hy_oas_pts.append((d, 2.8))

    for sym, kind, name in (
        ("SPX", "index", "标普500"),
        ("DXY", "index", "美元指数"),
        ("HYG", "etf", "HYG"),
        ("IEF", "etf", "IEF"),
        ("SPY", "etf", "SPY"),
        ("XLK", "etf", "XLK"),
    ):
        store.upsert_instrument(conn, sym, kind, name)
    store.upsert_bars(conn, "SPX", spx_bars, "fmp", "t")
    store.upsert_bars(conn, "DXY", dxy_bars, "fmp", "t")
    store.upsert_bars(conn, "HYG", hyg_bars, "fmp", "t")
    store.upsert_bars(conn, "IEF", ief_bars, "fmp", "t")
    store.upsert_bars(conn, "SPY", spy_bars, "fmp", "t")
    store.upsert_bars(conn, "XLK", xlk_bars, "fmp", "t")
    store.upsert_series(conn, "HY_OAS", hy_oas_pts, "fred", "t")
    conn.commit()
    conn.close()
    return path, days


@pytest.fixture
def v2_client(seeded_v2_db, monkeypatch):
    human_tok = "events-v2-human-token"
    monkeypatch.setenv("TB_HUMAN_TOKEN", human_tok)
    app.dependency_overrides[get_now] = lambda: NOW
    with TestClient(app, headers={"X-TB-Human-Token": human_tok}) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def client(seeded_db, monkeypatch):
    human_tok = "events-v1-human-token"
    monkeypatch.setenv("TB_HUMAN_TOKEN", human_tok)
    app.dependency_overrides[get_now] = lambda: NOW
    with TestClient(app, headers={"X-TB-Human-Token": human_tok}) as c:
        yield c
    app.dependency_overrides.clear()


def _passing_payload(**overrides) -> dict:
    base = {
        "key": "dxy_regime",
        "name": "美元高位结构",
        "rationale": "当美元指数高于 105 时验证指数后续 63 日表现",
        "conditions": [
            {"kind": "value", "reading": "DXY", "op": "ge", "threshold": 105.0},
        ],
        "gate": {
            "metric": "return",
            "direction": "better",
            "primary_horizon": 63,
            "min_samples": 100,
            "min_spread_pp": 1.5,
        },
        "prompt_active": "美元处于高位区间，历史上后续 63 日回报中位数显著高于对照组",
        "prompt_inactive": "美元未处于高位区间",
        "invalidation_conditions": ["美元指数回落至 105 下方"],
    }
    base.update(overrides)
    return base


def test_events_api_lifecycle_hard_gate_409_overview_prompts_and_lag_degradation(
    v2_client: TestClient, seeded_v2_db, capsys
):
    db_path, days = seeded_v2_db
    v2_payload = _passing_payload(
        conditions=[{"kind": "value", "reading": "DXY", "op": "ge", "threshold": 130.0}]
    )

    # 1. GET /api/events exposes reading catalog including point-in-time sector series & BAA10Y
    res_list = v2_client.get("/api/events")
    assert res_list.status_code == 200
    body = res_list.json()
    assert body["events_version"] == "v2.1"
    assert body["events"] == []
    catalog_keys = {item["key"] for item in body["catalog"]}
    assert {
        "SPX",
        "DXY",
        "REAL10Y",
        "BAA10Y",
        "CHANNEL_CREDIT",
        "SECTOR_REL_1M:XLK",
    } <= catalog_keys
    assert {"SOFR", "NFCI", "ANFCI", "NFCILEVERAGE", "IORB", "IOER", "WRESBAL"}.isdisjoint(
        catalog_keys
    )

    # 2. Invalid spec (loosened gate, <4 episodes, buy/sell, ineligible/unknown) -> 422
    bad_gate = _passing_payload(gate={"metric": "return", "direction": "better", "min_samples": 50})
    assert v2_client.post("/api/events", json=bad_gate).status_code == 422
    bad_ep = _passing_payload(
        gate={"metric": "return", "direction": "better", "min_independent_episodes": 3}
    )
    assert v2_client.post("/api/events", json=bad_ep).status_code == 422
    bad_word = _passing_payload(prompt_active="立刻买入标普")
    assert v2_client.post("/api/events", json=bad_word).status_code == 422
    bad_key = _passing_payload(
        conditions=[{"kind": "value", "reading": "NO_SUCH_SERIES", "op": "gt", "threshold": 1.0}]
    )
    assert v2_client.post("/api/events", json=bad_key).status_code == 422
    for ineligible in ("SOFR", "NFCI", "ANFCI", "NFCILEVERAGE", "WRESBAL", "cot_snapshots"):
        bad_elig = _passing_payload(
            conditions=[{"kind": "value", "reading": ineligible, "op": "gt", "threshold": 0.0}]
        )
        assert v2_client.post("/api/events", json=bad_elig).status_code == 422

    # 3. Create draft v1 -> cannot publish before Protocol v2 promotable ledger row (409)
    created = v2_client.post("/api/events", json=v2_payload)
    assert created.status_code == 200
    ev1 = created.json()
    assert ev1["version"] == 1
    assert ev1["status"] == "draft"
    assert v2_client.post(f"/api/events/{ev1['id']}/publish").status_code == 409

    # Draft never appears on /api/screens/market
    mkt_before = v2_client.get("/api/screens/market").json()
    assert mkt_before["event_prompts"] == []

    # 4. Failing event (wrong direction) cannot be published even after backtest & trial (409)
    fail_ev = v2_client.post(
        "/api/events",
        json=_passing_payload(
            key="dxy_wrong",
            conditions=[{"kind": "value", "reading": "DXY", "op": "ge", "threshold": 130.0}],
            gate={
                "metric": "return",
                "direction": "worse",
                "min_samples": 100,
                "min_spread_pp": 1.5,
            },
        ),
    ).json()
    bt_fail = v2_client.post(f"/api/events/{fail_ev['id']}/backtest")
    assert bt_fail.status_code == 200
    assert bt_fail.json()["report"]["gate"]["passed"] is False
    assert v2_client.post(f"/api/events/{fail_ev['id']}/publish").status_code == 409

    # 5. Descriptive backtest alone runs Dev (< 2022-12-01) and NEVER unlocks publish (409)
    bt_ok = v2_client.post(f"/api/events/{ev1['id']}/backtest")
    assert bt_ok.status_code == 200
    assert bt_ok.json()["report"]["date_range"]["end"] < "2022-12-01"
    assert bt_ok.json()["event"]["status"] == "backtested"
    assert v2_client.post(f"/api/events/{ev1['id']}/publish").status_code == 409

    # Explore trial passes Dev (pass_dev), still cannot publish until promote_check passes OOS
    tr_exp = v2_client.post(
        "/api/events/trials",
        json={"event_id": ev1["id"], "hypothesis_family": "dxy_lifecycle", "mode": "explore"},
    )
    assert tr_exp.status_code == 200
    assert tr_exp.json()["trial"]["verdict"] == "pass_dev"
    assert v2_client.post(f"/api/events/{ev1['id']}/publish").status_code == 409

    # Promote check passes Dev + FDR + OOS -> promotable -> publish -> visible on Overview
    tr_pro = v2_client.post(
        "/api/events/trials",
        json={
            "event_id": ev1["id"],
            "hypothesis_family": "dxy_lifecycle",
            "mode": "promote_check",
        },
    )
    assert tr_pro.status_code == 200
    assert tr_pro.json()["trial"]["verdict"] == "promotable"

    pub = v2_client.post(f"/api/events/{ev1['id']}/publish")
    assert pub.status_code == 200
    assert pub.json()["status"] == "published"
    assert pub.json()["promotable_trial_id"] == tr_pro.json()["trial"]["id"]

    mkt_after = v2_client.get("/api/screens/market").json()
    assert len(mkt_after["event_prompts"]) == 1
    prompt = mkt_after["event_prompts"][0]
    assert prompt["key"] == "dxy_regime"
    assert prompt["status"] == "triggered"
    assert prompt["triggered"] is True
    assert prompt["data_as_of"] == days[-1]
    assert prompt["sample_63"] == 144
    # Existing market risk conclusion untouched
    assert mkt_after["summary"]["conclusion"] == mkt_before["summary"]["conclusion"]

    # `tb snapshot market` also exports the exact same event_prompts in JSON & MD
    code, out_json, _ = _cli(["snapshot", "market", "--db", str(db_path)], capsys)
    assert code == 0
    snap = json.loads(out_json)
    assert snap["data"]["event_prompts"][0]["status"] == "triggered"
    code_md, out_md, _ = _cli(
        ["snapshot", "market", "--format", "md", "--db", str(db_path)], capsys
    )
    assert code_md == 0
    assert "美元高位结构" in out_md

    # 6. Deleting latest DXY bar causes strict freshness degradation -> "data_incomplete"
    conn = connect(db_path)
    conn.execute("DELETE FROM daily_bars WHERE symbol = 'DXY' AND date = ?", (days[-1],))
    store.bump_generation(conn)
    conn.commit()
    conn.close()
    mkt_lag = v2_client.get("/api/screens/market").json()
    lag_prompt = mkt_lag["event_prompts"][0]
    assert lag_prompt["status"] == "data_incomplete"
    assert lag_prompt["triggered"] is False
    assert "数据未齐" in lag_prompt["prompt"]
    assert any(item.startswith("DXY(") for item in lag_prompt["lagging_readings"])

    # 7. Creating v2 of the same key automatically unpublishes v1 and removes it from market prompts
    ev2 = v2_client.post(
        "/api/events",
        json=_passing_payload(
            name="美元高位结构 v2",
            conditions=[{"kind": "value", "reading": "DXY", "op": "ge", "threshold": 135.0}],
        ),
    ).json()
    assert ev2["version"] == 2
    assert ev2["status"] == "draft"
    mkt_v2 = v2_client.get("/api/screens/market").json()
    assert mkt_v2["event_prompts"] == []

    # 8. Unpublish endpoint preserves record and report
    assert v2_client.post(f"/api/events/{ev1['id']}/unpublish").status_code == 200
    all_evs = v2_client.get("/api/events").json()["events"]
    v1_record = next(e for e in all_evs if e["id"] == ev1["id"])
    assert v1_record["status"] == "unpublished"
    assert v1_record["report"] is not None


def test_tb_event_backtest_cli_read_only_envelope_and_legacy_supplement(
    seeded_db, tmp_path: Path, capsys
):
    db_path, days = seeded_db
    spec_path = tmp_path / "spec.json"
    spec_path.write_text(json.dumps(_passing_payload(), ensure_ascii=False), encoding="utf-8")

    # Capture DB dump before running CLI to prove 100% read-only execution
    before_dump = _dump(db_path)

    code, out_json, err = _cli(
        ["event-backtest", "--spec", str(spec_path), "--db", str(db_path)], capsys
    )
    assert code == 0, err
    payload = json.loads(out_json)
    assert payload["schema_version"] == "tb.event_backtest/1"
    assert payload["envelope_version"] == "1.0"
    assert payload["stability"] == "experimental"
    assert payload["command"] == "event-backtest"
    assert payload["data"]["live"]["status_enum"] == {"code": "triggered", "label": "已触发"}
    assert payload["data"]["report"]["gate"]["status_enum"] == {"code": "passed", "label": "通过"}
    assert payload["as_of"] == days[-1]
    assert payload["data"]["report"]["gate"]["passed"] is True
    assert payload["data"]["live"]["status"] == "triggered"
    assert [h["horizon_days"] for h in payload["data"]["report"]["horizons"]] == [
        5,
        21,
        63,
        126,
        252,
    ]
    assert payload["data"]["report"]["invalidation_conditions"]

    # Markdown format works cleanly
    code_md, out_md, err_md = _cli(
        ["event-backtest", "--spec", str(spec_path), "--format", "md", "--db", str(db_path)], capsys
    )
    assert code_md == 0, err_md
    assert "PASS（允许挂出）" in out_md
    assert "多周期前瞻统计" in out_md

    # Truncation via --as-of respects point-in-time cutoff
    cutoff = days[450]
    code_cut, out_cut, _ = _cli(
        ["event-backtest", "--spec", str(spec_path), "--as-of", cutoff, "--db", str(db_path)],
        capsys,
    )
    assert code_cut == 0
    cut_payload = json.loads(out_cut)
    assert cut_payload["as_of"] == cutoff
    assert cut_payload["data"]["live"]["status"] == "not_triggered"  # day 450 has DXY=100

    # Database must be row-for-row identical after all CLI invocations
    assert _dump(db_path) == before_dump


def test_tb_event_backtest_composite_event_ref_and_legacy_panel_supplement(
    seeded_db, tmp_path: Path, capsys
):
    db_path, _ = seeded_db
    # Composite spec referencing sub-event `dxy_high` via `event_ref` + point-in-time sector reading
    bundle = {
        "referenced_events": [_passing_payload(key="dxy_high")],
        "event": _passing_payload(
            key="composite_dxy_xlk",
            name="美元高位叠加科技相对强势",
            conditions=[
                {"kind": "event_ref", "reading": "dxy_high", "op": "is_true"},
                {"kind": "value", "reading": "SECTOR_REL_1M:XLK", "op": "gt", "threshold": -50.0},
            ],
        ),
    }
    spec_path = tmp_path / "bundle.json"
    spec_path.write_text(json.dumps(bundle, ensure_ascii=False), encoding="utf-8")

    # Add an earlier legacy panel CSV for SPX/DXY to test read-only --legacy-panel supplement
    panel_dir = tmp_path / "leg_panel"
    for sym, px in (("SPX", 3900.0), ("DXY", 101.0)):
        d = panel_dir / "symbols" / sym
        d.mkdir(parents=True)
        (d / "bars.csv").write_text(
            f"symbol,date,open,high,low,close,volume,adjustment_scale\n"
            f"{sym},2019-05-30,{px},{px},{px},{px},1000000,1.0\n"
            f"{sym},2019-05-31,{px},{px},{px},{px},1000000,1.0\n",
            encoding="utf-8",
        )

    before_dump = _dump(db_path)
    code, out_json, err = _cli(
        [
            "event-backtest",
            "--spec",
            str(spec_path),
            "--legacy-panel",
            str(panel_dir),
            "--db",
            str(db_path),
        ],
        capsys,
    )
    assert code == 0, err
    payload = json.loads(out_json)
    assert payload["data"]["legacy_supplement_symbols"] == 2
    assert payload["data"]["report"]["date_range"]["start"] == "2019-05-30"
    assert payload["data"]["report"]["triggered_days"] > 0
    assert _dump(db_path) == before_dump


def test_tb_legacy_check_strict_readonly_on_0555_directory(tmp_path: Path, capsys):
    # 1. Missing legacy directory returns exit 0 with clear warning and creates nothing
    missing_dir = tmp_path / "does-not-exist"
    code0, out0, err0 = _cli(["legacy", "check", "--dir", str(missing_dir)], capsys)
    assert code0 == 0, err0
    p0 = json.loads(out0)
    assert p0["command"] == "legacy check"
    assert p0["as_of"] is None
    assert p0["data"]["read_only"] is True
    assert p0["warnings"]
    assert not missing_dir.exists()

    # 2. Realistic legacy dir with panel CSV + workstation SQLite (1 mismatch + 1 bad row)
    leg_dir = tmp_path / "legacy_ro"
    sym_dir = leg_dir / "panel" / "symbols" / "SPY"
    sym_dir.mkdir(parents=True)
    csv_file = sym_dir / "bars.csv"
    csv_file.write_text(
        "symbol,date,open,high,low,close,volume,adjustment_scale\n"
        "SPY,2020-01-02,320,325,319,324,50000000,1.0\n"
        "SPY,2020-01-03,322,324,320,321,45000000,1.0\n"
        "SPY,2020-01-06,320,322,318,322,40000000,0.0\n",  # invalid scale=0 -> skipped
        encoding="utf-8",
    )

    ws_db = leg_dir / "watchlist.sqlite3"
    conn = sqlite3.connect(ws_db)
    conn.execute("CREATE TABLE chart_versions (id INTEGER PRIMARY KEY, document TEXT NOT NULL)")
    conn.execute("CREATE TABLE chart_current (version INTEGER NOT NULL)")
    doc = {
        "identity": {"symbol": "SPY", "kind": "etf", "name": "SPDR S&P 500"},
        "daily": [
            {
                "session": "2020-01-02",
                "open": 320.0,
                "high": 325.0,
                "low": 319.0,
                "close": 324.0,
                "volume": None,
            },
            {
                "session": "2020-01-03",
                "open": 322.0,
                "high": 324.0,
                "low": 320.0,
                "close": 330.0,
                "volume": None,
            },
        ],
    }
    conn.execute("INSERT INTO chart_versions (id, document) VALUES (1, ?)", (json.dumps(doc),))
    conn.execute("INSERT INTO chart_current (version) VALUES (1)")
    conn.commit()
    conn.close()

    # Lock files & directories read-only (0o444 / 0o555) to mechanically prove zero writes!
    before_entries = sorted(str(p.relative_to(leg_dir)) for p in leg_dir.rglob("*"))
    os.chmod(csv_file, stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
    os.chmod(ws_db, stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
    for d in (sym_dir, sym_dir.parent, leg_dir / "panel", leg_dir):
        os.chmod(
            d,
            stat.S_IRUSR | stat.S_IXUSR | stat.S_IRGRP | stat.S_IXGRP | stat.S_IROTH | stat.S_IXOTH,
        )

    try:
        code, out_json, err = _cli(["legacy", "check", "--dir", str(leg_dir)], capsys)
        assert code == 0, err
        rep = json.loads(out_json)
        assert rep["as_of"] == "2020-01-03"
        assert rep["data"]["panel"]["symbols"] == 1
        assert rep["data"]["panel"]["bars"] == 2
        assert rep["data"]["panel"]["invalid_rows"] == 1
        assert rep["data"]["workstation"]["symbols"] == 1
        assert rep["data"]["workstation"]["bars"] == 2
        assert rep["data"]["overlap"]["symbols"] == 1
        assert rep["data"]["overlap"]["checked_bars"] == 2
        assert rep["data"]["overlap"]["mismatches"] == {"SPY": 1}
        assert any("0.1%" in w for w in rep["warnings"])

        code_md, out_md, err_md = _cli(
            ["legacy", "check", "--dir", str(leg_dir), "--format", "md"], capsys
        )
        assert code_md == 0, err_md
        assert "只读历史源核查" in out_md

        after_entries = sorted(str(p.relative_to(leg_dir)) for p in leg_dir.rglob("*"))
        assert after_entries == before_entries
    finally:
        # Restore write permissions so pytest tmp_path cleanup succeeds cleanly
        for d in (leg_dir, leg_dir / "panel", sym_dir.parent, sym_dir):
            os.chmod(d, 0o755)
        os.chmod(csv_file, 0o644)
        os.chmod(ws_db, 0o644)


def test_cboe_prefixed_series_keys_resolve_in_backtest_and_overview(
    v2_client: TestClient, seeded_v2_db
):
    """Act On #1 regression: `VIX9D`/`VIX3M`/`VIX6M`/`VXN`/`SKEW` must read `CBOE_*` rows."""
    db_path, days = seeded_v2_db
    oos_idx = next(i for i, d in enumerate(days) if d >= "2022-12-01")
    oos_starts = tuple(oos_idx + 40 + 180 * j for j in range(4))
    trig_days = {
        k for s in (*_V2_DEV_STARTS, *oos_starts) for k in range(s, min(s + 12, len(days)))
    }
    conn = connect(db_path)
    for cboe_key in ("CBOE_VIX9D", "CBOE_VIX3M", "CBOE_VIX6M", "CBOE_VXN", "CBOE_SKEW"):
        pts = [
            (d, 40.0 if (i in trig_days or i >= len(days) - 10) else 15.0)
            for i, d in enumerate(days)
        ]
        store.upsert_series(conn, cboe_key, pts, "cboe", "t")
    conn.commit()
    conn.close()

    payload = _passing_payload(
        key="cboe_iv_stress",
        name="CBOE 期限与偏度结构",
        conditions=[
            {"kind": "value", "reading": "VIX9D", "op": "ge", "threshold": 25.0},
            {"kind": "value", "reading": "VIX3M", "op": "ge", "threshold": 25.0},
            {"kind": "value", "reading": "VIX6M", "op": "ge", "threshold": 25.0},
            {"kind": "value", "reading": "VXN", "op": "ge", "threshold": 25.0},
            {"kind": "value", "reading": "SKEW", "op": "ge", "threshold": 25.0},
        ],
    )
    created = v2_client.post("/api/events", json=payload).json()
    bt = v2_client.post(f"/api/events/{created['id']}/backtest")
    assert bt.status_code == 200
    assert bt.json()["report"]["gate"]["passed"] is True
    assert bt.json()["report"]["triggered_days"] == 144

    exp = v2_client.post(
        "/api/events/trials",
        json={"event_id": created["id"], "hypothesis_family": "cboe_term", "mode": "explore"},
    )
    assert exp.status_code == 200
    assert exp.json()["trial"]["verdict"] == "pass_dev"
    tr = v2_client.post(
        "/api/events/trials",
        json={"event_id": created["id"], "hypothesis_family": "cboe_term", "mode": "promote_check"},
    )
    assert tr.status_code == 200
    assert tr.json()["trial"]["verdict"] == "promotable"

    assert v2_client.post(f"/api/events/{created['id']}/publish").status_code == 200
    mkt = v2_client.get("/api/screens/market").json()
    assert len(mkt["event_prompts"]) == 1
    assert mkt["event_prompts"][0]["key"] == "cboe_iv_stress"
    assert mkt["event_prompts"][0]["status"] == "triggered"


def test_event_ref_version_pinning_auto_unpublishes_dependents_and_blocks_stale_publish(
    v2_client: TestClient,
):
    """Act On #2 regression: editing A to v2 draft must auto-unpublish dependent B and block 409."""
    # 1. Create sub-event A v1
    ev_a1 = v2_client.post(
        "/api/events",
        json=_passing_payload(
            key="base_a",
            name="子事件 A",
            conditions=[{"kind": "value", "reading": "DXY", "op": "ge", "threshold": 130.0}],
        ),
    ).json()
    assert ev_a1["version"] == 1

    # 2. Create composite event B v1 referencing A, promote via Protocol v2 ledger & publish
    ev_b1 = v2_client.post(
        "/api/events",
        json=_passing_payload(
            key="dep_b",
            name="依赖事件 B",
            conditions=[{"kind": "event_ref", "reading": "base_a", "op": "is_true"}],
        ),
    ).json()
    exp_b1 = v2_client.post(
        "/api/events/trials",
        json={"event_id": ev_b1["id"], "hypothesis_family": "ref_fam", "mode": "explore"},
    )
    assert exp_b1.status_code == 200
    assert exp_b1.json()["trial"]["verdict"] == "pass_dev"
    tr_b1 = v2_client.post(
        "/api/events/trials",
        json={"event_id": ev_b1["id"], "hypothesis_family": "ref_fam", "mode": "promote_check"},
    )
    assert tr_b1.status_code == 200
    assert tr_b1.json()["trial"]["verdict"] == "promotable"
    assert tr_b1.json()["event"]["report"]["referenced_event_versions"] == {"base_a": 1}

    assert v2_client.post(f"/api/events/{ev_b1['id']}/publish").status_code == 200
    mkt1 = v2_client.get("/api/screens/market").json()
    assert [p["key"] for p in mkt1["event_prompts"]] == ["dep_b"]

    # 3. Edit A -> creates A v2 (draft, never triggers with threshold=999)
    ev_a2 = v2_client.post(
        "/api/events",
        json=_passing_payload(
            key="base_a",
            name="子事件 A v2",
            conditions=[{"kind": "value", "reading": "DXY", "op": "ge", "threshold": 999.0}],
        ),
    ).json()
    assert ev_a2["version"] == 2
    assert ev_a2["status"] == "draft"

    # B v1 MUST have been auto-unpublished & disappeared from Overview immediately
    mkt2 = v2_client.get("/api/screens/market").json()
    assert mkt2["event_prompts"] == []
    all_evs = v2_client.get("/api/events").json()["events"]
    b1_row = next(e for e in all_evs if e["id"] == ev_b1["id"])
    assert b1_row["status"] == "unpublished"

    # Re-publishing B v1 without re-running against A v2 MUST fail with 409!
    repub = v2_client.post(f"/api/events/{ev_b1['id']}/publish")
    assert repub.status_code == 409
    assert "版本已漂移" in repub.json()["detail"]

    # Re-backtesting B v1 now runs against A v2 (0 triggers -> fails gate -> publish still 409)
    bt_b1_v2 = v2_client.post(f"/api/events/{ev_b1['id']}/backtest")
    assert bt_b1_v2.status_code == 200
    assert bt_b1_v2.json()["report"]["referenced_event_versions"] == {"base_a": 2}
    assert bt_b1_v2.json()["report"]["gate"]["passed"] is False
    assert v2_client.post(f"/api/events/{ev_b1['id']}/publish").status_code == 409


def test_tb_event_backtest_malformed_spec_returns_cli_error_exit_1(
    seeded_db, tmp_path: Path, capsys
):
    db_path, _ = seeded_db
    bad_spec = tmp_path / "bad.json"
    bad_spec.write_text(
        json.dumps(_passing_payload(gate={"min_samples": None}), ensure_ascii=False),
        encoding="utf-8",
    )
    code, _, err = _cli(["event-backtest", "--spec", str(bad_spec), "--db", str(db_path)], capsys)
    assert code == 10
    assert "参数无效" in json.loads(err)["error"]["message"]

    # Ineligible series via CLI MUST fail with semantic validation exit 10
    bad_elig_spec = tmp_path / "ineligible.json"
    bad_elig_spec.write_text(
        json.dumps(
            _passing_payload(
                conditions=[{"kind": "value", "reading": "SOFR", "op": "ge", "threshold": 5.0}]
            ),
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    code_el, _, err_el = _cli(
        ["event-backtest", "--spec", str(bad_elig_spec), "--db", str(db_path)], capsys
    )
    assert code_el == 10
    assert "events_eligible=False" in json.loads(err_el)["error"]["message"]


def test_events_publish_blocks_under_4_episodes_and_legacy_v1_reports(
    client: TestClient, seeded_db
):
    db_path, days = seeded_db
    # Seed BAA10Y with 140 consecutive trigger days (1 contiguous cluster -> MUST FAIL & 409)
    conn = connect(db_path)
    store.upsert_series(
        conn,
        "BAA10Y",
        [(d, 3.0 if i < 140 else 1.5) for i, d in enumerate(days)],
        "fred",
        "t",
    )
    conn.commit()
    conn.close()

    ev_baa = client.post(
        "/api/events",
        json=_passing_payload(
            key="baa_clustered",
            name="BAA10Y 聚集触发测试",
            conditions=[{"kind": "value", "reading": "BAA10Y", "op": "ge", "threshold": 2.5}],
        ),
    )
    assert ev_baa.status_code == 200
    ev_id = ev_baa.json()["id"]
    bt = client.post(f"/api/events/{ev_id}/backtest")
    assert bt.status_code == 200
    rep = bt.json()["report"]
    assert rep["independent_episodes"] == 1
    assert rep["gate"]["observed_episodes"] == 1
    assert rep["gate"]["passed"] is False
    assert client.post(f"/api/events/{ev_id}/publish").status_code == 409

    # Stored legacy v1.0 report lacking observed_episodes MUST also be blocked by publish (409)
    legacy_report = {
        "events_version": "v1.0",
        "gate": {
            "metric": "return",
            "direction": "better",
            "primary_horizon": 63,
            "min_samples": 100,
            "min_spread_pp": 1.5,
            "observed_samples": 140,
            "observed_spread_pp": 4.2,
            "passed": True,
            "reasons": [],
        },
    }
    conn = connect(db_path)
    store.save_event_backtest(
        conn, event_id=ev_id, report_json=json.dumps(legacy_report), updated_at="t"
    )
    conn.commit()
    conn.close()
    assert client.post(f"/api/events/{ev_id}/publish").status_code == 409


def test_tb_event_backtest_cli_clamps_to_dev_before_final_oos_and_blocks_free_oracle(
    tmp_path: Path, capsys
):
    """Protocol v2 no-free-oracle guard: read-only CLI cuts strictly < 2022-12-01 and omits
    placebo p-values & OOS stats, staying byte-identical under 10x OOS price mutation."""
    days = _trading_days(1600, start=date(2019, 1, 2))
    assert any(d < "2022-12-01" for d in days) and any(d >= "2022-12-01" for d in days)

    def _build_db(db_file: Path, oos_mult: float) -> None:
        conn = connect(db_file)
        spx_bars: list[Bar] = []
        dxy_bars: list[Bar] = []
        p = 3000.0
        for i, d in enumerate(days):
            if i > 0:
                p *= 1.0004
            else:
                pass
            px = p * oos_mult if d >= "2022-12-01" else p
            dxy_val = 107.0 if (i % 120 < 15) else 98.0
            if d >= "2022-12-01" and oos_mult != 1.0:
                dxy_val = 130.0
            else:
                pass
            spx_bars.append(Bar(d, px, px, px, px, 1e8))
            dxy_bars.append(Bar(d, dxy_val, dxy_val, dxy_val, dxy_val, 1e6))
        store.upsert_instrument(conn, "SPX", "index", "标普500")
        store.upsert_instrument(conn, "DXY", "index", "美元指数")
        store.upsert_bars(conn, "SPX", spx_bars, "fmp", "t")
        store.upsert_bars(conn, "DXY", dxy_bars, "fmp", "t")
        conn.commit()
        conn.close()

    db_base = tmp_path / "base_oos.sqlite"
    db_mut = tmp_path / "mut_oos.sqlite"
    _build_db(db_base, 1.0)
    _build_db(db_mut, 10.0)

    spec_path = tmp_path / "spec.json"
    spec_path.write_text(json.dumps(_passing_payload(), ensure_ascii=False), encoding="utf-8")

    code1, out1, err1 = _cli(
        ["event-backtest", "--spec", str(spec_path), "--db", str(db_base)], capsys
    )
    assert code1 == 0, err1
    p1 = json.loads(out1)

    code2, out2, err2 = _cli(
        ["event-backtest", "--spec", str(spec_path), "--db", str(db_mut)], capsys
    )
    assert code2 == 0, err2
    p2 = json.loads(out2)

    assert p1["as_of"] == days[-1]
    assert p1["data"]["report"]["date_range"]["end"] < "2022-12-01"
    v2 = p1["data"]["protocol_v2"]
    assert v2["mode"] == "descriptive"
    assert v2["verdict"] == "descriptive"
    assert v2["dev_range"]["end"] < "2022-12-01"
    assert v2["oos_range"]["start"] == "2022-12-01"
    assert v2["placebo"] is None
    assert v2["fdr"] is None
    assert v2["oos"] is None
    assert v2["walk_forward"] is None
    assert v2["leave_one_episode_out"] is None
    assert v2["leave_one_crisis_out"] is None
    assert v2["parameter_plateau"] is None
    assert v2["dev_onset_dates"] == []
    assert v2["dev_onset_excess_pp"] == []
    assert v2["failure_reasons"] == []
    assert any("2022-12-01" in w for w in p1["warnings"])

    # Backtest report & Protocol v2 descriptive diagnostics MUST be byte-identical despite 10x OOS!
    assert json.dumps(p1["data"]["report"], sort_keys=True) == json.dumps(
        p2["data"]["report"], sort_keys=True
    )
    assert json.dumps(p1["data"]["protocol_v2"], sort_keys=True) == json.dumps(
        p2["data"]["protocol_v2"], sort_keys=True
    )
