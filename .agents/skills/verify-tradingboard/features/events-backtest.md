# Events hub & Protocol v2 ledger (`事件研究`)

Events hub (Workbench 3, `/events`, hotkey `3`) and the declarative event engine (`events_version: "v2.1"`) combine a Dual-Layer Active Events Radar (`生效事件雷达`, backed by ETag-cached `GET /api/events/radar`: verified published recent activations with `21/63/126/252`d impact + causal `[t-4, t]` orthogonal pillar confluence + read-only greyed zero-OOS-leakage Watch Pool), 6-category filtering + prominent Event Definition Card (`事件规则定义摘要`), a persistent zero-remount Lightweight Charts target-symbol (`SPX` / `SMH` / `XLK` / baskets) historical trigger timeline + `21/63/126/252`-day return/MAE/MFE episode ledger backed by anti-OOS-oracle ETag-cached `GET /api/events/{event_id}/timeline`, a Protocol v2.1 Scorecard (with DSR, Bootstrap 95% CI, WFE `wfe_dev`/`wfe_oos`, disjoint Macro Cycle Breakdown, and MFE/Payoff/PF), an orthogonal hypothesis-family Agent Discovery Inbox (`Agent 挖掘收件箱`, `?view=inbox`) with explicit rejection reasons and 1-click human approval/publish, and a secondary slide-over rule editor drawer (`新建事件规则抽屉`) supporting `target_symbol` and `category`. Backend gates enforce Dev-only `< 2022-12-01` descriptive backtests, append-only SHA-256 hash-chained `event_trials` (Migration #18), two-stage Benjamini-Hochberg FDR + sealed OOS (`>= 2022-12-01`) `promotable`-locked `/publish` (HTTP `409` otherwise), and strictly read-only CLI tools (`tb event-backtest --spec`, `tb legacy check`).

## Sub-features

- `events-hub-radar-timeline` renders `section[aria-label="事件实验室概览"]` (`事件研究` + `事件研究视图切换` `生效雷达与详情` / `Agent 挖掘收件箱` + `新建事件`), `section[aria-label="生效事件雷达"]` (published active cards + orthogonal pillar confluence + read-only greyed watch pool), `aside[aria-label="事件列表"]` (with `div[role="group"][aria-label="事件分类筛选"]`), and `section[aria-label="事件工作区"]` whose default `标点图与记分卡` tab displays `section[aria-label="事件规则定义摘要"]`, persistent zero-remount `section[aria-label="目标标的历史触发时间轴"]` (`EventTimelineChart` + `div[aria-label="历次触发明细"]` + OOS truncation lock banner on unpromoted events), and `section[aria-label="回测记分卡"]` (DSR / Bootstrap 95% CI / WFE / Disjoint Cycle Breakdown / `21/63/126/252`d MFE & PF).
- `events-agent-inbox` switches to `section[aria-label="Agent 挖掘收件箱"]` (`?view=inbox`), grouping trials by orthogonal `hypothesis_family` (`article[aria-label="假设族 <family>"]`), showing hash-chain status, Simes/BH-FDR `q_value`, `AGENT` vs `HUMAN` actor badges, explicit `failure_reasons` for rejected hypotheses, and `查看标点图` / `批准挂出` actions for `promotable` candidates (never auto-publishing).
- `events-create-drawer` opens `aside[aria-label="新建事件规则抽屉"]` (`<Inspector variant="overlay">`) on `新建事件`, mounting `form[aria-label="事件规则表单"]` with `select[aria-label="目标标的"]` (`allowed_targets`), hard-threshold floor locks, forbidden-word prompt lint, and `Escape` dismissal.
- `events-timeline-anti-oracle` serves `GET /api/events/{event_id}/timeline` (HTTP `404` when `event_id` does not exist) with strict anti-OOS-oracle truncation (`oos_truncated: true`, strictly `< 2022-12-01`) whenever an event lacks a valid `promotable` trial, has a tampered hash chain, or has drifted `event_ref` dependencies; discloses full Dev + OOS history only for verified `promotable` or published legacy `v1.1` events.
- `events-trials-ledger-cli` appends immutable hash-chained trials via `POST /api/events/trials`, enforces `409` on unpromoted `POST /api/events/{id}/publish`, and runs offline read-only `tb event-backtest --spec` and `tb legacy check`.

## How to get to it (user POV)

- Click the `事件研究` link in `nav[aria-label="主导航"]` (or press hotkey `3`), or open `http://127.0.0.1:<port>/events` or `/events?view=inbox`.
- Call `GET /api/events`, `GET /api/events/radar`, `POST /api/events`, `GET /api/events/{id}/timeline`, `POST /api/events/{id}/backtest`, `GET /api/events/trials`, `POST /api/events/trials`, `POST /api/events/{id}/publish`, and `POST /api/events/{id}/unpublish` against the local FastAPI server.
- Read published active/inactive event cards on `/market` (`section[aria-label="宏观事件提示"]`).
- Run `tb event-backtest --spec <spec.json> [--as-of YYYY-MM-DD] --format json|md` or `tb legacy check [--dir <path>] --format json|md` in a terminal.

## Driving it with control-tb

Preconditions:

- Isolated instance is healthy via `.agents/skills/verify-tradingboard/scripts/control-tb doctor --run-id verify-1`.
- Write temporary event spec JSON files inside `/tmp/tb-verify-verify-1/` (never inside the git repo).
- Complete read-only `tb` CLI SHA256 checks **before** calling mutating `POST /api/events*` endpoints on the same `--run-id`.

- **Run read-only CLI backtest & legacy check first.** Save a declarative spec JSON to `/tmp/tb-verify-verify-1/spec.json` and run `.agents/skills/verify-tradingboard/scripts/control-tb cli --run-id verify-1 --save event-cli -- event-backtest --spec /tmp/tb-verify-verify-1/spec.json --format json`, then `legacy-check-cli -- legacy check --dir /tmp/tb-verify-verify-1/absent-legacy --format json`. Both exit `0` with valid `tb.*` envelopes and unchanged DB SHA256.
- **Inspect catalog, `allowed_targets`, and empty ledger.** Run `.agents/skills/verify-tradingboard/scripts/control-tb http --run-id verify-1 --save events-list /api/events` and `events-trials-empty /api/events/trials`. Both return HTTP `200`, `events_version == "v2.1"`, `allowed_targets` containing `SPX` and `SMH`, `oos_start == "2022-12-01"`, and `chain_valid == true`.
- **Verify Protocol v2 API lifecycle, timeline anti-oracle truncation & 409 publish block.** Post a draft event (`POST /api/events`), note `<id>`, and verify:
  1. `GET /api/events/<id>/timeline` returns HTTP `200` with `oos_truncated == true` and zero dates `>= 2022-12-01`.
  2. `POST /api/events/<id>/backtest` runs Dev `< 2022-12-01` descriptive backtest without writing `event_trials`.
  3. `POST /api/events/<id>/publish` returns HTTP `409` because no matching `v2.1` `promotable` trial exists.
  4. `POST /api/events/trials` with `actor: "agent"`, `mode: "explore"` appends hash-chained row `#1` and keeps `GET /api/events/trials` `chain_valid == true`.
- **Verify Events Hub UI (`1440×900`).** Open `<url>/events` in the `browser` subagent:
  1. Confirm `事件实验室概览`, `生效事件雷达`, `事件列表`, `目标标的历史触发时间轴` (with OOS truncation notice & `历次触发明细`), and `回测记分卡` render with 0 console/page/HTTP>=400 errors.
  2. Switch `div[role="group"][aria-label="事件研究视图切换"]` to `Agent 挖掘收件箱` (`?view=inbox`) and confirm the family card renders with `AGENT` badge, verdict, and rejection reasons.
  3. Click `新建事件` to open `aside[aria-label="新建事件规则抽屉"]`, confirm `select[aria-label="目标标的"]` lists `SPX`/`SMH`, and press `Escape` to close cleanly.
- **Proof.** Capture a screenshot of `/events` showing `生效事件雷达`, `目标标的历史触发时间轴`, and `回测记分卡` (or `Agent 挖掘收件箱`), and retain saved HTTP/CLI files after cleanup.

## Gotchas

- `POST /api/events`, `POST /api/events/{id}/backtest`, and `POST /api/events/trials` mutate the disposable SQLite DB; always finish read-only `tb` CLI SHA256 checks first, or use a separate `--run-id`.
- On the lightweight ~280-day synthetic verification DB ending `2026-11-27`, Dev `< 2022-12-01` has 0 observations (`oos_truncated: true`, `price_series: []`, `p_value: null`, `publish` returns `409`); prove multi-decade Dev/OOS disclosure & tamper fail-closed math via `backend/tests/test_events_timeline.py` and `backend/tests/test_events_trials.py`.
- `event_trials` is strictly append-only at the SQLite trigger layer; launch a fresh `--run-id` instead of trying to delete rows.
- Event condition `reading` values use logical catalog keys (`VIX`, `SPX_CAPE`, `SPX_ERP`, `AAA10Y`, `BAA_AAA`, `SECTOR_PE:SMH`, `SECTOR_REL_3M:SMH`, etc. from `GET /api/events` `catalog`), not raw SQLite prefixes or bare ETF tickers.
