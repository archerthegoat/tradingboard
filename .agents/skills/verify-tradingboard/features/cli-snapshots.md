# CLI snapshots & envelopes

CLI snapshots expose deterministic, strictly read-only JSON and Markdown outputs across all 18 `tb` (`python -m app.cli`) subcommands (`snapshot {market,breadth,volatility,sectors,holdings}`, `momentum scan`, `valuation {facts,calc}`, `valuation dossier {list,get,history,validate}`, `event-backtest`, `strategy {backtest,signal}`, `legacy check`, `warm`, and `schema`) with versioned `tb.<cmd>/1` envelopes, `envelope_version: "1.0"`, `stability` labels, and dual `{code, label}` `*_enum` fields so external workflows and operators can consume TradingBoard facts reliably without opening a browser.

## Sub-features

- `cli-envelope` emits standard JSON envelopes (`schema_version` starting with `tb.`, `envelope_version: "1.0"`, `stability: "stable" | "experimental"`, `command`, `as_of`, `generated_at`, `data` enriched with `*_enum` dual `{code, label}` objects, `warnings`) across all 17 enveloped subcommands (`tb schema list` also emits `tb.schema/1`, while `tb schema <cmd>` emits a raw Draft 2020-12 JSON Schema with `$schema` and `$id`).
- `cli-markdown` renders readable Markdown reports with `--format md`; `tb snapshot market --format md` excludes retired `现金不低于` and prescriptive `保持保守` / `可以主动做` text.
- `cli-schema-warm` serves offline Draft 2020-12 CLI contracts via `tb schema list` / `tb schema <cmd>` (no DB required) and warms the isolated server's in-process screen cache via `tb warm --base <isolated_url>` (no DB write).
- `cli-readonly` leaves the target SQLite file byte-identical (SHA256 unchanged) across every subcommand.
- `cli-missing-db` exits with code `1` and an actionable stderr message (`tb: error: ...`) without creating a new DB file when `--db` points to a nonexistent path.

## How to get to it (user POV)

- Run `cd backend && uv run tb snapshot {market|breadth|volatility|sectors|holdings} [--as-of YYYY-MM-DD] [--etf SYM1,SYM2] [--format json|md] [--db <path>]`.
- Run `cd backend && uv run tb momentum scan [--top N] [--sector-scope ...] [--only-pullback] [--require-positive-net-income] [--min-revenue-yoy ...] [--min-gross-margin ...] [--max-ttm-pe ...] [--as-of YYYY-MM-DD] [--format json|md] [--db <path>]`.
- Run `cd backend && uv run tb valuation facts [--symbols ...] [--model-override SYM=cycle] [--format json|md] [--db <path>]` or `tb valuation calc --spec <file> [--as-of YYYY-MM-DD] [--format json|md] [--db <path>]`.
- Run `cd backend && uv run tb valuation dossier {list|get <SYM>|history <SYM>|validate --file <json>} [--format json|md] [--db <path>]`.
- Run `cd backend && uv run tb event-backtest --spec <file> [--as-of YYYY-MM-DD] [--format json|md] [--db <path>]`.
- Run `cd backend && uv run tb strategy backtest --spec <file> [--as-of YYYY-MM-DD] [--format json|md] [--db <path>]` or `tb strategy signal --spec <id|hash|key|file> [--as-of YYYY-MM-DD] [--format json|md] [--db <path>]`.
- Run `cd backend && uv run tb legacy check [--dir <path>] [--format json|md]`.
- Run `cd backend && uv run tb warm --base http://127.0.0.1:<port> [--timeout 120] [--format json|md]`.
- Run `cd backend && uv run tb schema list [--format json|md]` or `tb schema <cmd> [--format json|md]`.
- Equivalent module invocation: `cd backend && uv run python -m app.cli ...`.

## Driving it with control-tb

Preconditions:

- Isolated disposable DB and server exist via `.agents/skills/verify-tradingboard/scripts/control-tb launch --run-id verify-1 --port 0` (no browser required).

