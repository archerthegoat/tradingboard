---
name: tradingboard-operator
description: >-
  Generic, plug-and-play operator skill for consuming a local TradingBoard
  instance from an external trading assistant workspace. Use when querying
  market/sector snapshots, scanning momentum pullback candidates, or running
  parameterized event-stream backtest experiments via TradingBoard's CLI/API.
---

# TradingBoard Operator（通用即插即用消费技能）

This skill defines the clean read/execute contract between any external
trading assistant workspace and a local `tradingboard` installation. It contains
zero personal paths, zero private holdings, zero broker credentials, and zero
hardcoded sizing strategies.

Personal portfolio positions, sizing discipline, broker sync, and plan cards
belong strictly inside the caller's private workspace — never inside
`tradingboard`.

## Prerequisites (Environment Variables)

Require the caller's environment or workspace config to define:

- `TRADINGBOARD_DIR`: Absolute path to the local `tradingboard` repository.
- `TRADINGBOARD_API_URL` (optional, default `http://127.0.0.1:4200`): Local
  TradingBoard HTTP API base URL when the service is running.

Never edit source files inside `TRADINGBOARD_DIR` while acting as an operator.
If a needed calculation, factor, or CLI command does not exist yet, write a
structured PRD/interface proposal in the caller workspace instead.

## Standard Operating Flow

1. **Verify Availability**:
   - Check that `TRADINGBOARD_DIR` exists and confirm whether the local API
     (`TRADINGBOARD_API_URL`) is reachable (or, once `V2-01` lands, the CLI via
     `cd "$TRADINGBOARD_DIR/backend" && uv run python -m app.cli ...` or
     `uv run tb ...`).
2. **Consume Deterministic Facts First**:
   - **Until `V2-01` lands** (live 1.0 HTTP fallback): read
     `GET $TRADINGBOARD_API_URL/api/screens/market` and
     `GET $TRADINGBOARD_API_URL/api/screens/sectors` directly.
   - **Once `V2-01` lands**: prefer the standard CLI envelopes
     `tb snapshot market` and `tb snapshot sectors` (run from
     `"$TRADINGBOARD_DIR/backend"` via `uv run tb ...` or
     `uv run python -m app.cli ...`).
   - Cite exact `as_of` dates and `warnings` returned by TradingBoard in every
     summary; never fill missing values with zeros or guesses.
3. **Run Momentum Pullback Scans (`V2-03`+)**:
   - Invoke `tb momentum scan` (or `GET $TRADINGBOARD_API_URL/api/screens/momentum`)
     with explicit filter parameters (strong sectors, trend/pullback thresholds,
     earnings blackout window, liquidity floor) to retrieve ranked pullback
     candidates with sector/theme tags.
   - Keep option sizing, risk budgeting, and execution decisions inside the
     caller workspace.
4. **Run Event-Stream Experiments (`V2-05`+)**:
   - Translate the user's macro/micro hypothesis into a declarative experiment
     spec JSON saved inside the caller workspace (`experiments/`).
   - Invoke `tb event-backtest --spec <file.json>` against that spec file.
   - Report full diagnostics: sample size, date span, control comparison,
     forward returns and drawdowns across 21/63-day (or configured) horizons,
     win rate, overfitting warnings, and invalidation conditions.
5. **Escalate Missing Capabilities Cleanly**:
   - If a requested factor, scanner rule, or data source is unavailable, record
     a concrete feature proposal with expected inputs/outputs in the caller
     workspace and hand off to the `tradingboard` engineering branch workflow.
