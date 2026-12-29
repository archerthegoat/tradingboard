# `tb` CLI Contract Changelog & Compatibility Policy

This document is the authoritative versioned contract specification and changelog for the
read-only `tb` CLI (`backend/app/cli/`). Machine-readable Draft 2020-12 JSON Schemas for every
command can be inspected completely offline (no database required) via:

```bash
tb schema list            # tb.schema/1 catalog envelope (JSON)
tb schema list --format md
tb schema <command>       # Pure Draft 2020-12 JSON Schema document (e.g. `tb schema market`)
tb schema <command> --format md
```

---

## 1. Versioning & Compatibility Policy

1. **Per-Command `schema_version` + Shared `envelope_version`**:
   - Every `tb ... --format json` command returns a standard JSON envelope with:
     - `schema_version`: per-command versioned contract ID (`tb.<name>/<major>`, e.g. `tb.market/1`)
     - `envelope_version`: shared envelope container version (currently `"1.0"`)
     - `stability`: `"stable"` or `"experimental"`
     - `command`, `as_of`, `generated_at`, `data`, `warnings`
   - `tb schema <command> --format json` is intentionally an **unwrapped Draft 2020-12 JSON Schema
     document** (`$schema`, `$id`, `x-schema-version`, `x-envelope-version`, `x-stability`,
     `x-command`, `x-compatibility-policy`, `properties`, `$defs`) so standard schema validators
     can consume stdout directly without unwrapping. `tb schema list` (or `tb schema --list`) uses
     the standard `tb.schema/1` envelope.
2. **Additive vs. Breaking Changes**:
   - **Additive changes stay in the same major version (`/1`)**: adding new optional or additive
     fields, new `*_enum` companions, new warnings, or new CLI subcommands does not bump the major
     version. Consumers MUST ignore unknown additional fields.
   - **Breaking changes require a major version bump (`/2`)**: removing or renaming fields,
     changing field types or semantics, or renaming/removing an existing enum `code` MUST bump the
     command's major version (`tb.<name>/2`) and retain deprecated fields unchanged for **at least
     1 major version**.
3. **Stability Lifecycle (`stable` vs. `experimental`)**:
   - **`stable`**: Contract schema is locked byte-for-byte in
     `backend/tests/fixtures/cli_contracts/*.schema.json` and enforced by CI. Core `stable`
     commands also lock deterministic synthetic payload fixtures in
     `backend/tests/fixtures/cli_contracts/payloads/`.
   - **`experimental`**: Every output validates against its own emitted `tb schema <command>`
     schema, but volatile fields may evolve prior to promotion to `stable` without locking rigid
     payload fixtures.
   - **Field-level `x-stability: "experimental"`**: Individual fields inside a `stable` command
     that are scheduled for upcoming redesign carry `"x-stability": "experimental"` in the emitted
     JSON Schema so consumers avoid hard dependencies on them while relying on the rest of the
     stable payload.
4. **Dual `{code, label}` Machine-Readable Enums**:
   - Every status, quadrant, trend, regime, stance, sentiment, appetite, concentration, funding
     state, crowding flag, business model, calculation method, review/freshness/trigger status,
     coverage/gate status, and drop reason is emitted as a closed two-key object:
     ```json
     {"code": "<ascii_snake_case>", "label": "<display_label>"}
     ```
   - Companion naming rule: `<field>_enum` (e.g. `quadrant` -> `quadrant_enum`, `level` ->
     `level_enum`, `funding_state` -> `funding_state_enum`; for boolean flags without a scalar
     status string, `gate_status_enum`, `coverage_status_enum`, `status_enum`; for `Card.trend`
     objects, `trend.trend_enum`).
   - **Null semantics**: When a nullable scalar field is `null`, its companion `*_enum` field is
     strictly `null` (codes are never fabricated).
   - **Backward compatibility**: All legacy scalar string fields (including Chinese display labels)
     are preserved unchanged for at least 1 major version. Downstream parsers MUST switch to
     `<field>_enum.code` and never match Chinese display strings.

