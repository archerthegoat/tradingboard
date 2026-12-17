---
name: tradingboard-operator
description: >-
  Authoritative v6.1 AI-Native operator contract for consuming and operating a local
  TradingBoard instance from an external trading assistant workspace. Covers
  dual-token physical isolation (`TB_AGENT_TOKEN` vs `TB_HUMAN_TOKEN`), fail-closed
  `TB_OOS_PEEK_POLICY=human_only` (rejecting deprecated `TB_WRITE_TOKEN` on privileged
  routes), consolidated BFFs (`GET /api/screens/{radar,search-index}`), health & ledger
  integrity checks, quarantine self-heal (including macro series), mandatory zero-LLM
  `dossier/1` grounding verification (`tb valuation dossier verify-grounding`),
  quantitative math (`tb math`), deterministic Monte Carlo (`tb simulate`),
  `strategy-proto-v1.3` persisted vectorized validation & `screening_audit`,
  single-command two-stage FDR-protected qualification (`tb strategies qualify` /
  `tb events qualify` incl. `--audit-screening` & `--batch`), hard Dev risk gates
  (`MinTRL`, `regime_stability`, P95 worst-case MaxDD), `examples/strategies/` Dev
  benchmarks, hardened 7x24 Loop (b) orchestration with Daily Human OOS Review Inbox,
  the 3-role external multi-agent protocol, and the 10-code semantic exit-code playbook.
---

# TradingBoard Operator v6.1（Authoritative AI-Native Control Plane Contract）

This skill defines the authoritative v6.1 contract between any external AI trading
assistant workspace and a local `tradingboard` installation.

**Strict Open-Source & Physical Separation Boundary**:
- Contains **zero** personal paths, **zero** private holdings, **zero** broker
  details/balances/credentials, and **zero** hardcoded sizing or execution rules.
- Personal portfolio positions, cash floors, sizing discipline, broker sync, and
  order confirmation belong strictly inside the caller's private workspace — never
  inside `tradingboard` (`--holding` / `holding=true` is permanently retired and
  rejected with exit code `10`).
- External agents have **zero write access** to the `tradingboard` source tree.
  Never edit source files inside `TRADINGBOARD_DIR` while operating as a consumer;
  log missing capabilities as a structured proposal in the caller workspace.

---

## 1. Environment, Dual-Token Physical Isolation (`D1`) & Transport Contract

Configure the caller environment before running `tb` (from
`"$TRADINGBOARD_DIR/backend"` via `uv run tb ...` or `uv run python -m app.cli ...`):

| Variable | Purpose | Default / Fail-Closed Rule |
| --- | --- | --- |
| `TRADINGBOARD_DIR` | Local `tradingboard` repository path | Required |
| `TRADINGBOARD_DB` | Direct SQLite path (alternative to `--db`) | `data/tradingboard.sqlite` |
| `TRADINGBOARD_API_URL` | HTTP JSON API base URL (alternative to `--api`) | Unset (`--db` and `--api` are mutually exclusive) |
| `TB_AGENT_TOKEN` | Standard agent write key (`X-TB-Agent-Token`) | Authorized for read, data refresh/sync, watchlist, `explore`, `qualify`, `math`, `simulate(dev_only)`, `dossier` (`verify-grounding` / `put` / `archive`), `unpublish`, `archive`. **Permanently rejected (`403` / exit `14`) on `promote-check`, `publish`, and `promote`.** |
| `TB_HUMAN_TOKEN` | Exclusive human-privileged key (`X-TB-Human-Token`) | Required for OOS unseal (`events promote-check`, `strategies promote-check`), event radar `publish`, and strategy `promote`. Must **never** equal `TB_AGENT_TOKEN`. |
| `TB_WRITE_TOKEN` | Deprecated legacy shared token (`X-TB-Write-Token`) | Legacy fallback only for standard agent routes when neither dual token is configured (emits deprecation warning); **hard-rejected on privileged OOS/publish/promote routes under `TB_OOS_PEEK_POLICY=human_only`**. Migrate to `TB_AGENT_TOKEN` + `TB_HUMAN_TOKEN`. Never pass secrets in CLI argv; override env var name with `--write-token-env <VAR>`. |
| `TB_OOS_PEEK_POLICY` | OOS unseal & publish policy (`human_only` \| `confirm`) | **`human_only` (fail-closed default)**. Under `human_only`, both HTTP and local `--db` CLI require a valid `TB_HUMAN_TOKEN` and **never** trust a bare `--actor human` flag. |
| `TB_ACTOR` | Actor role recorded in envelopes, ledgers & simulations (`agent` \| `human`) | **`agent` (fail-closed default)**; override with `--actor` (cannot elevate `TB_AGENT_TOKEN`). |
| `TB_ACTOR_ID` | Optional stable agent/session identifier | Unset (override via `--actor-id`) |

