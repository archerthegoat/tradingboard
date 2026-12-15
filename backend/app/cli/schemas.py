"""Offline Draft 2020-12 JSON Schema builder and Markdown renderer for `tb schema`."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from app.cli.contracts import (
    COMMAND_LIST,
    COMPATIBILITY_POLICY,
    ENUM_REGISTRIES,
    ENVELOPE_VERSION,
    CommandContract,
    enum_codes,
    enum_entries,
    get_contract,
)
from app.cli.envelope import markdown_header, markdown_warnings, table

JSON_SCHEMA_DRAFT = "https://json-schema.org/draft/2020-12/schema"
ISO_DATE_PATTERN = r"^\d{4}-\d{2}-\d{2}$"


def _def_name(registry: str) -> str:
    return "".join(part.capitalize() for part in registry.split("_")) + "Enum"


def _coded_label_base() -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["code", "label"],
        "properties": {
            "code": {"type": "string", "pattern": "^[a-z][a-z0-9_]*$"},
            "label": {"type": "string", "minLength": 1},
        },
    }


def _enum_def(registry: str) -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["code", "label"],
        "properties": {
            "code": {"type": "string", "enum": enum_codes(registry)},
            "label": {"type": "string", "minLength": 1},
        },
        "x-enum-registry": registry,
        "x-enum-entries": enum_entries(registry),
    }


def _str(*, nullable: bool = False, enum: list[str] | None = None, **extra: Any) -> dict[str, Any]:
    node: dict[str, Any] = {"type": ["string", "null"] if nullable else "string"}
    if enum is not None:
        node["enum"] = [*enum, None] if nullable else list(enum)
    else:
        pass
    node.update(extra)
    return node


def _num(*, nullable: bool = False, **extra: Any) -> dict[str, Any]:
    node: dict[str, Any] = {"type": ["number", "null"] if nullable else "number"}
    node.update(extra)
    return node


def _int(*, nullable: bool = False, **extra: Any) -> dict[str, Any]:
    node: dict[str, Any] = {"type": ["integer", "null"] if nullable else "integer"}
    node.update(extra)
    return node


def _bool(*, nullable: bool = False, **extra: Any) -> dict[str, Any]:
    node: dict[str, Any] = {"type": ["boolean", "null"] if nullable else "boolean"}
    node.update(extra)
    return node


def _arr(item_schema: dict[str, Any], **extra: Any) -> dict[str, Any]:
    node: dict[str, Any] = {"type": "array", "items": item_schema}
    node.update(extra)
    return node


def _obj(
    properties: dict[str, dict[str, Any]],
    *,
    optional: set[str] | None = None,
    nullable: bool = False,
    additional: bool | dict[str, Any] = True,
    **extra: Any,
) -> dict[str, Any]:
    opt = optional or set()
    req = [k for k in properties if k not in opt]
    node: dict[str, Any] = {
        "type": ["object", "null"] if nullable else "object",
        "required": req,
        "properties": properties,
        "additionalProperties": additional,
    }
    node.update(extra)
    return node


def _enum_ref(
    registry: str,
    used: set[str],
    *,
    nullable: bool = False,
    **extra: Any,
) -> dict[str, Any]:
    used.add(registry)
    ref = {"$ref": f"#/$defs/{_def_name(registry)}"}
    if nullable:
        node: dict[str, Any] = {"anyOf": [ref, {"type": "null"}]}
    else:
        node = dict(ref)
    node.update(extra)
    return node


def _plumbing_summary_schema(used: set[str]) -> dict[str, Any]:
    return _obj(
        {
            "as_of": _str(nullable=True),
            "funding_state": _str(enum=enum_codes("funding_state")),
            "funding_state_enum": _enum_ref("funding_state", used),
            "sofr_iorb_bp": _num(nullable=True),
            "sofr_iorb_5d_median_bp": _num(nullable=True),
            "is_period_end_window": _bool(nullable=True),
            "srf_takeup_bn": _num(nullable=True),
            "rrp_buffer_bn": _num(nullable=True),
            "reserves_tn": _num(nullable=True),
            "baa10y_pct": _num(nullable=True),
            "anfci": _num(nullable=True),
            "nfci_leverage": _num(nullable=True),
            "evidence_status": _str(const="descriptive_only"),
            "predictive_validity": _str(const="NO-GO"),
            "methodology_version": _str(),
            "admin_rate_source": _str(nullable=True, enum=["IORB", "IOER"]),
            "period_end_ref_date": _str(nullable=True),
            "period_end_reason": _str(nullable=True),
            "obs_dates": {"type": "object", "additionalProperties": _str(nullable=True)},
            "reasons": _arr(_str()),
            "missing_inputs": _arr(_str()),
            "stale_inputs": _arr(_str()),
        }
    )


def _market_data_schema(used: set[str]) -> dict[str, Any]:
    exp = {"x-stability": "experimental"}
    environment = _obj(
        {
            "conclusion": _str(),
            "conclusion_enum": _enum_ref("risk_conclusion", used),
            "level": _str(enum=enum_codes("risk_state")),
            "level_enum": _enum_ref("risk_state", used),
            "stance": _str(nullable=True, **exp),
            "stance_enum": _enum_ref("market_stance", used, nullable=True, **exp),
            "sentiment": _str(),
            "sentiment_enum": _enum_ref("market_sentiment", used),
            "appetite": _str(),
            "appetite_enum": _enum_ref("market_appetite", used),
            "concentration": _str(),
            "concentration_enum": _enum_ref("market_concentration", used),
        }
    )
    episode_horizon_stats = _obj(
        {
            "horizon_days": _int(),
            "episodes": _int(),
            "median_return_pct": _num(nullable=True),
            "unconditional_median_return_pct": _num(nullable=True),
            "excess_median_return_pp": _num(nullable=True),
            "median_drawdown_pct": _num(nullable=True),
            "unconditional_median_drawdown_pct": _num(nullable=True),
            "excess_median_drawdown_pp": _num(nullable=True),
            "same_sign_rate_pct": _num(nullable=True),
            "status": _str(enum=enum_codes("episode_stats_status")),
            "status_enum": _enum_ref("episode_stats_status", used),
        },
        nullable=True,
    )
    summary = _obj(
        {
            "conclusion": _obj(
                {
                    "key": _str(enum=enum_codes("risk_conclusion")),
                    "name": _str(),
                    "level": _str(enum=enum_codes("risk_state")),
                    "level_enum": _enum_ref("risk_state", used),
                    "conclusion_enum": _enum_ref("risk_conclusion", used),
                    "note": _str(),
                    "since": _str(nullable=True),
                    "duration_days": _int(nullable=True),
                }
            ),
            "previous_conclusion": _str(nullable=True),
            "previous_conclusion_enum": _enum_ref("risk_conclusion", used, nullable=True),
            "channels": _arr(
                _obj(
                    {
                        "key": _str(enum=["trend", "volatility", "credit"]),
                        "title": _str(),
                        "state": _str(enum=enum_codes("risk_state")),
                        "state_enum": _enum_ref("risk_state", used),
                        "readings": _arr(_str()),
                    }
                )
            ),
            "previous_date": _str(nullable=True),
            "changes": _arr(
                _obj(
                    {
                        "label": _str(),
                        "before": _str(enum=enum_codes("risk_state")),
                        "before_enum": _enum_ref("risk_state", used),
                        "after": _str(enum=enum_codes("risk_state")),
                        "after_enum": _enum_ref("risk_state", used),
                    }
                )
            ),
            "sample_21": _int(nullable=True, **exp),
            "median_return_21": _num(nullable=True, **exp),
            "median_drawdown_21": _num(nullable=True, **exp),
            "sample_63": _int(nullable=True, **exp),
            "median_return_63": _num(nullable=True, **exp),
            "median_drawdown_63": _num(nullable=True, **exp),
            "episode_stats_21": episode_horizon_stats,
            "episode_stats_63": episode_horizon_stats,
        }
    )
    card = _obj(
        {
            "key": _str(),
            "label": _str(),
            "note": _str(),
            "risk_off": _str(nullable=True, enum=["up", "down"]),
            "unit": _str(enum=["", "%", "pp"]),
            "value": _num(nullable=True),
            "as_of": _str(nullable=True),
            "change_mode": _str(enum=["pct", "diff"]),
            "cadence": _str(enum=["daily", "weekly"]),
            "change_1d": _num(nullable=True),
            "change_1w": _num(nullable=True),
            "change_1m": _num(nullable=True),
            "state": _str(nullable=True, enum=enum_codes("risk_state")),
            "state_enum": _enum_ref("risk_state", used, nullable=True),
            "state_since": _str(nullable=True),
            "trend": _obj(
                {
                    "label": _str(),
                    "trend_enum": _enum_ref("market_trend", used),
                    "vs_ma50": _num(nullable=True),
                    "vs_ma200": _num(nullable=True),
                    "drawdown": _num(nullable=True),
                }
            ),
        }
    )
    return _obj(
        {
            "risk_version": _str(),
            "environment": environment,
            "summary": summary,
            "trend_benchmarks": _arr(
                _obj(
                    {
                        "symbol": _str(enum=["SPY", "QQQ"]),
                        "label": _str(),
                        "as_of": _str(nullable=True),
                        "close": _num(nullable=True),
                        "vs_ma200": _num(nullable=True),
                        "above_ma200": _bool(nullable=True),
                    }
                )
            ),
            "plumbing": _plumbing_summary_schema(used),
            "event_prompts": _arr(
                _obj(
                    {
                        "id": _int(),
                        "key": _str(),
                        "version": _int(),
                        "name": _str(),
                        "status": _str(enum=enum_codes("event_prompt_status")),
                        "status_enum": _enum_ref("event_prompt_status", used),
                        "triggered": _bool(),
                        "prompt": _str(),
                        "as_of": _str(nullable=True),
                        "data_as_of": _str(nullable=True),
                        "lagging_readings": _arr(_str()),
                        "sample_63": _int(nullable=True),
                        "median_return_63": _num(nullable=True),
                        "median_drawdown_63": _num(nullable=True),
                        "control_median_return_63": _num(nullable=True),
                        "control_median_drawdown_63": _num(nullable=True),
                        "invalidation_conditions": _arr(_str()),
                    }
                )
            ),
            "groups": _arr(_obj({"key": _str(), "title": _str(), "cards": _arr(card)})),
            "sectors": _arr(
                _obj(
                    {
                        "symbol": _str(),
                        "label": _str(),
                        "change_1w": _num(nullable=True),
                        "change_1m": _num(nullable=True),
                    }
                )
            ),
            "positioning": _obj(
                {
                    "note": _str(),
                    "rows": _arr(
                        _obj(
                            {
                                "symbol": _str(),
                                "label": _str(),
                                "net": _num(nullable=True),
                                "percentile": _num(nullable=True),
                                "crowd": _str(nullable=True),
                                "crowd_enum": _enum_ref("positioning_crowd", used, nullable=True),
                                "as_of": _str(nullable=True),
                            }
                        )
                    ),
                }
            ),
        }
    )


def _breadth_data_schema(used: set[str]) -> dict[str, Any]:
    ratio_item = _obj(
        {
            "key": _str(),
            "label": _str(),
            "group": _str(enum=enum_codes("ratio_group")),
            "group_enum": _enum_ref("ratio_group", used),
            "as_of": _str(nullable=True),
            "value": _num(nullable=True),
            "change_1d": _num(nullable=True),
            "change_1w": _num(nullable=True),
            "change_1m": _num(nullable=True),
            "above_ma50": _bool(nullable=True),
            "pct_1y": _num(nullable=True),
        }
    )
    return _obj(
        {
            "breadth_version": _str(),
            "survivor_bias_warning": _str(),
            "internal": _obj(
                {
                    "as_of": _str(nullable=True),
                    "coverage": _obj(
                        {
                            "total": _int(),
                            "aligned": _int(),
                            "coverage_pct": _num(),
                            "gate_pct": _num(),
                            "gate_passed": _bool(),
                            "gate_status_enum": _enum_ref("breadth_gate_status", used),
                            "gate_reason": _str(nullable=True),
                        }
                    ),
                    "above_ema20_pct": _num(nullable=True),
                    "above_ma50_pct": _num(nullable=True),
                    "above_ma200_pct": _num(nullable=True),
                    "new_high_52w": _int(nullable=True),
                    "new_low_52w": _int(nullable=True),
                    "net_new_high_52w": _int(nullable=True),
                    "eligible_ema20": _int(),
                    "eligible_ma50": _int(),
                    "eligible_ma200": _int(),
                    "eligible_52w": _int(),
                    "survivor_bias_warning": _str(),
                }
            ),
            "indices": _arr(
                _obj(
                    {
                        "symbol": _str(),
                        "label": _str(),
                        "as_of": _str(nullable=True),
                        "close": _num(nullable=True),
                        "change_1d": _num(nullable=True),
                        "change_1w": _num(nullable=True),
                        "change_1m": _num(nullable=True),
                        "vs_ma50": _num(nullable=True),
                        "vs_ma200": _num(nullable=True),
                    }
                )
            ),
            "divergence_ratios": _arr(ratio_item),
            "offense_defense": _arr(ratio_item),
        }
    )


def _volatility_data_schema(used: set[str]) -> dict[str, Any]:
    return _obj(
        {
            "volatility_version": _str(),
            "iv_curve": _obj(
                {
                    "regime": _str(enum=enum_codes("iv_curve_regime")),
                    "regime_enum": _enum_ref("iv_curve_regime", used),
                    "regime_note": _str(),
                    "points": _arr(
                        _obj(
                            {
                                "key": _str(),
                                "label": _str(),
                                "source": _str(),
                                "as_of": _str(nullable=True),
                                "value": _num(nullable=True),
                                "change_1d": _num(nullable=True),
                                "change_1w": _num(nullable=True),
                                "change_1m": _num(nullable=True),
                                "pct_1y": _num(nullable=True),
                                "pct_5y": _num(nullable=True),
                                "obs_count": _int(),
                            }
                        )
                    ),
                    "ratios": _arr(
                        _obj(
                            {
                                "key": _str(),
                                "label": _str(),
                                "as_of": _str(nullable=True),
                                "ratio": _num(nullable=True),
                                "spread": _num(nullable=True),
                                "inverted": _bool(nullable=True),
                                "pct_1y": _num(nullable=True),
                                "pct_5y": _num(nullable=True),
                                "obs_count": _int(),
                            }
                        )
                    ),
                }
            ),
            "gex": _obj(
                {
                    "available": _bool(),
                    "value": _num(nullable=True),
                    "as_of": _str(nullable=True),
                    "note": _str(),
                }
            ),
            "credit_liquidity": _arr(
                _obj(
                    {
                        "key": _str(),
                        "label": _str(),
                        "unit": _str(enum=["", "%", "pp"]),
                        "source": _str(),
                        "cadence": _str(enum=["daily", "weekly"]),
                        "change_mode": _str(enum=["pct", "diff"]),
                        "as_of": _str(nullable=True),
                        "value": _num(nullable=True),
                        "change_1d": _num(nullable=True),
                        "change_1w": _num(nullable=True),
                        "change_1m": _num(nullable=True),
                        "pct_1y": _num(nullable=True),
                    }
                )
            ),
            "funding_credit_leverage": _obj(
                {
                    "as_of": _str(nullable=True),
                    "methodology_version": _str(),
                    "evidence_status": _str(const="descriptive_only"),
                    "predictive_validity": _str(const="NO-GO"),
                    "summary": _plumbing_summary_schema(used),
                    "reserves_4w_change_tn": _num(nullable=True),
                    "reserves_13w_change_tn": _num(nullable=True),
                    "srf_takeup_days_252": _int(nullable=True),
                    "series": _arr(
                        _obj(
                            {
                                "key": _str(),
                                "label": _str(),
                                "unit": _str(),
                                "cadence": _str(enum=["daily", "weekly"]),
                                "source_ids": _arr(_str()),
                                "avail_rule": _str(),
                                "events_eligible": _bool(),
                                "obs_date": _str(nullable=True),
                                "available_date": _str(nullable=True),
                                "value": _num(nullable=True),
                                "change_1w": _num(nullable=True),
                                "change_1m": _num(nullable=True),
                                "expanding_percentile": _num(nullable=True),
                                "n_obs": _int(),
                                "history_start_observed": _str(nullable=True),
                                "percentile_status": _str(
                                    enum=enum_codes("plumbing_percentile_status")
                                ),
                                "percentile_status_enum": _enum_ref(
                                    "plumbing_percentile_status", used
                                ),
                                "freshness_status": _str(
                                    enum=enum_codes("plumbing_freshness_status")
                                ),
                                "freshness_status_enum": _enum_ref(
                                    "plumbing_freshness_status", used
                                ),
                                "expected_obs": _str(nullable=True),
                                "caveats": _arr(_str()),
                            }
                        )
                    ),
                    "balance_sheet_obs_date": _str(nullable=True),
                    "balance_sheet_note": _str(),
                    "balance_sheet_components": _arr(
                        _obj(
                            {
                                "key": _str(),
                                "label": _str(),
                                "basis": _str(enum=["wednesday_level", "week_average"]),
                                "unit": _str(const="tn_usd"),
                                "obs_date": _str(nullable=True),
                                "value": _num(nullable=True),
                            }
                        )
                    ),
                    "leverage_legend": _obj(
                        {
                            "series": _str(const="NFCILEVERAGE"),
                            "sign_state": _str(enum=enum_codes("leverage_sign_state")),
                            "sign_state_enum": _enum_ref("leverage_sign_state", used),
                            "positive_meaning": _str(),
                            "negative_meaning": _str(),
                            "zero_meaning": _str(),
                            "methodology_caveat": _str(),
                        }
                    ),
                    "caveats": _arr(_str()),
                }
            ),
            "etf_flow_proxy": _obj(
                {
                    "flow_kind": _str(const="block_active_flow_proxy"),
                    "label": _str(),
                    "disclaimer": _str(),
                    "connected": _bool(),
                    "rows": _arr(
                        _obj(
                            {
                                "symbol": _str(),
                                "label": _str(),
                                "flow_kind": _str(const="block_active_flow_proxy"),
                                "as_of": _str(nullable=True),
                                "large_in": _num(nullable=True),
                                "large_out": _num(nullable=True),
                                "large_net": _num(nullable=True),
                                "large_net_5d": _num(nullable=True),
                                "total_net": _num(nullable=True),
                                "large_share_pct": _num(nullable=True),
                                "sessions": _int(),
                            }
                        )
                    ),
                }
            ),
        }
    )


def _sectors_data_schema(used: set[str]) -> dict[str, Any]:
    stretch = _obj(
        {
            "as_of": _str(nullable=True),
            "stale": _bool(),
            "obs_days": _int(),
            "history_start": _str(nullable=True),
            "rank_basis_start": _str(nullable=True),
            "ext50_pct": _num(nullable=True),
            "ext50_pct_rank": _num(nullable=True),
            "ext50_obs": _int(),
            "ext200_pct": _num(nullable=True),
            "ext200_pct_rank": _num(nullable=True),
            "ext200_obs": _int(),
            "sigma_200d": _num(nullable=True),
            "sigma_200d_pct_rank": _num(nullable=True),
            "sigma_200d_obs": _int(),
            "rv20_pct": _num(nullable=True),
            "rv20_pct_rank": _num(nullable=True),
            "rv20_obs": _int(),
            "rv20_rv60_ratio": _num(nullable=True),
            "rel63_pct": _num(nullable=True),
            "rel63_as_of": _str(nullable=True),
            "rank_null_reason": _str(nullable=True, enum=enum_codes("stretch_null_reason")),
            "rank_null_reason_enum": _enum_ref("stretch_null_reason", used, nullable=True),
            "is_custom_basket": _bool(),
            "basket_caveat": _str(nullable=True),
            "evidence_status": _str(const="descriptive_only"),
        },
        nullable=True,
    )
    row = _obj(
        {
            "symbol": _str(),
            "label": _str(),
            "rel_1d": _num(nullable=True),
            "rel_1w": _num(nullable=True),
            "rel_1m": _num(nullable=True),
            "rel_3m": _num(nullable=True),
            "rel_6m": _num(nullable=True),
            "trend": _str(),
            "trend_enum": _enum_ref("market_trend", used),
            "drawdown": _num(nullable=True),
            "rvol_1d": _num(nullable=True),
            "rvol_5d": _num(nullable=True),
            "large_net": _num(nullable=True),
            "large_net_5d": _num(nullable=True),
            "flow_date": _str(nullable=True),
            "quadrant": _str(nullable=True),
            "quadrant_enum": _enum_ref("rrg_quadrant", used, nullable=True),
            "as_of": _str(nullable=True),
            "gap": _str(nullable=True),
            "stretch": stretch,
            "cluster": _str(nullable=True, enum=enum_codes("theme_cluster")),
            "cluster_enum": _enum_ref("theme_cluster", used, nullable=True),
            "weighting_mode": _str(enum=enum_codes("sector_weighting_mode")),
            "weighting_mode_enum": _enum_ref("sector_weighting_mode", used),
            "median_1w": _num(nullable=True),
            "median_1m": _num(nullable=True),
            "median_3m": _num(nullable=True),
            "skew_gap_1w": _num(nullable=True),
            "skew_gap_1m": _num(nullable=True),
            "hype_share_1w": _num(nullable=True),
            "is_local_hype": _bool(nullable=True),
            "spec_spread_1w": _num(nullable=True),
            "breadth_ema20_pct": _num(nullable=True),
            "breadth_sma50_pct": _num(nullable=True),
            "leader_count": _int(nullable=True),
            "spec_count": _int(nullable=True),
            "flow_coverage": _str(nullable=True),
        }
    )
    pullback_window = _obj(
        {
            "version": _str(),
            "active": _bool(),
            "phase": _str(enum=enum_codes("pullback_phase")),
            "phase_enum": _enum_ref("pullback_phase", used),
            "as_of": _str(nullable=True),
            "t_high": _str(nullable=True),
            "t_low": _str(nullable=True),
            "spx_drawdown_pct": _num(nullable=True),
            "spx_rebound_pct": _num(nullable=True),
            "spx_atr_pct": _num(nullable=True),
            "sessions_since_high": _int(nullable=True),
        }
    )
    return _obj(
        {
            "rrg_version": _str(),
            "stretch_version": _str(),
            "stretch_min_obs": _int(),
            "evidence_status": _str(const="descriptive_only"),
            "tier_version": _str(),
            "basket_version": _str(),
            "resilience_version": _str(),
            "tier_benchmark_status": _str(enum=enum_codes("tier_benchmark_status")),
            "tier_benchmark_status_enum": _enum_ref("tier_benchmark_status", used),
            "tier_benchmark_warning": _str(nullable=True),
            "pullback_window": pullback_window,
            "flows_connected": _bool(),
            "summary": _arr(
                _obj(
                    {
                        "key": _str(),
                        "label": _str(),
                        "note": _str(),
                        "change_1w": _num(nullable=True),
                        "above_ma50": _bool(nullable=True),
                    }
                )
            ),
            "groups": _arr(
                _obj({"key": _str(), "title": _str(), "computed": _int(), "rows": _arr(row)})
            ),
            "trails": _arr(
                _obj(
                    {
                        "symbol": _str(),
                        "label": _str(),
                        "group": _str(),
                        "period": _str(enum=["day", "week"]),
                        "quadrant": _str(),
                        "quadrant_enum": _enum_ref("rrg_quadrant", used),
                        "points": _arr(_obj({"date": _str(), "ratio": _num(), "momentum": _num()})),
                    }
                )
            ),
        }
    )


def _holdings_data_schema(used: set[str]) -> dict[str, Any]:
    return _obj(
        {
            "contains_personal_weights": _bool(const=False),
            "etf_count": _int(),
            "etfs": _arr(
                _obj(
                    {
                        "etf": _str(),
                        "as_of": _str(nullable=True),
                        "fetched_at": _str(nullable=True),
                        "constituent_count": _int(),
                        "weight_sum_pct": _num(),
                        "is_top_holdings_snapshot": _bool(),
                        "coverage_status_enum": _enum_ref("holdings_coverage_status", used),
                        "coverage_note": _str(),
                        "holdings": _arr(
                            _obj({"asset": _str(), "name": _str(nullable=True), "weight": _num()})
                        ),
                    }
                )
            ),
        }
    )


def _history_stats_schema() -> dict[str, Any]:
    return _obj(
        {
            "current": _num(nullable=True),
            "p20": _num(nullable=True),
            "median": _num(nullable=True),
            "p80": _num(nullable=True),
            "percentile_5y": _num(nullable=True),
            "sample_days": _int(),
        }
    )


def _valuation_facts_data_schema(used: set[str]) -> dict[str, Any]:
    rev_win = _obj(
        {
            "window_days": _int(),
            "baseline_date": _str(nullable=True),
            "baseline_eps": _num(nullable=True),
            "current_eps": _num(nullable=True),
            "change_pct": _num(nullable=True),
            "direction": _str(nullable=True),
            "direction_enum": _enum_ref("revision_direction", used, nullable=True),
        }
    )
    row = _obj(
        {
            "symbol": _str(),
            "name": _str(nullable=True),
            "sector": _str(nullable=True),
            "industry": _str(nullable=True),
            "as_of": _str(nullable=True),
            "data_date": _str(nullable=True),
            "currency": _str(nullable=True),
            "adr_note": _str(nullable=True),
            "suggested_model": _str(enum=enum_codes("business_model")),
            "suggested_model_enum": _enum_ref("business_model", used),
            "active_model": _str(enum=enum_codes("business_model")),
            "active_model_enum": _enum_ref("business_model", used),
            "model_label": _str(),
            "model_reason": _str(),
            "model_overridden": _bool(),
            "price": _num(nullable=True),
            "market_cap": _num(nullable=True),
            "enterprise_value": _num(nullable=True),
            "shares": _num(nullable=True),
            "net_debt": _num(nullable=True),
            "net_cash": _num(nullable=True),
            "fiscal_years": _arr(_str()),
            "eps_ttm": _num(nullable=True),
            "eps_fy1": _num(nullable=True),
            "eps_fy2": _num(nullable=True),
            "revenue_ttm": _num(nullable=True),
            "revenue_fy1": _num(nullable=True),
            "revenue_fy2": _num(nullable=True),
            "analysts_eps": _int(nullable=True),
            "analyst_target_low": _num(nullable=True),
            "analyst_target_median": _num(nullable=True),
            "analyst_target_high": _num(nullable=True),
            "eps_revisions": _obj(
                {
                    "fiscal_year_end": _str(nullable=True),
                    "rev_30d": rev_win,
                    "rev_90d": rev_win,
                    "note": _str(nullable=True),
                }
            ),
            "next_earnings": _str(nullable=True),
            "days_to_earnings": _int(nullable=True),
            "earnings_status": _str(enum=enum_codes("earnings_status")),
            "earnings_status_enum": _enum_ref("earnings_status", used),
            "ttm_pe": _num(nullable=True),
            "forward_pe_fy1": _num(nullable=True),
            "forward_pe_fy2": _num(nullable=True),
            "pe_5y": _history_stats_schema(),
            "reverse_dcf_growth_pct": _num(nullable=True),
            "discount_rate_pct": _num(nullable=True),
            "fcf_ttm": _num(nullable=True),
            "fcf_yield_pct": _num(nullable=True),
            "sbc_ttm": _num(nullable=True),
            "sbc_to_mcap_pct": _num(nullable=True),
            "sbc_to_fcf_pct": _num(nullable=True),
            "pb_now": _num(nullable=True),
            "book_value_per_share": _num(nullable=True),
            "pb_5y": _history_stats_schema(),
            "ps_now": _num(nullable=True),
            "ps_5y": _history_stats_schema(),
            "gross_margin_ttm_pct": _num(nullable=True),
            "gross_margin_5y_pct": _num(nullable=True),
            "normalized_net_margin_pct": _num(nullable=True),
            "normalized_pe": _num(nullable=True),
            "peak_low_pe_trap": _bool(),
            "peak_low_pe_trap_reason": _str(nullable=True),
            "ev_ntm_sales": _num(nullable=True),
            "ev_sales_ttm": _num(nullable=True),
            "revenue_yoy_pct": _num(nullable=True),
            "fcf_margin_pct": _num(nullable=True),
            "rule_of_40": _num(nullable=True),
            "ebitda_ttm": _num(nullable=True),
            "ev_ebitda_ttm": _num(nullable=True),
            "ocf_ttm": _num(nullable=True),
            "p_ocf_ttm": _num(nullable=True),
            "capex_to_revenue_pct": _num(nullable=True),
            "cash_and_st_investments": _num(nullable=True),
            "cash_runway_quarters": _num(nullable=True),
            "cash_runway_months": _num(nullable=True),
            "cash_runway_note": _str(nullable=True),
            "quality_4q": _obj(
                {
                    "quarters": _arr(
                        _obj(
                            {
                                "date": _str(),
                                "period": _str(nullable=True),
                                "revenue": _num(nullable=True),
                                "gross_margin_pct": _num(nullable=True),
                                "operating_cash_flow": _num(nullable=True),
                                "net_income": _num(nullable=True),
                                "cfo_to_net_income": _num(nullable=True),
                                "accounts_receivable": _num(nullable=True),
                                "revenue_yoy_pct": _num(nullable=True),
                                "ar_yoy_pct": _num(nullable=True),
                            }
                        )
                    ),
                    "gross_margin_trend": _str(nullable=True),
                    "gross_margin_trend_enum": _enum_ref("margin_trend", used, nullable=True),
                    "ttm_cfo_to_net_income": _num(nullable=True),
                    "cfo_quality_warning": _bool(),
                    "ar_outpacing_revenue_warning": _bool(),
                    "notes": _arr(_str()),
                }
            ),
            "price_bands": _obj(
                {
                    "primary_metric": _str(nullable=True, enum=enum_codes("price_band_metric")),
                    "primary_metric_enum": _enum_ref("price_band_metric", used, nullable=True),
                    "primary_label": _str(nullable=True),
                    "primary_p20_price": _num(nullable=True),
                    "primary_median_price": _num(nullable=True),
                    "primary_p80_price": _num(nullable=True),
                    "primary_percentile_5y": _num(nullable=True),
                    "primary_position_zone": _str(
                        nullable=True, enum=enum_codes("price_band_zone")
                    ),
                    "primary_position_zone_enum": _enum_ref("price_band_zone", used, nullable=True),
                    "primary_position_label": _str(nullable=True),
                    "primary_independent_quarters": _int(nullable=True),
                    "bands": _arr(
                        _obj(
                            {
                                "metric": _str(enum=enum_codes("price_band_metric")),
                                "metric_enum": _enum_ref("price_band_metric", used),
                                "label": _str(),
                                "is_primary": _bool(),
                                "current_multiple": _num(nullable=True),
                                "p20_multiple": _num(nullable=True),
                                "median_multiple": _num(nullable=True),
                                "p80_multiple": _num(nullable=True),
                                "percentile_5y": _num(nullable=True),
                                "p20_price": _num(nullable=True),
                                "median_price": _num(nullable=True),
                                "p80_price": _num(nullable=True),
                                "band_position_pct": _num(nullable=True),
                                "position_zone": _str(
                                    nullable=True, enum=enum_codes("price_band_zone")
                                ),
                                "position_zone_enum": _enum_ref(
                                    "price_band_zone", used, nullable=True
                                ),
                                "position_label": _str(nullable=True),
                                "independent_quarters": _int(),
                                "sample_days": _int(),
                                "na_ratio_pct": _num(nullable=True),
                                "suppressed": _bool(),
                                "suppression_reason": _str(nullable=True),
                                "basis_note": _str(nullable=True),
                            }
                        )
                    ),
                    "reference_note": _str(),
                }
            ),
            "reverse_dcf_range": _obj(
                {
                    "eligible": _bool(),
                    "ineligible_reason": _str(nullable=True),
                    "base_discount_rate_pct": _num(),
                    "base_terminal_growth_pct": _num(),
                    "base_implied_growth_pct": _num(nullable=True),
                    "min_implied_growth_pct": _num(nullable=True),
                    "max_implied_growth_pct": _num(nullable=True),
                    "sbc_adjusted_fcf_ttm": _num(nullable=True),
                    "sbc_adjusted_implied_growth_pct": _num(nullable=True),
                    "revenue_cagr_3y_pct": _num(nullable=True),
                    "expectation_gap_pp": _num(nullable=True),
                    "grid": _arr(
                        _obj(
                            {
                                "discount_rate_pct": _num(),
                                "terminal_growth_pct": _num(),
                                "implied_start_growth_pct": _num(nullable=True),
                            }
                        )
                    ),
                    "horizon_note": _str(),
                }
            ),
            "sector_context": _obj(
                {
                    "sector_etf": _str(nullable=True),
                    "sector_etf_label": _str(nullable=True),
                    "mapping_source": _str(nullable=True, enum=["spx_constituent", "gics_sector"]),
                    "as_of": _str(nullable=True),
                    "rrg_quadrant": _str(nullable=True),
                    "rrg_quadrant_enum": _enum_ref("rrg_quadrant", used, nullable=True),
                    "rs_ratio": _num(nullable=True),
                    "rs_momentum": _num(nullable=True),
                    "rel_1m_pct": _num(nullable=True),
                    "rel_3m_pct": _num(nullable=True),
                }
            ),
            "limitations": _arr(_str()),
            "facts_source": _str(nullable=True),
            "estimates_source": _str(nullable=True),
        }
    )
    return _obj(
        {
            "version": _str(),
            "risk_free": _num(nullable=True),
            "macro_context": _obj(
                {
                    "as_of": _str(nullable=True),
                    "real10y_level_pct": _num(nullable=True),
                    "real10y_as_of": _str(nullable=True),
                    "real10y_percentile_5y": _num(nullable=True),
                    "real10y_sample_days": _int(),
                    "risk_conclusion_key": _str(),
                    "risk_conclusion_label": _str(),
                    "risk_conclusion_enum": _enum_ref("risk_conclusion", used),
                    "risk_level": _str(enum=enum_codes("risk_state")),
                    "risk_level_enum": _enum_ref("risk_state", used),
                    "risk_duration_days": _int(nullable=True),
                }
            ),
            "earnings_coverage": _obj({"start": _str(), "end": _str()}, nullable=True),
            "rows": _arr(row),
        }
    )


def _valuation_calc_data_schema(used: set[str]) -> dict[str, Any]:
    return _obj(
        {
            "version": _str(),
            "symbol": _str(nullable=True),
            "method": _str(enum=enum_codes("calc_method")),
            "method_enum": _enum_ref("calc_method", used),
            "price": _num(),
            "implied_metric_name": _str(),
            "implied_metric_value": _num(nullable=True),
            "implied_metric_unit": _str(),
            "scenarios": _arr(
                _obj(
                    {
                        "case": _str(enum=enum_codes("scenario_case")),
                        "case_enum": _enum_ref("scenario_case", used),
                        "label": _str(),
                        "assumption": _num(),
                        "assumption_unit": _str(),
                        "target_price": _num(),
                        "upside_pct": _num(),
                    }
                )
            ),
            "sensitivity_row_axis": _str(),
            "sensitivity_col_axis": _str(),
            "sensitivity": _arr(
                _obj(
                    {
                        "row_label": _str(),
                        "row_value": _num(),
                        "bear_price": _num(),
                        "base_price": _num(),
                        "bull_price": _num(),
                    }
                )
            ),
            "stateless_notice": _str(),
        }
    )


def _dossier_body_schema(used: set[str], *, stored: bool) -> dict[str, Any]:
    authored_metric = _obj({"value": _num(), "as_of": _str(), "evidence": _str(nullable=True)})
    scenario_spec = _obj(
        {
            "probability": _num(),
            "multiple": _num(),
            "driver_value": _num(),
            "driver_label": _str(),
            "narrative": _str(),
            "declared_target": _num(nullable=True),
        }
    )
    props: dict[str, dict[str, Any]] = {
        "schema_version": _str(),
        "symbol": _str(),
        "title": _str(),
        "source_label": _str(),
        "research_as_of": _str(),
        "review_by": _str(),
        "business_model": _str(enum=enum_codes("business_model")),
        "business_model_enum": _enum_ref("business_model", used),
        "thesis": _obj(
            {
                "summary": _str(),
                "pillars": _arr(
                    _obj(
                        {
                            "id": _str(),
                            "title": _str(),
                            "detail": _str(),
                            "evidence": _arr(_str()),
                        }
                    )
                ),
                "variant_perception": _str(),
            }
        ),
        "runway": _obj(
            {
                "horizon_months": _int(enum=[12, 24, 36]),
                "drivers": _arr(
                    _obj(
                        {
                            "metric": _str(),
                            "label": _str(),
                            "current": _num(),
                            "target": _num(),
                            "unit": _str(enum=["%", "$", "x", "abs"]),
                            "by": _str(),
                            "evidence": _arr(_str()),
                        }
                    )
                ),
                "catalysts": _arr(
                    _obj(
                        {
                            "window_start": _str(),
                            "window_end": _str(),
                            "label": _str(),
                            "skew": _str(enum=enum_codes("dossier_catalyst_skew")),
                            "skew_enum": _enum_ref("dossier_catalyst_skew", used),
                            "links": _arr(_str(enum=enum_codes("scenario_case"))),
                            "evidence": _arr(_str()),
                        }
                    )
                ),
            }
        ),
        "peers": _obj(
            {
                "basis": _str(enum=enum_codes("calc_method")),
                "basis_enum": _enum_ref("calc_method", used),
                "rows": _arr(
                    _obj(
                        {
                            "symbol": _str(),
                            "role": _str(enum=enum_codes("dossier_peer_role")),
                            "role_enum": _enum_ref("dossier_peer_role", used),
                            "rationale": _str(),
                            "authored_metrics": {
                                "type": "object",
                                "additionalProperties": authored_metric,
                            },
                        }
                    )
                ),
            }
        ),
        "valuation": _obj(
            {
                "method": _str(enum=enum_codes("calc_method")),
                "method_enum": _enum_ref("calc_method", used),
                "target_horizon": _str(),
                "capital_structure": _str(enum=enum_codes("dossier_capital_structure")),
                "capital_structure_enum": _enum_ref("dossier_capital_structure", used),
                "pinned": _obj(
                    {
                        "net_debt": _num(nullable=True),
                        "shares": _num(nullable=True),
                        "as_of": _str(nullable=True),
                    },
                    nullable=True,
                ),
                "scenarios": _obj(
                    {"bear": scenario_spec, "base": scenario_spec, "bull": scenario_spec}
                ),
                "discount_rate": _num(nullable=True),
                "terminal_growth": _num(),
                "years": _int(),
            }
        ),
        "triggers": _arr(
            _obj(
                {
                    "id": _str(),
                    "effect": _str(enum=enum_codes("dossier_trigger_effect")),
                    "effect_enum": _enum_ref("dossier_trigger_effect", used),
                    "check": {
                        "anyOf": [
                            _obj(
                                {
                                    "kind": _str(const="metric"),
                                    "metric": _str(),
                                    "op": _str(),
                                    "value": {"type": ["number", "string"]},
                                }
                            ),
                            _obj({"kind": _str(const="manual"), "check_by": _str()}),
                        ]
                    },
                    "label": _str(),
                    "review_note": _str(),
                }
            )
        ),
        "evidence": _arr(
            _obj(
                {
                    "id": _str(),
                    "kind": _str(enum=enum_codes("dossier_evidence_kind")),
                    "kind_enum": _enum_ref("dossier_evidence_kind", used),
                    "title": _str(),
                    "publisher": _str(),
                    "as_of": _str(),
                    "url": _str(nullable=True),
                }
            )
        ),
        "limitations": _arr(_str()),
    }
    if stored:
        props.update(
            {
                "version": _int(),
                "status": _str(enum=enum_codes("dossier_status")),
                "status_enum": _enum_ref("dossier_status", used),
                "published_at": _str(),
                "price_at_publish": _num(nullable=True),
                "price_as_of_at_publish": _str(nullable=True),
                "content_sha256": _str(),
                "dossier_version": _str(),
            }
        )
    else:
        pass
    return _obj(props)


def _dossier_live_schema(used: set[str]) -> dict[str, Any]:
    target = _obj(
        {
            "target_price": _num(nullable=True),
            "upside_pct": _num(nullable=True),
            "declared_target": _num(nullable=True),
            "declared_mismatch_pct": _num(nullable=True),
        }
    )
    authored_metric = _obj({"value": _num(), "as_of": _str(), "evidence": _str(nullable=True)})
    resolved_cell = _obj(
        {
            "value": _num(nullable=True),
            "source": _str(enum=enum_codes("dossier_peer_metric_source")),
            "source_enum": _enum_ref("dossier_peer_metric_source", used),
            "as_of": _str(nullable=True),
        }
    )
    return _obj(
        {
            "as_of": _str(nullable=True),
            "price": _num(nullable=True),
            "targets": _obj({"bear": target, "base": target, "bull": target}),
            "prob_weighted": _obj(
                {"target_price": _num(nullable=True), "upside_pct": _num(nullable=True)}
            ),
            "range_position_pct": _num(nullable=True),
            "consensus_gap": _obj(
                {
                    "driver_label": _str(),
                    "author": _num(),
                    "consensus": _num(),
                    "gap_pct": _num(),
                    "source": _str(),
                },
                nullable=True,
            ),
            "triggers": _arr(
                _obj(
                    {
                        "id": _str(),
                        "effect": _str(enum=enum_codes("dossier_trigger_effect")),
                        "effect_enum": _enum_ref("dossier_trigger_effect", used),
                        "label": _str(),
                        "review_note": _str(),
                        "kind": _str(enum=["metric", "manual"]),
                        "state": _str(enum=enum_codes("dossier_trigger_state")),
                        "state_enum": _enum_ref("dossier_trigger_state", used),
                        "observed": {"type": ["number", "string", "null"]},
                        "observed_as_of": _str(nullable=True),
                    }
                )
            ),
            "freshness": _obj(
                {
                    "days_since_research": _int(),
                    "review_overdue": _bool(),
                    "earnings_since_research": _bool(),
                    "filing_since_research": _bool(),
                    "price_drift_pct": _num(nullable=True),
                    "price_drifted": _bool(),
                    "state": _str(enum=enum_codes("dossier_freshness_state")),
                    "state_enum": _enum_ref("dossier_freshness_state", used),
                }
            ),
            "peers": _arr(
                _obj(
                    {
                        "symbol": _str(),
                        "role": _str(enum=enum_codes("dossier_peer_role")),
                        "role_enum": _enum_ref("dossier_peer_role", used),
                        "rationale": _str(),
                        "in_tb": _bool(),
                        "as_of": _str(nullable=True),
                        "metrics": {"type": "object", "additionalProperties": _num(nullable=True)},
                        "authored_metrics": {
                            "type": "object",
                            "additionalProperties": authored_metric,
                        },
                        "resolved_metrics": {
                            "type": "object",
                            "additionalProperties": resolved_cell,
                        },
                    }
                )
            ),
            "warnings": _arr(_str()),
        }
    )


def _dossier_list_data_schema(used: set[str]) -> dict[str, Any]:
    return _obj(
        {
            "dossier_version": _str(),
            "items": _arr(
                _obj(
                    {
                        "symbol": _str(),
                        "version": _int(),
                        "status": _str(enum=enum_codes("dossier_status")),
                        "status_enum": _enum_ref("dossier_status", used),
                        "title": _str(),
                        "source_label": _str(),
                        "business_model": _str(enum=enum_codes("business_model")),
                        "business_model_enum": _enum_ref("business_model", used),
                        "method": _str(enum=enum_codes("calc_method")),
                        "method_enum": _enum_ref("calc_method", used),
                        "research_as_of": _str(),
                        "review_by": _str(),
                        "published_at": _str(),
                        "price": _num(nullable=True),
                        "bear_target": _num(nullable=True),
                        "base_target": _num(nullable=True),
                        "bull_target": _num(nullable=True),
                        "base_upside_pct": _num(nullable=True),
                        "prob_weighted_target": _num(nullable=True),
                        "prob_weighted_upside_pct": _num(nullable=True),
                        "range_position_pct": _num(nullable=True),
                        "fired_trigger_count": _int(),
                        "invalidate_fired_count": _int(),
                        "unknown_trigger_count": _int(),
                        "manual_review_due_count": _int(),
                        "freshness_state": _str(enum=enum_codes("dossier_freshness_state")),
                        "freshness_state_enum": _enum_ref("dossier_freshness_state", used),
                        "earnings_since_research": _bool(),
                        "filing_since_research": _bool(),
                        "review_overdue": _bool(),
                        "price_drift_pct": _num(nullable=True),
                        "price_drifted": _bool(),
                    }
                )
            ),
        }
    )


def _dossier_get_data_schema(used: set[str]) -> dict[str, Any]:
    return _obj(
        {
            "dossier": _dossier_body_schema(used, stored=True),
            "live": _dossier_live_schema(used),
        }
    )


def _dossier_history_data_schema(used: set[str]) -> dict[str, Any]:
    return _obj(
        {
            "symbol": _str(),
            "versions": _arr(
                _obj(
                    {
                        "version": _int(),
                        "status": _str(enum=enum_codes("dossier_status")),
                        "status_enum": _enum_ref("dossier_status", used),
                        "title": _str(),
                        "source_label": _str(),
                        "research_as_of": _str(),
                        "review_by": _str(),
                        "published_at": _str(),
                        "price_at_publish": _num(nullable=True),
                        "price_as_of_at_publish": _str(nullable=True),
                        "content_sha256": _str(),
                        "method": _str(enum=enum_codes("calc_method")),
                        "method_enum": _enum_ref("calc_method", used),
                        "bear_multiple": _num(nullable=True),
                        "base_multiple": _num(nullable=True),
                        "bull_multiple": _num(nullable=True),
                        "base_driver_label": _str(nullable=True),
                        "base_driver_value": _num(nullable=True),
                        "base_declared_target": _num(nullable=True),
                        "pillar_count": _int(),
                        "trigger_count": _int(),
                    }
                )
            ),
        }
    )


def _dossier_validate_data_schema(used: set[str]) -> dict[str, Any]:
    return _obj(
        {
            "valid": _bool(),
            "dossier_version": _str(),
            "content_sha256": _str(),
            "dossier": _dossier_body_schema(used, stored=False),
            "live": _dossier_live_schema(used),
        }
    )


def _legacy_check_data_schema(used: set[str]) -> dict[str, Any]:
    source = _obj(
        {
            "kind": _str(enum=["panel", "workstation", "sqlite"]),
            "path": _str(nullable=True),
            "exists": _bool(),
            "readable": _bool(),
            "status_enum": _enum_ref("legacy_source_status", used),
            "symbols": _int(),
            "bars": _int(),
            "invalid_rows": _int(),
            "date_range": _obj({"start": _str(nullable=True), "end": _str(nullable=True)}),
            "error": _str(nullable=True),
        }
    )
    return _obj(
        {
            "read_only": _bool(const=True),
            "legacy_dir": _str(nullable=True),
            "panel": source,
            "workstation": source,
            "extra_sqlite_files": _arr(source),
            "overlap": _obj(
                {
                    "symbols": _int(),
                    "checked_bars": _int(),
                    "mismatch_symbols": _int(),
                    "mismatches": {"type": "object", "additionalProperties": _int()},
                }
            ),
        }
    )


def _warm_data_schema(used: set[str]) -> dict[str, Any]:
    return _obj(
        {
            "base": _str(),
            "generation": _int(nullable=True),
            "total_ms": _num(),
            "ok": _bool(),
            "status_enum": _enum_ref("warm_overall_status", used),
            "screens": _arr(
                _obj(
                    {
                        "screen": _str(),
                        "path": _str(),
                        "status": _int(),
                        "bytes": _int(),
                        "ms": _num(),
                        "ok": _bool(),
                        "status_enum": _enum_ref("warm_screen_status", used),
                        "error": _str(),
                    },
                    optional={"error"},
                )
            ),
        }
    )


def _momentum_scan_data_schema(used: set[str]) -> dict[str, Any]:
    tag = _obj(
        {
            "symbol": _str(),
            "label": _str(),
            "group": _str(enum=["xl", "themes"]),
            "strong": _bool(),
            "quadrant": _str(nullable=True),
            "quadrant_enum": _enum_ref("rrg_quadrant", used, nullable=True),
            "trend": _str(),
            "trend_enum": _enum_ref("market_trend", used),
            "rel_1m": _num(nullable=True),
        }
    )
    brief = _obj(
        {
            "business_model": _str(enum=enum_codes("business_model")),
            "business_model_enum": _enum_ref("business_model", used),
            "market_cap": _num(nullable=True),
            "mcap_source": _str(nullable=True),
            "revenue_ttm": _num(nullable=True),
            "revenue_yoy_pct": _num(nullable=True),
            "gross_margin_ttm_pct": _num(nullable=True),
            "ocf_ttm": _num(nullable=True),
            "fcf_ttm": _num(nullable=True),
            "fcf_yield_pct": _num(nullable=True),
            "ttm_pe": _num(nullable=True),
            "forward_pe_fy1": _num(nullable=True),
            "pe_5y_pct": _num(nullable=True),
            "pb_now": _num(nullable=True),
            "ps_now": _num(nullable=True),
            "ev_sales_ttm": _num(nullable=True),
            "ev_ebitda_ttm": _num(nullable=True),
            "peak_low_pe_trap": _bool(),
            "cfo_quality_warning": _bool(),
            "ar_outpacing_revenue_warning": _bool(),
            "facts_source": _str(nullable=True),
            "data_date": _str(nullable=True),
        },
        nullable=True,
    )
    cand = _obj(
        {
            "symbol": _str(),
            "as_of": _str(),
            "rank": _int(),
            "close": _num(),
            "primary_sector": _str(nullable=True),
            "primary_sector_label": _str(nullable=True),
            "sector_rank": _int(nullable=True),
            "sector_total": _int(nullable=True),
            "theme_tags": _arr(_str()),
            "theme_labels": _arr(_str()),
            "strong_xl": _str(nullable=True),
            "strong_themes": _arr(_str()),
            "strong_sectors": _arr(_str()),
            "in_strong_xl": _bool(),
            "in_strong_theme": _bool(),
            "in_strong_sector": _bool(),
            "trend_state": _str(),
            "trend_state_enum": _enum_ref("momentum_trend_state", used),
            "ema10": _num(),
            "ema20": _num(),
            "ema50": _num(),
            "ma200": _num(),
            "rel_1m": _num(nullable=True),
            "rel_3m": _num(nullable=True),
            "pullback_pct": _num(),
            "ema_gap_pct": _num(),
            "rvol_5d": _num(nullable=True),
            "avg_dollar_volume_20d": _num(nullable=True),
            "next_earnings": _str(nullable=True),
            "days_to_earnings": _int(nullable=True),
            "earnings_status": _str(enum=enum_codes("earnings_status")),
            "earnings_status_enum": _enum_ref("earnings_status", used),
            "z_63d": _num(nullable=True),
            "z_126d": _num(nullable=True),
            "z_252d": _num(nullable=True),
            "r2_126d": _num(nullable=True),
            "downside_vol": _num(nullable=True),
            "z_composite": _num(),
            "momentum_rank_pct": _num(),
            "score": _num(),
            "rank_change_1d": _int(nullable=True),
            "rank_change_5d": _int(nullable=True),
            "streak_days": _int(),
            "days_in_top_20d": _int(),
            "is_new_entry": _bool(),
            "pullback_ready": _bool(),
            "pullback_reasons": _arr(_str()),
            "is_featured": _bool(),
            "featured_rank": _int(nullable=True),
            "featured_reason": _str(nullable=True),
            "adr20_pct": _num(nullable=True),
            "atr14_pct": _num(nullable=True),
            "ann_vol_63d": _num(nullable=True),
            "max_single_day_gap_126d": _num(nullable=True),
            "market_cap": _num(nullable=True),
            "mcap_source": _str(nullable=True),
            "ttm_revenue": _num(nullable=True),
            "ttm_net_income": _num(nullable=True),
            "ttm_ocf": _num(nullable=True),
            "revenue_yoy_pct": _num(nullable=True),
            "gross_margin_pct": _num(nullable=True),
            "net_margin_pct": _num(nullable=True),
            "ttm_pe": _num(nullable=True),
            "ttm_ps": _num(nullable=True),
            "ttm_fcf_yield_pct": _num(nullable=True),
            "subindustry": _str(nullable=True),
            "final_rank": _int(nullable=True),
            "weekly_status": _str(nullable=True, enum=enum_codes("weekly_status")),
            "weekly_status_enum": _enum_ref("weekly_status", used, nullable=True),
            "prior_rank": _int(nullable=True),
            "valuation_brief": brief,
        }
    )
    wd_entry = _obj(
        {
            "symbol": _str(),
            "primary_sector": _str(nullable=True),
            "current_rank": _int(),
            "global_rank": _int(),
            "prior_rank": _int(nullable=True),
            "rank_change": _int(nullable=True),
            "score": _num(),
            "pullback_ready": _bool(),
        }
    )
    return _obj(
        {
            "version": _str(),
            "screener_version": _str(),
            "sector_scope": _str(enum=enum_codes("sector_scope")),
            "sector_scope_enum": _enum_ref("sector_scope", used),
            "only_pullback": _bool(),
            "sector": _str(nullable=True),
            "params": _obj(
                {
                    "min_bars": _int(),
                    "strong_xl_top_k": _int(),
                    "strong_theme_top_k": _int(),
                    "strong_sector_min_rel_1m": _num(),
                    "w_63": _num(),
                    "w_126": _num(),
                    "w_252": _num(),
                    "sector_scope": _str(enum=enum_codes("sector_scope")),
                    "only_pullback": _bool(),
                    "top_n": _int(),
                    "streak_top_n": _int(),
                    "streak_window": _int(),
                    "pick_top_pool": _int(),
                    "pick_count": _int(),
                    "min_rel_1m": _num(),
                    "high_window": _int(),
                    "min_pullback_pct": _num(),
                    "max_pullback_pct": _num(),
                    "max_ema_gap_pct": _num(),
                    "max_pullback_rvol": _num(),
                    "require_volume_contraction": _bool(),
                    "min_price": _num(),
                    "min_avg_dollar_volume": _num(),
                    "earnings_blackout_days": _int(),
                    "min_adr20_pct": _num(),
                    "min_market_cap": _num(nullable=True),
                    "max_ann_vol": _num(nullable=True),
                    "max_single_day_gap_pct": _num(nullable=True),
                    "max_atr_pct": _num(nullable=True),
                    "min_ttm_revenue": _num(nullable=True),
                    "require_positive_ocf": _bool(),
                    "require_positive_net_income": _bool(),
                    "min_revenue_yoy_pct": _num(nullable=True),
                    "min_gross_margin_pct": _num(nullable=True),
                    "max_ttm_pe": _num(nullable=True),
                    "exclude_sectors": _arr(_str()),
                    "exclude_subindustries": _arr(_str()),
                    "per_sector_cap": _int(nullable=True),
                    "delta_lookback_sessions": _int(),
                    "with_valuation_brief": _bool(),
                }
            ),
            "strong_xl": _arr(tag),
            "strong_themes": _arr(tag),
            "featured_picks": _arr(cand),
            "streak_window_days": _int(),
            "sector_options": _arr(tag),
            "coverage": _obj(
                {
                    "universe_count": _int(),
                    "evaluated_count": _int(),
                    "insufficient_history_count": _int(),
                    "tagged_count": _int(),
                    "untagged_count": _int(),
                    "pullback_ready_count": _int(),
                    "strong_xl_count": _int(),
                    "strong_theme_count": _int(),
                    "uptrend_count": _int(),
                    "broken_count": _int(),
                    "new_entry_count": _int(),
                    "featured_pick_count": _int(),
                    "excluded_by_market_cap": _int(),
                    "excluded_by_vol_or_gap": _int(),
                    "excluded_by_fundamental": _int(),
                    "excluded_by_missing_data": _int(),
                    "excluded_by_sector_or_subindustry": _int(),
                    "excluded_by_sector_cap": _int(),
                    "survivorship_bias_disclosed": _bool(),
                }
            ),
            "weekly_delta": _obj(
                {
                    "lookback_sessions": _int(),
                    "as_of": _str(nullable=True),
                    "prior_as_of": _str(nullable=True),
                    "effective_top_n": _int(),
                    "insufficient_history": _bool(),
                    "new_weekly_entrants": _arr(wd_entry),
                    "sustained_leaders": _arr(wd_entry),
                    "pullback_ready": _arr(wd_entry),
                    "dropped_from_top": _arr(
                        _obj(
                            {
                                "symbol": _str(),
                                "primary_sector": _str(nullable=True),
                                "prior_rank": _int(),
                                "current_rank": _int(nullable=True),
                                "drop_reason": _str(enum=enum_codes("drop_reason")),
                                "drop_reason_enum": _enum_ref("drop_reason", used),
                            }
                        )
                    ),
                }
            ),
            "earnings_coverage": _obj({"start": _str(), "end": _str()}, nullable=True),
            "candidates": _arr(cand),
        }
    )


def _event_backtest_data_schema(used: set[str]) -> dict[str, Any]:
    bucket = _obj(
        {
            "sample_count": _int(),
            "win_rate_pct": _num(nullable=True),
            "median_return_pct": _num(nullable=True),
            "mean_return_pct": _num(nullable=True),
            "median_drawdown_pct": _num(nullable=True),
            "max_drawdown_pct": _num(nullable=True),
            "median_runup_pct": _num(nullable=True),
            "max_runup_pct": _num(nullable=True),
            "payoff_ratio": _num(nullable=True),
            "profit_factor": _num(nullable=True),
        }
    )
    protocol_v2_schema = _obj(
        {
            "protocol_version": _str(),
            "mode": _str(enum=("descriptive", "explore", "promote_check")),
            "verdict": _str(
                enum=(
                    "descriptive",
                    "fail_dev",
                    "pass_dev",
                    "fail_fdr",
                    "fail_oos",
                    "insufficient_oos",
                    "promotable",
                    "error",
                )
            ),
            "event_key": _str(),
            "name": _str(),
            "target_symbol": _str(),
            "spec_hash": _str(),
            "hypothesis_family": _str(nullable=True),
            "data_fingerprint": _str(),
            "primary_horizon": _int(),
            "metric": _str(enum=enum_codes("event_gate_metric")),
            "direction": _str(enum=enum_codes("event_gate_direction")),
            "direction_sign": _int(),
            "control_mode": _str(enum=enum_codes("event_control_mode")),
            "dev_range": _obj(
                {
                    "start": _str(nullable=True),
                    "end": _str(nullable=True),
                    "purge_end": _str(nullable=True),
                    "embargo_days": _int(),
                }
            ),
            "oos_range": _obj(
                {
                    "start": _str(),
                    "end": _str(nullable=True),
                }
            ),
            "dev_evaluable_days": _int(),
            "n_episodes_dev": _int(),
            "dev_onset_dates": _arr(_str()),
            "dev_onset_excess_pp": _arr(_num()),
            "stat_obs": _num(nullable=True),
            "median_excess_pp": _num(nullable=True),
            "min_spread_pp": _num(),
            "same_sign": _obj(
                {
                    "count": _int(),
                    "required": _int(),
                    "rate": _num(nullable=True),
                }
            ),
            "incremental": _obj(
                {
                    "status": _str(enum=("ok", "insufficient")),
                    "passed": _bool(),
                    "n_onsets": _int(),
                    "joint_onsets": _int(),
                    "trend_only_onsets": _int(),
                    "unconditional_onsets": _int(),
                    "missing_onsets": _int(),
                    "fallback_onset_share": _num(),
                    "onset_levels": _arr(
                        _str(enum=("joint", "trend_only", "unconditional", "missing"))
                    ),
                    "reason": _str(nullable=True),
                }
            ),
            "walk_forward": _obj(
                {
                    "evaluable_folds": _int(),
                    "passing_folds": _int(),
                    "passed": _bool(),
                    "reason": _str(nullable=True),
                    "folds": _arr(
                        _obj(
                            {
                                "fold_index": _int(),
                                "date_start": _str(nullable=True),
                                "date_end": _str(nullable=True),
                                "evaluable_days": _int(),
                                "n_episodes": _int(),
                                "mean_excess_pp": _num(nullable=True),
                                "same_sign_rate": _num(nullable=True),
                                "status": _str(enum=("pass", "fail", "na")),
                            }
                        )
                    ),
                },
                nullable=True,
            ),
            "leave_one_episode_out": _obj(
                {
                    "total_excess_pp": _num(nullable=True),
                    "best_episode_excess_pp": _num(nullable=True),
                    "max_episode_share": _num(nullable=True),
                    "mean_without_best_pp": _num(nullable=True),
                    "passed": _bool(),
                    "reason": _str(nullable=True),
                },
                nullable=True,
            ),
            "leave_one_crisis_out": _obj(
                {
                    "covered_crises": _int(),
                    "passed": _bool(),
                    "reason": _str(nullable=True),
                    "crises": _arr(
                        _obj(
                            {
                                "crisis_key": _str(),
                                "window_start": _str(),
                                "window_end": _str(),
                                "covered": _bool(),
                                "dropped_episodes": _int(),
                                "remaining_episodes": _int(),
                                "mean_excess_pp": _num(nullable=True),
                                "status": _str(enum=("pass", "fail", "na")),
                            }
                        )
                    ),
                },
                nullable=True,
            ),
            "parameter_plateau": _obj(
                {
                    "status": _str(enum=("pass", "fail", "not_applicable")),
                    "passed": _bool(),
                    "min_required_episodes": _int(),
                    "min_required_excess_pp": _num(nullable=True),
                    "reason": _str(nullable=True),
                    "variants": _arr(
                        _obj(
                            {
                                "label": _str(),
                                "condition_index": _int(),
                                "parameter": _str(enum=("threshold", "window")),
                                "direction": _str(enum=("-20%", "+20%")),
                                "original_value": _num(),
                                "perturbed_value": _num(),
                                "n_episodes_dev": _int(),
                                "mean_excess_pp": _num(nullable=True),
                                "passed": _bool(),
                            }
                        )
                    ),
                },
                nullable=True,
            ),
            "placebo": _obj(
                {
                    "stat_obs": _num(),
                    "p_value": _num(),
                    "n_perm": _int(),
                    "perm_seed": _str(),
                    "ge_count": _int(),
                    "k_onsets": _int(),
                    "eligible_days": _int(),
                    "extended_adaptive": _bool(),
                    "sampler": _str(enum=("stars_and_bars", "dp_exact")),
                },
                nullable=True,
            ),
            "fdr": _obj(
                {
                    "hypothesis_family": _str(),
                    "n_specs": _int(),
                    "m_families": _int(nullable=True),
                    "simes_p": _num(),
                    "rank": _int(),
                    "bh_threshold": _num(),
                    "q_value": _num(),
                    "family_passed": _bool(),
                    "registered_p": _num(nullable=True),
                    "rank_in_family": _int(nullable=True),
                    "within_family_alpha": _num(nullable=True),
                    "within_family_threshold": _num(nullable=True),
                    "within_family_q": _num(nullable=True),
                    "passed": _bool(),
                },
                nullable=True,
            ),
            "oos": _obj(
                {
                    "oos_start": _str(),
                    "oos_end": _str(nullable=True),
                    "evaluable_days": _int(),
                    "n_episodes": _int(),
                    "missing_baseline_episodes": _int(),
                    "mean_excess_pp": _num(nullable=True),
                    "median_excess_pp": _num(nullable=True),
                    "win_rate": _num(nullable=True),
                    "status": _str(enum=("pass", "fail", "insufficient_oos")),
                    "passed": _bool(),
                    "oos_peek_count": _int(),
                    "oos_contaminated": _bool(),
                    "onset_dates": _arr(_str()),
                    "onset_excess_pp": _arr(_num()),
                    "reason": _str(nullable=True),
                },
                nullable=True,
            ),
            "dsr": _obj(
                {
                    "dsr": _num(nullable=True),
                    "sr_episode": _num(nullable=True),
                    "sr_star": _num(nullable=True),
                    "skewness": _num(nullable=True),
                    "kurtosis": _num(nullable=True),
                    "n_trials": _int(),
                    "k_episodes": _int(),
                    "valid": _bool(),
                    "reason": _str(nullable=True),
                },
                nullable=True,
            ),
            "bootstrap_ci": _obj(
                {
                    "mean_pp": _num(),
                    "ci_low_pp": _num(),
                    "ci_high_pp": _num(),
                    "n_boot": _int(),
                    "k_episodes": _int(),
                    "excludes_zero": _bool(),
                },
                nullable=True,
            ),
            "wfe_dev": _num(nullable=True),
            "wfe_oos": _num(nullable=True),
            "cycle_breakdown": _arr(
                _obj(
                    {
                        "cycle_key": _str(),
                        "label": _str(),
                        "start_date": _str(),
                        "end_date": _str(nullable=True),
                        "split": _str(enum=("dev", "oos")),
                        "covered": _bool(),
                        "evaluable_days": _int(),
                        "n_episodes": _int(),
                        "mean_excess_pp": _num(nullable=True),
                        "win_rate_pct": _num(nullable=True),
                    }
                )
            ),
            "dev_pass": _bool(nullable=True),
            "fdr_pass": _bool(nullable=True),
            "oos_pass": _bool(nullable=True),
            "failure_reasons": _arr(_str()),
        }
    )
    return _obj(
        {
            "report": _obj(
                {
                    "events_version": _str(),
                    "event_key": _str(),
                    "name": _str(),
                    "category": _str(
                        enum=(
                            "macro_valuation",
                            "volatility_tail",
                            "credit_liquidity",
                            "sector_fundamental",
                            "breadth_rotation",
                            "custom",
                        )
                    ),
                    "rationale": _str(),
                    "target_symbol": _str(),
                    "date_range": _obj({"start": _str(nullable=True), "end": _str(nullable=True)}),
                    "total_calendar_days": _int(),
                    "evaluated_days": _int(),
                    "insufficient_days": _int(),
                    "triggered_days": _int(),
                    "control_days": _int(),
                    "control_mode": _str(enum=enum_codes("event_control_mode")),
                    "control_mode_enum": _enum_ref("event_control_mode", used),
                    "independent_episodes": _int(),
                    "horizons": _arr(
                        _obj(
                            {
                                "horizon_days": _int(),
                                "triggered": bucket,
                                "control": bucket,
                                "unconditional": bucket,
                                "spread_median_return_pp": _num(nullable=True),
                                "spread_median_drawdown_pp": _num(nullable=True),
                            }
                        )
                    ),
                    "gate": _obj(
                        {
                            "metric": _str(enum=enum_codes("event_gate_metric")),
                            "metric_enum": _enum_ref("event_gate_metric", used),
                            "direction": _str(enum=enum_codes("event_gate_direction")),
                            "direction_enum": _enum_ref("event_gate_direction", used),
                            "primary_horizon": _int(),
                            "min_samples": _int(),
                            "min_spread_pp": _num(),
                            "min_independent_episodes": _int(),
                            "observed_samples": _int(),
                            "observed_spread_pp": _num(nullable=True),
                            "observed_episodes": _int(),
                            "passed": _bool(),
                            "status_enum": _enum_ref("event_gate_status", used),
                            "reasons": _arr(_str()),
                        }
                    ),
                    "overfitting_warnings": _arr(_str()),
                    "invalidation_conditions": _arr(_str()),
                }
            ),
            "protocol_v2": protocol_v2_schema,
            "live": _obj(
                {
                    "event_key": _str(),
                    "name": _str(),
                    "status": _str(enum=enum_codes("event_prompt_status")),
                    "status_enum": _enum_ref("event_prompt_status", used),
                    "triggered": _bool(),
                    "prompt": _str(),
                    "as_of": _str(nullable=True),
                    "data_as_of": _str(nullable=True),
                    "lagging_readings": _arr(_str()),
                }
            ),
            "legacy_supplement_symbols": _int(),
        }
    )


def _strategy_backtest_data_schema(used: set[str]) -> dict[str, Any]:
    return _obj(
        {
            "engine_version": _str(minLength=1),
            "protocol_version": _str(minLength=1),
            "spec_hash": _str(pattern=r"^sha256:[0-9a-f]{64}$"),
            "hypothesis_family": _str(minLength=1),
            "objective_enum": _str(enum=enum_codes("strategy_objective")),
            "objective_detail_enum": _enum_ref("strategy_objective", used),
            "return_basis": _str(enum=enum_codes("strategy_return_basis")),
            "return_basis_enum": _enum_ref("strategy_return_basis", used),
            "data_tier": _str(enum=enum_codes("strategy_data_tier")),
            "data_tier_enum": _enum_ref("strategy_data_tier", used),
            "survivorship_unverified": _bool(),
            "oos_start": _str(pattern=ISO_DATE_PATTERN),
            "dev_start": _str(nullable=True, pattern=ISO_DATE_PATTERN),
            "dev_end": _str(nullable=True, pattern=ISO_DATE_PATTERN),
            "n_sessions_dev": _int(minimum=0),
            "embargo_sessions": _int(minimum=0),
            "verdict": _str(enum=enum_codes("strategy_verdict")),
            "verdict_enum": _enum_ref("strategy_verdict", used),
            "report": {"type": "object"},
        }
    )


def _strategy_signal_data_schema(used: set[str]) -> dict[str, Any]:
    """Exact Draft 2020-12 JSON Schema for `target_exposure/1` (strategies.md §5.2)."""
    sha_pat = r"^sha256:[0-9a-f]{64}$"
    ref_stop_obj = _obj(
        {
            "type": _str(const="atr_trail"),
            "level_raw": _num(exclusiveMinimum=0.0),
            "hwm_raw": _num(exclusiveMinimum=0.0),
            "trigger_basis": _str(const="close"),
            "price_basis_enum": _enum_ref("strategy_price_basis", used),
            "valid_for_session": _str(pattern=ISO_DATE_PATTERN),
            "atr_value": _num(exclusiveMinimum=0.0),
            "atr_window": _int(minimum=2, maximum=2520),
            "k_atr": _num(exclusiveMinimum=0.0),
        },
        additional=False,
    )
    leg_obj = _obj(
        {
            "symbol": _str(minLength=1),
            "weight": _num(minimum=0.0, maximum=1.0),
            "prev_weight": _num(nullable=True, minimum=0.0, maximum=1.0),
            "state": _enum_ref("strategy_leg_state", used),
            "reason_codes": _arr(_enum_ref("strategy_reason_code", used)),
            "reference_stop": {"anyOf": [{"type": "null"}, ref_stop_obj]},
        },
        additional=False,
    )
    trial_obj = _obj(
        {
            "trial_id": _int(minimum=1),
            "ledger_head_hash": _str(pattern=sha_pat),
            "verdict_enum": _enum_ref("strategy_verdict", used),
            "oos_status_enum": _enum_ref("strategy_oos_status", used),
            "evidence_grade": _str(nullable=True),
            "peeks_used": _int(minimum=0, maximum=3),
            "promoted": _bool(),
            "promoted_at": _str(nullable=True),
        },
        additional=False,
    )
    cost_obj = _obj(
        {
            "commission_bps": _num(minimum=0.0),
            "spread_bps": _num(minimum=0.0),
            "slippage_bps": _num(minimum=0.0),
            "cash_yield": _str(enum=["US3M", "none"]),
        },
        additional=False,
    )
    def_alloc_obj = _obj(
        {
            "symbol": _str(minLength=1),
            "weight": _num(minimum=0.0, maximum=1.0),
            "prev_weight": _num(nullable=True, minimum=0.0, maximum=1.0),
        },
        additional=False,
    )
    return _obj(
        {
            "schema_version": _str(const="target_exposure/1"),
            "producer": _str(const="tradingboard"),
            "engine_version": _str(minLength=1),
            "protocol_version": _str(minLength=1),
            "stability": _str(enum=["experimental", "stable"]),
            "strategy_id": _str(minLength=1),
            "strategy_spec_hash": _str(pattern=sha_pat),
            "data_hash": _str(nullable=True, pattern=sha_pat),
            "return_basis": _str(enum=enum_codes("strategy_return_basis")),
            "return_basis_enum": _enum_ref("strategy_return_basis", used),
            "data_as_of": _str(nullable=True, pattern=ISO_DATE_PATTERN),
            "signal_for_session": _str(nullable=True, pattern=ISO_DATE_PATTERN),
            "signal_basis": _str(const="close"),
            "fill_convention": _str(enum=["next_open", "next_close"]),
            "stale": _bool(),
            "complete": _bool(),
            "actionable": _bool(),
            "missing_reasons": _arr(_enum_ref("strategy_missing_reason", used)),
            "sleeve_exposure": _num(nullable=True, minimum=0.0, maximum=1.0),
            "prev_sleeve_exposure": _num(nullable=True, minimum=0.0, maximum=1.0),
            "legs": _arr(leg_obj, maxItems=50),
            "defensive_allocation": {"anyOf": [{"type": "null"}, def_alloc_obj]},
            "trial": {"anyOf": [{"type": "null"}, trial_obj]},
            "cost_assumptions": cost_obj,
        },
        optional={"defensive_allocation"},
        additional=False,
        allOf=[
            {
                "if": {"properties": {"complete": {"const": False}}, "required": ["complete"]},
                "then": {
                    "properties": {
                        "sleeve_exposure": {"type": "null"},
                        "actionable": {"const": False},
                        "legs": {"maxItems": 0},
                        "defensive_allocation": {"type": "null"},
                        "missing_reasons": {"minItems": 1},
                    }
                },
            },
            {
                "if": {"properties": {"complete": {"const": True}}, "required": ["complete"]},
                "then": {
                    "properties": {
                        "sleeve_exposure": {"type": "number", "minimum": 0.0, "maximum": 1.0},
                        "missing_reasons": {"maxItems": 0},
                    }
                },
            },
        ],
    )


def _freshness_stale_item_schema(used: set[str]) -> dict[str, Any]:
    return _obj(
        {
            "key": _str(),
            "group": _str(enum=["bars", "macro", "iv", "positioning", "fundamentals"]),
            "as_of": _str(nullable=True),
            "lag_sessions": _int(nullable=True),
            "sla_sessions": _int(),
            "state": _str(enum=enum_codes("freshness_item_state")),
            "state_enum": _enum_ref("freshness_item_state", used),
            "source": _str(),
            "last_error": _str(nullable=True),
        }
    )


def _data_status_data_schema(used: set[str]) -> dict[str, Any]:
    group_item = _obj(
        {
            "key": _str(enum=["bars", "macro", "iv", "positioning", "fundamentals"]),
            "label": _str(),
            "fresh": _int(),
            "total": _int(),
            "state": _str(enum=enum_codes("freshness_group_state")),
            "state_enum": _enum_ref("freshness_group_state", used),
            "has_quarantined": _bool(),
        }
    )
    return _obj(
        {
            "transport": _str(enum=enum_codes("cli_transport")),
            "transport_enum": _enum_ref("cli_transport", used),
            "generation": _int(),
            "as_of": _str(nullable=True),
            "cache_entries": _int(),
            "cache_bytes": _int(),
            "freshness": _obj(
                {
                    "expected_session": _str(nullable=True),
                    "groups": _arr(group_item),
                    "stale": _arr(_freshness_stale_item_schema(used)),
                    "stale_total": _int(),
                    "stale_truncated": _bool(),
                }
            ),
        }
    )


def _data_stale_data_schema(used: set[str]) -> dict[str, Any]:
    return _obj(
        {
            "transport": _str(enum=enum_codes("cli_transport")),
            "transport_enum": _enum_ref("cli_transport", used),
            "generation": _int(),
            "expected_session": _str(nullable=True),
            "group_filter": {
                "anyOf": [
                    _arr(_str(enum=["bars", "macro", "iv", "positioning", "fundamentals"])),
                    {"type": "null"},
                ]
            },
            "total": _int(),
            "unfiltered_total": _int(),
            "items": _arr(_freshness_stale_item_schema(used)),
        }
    )


def _ledger_verify_data_schema(used: set[str]) -> dict[str, Any]:
    chain_section = _obj(
        {
            "valid": _bool(),
            "status": _str(enum=enum_codes("ledger_verify_status")),
            "status_enum": _enum_ref("ledger_verify_status", used),
            "count": _int(nullable=True),
            "head_id": _int(nullable=True),
            "head_hash": _str(nullable=True),
            "errors": _arr(_str()),
        }
    )
    div_section = _obj(
        {
            "checked": _bool(),
            "sanity_ok": _bool(),
            "coverage_symbols": _int(nullable=True),
            "dividend_rows": _int(nullable=True),
            "invalid_coverage_rows": _int(nullable=True),
            "orphan_dividend_rows": _int(nullable=True),
            "non_positive_rows": _int(nullable=True),
            "unmatched_ex_date_rows": _int(nullable=True),
            "errors": _arr(_str()),
        }
    )
    return _obj(
        {
            "transport": _str(enum=enum_codes("cli_transport")),
            "transport_enum": _enum_ref("cli_transport", used),
            "all_valid": _bool(),
            "status": _str(enum=enum_codes("ledger_verify_status")),
            "status_enum": _enum_ref("ledger_verify_status", used),
            "db_user_version": _int(nullable=True),
            "generation": _int(),
            "event_trials": chain_section,
            "strategy_trials": chain_section,
            "dividends": div_section,
        }
    )


def _schema_list_data_schema(used: set[str]) -> dict[str, Any]:
    return _obj(
        {
            "envelope_version": _str(const=ENVELOPE_VERSION),
            "compatibility_policy": {"type": "object"},
            "commands": _arr(
                _obj(
                    {
                        "command": _str(),
                        "schema_version": _str(),
                        "stability": _str(enum=enum_codes("contract_stability")),
                        "stability_enum": _enum_ref("contract_stability", used),
                        "aliases": _arr(_str()),
                        "summary": _str(),
                    }
                )
            ),
            "enum_registries": {
                "type": "object",
                "additionalProperties": _arr({"$ref": "#/$defs/CodedLabel"}),
            },
        }
    )


def _exp_obj(
    properties: dict[str, dict[str, Any]],
    *,
    optional: set[str] | None = None,
) -> dict[str, Any]:
    """Experimental v4 command payload schema: strict on declared fields, open to additions."""
    return _obj(properties, optional=optional, additional={})


def _math_metrics_data_schema(_used: set[str]) -> dict[str, Any]:
    return _exp_obj(
        {
            "schema_version": _str(),
            "as_of": _str(nullable=True),
            "return_basis": _str(),
            "n_obs": _int(),
            "min_trl": {"type": "object", "additionalProperties": {}},
            "time_under_water": {"type": "object", "additionalProperties": {}},
            "var_es": {"type": "object", "additionalProperties": {}},
            "vol_drag": {"type": "object", "additionalProperties": {}},
        },
        optional={"as_of"},
    )


def _math_factors_data_schema(_used: set[str]) -> dict[str, Any]:
    return _exp_obj(
        {
            "schema_version": _str(),
            "as_of": _str(nullable=True),
            "return_basis": _str(),
            "factor_ols": {"type": "object", "additionalProperties": {}},
        },
        optional={"as_of"},
    )


def _math_vol_data_schema(_used: set[str]) -> dict[str, Any]:
    return _exp_obj(
        {
            "schema_version": _str(),
            "as_of": _str(nullable=True),
            "return_basis": _str(),
            "n_obs": _int(),
            "ewma_vol_ann_pct": _num(nullable=True),
            "garch_vol_ann_pct": _num(nullable=True),
            "vol_drag": {"type": "object", "additionalProperties": {}},
            "garch_fit": {"type": ["object", "null"], "additionalProperties": {}},
            "recent_points": _arr({"type": "object", "additionalProperties": {}}),
        },
        optional={"as_of", "ewma_vol_ann_pct", "garch_vol_ann_pct", "garch_fit"},
    )


def _math_cov_data_schema(_used: set[str]) -> dict[str, Any]:
    return _exp_obj(
        {
            "schema_version": _str(),
            "as_of": _str(nullable=True),
            "return_basis": _str(),
            "ledoit_wolf": {"type": "object", "additionalProperties": {}},
        },
        optional={"as_of"},
    )


def _math_pca_data_schema(_used: set[str]) -> dict[str, Any]:
    return _exp_obj(
        {
            "schema_version": _str(),
            "as_of": _str(nullable=True),
            "return_basis": _str(),
            "pca": {"type": "object", "additionalProperties": {}},
        },
        optional={"as_of"},
    )


def _math_stationarity_data_schema(_used: set[str]) -> dict[str, Any]:
    return _exp_obj(
        {
            "schema_version": _str(),
            "as_of": _str(nullable=True),
            "n_obs": _int(),
            "stationarity": {"type": "object", "additionalProperties": {}},
        },
        optional={"as_of"},
    )


def _math_regime_matrix_data_schema(_used: set[str]) -> dict[str, Any]:
    return _exp_obj(
        {
            "schema_version": _str(),
            "as_of": _str(nullable=True),
            "split": _str(enum=["dev_only", "full_unsealed"]),
            "basis": _str(),
            "stability": {"type": "object", "additionalProperties": {}},
            "cross_asset": {"type": ["object", "null"], "additionalProperties": {}},
        },
        optional={"as_of", "cross_asset"},
    )


def _math_cross_asset_data_schema(_used: set[str]) -> dict[str, Any]:
    return _exp_obj(
        {
            "schema_version": _str(),
            "as_of": _str(nullable=True),
            "window": _int(),
            "return_basis": _str(),
            "symbols": _arr(_str()),
            "asset_classes": {"type": "object", "additionalProperties": _str()},
            "pca": {"type": "object", "additionalProperties": {}},
            "ledoit_wolf": {"type": "object", "additionalProperties": {}},
            "vol_series": _arr({"type": "object", "additionalProperties": {}}),
        },
        optional={"as_of"},
    )


def _simulate_run_data_schema(_used: set[str]) -> dict[str, Any]:
    return _exp_obj(
        {
            "id": _int(nullable=True),
            "engine": _str(),
            "scenario_id": _str(),
            "split": _str(enum=["dev_only", "full_unsealed"]),
            "n_paths": _int(),
            "horizon_sessions": _int(),
            "saved": _bool(),
            "report": {"type": "object", "additionalProperties": {}},
        },
        optional={"id"},
    )


def _simulate_list_data_schema(_used: set[str]) -> dict[str, Any]:
    return _exp_obj(
        {
            "schema_version": _str(),
            "items": _arr({"type": "object", "additionalProperties": {}}),
        }
    )


def _simulate_compare_data_schema(_used: set[str]) -> dict[str, Any]:
    return _exp_obj(
        {
            "schema_version": _str(),
            "run_a": {"type": "object", "additionalProperties": {}},
            "run_b": {"type": "object", "additionalProperties": {}},
            "deltas_b_minus_a": {"type": "object", "additionalProperties": _num(nullable=True)},
        }
    )


def _ops_generic_data_schema(_used: set[str]) -> dict[str, Any]:
    return _exp_obj({})


def _watchlist_list_data_schema(_used: set[str]) -> dict[str, Any]:
    return _exp_obj(
        {
            "lists": _arr({"type": "object", "additionalProperties": {}}),
        },
        optional={"lists"},
    )


def _events_catalog_data_schema(_used: set[str]) -> dict[str, Any]:
    return _exp_obj(
        {
            "events_version": _str(),
            "catalog": _arr({"type": "object", "additionalProperties": {}}),
            "allowed_targets": _arr(_str()),
        }
    )


def _events_list_data_schema(_used: set[str]) -> dict[str, Any]:
    return _exp_obj(
        {
            "events_version": _str(),
            "catalog": _arr({"type": "object", "additionalProperties": {}}),
            "events": _arr({"type": "object", "additionalProperties": {}}),
        }
    )


def _strategies_list_data_schema(_used: set[str]) -> dict[str, Any]:
    return _exp_obj(
        {
            "engine_version": _str(),
            "protocol_version": _str(),
            "oos_start": _str(),
            "chain_valid": _bool(),
            "items": _arr({"type": "object", "additionalProperties": {}}),
        }
    )


_DATA_BUILDERS: dict[str, Callable[[set[str]], dict[str, Any]]] = {
    "snapshot market": _market_data_schema,
    "snapshot breadth": _breadth_data_schema,
    "snapshot volatility": _volatility_data_schema,
    "snapshot sectors": _sectors_data_schema,
    "snapshot holdings": _holdings_data_schema,
    "valuation facts": _valuation_facts_data_schema,
    "valuation calc": _valuation_calc_data_schema,
    "valuation dossier list": _dossier_list_data_schema,
    "valuation dossier get": _dossier_get_data_schema,
    "valuation dossier history": _dossier_history_data_schema,
    "valuation dossier validate": _dossier_validate_data_schema,
    "legacy check": _legacy_check_data_schema,
    "warm": _warm_data_schema,
    "momentum scan": _momentum_scan_data_schema,
    "event-backtest": _event_backtest_data_schema,
    "strategy backtest": _strategy_backtest_data_schema,
    "strategy signal": _strategy_signal_data_schema,
    "data status": _data_status_data_schema,
    "data stale": _data_stale_data_schema,
    "ledger verify": _ledger_verify_data_schema,
    "math metrics": _math_metrics_data_schema,
    "math factors": _math_factors_data_schema,
    "math vol": _math_vol_data_schema,
    "math cov": _math_cov_data_schema,
    "math pca": _math_pca_data_schema,
    "math stationarity": _math_stationarity_data_schema,
    "math regime-matrix": _math_regime_matrix_data_schema,
    "math cross-asset": _math_cross_asset_data_schema,
    "simulate run": _simulate_run_data_schema,
    "simulate list": _simulate_list_data_schema,
    "simulate get": _simulate_run_data_schema,
    "simulate compare": _simulate_compare_data_schema,
    "data refresh": _ops_generic_data_schema,
    "data sync-symbols": _ops_generic_data_schema,
    "data sync-spx": _ops_generic_data_schema,
    "data catchup": _ops_generic_data_schema,
    "data sync-weekly": _ops_generic_data_schema,
    "data sync-fundamentals": _ops_generic_data_schema,
    "data sync-dividends": _ops_generic_data_schema,
    "data sync-flows": _ops_generic_data_schema,
    "watchlist list": _watchlist_list_data_schema,
    "watchlist add": _ops_generic_data_schema,
    "watchlist star": _ops_generic_data_schema,
    "watchlist remove": _ops_generic_data_schema,
    "market sector": _ops_generic_data_schema,
    "valuation history": _ops_generic_data_schema,
    "valuation dossier put": _ops_generic_data_schema,
    "valuation dossier archive": _ops_generic_data_schema,
    "events catalog": _events_catalog_data_schema,
    "events list": _events_list_data_schema,
    "events get": _ops_generic_data_schema,
    "events radar": _ops_generic_data_schema,
    "events timeline": _ops_generic_data_schema,
    "events create": _ops_generic_data_schema,
    "events backtest": _ops_generic_data_schema,
    "events explore": _ops_generic_data_schema,
    "events promote-check": _ops_generic_data_schema,
    "events publish": _ops_generic_data_schema,
    "events unpublish": _ops_generic_data_schema,
    "events archive": _ops_generic_data_schema,
    "events trials": _ops_generic_data_schema,
    "strategies list": _strategies_list_data_schema,
    "strategies get": _ops_generic_data_schema,
    "strategies create": _ops_generic_data_schema,
    "strategies backtest": _ops_generic_data_schema,
    "strategies explore": _ops_generic_data_schema,
    "strategies promote-check": _ops_generic_data_schema,
    "strategies promote": _ops_generic_data_schema,
    "strategies unpublish": _ops_generic_data_schema,
    "strategies archive": _ops_generic_data_schema,
    "strategies signal": _ops_generic_data_schema,
    "strategies trials": _ops_generic_data_schema,
    "schema": _schema_list_data_schema,
}


def build_command_schema(command: str) -> dict[str, Any]:
    """Build the canonical Draft 2020-12 JSON Schema for a registered `tb` command."""
    contract: CommandContract = get_contract(command)
    used_registries: set[str] = set()
    data_schema = _DATA_BUILDERS[contract.command](used_registries)
    defs: dict[str, Any] = {"CodedLabel": _coded_label_base()}
    for reg in sorted(used_registries):
        defs[_def_name(reg)] = _enum_def(reg)

    required = [
        "schema_version",
        "envelope_version",
        "stability",
        "command",
        "as_of",
        "generated_at",
        "data",
        "warnings",
    ]
    properties: dict[str, Any] = {
        "schema_version": _str(const=contract.schema_version),
        "envelope_version": _str(const=contract.envelope_version),
        "stability": _str(const=contract.stability, enum=["stable", "experimental"]),
        "command": _str(const=contract.command),
        "as_of": _str(nullable=True, pattern=ISO_DATE_PATTERN),
        "generated_at": _str(format="date-time"),
        "data": data_schema,
        "warnings": _arr(_str()),
    }
    if contract.envelope_version != ENVELOPE_VERSION:
        required.extend(["ok", "dry_run", "idempotent_replay", "db_generation", "actor"])
        properties["ok"] = _bool(const=True)
        properties["dry_run"] = _bool()
        properties["idempotent_replay"] = _bool()
        properties["db_generation"] = _int(nullable=True)
        properties["actor"] = _obj(
            {
                "type": _str(enum=["agent", "human"]),
                "id": _str(nullable=True),
            }
        )
    else:
        pass

    return {
        "$schema": JSON_SCHEMA_DRAFT,
        "$id": contract.schema_id,
        "title": f"TradingBoard CLI: {contract.command} ({contract.schema_version})",
        "description": contract.summary,
        "x-schema-version": contract.schema_version,
        "x-envelope-version": contract.envelope_version,
        "x-stability": contract.stability,
        "x-command": contract.command,
        "x-aliases": list(contract.aliases),
        "x-compatibility-policy": COMPATIBILITY_POLICY,
        "type": "object",
        "additionalProperties": True,
        "required": required,
        "properties": properties,
        "$defs": defs,
    }


def schema_list_data() -> dict[str, Any]:
    """Offline catalog of all `tb` CLI contracts and canonical `{code, label}` enum registries."""
    return {
        "envelope_version": ENVELOPE_VERSION,
        "compatibility_policy": COMPATIBILITY_POLICY,
        "commands": [
            {
                "command": c.command,
                "schema_version": c.schema_version,
                "stability": c.stability,
                "aliases": list(c.aliases),
                "summary": c.summary,
            }
            for c in COMMAND_LIST
        ],
        "enum_registries": {name: enum_entries(name) for name in sorted(ENUM_REGISTRIES)},
    }


def schema_list_markdown(payload: dict[str, Any]) -> str:
    d = payload["data"]
    lines = markdown_header("tb CLI 契约目录", payload)
    lines += [
        f"- 信封版本：`{d['envelope_version']}` · 契约版本：`{payload['schema_version']}`",
        "- 兼容策略：同主版本允许增量新增字段；删改字段或枚举码升级主版本（`/2`）"
        "并至少保留 1 个主版本过渡期。",
        "",
        "## 命令契约列表",
        "",
        *table(
            ["命令", "schema_version", "稳定性", "别名", "说明"],
            [
                [
                    f"`{c['command']}`",
                    f"`{c['schema_version']}`",
                    f"`{c['stability']}` ({c['stability_enum']['label']})",
                    ", ".join(f"`{a}`" for a in c["aliases"]),
                    c["summary"],
                ]
                for c in d["commands"]
            ],
        ),
    ]
    return "\n".join(lines + markdown_warnings(payload["warnings"])) + "\n"


def _collect_experimental_paths(schema: dict[str, Any], prefix: str = "") -> list[str]:
    out: list[str] = []
    if schema.get("x-stability") == "experimental" and prefix:
        out.append(prefix)
    else:
        pass
    props = schema.get("properties")
    if isinstance(props, dict):
        for key, child in props.items():
            if isinstance(child, dict):
                child_path = f"{prefix}.{key}" if prefix else key
                out.extend(_collect_experimental_paths(child, child_path))
            else:
                pass
    else:
        pass
    items = schema.get("items")
    if isinstance(items, dict):
        out.extend(_collect_experimental_paths(items, f"{prefix}[]"))
    else:
        pass
    return out


def schema_doc_markdown(schema: dict[str, Any]) -> str:
    data_props = schema["properties"]["data"].get("properties", {})
    data_req = set(schema["properties"]["data"].get("required", []))
    lines = [
        f"# {schema['title']}",
        "",
        f"- 命令：`{schema['x-command']}`",
        f"- 契约版本：`{schema['x-schema-version']}`",
        f"- 信封版本：`{schema['x-envelope-version']}`",
        f"- 稳定性：`{schema['x-stability']}`",
        f"- 别名：{', '.join(f'`{a}`' for a in schema['x-aliases'])}",
        f"- JSON Schema Draft：`{schema['$schema']}`",
        f"- 说明：{schema['description']}",
        "",
        "## `data` 顶层字段",
        "",
        *table(
            ["字段", "必填", "类型 / 说明"],
            [
                [
                    f"`{k}`",
                    "是" if k in data_req else "否",
                    str(v.get("type", v.get("$ref", "anyOf"))),
                ]
                for k, v in data_props.items()
            ],
        ),
    ]
    exp_paths = _collect_experimental_paths(schema["properties"]["data"], "data")
    if exp_paths:
        lines += [
            "",
            "## 实验性字段标注（`x-stability: experimental`）",
            "",
            *(f"- `{p}`" for p in exp_paths),
        ]
    else:
        pass
    defs = {k: v for k, v in schema.get("$defs", {}).items() if k != "CodedLabel"}
    if defs:
        lines += ["", "## 引用枚举字典（`{code, label}`）", ""]
        rows = []
        for def_key, def_val in defs.items():
            entries = def_val.get("x-enum-entries", [])
            pairs = ", ".join(f"`{e['code']}`={e['label']}" for e in entries)
            rows.append([f"`{def_key}`", f"`{def_val.get('x-enum-registry', '')}`", pairs])
        lines += table(["定义名", "注册表", "枚举值（code=label）"], rows)
    else:
        pass
    return "\n".join(lines) + "\n"
