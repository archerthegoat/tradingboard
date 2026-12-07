# Events lab & Protocol v2 ledger

Events lab (Page 7, `/events`) and the declarative event engine (`events_version: "v2.0"`) provide a zero-lookahead JSON event builder, a Dev-only descriptive backtester (`< 2022-12-01` cutoff on `POST /api/events/{id}/backtest` and `tb event-backtest`), an append-only tamper-evident `event_trials` ledger (`GET/POST /api/events/trials`, Migration #18 with 4 SQLite triggers, SHA-256 hash chain, and 64-level JSON depth bound), two-stage Benjamini-Hochberg FDR + sealed OOS (`>= 2022-12-01`) promotion gate locking `POST /api/events/{id}/publish` (HTTP `409` unless a matching `v2.0` `promotable` ledger trial exists), read-only preservation of legacy published `v1.1` rows, and strictly read-only CLI tools (`tb event-backtest --spec` and `tb legacy check`).

## Sub-features

- `events-ui-lab` renders Page 7 (`/events`, hotkey `7`) with `section[aria-label="事件实验室概览"]`, `aside[aria-label="事件列表"]` (status filter `事件状态筛选` + `input[aria-label="筛选事件"]`), `section[aria-label="事件工作区"]` (`input[aria-label="假设族"]`, action buttons `运行回测` / `探索试验` / `晋升检验` / `挂到总览` / `撤下`, and 4 workspace tabs `回测记分卡` / `试验账本` / `定义` / `版本`), and `form[aria-label="事件规则表单"]` via `新建事件`.
- `events-catalog-dev-backtest` lists `events_version: "v2.0"`, the allowed reading/state catalog, and stored events via `GET /api/events`, creates drafts via `POST /api/events`, and runs Dev-only (`< 2022-12-01`) descriptive backtests via `POST /api/events/{id}/backtest` without writing `event_trials` or peeking OOS.
- `events-trials-ledger` appends immutable hash-chained `explore` / `promote_check` trials via `POST /api/events/trials`, verifies chain integrity (`chain_valid: true`, `events_version: "v2.0"`, `oos_start: "2022-12-01"`) via `GET /api/events/trials`, and enforces `promotable`-locked `POST /api/events/{id}/publish` (HTTP `409` when unpromoted/failing) and `POST /api/events/{id}/unpublish`.
- `events-cli-backtest` runs offline Dev-cutoff point-in-time backtests via `tb event-backtest --spec <file>` (`schema_version == "tb.event_backtest/1"`, `stability == "experimental"`) without writing to SQLite.
- `events-legacy-check` checks optional local historical archives strictly in read-only mode (`mode=ro`) via `tb legacy check --dir <path>` and degrades cleanly when absent.

## How to get to it (user POV)

- Click the `事件实验室` link in `nav[aria-label="主导航"]` (or press hotkey `7`), or open `http://127.0.0.1:<port>/events`.
- Call `GET /api/events`, `POST /api/events`, `POST /api/events/{id}/backtest`, `GET /api/events/trials`, `POST /api/events/trials`, `POST /api/events/{id}/publish`, and `POST /api/events/{id}/unpublish` against the local FastAPI server.
- Read published active/inactive event cards in `section[aria-label="宏观事件提示"]` on `/overview` (backed by `GET /api/screens/market` `event_prompts`).
- Run `tb event-backtest --spec <spec.json> [--as-of YYYY-MM-DD] --format json|md` or `tb legacy check [--dir <path>] --format json|md` in a terminal.

## Driving it with control-tb

Preconditions:

- Isolated instance is healthy via `.agents/skills/verify-tradingboard/scripts/control-tb doctor --run-id verify-1`.
- Write temporary event spec JSON files inside `/tmp/tb-verify-verify-1/` (never inside the git repo).
- Complete read-only `tb` CLI SHA256 checks **before** calling mutating `POST /api/events*` endpoints on the same `--run-id`.

- **Run read-only CLI backtest & legacy check first.** Save a declarative spec JSON to `/tmp/tb-verify-verify-1/spec.json` and run `.agents/skills/verify-tradingboard/scripts/control-tb cli --run-id verify-1 --save event-cli -- event-backtest --spec /tmp/tb-verify-verify-1/spec.json --format json`, then `.agents/skills/verify-tradingboard/scripts/control-tb cli --run-id verify-1 --save legacy-check-cli -- legacy check --dir /tmp/tb-verify-verify-1/absent-legacy --format json`. Both exit `0`, report `schema_version == "tb.event_backtest/1"` / `"tb.legacy.check/1"`, and leave the disposable DB SHA256 unchanged.
- **Inspect catalog & empty ledger.** Run `.agents/skills/verify-tradingboard/scripts/control-tb http --run-id verify-1 --save events-list /api/events` and `.agents/skills/verify-tradingboard/scripts/control-tb http --run-id verify-1 --save events-trials-empty /api/events/trials`. Both exit `0`, HTTP `200`, `events_version == "v2.0"`, `oos_start == "2022-12-01"`, and `chain_valid == true`.
- **Load `/events` UI & create/test a draft rule.** Open `<url>/events` in the `browser` subagent. Confirm `section[aria-label="事件实验室概览"]` and `aside[aria-label="事件列表"]` render with zero console errors. Click the `新建事件` button inside `section[aria-label="事件实验室概览"]` to mount `form[aria-label="事件规则表单"]` (including `input[aria-label="最少独立轮次"]` defaulting to `4`).
- **Verify Protocol v2 API lifecycle & hard-gate 409 block.** Post a draft event via `control-tb http --run-id verify-1 --method POST --expect-status 200 --save event-create --json '{"key":"verify_vix_spike","name":"验证高波测试","rationale":"测试 Protocol v2 门控与不可变账本","conditions":[{"kind":"value","reading":"VIX","op":"ge","threshold":50.0}],"gate":{"metric":"return","direction":"better","primary_horizon":63,"min_samples":100,"min_spread_pp":1.5,"min_independent_episodes":4},"prompt_active":"高波区间","prompt_inactive":"正常区间","invalidation_conditions":["VIX 回落至 50 下方"]}' /api/events`. Note the returned `id`, then run:
  1. `control-tb http --run-id verify-1 --method POST --expect-status 200 --save event-backtest /api/events/<id>/backtest` (Dev `< 2022-12-01` descriptive backtest; does not write `event_trials`).
  2. `control-tb http --run-id verify-1 --method POST --expect-status 409 --save event-publish-409 /api/events/<id>/publish` (HTTP `409` because no matching `v2.0` `promotable` trial exists).
  3. `control-tb http --run-id verify-1 --method POST --expect-status 200 --save event-trial-explore --json '{"event_id":<id>,"hypothesis_family":"verify_vol_spike","mode":"explore"}' /api/events/trials` (appends hash-chained row `#1` to `event_trials`).
  4. `control-tb http --run-id verify-1 --save events-trials-after /api/events/trials` (`chain_valid == true`, `len(trials) >= 1`; on the lightweight synthetic fixture where Dev `< 2022-12-01` has 0 observations, `p_value` is `null` so `fdr_m_families == 0` is expected).
- **Verify UI Scorecard & Trial Ledger tabs.** Reload `<url>/events` in the `browser` subagent, select `verify_vix_spike` in `aside[aria-label="事件列表"]`, verify `section[aria-label="事件工作区"]` displays `回测记分卡`, and switch `div[role="group"][aria-label="事件工作区视图"]` to `试验账本` to confirm `section[aria-label="试验账本"]` displays the appended trial row with chain-valid badge and zero console errors.
- **Proof.** Capture a screenshot of `/events` showing `事件实验室概览`, `事件列表`, and `试验账本` (or `回测记分卡`), and retain `<evidence_dir>/http/events-list.json`, `event-publish-409.json`, `event-trial-explore.json`, `events-trials-after.json`, plus `<evidence_dir>/cli/event-cli.txt` and `legacy-check-cli.txt` after cleanup.

## Gotchas

- `POST /api/events`, `POST /api/events/{id}/backtest`, and `POST /api/events/trials` intentionally write to the isolated disposable SQLite DB (`events` / `event_trials` tables); always run read-only `tb` CLI SHA256 checks BEFORE mutating `/api/events*`, or use a separate `--run-id`.
- `POST /api/events/{id}/backtest` and `tb event-backtest` enforce the strict Dev cutoff (`< 2022-12-01`) so exploratory checks never peek at sealed OOS (`>= 2022-12-01`); because the lightweight synthetic DB spans ~280 business days ending `2026-11-27`, synthetic Dev samples are intentionally empty (`0` triggered days, `p_value == null`, `fdr_m_families == 0`) and `POST /api/events/{id}/publish` deterministically returns HTTP `409` — prove full Protocol v2 passing/promotion math via `backend/tests/test_events_trials.py`.
- When the event list is empty, two `新建事件` buttons appear (`section[aria-label="事件实验室概览"]` and the empty-state card in `section[aria-label="事件工作区"]`); scope browser clicks to `section[aria-label="事件实验室概览"]`.
- Hard gate minimums (`min_samples >= 100`, `min_spread_pp >= 1.5`, `primary_horizon >= 63`, `min_independent_episodes >= 4`) cannot be loosened via API or CLI payloads; attempts to pass weaker thresholds are rejected with HTTP `422` / CLI exit `1`.
- `event_trials` is strictly append-only at the SQLite trigger layer (`UPDATE` / `DELETE` / `INSERT OR REPLACE` / explicit `id` / broken `prev_row_hash` are blocked); never attempt to reset or delete rows inside an active DB—launch a fresh `--run-id` instead.
- `tb legacy check` does not accept `--db`; `control-tb cli` automatically skips appending `--db` for `legacy check` while still asserting the isolated DB SHA256 stays unchanged.
- Event condition `reading` values use logical catalog keys (`VIX`, `VIX9D`, `VIX3M`, `SKEW`, `DXY`, etc. as returned by `GET /api/events` `catalog`), not internal SQLite `CBOE_*` storage prefixes.
