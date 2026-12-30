"""Closed Causal Algebraic Factor AST & Stage-0 Screener (pure NumPy/SciPy, zero I/O).

Authorized numerical domain module alongside `quant_math.py`, `regime_stability.py`,
`monte_carlo.py`, and `strategy_fast.py`:
- Zero I/O, zero `eval`/`exec`, zero global RNG, zero mutable state, `BARE_IF_LIMIT = 0`.
- Strict causal semantics: prefix `[:t+1]` is invariant to any future rows `> t`.
- Fail-closed numerics: `NaN`/`Inf` stay `NaN` internally and serialize strictly to `None`
  (never zero-filled).
- Hard OOS seal: `screen_factor_panel` physically truncates panels strictly
  `< min(max_date_exclusive, verify_core.FINAL_OOS_START)` minus `>= 21` embargo sessions
  before computing prices, factor signals, forward returns, ICs, correlations, or HAC OLS.
"""

from __future__ import annotations

import ast
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

import numpy as np
from scipy import stats

from app.domain import cs_factors as csf
from app.domain import quant_math as qm
from app.domain import strategy_fast as sf
from app.domain import verify_core

FACTOR_SCREEN_VERSION = "factor-screen-v1.0"
MAX_EXPR_CHARS = 256
MAX_AST_DEPTH = 4
MAX_AST_NODES = 12
MIN_EMBARGO_SESSIONS = 21
MIN_WINDOW = 2
MAX_WINDOW = 504
MIN_CS_ASSETS = 3
MIN_IC_DATES = 20
MIN_TS_OBS = 30
MIN_CORR_OBS = 20
MIMIC_ONE_WAY_COST_BPS = 5.0
MIMIC_ONE_WAY_COST_RATE = MIMIC_ONE_WAY_COST_BPS / 10_000.0
DEFAULT_HORIZONS: tuple[int, ...] = (5, 21)
DEFAULT_DECAY_HORIZONS: tuple[int, ...] = (1, 5, 10, 21)
DEFAULT_BENCHMARKS: tuple[str, ...] = ("SPY", "QQQ", "IWM", "TLT")

EvalTrack = Literal["cross_sectional", "time_series"]

_SYMBOL_RE = re.compile(r"^[A-Z0-9][A-Z0-9._\-]{0,23}$")
_EPS = 1e-12
_TRADING_DAYS = 252.0

UnaryOpKind = Literal["neg", "pos"]
BinaryOpKind = Literal["add", "sub", "mul", "div"]
FactorOpKind = Literal[
    "roc",
    "ema",
    "sma",
    "vol",
    "dd",
    "rs",
    "ts_zscore",
    "cs_rank",
    "clip",
]

_PRICE_WINDOW_OPS: frozenset[str] = frozenset({"roc", "ema", "sma", "vol", "dd"})
_EXPR_UNARY_OPS: frozenset[str] = frozenset({"cs_rank"})
_ALLOWED_OPS: frozenset[str] = _PRICE_WINDOW_OPS | _EXPR_UNARY_OPS | {"rs", "ts_zscore", "clip"}


class FactorExpressionError(ValueError):
    """Fail-closed validation error for algebraic factor expressions."""


@dataclass(frozen=True)
class ConstNode:
    value: float


@dataclass(frozen=True)
class UnaryNode:
    op: UnaryOpKind
    operand: FactorExprNode


@dataclass(frozen=True)
class BinaryNode:
    op: BinaryOpKind
    left: FactorExprNode
    right: FactorExprNode


@dataclass(frozen=True)
class OpNode:
    op: FactorOpKind
    child: FactorExprNode | None = None
    window: int | None = None
    benchmark: str | None = None
    lo: float | None = None
    hi: float | None = None


FactorExprNode = ConstNode | UnaryNode | BinaryNode | OpNode


@dataclass(frozen=True)
class ParsedFactorExpr:
    source: str
    root: FactorExprNode
    depth: int
    node_count: int
    referenced_benchmarks: tuple[str, ...]


@dataclass(frozen=True)
class HorizonStats:
    horizon: int
    rank_ic_mean: float | None
    rank_ic_std: float | None
    rank_ic_ir: float | None
    rank_ic_n_dates: int
    ts_ic_mean: float | None
    ts_ic_n_assets: int
    ts_ic_hac_t_stat: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "horizon": self.horizon,
            "rank_ic_mean": _finite(self.rank_ic_mean),
            "rank_ic_std": _finite(self.rank_ic_std),
            "rank_ic_ir": _finite(self.rank_ic_ir),
            "rank_ic_n_dates": self.rank_ic_n_dates,
            "ts_ic_mean": _finite(self.ts_ic_mean),
            "ts_ic_n_assets": self.ts_ic_n_assets,
            "ts_ic_hac_t_stat": _finite(self.ts_ic_hac_t_stat),
        }


@dataclass(frozen=True)
class FactorScreenResult:
    valid: bool
    passed: bool
    missing_reason: str | None
    expression: str
    ast_depth: int | None
    ast_nodes: int | None
    dev_cutoff: str
    embargo_sessions: int
    n_sessions_input: int
    n_sessions_used: int
    n_assets: int
    start_date: str | None
    end_date: str | None
    by_horizon: dict[str, HorizonStats]
    rank_ic_mean: float | None
    rank_ic_ir: float | None
    ts_ic_mean: float | None
    ic_decay: dict[str, float | None]
    lag1_autocorr: float | None
    max_corr_registry: float | None
    hac_alpha_ann_pct: float | None
    hac_alpha_t_stat: float | None
    hac_alpha_p_value: float | None
    ols_r_squared: float | None
    ols_condition_number: float | None
    ols_valid: bool
    ols_missing_reason: str | None
    checks: dict[str, bool]
    failed_reasons: tuple[str, ...]
    mimic_dates: tuple[str, ...] = ()
    mimic_returns: tuple[float | None, ...] = ()
    selected_horizon: int | None = None
    n_horizons_tested: int = 0
    eval_track: EvalTrack = "cross_sectional"
    ts_ic_hac_t_stat: float | None = None
    mimic_turnover_ann: float | None = None
    hac_alpha_net_t_stat: float | None = None
    cs_ic_hac_t_stat: float | None = None
    proto_v1_passed: bool = False
    proto_v1_verdict: str | None = None
    proto_v1_fail_reasons: tuple[str, ...] = ()

    def to_dict(self, *, include_mimic_returns: bool = False) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "version": FACTOR_SCREEN_VERSION,
            "valid": self.valid,
            "passed": self.passed,
            "missing_reason": self.missing_reason,
            "expression": self.expression,
            "ast_depth": self.ast_depth,
            "ast_nodes": self.ast_nodes,
            "dev_cutoff": self.dev_cutoff,
            "embargo_sessions": self.embargo_sessions,
            "n_sessions_input": self.n_sessions_input,
            "n_sessions_used": self.n_sessions_used,
            "n_assets": self.n_assets,
            "start_date": self.start_date,
            "end_date": self.end_date,
            "by_horizon": {k: v.to_dict() for k, v in self.by_horizon.items()},
            "selected_horizon": self.selected_horizon,
            "n_horizons_tested": self.n_horizons_tested,
            "eval_track": self.eval_track,
            "rank_ic_mean": _finite(self.rank_ic_mean),
            "rank_ic_ir": _finite(self.rank_ic_ir),
            "ts_ic_mean": _finite(self.ts_ic_mean),
            "ts_ic_hac_t_stat": _finite(self.ts_ic_hac_t_stat),
            "ic_decay": {k: _finite(v) for k, v in self.ic_decay.items()},
            "lag1_autocorr": _finite(self.lag1_autocorr),
            "max_corr_registry": _finite(self.max_corr_registry),
            "hac_alpha_ann_pct": _finite(self.hac_alpha_ann_pct),
            "hac_alpha_t_stat": _finite(self.hac_alpha_t_stat),
            "hac_alpha_p_value": _finite(self.hac_alpha_p_value),
            "hac_alpha_net_t_stat": _finite(self.hac_alpha_net_t_stat),
            "mimic_turnover_ann": _finite(self.mimic_turnover_ann),
            "cs_ic_hac_t_stat": _finite(self.cs_ic_hac_t_stat),
            "proto_v1_passed": self.proto_v1_passed,
            "proto_v1_verdict": self.proto_v1_verdict,
            "proto_v1_fail_reasons": list(self.proto_v1_fail_reasons),
            "ols_r_squared": _finite(self.ols_r_squared),
            "ols_condition_number": _finite(self.ols_condition_number),
            "ols_valid": self.ols_valid,
            "ols_missing_reason": self.ols_missing_reason,
            "checks": dict(self.checks),
            "failed_reasons": list(self.failed_reasons),
        }
        if include_mimic_returns:
            payload["mimic_dates"] = list(self.mimic_dates)
            payload["mimic_returns"] = [_finite(v) for v in self.mimic_returns]
        else:
            pass
        return payload


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _finite(val: float | int | np.floating[Any] | None) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    else:
        fval = float(val)
        return fval if math.isfinite(fval) else None


