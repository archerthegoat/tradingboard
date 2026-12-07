# Declarative event backtest

Declarative event backtest provides a zero-lookahead JSON event engine (`v1.0`) with REST lifecycle endpoints (`/api/events`), hard statistical publishing gates (default ≥100 samples, ≥1.5pp median spread, ≥63d horizon that cannot be loosened), transitive `event_ref` version pinning, overview prompt integration (`GET /api/screens/market` `event_prompts`), and strictly read-only CLI tools (`tb event-backtest --spec` and `tb legacy check`).

## Sub-features

- `events-catalog` lists `events_version: "v1.0"`, the allowed reading/state catalog, and stored events via `GET /api/events`.
- `events-lifecycle-gate` creates draft events via `POST /api/events`, runs point-in-time historical backtests via `POST /api/events/{id}/backtest`, blocks publishing with HTTP `409` when draft/untested or failing the hard gate, and unpublishes via `POST /api/events/{id}/unpublish`.
- `events-cli-backtest` runs offline point-in-time backtests via `tb event-backtest --spec <file>` without writing to SQLite.
- `events-legacy-check` checks optional local historical archives strictly in read-only mode (`mode=ro`) via `tb legacy check --dir <path>` and degrades cleanly when absent.

## How to get to it (user POV)

- Call `GET /api/events`, `POST /api/events`, `POST /api/events/{id}/backtest`, `POST /api/events/{id}/publish`, and `POST /api/events/{id}/unpublish` against the local FastAPI server.
- Read published active/inactive event cards in `section[aria-label="宏观事件提示"]` on `/overview` (backed by `GET /api/screens/market` `event_prompts`).
- Run `tb event-backtest --spec <spec.json> [--as-of YYYY-MM-DD] --format json|md` or `tb legacy check [--dir <path>] --format json|md` in a terminal.

## Driving it with control-tb

Preconditions:

- Isolated instance is healthy via `.agents/skills/verify-tradingboard/scripts/control-tb doctor --run-id verify-1`.
- Write temporary event spec JSON files inside `/tmp/tb-verify-verify-1/` (never inside the git repo).

- **Inspect catalog.** Run `.agents/skills/verify-tradingboard/scripts/control-tb http --run-id verify-1 --save events-list /api/events`. Exit code `0`, HTTP `200`, `events_version == "v1.0"`, and `catalog` contains 100+ declared readings/states.
- **Create, backtest, and verify hard-gate 409 block.** Post a draft event with `control-tb http --run-id verify-1 --method POST --expect-status 200 --save event-create --json '{"key":"verify_vix_spike","name":"验证高波测试","rationale":"测试硬门槛拦截","conditions":[{"kind":"value","reading":"VIX","op":"ge","threshold":50.0}],"gate":{"metric":"return","direction":"better","primary_horizon":63,"min_samples":100,"min_spread_pp":1.5},"prompt_active":"高波区间","prompt_inactive":"正常区间","invalidation_conditions":["VIX 回落至 50 下方"]}' /api/events`. Note the returned `id`, run `control-tb http --run-id verify-1 --method POST --expect-status 200 --save event-backtest /api/events/<id>/backtest`, then run `control-tb http --run-id verify-1 --method POST --expect-status 409 --save event-publish-409 /api/events/<id>/publish`. Confirm HTTP `409` blocks publishing because the synthetic sample fails the ≥100 sample / ≥1.5pp hard gate.
- **Run read-only CLI backtest.** Save a declarative spec JSON to `/tmp/tb-verify-verify-1/spec.json` and run `.agents/skills/verify-tradingboard/scripts/control-tb cli --run-id verify-1 --save event-cli -- event-backtest --spec /tmp/tb-verify-verify-1/spec.json --format json`. Exit code `0`, JSON envelope has `command == "event-backtest"`, `data.report` contains 5/21/63d `horizons`, `gate`, and `overfitting_warnings` (mirrored into top-level `warnings`), and DB SHA256 is unchanged.
- **Run read-only legacy check.** Run `.agents/skills/verify-tradingboard/scripts/control-tb cli --run-id verify-1 --save legacy-check-cli -- legacy check --dir /tmp/tb-verify-verify-1/absent-legacy --format json`. Exit code `0`, JSON envelope has `command == "legacy check"`, reports absent optional archive cleanly without creating files, and leaves the disposable DB SHA256 unchanged.
- **Proof.** Retain `<evidence_dir>/http/events-list.json`, `event-create.json`, `event-publish-409.json`, and `<evidence_dir>/cli/event-cli.txt` + `legacy-check-cli.txt` after cleanup.

## Gotchas

- `POST /api/events` and `POST /api/events/{id}/backtest` intentionally write to the isolated disposable SQLite DB (`events` table); run read-only `tb` CLI SHA256 checks BEFORE mutating `/api/events`, or use a separate `--run-id` when testing stateful event lifecycle endpoints.
- Hard gate minimums (`min_samples >= 100`, `min_spread_pp >= 1.5`, `primary_horizon >= 63`) cannot be loosened via API or CLI payloads; attempts to pass weaker thresholds are rejected with HTTP `422` / CLI exit `1`.
- `tb legacy check` does not accept `--db`; `control-tb cli` automatically skips appending `--db` for `legacy check` while still asserting the isolated DB SHA256 stays unchanged.
- Event condition `reading` values use logical catalog keys (`VIX`, `VIX9D`, `VIX3M`, `SKEW`, `DXY`, etc. as returned by `GET /api/events` `catalog`), not internal SQLite `CBOE_*` storage prefixes.
