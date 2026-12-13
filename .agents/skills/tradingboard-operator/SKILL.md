---
name: tradingboard-operator
description: >-
  Authoritative v4 AI-Native operator manual for consuming and operating a local
  TradingBoard instance from an external trading assistant workspace. Covers
  health & ledger integrity checks, offline schema self-discovery, data/watchlist/
  valuation/dossier lifecycle, quantitative math pre-screening (`tb math`),
  deterministic Monte Carlo simulation (`tb simulate`), gated OOS event & strategy
  research pipelines, read-only `target_exposure/1` signal consumption, and the
  10-code semantic exit-code playbook.
---

# TradingBoard Operator v4（AI-Native Control Plane Manual）

This skill defines the authoritative contract between any external AI trading
assistant workspace and a local `tradingboard` installation.

**Strict Open-Source & Separation Boundary**:
- Contains **zero** personal paths, **zero** private holdings, **zero** broker
  credentials, and **zero** hardcoded sizing/execution rules.
- Personal portfolio positions, sizing discipline, broker sync, and trade plans
  belong strictly inside the caller's private workspace — never inside
  `tradingboard` (`--holding` / `holding=true` is permanently retired and
  rejected with exit code `10`).
- Never edit source files inside `TRADINGBOARD_DIR` while operating as an
  agent consumer. Escalate missing factors or capabilities as a structured
  proposal in the caller workspace.

---

## 1. Environment & Transport Contract

Configure the caller environment before running `tb` (from
`"$TRADINGBOARD_DIR/backend"` via `uv run tb ...` or `uv run python -m app.cli ...`):

| Variable | Purpose | Default / Rule |
| --- | --- | --- |
| `TRADINGBOARD_DIR` | Local `tradingboard` repository path | Required |
| `TRADINGBOARD_DB` | Direct SQLite path (alternative to `--db`) | `data/tradingboard.sqlite` |
| `TRADINGBOARD_API_URL` | HTTP JSON API base URL (alternative to `--api`) | Unset (`--db` and `--api` are mutually exclusive) |
| `TB_WRITE_TOKEN` | Shared secret for mutating HTTP endpoints (`X-TB-Write-Token`) | Optional locally; required when server enables token auth. Never pass secrets in CLI argv — override env var name via `--write-token-env <VAR>` |
| `TB_ACTOR` | Actor role recorded in envelopes, ledgers & simulations (`agent` \| `human`) | `agent` (override via `--actor`) |
| `TB_ACTOR_ID` | Optional stable agent/session identifier | Unset (override via `--actor-id`) |
| `TB_OOS_PEEK_POLICY` | OOS peek & publish gate (`confirm` \| `human_only`) | `confirm`; under `human_only`, `actor=agent` is rejected (`403` / exit `14`) on `promote-check`, `publish`, and `promote` |

**Global Flags** (accepted before or after subcommands):
- `--json` (default) / `--format md` / `--compact` (single-line JSON for pipes)
- `--db <path>` or `--api <url>` (mutually exclusive)
- `--dry-run` (validate & preview mutations without persisting to SQLite)
- `--actor agent|human`, `--actor-id <id>`, `--write-token-env <ENV_VAR>`

**Envelope & Error Standards**:
- v4 control-plane commands emit Envelope `1.1` (`ok`, `dry_run`, `idempotent_replay`,
  `db_generation`, `actor`, `schema_version`, `as_of`, `generated_at`, `data`, `warnings`).
- Failures emit **empty stdout** and a single `tb.error/1` JSON object on **stderr**
  with deterministic semantic exit codes (§7).

---

## 2. Preflight Health, Integrity & Schema Self-Discovery

Run these read-only checks before any research, screening, or signal consumption:

```bash
# 1. Check DB generation, as_of, and dataset freshness summary (--db or --api)
tb data status --compact

# 2. List stale, quarantined, or missing datasets (optional --group filter)
tb data stale --compact
tb data stale --group daily_bars --compact

# 3. Verify immutable 4-trigger trial hash chains & dividend coverage
#    Exit 21 => STOP IMMEDIATELY (ledger integrity breach; do not promote/publish)
tb ledger verify --compact

# 4. Offline schema self-discovery (zero DB required)
tb schema list --compact
tb schema "math cross-asset"
tb schema "simulate run"
tb schema "strategies promote-check"
```

