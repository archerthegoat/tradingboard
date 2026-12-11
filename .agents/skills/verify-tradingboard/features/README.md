# TradingBoard verification map

This directory is the maintained source for verifying the user-facing behavior of TradingBoard v3.3 (3 core workbenches preserving light Geist aesthetics, legacy & retired route redirects, headless quality screener API/CLI engine, Events Hub + Strategy Verification Engine `/events?view=strategies`, `target_exposure/1` read-only signal contract, and 18 read-only `tb` CLI commands). Read this index before driving the app, then follow the matching feature file as the recipe.

## Baseline preconditions

- Launch an isolated TradingBoard instance on a non-`4200` port (for example `http://127.0.0.1:4211` or `--port 0`) via `.agents/skills/verify-tradingboard/scripts/control-tb launch --run-id <id> --port 0 --evidence-dir /tmp/tb-verify-evidence-<id>`.
- Keep `TRADINGBOARD_DB` pointed at `/tmp/tb-verify-<id>/verify.sqlite` (seeded automatically with 100% synthetic data: 280 trading days of index/macro/ETF/equity bars, 2,000 trading days of `SPY` bars + contiguous quarterly `dividends`/`dividend_coverage` + `US3M` `series_points` + 1 pre-seeded `strategy/1` total-return strategy `synth_spy_sma50_tr`, FRED series incl. `SOFR` and `NFCI`, 6 CBOE IV curve series, weekly CFTC COT positioning, sector & core-index ETF flows, ETF holdings, earnings dates, and 550 trading days + 20 quarters of fundamentals for `STOCK_GROWTH` and `STOCK_CYCLE`).
- Never target `http://127.0.0.1:4200` or `data/tradingboard.sqlite`.
- Run `.agents/skills/verify-tradingboard/scripts/control-tb doctor --run-id <id>` and require `"healthy": true`, `"port_isolated": true`, `"db_isolated": true`, `/api/events/trials` `"chain_valid": true`, `/api/strategies` + `/api/strategies/trials` `"chain_valid": true`, `/api/strategies/1/signal` `"complete": true`, and confirm printed `launched_git_head` matches `current_git_head`.
- Never drive an instance that was not started by this verification run.

## Driving conventions

- Start every recipe from the baseline isolated instance unless its preconditions say otherwise.
- Prefer ARIA landmarks, roles, and accessible names over CSS selectors or DOM positions.
- Run HTTP (`GET`/`POST`/`PUT`/`PATCH`/`DELETE`) and `tb` CLI actions through `.agents/skills/verify-tradingboard/scripts/control-tb`.
- Run interactive browser UI actions through the Antigravity `browser` subagent (`Model: "flash"`) against the isolated `http://127.0.0.1:<port>` URL.
- Always run `control-tb cleanup --run-id <id>` after each run (including failed runs); never remove `--evidence-dir` during cleanup.

## Proof and skip reporting

- Capture both the user action and the resulting state, not only the initial load.
- UI proof records zero console/page errors, visible ARIA landmark text, and a screenshot of the isolated URL.
- CLI proof records the exact command, exit code, stdout, stderr, and unchanged disposable DB SHA256.
- HTTP proof records method, URL, HTTP status, and saved JSON payload.
- Report an unreachable path with the attempted command and unmet precondition; never mark a skipped entry point as verified via another path.

## Feature entry contract

Each feature file starts with an H1 title and one paragraph describing user-visible behavior, followed by exactly four H2 sections in this order:

1. `Sub-features` lists short IDs with one line per behavior.
2. `How to get to it (user POV)` lists every user entry point.
3. `Driving it with control-tb` starts with `Preconditions:` and pairs each user action with an exact command or browser interaction and observable result.
4. `Gotchas` lists traps that can invalidate a verification run.

## Features

