# Headless quality screener API & CLI (`tb momentum scan`)

The interactive `/screener` Web UI has been retired from TradingBoard (handed off to downstream consumer workspaces such as `trading-assistant`) so the Web frontend focuses cleanly on 3 core workbenches (`市场` / `估值台` / `事件研究`). Both `/screener` and `/momentum` now redirect cleanly to `/market` (dropping dead screener query params), while the complete v4 medium-term quality-momentum model (`63/126/252` log slope × R² ÷ √downside volatility) and v5/v3.0 institutional PIT SEC EDGAR fundamentals & liquidity screener (`weekly_delta`, `min_market_cap`, `require_positive_net_income`, `require_positive_ocf`, `min_revenue_yoy_pct`, `min_gross_margin_pct`, `max_ttm_pe`) remain 100% active via `GET /api/screens/momentum` and read-only `tb momentum scan` (and `⌘K` still lazily indexes the momentum universe so searching any stock jumps straight to `/valuation`).

## Sub-features

- `screener-web-retired` redirects `/screener` (including `?preset=...&sector=...`) and `/momentum` (including `?sector=...`) cleanly to `/market`, omits `选股器` from `nav[aria-label="主导航"]` and `⌘K` page entries, removes `该行业动量股 →` / `动量 →` links from `SectorDrawer`, and routes `⌘K` stock search entries directly to `/valuation`.
- `screener-api-v4-v5` serves `GET /api/screens/momentum` with `version == "v4"`, `screener_version == "v5"`, `weekly_delta`, `coverage` funnel counters (`excluded_by_market_cap`, `excluded_by_fundamental`, `excluded_by_missing_data`, etc.), and PIT SEC EDGAR filter params (`min_market_cap`, `require_positive_net_income`, `require_positive_ocf`, `min_revenue_yoy_pct`, `min_gross_margin_pct`, `max_ttm_pe`).
- `screener-cli-parity` runs strictly read-only `tb momentum scan` (`schema_version == "tb.momentum.scan/1"`, `envelope_version == "1.0"`, `stability == "experimental"`) with full v5 + v3.0 quality flags (`--require-positive-net-income`, `--min-revenue-yoy`, `--min-gross-margin`, `--max-ttm-pe`) and leaves SQLite SHA256 unchanged.
- `screener-honest-missing-sec` fails closed when PIT SEC EDGAR fundamental filters (`--require-positive-net-income`, `--min-market-cap`, etc.) are enabled on a DB without SEC `financial_facts`, recording `excluded_by_missing_data` rather than fabricating profitability or market cap.

## How to get to it (user POV)

- Open `http://127.0.0.1:<port>/screener?preset=garp` or `/momentum?sector=XLI` to confirm both redirect cleanly to `/market`.
- Call `GET http://127.0.0.1:<port>/api/screens/momentum` (with optional filter query params) for downstream consumer apps.
- Run `tb momentum scan [--top N] [--sector-scope all|strong_xl|strong_themes|strong_any] [--only-pullback] [--min-market-cap ...] [--max-ann-vol ...] [--max-single-day-gap ...] [--max-atr ...] [--min-ttm-revenue ...] [--require-positive-ocf] [--require-positive-net-income] [--min-revenue-yoy ...] [--min-gross-margin ...] [--max-ttm-pe ...] [--exclude-sectors ...] [--exclude-subindustries ...] [--per-sector-cap N] [--delta-lookback N] [--with-valuation-brief] [--as-of YYYY-MM-DD] [--format json|md]` in a terminal.

## Driving it with control-tb

Preconditions:

- Isolated instance is healthy via `.agents/skills/verify-tradingboard/scripts/control-tb doctor --run-id verify-1`.
- Browser subagent (if verifying redirects) is pointed at the isolated `url` from `state.json` (never port `4200`).

- **Verify retired Web redirects & nav cleanup.** Open `<url>/screener?preset=garp&sector=XLK` and `<url>/momentum?sector=XLI` in the `browser` subagent and verify both land cleanly on `/market` with zero console or page errors, `nav[aria-label="主导航"]` contains only `市场` / `估值台` / `事件研究` (hotkeys `1`–`3`), and `⌘K` stock search navigates directly to `/valuation`.
- **Verify headless HTTP API.** Run `.agents/skills/verify-tradingboard/scripts/control-tb http --run-id verify-1 --save momentum-api /api/screens/momentum` and `.agents/skills/verify-tradingboard/scripts/control-tb http --run-id verify-1 --save momentum-quality-api "/api/screens/momentum?min_market_cap=10000000000&require_positive_net_income=true&require_positive_ocf=true"`. Both return HTTP `200` with `version == "v4"` and `screener_version == "v5"`, and the quality query reports transparent `coverage.excluded_by_missing_data` on the lightweight synthetic DB without fabricating values.
- **Verify read-only CLI (including v3.0 quality flags).** Run `.agents/skills/verify-tradingboard/scripts/control-tb cli --run-id verify-1 --save momentum-cli -- momentum scan --format json` and `.agents/skills/verify-tradingboard/scripts/control-tb cli --run-id verify-1 --save momentum-v3-flags -- momentum scan --require-positive-net-income --min-revenue-yoy 10 --min-gross-margin 30 --max-ttm-pe 40 --format json`. Both exit `0` with `schema_version == "tb.momentum.scan/1"`, `envelope_version == "1.0"`, `stability == "experimental"`, and unchanged DB SHA256.
- **Proof.** Retain `<evidence_dir>/http/momentum-api.json`, `<evidence_dir>/cli/momentum-cli.txt`, and `<evidence_dir>/cli/momentum-v3-flags.txt` after cleanup.

## Gotchas

- Do not expect `section[aria-label="机构质量选股器"]` to render on `/screener`: the interactive Screener UI was intentionally retired in `v3.0-p6` and both `/screener` and `/momentum` redirect cleanly to `/market`.
- On a lightweight synthetic DB without SEC EDGAR `financial_facts`, enabling `--require-positive-net-income` or `--min-market-cap` returns 0 candidates with non-zero `coverage.excluded_by_missing_data` — that fail-closed behavior is the intentional anti-fabrication contract.
- The lightweight synthetic verification DB seeds ~43 S&P 500 + basket symbols (~8.4% of 510), so coverage warnings (`<80%`) are expected on synthetic fixtures.