def _require_const_number(node: ast.AST, ctx: str) -> float:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        if isinstance(node.value, bool):
            raise FactorExpressionError(f"{ctx}: boolean literal forbidden")
        else:
            val = float(node.value)
            if math.isfinite(val):
                return val
            else:
                raise FactorExpressionError(f"{ctx}: non-finite numeric literal")
    elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        inner = _require_const_number(node.operand, ctx)
        return -inner if isinstance(node.op, ast.USub) else inner
    else:
        raise FactorExpressionError(f"{ctx}: expected finite numeric constant")


def _require_window(node: ast.AST, ctx: str, *, min_val: int = MIN_WINDOW) -> int:
    if (
        isinstance(node, ast.Constant)
        and isinstance(node.value, int)
        and not isinstance(node.value, bool)
    ):
        w = int(node.value)
        if min_val <= w <= MAX_WINDOW:
            return w
        else:
            raise FactorExpressionError(f"{ctx}: window {w} outside [{min_val}, {MAX_WINDOW}]")
    else:
        raise FactorExpressionError(f"{ctx}: window must be an integer literal")


def _require_bench_symbol(node: ast.AST, ctx: str) -> str:
    if isinstance(node, ast.Name):
        sym = node.id.strip().upper()
    elif isinstance(node, ast.Constant) and isinstance(node.value, str):
        sym = node.value.strip().upper()
    else:
        raise FactorExpressionError(f"{ctx}: benchmark must be ticker identifier or string")
    if _SYMBOL_RE.match(sym):
        return sym
    else:
        raise FactorExpressionError(f"{ctx}: invalid benchmark symbol {sym!r}")


# ---------------------------------------------------------------------------
# Closed Causal Algebraic AST Parser (Zero eval/exec)
# ---------------------------------------------------------------------------


def parse_factor_expression(
    expr: str,
    *,
    max_depth: int = MAX_AST_DEPTH,
    max_nodes: int = MAX_AST_NODES,
) -> ParsedFactorExpr:
    """Parse a bounded algebraic factor expression into an immutable AST (zero eval/exec)."""
    if not isinstance(expr, str):
        raise FactorExpressionError("expression must be a string")
    else:
        pass
    cleaned = expr.strip()
    if not cleaned:
        raise FactorExpressionError("expression must be non-empty")
    else:
        pass
    if len(cleaned) > MAX_EXPR_CHARS:
        raise FactorExpressionError(
            f"expression length {len(cleaned)} exceeds {MAX_EXPR_CHARS} char cap"
        )
    else:
        pass

    try:
        tree = ast.parse(cleaned, mode="eval")
    except SyntaxError as exc:
        raise FactorExpressionError(f"syntax error: {exc.msg}") from exc

    node_counter = [0]
    benches: list[str] = []

    def _bump(depth: int) -> None:
        if depth > max_depth:
            raise FactorExpressionError(f"AST depth exceeds max {max_depth}")
        else:
            pass
        node_counter[0] += 1
        if node_counter[0] > max_nodes:
            raise FactorExpressionError(f"AST node count exceeds max {max_nodes}")
        else:
            pass

    def _visit(node: ast.AST, depth: int) -> tuple[FactorExprNode, int]:
        _bump(depth)
        if isinstance(node, ast.Constant):
            val = _require_const_number(node, "constant")
            return ConstNode(value=val), depth
        elif isinstance(node, ast.UnaryOp):
            if isinstance(node.op, ast.USub):
                u_op: UnaryOpKind = "neg"
            elif isinstance(node.op, ast.UAdd):
                u_op = "pos"
            else:
                raise FactorExpressionError(f"disallowed unary op: {type(node.op).__name__}")
            child, c_depth = _visit(node.operand, depth + 1)
            return UnaryNode(op=u_op, operand=child), c_depth
        elif isinstance(node, ast.BinOp):
            if isinstance(node.op, ast.Add):
                b_op: BinaryOpKind = "add"
            elif isinstance(node.op, ast.Sub):
                b_op = "sub"
            elif isinstance(node.op, ast.Mult):
                b_op = "mul"
            elif isinstance(node.op, ast.Div):
                b_op = "div"
            else:
                raise FactorExpressionError(f"disallowed binary op: {type(node.op).__name__}")
            left, l_depth = _visit(node.left, depth + 1)
            right, r_depth = _visit(node.right, depth + 1)
            return BinaryNode(op=b_op, left=left, right=right), max(l_depth, r_depth)
        elif isinstance(node, ast.Call):
            if node.keywords:
                raise FactorExpressionError("keyword arguments are not permitted")
            else:
                pass
            if not isinstance(node.func, ast.Name):
                raise FactorExpressionError("only direct function calls are permitted")
            else:
                pass
            fn_name = node.func.id
            if fn_name not in _ALLOWED_OPS:
                raise FactorExpressionError(f"disallowed operator {fn_name!r}")
            else:
                pass
            args = node.args
            if fn_name in _PRICE_WINDOW_OPS:
                if len(args) != 1:
                    raise FactorExpressionError(f"{fn_name}(w) requires exactly 1 arg")
                else:
                    pass
                min_w = 1 if fn_name == "roc" else MIN_WINDOW
                w = _require_window(args[0], fn_name, min_val=min_w)
                return OpNode(op=fn_name, window=w), depth  # type: ignore[arg-type]
            elif fn_name == "rs":
                if len(args) != 2:
                    raise FactorExpressionError("rs(w, bench) requires exactly 2 args")
                else:
                    pass
                w = _require_window(args[0], "rs", min_val=MIN_WINDOW)
                bench = _require_bench_symbol(args[1], "rs.bench")
                if bench not in benches:
                    benches.append(bench)
                else:
                    pass
                return OpNode(op="rs", window=w, benchmark=bench), depth
            elif fn_name == "ts_zscore":
                if len(args) != 2:
                    raise FactorExpressionError("ts_zscore(expr, w) requires exactly 2 args")
                else:
                    pass
                w = _require_window(args[1], "ts_zscore", min_val=MIN_WINDOW)
                child, c_depth = _visit(args[0], depth + 1)
                return OpNode(op="ts_zscore", child=child, window=w), c_depth
            elif fn_name == "cs_rank":
                if len(args) != 1:
                    raise FactorExpressionError("cs_rank(expr) requires exactly 1 arg")
                else:
                    pass
                child, c_depth = _visit(args[0], depth + 1)
                return OpNode(op="cs_rank", child=child), c_depth
            else:
                if len(args) != 3:
                    raise FactorExpressionError("clip(expr, lo, hi) requires exactly 3 args")
                else:
                    pass
                lo = _require_const_number(args[1], "clip.lo")
                hi = _require_const_number(args[2], "clip.hi")
                if lo >= hi:
                    raise FactorExpressionError(f"clip requires lo ({lo}) < hi ({hi})")
                else:
                    pass
                child, c_depth = _visit(args[0], depth + 1)
                return OpNode(op="clip", child=child, lo=lo, hi=hi), c_depth
        else:
            raise FactorExpressionError(f"disallowed AST node: {type(node).__name__}")

    root, max_seen_depth = _visit(tree.body, 1)
    return ParsedFactorExpr(
        source=cleaned,
        root=root,
        depth=max_seen_depth,
        node_count=node_counter[0],
        referenced_benchmarks=tuple(benches),
    )


