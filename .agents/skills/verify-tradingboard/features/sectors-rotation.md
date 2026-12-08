# Smart money & sectors rotation

Smart money & sectors rotation (`市场 · 板块与聪明钱`, `/market?tab=sectors`; legacy `/sectors` redirects preserving `?symbol=...`) combines relative strength, trend, drawdown, volume ratio, capital flow proxy, RRG rotation trails across the 11 SPDR sectors (`标准 11`), 13 tech/AI sub-sectors (`科技细分`), and style ETFs (`风格`), a stretch & volatility percentile scorecard (`伸展与波动分位卡`), a per-ETF detail inspector (desktop-docked in place of RRG at `>=1280px` with a `右栏视图` switcher, overlay drawer below `1280px`), and collapsible bottom smart-money panels (`风险偏好与市场结构`, `CFTC COT 机构持仓`, and `核心 ETF 大单流向代理` with explicit non-AUM disclaimer).

## Sub-features

- `sectors-load` renders the `标准 11` ranking table (`section[aria-label="强弱排名"]`), `section[aria-label="RRG 轮动"]` (`svg[aria-label="RRG 轮动图"]`), `section[aria-label="伸展与波动分位卡"]` (plus `div[role="note"][aria-label="2026 自定义篮子说明"]` on `科技细分`), and collapsed bottom `<Disclosure>` panels inside `section[aria-label="聪明钱面板"]` at `/market?tab=sectors`.
- `sectors-tabs` switches between `标准 11`, `科技细分`, and `风格` groups (`div[role="group"][aria-label="板块组"]`).
- `sectors-sort-rrg` sorts ranking rows by metric columns and toggles RRG between `周线` and `日线` (`div[role="group"][aria-label="四象限周期"]`), persisting per-group RRG period in `localStorage` (`tb.sectors.trail`).
- `sectors-inspector` opens `aside[aria-label="<SYM> 详情"]` when clicking a ranking row or visiting `/market?tab=sectors&symbol=XLK` (legacy `/sectors?symbol=XLK` and `?etf=XLK` normalize to `/market?tab=sectors&symbol=XLK`), showing price chart (`K线周期`) and top holdings (`前15大持仓`).
- `sectors-smart-money` expands the 3 default-collapsed `<Disclosure>` panels (`风险偏好与市场结构`, `CFTC COT 机构持仓`, and `核心 ETF 大单流向代理` including `p[aria-label="流向代理免责声明"]`).
- `sectors-holdings-cli` exports the three sector groups/RRG trails/stretch percentiles via `tb snapshot sectors` and public ETF constituent weights via `tb snapshot holdings`.

## How to get to it (user POV)

- Click `市场` in `nav[aria-label="主导航"]` (hotkey `1`), then select the `板块与聪明钱` sub-tab inside `div[role="tablist"][aria-label="市场工作台视角"]`.
- Open `http://127.0.0.1:<port>/market?tab=sectors` or `/market?tab=sectors&symbol=XLK` (legacy `/sectors?symbol=XLK` or `?etf=XLK` redirects cleanly preserving `symbol=XLK`).
- Run `tb snapshot sectors --format json|md` or `tb snapshot holdings [--etf XLK,XLF] --format json|md` in a terminal.

## Driving it with control-tb

Preconditions:

- Isolated instance is healthy via `.agents/skills/verify-tradingboard/scripts/control-tb doctor --run-id verify-1`.
- Browser subagent is pointed at the isolated `url` from `state.json` (never port `4200`).

