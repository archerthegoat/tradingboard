# Momentum scanner

Momentum scanner (Page 5) ranks the S&P 500 plus custom tech basket universe using the v4 medium-term quality-momentum model (`63/126/252` log slope × R² ÷ √downside volatility), enforces an 80% universe alignment warning banner, highlights strong XL sectors, surfaces Stage-2 featured pullback picks and Top-20 persistence streaks, and supports interactive scope, trend, sector, and ticker filtering.

## Sub-features

- `momentum-load` renders rule version `v4`, coverage cards, strong XL strip, featured picks (when non-empty), and ranked candidate table at `/momentum`.
- `momentum-alignment-warning` renders `section[aria-label="告警"]` whenever aligned universe coverage falls below 80% (explicitly stating coverage instead of silently hiding gaps).
- `momentum-filter` filters candidates by sector scope (`全部行业` / `仅强行业`), trend (`全部趋势` / `过滤破位` / `仅多头`), sector select, and ticker search (`aria-label="搜索代码"`).
- `momentum-cli` runs `tb momentum scan` with identical v4 ranking and strict read-only DB semantics.

## How to get to it (user POV)

- Click the `动量榜` link in the top navigation bar.
- Open `http://127.0.0.1:<port>/momentum`.
- Run `tb momentum scan [--top N] [--format json|md]` in a terminal.

## Driving it with control-tb

Preconditions:

- Isolated instance is healthy via `.agents/skills/verify-tradingboard/scripts/control-tb doctor --run-id verify-1`.
- Browser subagent is pointed at the isolated `url` from `state.json` (never port `4200`).

- **Load page.** Open `<url>/momentum` in the `browser` subagent. Confirm `section[aria-label="顶部"]` displays rule version `v4`, `section[aria-label="告警"]` renders the alignment notice on the lightweight synthetic DB, `section[aria-label="覆盖"]` shows 4 coverage cards (`底池`, `已评估`, `回调买点`, `强行业标的`), and `section[aria-label="候选"]` lists scored candidates with zero console errors.
- **Filter scope and trend.** Inside `div[role="group"][aria-label="行业范围"]` and `div[role="group"][aria-label="趋势筛选"]`, click `仅强行业` and `仅多头`. Displayed row count updates cleanly without runtime errors (if zero rows match, the empty state renders cleanly without crashing).
- **Search ticker.** Reset to `全部行业` and `全部趋势`, enter the first displayed ticker into `input[aria-label="搜索代码"]`, and confirm the table narrows to matching symbol rows; clear the search box to restore full Top-20 rows.
- **Verify HTTP & CLI.** Run `.agents/skills/verify-tradingboard/scripts/control-tb http --run-id verify-1 --save momentum-api /api/screens/momentum` and `.agents/skills/verify-tradingboard/scripts/control-tb cli --run-id verify-1 --save momentum-cli -- momentum scan --format json`. Both exit `0` with `version == "v4"`, non-null `as_of`, non-empty `candidates`, and unchanged DB SHA256.
- **Proof.** Capture a screenshot of `/momentum` showing `v4`, coverage cards, and candidate rows, and verify `<evidence_dir>/http/momentum-api.json` and `<evidence_dir>/cli/momentum-cli.txt` survive cleanup.

## Gotchas

- The lightweight synthetic verification DB seeds ~43 S&P 500 + custom basket symbols (~8.4% of 510), so `warnings` intentionally reports `<80%` alignment and `featured_picks` may be empty; this is expected on the fast synthetic fixture and proves honest warning rendering.
- Default UI display caps visible rows at Top 20 until the user toggles show-all; compare CLI `--top 20` when checking exact row count parity.