# ---------------------------------------------------------------------------
# Causal Vectorized Evaluators (Reusing strategy_fast Kernels)
# ---------------------------------------------------------------------------


def _opt_tuple_to_f64(seq: Sequence[float | None]) -> np.ndarray:
    return np.fromiter(
        (math.nan if v is None else float(v) for v in seq),
        dtype=np.float64,
        count=len(seq),
    )


def _eval_sma_col(prices_col: np.ndarray, window: int) -> np.ndarray:
    n = int(prices_col.size)
    out = np.full(n, np.nan, dtype=np.float64)
    if n < window:
        return out
    else:
        pass
    clean, valid, bad_cs = sf._to_pos_float_arrays(prices_col)
    if not bool(np.any(valid)):
        return out
    else:
        pass
    anchor = float(clean[int(np.argmax(valid))])
    shifted = np.where(valid, clean - anchor, 0.0)
    cs = np.empty(n + 1, dtype=np.float64)
    cs[0] = 0.0
    np.cumsum(shifted, out=cs[1:])
    ok_tail = (bad_cs[window:] - bad_cs[:-window]) == 0
    sma_tail = anchor + (cs[window:] - cs[:-window]) / float(window)
    out[window - 1 :] = np.where(ok_tail & np.isfinite(sma_tail), sma_tail, np.nan)
    return out


def _eval_ts_zscore_2d(mat: np.ndarray, window: int) -> np.ndarray:
    t_len, n_cols = mat.shape
    out = np.full((t_len, n_cols), np.nan, dtype=np.float64)
    if t_len < window:
        return out
    else:
        pass
    finite = np.isfinite(mat)
    clean = np.where(finite, mat, 0.0)
    bad_cs = np.zeros((t_len + 1, n_cols), dtype=np.int64)
    np.cumsum((~finite).astype(np.int64), axis=0, out=bad_cs[1:])
    s1 = np.zeros((t_len + 1, n_cols), dtype=np.float64)
    np.cumsum(clean, axis=0, out=s1[1:])
    s2 = np.zeros((t_len + 1, n_cols), dtype=np.float64)
    np.cumsum(clean * clean, axis=0, out=s2[1:])

    ok_tail = (bad_cs[window:] - bad_cs[:-window]) == 0
    inv_w = 1.0 / float(window)
    mean_tail = (s1[window:] - s1[:-window]) * inv_w
    ss_tail = np.maximum(0.0, (s2[window:] - s2[:-window]) - float(window) * mean_tail * mean_tail)
    std_tail = np.sqrt(ss_tail / float(window - 1))
    valid_z = ok_tail & np.isfinite(std_tail) & (std_tail > _EPS)
    safe_std = np.where(valid_z, std_tail, 1.0)
    z_tail = (clean[window - 1 :] - mean_tail) / safe_std
    out[window - 1 :] = np.where(valid_z & np.isfinite(z_tail), z_tail, np.nan)
    return out


def _eval_cs_rank_2d(mat: np.ndarray) -> np.ndarray:
    t_len, n_cols = mat.shape
    out = np.full((t_len, n_cols), np.nan, dtype=np.float64)
    for row_idx in range(t_len):
        row = mat[row_idx]
        mask = np.isfinite(row)
        cnt = int(np.sum(mask))
        if cnt < 2:
            continue
        else:
            pass
        ranks = stats.rankdata(row[mask], method="average")
        out[row_idx, mask] = (ranks - 1.0) / float(cnt - 1)
    return out


def evaluate_factor_expression(
    expr_or_parsed: str | ParsedFactorExpr,
    prices_2d: np.ndarray,
    *,
    symbols: Sequence[str] | None = None,
    bench_prices_by_symbol: Mapping[str, np.ndarray] | None = None,
) -> np.ndarray:
    """Evaluate a closed causal factor expression onto a `(T, N)` float64 matrix (`NaN` safe)."""
    parsed = (
        expr_or_parsed
        if isinstance(expr_or_parsed, ParsedFactorExpr)
        else parse_factor_expression(expr_or_parsed)
    )
    arr = np.asarray(prices_2d, dtype=np.float64)
    if arr.ndim != 2:
        raise FactorExpressionError(f"prices_2d must be 2D, got shape {arr.shape}")
    else:
        pass
    t_len, n_cols = arr.shape

    bench_lookup: dict[str, np.ndarray] = {}
    if symbols is not None and len(symbols) == n_cols:
        for col_i, sym in enumerate(symbols):
            bench_lookup[sym.strip().upper()] = arr[:, col_i]
    else:
        pass
    if bench_prices_by_symbol is not None:
        for sym, b_arr in bench_prices_by_symbol.items():
            bench_lookup[sym.strip().upper()] = np.asarray(b_arr, dtype=np.float64)
    else:
        pass

    def _eval(node: FactorExprNode) -> np.ndarray:
        if isinstance(node, ConstNode):
            return np.full((t_len, n_cols), node.value, dtype=np.float64)
        elif isinstance(node, UnaryNode):
            val = _eval(node.operand)
            return -val if node.op == "neg" else val.copy()
        elif isinstance(node, BinaryNode):
            lhs = _eval(node.left)
            rhs = _eval(node.right)
            if node.op == "add":
                res = lhs + rhs
            elif node.op == "sub":
                res = lhs - rhs
            elif node.op == "mul":
                res = lhs * rhs
            else:
                denom_ok = np.isfinite(rhs) & (np.abs(rhs) > _EPS)
                safe_rhs = np.where(denom_ok, rhs, 1.0)
                res = np.where(denom_ok, lhs / safe_rhs, np.nan)
            return np.where(np.isfinite(res), res, np.nan)
        else:
            op = node.op
            if op in _PRICE_WINDOW_OPS:
                assert node.window is not None
                out = np.full((t_len, n_cols), np.nan, dtype=np.float64)
                for j in range(n_cols):
                    col = arr[:, j]
                    if op == "roc":
                        out[:, j] = _opt_tuple_to_f64(sf.fast_eval_roc(col, node.window))
                    elif op == "ema":
                        out[:, j] = _opt_tuple_to_f64(sf.fast_eval_ema(col, node.window))
                    elif op == "sma":
                        out[:, j] = _eval_sma_col(col, node.window)
                    elif op == "vol":
                        out[:, j] = _opt_tuple_to_f64(sf.fast_eval_realized_vol(col, node.window))
                    else:
                        out[:, j] = _opt_tuple_to_f64(
                            sf.fast_eval_drawdown_from_high(col, node.window)
                        )
                return np.where(np.isfinite(out), out, np.nan)
            elif op == "rs":
                assert node.window is not None and node.benchmark is not None
                b_series = bench_lookup.get(node.benchmark)
                out = np.full((t_len, n_cols), np.nan, dtype=np.float64)
                if b_series is None or b_series.shape != (t_len,):
                    return out
                else:
                    pass
                for j in range(n_cols):
                    out[:, j] = _opt_tuple_to_f64(
                        sf.fast_eval_rel_strength(arr[:, j], b_series, node.window)
                    )
                return np.where(np.isfinite(out), out, np.nan)
            elif op == "ts_zscore":
                assert node.child is not None and node.window is not None
                return _eval_ts_zscore_2d(_eval(node.child), node.window)
            elif op == "cs_rank":
                assert node.child is not None
                return _eval_cs_rank_2d(_eval(node.child))
            else:
                assert node.child is not None and node.lo is not None and node.hi is not None
                child_val = _eval(node.child)
                return np.where(
                    np.isfinite(child_val),
                    np.clip(child_val, node.lo, node.hi),
                    np.nan,
                )

    return _eval(parsed.root)