- **Load page & inspect main workspace.** Open `<url>/market?tab=sectors` (or legacy `<url>/sectors`, which redirects here) in the `browser` subagent (1440×900 desktop viewport). Confirm `section[aria-label="强弱排名"]` lists 11 XL rows, `section[aria-label="RRG 轮动"]` renders `svg[aria-label="RRG 轮动图"]`, `section[aria-label="伸展与波动分位卡"]` renders, and `section[aria-label="聪明钱面板"]` renders the 3 collapsed `<Disclosure>` triggers (`风险偏好`, `COT 周度`, `大单代理·非申赎`) with zero console errors.
- **Expand smart-money disclosures.** Click the disclosure buttons for `风险偏好与市场结构`, `CFTC COT 机构持仓`, and `核心 ETF 大单流向代理`. Confirm summary cards, weekly COT positioning rows, core index ETF flow rows, and `p[aria-label="流向代理免责声明"]` mount cleanly.
- **Switch tabs.** Click button `科技细分` (confirm `div[role="note"][aria-label="2026 自定义篮子说明"]` appears), then `风格` inside `div[role="group"][aria-label="板块组"]`. Each click sets `aria-pressed="true"` on the active tab and updates the ranking table header and row count.
- **Sort & RRG period.** Return to `标准 11`, click column header button `1月`, and click `日线` inside `div[role="group"][aria-label="四象限周期"]`. Both buttons report `aria-pressed="true"` and the RRG slider label switches from `周` to `日`.
- **Open ETF inspector.** Click the `XLK` row in `section[aria-label="强弱排名"]`. The URL updates to `/market?tab=sectors&symbol=XLK` (canonical params, with `tab=sectors` preserved and default `group=xl` omitted), and `aside[aria-label="XLK 详情"]` opens (docked in the right column with `div[role="group"][aria-label="右栏视图"]` when `window.matchMedia('(min-width: 1280px)')` matches, or as a slide-over drawer below `1280px`), showing the price chart and `前15大持仓`.
- **Verify HTTP & CLI.** Run `.agents/skills/verify-tradingboard/scripts/control-tb http --run-id verify-1 --save sectors-api /api/screens/sectors`, `.agents/skills/verify-tradingboard/scripts/control-tb cli --run-id verify-1 --save sectors-cli -- snapshot sectors --format json`, and `.agents/skills/verify-tradingboard/scripts/control-tb cli --run-id verify-1 --save holdings-cli -- snapshot holdings --etf XLK --format json`. All exit `0` with `schema_version == "tb.sectors/1"` / `"tb.holdings/1"`, `flows_connected: true`, 3 groups (`xl`, `themes`, `styles`), public ETF holdings, and unchanged DB SHA256.
- **Proof.** Capture a screenshot of `/market?tab=sectors` showing `强弱排名`, `RRG 轮动` (or docked `XLK 详情`), and expanded smart-money disclosures, and confirm saved HTTP/CLI files survive cleanup.

## Gotchas

- All 3 bottom panels (`风险偏好与市场结构`, `CFTC COT 机构持仓`, `核心 ETF 大单流向代理`) are `<Disclosure>` components collapsed by default (`defaultOpen=false`); you must click their triggers before asserting inner tables or `p[aria-label="流向代理免责声明"]`.
- Switching tabs does **not** reset a user-chosen RRG period: `SectorsPage` persists per-group `periodByGroup` in `localStorage` key `tb.sectors.trail` (only initial defaults differ: `标准 11` defaults to `周线`, `科技细分` and `风格` default to `日线`).
- Canonical deep-link URL is `/market?tab=sectors&symbol=XLK` (not `?etf=XLK`), and `SectorsPage` preserves `tab=sectors` while stripping default `group=xl` (`/market?tab=sectors&group=xl&symbol=XLK` and legacy `/sectors?etf=XLK` settle at `/market?tab=sectors&symbol=XLK`).
- Desktop docked mode (`div[role="group"][aria-label="右栏视图"]`) requires viewport width `>=1280px`; narrower panes render `aside[aria-label="<SYM> 详情"]` as an overlay drawer without `右栏视图`.
- The `板块与聪明钱` sub-tab (`/market?tab=sectors`) fetches `/api/screens/sectors`, `/api/screens/market` (for CFTC COT positioning), and `/api/screens/volatility` (for core index ETF flow proxy); confirm all three return HTTP `200` if a smart-money panel appears blank.
- Custom tech baskets (`MEM`, `OPTX`, `SERV`, `AIDC`) compute equal-weight composites dynamically; `tb snapshot sectors` and `tb snapshot holdings` stay strictly read-only and must never write back to SQLite.