Always cite exact `as_of` dates and `warnings` returned by TradingBoard. Never
impute missing readings with zeros or carry forward stale numbers.

---

## 3. Data, Market, Watchlist, Momentum & Valuation Lifecycle

### 3.1 Data Synchronization (Guarded Mutations — Preview with `--dry-run`)

All data sync commands support `--dry-run`, `--db`, and `--api` (HTTP routes
under `POST /api/data/refresh/*`, all guarded by `TB_WRITE_TOKEN`):

```bash
tb data refresh --dry-run                       # Core tracked bars, macro, IV, holdings
tb data catchup --source auto                   # Idempotent catch-up for stale SLA datasets
tb data sync-symbols NVDA AVGO --scopes bars,edgar
tb data sync-spx --max-symbols 50               # S&P 500 constituents & custom tech baskets
tb data sync-weekly                             # COT, ETF holdings, EDGAR, Shiller, dividends
tb data sync-fundamentals --symbols NVDA --source edgar
tb data sync-dividends --symbols SPY,QQQ,TLT,GLD
tb data sync-flows --workers 2                  # Intraday flow proxy snapshots
```

### 3.2 Read-Only Market Snapshots & Sector Drill-Down

```bash
tb snapshot market --compact
tb snapshot breadth --compact                   # >=95% alignment gate + survivorship disclosure
tb snapshot sectors --compact                   # 11 XL + 17 themes + 7 styles RS/RRG/stretch
tb snapshot volatility --compact                # CBOE IV term structure, credit, plumbing
tb snapshot holdings --etf SPY,XLK --compact    # Public ETF constituents only
tb market sector XLK --period day --compact     # Single sector/theme RRG trail & constituents
```

### 3.3 Watchlist Management (Zero Personal Holdings)

```bash
tb watchlist list --compact
tb watchlist add NVDA --if-not-exists --sync    # Idempotent add + chains sync-symbols
tb watchlist star NVDA                          # Star (--off to unstar)
tb watchlist remove NVDA --if-exists            # Idempotent remove
```

### 3.4 Momentum Pullback Screening

```bash
tb momentum scan \
  --sector-scope strong_any --strong-xl-top-k 4 --strong-theme-top-k 5 \
  --only-pullback --blackout-days 5 \
  --streak-window 4 --pick-top-pool 30 --pick-count 5 --compact
```

### 3.5 Stateless Valuation & Research Dossiers (`dossier/1`)

```bash
tb valuation facts --symbols NVDA,AVGO --compact
tb valuation history NVDA --compact             # Point-in-time 5Y PE/PS/PB/EV-Sales series
tb valuation calc --spec scenario.json          # Pure stateless valuation calculation

# Dossier read / validate / publish / archive lifecycle
tb valuation dossier list --compact
tb valuation dossier get NVDA --compact
tb valuation dossier history NVDA --compact
tb valuation dossier validate --file nvda_dossier.json
tb valuation dossier put NVDA --file nvda_dossier.json --dry-run
tb valuation dossier put NVDA --file nvda_dossier.json --if-match 1
tb valuation dossier archive NVDA               # Soft archive (preserves history)
tb valuation dossier archive NVDA --purge --confirm-purge
```

---

## 4. Quantitative Math & Regime Pre-Screening (`tb math`)

All `tb math` subcommands and `GET/POST /api/math/*` endpoints are **stateless,
strictly read-only, point-in-time (`<= as_of`)**, and enforce **physical Dev
truncation (`< 2022-12-01`)** on `regime-matrix` for any non-promoted
strategy/event so OOS data is never leaked during exploration.