---

## 2. Command Contract Registry

| Command (`command`) | `schema_version` | `stability` | `tb schema` Aliases | Golden Schema Fixture |
| --- | --- | :---: | --- | --- |
| `snapshot market` | `tb.market/1` | `stable` | `market`, `snapshot market` | `tb.market.v1.schema.json` |
| `snapshot breadth` | `tb.breadth/1` | `stable` | `breadth`, `snapshot breadth` | `tb.breadth.v1.schema.json` |
| `snapshot volatility` | `tb.volatility/1` | `stable` | `volatility`, `snapshot volatility` | `tb.volatility.v1.schema.json` |
| `snapshot sectors` | `tb.sectors/1` | `stable` | `sectors`, `snapshot sectors` | `tb.sectors.v1.schema.json` |
| `snapshot holdings` | `tb.holdings/1` | `stable` | `holdings`, `snapshot holdings` | `tb.holdings.v1.schema.json` |
| `valuation facts` | `tb.valuation.facts/1` | `stable` | `valuation facts`, `facts` | `tb.valuation.facts.v1.schema.json` |
| `valuation calc` | `tb.valuation.calc/1` | `stable` | `valuation calc`, `calc` | `tb.valuation.calc.v1.schema.json` |
| `valuation dossier list` | `tb.valuation.dossier.list/1` | `stable` | `valuation dossier list`, `dossier list` | `tb.valuation.dossier.list.v1.schema.json` |
| `valuation dossier get` | `tb.valuation.dossier.get/1` | `stable` | `valuation dossier get`, `dossier get` | `tb.valuation.dossier.get.v1.schema.json` |
| `valuation dossier history` | `tb.valuation.dossier.history/1` | `stable` | `valuation dossier history`, `dossier history` | `tb.valuation.dossier.history.v1.schema.json` |
| `valuation dossier validate` | `tb.valuation.dossier.validate/1` | `stable` | `valuation dossier validate`, `dossier validate` | `tb.valuation.dossier.validate.v1.schema.json` |
| `legacy check` | `tb.legacy.check/1` | `stable` | `legacy check`, `legacy` | `tb.legacy.check.v1.schema.json` |
| `warm` | `tb.warm/1` | `stable` | `warm` | `tb.warm.v1.schema.json` |
| `schema` | `tb.schema/1` | `stable` | `schema`, `schema list` | `tb.schema.v1.schema.json` |
| `momentum scan` | `tb.momentum.scan/1` | `experimental` | `momentum`, `momentum scan` | — (self-validated via `tb schema momentum`) |
| `event-backtest` | `tb.event_backtest/1` | `experimental` | `event-backtest`, `events` | — (self-validated via `tb schema event-backtest`) |
| `strategy backtest` | `tb.strategy.backtest/1` | `experimental` | `strategy backtest`, `strategy-backtest` | — (self-validated via `tb schema strategy backtest`) |
| `strategy signal` | `tb.strategy.signal/1` | `experimental` | `strategy signal`, `strategy-signal` | — (self-validated via `tb schema strategy signal`; `data` matches bare HTTP `target_exposure/1` byte-for-byte) |

> Every command also resolves by its exact `schema_version` ID (e.g. `tb schema tb.market/1`).

### Field-Level Experimental Annotations in `tb.market/1`

The following fields in `tb.market/1` are explicitly annotated `"x-stability": "experimental"` in
its JSON Schema because the Overview verdict and historical forward-stats summary block are slated
for redesign while objective channel & reading facts remain stable:

- `data.environment.stance`
- `data.environment.stance_enum`
- `data.summary.sample_21`, `data.summary.median_return_21`, `data.summary.median_drawdown_21`
- `data.summary.sample_63`, `data.summary.median_return_63`, `data.summary.median_drawdown_63`

---

## 3. Canonical `{code, label}` Enum Registry Reference

