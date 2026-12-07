# Changelog

All notable changes to **TradingBoard** since `v1.0.0` are documented in this file, organized by release series and Slice ID in alignment with [`docs/GOVERNANCE.md`](docs/GOVERNANCE.md).

---

## [Unreleased] — v2.5.x Series (7-Page Workbench, Valuation Studio, Event Lab & Source Hardening)

### Documentation & Repository Hygiene
- **`docs/readme-v2.5`** — Refreshed `README.md` to v2.5.5 with 7-page workbench overview (Valuation Studio `/valuation` and Event Lab `/events` live), native Mermaid architecture diagram, Zero-FMP free data source & ToS matrix, desensitized 1440×900 screenshots under `docs/assets/`, fresh-clone verified Quickstart, `Not investment advice` disclaimer, and this `CHANGELOG.md`.

### Post-v2.5-5 Data Reliability, CI & Security Hardening
- **`fix/tb-cnbc-t0-yields-wti-and-cboe-vix3m`** (`274f570`) — Cut over WTI and US Treasury yields (`US3M/US2Y/US10Y/US30Y`) under `--source massive` to CNBC Harmony T+0 with 7-day seam checks and pre-cutover FRED fallback, and preferred official `CBOE_VIX3M` over FRED `VXVCLS` for `VIX/VIX3M` in market regime & events.
- **`fix/tb-data-refresh-sources-and-quarantine`** (`c192b5e`) — Fixed incremental queue false quarantines on cross-source cutovers, scoped freshness tracking to the active universe, added official CBOE `RUT` CSV and CNBC Harmony `MOVE`/`COPPER` sources with fail-closed 7-day seam checks, and added morning breadth alignment lookback (up to 5 sessions) when Massive EOD has not yet unlocked.
- **`fix/tb-ci-yaml-and-bot-guard-fail-closed`** (`1888b14`) — Made `bot-path-guard` CI strictly fail-closed with explicit numeric human-owner allowlist, added `make check-workflows` YAML syntax/duplicate-key validator + tests, and documented Mode B remote-agent identity isolation (`docs/GOVERNANCE.md §5.5`).
- **`fix/ci-dossier-synthetic-path`** (`3c78562`) — Constructed synthetic path fixtures at runtime in dossier privacy tests to satisfy CI hardcoded-home-path hygiene checks.
- **`feat/tb-pr-worker-t1-guards`** (`a723a0d`) — Hardened T1 domain tiering in `tier-map.yaml`, introduced `scripts/check_bot_pr_guard.py`, and added downstream contract regression tests.
- **`docs/v2-5-sync-registry`** (`e063b50`) — Synced `docs/GOVERNANCE.md` PR registry and `docs/modules/events.md` with `/events` Web UI delivery.

### v2.5 Core Slices (`v2.5-1` – `v2.5-5`)
- **`v2.5-5` · Event Lab UI** (`feat/v2-5-5-event-lab-ui`, `0f6441e`) — Added the 7th workbench screen `/events` (hotkey `7`, 3rd nav group `规则实验`): declarative macro/channel/sector rule form with locked 63-day hard-gate floor and anti-order-word validation, backtest scorecard emphasizing independent episodes and overfitting warnings, one-click publish/unpublish, and deep links from Overview event cards.
- **`v2.5-4` · Valuation Studio UI** (`feat/v2-5-4-valuation-studio-ui`, `d2be6ec`) — Upgraded `/valuation` with live Bear–Price–Bull target range track, 4-tab inspector (`研究档案` / `事实` / `同业对标` / `情景草稿`), re-rating & invalidation trigger ledger, inline stock-only watchlist add/remove with archive preservation, and direct links from Momentum inspector.
- **`v2.5-3b` · Stock-Only Watchlist & On-Demand Symbol Refresh** (`feat/v2-5-3b-watchlist-symbol-refresh`, `fbb61f5`) — Enforced stock-only `409` gate on `POST /api/watchlist` and added `POST /api/data/refresh/symbols` (1–5 symbols, selectable `bars`/`edgar`/`calendar` scopes, Massive `/v3/reference/tickers/{sym}` equity check with Yahoo fallback and safe 0-bar auto-rollback for non-stocks/404s).
- **`v2.5-3a` · Valuation Dossier Core (`dossier/1`)** (`feat/v2-5-3a-valuation-dossier-core`, `0d4bf25`) — Added Migration #17 (`valuation_dossiers`), pure zero-I/O `domain/dossier.py` (`v1.0`), `extra="forbid"` + position/order-word/path privacy blacklist (`422`), live target/trigger/freshness recomputation, `GET/PUT/DELETE/validate` HTTP API (`If-Match` optimistic locking + optional `TB_WRITE_TOKEN`), and read-only `tb valuation dossier {list|get|history|validate}` CLI.
- **`v2.5-2` · Grouped Capsule Navigation & Momentum Hierarchy** (`feat/v2-5-2-nav-momentum-hierarchy`, `08b9401`) — Introduced grouped capsule top navigation (`1–6` hotkeys + container-query short labels), Momentum sticky toolbar, 7-column compact / 15-column grouped expert toggle (`?view=expert`), and ≥1440px docked 5-section inspector.
- **`v2.5-1` · Interactive Latency & Warm Cache** (`perf/v2-5-1-latency-cache`, `e75234e`) — Enabled `uvicorn --timeout-keep-alive 75`, `immutable` caching for `/assets/*`, idle/hover route chunk & query prefetching, zero-dependency `localStorage` warm snapshot (`tb:warm-cache:v1` with single `generation` check), slimmed `/api/status`, and `GET /api/status/stale`.