# ---------------------------------------------------------------------------
# Returns -> Causal Price Index & Statistical Screening Metrics
# ---------------------------------------------------------------------------


def _returns_to_price_index_1d(rets: np.ndarray) -> np.ndarray:
    n = int(rets.size)
    out = np.full(n, np.nan, dtype=np.float64)
    level = 100.0
    started = False
    broken = False
    for idx in range(n):
        rv = float(rets[idx])
        if broken:
            out[idx] = math.nan
        elif not started:
            if not math.isfinite(rv) or rv <= -1.0:
                out[idx] = math.nan
            else:
                level = level * (1.0 + rv)
                if math.isfinite(level) and level > 0.0:
                    started = True
                    out[idx] = level
                else:
                    broken = True
                    out[idx] = math.nan
        elif not math.isfinite(rv) or rv <= -1.0:
            broken = True
            out[idx] = math.nan
        else:
            level = level * (1.0 + rv)
            if math.isfinite(level) and level > 0.0:
                out[idx] = level
            else:
                broken = True
                out[idx] = math.nan
    return out


def _returns_to_price_index_2d(rets_2d: np.ndarray) -> np.ndarray:
    t_len, n_cols = rets_2d.shape
    prices = np.full((t_len, n_cols), np.nan, dtype=np.float64)
    for j in range(n_cols):
        prices[:, j] = _returns_to_price_index_1d(rets_2d[:, j])
    return prices


def _to_f64_2d(raw: np.ndarray | Sequence[Sequence[float | None]]) -> np.ndarray:
    if isinstance(raw, np.ndarray):
        return np.asarray(raw, dtype=np.float64)
    else:
        rows = [
            [math.nan if (v is None or isinstance(v, bool)) else float(v) for v in row]
            for row in raw
        ]
        if not rows:
            return np.empty((0, 0), dtype=np.float64)
        else:
            return np.asarray(rows, dtype=np.float64)


def _to_f64_1d(raw: np.ndarray | Sequence[float | None]) -> np.ndarray:
    if isinstance(raw, np.ndarray):
        return np.asarray(raw, dtype=np.float64)
    else:
        return np.fromiter(
            (math.nan if (v is None or isinstance(v, bool)) else float(v) for v in raw),
            dtype=np.float64,
            count=len(raw),
        )


def _pearson_safe(xs: np.ndarray, ys: np.ndarray, *, min_obs: int) -> float | None:
    if xs.size != ys.size or xs.size == 0:
        return None
    else:
        pass
    mask = np.isfinite(xs) & np.isfinite(ys)
    cnt = int(np.sum(mask))
    if cnt < min_obs:
        return None
    else:
        pass
    x_m = xs[mask]
    y_m = ys[mask]
    dx = x_m - float(np.mean(x_m))
    dy = y_m - float(np.mean(y_m))
    vx = float(np.dot(dx, dx))
    vy = float(np.dot(dy, dy))
    denom = math.sqrt(vx * vy)
    if denom <= _EPS:
        return None
    else:
        corr = float(np.dot(dx, dy)) / denom
        return _finite(max(-1.0, min(1.0, corr)))


def _compute_forward_returns(rets_2d: np.ndarray, horizon: int) -> np.ndarray:
    t_len, n_cols = rets_2d.shape
    fwd = np.full((t_len, n_cols), np.nan, dtype=np.float64)
    if t_len <= horizon or horizon < 1:
        return fwd
    else:
        pass
    valid_step = np.isfinite(rets_2d) & (rets_2d > -1.0)
    log_step = np.where(valid_step, np.log1p(np.where(valid_step, rets_2d, 0.0)), 0.0)
    cs_log = np.zeros((t_len + 1, n_cols), dtype=np.float64)
    np.cumsum(log_step, axis=0, out=cs_log[1:])
    bad_cs = np.zeros((t_len + 1, n_cols), dtype=np.int64)
    np.cumsum((~valid_step).astype(np.int64), axis=0, out=bad_cs[1:])

    # Forward return from t to t+horizon sums log(1 + r[t+1 .. t+horizon]).
    sum_log = cs_log[horizon + 1 :] - cs_log[1 : t_len - horizon + 1]
    ok_fwd = (bad_cs[horizon + 1 :] - bad_cs[1 : t_len - horizon + 1]) == 0
    fwd_tail = np.expm1(np.clip(sum_log, -50.0, 50.0))
    fwd[: t_len - horizon] = np.where(ok_fwd & np.isfinite(fwd_tail), fwd_tail, np.nan)
    return fwd


def _compute_ts_ic_hac_t_stat(
    signal: np.ndarray,
    fwd: np.ndarray,
    horizon: int,
) -> float | None:
    """Newey-West / Bartlett HAC t-stat on the date-level standardized TS predictive score."""
    t_len, n_cols = signal.shape
    z_prod = np.full((t_len, n_cols), np.nan, dtype=np.float64)
    n_valid_cols = 0
    for j in range(n_cols):
        mask_j = np.isfinite(signal[:, j]) & np.isfinite(fwd[:, j])
        cnt_j = int(np.sum(mask_j))
        if cnt_j < MIN_TS_OBS:
            continue
        else:
            pass
        s_j = signal[mask_j, j]
        f_j = fwd[mask_j, j]
        ds = s_j - float(np.mean(s_j))
        df = f_j - float(np.mean(f_j))
        std_s = math.sqrt(float(np.dot(ds, ds)) / float(cnt_j))
        std_f = math.sqrt(float(np.dot(df, df)) / float(cnt_j))
        if std_s <= _EPS or std_f <= _EPS:
            continue
        else:
            pass
        z_prod[mask_j, j] = (ds / std_s) * (df / std_f)
        n_valid_cols += 1
    if n_valid_cols == 0:
        return None
    else:
        pass
    g_vals: list[float] = []
    for t in range(t_len):
        row = z_prod[t]
        m = np.isfinite(row)
        if bool(np.any(m)):
            g_vals.append(float(np.mean(row[m])))
        else:
            pass
    n_g = len(g_vals)
    if n_g < MIN_TS_OBS:
        return None
    else:
        pass
    g_arr = np.asarray(g_vals, dtype=np.float64)
    g_bar = float(np.mean(g_arr))
    c = g_arr - g_bar
    gamma_0 = float(np.dot(c, c)) / float(n_g)
    if not math.isfinite(gamma_0) or gamma_0 <= 1e-18:
        return None
    else:
        pass
    nw_lag = int(math.floor(4.0 * ((float(n_g) / 100.0) ** (2.0 / 9.0))))
    lag_l = max(max(0, horizon - 1), nw_lag)
    max_k = min(lag_l, n_g - 1)
    denom_w = float(lag_l + 1)
    lrv_sum = 0.0
    for k in range(1, max_k + 1):
        cov_k = float(np.dot(c[k:], c[:-k])) / float(n_g)
        lrv_sum += (1.0 - float(k) / denom_w) * cov_k
    lrv = gamma_0 + 2.0 * lrv_sum
    if not math.isfinite(lrv) or lrv <= 1e-18:
        return None
    else:
        pass
    se_hac = math.sqrt(lrv / float(n_g))
    if not math.isfinite(se_hac) or se_hac <= _EPS:
        return None
    else:
        return _finite(g_bar / se_hac)


