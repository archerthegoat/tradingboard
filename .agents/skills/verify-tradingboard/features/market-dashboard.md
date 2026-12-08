# Market workbench (`市场`)

Market workbench (Workbench 1, `/market`) unifies the former Market Overview, Breadth, Volatility & Credit, and Sectors & Rotation pages under one top-level workbench with a persistent `市场工作台视角` sub-tab switcher (`概览与轮动` / `广度结构` / `波动与流动性` / `板块与聪明钱`). On the default `概览与轮动` sub-tab, it renders the 3-line pure-fact market status Hero (conclusion name, duration, 4-channel + breadth summary, independent-episode 63-day excess reference, and macro-event count pill), day-over-day state changes, 4-dimension Regime status lights (with SPY/QQQ 200DMA trend baseline), Funding plumbing summary bar, published macro event prompts (when non-empty), a switchable `标准 11` / `科技细分` sector performance strip, equity mini charts, and core risk/rate anchor cards.

## Sub-features

- `market-load` renders `/market` (`/` redirects directly to `/market`, while `/overview` redirects via `LegacyRedirect` preserving query/hash) with `div[role="tablist"][aria-label="市场工作台视角"]`, the 3-line pure-fact `今日` header (zero prescriptive `可以主动做` / `保持保守` text), `与上一交易日相比`, `四维 Regime 灯号`, `Funding 摘要灯`, `XL 板块涨跌` (with `板块视角` `标准 11`/`科技细分` and `窗口` `1周`/`1月`), `小图`, and `核心风险与利率锚`.
- `market-subtabs` switches smoothly between `概览与轮动` (`/market`), `广度结构` (`/market?tab=breadth`), `波动与流动性` (`/market?tab=volatility`), and `板块与聪明钱` (`/market?tab=sectors`) while preserving legacy route redirects (`/breadth`, `/volatility#plumbing`, `/sectors?symbol=XLK`).
- `market-episode-ref` surfaces `历史参照（63日）` from `summary.episode_stats_63` in Line 3 of `今日`, with `口径` popover (`MethodNote`) showing 21-day and 63-day independent-episode excess tables.
- `market-event-prompts` shows a compact `宏观事件：无挂出规则` pill (+ `说明` popover) when `event_prompts` is empty, and mounts `section[aria-label="宏观事件提示"]` / `已触发事件告警` when published prompts exist.
- `market-sector-strip` toggles the sector tile strip between `标准 11` and `科技细分` (`div[role="group"][aria-label="板块视角"]`) and between `1周` and `1月` (`div[role="group"][aria-label="窗口"]`); clicking `XLK` jumps into `/market?tab=sectors&symbol=XLK`.
- `market-no-cash-floor` omits retired 1.0 `cash_floor` and `tiers_version` from both `GET /api/screens/market` and `tb snapshot market` (and omits `现金不低于`, `保持保守`, and `可以主动做` in Markdown).

## How to get to it (user POV)

- Open `http://127.0.0.1:<port>/` or `http://127.0.0.1:<port>/overview` (both redirect to `/market`), or open `http://127.0.0.1:<port>/market` directly.
- Click the `市场` link in `nav[aria-label="主导航"]` (or press hotkey `1`).
- Run `tb snapshot market --format json` or `tb snapshot market --format md` in a terminal.

## Driving it with control-tb

Preconditions:

- Isolated instance is healthy via `.agents/skills/verify-tradingboard/scripts/control-tb doctor --run-id verify-1`.
- Browser subagent is pointed at the isolated `url` from `state.json` (never port `4200`).

- **Load page & legacy redirects.** Open `<url>/` in the `browser` subagent and verify it lands on `/market` (and `<url>/overview` redirects to `/market`). Confirm `nav[aria-label="主导航"]` shows strictly 3 workbenches (`市场` / `估值台` / `事件研究`, zero `选股器` link), `div[role="tablist"][aria-label="市场工作台视角"]` shows 4 sub-tabs, `section[aria-label="今日"]` displays the pure-fact 3-line header with zero prescriptive words, and `四维 Regime 灯号`, `Funding 摘要灯`, `XL 板块涨跌`, `小图`, and `核心风险与利率锚` render with zero console or page errors.
- **Inspect `口径` popover & toggle sector strip.** Click `口径` inside `section[aria-label="今日"]` to verify 21/63-day independent-episode details. Toggle `div[role="group"][aria-label="窗口"]` to `1月` and `div[role="group"][aria-label="板块视角"]` between `标准 11` and `科技细分`.
- **Jump to sector inspector sub-tab.** Return to `标准 11` and click `XLK` inside `section[aria-label="XL 板块涨跌"]`. Verify it settles on `/market?tab=sectors&symbol=XLK` with `aside[aria-label="XLK 详情"]` open.
- **Verify HTTP payload & retired route absence.** Run `.agents/skills/verify-tradingboard/scripts/control-tb http --run-id verify-1 --save market-api /api/screens/market` (HTTP `200`, non-null `as_of`, `event_prompts`, `plumbing`, `summary.episode_stats_63`, no `cash_floor`/`tiers_version`) and `.agents/skills/verify-tradingboard/scripts/control-tb http --run-id verify-1 --expect-status 404 --save retired-plan /api/screens/plan` (HTTP `404`).
- **Verify CLI parity.** Run `control-tb cli --run-id verify-1 --save market-cli-json -- snapshot market --format json` and `market-cli-md -- snapshot market --format md`. Both exit `0`, JSON has `schema_version == "tb.market/1"`, `envelope_version == "1.0"`, and no `cash_floor`; Markdown omits `现金不低于`, `保持保守`, and `可以主动做`.
- **Proof.** Capture a screenshot of `/market` (`1440×900` and optionally `1024×768` checking zero top-nav overlap) and retain `<evidence_dir>/http/market-api.json` plus `<evidence_dir>/cli/market-cli-json.txt` and `market-cli-md.txt` after cleanup.

## Gotchas

- Never click `立即补拉` inside `FreshnessIndicator` (`button[aria-label="数据新鲜度与更新"]`) during offline verification: it triggers live outbound network fetches and mutates the disposable DB.
- On a freshly seeded synthetic DB with zero published events, `section[aria-label="宏观事件提示"]` is not mounted; Line 3 of `今日` shows `宏观事件：无挂出规则` instead.
- `today.environment.stance` remains in JSON for v1 CLI compatibility, but MUST NOT render as prescriptive UI text on `/market` or in `tb snapshot market --format md`.
- Mini charts render via `lightweight-charts` canvas; wait for network idle before screenshotting.
