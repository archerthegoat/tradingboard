# Market overview

Market overview (Page 1) lets a user inspect the 3-line pure-fact market status header (conclusion name, duration, 4-channel + breadth summary, independent-episode 63-day excess reference, and macro-event count pill), day-over-day state changes, 4-dimension Regime status lights (with SPY/QQQ 200DMA trend baseline), Funding plumbing summary bar, published macro event prompts (when non-empty), XL sector performance strip, equity mini charts, and core risk/rate anchor cards.

## Sub-features

- `market-load` renders `/overview` (and redirects `/` and `/market` to `/overview`) with the 3-line pure-fact `今日` header (no prescriptive `可以主动做`/`保持保守` text on screen), `与上一交易日相比`, `四维 Regime 灯号` (including `主趋势基线` SPY/QQQ 200DMA), `Funding 摘要灯`, `XL 板块涨跌`, `小图`, and `核心风险与利率锚`.
- `market-episode-ref` surfaces `历史参照（63日）` from top-level `summary.episode_stats_63` in Line 3 of `今日`, with `口径` popover (`MethodNote`) showing both 21-day and 63-day independent-episode excess tables (`summary.episode_stats_21`, `summary.episode_stats_63`).
- `market-event-prompts` shows a compact `宏观事件：无挂出规则` pill (+ `说明` popover) in Line 3 of `今日` when `event_prompts` is empty, and mounts `section[aria-label="宏观事件提示"]` only when at least one published event prompt is present.
- `market-xl-span` switches the XL sector strip between 1-week (`1周`) and 1-month (`1月`) returns.
- `market-xl-link` navigates from an XL sector tile into the Sectors inspector (`/sectors?group=xl&symbol=XLK`, which `SectorsPage` normalizes by dropping default `group=xl` to settle at `/sectors?symbol=XLK`).
- `market-no-cash-floor` omits retired 1.0 `cash_floor` and `tiers_version` from both `GET /api/screens/market` and `tb snapshot market` (and omits `现金不低于`, `保持保守`, and `可以主动做` in Markdown).

## How to get to it (user POV)

- Open `http://127.0.0.1:<port>/` or `http://127.0.0.1:<port>/market` (both redirect to `/overview`), or open `http://127.0.0.1:<port>/overview` directly.
- Click the `总览` link in `nav[aria-label="主导航"]` (or press hotkey `1`).
- Run `tb snapshot market --format json` or `tb snapshot market --format md` in a terminal.

## Driving it with control-tb

Preconditions:

- Isolated instance is healthy via `.agents/skills/verify-tradingboard/scripts/control-tb doctor --run-id verify-1`.
- Browser subagent is pointed at the isolated `url` from `state.json` (never port `4200`).

- **Load page & redirect.** Open `<url>/` in the `browser` subagent and verify it lands on `/overview`. Confirm `section[aria-label="今日"]` displays the pure-fact 3-line header (conclusion name, `历史参照（63日）`, and `宏观事件：无挂出规则` when no event is published — with zero `可以主动做` / `保持保守` text on screen), `div[aria-label="与上一交易日相比"]` renders, `section[aria-label="四维 Regime 灯号"]` shows 4 lights (`趋势灯号` with `主趋势基线` SPY/QQQ 200DMA, `广度灯号`, `波动灯号`, `信用灯号`), `section[aria-label="Funding 摘要灯"]` renders, `section[aria-label="XL 板块涨跌"]` shows 11 XL tiles, `section[aria-label="小图"]` renders charts, and `section[aria-label="核心风险与利率锚"]` renders with zero console or page errors.
- **Inspect `口径` popover.** Click `button[aria-label="市场客观状态与独立轮次历史口径"]` (visible label `口径`) inside `section[aria-label="今日"]` and verify the popover exposes the 21-day / 63-day independent-episode reference details.
- **Toggle XL window.** Click button `1月` inside `div[role="group"][aria-label="窗口"]`. The strip heading changes from `XL 板块近一周涨跌` to `XL 板块近一月涨跌` and button `1月` reports `aria-pressed="true"`.
- **Jump to sector inspector.** Click the `XLK` link inside `section[aria-label="XL 板块涨跌"]`. The link targets `/sectors?group=xl&symbol=XLK` and `SectorsPage` normalizes default `group=xl` away to settle on `/sectors?symbol=XLK` with `aside[aria-label="XLK 详情"]` open.
- **Verify HTTP payload & retired route absence.** Run `.agents/skills/verify-tradingboard/scripts/control-tb http --run-id verify-1 --save market-api /api/screens/market` (exit `0`, HTTP `200`, non-null `as_of`, `event_prompts`, `plumbing`, and top-level `summary.episode_stats_63` keys present, `today.environment` has NO `cash_floor` and NO `tiers_version`) and `.agents/skills/verify-tradingboard/scripts/control-tb http --run-id verify-1 --expect-status 404 --save retired-plan /api/screens/plan` (exit `0`, HTTP `404`).
- **Verify CLI parity.** Run `.agents/skills/verify-tradingboard/scripts/control-tb cli --run-id verify-1 --save market-cli-json -- snapshot market --format json` and `.agents/skills/verify-tradingboard/scripts/control-tb cli --run-id verify-1 --save market-cli-md -- snapshot market --format md`. Both exit `0`, JSON has `schema_version == "tb.market/1"`, `envelope_version == "1.0"`, matching `as_of`, and no `cash_floor`; Markdown omits `现金不低于`, `保持保守`, and `可以主动做`.
- **Proof.** Capture a screenshot of `/overview` showing top navigation, `今日`, `四维 Regime 灯号`, `Funding 摘要灯`, and `XL 板块涨跌`, and retain `<evidence_dir>/http/market-api.json` plus `<evidence_dir>/cli/market-cli-json.txt` and `market-cli-md.txt` after cleanup.

## Gotchas

- Never click `立即补拉` inside the top-right `FreshnessIndicator` popover (`button[aria-label="数据新鲜度与更新"]`) during offline verification: it posts to `POST /api/data/refresh`, triggering live outbound Yahoo/FRED/CBOE/CFTC/CNBC fetches and mutating the disposable DB.
- On a freshly seeded synthetic DB with zero published events, `section[aria-label="宏观事件提示"]` is intentionally **not mounted**; Line 3 of `今日` shows the `宏观事件：无挂出规则` pill (+ `说明` popover) instead. To verify an active published prompt card, publish a `promotable` Protocol v2 event first via [Events lab & Protocol v2 ledger](./events-backtest.md).
- `today.environment.stance` remains in JSON (`GET /api/screens/market` and `tb snapshot market --format json`) for v1 CLI compatibility, but MUST NOT render as prescriptive UI text on `/overview` or in `tb snapshot market --format md`.
- Mini charts render via `lightweight-charts` canvas; wait for network idle before screenshotting so canvases paint completely.
