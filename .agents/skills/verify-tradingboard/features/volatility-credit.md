# Volatility & credit liquidity

Volatility & credit liquidity (`市场 · 波动与流动性`, `/market?tab=volatility`; legacy `/volatility` redirects preserving `#plumbing`) renders the 6-tenor CBOE implied-volatility term curve (`VIX9D`, `VIX`, `VIX3M`, `VIX6M`, `VXN`, `SKEW`), term-structure contango/backwardation ratios, collapsible 1-year percentile detail table, IV history charts, an honest unfilled SPX GEX extension slot, a Funding, Credit & Leverage Context plumbing panel (`PlumbingPanel` with `NFCILEVERAGE` sign legend), and a 14-row expandable cross-asset credit and liquidity table (including `MOVE`, `HY_OAS`, `NFCI`, `SOFR`, and yield curve anchors).

## Sub-features

- `vol-iv-curve` renders the SVG CBOE IV term structure chart (`svg[aria-label="CBOE IV 期限结构图"]`), regime callout, `div[role="region"][aria-label="期限比值判定"]` ratio cards, collapsible `<Disclosure>` `section[aria-label="CBOE IV 节点明细"]` table, and `IV 历史走势` charts (with `波动图表区间` selector) at `/market?tab=volatility` (legacy `/volatility` redirects preserving `#plumbing`).
- `vol-gex-honest` renders `section[aria-label="SPX GEX 扩展槽"]` explicitly stating `available: false` with zero fabricated or estimated values.
- `vol-plumbing` renders `section#plumbing[aria-label="Funding, Credit & Leverage Context"]` with 6 descriptive KPI cards (`SOFR − IORB 利差`, `SRF 动用`, `ON RRP 缓冲`, `银行准备金`, `BAA10Y 投资级利差`, `ANFCI 与 NFCILEVERAGE`), `section[aria-label="NFCILEVERAGE 符号图例"]`, and plumbing history charts (`funding_credit_leverage` in API/CLI).
- `vol-credit-liquidity` renders `section[aria-label="信用与跨资产流动性"]` as a 14-row expandable `<table>` (`tr[data-key="SOFR"]`, `MOVE`, `HY_OAS`, FX, rates, commodities).
- `vol-api-cli` exports the IV curve, GEX slot, credit readings, `funding_credit_leverage`, and `etf_flow_proxy` via `GET /api/screens/volatility` and `tb snapshot volatility` (CLI strips long `history` arrays from `iv_curve` and `funding_credit_leverage`).

## How to get to it (user POV)

- Click `市场` in `nav[aria-label="主导航"]` (hotkey `1`), then select the `波动与流动性` sub-tab inside `div[role="tablist"][aria-label="市场工作台视角"]`.
- Open `http://127.0.0.1:<port>/market?tab=volatility` (or `/market?tab=volatility#plumbing` / legacy `/volatility#plumbing`).
- Run `tb snapshot volatility --format json|md` in a terminal.

## Driving it with control-tb

Preconditions:

- Isolated instance is healthy via `.agents/skills/verify-tradingboard/scripts/control-tb doctor --run-id verify-1`.
- Browser subagent is pointed at the isolated `url` from `state.json` (never port `4200`).

- **Load page & inspect IV curve + plumbing + credit table.** Open `<url>/market?tab=volatility` (or legacy `<url>/volatility#plumbing`, which redirects here preserving `#plumbing`) in the `browser` subagent. Confirm `section[aria-label="波动顶部"]` renders (with `button[aria-label="波动与信用口径"]` holding `截至 <as_of>` in its popover), `section[aria-label="期权 IV 期限曲线"]` renders `svg[aria-label="CBOE IV 期限结构图"]`, `div[role="region"][aria-label="期限比值判定"]` shows 3 ratio cards, `section[aria-label="IV 历史走势"]` renders charts, `section[aria-label="SPX GEX 扩展槽"]` shows the honest unavailable disclaimer, `section[aria-label="Funding, Credit & Leverage Context"]` renders the 6 plumbing KPI cards and `section[aria-label="NFCILEVERAGE 符号图例"]`, and `section[aria-label="信用与跨资产流动性"]` renders the expandable `<table>` containing `tr[data-key="SOFR"]` with zero console or page errors.
- **Expand CBOE IV detail table.** Click the `<Disclosure>` toggle button inside `section[aria-label="CBOE IV 节点明细"]` (collapsed by default) and verify all 6 CBOE tenors (`VIX9D` through `SKEW`) render with non-null values.
- **Verify HTTP payload.** Run `.agents/skills/verify-tradingboard/scripts/control-tb http --run-id verify-1 --save volatility-api /api/screens/volatility`. Exit code `0`, HTTP `200`, `iv_curve.points` has 6 non-null tenors, `gex.available` is `false` with `gex.value == null`, `funding_credit_leverage.evidence_status == "descriptive_only"`, and `credit_liquidity` includes `SOFR`, `HY_OAS`, and `MOVE`.
- **Verify CLI parity.** Run `.agents/skills/verify-tradingboard/scripts/control-tb cli --run-id verify-1 --save volatility-cli -- snapshot volatility --format json`. Exit code `0`, valid envelope with `schema_version == "tb.volatility/1"`, `envelope_version == "1.0"`, `command == "snapshot volatility"`, matching `as_of`, and unchanged DB SHA256.
- **Proof.** Capture a screenshot of `/market?tab=volatility` showing the CBOE IV curve SVG, `SPX GEX 扩展槽`, `Funding, Credit & Leverage Context`, and the credit/liquidity table, and retain `<evidence_dir>/http/volatility-api.json` plus `<evidence_dir>/cli/volatility-cli.txt` after cleanup.

## Gotchas

- `section[aria-label="CBOE IV 节点明细"]` is a `<Disclosure>` collapsed by default (`defaultOpen=false`); you must click its disclosure button before asserting the 6-row tenor table exists in the DOM.
- `期限比值判定` is a `<div role="region" aria-label="期限比值判定">`, not a `<section>`, and `截至 <as_of>` in `波动顶部` is inside the collapsed `波动与信用口径` popover (whereas `PlumbingPanel` displays its own visible `截至` line).
- `CBOE_VIX` falls back to `daily_bars:VIX` and `CBOE_VIX3M` falls back to `series_points:VIX3M` when CBOE-prefixed series are absent, whereas the other 4 tenors (`CBOE_VIX9D`, `CBOE_VIX6M`, `CBOE_VXN`, `CBOE_SKEW`) require explicit `CBOE_*` series.
- `etf_flow_proxy` is returned in `GET /api/screens/volatility` (and `tb snapshot volatility`), but rendered in the UI under `板块与聪明钱` (`/market?tab=sectors`), not on `/market?tab=volatility`.
- `SPX GEX 扩展槽` MUST remain `available: false` until a verified public data source is integrated—any numeric value showing in GEX on the synthetic fixture indicates a regression.
- `tb snapshot volatility` intentionally omits long `history` arrays from `iv_curve` and `funding_credit_leverage` to keep CLI snapshots compact.
