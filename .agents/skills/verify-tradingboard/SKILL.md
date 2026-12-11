---
name: verify-tradingboard
description: >-
  Project-local verification skill for TradingBoard v3.3 (3 core Web UI
  workbenches incl. `/events?view=strategies`, legacy & retired route
  redirects, headless screener + screen + strategy FastAPI HTTP APIs,
  `target_exposure/1` read-only signal contract, and 18 read-only `tb` CLI
  commands). Launches an isolated local instance against a 100% synthetic
  disposable SQLite database (never port 4200 and never
  `data/tradingboard.sqlite`), runs doctor health checks, drives all 3
  workbenches (including the Strategy Verification sub-tab) and 18 `tb` CLI
  commands, captures surviving proof artifacts, and cleans up only the PID it
  started.
---

# Verify TradingBoard

Drive TradingBoard the way a user uses it: a single FastAPI server hosting the
built Vite/React 19 v3.3 3-workbench SPA (`/market` [sub-tabs `overview` /
`breadth` / `volatility` / `sectors`], `/valuation`, `/events` [sub-tabs
`radar` / `review` / `lab` / `strategies`]; `/` redirects to `/market`, legacy
market routes `/overview`, `/breadth`, `/volatility`, and `/sectors` redirect
via `LegacyRedirect` preserving query/hash, while retired screener Web routes
`/screener` and `/momentum` redirect cleanly to `/market`), JSON screen,
headless screener, status, dossier, event, and declarative strategy APIs
(`/api/status`, `/api/status/stale`, `/api/screens/*`, `/api/valuation/calc`,
`/api/valuation/history/{symbol}`, `/api/valuation/dossiers*`,
`/api/watchlist*`, `/api/events`, `/api/events/{event_id}/timeline`,
`/api/events/trials`, `/api/strategies`, `/api/strategies/trials`,
`/api/strategies/{strategy_id}/promote|unpublish|signal`), and the 18 read-only
`tb` CLI commands (`snapshot {market,breadth,volatility,sectors,holdings}`,
`momentum scan`, `valuation {facts,calc}`, `valuation dossier
{list,get,history,validate}`, `event-backtest`, `strategy {backtest,signal}`,
`legacy check`, `warm`, `schema`).

**Hard isolation rules:**
- **Never target port `4200` or any other running server** (port `4200` is
  reserved for the live TradingBoard server / SSH tunnel, and port `8000` is
  used by `make dev-backend`). `control-tb launch` rejects `--port 4200`, and
  `control-tb cli -- warm` auto-injects `--base <isolated_url>` when omitted
  and refuses any `--base` URL that does not match this run's own isolated
  loopback server.
- **Never touch `data/tradingboard.sqlite`, `data/legacy/`, or `.env` keys.**
  Every verification run uses a deterministic 100% synthetic disposable
  database under `/tmp/tb-verify-<run_id>/verify.sqlite`, pins
  `TRADINGBOARD_LEGACY_DIR` inside that disposable directory (clearing
  `TRADINGBOARD_LEGACY_PANEL`, `TRADINGBOARD_LEGACY_WORKSTATION`,
  `FMP_API_KEY`, `DEEPSEEK_API_KEY`, and proxy vars), and rejects any CLI path
  option (or `argparse` prefix abbreviation) pointing into `data/` or
  `tradingboard.sqlite`.
- Read [features/README.md](features/README.md) before driving any feature so
  your proof covers every user entry point listed in the feature map.

## Launch

Start an isolated verification instance with a unique `--run-id` and an
evidence directory outside `/tmp/tb-verify-<run_id>` so proof survives teardown:

```bash
.agents/skills/verify-tradingboard/scripts/control-tb launch \
  --run-id verify-1 \
  --port 4211 \
  --evidence-dir /tmp/tb-verify-evidence-1
```

- Pass `--port 0` (or omit `--port`) to auto-select any free local port != `4200`.
- Pass `--rebuild` after frontend edits so `frontend/dist/index.html` is rebuilt
  before launch (if `frontend/dist/index.html` is missing, `launch` builds it
  automatically).
