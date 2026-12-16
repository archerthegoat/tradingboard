#!/usr/bin/env python3
"""Reproducible Dev-only empirical benchmark runner for `examples/strategies/*.json`.

Hard safety & honesty invariants:
- Strictly Dev-only (`< FINAL_OOS_START = 2022-12-01`); NEVER touches or leaks OOS dates.
- Strictly read-only when given `--db` (`readonly=True` / `PRAGMA query_only = ON`);
  NEVER mutates any SQLite database or template JSON file.
- Reports missing dividends (`total_return` fail-closed) and missing symbols honestly; optional
  `--price-only-fallback` runs an explicitly labeled in-memory `price_return_only` diagnostic pass
  for templates whose price bars exist locally.
- Uses Wave 3 `strategy_fast.fast_validate_strategy` (`strategy-proto-v1.3`) and records exact
  Stage-1 descriptive & full Dev `explore` wall-clock timings.
- `BARE_IF_LIMIT = 0`.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import random
import sqlite3
import sys
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
else:
    pass

from app import db as tb_db  # noqa: E402
from app.domain import strategy_engine as eng  # noqa: E402
from app.domain import strategy_fast as sfast  # noqa: E402
from app.domain import strategy_spec as sp  # noqa: E402
from app.domain import total_return as tr  # noqa: E402
from app.domain import verify_core  # noqa: E402
from app.domain.bars import Bar  # noqa: E402
from app.screens import _strategies_bundle as strat_bundle  # noqa: E402

STRATEGIES_DIR = Path(__file__).resolve().parent
SYNTHETIC_SEED = 20261216

ALL_BENCHMARK_SYMBOLS: tuple[str, ...] = (
    "SPY",
    "QQQ",
    "IWM",
    "EFA",
    "DBC",
    "GLD",
    "IEF",
    "TLT",
    "SHY",
    "XLB",
    "XLE",
    "XLF",
    "XLI",
    "XLK",
    "XLP",
    "XLU",
    "XLV",
    "XLY",
)


# ---------------------------------------------------------------------------
# Deterministic 15-Year Multi-Regime Synthetic Market Fixture (Dev-Only)
# ---------------------------------------------------------------------------


def _weekday_calendar(start: date, end_inclusive: date) -> list[str]:
    days: list[str] = []
    cur = start
    while cur <= end_inclusive:
        if cur.weekday() < 5:
            days.append(cur.isoformat())
        else:
            pass
        cur += timedelta(days=1)
    return days


def _regime_profile(day_iso: str) -> tuple[float, float, float, float, float, float]:
    """Return `(eq_drift, eq_vol, bond_drift, cmdty_drift, vix_target, baa10y_target)`."""
    if "2007-10-09" <= day_iso <= "2009-03-09":
        # GFC-like bear crash: sharp equity drawdown, flight-to-safety bonds, high VIX/credit.
        return (-0.0018, 0.024, 0.00045, -0.0005, 42.0, 4.6)
    elif "2011-04-29" <= day_iso <= "2011-10-03":
        # Euro-debt shock: moderate correction + vol spike.
        return (-0.0011, 0.018, 0.00055, 0.0001, 31.0, 3.1)
    elif "2018-09-20" <= day_iso <= "2018-12-24":
        # QT 2018Q4 selloff.
        return (-0.0017, 0.016, 0.00020, -0.0006, 26.0, 2.4)
    elif "2020-02-19" <= day_iso <= "2020-04-30":
        # COVID-like liquidity shock.
        return (-0.0038, 0.032, 0.00070, -0.0008, 48.0, 3.9)
    elif "2020-05-01" <= day_iso <= "2021-12-31":
        # Post-shock recovery & trend bull.
        return (0.00085, 0.010, -0.00005, 0.00045, 19.0, 2.0)
    elif "2022-01-03" <= day_iso <= "2022-10-12":
        # 2022-like rate-shock: equities & long bonds fall together, commodities rally.
        return (-0.00095, 0.016, -0.00075, 0.00075, 29.0, 2.65)
    else:
        # Normal bull/expansion regime.
        return (0.00042, 0.0085, 0.00012, 0.00008, 15.0, 1.95)


def build_synthetic_15y_bundle(
    *,
    start_day: str = "2007-01-02",
    end_day: str = "2022-11-30",
    seed: int = SYNTHETIC_SEED,
) -> tuple[eng.MarketDataBundle, list[tuple[str, float]]]:
    """Build a deterministic 15Y multi-regime Dev-only `MarketDataBundle` (zero OOS)."""
    rng = random.Random(seed)
    dates = _weekday_calendar(date.fromisoformat(start_day), date.fromisoformat(end_day))
    n = len(dates)

    # Asset exposures: (eq_beta, bond_beta, cmdty_beta, alpha_daily, idio_vol, annual_div_yield).
    asset_params: dict[str, tuple[float, float, float, float, float, float]] = {
        "SPY": (1.00, 0.00, 0.00, 0.00003, 0.0015, 0.018),
        "QQQ": (1.18, 0.05, -0.05, 0.00012, 0.0045, 0.007),
        "IWM": (1.15, -0.05, 0.05, -0.00002, 0.0055, 0.013),
        "EFA": (0.88, 0.00, 0.12, -0.00008, 0.0045, 0.028),
        "DBC": (0.20, -0.25, 1.00, 0.00002, 0.0085, 0.005),
        "GLD": (-0.05, 0.30, 0.55, 0.00014, 0.0070, 0.000),
        "IEF": (-0.15, 0.70, -0.10, 0.00005, 0.0028, 0.022),
        "TLT": (-0.28, 1.35, -0.18, 0.00006, 0.0060, 0.027),
        "SHY": (-0.02, 0.14, 0.00, 0.00005, 0.0006, 0.016),
        "XLB": (0.98, -0.05, 0.35, 0.00001, 0.0050, 0.020),
        "XLE": (0.85, -0.15, 0.75, 0.00000, 0.0075, 0.030),
        "XLF": (1.12, -0.12, 0.05, -0.00003, 0.0065, 0.020),
        "XLI": (1.05, -0.05, 0.12, 0.00004, 0.0048, 0.019),
        "XLK": (1.15, 0.04, -0.06, 0.00015, 0.0052, 0.011),
        "XLP": (0.62, 0.18, 0.00, 0.00006, 0.0038, 0.026),
        "XLU": (0.52, 0.38, -0.05, 0.00004, 0.0048, 0.034),
        "XLV": (0.78, 0.10, -0.04, 0.00010, 0.0045, 0.016),
        "XLY": (1.10, 0.00, -0.04, 0.00008, 0.0052, 0.012),
    }

    prices: dict[str, float] = {sym: 100.0 for sym in ALL_BENCHMARK_SYMBOLS}
    bars_by_symbol: dict[str, list[Bar]] = {sym: [] for sym in ALL_BENCHMARK_SYMBOLS}
    dividends_by_symbol: dict[str, dict[str, float]] = {sym: {} for sym in ALL_BENCHMARK_SYMBOLS}
    vix_series: list[tuple[str, float]] = []
    baa10y_series: list[tuple[str, float]] = []
    us3m_fixings: list[tuple[str, float]] = []

    vix_cur = 15.0
    baa_cur = 1.95
    eq_mom = 0.0
    bond_mom = 0.0
    cmdty_mom = 0.0

    for idx, d_iso in enumerate(dates):
        eq_mu, eq_sig, bond_mu, cmdty_mu, vix_tgt, baa_tgt = _regime_profile(d_iso)
        # Autocorrelated factor innovations create realistic multi-month trends + crisis spikes.
        z_eq = rng.gauss(0.0, 1.0)
        z_bond = rng.gauss(0.0, 1.0)
        z_cmdty = rng.gauss(0.0, 1.0)
        eq_mom = 0.90 * eq_mom + 0.10 * (eq_mu + 0.35 * eq_sig * z_eq)
        bond_mom = 0.90 * bond_mom + 0.10 * (bond_mu + 0.0022 * z_bond)
        cmdty_mom = 0.90 * cmdty_mom + 0.10 * (cmdty_mu + 0.0040 * z_cmdty)

        f_eq = eq_mu + 0.45 * eq_mom + eq_sig * z_eq
        f_bond = bond_mu + 0.45 * bond_mom + 0.0045 * z_bond
        f_cmdty = cmdty_mu + 0.45 * cmdty_mom + 0.0085 * z_cmdty

        vix_step = 0.92 * vix_cur + 0.08 * vix_tgt - 35.0 * min(0.0, f_eq) + rng.gauss(0.0, 0.7)
        vix_cur = max(9.5, min(80.0, vix_step))
        baa_cur = max(1.2, min(6.5, 0.95 * baa_cur + 0.05 * baa_tgt + rng.gauss(0.0, 0.03)))
        year = int(d_iso[:4])
        if year <= 2008:
            us3m_val = 3.2
        elif year <= 2015:
            us3m_val = 0.15
        elif year <= 2019:
            us3m_val = 1.85
        elif year <= 2021:
            us3m_val = 0.12
        else:
            us3m_val = 2.85

        vix_series.append((d_iso, round(vix_cur, 3)))
        baa10y_series.append((d_iso, round(baa_cur, 3)))
        us3m_fixings.append((d_iso, us3m_val))

        is_quarter_end = idx > 0 and (idx % 63 == 0)
        for sym in ALL_BENCHMARK_SYMBOLS:
            b_eq, b_bd, b_cm, alpha_d, idio_sig, div_y = asset_params[sym]
            # Slow sector rotation oscillation so cross-sectional rotation has genuine dispersion.
            sym_digest = int.from_bytes(hashlib.sha256(sym.encode("ascii")).digest()[:4], "big")
            phase = (sym_digest % 17) * 0.37
            rot_tilt = 0.00018 * math.sin(2.0 * math.pi * idx / 320.0 + phase)
            ret = (
                b_eq * f_eq
                + b_bd * f_bond
                + b_cm * f_cmdty
                + alpha_d
                + rot_tilt
                + rng.gauss(0.0, idio_sig)
            )
            ret = max(-0.22, min(0.22, ret))
            prev_close = prices[sym]
            open_px = max(1.0, prev_close * (1.0 + 0.25 * ret))
            close_px = max(1.0, prev_close * (1.0 + ret))
            if is_quarter_end and div_y > 0.0:
                div_amt = round(close_px * (div_y / 4.0), 4)
                dividends_by_symbol[sym][d_iso] = div_amt
                close_px = max(1.0, close_px - div_amt)
            else:
                pass
            high_px = max(open_px, close_px) * (1.0 + abs(rng.gauss(0.0, 0.004)))
            low_px = max(0.5, min(open_px, close_px) * (1.0 - abs(rng.gauss(0.0, 0.004))))
            bars_by_symbol[sym].append(
                Bar(
                    date=d_iso,
                    open=round(open_px, 4),
                    high=round(high_px, 4),
                    low=round(low_px, 4),
                    close=round(close_px, 4),
                    volume=2_000_000.0,
                )
            )
            prices[sym] = close_px

    cov_window = tr.DividendCoverageWindow(synced_from=dates[0], synced_to=dates[-1])
    bundle = eng.MarketDataBundle(
        bars_by_symbol={sym: tuple(bars) for sym, bars in bars_by_symbol.items()},
        dividends_by_symbol=dividends_by_symbol,
        coverage_by_symbol={sym: cov_window for sym in ALL_BENCHMARK_SYMBOLS},
        us3m_fixings=tuple(us3m_fixings),
        symbol_data_tiers={sym: "tradeable_etf" for sym in ALL_BENCHMARK_SYMBOLS},
        macro_series={
            "VIX": tuple(vix_series),
            "BAA10Y": tuple(baa10y_series),
            "US3M": tuple(us3m_fixings),
        },
        macro_avail_rules={"VIX": "t0", "BAA10Y": "t1", "US3M": "t0"},
        macro_cadences={"VIX": "daily", "BAA10Y": "daily", "US3M": "daily"},
    )
    assert len(dates) == n
    return bundle, vix_series


# ---------------------------------------------------------------------------
# Template Evaluation & DB Coverage Diagnostics
# ---------------------------------------------------------------------------


def _load_template_paths() -> list[Path]:
    return sorted(STRATEGIES_DIR.glob("0[1-6]_*.json"))


def _inspect_db_coverage(conn: sqlite3.Connection) -> dict[str, Any]:
    uv = int(conn.execute("PRAGMA user_version").fetchone()[0])
    div_count = 0
    cov_count = 0
    try:
        div_count = int(conn.execute("SELECT COUNT(*) FROM dividends").fetchone()[0])
        cov_count = int(conn.execute("SELECT COUNT(*) FROM dividend_coverage").fetchone()[0])
    except sqlite3.Error:
        pass
    present_syms: list[str] = []
    missing_syms: list[str] = []
    for sym in ALL_BENCHMARK_SYMBOLS:
        row = conn.execute(
            "SELECT COUNT(*) FROM daily_bars WHERE symbol = ? AND date < ?",
            (sym, verify_core.FINAL_OOS_START),
        ).fetchone()
        if row is not None and int(row[0]) > 0:
            present_syms.append(sym)
        else:
            missing_syms.append(sym)
    return {
        "user_version": uv,
        "dividends_rows": div_count,
        "dividend_coverage_rows": cov_count,
        "present_symbols": present_syms,
        "missing_symbols": missing_syms,
    }


def _evaluate_one(
    raw_spec: dict[str, Any],
    *,
    file_name: str,
    basis_label: str,
    bundle: eng.MarketDataBundle | None,
    vix_series: list[tuple[str, float]] | None,
    conn: sqlite3.Connection | None,
    run_explore: bool,
) -> dict[str, Any]:
    spec = sp.parse_strategy_spec(raw_spec)
    try:
        if conn is not None:
            dev_scored_end, _ = strat_bundle._compute_dev_cutoff_from_bars(
                conn,
                spec,
                as_of=None,
                oos_start=verify_core.FINAL_OOS_START,
            )
            eff_bundle, _, surv = strat_bundle.load_strategy_market_bundle(
                conn,
                spec,
                as_of=None,
                max_bar_date_exclusive=verify_core.FINAL_OOS_START,
                event_cutoff=dev_scored_end,
                require_event_ledger=False,
            )
            eff_vix = strat_bundle._load_dev_vix_series(conn, max_date_inclusive=dev_scored_end)
        else:
            assert bundle is not None
            eff_bundle = bundle
            eff_vix = vix_series
            surv = False

        t0 = time.perf_counter()
        desc_rep = sfast.fast_validate_strategy(
            spec,
            eff_bundle,
            mode="descriptive",
            oos_start=verify_core.FINAL_OOS_START,
            run_nulls=False,
            run_plateau=False,
            survivorship_unverified=surv,
            vix_series=eff_vix,
        )
        s1_ms = (time.perf_counter() - t0) * 1000.0

        explore_ms: float | None = None
        exp_rep: Any = None
        if run_explore:
            t1 = time.perf_counter()
            exp_rep = sfast.fast_validate_strategy(
                spec,
                eff_bundle,
                mode="explore",
                oos_start=verify_core.FINAL_OOS_START,
                run_nulls=True,
                run_plateau=True,
                survivorship_unverified=surv,
                vix_series=eff_vix,
            )
            explore_ms = (time.perf_counter() - t1) * 1000.0
        else:
            pass

        d_dict = desc_rep.to_dict()
        rg = d_dict["reality_gap_dev"]
        comp = rg["compounded"]
        cagr_b = comp["cagr_b"] * 100.0 if comp["cagr_b"] is not None else None
        bench_b_cagr = d_dict["dev_benchmark"].get("cagr_b_stage_b_pct")
        sharpe_b = d_dict["dev_hac_stage_b"].get("sr_ann")
        mdd_frac = d_dict.get("mdd_strat_dev_stage_b_frac")
        mdd_pct = mdd_frac * 100.0 if mdd_frac is not None else None
        e_bar = d_dict["dev_activity"].get("e_bar")
        turn_ann = rg.get("annualized_turnover")

        return {
            "file": file_name,
            "name": spec.name,
            "objective": spec.objective_enum,
            "return_basis": basis_label,
            "ok": True,
            "error": None,
            "protocol_version": desc_rep.protocol_version,
            "dev_span": f"{desc_rep.dev_start}..{desc_rep.dev_end}",
            "n_sessions_dev": desc_rep.n_sessions_dev,
            "cagr_b_pct": round(cagr_b, 2) if cagr_b is not None else None,
            "bench_b_cagr_pct": round(float(bench_b_cagr), 2) if bench_b_cagr is not None else None,
            "hac_sharpe_b": round(float(sharpe_b), 3) if sharpe_b is not None else None,
            "max_dd_b_pct": round(mdd_pct, 2) if mdd_pct is not None else None,
            "active_ratio": round(float(e_bar), 3) if e_bar is not None else None,
            "turnover_ann": round(float(turn_ann), 2) if turn_ann is not None else None,
            "breakeven_pass": bool(desc_rep.breakeven_pass),
            "min_trl_passed": bool(desc_rep.min_trl_passed),
            "regime_collapse": bool(desc_rep.regime_collapse_detected),
            "p_family": round(float(exp_rep.p_family), 5)
            if (exp_rep is not None and exp_rep.p_family is not None)
            else None,
            "dev_pass": exp_rep.dev_pass if exp_rep is not None else None,
            "verdict": exp_rep.verdict if exp_rep is not None else desc_rep.verdict,
            "fail_reasons": list(exp_rep.fail_reasons) if exp_rep is not None else [],
            "stage1_v13_ms": round(s1_ms, 1),
            "explore_v13_ms": round(explore_ms, 1) if explore_ms is not None else None,
        }
    except Exception as exc:
        return {
            "file": file_name,
            "name": spec.name,
            "objective": spec.objective_enum,
            "return_basis": basis_label,
            "ok": False,
            "error": str(exc),
            "protocol_version": sfast.STRATEGY_PROTOCOL_VERSION_V1_3,
            "dev_span": None,
            "n_sessions_dev": 0,
            "cagr_b_pct": None,
            "bench_b_cagr_pct": None,
            "hac_sharpe_b": None,
            "max_dd_b_pct": None,
            "active_ratio": None,
            "turnover_ann": None,
            "breakeven_pass": None,
            "min_trl_passed": None,
            "regime_collapse": None,
            "p_family": None,
            "dev_pass": None,
            "verdict": "blocked_missing_data",
            "fail_reasons": [str(exc)],
            "stage1_v13_ms": None,
            "explore_v13_ms": None,
        }


def _fmt(val: Any, digits: int = 2, suffix: str = "") -> str:
    if val is None or isinstance(val, bool) or not isinstance(val, (int, float)):
        return "—"
    else:
        return f"{float(val):.{digits}f}{suffix}"


def render_markdown_report(report: dict[str, Any]) -> str:
    lines: list[str] = [
        f"## Dev Empirical Benchmarks ({report['mode_label']})",
        "",
        f"- Protocol / Engine: `{sfast.STRATEGY_PROTOCOL_VERSION_V1_3}` "
        "(Wave 3 vectorized NumPy) · "
        f"OOS Cutoff: `< {verify_core.FINAL_OOS_START}` (ZERO OOS access)",
    ]
    cov = report.get("db_coverage")
    if isinstance(cov, dict):
        lines.append(
            f"- Read-Only DB Audit (`mode=ro`): `user_version={cov['user_version']}` · "
            f"`dividends={cov['dividends_rows']}` · "
            f"`dividend_coverage={cov['dividend_coverage_rows']}` · "
            f"Missing ETFs: `{', '.join(cov['missing_symbols']) or 'none'}`"
        )
    else:
        pass
    lines.append("")

    for section_title, rows in report["sections"]:
        lines.extend(
            [
                f"### {section_title}",
                "",
                "| Template | Basis | Dev Span (N) | CAGR(B) | Bench B | HAC SR | MaxDD | "
                "e_bar | Turn | MinTRL | p_fam | Verdict | S1 (ms) | Explore v1.3 (ms) |",
                "|---|---|---|---:|---:|---:|---:|---:|---:|:---:|---:|---|---:|---:|",
            ]
        )
        for r in rows:
            if r["ok"]:
                min_trl_lbl = "PASS" if r["min_trl_passed"] else "FAIL"
                lines.append(
                    f"| `{r['file']}` | `{r['return_basis']}` | "
                    f"`{r['dev_span']}` ({r['n_sessions_dev']}) | "
                    f"{_fmt(r['cagr_b_pct'], 2, '%')} | {_fmt(r['bench_b_cagr_pct'], 2, '%')} | "
                    f"{_fmt(r['hac_sharpe_b'], 2)} | {_fmt(r['max_dd_b_pct'], 2, '%')} | "
                    f"{_fmt(r['active_ratio'], 2)} | {_fmt(r['turnover_ann'], 2, 'x')} | "
                    f"{min_trl_lbl} | {_fmt(r['p_family'], 4)} | "
                    f"`{r['verdict']}` | {_fmt(r['stage1_v13_ms'], 1)} | "
                    f"{_fmt(r['explore_v13_ms'], 1)} |"
                )
            else:
                err_short = str(r["error"] or "").replace("|", "/").replace("\n", " ")[:90]
                dashes = " | ".join(["—"] * 9)
                lines.append(
                    f"| `{r['file']}` | `{r['return_basis']}` | {dashes} | "
                    f"`FAIL-CLOSED` ({err_short}) | — | — |"
                )
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def run_benchmarks(args: argparse.Namespace) -> dict[str, Any]:
    templates = _load_template_paths()
    if args.synthetic and args.db is not None:
        raise ValueError("--synthetic and --db are mutually exclusive")
    elif not args.synthetic and args.db is None:
        raise ValueError("Specify either --synthetic or --db <path>")
    else:
        pass

    sections: list[tuple[str, list[dict[str, Any]]]] = []
    db_coverage: dict[str, Any] | None = None

    if args.synthetic:
        bundle, vix_series = build_synthetic_15y_bundle()
        rows: list[dict[str, Any]] = []
        for path in templates:
            raw = json.loads(path.read_text(encoding="utf-8"))
            rows.append(
                _evaluate_one(
                    raw,
                    file_name=path.name,
                    basis_label="total_return",
                    bundle=bundle,
                    vix_series=vix_series,
                    conn=None,
                    run_explore=not args.stage1_only,
                )
            )
        sections.append(
            (
                "Synthetic Multi-Regime 15Y Fixture (`2007-01-02..2022-11-30`, `total_return`)",
                rows,
            )
        )
        mode_label = "Synthetic 15Y Multi-Regime Fixture"
    else:
        assert args.db is not None
        if not args.db.is_file():
            raise FileNotFoundError(f"SQLite database not found: {args.db}")
        else:
            pass
        conn = tb_db.connect(args.db, readonly=True)
        try:
            db_coverage = _inspect_db_coverage(conn)
            tr_rows: list[dict[str, Any]] = []
            for path in templates:
                raw = json.loads(path.read_text(encoding="utf-8"))
                tr_rows.append(
                    _evaluate_one(
                        raw,
                        file_name=path.name,
                        basis_label="total_return",
                        bundle=None,
                        vix_series=None,
                        conn=conn,
                        run_explore=not args.stage1_only,
                    )
                )
            sections.append(("Read-Only SQLite (`mode=ro`) · Canonical `total_return`", tr_rows))

            if args.price_only_fallback:
                po_rows: list[dict[str, Any]] = []
                for path in templates:
                    raw_po = copy.deepcopy(json.loads(path.read_text(encoding="utf-8")))
                    raw_po["return_basis"] = "price_return_only"
                    exec_cfg = raw_po.get("execution")
                    if isinstance(exec_cfg, dict):
                        exec_cfg["cash_yield"] = "none"
                    else:
                        pass
                    po_rows.append(
                        _evaluate_one(
                            raw_po,
                            file_name=path.name,
                            basis_label="price_return_only",
                            bundle=None,
                            vix_series=None,
                            conn=conn,
                            run_explore=not args.stage1_only,
                        )
                    )
                sections.append(
                    (
                        "Read-Only SQLite (`mode=ro`) · Diagnostic `price_return_only` "
                        "(Excl. Dividends & US3M)",
                        po_rows,
                    )
                )
            else:
                pass
        finally:
            conn.close()
        mode_label = "Read-Only SQLite (`mode=ro`)"

    return {
        "schema_version": "tb.examples.dev_benchmarks/1",
        "mode_label": mode_label,
        "oos_start": verify_core.FINAL_OOS_START,
        "protocol_version": sfast.STRATEGY_PROTOCOL_VERSION_V1_3,
        "db_coverage": db_coverage,
        "sections": sections,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run_dev_benchmarks",
        description="Reproducible Dev-only benchmark runner for examples/strategies/*.json",
    )
    parser.add_argument(
        "--synthetic",
        action="store_true",
        help="Run against the deterministic 15Y multi-regime synthetic Dev fixture",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=None,
        help="Path to SQLite DB opened strictly read-only (`mode=ro`)",
    )
    parser.add_argument(
        "--price-only-fallback",
        action="store_true",
        help="In `--db` mode, also run an explicitly labeled `price_return_only` diagnostic pass",
    )
    parser.add_argument(
        "--stage1-only",
        action="store_true",
        help="Run Stage-1 descriptive Dev backtest only (skip full `explore` nulls/plateau)",
    )
    parser.add_argument(
        "--json",
        dest="json_output",
        action="store_true",
        help="Emit structured JSON output instead of Markdown",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        report = run_benchmarks(args)
    except (ValueError, FileNotFoundError) as exc:
        sys.stderr.write(f"run_dev_benchmarks error: {exc}\n")
        return 2
    if args.json_output:
        out = {
            **report,
            "sections": [{"title": title, "rows": rows} for title, rows in report["sections"]],
        }
        sys.stdout.write(json.dumps(out, ensure_ascii=False, indent=2) + "\n")
    else:
        sys.stdout.write(render_markdown_report(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
else:
    pass
