---
name: tradingboard-operator
description: >-
  Authoritative v5 control-plane contract for operating a local TradingBoard instance
  from an external workspace: dual-token isolation (TB_AGENT_TOKEN/TB_HUMAN_TOKEN),
  dossier verify-grounding, tb math/simulate Dev risk gates, and exit-code playbook.
---

# TradingBoard Operator v5 (Control-Plane Contract)

Authoritative v5 contract for consuming a local `tradingboard` instance from an external workspace.
See [references/operator-reference.md](references/operator-reference.md) for the full environment matrix, `dossier/1` grounding rules, starter templates (`examples/strategies/`), 3-role protocol details, and 10-code semantic exit-code playbook.

## 1. Hard Boundaries & Dual-Token Isolation (`D1`)

- **Open-source & read-only separation**: Zero personal paths, broker credentials, or account sizing rules belong in `tradingboard` (`--holding` / `holding=true` exits `10`). Never edit `TRADINGBOARD_DIR` source files from a consumer session.
- **Dual-token physical isolation**:
  - `TB_AGENT_TOKEN` (`X-TB-Agent-Token`): authorized for read, data refresh/sync, watchlist, `explore`, `math`, `simulate(dev_only)`, `dossier` (`verify-grounding`/`put`/`archive`), `unpublish`, `archive`. Permanently rejected (`403` / exit `14`) on `promote-check`, `publish`, and `promote`.
  - `TB_HUMAN_TOKEN` (`X-TB-Human-Token`): exclusive human-privileged key required for OOS unseal (`events promote-check`, `strategies promote-check`), `publish`, and `promote`. Must never equal `TB_AGENT_TOKEN`.
  - `TB_OOS_PEEK_POLICY=human_only` (fail-closed default; applies to both `--api` and `--db`; never trusts bare `--actor human`) and `TB_ACTOR=agent` (default).
- **Transport**: Dual-transport (`--db` & `--api`): `data *`, `ledger verify`, `math *`, `simulate *`, `watchlist *`, `market sector`, `valuation history`, `valuation dossier {verify-grounding,put,archive}`, `events *`, `strategies *`. Direct `--db` only: `snapshot *`, `momentum scan`, `valuation {facts,calc}`, `valuation dossier {list,get,history,validate}`, `legacy check` (passing `--api` exits `10`).
- **Errors & envelopes**: v4/v5 emits Envelope `1.1` on stdout (`ok`, `as_of`, `data`, `warnings`); failures write empty stdout + `tb.error/1` JSON on stderr (except `verify-grounding` exit `10` with structured report on stdout). Never zero-fill `null` or carry forward stale numbers.

## 2. Preflight, Data Sync, Snapshots, Watchlist & Momentum

```bash
# Preflight health, integrity & schema self-discovery (exit 21 => HALT immediately)
tb data status --compact
tb data status --api http://127.0.0.1:4200 --compact
tb data stale --compact
tb data stale --group bars --compact
tb ledger verify --compact
tb schema list --compact
tb schema "math cross-asset"
tb schema "simulate run"
tb schema "strategies promote-check"

# Data sync & quarantine self-heal (TB_AGENT_TOKEN; supports --dry-run, --db, --api)
tb data refresh --dry-run
tb data catchup --source auto
tb data unquarantine --all --heal --dry-run
tb data sync-symbols NVDA AVGO --scopes bars,edgar
tb data sync-spx --max-symbols 50
tb data sync-weekly
tb data sync-fundamentals --symbols NVDA --source edgar
tb data sync-dividends --symbols SPY,QQQ,TLT,IEF
tb data sync-flows --workers 2

# Read-only market snapshots (--db) & sector drill-down (--db or --api)
tb snapshot market --compact
tb snapshot breadth --compact
tb snapshot sectors --compact
tb snapshot volatility --compact
tb snapshot holdings --etf SPY,XLK --compact
tb market sector XLK --period day --api http://127.0.0.1:4200 --compact

# Watchlist (TB_AGENT_TOKEN) & momentum pullback scan (--db)
tb watchlist list --api http://127.0.0.1:4200 --compact
tb watchlist add NVDA --if-not-exists --sync
tb watchlist star NVDA
tb watchlist remove NVDA --if-exists
tb momentum scan --sector-scope strong_any --strong-xl-top-k 4 --strong-theme-top-k 5 --only-pullback --blackout-days 5 --streak-window 4 --pick-top-pool 30 --pick-count 5 --compact
```