```bash
# Cross-asset PCA, effective independent bets (N_eff), Ledoit-Wolf correlation & causal vol
tb math cross-asset --window 252 --compact

# Risk-adjusted performance diagnostics (MinTRL, TUW, historical & Cornish-Fisher VaR/ES, vol drag)
tb math metrics --symbol SPY --window 504 --sr-benchmark 0.0 --compact
tb math metrics --strategy 12 --compact

# Newey-West HAC multi-factor OLS attribution & idiosyncratic alpha
tb math factors --symbol QQQ --factors SPY,TLT,GLD --window 252 --compact

# Strictly causal EWMA & GARCH(1,1) volatility estimation
tb math vol --symbol SPY --lam 0.94 --dist student_t --tail-points 63 --compact

# Ledoit-Wolf shrinkage covariance / correlation & PCA concentration
tb math cov --symbols SPY,QQQ,TLT,GLD,IWM --window 252 --compact
tb math pca --symbols SPY,QQQ,TLT,GLD,IWM --window 252 --compact

# Stationarity (ADF unit-root, OU/AR(1) half-life, sample ACF & Ljung-Box Q) diagnostics
tb math stationarity --symbol SPY --use-returns --compact

# 4-regime volatility stability matrix + optional cross-asset robustness heatmap
tb math regime-matrix --strategy 12 --basis vix_hybrid --include-cross-asset --compact
```

Inline JSON specs (`--spec payload.json` or `--spec -` from stdin) are also
supported across `metrics`, `factors`, `vol`, `cov`, `pca`, `stationarity`, and
`regime-matrix`.

---

## 5. Deterministic Non-Gaussian Monte Carlo Simulation (`tb simulate`)

Five deterministic, seed-reproducible engines (no Gaussian i.i.d. assumptions):
- `block_bootstrap`: Stationary Block Bootstrap (Politis-Romano geometric lengths)
- `cbb`: Circular Block Bootstrap (fixed wrap-around blocks)
- `timing_jitter`: Entry/exit timing lag + cost/friction sensitivity stress
- `regime_stress`: Markov volatility-regime resampling (`empirical_markov`, `crisis_2x_overweight`, `vol_shock_onset`)
- `garch_fhs`: GARCH(1,1) Filtered Historical Simulation (`empirical_fhs` or `student_t`)

**Anti-OOS-Oracle Rule**: Non-promoted strategies/events are restricted to
`--split dev_only` (requesting `full_unsealed` returns HTTP `409` / exit `12`).
Saving (`--save`) deduplicates by `(spec_hash, data_fingerprint, config_hash)`
unless `--force-new` is passed, and is automatically suppressed under `--dry-run`.

```bash
# Run and persist a Dev-only block bootstrap snapshot (idempotent dedup)
tb simulate run --strategy 12 --method block_bootstrap --n-paths 2000 --horizon 252 --save --compact

# Stress-test crisis overweight & GARCH FHS
tb simulate run --strategy 12 --method regime_stress --scenario crisis_2x_overweight --save --compact
tb simulate run --strategy 12 --method garch_fhs --innovations student_t --student-t-df 4.0 --save --compact

# Inspect & diff saved snapshots (deltas = B - A)
tb simulate list --strategy 12 --limit 20 --compact
tb simulate get 101 --compact
tb simulate compare 101 102 --compact
```

---

## 6. End-to-End Research-to-Signal Workflow (Gated OOS Discipline)

Follow this strict sequence for both **Events** (`tb events ...`) and
**Strategies** (`tb strategies ...`):

### 6.1 Events Pipeline

```bash
# 1. Discover readings/states & create draft event version
tb events catalog --compact
tb events create --spec event_spec.json --compact

# 2. Dev-only descriptive backtest & Protocol v2 exploration (logged in event_trials)
tb events backtest 7 --compact
tb events explore --family macro_credit_v1 --event 7 --compact
tb events trials --family macro_credit_v1 --compact

# 3. Pre-screen regime stability & Monte Carlo tail risk on Dev
tb math regime-matrix --event 7 --compact
tb simulate run --event 7 --method block_bootstrap --save --compact

# 4. GATED OOS PROMOTION CHECK (consumes 1 family OOS peek atomically!)
#    First read current peeks used from `tb events get 7` or `tb events trials`.
#    Requires BOTH --confirm-oos-peek AND exact --expected-peeks-used <N>.
tb events promote-check --family macro_credit_v1 --event 7 \
  --confirm-oos-peek --expected-peeks-used 0 --compact

# 5. GATED PUBLISH (only if verdict == promotable and chain valid)
tb events publish 7 --confirm-publish --compact

# 6. Monitor radar / timeline, or unpublish & soft-archive (never deletes rows)
tb events radar --compact
tb events timeline 7 --compact
tb events unpublish 7 --compact
tb events archive 7 --compact          # Hidden from default list; use --include-archived to inspect
```