| Registry | Codes (`code`) | Used By |
| --- | --- | --- |
| `risk_state` | `normal`, `alert`, `high`, `unknown` | `snapshot market` (`level_enum`, `state_enum`, `before_enum`, `after_enum`) |
| `risk_conclusion` | `calm`, `vol_shock`, `trend_weak`, `correction`, `credit_stress`, `risk_off`, `unknown` | `snapshot market` (`conclusion_enum`, `previous_conclusion_enum`) |
| `market_stance` | `active`, `defensive` | `snapshot market` (`environment.stance_enum`, `x-stability: experimental`) |
| `episode_stats_status` | `insufficient_episodes`, `not_significant`, `notable` | `snapshot market` (`summary.episode_stats_{21,63}.status_enum`) |
| `market_sentiment` | `calm`, `alert`, `tight`, `unknown` | `snapshot market` (`environment.sentiment_enum`) |
| `market_appetite` | `steady`, `weakening`, `declining`, `unknown` | `snapshot market` (`environment.appetite_enum`) |
| `market_concentration` | `mega_cap_concentrated`, `broadening_equal_weight`, `balanced`, `unknown` | `snapshot market` (`environment.concentration_enum`) |
| `market_trend` | `uptrend`, `downtrend`, `sideways`, `insufficient_history`, `not_applicable` | `snapshot market` (`trend.trend_enum`), `snapshot sectors` (`trend_enum`), `momentum scan` (`trend_enum`) |
| `rrg_quadrant` | `leading`, `weakening`, `lagging`, `improving` | `snapshot sectors` (`quadrant_enum`), `momentum scan` (`quadrant_enum`) |
| `positioning_crowd` | `crowded_long`, `crowded_short` | `snapshot market` (`positioning.rows[].crowd_enum`) |
| `funding_state` | `ample`, `tightening`, `stressed`, `unknown` | `snapshot market` (`plumbing.funding_state_enum`), `snapshot volatility` (`funding_credit_leverage.summary.funding_state_enum`) |
| `iv_curve_regime` | `contango`, `flat`, `backwardation`, `unknown` | `snapshot volatility` (`iv_curve.regime_enum`) |
| `event_prompt_status` | `triggered`, `not_triggered`, `data_incomplete` | `snapshot market` (`event_prompts[].status_enum`), `event-backtest` (`live.status_enum`) |
| `breadth_gate_status` | `passed`, `blocked` | `snapshot breadth` (`internal.coverage.gate_status_enum`) |
| `ratio_group` | `divergence`, `offense_defense` | `snapshot breadth` (`divergence_ratios[].group_enum`, `offense_defense[].group_enum`) |
| `plumbing_percentile_status` | `ok`, `insufficient_history`, `not_applicable` | `snapshot volatility` (`series[].percentile_status_enum`) |
| `plumbing_freshness_status` | `ok`, `stale`, `missing` | `snapshot volatility` (`series[].freshness_status_enum`) |
| `leverage_sign_state` | `tight_stress`, `loose_expansion`, `neutral`, `unknown` | `snapshot volatility` (`leverage_legend.sign_state_enum`) |
| `stretch_null_reason` | `insufficient_obs`, `stale`, `invalid_price`, `incomplete_basket_membership` | `snapshot sectors` (`stretch.rank_null_reason_enum`) |
| `theme_cluster` | `ai_infra`, `software_frontier`, `consumer_defense`, `cyclical_bio` | `snapshot sectors` (`groups[].rows[].cluster_enum`) |
| `sector_weighting_mode` | `etf`, `capped_cw`, `equal_weight_fallback` | `snapshot sectors` (`groups[].rows[].weighting_mode_enum`) |
| `pullback_phase` | `none`, `drawdown`, `rebound` | `snapshot sectors` (`pullback_window.phase_enum`) |
| `tier_benchmark_status` | `ok`, `insufficient_universe` | `snapshot sectors` (`tier_benchmark_status_enum`) |
| `holdings_coverage_status` | `partial_top_holdings`, `full_holdings` | `snapshot holdings` (`etfs[].coverage_status_enum`) |
| `business_model` | `growth`, `cycle`, `saas_capex`, `new` | `valuation facts` (`suggested_model_enum`, `active_model_enum`), `valuation dossier *` (`business_model_enum`), `momentum scan` (`valuation_brief.business_model_enum`) |
| `earnings_status` | `clear`, `blackout`, `unknown` | `valuation facts` (`earnings_status_enum`), `momentum scan` (`earnings_status_enum`) |
| `revision_direction` | `up`, `flat`, `down` | `valuation facts` (`eps_revisions.rev_{30d,90d}.direction_enum`) |
| `margin_trend` | `improving`, `stable`, `pressured` | `valuation facts` (`quality_4q.gross_margin_trend_enum`) |
| `price_band_metric` | `pe`, `pb`, `ps`, `ev_sales`, `normalized_pe` | `valuation facts` (`price_bands.primary_metric_enum`, `price_bands.bands[].metric_enum`) |
| `price_band_zone` | `below_p20`, `p20_to_p50`, `p50_to_p80`, `above_p80` | `valuation facts` (`price_bands.primary_position_zone_enum`, `price_bands.bands[].position_zone_enum`) |
| `calc_method` | `forward_pe`, `ev_sales`, `ev_ebitda`, `pb`, `faded_dcf` | `valuation calc` (`method_enum`), `valuation dossier *` (`method_enum`, `basis_enum`) |
| `scenario_case` | `bear`, `base`, `bull` | `valuation calc` (`scenarios[].case_enum`) |
| `dossier_status` | `active`, `superseded`, `archived` | `valuation dossier {list,get,history}` (`status_enum`) |
| `dossier_freshness_state` | `fresh`, `review_due`, `stale` | `valuation dossier {list,get,validate}` (`freshness_state_enum`, `freshness.state_enum`) |
| `dossier_trigger_effect` | `rerate_up`, `rerate_down`, `invalidate` | `valuation dossier {get,validate}` (`effect_enum`) |
| `dossier_trigger_state` | `fired`, `armed`, `unknown`, `review_due`, `manual` | `valuation dossier {get,validate}` (`live.triggers[].state_enum`) |
| `dossier_peer_role` | `direct`, `adjacent`, `aspirational` | `valuation dossier {get,validate}` (`role_enum`) |
| `dossier_peer_metric_source` | `live`, `authored`, `missing` | `valuation dossier {get,validate}` (`resolved_metrics[].source_enum`) |
| `dossier_evidence_kind` | `filing`, `transcript`, `dataset`, `article`, `model` | `valuation dossier {get,validate}` (`evidence[].kind_enum`) |
| `dossier_capital_structure` | `live`, `pinned` | `valuation dossier {get,validate}` (`valuation.capital_structure_enum`) |
| `dossier_catalyst_skew` | `up`, `down`, `binary` | `valuation dossier {get,validate}` (`runway.catalysts[].skew_enum`) |
| `legacy_source_status` | `ready`, `unreadable`, `missing` | `legacy check` (`panel`, `workstation`, `extra_sqlite_files[].status_enum`) |
| `warm_overall_status` | `ok`, `degraded` | `warm` (`data.status_enum`) |
| `warm_screen_status` | `ok`, `failed` | `warm` (`screens[].status_enum`) |
| `sector_scope` | `all`, `strong_xl`, `strong_themes`, `strong_any` | `momentum scan` (`sector_scope_enum`) |
| `momentum_trend_state` | `uptrend`, `consolidation`, `broken` | `momentum scan` (`trend_state_enum`) |
| `weekly_status` | `new_entrant`, `sustained_leader` | `momentum scan` (`weekly_status_enum`) |
| `drop_reason` | `excluded_by_v4_filter`, `excluded_by_sector_or_subindustry`, `excluded_by_missing_data`, `excluded_by_market_cap`, `excluded_by_vol_or_gap`, `excluded_by_fundamental`, `excluded_by_sector_cap`, `rank_below_top`, `not_scored` | `momentum scan` (`weekly_delta.dropped_from_top[].drop_reason_enum`) |
| `event_control_mode` | `non_triggered`, `condition_subset` | `event-backtest` (`report.control_mode_enum`) |
| `event_gate_metric` | `return`, `drawdown` | `event-backtest` (`report.gate.metric_enum`) |
| `event_gate_direction` | `better`, `worse` | `event-backtest` (`report.gate.direction_enum`) |
| `event_gate_status` | `passed`, `failed` | `event-backtest` (`report.gate.status_enum`) |
| `contract_stability` | `stable`, `experimental` | `schema` (`commands[].stability_enum`) |
| `strategy_return_basis` | `total_return`, `price_return_only` | `strategy backtest` / `strategy signal` (`return_basis_enum`) |
| `strategy_price_basis` | `split_adj_div_unadj` | `strategy signal` (`legs[].reference_stop.price_basis_enum`) |
| `strategy_leg_state` | `active_full`, `active_reduced`, `flat_signal_off`, `flat_filtered_out`, `flat_stopped_atr`, `flat_stopped_dd` | `strategy signal` (`legs[].state`) |
| `strategy_reason_code` | `regime_signal_on`, `regime_signal_off`, `regime_ladder_step`, `hysteresis_persist_hold`, `hysteresis_min_hold`, `selection_passed`, `selection_filtered`, `selection_top_k_excluded`, `sizing_clipped`, `atr_trail_stopped`, `atr_trail_cooldown`, `fixed_dd_stopped`, `fixed_dd_cooldown`, `event_ref_active` | `strategy signal` (`legs[].reason_codes[]`) |
| `strategy_missing_reason` | `missing_symbol_bars`, `missing_benchmark_bars`, `non_aligned_symbol_dates`, `insufficient_warmup`, `missing_dividend_coverage`, `unmatched_dividend_ex_date`, `missing_real_open`, `atr_requires_real_range`, `missing_us3m_fixing`, `missing_event_timeline`, `missing_event_metadata`, `collinear_event_in_vote`, `missing_signal_value`, `no_overlapping_sessions`, `invalid_bar_data`, `accounting_error` | `strategy signal` (`missing_reasons[]`) |
| `strategy_verdict` | `descriptive`, `pass_dev`, `fail_dev`, `fail_fdr`, `insufficient_oos`, `fail_oos`, `promotable`, `error` | `strategy backtest` (`verdict_enum`), `strategy signal` (`trial.verdict_enum`) |
| `strategy_oos_status` | `oos_pass`, `oos_fail`, `insufficient_oos`, `not_evaluated` | `strategy signal` (`trial.oos_status_enum`) |
| `strategy_objective` | `risk_adjusted`, `drawdown`, `dip_buy` | `strategy backtest` (`objective_detail_enum`) |
| `strategy_data_tier` | `tradeable_etf`, `untradeable_index`, `synthetic_tr` | `strategy backtest` (`data_tier_enum`) |

