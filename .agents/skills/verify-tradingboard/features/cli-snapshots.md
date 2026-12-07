# CLI snapshots & envelopes

CLI snapshots expose deterministic, strictly read-only JSON and Markdown outputs across all 10 `tb` (`python -m app.cli`) subcommands so external workflows and operators can consume TradingBoard facts without starting a server or opening a browser.

## Sub-features

- `cli-envelope` emits standard JSON envelopes (`schema_version`, `command`, `as_of`, `generated_at`, `data`, `warnings`) across `snapshot {market,breadth,volatility,sectors,holdings}`, `momentum scan`, `valuation {facts,calc}`, `event-backtest`, and `legacy check`.
- `cli-markdown` renders readable Markdown reports with `--format md` and excludes retired `现金不低于` text.
- `cli-readonly` leaves the target SQLite file byte-identical (SHA256 unchanged) across every subcommand.
- `cli-missing-db` exits with code `1` and an actionable stderr message (`tb: error: ...`) without creating a new DB file when `--db` points to a nonexistent path.

## How to get to it (user POV)

- Run `cd backend && uv run tb snapshot {market|breadth|volatility|sectors|holdings} [--format json|md] [--db <path>]`.
- Run `cd backend && uv run tb momentum scan [--top N] [--format json|md] [--db <path>]`.
- Run `cd backend && uv run tb valuation facts [--symbols ...] [--model-override ...] [--format json|md] [--db <path>]`.
- Run `cd backend && uv run tb valuation calc --spec <file> [--format json|md] [--db <path>]`.
- Run `cd backend && uv run tb event-backtest --spec <file> [--as-of YYYY-MM-DD] [--format json|md] [--db <path>]`.
- Run `cd backend && uv run tb legacy check [--dir <path>] [--format json|md]`.
- Equivalent module invocation: `cd backend && uv run python -m app.cli ...`.

## Driving it with control-tb

Preconditions:

- Isolated disposable DB exists via `.agents/skills/verify-tradingboard/scripts/control-tb launch --run-id verify-1` (no browser required).

- **Market JSON & Markdown.** Run `.agents/skills/verify-tradingboard/scripts/control-tb cli --run-id verify-1 --save cli-market-json -- snapshot market --format json` and `-- snapshot market --format md`. Both exit `0`, JSON contains `schema_version == "1.0"`, `command == "snapshot market"`, non-null `as_of`, `data.environment` without `cash_floor`, Markdown omits `现金不低于`, and DB SHA256 is unchanged.
- **Breadth, Volatility, Sectors, Holdings, Momentum, Valuation JSON.** Run `control-tb cli --run-id verify-1 --save <name> -- <subcommand> --format json` for `snapshot breadth`, `snapshot volatility`, `snapshot sectors`, `snapshot holdings`, `momentum scan`, and `valuation facts`. All exit `0` with valid envelopes, non-null `as_of`, and unchanged DB SHA256.
- **Stateless Calc, Event Backtest, and Legacy Check JSON.** Run `valuation calc --spec <val_spec.json>`, `event-backtest --spec <ev_spec.json>`, and `legacy check --dir /tmp/tb-verify-verify-1/absent-legacy` with `--format json`. All exit `0` with valid envelopes and unchanged DB SHA256.
- **Missing DB negative path.** Run `.agents/skills/verify-tradingboard/scripts/control-tb cli --run-id verify-1 --save cli-missing-db -- snapshot market --db /tmp/tb-verify-does-not-exist.sqlite`. Exit code is `1`, stderr starts with `tb: error:`, and `/tmp/tb-verify-does-not-exist.sqlite` is NOT created on disk.
- **Proof.** Retain all saved `<evidence_dir>/cli/*.txt` transcripts and confirm they still exist after `control-tb cleanup --run-id verify-1`.

## Gotchas

- `control-tb cli` automatically appends `--db <disposable_db>` unless `--db` is already present or the subcommand is `legacy check`; always pass explicit `--db` when testing missing-DB errors.
- `control-tb cli` rejects any `--db` path pointing inside `data/` or named `tradingboard.sqlite` so verification can never touch the live database.
- Invalid CLI flags exit with code `2` (argparse); runtime, DB, or spec validation errors exit with code `1`.