def _compute_horizon_stats(
    signal: np.ndarray,
    rets_2d: np.ndarray,
    horizon: int,
) -> HorizonStats:
    fwd = _compute_forward_returns(rets_2d, horizon)
    t_len, n_cols = signal.shape
    cs_ics: list[float] = []
    for row_idx in range(max(0, t_len - horizon)):
        s_row = signal[row_idx]
        f_row = fwd[row_idx]
        mask = np.isfinite(s_row) & np.isfinite(f_row)
        if int(np.sum(mask)) < MIN_CS_ASSETS:
            continue
        else:
            pass
        sr = stats.rankdata(s_row[mask], method="average")
        fr = stats.rankdata(f_row[mask], method="average")
        corr = _pearson_safe(sr, fr, min_obs=MIN_CS_ASSETS)
        if corr is not None:
            cs_ics.append(corr)
        else:
            pass

    if len(cs_ics) >= MIN_IC_DATES:
        ic_arr = np.asarray(cs_ics, dtype=np.float64)
        ic_mean = _finite(float(np.mean(ic_arr)))
        ic_std = _finite(float(np.std(ic_arr, ddof=1)))
        if ic_mean is not None and ic_std is not None and ic_std > _EPS:
            ic_ir = _finite((ic_mean / ic_std) * math.sqrt(_TRADING_DAYS / float(horizon)))
        else:
            ic_ir = None
    else:
        ic_mean = None
        ic_std = None
        ic_ir = None

    ts_ics: list[float] = []
    for j in range(n_cols):
        c_j = _pearson_safe(signal[:, j], fwd[:, j], min_obs=MIN_TS_OBS)
        if c_j is not None:
            ts_ics.append(c_j)
        else:
            pass
    ts_ic_mean = _finite(float(np.mean(ts_ics))) if ts_ics else None
    ts_ic_hac_t = _compute_ts_ic_hac_t_stat(signal, fwd, horizon)
    return HorizonStats(
        horizon=horizon,
        rank_ic_mean=ic_mean,
        rank_ic_std=ic_std,
        rank_ic_ir=ic_ir,
        rank_ic_n_dates=len(cs_ics),
        ts_ic_mean=ts_ic_mean,
        ts_ic_n_assets=len(ts_ics),
        ts_ic_hac_t_stat=ts_ic_hac_t,
    )


def _compute_lag1_autocorr(signal: np.ndarray) -> float | None:
    if signal.shape[0] < MIN_TS_OBS + 1:
        return None
    else:
        pass
    corrs: list[float] = []
    for j in range(signal.shape[1]):
        c_j = _pearson_safe(signal[:-1, j], signal[1:, j], min_obs=MIN_TS_OBS)
        if c_j is not None:
            corrs.append(c_j)
        else:
            pass
    return _finite(float(np.mean(corrs))) if corrs else None


def _compute_mimic_portfolio(
    signal: np.ndarray,
    rets_2d: np.ndarray,
    *,
    track: EvalTrack = "cross_sectional",
) -> tuple[np.ndarray, np.ndarray, float | None]:
    """Strictly causal L1=1 mimic gross/net returns and annualized L1 turnover."""
    t_len, n_cols = signal.shape
    mimic = np.full(t_len, np.nan, dtype=np.float64)
    mimic_net = np.full(t_len, np.nan, dtype=np.float64)
    prev_w = np.zeros(n_cols, dtype=np.float64)
    active_turns: list[float] = []

    if track == "time_series":
        # Strictly causal expanding per-asset RMS scaling (no cross-sectional demeaning).
        finite_sig = np.isfinite(signal)
        clean_sq = np.where(finite_sig, signal * signal, 0.0)
        cs_sq = np.cumsum(clean_sq, axis=0)
        cs_cnt = np.cumsum(finite_sig.astype(np.int64), axis=0)
    else:
        cs_sq = np.empty((0, 0), dtype=np.float64)
        cs_cnt = np.empty((0, 0), dtype=np.int64)

    for t in range(max(0, t_len - 1)):
        s_row = signal[t]
        r_next = rets_2d[t + 1]
        mask = np.isfinite(s_row) & np.isfinite(r_next)
        cnt = int(np.sum(mask))
        min_cnt = 1 if track == "time_series" else 2
        if cnt < min_cnt:
            continue
        else:
            pass
        vals = s_row[mask]
        if track == "time_series":
            cnt_col = cs_cnt[t, mask]
            sq_col = cs_sq[t, mask]
            safe_cnt = np.maximum(cnt_col, 1)
            rms = np.sqrt(sq_col / safe_cnt)
            safe_rms = np.where(rms > _EPS, rms, 1.0)
            z_vals = np.clip(vals / safe_rms, -3.0, 3.0)
            raw_w = z_vals
        else:
            raw_w = vals - float(np.mean(vals))
        l1 = float(np.sum(np.abs(raw_w)))
        if l1 <= _EPS:
            continue
        else:
            pass
        w_active = raw_w / l1
        port_ret = float(np.dot(w_active, r_next[mask]))
        if math.isfinite(port_ret):
            w_full = np.zeros(n_cols, dtype=np.float64)
            w_full[mask] = w_active
            turn_t = float(np.sum(np.abs(w_full - prev_w)))
            prev_w = w_full
            active_turns.append(turn_t)
            mimic[t + 1] = port_ret
            mimic_net[t + 1] = port_ret - turn_t * MIMIC_ONE_WAY_COST_RATE
        else:
            pass

    turnover_ann = _finite(float(np.mean(active_turns)) * _TRADING_DAYS) if active_turns else None
    return mimic, mimic_net, turnover_ann


def _compute_mimic_returns(signal: np.ndarray, rets_2d: np.ndarray) -> np.ndarray:
    """Strictly causal dollar-neutral L1=1 mimicking returns (weight at close t earns r[t+1])."""
    mimic, _, _ = _compute_mimic_portfolio(signal, rets_2d, track="cross_sectional")
    return mimic