## 3. Stateless Valuation & Mandatory `dossier/1` Grounding (`D4`)

Every `dossier/1` draft MUST pass zero-LLM `tb valuation dossier verify-grounding` before `put` (server enforces identical HTTP `422` gate: PIT `as_of <= research_as_of`, non-empty evidence per pillar, no fabricated `null -> 0`, `LiveFactsSnapshot` tolerance & `tb_data_hash`; full rules in [operator-reference.md](references/operator-reference.md#2-dossier1-grounding-gate-rules-d4)).

```bash
tb valuation facts --symbols NVDA,AVGO --compact
tb valuation history NVDA --api http://127.0.0.1:4200 --compact
tb valuation calc --spec scenario.json
tb valuation dossier list --compact
tb valuation dossier get NVDA --compact
tb valuation dossier history NVDA --compact
tb valuation dossier validate --file nvda_dossier.json --compact
tb valuation dossier verify-grounding --file nvda_dossier.json --compact
tb valuation dossier verify-grounding --file nvda_dossier.json --api http://127.0.0.1:4200 --compact
tb valuation dossier verify-grounding --file nvda_dossier.json --format md
tb valuation dossier put NVDA --file nvda_dossier.json --dry-run
tb valuation dossier put NVDA --file nvda_dossier.json --if-match 1 --api http://127.0.0.1:4200
tb valuation dossier archive NVDA
tb valuation dossier archive NVDA --purge --confirm-purge
```

## 4. Quantitative Math (`tb math`) & Non-Gaussian Monte Carlo (`tb simulate`)

All `tb math` & `tb simulate` calls are strictly causal and restrict non-promoted specs to Dev (`--split dev_only`; `full_unsealed` returns `409` / exit `12`). See [operator-reference.md](references/operator-reference.md#3-monte-carlo-engines--starter-pack-d3) for engine specs and `examples/strategies/` starter templates.

```bash
# Quantitative math diagnostics (--db or --api; supports --spec payload.json)
tb math cross-asset --window 252 --api http://127.0.0.1:4200 --compact
tb math metrics --symbol SPY --window 504 --sr-benchmark 0.0 --compact
tb math metrics --strategy 12 --compact
tb math factors --symbol QQQ --factors SPY,TLT,GLD --window 252 --compact
tb math vol --symbol SPY --lam 0.94 --dist student_t --tail-points 63 --compact
tb math cov --symbols SPY,QQQ,TLT,GLD,IWM --window 252 --compact
tb math pca --symbols SPY,QQQ,TLT,GLD,IWM --window 252 --compact
tb math stationarity --symbol SPY --use-returns --compact
tb math regime-matrix --strategy 12 --basis vix_hybrid --include-cross-asset --compact

# Deterministic MC (3 required Dev runs for D2 promote-check + GARCH-FHS + compare)
tb simulate run --strategy 12 --method block_bootstrap --n-paths 2000 --horizon 252 --save --compact
tb simulate run --strategy 12 --method timing_jitter --n-paths 2000 --horizon 252 --save --compact
tb simulate run --strategy 12 --method regime_stress --scenario crisis_2x_overweight --n-paths 2000 --horizon 252 --save --compact
tb simulate run --strategy 12 --method garch_fhs --innovations student_t --student-t-df 4.0 --save --compact
tb simulate list --strategy 12 --limit 20 --api http://127.0.0.1:4200 --compact
tb simulate get 101 --compact
tb simulate compare 101 102 --compact
```

## 5. Events & Strategies Pipeline + Hard Dev Risk Gate (`D2`)

Before `strategies promote-check` unseals OOS (`409` / exit `12` spends **0 OOS peeks**), the spec must pass: (1) `MinTRL`, (2) 4-regime `regime_stability`, (3) all 3 persisted `dev_only` MC runs (`block_bootstrap`, `timing_jitter`, `regime_stress` with `crisis_2x_overweight`), and (4) P95 MaxDD `<= risk_limits.max_tolerable_dd_pct` (default `0.25`). Start from low-DOF templates in `examples/strategies/`.

```bash
# Events pipeline (TB_AGENT_TOKEN for Dev; TB_HUMAN_TOKEN for promote-check/publish)
tb events catalog --api http://127.0.0.1:4200 --compact
tb events create --spec event_spec.json --compact
tb events backtest 7 --compact
tb events explore --family macro_credit_v1 --event 7 --compact
tb events trials --family macro_credit_v1 --compact
tb math regime-matrix --event 7 --compact
tb simulate run --event 7 --method block_bootstrap --save --compact
tb events promote-check --family macro_credit_v1 --event 7 --confirm-oos-peek --expected-peeks-used 0 --api http://127.0.0.1:4200 --compact
tb events publish 7 --confirm-publish --api http://127.0.0.1:4200 --compact
tb events radar --compact
tb events timeline 7 --compact
tb events unpublish 7 --compact
tb events archive 7 --compact

# Strategies pipeline (TB_AGENT_TOKEN for Dev; TB_HUMAN_TOKEN for promote-check/promote)
tb strategies create --key faber_spy_sma200 --spec examples/strategies/01_faber_spy_sma200_defense.json --compact
tb strategies backtest --spec 12 --compact
tb strategies explore --strategy 12 --compact
tb strategies trials --family faber_spy_sma200 --compact
tb strategies tearsheet 12 --api http://127.0.0.1:4200 --compact
tb strategies compare 12,15 --compact
tb strategies promote-check --strategy 12 --confirm-oos-peek --expected-peeks-used 0 --api http://127.0.0.1:4200 --compact
tb strategies promote 12 --confirm-publish --api http://127.0.0.1:4200 --compact
tb strategies signal --strategy 12 --api http://127.0.0.1:4200 --compact
tb strategies unpublish 12 --compact
tb strategies archive 12 --compact
```

Always report sample size (`n_sessions`/`n_episodes`), exact date span, benchmark comparison, tail risk (`max_drawdown_pct`, `mdd_p95_pct`, `es_95`, `tuw`), FDR status, and invalidation conditions.

## 6. Lightweight 3-Role External Operating Protocol & Exit Codes

External workspaces organize research around 3 strictly separated roles (full stress questions, anti-cognitive-surrender order, and exit-code recovery table in [references/operator-reference.md](references/operator-reference.md#4-3-role-operating-protocol--human-review-order)):
- **Role 1 (Read-Only Fact Collector)**: Runs `tb data status` + `tb ledger verify` + read-only snapshots/math/facts/signal; passes `as_of`/`tb_data_hash`/`warnings` verbatim and applies Bridgewater 3-way triage.
- **Role 2 (Benchmark Researcher, `TB_AGENT_TOKEN`)**: Evaluates `examples/strategies/` low-DOF rules on Dev (`explore` + `math` + 3 MC runs) or drafts `dossier/1` passing `verify-grounding`.
- **Role 3 (Independent Counter-Thesis Debater, Fresh Read-Only Session)**: Challenges failure regimes, crisis tail pain (2008/2020/2022 + 2× stress), pseudo-diversification ($N_{\text{eff}}$), and observable kill-switches before human `TB_HUMAN_TOKEN` promotion.
- **Exit codes**: `0` ok · `1` internal · `2` usage · `10` validation/grounding · `11` not found · `12` quant gate blocked (0 OOS peeks spent) · `13` version conflict · `14` auth/human-only required · `20` data/SLA error · `21` ledger corrupt (**HALT**).
