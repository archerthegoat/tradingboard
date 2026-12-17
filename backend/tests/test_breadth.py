"""Tests for SP500 internal breadth (>=95% gate, PIT safety), breadth API/CLI, and holdings CLI."""

import hashlib
import json
from datetime import UTC, date, datetime, timedelta

from fastapi.testclient import TestClient

from app.actions.watchlist import ensure_fixed
from app.cli import main as cli_main
from app.data import fmp, store
from app.db import connect
from app.domain import breadth
from app.domain.bars import Bar
from app.main import app
from app.screens import breadth as breadth_screen_mod

NOW = datetime(2026, 11, 6, 15, 0, tzinfo=UTC)


def _trading_days(count: int, end_day: date = date(2026, 11, 5)) -> list[str]:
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


def _synth_stock_bars(
    days: list[str],
    *,
    start: float,
    step: float,
    last_high_bump: float = 0.0,
    last_low_drop: float = 0.0,
) -> list[Bar]:
    bars: list[Bar] = []
    for i, day in enumerate(days):
        close = round(max(1.0, start + i * step), 4)
        high = close * 1.01
        low = close * 0.99
        if i == len(days) - 1:
            if last_high_bump > 0:
                high = max(high, close + last_high_bump)
            else:
                pass
            if last_low_drop > 0:
                low = max(0.5, min(low, close - last_low_drop))
            else:
                pass
        else:
            pass
        bars.append(Bar(day, close, high, low, close, 1_000_000.0))
    return bars


def _synthetic_constituents(n: int = 20) -> list[str]:
    return [f"STK{chr(65 + i // 26)}{chr(65 + i % 26)}" for i in range(n)]


def test_internal_breadth_enforces_95pct_coverage_gate_and_per_metric_eligibility():
    days = _trading_days(260)
    target = days[-1]
    constituents = _synthetic_constituents(20)
    bars_map: dict[str, list[Bar]] = {}
    for idx, sym in enumerate(constituents):
        if idx < 12:
            seq = _synth_stock_bars(days, start=50.0, step=0.25)
            if idx >= 5:
                # Earlier 52w peak prevents final day from counting as a 52w high
                mid = seq[-40]
                seq[-40] = Bar(mid.date, mid.open, mid.high + 80.0, mid.low, mid.close, mid.volume)
            else:
                pass
            bars_map[sym] = seq
        else:
            seq = _synth_stock_bars(days, start=150.0, step=-0.25)
            if idx < 17:
                # Earlier 52w trough prevents final day from counting as a 52w low
                mid = seq[-40]
                seq[-40] = Bar(mid.date, mid.open, mid.high, 1.0, mid.close, mid.volume)
            else:
                pass
            bars_map[sym] = seq

    # 1. Exact boundary 19/20 (95.0%) -> gate PASSES cleanly
    partial_19 = {sym: bars_map[sym] for sym in constituents[:19]}
    ok = breadth.compute_internal_breadth(constituents, partial_19, target)
    assert ok.coverage.total == 20
    assert ok.coverage.aligned == 19
    assert ok.coverage.coverage_pct == 95.0
    assert ok.coverage.gate_passed is True
    assert ok.coverage.gate_reason is None
    assert ok.above_ema20_pct is not None and 0.0 <= ok.above_ema20_pct <= 100.0
    assert ok.above_ma50_pct is not None
    assert ok.above_ma200_pct is not None
    assert ok.new_high_52w == 5
    assert ok.new_low_52w == 2  # idx 17, 18 are present; idx 19 omitted
    assert ok.net_new_high_52w == 3

    # 2. Below boundary 18/20 (90.0%) -> gate BLOCKS all internal breadth numbers to None
    partial_18 = {sym: bars_map[sym] for sym in constituents[:18]}
    blocked = breadth.compute_internal_breadth(constituents, partial_18, target)
    assert blocked.coverage.coverage_pct == 90.0
    assert blocked.coverage.gate_passed is False
    assert blocked.coverage.gate_reason is not None and "95%" in blocked.coverage.gate_reason
    assert blocked.above_ema20_pct is None
    assert blocked.above_ma50_pct is None
    assert blocked.above_ma200_pct is None
    assert blocked.new_high_52w is None
    assert blocked.new_low_52w is None
    assert blocked.net_new_high_52w is None

    # 3. 20/20 aligned on final day, but each only has 60 bars -> 20EMA & 50MA compute,
    #    while 200MA & 52w highs/lows stay None rather than fabricating partial coverage.
    short_60 = {sym: bars_map[sym][-60:] for sym in constituents}
    short_res = breadth.compute_internal_breadth(constituents, short_60, target)
    assert short_res.coverage.gate_passed is True
    assert short_res.above_ema20_pct is not None
    assert short_res.above_ma50_pct is not None
    assert short_res.above_ma200_pct is None
    assert short_res.new_high_52w is None
    assert short_res.net_new_high_52w is None