def _compute_max_registry_corr(
    signal: np.ndarray,
    mimic_returns: np.ndarray,
    registry_signals: Mapping[str, np.ndarray | Sequence[Sequence[float | None]]] | None,
    registry_returns: Mapping[str, np.ndarray | Sequence[float | None]] | None,
) -> float | None:
    max_abs = 0.0
    compared_count = 0
    if registry_signals is not None:
        for reg_raw in registry_signals.values():
            reg_mat = _to_f64_2d(reg_raw)
            if reg_mat.shape != signal.shape:
                continue
            else:
                pass
            c = _pearson_safe(signal.ravel(), reg_mat.ravel(), min_obs=MIN_CORR_OBS)
            if c is not None:
                compared_count += 1
                if abs(c) > max_abs:
                    max_abs = abs(c)
                else:
                    pass
            else:
                pass
    else:
        pass
    if registry_returns is not None:
        for reg_ret_raw in registry_returns.values():
            reg_r = _to_f64_1d(reg_ret_raw)
            n_cmp = min(int(mimic_returns.size), int(reg_r.size))
            if n_cmp < MIN_CORR_OBS:
                continue
            else:
                pass
            c = _pearson_safe(mimic_returns[-n_cmp:], reg_r[-n_cmp:], min_obs=MIN_CORR_OBS)
            if c is not None:
                compared_count += 1
                if abs(c) > max_abs:
                    max_abs = abs(c)
                else:
                    pass
            else:
                pass
    else:
        pass
    return float(max_abs) if compared_count > 0 else None


# ---------------------------------------------------------------------------
# Public Stage-0 Factor Screener
# ---------------------------------------------------------------------------


def _empty_fail_result(
    *,
    expression: str,
    dev_cutoff: str,
    embargo: int,
    n_input: int,
    n_used: int,
    n_assets: int,
    reason: str,
    ast_depth: int | None = None,
    ast_nodes: int | None = None,
    eval_track: EvalTrack = "cross_sectional",
) -> FactorScreenResult:
    return FactorScreenResult(
        valid=False,
        passed=False,
        missing_reason=reason,
        expression=expression,
        ast_depth=ast_depth,
        ast_nodes=ast_nodes,
        dev_cutoff=dev_cutoff,
        embargo_sessions=embargo,
        n_sessions_input=n_input,
        n_sessions_used=n_used,
        n_assets=n_assets,
        start_date=None,
        end_date=None,
        by_horizon={},
        rank_ic_mean=None,
        rank_ic_ir=None,
        ts_ic_mean=None,
        ic_decay={},
        lag1_autocorr=None,
        max_corr_registry=None,
        hac_alpha_ann_pct=None,
        hac_alpha_t_stat=None,
        hac_alpha_p_value=None,
        ols_r_squared=None,
        ols_condition_number=None,
        ols_valid=False,
        ols_missing_reason=reason,
        checks={
            "ic_mag_ok": False,
            "rank_ic_ir_ok": False,
            "autocorr_ok": False,
            "decay_ok": False,
            "orthogonality_ok": False,
            "hac_alpha_ok": False,
        },
        failed_reasons=(reason,),
        selected_horizon=None,
        n_horizons_tested=0,
        eval_track=eval_track,
        ts_ic_hac_t_stat=None,
        mimic_turnover_ann=None,
        hac_alpha_net_t_stat=None,
    )


