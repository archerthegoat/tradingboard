"""Deterministic validation, canonical hash, and orthogonality tests for `strategy_spec.py`."""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from app.domain import strategy_spec as sp

SPEC_HASH_A = "a" * 64
SPEC_HASH_B = "b" * 64
SPEC_HASH_C = "c" * 64


def _base_spec_dict(**overrides) -> dict:
    spec: dict = {
        "schema_version": "strategy/1",
        "name": "合成趋势示例策略",
        "description": "使用合成宽基 ETF 演示趋势暴露阶梯。",
        "category": "trend_following",
        "objective_enum": "risk_adjusted",
        "return_basis": "total_return",
        "universe": {"symbols": ["ETF_BROAD"]},
        "regime": {
            "mode": "signal",
            "signal": {
                "type": "primitive",
                "kind": "close_above_sma",
                "symbol": "ETF_BROAD",
                "window": 200,
            },
            "exposure_ladder": [0.0, 1.0],
        },
        "hysteresis": {"persist_days": 2, "min_hold_days": 5, "cooldown_days": 3},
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
    spec.update(overrides)
    return spec


def test_strategy_spec_is_pure_stdlib_zero_pydantic():
    """`domain/strategy_spec.py` must import zero Pydantic/pandas/numpy/I/O packages."""
    path = Path(__file__).resolve().parents[1] / "app" / "domain" / "strategy_spec.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    forbidden = {"pydantic", "pandas", "numpy", "sqlite3", "httpx", "fastapi", "os", "pathlib"}
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                if top in forbidden:
                    found.add(top)
                else:
                    pass
        elif isinstance(node, ast.ImportFrom) and node.module:
            top = node.module.split(".")[0]
            if top in forbidden:
                found.add(top)
            else:
                pass
        else:
            pass
    assert found == set()


def test_parse_valid_spec_and_display_fields_excluded_from_hash():
    s1 = sp.parse_strategy_spec(_base_spec_dict())
    s2 = sp.parse_strategy_spec(
        _base_spec_dict(
            name="不同展示名称",
            description="不同说明文本",
            category="custom",
        )
    )
    assert s1.spec_hash() == s2.spec_hash()
    assert len(s1.spec_hash()) == 64
    assert sp.format_sha256_prefixed(s1.spec_hash()) == f"sha256:{s1.spec_hash()}"
    assert s1.exposure_is_discrete_ladder is True
    assert s1.max_lookback_sessions() == 199
    assert s1.warmup_sessions() == 199
    assert s1.effective_embargo_sessions() == 21
    assert sp.effective_embargo_sessions_for_protocol(s1, "strategy-proto-v1.0") == 199

    # Changing objective_enum or return_basis MUST change spec_hash.
    s_dd = sp.parse_strategy_spec(_base_spec_dict(objective_enum="drawdown"))
    assert s_dd.spec_hash() != s1.spec_hash()

    s_pr = sp.parse_strategy_spec(
        _base_spec_dict(
            return_basis="price_return_only",
            execution={"fill_convention": "next_open", "cash_yield": "none"},
        )
    )
    assert s_pr.spec_hash() != s1.spec_hash()


def test_commutative_hash_invariance_prevents_409_and_peek_escape():
    """Reordering commutative nodes (`and`/`or`/`k_of_n`/`vote_ladder`/`universe`) yields
    the exact same `spec_hash`, and single-asset `$leg` normalizes to its concrete symbol."""
    p_sma = {"type": "primitive", "kind": "close_above_sma", "symbol": "ETF_BROAD", "window": 50}
    p_ts = {"type": "primitive", "kind": "tsmom", "symbol": "ETF_BROAD", "lookback": 63}
    p_vol = {
        "type": "primitive",
        "kind": "realized_vol",
        "symbol": "ETF_BROAD",
        "window": 20,
        "op": "lt",
        "threshold_pct": 25,
    }
    a = sp.parse_strategy_spec(
        _base_spec_dict(
            universe={"symbols": ["ETF_B", "ETF_A"]},
            sizing={"mode": "equal_weight", "max_single_weight": 0.50},
            regime={
                "mode": "signal",
                "signal": {
                    "type": "combine",
                    "op": "k_of_n",
                    "k": 2,
                    "children": [p_sma, p_ts, p_vol],
                },
                "exposure_ladder": [0.0, 1.0],
            },
        )
    )
    b = sp.parse_strategy_spec(
        _base_spec_dict(
            universe={"symbols": ["etf_a", "etf_b"]},
            sizing={"mode": "equal_weight", "max_single_weight": 0.5},
            regime={
                "mode": "signal",
                "signal": {
                    "type": "combine",
                    "op": "k_of_n",
                    "k": 2,
                    "children": [p_vol, p_sma, p_ts],
                },
                "exposure_ladder": [0, 1],
            },
        )
    )
    assert a.spec_hash() == b.spec_hash()
    assert a.universe.symbols == ("ETF_A", "ETF_B")

    # Single-asset $leg vs explicit symbol in regime must hash identically.
    s_leg = sp.parse_strategy_spec(
        _base_spec_dict(
            regime={
                "mode": "signal",
                "signal": {
                    "type": "primitive",
                    "kind": "close_above_sma",
                    "symbol": "$leg",
                    "window": 200,
                },
                "exposure_ladder": [0.0, 1.0],
            }
        )
    )
    s_sym = sp.parse_strategy_spec(_base_spec_dict())
    assert s_leg.spec_hash() == s_sym.spec_hash()

    # Vote ladder permutation invariance.
    v1 = sp.parse_strategy_spec(
        _base_spec_dict(
            regime={
                "mode": "vote_ladder",
                "votes": [p_sma, p_ts, p_vol],
                "exposure_ladder": [0.0, 0.35, 0.70, 1.0],
            }
        )
    )
    v2 = sp.parse_strategy_spec(
        _base_spec_dict(
            regime={
                "mode": "vote_ladder",
                "votes": [p_vol, p_sma, p_ts],
                "exposure_ladder": [0.0, 0.35, 0.70, 1.0],
            }
        )
    )
    assert v1.spec_hash() == v2.spec_hash()


def test_json_boundary_traps_duplicate_keys_nan_inf_and_size_cap():
    raw_dup = '{"schema_version": "strategy/1", "schema_version": "strategy/1"}'
    with pytest.raises(sp.StrategySpecError, match="duplicate_json_key"):
        sp.parse_strategy_spec_json(raw_dup)

    raw_nan = json.dumps(_base_spec_dict()).replace("1.0", "NaN", 1)
    with pytest.raises(sp.StrategySpecError, match="non_finite_json_constant"):
        sp.parse_strategy_spec_json(raw_nan)

    raw_inf = json.dumps(_base_spec_dict()).replace("1.0", "Infinity", 1)
    with pytest.raises(sp.StrategySpecError, match="non_finite_json_constant"):
        sp.parse_strategy_spec_json(raw_inf)

    raw_overflow = json.dumps(_base_spec_dict()).replace("1.0", "1e309", 1)
    with pytest.raises(sp.StrategySpecError, match="non_finite_json_float"):
        sp.parse_strategy_spec_json(raw_overflow)

    # Hostile inputs MUST all wrap cleanly into StrategySpecError (never Overflow/Recursion/Unicode)
    huge_int_spec = _base_spec_dict()
    huge_int_spec["execution"]["commission_bps"] = 10**400
    with pytest.raises(sp.StrategySpecError, match="numeric overflow"):
        sp.parse_strategy_spec(huge_int_spec)

    with pytest.raises(sp.StrategySpecError, match="invalid_json"):
        sp.parse_strategy_spec_json("[" * 30_000)

    with pytest.raises(sp.StrategySpecError, match="invalid_json"):
        sp.parse_strategy_spec_json('{"x": ' + ("9" * 20_000) + "}")

    with pytest.raises(sp.StrategySpecError, match="invalid_utf8"):
        sp.parse_strategy_spec_json('{"name": "\ud800"}')

    big_payload = " " * (sp.MAX_SPEC_BYTES + 1)
    with pytest.raises(sp.StrategySpecError, match="spec_too_large"):
        sp.parse_strategy_spec_json(big_payload)


def test_strict_schema_rejections_unknown_keys_bool_int_coarse_grid_and_banned_words():
    # Unknown top-level key
    with pytest.raises(sp.StrategySpecError, match="unknown key"):
        sp.parse_strategy_spec({**_base_spec_dict(), "rebalance_band": 0.05})

    # bool rejected where int expected
    bad_bool = _base_spec_dict()
    bad_bool["regime"]["signal"]["window"] = True
    with pytest.raises(sp.StrategySpecError, match="bool rejected"):
        sp.parse_strategy_spec(bad_bool)

    # Window out of [2, 2520]
    bad_win = _base_spec_dict()
    bad_win["regime"]["signal"]["window"] = 1
    with pytest.raises(sp.StrategySpecError, match="out of bounds"):
        sp.parse_strategy_spec(bad_win)

    # Off-grid exposure ladder rejected (anti-real-number-fitting)
    bad_ladder = _base_spec_dict()
    bad_ladder["regime"]["exposure_ladder"] = [0.0, 0.73]
    with pytest.raises(sp.StrategySpecError, match="coarse 0.05 grid"):
        sp.parse_strategy_spec(bad_ladder)

    # Off-grid k_atr rejected
    bad_katr = _base_spec_dict(stops={"mode": "atr_trail", "atr_window": 14, "k_atr": 2.75})
    with pytest.raises(sp.StrategySpecError, match="closed grid"):
        sp.parse_strategy_spec(bad_katr)

    # US3M requires total_return at parse time
    with pytest.raises(sp.StrategySpecError, match="total_return_required_for_cash_yield"):
        sp.parse_strategy_spec(_base_spec_dict(return_basis="price_return_only"))

    # Float > 10 decimals rejected
    bad_dec = _base_spec_dict(
        execution={
            "fill_convention": "next_open",
            "cash_yield": "US3M",
            "commission_bps": 1.12345678901,
        }
    )
    with pytest.raises(sp.StrategySpecError, match="exceeds 10 decimal"):
        sp.parse_strategy_spec(bad_dec)

    # Banned display words & local paths rejected, while enum identifiers like dip_buy pass
    ok_dip = sp.parse_strategy_spec(_base_spec_dict(objective_enum="dip_buy", category="dip_buy"))
    assert ok_dip.objective_enum == "dip_buy"

    with pytest.raises(sp.StrategySpecError, match="forbidden trading"):
        sp.parse_strategy_spec(_base_spec_dict(name="一键买入 SPY"))
    with pytest.raises(sp.StrategySpecError, match="forbidden trading/account"):
        sp.parse_strategy_spec(_base_spec_dict(description="Send order to broker account"))
    with pytest.raises(sp.StrategySpecError, match="local filesystem path"):
        sp.parse_strategy_spec(_base_spec_dict(description="Loaded from .local/secret.json"))

    # Multi-asset regime cannot use $leg
    with pytest.raises(sp.StrategySpecError, match="forbidden in multi-asset regime"):
        sp.parse_strategy_spec(
            _base_spec_dict(
                universe={"symbols": ["ETF_A", "ETF_B"]},
                sizing={"mode": "equal_weight", "max_single_weight": 0.5},
                regime={
                    "mode": "signal",
                    "signal": {
                        "type": "primitive",
                        "kind": "close_above_sma",
                        "symbol": "$leg",
                        "window": 50,
                    },
                    "exposure_ladder": [0.0, 1.0],
                },
            )
        )

    # Depth > 4 rejected
    deep: dict = {
        "type": "primitive",
        "kind": "close_above_sma",
        "symbol": "ETF_BROAD",
        "window": 20,
    }
    for _ in range(4):
        deep = {"type": "combine", "op": "not", "children": [deep]}
    with pytest.raises(sp.StrategySpecError, match="depth exceeds"):
        sp.parse_strategy_spec(
            _base_spec_dict(
                regime={"mode": "signal", "signal": deep, "exposure_ladder": [0.0, 1.0]}
            )
        )


def test_event_ref_cap_and_orthogonality_reject_in_vote_warn_in_and():
    def _ev_node(key: str, h: str) -> dict:
        return {
            "type": "primitive",
            "kind": "event_ref",
            "event_key": key,
            "event_version": "v1",
            "event_spec_hash": f"sha256:{h}",
            "events_version": "v2.1",
            "hold_days": 21,
        }

    # >2 event_refs rejected
    with pytest.raises(sp.StrategySpecError, match="at most 2 event_ref"):
        sp.parse_strategy_spec(
            _base_spec_dict(
                regime={
                    "mode": "vote_ladder",
                    "votes": [
                        _ev_node("evt_a", SPEC_HASH_A),
                        _ev_node("evt_b", SPEC_HASH_B),
                        _ev_node("evt_c", SPEC_HASH_C),
                    ],
                    "exposure_ladder": [0.0, 0.35, 0.70, 1.0],
                }
            )
        )

    meta = {
        "evt_vix_1": sp.EventOrthogonalityMeta(
            event_key="evt_vix_1",
            category="volatility_tail",
            hypothesis_family="vol_term",
            reading_roots=frozenset({"VOL_VIX"}),
        ),
        "evt_vix_2": sp.EventOrthogonalityMeta(
            event_key="evt_vix_2",
            category="custom",
            hypothesis_family="vol_spike",
            reading_roots=frozenset({"VOL_VIX"}),
        ),
        "evt_credit": sp.EventOrthogonalityMeta(
            event_key="evt_credit",
            category="credit_liquidity",
            hypothesis_family="hy_oas_widening",
            reading_roots=frozenset({"CREDIT"}),
        ),
        "evt_spx_dd": sp.EventOrthogonalityMeta(
            event_key="evt_spx_dd",
            category="breadth_rotation",
            hypothesis_family="spx_pullback",
            reading_roots=frozenset({"EQUITY_SPX"}),
        ),
    }

    # Orthogonal pair in k_of_n passes with 0 warnings
    orth_spec = sp.parse_strategy_spec(
        _base_spec_dict(
            regime={
                "mode": "signal",
                "signal": {
                    "type": "combine",
                    "op": "k_of_n",
                    "k": 1,
                    "children": [
                        _ev_node("evt_vix_1", SPEC_HASH_A),
                        _ev_node("evt_credit", SPEC_HASH_B),
                    ],
                },
                "exposure_ladder": [0.0, 1.0],
            }
        )
    )
    assert sp.check_strategy_orthogonality(orth_spec, meta) == ()

    # Collinear event pair in k_of_n MUST fail closed
    bad_vote = sp.parse_strategy_spec(
        _base_spec_dict(
            regime={
                "mode": "signal",
                "signal": {
                    "type": "combine",
                    "op": "k_of_n",
                    "k": 2,
                    "children": [
                        _ev_node("evt_vix_1", SPEC_HASH_A),
                        _ev_node("evt_vix_2", SPEC_HASH_B),
                    ],
                },
                "exposure_ladder": [0.0, 1.0],
            }
        )
    )
    with pytest.raises(sp.StrategySpecError, match="collinear_event_in_vote"):
        sp.check_strategy_orthogonality(bad_vote, meta)

    # Collinear event + SPY price primitive sharing EQUITY_SPX in vote_ladder MUST fail closed
    bad_prim_vote = sp.parse_strategy_spec(
        _base_spec_dict(
            universe={"symbols": ["SPY"]},
            regime={
                "mode": "vote_ladder",
                "votes": [
                    _ev_node("evt_spx_dd", SPEC_HASH_A),
                    {
                        "type": "primitive",
                        "kind": "drawdown_from_high",
                        "symbol": "SPY",
                        "window": 63,
                        "threshold_pct": -10,
                    },
                ],
                "exposure_ladder": [0.0, 0.50, 1.0],
            },
        )
    )
    with pytest.raises(sp.StrategySpecError, match="collinear_event_in_vote"):
        sp.check_strategy_orthogonality(bad_prim_vote, meta)

    # Same collinearity inside `and` is allowed with warning
    warn_and = sp.parse_strategy_spec(
        _base_spec_dict(
            regime={
                "mode": "signal",
                "signal": {
                    "type": "combine",
                    "op": "and",
                    "children": [
                        _ev_node("evt_vix_1", SPEC_HASH_A),
                        _ev_node("evt_vix_2", SPEC_HASH_B),
                    ],
                },
                "exposure_ladder": [0.0, 1.0],
            }
        )
    )
    warns = sp.check_strategy_orthogonality(warn_and, meta)
    assert len(warns) == 1
    assert warns[0].code == "collinear_event_warning"
    assert warns[0].shared_roots == ("VOL_VIX",)

    # Distinct entry + exit events are also counted against MAX_EVENT_REFS=2
    ev_with_exit = {
        **_ev_node("evt_vix_1", SPEC_HASH_A),
        "exit_event_ref": {
            "event_key": "evt_spx_dd",
            "event_version": "v1",
            "event_spec_hash": SPEC_HASH_C,
            "events_version": "v2.1",
        },
    }
    with pytest.raises(sp.StrategySpecError, match="distinct referenced events"):
        sp.parse_strategy_spec(
            _base_spec_dict(
                regime={
                    "mode": "signal",
                    "signal": {
                        "type": "combine",
                        "op": "and",
                        "children": [ev_with_exit, _ev_node("evt_credit", SPEC_HASH_B)],
                    },
                    "exposure_ladder": [0.0, 1.0],
                }
            )
        )


def test_perturbable_params_and_referenced_symbols():
    spec = sp.parse_strategy_spec(
        _base_spec_dict(
            universe={"symbols": ["ETF_A", "ETF_B"]},
            sizing={
                "mode": "vol_target",
                "max_single_weight": 0.6,
                "vol_window": 20,
                "target_vol_pct": 12,
            },
            stops={"mode": "fixed_dd_stop", "dd_threshold_pct": 15},
            selection={
                "rank_by_rel_strength_benchmark": "ETF_BENCH",
                "rank_window": 63,
                "top_k": 1,
            },
            regime={
                "mode": "signal",
                "signal": {
                    "type": "primitive",
                    "kind": "ema_cross",
                    "symbol": "ETF_A",
                    "fast": 10,
                    "slow": 50,
                },
                "exposure_ladder": [0.0, 1.0],
            },
        )
    )
    assert sp.referenced_symbols(spec) == ("ETF_A", "ETF_B", "ETF_BENCH")
    params = {p.path: p for p in sp.perturbable_params(spec)}
    assert params["regime.signal.fast"].minus_20_value == 8
    assert params["regime.signal.fast"].plus_20_value == 12
    assert params["sizing.vol_window"].minus_20_value == 16
    assert params["stops.dd_threshold_pct"].minus_20_value == 12
    assert params["stops.dd_threshold_pct"].plus_20_value == 18