---

## v2.4.x Series (Zero-FMP Free Data Pipeline, Ultra-Fast Read Path & Workbench UX)

- **`v2.4-massive` · Free Massive + FRED Macro + Synthetic ICE DXY** (`feat/v2-4-massive-source`, `3f29d96`) — Integrated free Massive (`grouped/stocks` & `grouped/fx`) as automatic cloud-first source when `MASSIVE_API_KEY` is configured, routed `US3M/US10Y/US30Y/WTI` to official FRED CSV, added pure-domain 6-currency ICE DXY formula, and scheduled the `13:15` post-midnight EOD catchup timer.
- **`v2.4-hotfix` · Live Source Hotfix** (`fix/v2-4-live-hotfix`, `032cacc`) — Enforced Longbridge `--adjust none`, tightened weekly sweep alignment, and added honest unavailable notices for issuers without direct free holdings files.
- **`v2.4.2b` · Zero-FMP Fundamentals, Calendar & ETF Holdings** (`feat/v2-4-2b-edgar-calendar-holdings`, `4da803f`) — Added Migration #16 (`financial_facts`, `edgar_submissions`, `estimate_snapshots.source`, `earnings_calendar` session/status/source), pure `domain/edgar_facts.py` (concept fallback chain, YTD differencing, `Q4 = FY - 9M`, `filed <= as_of` point-in-time restatements, TTM ±1% reconciliation), SEC EDGAR adapter (`SEC_USER_AGENT` gated, ≤8 req/s), Nasdaq 21-day earnings calendar, pure-stdlib SSGA `.xlsx` holdings, strictly isolated opt-in `TB_ENABLE_YAHOO_ESTIMATES=1`, and Saturday `10:00` weekly timer.
- **`v2.4.3b` · Page Freshness Ledger & Visual Polish** (`feat/v2-4-3b-pages-freshness`, `fe91fd9`) — Added Tier-2 freshness ledger + `useStale`, `SyncedLineCharts` primitive, 3-line VIX term curve, URL-synced Momentum filters + inspector drawer, and Valuation compare/inspect split with official vs. unofficial badges.
- **`v2.4.2a` · Zero-FMP Daily Bars, Macro & Freshness SLA** (`feat/v2-4-2a-yahoo-bars-macro`, `f4a872e`) — Cut over default daily/macro refresh off FMP to native `httpx` Yahoo v8 (1.5 req/s jitter + 429/999 circuit breaker), split self-healing & cross-source seam quarantine, Longbridge 30-day 120-symbol unadjusted budget, Migration #15 (`dataset_freshness`, `longbridge_symbol_budget`), NYSE holiday calendar SLA exit codes, `--catchup`, and `08:15` catchup timer.
- **`v2.4.3a` · Global Shell, Command Palette & Sector Dock** (`feat/v2-4-3a-shell-sectors-market`, `c3b595e`) — Delivered 44px shell with freshness indicator + popover, `⌘K` Command Palette, `?` Shortcut Sheet, capture-phase hotkeys & Esc stack, lazy routes, 58/42 docked sector inspector with bidirectional RRG hover, and compact Overview strip + 16-row table.
- **`v2.4.1` · Ultra-Fast Read Path & Memo v2 Cache** (`perf/v2-4-1-read-path-cache`, `619554d`) — Added Migration #14 (`meta.generation`), `ReadConn` (`PRAGMA query_only = ON`, 128 MiB cache, 512 MiB mmap), Memo v2 pre-serialized cache (singleflight, LRU, `ETag`/`304`, `GZip`), removed write-on-read from `GET /api/screens/sectors`, added `GET /api/status` and `tb warm`.
- **`v2.4.0` · Interactive Design Preview** (`docs/v2-4-0-design-preview`, `8c4edfe`) — Added 3-theme interactive workbench preview (`docs/design/v2.4-preview.html`).

