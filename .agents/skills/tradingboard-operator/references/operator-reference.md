# TradingBoard Operator v5 — Detailed Reference

Companion reference to [SKILL.md](../SKILL.md). Contains static environment tables, `dossier/1` grounding rules, Monte Carlo engine specs, `examples/strategies/` starter pack, 3-role protocol details, and semantic exit-code playbook.

---

## 1. Environment Variables & Global Flags (`D1`)

Configure the caller environment before invoking `tb` (from `"$TRADINGBOARD_DIR/backend"` via `uv run tb ...` or `uv run python -m app.cli ...`):

| Variable | Purpose | Default / Fail-Closed Rule |
| --- | --- | --- |
| `TRADINGBOARD_DIR` | Local `tradingboard` repository path | Required |
| `TRADINGBOARD_DB` | Direct SQLite path (alternative to `--db`) | `data/tradingboard.sqlite` |
| `TRADINGBOARD_API_URL` | HTTP JSON API base URL (alternative to `--api`) | Unset (`--db` and `--api` mutually exclusive) |
| `TB_AGENT_TOKEN` | Standard agent write key (`X-TB-Agent-Token`) | Authorized for read, data sync, watchlist, `explore`, `math`, `simulate(dev_only)`, `dossier`, `unpublish`, `archive`. Rejected (`403` / exit `14`) on `promote-check`, `publish`, `promote`. |
| `TB_HUMAN_TOKEN` | Exclusive human-privileged key (`X-TB-Human-Token`) | Required for OOS unseal (`promote-check`), `publish`, and `promote`. Must never equal `TB_AGENT_TOKEN`. |
| `TB_WRITE_TOKEN` | Deprecated legacy shared token (`X-TB-Write-Token`) | Fallback only when dual tokens unset (deprecation warning). Never pass secrets in CLI argv; override env name via `--write-token-env <VAR>`. |
| `TB_OOS_PEEK_POLICY` | OOS unseal & publish policy (`human_only` \| `confirm`) | **`human_only` (fail-closed default)** for both HTTP and `--db`; never trusts bare `--actor human`. |
| `TB_ACTOR` | Actor role recorded in envelopes & ledgers (`agent` \| `human`) | **`agent` (fail-closed default)**; `--actor` cannot elevate `TB_AGENT_TOKEN`. |
| `TB_ACTOR_ID` | Optional stable agent/session identifier | Unset (override via `--actor-id`) |

**Global Flags** (accepted before or after subcommands): `--json` (default) / `--format md` / `--compact`, `--db <path>` or `--api <url>`, `--dry-run`, `--actor agent|human`, `--actor-id <id>`, `--write-token-env <ENV_VAR>`.

---

## 2. `dossier/1` Grounding Gate Rules (`D4`)

`tb valuation dossier verify-grounding` and `PUT /api/valuation/dossiers/{symbol}` enforce identical deterministic zero-LLM checks (HTTP `422` `dossier_grounding_failed` / exit `10`):

1. **`pit_evidence_future_date`**: Every `evidence[*].as_of`, peer `authored_metrics[*].as_of`, and `valuation.pinned.as_of` MUST be `<= research_as_of`.
2. **`empty_evidence` / `pillar_missing_evidence`**: `evidence` MUST contain `>= 1` item, and every `thesis.pillars[*]` MUST cite at least 1 valid `evidence` ID.
3. **`null_fact_fabricated`**: When an authoritative TradingBoard metric is `null`, claiming `0` / `0.0` (or any numeric claim without explicit non-TB external evidence such as an SEC filing or earnings transcript) is rejected.
4. **`numeric_fact_mismatch` / `data_hash_mismatch`**: Every mapped `runway.drivers[*].current` and tracked peer `authored_metrics[*].value` MUST match `LiveFactsSnapshot` within `max(0.01, 5% * |observed|)`; declared `tb_data_hash` MUST match the computed SHA-256 of `LiveFactsSnapshot`.

---

## 3. Monte Carlo Engines & Starter Pack (`D3`)

**Deterministic Non-Gaussian Simulation Engines (`tb simulate`)**:
- `block_bootstrap`: Stationary Block Bootstrap (Politis–Romano geometric block lengths)
- `cbb`: Circular Block Bootstrap (fixed wrap-around blocks)
- `timing_jitter`: Entry/exit timing lag + cost/friction sensitivity stress
- `regime_stress`: Markov volatility-regime resampling (`empirical_markov`, `crisis_2x_overweight`, `vol_shock_onset`)
- `garch_fhs`: GARCH(1,1) Filtered Historical Simulation (`empirical_fhs` or `student_t`)
- Saving (`--save`) deduplicates by `(spec_hash, data_fingerprint, config_hash)` unless `--force-new` is passed, and is suppressed under `--dry-run`.