**Global Flags** (accepted before or after subcommands):
- `--json` (default) / `--format md` / `--compact` (single-line JSON for pipes)
- `--db <path>` or `--api <url>` (mutually exclusive)
- `--dry-run` (validate & preview mutations without persisting to SQLite)
- `--actor agent|human`, `--actor-id <id>`, `--write-token-env <ENV_VAR>`

**Transport Support (`--api` vs `--db`)**:
- **Dual-transport (`--db` and `--api`)**: `snapshot *` (`market`, `breadth`,
  `volatility`, `sectors`, `holdings`), `momentum scan`, `valuation {facts,calc,history}`,
  `valuation dossier {list,get,history,validate,verify-grounding,put,archive}`,
  `strategy {backtest,signal}`, `warm`, `data *` (except `data unquarantine`),
  `ledger verify`, `math *`, `simulate *`, `watchlist *`, `market sector`,
  `events *` (incl. `events qualify`), `strategies *` (incl. `strategies qualify`).
  Read-only `--api` commands require **zero** write
  tokens (`TB_AGENT_TOKEN` / `TB_HUMAN_TOKEN` / `TB_WRITE_TOKEN`) and never
  silently fall back to local SQLite. `events qualify` and `strategies qualify`
  enforce strictly `TB_AGENT_TOKEN` + `actor=agent` (reject `--write-token-env
  TB_HUMAN_TOKEN` with exit `10` and guarantee `oos_accessed=false`).
- **Local-only (`--db` / offline only)**: `schema`, `legacy check`,
  `event-backtest`, and `data unquarantine`. Passing `--api` to a local-only
  command exits with code `10` (`api_transport_unsupported`). DB-only flags on
  remote routes (such as `tb momentum scan --as-of ... --api`) also fail closed
  with exit code `10` (`api_param_unsupported`) rather than silently dropping
  point-in-time truncation.

**Envelope & Error Standards**:
- v4/v5 control-plane commands emit Envelope `1.1` (`ok`, `dry_run`,
  `idempotent_replay`, `db_generation`, `actor`, `schema_version`, `as_of`,
  `generated_at`, `data`, `warnings`).
- Transport, auth, schema, or gate failures emit **empty stdout** and a single
  `tb.error/1` JSON object on **stderr** with deterministic semantic exit codes
  (§8). (`tb valuation dossier verify-grounding` returns structured JSON/Markdown
  report on stdout with `ok: false` and exit code `10` when grounding violations
  are detected.)

---

## 2. Preflight Health, Integrity & Schema Self-Discovery

Run these read-only checks before any research, screening, or signal consumption:

```bash
# 1. Check DB generation, as_of, and dataset freshness summary (--db or --api)
tb data status --compact
tb data status --api http://127.0.0.1:4200 --compact

# 2. List stale, quarantined, or missing datasets
#    Valid --group values: bars | macro | iv | positioning | fundamentals
tb data stale --compact
tb data stale --group bars --compact

# 3. Verify immutable 4-trigger trial hash chains & dividend coverage
#    Exit 21 => STOP IMMEDIATELY (ledger integrity breach; do not promote/publish)
tb ledger verify --compact

# 4. Offline schema self-discovery (zero DB required)
tb schema list --compact
tb schema "math cross-asset"
tb schema "simulate run"
tb schema "strategies qualify"
tb schema "events qualify"
tb schema "strategies promote-check"
```

Always report exact `as_of`, `tb_data_hash` / `data_hash`, and `warnings`
verbatim from TradingBoard. Never impute `null` readings with `0` or carry
forward stale numbers.

---

## 3. Data, Market, Watchlist, Momentum & Valuation Lifecycle

### 3.1 Data Synchronization & Quarantine Self-Heal (`TB_AGENT_TOKEN`)

All data sync commands support `--dry-run`, `--db`, and `--api` (HTTP routes
under `POST /api/data/*`, authorized by `TB_AGENT_TOKEN`):

```bash
tb data refresh --dry-run                           # Core tracked bars, macro, IV, holdings
tb data catchup --source auto                       # Idempotent catch-up for stale SLA datasets
tb data unquarantine --all --heal --dry-run         # Preview quarantine release + bar/macro series self-heal
tb data sync-symbols NVDA AVGO --scopes bars,edgar
tb data sync-spx --max-symbols 50                   # S&P 500 constituents & custom tech baskets
tb data sync-weekly                                 # COT, free SSGA ETF holdings, EDGAR, Shiller, dividends
tb data sync-fundamentals --symbols NVDA --source edgar
tb data sync-dividends --symbols SPY,QQQ,TLT,IEF    # Dividend-paying tracked ETFs
tb data sync-flows --workers 2                      # Intraday block/active flow proxy snapshots
```