---

## v2.3.x Series (6-Page Research System, Momentum v4, Stateless Valuation, Event Backtest & Mechanical Gates)

- **`verify-v2.3-sync`** (`chore/verify-skill-v2-3-sync`, `8d14df7`) — Synced `verify-tradingboard` verification skill to the 6-page layout and endpoints.
- **`V2-99` · Retire Frozen 1.0 Legacy Routes** (`chore/v2-99-retire-legacy-routes`, `5e06cfa`) — Retired remaining unrouted 1.0 backend modules (`plan`, `decisions`, `news`, `backtest`, `analysis`, `chart`, `tiers`, `risk_book`, `structure`), removed legacy `cash_floor` from `/api/screens/market`, and synced OpenAPI contracts.
- **`TB-P4` · Declarative Event Backtest Engine** (`feat/tb-p4-event-backtest`, `8239a80`) — Delivered `docs/modules/events.md`, pure `domain/events.py` (`v1.0`, 6 point-in-time primitives + anti-lookahead tests), Migration #13 (`events`), `/api/events` CRUD/backtest/publish (`409` on failed 63d hard gate), `tb event-backtest --spec`, read-only `tb legacy check` (`mode=ro`), and Overview live event prompts.
- **`TB-P3b` · Stateless Valuation Studio UI** (`feat/tb-p3b-valuation-studio-ui`, `9e1add7`) — Delivered page 6 Valuation Studio with cross-symbol comparison, 4 business-model lenses, Peak Low-PE Trap highlighting, 4Q quality check, and stateless scenario calculator.
- **`TB-P3a` · Stateless Valuation Engine (`v2.0`)** (`feat/tb-p3a-stateless-valuation-engine`, `5403c30`) — Stripped 1.0 personal strategy fields (`play`/`ladder`/`decision`/`BANDS`), added Migration #12 (`estimate_snapshots`), pure `domain/valuation.py` (`v2.0`) with generic FX ADR conversion, and `tb valuation facts` / `tb valuation calc` CLIs.
- **`TB-P2.7` · Linux `systemd` Deployment & Guarded Deploy** (`feat/tb-p2-7-linux-systemd-deploy`, `76f4277`) — Added Ubuntu 24.04 `systemd` service/timer templates, 3-layer guarded `scripts/deploy-linux.sh`, `Makefile` `systemd-*`/`deploy` targets, and `docs/deployment.md`.
- **`TB-P2.6` · Momentum Alignment Guard & Launchd Chaining** (`fix/tb-p2-6-momentum-alignment-and-launchd`, `8d3d07b`) — Added 80% universe alignment lookback protection (`resolve_aligned_as_of`) and chained `make refresh-spx` in macOS `launchd` jobs.
- **`TB-P2.5` · Momentum Quality v4** (`feat/tb-p2-5-momentum-v4-swing-quality`, `491a9df`) — Upgraded Momentum engine to `v4`: 63/126/252 log-OLS slope × $R^2$ ÷ $\sqrt{\text{downside vol}}$, 1%/99% winsorize + second-pass Z standardization, 253-bar eligibility, and Stage-2 trend state (`close > ema20 > ema50`, `close > ma200`, rising `ema50`).
- **`TB-P2` · 6-Page Frontend Split** (`feat/tb-p2-six-page-split`, `a9cd7f8`) — Split the monolithic market screen into dedicated `/overview`, `/breadth`, `/volatility`, `/sectors`, `/momentum`, and `/valuation` views, decoupling legacy `cash_floor` UI.
- **`TB-P1` · Official CBOE IV, CFTC COT, SP500 Breadth & ETF Holdings CLI** (`eadf612`, `74b94c3`, `40cd659`) — Added official CBOE IV curve (`VIX9D/VIX/VIX3M/VIX6M/VXN/SKEW` + honest GEX slot), Longbridge core index ETF block/active flow proxy, SP500 internal breadth with ≥95% coverage gate & survivorship-bias disclosure, `tb snapshot breadth/volatility/holdings`, and official CFTC COT Open Data API.
- **`TB-P0.5` · SPX 500-Symbol Rate-Limit & Breaker Fix** (`fix/v2-02-spx-refresh-rate-limit`, `295adbd`) — Added token-bucket throttling, incremental `OVERLAP_DAYS`, batched backfill limits, and serial Longbridge circuit breaker.
- **`TB-P0b` · Verification Skill & Mechanical `make land` Gate** (`feat/tb-p0-verify-and-land-gate`, `1780700`) — Installed `.agents/skills/verify-tradingboard/`, `tier-map.yaml`, offline `make verify-smoke`, and mechanical `scripts/land.py` (`--no-ff`, `land/pre-*` tags, heterogeneous blind audit verification, anti-self-grading T1 escalation, post-land auto-revert & freeze lock).
- **`TB-P0a` · Daily Refresh Slimming & Scale-Break Guard** (`feat/tb2-slice-a-refresh-slim`, `7abc334`) — Enforced `LONGBRIDGE_REGION=global`, HTTP 200 empty-bar fallback, >8% cross-source overlap `_scale_break` guard, and graceful quota degradation.
- **`docs/v2-3-roadmap-align`** (`b49cac0`) — Aligned `PRD.md`, `GOVERNANCE.md`, `architecture-v2-roadmap.md`, `conventions.md`, and PR template to the v2.3 open-source architecture.

