# Momentum scanner

Momentum scanner (Page 5) is a v2.7 6-column weekly candidate finder built on top of the v4 medium-term quality-momentum model (`63/126/252` log slope × R² ÷ √downside volatility) and v5 institutional screener (`weekly_delta`, institutional hygiene filters). It surfaces `本周新进` vs `全部前 30` candidates, enforces an 80% universe alignment status warning (`div[role="status"]`), supports sector select, ticker search, and 3-column sorting (`动量排名`, `回调深度`, `财报日`), and provides one-click row actions to add to the watchlist (`观察池` → `已加池`) or jump straight to Valuation Studio (`估值`).

## Sub-features

- `momentum-load` renders `section[aria-label="动量候选发现"]` (with `口径` `MethodNote` titled `动量候选发现器口径（v2.7 精简视图）`), scope toggle (`div[role="group"][aria-label="候选范围"]`: `本周新进` / `全部前 30`), `select[aria-label="行业筛选"]`, `input[aria-label="代码搜索"]`, `div[role="status"]` warnings (when aligned coverage `<80%`), and the 6-column `section[aria-label="动量候选列表"]` table at `/momentum`.
- `momentum-filter-sort` switches between `本周新进` and `全部前 30`, filters by GICS sector (`select[aria-label="行业筛选"]`) and ticker (`input[aria-label="代码搜索"]` + `button[aria-label="清除搜索"]`), and sorts by `动量排名`, `回调深度`, or `财报日`.
- `momentum-row-actions` lets the user click `观察池` (posts to `POST /api/watchlist` and switches button state to `已加池`) or click `估值` to jump directly to `/valuation?symbol=<SYM>` (or `?symbols=<SYM>` when ad-hoc).
- `momentum-api-cli` exports v4 momentum + v5 screener + `weekly_delta` via `GET /api/screens/momentum` and `tb momentum scan` (`schema_version == "tb.momentum.scan/1"`, `stability == "experimental"`) with strict read-only DB semantics.

## How to get to it (user POV)

- Click the `动量榜` link in `nav[aria-label="主导航"]` (or press hotkey `5`).
- Open `http://127.0.0.1:<port>/momentum`.
- Run `tb momentum scan [--top N] [--sector-scope all|strong_xl|strong_themes|strong_any] [--only-pullback] [--min-market-cap ...] [--max-ann-vol ...] [--max-single-day-gap ...] [--max-atr ...] [--min-ttm-revenue ...] [--require-positive-ocf] [--exclude-sectors ...] [--exclude-subindustries ...] [--per-sector-cap N] [--delta-lookback N] [--with-valuation-brief] [--as-of YYYY-MM-DD] [--format json|md]` in a terminal.

## Driving it with control-tb

Preconditions:

- Isolated instance is healthy via `.agents/skills/verify-tradingboard/scripts/control-tb doctor --run-id verify-1`.
- Browser subagent is pointed at the isolated `url` from `state.json` (never port `4200`).

- **Load page & check warnings.** Open `<url>/momentum` in the `browser` subagent. Confirm `section[aria-label="动量候选发现"]` renders the `截至 <as_of>` summary and `口径` `MethodNote` (`动量候选发现器口径（v2.7 精简视图）`), `div[role="status"]` surfaces the `<80%` alignment warning on the lightweight synthetic fixture, and `section[aria-label="动量候选列表"]` renders the 6-column table (or clean `本周新进` empty state with `查看全部前 30` shortcut) with zero console errors.
- **Toggle scope, filter, and sort.** Switch `div[role="group"][aria-label="候选范围"]` to `全部前 30` (verify `aria-pressed="true"`), inspect visible rows (up to `DEFAULT_DISPLAY_LIMIT = 30`), sort by clicking column headers `回调深度` and `动量排名`, then enter the first visible ticker in `input[aria-label="代码搜索"]` to confirm table narrowing and click `button[aria-label="清除搜索"]` to restore rows.
- **Verify `估值` handoff link.** Confirm rows display the `观察池` (or `已加池`) button and the `估值` link pointing into `/valuation` (avoid clicking `观察池` before completing read-only CLI SHA256 checks, because `POST /api/watchlist` mutates SQLite).
- **Verify HTTP & CLI.** Run `.agents/skills/verify-tradingboard/scripts/control-tb http --run-id verify-1 --save momentum-api /api/screens/momentum` and `.agents/skills/verify-tradingboard/scripts/control-tb cli --run-id verify-1 --save momentum-cli -- momentum scan --format json`. Both exit `0` with `version == "v4"`, `screener_version == "v5"`, `weekly_delta` present, non-null `as_of`, non-empty `candidates`, `schema_version == "tb.momentum.scan/1"` (`stability == "experimental"`), and unchanged DB SHA256.
- **Proof.** Capture a screenshot of `/momentum` showing `动量候选发现`, `候选范围` toggle, and the 6-column `动量候选列表`, and verify `<evidence_dir>/http/momentum-api.json` and `<evidence_dir>/cli/momentum-cli.txt` survive cleanup.

## Gotchas

- The v2.7 UI intentionally removed the legacy `顶部` / `覆盖` / `候选` / `告警` / `行业范围` / `趋势筛选` sections in favor of the 6-column weekly candidate finder (`动量候选发现` + `动量候选列表`); do not assert those removed selectors.
- The UI fetches `GET /api/screens/momentum?sector_scope=all&only_pullback=false&top_n=0` and caps default visible rows at `DEFAULT_DISPLAY_LIMIT = 30` (`全部前 30`), whereas `tb momentum scan` defaults to `--top 20`. Pass `--top 30` (or `--top 0`) when comparing exact row counts between UI and CLI.
- The lightweight synthetic verification DB seeds ~43 S&P 500 + custom basket symbols (~8.4% of 510), so `warnings` intentionally reports `<80%` alignment (`div[role="status"]`) and `本周新进` may be empty on synthetic fixtures; switch to `全部前 30` to inspect scored rows.
- Clicking `观察池` posts to `POST /api/watchlist` (and may trigger background symbol refresh), mutating the disposable SQLite DB; run read-only `tb` CLI SHA256 checks first.
