# Valuation studio & research inbox

Valuation studio (`估值台`, Workbench 3, `/valuation`, hotkey `3`) combines a 7-column attention-sorted Research Inbox (`观察池研究收件箱`) and soft-archived dossier view (`研究归档`) with single-stock research thesis, Bear/Base/Bull target range gauge (`目标价轨道`), published `dossier/1` ledger & version diff (`研究档案`, `版本差异`), and a right-side slide-over drawer (`财务事实与情景抽屉`, `?drawer=facts|peers|calc`) containing the 4 business-model lenses, `STOCK_CYCLE` Peak Low-PE Trap alert, 5-year multiple band chart (`5 年历史估值倍数带`), last-4-quarter financial quality table, peer comparison (`同业对标`), and stateless bear/base/bull 3×3 scenario calculator (`无状态情景计算器`).

## Sub-features

- `valuation-inbox` renders `section[aria-label="估值研究收件箱"]` with `div[role="group"][aria-label="视图范围"]` (`观察池 (N)` / `研究归档 (N)`), `select[aria-label="关注与模式筛选"]`, watchlist add (`input[aria-label="添加观察池股票"]`) & ad-hoc inspect (`input[aria-label="临时观察代码"]`), and `section[aria-label="观察池研究收件箱"]` (listing `STOCK_GROWTH` and `STOCK_CYCLE` with `高峰低PE陷阱` badge) or `section[aria-label="研究归档"]` at `/valuation`.
- `valuation-detail-dossier` switches to `section[aria-label="收件箱侧栏"]` + `section[aria-label="单票估值详情"]` (with `目标价轨道`, `研究档案`, and `版本差异` when a dossier exists) upon selecting a ticker (`/valuation?symbol=<SYM>`).
- `valuation-drawer-facts-trap` opens `aside[role="dialog"][aria-label="财务事实与情景抽屉"]` (`?drawer=facts|peers|calc`, `div[role="group"][aria-label="抽屉视图切换"]` with `财务事实` / `同业对标` / `情景计算器`), rendering `div[role="group"][aria-label="切换估值视角"]` (`成长` / `周期` / `SaaS/CapEx` / `新股/前瞻`, synced to URL `?models=SYM:model`), the red `div[role="alert"]` Peak Low-PE Trap banner for `STOCK_CYCLE`, `section[aria-label="5 年历史估值倍数带"]`, and the 4Q financial quality table.
- `valuation-drawer-calc` switches the drawer to `情景计算器` (`?drawer=calc`), runs `POST /api/valuation/calc` inside `section[aria-label="无状态情景计算器"]`, and renders 3 scenario target cards (`div[role="group"][aria-label="情景目标价"]`: `悲观` / `基准` / `乐观`) and the 3×3 sensitivity table without writing to SQLite.
- `valuation-api-cli` exports objective facts via `GET /api/screens/valuation`, `GET /api/valuation/history/{symbol}`, `POST /api/valuation/calc`, `/api/valuation/dossiers*`, `tb valuation {facts,calc}`, and `tb valuation dossier {list,get,history,validate}`.

## How to get to it (user POV)

- Click the `估值台` link in `nav[aria-label="主导航"]` (or press hotkey `3`).
- Open `http://127.0.0.1:<port>/valuation`, `/valuation?symbol=STOCK_GROWTH`, or `/valuation?symbol=STOCK_GROWTH&drawer=calc`.
- Run `tb valuation facts [--symbols ...] [--model-override SYM=cycle] --format json|md`, `tb valuation calc --spec <file> --format json|md`, or `tb valuation dossier {list|get|history|validate} ... --format json|md` in a terminal.

## Driving it with control-tb

Preconditions:

- Isolated instance is healthy via `.agents/skills/verify-tradingboard/scripts/control-tb doctor --run-id verify-1`.
- Browser subagent is pointed at the isolated `url` from `state.json` (never port `4200`).

