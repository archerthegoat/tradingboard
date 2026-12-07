# Volatility & credit liquidity

Volatility & credit liquidity (Page 3) renders the 6-tenor CBOE implied-volatility term curve (`VIX9D`, `VIX`, `VIX3M`, `VIX6M`, `VXN`, `SKEW`), term-structure contango/backwardation ratios, 1-year percentile tables, IV history charts, an honest unfilled SPX GEX extension slot, and cross-asset credit and liquidity cards (including `MOVE`, `HY_OAS`, `NFCI`, `SOFR`, and yield curve anchors).

## Sub-features

- `vol-iv-curve` renders the SVG CBOE IV term structure chart (`CBOE IV 期限结构图`), regime callout, `期限比值判定` ratio cards, `CBOE IV 节点明细` table, and `IV 历史走势` charts at `/volatility`.
- `vol-gex-honest` renders `SPX GEX 扩展槽` explicitly stating `available: false` with zero fabricated or estimated values.
- `vol-credit-liquidity` renders `信用与跨资产流动性` cards covering credit spreads, funding (`SOFR`), FX, rates, and commodities.
- `vol-api-cli` exports the identical IV curve, GEX slot, credit readings, and core ETF flow proxy via `GET /api/screens/volatility` and `tb snapshot volatility`.

## How to get to it (user POV)

- Click the `波动与信用` link in the top navigation bar.
- Open `http://127.0.0.1:<port>/volatility`.
- Run `tb snapshot volatility --format json|md` in a terminal.

## Driving it with control-tb

Preconditions:

- Isolated instance is healthy via `.agents/skills/verify-tradingboard/scripts/control-tb doctor --run-id verify-1`.
- Browser subagent is pointed at the isolated `url` from `state.json` (never port `4200`).

- **Load page & inspect IV curve.** Open `<url>/volatility` in the `browser` subagent. Confirm `section[aria-label="波动顶部"]` displays `截至 <as_of>`, `section[aria-label="期权 IV 期限曲线"]` renders `svg[aria-label="CBOE IV 期限结构图"]`, `section[aria-label="期限比值判定"]` shows 3 ratio cards, `section[aria-label="CBOE IV 节点明细"]` lists all 6 CBOE tenors (`VIX9D` through `SKEW`) with non-null values, `section[aria-label="IV 历史走势"]` renders charts, `section[aria-label="SPX GEX 扩展槽"]` shows the honest unavailable disclaimer, and `section[aria-label="信用与跨资产流动性"]` renders credit/liquidity cards including `SOFR` with zero console or page errors.
- **Verify HTTP payload.** Run `.agents/skills/verify-tradingboard/scripts/control-tb http --run-id verify-1 --save volatility-api /api/screens/volatility`. Exit code `0`, HTTP `200`, `iv_curve.points` has 6 non-null tenors, `gex.available` is `false` with `gex.value == null`, and `credit_liquidity` includes `SOFR`, `HY_OAS`, and `MOVE`.
- **Verify CLI parity.** Run `.agents/skills/verify-tradingboard/scripts/control-tb cli --run-id verify-1 --save volatility-cli -- snapshot volatility --format json`. Exit code `0`, valid envelope with `command == "snapshot volatility"`, matching `as_of`, and unchanged DB SHA256.
- **Proof.** Capture a screenshot of `/volatility` showing the CBOE IV curve SVG, `SPX GEX 扩展槽`, and credit cards, and retain `<evidence_dir>/http/volatility-api.json` plus `<evidence_dir>/cli/volatility-cli.txt` after cleanup.

## Gotchas

- CBOE IV series are stored in SQLite under `CBOE_VIX9D`, `CBOE_VIX`, `CBOE_VIX3M`, `CBOE_VIX6M`, `CBOE_VXN`, and `CBOE_SKEW` (distinct from FMP `VIX` bars); if those 6 `CBOE_*` series are missing, the curve degrades gracefully to empty slots.
- `SPX GEX 扩展槽` MUST remain `available: false` until a verified public data source is integrated—any numeric value showing in GEX on the synthetic fixture indicates a regression.
