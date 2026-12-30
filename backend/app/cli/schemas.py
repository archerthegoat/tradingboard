"""Offline Draft 2020-12 JSON Schema builder and Markdown renderer for `tb schema`."""

from __future__ import annotations

from typing import Any

from app.cli.contracts import (
    ALL_ENUM_REGISTRIES,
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


_REG_BY_DEF: dict[str, str] = {_def_name(r): r for r in ALL_ENUM_REGISTRIES}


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


_SCALAR_TOKENS: dict[str, dict[str, Any]] = {
    "s": {"type": "string"},
    "s?": {"type": ["string", "null"]},
    "n": {"type": "number"},
    "n?": {"type": ["number", "null"]},
    "i": {"type": "integer"},
    "i?": {"type": ["integer", "null"]},
    "b": {"type": "boolean"},
    "b?": {"type": ["boolean", "null"]},
    "O": {"type": "object"},
    "O?": {"type": ["object", "null"]},
    "o": {"type": "object", "additionalProperties": {}},
    "o?": {"type": ["object", "null"], "additionalProperties": {}},
}


def _collect_refs_in_raw(node: Any, used: set[str]) -> None:
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/$defs/"):
            reg = _REG_BY_DEF.get(ref[len("#/$defs/") :])
            if reg is not None:
                used.add(reg)
            else:
                pass
        else:
            pass
        for val in node.values():
            _collect_refs_in_raw(val, used)
    elif isinstance(node, list):
        for item in node:
            _collect_refs_in_raw(item, used)
    else:
        pass


def _o(
    fields: str,
    *,
    opt: str = "",
    nullable: bool = False,
    add: bool | dict[str, Any] = True,
    exp: bool = False,
    extra: dict[str, Any] | None = None,
) -> tuple[str, str, str, bool, bool | dict[str, Any], bool, dict[str, Any] | None]:
    return ("obj", fields, opt, nullable, add, exp, extra)


def _a(item: str, *, exp: bool = False) -> tuple[str, str, bool]:
    return ("arr", item, exp)


def _compile_token(tok: str, used: set[str]) -> dict[str, Any]:
    exp = tok.startswith("!")
    core = tok[1:] if exp else tok
    if core in _SCALAR_TOKENS:
        node: dict[str, Any] = dict(_SCALAR_TOKENS[core])
    elif core == "#CodedLabel":
        node = {"$ref": "#/$defs/CodedLabel"}
    elif core.startswith("^"):
        node = _compile_node(_NODES[core[1:]], used)
    elif core.startswith("@"):
        nullable = core.endswith("?")
        reg = core[1:-1] if nullable else core[1:]
        used.add(reg)
        ref = {"$ref": f"#/$defs/{_def_name(reg)}"}
        node = {"anyOf": [ref, {"type": "null"}]} if nullable else ref
    elif core.startswith("="):
        nullable = core.endswith("?")
        reg = core[1:-1] if nullable else core[1:]
        node = _str(nullable=nullable, enum=enum_codes(reg))
    elif core.startswith("m:"):
        node = {"type": "object", "additionalProperties": _compile_token(core[2:], used)}
    elif core.startswith("[") and core.endswith("]"):
        node = {"type": "array", "items": _compile_token(core[1:-1], used)}
    else:
        raise ValueError(f"unknown schema DSL token: {tok!r}")
    if exp:
        node["x-stability"] = "experimental"
    else:
        pass
    return node


def _compile_node(spec: Any, used: set[str]) -> dict[str, Any]:
    if isinstance(spec, str):
        return _compile_token(spec, used)
    elif isinstance(spec, tuple) and spec[0] == "arr":
        _, item, exp = spec
        node = {"type": "array", "items": _compile_token(item, used)}
        if exp:
            node["x-stability"] = "experimental"
        else:
            pass
        return node
    elif isinstance(spec, tuple) and spec[0] == "obj":
        _, fields, opt, nullable, add, exp, extra = spec
        props: dict[str, dict[str, Any]] = {}
        for pair in fields.split():
            fname, tok = pair.split(":", 1)
            props[fname] = _compile_token(tok, used)
        opt_set = set(opt.split()) if opt else set()
        req = [k for k in props if k not in opt_set]
        out: dict[str, Any] = {
            "type": ["object", "null"] if nullable else "object",
            "required": req,
            "properties": props,
            "additionalProperties": add,
        }
        if exp:
            out["x-stability"] = "experimental"
        else:
            pass
        if extra:
            _collect_refs_in_raw(extra, used)
            out.update(extra)
        else:
            pass
        return out
    elif isinstance(spec, dict):
        _collect_refs_in_raw(spec, used)
        return dict(spec)
    else:
        raise TypeError(f"unsupported schema spec node: {spec!r}")


_NODES: dict[str, Any] = {
    "environment": _o(
        "conclusion:s conclusion_enum:@risk_conclusion level:=risk_state "
        "level_enum:@risk_state stance:!s? stance_enum:!@market_stance? "
        "sentiment:s sentiment_enum:@market_sentiment appetite:s "
        "appetite_enum:@market_appetite concentration:s "
        "concentration_enum:@market_concentration"
    ),
    "conclusion": _o(
        "key:=risk_conclusion name:s level:=risk_state level_enum:@risk_state "
        "conclusion_enum:@risk_conclusion note:s since:s? duration_days:i?"
    ),
    "key": {"type": "string", "enum": ["trend", "volatility", "credit"]},
    "channels_item": _o("key:^key title:s state:=risk_state state_enum:@risk_state readings:[s]"),
    "changes_item": _o(
        "label:s before:=risk_state before_enum:@risk_state after:=risk_state "
        "after_enum:@risk_state"
    ),
    "episode_stats_21": _o(
        "horizon_days:i episodes:i median_return_pct:n? "
        "unconditional_median_return_pct:n? excess_median_return_pp:n? "
        "median_drawdown_pct:n? unconditional_median_drawdown_pct:n? "
        "excess_median_drawdown_pp:n? same_sign_rate_pct:n? "
        "status:=episode_stats_status status_enum:@episode_stats_status",
        nullable=True,
    ),
    "summary": _o(
        "conclusion:^conclusion previous_conclusion:s? "
        "previous_conclusion_enum:@risk_conclusion? channels:[^channels_item] "
        "previous_date:s? changes:[^changes_item] sample_21:!i? "
        "median_return_21:!n? median_drawdown_21:!n? sample_63:!i? "
        "median_return_63:!n? median_drawdown_63:!n? "
        "episode_stats_21:^episode_stats_21 episode_stats_63:^episode_stats_21"
    ),
    "symbol": {"type": "string", "enum": ["SPY", "QQQ"]},
    "trend_benchmarks_item": _o(
        "symbol:^symbol label:s as_of:s? close:n? vs_ma200:n? above_ma200:b?"
    ),
    "evidence_status": {"type": "string", "const": "descriptive_only"},
    "predictive_validity": {"type": "string", "const": "NO-GO"},
    "admin_rate_source": {"type": ["string", "null"], "enum": ["IORB", "IOER", None]},
    "plumbing": _o(
        "as_of:s? funding_state:=funding_state funding_state_enum:@funding_state "
        "sofr_iorb_bp:n? sofr_iorb_5d_median_bp:n? is_period_end_window:b? "
        "srf_takeup_bn:n? rrp_buffer_bn:n? reserves_tn:n? baa10y_pct:n? anfci:n? "
        "nfci_leverage:n? evidence_status:^evidence_status "
        "predictive_validity:^predictive_validity methodology_version:s "
        "admin_rate_source:^admin_rate_source period_end_ref_date:s? "
        "period_end_reason:s? obs_dates:m:s? reasons:[s] missing_inputs:[s] "
        "stale_inputs:[s]"
    ),
    "event_prompts_item": _o(
        "id:i key:s version:i name:s status:=event_prompt_status "
        "status_enum:@event_prompt_status triggered:b prompt:s as_of:s? "
        "data_as_of:s? lagging_readings:[s] sample_63:i? median_return_63:n? "
        "median_drawdown_63:n? control_median_return_63:n? "
        "control_median_drawdown_63:n? invalidation_conditions:[s]"
    ),
    "risk_off": {"type": ["string", "null"], "enum": ["up", "down", None]},
    "unit": {"type": "string", "enum": ["", "%", "pp"]},
    "change_mode": {"type": "string", "enum": ["pct", "diff"]},
    "cadence": {"type": "string", "enum": ["daily", "weekly"]},
    "trend": _o("label:s trend_enum:@market_trend vs_ma50:n? vs_ma200:n? drawdown:n?"),
    "cards_item": _o(
        "key:s label:s note:s risk_off:^risk_off unit:^unit value:n? as_of:s? "
        "lag_sessions:i change_mode:^change_mode cadence:^cadence change_1d:n? change_1w:n? "
        "change_1m:n? state:=risk_state? state_enum:@risk_state? state_since:s? "
        "trend:^trend"
    ),
    "groups_item": _o("key:s title:s cards:[^cards_item]"),
    "sectors_item": _o("symbol:s label:s change_1w:n? change_1m:n?"),
    "rows_item": _o(
        "symbol:s label:s net:n? percentile:n? crowd:s? crowd_enum:@positioning_crowd? as_of:s?"
    ),
    "positioning": _o("note:s rows:[^rows_item]"),
    "snapshot_market": _o(
        "risk_version:s environment:^environment summary:^summary "
        "trend_benchmarks:[^trend_benchmarks_item] plumbing:^plumbing "
        "event_prompts:[^event_prompts_item] groups:[^groups_item] "
        "sectors:[^sectors_item] positioning:^positioning"
    ),
    "coverage": _o(
        "total:i aligned:i coverage_pct:n gate_pct:n gate_passed:b "
        "gate_status_enum:@breadth_gate_status gate_reason:s?"
    ),
    "internal": _o(
        "as_of:s? coverage:^coverage above_ema20_pct:n? above_ma50_pct:n? "
        "above_ma200_pct:n? new_high_52w:i? new_low_52w:i? net_new_high_52w:i? "
        "eligible_ema20:i eligible_ma50:i eligible_ma200:i eligible_52w:i "
        "survivor_bias_warning:s"
    ),
    "indices_item": _o(
        "symbol:s label:s as_of:s? close:n? change_1d:n? change_1w:n? "
        "change_1m:n? vs_ma50:n? vs_ma200:n?"
    ),
    "divergence_ratios_item": _o(
        "key:s label:s group:=ratio_group group_enum:@ratio_group as_of:s? "
        "value:n? change_1d:n? change_1w:n? change_1m:n? above_ma50:b? pct_1y:n?"
    ),
    "snapshot_breadth": _o(
        "breadth_version:s survivor_bias_warning:s internal:^internal "
        "indices:[^indices_item] divergence_ratios:[^divergence_ratios_item] "
        "offense_defense:[^divergence_ratios_item]"
    ),
    "points_item": _o(
        "key:s label:s source:s as_of:s? value:n? change_1d:n? change_1w:n? "
        "change_1m:n? pct_1y:n? pct_5y:n? obs_count:i"
    ),
    "ratios_item": _o(
        "key:s label:s as_of:s? ratio:n? spread:n? inverted:b? pct_1y:n? pct_5y:n? obs_count:i"
    ),
    "iv_curve": _o(
        "regime:=iv_curve_regime regime_enum:@iv_curve_regime regime_note:s "
        "points:[^points_item] ratios:[^ratios_item]"
    ),
    "gex": _o("available:b value:n? as_of:s? note:s"),
    "credit_liquidity_item": _o(
        "key:s label:s unit:^unit source:s cadence:^cadence "
        "change_mode:^change_mode as_of:s? lag_sessions:i value:n? change_1d:n? change_1w:n? "
        "change_1m:n? pct_1y:n?"
    ),
    "series_item": _o(
        "key:s label:s unit:s cadence:^cadence source_ids:[s] avail_rule:s "
        "events_eligible:b obs_date:s? available_date:s? value:n? change_1w:n? "
        "change_1m:n? expanding_percentile:n? n_obs:i history_start_observed:s? "
        "percentile_status:=plumbing_percentile_status "
        "percentile_status_enum:@plumbing_percentile_status "
        "freshness_status:=plumbing_freshness_status "
        "freshness_status_enum:@plumbing_freshness_status expected_obs:s? "
        "caveats:[s]"
    ),
    "basis": {"type": "string", "enum": ["wednesday_level", "week_average"]},
    "unit_2": {"type": "string", "const": "tn_usd"},
    "balance_sheet_components_item": _o(
        "key:s label:s basis:^basis unit:^unit_2 obs_date:s? value:n?"
    ),
    "series": {"type": "string", "const": "NFCILEVERAGE"},
    "leverage_legend": _o(
        "series:^series sign_state:=leverage_sign_state "
        "sign_state_enum:@leverage_sign_state positive_meaning:s "
        "negative_meaning:s zero_meaning:s methodology_caveat:s"
    ),
    "funding_credit_leverage": _o(
        "as_of:s? methodology_version:s evidence_status:^evidence_status "
        "predictive_validity:^predictive_validity summary:^plumbing "
        "reserves_4w_change_tn:n? reserves_13w_change_tn:n? "
        "srf_takeup_days_252:i? series:[^series_item] balance_sheet_obs_date:s? "
        "balance_sheet_note:s "
        "balance_sheet_components:[^balance_sheet_components_item] "
        "leverage_legend:^leverage_legend caveats:[s]"
    ),
    "flow_kind": {"type": "string", "const": "block_active_flow_proxy"},
    "rows_item_2": _o(
        "symbol:s label:s flow_kind:^flow_kind as_of:s? large_in:n? large_out:n? "
        "large_net:n? large_net_5d:n? total_net:n? large_share_pct:n? sessions:i"
    ),
    "etf_flow_proxy": _o(
        "flow_kind:^flow_kind label:s disclaimer:s connected:b rows:[^rows_item_2]"
    ),
    "iv_point_nullable": _o(
        "key:s label:s source:s as_of:s? value:n? change_1d:n? change_1w:n? "
        "change_1m:n? pct_1y:n? pct_5y:n? obs_count:i",
        nullable=True,
    ),
    "term_ratio_nullable": _o(
        "key:s label:s as_of:s? ratio:n? spread:n? inverted:b? pct_1y:n? pct_5y:n? obs_count:i",
        nullable=True,
    ),
    "weekly_implied_move_basis": {
        "type": "string",
        "const": "risk_neutral_implied_dispersion_not_sr_wall",
    },
    "weekly_implied_move_pct": _o(
        "spx_1w_pct:n? ndx_1w_pct:n? basis:^weekly_implied_move_basis",
        nullable=True,
    ),
    "expected_range_basis": {
        "type": "string",
        "const": "gex_calibrated_statistical_dispersion_not_sr_wall",
    },
    "expected_range_gex_regime": {
        "type": "string",
        "enum": ["positive_dampening", "negative_amplifying", "neutral", "unavailable"],
    },
    "expected_range_band_source": {
        "type": "string",
        "enum": ["gex_band_68", "raw_1sigma"],
    },
    "expected_range_prior_status": {
        "type": "string",
        "enum": ["in_band", "upper_exceed", "lower_exceed"],
    },
    "expected_range_intraday_breach": {
        "type": "string",
        "enum": ["none", "upper", "lower", "both", "unknown"],
    },
    "range_band": _o("low:n high:n width_pct:n"),
    "range_band_nullable": _o("low:n high:n width_pct:n", nullable=True),
    "structure_anchors": _o("ema20:n? ma50:n? ma200:n? atr14_pct:n?"),
    "expected_range_horizon": _o(
        "horizon_days:i label:s raw_sigma_pct:n raw_1sigma:^range_band "
        "calibrated:b regime_obs_count:i z_p68:n? z_p80:n? z_p90:n? q16_z:n? q84_z:n? "
        "hist_in_1sigma_pct:n? hist_in_1_5sigma_pct:n? "
        "gex_band_68:^range_band_nullable gex_tail_90:^range_band_nullable "
        "calibration_note:s? event_1d_iv_key:s? event_1d_sigma_pct:n?"
    ),
    "prior_1d_check": _o(
        "prior_as_of:s band_source:^expected_range_band_source band_low:n band_high:n "
        "actual_close:n actual_high:n? actual_low:n? realized_return_pct:n realized_z:n? "
        "status:^expected_range_prior_status intraday_breach:^expected_range_intraday_breach",
        nullable=True,
    ),
    "symbol_expected_range": _o(
        "symbol:s label:s as_of:s close:n iv_key:s iv_value:n iv_as_of:s "
        "gex_proxy:s? gex_value_bn:n? gex_as_of:s? "
        "gex_regime:^expected_range_gex_regime basis:^expected_range_basis "
        "anchors:^structure_anchors horizons:[^expected_range_horizon] "
        "prior_1d_check:^prior_1d_check"
    ),
    "expected_ranges": _o(
        "basis:^expected_range_basis min_regime_obs:i disclaimer:s "
        "symbols:[^symbol_expected_range]",
        nullable=True,
    ),
    "snapshot_volatility": _o(
        "volatility_version:s iv_curve:^iv_curve gex:^gex "
        "credit_liquidity:[^credit_liquidity_item] "
        "funding_credit_leverage:^funding_credit_leverage "
        "etf_flow_proxy:^etf_flow_proxy "
        "vvix:^iv_point_nullable vix1d:^iv_point_nullable "
        "vix1d_vix_ratio:^term_ratio_nullable "
        "weekly_implied_move_pct:^weekly_implied_move_pct "
        "expected_ranges:^expected_ranges",
        opt="vvix vix1d vix1d_vix_ratio weekly_implied_move_pct expected_ranges",
    ),
    "pullback_window": _o(
        "version:s active:b phase:=pullback_phase phase_enum:@pullback_phase "
        "as_of:s? t_high:s? t_low:s? spx_drawdown_pct:n? spx_rebound_pct:n? "
        "spx_atr_pct:n? sessions_since_high:i?"
    ),
    "summary_item": _o("key:s label:s note:s change_1w:n? above_ma50:b?"),
    "stretch": _o(
        "as_of:s? stale:b obs_days:i history_start:s? rank_basis_start:s? "
        "ext50_pct:n? ext50_pct_rank:n? ext50_obs:i ext200_pct:n? "
        "ext200_pct_rank:n? ext200_obs:i sigma_200d:n? sigma_200d_pct_rank:n? "
        "sigma_200d_obs:i rv20_pct:n? rv20_pct_rank:n? rv20_obs:i "
        "rv20_rv60_ratio:n? rel63_pct:n? rel63_as_of:s? "
        "rank_null_reason:=stretch_null_reason? "
        "rank_null_reason_enum:@stretch_null_reason? is_custom_basket:b "
        "basket_caveat:s? evidence_status:^evidence_status",
        nullable=True,
    ),
    "rows_item_3": _o(
        "symbol:s label:s rel_1d:n? rel_1w:n? rel_1m:n? rel_3m:n? rel_6m:n? "
        "trend:s trend_enum:@market_trend drawdown:n? rvol_1d:n? rvol_5d:n? "
        "large_net:n? large_net_5d:n? flow_date:s? quadrant:s? "
        "quadrant_enum:@rrg_quadrant? as_of:s? lag_sessions:i gap:s? stretch:^stretch "
        "cluster:=theme_cluster? cluster_enum:@theme_cluster? "
        "weighting_mode:=sector_weighting_mode "
        "weighting_mode_enum:@sector_weighting_mode median_1w:n? median_1m:n? "
        "median_3m:n? skew_gap_1w:n? skew_gap_1m:n? hype_share_1w:n? "
        "is_local_hype:b? spec_spread_1w:n? breadth_ema20_pct:n? "
        "breadth_sma50_pct:n? leader_count:i? spec_count:i? flow_coverage:s?"
    ),
    "groups_item_2": _o("key:s title:s computed:i rows:[^rows_item_3]"),
    "period": {"type": "string", "enum": ["day", "week"]},
    "points_item_2": _o("date:s close_date:s? ratio:n momentum:n"),
    "trails_item": _o(
        "symbol:s label:s group:s period:^period quadrant:s "
        "quadrant_enum:@rrg_quadrant points:[^points_item_2]"
    ),
    "snapshot_sectors": _o(
        "rrg_version:s stretch_version:s stretch_min_obs:i "
        "evidence_status:^evidence_status tier_version:s basket_version:s "
        "resilience_version:s tier_benchmark_status:=tier_benchmark_status "
        "tier_benchmark_status_enum:@tier_benchmark_status "
        "tier_benchmark_warning:s? pullback_window:^pullback_window "
        "weekly_rrg_as_of:s? daily_rrg_as_of:s? "
        "flows_connected:b summary:[^summary_item] groups:[^groups_item_2] "
        "trails:[^trails_item]"
    ),
    "contains_personal_weights": {"type": "boolean", "const": False},
    "holdings_item": _o("asset:s name:s? weight:n"),
    "etfs_item": _o(
        "etf:s as_of:s? fetched_at:s? constituent_count:i weight_sum_pct:n "
        "is_top_holdings_snapshot:b "
        "coverage_status_enum:@holdings_coverage_status coverage_note:s "
        "holdings:[^holdings_item]"
    ),
    "snapshot_holdings": _o(
        "contains_personal_weights:^contains_personal_weights etf_count:i etfs:[^etfs_item]"
    ),
    "macro_context": _o(
        "as_of:s? real10y_level_pct:n? real10y_as_of:s? real10y_percentile_5y:n? "
        "real10y_sample_days:i risk_conclusion_key:s risk_conclusion_label:s "
        "risk_conclusion_enum:@risk_conclusion risk_level:=risk_state "
        "risk_level_enum:@risk_state risk_duration_days:i?"
    ),
    "earnings_coverage": _o("start:s end:s", nullable=True),
    "rev_30d": _o(
        "window_days:i baseline_date:s? baseline_eps:n? current_eps:n? "
        "change_pct:n? direction:s? direction_enum:@revision_direction?"
    ),
    "eps_revisions": _o("fiscal_year_end:s? rev_30d:^rev_30d rev_90d:^rev_30d note:s?"),
    "pe_5y": _o("current:n? p20:n? median:n? p80:n? percentile_5y:n? sample_days:i"),
    "quarters_item": _o(
        "date:s period:s? revenue:n? gross_margin_pct:n? operating_cash_flow:n? "
        "net_income:n? cfo_to_net_income:n? accounts_receivable:n? "
        "revenue_yoy_pct:n? ar_yoy_pct:n?"
    ),
    "quality_4q": _o(
        "quarters:[^quarters_item] gross_margin_trend:s? "
        "gross_margin_trend_enum:@margin_trend? ttm_cfo_to_net_income:n? "
        "cfo_quality_warning:b ar_outpacing_revenue_warning:b notes:[s]"
    ),
    "bands_item": _o(
        "metric:=price_band_metric metric_enum:@price_band_metric label:s "
        "is_primary:b current_multiple:n? p20_multiple:n? median_multiple:n? "
        "p80_multiple:n? percentile_5y:n? p20_price:n? median_price:n? "
        "p80_price:n? band_position_pct:n? position_zone:=price_band_zone? "
        "position_zone_enum:@price_band_zone? position_label:s? "
        "independent_quarters:i sample_days:i na_ratio_pct:n? suppressed:b "
        "suppression_reason:s? basis_note:s?"
    ),
    "price_bands": _o(
        "primary_metric:=price_band_metric? "
        "primary_metric_enum:@price_band_metric? primary_label:s? "
        "primary_p20_price:n? primary_median_price:n? primary_p80_price:n? "
        "primary_percentile_5y:n? primary_position_zone:=price_band_zone? "
        "primary_position_zone_enum:@price_band_zone? primary_position_label:s? "
        "primary_independent_quarters:i? bands:[^bands_item] reference_note:s"
    ),
    "grid_item": _o("discount_rate_pct:n terminal_growth_pct:n implied_start_growth_pct:n?"),
    "reverse_dcf_range": _o(
        "eligible:b ineligible_reason:s? base_discount_rate_pct:n "
        "base_terminal_growth_pct:n base_implied_growth_pct:n? "
        "min_implied_growth_pct:n? max_implied_growth_pct:n? "
        "sbc_adjusted_fcf_ttm:n? sbc_adjusted_implied_growth_pct:n? "
        "revenue_cagr_3y_pct:n? expectation_gap_pp:n? grid:[^grid_item] "
        "horizon_note:s"
    ),
    "mapping_source": {
        "type": ["string", "null"],
        "enum": ["spx_constituent", "gics_sector", None],
    },
    "sector_context": _o(
        "sector_etf:s? sector_etf_label:s? mapping_source:^mapping_source "
        "as_of:s? rrg_quadrant:s? rrg_quadrant_enum:@rrg_quadrant? rs_ratio:n? "
        "rs_momentum:n? rel_1m_pct:n? rel_3m_pct:n?"
    ),
    "rows_item_4": _o(
        "symbol:s name:s? sector:s? industry:s? as_of:s? data_date:s? currency:s? "
        "adr_note:s? suggested_model:=business_model "
        "suggested_model_enum:@business_model active_model:=business_model "
        "active_model_enum:@business_model model_label:s model_reason:s "
        "model_overridden:b price:n? market_cap:n? enterprise_value:n? shares:n? "
        "net_debt:n? net_cash:n? fiscal_years:[s] eps_ttm:n? eps_fy1:n? "
        "eps_fy2:n? revenue_ttm:n? revenue_fy1:n? revenue_fy2:n? analysts_eps:i? "
        "analyst_target_low:n? analyst_target_median:n? analyst_target_high:n? "
        "eps_revisions:^eps_revisions next_earnings:s? days_to_earnings:i? "
        "earnings_status:=earnings_status earnings_status_enum:@earnings_status "
        "ttm_pe:n? forward_pe_fy1:n? forward_pe_fy2:n? pe_5y:^pe_5y "
        "reverse_dcf_growth_pct:n? discount_rate_pct:n? fcf_ttm:n? "
        "fcf_yield_pct:n? sbc_ttm:n? sbc_to_mcap_pct:n? sbc_to_fcf_pct:n? "
        "pb_now:n? book_value_per_share:n? pb_5y:^pe_5y ps_now:n? ps_5y:^pe_5y "
        "gross_margin_ttm_pct:n? gross_margin_5y_pct:n? "
        "normalized_net_margin_pct:n? normalized_pe:n? peak_low_pe_trap:b "
        "peak_low_pe_trap_reason:s? ev_ntm_sales:n? ev_sales_ttm:n? "
        "revenue_yoy_pct:n? fcf_margin_pct:n? rule_of_40:n? ebitda_ttm:n? "
        "ev_ebitda_ttm:n? ocf_ttm:n? p_ocf_ttm:n? capex_to_revenue_pct:n? "
        "cash_and_st_investments:n? cash_runway_quarters:n? cash_runway_months:n? "
        "cash_runway_note:s? quality_4q:^quality_4q price_bands:^price_bands "
        "reverse_dcf_range:^reverse_dcf_range sector_context:^sector_context "
        "limitations:[s] facts_source:s? estimates_source:s?"
    ),
    "valuation_facts": _o(
        "version:s risk_free:n? macro_context:^macro_context "
        "earnings_coverage:^earnings_coverage rows:[^rows_item_4]"
    ),
    "scenarios_item": _o(
        "case:=scenario_case case_enum:@scenario_case label:s assumption:n "
        "assumption_unit:s target_price:n upside_pct:n"
    ),
    "sensitivity_item": _o("row_label:s row_value:n bear_price:n base_price:n bull_price:n"),
    "valuation_calc": _o(
        "version:s symbol:s? method:=calc_method method_enum:@calc_method price:n "
        "implied_metric_name:s implied_metric_value:n? implied_metric_unit:s "
        "scenarios:[^scenarios_item] sensitivity_row_axis:s "
        "sensitivity_col_axis:s sensitivity:[^sensitivity_item] "
        "stateless_notice:s"
    ),
    "items_item": _o(
        "symbol:s version:i status:=dossier_status status_enum:@dossier_status "
        "title:s source_label:s business_model:=business_model "
        "business_model_enum:@business_model method:=calc_method "
        "method_enum:@calc_method research_as_of:s review_by:s published_at:s "
        "price:n? bear_target:n? base_target:n? bull_target:n? base_upside_pct:n? "
        "prob_weighted_target:n? prob_weighted_upside_pct:n? "
        "range_position_pct:n? fired_trigger_count:i invalidate_fired_count:i "
        "unknown_trigger_count:i manual_review_due_count:i "
        "freshness_state:=dossier_freshness_state "
        "freshness_state_enum:@dossier_freshness_state earnings_since_research:b "
        "filing_since_research:b review_overdue:b price_drift_pct:n? "
        "price_drifted:b"
    ),
    "valuation_dossier_list": _o("dossier_version:s items:[^items_item]"),
    "pillars_item": _o("id:s title:s detail:s evidence:[s]"),
    "thesis": _o("summary:s pillars:[^pillars_item] variant_perception:s"),
    "horizon_months": {"type": "integer", "enum": [12, 24, 36]},
    "unit_3": {"type": "string", "enum": ["%", "$", "x", "abs"]},
    "drivers_item": _o("metric:s label:s current:n target:n unit:^unit_3 by:s evidence:[s]"),
    "catalysts_item": _o(
        "window_start:s window_end:s label:s skew:=dossier_catalyst_skew "
        "skew_enum:@dossier_catalyst_skew links:[=scenario_case] evidence:[s]"
    ),
    "runway": _o(
        "horizon_months:^horizon_months drivers:[^drivers_item] catalysts:[^catalysts_item]"
    ),
    "authored_metrics": {
        "type": "object",
        "additionalProperties": {
            "type": "object",
            "required": ["value", "as_of", "evidence"],
            "properties": {
                "value": {"type": "number"},
                "as_of": {"type": "string"},
                "evidence": {"type": ["string", "null"]},
            },
            "additionalProperties": True,
        },
    },
    "rows_item_5": _o(
        "symbol:s role:=dossier_peer_role role_enum:@dossier_peer_role "
        "rationale:s authored_metrics:^authored_metrics"
    ),
    "peers": _o("basis:=calc_method basis_enum:@calc_method rows:[^rows_item_5]"),
    "pinned": _o("net_debt:n? shares:n? as_of:s?", nullable=True),
    "bear": _o(
        "probability:n multiple:n driver_value:n driver_label:s narrative:s declared_target:n?"
    ),
    "scenarios": _o("bear:^bear base:^bear bull:^bear"),
    "valuation": _o(
        "method:=calc_method method_enum:@calc_method target_horizon:s "
        "capital_structure:=dossier_capital_structure "
        "capital_structure_enum:@dossier_capital_structure pinned:^pinned "
        "scenarios:^scenarios discount_rate:n? terminal_growth:n years:i"
    ),
    "check": {
        "anyOf": [
            {
                "type": "object",
                "required": ["kind", "metric", "op", "value"],
                "properties": {
                    "kind": {"type": "string", "const": "metric"},
                    "metric": {"type": "string"},
                    "op": {"type": "string"},
                    "value": {"type": ["number", "string"]},
                },
                "additionalProperties": True,
            },
            {
                "type": "object",
                "required": ["kind", "check_by"],
                "properties": {
                    "kind": {"type": "string", "const": "manual"},
                    "check_by": {"type": "string"},
                },
                "additionalProperties": True,
            },
        ]
    },
    "triggers_item": _o(
        "id:s effect:=dossier_trigger_effect effect_enum:@dossier_trigger_effect "
        "check:^check label:s review_note:s"
    ),
    "evidence_item": _o(
        "id:s kind:=dossier_evidence_kind kind_enum:@dossier_evidence_kind "
        "title:s publisher:s as_of:s url:s?"
    ),
    "dossier": _o(
        "schema_version:s symbol:s title:s source_label:s research_as_of:s "
        "review_by:s business_model:=business_model "
        "business_model_enum:@business_model thesis:^thesis runway:^runway "
        "peers:^peers valuation:^valuation triggers:[^triggers_item] "
        "evidence:[^evidence_item] limitations:[s] version:i "
        "status:=dossier_status status_enum:@dossier_status published_at:s "
        "price_at_publish:n? price_as_of_at_publish:s? content_sha256:s "
        "dossier_version:s"
    ),
    "bear_2": _o("target_price:n? upside_pct:n? declared_target:n? declared_mismatch_pct:n?"),
    "targets": _o("bear:^bear_2 base:^bear_2 bull:^bear_2"),
    "prob_weighted": _o("target_price:n? upside_pct:n?"),
    "consensus_gap": _o("driver_label:s author:n consensus:n gap_pct:n source:s", nullable=True),
    "kind": {"type": "string", "enum": ["metric", "manual"]},
    "observed": {"type": ["number", "string", "null"]},
    "triggers_item_2": _o(
        "id:s effect:=dossier_trigger_effect effect_enum:@dossier_trigger_effect "
        "label:s review_note:s kind:^kind state:=dossier_trigger_state "
        "state_enum:@dossier_trigger_state observed:^observed observed_as_of:s?"
    ),
    "freshness": _o(
        "days_since_research:i review_overdue:b earnings_since_research:b "
        "filing_since_research:b price_drift_pct:n? price_drifted:b "
        "state:=dossier_freshness_state state_enum:@dossier_freshness_state"
    ),
    "resolved_metrics": {
        "type": "object",
        "additionalProperties": {
            "type": "object",
            "required": ["value", "source", "source_enum", "as_of"],
            "properties": {
                "value": {"type": ["number", "null"]},
                "source": {"type": "string", "enum": ["live", "authored", "missing"]},
                "source_enum": {"$ref": "#/$defs/DossierPeerMetricSourceEnum"},
                "as_of": {"type": ["string", "null"]},
            },
            "additionalProperties": True,
        },
    },
    "peers_item": _o(
        "symbol:s role:=dossier_peer_role role_enum:@dossier_peer_role "
        "rationale:s in_tb:b as_of:s? metrics:m:n? "
        "authored_metrics:^authored_metrics resolved_metrics:^resolved_metrics"
    ),
    "live": _o(
        "as_of:s? price:n? targets:^targets prob_weighted:^prob_weighted "
        "range_position_pct:n? consensus_gap:^consensus_gap "
        "triggers:[^triggers_item_2] freshness:^freshness peers:[^peers_item] "
        "warnings:[s]"
    ),
    "valuation_dossier_get": _o("dossier:^dossier live:^live"),
    "versions_item": _o(
        "version:i status:=dossier_status status_enum:@dossier_status title:s "
        "source_label:s research_as_of:s review_by:s published_at:s "
        "price_at_publish:n? price_as_of_at_publish:s? content_sha256:s "
        "method:=calc_method method_enum:@calc_method bear_multiple:n? "
        "base_multiple:n? bull_multiple:n? base_driver_label:s? "
        "base_driver_value:n? base_declared_target:n? pillar_count:i "
        "trigger_count:i"
    ),
    "valuation_dossier_history": _o("symbol:s versions:[^versions_item]"),
    "dossier_2": _o(
        "schema_version:s symbol:s title:s source_label:s research_as_of:s "
        "review_by:s business_model:=business_model "
        "business_model_enum:@business_model thesis:^thesis runway:^runway "
        "peers:^peers valuation:^valuation triggers:[^triggers_item] "
        "evidence:[^evidence_item] limitations:[s]"
    ),
    "valuation_dossier_validate": _o(
        "valid:b dossier_version:s content_sha256:s dossier:^dossier_2 live:^live"
    ),
    "read_only": {"type": "boolean", "const": True},
    "kind_2": {"type": "string", "enum": ["panel", "workstation", "sqlite"]},
    "date_range": _o("start:s? end:s?"),
    "panel": _o(
        "kind:^kind_2 path:s? exists:b readable:b "
        "status_enum:@legacy_source_status symbols:i bars:i invalid_rows:i "
        "date_range:^date_range error:s?"
    ),
    "overlap": _o("symbols:i checked_bars:i mismatch_symbols:i mismatches:m:i"),
    "legacy_check": _o(
        "read_only:^read_only legacy_dir:s? panel:^panel workstation:^panel "
        "extra_sqlite_files:[^panel] overlap:^overlap"
    ),
    "screens_item": _o(
        "screen:s path:s status:i bytes:i ms:n ok:b status_enum:@warm_screen_status error:s",
        opt="error",
    ),
    "warm": _o(
        "base:s generation:i? total_ms:n ok:b status_enum:@warm_overall_status "
        "screens:[^screens_item]"
    ),
    "params": _o(
        "min_bars:i strong_xl_top_k:i strong_theme_top_k:i "
        "strong_sector_min_rel_1m:n w_63:n w_126:n w_252:n "
        "sector_scope:=sector_scope only_pullback:b top_n:i streak_top_n:i "
        "streak_window:i pick_top_pool:i pick_count:i min_rel_1m:n high_window:i "
        "min_pullback_pct:n max_pullback_pct:n max_ema_gap_pct:n "
        "max_pullback_rvol:n require_volume_contraction:b min_price:n "
        "min_avg_dollar_volume:n earnings_blackout_days:i min_adr20_pct:n "
        "min_market_cap:n? max_ann_vol:n? max_single_day_gap_pct:n? "
        "max_atr_pct:n? min_ttm_revenue:n? require_positive_ocf:b "
        "require_positive_net_income:b min_revenue_yoy_pct:n? "
        "min_gross_margin_pct:n? max_ttm_pe:n? exclude_sectors:[s] "
        "exclude_subindustries:[s] per_sector_cap:i? delta_lookback_sessions:i "
        "with_valuation_brief:b"
    ),
    "group": {"type": "string", "enum": ["xl", "themes"]},
    "strong_xl_item": _o(
        "symbol:s label:s group:^group strong:b quadrant:s? "
        "quadrant_enum:@rrg_quadrant? trend:s trend_enum:@market_trend rel_1m:n?"
    ),
    "valuation_brief": _o(
        "business_model:=business_model business_model_enum:@business_model "
        "market_cap:n? mcap_source:s? revenue_ttm:n? revenue_yoy_pct:n? "
        "gross_margin_ttm_pct:n? ocf_ttm:n? fcf_ttm:n? fcf_yield_pct:n? ttm_pe:n? "
        "forward_pe_fy1:n? pe_5y_pct:n? pb_now:n? ps_now:n? ev_sales_ttm:n? "
        "ev_ebitda_ttm:n? peak_low_pe_trap:b cfo_quality_warning:b "
        "ar_outpacing_revenue_warning:b facts_source:s? data_date:s?",
        nullable=True,
    ),
    "featured_picks_item": _o(
        "symbol:s as_of:s rank:i close:n primary_sector:s? "
        "primary_sector_label:s? sector_rank:i? sector_total:i? theme_tags:[s] "
        "theme_labels:[s] strong_xl:s? strong_themes:[s] strong_sectors:[s] "
        "in_strong_xl:b in_strong_theme:b in_strong_sector:b trend_state:s "
        "trend_state_enum:@momentum_trend_state ema10:n ema20:n ema50:n ma200:n "
        "rel_1m:n? rel_3m:n? pullback_pct:n ema_gap_pct:n rvol_5d:n? "
        "avg_dollar_volume_20d:n? next_earnings:s? days_to_earnings:i? "
        "earnings_status:=earnings_status earnings_status_enum:@earnings_status "
        "z_63d:n? z_126d:n? z_252d:n? r2_126d:n? downside_vol:n? z_composite:n "
        "momentum_rank_pct:n score:n rank_change_1d:i? rank_change_5d:i? "
        "streak_days:i days_in_top_20d:i is_new_entry:b pullback_ready:b "
        "pullback_reasons:[s] is_featured:b featured_rank:i? featured_reason:s? "
        "adr20_pct:n? atr14_pct:n? ann_vol_63d:n? max_single_day_gap_126d:n? "
        "market_cap:n? mcap_source:s? ttm_revenue:n? ttm_net_income:n? ttm_ocf:n? "
        "revenue_yoy_pct:n? gross_margin_pct:n? net_margin_pct:n? ttm_pe:n? "
        "ttm_ps:n? ttm_fcf_yield_pct:n? subindustry:s? final_rank:i? "
        "weekly_status:=weekly_status? weekly_status_enum:@weekly_status? "
        "prior_rank:i? valuation_brief:^valuation_brief"
    ),
    "coverage_2": _o(
        "universe_count:i evaluated_count:i insufficient_history_count:i "
        "tagged_count:i untagged_count:i pullback_ready_count:i strong_xl_count:i "
        "strong_theme_count:i uptrend_count:i broken_count:i new_entry_count:i "
        "featured_pick_count:i excluded_by_market_cap:i excluded_by_vol_or_gap:i "
        "excluded_by_fundamental:i excluded_by_missing_data:i "
        "excluded_by_sector_or_subindustry:i excluded_by_sector_cap:i "
        "survivorship_bias_disclosed:b"
    ),
    "new_weekly_entrants_item": _o(
        "symbol:s primary_sector:s? current_rank:i global_rank:i prior_rank:i? "
        "rank_change:i? score:n pullback_ready:b"
    ),
    "dropped_from_top_item": _o(
        "symbol:s primary_sector:s? prior_rank:i current_rank:i? "
        "drop_reason:=drop_reason drop_reason_enum:@drop_reason"
    ),
    "weekly_delta": _o(
        "lookback_sessions:i as_of:s? prior_as_of:s? effective_top_n:i "
        "insufficient_history:b new_weekly_entrants:[^new_weekly_entrants_item] "
        "sustained_leaders:[^new_weekly_entrants_item] "
        "pullback_ready:[^new_weekly_entrants_item] "
        "dropped_from_top:[^dropped_from_top_item]"
    ),
    "momentum_scan": _o(
        "version:s screener_version:s sector_scope:=sector_scope "
        "sector_scope_enum:@sector_scope only_pullback:b sector:s? params:^params "
        "strong_xl:[^strong_xl_item] strong_themes:[^strong_xl_item] "
        "featured_picks:[^featured_picks_item] streak_window_days:i "
        "sector_options:[^strong_xl_item] coverage:^coverage_2 "
        "weekly_delta:^weekly_delta earnings_coverage:^earnings_coverage "
        "candidates:[^featured_picks_item]"
    ),
    "category": {
        "type": "string",
        "enum": [
            "macro_valuation",
            "volatility_tail",
            "credit_liquidity",
            "sector_fundamental",
            "breadth_rotation",
            "custom",
        ],
    },
    "triggered": _o(
        "sample_count:i win_rate_pct:n? median_return_pct:n? mean_return_pct:n? "
        "median_drawdown_pct:n? max_drawdown_pct:n? median_runup_pct:n? "
        "max_runup_pct:n? payoff_ratio:n? profit_factor:n?"
    ),
    "horizons_item": _o(
        "horizon_days:i triggered:^triggered control:^triggered "
        "unconditional:^triggered spread_median_return_pp:n? "
        "spread_median_drawdown_pp:n?"
    ),
    "gate": _o(
        "metric:=event_gate_metric metric_enum:@event_gate_metric "
        "direction:=event_gate_direction direction_enum:@event_gate_direction "
        "primary_horizon:i min_samples:i min_spread_pp:n "
        "min_independent_episodes:i observed_samples:i observed_spread_pp:n? "
        "observed_episodes:i passed:b status_enum:@event_gate_status reasons:[s]"
    ),
    "report": _o(
        "events_version:s event_key:s name:s category:^category rationale:s "
        "target_symbol:s date_range:^date_range total_calendar_days:i "
        "evaluated_days:i insufficient_days:i triggered_days:i control_days:i "
        "control_mode:=event_control_mode control_mode_enum:@event_control_mode "
        "independent_episodes:i horizons:[^horizons_item] gate:^gate "
        "overfitting_warnings:[s] invalidation_conditions:[s]"
    ),
    "mode": {"type": "string", "enum": ["descriptive", "explore", "promote_check"]},
    "verdict": {
        "type": "string",
        "enum": [
            "descriptive",
            "fail_dev",
            "pass_dev",
            "fail_fdr",
            "fail_oos",
            "insufficient_oos",
            "promotable",
            "error",
        ],
    },
    "dev_range": _o("start:s? end:s? purge_end:s? embargo_days:i"),
    "oos_range": _o("start:s end:s?"),
    "same_sign": _o("count:i required:i rate:n?"),
    "status": {"type": "string", "enum": ["ok", "insufficient"]},
    "onset_levels_item": {
        "type": "string",
        "enum": ["joint", "trend_only", "unconditional", "missing"],
    },
    "incremental": _o(
        "status:^status passed:b n_onsets:i joint_onsets:i trend_only_onsets:i "
        "unconditional_onsets:i missing_onsets:i fallback_onset_share:n "
        "onset_levels:[^onset_levels_item] reason:s?"
    ),
    "status_2": {"type": "string", "enum": ["pass", "fail", "na"]},
    "folds_item": _o(
        "fold_index:i date_start:s? date_end:s? evaluable_days:i n_episodes:i "
        "mean_excess_pp:n? same_sign_rate:n? status:^status_2"
    ),
    "walk_forward": _o(
        "evaluable_folds:i passing_folds:i passed:b reason:s? folds:[^folds_item]", nullable=True
    ),
    "leave_one_episode_out": _o(
        "total_excess_pp:n? best_episode_excess_pp:n? max_episode_share:n? "
        "mean_without_best_pp:n? passed:b reason:s?",
        nullable=True,
    ),
    "crises_item": _o(
        "crisis_key:s window_start:s window_end:s covered:b dropped_episodes:i "
        "remaining_episodes:i mean_excess_pp:n? status:^status_2"
    ),
    "leave_one_crisis_out": _o(
        "covered_crises:i passed:b reason:s? crises:[^crises_item]", nullable=True
    ),
    "status_3": {"type": "string", "enum": ["pass", "fail", "not_applicable"]},
    "parameter": {"type": "string", "enum": ["threshold", "window"]},
    "direction": {"type": "string", "enum": ["-20%", "+20%"]},
    "variants_item": _o(
        "label:s condition_index:i parameter:^parameter direction:^direction "
        "original_value:n perturbed_value:n n_episodes_dev:i mean_excess_pp:n? "
        "passed:b"
    ),
    "parameter_plateau": _o(
        "status:^status_3 passed:b min_required_episodes:i "
        "min_required_excess_pp:n? reason:s? variants:[^variants_item]",
        nullable=True,
    ),
    "sampler": {"type": "string", "enum": ["stars_and_bars", "dp_exact"]},
    "placebo": _o(
        "stat_obs:n p_value:n n_perm:i perm_seed:s ge_count:i k_onsets:i "
        "eligible_days:i extended_adaptive:b sampler:^sampler",
        nullable=True,
    ),
    "fdr": _o(
        "hypothesis_family:s n_specs:i m_families:i? simes_p:n rank:i "
        "bh_threshold:n q_value:n family_passed:b registered_p:n? "
        "rank_in_family:i? within_family_alpha:n? within_family_threshold:n? "
        "within_family_q:n? passed:b",
        nullable=True,
    ),
    "status_4": {"type": "string", "enum": ["pass", "fail", "insufficient_oos"]},
    "oos": _o(
        "oos_start:s oos_end:s? evaluable_days:i n_episodes:i "
        "missing_baseline_episodes:i mean_excess_pp:n? median_excess_pp:n? "
        "win_rate:n? status:^status_4 passed:b oos_peek_count:i "
        "oos_contaminated:b onset_dates:[s] onset_excess_pp:[n] reason:s?",
        nullable=True,
    ),
    "dsr": _o(
        "dsr:n? sr_episode:n? sr_star:n? skewness:n? kurtosis:n? n_trials:i "
        "k_episodes:i valid:b reason:s?",
        nullable=True,
    ),
    "bootstrap_ci": _o(
        "mean_pp:n ci_low_pp:n ci_high_pp:n n_boot:i k_episodes:i excludes_zero:b", nullable=True
    ),
    "split": {"type": "string", "enum": ["dev", "oos"]},
    "cycle_breakdown_item": _o(
        "cycle_key:s label:s start_date:s end_date:s? split:^split covered:b "
        "evaluable_days:i n_episodes:i mean_excess_pp:n? win_rate_pct:n?"
    ),
    "protocol_v2": _o(
        "protocol_version:s mode:^mode verdict:^verdict event_key:s name:s "
        "target_symbol:s spec_hash:s hypothesis_family:s? data_fingerprint:s "
        "primary_horizon:i metric:=event_gate_metric "
        "direction:=event_gate_direction direction_sign:i "
        "control_mode:=event_control_mode dev_range:^dev_range "
        "oos_range:^oos_range dev_evaluable_days:i n_episodes_dev:i "
        "dev_onset_dates:[s] dev_onset_excess_pp:[n] stat_obs:n? "
        "median_excess_pp:n? min_spread_pp:n same_sign:^same_sign "
        "incremental:^incremental walk_forward:^walk_forward "
        "leave_one_episode_out:^leave_one_episode_out "
        "leave_one_crisis_out:^leave_one_crisis_out "
        "parameter_plateau:^parameter_plateau placebo:^placebo fdr:^fdr oos:^oos "
        "dsr:^dsr bootstrap_ci:^bootstrap_ci wfe_dev:n? wfe_oos:n? "
        "cycle_breakdown:[^cycle_breakdown_item] dev_pass:b? fdr_pass:b? "
        "oos_pass:b? failure_reasons:[s]"
    ),
    "live_2": _o(
        "event_key:s name:s status:=event_prompt_status "
        "status_enum:@event_prompt_status triggered:b prompt:s as_of:s? "
        "data_as_of:s? lagging_readings:[s]"
    ),
    "event_backtest": _o(
        "report:^report protocol_v2:^protocol_v2 live:^live_2 legacy_supplement_symbols:i"
    ),
    "engine_version": {"type": "string", "minLength": 1},
    "spec_hash": {"type": "string", "pattern": "^sha256:[0-9a-f]{64}$"},
    "oos_start": {"type": "string", "pattern": "^\\d{4}-\\d{2}-\\d{2}$"},
    "dev_start": {"type": ["string", "null"], "pattern": "^\\d{4}-\\d{2}-\\d{2}$"},
    "n_sessions_dev": {"type": "integer", "minimum": 0},
    "strategy_backtest": _o(
        "engine_version:^engine_version protocol_version:^engine_version "
        "spec_hash:^spec_hash hypothesis_family:^engine_version "
        "objective_enum:=strategy_objective "
        "objective_detail_enum:@strategy_objective "
        "return_basis:=strategy_return_basis "
        "return_basis_enum:@strategy_return_basis data_tier:=strategy_data_tier "
        "data_tier_enum:@strategy_data_tier survivorship_unverified:b "
        "oos_start:^oos_start dev_start:^dev_start dev_end:^dev_start "
        "n_sessions_dev:^n_sessions_dev embargo_sessions:^n_sessions_dev "
        "verdict:=strategy_verdict verdict_enum:@strategy_verdict report:O"
    ),
    "schema_version": {"type": "string", "const": "target_exposure/1"},
    "producer": {"type": "string", "const": "tradingboard"},
    "stability": {"type": "string", "enum": ["experimental", "stable"]},
    "data_hash": {"type": ["string", "null"], "pattern": "^sha256:[0-9a-f]{64}$"},
    "signal_basis": {"type": "string", "const": "close"},
    "fill_convention": {"type": "string", "enum": ["next_open", "next_close"]},
    "sleeve_exposure": {"type": ["number", "null"], "minimum": 0.0, "maximum": 1.0},
    "legs": {
        "type": "array",
        "items": {
            "type": "object",
            "required": [
                "symbol",
                "weight",
                "prev_weight",
                "state",
                "reason_codes",
                "reference_stop",
            ],
            "properties": {
                "symbol": {"type": "string", "minLength": 1},
                "weight": {"type": "number", "minimum": 0.0, "maximum": 1.0},
                "prev_weight": {"type": ["number", "null"], "minimum": 0.0, "maximum": 1.0},
                "state": {"$ref": "#/$defs/StrategyLegStateEnum"},
                "reason_codes": {
                    "type": "array",
                    "items": {"$ref": "#/$defs/StrategyReasonCodeEnum"},
                },
                "reference_stop": {
                    "anyOf": [
                        {"type": "null"},
                        {
                            "type": "object",
                            "required": [
                                "type",
                                "level_raw",
                                "hwm_raw",
                                "trigger_basis",
                                "price_basis_enum",
                                "valid_for_session",
                                "atr_value",
                                "atr_window",
                                "k_atr",
                            ],
                            "properties": {
                                "type": {"type": "string", "const": "atr_trail"},
                                "level_raw": {"type": "number", "exclusiveMinimum": 0.0},
                                "hwm_raw": {"type": "number", "exclusiveMinimum": 0.0},
                                "trigger_basis": {"type": "string", "const": "close"},
                                "price_basis_enum": {"$ref": "#/$defs/StrategyPriceBasisEnum"},
                                "valid_for_session": {
                                    "type": "string",
                                    "pattern": "^\\d{4}-\\d{2}-\\d{2}$",
                                },
                                "atr_value": {"type": "number", "exclusiveMinimum": 0.0},
                                "atr_window": {"type": "integer", "minimum": 2, "maximum": 2520},
                                "k_atr": {"type": "number", "exclusiveMinimum": 0.0},
                            },
                            "additionalProperties": False,
                        },
                    ]
                },
            },
            "additionalProperties": False,
        },
        "maxItems": 50,
    },
    "defensive_allocation": {
        "anyOf": [
            {"type": "null"},
            {
                "type": "object",
                "required": ["symbol", "weight", "prev_weight"],
                "properties": {
                    "symbol": {"type": "string", "minLength": 1},
                    "weight": {"type": "number", "minimum": 0.0, "maximum": 1.0},
                    "prev_weight": {"type": ["number", "null"], "minimum": 0.0, "maximum": 1.0},
                },
                "additionalProperties": False,
            },
        ]
    },
    "trial": {
        "anyOf": [
            {"type": "null"},
            {
                "type": "object",
                "required": [
                    "trial_id",
                    "ledger_head_hash",
                    "verdict_enum",
                    "oos_status_enum",
                    "evidence_grade",
                    "peeks_used",
                    "promoted",
                    "promoted_at",
                ],
                "properties": {
                    "trial_id": {"type": "integer", "minimum": 1},
                    "ledger_head_hash": {"type": "string", "pattern": "^sha256:[0-9a-f]{64}$"},
                    "verdict_enum": {"$ref": "#/$defs/StrategyVerdictEnum"},
                    "oos_status_enum": {"$ref": "#/$defs/StrategyOosStatusEnum"},
                    "evidence_grade": {"type": ["string", "null"]},
                    "peeks_used": {"type": "integer", "minimum": 0, "maximum": 3},
                    "promoted": {"type": "boolean"},
                    "promoted_at": {"type": ["string", "null"]},
                },
                "additionalProperties": False,
            },
        ]
    },
    "commission_bps": {"type": "number", "minimum": 0.0},
    "cash_yield": {"type": "string", "enum": ["US3M", "none"]},
    "cost_assumptions": _o(
        "commission_bps:^commission_bps spread_bps:^commission_bps "
        "slippage_bps:^commission_bps cash_yield:^cash_yield",
        add=False,
    ),
    "strategy_signal": _o(
        "schema_version:^schema_version producer:^producer "
        "engine_version:^engine_version protocol_version:^engine_version "
        "stability:^stability strategy_id:^engine_version "
        "strategy_spec_hash:^spec_hash data_hash:^data_hash "
        "return_basis:=strategy_return_basis "
        "return_basis_enum:@strategy_return_basis data_as_of:^dev_start "
        "signal_for_session:^dev_start signal_basis:^signal_basis "
        "fill_convention:^fill_convention stale:b complete:b actionable:b "
        "missing_reasons:[@strategy_missing_reason] "
        "sleeve_exposure:^sleeve_exposure prev_sleeve_exposure:^sleeve_exposure "
        "legs:^legs defensive_allocation:^defensive_allocation trial:^trial "
        "cost_assumptions:^cost_assumptions",
        opt="defensive_allocation",
        add=False,
        extra={
            "allOf": [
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
            ]
        },
    ),
    "key_2": {"type": "string", "enum": ["bars", "macro", "iv", "positioning", "fundamentals"]},
    "groups_item_3": _o(
        "key:^key_2 label:s fresh:i total:i state:=freshness_group_state "
        "state_enum:@freshness_group_state has_quarantined:b"
    ),
    "stale_item": _o(
        "key:s group:^key_2 as_of:s? lag_sessions:i? sla_sessions:i "
        "state:=freshness_item_state state_enum:@freshness_item_state source:s "
        "last_error:s?"
    ),
    "freshness_2": _o(
        "expected_session:s? groups:[^groups_item_3] stale:[^stale_item] "
        "stale_total:i stale_truncated:b"
    ),
    "data_status": _o(
        "transport:=cli_transport transport_enum:@cli_transport generation:i "
        "as_of:s? cache_entries:i cache_bytes:i freshness:^freshness_2"
    ),
    "group_filter": {
        "anyOf": [
            {
                "type": "array",
                "items": {
                    "type": "string",
                    "enum": ["bars", "macro", "iv", "positioning", "fundamentals"],
                },
            },
            {"type": "null"},
        ]
    },
    "data_stale": _o(
        "transport:=cli_transport transport_enum:@cli_transport generation:i "
        "expected_session:s? group_filter:^group_filter total:i "
        "unfiltered_total:i items:[^stale_item]"
    ),
    "event_trials": _o(
        "valid:b status:=ledger_verify_status status_enum:@ledger_verify_status "
        "count:i? head_id:i? head_hash:s? errors:[s]"
    ),
    "dividends": _o(
        "checked:b sanity_ok:b coverage_symbols:i? dividend_rows:i? "
        "invalid_coverage_rows:i? orphan_dividend_rows:i? non_positive_rows:i? "
        "unmatched_ex_date_rows:i? errors:[s]"
    ),
    "ledger_verify": _o(
        "transport:=cli_transport transport_enum:@cli_transport all_valid:b "
        "status:=ledger_verify_status status_enum:@ledger_verify_status "
        "db_user_version:i? generation:i event_trials:^event_trials "
        "strategy_trials:^event_trials dividends:^dividends"
    ),
    "math_metrics": _o(
        "schema_version:s as_of:s? return_basis:s n_obs:i min_trl:o "
        "time_under_water:o var_es:o vol_drag:o",
        opt="as_of",
        add={},
    ),
    "math_factors": _o(
        "schema_version:s as_of:s? return_basis:s factor_ols:o", opt="as_of", add={}
    ),
    "math_vol": _o(
        "schema_version:s as_of:s? return_basis:s n_obs:i ewma_vol_ann_pct:n? "
        "garch_vol_ann_pct:n? vol_drag:o garch_fit:o? recent_points:[o]",
        opt="as_of ewma_vol_ann_pct garch_vol_ann_pct garch_fit",
        add={},
    ),
    "math_cov": _o("schema_version:s as_of:s? return_basis:s ledoit_wolf:o", opt="as_of", add={}),
    "math_pca": _o("schema_version:s as_of:s? return_basis:s pca:o", opt="as_of", add={}),
    "math_stationarity": _o(
        "schema_version:s as_of:s? n_obs:i stationarity:o", opt="as_of", add={}
    ),
    "split_2": {"type": "string", "enum": ["dev_only", "full_unsealed"]},
    "math_regime_matrix": _o(
        "schema_version:s as_of:s? split:^split_2 basis:s stability:o cross_asset:o?",
        opt="as_of cross_asset",
        add={},
    ),
    "math_cross_asset": _o(
        "schema_version:s as_of:s? window:i return_basis:s symbols:[s] "
        "asset_classes:m:s pca:o ledoit_wolf:o vol_series:[o]",
        opt="as_of",
        add={},
    ),
    "simulate_run": _o(
        "id:i? engine:s scenario_id:s split:^split_2 n_paths:i horizon_sessions:i saved:b report:o",
        opt="id",
        add={},
    ),
    "simulate_list": _o("schema_version:s items:[o]", add={}),
    "simulate_compare": _o("schema_version:s run_a:o run_b:o deltas_b_minus_a:m:n?", add={}),
    "watchlist_list": _o("lists:[o]", opt="lists", add={}),
    "watchlist_sync_tv": _o(
        "plan:[s] portfolio:[s] watch:[s] added:[s] moved:[s] pruned:[s] "
        "generation:i? watchlist_generation:i? prune:b dry_run:b",
        opt="watch generation watchlist_generation prune dry_run",
        add={},
    ),
    "watchlist_trigger_item": _o(
        "id:i symbol:s metric:s op:s value:n note:s active:b created_at:s updated_at:s",
        add={},
    ),
    "watchlist_triggers_list": _o(
        "items:[^watchlist_trigger_item] count:i",
        opt="count",
        add={},
    ),
    "watchlist_triggers_rm": _o(
        "id:i deleted:b dry_run:b",
        opt="dry_run",
        add={},
    ),
    "events_catalog": _o("events_version:s catalog:[o] allowed_targets:[s]", add={}),
    "events_list": _o("events_version:s catalog:[o] events:[o]", add={}),
    "strategies_list": _o(
        "engine_version:s protocol_version:s oos_start:s chain_valid:b items:[o]", add={}
    ),
    "envelope_version": {"type": "string", "const": "1.0"},
    "commands_item": _o(
        "command:s schema_version:s stability:=contract_stability "
        "stability_enum:@contract_stability aliases:[s] summary:s"
    ),
    "enum_registries": {
        "type": "object",
        "additionalProperties": {"type": "array", "items": {"$ref": "#/$defs/CodedLabel"}},
    },
    "schema": _o(
        "envelope_version:^envelope_version compatibility_policy:O "
        "commands:[^commands_item] enum_registries:^enum_registries"
    ),
    "dossier_grounding_violation": _o(
        "code:s field:s claimed:s? observed:s? message:s",
        opt="claimed observed",
    ),
    "valuation_dossier_verify_grounding": _o(
        "ok:b symbol:s research_as_of:s tb_data_hash:s? checked_metrics:i "
        "violations:[^dossier_grounding_violation]"
    ),
    "qualify_stage": {
        "type": "string",
        "enum": [
            "prefilter_rejected",
            "prefilter_passed",
            "budget_exhausted",
            "qualified",
            "qualification_failed",
            "batch_completed",
        ],
    },
    "qualify_budget": _o(
        "max_daily_trials:i? budget_file:s? utc_date:s "
        "trials_used_before:i trials_used_after:i blocked:b"
    ),
    "qualify_failing_gate": _o("code:s reason:s"),
    "strategies_qualify_prefilter_thr": _o(
        "min_sharpe:n max_dd_pct:n min_active_ratio:n objective_enum:s? "
        "max_cagr_giveup_pp:n? effective_max_dd_pct:n?",
        opt="objective_enum max_cagr_giveup_pp effective_max_dd_pct",
    ),
    "strategies_qualify_prefilter_obs": _o(
        "dev_sharpe_b:n? dev_max_dd_pct:n? dev_active_ratio:n? "
        "dev_cagr_b_pct:n? dev_annualized_turnover:n? breakeven_pass:b? "
        "bench_b_max_dd_pct:n? delta_mdd_pp:n? dev_ulcer_pct:n? "
        "bench_b_ulcer_pct:n? delta_ulcer_pp:n? bench_b_cagr_pct:n? "
        "cagr_giveup_pp:n? dev_round_trips:i?",
        opt=(
            "bench_b_max_dd_pct delta_mdd_pp dev_ulcer_pct "
            "bench_b_ulcer_pct delta_ulcer_pp bench_b_cagr_pct "
            "cagr_giveup_pp dev_round_trips"
        ),
    ),
    "strategies_qualify_prefilter": _o(
        "passed:b thresholds:^strategies_qualify_prefilter_thr "
        "observed:^strategies_qualify_prefilter_obs failed_reasons:[s]"
    ),
    "strategies_qualify_mc_item": _o(
        "ok:b id:i? engine:s? scenario_id:s? mdd_p95_pct:n? es_95_pct:n? "
        "ruin_prob_pct:n? tuw_max_p95_sessions:n? idempotent_replay:b "
        "passed_dd_limit:b error:s?",
        opt="tuw_max_p95_sessions error",
    ),
    "strategies_qualify_stage2": _o(
        "executed:b explore_replayed:b trial_id:i? trial_verdict:s? "
        "dev_pass:b? fdr_pass:b? fdr_q:n? p_family:n? dsr:n? fdr_m:i? "
        "plateau_pass_fraction:n? breakeven_multiplier:n? min_trl_passed:b? "
        "min_trl_sessions:n? regime_collapse_detected:b? worst_vol_regime_key:s? "
        "worst_vol_regime_active_cagr_pp:n? math_metrics:o? regime_matrix:o? "
        "max_tolerable_dd_pct:n mc_runs:m:^strategies_qualify_mc_item "
        "worst_mc_engine:s? worst_mc_mdd_p95_pct:n? worst_mc_es_95_pct:n? "
        "worst_mc_tuw_p95_sessions:n? mc_dd_limit_passed:b? fail_reasons:[s]",
        opt=(
            "dsr fdr_m plateau_pass_fraction breakeven_multiplier "
            "worst_mc_es_95_pct worst_mc_tuw_p95_sessions fail_reasons"
        ),
        nullable=True,
    ),
    "strategies_qualify": _o(
        "stage:^qualify_stage commit_requested:b ledger_touched:b promote_ready:b "
        "oos_accessed:b spec_hash:s strategy_id:i? strategy_key:s? strategy_created:b "
        "hypothesis_family:s? engine_version:s protocol_version:s dev_start:s? "
        "dev_end:s? oos_start:s n_sessions_dev:i prefilter:^strategies_qualify_prefilter "
        "budget:^qualify_budget stage2:^strategies_qualify_stage2 "
        "failing_gates:[^qualify_failing_gate] lineage_peeks_used:i human_next_command:s? "
        "screening_audit_recorded:b? censored_family_screened_count:i? "
        "spec_summary:o? batch_summary:o? results:[o] errors:[o]",
        opt=(
            "screening_audit_recorded censored_family_screened_count "
            "spec_summary batch_summary results errors"
        ),
    ),
    "events_qualify_prefilter_thr": _o(
        "min_episodes:i min_excess_pp:n min_same_sign_pct:n? min_median_excess_pp:n?",
        opt="min_same_sign_pct min_median_excess_pp",
    ),
    "events_qualify_prefilter_obs": _o(
        "n_episodes_dev:i stat_obs_pp:n? median_excess_pp:n? same_sign_count:i "
        "same_sign_pct:n? gate_passed:b?",
        opt="same_sign_pct",
    ),
    "events_qualify_prefilter": _o(
        "passed:b thresholds:^events_qualify_prefilter_thr "
        "observed:^events_qualify_prefilter_obs failed_reasons:[s]"
    ),
    "events_qualify_stage2": _o(
        "executed:b explore_replayed:b trial_id:i? trial_verdict:s? "
        "dev_pass:b? fdr_pass:b? fdr_q:n? fdr_m:i? p_value:n? "
        "n_episodes_dev:i? stat_obs_pp:n?",
        opt="fdr_m",
        nullable=True,
    ),
    "events_qualify": _o(
        "stage:^qualify_stage commit_requested:b ledger_touched:b promote_ready:b "
        "oos_accessed:b spec_hash:s event_id:i? event_key:s event_created:b "
        "hypothesis_family:s events_version:s dev_start:s? dev_end:s? oos_start:s "
        "prefilter:^events_qualify_prefilter budget:^qualify_budget "
        "stage2:^events_qualify_stage2 failing_gates:[^qualify_failing_gate] "
        "oos_peek_count:i human_next_command:s? "
        "screening_audit_recorded:b? censored_family_screened_count:i?",
        opt="screening_audit_recorded censored_family_screened_count",
    ),
    "rotation_target_sector": _o(
        "symbol:s label:s group:s rotation_bucket:=rotation_bucket "
        "rotation_bucket_enum:@rotation_bucket rotation_subtype:=rotation_subtype "
        "rotation_subtype_enum:@rotation_subtype leader_streak_weeks:i ratio:n momentum:n "
        "quadrant:s quadrant_enum:@rrg_quadrant breadth_ema20_pct:n hype_share_1w:n? "
        "flow_confirmed:b large_net_pct_dv:n? stretch_warning:b flags:[s] as_of_week:s"
    ),
    "rotation_excluded_sector": _o(
        "symbol:s label:s group:s exclude_reason:=rotation_exclude_reason "
        "exclude_reason_enum:@rotation_exclude_reason quadrant:s? "
        "quadrant_enum:@rrg_quadrant? leader_streak_weeks:i ratio:n? momentum:n? "
        "breadth_ema20_pct:n? hype_share_1w:n? bar_coverage_ratio:n? is_local_hype:b?"
    ),
    "rotation_candidate": _o(
        "symbol:s name:s? primary_sector:s matched_sectors:[s] tier:=constituent_tier "
        "tier_enum:@constituent_tier scale:s? close:n ema20_price:n sma50_price:n "
        "sma200_price:n? pullback_pct_from_20d_high:n pullback_atr:n dist_ema20_pct:n "
        "dist_ema20_atr:n dist_sma50_pct:n pullback_anchor:=pullback_anchor? "
        "pullback_anchor_enum:@pullback_anchor? pullback_rvol:n? "
        "volume_contraction:=volume_contraction volume_contraction_enum:@volume_contraction "
        "flow_status:=flow_status flow_status_enum:@flow_status large_net_pct_dv:n? "
        "stabilization_hint:=stabilization_hint stabilization_hint_enum:@stabilization_hint "
        "rel_1m:n? rel_vs_sector_1m:n? d_atr:n? rr:n? resilience_status:=resilience_status "
        "resilience_status_enum:@resilience_status sma200_unavailable:b "
        "sector_flow_confirmed:b"
    ),
    "rotation_excluded_candidate": _o(
        "symbol:s name:s? primary_sector:s matched_sectors:[s] tier:=constituent_tier "
        "tier_enum:@constituent_tier exclude_reason:=candidate_exclude_reason "
        "exclude_reason_enum:@candidate_exclude_reason close:n? "
        "pullback_pct_from_20d_high:n? pullback_atr:n? dist_ema20_pct:n? large_net_pct_dv:n?"
    ),
    "snapshot_rotation_pullbacks": _o(
        "as_of:s? scanner_version:s groups:[s] "
        "advisory_only:b contains_personal_positions:b warnings:[s] "
        "target_sectors:[^rotation_target_sector] "
        "excluded_sectors:[^rotation_excluded_sector] "
        "candidates:[^rotation_candidate] "
        "overextended_leaders:[^rotation_candidate] "
        "speculative_watchlist:[^rotation_candidate] "
        "excluded_candidates:[^rotation_excluded_candidate]"
    ),
    "spx_price_band": _o("low:n high:n"),
    "spx_branch_probs": _o("bear:n range:n bull:n sample_count:i dirichlet_prior:n"),
    "spx_regime_state": _o("above_ema20:b? above_ma50:b?"),
    "spx_forecast_day": _o(
        "step:i date:s session_type:s events:[s] variance_mult:n "
        "mult_source:s cum_sigma_pct:n median:n band_68:^spx_price_band band_90:^spx_price_band"
    ),
    "spx_bucket_score": _o(
        "n_origins:i brier_score:n? brier_skill_vs_uniform:n? cov_68_pct:n? cov_90_pct:n?"
    ),
    "spx_path_scorecard": _o(
        "n_origins:i brier_score:n? brier_uniform:n brier_skill_vs_uniform:n? "
        "cov_68_pct:n? cov_90_pct:n? by_vol_term:m:^spx_bucket_score "
        "by_gex_regime:m:^spx_bucket_score"
    ),
    "spx_history_bar": _o("date:s o:n h:n l:n c:n ema20:n?"),
    "spx_anchors": _o(
        "daily_ema20:n? daily_ma50:n? daily_ma200:n? swing_high_20d:n? swing_low_20d:n?"
    ),
    "spx_scenario_paths": _o("bear:[n] range:[n] bull:[n]", nullable=True),
    "spx_milestone_branch_probs": _o("bear:n range:n bull:n"),
    "spx_milestone": _o("key:s label:s level:n side:s p_by_branch:^spx_milestone_branch_probs"),
    "snapshot_spx_weekly_priors": _o(
        "schema_version:s model_version:s as_of:s? spot:n? horizon_days:i scorecard_days:i "
        "contains_personal_positions:b is_sr_wall:b vol_term_state:s iv_source:s "
        "iv_annual_pct:n? rv_annual_pct:n? vrp_shrinkage_factor:n base_sigma_daily_pct:n? "
        "gex_regime:s regime_state:^spx_regime_state branch_probs:^spx_branch_probs "
        "days:[^spx_forecast_day] fhs_sample_count:i fhs_fallback_normal:b "
        "scorecard:^spx_path_scorecard warnings:[s] "
        "history:[^spx_history_bar] anchors:^spx_anchors "
        "scenario_paths:^spx_scenario_paths milestones:[^spx_milestone] "
        "scenario_method:s"
    ),
    "cs_rank_row": _o(
        "symbol:s asset_class:s sector:s raw:n? z_sector_neutral:n? rank_pct:n? decile:i?"
    ),
    "quant_ranks": _o(
        "schema_version:s tier:s factor:s as_of:s? survivorship_status:s promotable:b "
        "factors_included:[s] count:i rows:[^cs_rank_row]"
    ),
    "cs_factor_eval_item": _o(
        "factor_id:s family:s? version:s? sha256:s? preregistered_at:s? protocol:s split:s "
        "tier:s survivorship_status:s promotable:b n_dates:i median_n:n? ic_mean:n? ic_ir:n? "
        "ic_hac_t:n? mono_rho:n? qspread_net_ann:n? qspread_hac_t:n? turnover:n? decay63:n? "
        "max_corr:n? verdict:s fail_reasons:[s] data_sha:s denom_basis:s?"
    ),
    "quant_factors": _o(
        "schema_version:s protocol:s oos_start:s embargo_sessions:i count:i "
        "items:[^cs_factor_eval_item]"
    ),
    "quant_compute": _o(
        "schema_version:s protocol:s engine_version:s dry_run:b oos_accessed:b as_of:s? "
        "as_of_by_tier:o eval_count:i score_rows:i evals:[o]"
    ),
    "quant_freeze_tier_b": _o(
        "schema_version:s idempotent_replay:b dry_run:b id:i? as_of:s tier:s factor_id:s "
        "universe_count:i top_decile:[s] bottom_decile:[s] prev_row_hash:s? row_hash:s"
    ),
}

_COMMAND_NODE: dict[str, str] = {
    "snapshot market": "snapshot_market",
    "snapshot breadth": "snapshot_breadth",
    "snapshot volatility": "snapshot_volatility",
    "snapshot sectors": "snapshot_sectors",
    "snapshot holdings": "snapshot_holdings",
    "snapshot rotation-pullbacks": "snapshot_rotation_pullbacks",
    "snapshot spx-weekly-priors": "snapshot_spx_weekly_priors",
    "valuation facts": "valuation_facts",
    "valuation calc": "valuation_calc",
    "valuation dossier list": "valuation_dossier_list",
    "valuation dossier get": "valuation_dossier_get",
    "valuation dossier history": "valuation_dossier_history",
    "valuation dossier validate": "valuation_dossier_validate",
    "valuation dossier verify-grounding": "valuation_dossier_verify_grounding",
    "legacy check": "legacy_check",
    "warm": "warm",
    "momentum scan": "momentum_scan",
    "event-backtest": "event_backtest",
    "strategy backtest": "strategy_backtest",
    "strategy signal": "strategy_signal",
    "data status": "data_status",
    "data stale": "data_stale",
    "ledger verify": "ledger_verify",
    "math metrics": "math_metrics",
    "math factors": "math_factors",
    "math vol": "math_vol",
    "math cov": "math_cov",
    "math pca": "math_pca",
    "math stationarity": "math_stationarity",
    "math regime-matrix": "math_regime_matrix",
    "math cross-asset": "math_cross_asset",
    "quant ranks": "quant_ranks",
    "quant factors": "quant_factors",
    "quant compute": "quant_compute",
    "quant freeze-tier-b": "quant_freeze_tier_b",
    "simulate run": "simulate_run",
    "simulate list": "simulate_list",
    "simulate get": "simulate_run",
    "simulate compare": "simulate_compare",
    "watchlist list": "watchlist_list",
    "watchlist sync-tv": "watchlist_sync_tv",
    "watchlist triggers list": "watchlist_triggers_list",
    "watchlist triggers add": "watchlist_trigger_item",
    "watchlist triggers patch": "watchlist_trigger_item",
    "watchlist triggers rm": "watchlist_triggers_rm",
    "events catalog": "events_catalog",
    "events list": "events_list",
    "events qualify": "events_qualify",
    "strategies list": "strategies_list",
    "strategies qualify": "strategies_qualify",
    "schema": "schema",
}


def _build_data_schema(command: str, used: set[str]) -> dict[str, Any]:
    node_key = _COMMAND_NODE.get(command)
    if node_key is None:
        return {"type": "object", "required": [], "properties": {}, "additionalProperties": {}}
    else:
        return _compile_node(_NODES[node_key], used)


def build_command_schema(command: str) -> dict[str, Any]:
    """Build the canonical Draft 2020-12 JSON Schema for a registered `tb` command."""
    contract: CommandContract = get_contract(command)
    used_registries: set[str] = set()
    data_schema = _build_data_schema(contract.command, used_registries)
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