### 3.2 Read-Only Market Snapshots, Consolidated BFFs & Sector Drill-Down

Consolidated read-only HTTP BFFs for low-latency cockpit and index reads (0-peek OOS-safe, `memo`-cached):
- `GET /api/screens/radar` (`tb.radar/1`): 1-trip War-Room snapshot combining 4-pillar macro summary + anchor sparklines, active published events + 1Y target price series, strictly `promoted_verified` strategies with `target_exposure/1` signal + 90-day `recent_signal_trace`, and backlog counts.
- `GET /api/screens/search-index` (`tb.search_index/1`): Compact (~8–15 KB gz) index of `stocks`, `etfs`, `strategies`, and `events`.

```bash
# Dual-transport (--db or --api, zero write token required) snapshots
tb snapshot market --api http://127.0.0.1:4200 --compact
tb snapshot breadth --api http://127.0.0.1:4200 --compact        # >=95% alignment gate + survivorship disclosure
tb snapshot sectors --api http://127.0.0.1:4200 --compact        # 11 XL + 17 themes + 7 styles RS/RRG/stretch
tb snapshot volatility --api http://127.0.0.1:4200 --compact     # CBOE 6-tenor IV curve, credit, plumbing
tb snapshot holdings --etf SPY,XLK --api http://127.0.0.1:4200 --compact  # Free SSGA public ETF constituents only

# Dual-transport (--db or --api) single-sector drill-down
tb market sector XLK --period day --api http://127.0.0.1:4200 --compact
```

### 3.3 Watchlist Management (Zero Personal Holdings · `TB_AGENT_TOKEN`)

```bash
tb watchlist list --api http://127.0.0.1:4200 --compact
tb watchlist add NVDA --if-not-exists --sync        # Idempotent add + chains sync-symbols
tb watchlist star NVDA                              # Star (--off to unstar)
tb watchlist remove NVDA --if-exists                # Idempotent remove
```

### 3.4 Momentum Pullback Screening (`--db` or `--api` Read-Only)

```bash
tb momentum scan \
  --sector-scope strong_any --strong-xl-top-k 4 --strong-theme-top-k 5 \
  --only-pullback --blackout-days 5 \
  --streak-window 4 --pick-top-pool 30 --pick-count 5 \
  --api http://127.0.0.1:4200 --compact
# Note: historical `--as-of` truncation on `momentum scan` requires `--db` (fails closed on `--api`).
```

### 3.5 Stateless Valuation & Mandatory `dossier/1` Grounding Gate (`D4`)

**Mandatory Pre-Flight Anti-Hallucination & PIT Gate**:
Every `dossier/1` draft **MUST** pass `tb valuation dossier verify-grounding`
before calling `tb valuation dossier put`. The server ALSO enforces the exact
same deterministic zero-LLM gate inside `PUT /api/valuation/dossiers/{symbol}`
and rejects any violation with **HTTP `422` (`dossier_grounding_failed`)**:

1. **`pit_evidence_future_date`**: Every `evidence[*].as_of`, peer
   `authored_metrics[*].as_of`, and `valuation.pinned.as_of` MUST be
   `<= research_as_of` (blocks future-information leakage).
2. **`empty_evidence` / `pillar_missing_evidence`**: `evidence` MUST be
   non-empty (`>= 1` item), and every `thesis.pillars[*]` MUST cite at least 1
   valid `evidence` ID.
3. **`null_fact_fabricated`**: Whenever an authoritative TradingBoard metric for
   the subject or a tracked peer is `null`, claiming `0` / `0.0` (or claiming a
   numeric value without explicit non-TB external evidence such as an SEC filing
   or earnings transcript) is hard-rejected.
4. **`numeric_fact_mismatch` / `data_hash_mismatch`**: Every mapped
   `runway.drivers[*].current` and tracked peer `authored_metrics[*].value` MUST
   match the live `LiveFactsSnapshot` within `max(0.01, 5% * |observed|)`; if
   `tb_data_hash` is declared in the dossier JSON, it MUST match the computed
   SHA-256 of the authoritative `LiveFactsSnapshot`.