- **Market JSON & Markdown.** Run `.agents/skills/verify-tradingboard/scripts/control-tb cli --run-id verify-1 --save cli-market-json -- snapshot market --format json` and `.agents/skills/verify-tradingboard/scripts/control-tb cli --run-id verify-1 --save cli-market-md -- snapshot market --format md`. Both exit `0`; JSON contains `schema_version == "tb.market/1"`, `envelope_version == "1.0"`, `stability == "stable"`, `command == "snapshot market"`, non-null `as_of`, `*_enum` fields, and `data.environment` without `cash_floor`; Markdown omits `现金不低于`, `保持保守`, and `可以主动做`; DB SHA256 is unchanged.
- **Breadth, Volatility, Sectors, Holdings, Momentum, Valuation, and Dossier List JSON.** Run `control-tb cli --run-id verify-1 --save <name> -- <subcommand> --format json` for `snapshot breadth`, `snapshot volatility`, `snapshot sectors`, `snapshot holdings`, `momentum scan` (`stability == "experimental"`), `valuation facts`, and `valuation dossier list`. All exit `0` with `envelope_version == "1.0"`, `schema_version` starting with `tb.`, and unchanged DB SHA256 (`valuation dossier list` returns `items: []` and `as_of: null` on a fresh synthetic DB with zero dossiers).
- **Stateless Calc, Dossier Validate/Get/History, Event Backtest, and Legacy Check JSON.** Run:
  - `control-tb cli --run-id verify-1 --save cli-val-calc -- valuation calc --spec <val_spec.json> --format json` (exit `0`, `schema_version == "tb.valuation.calc/1"`).
  - `control-tb cli --run-id verify-1 --save cli-dossier-validate -- valuation dossier validate --file <dossier.json> --format json` (exit `0`, `schema_version == "tb.valuation.dossier.validate/1"`, live recomputed targets & triggers, unchanged DB SHA256).
  - `control-tb cli --run-id verify-1 --save cli-dossier-get-empty -- valuation dossier get STOCK_GROWTH --format json` and `-- valuation dossier history STOCK_GROWTH --format json` (on a fresh synthetic DB with zero published dossiers, both exit `1` with `tb: error: ...` and unchanged DB SHA256; after publishing a synthetic dossier via `control-tb http --run-id verify-1 --method PUT --expect-status 201 --json @<dossier.json> /api/valuation/dossiers/STOCK_GROWTH`, both exit `0` with `schema_version == "tb.valuation.dossier.get/1"` and `"tb.valuation.dossier.history/1"`).
  - `control-tb cli --run-id verify-1 --save cli-event-bt -- event-backtest --spec <ev_spec.json> --format json` (`stability == "experimental"`) and `legacy check --dir /tmp/tb-verify-verify-1/absent-legacy --format json` (both exit `0` with valid `tb.<cmd>/1` envelopes and unchanged DB SHA256).
  - `control-tb cli --run-id verify-1 --save cli-strategy-bt -- strategy backtest --spec <strategy_spec.json> --format json` (exit `0`, `schema_version == "tb.strategy.backtest/1"`, `stability == "experimental"`, `data.verdict == "descriptive"`, `data.dev_end < "2022-12-01"`, unchanged DB SHA256).
  - `control-tb cli --run-id verify-1 --save cli-strategy-sig -- strategy signal --spec 1 --format json` (exit `0`, `schema_version == "tb.strategy.signal/1"`, `data` byte-identical canonical JSON to `GET /api/strategies/1/signal`, unchanged DB SHA256) and `-- strategy signal --spec 1 --as-of 2019-04-01 --format json` (exit `0`, fail-closed `data.complete == false`, `data.sleeve_exposure == null`, `data.actionable == false`, unchanged DB SHA256).
- **Schema & Warm checks.** Run:
  - `.agents/skills/verify-tradingboard/scripts/control-tb cli --run-id verify-1 --save cli-schema-list -- schema list --format json` (`schema_version == "tb.schema/1"`, 18 registered commands).
  - `.agents/skills/verify-tradingboard/scripts/control-tb cli --run-id verify-1 --save cli-schema-market -- schema market --format json` (raw Draft 2020-12 JSON Schema with `$schema` and `$id`).
  - `.agents/skills/verify-tradingboard/scripts/control-tb cli --run-id verify-1 --save cli-warm -- warm --format json` (`control-tb cli` automatically injects `--base <isolated_url>` and refuses any `--base` URL other than this run's own isolated server; returns `schema_version == "tb.warm/1"`, `data.ok == true`, and unchanged DB SHA256).
- **Missing DB negative path.** Run `.agents/skills/verify-tradingboard/scripts/control-tb cli --run-id verify-1 --save cli-missing-db -- snapshot market --db /tmp/tb-verify-does-not-exist.sqlite`. Exit code is `1`, stderr starts with `tb: error:`, and `/tmp/tb-verify-does-not-exist.sqlite` is NOT created on disk.
- **Proof.** Retain all saved `<evidence_dir>/cli/*.txt` transcripts and confirm they still exist after `control-tb cleanup --run-id verify-1`.

## Gotchas

- `control-tb cli` automatically skips appending `--db` for the 3 non-DB commands (`legacy check`, `warm`, and `schema`); for `warm`, it auto-injects `--base <isolated_url>` when omitted and refuses any explicit `--base` URL that does not match this run's own isolated server (blocking port `4200`, `make dev-backend` port `8000`, non-loopback hosts, and `argparse` `--b*` abbreviations).
- `control-tb cli` validates every path-bearing CLI option (`--db`, `--dir`, `--panel`, `--workstation`, `--legacy-panel`, `--legacy-workstation`, `--spec`, `--file`, `--symbols-file`) and rejects `argparse` prefix abbreviations pointing into `data/` or `tradingboard.sqlite`, while pinning `TRADINGBOARD_LEGACY_DIR` to an absent directory inside `/tmp/tb-verify-<run_id>/` and clearing `TRADINGBOARD_LEGACY_PANEL`/`TRADINGBOARD_LEGACY_WORKSTATION` and proxy env vars.
- `tb valuation calc` only opens SQLite when `--spec` requires DB hydration (for example passing `symbol` without inline price/per-share fundamentals); fully self-contained specs run without touching a DB.
- `tb schema <cmd> --format json` outputs a raw Draft 2020-12 JSON Schema (`$schema`, `$id`, `properties`) rather than the `tb.<cmd>/1` envelope, whereas `tb schema list --format json` outputs the `tb.schema/1` envelope.
- Invalid CLI flags exit with code `2` (argparse); runtime, DB, or spec validation errors exit with code `1`.
