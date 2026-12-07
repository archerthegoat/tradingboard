# Stateless valuation studio

Stateless valuation studio (Page 6) compares watchlist or ad-hoc equities side-by-side under four business-model valuation lenses (`成熟盈利成长` / `强周期` / `高增软件/高CapEx` / `新股/前瞻成长`), flags cyclical Peak Low-PE Traps, displays last-4-quarter financial quality (including `净利润`) and 30/90-day EPS revisions, allows zero-persistence lens overrides, and runs stateless bear/base/bull target and 3×3 sensitivity calculations without writing personal assumptions to SQLite.

## Sub-features

- `valuation-load` renders rule version `v2.0`, model filter tabs, ad-hoc symbol input, horizontal comparison table, single-stock detail panel, and stateless scenario calculator at `/valuation`.
- `valuation-cycle-trap` highlights `STOCK_CYCLE` with the red `高峰低 PE 陷阱警示` banner when cycle-high PB/margin coincides with optically low PE.
- `valuation-lens-override` temporarily overrides a symbol's valuation lens (`role="group" aria-label="切换估值视角"`) in UI component state, sending `?model_overrides=...` to `GET /api/screens/valuation` without writing to SQLite or mutating the browser address bar.
- `valuation-calc` runs `POST /api/valuation/calc` from `section[aria-label="无状态情景计算器"]` and renders implied multiple, 3 scenario target cards (`悲观` / `基准` / `乐观`), and the 3×3 sensitivity matrix.
- `valuation-cli` exports identical facts via `tb valuation facts` and executes stateless scenarios via `tb valuation calc --spec <file>`.

## How to get to it (user POV)

- Click the `估值研究台` link in the top navigation bar.
- Open `http://127.0.0.1:<port>/valuation`.
- Run `tb valuation facts [--symbols ...] [--model-override SYM=cycle] --format json|md` or `tb valuation calc --spec <file> --format json|md` in a terminal.

## Driving it with control-tb

Preconditions:

- Isolated instance is healthy via `.agents/skills/verify-tradingboard/scripts/control-tb doctor --run-id verify-1`.
- Browser subagent is pointed at the isolated `url` from `state.json` (never port `4200`).

- **Load page & verify archetypes.** Open `<url>/valuation` in the `browser` subagent. Confirm `section[aria-label="顶部概览"]` shows `规则 v2.0`, `section[aria-label="观察池横向对比"]` lists both `STOCK_GROWTH` (`成熟盈利成长`, earnings `黑窗`, 30d/90d EPS `上修`) and `STOCK_CYCLE` (`强周期`, `高峰低 PE 陷阱`), and `section[aria-label="单票估值详情"]` renders the selected stock's 4Q financial quality table (including `净利润`) with zero console errors.
- **Inspect cycle trap & override lens.** Click `STOCK_CYCLE` in `section[aria-label="观察池横向对比"]` and verify the red `高峰低 PE 陷阱警示` alert renders inside `section[aria-label="单票估值详情"]`. Click another lens button (e.g. `SaaS/CapEx` inside `div[role="group"][aria-label="切换估值视角"]`, whose buttons use short names `成长` / `周期` / `SaaS/CapEx` / `新股/前瞻`) and verify the metric cards switch cleanly without mutating the DB.
- **Run stateless scenario calculator.** Select `STOCK_GROWTH`, ensure `前瞻 PE` is active inside `div[role="group"][aria-label="估值方法"]`, and click submit button `计算情景区间` inside `section[aria-label="无状态情景计算器"]`. Confirm `div[role="group"][aria-label="情景目标价"]` displays 3 target price cards (`悲观` / `基准` / `乐观`), the 3×3 sensitivity table renders below it, and the stateless notice confirms zero DB writes.
- **Verify HTTP & CLI.** Run:
  - `.agents/skills/verify-tradingboard/scripts/control-tb http --run-id verify-1 --save valuation-api /api/screens/valuation`
  - `.agents/skills/verify-tradingboard/scripts/control-tb http --run-id verify-1 --method POST --expect-status 200 --save valuation-calc-api --json '{"method":"forward_pe","symbol":"STOCK_GROWTH","bear":18,"base":22,"bull":26}' /api/valuation/calc`
  - `.agents/skills/verify-tradingboard/scripts/control-tb cli --run-id verify-1 --save valuation-facts-cli -- valuation facts --format json`
  All exit `0`, `STOCK_CYCLE` reports `peak_low_pe_trap: true`, `valuation-calc-api.json` has 3 scenarios + sensitivity rows, and the disposable DB SHA256 is unchanged.
- **Proof.** Capture a screenshot of `/valuation` showing the comparison table, detail panel, and calculated 3×3 sensitivity matrix, and confirm saved HTTP/CLI proof files survive cleanup.

## Gotchas

- `POST /api/valuation/calc` and `tb valuation calc --spec` require `method` to be one of `forward_pe`, `ev_sales`, `ev_ebitda`, `pb`, or `faded_dcf` (not `pe`); invalid values return HTTP `422` or CLI exit `1`.
- Never expect `POST /api/valuation/calc` or lens overrides to persist across page reloads: TradingBoard v2.3 is strictly stateless and refuses to store personal valuation targets or buy/sell ladders.