```bash
# Objective valuation facts, PIT 5Y multiple history & stateless calc (--db or --api)
tb valuation facts --symbols NVDA,AVGO --api http://127.0.0.1:4200 --compact
tb valuation history NVDA --api http://127.0.0.1:4200 --compact
tb valuation calc --spec scenario.json --api http://127.0.0.1:4200 --compact

# Dossier read / structural validate (--db or --api, zero token) / MANDATORY grounding gate / publish / archive
tb valuation dossier list --api http://127.0.0.1:4200 --compact
tb valuation dossier get NVDA --api http://127.0.0.1:4200 --compact
tb valuation dossier history NVDA --api http://127.0.0.1:4200 --compact
tb valuation dossier validate --file nvda_dossier.json --api http://127.0.0.1:4200 --compact

# Mandatory zero-LLM grounding gate (supports both --db read-only and --api!)
# Exit 0 => ok=true (returns authoritative tb_data_hash); Exit 10 => ok=false + violations report
tb valuation dossier verify-grounding --file nvda_dossier.json --compact
tb valuation dossier verify-grounding --file nvda_dossier.json --api http://127.0.0.1:4200 --compact
tb valuation dossier verify-grounding --file nvda_dossier.json --format md

# Publish only AFTER verify-grounding exits 0 (server enforces the same 422 gate on PUT)
tb valuation dossier put NVDA --file nvda_dossier.json --dry-run
tb valuation dossier put NVDA --file nvda_dossier.json --if-match 1 --api http://127.0.0.1:4200
tb valuation dossier archive NVDA                   # Soft archive (preserves history)
tb valuation dossier archive NVDA --purge --confirm-purge
```

---

## 4. Quantitative Math & Regime Pre-Screening (`tb math`)

All `tb math` subcommands and `GET/POST /api/math/*` endpoints are **stateless,
strictly read-only, point-in-time (`<= as_of`)**, support both `--db` and
`--api`, and enforce **physical Dev truncation (`< 2022-12-01`)** on
`regime-matrix` for any non-promoted strategy or event:

```bash
# Cross-asset PCA, effective independent bets (N_eff), Ledoit-Wolf correlation & causal vol
tb math cross-asset --window 252 --api http://127.0.0.1:4200 --compact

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

# 4-regime volatility stability matrix + optional 36-ETF cross-asset robustness heatmap
tb math regime-matrix --strategy 12 --basis vix_hybrid --include-cross-asset --compact
```

Inline JSON specs (`--spec payload.json` or `--spec -` from stdin) are supported
across `metrics`, `factors`, `vol`, `cov`, `pca`, `stationarity`, and
`regime-matrix`.

---

## 5. Deterministic Non-Gaussian Monte Carlo Simulation (`tb simulate`)

Five deterministic, seed-reproducible engines (no Gaussian i.i.d. assumptions),
supporting both `--db` and `--api`:
- `block_bootstrap`: Stationary Block Bootstrap (Politis-Romano geometric lengths)
- `cbb`: Circular Block Bootstrap (fixed wrap-around blocks)
- `timing_jitter`: Entry/exit timing lag + cost/friction sensitivity stress
- `regime_stress`: Markov volatility-regime resampling (`empirical_markov`, `crisis_2x_overweight`, `vol_shock_onset`)
- `garch_fhs`: GARCH(1,1) Filtered Historical Simulation (`empirical_fhs` or `student_t`)

**Anti-OOS-Oracle Rule**: Non-promoted strategies/events are restricted to
`--split dev_only` (requesting `full_unsealed` returns HTTP `409` / exit `12`).
Saving (`--save`) deduplicates by `(spec_hash, data_fingerprint, config_hash)`
unless `--force-new` is passed, and is suppressed under `--dry-run`.

```bash
# Required 3 Dev MC runs for Wave D2 promote-check eligibility (run with TB_AGENT_TOKEN):
tb simulate run --strategy 12 --method block_bootstrap --n-paths 2000 --horizon 252 --save --compact
tb simulate run --strategy 12 --method timing_jitter --n-paths 2000 --horizon 252 --save --compact
tb simulate run --strategy 12 --method regime_stress --scenario crisis_2x_overweight --n-paths 2000 --horizon 252 --save --compact

# Additional GARCH-FHS fat-tail stress & saved-run inspection / diff (deltas = B - A)
tb simulate run --strategy 12 --method garch_fhs --innovations student_t --student-t-df 4.0 --save --compact
tb simulate list --strategy 12 --limit 20 --api http://127.0.0.1:4200 --compact
tb simulate get 101 --compact
tb simulate compare 101 102 --compact
```

---

## 6. Research-to-Signal Pipeline, `strategy-proto-v1.3`, Two-Stage `qualify` & Starter Pack

### 6.1 Starter Pack Benchmark & Defense Templates (`D3`: `examples/strategies/`)

