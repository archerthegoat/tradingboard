# Institutional quality screener (`选股器`)

Institutional quality screener (Workbench 2, `/screener`; legacy `/momentum` redirects here preserving query/hash) is a v3.0 TradingView-style quantitative stock screener built on top of the v4 medium-term quality-momentum model (`63/126/252` log slope × R² ÷ √downside volatility) and v5 institutional fundamentals & liquidity screener (`weekly_delta`, PIT SEC EDGAR profitability/growth/valuation filters). It defaults to the `大盘盈利动量` (`quality_momentum`) institutional quality floor (`市值 ≥ $10B`, `TTM 净利 > 0`, `TTM OCF > 0`), exposes 4 preset buttons, a compact multi-dimensional filter strip, a transparent exclusion funnel, an honest fail-closed missing-SEC empty state with a 1-click price-only fallback, 4 switchable 8-column views, and a right-side Quick-Inspect Drawer (`<SYM> 速览`) with MA ladder, PIT SEC metrics, and 4Q financial quality.

## Sub-features

- `screener-load-presets` renders `section[aria-label="机构质量选股器"]` at `/screener` (and redirects `/momentum` preserving query/hash) with `div[role="group"][aria-label="量化预设"]` (`大盘盈利动量` [`quality_momentum`] / `强趋势缩量回踩` [`pullback_setup`] / `盈利成长·合理估值 GARP` [`garp`] / `自定义筛选` [`custom`]), `input[aria-label="代码搜索"]`, and `div[aria-label="多维筛选条件"]`.
- `screener-filters-funnel` exposes `select[aria-label="市值底线"]`, `select[aria-label="营收增速下限"]`, `select[aria-label="毛利率下限"]`, `select[aria-label="TTM PE 上限"]`, `select[aria-label="行业筛选"]`, boolean quality toggles (`TTM 净利 > 0`, `TTM OCF > 0`, `仅缩量回踩`, `本周新进`), and `div[role="region"][aria-label="筛选漏斗"]` displaying transparent per-stage counts (`底池 ... -> 已评 ... -> 命中 ... 只`).
- `screener-honest-sec-fallback` refuses to silently fabricate or bypass missing SEC fundamentals: when default quality presets return 0 rows on a DB without SEC EDGAR facts, `section[aria-label="选股器结果表"]` shows an explicit missing-SEC explanation with a 1-click `暂放开财报门禁（仅看价格/动量）` button that switches to `?preset=custom` with fundamental gates relaxed.
- `screener-views-drawer` switches `div[role="group"][aria-label="列视图"]` across 4 clean 8-column views (`动量与趋势` / `盈利与成长` / `估值倍数` / `风险与量能`), opens `aside[aria-label="<SYM> 速览"]` (docked on wide desktop, overlay below) showing `价格与趋势结构`, `点时财务与估值倍数`, and `近 4 季财务质检`, and supports `观察池` add (`POST /api/watchlist`) and `估值` handoff (`/valuation?symbols=<SYM>&symbol=<SYM>`).
- `screener-api-cli` exports v4 momentum + v5 screener + v3.0 PIT fundamental columns and filter params via `GET /api/screens/momentum` and `tb momentum scan` (`schema_version == "tb.momentum.scan/1"`, `stability == "experimental"`), including `--require-positive-net-income`, `--min-revenue-yoy`, `--min-gross-margin`, and `--max-ttm-pe`.

## How to get to it (user POV)

- Click the `选股器` link in `nav[aria-label="主导航"]` (or press hotkey `2`).
- Open `http://127.0.0.1:<port>/screener` (or legacy `/momentum`, which redirects to `/screener`).
- Run `tb momentum scan [--top N] [--sector-scope all|strong_xl|strong_themes|strong_any] [--only-pullback] [--min-market-cap ...] [--max-ann-vol ...] [--max-single-day-gap ...] [--max-atr ...] [--min-ttm-revenue ...] [--require-positive-ocf] [--require-positive-net-income] [--min-revenue-yoy ...] [--min-gross-margin ...] [--max-ttm-pe ...] [--exclude-sectors ...] [--exclude-subindustries ...] [--per-sector-cap N] [--delta-lookback N] [--with-valuation-brief] [--as-of YYYY-MM-DD] [--format json|md]` in a terminal.

## Driving it with control-tb

Preconditions:

- Isolated instance is healthy via `.agents/skills/verify-tradingboard/scripts/control-tb doctor --run-id verify-1`.
- Browser subagent is pointed at the isolated `url` from `state.json` (never port `4200`).

- **Load page & legacy redirect.** Open `<url>/momentum` in the `browser` subagent and verify it redirects to `/screener`. Confirm `section[aria-label="机构质量选股器"]`, `div[role="group"][aria-label="量化预设"]`, `div[aria-label="多维筛选条件"]`, `div[role="region"][aria-label="筛选漏斗"]`, and `section[aria-label="选股器结果表"]` render cleanly with zero console or page errors.
- **Test preset fallback & column views.** If the lightweight synthetic fixture lacks SEC EDGAR `financial_facts` and default `大盘盈利动量` shows the honest missing-SEC empty state, click the 1-click `暂放开财报门禁（仅看价格/动量）` button and confirm scored candidates populate immediately (`?preset=custom`). Cycle `div[role="group"][aria-label="列视图"]` across `动量与趋势` / `盈利与成长` / `估值倍数` / `风险与量能`.
- **Open Quick-Inspect Drawer & search.** Click the first candidate row to open `aside[aria-label="<SYM> 速览"]` (`?inspect=<SYM>`), verify `价格与趋势结构`, `点时财务与估值倍数`, and `近 4 季财务质检` render, then press `Escape` to close. Enter a ticker in `input[aria-label="代码搜索"]` and clear via `button[aria-label="清除搜索"]`.
- **Verify HTTP & CLI (including v3.0 quality flags).** Run `.agents/skills/verify-tradingboard/scripts/control-tb http --run-id verify-1 --save momentum-api /api/screens/momentum` and `.agents/skills/verify-tradingboard/scripts/control-tb cli --run-id verify-1 --save momentum-cli -- momentum scan --format json`, plus `.agents/skills/verify-tradingboard/scripts/control-tb cli --run-id verify-1 --save momentum-v3-flags -- momentum scan --require-positive-net-income --min-revenue-yoy 10 --min-gross-margin 30 --max-ttm-pe 40 --format json`. All exit `0` with `version == "v4"`, `screener_version == "v5"`, `schema_version == "tb.momentum.scan/1"`, and unchanged DB SHA256.
- **Proof.** Capture a screenshot of `/screener` showing the preset strip, multi-dimensional filters, exclusion funnel, 8-column table, and Quick-Inspect Drawer, and retain `<evidence_dir>/http/momentum-api.json` and `<evidence_dir>/cli/momentum-cli.txt` after cleanup.

## Gotchas

- Do not treat the 0-row result on default `大盘盈利动量` against a DB without SEC EDGAR `financial_facts` as a bug: fail-closed missing-SEC filtering with the `暂放开财报门禁（仅看价格/动量）` (`?preset=custom`) fallback is an intentional anti-fabrication contract.
- The lightweight synthetic verification DB seeds ~43 S&P 500 + basket symbols (~8.4% of 510), so coverage warnings (`<80%`) are expected on synthetic fixtures.
- Clicking `观察池` posts to `POST /api/watchlist`, mutating SQLite; always finish read-only `tb` CLI SHA256 checks before clicking `观察池`.