def test_breadth_point_in_time_truncation_prevents_future_leak_and_history_matches():
    days = _trading_days(270)
    cutoff = days[-6]
    constituents = _synthetic_constituents(20)

    clean_bars: dict[str, list[Bar]] = {}
    future_shock_bars: dict[str, list[Bar]] = {}
    for idx, sym in enumerate(constituents):
        seq = _synth_stock_bars(
            days,
            start=80.0 + idx,
            step=0.2 if idx % 2 == 0 else -0.1,
            last_high_bump=0.0,
        )
        clean_bars[sym] = [b for b in seq if b.date <= cutoff]
        # Replace future dates with extreme spikes/crashes; PIT at cutoff must ignore them.
        future_shock_bars[sym] = [
            Bar(b.date, 0.5, 9999.0, 0.1, 9999.0 if i % 2 == 0 else 0.5, 9e9)
            if b.date > cutoff
            else b
            for i, b in enumerate(seq)
        ] + [Bar("2026-12-01", 1.0, 1e6, 0.1, 1.0, 1.0)]

    b_clean = breadth.compute_internal_breadth(constituents, clean_bars, cutoff)
    b_shock = breadth.compute_internal_breadth(constituents, future_shock_bars, cutoff)
    assert b_clean == b_shock

    sessions = [d for d in days if d <= cutoff]
    hist_clean = breadth.compute_breadth_history(constituents, clean_bars, sessions, limit=30)
    hist_shock = breadth.compute_breadth_history(
        constituents, future_shock_bars, sessions, limit=30
    )
    assert hist_clean == hist_shock
    assert len(hist_clean) == 30
    last_hist = hist_clean[-1]
    assert (
        last_hist.date,
        last_hist.coverage_pct,
        last_hist.gate_passed,
        last_hist.above_ema20_pct,
        last_hist.above_ma50_pct,
        last_hist.above_ma200_pct,
        last_hist.net_new_high_52w,
    ) == (
        b_clean.as_of,
        b_clean.coverage.coverage_pct,
        b_clean.coverage.gate_passed,
        b_clean.above_ema20_pct,
        b_clean.above_ma50_pct,
        b_clean.above_ma200_pct,
        b_clean.net_new_high_52w,
    )

    spy_clean = [(d, 500.0 + i) for i, d in enumerate(sessions)]
    rsp_clean = [(d, 160.0 + i * 0.5) for i, d in enumerate(sessions)]
    spy_shock = [*spy_clean, ("2026-12-01", 9999.0)]
    rsp_shock = [*rsp_clean, ("2026-12-01", 1.0)]
    assert breadth.index_snapshot("SPY", "SPY", spy_clean, as_of=cutoff) == breadth.index_snapshot(
        "SPY", "SPY", spy_shock, as_of=cutoff
    )
    assert breadth.structure_ratio(
        "RSP_SPY", "RSP ÷ SPY", "divergence", rsp_clean, spy_clean, as_of=cutoff
    ) == breadth.structure_ratio(
        "RSP_SPY", "RSP ÷ SPY", "divergence", rsp_shock, spy_shock, as_of=cutoff
    )