---

## 4. Changelog

### `tb.market/1` & `tb.valuation.facts/1` (Display Label Clarification · `v9.0`)

- **Non-breaking display label clarification on `risk_conclusion` (`code: "risk_off"`)**:
  - Preserved ASCII snake_case `code: "risk_off"` and backward-compatible input alias `全面避险` unchanged; clarified Chinese display label from `全面避险` to `多渠道同步承压` across `domain/risk.py`, `cli/contracts.py`, and committed golden fixtures (`tb.market.v1.schema.json`, `tb.valuation.facts.v1.schema.json`, `tb.schema.v1.payload.json`).

### `tb.volatility/1` (Additive Update · `v3.2-lite`)

- **Additive optional CBOE free volatility fields on `snapshot volatility` (`tb.volatility/1`)** (no major bump; fully backward-compatible):
  - `data.vvix`: nullable `IvPointModel` sourced from official CBOE `VVIX_History.csv` (`CBOE_VVIX`, column `VVIX`).
  - `data.vix1d`: nullable `IvPointModel` sourced from official CBOE `VIX1D_History.csv` (`CBOE_VIX1D`, column `CLOSE`).
  - `data.vix1d_vix_ratio`: nullable `TermRatioModel` (`VIX1D ÷ VIX`, never enters `iv_curve.ratios` or `curve_regime`).
  - `data.weekly_implied_move_pct`: nullable `{spx_1w_pct, ndx_1w_pct, basis}` (`round(VIX / sqrt(52), 2)`, `round(VXN / sqrt(52), 2)`, `basis: "risk_neutral_implied_dispersion_not_sr_wall"`).
  - Updated `data.gex.note` copy (keeping `available=false, value=null, as_of=null` unchanged) and synced `tb.volatility.v1.schema.json` + `tb.volatility.v1.payload.json`.

