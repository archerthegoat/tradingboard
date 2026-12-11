# Strategy verification engine & `target_exposure/1` (`事件研究 · 策略验证`)

Strategy verification extends Workbench 3 (`/events`, hotkey `3`) with a 4th segmented sub-tab **`策略验证` (`?view=strategies`)** while keeping the top bar strictly at 3 core workbenches (`市场` / `估值台` / `事件研究`). Backed by the pure-Python `strategy-v1.0` single-engine FSM, `strategy-proto-v1.0` verification protocol, Migration #19 `dividends` + `dividend_coverage`, and Migration #20 `strategies` + 4-trigger append-only `strategy_trials` ledger, it provides an immutable Strategy Spec Definition Card (with Merkle-locked upstream `event_ref` lineage and `data_tier` / `survivorship_unverified` gates), Stage A vs. Stage B identical-weight Reality Gap arithmetic waterfall and `>= 2.0×` break-even friction test, Benchmark A vs. exposure-matched Benchmark B scorecard (Lo 2002 HAC Sharpe, Politis–Romano 95% CI, Strategy DSR, 3 matched nulls + two-level FDR, 3-fold Purged WF, 4-window LOCO, `±20%` plateau, and Fresh-Tail OOS non-contradiction checks), a 6-window Crisis Anatomy table, two-step human confirmation for OOS peeks with server-enforced 4-way HTTP `409` locks, and a stateless read-only `target_exposure/1` signal contract (`PRAGMA query_only = ON`) shared byte-for-byte between HTTP `GET /api/strategies/{id}/signal` and CLI `tb strategy signal`.

## Sub-features

- `strategies-subtab-isolation` preserves strictly 3 links in `nav[aria-label="主导航"]` (`市场` / `估值台` / `事件研究`) and exposes the 4th sub-tab `策略验证` inside `div[role="group"][aria-label="事件研究视图切换"]`, routing to `/events?view=strategies` and lazy-loading `/api/strategies*` only when active.
- `strategies-spec-and-governance` renders `section[aria-label="策略验证引擎状态"]` (versions, FDR summary, 4-trigger `strategy_trials` hash-chain status), `aside[aria-label="策略列表"]`, `section[aria-label="策略规格定义卡"]` (`spec_hash`, `objective_enum`, `return_basis`, `data_tier`, `survivorship_unverified`, readable signal tree, Merkle-locked `event_ref` chips), server-enforced 4-way HTTP `409` lock notices, and inline `div[role="alertdialog"][aria-label="确认消耗策略血缘 OOS 额度"]` two-step confirmation before consuming a lineage OOS peek.
- `strategies-scorecard-reality-gap-crisis` renders the 5 detail sub-tabs inside `div[role="group"][aria-label="策略详情子视图"]`: `section[aria-label="双基准记分卡"]` (Benchmark A vs. Benchmark B, Lo 2002 HAC Sharpe, Politis–Romano CI, DSR, 3 nulls, WF, LOCO, plateau, Fresh-Tail OOS), `section[aria-label="Stage A 与 Stage B 及 Reality Gap"]` (SVG `img[aria-label="Reality Gap 算术瀑布图"]`, exact arithmetic residual `≤ 1e-12`, compounded table, break-even `>= 2.0×`), `section[aria-label="逐轮危机解剖表"]` (6 fixed crisis windows + `synthetic_tr` disclosure), `section[aria-label="实时只读信号契约预览"]`, and `section[aria-label="策略试验账本"]` + `section[aria-label="策略版本历史"]`.
- `strategies-live-signal-and-cli` serves bare `target_exposure/1` JSON on `GET /api/strategies/{id}/signal[?as_of=YYYY-MM-DD]` (`PRAGMA query_only = ON`, raw split-adjusted `split_adj_div_unadj` `atr_trail` reference stops, fail-closed `complete=false` → `sleeve_exposure=null, actionable=false` with closed `missing_reasons`) and exposes strictly read-only CLI `tb strategy backtest --spec <file>` (`tb.strategy.backtest/1`, Dev-only `< 2022-12-01 - embargo`) and `tb strategy signal --spec <id|hash|key|file>` (`tb.strategy.signal/1`, `data` byte-identical to HTTP `/signal`, exit `0` even on `complete=false`).
- `strategies-create-drawer` opens `aside[aria-label="新建声明式策略抽屉"]` (`<Inspector variant="overlay">`) on `新建策略` or `新建版本`, offering public ETF `strategy/1` starter templates, Merkle-locked verified upstream `event_ref` quick-inserts (`event_version` emitted as integer string without `"v"` prefix), JSON validation, and `Escape` dismissal.