def _seed_breadth_db(db_path, constituents: list[str]) -> list[str]:
    days = _trading_days(265)
    conn = connect(db_path)
    try:
        ensure_fixed(conn, NOW)
        stamp = NOW.isoformat(timespec="seconds")
        for idx, sym in enumerate(constituents):
            store.ensure_instrument(conn, sym, "stock", sym)
            bars = _synth_stock_bars(
                days,
                start=60.0 + idx,
                step=0.18 if idx < 15 else -0.15,
                last_high_bump=20.0 if idx < 4 else 0.0,
            )
            store.upsert_bars(conn, sym, bars, "synthetic", stamp)

        for sym, start, step in (
            ("SPY", 500.0, 0.2),
            ("QQQ", 430.0, 0.25),
            ("IWM", 200.0, 0.08),
            ("RSP", 160.0, 0.10),
            ("RUT", 2050.0, 0.5),
            ("NDX", 17500.0, 10.0),
            ("XLY", 190.0, 0.12),
            ("XLP", 78.0, 0.02),
            ("XLK", 210.0, 0.16),
            ("XLU", 72.0, 0.01),
            ("SOXX", 220.0, 0.18),
        ):
            store.upsert_bars(
                conn, sym, _synth_stock_bars(days, start=start, step=step), "synthetic", stamp
            )
        conn.commit()
    finally:
        conn.close()
    return days


def test_breadth_api_and_cli_json_md_empty_and_populated_with_readonly_invariance(
    tmp_path, monkeypatch, capsys
):
    constituents = _synthetic_constituents(20)
    monkeypatch.setattr(breadth_screen_mod, "_spx_constituents", lambda: tuple(constituents))

    # 1. Empty DB succeeds cleanly with as_of=None and gate blocked.
    empty_db = tmp_path / "empty_breadth.sqlite"
    c0 = connect(empty_db)
    c0.close()
    monkeypatch.setenv("TRADINGBOARD_DB", str(empty_db))
    with TestClient(app) as client:
        resp_empty = client.get("/api/screens/breadth")
        resp_bad = client.get("/api/screens/breadth", params={"as_of": "not-a-date"})
    assert resp_empty.status_code == 200
    assert resp_bad.status_code == 400
    b_empty = resp_empty.json()
    assert b_empty["as_of"] is None
    assert b_empty["internal"]["coverage"]["gate_passed"] is False
    assert breadth.SURVIVOR_BIAS_WARNING in b_empty["survivor_bias_warning"]

    rc_empty = cli_main(["snapshot", "breadth", "--format", "json", "--db", str(empty_db)], now=NOW)
    assert rc_empty == 0
    env_empty = json.loads(capsys.readouterr().out)
    assert env_empty["command"] == "snapshot breadth"
    assert env_empty["as_of"] is None
    assert breadth.SURVIVOR_BIAS_WARNING in env_empty["warnings"]

    # 2. Populated DB -> API & CLI outputs complete, read-only DB SHA256 preserved.
    db_file = tmp_path / "breadth.sqlite"
    days = _seed_breadth_db(db_file, constituents)
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    with TestClient(app) as client:
        resp = client.get("/api/screens/breadth")
        resp_pit = client.get("/api/screens/breadth", params={"as_of": days[-10]})
    assert resp.status_code == 200 and resp_pit.status_code == 200
    body = resp.json()
    assert body["as_of"] == days[-1]
    assert body["internal"]["coverage"]["gate_passed"] is True
    assert body["internal"]["coverage"]["coverage_pct"] == 100.0
    assert len(body["history"]) == breadth.HISTORY_DAYS
    assert [i["symbol"] for i in body["indices"]] == ["SPY", "QQQ", "IWM", "RSP"]
    assert [r["key"] for r in body["divergence_ratios"]] == ["RSP_SPY", "QQQ_SPY", "RUT_NDX"]
    assert [r["key"] for r in body["offense_defense"]] == ["XLY_XLP", "XLK_XLU", "SOXX_SPY"]
    assert resp_pit.json()["as_of"] == days[-10]

    before_sha = hashlib.sha256(db_file.read_bytes()).hexdigest()
    rc_json = cli_main(
        ["snapshot", "breadth", "--format", "json", "--as-of", days[-10], "--db", str(db_file)],
        now=NOW,
    )
    assert rc_json == 0
    env_json = json.loads(capsys.readouterr().out)
    assert env_json["as_of"] == days[-10]
    assert "history" not in env_json["data"]
    assert all("sparkline" not in r for r in env_json["data"]["divergence_ratios"])
    assert breadth.SURVIVOR_BIAS_WARNING in env_json["warnings"]

    rc_md = cli_main(["snapshot", "breadth", "--format", "md", "--db", str(db_file)], now=NOW)
    assert rc_md == 0
    out_md = capsys.readouterr().out
    assert "市场广度与结构快照" in out_md
    assert "SOXX ÷ SPY" in out_md
    assert "幸存者偏差" in out_md

    # Invalid CLI --as-of returns semantic validation exit 10 cleanly.
    assert (
        cli_main(["snapshot", "breadth", "--as-of", "2026/11/05", "--db", str(db_file)], now=NOW)
        == 10
    )
    assert json.loads(capsys.readouterr().err)["schema_version"] == "tb.error/1"
    assert hashlib.sha256(db_file.read_bytes()).hexdigest() == before_sha