Before authoring ad-hoc strategies, start from the 5+1 classic low-DOF public
templates under `examples/strategies/` (pure educational JSON — **never**
auto-seeded into SQLite):
1. `01_faber_spy_sma200_defense.json` — Meb Faber 200-day SMA broad drawdown defense
2. `02_carver_ewmac_cross_asset_cov_vol.json` — EWMAC cross-asset CTA with `cov_vol_target` & `rebalance_band`
3. `03_ahl_donchian_breakout_cta.json` — Donchian channel breakout + `inv_vol` + `atr_trail`
4. `04_aqr_tsmom_vol_managed.json` — Time-series momentum (`tsmom(252)`) + realized-vol scaling
5. `05_antonacci_dual_momentum_sector_rotation.json` — Dual-momentum rotation with `exit_rank_buffer` + `defensive_asset` (`SHY`/`IEF`)
6. `06_macro_risk_guard_composition.json` — Macro/volatility stress de-risking airbag

Reproducible Dev empirical benchmarks (and Wave 3 `strategy-proto-v1.3` vectorized
NumPy timings) can be replayed strictly read-only at any time:

```bash
# Deterministic 15Y multi-regime synthetic Dev fixture (zero DB mutation, zero OOS)
uv run --project backend python examples/strategies/run_dev_benchmarks.py --synthetic

# Strictly read-only (`mode=ro`) audit against a local/synced SQLite database
uv run --project backend python examples/strategies/run_dev_benchmarks.py \
  --db data/tradingboard.sqlite --price-only-fallback
```

### 6.2 Hard Dev Risk Gate (`D2`) & `strategy-proto-v1.3` Vectorized Acceleration

