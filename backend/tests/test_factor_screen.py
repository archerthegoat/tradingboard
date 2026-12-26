"""Tests for Stage-0 causal factor AST, screener, and `/api/math/factor-screen` OOS seal."""

from __future__ import annotations

import ast
import math
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.data import store
from app.db import connect
from app.domain import factor_screen as fs
from app.domain import verify_core
from app.domain.bars import Bar
from app.main import app
from app.screens import memo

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


def _make_synthetic_panel(
    *,
    n_sessions: int = 320,
    n_assets: int = 6,
    end_before_oos: bool = True,
    extra_oos_sessions: int = 0,
    seed: int = 42,
) -> tuple[list[str], list[str], np.ndarray, dict[str, np.ndarray]]:
    rng = np.random.default_rng(seed)
    symbols = ["SPY", "QQQ", "IWM", "TLT", "GLD", "DBC"][:n_assets]
    if end_before_oos:
        start = date(2021, 1, 4)
        dates = _make_biz_dates(start, n_sessions)
    else:
        dates = _make_biz_dates(date(2021, 1, 4), n_sessions)
    if extra_oos_sessions > 0:
        oos_dates = _make_biz_dates(date(2022, 12, 1), extra_oos_sessions)
        dates = dates + oos_dates
    else:
        pass
    total_t = len(dates)
    rets = rng.normal(0.0004, 0.012, size=(total_t, n_assets))
    # Inject modest persistent trend drift so momentum signals carry realistic autocorrelation & IC.
    drifts = np.linspace(-0.0005, 0.0012, n_assets)
    for j in range(n_assets):
        rets[:, j] += drifts[j]
    # Add mild autocorrelation to first 220 rows to test smooth factor metrics.
    for t in range(1, min(total_t, n_sessions)):
        rets[t] = 0.20 * rets[t - 1] + 0.80 * rets[t]
    bench = {
        sym: rets[:, idx].copy()
        for idx, sym in enumerate(symbols)
        if sym in {"SPY", "QQQ", "IWM", "TLT"}
    }
    return dates, symbols, rets, bench


def test_ast_parser_closed_ops_safety_depth_and_node_limits():
    parsed = fs.parse_factor_expression("clip(cs_rank(ts_zscore(roc(21), 63)), 0.0, 1.0)")
    assert parsed.depth == 4
    assert parsed.node_count == 4

    parsed_rs = fs.parse_factor_expression("rs(63, SPY) - rs(21, 'QQQ')")
    assert parsed_rs.referenced_benchmarks == ("SPY", "QQQ")
    assert parsed_rs.depth == 2
    assert parsed_rs.node_count == 3

    for bad_expr in (
        "",
        "__import__('os').system('echo hi')",
        "eval('1+1')",
        "exec('x=1')",
        "open('/etc/passwd')",
        "roc(21).__class__",
        "roc(21)[0]",
        "lambda x: x",
        "roc(window=21)",
        "unknown_op(21)",
        "roc(0)",
        "ema(1)",
        "ema(505)",
        "clip(roc(21), 2.0, 1.0)",
        "rs(21, 'bad symbol!')",
        # Depth > 4
        "cs_rank(clip(ts_zscore(roc(21) / vol(21), 63), -2, 2))",
        # Nodes > 12
        " + ".join(["roc(5)"] * 7),
        # Power operator disallowed
        "roc(21) ** 2",
        # Unknown bare variable
        "close",
    ):
        with pytest.raises(fs.FactorExpressionError):
            fs.parse_factor_expression(bad_expr)