- [Market workbench (`市场`)](./market-dashboard.md) covers Workbench 1 (`/market`, hotkey `1`, plus `/` and `/overview` redirects), the unified `市场工作台视角` sub-tab bar (`概览与轮动` / `广度结构` / `波动与流动性` / `板块与聪明钱`), 3-line pure-fact Hero + independent-episode excess reference, 4-dimension Regime lights + SPY/QQQ 200DMA trend baseline, Funding plumbing bar, macro event prompts, XL/Tech sector strip (`标准 11` / `科技细分`), `GET /api/screens/market`, and `tb snapshot market`.
- [Breadth & market structure (`市场 · 广度结构`)](./breadth-structure.md) covers `/market?tab=breadth` (legacy `/breadth` redirect), S&P 500 internal breadth ≥95% coverage gate, survivor-bias region, size/equal-weight divergence, offense/defense ratios, `GET /api/screens/breadth`, and `tb snapshot breadth`.
- [Volatility & credit liquidity (`市场 · 波动与流动性`)](./volatility-credit.md) covers `/market?tab=volatility` (legacy `/volatility` redirect preserving `#plumbing`), Funding/Credit/Leverage plumbing context panel, 6-tenor CBOE IV term curve (collapsible detail table), ratios and history charts, honest SPX GEX extension slot, 14-row expandable credit/liquidity table, `GET /api/screens/volatility`, and `tb snapshot volatility`.
- [Smart money & sectors rotation (`市场 · 板块与聪明钱`)](./sectors-rotation.md) covers `/market?tab=sectors` (legacy `/sectors` redirect preserving `?symbol=XLK`), group tabs (`标准 11` / `科技细分` / `风格`), column sorting, RRG period toggle (`localStorage`-persisted), desktop-docked / mobile-overlay ETF inspector, stretch/volatility percentile scorecard, collapsible smart-money disclosures (`风险偏好` / `CFTC COT` / `大单流向代理`), `tb snapshot sectors`, and `tb snapshot holdings`.
- [Headless quality screener API & CLI (`tb momentum scan`)](./momentum-scanner.md) covers the retired Web routes (`/screener` and `/momentum` both redirect cleanly to `/market` with zero screener links in `主导航`, `⌘K`, or `SectorDrawer`), plus the intact headless v4/v5/v3.0 quality screener engine (`GET /api/screens/momentum` and `tb momentum scan`, including `--require-positive-net-income`, `--min-revenue-yoy`, `--min-gross-margin`, `--max-ttm-pe`) preserved for downstream consumers.
- [Valuation studio & research inbox (`估值台`)](./valuation-studio.md) covers Workbench 2 (`/valuation`, hotkey `2`), 7-column attention-sorted Research Inbox + archived dossiers (`研究归档`), single-stock thesis/target-gauge/dossier detail, right-side `财务事实与情景抽屉` (`?drawer=facts|peers|calc`), `STOCK_CYCLE` Peak Low-PE Trap alert, URL-synced lens override (`?models=...`), stateless `POST /api/valuation/calc` 3×3 matrix, `/api/valuation/dossiers*`, `tb valuation {facts,calc}`, and `tb valuation dossier {list,get,history,validate}`.
- [Events hub & Protocol v2 ledger (`事件研究`)](./events-backtest.md) covers Workbench 3 (`/events`, hotkey `3`), v3.0 Events Hub (`生效事件雷达` + interactive target-symbol `SPX`/sector historical trigger timeline chart & 21/63d episode ledger via anti-OOS-leak `GET /api/events/{id}/timeline` + `Agent 挖掘收件箱` grouped by orthogonal hypothesis families with 1-click human publish + secondary slide-over `新建事件规则抽屉` with `target_symbol` selector), append-only hash-chained `event_trials` ledger (`/api/events/trials`), two-stage FDR + sealed OOS `promotable`-locked `/publish`, `tb event-backtest --spec`, and read-only `tb legacy check`.
- [Strategy verification engine & `target_exposure/1` (`事件研究 · 策略验证`)](./strategies-verification.md) covers the 4th sub-tab `/events?view=strategies` inside Workbench 3 (preserving 3 top-level workbenches), Strategy Spec Definition Card (with Merkle-locked `event_ref` lineage), Stage A/B & Reality Gap arithmetic waterfall + `>= 2.0×` break-even gate, Benchmark A vs. Benchmark B scorecard, 6-window Crisis Anatomy table, 2-step OOS peek confirmation + 4-way HTTP `409` locks, 4-trigger `strategy_trials` hash-chain ledger, stateless `GET /api/strategies/{id}/signal` (`target_exposure/1` + fail-closed `complete=false`), and read-only `tb strategy {backtest,signal}`.
- [CLI snapshots & envelopes](./cli-snapshots.md) covers all 18 read-only `tb` CLI subcommands (`tb.<cmd>/1` + `envelope_version: "1.0"` + `*_enum` dual enums, including `tb strategy {backtest,signal}`), `tb schema`, `tb warm`, strict DB SHA256 invariance, and missing-DB error handling.