- Ready signal: `launch` polls `GET http://127.0.0.1:<port>/api/screens/market`
  for HTTP `200`, writes `/tmp/tb-verify-<run_id>/state.json` (PID, port, URL,
  DB path, evidence dir, git HEAD), and prints that JSON to stdout.
- Teardown: always run `cleanup` with the matching `--run-id` when finished (and
  after any failed attempt):

```bash
.agents/skills/verify-tradingboard/scripts/control-tb cleanup --run-id verify-1
```

## Doctor

Run this read-only health check before driving any scenario and whenever an
endpoint or page looks unexpected:

```bash
.agents/skills/verify-tradingboard/scripts/control-tb doctor --run-id verify-1
```

Doctor returns exit `0` and `"healthy": true` only when:
- the exact PID in `/tmp/tb-verify-<run_id>/state.json` is alive;
- the port is isolated (`!= 4200`) and the DB lives inside `/tmp/tb-verify-`;
- HTTP `200` is observed on `/`, `/openapi.json` (`info.title == "tradingboard"`),
  `/api/status` (`freshness` present), `/api/status/stale`, all 6 screen APIs
  (`/api/screens/{market,breadth,volatility,sectors,momentum,valuation}`),
  `/api/valuation/dossiers`, `/api/events` (`events_version == "v2.1"`),
  `/api/events/radar` (`chain_valid == true`), `/api/events/trials`
  (`events_version == "v2.1"` and `chain_valid == true`), `/api/strategies`
  (`engine_version == "strategy-v1.0"`, `protocol_version == "strategy-proto-v1.0"`,
  `chain_valid == true`), `/api/strategies/trials` (`chain_valid == true`), and
  `/api/strategies/1/signal` (`schema_version == "target_exposure/1"`,
  `complete == true`, `return_basis == "total_return"`);
- `launched_git_head` and `current_git_head` are printed so stale builds are
  caught immediately.

## Drive

1. **Automated offline smoke (all 3 v3.3 SPA workbenches incl. `/events?view=strategies` + legacy/retired route shells + 15 GET APIs incl. headless `/api/screens/momentum` & `/api/strategies*` + `POST /api/valuation/calc` + retired 404 check + `tb` CLI incl. `tb strategy {backtest,signal}` byte-parity & fail-closed checks + cleanup):**
   ```bash
   make verify-smoke
   ```
   Or directly:
   ```bash
   .agents/skills/verify-tradingboard/scripts/control-tb smoke \
     --evidence-dir /tmp/tb-verify-smoke-proof
   ```
2. **Individual HTTP checks (`GET`, `POST`, `PUT`, `PATCH`, or `DELETE`):**
   ```bash
   .agents/skills/verify-tradingboard/scripts/control-tb http \
     --run-id verify-1 --save market-api /api/screens/market

   .agents/skills/verify-tradingboard/scripts/control-tb http \
     --run-id verify-1 --method POST --expect-status 200 --save val-calc \
     --json '{"method":"forward_pe","symbol":"STOCK_GROWTH","bear":18,"base":22,"bull":26}' \
     /api/valuation/calc
   ```
3. **Individual read-only `tb` CLI checks** (automatically targets the isolated
   DB for DB-backed commands, auto-targets `--base <isolated_url>` for `warm`,
   and asserts the disposable DB SHA256 is unchanged after execution):
   ```bash
   .agents/skills/verify-tradingboard/scripts/control-tb cli \
     --run-id verify-1 --save market-cli -- snapshot market --format json
   ```