## How to get to it (user POV)

- Click `事件研究` in `nav[aria-label="主导航"]` (or press hotkey `3`), then click `策略验证` in `div[role="group"][aria-label="事件研究视图切换"]`; or open `http://127.0.0.1:<port>/events?view=strategies` directly.
- Call `GET /api/strategies`, `POST /api/strategies`, `GET /api/strategies/trials`, `POST /api/strategies/trials`, `POST /api/strategies/{id}/promote`, `POST /api/strategies/{id}/unpublish`, and `GET /api/strategies/{id}/signal[?as_of=YYYY-MM-DD]` against the isolated FastAPI server.
- Run `tb strategy backtest --spec <strategy.json> [--as-of YYYY-MM-DD] --format json|md` or `tb strategy signal --spec <id|hash|key|file> [--as-of YYYY-MM-DD] --format json|md` in a terminal.

## Driving it with control-tb

Preconditions:

- Isolated instance is healthy via `.agents/skills/verify-tradingboard/scripts/control-tb doctor --run-id verify-1` (the synthetic DB seeds 2,000 trading days of `SPY` bars `2019–2026`, contiguous quarterly `SPY` `dividends` + `dividend_coverage`, `US3M` `series_points`, and pre-seeded strategy `#1` `synth_spy_sma50_tr`).
- Write any temporary `strategy/1` JSON files inside `/tmp/tb-verify-verify-1/` (never inside the git repo).
- Complete read-only `tb` CLI SHA256 invariance checks **before** calling mutating `POST /api/strategies*` endpoints on the same `--run-id`.

- **Verify read-only Strategy HTTP endpoints & `target_exposure/1`.** Run:
  1. `.agents/skills/verify-tradingboard/scripts/control-tb http --run-id verify-1 --save strategies-list /api/strategies` (`engine_version == "strategy-v1.0"`, `protocol_version == "strategy-proto-v1.0"`, `chain_valid == true`, `items` contains `synth_spy_sma50_tr`).
  2. `.agents/skills/verify-tradingboard/scripts/control-tb http --run-id verify-1 --save strategies-trials /api/strategies/trials` (`chain_valid == true`).
  3. `.agents/skills/verify-tradingboard/scripts/control-tb http --run-id verify-1 --save strategy-signal-live /api/strategies/1/signal` (`schema_version == "target_exposure/1"`, `complete == true`, `return_basis == "total_return"`, `sleeve_exposure == 1.0`, `legs[0].symbol == "SPY"`, `legs[0].state.code == "active_full"`, `legs[0].reference_stop.price_basis_enum.code == "split_adj_div_unadj"`).
  4. `.agents/skills/verify-tradingboard/scripts/control-tb http --run-id verify-1 --save strategy-signal-failclosed '/api/strategies/1/signal?as_of=2019-04-01'` (HTTP `200`, `complete == false`, `sleeve_exposure == null`, `actionable == false`, non-empty `missing_reasons`).