### `tb.strategy.{backtest,signal}/1` & `target_exposure/1` (Additive Experimental Release · `v3.3-p3`)

- **Added two strictly read-only experimental CLI commands** (`PRAGMA query_only = ON`, never write to SQLite):
  - `tb strategy backtest --spec <file.json> [--as-of YYYY-MM-DD]` (`tb.strategy.backtest/1`, `stability: "experimental"`): physically Dev-truncated strictly before `2022-12-01 - embargo`, running descriptive Stage A/B Reality Gap, Benchmark B, HAC Sharpe, Politis–Romano CI, 3-fold Purged WF, 4-window LOCO, and 6-window Crisis Anatomy with zero OOS leakage.
  - `tb strategy signal --spec <id|hash|key|file> [--as-of YYYY-MM-DD]` (`tb.strategy.signal/1`, `stability: "experimental"`): wraps the exact `target_exposure/1` payload built by the single shared service builder (`screens/strategies.py:build_target_exposure_signal`), guaranteeing `canonical_json(cli.data) == canonical_json(http_body)` byte-for-byte against bare HTTP `GET /api/strategies/{id}/signal`. Emits fail-closed `complete=false, sleeve_exposure=null, legs=[], actionable=false` with exit code `0` on missing market/dividend/event data (non-zero only on invalid spec/DB/arguments).