- **`strategy-proto-v1.3` (v6.1 · Migration #26)**: Vectorized NumPy primitives,
  batched matched nulls, fast Stage-A plateau, and Ledoit-Wolf shrinkage accelerate
  Dev validation by 7×–285× and are now persisted cleanly in `strategy_trials`
  alongside `screening_audit` (Stage-1 audit log) and `splits` (explicit split
  records), while preserving frozen `strategy-proto-v1.0..v1.2` stdlib hash
  continuity on the immutable trial ledger.
- **0-Peek OOS Oracle Closure**: Non-promoted strategies and events remain physically
  clamped to `< FINAL_OOS_START` across `backtest`, `tearsheet`, `compare`, `math`,
  `simulate`, `/api/screens/radar`, and event timelines; unverified promoted rows emit
  zero OOS traces.
- **Hard Dev Risk Gate before OOS unseal**: Before `strategies promote-check`
  will unseal OOS (any blocked strategy returns HTTP `409` / exit `12` and spends
  **0 OOS peeks**), the `spec_hash` MUST pass all 4 Dev risk checks:
  1. **`MinTRL`** (`dev_min_trl_failed`): effective Dev track record satisfies
     Bailey–López de Prado minimum track record length.
  2. **`regime_stability`** (`dev_regime_collapse`): 4-state causal volatility
     regime breakdown shows no catastrophic single-regime collapse.
  3. **Persisted Dev MC coverage** (`dev_mc_incomplete`): valid `dev_only`
     `simulation_runs` exist for all 3 required engines: `block_bootstrap`,
     `timing_jitter`, and `regime_stress` (`scenario_id == "crisis_2x_overweight"`).
  4. **Worst-case P95 drawdown ceiling** (`dev_worst_dd_exceeded`): across all 3
     required Dev MC runs, **P95 MaxDD `<= risk_limits.max_tolerable_dd_pct`**
     (protocol default `0.25` = 25%, or explicitly declared on the strategy spec).

### 6.3 Single-Command Two-Stage Qualification (`tb strategies qualify` & `tb events qualify`)

Use `qualify` as the **default Agent Dev qualification entry point** instead of
manually chaining 7 separate CLI calls. It enforces **strictly `TB_AGENT_TOKEN` /
`actor=agent`** and **ZERO OOS access (`oos_accessed=false`)** while protecting
Simes+BH FDR `M` via two stages:

- **Stage 1 (Zero-Ledger Pre-Filter & Optional Audit)**: Default mode (without
  `--commit`) runs a fast Dev-only descriptive backtest against configurable
  thresholds. Weak candidates exit `0` with `stage="prefilter_rejected"` and
  `ledger_touched=false` (ZERO rows written to `strategy_trials` or `event_trials`).
  Pass `--audit-screening` to record Stage-1 pass/reject telemetry into
  `screening_audit` (without touching FDR $M$), or `--batch <dir_or_json>` to
  screen multiple candidates in one command.
- **Stage 2 (`--commit`, Budget-Capped D2 Qualification)**: Only runs if Stage 1
  passes AND optional UTC daily cap (`--max-daily-trials` / `--budget-file`) is
  not exceeded (otherwise returns `stage="budget_exhausted"`, `ledger_touched=false`):
  1. Idempotently finds or creates the strategy/event by canonical `spec_hash`.
  2. Runs (or idempotently reuses fresh) Dev `explore`.
  3. For strategies: evaluates Dev `math metrics` (`MinTRL`, `TUW`, `VaR/ES`) +
     Dev `math regime-matrix` + persists all 3 required Dev MC stress suites
     (`block_bootstrap`, `timing_jitter`, `regime_stress(crisis_2x_overweight)`)
     comparing P95 MaxDD against `spec.risk_limits.max_tolerable_dd_pct`.
  4. Emits `promote_ready: true|false`, exact `failing_gates`, and when ready a
     copy-pasteable human-only `TB_HUMAN_TOKEN` `promote-check` command.

```bash
# Stage 1 only (zero ledger writes, zero FDR cost)
tb strategies qualify \
  --spec examples/strategies/02_carver_ewmac_cross_asset_cov_vol.json \
  --min-sharpe 0.3 --max-dd-pct 35 --min-active-ratio 0.10 \
  --api http://127.0.0.1:4200 --compact

# Stage 1 -> Stage 2 budget-capped full D2+MC qualification (TB_AGENT_TOKEN only)
tb strategies qualify \
  --spec examples/strategies/02_carver_ewmac_cross_asset_cov_vol.json \
  --commit --max-daily-trials 5 --budget-file /path/to/state/budget.json \
  --api http://127.0.0.1:4200 --format md

# Two-stage Event qualification (Stage 1 episodes/excess -> Stage 2 explore)
tb events qualify \
  --spec candidate_event.json --family macro_credit_v1 \
  --min-episodes 5 --min-excess-pp 1.0 \
  --commit --max-daily-trials 5 --budget-file /path/to/state/budget.json \
  --api http://127.0.0.1:4200 --compact
```

### 6.4 Manual Events Pipeline (`TB_AGENT_TOKEN` for Dev · `TB_HUMAN_TOKEN` for OOS/Publish)

```bash
# --- Agent phase (TB_AGENT_TOKEN) ---
tb events catalog --api http://127.0.0.1:4200 --compact
tb events create --spec event_spec.json --compact
tb events backtest 7 --compact
tb events explore --family macro_credit_v1 --event 7 --compact
tb events trials --family macro_credit_v1 --compact
tb math regime-matrix --event 7 --compact
tb simulate run --event 7 --method block_bootstrap --save --compact

# --- Human-privileged phase (TB_HUMAN_TOKEN ONLY; agents receive 403 / exit 14) ---
# Requires BOTH --confirm-oos-peek AND exact --expected-peeks-used <N>
tb events promote-check --family macro_credit_v1 --event 7 \
  --confirm-oos-peek --expected-peeks-used 0 --api http://127.0.0.1:4200 --compact
tb events publish 7 --confirm-publish --api http://127.0.0.1:4200 --compact

# --- Monitoring & non-destructive lifecycle hygiene ---
tb events radar --compact
tb events timeline 7 --compact
tb events unpublish 7 --compact
tb events archive 7 --compact                       # Soft archive only; trials remain immutable
```

### 6.5 Manual Strategies Pipeline & Signal Consumption

```bash
# --- Agent phase (TB_AGENT_TOKEN) ---
tb strategies create --key faber_spy_sma200 --spec examples/strategies/01_faber_spy_sma200_defense.json --compact
tb strategies backtest --spec 12 --compact
tb strategies explore --strategy 12 --compact
tb strategies trials --family faber_spy_sma200 --compact
tb strategies tearsheet 12 --api http://127.0.0.1:4200 --compact
tb strategies compare 12,15 --compact

# Mandatory Dev math & all 3 Dev MC runs (must pass P95 MaxDD <= max_tolerable_dd_pct)
tb math metrics --strategy 12 --compact
tb math regime-matrix --strategy 12 --include-cross-asset --compact
tb simulate run --strategy 12 --method block_bootstrap --save --compact
tb simulate run --strategy 12 --method timing_jitter --save --compact
tb simulate run --strategy 12 --method regime_stress --scenario crisis_2x_overweight --save --compact

# --- Human-privileged phase (TB_HUMAN_TOKEN ONLY; agents receive 403 / exit 14) ---
tb strategies promote-check --strategy 12 \
  --confirm-oos-peek --expected-peeks-used 0 --api http://127.0.0.1:4200 --compact
tb strategies promote 12 --confirm-publish --api http://127.0.0.1:4200 --compact

# --- Read-only live signal consumption & lifecycle hygiene ---
tb strategies signal --strategy 12 --api http://127.0.0.1:4200 --compact
tb strategies unpublish 12 --compact
tb strategies archive 12 --compact
```

**Reporting Rule**: Whenever summarizing any backtest, trial, or simulation,
always report sample size (`n_sessions` / `n_episodes`), exact date span
(`dev_start..dev_end`), Benchmark B / control comparison, tail risk
(`max_drawdown_pct`, `mdd_p95_pct`, `es_95`, `tuw`), overfitting / FDR status,
and explicit invalidation conditions.

---

## 7. Two-Stage 7x24 Loop (b) Orchestration & 3-Role Multi-Agent Protocol

### 7.1 External Isolated 7x24 Loop (b) Runner & Daily Human OOS Review Inbox

For continuous low-DOF rule screening and falsification without FDR explosion or
OOS leakage, run the stdlib orchestrator `ops/research/loop_b_runner.py` (with
hardened systemd units `ops/systemd/tb-research-loop.{service.tmpl,timer}`) inside
an **external isolated research workspace** holding ONLY `TB_AGENT_TOKEN`:

- **Circuit Breaker**: Touch `<state-dir>/PAUSE` to pause cycles safely.
- **Canonical Dedup & UTC Daily FDR Budget**: Deduplicates queued candidate JSONs
  in `<state-dir>/queue/` by canonical `spec_hash` in `<state-dir>/state.json`
  and caps Stage-2 ledger writes per UTC day (`--max-daily-trials 5`, emitting
  `DAILY_TRIAL_BUDGET_REACHED` and deferring overflow to the next UTC day).
- **2-Stage Screening Pipeline**:
  1. Optional candidate generator hook (`TB_RESEARCH_GENERATOR_CMD`) populates
     `<state-dir>/queue/`.
  2. Stage 1 runs zero-ledger `tb {strategies,events} qualify` across all unseen
     candidates and ranks Stage-1 survivors best-first.
  3. Stage 2 promotes only top survivors (within UTC daily budget) into
     `tb {strategies,events} qualify --commit`.
  4. Optional zero-context Role-3 critic hook (`TB_RESEARCH_CRITIC_CMD`) runs
     **ONLY** on `promote_ready=true` survivors (with `TB_HUMAN_TOKEN` scrubbed
     from all child process environments).
  5. Writes the **Daily Human OOS Review Inbox** (`<state-dir>/inbox/YYYY-MM-DD.md`)
     summarizing screened counts, Stage-1 rejections, Stage-2 D2+MC survivors,
     worst-case MC P95 MaxDD vs `max_tolerable_dd_pct`, Role-3 verdict, and exact
     copy-pasteable `TB_HUMAN_TOKEN` commands for human OOS unseal & promotion.

```bash
# Single cycle in an external isolated workspace (TB_AGENT_TOKEN only; NEVER TB_HUMAN_TOKEN)
TB_AGENT_TOKEN="$TB_AGENT_TOKEN" python3 ops/research/loop_b_runner.py \
  --once \
  --queue-dir /path/to/research-state/queue \
  --state-dir /path/to/research-state \
  --api http://127.0.0.1:4200 \
  --tb-cmd "uv run --project /path/to/tradingboard/backend tb" \
  --max-daily-trials 5 --json
```

### 7.2 Lightweight 3-Role Multi-Agent Operating Protocol (External Assistant Side)

External trading assistant workspaces SHOULD organize research around **3
lightweight, strictly separated roles** (never a heavy unattended alpha-mining
swarm):

1. **Role 1 — Read-Only Fact Collector**:
   - Starts every market, stock, or risk session with `tb data status` +
     `tb ledger verify` + the relevant read-only `tb snapshot` / `tb math` /
     `tb valuation facts` / `tb strategies signal` calls.
   - Passes `as_of`, `tb_data_hash` / `data_hash`, and `warnings` verbatim
     (`null` remains `null`; zero extrapolation or zero-filling).
   - Filters daily updates via **Bridgewater 3-way triage**:
     *(a) Decision-impacting risk/valuation change* | *(b) Relevant monitor-only* | *(c) Pure noise*.
2. **Role 2 — Benchmark Researcher (`TB_AGENT_TOKEN` only)**:
   - Evaluates low-DOF baseline/defense rules from `examples/strategies/` on Dev
     using `tb strategies qualify --commit` (or `tb events qualify --commit`),
     which automates Stage-1 pre-filtering + Stage-2 `explore` + `math` + all 3
     required Dev MC runs, or drafts `dossier/1`.
   - Every `dossier/1` draft MUST pass `tb valuation dossier verify-grounding`
     before `tb valuation dossier put`; any violation triggers immediate rewrite
     against authoritative facts.
3. **Role 3 — Independent Zero-Context Counter-Thesis Debater (Read-Only)**:
   - Invoked in a **fresh zero-context session** (zero shared chat history with
     Role 2) before any radar `publish`, OOS `promote-check`, or dossier
     finalization.
   - Must answer **4 mandatory stress questions**:
     1. *Failure regime*: Under what market regimes will this signal/rule cause
        repeated false alarms, severe whipsaw, or prolonged underperformance?
     2. *Crisis tail pain*: What are worst-case drawdown and Time-Under-Water
        (TUW) across 2008/2020/2022 crises and 2× crisis volatility stress?
     3. *Pseudo-diversification*: What is its correlation and effective
        independent bets ($N_{\text{eff}}$) against existing watchlist and
        cross-asset exposures?
     4. *Observable kill-switch*: Which concrete, pre-committed observable metric
        threshold invalidates the thesis or rule?

**Anti-Cognitive-Surrender Human Review Order**:
- Before making any decision, the human operator inspects raw TradingBoard
  read-only visuals first — **Tearsheet, crisis breakdown, MC fan/histograms,
  and `/market` cross-asset $N_{\text{eff}}$** — and reads AI summaries and the
  Role 3 counter-thesis memo **only afterward**.
- Only the human operator holds `TB_HUMAN_TOKEN` to execute `promote-check`,
  `publish`, or `promote`, and applies private account/sizing rules strictly in
  the external private workspace.

**2-Question Anti-Sycophancy Calibration**:
- Keep 2 fixed calibration inputs in the private assistant workspace (1 known
  sound trend-defense baseline + 1 known overfit/flawed pseudo-rule). Run both
  whenever switching LLM models or materially changing assistant prompts to
  verify the assistant rejects flawed rules honestly instead of flattering the
  operator.

**Explicit Non-Goals (External Assistant Side)**:
- No unattended alpha-factor mining loops, no commercial alt-data/news scrapers,
  no editing TradingBoard repository code, and no automated broker order
  execution.

---

## 8. Semantic Exit-Code Playbook (`tb.error/1`)

Parse `stderr` as JSON (`schema_version == "tb.error/1"`) whenever exit code
`!= 0` (except `verify-grounding` exit `10` with `ok: false`, which writes the
structured grounding report directly to `stdout`):

| Exit Code | Category | Meaning | Agent Recovery Action |
| :---: | --- | --- | --- |
| `0` | `ok` | Success (inspect `data`, `warnings`, `dry_run`, `idempotent_replay`) | Proceed; surface `warnings` and `tb_data_hash` faithfully |
| `1` | `internal_error` | Unexpected internal/runtime error | Inspect `error.details`; do not retry blindly |
| `2` | `usage_error` | CLI syntax / missing required positional or flag argument | Check `tb <cmd> --help` or `tb schema <cmd>` |
| `10` | `validation_error` | Invalid spec/params, `dossier/1` `verify-grounding` violations (`ok=false` / `422`), missing confirmation flags (`--confirm-oos-peek` / `--confirm-publish` / `--confirm-purge`), `--holding` rejected, or `--api` used on a `--db`-only command | Fix payload/grounding violations or flags; never fabricate facts or guess confirmation flags |
| `11` | `not_found` | Symbol, sector, event, strategy, dossier, or simulation run not found | Verify ID via `list` / `catalog`; add/sync symbol if appropriate |
| `12` | `quant_gate_blocked` | Quant/business gate block (`409`): D2 Dev risk gate (`dev_min_trl_failed`, `dev_regime_collapse`, `dev_mc_incomplete`, `dev_worst_dd_exceeded`), `--expected-peeks-used` mismatch, `full_unsealed` on unpromoted spec, archiving active record, duplicate watchlist item | Run missing Dev MC/math checks or re-read latest state (`get`/`trials`); **0 OOS peeks** were spent on D2 blocks |
| `13` | `version_conflict` | Optimistic concurrency failure (`If-Match` version mismatch on dossier `put`) | Re-fetch latest dossier version, merge changes, re-verify grounding, retry with fresh `--if-match` |
| `14` | `auth_required` | Missing/invalid `TB_AGENT_TOKEN` (`401`), or `TB_AGENT_TOKEN` / `actor=agent` blocked (`403`) on human-privileged routes under `TB_OOS_PEEK_POLICY=human_only` | **Never bypass.** Hand off OOS unseal / `publish` / `promote` to a human operator holding `TB_HUMAN_TOKEN` |
| `20` | `data_or_sla_error` | Missing/unreadable SQLite DB, remote API unreachable/5xx, or upstream timeout | Check `TRADINGBOARD_DB` / `TRADINGBOARD_API_URL` / server health; retry only if `error.retryable == true` |
| `21` | `ledger_corrupt` | `event_trials` or `strategy_trials` 4-trigger chain tamper or broken dividend integrity | **HALT** all promotion/publish workflows immediately and alert a human operator |
