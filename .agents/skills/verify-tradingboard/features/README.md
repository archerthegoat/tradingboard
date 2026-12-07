# TradingBoard verification map

This directory is the maintained source for verifying the user-facing behavior of TradingBoard v2.3. Read this index before driving the app, then follow the matching feature file as the recipe.

## Baseline preconditions

- Launch an isolated TradingBoard instance on a non-`4200` port (for example `http://127.0.0.1:4211`) via `.agents/skills/verify-tradingboard/scripts/control-tb launch --run-id <id> --port 4211 --evidence-dir /tmp/tb-verify-evidence-<id>`.
- Keep `TRADINGBOARD_DB` pointed at `/tmp/tb-verify-<id>/verify.sqlite` (seeded automatically with 100% synthetic data: 280 trading days of index/macro/ETF/equity bars, FRED series incl. `SOFR`, 6 CBOE IV curve series, weekly CFTC COT positioning, sector & core-index ETF flows, ETF holdings, earnings dates, and 550 trading days + 20 quarters of fundamentals for `STOCK_GROWTH` and `STOCK_CYCLE`).
- Never target `http://127.0.0.1:4200` or `data/tradingboard.sqlite`.
- Run `.agents/skills/verify-tradingboard/scripts/control-tb doctor --run-id <id>` and require `"healthy": true`, `"port_isolated": true`, `"db_isolated": true`, and matching `git_head`.
- Never drive an instance that was not started by this verification run.

## Driving conventions

- Start every recipe from the baseline isolated instance unless its preconditions say otherwise.
- Prefer ARIA landmarks, roles, and accessible names over CSS selectors or DOM positions.
- Run HTTP (`GET`/`POST`) and `tb` CLI actions through `.agents/skills/verify-tradingboard/scripts/control-tb`.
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

- [Market overview](./market-dashboard.md) covers Page 1 (`/overview`, `/` and `/market` redirects), 4-dimension Regime lights, macro event prompts, XL strip span toggle, `GET /api/screens/market`, and `tb snapshot market`.
- [Breadth & market structure](./breadth-structure.md) covers Page 2 (`/breadth`), S&P 500 internal breadth ≥95% coverage gate, survivor-bias banner, size/equal-weight divergence, offense/defense ratios, `GET /api/screens/breadth`, and `tb snapshot breadth`.
- [Volatility & credit liquidity](./volatility-credit.md) covers Page 3 (`/volatility`), 6-tenor CBOE IV term curve, ratios and history charts, honest SPX GEX extension slot, credit/liquidity anchors, `GET /api/screens/volatility`, and `tb snapshot volatility`.
- [Smart money & sectors rotation](./sectors-rotation.md) covers Page 4 (`/sectors`), CFTC COT institutional positioning, core ETF flow proxy with disclaimer, group tabs (`标准 11` / `科技细分` / `风格`), column sorting, RRG period toggle, ETF drawer, `tb snapshot sectors`, and `tb snapshot holdings`.
- [Momentum scanner](./momentum-scanner.md) covers Page 5 (`/momentum`), v4 quality-momentum ranking, 80% coverage warning, strong XL strip, featured picks, scope/trend/ticker filters, `GET /api/screens/momentum`, and `tb momentum scan`.
- [Stateless valuation studio](./valuation-studio.md) covers Page 6 (`/valuation`), v2.0 4-model comparison table, `STOCK_CYCLE` Peak Low-PE Trap alert, 4Q quality & EPS revisions, stateless model override, interactive `POST /api/valuation/calc` 3×3 matrix, `tb valuation facts`, and `tb valuation calc`.
- [Declarative event backtest](./events-backtest.md) covers `/api/events` CRUD/backtest/publish/unpublish lifecycle, hard-gate `409` blocking, `event_ref` version pinning, `tb event-backtest --spec`, and read-only `tb legacy check`.
- [CLI snapshots & envelopes](./cli-snapshots.md) covers all 10 read-only `tb` CLI subcommands (11 smoke invocations incl. Markdown), JSON/Markdown envelopes, strict DB SHA256 invariance, and missing-DB error handling.