- **Added 9 closed strategy `{code, label}` enum registries** (`strategy_return_basis`, `strategy_price_basis`, `strategy_leg_state`, `strategy_reason_code`, `strategy_missing_reason`, `strategy_verdict`, `strategy_oos_status`, `strategy_objective`, `strategy_data_tier`) and updated `tb.schema/1` catalog payload (`tb.schema.v1.schema.json` unchanged).

### `tb.volatility/1` (Additive Update · `v21.2`)

- **Additive `lag_sessions` field on `snapshot volatility` (`tb.volatility/1`)** (no major bump; fully backward-compatible):
  - `data.credit_liquidity[].lag_sessions`: non-negative integer count of benchmark (`SPY`/`SPX`) trading sessions strictly after `as_of` up to the latest equity session (`0` for aligned daily items, empty items, and non-daily `weekly` cadence items).

### `tb.{market,sectors}/1` (Additive Update · `v21.1`)

- **Additive as-of clarity fields on `snapshot market` (`tb.market/1`)** (no major bump; fully backward-compatible):
  - `data.groups[].cards[].lag_sessions`: non-negative integer count of benchmark (`SPY`/`SPX`) trading sessions strictly after `card.as_of` up to `as_of` (`0` for aligned daily cards and non-daily `weekly`/`monthly` cadence cards).
- **Additive RRG close-date & lag fields on `snapshot sectors` (`tb.sectors/1`)** (no major bump; fully backward-compatible):
  - Top-level: `weekly_rrg_as_of` (max complete-week close date across weekly RRG trails) and `daily_rrg_as_of` (max date across daily RRG trails).
  - `data.trails[].points[].close_date`: actual last trading bar date of each complete week while preserving `points[].date` (`week_start`) as the join key.
  - `data.groups[].rows[].lag_sessions`: count of `SPY` trading sessions strictly after `row.as_of` up to `as_of` (`0` when aligned).

### `tb.valuation.{facts,dossier.*}/1` (Additive Update · `v3.2-b2`)