def test_evaluate_factor_expression_causality_and_nan_fail_closed():
    rng = np.random.default_rng(7)
    t_len = 160
    prices = 100.0 * np.exp(np.cumsum(rng.normal(0.0005, 0.01, size=(t_len, 4)), axis=0))
    prices_mut = prices.copy()
    prices_mut[110:] = prices_mut[110:] * 100.0 + 9999.0
    syms = ["SPY", "QQQ", "IWM", "TLT"]

    for expr in (
        "roc(21)",
        "ema(16) - ema(64)",
        "sma(20) / ema(50) - 1",
        "vol(20)",
        "dd(60)",
        "rs(21, SPY)",
        "ts_zscore(roc(21), 40)",
        "cs_rank(roc(21) / vol(20))",
        "clip(ts_zscore(dd(20), 40), -2, 2)",
    ):
        base = fs.evaluate_factor_expression(expr, prices, symbols=syms)
        mut = fs.evaluate_factor_expression(expr, prices_mut, symbols=syms)
        assert base.shape == (t_len, 4)
        np.testing.assert_allclose(base[:110], mut[:110], rtol=0.0, atol=0.0, equal_nan=True)

    # Strict NaN propagation (never zero-fill) and safe div-by-zero -> NaN.
    prices_nan = prices.copy()
    prices_nan[50, 1] = np.nan
    roc_out = fs.evaluate_factor_expression("roc(5)", prices_nan, symbols=syms)
    assert math.isnan(roc_out[50, 1])
    assert math.isnan(roc_out[55, 1])
    assert np.isfinite(roc_out[55, 0])

    div_zero = fs.evaluate_factor_expression("roc(5) / (roc(5) - roc(5))", prices, symbols=syms)
    assert np.all(np.isnan(div_zero))

    cs_nan = fs.evaluate_factor_expression("cs_rank(roc(5))", prices_nan, symbols=syms)
    assert math.isnan(cs_nan[50, 1])
    assert np.all(np.isfinite(cs_nan[50, [0, 2, 3]]))


def test_screen_factor_panel_oos_truncation_invariance_and_leak_rejection():
    dates_dev, syms, rets_dev, bench_dev = _make_synthetic_panel(
        n_sessions=360, end_before_oos=True, extra_oos_sessions=0, seed=11
    )
    # Keep only dates strictly < FINAL_OOS_START for the clean baseline.
    dev_mask = [i for i, d in enumerate(dates_dev) if d < verify_core.FINAL_OOS_START]
    dates_clean = [dates_dev[i] for i in dev_mask]
    rets_clean = rets_dev[dev_mask]
    bench_clean = {k: v[dev_mask] for k, v in bench_dev.items()}

    # Append massive OOS shocks strictly >= 2022-12-01.
    oos_dates = _make_biz_dates(date(2022, 12, 1), 80)
    oos_rets = np.full((80, len(syms)), 0.15)
    oos_rets[:, 0] = -0.35
    dates_with_oos = dates_clean + oos_dates
    rets_with_oos = np.vstack([rets_clean, oos_rets])
    bench_with_oos = {
        k: np.concatenate([v, oos_rets[:, syms.index(k)]]) for k, v in bench_clean.items()
    }

    r_clean = fs.screen_factor_panel(
        "ts_zscore(roc(21), 63)",
        dates_clean,
        syms,
        rets_clean,
        benchmark_returns=bench_clean,
        embargo_sessions=21,
    )
    r_oos = fs.screen_factor_panel(
        "ts_zscore(roc(21), 63)",
        dates_with_oos,
        syms,
        rets_with_oos,
        benchmark_returns=bench_with_oos,
        embargo_sessions=21,
    )

    assert r_clean.valid is True
    assert r_oos.valid is True
    assert r_clean.end_date is not None and r_clean.end_date < verify_core.FINAL_OOS_START
    assert r_oos.end_date == r_clean.end_date
    assert r_oos.n_sessions_used == r_clean.n_sessions_used
    assert r_oos.rank_ic_mean == r_clean.rank_ic_mean
    assert r_oos.rank_ic_ir == r_clean.rank_ic_ir
    assert r_oos.ts_ic_mean == r_clean.ts_ic_mean
    assert r_oos.lag1_autocorr == r_clean.lag1_autocorr
    assert r_oos.hac_alpha_t_stat == r_clean.hac_alpha_t_stat

    # Verify >= 21 session embargo gap strictly respected even if caller passes embargo < 21.
    r_emb = fs.screen_factor_panel(
        "roc(21)", dates_clean, syms, rets_clean, benchmark_returns=bench_clean, embargo_sessions=5
    )
    assert r_emb.embargo_sessions == 21
    assert r_emb.n_sessions_used == len(dates_clean) - 21

    # Explicitly asking for max_date_exclusive > FINAL_OOS_START MUST fail closed.
    with pytest.raises(ValueError, match="OOS_SEAL_VIOLATION"):
        fs.screen_factor_panel(
            "roc(21)",
            dates_with_oos,
            syms,
            rets_with_oos,
            max_date_exclusive="2023-06-01",
        )


