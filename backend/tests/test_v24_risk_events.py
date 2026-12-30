"""Tests for v24 PR A: deterministic Risk & Inflection Event Engine (`tb.risk_signals/1`).

Verifies (`BARE_IF_LIMIT = 0`):
1. Strict PIT causality (bit-identical output when future bars/series past `as_of` are mutated
   or appended) for both pure domain `evaluate_risk_events` and SQLite-backed screen.
2. Strict 20-trading-day cooldown deduplication across panic clusters.
3. `triggered` / `approaching` / `inactive` boundaries across all 6 events:
   `panic_washout`, `breadth_washout_50ma`, `vix_inversion_exit`,
   `credit_stress_spike` (`HY_OAS` primary & `BAA10Y` fallback),
   `spx_200dma_break`, and `top_breadth_divergence`.
4. Short-sample honesty for `breadth_washout_50ma` (`short_sample=True` if `< 180` sessions,
   exact `sample_start..sample_end`, never fabricating dates).
5. Forward SPX stats (`10D/20D/60D` win rate, median return, worst drawdown) and systemic
   regime summary (`GREEN / YELLOW / RED`) + `spx_series`.
6. HTTP `GET /api/screens/risk-signals` generation cache/ETag, invalid `as_of` 400,
   and CLI `tb snapshot risk-signals` (`--db` JSON/MD + `tb schema`).
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Generator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db
from app.cli import contracts
from app.data import store
from app.deps import get_now
from app.domain import macro_stress as ms
from app.domain import risk_events as re_dom
from app.domain.bars import Bar
from app.main import app as main_app
from app.screens import memo
from app.screens import risk_signals as rs_screen


def _trading_days(start: date, count: int) -> list[str]:
    out: list[str] = []
    cur = start
    while len(out) < count:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        else:
            pass
        cur += timedelta(days=1)
    return out


def _make_baseline_series(
    n: int = 340,
) -> tuple[
    list[str],
    list[tuple[str, float]],
    list[tuple[str, float]],
    list[tuple[str, float]],
    list[tuple[str, float]],
    list[tuple[str, float]],
    list[tuple[str, float]],
    list[tuple[str, float]],
    list[tuple[str, float]],
]:
    days = _trading_days(date(2025, 1, 2), n)
    spx = [(d, 5000.0 + i * 2.0) for i, d in enumerate(days)]
    vix = [(d, 15.0 + (i % 5) * 0.2) for i, d in enumerate(days)]
    vix3m = [(d, 18.5 + (i % 4) * 0.1) for i, d in enumerate(days)]
    spy = [(d, 500.0 + i * 0.2) for i, d in enumerate(days)]
    rsp = [(d, 160.0 + i * 0.064) for i, d in enumerate(days)]
    breadth = [(d, 62.0) for d in days]
    hy_oas = [(d, 3.20 + ((i % 7) - 3) * 0.02) for i, d in enumerate(days)]
    baa10y = [(d, 1.60 + ((i % 7) - 3) * 0.01) for i, d in enumerate(days)]
    return days, spx, vix, vix3m, spy, rsp, breadth, hy_oas, baa10y


def _event_map(res: re_dom.RiskSignalsResult) -> dict[str, re_dom.RiskEventReport]:
    return {ev.id: ev for ev in res.events}


def test_pit_truncation_bit_identity_pure_domain() -> None:
    days, spx, vix, vix3m, spy, rsp, breadth, hy_oas, baa10y = _make_baseline_series(360)
    cutoff = days[300]

    # Inject dramatic crash + spike strictly AFTER `cutoff`!
    spx_mut = [(d, v * 0.4 if d > cutoff else v) for d, v in spx]
    vix_mut = [(d, 80.0 if d > cutoff else v) for d, v in vix]
    vix3m_mut = [(d, 35.0 if d > cutoff else v) for d, v in vix3m]
    rsp_mut = [(d, v * 0.5 if d > cutoff else v) for d, v in rsp]
    breadth_mut = [(d, 5.0 if d > cutoff else v) for d, v in breadth]
    hy_mut = [(d, 12.0 if d > cutoff else v) for d, v in hy_oas]

    stress_base = ms.evaluate_macro_stress_series(
        spx=spx,
        breadth_above_50ma_pct=breadth,
        vix=vix,
        vix3m=vix3m,
        hy_oas=hy_oas,
        baa10y=baa10y,
        as_of=cutoff,
    )
    stress_mut = ms.evaluate_macro_stress_series(
        spx=spx_mut,
        breadth_above_50ma_pct=breadth_mut,
        vix=vix_mut,
        vix3m=vix3m_mut,
        hy_oas=hy_mut,
        baa10y=baa10y,
        as_of=cutoff,
    )

    r_base = re_dom.evaluate_risk_events(
        spx=spx,
        vix=vix,
        vix3m=vix3m,
        spy=spy,
        rsp=rsp,
        breadth_above_50ma_pct=breadth,
        hy_oas=hy_oas,
        baa10y=baa10y,
        macro_stress_series=stress_base,
        as_of=cutoff,
    )
    r_mut = re_dom.evaluate_risk_events(
        spx=spx_mut,
        vix=vix_mut,
        vix3m=vix3m_mut,
        spy=spy,
        rsp=rsp_mut,
        breadth_above_50ma_pct=breadth_mut,
        hy_oas=hy_mut,
        baa10y=baa10y,
        macro_stress_series=stress_mut,
        as_of=cutoff,
    )
    assert r_base == r_mut
    assert r_base.as_of == cutoff
    assert r_base.sample_end == cutoff
    assert r_base.spx_series.dates[-1] == cutoff


def test_panic_washout_cooldown_deduplication_and_forward_stats() -> None:
    days, spx, vix, vix3m, spy, rsp, breadth, hy_oas, baa10y = _make_baseline_series(360)
    spx_vals = [v for _, v in spx]
    vix_vals = [v for _, v in vix]

    # Cluster 1 around idx 120..123 (4 consecutive qualifying washout days -> MUST count as 1!)
    for k in range(116, 121):
        spx_vals[k] = spx_vals[k - 1] * 0.980
        vix_vals[k] = 28.0 + (k - 116)
    spx_vals[120] = spx_vals[119] * 1.008  # stabilization tick while 5D <= -6.0% & VIX >= 28
    spx_vals[121] = spx_vals[120] * 1.005  # still 5D <= -6.0% & VIX >= 28
    vix_vals[121] = 29.0
    spx_vals[122] = spx_vals[121] * 1.004
    vix_vals[122] = 28.5

    # Second distinct episode at idx 160 (>= 20 trading days later -> MUST count as 2!)
    for k in range(156, 160):
        spx_vals[k] = spx_vals[k - 1] * 0.980
        vix_vals[k] = 30.0
    spx_vals[160] = spx_vals[159] * 1.01
    vix_vals[160] = 29.0

    spx_mod = list(zip(days, spx_vals, strict=True))
    vix_mod = list(zip(days, vix_vals, strict=True))
    res = re_dom.evaluate_risk_events(
        spx=spx_mod,
        vix=vix_mod,
        vix3m=vix3m,
        spy=spy,
        rsp=rsp,
        breadth_above_50ma_pct=breadth,
        hy_oas=hy_oas,
        baa10y=baa10y,
    )
    e1 = _event_map(res)["panic_washout"]
    assert e1.n_triggers == 2
    assert e1.trigger_dates[0] == days[120]
    assert e1.trigger_dates[1] == days[160]
    assert e1.last_triggered_date == days[160]
    assert e1.win_rate_10d is not None
    assert e1.win_rate_20d is not None
    assert e1.win_rate_60d is not None
    assert e1.worst_dd_20d is not None
    assert e1.status == "inactive"


def test_all_six_events_triggered_approaching_inactive_and_credit_fallback() -> None:
    days, spx, vix, vix3m, spy, rsp, breadth, hy_oas, baa10y = _make_baseline_series(320)
    spx_v = [v for _, v in spx]
    vix_v = [v for _, v in vix]
    vix3m_v = [v for _, v in vix3m]
    rsp_v = [v for _, v in rsp]
    b_v = [v for _, v in breadth]
    hy_v = [v for _, v in hy_oas]

    # Case A: trigger panic_washout, breadth_washout_50ma (short_sample!), vix_inversion_exit,
    # credit_stress_spike (long-sample BAA10Y default), and spx_200dma_break simultaneously.
    baa_v_a = [v for _, v in baa10y]
    spx_v[-6] = 5200.0
    spx_v[-5] = 5100.0
    spx_v[-4] = 5000.0
    spx_v[-3] = 4850.0  # < 200DMA
    spx_v[-2] = 4780.0  # < 200DMA
    spx_v[-1] = 4810.0  # < 200DMA (3rd day), 1D > 0, 5D <= -6.0%, dd20 >= 5%
    vix_v[-12] = 22.0
    vix3m_v[-12] = 20.0  # inverted >= 1.00 within prior 20 sessions
    vix_v[-2] = 29.0
    vix3m_v[-2] = 31.0  # 0.935 < 0.95 (day 1)
    vix_v[-1] = 28.5
    vix3m_v[-1] = 31.0  # 0.919 < 0.95 (day 2) AND VIX >= 28 & VIX 1D < 0
    baa_v_a[-21] = 1.60
    baa_v_a[-1] = 2.40  # +80bp in 20D & >= 85th 1Y percentile
    short_breadth = [(days[-10 + i], 18.0 if i == 9 else 25.0) for i in range(10)]

    res_a = re_dom.evaluate_risk_events(
        spx=list(zip(days, spx_v, strict=True)),
        vix=list(zip(days, vix_v, strict=True)),
        vix3m=list(zip(days, vix3m_v, strict=True)),
        spy=spy,
        rsp=rsp,
        breadth_above_50ma_pct=short_breadth,
        hy_oas=hy_oas,
        baa10y=list(zip(days, baa_v_a, strict=True)),
    )
    ev_a = _event_map(res_a)
    assert ev_a["panic_washout"].status == "triggered"
    assert ev_a["breadth_washout_50ma"].status == "triggered"
    assert ev_a["breadth_washout_50ma"].short_sample is True
    assert ev_a["breadth_washout_50ma"].sample_obs == 10
    assert ev_a["breadth_washout_50ma"].sample_start == days[-10]
    assert ev_a["vix_inversion_exit"].status == "triggered"
    assert ev_a["credit_stress_spike"].status == "triggered"
    assert ev_a["credit_stress_spike"].source_used == "BAA10Y"
    assert "HY_OAS" not in ev_a["credit_stress_spike"].live_reading_zh
    assert "投资级信用利差 (BAA10Y)" in ev_a["credit_stress_spike"].live_reading_zh
    assert "高收益利差" in ev_a["credit_stress_spike"].live_reading_zh
    assert ev_a["spx_200dma_break"].status == "triggered"
    assert ev_a["top_breadth_divergence"].status == "inactive"

    # Case B: top_breadth_divergence triggered + credit fallback to HY_OAS when BAA10Y missing.
    rsp_div = list(rsp_v)
    for k in range(len(days) - 20, len(days)):
        rsp_div[k] = rsp_div[k - 1] * 0.997  # steady relative underperformance
    hy_v[-21] = 3.20
    hy_v[-1] = 4.10  # +90bp in 20D & >= 85th 1Y percentile
    res_b = re_dom.evaluate_risk_events(
        spx=spx,
        vix=vix,
        vix3m=vix3m,
        spy=spy,
        rsp=list(zip(days, rsp_div, strict=True)),
        breadth_above_50ma_pct=list(zip(days, b_v, strict=True)),
        hy_oas=list(zip(days, hy_v, strict=True)),
        baa10y=[],
    )
    ev_b = _event_map(res_b)
    assert ev_b["top_breadth_divergence"].status == "triggered"
    assert ev_b["credit_stress_spike"].source_used == "HY_OAS"
    assert ev_b["credit_stress_spike"].status == "triggered"
    assert ev_b["breadth_washout_50ma"].short_sample is True  # 320 obs < 756 gate
    assert any("样本期偏短" in w for w in res_b.warnings)
    assert all("short_sample" not in w for w in res_b.warnings)

    # Case C: approaching boundaries (non-triggered warning state).
    b_app = [(d, 25.0 if i == len(days) - 1 else 60.0) for i, d in enumerate(days)]
    vix_app = list(vix_v)
    vix3m_app = list(vix3m_v)
    vix_app[-1] = 27.0
    vix3m_app[-1] = 28.0  # 0.964 (< 0.98, after recent inversion)
    spx_app = [v for _, v in spx]
    spx_app[-1] = spx_app[-6] * 0.955  # -4.5% in 5D (approaching -6.0% with VIX 27 >= 24)
    res_c = re_dom.evaluate_risk_events(
        spx=list(zip(days, spx_app, strict=True)),
        vix=list(zip(days, vix_app, strict=True)),
        vix3m=list(zip(days, vix3m_app, strict=True)),
        spy=spy,
        rsp=rsp,
        breadth_above_50ma_pct=b_app,
        hy_oas=hy_oas,
        baa10y=baa10y,
    )
    ev_c = _event_map(res_c)
    assert ev_c["breadth_washout_50ma"].status == "approaching"
    assert ev_c["vix_inversion_exit"].status == "approaching"
    assert ev_c["panic_washout"].status == "approaching"


def test_regime_forward_stats_and_empty_inputs() -> None:
    empty = re_dom.evaluate_risk_events(spx=[])
    assert empty.summary.regime == "UNKNOWN"
    assert empty.events == ()
    assert empty.spx_series.dates == ()

    days, spx, vix, vix3m, spy, rsp, breadth, hy_oas, baa10y = _make_baseline_series(320)
    stress_series = ms.evaluate_macro_stress_series(
        spx=spx,
        breadth_above_50ma_pct=breadth,
        vix=vix,
        vix3m=vix3m,
        hy_oas=hy_oas,
        baa10y=baa10y,
    )
    res = re_dom.evaluate_risk_events(
        spx=spx,
        vix=vix,
        vix3m=vix3m,
        spy=spy,
        rsp=rsp,
        breadth_above_50ma_pct=breadth,
        hy_oas=hy_oas,
        baa10y=baa10y,
        macro_stress_series=stress_series,
    )
    assert res.summary.regime in ("GREEN", "YELLOW", "RED")
    stats_by_code = {fs.regime: fs for fs in res.summary.forward_stats}
    assert set(stats_by_code) == {"GREEN", "YELLOW", "RED"}
    total_regime_days = sum(fs.sample_count for fs in res.summary.forward_stats)
    assert total_regime_days > 0
    assert len(res.spx_series.dates) == len(res.spx_series.closes) == len(res.spx_series.sma200)


def _seed_risk_db(db_path: Path, n_days: int = 320) -> list[str]:
    days, spx, vix, vix3m, spy, rsp, _breadth, hy_oas, baa10y = _make_baseline_series(n_days)
    conn = db.connect(db_path)
    try:
        for sym, kind in (
            ("SPX", "index"),
            ("VIX", "index"),
            ("SPY", "etf"),
            ("RSP", "etf"),
            ("US10Y", "index"),
        ):
            store.upsert_instrument(conn, sym, kind, f"Synth {sym}")
        fetched = "2026-12-29T22:00:00+00:00"
        for sym, series in (
            ("SPX", spx),
            ("VIX", vix),
            ("SPY", spy),
            ("RSP", rsp),
            ("US10Y", [(d, 4.2) for d in days]),
        ):
            bars = [
                Bar(date=d, open=v, high=v * 1.005, low=v * 0.995, close=v, volume=1_000_000)
                for d, v in series
            ]
            store.upsert_bars(conn, sym, bars, source="synthetic", fetched_at=fetched)
        store.upsert_series(conn, "VIX3M", vix3m, source="fred", fetched_at=fetched)
        store.upsert_series(conn, "HY_OAS", hy_oas, source="fred", fetched_at=fetched)
        store.upsert_series(conn, "BAA10Y", baa10y, source="fred", fetched_at=fetched)
        store.upsert_series(
            conn, "US2Y", [(d, 4.0) for d in days], source="fred", fetched_at=fetched
        )
        store.upsert_series(
            conn, "REAL10Y", [(d, 1.8) for d in days], source="fred", fetched_at=fetched
        )
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()
    return days


@pytest.fixture
def risk_client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Generator[tuple[TestClient, Path, list[str]], None, None]:
    db_file = tmp_path / "v24_risk.sqlite"
    days = _seed_risk_db(db_file)
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    memo.clear()
    fixed_now = datetime(2026, 12, 29, 22, 0, tzinfo=UTC)
    main_app.dependency_overrides[get_now] = lambda: fixed_now
    with TestClient(main_app) as client:
        yield client, db_file, days
    main_app.dependency_overrides.clear()
    memo.clear()


def test_risk_signals_http_cache_and_cli_round_trip(
    risk_client: tuple[TestClient, Path, list[str]],
) -> None:
    client, db_file, days = risk_client
    r_bad = client.get("/api/screens/risk-signals?as_of=not-a-date")
    assert r_bad.status_code == 400

    r1 = client.get("/api/screens/risk-signals")
    assert r1.status_code == 200, r1.text
    body = r1.json()
    assert body["version"] == "tb.risk_signals/1"
    assert body["cooldown_days"] == 20
    assert body["as_of"] == days[-1]
    assert len(body["events"]) == 6
    assert [e["id"] for e in body["events"]] == list(re_dom.EVENT_ORDER)
    assert body["summary"]["regime"] in ("GREEN", "YELLOW", "RED", "UNKNOWN")
    assert len(body["spx_series"]["dates"]) == len(days)

    etag = r1.headers.get("etag")
    assert etag
    r_304 = client.get("/api/screens/risk-signals", headers={"If-None-Match": etag})
    assert r_304.status_code == 304

    # Check direct screen function with historical `as_of`.
    conn_ro = db.connect(db_file, readonly=True)
    try:
        snap_hist = rs_screen.risk_signals_screen(conn_ro, as_of=days[280])
        assert snap_hist.as_of == days[280]
        assert snap_hist.spx_series.dates[-1] == days[280]
    finally:
        conn_ro.close()

    # Check CLI contract registration + JSON & Markdown execution.
    contract = contracts.resolve_command(["snapshot", "risk-signals"])
    assert contract.schema_version == "tb.risk_signals/1"

    backend_dir = Path(__file__).resolve().parents[1]
    p_schema = subprocess.run(
        [sys.executable, "-m", "app.cli", "schema", "snapshot", "risk-signals", "--json"],
        cwd=backend_dir,
        capture_output=True,
        text=True,
        check=True,
    )
    schema_obj = json.loads(p_schema.stdout)
    assert schema_obj["x-schema-version"] == "tb.risk_signals/1"

    p_json = subprocess.run(
        [
            sys.executable,
            "-m",
            "app.cli",
            "--db",
            str(db_file),
            "snapshot",
            "risk-signals",
            "--format",
            "json",
        ],
        cwd=backend_dir,
        capture_output=True,
        text=True,
        check=True,
    )
    env_json = json.loads(p_json.stdout)
    assert env_json["schema_version"] == "tb.risk_signals/1"
    assert env_json["data"]["version"] == "tb.risk_signals/1"
    assert len(env_json["data"]["events"]) == 6

    p_md = subprocess.run(
        [
            sys.executable,
            "-m",
            "app.cli",
            "--db",
            str(db_file),
            "snapshot",
            "risk-signals",
            "--format",
            "md",
        ],
        cwd=backend_dir,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "系统风险状态与拐点事件快照" in p_md.stdout
    assert "恐慌抛售出清" in p_md.stdout


def test_sqlite_backed_pit_truncation_ignores_future_cboe_and_bar_mutations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Mutating/appending future bars & CBOE_VIX/CBOE_VIX3M past `as_of` must not change output."""
    db_file = tmp_path / "v24_pit_sqlite.sqlite"
    days = _seed_risk_db(db_file, n_days=320)
    cutoff = days[280]
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    memo.clear()

    # Seed pre-cutoff CBOE_VIX / CBOE_VIX3M older than cutoff so future rows test series-flip leak.
    conn_pre = db.connect(db_file)
    try:
        store.upsert_series(
            conn_pre,
            "CBOE_VIX",
            [(days[260], 42.0)],
            source="cboe",
            fetched_at="2026-12-29T22:00:00+00:00",
        )
        store.upsert_series(
            conn_pre,
            "CBOE_VIX3M",
            [(days[260], 33.0)],
            source="cboe",
            fetched_at="2026-12-29T22:00:00+00:00",
        )
        store.bump_generation(conn_pre)
        conn_pre.commit()
    finally:
        conn_pre.close()

    conn_ro = db.connect(db_file, readonly=True)
    try:
        before = rs_screen.risk_signals_screen(conn_ro, as_of=cutoff).model_dump()
    finally:
        conn_ro.close()

    # Append/overwrite strictly > cutoff rows, including fresh CBOE_VIX / CBOE_VIX3M that would
    # flip `_vix_freshest` / `_vix3m` selection if loader were not truncated <= as_of.
    conn_rw = db.connect(db_file)
    try:
        future_days = [d for d in days if d > cutoff] + ["2027-06-15"]
        fetched = "2027-06-15T22:00:00+00:00"
        store.upsert_bars(
            conn_rw,
            "SPX",
            [
                Bar(date=d, open=1200.0, high=1210.0, low=1190.0, close=1200.0, volume=9e6)
                for d in future_days
            ],
            source="synthetic",
            fetched_at=fetched,
        )
        store.upsert_bars(
            conn_rw,
            "VIX",
            [
                Bar(date=d, open=75.0, high=80.0, low=70.0, close=75.0, volume=1e6)
                for d in future_days
            ],
            source="synthetic",
            fetched_at=fetched,
        )
        store.upsert_series(
            conn_rw,
            "CBOE_VIX",
            [(d, 55.0) for d in future_days],
            source="cboe",
            fetched_at=fetched,
        )
        store.upsert_series(
            conn_rw,
            "CBOE_VIX3M",
            [(d, 38.0) for d in future_days],
            source="cboe",
            fetched_at=fetched,
        )
        store.upsert_series(
            conn_rw,
            "HY_OAS",
            [(d, 11.5) for d in future_days],
            source="fred",
            fetched_at=fetched,
        )
        store.bump_generation(conn_rw)
        conn_rw.commit()
    finally:
        conn_rw.close()

    memo.clear()
    conn_ro2 = db.connect(db_file, readonly=True)
    try:
        after = rs_screen.risk_signals_screen(conn_ro2, as_of=cutoff).model_dump()
    finally:
        conn_ro2.close()

    assert after == before
    assert after["as_of"] == cutoff
    assert after["spx_series"]["dates"][-1] == cutoff