def test_holdings_cli_exports_public_etf_weights_readonly_and_rejects_unknown(tmp_path, capsys):
    db_file = tmp_path / "holdings.sqlite"
    conn = connect(db_file)
    try:
        stamp = NOW.isoformat(timespec="seconds")
        store.replace_holdings(
            conn,
            "ETF_BROAD",
            [
                fmp.Holding("STKA", "Synth Alpha", 22.5, "2026-11-05"),
                fmp.Holding("STKB", "Synth Beta", 12.5, "2026-11-05"),
                fmp.Holding("STKC", "Synth Gamma", 10.0, "2026-11-05"),
            ],
            stamp,
        )
        store.replace_holdings(
            conn,
            "ETF_FULL",
            [
                fmp.Holding("STKD", "Synth Delta", 60.0, "2026-11-01"),
                fmp.Holding("STKE", "Synth Epsilon", 40.0, "2026-11-01"),
            ],
            stamp,
        )
        conn.commit()
    finally:
        conn.close()

    before_sha = hashlib.sha256(db_file.read_bytes()).hexdigest()

    # 1. Filtered JSON export
    rc_one = cli_main(
        ["snapshot", "holdings", "--etf", "etf_broad", "--format", "json", "--db", str(db_file)],
        now=NOW,
    )
    assert rc_one == 0
    env_one = json.loads(capsys.readouterr().out)
    assert env_one["command"] == "snapshot holdings"
    assert env_one["as_of"] == "2026-11-05"
    assert env_one["data"]["contains_personal_weights"] is False
    assert env_one["data"]["etf_count"] == 1
    entry = env_one["data"]["etfs"][0]
    assert entry["etf"] == "ETF_BROAD"
    assert entry["weight_sum_pct"] == 45.0
    assert entry["is_top_holdings_snapshot"] is True
    assert [h["asset"] for h in entry["holdings"]] == ["STKA", "STKB", "STKC"]
    assert any("ETF_BROAD" in w for w in env_one["warnings"])

    # 2. Markdown export across all stored public ETFs
    rc_all = cli_main(["snapshot", "holdings", "--format", "md", "--db", str(db_file)], now=NOW)
    assert rc_all == 0
    md_out = capsys.readouterr().out
    assert "公开 ETF 成分权重只读导出" in md_out
    assert "包含个人持仓权重：否" in md_out
    assert "ETF_BROAD" in md_out and "ETF_FULL" in md_out

    # 3. Unknown ETF fails cleanly with semantic not-found exit code 11
    rc_bad = cli_main(
        ["snapshot", "holdings", "--etf", "UNKNOWN_ETF", "--db", str(db_file)],
        now=NOW,
    )
    assert rc_bad == 11
    err_bad = json.loads(capsys.readouterr().err)
    assert err_bad["schema_version"] == "tb.error/1"
    assert "UNKNOWN_ETF" in err_bad["error"]["message"]

    assert hashlib.sha256(db_file.read_bytes()).hexdigest() == before_sha


