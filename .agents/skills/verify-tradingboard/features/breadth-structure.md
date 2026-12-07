# Breadth & market structure

Breadth & market structure (Page 2) displays S&P 500 internal breadth (`>EMA20`, `>MA50`, `>MA200`, 52-week net new highs/lows) guarded by a strict ≥95% constituent coverage gate and a static-constituent survivor-bias notice, alongside historical breadth charts, core index snapshots, size/equal-weight divergence ratios, and offense/defense ratios.

## Sub-features

- `breadth-load` renders the header summary, coverage gate state, survivor-bias notice, internal breadth cards, breadth history charts, core index snapshots, and structural ratio sections at `/breadth`.
- `breadth-coverage-gate` blocks internal breadth numeric output with an explicit `覆盖率门禁阻断` banner whenever aligned constituent coverage is `<95%` (never imputes or backfills missing stocks).
- `breadth-survivor-notice` persistently displays `幸存者偏差提示` explaining static S&P 500 constituent history limits.
- `breadth-api-cli` returns matching `as_of`, coverage gate status, and structural ratios via `GET /api/screens/breadth` and `tb snapshot breadth`.

## How to get to it (user POV)

- Click the `广度` link in the top navigation bar.
- Open `http://127.0.0.1:<port>/breadth`.
- Run `tb snapshot breadth [--as-of YYYY-MM-DD] --format json|md` in a terminal.

## Driving it with control-tb

Preconditions:

- Isolated instance is healthy via `.agents/skills/verify-tradingboard/scripts/control-tb doctor --run-id verify-1`.
- Browser subagent is pointed at the isolated `url` from `state.json` (never port `4200`).

- **Load page & verify coverage gate.** Open `<url>/breadth` in the `browser` subagent. `section[aria-label="广度顶部"]` shows `截至 <as_of>`, `section[aria-label="覆盖率门禁阻断"]` explicitly flags `<95%` coverage on the lightweight synthetic fixture, `section[aria-label="幸存者偏差提示"]` renders the survivor-bias disclosure, `section[aria-label="SP500 内部广度"]` renders missing/blocked slots honestly without fabricating values, and `section[aria-label="核心指数快照"]` renders index cards with zero console or page errors.
- **Verify HTTP payload.** Run `.agents/skills/verify-tradingboard/scripts/control-tb http --run-id verify-1 --save breadth-api /api/screens/breadth`. Exit code `0`, HTTP `200`, and saved JSON contains non-null `as_of`, `survivor_bias_warning`, `internal.coverage` (`gate_pct == 95.0`), `indices`, `divergence_ratios`, and `offense_defense`.
- **Verify CLI parity.** Run `.agents/skills/verify-tradingboard/scripts/control-tb cli --run-id verify-1 --save breadth-cli -- snapshot breadth --format json`. Exit code `0`, valid envelope with `command == "snapshot breadth"`, matching `as_of`, matching `internal.coverage.gate_passed`, and unchanged DB SHA256.
- **Proof.** Capture a screenshot of `/breadth` showing the coverage gate banner, survivor-bias notice, and structural ratio cards, and retain `<evidence_dir>/http/breadth-api.json` plus `<evidence_dir>/cli/breadth-cli.txt` after cleanup.

## Gotchas

- The lightweight synthetic verification DB intentionally seeds only ~40 S&P 500 constituents (8% of 500) to stay fast; therefore `internal.coverage.gate_passed` is intentionally `false` and `above_ema20_pct` / `above_ma50_pct` / `above_ma200_pct` / `net_new_high_52w` are `null`. That blocked state is the expected honest-gate behavior on the synthetic fixture, not a bug.
- Never seed fake breadth percentages to hide the gate; verify full ≥95% math via backend unit tests (`test_breadth.py`) and verify the live blocked UI rendering here.