**Public Starter Pack Templates (`examples/strategies/`, pure educational JSON, never auto-seeded)**:
1. `01_faber_spy_sma200_defense.json` — Meb Faber 200-day SMA broad drawdown defense
2. `02_carver_ewmac_cross_asset_cov_vol.json` — EWMAC cross-asset CTA with `cov_vol_target` & `rebalance_band`
3. `03_ahl_donchian_breakout_cta.json` — Donchian channel breakout + `inv_vol` + `atr_trail`
4. `04_aqr_tsmom_vol_managed.json` — Time-series momentum (`tsmom(252)`) + realized-vol scaling
5. `05_antonacci_dual_momentum_sector_rotation.json` — Dual-momentum rotation with `exit_rank_buffer` + `defensive_asset` (`SHY`/`IEF`)
6. `06_macro_risk_guard_composition.json` — Macro/volatility stress de-risking airbag

---

## 4. 3-Role Operating Protocol & Human Review Order

- **Bridgewater 3-Way Triage (Role 1)**: *(a) Decision-impacting risk/valuation change* | *(b) Relevant monitor-only* | *(c) Pure noise*.
- **Role 3 Mandatory Counter-Thesis Stress Questions** (fresh zero-context read-only session):
  1. *Failure regime*: Under what regimes will this rule cause repeated false alarms, whipsaw, or prolonged underperformance?
  2. *Crisis tail pain*: Worst-case drawdown and Time-Under-Water (TUW) across 2008/2020/2022 crises and 2× crisis volatility stress?
  3. *Pseudo-diversification*: Correlation and effective independent bets ($N_{\text{eff}}$) against existing watchlist and cross-asset exposures?
  4. *Observable kill-switch*: Concrete, pre-committed observable metric threshold that invalidates the thesis or rule?
- **Anti-Cognitive-Surrender Review Order**: Human operator inspects raw TradingBoard read-only visuals first (Tearsheet, crisis breakdown, MC fan/histograms, `/market` cross-asset $N_{\text{eff}}$), and reads AI summaries and the Role 3 counter-thesis memo only afterward.
- **2-Question Anti-Sycophancy Calibration**: Keep 2 fixed calibration inputs in the external workspace (1 sound baseline + 1 known overfit pseudo-rule) and re-run whenever changing models or prompts.
- **Non-Goals**: No unattended alpha-factor mining loops, no commercial alt-data/news scrapers, no editing TradingBoard source code, and no automated order execution.

---

## 5. Semantic Exit-Code Playbook (`tb.error/1`)

Parse `stderr` as JSON (`schema_version == "tb.error/1"`) whenever exit code `!= 0` (except `verify-grounding` exit `10` with `ok: false`, which writes the structured report directly to `stdout`):

| Exit Code | Category | Meaning | Agent Recovery Action |
| :---: | --- | --- | --- |
| `0` | `ok` | Success (inspect `data`, `warnings`, `dry_run`, `idempotent_replay`) | Proceed; surface `warnings` and `tb_data_hash` faithfully |
| `1` | `internal_error` | Unexpected internal/runtime error | Inspect `error.details`; do not retry blindly |
| `2` | `usage_error` | CLI syntax / missing required positional or flag argument | Check `tb <cmd> --help` or `tb schema <cmd>` |
| `10` | `validation_error` | Invalid spec/params, `dossier/1` grounding violations (`ok=false`/`422`), missing confirmation flags, `--holding` rejected, or `--api` on `--db`-only command | Fix payload/grounding violations or flags; never fabricate facts or guess confirmation flags |
| `11` | `not_found` | Symbol, sector, event, strategy, dossier, or simulation run not found | Verify ID via `list`/`catalog`; add/sync symbol if appropriate |
| `12` | `quant_gate_blocked` | Quant/business gate block (`409`): D2 Dev risk gate (`dev_min_trl_failed`, `dev_regime_collapse`, `dev_mc_incomplete`, `dev_worst_dd_exceeded`), `--expected-peeks-used` mismatch, `full_unsealed` on unpromoted spec, archiving active record, duplicate watchlist item | Run missing Dev MC/math checks or re-read latest state (`get`/`trials`); **0 OOS peeks** spent on D2 blocks |
| `13` | `version_conflict` | Optimistic concurrency failure (`If-Match` mismatch on dossier `put`) | Re-fetch latest version, merge, re-verify grounding, retry with fresh `--if-match` |
| `14` | `auth_required` | Missing/invalid `TB_AGENT_TOKEN` (`401`), or `TB_AGENT_TOKEN`/`actor=agent` blocked (`403`) on human-privileged routes under `human_only` | **Never bypass.** Hand off OOS unseal / `publish` / `promote` to a human holding `TB_HUMAN_TOKEN` |
| `20` | `data_or_sla_error` | Missing/unreadable SQLite DB, remote API unreachable/5xx, or upstream timeout | Check `TRADINGBOARD_DB` / `TRADINGBOARD_API_URL` / server health; retry only if `error.retryable == true` |
| `21` | `ledger_corrupt` | `event_trials` or `strategy_trials` 4-trigger chain tamper or broken dividend integrity | **HALT** all promotion/publish workflows immediately and alert a human operator |