- **Load Research Inbox & verify archetypes.** Open `<url>/valuation` in the `browser` subagent. Confirm `section[aria-label="估值研究收件箱"]` renders `div[role="group"][aria-label="视图范围"]` (`观察池 (2)` / `研究归档 (0)`), `select[aria-label="关注与模式筛选"]`, and `section[aria-label="观察池研究收件箱"]` lists both `STOCK_GROWTH` (earnings `黑窗`) and `STOCK_CYCLE` (`高峰低PE陷阱` badge) with zero console errors.
- **Inspect single ticker, cycle trap, and URL-synced lens override in drawer.** Click `STOCK_CYCLE` in `section[aria-label="观察池研究收件箱"]` to enter `section[aria-label="单票估值详情"]` (with `section[aria-label="收件箱侧栏"]` on the left). Click button `财务与情景抽屉` to open `aside[role="dialog"][aria-label="财务事实与情景抽屉"]` on `财务事实` (`?drawer=facts`). Confirm the red `div[role="alert"]` Peak Low-PE Trap banner, `section[aria-label="5 年历史估值倍数带"]`, and 4Q financial quality table render. Click `SaaS/CapEx` inside `div[role="group"][aria-label="切换估值视角"]` and verify the URL updates with `models=STOCK_CYCLE%3Asaas_capex` (or `models=STOCK_CYCLE:saas_capex`) and metrics update cleanly without mutating the DB.
- **Run stateless scenario calculator in drawer.** Close the modal drawer first via `button[aria-label="关闭抽屉"]` (or `Escape`, because the open dialog backdrop occludes `section[aria-label="收件箱侧栏"]`), select `STOCK_GROWTH` in `section[aria-label="收件箱侧栏"]`, reopen `财务与情景抽屉`, switch `div[role="group"][aria-label="抽屉视图切换"]` to `情景计算器` (`?drawer=calc`), ensure `前瞻 PE` is active inside `div[role="group"][aria-label="估值方法"]`, and click `计算情景区间` inside `section[aria-label="无状态情景计算器"]`. Confirm `div[role="group"][aria-label="情景目标价"]` displays 3 target price cards (`悲观` / `基准` / `乐观`) and the 3×3 sensitivity table renders below it.
- **Verify HTTP & CLI.** Run:
  - `.agents/skills/verify-tradingboard/scripts/control-tb http --run-id verify-1 --save valuation-api /api/screens/valuation`
  - `.agents/skills/verify-tradingboard/scripts/control-tb http --run-id verify-1 --save valuation-history-api /api/valuation/history/STOCK_GROWTH`
  - `.agents/skills/verify-tradingboard/scripts/control-tb http --run-id verify-1 --save dossiers-api /api/valuation/dossiers`
  - `.agents/skills/verify-tradingboard/scripts/control-tb http --run-id verify-1 --method POST --expect-status 200 --save valuation-calc-api --json '{"method":"forward_pe","symbol":"STOCK_GROWTH","bear":18,"base":22,"bull":26}' /api/valuation/calc`
  - `.agents/skills/verify-tradingboard/scripts/control-tb cli --run-id verify-1 --save valuation-facts-cli -- valuation facts --format json`
  - `.agents/skills/verify-tradingboard/scripts/control-tb cli --run-id verify-1 --save valuation-dossier-list-cli -- valuation dossier list --format json`
  - Write a synthetic `dossier/1` JSON file to `/tmp/tb-verify-verify-1/dossier.json` (never inside the git repo), then run `.agents/skills/verify-tradingboard/scripts/control-tb cli --run-id verify-1 --save valuation-dossier-validate-cli -- valuation dossier validate --file /tmp/tb-verify-verify-1/dossier.json --format json` (stateless validation & live recomputation; `valuation dossier get STOCK_GROWTH` and `valuation dossier history STOCK_GROWTH` exit `1` before publish and exit `0` after `PUT /api/valuation/dossiers/STOCK_GROWTH`).
  All read-only checks exit `0`, `STOCK_CYCLE` reports `peak_low_pe_trap: true`, `dossiers-api.json` reports `dossier_version == "v1.0"`, `valuation-calc-api.json` has 3 scenarios + sensitivity rows, and the disposable DB SHA256 is unchanged.
- **Proof.** Capture screenshots of `/valuation` Research Inbox and the open `财务事实与情景抽屉` (showing either the cycle-trap alert or calculated 3×3 sensitivity matrix), and confirm saved HTTP/CLI proof files survive cleanup.

## Gotchas

- Financial facts (`切换估值视角`, red `div[role="alert"]` Peak Low-PE Trap banner, 5-year multiple band chart, 4Q quality table), `同业对标`, and `无状态情景计算器` all live inside `aside[role="dialog"][aria-label="财务事实与情景抽屉"]` (`?drawer=facts|peers|calc`), NOT inline on the landing table. While the dialog drawer is open, its backdrop occludes `section[aria-label="收件箱侧栏"]`; close it (`button[aria-label="关闭抽屉"]` or `Escape`) before clicking another ticker in the sidebar.
- On a freshly seeded synthetic DB with zero published dossiers, selecting a ticker triggers `GET /api/valuation/dossiers/<SYM>?include_archived=true` which intentionally returns HTTP `404` (`未找到 <SYM> 的生效研究档案`); React Query handles this cleanly as an empty dossier state with zero JS runtime errors (though Chromium DevTools logs the 404 resource response).
- In the Research Inbox table, the cycle-trap pill reads `高峰低PE陷阱` (no space around `PE`), whereas 30d/90d EPS `上修` direction badges are exposed in API/CLI payloads (`eps_revisions`) and inside the facts drawer rather than as landing-table columns.
- Lens overrides **do** persist in the URL query parameter (`?models=SYM:model`) across browser reloads while still performing zero SQLite writes.
- `POST /api/valuation/calc` and `tb valuation calc --spec` require `method` to be one of `forward_pe`, `ev_sales`, `ev_ebitda`, `pb`, or `faded_dcf` (not `pe`); invalid values return HTTP `422` or CLI exit `1`.
- Adding/updating/removing watchlist stocks (`POST /api/watchlist`, `PATCH`/`DELETE /api/watchlist/{symbol}`) or publishing dossiers (`PUT`/`DELETE /api/valuation/dossiers/{symbol}`) intentionally mutates the disposable SQLite DB; run read-only `tb` CLI SHA256 checks before mutating endpoints.