- **Additive objective `ValuationContext` fields on `valuation facts` (`tb.valuation.facts/1`)**:
  - `data.macro_context`: point-in-time `REAL10Y` level/percentile + market risk regime (`as_of`, `real10y_level_pct`, `real10y_as_of`, `real10y_percentile_5y`, `real10y_sample_days`, `risk_conclusion_key`, `risk_conclusion_label`, `risk_conclusion_enum`, `risk_level`, `risk_level_enum`, `risk_duration_days`), zero subjective tailwind/headwind labels.
  - `data.rows[].sector_context`: point-in-time mapped XL sector ETF RRG quadrant & relative strength (`sector_etf`, `sector_etf_label`, `mapping_source`, `as_of`, `rrg_quadrant`, `rrg_quadrant_enum`, `rs_ratio`, `rs_momentum`, `rel_1m_pct`, `rel_3m_pct`).
- **Additive `filing_since_research` & version-timeline summary fields on `valuation dossier` (`tb.valuation.dossier.{list,get,history,validate}/1`)** (`dossier/1` input schema & `content_sha256` unchanged):
  - `live.freshness.filing_since_research` & `items[].filing_since_research`: true when a `10-Q` / `10-K` / `10-Q/A` / `10-K/A` SEC filing falls in `(research_as_of, as_of]`.
  - `versions[]` on `valuation dossier history`: additive derived version-timeline fields (`method`, `method_enum`, `bear_multiple`, `base_multiple`, `bull_multiple`, `base_driver_label`, `base_driver_value`, `base_declared_target`, `pillar_count`, `trigger_count`) computed directly from immutable stored `dossier/1` rows.

### `tb.sectors/1` (Additive Update · `v3.1-tb-s3`)

- **Additive fields on `snapshot sectors` (`tb.sectors/1`)** (no major bump; fully backward-compatible):
  - Top-level: `tier_version` (`"tier-v1"`), `basket_version` (`"basket-v2"`), `resilience_version` (`"resilience-v1"`), `tier_benchmark_status`, `tier_benchmark_status_enum`, `tier_benchmark_warning`, and `pullback_window` (`version`, `active`, `phase`, `phase_enum`, `as_of`, `t_high`, `t_low`, `spx_drawdown_pct`, `spx_rebound_pct`, `spx_atr_pct`, `sessions_since_high`; strictly derived from `SPX` daily bars with fail-closed inactive output when `SPX` is absent).
  - Per-row (`groups[].rows[]`): `cluster`, `cluster_enum` (populated on `themes` rows, `null` on `xl` and `styles`), `weighting_mode`, `weighting_mode_enum` (`etf` / `capped_cw` / `equal_weight_fallback`), `median_1w`, `median_1m`, `median_3m`, `skew_gap_1w`, `skew_gap_1m`, `hype_share_1w`, `is_local_hype`, `spec_spread_1w`, `breadth_ema20_pct`, `breadth_sma50_pct`, `leader_count`, `spec_count`, and `flow_coverage` (`"X/N"` disclosure with `>= 70%` member flow coverage gate on custom baskets).
  - Added canonical enum registries `theme_cluster`, `sector_weighting_mode`, `pullback_phase`, and `tier_benchmark_status`.

### `tb.valuation.facts/1` (Additive Update · `v3.2-b1`)

- **Additive fields on `valuation facts` (`tb.valuation.facts/1`)** (no major bump; fully backward-compatible):
  - `data.rows[].price_bands`: objective 5-year own-history multiple-to-USD reference price bands (`primary_metric`, `primary_metric_enum`, `primary_label`, `primary_p20_price`, `primary_median_price`, `primary_p80_price`, `primary_percentile_5y`, `primary_position_zone`, `primary_position_zone_enum`, `primary_position_label`, `primary_independent_quarters`, `bands[]`, `reference_note`). Dispatched by business model with mandatory cycle PE suppression under `peak_low_pe_trap` or `> 30%` 5Y PE missing ratio, strict share-basis parity, and zero `net_debt` zero-fill.
  - `data.rows[].reverse_dcf_range`: secondary gated 3×3 reverse DCF sensitivity range (`eligible`, `ineligible_reason`, `base_discount_rate_pct`, `base_terminal_growth_pct`, `base_implied_growth_pct`, `min_implied_growth_pct`, `max_implied_growth_pct`, `sbc_adjusted_fcf_ttm`, `sbc_adjusted_implied_growth_pct`, `revenue_cagr_3y_pct`, `expectation_gap_pp`, `grid[]`, `horizon_note`), restricted to `growth` / `saas_capex` with positive TTM FCF and known finite `net_debt`.
  - Added canonical enum registries `price_band_metric` (`pe` / `pb` / `ps` / `ev_sales` / `normalized_pe`) and `price_band_zone` (`below_p20` / `p20_to_p50` / `p50_to_p80` / `above_p80`).