def screen_factor_panel(
    expression: str,
    dates: Sequence[str],
    symbols: Sequence[str],
    returns_2d: np.ndarray | Sequence[Sequence[float | None]],
    *,
    prices_2d: np.ndarray | Sequence[Sequence[float | None]] | None = None,
    benchmark_returns: Mapping[str, Sequence[float | None] | np.ndarray] | None = None,
    registry_signals: Mapping[str, np.ndarray | Sequence[Sequence[float | None]]] | None = None,
    registry_returns: Mapping[str, np.ndarray | Sequence[float | None]] | None = None,
    max_date_exclusive: str | None = None,
    embargo_sessions: int = MIN_EMBARGO_SESSIONS,
    horizons: tuple[int, ...] = DEFAULT_HORIZONS,
    decay_horizons: tuple[int, ...] = DEFAULT_DECAY_HORIZONS,
    track: EvalTrack = "cross_sectional",
) -> FactorScreenResult:
    """Screen a closed causal factor strictly on `< FINAL_OOS_START` minus `>= 21` embargo."""
    eff_embargo = max(MIN_EMBARGO_SESSIONS, int(embargo_sessions))
    if max_date_exclusive is not None and max_date_exclusive > verify_core.FINAL_OOS_START:
        raise ValueError(
            f"OOS_SEAL_VIOLATION: max_date_exclusive {max_date_exclusive!r} exceeds "
            f"FINAL_OOS_START {verify_core.FINAL_OOS_START!r}"
        )
    else:
        pass
    eff_cutoff = (
        verify_core.FINAL_OOS_START
        if max_date_exclusive is None
        else min(max_date_exclusive, verify_core.FINAL_OOS_START)
    )

    rets_mat = _to_f64_2d(returns_2d)
    n_input = len(dates)
    n_assets = len(symbols)
    if track not in ("cross_sectional", "time_series"):
        return _empty_fail_result(
            expression=str(expression),
            dev_cutoff=eff_cutoff,
            embargo=eff_embargo,
            n_input=n_input,
            n_used=0,
            n_assets=n_assets,
            reason="invalid_track",
        )
    else:
        pass
    if rets_mat.ndim != 2 or rets_mat.shape != (n_input, n_assets):
        return _empty_fail_result(
            expression=str(expression),
            dev_cutoff=eff_cutoff,
            embargo=eff_embargo,
            n_input=n_input,
            n_used=0,
            n_assets=n_assets,
            reason="shape_mismatch",
            eval_track=track,
        )
    else:
        pass

    try:
        parsed = parse_factor_expression(expression)
    except FactorExpressionError as exc:
        return _empty_fail_result(
            expression=str(expression),
            dev_cutoff=eff_cutoff,
            embargo=eff_embargo,
            n_input=n_input,
            n_used=0,
            n_assets=n_assets,
            reason=f"invalid_expression: {exc}",
        )

    # Validate strict ISO YYYY-MM-DD format and strictly ascending chronological order.
    prev_date: str | None = None
    for d_str in dates:
        try:
            iso_ok = len(d_str) == 10 and date.fromisoformat(d_str).isoformat() == d_str
        except ValueError:
            iso_ok = False
        if not iso_ok:
            return _empty_fail_result(
                expression=parsed.source,
                dev_cutoff=eff_cutoff,
                embargo=eff_embargo,
                n_input=n_input,
                n_used=0,
                n_assets=n_assets,
                reason="invalid_dates",
                ast_depth=parsed.depth,
                ast_nodes=parsed.node_count,
            )
        elif prev_date is not None and d_str <= prev_date:
            return _empty_fail_result(
                expression=parsed.source,
                dev_cutoff=eff_cutoff,
                embargo=eff_embargo,
                n_input=n_input,
                n_used=0,
                n_assets=n_assets,
                reason="unsorted_dates",
                ast_depth=parsed.depth,
                ast_nodes=parsed.node_count,
            )
        else:
            prev_date = d_str

    # Physical hard truncation: drop all dates >= eff_cutoff AND trailing eff_embargo sessions.
    keep_idx = [i for i, d_str in enumerate(dates) if d_str < eff_cutoff]
    if len(keep_idx) <= eff_embargo:
        return _empty_fail_result(
            expression=parsed.source,
            dev_cutoff=eff_cutoff,
            embargo=eff_embargo,
            n_input=n_input,
            n_used=0,
            n_assets=n_assets,
            reason="insufficient_obs",
            ast_depth=parsed.depth,
            ast_nodes=parsed.node_count,
        )
    else:
        pass
    keep_idx = keep_idx[: len(keep_idx) - eff_embargo]
    idx_arr = np.asarray(keep_idx, dtype=np.int64)
    trunc_dates = [dates[i] for i in keep_idx]
    trunc_rets = rets_mat[idx_arr]
    n_used = len(trunc_dates)
    min_needed = max(60, max(decay_horizons, default=21) + MIN_TS_OBS)
    if n_used < min_needed:
        return _empty_fail_result(
            expression=parsed.source,
            dev_cutoff=eff_cutoff,
            embargo=eff_embargo,
            n_input=n_input,
            n_used=n_used,
            n_assets=n_assets,
            reason="insufficient_obs",
            ast_depth=parsed.depth,
            ast_nodes=parsed.node_count,
        )
    else:
        pass

    if prices_2d is not None:
        raw_p = _to_f64_2d(prices_2d)
        if raw_p.shape != (n_input, n_assets):
            return _empty_fail_result(
                expression=parsed.source,
                dev_cutoff=eff_cutoff,
                embargo=eff_embargo,
                n_input=n_input,
                n_used=n_used,
                n_assets=n_assets,
                reason="prices_shape_mismatch",
                ast_depth=parsed.depth,
                ast_nodes=parsed.node_count,
            )
        else:
            trunc_prices = raw_p[idx_arr]
    else:
        trunc_prices = _returns_to_price_index_2d(trunc_rets)

    # Truncate benchmarks to identical indices strictly before computing anything.
    bench_rets_trunc: dict[str, np.ndarray] = {}
    bench_prices_trunc: dict[str, np.ndarray] = {}
    if benchmark_returns is not None:
        for b_sym, b_raw in benchmark_returns.items():
            b_arr = _to_f64_1d(b_raw)
            if int(b_arr.size) != n_input:
                continue
            else:
                pass
            b_key = b_sym.strip().upper()
            b_slice = b_arr[idx_arr]
            bench_rets_trunc[b_key] = b_slice
            bench_prices_trunc[b_key] = _returns_to_price_index_1d(b_slice)
    else:
        pass
    for col_i, sym in enumerate(symbols):
        s_key = sym.strip().upper()
        if s_key in DEFAULT_BENCHMARKS and s_key not in bench_rets_trunc:
            bench_rets_trunc[s_key] = trunc_rets[:, col_i]
            bench_prices_trunc[s_key] = trunc_prices[:, col_i]
        else:
            pass

    signal = evaluate_factor_expression(
        parsed,
        trunc_prices,
        symbols=symbols,
        bench_prices_by_symbol=bench_prices_trunc,
    )
    if not bool(np.any(np.isfinite(signal))):
        return _empty_fail_result(
            expression=parsed.source,
            dev_cutoff=eff_cutoff,
            embargo=eff_embargo,
            n_input=n_input,
            n_used=n_used,
            n_assets=n_assets,
            reason="all_nan_signal",
            ast_depth=parsed.depth,
            ast_nodes=parsed.node_count,
        )
    else:
        pass

    by_h: dict[str, HorizonStats] = {}
    for h in sorted(set(horizons) | set(decay_horizons)):
        by_h[str(h)] = _compute_horizon_stats(signal, trunc_rets, h)

    primary_stats = [by_h[str(h)] for h in horizons if str(h) in by_h]
    n_horizons_tested = len(primary_stats)
    selected_hs: HorizonStats | None = None

    if track == "time_series":
        ts_cands = [
            hs
            for hs in primary_stats
            if hs.ts_ic_mean is not None or hs.ts_ic_hac_t_stat is not None
        ]
        if ts_cands:
            both_pass_ts = [
                hs
                for hs in ts_cands
                if (hs.ts_ic_mean is not None and abs(hs.ts_ic_mean) >= 0.025)
                and (hs.ts_ic_hac_t_stat is not None and hs.ts_ic_hac_t_stat > 1.5)
            ]
            pool_ts = both_pass_ts if both_pass_ts else ts_cands
            selected_hs = max(
                pool_ts,
                key=lambda hs: (
                    hs.ts_ic_hac_t_stat if hs.ts_ic_hac_t_stat is not None else -math.inf,
                    abs(hs.ts_ic_mean or 0.0),
                ),
            )
        else:
            selected_hs = None
    else:
        cs_cands = [
            hs for hs in primary_stats if hs.rank_ic_mean is not None or hs.rank_ic_ir is not None
        ]
        if cs_cands:
            both_pass_cs = [
                hs
                for hs in cs_cands
                if (hs.rank_ic_mean is not None and abs(hs.rank_ic_mean) >= 0.03)
                and (hs.rank_ic_ir is not None and hs.rank_ic_ir >= 0.40)
            ]
            pool_cs = both_pass_cs if both_pass_cs else cs_cands
            selected_hs = max(
                pool_cs,
                key=lambda hs: (
                    hs.rank_ic_ir if hs.rank_ic_ir is not None else -math.inf,
                    abs(hs.rank_ic_mean or 0.0),
                ),
            )
        else:
            selected_hs = None

    if selected_hs is not None:
        selected_horizon: int | None = selected_hs.horizon
        rank_ic_mean = selected_hs.rank_ic_mean
        rank_ic_ir = selected_hs.rank_ic_ir
        ts_ic_mean = selected_hs.ts_ic_mean
        ts_ic_hac_t_stat = selected_hs.ts_ic_hac_t_stat
    else:
        selected_horizon = None
        rank_ic_mean = None
        rank_ic_ir = None
        ts_ic_mean = None
        ts_ic_hac_t_stat = None

    ic_decay: dict[str, float | None] = {}
    for h in decay_horizons:
        hs = by_h[str(h)]
        if track == "time_series":
            ic_decay[str(h)] = hs.ts_ic_mean if hs.ts_ic_mean is not None else hs.rank_ic_mean
        else:
            ic_decay[str(h)] = hs.rank_ic_mean if hs.rank_ic_mean is not None else hs.ts_ic_mean

    lag1_autocorr = _compute_lag1_autocorr(signal)
    mimic_rets, mimic_net_rets, mimic_turnover_ann = _compute_mimic_portfolio(
        signal, trunc_rets, track=track
    )

    # Align registry signals to truncated indices if full-length matrices were supplied.
    reg_sig_trunc: dict[str, np.ndarray] | None = None
    if registry_signals is not None:
        reg_sig_trunc = {}
        for rk, rraw in registry_signals.items():
            rmat = _to_f64_2d(rraw)
            if rmat.shape == (n_input, n_assets):
                reg_sig_trunc[rk] = rmat[idx_arr]
            elif rmat.shape == (n_used, n_assets):
                reg_sig_trunc[rk] = rmat
            else:
                pass
    else:
        pass
    max_corr = _compute_max_registry_corr(signal, mimic_rets, reg_sig_trunc, registry_returns)

    # HAC alpha OLS:
    # - `cross_sectional`: FIXED construction — horizon-aligned non-overlapping EW quintile
    #   L/S portfolio regressed strictly on `EW-universe + SPY` ONLY with Newey-West lag = h
    #   (never regress on ETFs inside the panel at daily mismatch).
    # - `time_series`: causal RMS-scaled non-demeaned portfolio vs benchmark returns.
    cs_ic_hac_t: float | None = None
    proto_v1_passed = False
    proto_v1_verdict: str | None = None
    proto_v1_fail: tuple[str, ...] = ()

    if track == "cross_sectional":
        eff_h = int(selected_horizon) if selected_horizon is not None else int(horizons[0])
        eff_cost_bps = (
            csf.TIER_A_ONE_WAY_COST_BPS if n_assets < 100 else csf.TIER_B_ONE_WAY_COST_BPS
        )
        active_rows = np.flatnonzero(np.sum(np.isfinite(signal), axis=1) >= 2)
        if active_rows.size > 0 and n_used > eff_h + 1:
            reb_idx = list(range(int(active_rows[0]), n_used - 1, eff_h))
            sig_reb = signal[np.asarray(reb_idx, dtype=np.int64)]
            cs_gross, cs_net, _, cs_turns, _ = csf.build_quintile_ls_daily_series(
                sig_reb,
                reb_idx,
                trunc_rets,
                rebalance_step=eff_h,
                one_way_cost_bps=eff_cost_bps,
            )
            spy_arr = bench_rets_trunc.get("SPY")
            ols_res = csf.regress_ew_and_spy(cs_gross, trunc_rets, spy_arr, hac_lag=eff_h)
            ols_net_res = csf.regress_ew_and_spy(cs_net, trunc_rets, spy_arr, hac_lag=eff_h)
            if cs_turns:
                mimic_turnover_ann = _finite(
                    float(np.mean(cs_turns)) * (_TRADING_DAYS / float(eff_h))
                )
            else:
                mimic_turnover_ann = None
            cs_ic_seq: list[float] = []
            fwd_sel = csf.compute_forward_cum_returns(trunc_rets, eff_h)
            for t_r in reb_idx:
                if t_r + eff_h >= n_used:
                    continue
                else:
                    pass
                ic_r = csf._spearman_safe(signal[t_r], fwd_sel[t_r], min_obs=MIN_CS_ASSETS)
                if ic_r is not None:
                    cs_ic_seq.append(ic_r)
                else:
                    pass
            cs_ic_hac_t = csf._newey_west_mean_t(cs_ic_seq, lag=1)
            # Run full factor-proto-v1 with stricter AST-mined HAC-t >= 3.0 bar.
            proto_res = csf.evaluate_cs_factor_proto_v1(
                parsed.source[:64],
                trunc_dates,
                symbols,
                signal,
                trunc_rets,
                tier="A" if n_assets < 100 else "B",
                spy_returns=spy_arr,
                rebalance_step=eff_h,
                one_way_cost_bps=eff_cost_bps,
                is_ast_mined=True,
                max_date_exclusive=eff_cutoff,
                embargo_sessions=eff_embargo,
                _already_embargoed_dev_only=True,
            )
            proto_v1_verdict = proto_res.verdict
            proto_v1_passed = proto_res.verdict in ("promoted", "diagnostic_pass")
            proto_v1_fail = proto_res.fail_reasons
        else:
            ols_res = None
            ols_net_res = None
    else:
        ols_facs: dict[str, np.ndarray] = {}
        for b_name in DEFAULT_BENCHMARKS:
            if b_name in bench_rets_trunc:
                ols_facs[b_name] = bench_rets_trunc[b_name]
            else:
                pass
        if not ols_facs:
            ols_facs = dict(bench_rets_trunc)
        else:
            pass
        if ols_facs:
            joint_ok = np.isfinite(mimic_rets) & np.isfinite(mimic_net_rets)
            for b_arr in ols_facs.values():
                joint_ok = joint_ok & np.isfinite(b_arr)
            y_ols = mimic_rets[joint_ok]
            y_net_ols = mimic_net_rets[joint_ok]
            f_ols = {k: v[joint_ok] for k, v in ols_facs.items()}
            ols_res = qm.compute_factor_ols(y_ols, f_ols)
            ols_net_res = qm.compute_factor_ols(y_net_ols, f_ols)
        else:
            ols_res = None
            ols_net_res = None

    # Pass criteria gates evaluated coherently at `selected_horizon`.
    if track == "time_series":
        ic_mag_ok = ts_ic_mean is not None and abs(ts_ic_mean) >= 0.025
        ir_ok = ts_ic_hac_t_stat is not None and ts_ic_hac_t_stat > 1.5
    else:
        ic_mag_ok = rank_ic_mean is not None and abs(rank_ic_mean) >= 0.03
        ir_ok = rank_ic_ir is not None and rank_ic_ir >= 0.40
    autocorr_ok = lag1_autocorr is not None and lag1_autocorr >= 0.70
    ic_d1 = ic_decay.get("1")
    ic_d5 = ic_decay.get("5")
    if ic_d1 is not None and math.isfinite(ic_d1):
        decay_ok = ic_d5 is not None and math.isfinite(ic_d5) and abs(ic_d5) >= 0.5 * abs(ic_d1)
    else:
        decay_ok = True
    orth_ok = True if max_corr is None else (max_corr < 0.70)
    if (
        ols_net_res is not None
        and ols_net_res.valid
        and ols_net_res.missing_reason != "collinear_factors"
    ):
        hac_alpha_net_t = ols_net_res.alpha_t_stat_hac
    else:
        hac_alpha_net_t = None
    if track == "cross_sectional":
        hac_alpha_ok = (
            hac_alpha_net_t is not None and hac_alpha_net_t >= csf.PROTO_MIN_QSPREAD_HAC_T
        )
    elif ols_res is not None and ols_res.valid and ols_res.missing_reason != "collinear_factors":
        hac_alpha_ok = ols_res.alpha_t_stat_hac is not None and ols_res.alpha_t_stat_hac > 1.5
    else:
        hac_alpha_ok = False

    checks = {
        "ic_mag_ok": bool(ic_mag_ok),
        "rank_ic_ir_ok": bool(ir_ok),
        "autocorr_ok": bool(autocorr_ok),
        "decay_ok": bool(decay_ok),
        "orthogonality_ok": bool(orth_ok),
        "hac_alpha_ok": bool(hac_alpha_ok),
    }
    failed = tuple(name for name, ok in checks.items() if not ok)

    return FactorScreenResult(
        valid=True,
        passed=len(failed) == 0,
        missing_reason=None,
        expression=parsed.source,
        ast_depth=parsed.depth,
        ast_nodes=parsed.node_count,
        dev_cutoff=eff_cutoff,
        embargo_sessions=eff_embargo,
        n_sessions_input=n_input,
        n_sessions_used=n_used,
        n_assets=n_assets,
        start_date=trunc_dates[0],
        end_date=trunc_dates[-1],
        by_horizon={str(h): by_h[str(h)] for h in horizons if str(h) in by_h},
        rank_ic_mean=rank_ic_mean,
        rank_ic_ir=rank_ic_ir,
        ts_ic_mean=ts_ic_mean,
        ic_decay=ic_decay,
        lag1_autocorr=lag1_autocorr,
        max_corr_registry=max_corr,
        hac_alpha_ann_pct=ols_res.alpha_ann_pct if ols_res is not None else None,
        hac_alpha_t_stat=ols_res.alpha_t_stat_hac if ols_res is not None else None,
        hac_alpha_p_value=ols_res.alpha_p_value_hac if ols_res is not None else None,
        ols_r_squared=ols_res.r_squared if ols_res is not None else None,
        ols_condition_number=ols_res.condition_number if ols_res is not None else None,
        ols_valid=bool(ols_res.valid) if ols_res is not None else False,
        ols_missing_reason=(
            ols_res.missing_reason if ols_res is not None else "missing_benchmarks"
        ),
        checks=checks,
        failed_reasons=failed,
        mimic_dates=tuple(trunc_dates),
        mimic_returns=tuple(_finite(float(v)) for v in mimic_rets.tolist()),
        selected_horizon=selected_horizon,
        n_horizons_tested=n_horizons_tested,
        eval_track=track,
        ts_ic_hac_t_stat=ts_ic_hac_t_stat,
        mimic_turnover_ann=mimic_turnover_ann,
        hac_alpha_net_t_stat=hac_alpha_net_t,
        cs_ic_hac_t_stat=cs_ic_hac_t,
        proto_v1_passed=proto_v1_passed,
        proto_v1_verdict=proto_v1_verdict,
        proto_v1_fail_reasons=proto_v1_fail,
    )