4. **Live Browser UI driving (Antigravity `browser` subagent):**
   - Launch and doctor the isolated instance first (`http://127.0.0.1:<port>`,
     never `4200`).
   - Delegate browser interaction to the `browser` subagent (`Model: "flash"`)
     targeting `http://127.0.0.1:<port>/market` (and `?tab=breadth|volatility|sectors`),
     `/valuation`, or `/events` (and `?view=radar|review|lab|strategies`, plus
     legacy/retired redirect verification for `/overview`, `/breadth`,
     `/volatility`, `/sectors`, `/screener`, and `/momentum`).
   - Use stable ARIA landmarks and accessible names from the feature map
     (`nav[aria-label="主导航"]` links `市场` / `估值台` / `事件研究`
     with hotkeys `1`–`3`, `div[role="tablist"][aria-label="市场工作台视角"]`
     sub-tabs `概览与轮动` / `广度结构` / `波动与流动性` / `板块与聪明钱`,
     plus `⌘K` command palette — where stock results navigate directly to
     `/valuation` — and `?` shortcut sheet; page sections are documented in
     `features/*.md`).
   - **Never click `立即补拉`** inside the top-right `FreshnessIndicator`
     popover (`button[aria-label="数据新鲜度与更新"]`) during offline
     verification: it posts to `POST /api/data/refresh`, which triggers live
     outbound Yahoo/FRED/CBOE/CFTC/CNBC network fetches and writes to the
     disposable DB.

## Evidence

Store all proof artifacts under `--evidence-dir` (outside `/tmp/tb-verify-<run_id>`):
- **HTTP proof:** `<evidence_dir>/http/<name>.json` or `.html`
- **CLI proof:** `<evidence_dir>/cli/<name>.txt` (includes exact command, exit
  code, `DB_FILE_SHA256` and WAL-aware `DB_STATE_DIGEST_SHA256` verified
  unchanged pre/post, full stdout and stderr)
- **Browser UI proof:** browser console zero-error check + rendered ARIA/DOM
  state check + screenshot path reported in host facts
- **Smoke summary:** `<evidence_dir>/smoke-summary.json`

Proof standards:
- Drive real user entry points (browser routes, `GET /api/screens/*`,
  `GET /api/status*`, `POST /api/valuation/calc`, `/api/valuation/dossiers*`,
  `/api/events*`, `tb` CLI), never internal Python helpers or test-only
  endpoints.
- Capture both the action and the resulting state (for example, clicking `1月`
  in the XL strip updates the heading to `XL 板块近一月涨跌`; opening the
  `财务与情景抽屉` on `/valuation` and clicking `计算情景区间` renders the
  3 scenario target cards and 3×3 sensitivity table; running `探索试验` on
  `/events` appends a hash-chained `event_trials` row).
- Verify side effects: `tb` CLI and screen GETs must leave the disposable DB
  SHA256 identical; both `/api/screens/market` and `tb snapshot market` must
  omit legacy `cash_floor` and `现金不低于` (and `tb snapshot market --format md`
  must omit prescriptive `保持保守` / `可以主动做`).

## Cleanup

```bash
.agents/skills/verify-tradingboard/scripts/control-tb cleanup --run-id verify-1
```

- Kills **only** the PID recorded in `/tmp/tb-verify-<run_id>/state.json`
  (`SIGTERM`, then `SIGKILL` after 5s) — never kills by process name (`pkill`).
- Removes `/tmp/tb-verify-<run_id>/` (state JSON, disposable SQLite DB, server
  log).
- **Never deletes `<evidence_dir>`**: confirm proof artifacts still exist on
  disk after cleanup returns `0`.

## Helpers

- [scripts/control-tb](scripts/control-tb): executable shell entrypoint that
  runs [scripts/control_tb.py](scripts/control_tb.py) inside the repo's
  `backend` `uv` environment. Subcommands: `launch`, `doctor`, `http`, `cli`,
  `cleanup`, `smoke`.
- [features/README.md](features/README.md): maintained verification feature map
  indexing all 3 v3.3 UI workbenches (incl. `/events?view=strategies`, plus
  legacy/retired route redirects), headless quality screener engine
  (`GET /api/screens/momentum` + `tb momentum scan`), Protocol v2.1 declarative
  event hub & Strategy Verification Engine (`strategy-v1.0` + `target_exposure/1`)
  immutable trial ledger APIs, and all 18 read-only `tb` CLI surfaces.