- **Behavioral bug fix**: `valuation calc` and `valuation facts` no longer silently zero-fill missing `net_debt` for EV/DCF formulas (`ev_sales`, `ev_ebitda`, `faded_dcf`, and Reverse DCF).

### `tb.market/1` (Additive Update · `v2.7-p1a`)

- **Additive fields on `snapshot market` (`tb.market/1`)** (no major bump; fully backward-compatible):
  - `data.summary.conclusion.duration_days`: exact consecutive trading sessions since `since` (`null` when conclusion is `unknown`).
  - `data.summary.episode_stats_21` and `data.summary.episode_stats_63`: non-overlapping independent-episode forward return/drawdown statistics vs. unconditional baseline (`horizon_days`, `episodes`, `median_return_pct`, `unconditional_median_return_pct`, `excess_median_return_pp`, `median_drawdown_pct`, `unconditional_median_drawdown_pct`, `excess_median_drawdown_pp`, `same_sign_rate_pct`, `status`, `status_enum`).
  - Added canonical enum registry `episode_stats_status` (`insufficient_episodes` / `not_significant` / `notable`).
- **Human-facing surfaces**: Web Overview header and `tb snapshot market --format md` now lead with pure-fact regime state + duration + independent-episode excess reference, removing prescriptive `保持保守` / `可以主动做` copy while retaining deprecated `data.environment.stance` and `data.summary.sample_{21,63}` in JSON for 1 major version.

### `tb.*/1` (Envelope `"1.0"`) — Initial Versioned CLI Contract Release

- **Migrated from legacy envelope `schema_version: "1.0"`** to explicit per-command versioned
  contract identifiers (`tb.market/1`, `tb.breadth/1`, `tb.volatility/1`, `tb.sectors/1`,
  `tb.holdings/1`, `tb.valuation.facts/1`, `tb.valuation.calc/1`, `tb.valuation.dossier.{list,get,history,validate}/1`,
  `tb.legacy.check/1`, `tb.warm/1`, `tb.schema/1`, plus `experimental` contracts
  `tb.momentum.scan/1` and `tb.event_backtest/1`).
- **Added top-level envelope metadata**: `envelope_version: "1.0"` and `stability: "stable" | "experimental"`,
  preserving existing `command`, `as_of`, `generated_at`, `data`, and `warnings` fields.
- **Added dual `{code, label}` machine-readable enum fields (`<field>_enum`)** across all 16
  commands while preserving every existing scalar string field untouched for 1 major version.
- **Added offline `tb schema` subcommand** (`tb schema list`, `tb schema --list`, `tb schema <cmd>`)
  emitting Draft 2020-12 JSON Schemas (and `--format md` views) with zero database dependency.
- **Annotated experimental Overview fields in `tb.market/1`**: marked `data.environment.stance`,
  `data.environment.stance_enum`, and `data.summary.{sample_21,median_return_21,median_drawdown_21,sample_63,median_return_63,median_drawdown_63}`
  with `"x-stability": "experimental"`.
- **Locked golden fixtures in CI**: committed 14 `stable` JSON Schema fixtures and 7 core
  synthetic payload fixtures under `backend/tests/fixtures/cli_contracts/` validated by
  `backend/tests/test_downstream_contract.py`.
