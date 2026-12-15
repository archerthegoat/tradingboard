CREATE TABLE IF NOT EXISTS instruments (
    symbol TEXT PRIMARY KEY,
    name TEXT,
    kind TEXT NOT NULL CHECK (kind IN ('stock', 'etf', 'index'))
);
CREATE INDEX IF NOT EXISTS idx_instruments_kind ON instruments (kind);

CREATE TABLE IF NOT EXISTS daily_bars (
    symbol TEXT NOT NULL REFERENCES instruments (symbol),
    date TEXT NOT NULL,
    open REAL NOT NULL,
    high REAL NOT NULL,
    low REAL NOT NULL,
    close REAL NOT NULL,
    volume REAL,
    source TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (symbol, date)
);

CREATE TABLE IF NOT EXISTS watchlist (
    symbol TEXT PRIMARY KEY REFERENCES instruments (symbol),
    section TEXT NOT NULL CHECK (section IN ('index', 'sector', 'holding', 'watch')),
    starred INTEGER NOT NULL DEFAULT 0,
    added_at TEXT NOT NULL
);

-- Post-v0 tables (`events`, `event_trials`, `strategies`, `strategy_trials`, `simulation_runs`,
-- `dataset_freshness`, `financial_facts`, `edgar_submissions`, `dividends`, etc.), their
-- composite indexes (`idx_event_trials_ver_hash_id`, `idx_event_trials_ver_first`,
-- `idx_strategy_trials_proto_first`, `idx_strategy_trials_fam_proto_verdict`,
-- `idx_events_status_key_ver`, `idx_strategies_status_key_ver`,
-- `idx_simulation_runs_engine_created`), Migration #23 (`strategy-proto-v1.1`), and Migration #24
-- (`strategy_trials` supporting `protocol_version IN ('strategy-proto-v1.0', 'strategy-proto-v1.1',
-- 'strategy-proto-v1.2')` with per-protocol `family_immutable` and `is_first_for_hash` uniqueness
-- triggers) are applied idempotently by `db.MIGRATIONS`.