### 6.2 Strategies Pipeline & Signal Consumption

```bash
# 1. Create draft strategy/1 spec & run read-only Dev backtest
tb strategies create --key trend_spy_v1 --spec strat_spec.json --compact
tb strategies backtest --spec 12 --compact

# 2. Dev exploration trial (logged in immutable strategy_trials)
tb strategies explore --strategy 12 --compact
tb strategies trials --family trend_spy_v1 --compact

# 3. Quantitative pre-screening & Monte Carlo stress tests (Dev-only)
tb math metrics --strategy 12 --compact
tb math regime-matrix --strategy 12 --include-cross-asset --compact
tb simulate run --strategy 12 --method block_bootstrap --save --compact
tb simulate run --strategy 12 --method regime_stress --scenario crisis_2x_overweight --save --compact

# 4. GATED OOS PROMOTION CHECK
#    Under TB_OOS_PEEK_POLICY=human_only, agents receive exit 14 and MUST escalate to a human.
tb strategies promote-check --strategy 12 \
  --confirm-oos-peek --expected-peeks-used 0 --compact

# 5. GATED PROMOTE & LIVE READ-ONLY SIGNAL CONSUMPTION
tb strategies promote 12 --confirm-publish --compact
tb strategies signal --strategy 12 --compact    # target_exposure/1 (byte-identical to HTTP /signal)

# 6. Lifecycle hygiene (unpublish before soft-archiving; trials & triggers remain immutable)
tb strategies unpublish 12 --compact
tb strategies archive 12 --compact
```

**Reporting Rule**: Whenever summarizing any backtest, trial, or simulation,
report sample size (`n_sessions` / `n_episodes`), exact date span (`dev_start..dev_end`),
benchmark/control comparison, tail risk (`max_drawdown_pct`, `es_95`),
overfitting / FDR / multiple-testing status, and explicit invalidation conditions.

---

## 7. Semantic Exit-Code Playbook (`tb.error/1`)

Parse `stderr` as JSON (`schema_version == "tb.error/1"`) whenever exit code `!= 0`:

| Exit Code | Category | Meaning | Agent Recovery Action |
| :---: | --- | --- | --- |
| `0` | `ok` | Success (check `data`, `warnings`, `dry_run`, `idempotent_replay`) | Proceed; surface `warnings` faithfully |
| `1` | `internal_error` | Unexpected internal/runtime error | Inspect `error.details`; do not retry blindly |
| `2` | `usage_error` | CLI syntax / missing required positional/flag argument | Check `tb <cmd> --help` or `tb schema <cmd>` |
| `10` | `validation_error` | Invalid spec/params, missing `--confirm-oos-peek` / `--confirm-publish` / `--confirm-purge`, `--holding` rejected, or unsupported `--api` transport | Fix payload/flags; never guess confirmation flags |
| `11` | `not_found` | Symbol, sector, event, strategy, dossier, or simulation run not found | Verify ID via `list` / `catalog`; add/sync symbol if appropriate |
| `12` | `quant_gate_blocked` | Business/quant gate conflict: `--expected-peeks-used` mismatch, `full_unsealed` on unpromoted spec, archiving a published/promoted record, duplicate watchlist item | Re-read latest state (`get`/`trials`), re-verify OOS budget, or unpublish first |
| `13` | `version_conflict` | Optimistic concurrency failure (`If-Match` version mismatch on dossier PUT) | Re-fetch latest dossier version, merge changes, retry with fresh `--if-match` |
| `14` | `auth_required` | Missing/invalid `TB_WRITE_TOKEN` (`401`) or `TB_OOS_PEEK_POLICY=human_only` (`403`) | Never bypass; request human confirmation or operator token configuration |
| `20` | `data_or_sla_error` | Missing/unreadable SQLite DB, remote API unreachable/5xx, or upstream timeout | Check `TRADINGBOARD_DB` / `TRADINGBOARD_API_URL` / server health; retry only if `error.retryable == true` |
| `21` | `ledger_corrupt` | `event_trials` or `strategy_trials` 4-trigger chain tamper or broken dividend integrity | **HALT** all promotion/publish workflows immediately and alert a human operator |
