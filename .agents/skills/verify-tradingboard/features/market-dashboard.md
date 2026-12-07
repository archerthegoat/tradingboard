# Market overview

Market overview (Page 1) lets a user inspect the daily objective market stance, day-over-day state changes, 4-dimension Regime status lights (trend, breadth, volatility, credit), published macro event prompts, XL sector performance strip, equity mini charts, and core risk/rate anchor cards.

## Sub-features

- `market-load` renders `/overview` (and redirects `/` and `/market` to `/overview`) with posture card, 4 Regime lights, macro event prompts section, XL strip, mini charts, equity cards, and core risk/rate anchors.
- `market-xl-span` switches the XL sector strip between 1-week (`1周`) and 1-month (`1月`) returns.
- `market-xl-link` navigates from an XL sector tile into the Sectors detail drawer (`/sectors?etf=XLK`).
- `market-no-cash-floor` omits retired 1.0 `cash_floor` and `tiers_version` from both `GET /api/screens/market` and `tb snapshot market` (and omits `现金不低于` in Markdown).

## How to get to it (user POV)

- Open `http://127.0.0.1:<port>/` or `http://127.0.0.1:<port>/market` (both redirect to `/overview`), or open `http://127.0.0.1:<port>/overview` directly.
- Click the `总览` link in the top navigation bar.
- Run `tb snapshot market --format json` or `tb snapshot market --format md` in a terminal.

## Driving it with control-tb

Preconditions:

- Isolated instance is healthy via `.agents/skills/verify-tradingboard/scripts/control-tb doctor --run-id verify-1`.
- Browser subagent is pointed at the isolated `url` from `state.json` (never port `4200`).

- **Load page & redirect.** Open `<url>/` in the `browser` subagent and verify it lands on `/overview`. Confirm `section[aria-label="今日"]` displays an objective stance (`可以主动做` or `保持保守`), `div[aria-label="与上一交易日相比"]` renders, `section[aria-label="四维 Regime 灯号"]` shows 4 lights (`趋势灯号`, `广度灯号`, `波动灯号`, `信用灯号`), `section[aria-label="宏观事件提示"]` renders, `section[aria-label="XL 板块涨跌"]` shows 11 XL tiles, `section[aria-label="小图"]` renders charts, and `section[aria-label="核心风险与利率锚"]` renders with zero console or page errors.
- **Toggle XL window.** Click button `1月` inside `div[role="group"][aria-label="窗口"]`. The strip heading changes from `XL 板块近一周涨跌` to `XL 板块近一月涨跌` and button `1月` reports `aria-pressed="true"`.
- **Jump to sector drawer.** Click the `XLK` link inside `section[aria-label="XL 板块涨跌"]`. The route changes to `/sectors?etf=XLK` and the sector detail drawer opens.
- **Verify HTTP payload & retired route absence.** Run `.agents/skills/verify-tradingboard/scripts/control-tb http --run-id verify-1 --save market-api /api/screens/market` (exit `0`, HTTP `200`, non-null `as_of`, `event_prompts` key present, `today.environment` has NO `cash_floor` and NO `tiers_version`) and `.agents/skills/verify-tradingboard/scripts/control-tb http --run-id verify-1 --expect-status 404 --save retired-plan /api/screens/plan` (exit `0`, HTTP `404`).
- **Verify CLI parity.** Run `.agents/skills/verify-tradingboard/scripts/control-tb cli --run-id verify-1 --save market-cli -- snapshot market --format json` and `-- snapshot market --format md`. Both exit `0`, JSON has matching `as_of` with no `cash_floor`, and Markdown omits `现金不低于`.
- **Proof.** Capture a screenshot of `/overview` showing top navigation, `今日`, `四维 Regime 灯号`, and `XL 板块涨跌`, and retain `<evidence_dir>/http/market-api.json` plus `<evidence_dir>/cli/market-cli.txt` after cleanup.

## Gotchas

- Never click the top-right refresh button (`更新数据`) during offline verification: `FMP_API_KEY` is intentionally blank on the isolated instance, so `POST /api/data/refresh` returns HTTP `503`.
- On a freshly seeded synthetic DB with zero published events, `section[aria-label="宏观事件提示"]` renders its clean empty-state notice (`event_prompts: []`); to verify an active published prompt card, publish a passing event first via [Declarative event backtest](./events-backtest.md).
- Mini charts render via `lightweight-charts` canvas; wait for network idle before screenshotting so canvases paint completely.