def test_screen_factor_panel_registry_orthogonality_dedup():
    dates, syms, rets, bench = _make_synthetic_panel(n_sessions=360, seed=21)
    dev_mask = [i for i, d in enumerate(dates) if d < verify_core.FINAL_OOS_START]
    dates = [dates[i] for i in dev_mask]
    rets = rets[dev_mask]
    bench = {k: v[dev_mask] for k, v in bench.items()}

    base = fs.screen_factor_panel("roc(21)", dates, syms, rets, benchmark_returns=bench)
    assert base.valid is True

    # Empty registry -> max_corr_registry MUST be None (never 0.0), orthogonality_ok is True.
    assert base.max_corr_registry is None
    assert base.checks["orthogonality_ok"] is True
    assert base.selected_horizon in (5, 21)
    assert base.n_horizons_tested == 2
    assert base.eval_track == "cross_sectional"
    base_dict = base.to_dict()
    assert base_dict["max_corr_registry"] is None
    assert base_dict["selected_horizon"] == base.selected_horizon
    assert base_dict["n_horizons_tested"] == 2
    assert base_dict["eval_track"] == "cross_sectional"
    assert "ts_ic_hac_t_stat" in base_dict
    assert "mimic_turnover_ann" in base_dict
    assert "hac_alpha_net_t_stat" in base_dict

    # Identical mimicking returns -> max_corr_registry == 1.0 -> orthogonality_ok is False!
    dup = fs.screen_factor_panel(
        "roc(21)",
        dates,
        syms,
        rets,
        benchmark_returns=bench,
        registry_returns={"existing_f1": base.mimic_returns},
    )
    assert dup.valid is True
    assert dup.max_corr_registry is not None and dup.max_corr_registry >= 0.99
    assert dup.checks["orthogonality_ok"] is False
    assert "orthogonality_ok" in dup.failed_reasons
    assert dup.passed is False