def test_breadth_morning_fallback_uses_prior_passing_session_and_explicit_as_of_stays_blocked(
    tmp_path, monkeypatch, capsys
):
    constituents = _synthetic_constituents(20)
    monkeypatch.setattr(breadth_screen_mod, "_spx_constituents", lambda: tuple(constituents))
    db_file = tmp_path / "breadth_morning.sqlite"
    days = _seed_breadth_db(db_file, constituents)

    # Simulate 07:00-13:15 CST morning window: SPY is at days[-1], while 18/20 constituents are
    # still at days[-2] (10% coverage on days[-1], 100% coverage on days[-2]).
    conn = connect(db_file)
    try:
        for sym in constituents[2:]:
            conn.execute("DELETE FROM daily_bars WHERE symbol = ? AND date = ?", (sym, days[-1]))
        conn.commit()
    finally:
        conn.close()

    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    with TestClient(app) as client:
        resp_default = client.get("/api/screens/breadth")
        resp_explicit = client.get("/api/screens/breadth", params={"as_of": days[-1]})
    assert resp_default.status_code == 200 and resp_explicit.status_code == 200

    body_default = resp_default.json()
    assert body_default["as_of"] == days[-1]
    assert body_default["internal"]["as_of"] == days[-2]
    assert body_default["internal"]["coverage"]["gate_passed"] is True
    assert body_default["internal"]["coverage"]["coverage_pct"] == 100.0
    assert body_default["internal"]["above_ema20_pct"] is not None

    # CLI Markdown & JSON warnings also honestly disclose prior internal.as_of.
    rc_md = cli_main(["snapshot", "breadth", "--format", "md", "--db", str(db_file)], now=NOW)
    assert rc_md == 0
    md_out = capsys.readouterr().out
    assert f"内部广度截至 {days[-2]}" in md_out
    assert f"回溯至最近达标日 {days[-2]}" in md_out

    # Explicit `?as_of=` MUST NOT fall back: stays strictly blocked on days[-1].
    body_explicit = resp_explicit.json()
    assert body_explicit["as_of"] == days[-1]
    assert body_explicit["internal"]["as_of"] == days[-1]
    assert body_explicit["internal"]["coverage"]["gate_passed"] is False
    assert body_explicit["internal"]["coverage"]["coverage_pct"] == 10.0
    assert body_explicit["internal"]["above_ema20_pct"] is None

    # When > 5 consecutive recent sessions all fail coverage, default endpoint MUST still block.
    conn2 = connect(db_file)
    try:
        for sym in constituents[2:]:
            for d in days[-6:]:
                conn2.execute("DELETE FROM daily_bars WHERE symbol = ? AND date = ?", (sym, d))
        store.bump_generation(conn2)
        conn2.commit()
    finally:
        conn2.close()
    with TestClient(app) as client:
        resp_stale = client.get("/api/screens/breadth")
    assert resp_stale.status_code == 200
    assert resp_stale.json()["internal"]["coverage"]["gate_passed"] is False
    assert resp_stale.json()["internal"]["above_ema20_pct"] is None