---

## v2.0.x Series (Open-Source Reset, Standard `tb` CLI & SPMO Momentum)

- **`V2-03h`** (`feat/v2-03h-momentum-v3-60-126-250-top20`, `28688c0`) — Momentum `v3` medium-term weights (`60d 40% / 126d 35% / 250d-ex-21d 25%`) focusing on Top 20.
- **`V2-03g`** (`feat/v2-03g-momentum-v2-1-ranks-streak-picks`, `4e9e040`) — Point-in-time $O(1)$ 1d/5d rank delta, Top-20 streak/new-entry badges, sector rank, search/sort, and top-10 featured pullback picks.
- **`V2-03f`** (`fix/v2-03f-flows-backoff-and-spx-catchup`, `5c8ae7e`) — Reduced Longbridge flow concurrency with exponential backoff and same-day skip.
- **`V2-03e`** (`feat/v2-03e-momentum-gics-xl-only`, `80272d3`) — Added complete static GICS 11-sector mapping (`spx_sectors.json`, 510/510 coverage).
- **`V2-03d`** (`chore/v2-03d-ci-docs-polish`, `2b7be65`) — Upgraded GitHub Actions CI/CD, privacy hygiene checks, Tag Release workflow, and Dependabot.
- **`V2-03c`** (`feat/v2-03c-spx-longbridge-refresh`, `1ea339d`) — Fixed hyphenated US tickers (`BRK-B`/`BF-B`) and added incremental `make refresh-spx`.
- **`V2-03b`** (`feat/v2-03b-momentum-v2-spmo`, `03aaf59`) — Upgraded momentum ranking to SPMO risk-adjusted cross-sectional Z-score (`v2`).
- **`V2-02` & `V2-03`** (`e8e6188`, `4bde526`) — Built pure-domain momentum pullback scanner (`domain/momentum.py`), `tb momentum scan`, `GET /api/screens/momentum`, and `/momentum` page.
- **`V2-01`** (`5793647`) — Created `backend/app/cli/` (`tb` entrypoint) with standard JSON/Markdown envelopes for `tb snapshot market` and `tb snapshot sectors`.
- **`V2-00a` – `V2-00d`** (`66bf6f6`, `7c933bb`, `eab12dd`, `a45245b`) — Restored pivot structure signal detection, added Longbridge daily fallback, established 2.0 PRD/Governance/Operator Skill, untracked local Cursor configs, and parameterized `import_legacy.py` paths.

---

## Post-v1.0.0 Foundations & v1.0.0 Baseline (2026-11-09 – 2026-11-21)

- **2026-11-11 – 2026-11-21** (`e5587e8` .. `db7b30e`) — Added index-driver breadth breakdown, equal-weight tech/AI baskets (`MEM` DRAM, `OPTX` Optics, `SERV` Servers, `AIDC` NeoCloud) with linked late-listing history and constituent large-order flow aggregation, Longbridge quota fallback, zero bare-`if` style gate (`BARE_IF_LIMIT = 0`), and initial event-backtest research notes.
- **`v1.0.0`** (`64a728d`, 2026-11-09) — Initial daily US equity decision board release (SQLite + FastAPI + React + RRG + market regime + launchd daily refresh).