def test_screen_factor_panel_coherent_horizon_gating_no_cross_stitch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dates, syms, rets, bench = _make_synthetic_panel(n_sessions=260, seed=31)
    dev_mask = [i for i, d in enumerate(dates) if d < verify_core.FINAL_OOS_START]
    dates = [dates[i] for i in dev_mask]
    rets = rets[dev_mask]
    bench = {k: v[dev_mask] for k, v in bench.items()}

    # Horizon 5 passes ic_mag (0.05) but fails rank_ic_ir (0.20).
    # Horizon 21 fails ic_mag (0.01) but passes rank_ic_ir (0.80).
    # Coherent per-horizon gating MUST select h=21 (highest IR) and fail ic_mag_ok!
    # Also ts_ic_mean=0.10 MUST NOT bypass cross_sectional ic_mag_ok.
    fake_by_h = {
        5: fs.HorizonStats(
            horizon=5,
            rank_ic_mean=0.05,
            rank_ic_std=0.10,
            rank_ic_ir=0.20,
            rank_ic_n_dates=100,
            ts_ic_mean=0.10,
            ts_ic_n_assets=4,
            ts_ic_hac_t_stat=2.5,
        ),
        21: fs.HorizonStats(
            horizon=21,
            rank_ic_mean=0.01,
            rank_ic_std=0.05,
            rank_ic_ir=0.80,
            rank_ic_n_dates=100,
            ts_ic_mean=0.10,
            ts_ic_n_assets=4,
            ts_ic_hac_t_stat=2.5,
        ),
    }

    def _stub_h(_sig: np.ndarray, _rets: np.ndarray, h: int) -> fs.HorizonStats:
        if h in fake_by_h:
            return fake_by_h[h]
        else:
            return fs.HorizonStats(
                horizon=h,
                rank_ic_mean=0.005,
                rank_ic_std=0.05,
                rank_ic_ir=0.1,
                rank_ic_n_dates=100,
                ts_ic_mean=0.0,
                ts_ic_n_assets=4,
                ts_ic_hac_t_stat=0.0,
            )

    monkeypatch.setattr(fs, "_compute_horizon_stats", _stub_h)
    res_cs = fs.screen_factor_panel(
        "roc(21)", dates, syms, rets, benchmark_returns=bench, track="cross_sectional"
    )
    assert res_cs.selected_horizon == 21
    assert res_cs.n_horizons_tested == 2
    assert res_cs.checks["rank_ic_ir_ok"] is True
    assert res_cs.checks["ic_mag_ok"] is False

    # When horizon 5 passes BOTH ic_mag and rank_ic_ir, prefer horizon 5 even if h=21 has higher IR.
    fake_by_h[5] = fs.HorizonStats(
        horizon=5,
        rank_ic_mean=0.04,
        rank_ic_std=0.05,
        rank_ic_ir=0.55,
        rank_ic_n_dates=100,
        ts_ic_mean=0.0,
        ts_ic_n_assets=4,
        ts_ic_hac_t_stat=0.0,
    )
    res_both = fs.screen_factor_panel(
        "roc(21)", dates, syms, rets, benchmark_returns=bench, track="cross_sectional"
    )
    assert res_both.selected_horizon == 5
    assert res_both.checks["ic_mag_ok"] is True
    assert res_both.checks["rank_ic_ir_ok"] is True


def test_screen_factor_panel_time_series_track_hac_and_cost_mimic() -> None:
    rng = np.random.default_rng(123)
    dates = _make_biz_dates(date(2020, 1, 2), 450)
    dates = [d for d in dates if d < verify_core.FINAL_OOS_START]
    syms = ["SPY", "QQQ", "IWM", "TLT"]
    t_len = len(dates)
    rets = np.zeros((t_len, len(syms)), dtype=np.float64)
    # Build strongly autocorrelated trend regimes so time-series ROC(21) predicts forward returns.
    for j in range(len(syms)):
        drift = 0.002 if j % 2 == 0 else -0.0005
        regime = 1.0
        for t in range(t_len):
            if t % 90 == 0 and t > 0:
                regime = -regime
            else:
                pass
            rets[t, j] = regime * drift + float(rng.normal(0.0, 0.006))
    bench = {s: rets[:, idx].copy() for idx, s in enumerate(syms)}

    res_ts = fs.screen_factor_panel(
        "roc(21)", dates, syms, rets, benchmark_returns=bench, track="time_series"
    )
    assert res_ts.valid is True
    assert res_ts.eval_track == "time_series"
    assert res_ts.ts_ic_hac_t_stat is not None and math.isfinite(res_ts.ts_ic_hac_t_stat)
    assert res_ts.mimic_turnover_ann is not None and res_ts.mimic_turnover_ann > 0.0
    assert res_ts.hac_alpha_net_t_stat is not None and res_ts.hac_alpha_t_stat is not None
    assert res_ts.hac_alpha_net_t_stat <= res_ts.hac_alpha_t_stat + 1e-6
    assert res_ts.checks["rank_ic_ir_ok"] is (res_ts.ts_ic_hac_t_stat > 1.5)

    # Pure positive identical-column signal: CS demeaned mimic is all NaN, TS non-demeaned works!
    same_rets = np.repeat(np.full((t_len, 1), 0.002), 3, axis=1) + rng.normal(
        0.0, 0.001, size=(t_len, 3)
    )
    sig_const = np.full((t_len, 3), 0.05, dtype=np.float64)
    m_cs, _, _ = fs._compute_mimic_portfolio(sig_const, same_rets, track="cross_sectional")
    m_ts, m_ts_net, turn_ts = fs._compute_mimic_portfolio(sig_const, same_rets, track="time_series")
    assert np.all(np.isnan(m_cs))
    assert np.sum(np.isfinite(m_ts)) == t_len - 1
    assert turn_ts is not None and turn_ts > 0.0
    assert np.all(m_ts_net[1:] <= m_ts[1:])

    # Invalid track fails closed.
    bad_track = fs.screen_factor_panel(
        "roc(21)",
        dates,
        syms,
        rets,
        track="bogus",  # type: ignore[arg-type]
    )
    assert bad_track.valid is False and bad_track.missing_reason == "invalid_track"


