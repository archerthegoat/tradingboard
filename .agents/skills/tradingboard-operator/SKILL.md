---
name: tradingboard-operator
description: >-
  Authoritative v9.0 AI-Native operator contract for consuming and operating a local
  TradingBoard Core (:4202 behind single-port loopback Caddy :4200, or direct :4200)
  and slimmed DSH v9.0 Active DeepSeek Command Harness Sidecar (:4201) from an external
  trading assistant workspace. Covers single-port loopback Caddy topology (127.0.0.1:4200 ->
  /ai/* :4201 unbuffered SSE + /* :4202 Core), 4-Tab Navigation (`今日决策` /radar,
  `自选与提醒` /portfolio, `市场归因` /market, `量化验证` /quant; /valuation retired &
  redirected to /radar + global Ticker Inspector Drawer), 3 Permission Rings (Ring 0: 13 auto
  read/calc/math/inbox/explain tools incl. `tb_run_math`, `tb_get_research_inbox`, and
  `tb_explain_screen_or_symbol`; Ring 1: 7 1-Click Human Confirm Card tools via
  frontend/src/api/sidecar.ts -> TB_AGENT_TOKEN -> <200ms cache invalidation; Ring 2:
  physically unreachable TB_HUMAN_TOKEN/shell/git/broker/raw-dollar files), dual-token
  auth (`TB_AGENT_TOKEN` vs `TB_HUMAN_TOKEN`), fail-closed `TB_OOS_PEEK_POLICY=human_only`,
  deterministic observation dimensions (Collateral 3-State Machine + cashification
  + gold/silver decoupling, `vol_term` 2-day `contango (<0.95)` hysteresis, `RMP-vs-QE` &
  Fed Pivot 3 triggers / oil-UST flip / `USD/JPY 160`, post-close 4-column confirmation +
  true 3-state breadth + decoupled 12W RRG w/ `weekly_rrg_as_of`/`daily_rrg_as_of` &
  `1D/5D` sector flows, credit `lag_sessions`), Migration #34 (`user_version=34`:
  technical `watchlist_triggers` + `PATCH`/batch, `pinned_portfolio_presets`,
  `sector_playbooks`, `valuation_dossiers` `pending_review`/`rejected`/`delta_summary_json`/`critic_json`,
  `strategy-proto-v1.5` cash-excess MinTRL & pooled `v1.4+v1.5` lineage),
  passive structured push APIs (`PUT /api/watchlist/sync`, `POST/GET /api/news/briefs`,
  `POST /api/news/metrics` Day-0 T+1 PIT `NEWS_*`), read-only `spx-weekly-priors`
  (`tb.spx_weekly_priors/1`), `/api/calendar/macro`, `rotation-pullbacks`,
  `production-signals` (`tb.production_signals/1`), unified 5Y valuation percentiles &
  reverse-DCF distortion guards, Event vs Strategy separation + Multi-Strategy Combiner
  (`GET /api/strategies/combine`), health & ledger integrity checks, mandatory zero-LLM
  `dossier/1` grounding verification (`tb valuation dossier verify-grounding`),
  `tb math`, `tb simulate`, `strategy-proto-v1.5` (v1.4 frozen) & two-stage `qualify`,
  hardened 7x24 Loop (b) orchestration, the 3-role external multi-agent protocol, and
  the 10-code semantic exit-code playbook.
---

# TradingBoard Operator v9.0（Authoritative AI-Native Control Plane & Slimmed DSH v9.0 Sidecar Contract）

This skill defines the authoritative v9.0 contract between any external AI trading
assistant workspace, a local TradingBoard Core instance (`127.0.0.1:4202` behind
single-port loopback Caddy `127.0.0.1:4200`, or direct `127.0.0.1:4200` when Caddy
is not enabled), and the slimmed DSH v9.0 Active DeepSeek Command Harness Sidecar
(`sidecar/` on `127.0.0.1:4201`).

**Strict Open-Source, Single-Port Loopback & Dual-Plane Physical Separation Boundary**:
- **Single-Port Loopback Caddy (`tb-caddy-proxy.service` on `127.0.0.1:4200`)**:
  Zero public ports, `auto_https off`, zero injected auth headers (`X-TB-*` never
  set in `Caddyfile`). Routes `/ai/*` -> `127.0.0.1:4201` with `flush_interval -1`
  (unbuffered SSE) and `/*` -> `127.0.0.1:4202` (Core). Works seamlessly over a
  single Mac `ssh -L 4200` tunnel and Tailscale private HTTPS with zero CORS.
- **Deterministic Quant Core (`127.0.0.1:4202` / direct `:4200`)**: `0 LLM`,
  `0 personal holdings` (zero dollar/account/cost/share/PnL columns), browser-side
  `0 useMutation` / `0 /api/*` writes, and `0 built-in` news/social scrapers.
  Hosts **4-Tab Decision-Funnel Navigation** (default `/` -> Tab 1 `今日决策` `/radar`
  with pure deterministic `WarRoomIntelligencePlate` and zero `/ai/*` fetches on mount,
  Tab 2 `自选与提醒` `/portfolio` with pure deterministic watchlist/triggers/dossiers
  and zero Sidecar dependency, Tab 3 `市场归因` `/market`, Tab 4 `量化验证` `/quant`;
  standalone `/valuation` stays retired and redirected to `/radar` + zero-blur docked
  right rail `[Copilot | 标的检视]`). Exposes passive
  `TB_AGENT_TOKEN`-gated push/auxiliary APIs (`PUT /api/watchlist/sync`,
  `POST/PATCH/DELETE /api/watchlist/triggers*`, `POST /api/news/{briefs,metrics}`,
  `GET/PUT/POST /api/research/playbooks*`, `GET /api/valuation/dossiers/pending`,
  `POST /api/valuation/dossiers/{symbol}/decide`) enforcing strict privacy,
  directive, grounding, and anti-backfill guards (`HTTP 422`).
- **Slimmed DSH v9.0 Active DeepSeek Command Harness (`sidecar/` on `127.0.0.1:4201`)**:
  Standalone FastAPI process (7 routes, 13 Ring-0 tools, 7 Ring-1 tools) holding **ONLY**
  `TB_AGENT_TOKEN` + `DEEPSEEK_API_KEY` (or `DEEPSEEK_KEY_FILE`). Legacy `notifier.py`,
  `holdings_overlay.py`, `research_analyst.py`, `/ai/morning-brief`, `/ai/portfolio/summary`,
  `/ai/research/triggers`, `/ai/research/run-incremental`, and `--with-digest` are retired.
  Hard-ignores/refuses `TB_HUMAN_TOKEN`, `GITHUB_TOKEN`, and direct SQLite writes. Browser
  access to Sidecar mutations is locked to the single T1 client `frontend/src/api/sidecar.ts`
  (enforced by `gate_infra` `frontend/src/readonlyGuard.test.ts`), strictly sending
  CSRF-protected `POST /ai/chat` and `POST /ai/actions/{id}/{confirm,cancel}` under
  **3 Permission Rings**:
  - **Ring 0**: automatic read-only Core BFF fetches & stateless `tb math` /
    Monte Carlo preview (zero DB/ledger writes).
  - **Ring 1**: AI proposal -> **1-Click Human Confirm Card** (`proposal_id` +
    `confirm_nonce` + diff/ledger notice) -> Sidecar executes allowlisted
    `TB_AGENT_TOKEN` Core API -> returns `new_generation` + `invalidate_scopes`
    for `<200ms` React Query cache invalidation.
  - **Ring 2**: physically unreachable — `TB_HUMAN_TOKEN` OOS unseal/publish/promote,
    shell/`git`/source edits, broker order execution, and raw dollar/account files.
- **Zero Personal Leakage**: Contains **zero** personal paths, **zero** private
  dollar holdings, **zero** broker details/balances/credentials, and **zero**
  hardcoded sizing or execution rules (`--holding` / `holding=true` is permanently
  retired and rejected with exit code `10`).
- **Domain Separation**:
  - **Event** = Risk / Bottom-Fishing Warning Pattern (non-execution macro/structural
    guidance shown on `/radar` Layer 1 & `/quant` secondary tab).
  - **Strategy** = Executable Model (`target_exposure/1`) + Multi-Strategy Combiner
    (`GET /api/strategies/combine`, default `equal_weight`, optional `inverse_vol` /
    `erc`; recipes persistable via `pinned_portfolio_presets`) + future Phase 2 ML
    compatibility strictly behind `target_exposure/1`.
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
| `TB_AGENT_TOKEN` | Standard agent write key (`X-TB-Agent-Token`) | Authorized for read, data refresh/sync, watchlist (`PUT /api/watchlist/sync`, triggers `POST/PATCH/DELETE` & batch), `pinned_portfolio_presets`, passive news push (`POST /api/news/{briefs,metrics}`), Sidecar `:4201` Ring 0/1 allowlisted Core API calls, `explore`, `qualify`, `math`, `simulate(dev_only)`, `sector_playbooks` (`PUT`/`decide`), `dossier` (`verify-grounding` / `put` incl. `pending_review` / `decide` / `archive`), `unpublish`, `archive`. **Permanently rejected (`403` / exit `14`) on `promote-check`, `publish`, and `promote`.** |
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
  `volatility`, `sectors`, `holdings`, `rotation-pullbacks`, `spx-weekly-priors`),
  `momentum scan`, `valuation {facts,calc,history}`,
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

### 3.2 Read-Only Market Snapshots, 5 Observation Dimensions & Consolidated BFFs

Consolidated read-only HTTP BFFs for low-latency cockpit and index reads (0-peek OOS-safe, backed by L1 `memo` 512-entry/256 MiB RAM cache + L2 SQLite `screen_snapshots` pre-gzipped persistent cache + `Cache-Control: private, max-age=60, stale-while-revalidate=3600`):
- `GET /api/screens/radar` (`tb.radar/1`): 1-trip Battle Desk snapshot combining deterministic 4-pillar Daily Posture Verdict (`domain/radar_synthesis.py`), v8.0 distilled observation summaries (`domain/macro_dimensions.py`), Risk / Bottom-Fishing Warning Pattern events + 1Y target price series, 48h macro `news_briefs`, strictly `promoted_verified` strategies with `target_exposure/1` signal + combined/pinned preset exposure + 90-day `recent_signal_trace`, watchlist alert counts, pending AI dossier review counts, and backlog counts.
- `GET /api/screens/search-index` (`tb.search_index/1`): Compact (~8–15 KB gz) index of `stocks`, `etfs`, `strategies`, and `events` powering `⌘K` and the global Ticker Inspector Drawer.
- `GET /api/screens/research-inbox`: Read-only summary of Loop (b) daily qualification funnel, Stage-1/Stage-2 survivors, and promote-ready cards for `/radar` & `/quant`.
- `GET /api/screens/spx-weekly-priors` (`tb.spx_weekly_priors/1`, `tb snapshot spx-weekly-priors`): Strictly causal daily-step SPX event-conditioned probability path cone (`horizon_days ∈ [3, 10]`, `scorecard_days ∈ [20, 504]`, `contains_personal_positions: false`, `is_sr_wall: false`), FHS conditional medians, 252D Brier/coverage calibration scorecard, and `history / anchors / scenario_paths / milestones`.
- `GET /api/calendar/macro` (`tb.calendar_macro/1`): Read-only public macro calendar (`FOMC / CPI / PCE / NFP / OpEx`; `days_back ∈ [0, 90]`, `days_ahead ∈ [1, 365]`, optional `as_of`, zero personal params).
- `GET /api/screens/rotation-pullbacks` (`tb.rotation_pullbacks/1`, `tb snapshot rotation-pullbacks`): Read-only strong-sector healthy-pullback scanner (`target_sectors`, `candidates`, `overextended_leaders`, isolated `speculative_watchlist`).
- `GET /api/screens/production-signals` (`tb.production_signals/1`): Read-only `/quant` P1/P2/P3 reference signal deck (`contains_personal_positions: false`; `posture.affects_personal_holdings: false`, `posture.evidence_status: "unvalidated_baseline"`, and exact `next_triggers` ladder prices; the `/quant` UI separately renders the 4-bucket strategy funnel from `/api/strategies`).
- **Schema freshness & lag transparency (v21.1–v21.3)**: `GET /api/screens/sectors` emits decoupled `weekly_rrg_as_of` and `daily_rrg_as_of`; `GET /api/screens/volatility` `credit_liquidity[*]` emits `lag_sessions`; `/portfolio` & `GET /api/screens/quick-fact/{symbol}` unify 5Y valuation percentile (`resolve_aligned_pct_5y`) with reverse-DCF distortion guards (`CapEx` / high-cycle-base).

**v8.0 Five Open-Source Distilled Observation Dimensions (`backend/app/domain/macro_dimensions.py`, 100% public causal signals, zero personal sizing thresholds)**:
1. **Collateral 3-State Machine**: `State 1 Normal Hedge` / `State 2 Centripetal Liquidation` (`DXY↑ + US10Y↑ + EQ↓ + GOLD↓` or `SPY↓` with `Corr(GLD/TLT, SPY) > 0`) / `State 3 Macro Washout`, plus cashification 3 signals and gold/silver decoupling (`GLD 5D% - SLV 5D%`).
2. **`vol_term` 2-Day Consecutive `contango (<0.95)` Hysteresis Gate**: Strict causal `VIX / VIX3M` state machine (`0/2` -> `1/2` -> `2/2` consecutive contango days required to release throttle after backwardation `>1.0`; flat `0.95..1.0` holds throttle).
3. **`RMP-vs-QE` Short/Long Curve Test + Fed Pivot 3 Triggers + Growth Flip + `USD/JPY 160` Watch**: Distinguishes short-end tail liquidity (`US3M` vs `US10Y`) and curve regime (`inverted`/`bull_steepener`/`bear_steepener`/`bull_flattener`/`bear_flattener`), tracks 3 objective Fed Pivot triggers (`Claims > 240k`, `2s10s < 0`, `SPX < prior swing low`), oil-firm/UST-down growth flip, and `USD/JPY 160` carry unwind watch.
4. **Post-Close 4-Column Structure Confirmation + True 3-State Breadth + Decoupled Playable 12W RRG & `1D/5D` Sector Capital Flows**: Objective 4-column confirmation (`QQQ/SPY` leadership, broad ETF daily block/active flow proxy, `XL` breadth, daily/weekly `20EMA`), true 3-state breadth (`structural_narrowing` with `RSP/SPY` + cooldown dedup, `breadth_thrust`, `capitulation_washout`, neutral `short_term_crowded`), and decoupled playable 12-week JdK RRG alongside an independent `1D` vs `5D` sector capital flow panel.
5. **Autonomous Buy-Side Sector/Ticker Research & Incremental Delta Re-Valuation**: Grounded `sector_playbooks` + dual-agent Analyst & isolated Bear-Stress Critic + mandatory zero-LLM `verify-grounding` -> event-driven Delta Re-Valuation persisted as `pending_review` for 1-screen human secondary review (§3.5).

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

### 3.3 Watchlist `plan + portfolio` Sync, Triggers & Passive News Push (`TB_AGENT_TOKEN`)

**Watchlist Lists (`plan + portfolio`, Zero Personal Dollar/Share Columns)**:
- `watchlist.list` supports `index`, `plan`, `portfolio`, and legacy fallback `watch`
  (Valuation strictly scopes to `plan + portfolio` with `portfolio > plan` precedence
  and 1 row per symbol).
- **Bulk TradingView Sync (`PUT /api/watchlist/sync`)**: `X-TB-Agent-Token` required,
  `extra="forbid"` (rejects shares/cost/holdings keys). Payload:
  `{"plan": ["NVDA", ...], "portfolio": ["MSFT", ...], "prune": false}`.
  Bumps `meta.generation` and clears read caches.
- **CLI TradingView Importer**: `tb watchlist sync-tv --plan <file> --portfolio <file> [--prune]`
  (supports `--db` and `--api`; strips `###SECTION` headers and `EXCHANGE:` prefixes
  such as `NASDAQ:NVDA -> NVDA`).
- **Objective Watchlist Triggers (Migration #34, originally added in Migration #28)**:
  - `GET /api/watchlist/triggers` (read-only), `POST /api/watchlist/triggers`,
    `PATCH /api/watchlist/triggers/{trigger_id}` (update `op`, `value`, `note`, `active`),
    `DELETE /api/watchlist/triggers/{trigger_id}`, and transactional
    `POST /api/watchlist/triggers/batch` (up to 30 triggers; `X-TB-Agent-Token` required on writes).
  - Allowed `metric`: fundamental (`price | pe_pct_5y | ev_sales | pb_now | eps_rev_90d | days_to_earnings`)
    and v8.0 technical (`ma200_pct | dd_52w_pct | ret_1d_pct`);
    allowed `op`: `lt | le | gt | ge`; `note` is strictly linted against trade-directive
    and local-path violations (`HTTP 422`).
  - CLI trigger management (v8.0): `tb watchlist triggers list|add|patch|rm`.

**Passive Dual-Lane News & Day-0 T+1 PIT Metrics (`backend/app/screens/news.py`)**:
Core TradingBoard runs **zero built-in news scrapers or alt-data vendors**; external
collectors push structured payloads via `X-TB-Agent-Token` (the legacy
`scripts/sync_private_bridge.py` personal-holdings bridge has been retired):
- **`POST /api/news/briefs`**: Upserts structured catalyst briefs (`{"briefs": [...]}`
  or single object; `extra="forbid"`) by `dedup_hash`
  (`scope`: `macro|sector|ticker`, `pillar`: `trend|vol|credit|rates|cross|null`,
  `catalyst_type`: `macro|policy|earnings|guidance|sector|geopolitics|risk`,
  `sentiment`: `-1|0|1`, `importance`: `1..3`, optional `ttl_days` 1..90). Enforces
  `title <= 200`, `summary <= 600`, strips HTML/control/zero-width chars, requires
  `https://` URLs, hard-rejects directive/holdings/local-path text (`HTTP 422`),
  prunes expired rows, bumps `meta.generation`, and returns
  `{inserted, updated, pruned, generation, dedup_hashes}`.
- **`GET /api/news/briefs`**: `memo`-cached read endpoint (`tb.news.briefs/1`)
  filterable by `scope`, `symbol`, `pillar`, `min_importance=1`, `hours=72`,
  `limit=50`, returning `{schema_version, as_of, count, items}`.
- **`POST /api/news/metrics`**: Appends Day-0 **T+1 PIT `NEWS_*` daily counters**
  (`{"metrics": [...]}` or single object; `extra="forbid"`) into `series_points`
  and returns `{written, series, generation}`. Enforces `NEWS_` prefix and
  hard-rejects historical backfill (`obs_date < today_ny - 3d` returns `HTTP 422`);
  SQLite `BEFORE UPDATE` / `BEFORE DELETE` triggers permanently protect `NEWS_*`
  rows older than 2 days against revision bias.

```bash
tb watchlist list --api http://127.0.0.1:4200 --compact
tb watchlist add NVDA --if-not-exists --sync        # Idempotent add + chains sync-symbols
tb watchlist star NVDA                              # Star (--off to unstar)
tb watchlist remove NVDA --if-exists                # Idempotent remove

# HTTP examples for v7.0 watchlist sync, triggers & passive dual-lane news push
curl -sf -X PUT http://127.0.0.1:4200/api/watchlist/sync \
  -H "X-TB-Agent-Token: $TB_AGENT_TOKEN" -H "Content-Type: application/json" \
  -d '{"plan":["NVDA","AVGO"],"portfolio":["MSFT"],"prune":false}'

curl -sf "http://127.0.0.1:4200/api/news/briefs?scope=macro&hours=72&limit=20"

curl -sf -X POST http://127.0.0.1:4200/api/news/briefs \
  -H "X-TB-Agent-Token: $TB_AGENT_TOKEN" -H "Content-Type: application/json" \
  -d '{"briefs":[{"scope":"macro","pillar":"rates","catalyst_type":"policy","sentiment":0,"importance":2,"title":"FOMC minutes released","summary":"Objective summary without trade directives.","tags":["fomc"],"source_name":"GrokBot","source_url":"https://example.com/brief","published_at":"2026-12-17T12:00:00Z"}]}'

curl -sf -X POST http://127.0.0.1:4200/api/news/metrics \
  -H "X-TB-Agent-Token: $TB_AGENT_TOKEN" -H "Content-Type: application/json" \
  -d '{"metrics":[{"series":"NEWS_MACRO_RISK_COUNT","obs_date":"2026-12-17","value":3.0,"source":"grokbot"}]}'
```

*(Note: TradingView bulk CLI sync uses `tb watchlist sync-tv --plan <plan.txt> --portfolio <portfolio.txt> [--prune] [--api http://127.0.0.1:4200]`.)*

### 3.4 Momentum Pullback Screening (`--db` or `--api` Read-Only)

```bash
tb momentum scan \
  --sector-scope strong_any --strong-xl-top-k 4 --strong-theme-top-k 5 \
  --only-pullback --blackout-days 5 \
  --streak-window 4 --pick-top-pool 30 --pick-count 5 \
  --api http://127.0.0.1:4200 --compact
# Note: historical `--as-of` truncation on `momentum scan` requires `--db` (fails closed on `--api`).
```

### 3.5 Stateless Valuation, Buy-Side Research Playbooks & Mandatory `dossier/1` Grounding Gate (`D4` / v8.0)

**Autonomous Buy-Side Sector Playbooks & Incremental Delta Re-Valuation (`Migration #28`)**:
- **Sector Playbooks (`sector_playbooks`)**:
  - `GET /api/research/playbooks` (read-only), `PUT /api/research/playbooks/{sector_key}`
    (`X-TB-Agent-Token`, persists `primary_multiple`, `secondary_drivers_json`,
    `peer_symbols_json`, `thesis_md`, `three_proofs_json` under `pending_review`/`active`/`archived`),
    and `POST /api/research/playbooks/{sector_key}/decide` (`X-TB-Agent-Token`).
- **Event-Driven Delta Re-Valuation into `pending_review` (Zero Silent Active Overwrite)**:
  - Dual-agent Buy-Side Analyst + zero-context isolated Bear-Stress Critic submits
    incremental drafts to `PUT /api/valuation/dossiers/{symbol}` with
    `submit_as_pending=true` plus optional `delta_summary`, `critic`, and `trigger_reason`.
  - Every `pending_review` submission MUST still pass the exact same zero-LLM
    `verify-grounding` gate (`HTTP 422` on any violation) and NEVER overwrites the
    existing `active` dossier (SQLite partial unique index enforces uniqueness strictly
    `WHERE status = 'active'`).
  - **1-Screen Human Secondary Review**:
    - `GET /api/valuation/dossiers/pending`: lists all `pending_review` dossiers with
      parsed `delta_summary`, `critic`, and active baseline comparison (surfaced on
      `/radar` Pending Review queue and global Ticker Inspector Drawer).
    - `POST /api/valuation/dossiers/{symbol}/decide` (`X-TB-Agent-Token`, body
      `{"version": <int>, "action": "approve"|"reject"|"ignore", "note": "..."}`):
      `approve` atomically supersedes the prior `active` version and promotes this
      `pending_review` version to `active` (stamping `reviewed_at`/`review_note` and
      bumping `meta.generation`); `reject` / `ignore` marks the draft `rejected` while
      leaving `active` untouched.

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

### 6.2 Hard Dev Risk Gate (`D2`) & `strategy-proto-v1.5` (Frozen `v1.4`)

- **`strategy-proto-v1.5` (v22.2 · Migration #34)**: Restores cash-excess
  `min_trl_series = r_b_dev - c_on` strictly for `drawdown` strategies (keeping `v1.4`
  frozen read-only so existing `v1.4` records remain immutable), pools `v1.4 + v1.5`
  into the canonical `strategy:v14:{objective}:{buckets}` family for FDR `m` and
  `n_trials_lineage` (no reset), counts per-family `stage1_perf_rejected`
  `screening_audit` rows into `v1.5` `n_trials_lineage`, and leaves
  `crisis_consistency` (`>= 60%` of covered windows lower Stage-A Ulcer + calm
  CAGR give-up `<= 1.0pp`) 100% untouched. Vectorized `strategy-proto-v1.3`
  acceleration and `v1.0..v1.4` ledger hash continuity remain intact.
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

# --- Multi-Strategy Combiner (v7.0, read-only GET, 2..5 strategies) ---
# weighting: equal_weight (default) | inverse_vol | erc; rebalance: monthly | weekly | daily
curl -sf "http://127.0.0.1:4200/api/strategies/combine?ids=12,15&weighting=equal_weight&rebalance=monthly&cov_window=126"
```

**Multi-Strategy Combiner (`GET /api/strategies/combine`) & Phase 2 ML Contract**:
- Combines `2 <= K <= 5` executable strategies on overlapping trading dates with
  strict causality (`w_t` uses strictly returns `<= t` via rolling Ledoit-Wolf
  shrinkage covariance and applies to `t + 1`).
- Default weighting is **`equal_weight`**; optional **`inverse_vol`** and pure-NumPy
  **`erc`** (Equal Risk Contribution). Returns `combined_equity`, `combined_metrics`,
  `risk_contributions_pct`, `correlation_matrix`, `diversification` (`n_eff`,
  `n_eff_ratio`, `diversification_ratio`), and merged `combined_target_exposure` +
  `combined_symbol_weights`.
- Any future Phase 2 ML/statistical strategy integrates strictly via the identical
  read-only `target_exposure/1` signal contract without coupling ML training/inference
  into Core `:4200`.

**Reporting Rule**: Whenever summarizing any backtest, trial, or simulation,
always report sample size (`n_sessions` / `n_episodes`), exact date span
(`dev_start..dev_end`), Benchmark B / control comparison, tail risk
(`max_drawdown_pct`, `mdd_p95_pct`, `es_95`, `tuw`), overfitting / FDR status,
and explicit invalidation conditions.

---

## 7. Slimmed DSH v9.0 Active Command Harness (`:4201`), Loop (b) & 3-Role Protocol

### 7.1 Slimmed DSH v9.0 Active DeepSeek Command Harness (`127.0.0.1:4201`, via Single-Port Caddy `:4200/ai/*`)

When enabled alongside Core (`127.0.0.1:4202` behind Caddy `:4200`, or direct `:4200`),
the standalone Sidecar (`sidecar/server.py`, `ops/systemd/tb-ai-sidecar.service.tmpl`,
`MemoryMax=512M`, `Nice=5`, `UV_CACHE_DIR=__STATE_DIR__/uv-cache`) exposes **exact 7 routes**
with **13 Ring-0 read/compute tools** and **7 Ring-1 confirmation-card tools** (`HARNESS_VERSION = "9.0"`):

| Endpoint | Ring / Method | Purpose & Contract |
| --- | :---: | --- |
| `GET /ai/health` | Read-only | Returns `{status, tb_reachable, deepseek_configured, fast_model, deep_model, harness_version, active_tools_enabled, tools_enabled, pending_proposals_count, running_job_id, active_jobs}`. |
| `GET /ai/synthesize` | Read-only SSE | Stateless `text/event-stream` grounded synthesis (`?page=radar&symbol=&strategy_id=&mode=fast\|deep&q=`) citing `[tb_data_hash:<12>]` and `<untrusted_news_data>` isolation. |
| `GET /ai/research-inbox` | Read-only | Read-only reader of `TB_RESEARCH_INBOX_DIR` (`?days=7`) returning Loop (b) daily funnel & promote-ready cards. |
| `GET /ai/jobs/{id}` | Read-only | Polls asynchronous background Ring-1 Dev qualification or Monte Carlo save job progress. |
| `POST /ai/chat` | Ring 0/1 SSE (CSRF) | Accepts structured UI context (`<AiWorkspaceContext>` / `<TelemetryPlate>` `chartFocus`), streams Ring-0 tool traces, rich cards, and structured Ring-1 Action Proposals (`proposal_id`, `confirm_nonce`, diff preview, ledger warning). |
| `POST /ai/actions/{id}/confirm` | Ring 1 (CSRF) | Verifies `confirm_nonce`, executes the single human-approved allowlisted Core write via `TB_AGENT_TOKEN`, and returns `{ok, result, new_generation, invalidate_scopes, job_id?}` driving `<200ms` React Query cache invalidation. |
| `POST /ai/actions/{id}/cancel` | Ring 1 (CSRF) | Cancels a pending Ring-1 proposal without touching Core. |

**DSH v9.0 Ring-0 Tools (13 Auto Read/Compute Tools)**:
- Core data & previews: `tb_get_screen`, `tb_get_ticker_facts`, `tb_list_triggers_and_watchlist`, `tb_combine_strategies`, `tb_get_strategy_or_event_detail`, `tb_preview_monte_carlo`, `tb_calc_valuation_scenarios`, `tb_preview_strategy_backtest`, `tb_get_news_and_inbox`, `tb_get_playbooks_and_pending_dossiers`.
- v9.0 superpowers:
  - **`tb_run_math`**: wraps all 8 `/api/math/*` routes (`metrics`, `factors`, `vol`, `cov`, `pca`, `stationarity`, `regime_matrix` [hard-forced `split="dev_only"`], `cross_asset_profile`), emitting a compact `metric_grid` Rich Card (forbids LLM hand-calculation).
  - **`tb_get_research_inbox`**: Loop B candidate summary via `GET /api/screens/research-inbox?days=...` with local `inbox_reader` fallback (`oos_accessed=False`).
  - **`tb_explain_screen_or_symbol`**: 1-call structured excavation for `target_kind="symbol"` or `target_kind="screen"` (for `radar`, includes Top 3 sector leaders/laggards + `vix1d`/`vvix`/`weekly_implied_move_pct`).

**DSH v9.0 Ring-1 Tools (7 Confirmation-Card Tools)**:
`propose_watchlist_trigger`, `propose_watchlist_sync`, `propose_pin_combiner_preset`, `propose_strategy_or_event_explore`, `propose_save_monte_carlo`, `propose_push_catalyst_note`, `propose_decide_pending_dossier`.
*(Retired in DSH v9.0: `propose_run_equity_or_sector_research`, `propose_send_digest_email`, `sidecar/research_analyst.py`, `sidecar/notifier.py`, `sidecar/holdings_overlay.py`, `/ai/morning-brief`, `/ai/portfolio/summary`, `/ai/research/triggers`, `/ai/research/run-incremental`, and `tb-daily-digest`.)*

**3 Permission Rings & Privacy Firewall**:
- **Ring 0 (Auto Read & Stateless Preview)**: Core read-only BFFs (incl. `research-inbox` & `instruments/snapshot`), 5 observation dimensions, all 8 `/api/math/*` routes via `tb_run_math`, and stateless Monte Carlo preview (zero DB writes, zero FDR cost).
- **Ring 1 (1-Click Human Confirm Card)**: Watchlist/trigger CRUD, `pinned_portfolio_presets`, `news_briefs` push, Dev `qualify` / MC `--save`, and pending dossier `/decide` review. Only `frontend/src/api/sidecar.ts` (`T1`, guarded by `gate_infra` `frontend/src/readonlyGuard.test.ts`) may call `POST /ai/*`; Core `/api/*` remains strictly `0 useMutation` / `0 browser writes`.
- **Ring 2 (Physically Unreachable)**: `TB_HUMAN_TOKEN` OOS unseal (`promote-check`) / `publish` / `promote`, shell / `git` / source edits, broker orders, and raw dollar/account files. Sidecar refuses to boot if `TB_HUMAN_TOKEN` or `GITHUB_TOKEN` is detected in environment.

```bash
# Same-origin single-port Caddy (:4200 -> /ai/* :4201 & /* :4202) health & inbox checks
curl -sf http://127.0.0.1:4200/ai/health
curl -sf "http://127.0.0.1:4200/ai/research-inbox?days=7"
curl -sfN "http://127.0.0.1:4200/ai/synthesize?page=radar&mode=fast&q=summarize%20macro%20posture"

# Pending AI delta re-valuation review queue & sector playbooks (Core read-only)
curl -sf http://127.0.0.1:4200/api/valuation/dossiers/pending
curl -sf http://127.0.0.1:4200/api/research/playbooks
```

**Sidecar Privacy & One-Way Bridge Contract**:
- Sidecar holds **ONLY** `TB_AGENT_TOKEN` + `DEEPSEEK_API_KEY`/`DEEPSEEK_KEY_FILE`
  (configurable `DEEPSEEK_API_BASE`, `DEEPSEEK_FAST_MODEL`, `DEEPSEEK_DEEP_MODEL`). It
  hard-ignores `TB_HUMAN_TOKEN`, `GITHUB_TOKEN`, and never writes SQLite or stores
  personal holdings overlays.
- External personal-holdings sync bridges (`scripts/sync_private_bridge.py`,
  `tb-private-bridge`, `TB_PRIVATE_HOLDINGS_FILE`, and `/ai/portfolio/summary`)
  have been permanently retired. Public watchlists (`symbol` + `bucket` only)
  and optional catalyst briefs remain cleanly separated from any private account state.
- Linux deployment uses `scripts/install-sidecar-linux.sh [--with-caddy]`
  (extracts ONLY `TB_AGENT_TOKEN` from Core `.env`, never `TB_HUMAN_TOKEN`/`TB_WRITE_TOKEN`).

### 7.2 External Isolated 7x24 Loop (b) Runner & DeepSeek R&D Agent

For continuous low-DOF rule screening and falsification without FDR explosion or
OOS leakage, run the stdlib orchestrator `ops/research/loop_b_runner.py` with
`ops/research/deepseek_research_agent.py` (`--mode generate` emitting 3–5 bounded
low-DOF `strategy/3` candidates; `--mode critic` running zero-context Role-3
falsification) under hardened systemd units
`ops/systemd/tb-research-loop.{service.tmpl,timer}` (`02:00 CST` off-peak window,
`Nice=15`, `IOSchedulingClass=idle`, `CPUQuota=75%`, `MemoryMax=1536M`) inside an
**external isolated research workspace** holding ONLY `TB_AGENT_TOKEN` +
`DEEPSEEK_KEY_FILE`:

- **Circuit Breaker**: Touch `<state-dir>/PAUSE` to pause cycles safely.
- **Scrubbed Subprocess Environment**: `_scrubbed_agent_env()` passes `DEEPSEEK_KEY_FILE`
  (and base/model env vars) safely while scrubbing `DEEPSEEK_API_KEY`, `TB_HUMAN_TOKEN`,
  and `GITHUB_TOKEN`, and additionally strips `TB_AGENT_TOKEN` (`strip_agent_token=True`)
  from Role-3 critic subprocesses.
- **Canonical Dedup & UTC Daily FDR Budget**: Deduplicates queued candidate JSONs
  in `<state-dir>/queue/` by canonical `spec_hash` in `<state-dir>/state.json`
  and caps Stage-2 ledger writes per UTC day (`--max-daily-trials 5`, emitting
  `DAILY_TRIAL_BUDGET_REACHED` and deferring overflow to the next UTC day).
- **2-Stage Screening Pipeline**:
  1. Optional candidate generator hook (`TB_RESEARCH_GENERATOR_CMD`, e.g.
     `deepseek_research_agent.py --mode generate`) populates `<state-dir>/queue/`.
  2. Stage 1 runs zero-ledger `tb {strategies,events} qualify` across all unseen
     candidates and ranks Stage-1 survivors best-first.
  3. Stage 2 promotes only top survivors (within UTC daily budget) into
     `tb {strategies,events} qualify --commit`.
  4. Optional zero-context Role-3 critic hook (`TB_RESEARCH_CRITIC_CMD`, e.g.
     `deepseek_research_agent.py --mode critic`) runs **ONLY** on
     `promote_ready=true` survivors (with `TB_HUMAN_TOKEN` and `TB_AGENT_TOKEN`
     scrubbed from the critic child process environment).
  5. Writes the **Daily Human OOS Review Inbox** (`<state-dir>/inbox/YYYY-MM-DD.{md,json}`)
     summarizing screened counts, Stage-1 rejections, Stage-2 D2+MC survivors,
     worst-case MC P95 MaxDD vs `max_tolerable_dd_pct`, Role-3 verdict, and exact
     copy-pasteable `TB_HUMAN_TOKEN` commands for human OOS unseal & promotion
     (also readable via `GET /api/screens/research-inbox` and Sidecar `GET /ai/research-inbox`).

**GCP Same-Host Caddy + Zero-Collision Schedule** (see `docs/deployment.md §1`):
`tb-caddy-proxy` (`127.0.0.1:4200` -> `/ai/*` `:4201` + `/*` `:4202`) +
`02:00 CST` Loop (b) (`tb-research-loop`) -> `03:30 / 04:30 CST` Loop (a)
(`tb-agent-pr-worker` under `tb-agent`) -> `07:00 CST` Core Refresh + `screen_snapshots`
`tb warm` -> `08:15 / 13:15 CST` idempotent catchup (`2 GB swap` cushion).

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

### 7.3 Lightweight 3-Role Multi-Agent Operating Protocol (External Assistant Side)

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
