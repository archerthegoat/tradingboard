# Smart money & sectors rotation

Smart money & sectors rotation (Page 4) combines weekly CFTC COT institutional positioning and a core index ETF intraday large-order flow proxy (with explicit non-AUM disclaimer) alongside relative strength, trend, drawdown, volume ratio, capital flow proxy, RRG rotation trails across the 11 SPDR sectors, 13 tech/AI sub-sectors, and style ETFs, plus a per-ETF detail drawer.

## Sub-features

- `sectors-smart-money` renders `CFTC COT 机构持仓` and `核心 ETF 大单流向代理` (including `流向代理免责声明`) at `/sectors`.
- `sectors-load` renders risk-appetite summary cards, the `标准 11` ranking table, and the RRG SVG chart at `/sectors`.
- `sectors-tabs` switches between `标准 11`, `科技细分`, and `风格` groups.
- `sectors-sort-rrg` sorts ranking rows by metric columns and toggles RRG between `周线` and `日线`.
- `sectors-drawer` opens the ETF detail drawer when clicking a ranking row or visiting `/sectors?etf=XLK`.
- `sectors-holdings-cli` exports the three sector groups/RRG trails via `tb snapshot sectors` and public ETF constituent weights via `tb snapshot holdings`.

## How to get to it (user POV)

- Click the `聪明钱与板块` link in the top navigation bar.
- Open `http://127.0.0.1:<port>/sectors` or `http://127.0.0.1:<port>/sectors?etf=XLK`.
- Run `tb snapshot sectors --format json|md` or `tb snapshot holdings [--etf XLK,XLF] --format json|md` in a terminal.

## Driving it with control-tb

Preconditions:

- Isolated instance is healthy via `.agents/skills/verify-tradingboard/scripts/control-tb doctor --run-id verify-1`.
- Browser subagent is pointed at the isolated `url` from `state.json` (never port `4200`).

- **Load page & smart-money panels.** Open `<url>/sectors` in the `browser` subagent. Confirm `section[aria-label="CFTC COT 机构持仓"]` renders weekly positioning rows, `section[aria-label="核心 ETF 大单流向代理"]` displays core index ETF flow rows and `[aria-label="流向代理免责声明"]`, `section[aria-label="风险偏好与市场结构"]` shows summary cards, `section[aria-label="强弱排名"]` lists 11 XL rows, and `section[aria-label="RRG 轮动"]` renders `svg[aria-label="RRG 轮动图"]` with zero console errors.
- **Switch tabs.** Click button `科技细分`, then `风格` inside `div[role="group"][aria-label="板块组"]`. Each click sets `aria-pressed="true"` on the active tab and updates the ranking table header and row count.
- **Sort & RRG period.** Return to `标准 11`, click column header button `1月`, and click `日线` inside `div[role="group"][aria-label="四象限周期"]`. Both buttons report `aria-pressed="true"` and the RRG slider label switches from `周` to `日`.
- **Open drawer.** Click the `XLK` row in `section[aria-label="强弱排名"]`. The URL updates with `?etf=XLK` and the detail drawer opens showing price chart and top holdings.
- **Verify HTTP & CLI.** Run `.agents/skills/verify-tradingboard/scripts/control-tb http --run-id verify-1 --save sectors-api /api/screens/sectors`, `.agents/skills/verify-tradingboard/scripts/control-tb cli --run-id verify-1 --save sectors-cli -- snapshot sectors --format json`, and `.agents/skills/verify-tradingboard/scripts/control-tb cli --run-id verify-1 --save holdings-cli -- snapshot holdings --etf XLK --format json`. All exit `0` with `flows_connected: true`, 3 groups (`xl`, `themes`, `styles`), public ETF holdings, and unchanged DB SHA256.
- **Proof.** Capture a screenshot of `/sectors` showing `CFTC COT 机构持仓`, `核心 ETF 大单流向代理`, `标准 11`, and the RRG chart, and confirm saved HTTP/CLI files survive cleanup.

## Gotchas

- Switching tabs resets the default RRG period (`标准 11` defaults to `周线`, `科技细分` and `风格` default to `日线`).
- Page 4 fetches `/api/screens/sectors`, `/api/screens/market` (for CFTC COT positioning), and `/api/screens/volatility` (for core index ETF flow proxy); confirm all three return HTTP `200` if a smart-money panel appears blank.
- Custom tech baskets (`MEM`, `OPTX`, `SERV`, `AIDC`) compute equal-weight composites dynamically; `tb snapshot sectors` and `tb snapshot holdings` stay strictly read-only and must never write back to SQLite.