def test_api_factor_screen_agent_oos_seal_and_ast_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    db_path = tmp_path / "factor-screen-api.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))
    monkeypatch.setenv("TB_AGENT_TOKEN", "agent-test-tok")
    monkeypatch.setenv("TB_HUMAN_TOKEN", "human-test-tok")
    memo.clear()

    dates_dev = _make_biz_dates(date(2020, 1, 2), 450)
    dates_dev = [d for d in dates_dev if d < verify_core.FINAL_OOS_START]
    dates_oos = _make_biz_dates(date(2022, 12, 1), 60)
    all_dates = dates_dev + dates_oos

    rng = np.random.default_rng(99)
    syms = ["SPY", "QQQ", "IWM", "TLT", "GLD"]
    conn = connect(db_path)
    try:
        for idx, sym in enumerate(syms):
            store.upsert_instrument(conn, sym, "etf", None)
            r_dev = rng.normal(0.0003 + 0.0002 * idx, 0.01, size=len(dates_dev))
            # Extreme OOS returns that would change results massively if ever read.
            r_oos = np.full(len(dates_oos), 0.25 if idx == 0 else -0.15)
            closes = 100.0 * np.cumprod(1.0 + np.concatenate([r_dev, r_oos]))
            bars = [
                Bar(d, float(c), float(c * 1.01), float(c * 0.99), float(c), 1_000_000.0)
                for d, c in zip(all_dates, closes, strict=True)
            ]
            store.upsert_bars(conn, sym, bars, "synthetic", "2026-12-01T00:00:00+00:00")
        conn.commit()
    finally:
        conn.close()

    with TestClient(app) as client:
        # Agent token requesting as_of inside OOS -> strictly sealed < 2022-12-01.
        res = client.post(
            "/api/math/factor-screen",
            headers={"Authorization": "Bearer agent-test-tok", "X-TB-Actor": "agent"},
            json={
                "expression": "ts_zscore(roc(21), 63)",
                "name": "Mom Z",
                "symbols": syms,
                "as_of": "2026-06-01",
                "embargo_sessions": 21,
                "include_mimic_returns": True,
            },
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["schema_version"] == "tb.math.factor_screen/1"
        assert body["oos_accessed"] is False
        assert body["dev_cutoff"] == "2022-12-01"
        assert body["as_of"] is not None and body["as_of"] < "2022-12-01"
        assert body["result"]["valid"] is True
        assert body["result"]["end_date"] < "2022-12-01"
        assert all(d < "2022-12-01" for d in body["result"]["mimic_dates"])

        # Direct returns_2d spanning OOS also physically truncated.
        res_raw = client.post(
            "/api/math/factor-screen",
            headers={"X-TB-Actor": "agent"},
            json={
                "expression": "roc(21)",
                "symbols": syms[:4],
                "dates": all_dates,
                "returns_2d": [[0.001 * (j + 1) for j in range(4)] for _ in all_dates],
            },
        )
        assert res_raw.status_code == 200, res_raw.text
        raw_body = res_raw.json()
        assert raw_body["oos_accessed"] is False
        assert raw_body["as_of"] < "2022-12-01"

        # Invalid expression rejected 422 fail-closed.
        res_bad = client.post(
            "/api/math/factor-screen",
            headers={"Authorization": "Bearer agent-test-tok"},
            json={"expression": "eval('1+1')", "symbols": syms},
        )
        assert res_bad.status_code == 422

        # Ragged returns_2d rejected 422 (never HTTP 500).
        res_ragged = client.post(
            "/api/math/factor-screen",
            headers={"Authorization": "Bearer agent-test-tok"},
            json={
                "expression": "roc(21)",
                "symbols": syms[:3],
                "dates": all_dates[:5],
                "returns_2d": [[0.001, 0.002, 0.003], [0.001, 0.002], *([[0.0, 0.0, 0.0]] * 3)],
            },
        )
        assert res_ragged.status_code == 422

        # Non-ISO or unsorted dates rejected 422.
        res_bad_date = client.post(
            "/api/math/factor-screen",
            headers={"Authorization": "Bearer agent-test-tok"},
            json={
                "expression": "roc(21)",
                "symbols": syms[:3],
                "dates": ["01-01-2025", "2020-01-02", "2020-01-03"],
                "returns_2d": [[0.0, 0.0, 0.0]] * 3,
            },
        )
        assert res_bad_date.status_code == 422
        res_unsorted = client.post(
            "/api/math/factor-screen",
            headers={"Authorization": "Bearer agent-test-tok"},
            json={
                "expression": "roc(21)",
                "symbols": syms[:3],
                "dates": ["2020-01-03", "2020-01-02", "2020-01-04"],
                "returns_2d": [[0.0, 0.0, 0.0]] * 3,
            },
        )
        assert res_unsorted.status_code == 422

        # Leading None in benchmark return must not poison subsequent price index.
        idx_arr = fs._returns_to_price_index_1d(
            np.asarray([np.nan, np.nan, 0.01, 0.02, -0.01], dtype=np.float64)
        )
        assert np.isnan(idx_arr[0]) and np.isnan(idx_arr[1])
        assert np.isfinite(idx_arr[2]) and np.isfinite(idx_arr[3]) and np.isfinite(idx_arr[4])
        assert math.isclose(float(idx_arr[2]), 101.0, rel_tol=0.0, abs_tol=1e-12)
        assert math.isclose(float(idx_arr[3]), 101.0 * 1.02, rel_tol=0.0, abs_tol=1e-12)
        # Mid-series NaN after started=True still latches broken=True fail-closed.
        idx_broken = fs._returns_to_price_index_1d(
            np.asarray([np.nan, 0.01, np.nan, 0.02], dtype=np.float64)
        )
        assert np.isnan(idx_broken[0]) and np.isfinite(idx_broken[1])
        assert np.isnan(idx_broken[2]) and np.isnan(idx_broken[3])

        # Direct domain call also fails closed on non-ISO / unsorted dates.
        bad_dom = fs.screen_factor_panel(
            "roc(21)",
            ["01-01-2025", "2020-01-02"],
            ["SPY", "QQQ", "IWM"],
            np.zeros((2, 3)),
        )
        assert bad_dom.valid is False and "invalid_dates" in bad_dom.failed_reasons
        unsorted_dom = fs.screen_factor_panel(
            "roc(21)",
            ["2020-01-03", "2020-01-02"],
            ["SPY", "QQQ", "IWM"],
            np.zeros((2, 3)),
        )
        assert unsorted_dom.valid is False and "unsorted_dates" in unsorted_dom.failed_reasons

    memo.clear()

    # Verify BARE_IF_LIMIT = 0 on new domain module and this test file.
    for py_path in (
        REPO_ROOT / "backend" / "app" / "domain" / "factor_screen.py",
        Path(__file__).resolve(),
    ):
        tree = ast.parse(py_path.read_text(encoding="utf-8"))
        bare_ifs = [
            node.lineno for node in ast.walk(tree) if isinstance(node, ast.If) and not node.orelse
        ]
        assert bare_ifs == [], f"Bare if found in {py_path} at lines {bare_ifs}"