- **Verify read-only `tb strategy` CLI & HTTP byte-identical parity.** Save a `strategy/1` spec JSON to `/tmp/tb-verify-verify-1/strategy-spec.json` and run:
  1. `.agents/skills/verify-tradingboard/scripts/control-tb cli --run-id verify-1 --save strategy-backtest-cli -- strategy backtest --spec /tmp/tb-verify-verify-1/strategy-spec.json --format json` (exit `0`, `schema_version == "tb.strategy.backtest/1"`, `data.verdict == "descriptive"`, `data.dev_end < "2022-12-01"`, DB SHA256 unchanged).
  2. `.agents/skills/verify-tradingboard/scripts/control-tb cli --run-id verify-1 --save strategy-signal-cli -- strategy signal --spec 1 --format json` (exit `0`, `schema_version == "tb.strategy.signal/1"`, canonical JSON of `data` is byte-identical to `GET /api/strategies/1/signal`, DB SHA256 unchanged).
  3. `.agents/skills/verify-tradingboard/scripts/control-tb cli --run-id verify-1 --save strategy-signal-fc-cli -- strategy signal --spec 1 --as-of 2019-04-01 --format json` (exit `0`, `data.complete == false`, `data.sleeve_exposure == null`, `data.actionable == false`, DB SHA256 unchanged).
- **Verify Strategy API lifecycle & 409 guards (after read-only CLI checks).**
  1. Run `.agents/skills/verify-tradingboard/scripts/control-tb http --run-id verify-1 --method POST --expect-status 409 --save strategy-promote-409 /api/strategies/1/promote` (confirm HTTP `409` because no `promotable` ledger trial exists).
  2. Run `.agents/skills/verify-tradingboard/scripts/control-tb http --run-id verify-1 --method POST --expect-status 200 --save strategy-explore --json '{"strategy_id":1,"mode":"explore","actor":"human"}' /api/strategies/trials` → returns HTTP `200`, appends row `#1` to `strategy_trials`, keeps `GET /api/strategies/trials` `chain_valid == true`, and populates `reality_gap_dev`, `dev_benchmark`, and `crisis_anatomy` inside `trial.report` (and `strategy.latest_report`).
- **Verify `/events?view=strategies` UI in live browser (`1440×900`).** Open `<url>/events?view=strategies` in the `browser` subagent (`Model: "flash"`):
  1. Confirm `nav[aria-label="主导航"]` still has strictly 3 workbench links (`市场` / `估值台` / `事件研究`).
  2. Confirm `策略验证引擎状态` shows `strategy-v1.0`, `strategy-proto-v1.0`, and `strategy_trials 4 触发器哈希链完整`; `策略列表` lists `synth_spy_sma50_tr`; `策略规格定义卡` renders `SPY close > SMA(50)` and `atr_trail (3×ATR(14))`.
  3. Switch across all 5 sub-tabs (`记分卡与双基准`, `Stage A/B 与 Reality Gap`, `逐轮危机解剖`, `实时信号 (target_exposure/1)`, `试验账本 (<N>)`), checking the active live `target_exposure/1` signal card (`complete=true`, `100.0%` `SPY` leg, non-null raw-price `split_adj_div_unadj` `atr_trail` stop), historical `as_of` fail-closed replay (`2019-04-01` → `失败闭环告警`), and opening/closing `新建声明式策略抽屉`.
  4. Confirm 0 console errors, 0 page errors, and 0 unexpected HTTP `>= 400` network responses.
- **Proof.** Capture a screenshot of `/events?view=strategies` and confirm all saved HTTP/CLI evidence files remain on disk after `control-tb cleanup --run-id verify-1`.

## Gotchas

- `POST /api/strategies`, `POST /api/strategies/trials`, `POST /api/strategies/{id}/promote`, and `POST /api/strategies/{id}/unpublish` mutate the disposable DB; always run read-only `tb strategy` CLI SHA256 checks first (or use a separate `--run-id`).
- `strategy_trials` is strictly append-only via 4 SQLite triggers (`no_update` / `no_delete` / `family_immutable` / `append_only_insert`); launch a fresh `--run-id` instead of attempting to modify or delete rows.
- `tb strategy signal --spec <id|hash|key|file>` exits with code `0` even when `complete == false` (fail-closed `sleeve_exposure: null, actionable: false`); only malformed `--spec` / `--as-of` or missing DB returns exit code `1`.
- Never fabricate broker/account/order fields or local absolute paths inside `strategy/1` specs; the backend rejects forbidden order/broker tokens in `key`/`name`/`description` with HTTP `422`.
