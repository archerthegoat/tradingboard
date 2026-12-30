import os
import sqlite3
import threading
from collections import OrderedDict
from collections.abc import Iterator
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

SCHEMA = Path(__file__).with_name("schema.sql")
SCHEMA_LATEST = Path(__file__).with_name("schema_latest.sql")
DEFAULT_PATH = Path(__file__).resolve().parents[2] / "data" / "tradingboard.sqlite"
# Applied in order on top of schema.sql; PRAGMA user_version records how many have run.
MIGRATIONS = [
    "ALTER TABLE instruments ADD COLUMN full_history_at TEXT;",
    # Two lists (index / watch) with a holding flag replace the four sections; XL leaves the list.
    """
    CREATE TABLE watchlist_new (
        symbol TEXT PRIMARY KEY REFERENCES instruments (symbol),
        list TEXT NOT NULL CHECK (list IN ('index', 'watch')),
        holding INTEGER NOT NULL DEFAULT 0,
        starred INTEGER NOT NULL DEFAULT 0,
        added_at TEXT NOT NULL
    );
    INSERT INTO watchlist_new (symbol, list, holding, starred, added_at)
        SELECT symbol, CASE section WHEN 'index' THEN 'index' ELSE 'watch' END,
               section = 'holding', starred, added_at
        FROM watchlist WHERE section != 'sector' ORDER BY rowid;
    DROP TABLE watchlist;
    ALTER TABLE watchlist_new RENAME TO watchlist;
    """,
    # Futures and rates for the market dashboard; FRED observations.
    """
    CREATE TABLE instruments_new (
        symbol TEXT PRIMARY KEY,
        name TEXT,
        kind TEXT NOT NULL CHECK (kind IN ('stock', 'etf', 'index', 'future', 'rate')),
        full_history_at TEXT
    );
    INSERT INTO instruments_new (symbol, name, kind, full_history_at)
        SELECT symbol, name, kind, full_history_at FROM instruments;
    DROP TABLE instruments;
    ALTER TABLE instruments_new RENAME TO instruments;
    CREATE TABLE series_points (
        series TEXT NOT NULL,
        date TEXT NOT NULL,
        value REAL NOT NULL,
        source TEXT NOT NULL,
        fetched_at TEXT NOT NULL,
        PRIMARY KEY (series, date)
    );
    """,
    # Currency pairs (USDJPY) for the market dashboard.
    """
    CREATE TABLE instruments_new (
        symbol TEXT PRIMARY KEY,
        name TEXT,
        kind TEXT NOT NULL CHECK (kind IN ('stock', 'etf', 'index', 'future', 'rate', 'fx')),
        full_history_at TEXT
    );
    INSERT INTO instruments_new (symbol, name, kind, full_history_at)
        SELECT symbol, name, kind, full_history_at FROM instruments;
    DROP TABLE instruments;
    ALTER TABLE instruments_new RENAME TO instruments;
    """,
    # Sector page: ETF top holdings (latest snapshot), Longbridge capital distribution per session.
    """
    CREATE TABLE etf_holdings (
        etf TEXT NOT NULL,
        asset TEXT NOT NULL,
        name TEXT,
        weight REAL NOT NULL,
        as_of TEXT NOT NULL,
        fetched_at TEXT NOT NULL,
        PRIMARY KEY (etf, asset)
    );
    CREATE TABLE flow_snapshots (
        symbol TEXT NOT NULL,
        date TEXT NOT NULL,
        large_in REAL NOT NULL,
        large_out REAL NOT NULL,
        medium_in REAL NOT NULL,
        medium_out REAL NOT NULL,
        small_in REAL NOT NULL,
        small_out REAL NOT NULL,
        fetched_at TEXT NOT NULL,
        PRIMARY KEY (symbol, date)
    );
    """,
    # Valuation: raw FMP fundamentals per symbol and kind (latest snapshot).
    """
    CREATE TABLE fundamentals (
        symbol TEXT NOT NULL,
        kind TEXT NOT NULL,
        payload TEXT NOT NULL,
        fetched_at TEXT NOT NULL,
        PRIMARY KEY (symbol, kind)
    );
    """,
    # Event-study runs. A new rule version is a new row; daily refresh does not write here.
    """
    CREATE TABLE backtest_runs (
        id INTEGER PRIMARY KEY,
        rule TEXT NOT NULL,
        version TEXT NOT NULL,
        params TEXT NOT NULL,
        universe TEXT NOT NULL,
        passed INTEGER NOT NULL,
        summary TEXT NOT NULL,
        samples TEXT NOT NULL,
        ran_at TEXT NOT NULL
    );
    """,
    # Saved and draft structure analyses. Status is recomputed from later bars.
    """
    CREATE TABLE analyses (
        id INTEGER PRIMARY KEY,
        subject TEXT NOT NULL,
        as_of TEXT,
        model TEXT NOT NULL,
        prompt_version TEXT NOT NULL,
        result TEXT NOT NULL,
        raw TEXT NOT NULL,
        checks TEXT NOT NULL,
        tokens INTEGER,
        status TEXT,
        status_date TEXT,
        saved_at TEXT,
        created_at TEXT NOT NULL
    );
    """,
    # Futures crowding, quarterly 13F totals and insider prints. A failed fetch leaves the old rows.
    """
    CREATE TABLE cot_snapshots (
        symbol TEXT NOT NULL,
        date TEXT NOT NULL,
        long_qty REAL NOT NULL,
        short_qty REAL NOT NULL,
        fetched_at TEXT NOT NULL,
        PRIMARY KEY (symbol, date)
    );
    CREATE TABLE holder_snapshots (
        symbol TEXT NOT NULL,
        quarter TEXT NOT NULL,
        shares REAL NOT NULL,
        holders INTEGER NOT NULL,
        fetched_at TEXT NOT NULL,
        PRIMARY KEY (symbol, quarter)
    );
    CREATE TABLE insider_prints (
        symbol TEXT NOT NULL,
        date TEXT NOT NULL,
        name TEXT NOT NULL,
        kind TEXT NOT NULL,
        shares REAL NOT NULL,
        price REAL,
        fetched_at TEXT NOT NULL,
        PRIMARY KEY (symbol, date, name, kind, shares)
    );
    """,
    # One valuation snapshot per rebuild. Daily prices do not overwrite the band.
    """
    CREATE TABLE valuation_snapshots (
        id INTEGER PRIMARY KEY,
        symbol TEXT NOT NULL,
        version TEXT NOT NULL,
        reported_date TEXT,
        payload TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
    """,
    # Upcoming earnings for the holdings page. A failed fetch leaves the previous rows.
    """
    CREATE TABLE earnings_calendar (
        symbol TEXT NOT NULL,
        report_date TEXT NOT NULL,
        fetched_at TEXT NOT NULL,
        PRIMARY KEY (symbol, report_date)
    );
    """,
    # Historical consensus estimate snapshots for 30/90-day EPS revision direction (TB-P3).
    """
    CREATE TABLE IF NOT EXISTS estimate_snapshots (
        symbol TEXT NOT NULL,
        fiscal_year_end TEXT NOT NULL,
        snapshot_date TEXT NOT NULL,
        eps_avg REAL,
        revenue_avg REAL,
        num_analysts_eps INTEGER,
        fetched_at TEXT NOT NULL,
        PRIMARY KEY (symbol, fiscal_year_end, snapshot_date)
    );
    """,
    # Declarative macro/micro event definitions & backtest reports (TB-P4).
    """
    CREATE TABLE IF NOT EXISTS events (
        id INTEGER PRIMARY KEY,
        key TEXT NOT NULL,
        version INTEGER NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('draft', 'backtested', 'published', 'unpublished')),
        definition TEXT NOT NULL,
        report TEXT,
        updated_at TEXT NOT NULL,
        UNIQUE (key, version)
    );
    """,
    # Explicit monotonic generation counter for reliable screen cache invalidation (v2.4.1).
    """
    CREATE TABLE IF NOT EXISTS meta (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );
    INSERT OR IGNORE INTO meta (key, value) VALUES ('generation', '1');
    """,
    # Per-dataset freshness SLA ledger and Longbridge rolling symbol budget (v2.4.2a).
    """
    CREATE TABLE IF NOT EXISTS dataset_freshness (
        dataset_key TEXT PRIMARY KEY,
        dataset_group TEXT NOT NULL CHECK (
            dataset_group IN ('bars', 'macro', 'iv', 'positioning', 'fundamentals')
        ),
        source TEXT NOT NULL,
        as_of TEXT,
        sla_sessions INTEGER NOT NULL DEFAULT 1,
        state TEXT NOT NULL CHECK (state IN ('ok', 'stale', 'quarantined', 'missing')),
        last_error TEXT,
        updated_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS longbridge_symbol_budget (
        symbol TEXT PRIMARY KEY,
        last_used_date TEXT NOT NULL
    );
    """,
    # Normalized point-in-time SEC EDGAR facts, submissions tracker, and unofficial
    # calendar/estimates provenance columns (v2.4.2b).
    """
    CREATE TABLE IF NOT EXISTS financial_facts (
        symbol TEXT NOT NULL,
        cik TEXT NOT NULL,
        taxonomy TEXT NOT NULL DEFAULT 'us-gaap',
        concept TEXT NOT NULL,
        start_date TEXT NOT NULL DEFAULT '',
        end_date TEXT NOT NULL,
        value REAL NOT NULL,
        unit TEXT NOT NULL,
        form TEXT NOT NULL,
        accn TEXT NOT NULL,
        filed TEXT NOT NULL,
        PRIMARY KEY (symbol, taxonomy, concept, start_date, end_date, unit, accn)
    );
    CREATE INDEX IF NOT EXISTS idx_financial_facts_symbol_filed
        ON financial_facts (symbol, filed);
    CREATE TABLE IF NOT EXISTS edgar_submissions (
        symbol TEXT PRIMARY KEY,
        cik TEXT NOT NULL,
        entity_name TEXT,
        sic TEXT,
        sic_description TEXT,
        latest_form TEXT,
        latest_accn TEXT,
        latest_filed TEXT,
        is_ifrs_20f INTEGER NOT NULL DEFAULT 0,
        checked_at TEXT NOT NULL,
        facts_synced_accn TEXT,
        facts_synced_at TEXT
    );
    ALTER TABLE estimate_snapshots ADD COLUMN source TEXT NOT NULL DEFAULT 'fmp';
    ALTER TABLE earnings_calendar ADD COLUMN timing TEXT;
    ALTER TABLE earnings_calendar ADD COLUMN status TEXT;
    ALTER TABLE earnings_calendar ADD COLUMN source TEXT NOT NULL DEFAULT 'fmp';
    """,
    # Published Valuation Research Dossiers (dossier/1) with append-only versioning (v2.5-3a).
    """
    CREATE TABLE IF NOT EXISTS valuation_dossiers (
        id INTEGER PRIMARY KEY,
        symbol TEXT NOT NULL,
        version INTEGER NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('active', 'superseded', 'archived')),
        schema_version TEXT NOT NULL,
        content_json TEXT NOT NULL,
        content_sha256 TEXT NOT NULL,
        source_label TEXT NOT NULL,
        research_as_of TEXT NOT NULL,
        published_at TEXT NOT NULL,
        price_at_publish REAL,
        price_as_of_at_publish TEXT,
        UNIQUE (symbol, version)
    );
    CREATE INDEX IF NOT EXISTS idx_valuation_dossiers_symbol_status
        ON valuation_dossiers (symbol, status);
    CREATE UNIQUE INDEX IF NOT EXISTS idx_valuation_dossiers_one_active
        ON valuation_dossiers (symbol) WHERE status = 'active';
    """,
    # Append-only Protocol v2 event validation trials ledger with SHA-256 hash chain (v2.7-p2b).
    """
    CREATE TABLE IF NOT EXISTS event_trials (
        id INTEGER PRIMARY KEY AUTOINCREMENT CHECK (typeof(id) = 'integer' AND id >= 1),
        created_at TEXT NOT NULL CHECK (typeof(created_at) = 'text'),
        events_version TEXT NOT NULL CHECK (typeof(events_version) = 'text'),
        spec_hash TEXT NOT NULL CHECK (typeof(spec_hash) = 'text' AND length(spec_hash) = 64),
        spec_json TEXT NOT NULL CHECK (typeof(spec_json) = 'text'),
        hypothesis_family TEXT NOT NULL CHECK (
            typeof(hypothesis_family) = 'text' AND length(trim(hypothesis_family)) > 0
        ),
        mode TEXT NOT NULL CHECK (typeof(mode) = 'text' AND mode IN ('explore', 'promote_check')),
        actor TEXT NOT NULL CHECK (typeof(actor) = 'text' AND actor IN ('human', 'agent')),
        actor_id TEXT CHECK (actor_id IS NULL OR typeof(actor_id) = 'text'),
        event_id INTEGER REFERENCES events(id) CHECK (
            event_id IS NULL OR typeof(event_id) = 'integer'
        ),
        data_fingerprint TEXT NOT NULL CHECK (typeof(data_fingerprint) = 'text'),
        dev_start TEXT CHECK (dev_start IS NULL OR typeof(dev_start) = 'text'),
        dev_end TEXT CHECK (dev_end IS NULL OR typeof(dev_end) = 'text'),
        oos_start TEXT NOT NULL CHECK (typeof(oos_start) = 'text'),
        oos_end TEXT CHECK (oos_end IS NULL OR typeof(oos_end) = 'text'),
        primary_horizon INTEGER NOT NULL CHECK (
            typeof(primary_horizon) = 'integer' AND primary_horizon >= 1
        ),
        direction INTEGER NOT NULL CHECK (
            typeof(direction) = 'integer' AND direction IN (-1, 1)
        ),
        n_episodes_dev INTEGER CHECK (
            n_episodes_dev IS NULL OR typeof(n_episodes_dev) = 'integer'
        ),
        n_episodes_oos INTEGER CHECK (
            n_episodes_oos IS NULL OR typeof(n_episodes_oos) = 'integer'
        ),
        stat_obs REAL CHECK (stat_obs IS NULL OR typeof(stat_obs) IN ('integer', 'real')),
        p_value REAL CHECK (
            p_value IS NULL
            OR (typeof(p_value) IN ('integer', 'real') AND p_value >= 0.0 AND p_value <= 1.0)
        ),
        n_perm INTEGER CHECK (n_perm IS NULL OR typeof(n_perm) = 'integer'),
        perm_seed TEXT CHECK (perm_seed IS NULL OR typeof(perm_seed) = 'text'),
        is_first_for_hash INTEGER NOT NULL CHECK (
            typeof(is_first_for_hash) = 'integer' AND is_first_for_hash IN (0, 1)
        ),
        fdr_m INTEGER CHECK (fdr_m IS NULL OR typeof(fdr_m) = 'integer'),
        fdr_threshold REAL CHECK (
            fdr_threshold IS NULL
            OR (
                typeof(fdr_threshold) IN ('integer', 'real')
                AND fdr_threshold >= 0.0
                AND fdr_threshold <= 1.0
            )
        ),
        fdr_pass INTEGER CHECK (
            fdr_pass IS NULL OR (typeof(fdr_pass) = 'integer' AND fdr_pass IN (0, 1))
        ),
        dev_pass INTEGER CHECK (
            dev_pass IS NULL OR (typeof(dev_pass) = 'integer' AND dev_pass IN (0, 1))
        ),
        oos_pass INTEGER CHECK (
            oos_pass IS NULL OR (typeof(oos_pass) = 'integer' AND oos_pass IN (0, 1))
        ),
        oos_peek_count INTEGER NOT NULL DEFAULT 0 CHECK (
            typeof(oos_peek_count) = 'integer' AND oos_peek_count >= 0
        ),
        verdict TEXT NOT NULL CHECK (
            typeof(verdict) = 'text'
            AND verdict IN (
                'fail_dev', 'pass_dev', 'fail_fdr', 'fail_oos',
                'insufficient_oos', 'promotable', 'error'
            )
        ),
        report_json TEXT NOT NULL CHECK (typeof(report_json) = 'text'),
        prev_row_hash TEXT CHECK (prev_row_hash IS NULL OR typeof(prev_row_hash) = 'text'),
        row_hash TEXT NOT NULL UNIQUE CHECK (
            typeof(row_hash) = 'text' AND length(row_hash) = 64
        ),
        CHECK (
            verdict != 'promotable' OR (
                mode IS 'promote_check'
                AND dev_pass IS 1
                AND fdr_pass IS 1
                AND oos_pass IS 1
                AND p_value IS NOT NULL
                AND oos_peek_count BETWEEN 1 AND 3
            )
        ),
        CHECK (
            mode != 'explore' OR (
                fdr_pass IS NULL
                AND oos_pass IS NULL
                AND verdict IN ('fail_dev', 'pass_dev', 'error')
            )
        )
    );
    CREATE INDEX IF NOT EXISTS idx_event_trials_spec_hash
        ON event_trials (spec_hash);
    CREATE INDEX IF NOT EXISTS idx_event_trials_family
        ON event_trials (hypothesis_family);
    CREATE TRIGGER IF NOT EXISTS trg_event_trials_no_update
    BEFORE UPDATE ON event_trials
    BEGIN
        SELECT RAISE(ABORT, 'event_trials is append-only');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_event_trials_no_delete
    BEFORE DELETE ON event_trials
    BEGIN
        SELECT RAISE(ABORT, 'event_trials is append-only');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_event_trials_family_immutable
    BEFORE INSERT ON event_trials
    WHEN EXISTS (
        SELECT 1 FROM event_trials
        WHERE spec_hash = NEW.spec_hash
          AND hypothesis_family != NEW.hypothesis_family
    )
    BEGIN
        SELECT RAISE(ABORT, 'spec_hash hypothesis_family is immutable');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_event_trials_append_only_insert
    BEFORE INSERT ON event_trials
    BEGIN
        SELECT CASE
            WHEN EXISTS (SELECT 1 FROM event_trials WHERE id = NEW.id)
                THEN RAISE(ABORT, 'event_trials is append-only: REPLACE is forbidden')
            WHEN EXISTS (SELECT 1 FROM event_trials WHERE row_hash = NEW.row_hash)
                THEN RAISE(ABORT, 'event_trials is append-only: duplicate row_hash is forbidden')
            WHEN NEW.id != -1
                THEN RAISE(ABORT, 'event_trials is append-only: explicit id is forbidden')
            WHEN NEW.prev_row_hash IS NOT (
                SELECT row_hash FROM event_trials ORDER BY id DESC LIMIT 1
            )
                THEN RAISE(ABORT, 'event_trials hash chain mismatch on insert')
        END;
    END;
    """,
    # Migration #19: immutable cash dividend facts & contiguous sync coverage for pure-domain
    # total-return accounting without modifying `daily_bars` (v3.3-p1b).
    """
    CREATE TABLE IF NOT EXISTS dividends (
        symbol TEXT NOT NULL CHECK (typeof(symbol) = 'text' AND length(trim(symbol)) > 0),
        ex_date TEXT NOT NULL CHECK (typeof(ex_date) = 'text' AND length(ex_date) = 10),
        cash_amount REAL NOT NULL CHECK (
            typeof(cash_amount) IN ('integer', 'real') AND cash_amount > 0.0
        ),
        source TEXT NOT NULL CHECK (typeof(source) = 'text' AND length(trim(source)) > 0),
        fetched_at TEXT NOT NULL CHECK (typeof(fetched_at) = 'text'),
        PRIMARY KEY (symbol, ex_date)
    );
    CREATE TABLE IF NOT EXISTS dividend_coverage (
        symbol TEXT PRIMARY KEY CHECK (typeof(symbol) = 'text' AND length(trim(symbol)) > 0),
        synced_from TEXT NOT NULL CHECK (typeof(synced_from) = 'text' AND length(synced_from) = 10),
        synced_to TEXT NOT NULL CHECK (typeof(synced_to) = 'text' AND length(synced_to) = 10),
        source TEXT NOT NULL CHECK (typeof(source) = 'text' AND length(trim(source)) > 0),
        fetched_at TEXT NOT NULL CHECK (typeof(fetched_at) = 'text'),
        CHECK (synced_from <= synced_to)
    );
    """,
    # Migration #20: declarative strategies & append-only 4-trigger strategy_trials ledger.
    # (v3.3-p2b; zero modifications to existing `event_trials` table or triggers.)
    """
    CREATE TABLE IF NOT EXISTS strategies (
        id INTEGER PRIMARY KEY AUTOINCREMENT CHECK (typeof(id) = 'integer' AND id >= 1),
        key TEXT NOT NULL CHECK (typeof(key) = 'text' AND length(trim(key)) > 0),
        version INTEGER NOT NULL CHECK (typeof(version) = 'integer' AND version >= 1),
        spec_hash TEXT NOT NULL CHECK (typeof(spec_hash) = 'text' AND length(spec_hash) = 64),
        status TEXT NOT NULL CHECK (
            typeof(status) = 'text'
            AND status IN ('draft', 'backtested', 'promoted', 'unpublished')
        ),
        definition_json TEXT NOT NULL CHECK (
            typeof(definition_json) = 'text'
            AND json_valid(definition_json) = 1
            AND json_type(definition_json) = 'object'
        ),
        latest_report_json TEXT CHECK (
            latest_report_json IS NULL
            OR (
                typeof(latest_report_json) = 'text'
                AND json_valid(latest_report_json) = 1
                AND json_type(latest_report_json) = 'object'
            )
        ),
        created_at TEXT NOT NULL CHECK (typeof(created_at) = 'text'),
        updated_at TEXT NOT NULL CHECK (typeof(updated_at) = 'text'),
        UNIQUE (key, version)
    );
    CREATE INDEX IF NOT EXISTS idx_strategies_spec_hash
        ON strategies (spec_hash);
    CREATE UNIQUE INDEX IF NOT EXISTS idx_strategies_one_promoted_per_key
        ON strategies (key) WHERE status = 'promoted';
    CREATE TRIGGER IF NOT EXISTS trg_strategies_immutable_spec
    BEFORE UPDATE ON strategies
    WHEN NEW.id IS NOT OLD.id
      OR NEW.key IS NOT OLD.key
      OR NEW.version IS NOT OLD.version
      OR NEW.spec_hash IS NOT OLD.spec_hash
      OR NEW.definition_json IS NOT OLD.definition_json
      OR NEW.created_at IS NOT OLD.created_at
    BEGIN
        SELECT RAISE(ABORT, 'strategies identity and definition are immutable');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_strategies_no_delete
    BEFORE DELETE ON strategies
    BEGIN
        SELECT RAISE(ABORT, 'strategies rows are immutable; unpublish instead of delete');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_strategies_no_replace
    BEFORE INSERT ON strategies
    WHEN EXISTS (
        SELECT 1 FROM strategies
        WHERE id = NEW.id
           OR (key = NEW.key AND version = NEW.version)
           OR (NEW.status = 'promoted' AND key = NEW.key AND status = 'promoted')
    )
    BEGIN
        SELECT RAISE(ABORT, 'strategies version is immutable: REPLACE is forbidden');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_strategies_promote_requires_trial_insert
    BEFORE INSERT ON strategies
    WHEN NEW.status = 'promoted' AND NOT EXISTS (
        SELECT 1 FROM strategy_trials
        WHERE spec_hash = NEW.spec_hash
          AND protocol_version = 'strategy-proto-v1.0'
          AND oos_start = '2022-12-01'
          AND verdict = 'promotable'
          AND mode = 'promote_check'
          AND dev_pass = 1
          AND fdr_pass = 1
          AND oos_pass = 1
          AND data_tier = 'tradeable_etf'
          AND survivorship_unverified = 0
          AND evidence_grade = 'dev_significant_oos_consistent'
    )
    BEGIN
        SELECT RAISE(ABORT, 'strategies promotion requires a verified promotable trial');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_strategies_promote_requires_trial_update
    BEFORE UPDATE OF status ON strategies
    WHEN NEW.status = 'promoted'
    BEGIN
        SELECT CASE
            WHEN EXISTS (
                SELECT 1 FROM strategies
                WHERE key = NEW.key AND status = 'promoted' AND id != NEW.id
            )
                THEN RAISE(ABORT, 'strategies promotion conflict: another version is promoted')
            WHEN NOT EXISTS (
                SELECT 1 FROM strategy_trials
                WHERE spec_hash = NEW.spec_hash
                  AND protocol_version = 'strategy-proto-v1.0'
                  AND oos_start = '2022-12-01'
                  AND verdict = 'promotable'
                  AND mode = 'promote_check'
                  AND dev_pass = 1
                  AND fdr_pass = 1
                  AND oos_pass = 1
                  AND data_tier = 'tradeable_etf'
                  AND survivorship_unverified = 0
                  AND evidence_grade = 'dev_significant_oos_consistent'
            )
                THEN RAISE(ABORT, 'strategies promotion requires a verified promotable trial')
        END;
    END;

    CREATE TABLE IF NOT EXISTS strategy_trials (
        id INTEGER PRIMARY KEY AUTOINCREMENT CHECK (typeof(id) = 'integer' AND id >= 1),
        created_at TEXT NOT NULL CHECK (typeof(created_at) = 'text'),
        engine_version TEXT NOT NULL CHECK (
            typeof(engine_version) = 'text' AND length(trim(engine_version)) > 0
        ),
        protocol_version TEXT NOT NULL CHECK (
            typeof(protocol_version) = 'text'
            AND protocol_version IN ('strategy-proto-v1.0')
        ),
        spec_hash TEXT NOT NULL CHECK (typeof(spec_hash) = 'text' AND length(spec_hash) = 64),
        spec_json TEXT NOT NULL CHECK (typeof(spec_json) = 'text'),
        hypothesis_family TEXT NOT NULL CHECK (
            typeof(hypothesis_family) = 'text' AND length(trim(hypothesis_family)) > 0
        ),
        objective_enum TEXT NOT NULL CHECK (
            typeof(objective_enum) = 'text'
            AND objective_enum IN ('risk_adjusted', 'drawdown', 'dip_buy')
        ),
        mode TEXT NOT NULL CHECK (typeof(mode) = 'text' AND mode IN ('explore', 'promote_check')),
        actor TEXT NOT NULL CHECK (typeof(actor) = 'text' AND actor IN ('human', 'agent')),
        actor_id TEXT CHECK (actor_id IS NULL OR typeof(actor_id) = 'text'),
        strategy_id INTEGER REFERENCES strategies(id) CHECK (
            strategy_id IS NULL OR typeof(strategy_id) = 'integer'
        ),
        data_fingerprint TEXT NOT NULL CHECK (typeof(data_fingerprint) = 'text'),
        data_tier TEXT NOT NULL CHECK (
            typeof(data_tier) = 'text'
            AND data_tier IN ('tradeable_etf', 'untradeable_index', 'synthetic_tr')
        ),
        survivorship_unverified INTEGER NOT NULL DEFAULT 0 CHECK (
            typeof(survivorship_unverified) = 'integer' AND survivorship_unverified IN (0, 1)
        ),
        dev_start TEXT CHECK (dev_start IS NULL OR typeof(dev_start) = 'text'),
        dev_end TEXT CHECK (dev_end IS NULL OR typeof(dev_end) = 'text'),
        oos_start TEXT NOT NULL CHECK (
            typeof(oos_start) = 'text' AND oos_start = '2022-12-01'
        ),
        oos_end TEXT CHECK (oos_end IS NULL OR typeof(oos_end) = 'text'),
        n_sessions_dev INTEGER CHECK (
            n_sessions_dev IS NULL OR typeof(n_sessions_dev) = 'integer'
        ),
        n_sessions_oos INTEGER CHECK (
            n_sessions_oos IS NULL OR typeof(n_sessions_oos) = 'integer'
        ),
        stat_obs REAL CHECK (stat_obs IS NULL OR typeof(stat_obs) IN ('integer', 'real')),
        p_value REAL CHECK (
            p_value IS NULL
            OR (typeof(p_value) IN ('integer', 'real') AND p_value >= 0.0 AND p_value <= 1.0)
        ),
        n_perm INTEGER CHECK (n_perm IS NULL OR typeof(n_perm) = 'integer'),
        perm_seed TEXT CHECK (perm_seed IS NULL OR typeof(perm_seed) = 'text'),
        is_first_for_hash INTEGER NOT NULL CHECK (
            typeof(is_first_for_hash) = 'integer' AND is_first_for_hash IN (0, 1)
        ),
        fdr_m INTEGER CHECK (fdr_m IS NULL OR typeof(fdr_m) = 'integer'),
        fdr_threshold REAL CHECK (
            fdr_threshold IS NULL
            OR (
                typeof(fdr_threshold) IN ('integer', 'real')
                AND fdr_threshold >= 0.0
                AND fdr_threshold <= 1.0
            )
        ),
        fdr_pass INTEGER CHECK (
            fdr_pass IS NULL OR (typeof(fdr_pass) = 'integer' AND fdr_pass IN (0, 1))
        ),
        dev_pass INTEGER CHECK (
            dev_pass IS NULL OR (typeof(dev_pass) = 'integer' AND dev_pass IN (0, 1))
        ),
        oos_pass INTEGER CHECK (
            oos_pass IS NULL OR (typeof(oos_pass) = 'integer' AND oos_pass IN (0, 1))
        ),
        oos_peek_count INTEGER NOT NULL DEFAULT 0 CHECK (
            typeof(oos_peek_count) = 'integer' AND oos_peek_count >= 0
        ),
        verdict TEXT NOT NULL CHECK (
            typeof(verdict) = 'text'
            AND verdict IN (
                'fail_dev', 'pass_dev', 'fail_fdr', 'fail_oos',
                'insufficient_oos', 'promotable', 'error'
            )
        ),
        evidence_grade TEXT CHECK (
            evidence_grade IS NULL
            OR (
                typeof(evidence_grade) = 'text'
                AND evidence_grade = 'dev_significant_oos_consistent'
            )
        ),
        lineage_json TEXT NOT NULL CHECK (
            typeof(lineage_json) = 'text'
            AND json_valid(lineage_json) = 1
            AND json_type(lineage_json) = 'object'
        ),
        python_version TEXT NOT NULL CHECK (
            typeof(python_version) = 'text' AND length(trim(python_version)) > 0
        ),
        report_json TEXT NOT NULL CHECK (
            typeof(report_json) = 'text'
            AND json_valid(report_json) = 1
            AND json_type(report_json) = 'object'
        ),
        prev_row_hash TEXT CHECK (prev_row_hash IS NULL OR typeof(prev_row_hash) = 'text'),
        row_hash TEXT NOT NULL UNIQUE CHECK (
            typeof(row_hash) = 'text' AND length(row_hash) = 64
        ),
        CHECK (
            verdict != 'promotable' OR (
                mode IS 'promote_check'
                AND protocol_version IS 'strategy-proto-v1.0'
                AND oos_start IS '2022-12-01'
                AND dev_pass IS 1
                AND fdr_pass IS 1
                AND oos_pass IS 1
                AND p_value IS NOT NULL
                AND oos_peek_count BETWEEN 1 AND 3
                AND data_tier IS 'tradeable_etf'
                AND survivorship_unverified IS 0
                AND evidence_grade IS 'dev_significant_oos_consistent'
            )
        ),
        CHECK (
            verdict != 'pass_dev' OR (dev_pass IS 1 AND p_value IS NOT NULL)
        ),
        CHECK (
            verdict != 'fail_dev' OR (
                dev_pass IS 0
                AND fdr_pass IS NULL
                AND oos_pass IS NULL
                AND evidence_grade IS NULL
            )
        ),
        CHECK (
            verdict != 'fail_fdr' OR (
                mode IS 'promote_check'
                AND dev_pass IS 1
                AND fdr_pass IS 0
                AND oos_pass IS NULL
                AND p_value IS NOT NULL
            )
        ),
        CHECK (
            verdict NOT IN ('fail_oos', 'insufficient_oos') OR (
                mode IS 'promote_check'
                AND dev_pass IS 1
                AND fdr_pass IS 1
                AND oos_pass IS 0
                AND p_value IS NOT NULL
            )
        ),
        CHECK (
            NOT (mode IS 'promote_check' AND oos_pass IS 0)
            OR verdict IN ('fail_oos', 'insufficient_oos')
        ),
        CHECK (
            NOT (mode IS 'promote_check' AND verdict IS 'pass_dev')
            OR (
                dev_pass IS 1
                AND (data_tier != 'tradeable_etf' OR survivorship_unverified IS 1)
                AND (
                    (fdr_pass IS NULL AND oos_pass IS NULL)
                    OR (fdr_pass IS 1 AND oos_pass IS 1)
                )
            )
        ),
        CHECK (
            verdict != 'error' OR (
                dev_pass IS NULL
                AND fdr_pass IS NULL
                AND fdr_m IS NULL
                AND fdr_threshold IS NULL
                AND oos_pass IS NULL
                AND evidence_grade IS NULL
            )
        ),
        CHECK (
            mode != 'explore' OR (
                fdr_pass IS NULL
                AND oos_pass IS NULL
                AND evidence_grade IS NULL
                AND verdict IN ('fail_dev', 'pass_dev', 'error')
            )
        ),
        CHECK (
            evidence_grade IS NULL OR oos_pass IS 1
        ),
        CHECK (
            mode != 'promote_check' OR dev_pass != 1 OR p_value IS NOT NULL
        )
    );
    CREATE INDEX IF NOT EXISTS idx_strategy_trials_spec_hash
        ON strategy_trials (spec_hash);
    CREATE INDEX IF NOT EXISTS idx_strategy_trials_family
        ON strategy_trials (hypothesis_family);
    CREATE INDEX IF NOT EXISTS idx_strategy_trials_gate_key
        ON strategy_trials (engine_version, protocol_version, spec_hash, data_fingerprint);
    CREATE TRIGGER IF NOT EXISTS trg_strategy_trials_no_update
    BEFORE UPDATE ON strategy_trials
    BEGIN
        SELECT RAISE(ABORT, 'strategy_trials is append-only');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_strategy_trials_no_delete
    BEFORE DELETE ON strategy_trials
    BEGIN
        SELECT RAISE(ABORT, 'strategy_trials is append-only');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_strategy_trials_family_immutable
    BEFORE INSERT ON strategy_trials
    WHEN EXISTS (
        SELECT 1 FROM strategy_trials
        WHERE spec_hash = NEW.spec_hash
          AND hypothesis_family != NEW.hypothesis_family
    )
    BEGIN
        SELECT RAISE(ABORT, 'strategy spec_hash hypothesis_family is immutable');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_strategy_trials_append_only_insert
    BEFORE INSERT ON strategy_trials
    BEGIN
        SELECT CASE
            WHEN EXISTS (SELECT 1 FROM strategy_trials WHERE id = NEW.id)
                THEN RAISE(ABORT, 'strategy_trials is append-only: REPLACE is forbidden')
            WHEN EXISTS (SELECT 1 FROM strategy_trials WHERE row_hash = NEW.row_hash)
                THEN RAISE(ABORT, 'strategy_trials is append-only: duplicate row_hash is forbidden')
            WHEN NEW.id != -1
                THEN RAISE(ABORT, 'strategy_trials is append-only: explicit id is forbidden')
            WHEN NEW.prev_row_hash IS NOT (
                SELECT row_hash FROM strategy_trials ORDER BY id DESC LIMIT 1
            )
                THEN RAISE(ABORT, 'strategy_trials hash chain mismatch on insert')
        END;
    END;
    """,
    # Migration #21: persisted Monte Carlo simulation snapshots (`simulation_runs`) + soft-archive
    # status `'archived'` on `events` and `strategies` (preserving ALL 4-trigger immutability on
    # `event_trials` / `strategy_trials` and all 5 immutability/promotion triggers on `strategies`).
    """
    CREATE TABLE events_v21 (
        id INTEGER PRIMARY KEY,
        key TEXT NOT NULL,
        version INTEGER NOT NULL,
        status TEXT NOT NULL CHECK (
            status IN ('draft', 'backtested', 'published', 'unpublished', 'archived')
        ),
        definition TEXT NOT NULL,
        report TEXT,
        updated_at TEXT NOT NULL,
        UNIQUE (key, version)
    );
    INSERT INTO events_v21 (id, key, version, status, definition, report, updated_at)
        SELECT id, key, version, status, definition, report, updated_at FROM events;
    DROP TABLE events;
    ALTER TABLE events_v21 RENAME TO events;

    CREATE TABLE strategies_v21 (
        id INTEGER PRIMARY KEY AUTOINCREMENT CHECK (typeof(id) = 'integer' AND id >= 1),
        key TEXT NOT NULL CHECK (typeof(key) = 'text' AND length(trim(key)) > 0),
        version INTEGER NOT NULL CHECK (typeof(version) = 'integer' AND version >= 1),
        spec_hash TEXT NOT NULL CHECK (typeof(spec_hash) = 'text' AND length(spec_hash) = 64),
        status TEXT NOT NULL CHECK (
            typeof(status) = 'text'
            AND status IN ('draft', 'backtested', 'promoted', 'unpublished', 'archived')
        ),
        definition_json TEXT NOT NULL CHECK (
            typeof(definition_json) = 'text'
            AND json_valid(definition_json) = 1
            AND json_type(definition_json) = 'object'
        ),
        latest_report_json TEXT CHECK (
            latest_report_json IS NULL
            OR (
                typeof(latest_report_json) = 'text'
                AND json_valid(latest_report_json) = 1
                AND json_type(latest_report_json) = 'object'
            )
        ),
        created_at TEXT NOT NULL CHECK (typeof(created_at) = 'text'),
        updated_at TEXT NOT NULL CHECK (typeof(updated_at) = 'text'),
        UNIQUE (key, version)
    );
    INSERT INTO strategies_v21 (
        id, key, version, spec_hash, status, definition_json,
        latest_report_json, created_at, updated_at
    )
        SELECT id, key, version, spec_hash, status, definition_json,
               latest_report_json, created_at, updated_at
        FROM strategies;
    DROP TABLE strategies;
    ALTER TABLE strategies_v21 RENAME TO strategies;
    CREATE INDEX IF NOT EXISTS idx_strategies_spec_hash
        ON strategies (spec_hash);
    CREATE UNIQUE INDEX IF NOT EXISTS idx_strategies_one_promoted_per_key
        ON strategies (key) WHERE status = 'promoted';
    CREATE TRIGGER IF NOT EXISTS trg_strategies_immutable_spec
    BEFORE UPDATE ON strategies
    WHEN NEW.id IS NOT OLD.id
      OR NEW.key IS NOT OLD.key
      OR NEW.version IS NOT OLD.version
      OR NEW.spec_hash IS NOT OLD.spec_hash
      OR NEW.definition_json IS NOT OLD.definition_json
      OR NEW.created_at IS NOT OLD.created_at
    BEGIN
        SELECT RAISE(ABORT, 'strategies identity and definition are immutable');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_strategies_no_delete
    BEFORE DELETE ON strategies
    BEGIN
        SELECT RAISE(ABORT, 'strategies rows are immutable; unpublish instead of delete');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_strategies_no_replace
    BEFORE INSERT ON strategies
    WHEN EXISTS (
        SELECT 1 FROM strategies
        WHERE id = NEW.id
           OR (key = NEW.key AND version = NEW.version)
           OR (NEW.status = 'promoted' AND key = NEW.key AND status = 'promoted')
    )
    BEGIN
        SELECT RAISE(ABORT, 'strategies version is immutable: REPLACE is forbidden');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_strategies_promote_requires_trial_insert
    BEFORE INSERT ON strategies
    WHEN NEW.status = 'promoted' AND NOT EXISTS (
        SELECT 1 FROM strategy_trials
        WHERE spec_hash = NEW.spec_hash
          AND protocol_version = 'strategy-proto-v1.0'
          AND oos_start = '2022-12-01'
          AND verdict = 'promotable'
          AND mode = 'promote_check'
          AND dev_pass = 1
          AND fdr_pass = 1
          AND oos_pass = 1
          AND data_tier = 'tradeable_etf'
          AND survivorship_unverified = 0
          AND evidence_grade = 'dev_significant_oos_consistent'
    )
    BEGIN
        SELECT RAISE(ABORT, 'strategies promotion requires a verified promotable trial');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_strategies_promote_requires_trial_update
    BEFORE UPDATE OF status ON strategies
    WHEN NEW.status = 'promoted'
    BEGIN
        SELECT CASE
            WHEN EXISTS (
                SELECT 1 FROM strategies
                WHERE key = NEW.key AND status = 'promoted' AND id != NEW.id
            )
                THEN RAISE(ABORT, 'strategies promotion conflict: another version is promoted')
            WHEN NOT EXISTS (
                SELECT 1 FROM strategy_trials
                WHERE spec_hash = NEW.spec_hash
                  AND protocol_version = 'strategy-proto-v1.0'
                  AND oos_start = '2022-12-01'
                  AND verdict = 'promotable'
                  AND mode = 'promote_check'
                  AND dev_pass = 1
                  AND fdr_pass = 1
                  AND oos_pass = 1
                  AND data_tier = 'tradeable_etf'
                  AND survivorship_unverified = 0
                  AND evidence_grade = 'dev_significant_oos_consistent'
            )
                THEN RAISE(ABORT, 'strategies promotion requires a verified promotable trial')
        END;
    END;

    CREATE TABLE IF NOT EXISTS simulation_runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT CHECK (typeof(id) = 'integer' AND id >= 1),
        created_at TEXT NOT NULL CHECK (typeof(created_at) = 'text'),
        mc_version TEXT NOT NULL CHECK (
            typeof(mc_version) = 'text' AND length(trim(mc_version)) > 0
        ),
        engine TEXT NOT NULL CHECK (
            typeof(engine) = 'text'
            AND engine IN (
                'block_bootstrap',
                'cbb',
                'timing_jitter',
                'regime_stress',
                'garch_fhs'
            )
        ),
        scenario_id TEXT NOT NULL CHECK (
            typeof(scenario_id) = 'text' AND length(trim(scenario_id)) > 0
        ),
        strategy_id INTEGER REFERENCES strategies(id) CHECK (
            strategy_id IS NULL OR typeof(strategy_id) = 'integer'
        ),
        event_id INTEGER REFERENCES events(id) CHECK (
            event_id IS NULL OR typeof(event_id) = 'integer'
        ),
        spec_hash TEXT NOT NULL CHECK (
            typeof(spec_hash) = 'text' AND length(trim(spec_hash)) > 0
        ),
        data_fingerprint TEXT NOT NULL CHECK (
            typeof(data_fingerprint) = 'text' AND length(trim(data_fingerprint)) > 0
        ),
        config_hash TEXT NOT NULL CHECK (
            typeof(config_hash) = 'text' AND length(trim(config_hash)) > 0
        ),
        mc_seed TEXT NOT NULL CHECK (
            typeof(mc_seed) = 'text' AND length(trim(mc_seed)) > 0
        ),
        split TEXT NOT NULL CHECK (
            typeof(split) = 'text' AND split IN ('dev_only', 'full_unsealed')
        ),
        n_paths INTEGER NOT NULL CHECK (typeof(n_paths) = 'integer' AND n_paths >= 1),
        horizon_sessions INTEGER NOT NULL CHECK (
            typeof(horizon_sessions) = 'integer' AND horizon_sessions >= 1
        ),
        actor TEXT NOT NULL CHECK (typeof(actor) = 'text' AND actor IN ('human', 'agent')),
        actor_id TEXT CHECK (actor_id IS NULL OR typeof(actor_id) = 'text'),
        report_json TEXT NOT NULL CHECK (
            typeof(report_json) = 'text'
            AND json_valid(report_json) = 1
            AND json_type(report_json) = 'object'
        )
    );
    CREATE UNIQUE INDEX IF NOT EXISTS idx_simulation_runs_dedup
        ON simulation_runs (spec_hash, data_fingerprint, config_hash);
    CREATE INDEX IF NOT EXISTS idx_simulation_runs_strategy
        ON simulation_runs (strategy_id, created_at DESC, id DESC);
    CREATE INDEX IF NOT EXISTS idx_simulation_runs_event
        ON simulation_runs (event_id, created_at DESC, id DESC);
    CREATE INDEX IF NOT EXISTS idx_simulation_runs_spec_hash
        ON simulation_runs (spec_hash, created_at DESC, id DESC);
    """,
    # Allow `not_applicable` freshness state for non-SEC tickers + add composite hot-path indexes
    # across ledgers, entities, simulations, and instruments (v5-a3).
    """
    CREATE TABLE dataset_freshness_new (
        dataset_key TEXT PRIMARY KEY,
        dataset_group TEXT NOT NULL CHECK (
            dataset_group IN ('bars', 'macro', 'iv', 'positioning', 'fundamentals')
        ),
        source TEXT NOT NULL,
        as_of TEXT,
        sla_sessions INTEGER NOT NULL DEFAULT 1,
        state TEXT NOT NULL CHECK (
            state IN ('ok', 'stale', 'quarantined', 'missing', 'not_applicable')
        ),
        last_error TEXT,
        updated_at TEXT NOT NULL
    );
    INSERT INTO dataset_freshness_new (
        dataset_key, dataset_group, source, as_of, sla_sessions, state, last_error, updated_at
    )
    SELECT dataset_key, dataset_group, source, as_of, sla_sessions, state, last_error, updated_at
    FROM dataset_freshness;
    DROP TABLE dataset_freshness;
    ALTER TABLE dataset_freshness_new RENAME TO dataset_freshness;

    CREATE INDEX IF NOT EXISTS idx_instruments_kind
        ON instruments (kind);
    CREATE INDEX IF NOT EXISTS idx_event_trials_ver_hash_id
        ON event_trials (events_version, spec_hash, id);
    CREATE INDEX IF NOT EXISTS idx_event_trials_ver_first
        ON event_trials (events_version, is_first_for_hash);
    CREATE INDEX IF NOT EXISTS idx_strategy_trials_proto_first
        ON strategy_trials (protocol_version, is_first_for_hash);
    CREATE INDEX IF NOT EXISTS idx_strategy_trials_fam_proto_verdict
        ON strategy_trials (hypothesis_family, protocol_version, verdict);
    CREATE INDEX IF NOT EXISTS idx_events_status_key_ver
        ON events (status, key, version DESC);
    CREATE INDEX IF NOT EXISTS idx_strategies_status_key_ver
        ON strategies (status, key, version DESC);
    CREATE INDEX IF NOT EXISTS idx_simulation_runs_engine_created
        ON simulation_runs (engine, created_at DESC);
    """,
    # Migration #23: upgrade `strategy_trials` ledger and `strategies` promotion triggers to
    # support `strategy-proto-v1.1` alongside historical `strategy-proto-v1.0` rows while
    # preserving every existing row & `id`/`prev_row_hash`/`row_hash` byte-identically and
    # scoping `family_immutable` + `is_first_for_hash` uniqueness per `protocol_version` (v5-b3).
    """
    CREATE TABLE strategy_trials_v23 (
        id INTEGER PRIMARY KEY AUTOINCREMENT CHECK (typeof(id) = 'integer' AND id >= 1),
        created_at TEXT NOT NULL CHECK (typeof(created_at) = 'text'),
        engine_version TEXT NOT NULL CHECK (
            typeof(engine_version) = 'text' AND length(trim(engine_version)) > 0
        ),
        protocol_version TEXT NOT NULL CHECK (
            typeof(protocol_version) = 'text'
            AND protocol_version IN ('strategy-proto-v1.0', 'strategy-proto-v1.1')
        ),
        spec_hash TEXT NOT NULL CHECK (typeof(spec_hash) = 'text' AND length(spec_hash) = 64),
        spec_json TEXT NOT NULL CHECK (typeof(spec_json) = 'text'),
        hypothesis_family TEXT NOT NULL CHECK (
            typeof(hypothesis_family) = 'text' AND length(trim(hypothesis_family)) > 0
        ),
        objective_enum TEXT NOT NULL CHECK (
            typeof(objective_enum) = 'text'
            AND objective_enum IN ('risk_adjusted', 'drawdown', 'dip_buy')
        ),
        mode TEXT NOT NULL CHECK (typeof(mode) = 'text' AND mode IN ('explore', 'promote_check')),
        actor TEXT NOT NULL CHECK (typeof(actor) = 'text' AND actor IN ('human', 'agent')),
        actor_id TEXT CHECK (actor_id IS NULL OR typeof(actor_id) = 'text'),
        strategy_id INTEGER REFERENCES strategies(id) CHECK (
            strategy_id IS NULL OR typeof(strategy_id) = 'integer'
        ),
        data_fingerprint TEXT NOT NULL CHECK (typeof(data_fingerprint) = 'text'),
        data_tier TEXT NOT NULL CHECK (
            typeof(data_tier) = 'text'
            AND data_tier IN ('tradeable_etf', 'untradeable_index', 'synthetic_tr')
        ),
        survivorship_unverified INTEGER NOT NULL DEFAULT 0 CHECK (
            typeof(survivorship_unverified) = 'integer' AND survivorship_unverified IN (0, 1)
        ),
        dev_start TEXT CHECK (dev_start IS NULL OR typeof(dev_start) = 'text'),
        dev_end TEXT CHECK (dev_end IS NULL OR typeof(dev_end) = 'text'),
        oos_start TEXT NOT NULL CHECK (
            typeof(oos_start) = 'text' AND oos_start = '2022-12-01'
        ),
        oos_end TEXT CHECK (oos_end IS NULL OR typeof(oos_end) = 'text'),
        n_sessions_dev INTEGER CHECK (
            n_sessions_dev IS NULL OR typeof(n_sessions_dev) = 'integer'
        ),
        n_sessions_oos INTEGER CHECK (
            n_sessions_oos IS NULL OR typeof(n_sessions_oos) = 'integer'
        ),
        stat_obs REAL CHECK (stat_obs IS NULL OR typeof(stat_obs) IN ('integer', 'real')),
        p_value REAL CHECK (
            p_value IS NULL
            OR (typeof(p_value) IN ('integer', 'real') AND p_value >= 0.0 AND p_value <= 1.0)
        ),
        n_perm INTEGER CHECK (n_perm IS NULL OR typeof(n_perm) = 'integer'),
        perm_seed TEXT CHECK (perm_seed IS NULL OR typeof(perm_seed) = 'text'),
        is_first_for_hash INTEGER NOT NULL CHECK (
            typeof(is_first_for_hash) = 'integer' AND is_first_for_hash IN (0, 1)
        ),
        fdr_m INTEGER CHECK (fdr_m IS NULL OR typeof(fdr_m) = 'integer'),
        fdr_threshold REAL CHECK (
            fdr_threshold IS NULL
            OR (
                typeof(fdr_threshold) IN ('integer', 'real')
                AND fdr_threshold >= 0.0
                AND fdr_threshold <= 1.0
            )
        ),
        fdr_pass INTEGER CHECK (
            fdr_pass IS NULL OR (typeof(fdr_pass) = 'integer' AND fdr_pass IN (0, 1))
        ),
        dev_pass INTEGER CHECK (
            dev_pass IS NULL OR (typeof(dev_pass) = 'integer' AND dev_pass IN (0, 1))
        ),
        oos_pass INTEGER CHECK (
            oos_pass IS NULL OR (typeof(oos_pass) = 'integer' AND oos_pass IN (0, 1))
        ),
        oos_peek_count INTEGER NOT NULL DEFAULT 0 CHECK (
            typeof(oos_peek_count) = 'integer' AND oos_peek_count >= 0
        ),
        verdict TEXT NOT NULL CHECK (
            typeof(verdict) = 'text'
            AND verdict IN (
                'fail_dev', 'pass_dev', 'fail_fdr', 'fail_oos',
                'insufficient_oos', 'promotable', 'error'
            )
        ),
        evidence_grade TEXT CHECK (
            evidence_grade IS NULL
            OR (
                typeof(evidence_grade) = 'text'
                AND evidence_grade = 'dev_significant_oos_consistent'
            )
        ),
        lineage_json TEXT NOT NULL CHECK (
            typeof(lineage_json) = 'text'
            AND json_valid(lineage_json) = 1
            AND json_type(lineage_json) = 'object'
        ),
        python_version TEXT NOT NULL CHECK (
            typeof(python_version) = 'text' AND length(trim(python_version)) > 0
        ),
        report_json TEXT NOT NULL CHECK (
            typeof(report_json) = 'text'
            AND json_valid(report_json) = 1
            AND json_type(report_json) = 'object'
        ),
        prev_row_hash TEXT CHECK (prev_row_hash IS NULL OR typeof(prev_row_hash) = 'text'),
        row_hash TEXT NOT NULL UNIQUE CHECK (
            typeof(row_hash) = 'text' AND length(row_hash) = 64
        ),
        CHECK (
            verdict != 'promotable' OR (
                mode IS 'promote_check'
                AND protocol_version IN ('strategy-proto-v1.0', 'strategy-proto-v1.1')
                AND oos_start IS '2022-12-01'
                AND dev_pass IS 1
                AND fdr_pass IS 1
                AND oos_pass IS 1
                AND p_value IS NOT NULL
                AND oos_peek_count BETWEEN 1 AND 3
                AND data_tier IS 'tradeable_etf'
                AND survivorship_unverified IS 0
                AND evidence_grade IS 'dev_significant_oos_consistent'
            )
        ),
        CHECK (
            verdict != 'pass_dev' OR (dev_pass IS 1 AND p_value IS NOT NULL)
        ),
        CHECK (
            verdict != 'fail_dev' OR (
                dev_pass IS 0
                AND fdr_pass IS NULL
                AND oos_pass IS NULL
                AND evidence_grade IS NULL
            )
        ),
        CHECK (
            verdict != 'fail_fdr' OR (
                mode IS 'promote_check'
                AND dev_pass IS 1
                AND fdr_pass IS 0
                AND oos_pass IS NULL
                AND p_value IS NOT NULL
            )
        ),
        CHECK (
            verdict NOT IN ('fail_oos', 'insufficient_oos') OR (
                mode IS 'promote_check'
                AND dev_pass IS 1
                AND fdr_pass IS 1
                AND oos_pass IS 0
                AND p_value IS NOT NULL
            )
        ),
        CHECK (
            NOT (mode IS 'promote_check' AND oos_pass IS 0)
            OR verdict IN ('fail_oos', 'insufficient_oos')
        ),
        CHECK (
            NOT (mode IS 'promote_check' AND verdict IS 'pass_dev')
            OR (
                dev_pass IS 1
                AND (data_tier != 'tradeable_etf' OR survivorship_unverified IS 1)
                AND (
                    (fdr_pass IS NULL AND oos_pass IS NULL)
                    OR (fdr_pass IS 1 AND oos_pass IS 1)
                )
            )
        ),
        CHECK (
            verdict != 'error' OR (
                dev_pass IS NULL
                AND fdr_pass IS NULL
                AND fdr_m IS NULL
                AND fdr_threshold IS NULL
                AND oos_pass IS NULL
                AND evidence_grade IS NULL
            )
        ),
        CHECK (
            mode != 'explore' OR (
                fdr_pass IS NULL
                AND oos_pass IS NULL
                AND evidence_grade IS NULL
                AND verdict IN ('fail_dev', 'pass_dev', 'error')
            )
        ),
        CHECK (
            evidence_grade IS NULL OR oos_pass IS 1
        ),
        CHECK (
            mode != 'promote_check' OR dev_pass != 1 OR p_value IS NOT NULL
        )
    );
    INSERT INTO strategy_trials_v23 (
        id, created_at, engine_version, protocol_version, spec_hash, spec_json,
        hypothesis_family, objective_enum, mode, actor, actor_id, strategy_id,
        data_fingerprint, data_tier, survivorship_unverified, dev_start, dev_end,
        oos_start, oos_end, n_sessions_dev, n_sessions_oos, stat_obs, p_value,
        n_perm, perm_seed, is_first_for_hash, fdr_m, fdr_threshold, fdr_pass,
        dev_pass, oos_pass, oos_peek_count, verdict, evidence_grade, lineage_json,
        python_version, report_json, prev_row_hash, row_hash
    )
    SELECT
        id, created_at, engine_version, protocol_version, spec_hash, spec_json,
        hypothesis_family, objective_enum, mode, actor, actor_id, strategy_id,
        data_fingerprint, data_tier, survivorship_unverified, dev_start, dev_end,
        oos_start, oos_end, n_sessions_dev, n_sessions_oos, stat_obs, p_value,
        n_perm, perm_seed, is_first_for_hash, fdr_m, fdr_threshold, fdr_pass,
        dev_pass, oos_pass, oos_peek_count, verdict, evidence_grade, lineage_json,
        python_version, report_json, prev_row_hash, row_hash
    FROM strategy_trials
    ORDER BY id ASC;
    DROP TRIGGER IF EXISTS trg_strategies_promote_requires_trial_insert;
    DROP TRIGGER IF EXISTS trg_strategies_promote_requires_trial_update;
    DROP TABLE strategy_trials;
    ALTER TABLE strategy_trials_v23 RENAME TO strategy_trials;
    CREATE INDEX IF NOT EXISTS idx_strategy_trials_spec_hash
        ON strategy_trials (spec_hash);
    CREATE INDEX IF NOT EXISTS idx_strategy_trials_family
        ON strategy_trials (hypothesis_family);
    CREATE INDEX IF NOT EXISTS idx_strategy_trials_gate_key
        ON strategy_trials (engine_version, protocol_version, spec_hash, data_fingerprint);
    CREATE INDEX IF NOT EXISTS idx_strategy_trials_proto_first
        ON strategy_trials (protocol_version, is_first_for_hash);
    CREATE INDEX IF NOT EXISTS idx_strategy_trials_fam_proto_verdict
        ON strategy_trials (hypothesis_family, protocol_version, verdict);
    CREATE TRIGGER IF NOT EXISTS trg_strategy_trials_no_update
    BEFORE UPDATE ON strategy_trials
    BEGIN
        SELECT RAISE(ABORT, 'strategy_trials is append-only');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_strategy_trials_no_delete
    BEFORE DELETE ON strategy_trials
    BEGIN
        SELECT RAISE(ABORT, 'strategy_trials is append-only');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_strategy_trials_family_immutable
    BEFORE INSERT ON strategy_trials
    WHEN EXISTS (
        SELECT 1 FROM strategy_trials
        WHERE spec_hash = NEW.spec_hash
          AND protocol_version = NEW.protocol_version
          AND hypothesis_family != NEW.hypothesis_family
    )
    BEGIN
        SELECT RAISE(ABORT, 'strategy spec_hash hypothesis_family is immutable');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_strategy_trials_append_only_insert
    BEFORE INSERT ON strategy_trials
    BEGIN
        SELECT CASE
            WHEN EXISTS (SELECT 1 FROM strategy_trials WHERE id = NEW.id)
                THEN RAISE(ABORT, 'strategy_trials is append-only: REPLACE is forbidden')
            WHEN EXISTS (SELECT 1 FROM strategy_trials WHERE row_hash = NEW.row_hash)
                THEN RAISE(ABORT, 'strategy_trials is append-only: duplicate row_hash is forbidden')
            WHEN NEW.id != -1
                THEN RAISE(ABORT, 'strategy_trials is append-only: explicit id is forbidden')
            WHEN NEW.protocol_version NOT IN ('strategy-proto-v1.0', 'strategy-proto-v1.1')
                THEN RAISE(ABORT, 'strategy_trials unsupported protocol_version')
            WHEN NEW.is_first_for_hash = 1 AND EXISTS (
                SELECT 1 FROM strategy_trials
                WHERE spec_hash = NEW.spec_hash
                  AND protocol_version = NEW.protocol_version
                  AND is_first_for_hash = 1
            )
                THEN RAISE(
                    ABORT, 'strategy_trials duplicate is_first_for_hash for protocol_version'
                )
            WHEN NEW.prev_row_hash IS NOT (
                SELECT row_hash FROM strategy_trials ORDER BY id DESC LIMIT 1
            )
                THEN RAISE(ABORT, 'strategy_trials hash chain mismatch on insert')
        END;
    END;

    CREATE TRIGGER IF NOT EXISTS trg_strategies_promote_requires_trial_insert
    BEFORE INSERT ON strategies
    WHEN NEW.status = 'promoted' AND NOT EXISTS (
        SELECT 1 FROM strategy_trials
        WHERE spec_hash = NEW.spec_hash
          AND protocol_version IN ('strategy-proto-v1.0', 'strategy-proto-v1.1')
          AND oos_start = '2022-12-01'
          AND verdict = 'promotable'
          AND mode = 'promote_check'
          AND dev_pass = 1
          AND fdr_pass = 1
          AND oos_pass = 1
          AND data_tier = 'tradeable_etf'
          AND survivorship_unverified = 0
          AND evidence_grade = 'dev_significant_oos_consistent'
    )
    BEGIN
        SELECT RAISE(ABORT, 'strategies promotion requires a verified promotable trial');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_strategies_promote_requires_trial_update
    BEFORE UPDATE OF status ON strategies
    WHEN NEW.status = 'promoted'
    BEGIN
        SELECT CASE
            WHEN EXISTS (
                SELECT 1 FROM strategies
                WHERE key = NEW.key AND status = 'promoted' AND id != NEW.id
            )
                THEN RAISE(ABORT, 'strategies promotion conflict: another version is promoted')
            WHEN NOT EXISTS (
                SELECT 1 FROM strategy_trials
                WHERE spec_hash = NEW.spec_hash
                  AND protocol_version IN ('strategy-proto-v1.0', 'strategy-proto-v1.1')
                  AND oos_start = '2022-12-01'
                  AND verdict = 'promotable'
                  AND mode = 'promote_check'
                  AND dev_pass = 1
                  AND fdr_pass = 1
                  AND oos_pass = 1
                  AND data_tier = 'tradeable_etf'
                  AND survivorship_unverified = 0
                  AND evidence_grade = 'dev_significant_oos_consistent'
            )
                THEN RAISE(ABORT, 'strategies promotion requires a verified promotable trial')
        END;
    END;
    """,
    # Migration #24: upgrade `strategy_trials` ledger and `strategies` promotion triggers to
    # support `strategy-proto-v1.2` alongside historical `strategy-proto-v1.0` and
    # `strategy-proto-v1.1` rows while preserving every existing row, `id`/`prev_row_hash`/
    # `row_hash`/`sqlite_sequence` byte-identically, isolating v1.2 FDR buckets, and keeping
    # cross-protocol OOS peek counts locked (v5-d2).
    """
    CREATE TABLE strategy_trials_v24 (
        id INTEGER PRIMARY KEY AUTOINCREMENT CHECK (typeof(id) = 'integer' AND id >= 1),
        created_at TEXT NOT NULL CHECK (typeof(created_at) = 'text'),
        engine_version TEXT NOT NULL CHECK (
            typeof(engine_version) = 'text' AND length(trim(engine_version)) > 0
        ),
        protocol_version TEXT NOT NULL CHECK (
            typeof(protocol_version) = 'text'
            AND protocol_version IN (
                'strategy-proto-v1.0', 'strategy-proto-v1.1', 'strategy-proto-v1.2'
            )
        ),
        spec_hash TEXT NOT NULL CHECK (typeof(spec_hash) = 'text' AND length(spec_hash) = 64),
        spec_json TEXT NOT NULL CHECK (typeof(spec_json) = 'text'),
        hypothesis_family TEXT NOT NULL CHECK (
            typeof(hypothesis_family) = 'text' AND length(trim(hypothesis_family)) > 0
        ),
        objective_enum TEXT NOT NULL CHECK (
            typeof(objective_enum) = 'text'
            AND objective_enum IN ('risk_adjusted', 'drawdown', 'dip_buy')
        ),
        mode TEXT NOT NULL CHECK (typeof(mode) = 'text' AND mode IN ('explore', 'promote_check')),
        actor TEXT NOT NULL CHECK (typeof(actor) = 'text' AND actor IN ('human', 'agent')),
        actor_id TEXT CHECK (actor_id IS NULL OR typeof(actor_id) = 'text'),
        strategy_id INTEGER REFERENCES strategies(id) CHECK (
            strategy_id IS NULL OR typeof(strategy_id) = 'integer'
        ),
        data_fingerprint TEXT NOT NULL CHECK (typeof(data_fingerprint) = 'text'),
        data_tier TEXT NOT NULL CHECK (
            typeof(data_tier) = 'text'
            AND data_tier IN ('tradeable_etf', 'untradeable_index', 'synthetic_tr')
        ),
        survivorship_unverified INTEGER NOT NULL DEFAULT 0 CHECK (
            typeof(survivorship_unverified) = 'integer' AND survivorship_unverified IN (0, 1)
        ),
        dev_start TEXT CHECK (dev_start IS NULL OR typeof(dev_start) = 'text'),
        dev_end TEXT CHECK (dev_end IS NULL OR typeof(dev_end) = 'text'),
        oos_start TEXT NOT NULL CHECK (
            typeof(oos_start) = 'text' AND oos_start = '2022-12-01'
        ),
        oos_end TEXT CHECK (oos_end IS NULL OR typeof(oos_end) = 'text'),
        n_sessions_dev INTEGER CHECK (
            n_sessions_dev IS NULL OR typeof(n_sessions_dev) = 'integer'
        ),
        n_sessions_oos INTEGER CHECK (
            n_sessions_oos IS NULL OR typeof(n_sessions_oos) = 'integer'
        ),
        stat_obs REAL CHECK (stat_obs IS NULL OR typeof(stat_obs) IN ('integer', 'real')),
        p_value REAL CHECK (
            p_value IS NULL
            OR (typeof(p_value) IN ('integer', 'real') AND p_value >= 0.0 AND p_value <= 1.0)
        ),
        n_perm INTEGER CHECK (n_perm IS NULL OR typeof(n_perm) = 'integer'),
        perm_seed TEXT CHECK (perm_seed IS NULL OR typeof(perm_seed) = 'text'),
        is_first_for_hash INTEGER NOT NULL CHECK (
            typeof(is_first_for_hash) = 'integer' AND is_first_for_hash IN (0, 1)
        ),
        fdr_m INTEGER CHECK (fdr_m IS NULL OR typeof(fdr_m) = 'integer'),
        fdr_threshold REAL CHECK (
            fdr_threshold IS NULL
            OR (
                typeof(fdr_threshold) IN ('integer', 'real')
                AND fdr_threshold >= 0.0
                AND fdr_threshold <= 1.0
            )
        ),
        fdr_pass INTEGER CHECK (
            fdr_pass IS NULL OR (typeof(fdr_pass) = 'integer' AND fdr_pass IN (0, 1))
        ),
        dev_pass INTEGER CHECK (
            dev_pass IS NULL OR (typeof(dev_pass) = 'integer' AND dev_pass IN (0, 1))
        ),
        oos_pass INTEGER CHECK (
            oos_pass IS NULL OR (typeof(oos_pass) = 'integer' AND oos_pass IN (0, 1))
        ),
        oos_peek_count INTEGER NOT NULL DEFAULT 0 CHECK (
            typeof(oos_peek_count) = 'integer' AND oos_peek_count >= 0
        ),
        verdict TEXT NOT NULL CHECK (
            typeof(verdict) = 'text'
            AND verdict IN (
                'fail_dev', 'pass_dev', 'fail_fdr', 'fail_oos',
                'insufficient_oos', 'promotable', 'error'
            )
        ),
        evidence_grade TEXT CHECK (
            evidence_grade IS NULL
            OR (
                typeof(evidence_grade) = 'text'
                AND evidence_grade = 'dev_significant_oos_consistent'
            )
        ),
        lineage_json TEXT NOT NULL CHECK (
            typeof(lineage_json) = 'text'
            AND json_valid(lineage_json) = 1
            AND json_type(lineage_json) = 'object'
        ),
        python_version TEXT NOT NULL CHECK (
            typeof(python_version) = 'text' AND length(trim(python_version)) > 0
        ),
        report_json TEXT NOT NULL CHECK (
            typeof(report_json) = 'text'
            AND json_valid(report_json) = 1
            AND json_type(report_json) = 'object'
        ),
        prev_row_hash TEXT CHECK (prev_row_hash IS NULL OR typeof(prev_row_hash) = 'text'),
        row_hash TEXT NOT NULL UNIQUE CHECK (
            typeof(row_hash) = 'text' AND length(row_hash) = 64
        ),
        CHECK (
            verdict != 'promotable' OR (
                mode IS 'promote_check'
                AND protocol_version IN (
                    'strategy-proto-v1.0', 'strategy-proto-v1.1', 'strategy-proto-v1.2'
                )
                AND oos_start IS '2022-12-01'
                AND dev_pass IS 1
                AND fdr_pass IS 1
                AND oos_pass IS 1
                AND p_value IS NOT NULL
                AND oos_peek_count BETWEEN 1 AND 3
                AND data_tier IS 'tradeable_etf'
                AND survivorship_unverified IS 0
                AND evidence_grade IS 'dev_significant_oos_consistent'
            )
        ),
        CHECK (
            verdict != 'pass_dev' OR (dev_pass IS 1 AND p_value IS NOT NULL)
        ),
        CHECK (
            verdict != 'fail_dev' OR (
                dev_pass IS 0
                AND fdr_pass IS NULL
                AND oos_pass IS NULL
                AND evidence_grade IS NULL
            )
        ),
        CHECK (
            verdict != 'fail_fdr' OR (
                mode IS 'promote_check'
                AND dev_pass IS 1
                AND fdr_pass IS 0
                AND oos_pass IS NULL
                AND p_value IS NOT NULL
            )
        ),
        CHECK (
            verdict NOT IN ('fail_oos', 'insufficient_oos') OR (
                mode IS 'promote_check'
                AND dev_pass IS 1
                AND fdr_pass IS 1
                AND oos_pass IS 0
                AND p_value IS NOT NULL
            )
        ),
        CHECK (
            NOT (mode IS 'promote_check' AND oos_pass IS 0)
            OR verdict IN ('fail_oos', 'insufficient_oos')
        ),
        CHECK (
            NOT (mode IS 'promote_check' AND verdict IS 'pass_dev')
            OR (
                dev_pass IS 1
                AND (data_tier != 'tradeable_etf' OR survivorship_unverified IS 1)
                AND (
                    (fdr_pass IS NULL AND oos_pass IS NULL)
                    OR (fdr_pass IS 1 AND oos_pass IS 1)
                )
            )
        ),
        CHECK (
            verdict != 'error' OR (
                dev_pass IS NULL
                AND fdr_pass IS NULL
                AND fdr_m IS NULL
                AND fdr_threshold IS NULL
                AND oos_pass IS NULL
                AND evidence_grade IS NULL
            )
        ),
        CHECK (
            mode != 'explore' OR (
                fdr_pass IS NULL
                AND oos_pass IS NULL
                AND evidence_grade IS NULL
                AND verdict IN ('fail_dev', 'pass_dev', 'error')
            )
        ),
        CHECK (
            evidence_grade IS NULL OR oos_pass IS 1
        ),
        CHECK (
            mode != 'promote_check' OR dev_pass != 1 OR p_value IS NOT NULL
        )
    );
    INSERT INTO strategy_trials_v24 (
        id, created_at, engine_version, protocol_version, spec_hash, spec_json,
        hypothesis_family, objective_enum, mode, actor, actor_id, strategy_id,
        data_fingerprint, data_tier, survivorship_unverified, dev_start, dev_end,
        oos_start, oos_end, n_sessions_dev, n_sessions_oos, stat_obs, p_value,
        n_perm, perm_seed, is_first_for_hash, fdr_m, fdr_threshold, fdr_pass,
        dev_pass, oos_pass, oos_peek_count, verdict, evidence_grade, lineage_json,
        python_version, report_json, prev_row_hash, row_hash
    )
    SELECT
        id, created_at, engine_version, protocol_version, spec_hash, spec_json,
        hypothesis_family, objective_enum, mode, actor, actor_id, strategy_id,
        data_fingerprint, data_tier, survivorship_unverified, dev_start, dev_end,
        oos_start, oos_end, n_sessions_dev, n_sessions_oos, stat_obs, p_value,
        n_perm, perm_seed, is_first_for_hash, fdr_m, fdr_threshold, fdr_pass,
        dev_pass, oos_pass, oos_peek_count, verdict, evidence_grade, lineage_json,
        python_version, report_json, prev_row_hash, row_hash
    FROM strategy_trials
    ORDER BY id ASC;
    DROP TRIGGER IF EXISTS trg_strategies_promote_requires_trial_insert;
    DROP TRIGGER IF EXISTS trg_strategies_promote_requires_trial_update;
    DROP TABLE strategy_trials;
    ALTER TABLE strategy_trials_v24 RENAME TO strategy_trials;
    CREATE INDEX IF NOT EXISTS idx_strategy_trials_spec_hash
        ON strategy_trials (spec_hash);
    CREATE INDEX IF NOT EXISTS idx_strategy_trials_family
        ON strategy_trials (hypothesis_family);
    CREATE INDEX IF NOT EXISTS idx_strategy_trials_gate_key
        ON strategy_trials (engine_version, protocol_version, spec_hash, data_fingerprint);
    CREATE INDEX IF NOT EXISTS idx_strategy_trials_proto_first
        ON strategy_trials (protocol_version, is_first_for_hash);
    CREATE INDEX IF NOT EXISTS idx_strategy_trials_fam_proto_verdict
        ON strategy_trials (hypothesis_family, protocol_version, verdict);
    CREATE TRIGGER IF NOT EXISTS trg_strategy_trials_no_update
    BEFORE UPDATE ON strategy_trials
    BEGIN
        SELECT RAISE(ABORT, 'strategy_trials is append-only');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_strategy_trials_no_delete
    BEFORE DELETE ON strategy_trials
    BEGIN
        SELECT RAISE(ABORT, 'strategy_trials is append-only');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_strategy_trials_family_immutable
    BEFORE INSERT ON strategy_trials
    WHEN EXISTS (
        SELECT 1 FROM strategy_trials
        WHERE spec_hash = NEW.spec_hash
          AND protocol_version = NEW.protocol_version
          AND hypothesis_family != NEW.hypothesis_family
    )
    BEGIN
        SELECT RAISE(ABORT, 'strategy spec_hash hypothesis_family is immutable');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_strategy_trials_append_only_insert
    BEFORE INSERT ON strategy_trials
    BEGIN
        SELECT CASE
            WHEN EXISTS (SELECT 1 FROM strategy_trials WHERE id = NEW.id)
                THEN RAISE(ABORT, 'strategy_trials is append-only: REPLACE is forbidden')
            WHEN EXISTS (SELECT 1 FROM strategy_trials WHERE row_hash = NEW.row_hash)
                THEN RAISE(ABORT, 'strategy_trials is append-only: duplicate row_hash is forbidden')
            WHEN NEW.id != -1
                THEN RAISE(ABORT, 'strategy_trials is append-only: explicit id is forbidden')
            WHEN NEW.protocol_version NOT IN (
                'strategy-proto-v1.0', 'strategy-proto-v1.1', 'strategy-proto-v1.2'
            )
                THEN RAISE(ABORT, 'strategy_trials unsupported protocol_version')
            WHEN NEW.is_first_for_hash = 1 AND EXISTS (
                SELECT 1 FROM strategy_trials
                WHERE spec_hash = NEW.spec_hash
                  AND protocol_version = NEW.protocol_version
                  AND is_first_for_hash = 1
            )
                THEN RAISE(
                    ABORT, 'strategy_trials duplicate is_first_for_hash for protocol_version'
                )
            WHEN NEW.prev_row_hash IS NOT (
                SELECT row_hash FROM strategy_trials ORDER BY id DESC LIMIT 1
            )
                THEN RAISE(ABORT, 'strategy_trials hash chain mismatch on insert')
        END;
    END;

    CREATE TRIGGER IF NOT EXISTS trg_strategies_promote_requires_trial_insert
    BEFORE INSERT ON strategies
    WHEN NEW.status = 'promoted' AND NOT EXISTS (
        SELECT 1 FROM strategy_trials
        WHERE spec_hash = NEW.spec_hash
          AND protocol_version IN (
              'strategy-proto-v1.0', 'strategy-proto-v1.1', 'strategy-proto-v1.2'
          )
          AND oos_start = '2022-12-01'
          AND verdict = 'promotable'
          AND mode = 'promote_check'
          AND dev_pass = 1
          AND fdr_pass = 1
          AND oos_pass = 1
          AND data_tier = 'tradeable_etf'
          AND survivorship_unverified = 0
          AND evidence_grade = 'dev_significant_oos_consistent'
    )
    BEGIN
        SELECT RAISE(ABORT, 'strategies promotion requires a verified promotable trial');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_strategies_promote_requires_trial_update
    BEFORE UPDATE OF status ON strategies
    WHEN NEW.status = 'promoted'
    BEGIN
        SELECT CASE
            WHEN EXISTS (
                SELECT 1 FROM strategies
                WHERE key = NEW.key AND status = 'promoted' AND id != NEW.id
            )
                THEN RAISE(ABORT, 'strategies promotion conflict: another version is promoted')
            WHEN NOT EXISTS (
                SELECT 1 FROM strategy_trials
                WHERE spec_hash = NEW.spec_hash
                  AND protocol_version IN (
                      'strategy-proto-v1.0', 'strategy-proto-v1.1', 'strategy-proto-v1.2'
                  )
                  AND oos_start = '2022-12-01'
                  AND verdict = 'promotable'
                  AND mode = 'promote_check'
                  AND dev_pass = 1
                  AND fdr_pass = 1
                  AND oos_pass = 1
                  AND data_tier = 'tradeable_etf'
                  AND survivorship_unverified = 0
                  AND evidence_grade = 'dev_significant_oos_consistent'
            )
                THEN RAISE(ABORT, 'strategies promotion requires a verified promotable trial')
        END;
    END;
    """,
    # Normalize `financial_facts` concepts into `financial_concepts` lookup table and rebuild
    # `financial_facts` as `WITHOUT ROWID` clustered on
    # `(symbol, concept_id, end_date, start_date, unit, accn)` (eliminates duplicate 7-col TEXT
    # autoindex; preserves exact 1:1 PK & PIT `filed <= as_of` queries).
    """
    CREATE TABLE IF NOT EXISTS financial_concepts (
        concept_id INTEGER PRIMARY KEY,
        taxonomy TEXT NOT NULL,
        concept TEXT NOT NULL,
        UNIQUE (taxonomy, concept)
    );
    INSERT OR IGNORE INTO financial_concepts (taxonomy, concept)
        SELECT DISTINCT taxonomy, concept
        FROM financial_facts
        ORDER BY taxonomy, concept;
    CREATE TABLE financial_facts_new (
        symbol TEXT NOT NULL,
        cik TEXT NOT NULL,
        concept_id INTEGER NOT NULL REFERENCES financial_concepts (concept_id),
        start_date TEXT NOT NULL DEFAULT '',
        end_date TEXT NOT NULL,
        value REAL NOT NULL,
        unit TEXT NOT NULL,
        form TEXT NOT NULL,
        accn TEXT NOT NULL,
        filed TEXT NOT NULL,
        PRIMARY KEY (symbol, concept_id, end_date, start_date, unit, accn)
    ) WITHOUT ROWID;
    INSERT INTO financial_facts_new (
        symbol, cik, concept_id, start_date, end_date, value, unit, form, accn, filed
    )
    SELECT
        f.symbol, f.cik, c.concept_id, f.start_date, f.end_date,
        f.value, f.unit, f.form, f.accn, f.filed
    FROM financial_facts AS f
    JOIN financial_concepts AS c
      ON c.taxonomy = f.taxonomy AND c.concept = f.concept
    ORDER BY f.symbol, c.concept_id, f.end_date, f.start_date, f.unit, f.accn;
    DROP TABLE financial_facts;
    ALTER TABLE financial_facts_new RENAME TO financial_facts;
    CREATE INDEX IF NOT EXISTS idx_financial_facts_symbol_filed
        ON financial_facts (symbol, filed);
    """,
    # Migration #26: enable `strategy-proto-v1.3` in `strategy_trials` CHECK & triggers
    # (preserving historical v1.0/v1.1/v1.2 rows & sqlite_sequence byte-identically),
    # add append-only `screening_audit` for conservative censored p=1.0 Stage-1 FDR accounting,
    # and add persistent `splits` table for split facts.
    """
    CREATE TABLE strategy_trials_v26 (
        id INTEGER PRIMARY KEY AUTOINCREMENT CHECK (typeof(id) = 'integer' AND id >= 1),
        created_at TEXT NOT NULL CHECK (typeof(created_at) = 'text'),
        engine_version TEXT NOT NULL CHECK (
            typeof(engine_version) = 'text' AND length(trim(engine_version)) > 0
        ),
        protocol_version TEXT NOT NULL CHECK (
            typeof(protocol_version) = 'text'
            AND protocol_version IN (
                'strategy-proto-v1.0',
                'strategy-proto-v1.1',
                'strategy-proto-v1.2',
                'strategy-proto-v1.3'
            )
        ),
        spec_hash TEXT NOT NULL CHECK (typeof(spec_hash) = 'text' AND length(spec_hash) = 64),
        spec_json TEXT NOT NULL CHECK (typeof(spec_json) = 'text'),
        hypothesis_family TEXT NOT NULL CHECK (
            typeof(hypothesis_family) = 'text' AND length(trim(hypothesis_family)) > 0
        ),
        objective_enum TEXT NOT NULL CHECK (
            typeof(objective_enum) = 'text'
            AND objective_enum IN ('risk_adjusted', 'drawdown', 'dip_buy')
        ),
        mode TEXT NOT NULL CHECK (typeof(mode) = 'text' AND mode IN ('explore', 'promote_check')),
        actor TEXT NOT NULL CHECK (typeof(actor) = 'text' AND actor IN ('human', 'agent')),
        actor_id TEXT CHECK (actor_id IS NULL OR typeof(actor_id) = 'text'),
        strategy_id INTEGER REFERENCES strategies(id) CHECK (
            strategy_id IS NULL OR typeof(strategy_id) = 'integer'
        ),
        data_fingerprint TEXT NOT NULL CHECK (typeof(data_fingerprint) = 'text'),
        data_tier TEXT NOT NULL CHECK (
            typeof(data_tier) = 'text'
            AND data_tier IN ('tradeable_etf', 'untradeable_index', 'synthetic_tr')
        ),
        survivorship_unverified INTEGER NOT NULL DEFAULT 0 CHECK (
            typeof(survivorship_unverified) = 'integer' AND survivorship_unverified IN (0, 1)
        ),
        dev_start TEXT CHECK (dev_start IS NULL OR typeof(dev_start) = 'text'),
        dev_end TEXT CHECK (dev_end IS NULL OR typeof(dev_end) = 'text'),
        oos_start TEXT NOT NULL CHECK (
            typeof(oos_start) = 'text' AND oos_start = '2022-12-01'
        ),
        oos_end TEXT CHECK (oos_end IS NULL OR typeof(oos_end) = 'text'),
        n_sessions_dev INTEGER CHECK (
            n_sessions_dev IS NULL OR typeof(n_sessions_dev) = 'integer'
        ),
        n_sessions_oos INTEGER CHECK (
            n_sessions_oos IS NULL OR typeof(n_sessions_oos) = 'integer'
        ),
        stat_obs REAL CHECK (stat_obs IS NULL OR typeof(stat_obs) IN ('integer', 'real')),
        p_value REAL CHECK (
            p_value IS NULL
            OR (typeof(p_value) IN ('integer', 'real') AND p_value >= 0.0 AND p_value <= 1.0)
        ),
        n_perm INTEGER CHECK (n_perm IS NULL OR typeof(n_perm) = 'integer'),
        perm_seed TEXT CHECK (perm_seed IS NULL OR typeof(perm_seed) = 'text'),
        is_first_for_hash INTEGER NOT NULL CHECK (
            typeof(is_first_for_hash) = 'integer' AND is_first_for_hash IN (0, 1)
        ),
        fdr_m INTEGER CHECK (fdr_m IS NULL OR typeof(fdr_m) = 'integer'),
        fdr_threshold REAL CHECK (
            fdr_threshold IS NULL
            OR (
                typeof(fdr_threshold) IN ('integer', 'real')
                AND fdr_threshold >= 0.0
                AND fdr_threshold <= 1.0
            )
        ),
        fdr_pass INTEGER CHECK (
            fdr_pass IS NULL OR (typeof(fdr_pass) = 'integer' AND fdr_pass IN (0, 1))
        ),
        dev_pass INTEGER CHECK (
            dev_pass IS NULL OR (typeof(dev_pass) = 'integer' AND dev_pass IN (0, 1))
        ),
        oos_pass INTEGER CHECK (
            oos_pass IS NULL OR (typeof(oos_pass) = 'integer' AND oos_pass IN (0, 1))
        ),
        oos_peek_count INTEGER NOT NULL DEFAULT 0 CHECK (
            typeof(oos_peek_count) = 'integer' AND oos_peek_count >= 0
        ),
        verdict TEXT NOT NULL CHECK (
            typeof(verdict) = 'text'
            AND verdict IN (
                'fail_dev', 'pass_dev', 'fail_fdr', 'fail_oos',
                'insufficient_oos', 'promotable', 'error'
            )
        ),
        evidence_grade TEXT CHECK (
            evidence_grade IS NULL
            OR (
                typeof(evidence_grade) = 'text'
                AND evidence_grade = 'dev_significant_oos_consistent'
            )
        ),
        lineage_json TEXT NOT NULL CHECK (
            typeof(lineage_json) = 'text'
            AND json_valid(lineage_json) = 1
            AND json_type(lineage_json) = 'object'
        ),
        python_version TEXT NOT NULL CHECK (
            typeof(python_version) = 'text' AND length(trim(python_version)) > 0
        ),
        report_json TEXT NOT NULL CHECK (
            typeof(report_json) = 'text'
            AND json_valid(report_json) = 1
            AND json_type(report_json) = 'object'
        ),
        prev_row_hash TEXT CHECK (prev_row_hash IS NULL OR typeof(prev_row_hash) = 'text'),
        row_hash TEXT NOT NULL UNIQUE CHECK (
            typeof(row_hash) = 'text' AND length(row_hash) = 64
        ),
        CHECK (
            verdict != 'promotable' OR (
                mode IS 'promote_check'
                AND protocol_version IN (
                    'strategy-proto-v1.0',
                    'strategy-proto-v1.1',
                    'strategy-proto-v1.2',
                    'strategy-proto-v1.3'
                )
                AND oos_start IS '2022-12-01'
                AND dev_pass IS 1
                AND fdr_pass IS 1
                AND oos_pass IS 1
                AND p_value IS NOT NULL
                AND oos_peek_count BETWEEN 1 AND 3
                AND data_tier IS 'tradeable_etf'
                AND survivorship_unverified IS 0
                AND evidence_grade IS 'dev_significant_oos_consistent'
            )
        ),
        CHECK (
            verdict != 'pass_dev' OR (dev_pass IS 1 AND p_value IS NOT NULL)
        ),
        CHECK (
            verdict != 'fail_dev' OR (
                dev_pass IS 0
                AND fdr_pass IS NULL
                AND oos_pass IS NULL
                AND evidence_grade IS NULL
            )
        ),
        CHECK (
            verdict != 'fail_fdr' OR (
                mode IS 'promote_check'
                AND dev_pass IS 1
                AND fdr_pass IS 0
                AND oos_pass IS NULL
                AND p_value IS NOT NULL
            )
        ),
        CHECK (
            verdict NOT IN ('fail_oos', 'insufficient_oos') OR (
                mode IS 'promote_check'
                AND dev_pass IS 1
                AND fdr_pass IS 1
                AND oos_pass IS 0
                AND p_value IS NOT NULL
            )
        ),
        CHECK (
            NOT (mode IS 'promote_check' AND oos_pass IS 0)
            OR verdict IN ('fail_oos', 'insufficient_oos')
        ),
        CHECK (
            NOT (mode IS 'promote_check' AND verdict IS 'pass_dev')
            OR (
                dev_pass IS 1
                AND (data_tier != 'tradeable_etf' OR survivorship_unverified IS 1)
                AND (
                    (fdr_pass IS NULL AND oos_pass IS NULL)
                    OR (fdr_pass IS 1 AND oos_pass IS 1)
                )
            )
        ),
        CHECK (
            verdict != 'error' OR (
                dev_pass IS NULL
                AND fdr_pass IS NULL
                AND fdr_m IS NULL
                AND fdr_threshold IS NULL
                AND oos_pass IS NULL
                AND evidence_grade IS NULL
            )
        ),
        CHECK (
            mode != 'explore' OR (
                fdr_pass IS NULL
                AND oos_pass IS NULL
                AND evidence_grade IS NULL
                AND verdict IN ('fail_dev', 'pass_dev', 'error')
            )
        ),
        CHECK (
            evidence_grade IS NULL OR oos_pass IS 1
        ),
        CHECK (
            mode != 'promote_check' OR dev_pass != 1 OR p_value IS NOT NULL
        )
    );
    INSERT INTO strategy_trials_v26 (
        id, created_at, engine_version, protocol_version, spec_hash, spec_json,
        hypothesis_family, objective_enum, mode, actor, actor_id, strategy_id,
        data_fingerprint, data_tier, survivorship_unverified, dev_start, dev_end,
        oos_start, oos_end, n_sessions_dev, n_sessions_oos, stat_obs, p_value,
        n_perm, perm_seed, is_first_for_hash, fdr_m, fdr_threshold, fdr_pass,
        dev_pass, oos_pass, oos_peek_count, verdict, evidence_grade, lineage_json,
        python_version, report_json, prev_row_hash, row_hash
    )
    SELECT
        id, created_at, engine_version, protocol_version, spec_hash, spec_json,
        hypothesis_family, objective_enum, mode, actor, actor_id, strategy_id,
        data_fingerprint, data_tier, survivorship_unverified, dev_start, dev_end,
        oos_start, oos_end, n_sessions_dev, n_sessions_oos, stat_obs, p_value,
        n_perm, perm_seed, is_first_for_hash, fdr_m, fdr_threshold, fdr_pass,
        dev_pass, oos_pass, oos_peek_count, verdict, evidence_grade, lineage_json,
        python_version, report_json, prev_row_hash, row_hash
    FROM strategy_trials
    ORDER BY id ASC;
    DROP TRIGGER IF EXISTS trg_strategies_promote_requires_trial_insert;
    DROP TRIGGER IF EXISTS trg_strategies_promote_requires_trial_update;
    DROP TABLE strategy_trials;
    ALTER TABLE strategy_trials_v26 RENAME TO strategy_trials;
    CREATE INDEX IF NOT EXISTS idx_strategy_trials_spec_hash
        ON strategy_trials (spec_hash);
    CREATE INDEX IF NOT EXISTS idx_strategy_trials_family
        ON strategy_trials (hypothesis_family);
    CREATE INDEX IF NOT EXISTS idx_strategy_trials_gate_key
        ON strategy_trials (engine_version, protocol_version, spec_hash, data_fingerprint);
    CREATE INDEX IF NOT EXISTS idx_strategy_trials_proto_first
        ON strategy_trials (protocol_version, is_first_for_hash);
    CREATE INDEX IF NOT EXISTS idx_strategy_trials_fam_proto_verdict
        ON strategy_trials (hypothesis_family, protocol_version, verdict);
    CREATE TRIGGER IF NOT EXISTS trg_strategy_trials_no_update
    BEFORE UPDATE ON strategy_trials
    BEGIN
        SELECT RAISE(ABORT, 'strategy_trials is append-only');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_strategy_trials_no_delete
    BEFORE DELETE ON strategy_trials
    BEGIN
        SELECT RAISE(ABORT, 'strategy_trials is append-only');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_strategy_trials_family_immutable
    BEFORE INSERT ON strategy_trials
    WHEN EXISTS (
        SELECT 1 FROM strategy_trials
        WHERE spec_hash = NEW.spec_hash
          AND protocol_version = NEW.protocol_version
          AND hypothesis_family != NEW.hypothesis_family
    )
    BEGIN
        SELECT RAISE(ABORT, 'strategy spec_hash hypothesis_family is immutable');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_strategy_trials_append_only_insert
    BEFORE INSERT ON strategy_trials
    BEGIN
        SELECT CASE
            WHEN EXISTS (SELECT 1 FROM strategy_trials WHERE id = NEW.id)
                THEN RAISE(ABORT, 'strategy_trials is append-only: REPLACE is forbidden')
            WHEN EXISTS (SELECT 1 FROM strategy_trials WHERE row_hash = NEW.row_hash)
                THEN RAISE(ABORT, 'strategy_trials is append-only: duplicate row_hash is forbidden')
            WHEN NEW.id != -1
                THEN RAISE(ABORT, 'strategy_trials is append-only: explicit id is forbidden')
            WHEN NEW.protocol_version NOT IN (
                'strategy-proto-v1.0',
                'strategy-proto-v1.1',
                'strategy-proto-v1.2',
                'strategy-proto-v1.3'
            )
                THEN RAISE(ABORT, 'strategy_trials unsupported protocol_version')
            WHEN NEW.is_first_for_hash = 1 AND EXISTS (
                SELECT 1 FROM strategy_trials
                WHERE spec_hash = NEW.spec_hash
                  AND protocol_version = NEW.protocol_version
                  AND is_first_for_hash = 1
            )
                THEN RAISE(
                    ABORT, 'strategy_trials duplicate is_first_for_hash for protocol_version'
                )
            WHEN NEW.prev_row_hash IS NOT (
                SELECT row_hash FROM strategy_trials ORDER BY id DESC LIMIT 1
            )
                THEN RAISE(ABORT, 'strategy_trials hash chain mismatch on insert')
        END;
    END;

    CREATE TRIGGER IF NOT EXISTS trg_strategies_promote_requires_trial_insert
    BEFORE INSERT ON strategies
    WHEN NEW.status = 'promoted' AND NOT EXISTS (
        SELECT 1 FROM strategy_trials
        WHERE spec_hash = NEW.spec_hash
          AND protocol_version IN (
              'strategy-proto-v1.0',
              'strategy-proto-v1.1',
              'strategy-proto-v1.2',
              'strategy-proto-v1.3'
          )
          AND oos_start = '2022-12-01'
          AND verdict = 'promotable'
          AND mode = 'promote_check'
          AND dev_pass = 1
          AND fdr_pass = 1
          AND oos_pass = 1
          AND data_tier = 'tradeable_etf'
          AND survivorship_unverified = 0
          AND evidence_grade = 'dev_significant_oos_consistent'
    )
    BEGIN
        SELECT RAISE(ABORT, 'strategies promotion requires a verified promotable trial');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_strategies_promote_requires_trial_update
    BEFORE UPDATE OF status ON strategies
    WHEN NEW.status = 'promoted'
    BEGIN
        SELECT CASE
            WHEN EXISTS (
                SELECT 1 FROM strategies
                WHERE key = NEW.key AND status = 'promoted' AND id != NEW.id
            )
                THEN RAISE(ABORT, 'strategies promotion conflict: another version is promoted')
            WHEN NOT EXISTS (
                SELECT 1 FROM strategy_trials
                WHERE spec_hash = NEW.spec_hash
                  AND protocol_version IN (
                      'strategy-proto-v1.0',
                      'strategy-proto-v1.1',
                      'strategy-proto-v1.2',
                      'strategy-proto-v1.3'
                  )
                  AND oos_start = '2022-12-01'
                  AND verdict = 'promotable'
                  AND mode = 'promote_check'
                  AND dev_pass = 1
                  AND fdr_pass = 1
                  AND oos_pass = 1
                  AND data_tier = 'tradeable_etf'
                  AND survivorship_unverified = 0
                  AND evidence_grade = 'dev_significant_oos_consistent'
            )
                THEN RAISE(ABORT, 'strategies promotion requires a verified promotable trial')
        END;
    END;

    CREATE TABLE IF NOT EXISTS screening_audit (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at TEXT NOT NULL CHECK (typeof(created_at) = 'text'),
        kind TEXT NOT NULL CHECK (kind IN ('strategy', 'event')),
        hypothesis_family TEXT NOT NULL CHECK (
            typeof(hypothesis_family) = 'text' AND length(trim(hypothesis_family)) > 0
        ),
        spec_hash TEXT NOT NULL CHECK (typeof(spec_hash) = 'text' AND length(spec_hash) = 64),
        stage TEXT NOT NULL CHECK (typeof(stage) = 'text' AND length(trim(stage)) > 0),
        reason TEXT,
        UNIQUE (kind, hypothesis_family, spec_hash)
    );
    CREATE INDEX IF NOT EXISTS idx_screening_audit_kind_family_stage
        ON screening_audit (kind, hypothesis_family, stage);
    CREATE TRIGGER IF NOT EXISTS trg_screening_audit_no_update
    BEFORE UPDATE ON screening_audit
    BEGIN
        SELECT RAISE(ABORT, 'screening_audit is append-only');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_screening_audit_no_delete
    BEFORE DELETE ON screening_audit
    BEGIN
        SELECT RAISE(ABORT, 'screening_audit is append-only');
    END;

    CREATE TABLE IF NOT EXISTS splits (
        symbol TEXT NOT NULL,
        ex_date TEXT NOT NULL,
        ratio REAL NOT NULL CHECK (ratio > 0.0),
        source TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        PRIMARY KEY (symbol, ex_date)
    );
    """,
    # Migration #27 (v7.0): persistent pre-gzipped screen_snapshots, watchlist plan+portfolio lists,
    # watchlist_triggers, news_briefs, NEWS_* PIT anti-revision triggers, and news freshness group.
    r"""
    CREATE TABLE IF NOT EXISTS screen_snapshots (
        key TEXT PRIMARY KEY,
        generation INTEGER NOT NULL,
        session_day TEXT NOT NULL,
        etag TEXT NOT NULL,
        content_type TEXT NOT NULL,
        gzip_blob BLOB NOT NULL,
        updated_at TEXT NOT NULL
    );

    CREATE TABLE watchlist_new (
        symbol TEXT PRIMARY KEY REFERENCES instruments (symbol),
        list TEXT NOT NULL CHECK (list IN ('index', 'plan', 'portfolio', 'watch')),
        holding INTEGER NOT NULL DEFAULT 0,
        starred INTEGER NOT NULL DEFAULT 0,
        added_at TEXT NOT NULL
    );
    INSERT INTO watchlist_new (symbol, list, holding, starred, added_at)
        SELECT symbol, list, holding, starred, added_at FROM watchlist ORDER BY rowid;
    DROP TABLE watchlist;
    ALTER TABLE watchlist_new RENAME TO watchlist;

    CREATE TABLE IF NOT EXISTS watchlist_triggers (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        symbol TEXT NOT NULL,
        metric TEXT NOT NULL CHECK (
            metric IN (
                'price', 'pe_pct_5y', 'ev_sales', 'pb_now', 'eps_rev_90d', 'days_to_earnings'
            )
        ),
        op TEXT NOT NULL CHECK (op IN ('lt', 'le', 'gt', 'ge')),
        value REAL NOT NULL,
        note TEXT NOT NULL DEFAULT '',
        active INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_watchlist_triggers_symbol_active
        ON watchlist_triggers (symbol, active);

    CREATE TABLE IF NOT EXISTS news_briefs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        dedup_hash TEXT NOT NULL UNIQUE,
        scope TEXT NOT NULL CHECK (scope IN ('macro', 'sector', 'ticker')),
        symbol TEXT,
        pillar TEXT CHECK (
            pillar IS NULL OR pillar IN ('trend', 'vol', 'credit', 'rates', 'cross')
        ),
        catalyst_type TEXT NOT NULL CHECK (
            catalyst_type IN (
                'macro', 'policy', 'earnings', 'guidance', 'sector', 'geopolitics', 'risk'
            )
        ),
        sentiment INTEGER NOT NULL CHECK (sentiment IN (-1, 0, 1)),
        importance INTEGER NOT NULL CHECK (importance BETWEEN 1 AND 3),
        title TEXT NOT NULL,
        summary TEXT NOT NULL,
        tags_json TEXT NOT NULL CHECK (json_valid(tags_json)),
        source_name TEXT NOT NULL,
        source_url TEXT,
        published_at TEXT NOT NULL,
        ingested_at TEXT NOT NULL,
        expires_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_news_briefs_published_at
        ON news_briefs (published_at DESC);
    CREATE INDEX IF NOT EXISTS idx_news_briefs_symbol_published_at
        ON news_briefs (symbol, published_at DESC);
    CREATE INDEX IF NOT EXISTS idx_news_briefs_scope_importance_published_at
        ON news_briefs (scope, importance, published_at DESC);

    CREATE TRIGGER IF NOT EXISTS trg_series_points_news_no_update
    BEFORE UPDATE ON series_points
    WHEN OLD.series LIKE 'NEWS\_%' ESCAPE '\'
      AND OLD.date < date('now', '-2 days')
    BEGIN
        SELECT RAISE(ABORT, 'NEWS_* series_points older than 2 days are immutable');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_series_points_news_no_delete
    BEFORE DELETE ON series_points
    WHEN OLD.series LIKE 'NEWS\_%' ESCAPE '\'
      AND OLD.date < date('now', '-2 days')
    BEGIN
        SELECT RAISE(ABORT, 'NEWS_* series_points older than 2 days are immutable');
    END;

    CREATE TABLE dataset_freshness_new (
        dataset_key TEXT PRIMARY KEY,
        dataset_group TEXT NOT NULL CHECK (
            dataset_group IN ('bars', 'macro', 'iv', 'positioning', 'fundamentals', 'news')
        ),
        source TEXT NOT NULL,
        as_of TEXT,
        sla_sessions INTEGER NOT NULL DEFAULT 1,
        state TEXT NOT NULL CHECK (
            state IN ('ok', 'stale', 'quarantined', 'missing', 'not_applicable')
        ),
        last_error TEXT,
        updated_at TEXT NOT NULL
    );
    INSERT INTO dataset_freshness_new (
        dataset_key, dataset_group, source, as_of, sla_sessions, state, last_error, updated_at
    )
    SELECT dataset_key, dataset_group, source, as_of, sla_sessions, state, last_error, updated_at
    FROM dataset_freshness;
    DROP TABLE dataset_freshness;
    ALTER TABLE dataset_freshness_new RENAME TO dataset_freshness;
    """,
    # Migration #28 (v8.0): expand watchlist_triggers metric CHECK, add pinned_portfolio_presets
    # & sector_playbooks tables, and extend valuation_dossiers with pending_review/rejected
    # workflow + review/critic metadata (preserving all frozen v1.0..v1.3 chains & NEWS_* triggers).
    """
    CREATE TABLE watchlist_triggers_new (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        symbol TEXT NOT NULL,
        metric TEXT NOT NULL CHECK (
            metric IN (
                'price', 'pe_pct_5y', 'ev_sales', 'pb_now', 'eps_rev_90d',
                'days_to_earnings', 'ma200_pct', 'dd_52w_pct', 'ret_1d_pct'
            )
        ),
        op TEXT NOT NULL CHECK (op IN ('lt', 'le', 'gt', 'ge')),
        value REAL NOT NULL,
        note TEXT NOT NULL DEFAULT '',
        active INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    INSERT INTO watchlist_triggers_new (
        id, symbol, metric, op, value, note, active, created_at, updated_at
    )
    SELECT id, symbol, metric, op, value, note, active, created_at, updated_at
    FROM watchlist_triggers
    ORDER BY id ASC;
    DROP TABLE watchlist_triggers;
    ALTER TABLE watchlist_triggers_new RENAME TO watchlist_triggers;
    CREATE INDEX IF NOT EXISTS idx_watchlist_triggers_symbol_active
        ON watchlist_triggers (symbol, active);

    CREATE TABLE IF NOT EXISTS pinned_portfolio_presets (
        preset_key TEXT PRIMARY KEY,
        strategy_ids_json TEXT NOT NULL CHECK (json_valid(strategy_ids_json)),
        weighting TEXT NOT NULL CHECK (weighting IN ('equal_weight', 'inverse_vol', 'erc')),
        rebalance TEXT NOT NULL CHECK (rebalance IN ('monthly', 'weekly')),
        cov_window INTEGER NOT NULL DEFAULT 126 CHECK (cov_window BETWEEN 60 AND 504),
        actor TEXT NOT NULL DEFAULT 'agent',
        updated_at TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS sector_playbooks (
        sector_key TEXT PRIMARY KEY,
        title TEXT NOT NULL,
        primary_multiple TEXT NOT NULL,
        secondary_drivers_json TEXT NOT NULL CHECK (json_valid(secondary_drivers_json)),
        peer_symbols_json TEXT NOT NULL CHECK (json_valid(peer_symbols_json)),
        thesis_md TEXT NOT NULL,
        three_proofs_json TEXT NOT NULL CHECK (json_valid(three_proofs_json)),
        status TEXT NOT NULL CHECK (status IN ('pending_review', 'active', 'archived')),
        version INTEGER NOT NULL DEFAULT 1,
        actor TEXT NOT NULL DEFAULT 'agent',
        updated_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_sector_playbooks_status_updated
        ON sector_playbooks (status, updated_at DESC);

    CREATE TABLE valuation_dossiers_new (
        id INTEGER PRIMARY KEY,
        symbol TEXT NOT NULL,
        version INTEGER NOT NULL,
        status TEXT NOT NULL CHECK (
            status IN ('pending_review', 'active', 'superseded', 'archived', 'rejected')
        ),
        schema_version TEXT NOT NULL,
        content_json TEXT NOT NULL,
        content_sha256 TEXT NOT NULL,
        source_label TEXT NOT NULL,
        research_as_of TEXT NOT NULL,
        published_at TEXT NOT NULL,
        price_at_publish REAL,
        price_as_of_at_publish TEXT,
        delta_summary_json TEXT CHECK (
            delta_summary_json IS NULL OR json_valid(delta_summary_json)
        ),
        critic_json TEXT CHECK (
            critic_json IS NULL OR json_valid(critic_json)
        ),
        trigger_reason TEXT,
        reviewed_at TEXT,
        review_note TEXT,
        UNIQUE (symbol, version)
    );
    INSERT INTO valuation_dossiers_new (
        id, symbol, version, status, schema_version, content_json, content_sha256,
        source_label, research_as_of, published_at, price_at_publish, price_as_of_at_publish
    )
    SELECT
        id, symbol, version, status, schema_version, content_json, content_sha256,
        source_label, research_as_of, published_at, price_at_publish, price_as_of_at_publish
    FROM valuation_dossiers
    ORDER BY id ASC;
    DROP TABLE valuation_dossiers;
    ALTER TABLE valuation_dossiers_new RENAME TO valuation_dossiers;
    CREATE INDEX IF NOT EXISTS idx_valuation_dossiers_symbol_status
        ON valuation_dossiers (symbol, status);
    CREATE UNIQUE INDEX IF NOT EXISTS idx_valuation_dossiers_one_active
        ON valuation_dossiers (symbol) WHERE status = 'active';
    CREATE INDEX IF NOT EXISTS idx_valuation_dossiers_status_published
        ON valuation_dossiers (status, published_at DESC);
    """,
    # Migration #29 (v11.0): Separate custom theme baskets from official ETFs.
    # - Widen `instruments.kind` CHECK to include `'basket'` and reclassify the 9 custom baskets.
    # - Add dedicated `basket_constituents` table and move custom basket rows out of `etf_holdings`.
    # - Purge retired ETFs (`CIBR`, `DTCR`, `GRID`, `SKYY`, `URA`) from `etf_holdings`.
    """
    CREATE TABLE instruments_new (
        symbol TEXT PRIMARY KEY,
        name TEXT,
        kind TEXT NOT NULL CHECK (
            kind IN ('stock', 'etf', 'basket', 'index', 'future', 'rate', 'fx')
        ),
        full_history_at TEXT
    );
    INSERT INTO instruments_new (symbol, name, kind, full_history_at)
        SELECT
            symbol,
            name,
            CASE
                WHEN symbol IN (
                    'MEM', 'OPTX', 'SERV', 'AIPOWER', 'AIDC',
                    'CYBERSEC', 'QUANTUM', 'ORBITAL', 'RETAIL'
                ) THEN 'basket'
                ELSE kind
            END,
            full_history_at
        FROM instruments;
    DROP TABLE instruments;
    ALTER TABLE instruments_new RENAME TO instruments;
    CREATE INDEX IF NOT EXISTS idx_instruments_kind
        ON instruments (kind);

    CREATE TABLE IF NOT EXISTS basket_constituents (
        basket TEXT NOT NULL,
        asset TEXT NOT NULL,
        name TEXT,
        weight REAL NOT NULL,
        as_of TEXT NOT NULL,
        fetched_at TEXT NOT NULL,
        PRIMARY KEY (basket, asset)
    );
    INSERT OR REPLACE INTO basket_constituents (basket, asset, name, weight, as_of, fetched_at)
        SELECT etf, asset, name, weight, as_of, fetched_at
        FROM etf_holdings
        WHERE etf IN (
            'MEM', 'OPTX', 'SERV', 'AIPOWER', 'AIDC',
            'CYBERSEC', 'QUANTUM', 'ORBITAL', 'RETAIL'
        );
    DELETE FROM etf_holdings
        WHERE etf IN (
            'MEM', 'OPTX', 'SERV', 'AIPOWER', 'AIDC',
            'CYBERSEC', 'QUANTUM', 'ORBITAL', 'RETAIL',
            'CIBR', 'DTCR', 'GRID', 'SKYY', 'URA'
        );
    """,
    # Migration #30 (v13.0): DB-backed editable theme taxonomy & 3-role exposure engine.
    # - Add `theme_definitions` and `theme_members` tables (`pure_play`, `supply_chain`,
    #   `ecosystem_giant`) with cascade delete.
    # - Add `role` column to `basket_constituents` (default `'pure_play'`).
    """
    CREATE TABLE IF NOT EXISTS theme_definitions (
        symbol TEXT PRIMARY KEY,
        label TEXT NOT NULL,
        asset_class TEXT NOT NULL CHECK (asset_class IN ('etf', 'basket')),
        cluster TEXT NOT NULL,
        description TEXT,
        purity_note TEXT,
        active INTEGER NOT NULL DEFAULT 1,
        sort_order INTEGER NOT NULL DEFAULT 0,
        updated_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS theme_members (
        theme_symbol TEXT NOT NULL REFERENCES theme_definitions(symbol) ON DELETE CASCADE,
        member_symbol TEXT NOT NULL,
        role TEXT NOT NULL CHECK (role IN ('pure_play', 'supply_chain', 'ecosystem_giant')),
        note TEXT,
        added_at TEXT NOT NULL,
        PRIMARY KEY (theme_symbol, member_symbol)
    );
    ALTER TABLE basket_constituents ADD COLUMN role TEXT NOT NULL DEFAULT 'pure_play';
    """,
    # Migration #31 (v15.0): Persist options structure snapshots (`expiries_only` vs `full_chain`)
    # so unavailable chain analytics (OI/GEX/Walls/Max Pain) never fabricate placeholder numbers.
    """
    CREATE TABLE IF NOT EXISTS options_chain_snapshots (
        symbol TEXT NOT NULL,
        as_of TEXT NOT NULL,
        snapshot_kind TEXT NOT NULL CHECK (snapshot_kind IN ('expiries_only', 'full_chain')),
        source TEXT NOT NULL,
        spot REAL,
        expiries_json TEXT NOT NULL,
        contracts_json TEXT,
        analytics_json TEXT,
        fetched_at TEXT NOT NULL,
        PRIMARY KEY (symbol, as_of, snapshot_kind)
    );
    CREATE INDEX IF NOT EXISTS idx_options_chain_snapshots_sym_kind_date
        ON options_chain_snapshots (symbol, snapshot_kind, as_of DESC);
    """,
    # Migration #32 (v16.0): Add bilingual & translation cache columns to `news_briefs`
    # so Layer 1/2 Chinese macro localization persists atomically with 90d TTL pruning.
    """
    ALTER TABLE news_briefs ADD COLUMN title_en TEXT;
    ALTER TABLE news_briefs ADD COLUMN summary_en TEXT;
    ALTER TABLE news_briefs
        ADD COLUMN lang TEXT NOT NULL DEFAULT 'en' CHECK (lang IN ('en', 'zh'));
    ALTER TABLE news_briefs ADD COLUMN translated_at TEXT;
    """,
    # Migration #33 (v17.0): Enable `strategy-proto-v1.4` and `inconclusive_underpowered` verdict
    # in `strategy_trials` CHECK constraints & triggers (preserving v1.0..v1.3 rows, ids, & chain).
    """
    CREATE TABLE strategy_trials_v33 (
        id INTEGER PRIMARY KEY AUTOINCREMENT CHECK (typeof(id) = 'integer' AND id >= 1),
        created_at TEXT NOT NULL CHECK (typeof(created_at) = 'text'),
        engine_version TEXT NOT NULL CHECK (
            typeof(engine_version) = 'text' AND length(trim(engine_version)) > 0
        ),
        protocol_version TEXT NOT NULL CHECK (
            typeof(protocol_version) = 'text'
            AND protocol_version IN (
                'strategy-proto-v1.0',
                'strategy-proto-v1.1',
                'strategy-proto-v1.2',
                'strategy-proto-v1.3',
                'strategy-proto-v1.4'
            )
        ),
        spec_hash TEXT NOT NULL CHECK (typeof(spec_hash) = 'text' AND length(spec_hash) = 64),
        spec_json TEXT NOT NULL CHECK (typeof(spec_json) = 'text'),
        hypothesis_family TEXT NOT NULL CHECK (
            typeof(hypothesis_family) = 'text' AND length(trim(hypothesis_family)) > 0
        ),
        objective_enum TEXT NOT NULL CHECK (
            typeof(objective_enum) = 'text'
            AND objective_enum IN ('risk_adjusted', 'drawdown', 'dip_buy')
        ),
        mode TEXT NOT NULL CHECK (typeof(mode) = 'text' AND mode IN ('explore', 'promote_check')),
        actor TEXT NOT NULL CHECK (typeof(actor) = 'text' AND actor IN ('human', 'agent')),
        actor_id TEXT CHECK (actor_id IS NULL OR typeof(actor_id) = 'text'),
        strategy_id INTEGER REFERENCES strategies(id) CHECK (
            strategy_id IS NULL OR typeof(strategy_id) = 'integer'
        ),
        data_fingerprint TEXT NOT NULL CHECK (typeof(data_fingerprint) = 'text'),
        data_tier TEXT NOT NULL CHECK (
            typeof(data_tier) = 'text'
            AND data_tier IN ('tradeable_etf', 'untradeable_index', 'synthetic_tr')
        ),
        survivorship_unverified INTEGER NOT NULL DEFAULT 0 CHECK (
            typeof(survivorship_unverified) = 'integer' AND survivorship_unverified IN (0, 1)
        ),
        dev_start TEXT CHECK (dev_start IS NULL OR typeof(dev_start) = 'text'),
        dev_end TEXT CHECK (dev_end IS NULL OR typeof(dev_end) = 'text'),
        oos_start TEXT NOT NULL CHECK (
            typeof(oos_start) = 'text' AND oos_start = '2022-12-01'
        ),
        oos_end TEXT CHECK (oos_end IS NULL OR typeof(oos_end) = 'text'),
        n_sessions_dev INTEGER CHECK (
            n_sessions_dev IS NULL OR typeof(n_sessions_dev) = 'integer'
        ),
        n_sessions_oos INTEGER CHECK (
            n_sessions_oos IS NULL OR typeof(n_sessions_oos) = 'integer'
        ),
        stat_obs REAL CHECK (stat_obs IS NULL OR typeof(stat_obs) IN ('integer', 'real')),
        p_value REAL CHECK (
            p_value IS NULL
            OR (typeof(p_value) IN ('integer', 'real') AND p_value >= 0.0 AND p_value <= 1.0)
        ),
        n_perm INTEGER CHECK (n_perm IS NULL OR typeof(n_perm) = 'integer'),
        perm_seed TEXT CHECK (perm_seed IS NULL OR typeof(perm_seed) = 'text'),
        is_first_for_hash INTEGER NOT NULL CHECK (
            typeof(is_first_for_hash) = 'integer' AND is_first_for_hash IN (0, 1)
        ),
        fdr_m INTEGER CHECK (fdr_m IS NULL OR typeof(fdr_m) = 'integer'),
        fdr_threshold REAL CHECK (
            fdr_threshold IS NULL
            OR (
                typeof(fdr_threshold) IN ('integer', 'real')
                AND fdr_threshold >= 0.0
                AND fdr_threshold <= 1.0
            )
        ),
        fdr_pass INTEGER CHECK (
            fdr_pass IS NULL OR (typeof(fdr_pass) = 'integer' AND fdr_pass IN (0, 1))
        ),
        dev_pass INTEGER CHECK (
            dev_pass IS NULL OR (typeof(dev_pass) = 'integer' AND dev_pass IN (0, 1))
        ),
        oos_pass INTEGER CHECK (
            oos_pass IS NULL OR (typeof(oos_pass) = 'integer' AND oos_pass IN (0, 1))
        ),
        oos_peek_count INTEGER NOT NULL DEFAULT 0 CHECK (
            typeof(oos_peek_count) = 'integer' AND oos_peek_count >= 0
        ),
        verdict TEXT NOT NULL CHECK (
            typeof(verdict) = 'text'
            AND verdict IN (
                'fail_dev', 'pass_dev', 'fail_fdr', 'fail_oos',
                'insufficient_oos', 'inconclusive_underpowered', 'promotable', 'error'
            )
        ),
        evidence_grade TEXT CHECK (
            evidence_grade IS NULL
            OR (
                typeof(evidence_grade) = 'text'
                AND evidence_grade = 'dev_significant_oos_consistent'
            )
        ),
        lineage_json TEXT NOT NULL CHECK (
            typeof(lineage_json) = 'text'
            AND json_valid(lineage_json) = 1
            AND json_type(lineage_json) = 'object'
        ),
        python_version TEXT NOT NULL CHECK (
            typeof(python_version) = 'text' AND length(trim(python_version)) > 0
        ),
        report_json TEXT NOT NULL CHECK (
            typeof(report_json) = 'text'
            AND json_valid(report_json) = 1
            AND json_type(report_json) = 'object'
        ),
        prev_row_hash TEXT CHECK (prev_row_hash IS NULL OR typeof(prev_row_hash) = 'text'),
        row_hash TEXT NOT NULL UNIQUE CHECK (
            typeof(row_hash) = 'text' AND length(row_hash) = 64
        ),
        CHECK (
            verdict != 'promotable' OR (
                mode IS 'promote_check'
                AND protocol_version IN (
                    'strategy-proto-v1.0',
                    'strategy-proto-v1.1',
                    'strategy-proto-v1.2',
                    'strategy-proto-v1.3',
                    'strategy-proto-v1.4'
                )
                AND oos_start IS '2022-12-01'
                AND dev_pass IS 1
                AND fdr_pass IS 1
                AND oos_pass IS 1
                AND p_value IS NOT NULL
                AND oos_peek_count BETWEEN 1 AND 3
                AND data_tier IS 'tradeable_etf'
                AND survivorship_unverified IS 0
                AND evidence_grade IS 'dev_significant_oos_consistent'
            )
        ),
        CHECK (
            verdict != 'pass_dev' OR (dev_pass IS 1 AND p_value IS NOT NULL)
        ),
        CHECK (
            verdict != 'fail_dev' OR (
                dev_pass IS 0
                AND fdr_pass IS NULL
                AND oos_pass IS NULL
                AND evidence_grade IS NULL
            )
        ),
        CHECK (
            verdict != 'fail_fdr' OR (
                mode IS 'promote_check'
                AND dev_pass IS 1
                AND fdr_pass IS 0
                AND oos_pass IS NULL
                AND p_value IS NOT NULL
            )
        ),
        CHECK (
            verdict NOT IN ('fail_oos', 'insufficient_oos', 'inconclusive_underpowered') OR (
                mode IS 'promote_check'
                AND dev_pass IS 1
                AND fdr_pass IS 1
                AND oos_pass IS 0
                AND p_value IS NOT NULL
            )
        ),
        CHECK (
            NOT (mode IS 'promote_check' AND oos_pass IS 0)
            OR verdict IN ('fail_oos', 'insufficient_oos', 'inconclusive_underpowered')
        ),
        CHECK (
            NOT (mode IS 'promote_check' AND verdict IS 'pass_dev')
            OR (
                dev_pass IS 1
                AND (data_tier != 'tradeable_etf' OR survivorship_unverified IS 1)
                AND (
                    (fdr_pass IS NULL AND oos_pass IS NULL)
                    OR (fdr_pass IS 1 AND oos_pass IS 1)
                )
            )
        ),
        CHECK (
            verdict != 'error' OR (
                dev_pass IS NULL
                AND fdr_pass IS NULL
                AND fdr_m IS NULL
                AND fdr_threshold IS NULL
                AND oos_pass IS NULL
                AND evidence_grade IS NULL
            )
        ),
        CHECK (
            mode != 'explore' OR (
                fdr_pass IS NULL
                AND oos_pass IS NULL
                AND evidence_grade IS NULL
                AND verdict IN ('fail_dev', 'pass_dev', 'error')
            )
        ),
        CHECK (
            evidence_grade IS NULL OR oos_pass IS 1
        ),
        CHECK (
            mode != 'promote_check' OR dev_pass != 1 OR p_value IS NOT NULL
        )
    );
    INSERT INTO strategy_trials_v33 (
        id, created_at, engine_version, protocol_version, spec_hash, spec_json,
        hypothesis_family, objective_enum, mode, actor, actor_id, strategy_id,
        data_fingerprint, data_tier, survivorship_unverified, dev_start, dev_end,
        oos_start, oos_end, n_sessions_dev, n_sessions_oos, stat_obs, p_value,
        n_perm, perm_seed, is_first_for_hash, fdr_m, fdr_threshold, fdr_pass,
        dev_pass, oos_pass, oos_peek_count, verdict, evidence_grade, lineage_json,
        python_version, report_json, prev_row_hash, row_hash
    )
    SELECT
        id, created_at, engine_version, protocol_version, spec_hash, spec_json,
        hypothesis_family, objective_enum, mode, actor, actor_id, strategy_id,
        data_fingerprint, data_tier, survivorship_unverified, dev_start, dev_end,
        oos_start, oos_end, n_sessions_dev, n_sessions_oos, stat_obs, p_value,
        n_perm, perm_seed, is_first_for_hash, fdr_m, fdr_threshold, fdr_pass,
        dev_pass, oos_pass, oos_peek_count, verdict, evidence_grade, lineage_json,
        python_version, report_json, prev_row_hash, row_hash
    FROM strategy_trials
    ORDER BY id ASC;
    DROP TRIGGER IF EXISTS trg_strategies_promote_requires_trial_insert;
    DROP TRIGGER IF EXISTS trg_strategies_promote_requires_trial_update;
    DROP TABLE strategy_trials;
    ALTER TABLE strategy_trials_v33 RENAME TO strategy_trials;
    CREATE INDEX IF NOT EXISTS idx_strategy_trials_spec_hash
        ON strategy_trials (spec_hash);
    CREATE INDEX IF NOT EXISTS idx_strategy_trials_family
        ON strategy_trials (hypothesis_family);
    CREATE INDEX IF NOT EXISTS idx_strategy_trials_gate_key
        ON strategy_trials (engine_version, protocol_version, spec_hash, data_fingerprint);
    CREATE INDEX IF NOT EXISTS idx_strategy_trials_proto_first
        ON strategy_trials (protocol_version, is_first_for_hash);
    CREATE INDEX IF NOT EXISTS idx_strategy_trials_fam_proto_verdict
        ON strategy_trials (hypothesis_family, protocol_version, verdict);
    CREATE TRIGGER IF NOT EXISTS trg_strategy_trials_no_update
    BEFORE UPDATE ON strategy_trials
    BEGIN
        SELECT RAISE(ABORT, 'strategy_trials is append-only');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_strategy_trials_no_delete
    BEFORE DELETE ON strategy_trials
    BEGIN
        SELECT RAISE(ABORT, 'strategy_trials is append-only');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_strategy_trials_family_immutable
    BEFORE INSERT ON strategy_trials
    WHEN EXISTS (
        SELECT 1 FROM strategy_trials
        WHERE spec_hash = NEW.spec_hash
          AND protocol_version = NEW.protocol_version
          AND hypothesis_family != NEW.hypothesis_family
    )
    BEGIN
        SELECT RAISE(ABORT, 'strategy spec_hash hypothesis_family is immutable');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_strategy_trials_append_only_insert
    BEFORE INSERT ON strategy_trials
    BEGIN
        SELECT CASE
            WHEN EXISTS (SELECT 1 FROM strategy_trials WHERE id = NEW.id)
                THEN RAISE(ABORT, 'strategy_trials is append-only: REPLACE is forbidden')
            WHEN EXISTS (SELECT 1 FROM strategy_trials WHERE row_hash = NEW.row_hash)
                THEN RAISE(ABORT, 'strategy_trials is append-only: duplicate row_hash is forbidden')
            WHEN NEW.id != -1
                THEN RAISE(ABORT, 'strategy_trials is append-only: explicit id is forbidden')
            WHEN NEW.protocol_version NOT IN (
                'strategy-proto-v1.0',
                'strategy-proto-v1.1',
                'strategy-proto-v1.2',
                'strategy-proto-v1.3',
                'strategy-proto-v1.4'
            )
                THEN RAISE(ABORT, 'strategy_trials unsupported protocol_version')
            WHEN NEW.is_first_for_hash = 1 AND EXISTS (
                SELECT 1 FROM strategy_trials
                WHERE spec_hash = NEW.spec_hash
                  AND protocol_version = NEW.protocol_version
                  AND is_first_for_hash = 1
            )
                THEN RAISE(
                    ABORT, 'strategy_trials duplicate is_first_for_hash for protocol_version'
                )
            WHEN NEW.prev_row_hash IS NOT (
                SELECT row_hash FROM strategy_trials ORDER BY id DESC LIMIT 1
            )
                THEN RAISE(ABORT, 'strategy_trials hash chain mismatch on insert')
        END;
    END;

    CREATE TRIGGER IF NOT EXISTS trg_strategies_promote_requires_trial_insert
    BEFORE INSERT ON strategies
    WHEN NEW.status = 'promoted' AND NOT EXISTS (
        SELECT 1 FROM strategy_trials
        WHERE spec_hash = NEW.spec_hash
          AND protocol_version IN (
              'strategy-proto-v1.0',
              'strategy-proto-v1.1',
              'strategy-proto-v1.2',
              'strategy-proto-v1.3',
              'strategy-proto-v1.4'
          )
          AND oos_start = '2022-12-01'
          AND verdict = 'promotable'
          AND mode = 'promote_check'
          AND dev_pass = 1
          AND fdr_pass = 1
          AND oos_pass = 1
          AND data_tier = 'tradeable_etf'
          AND survivorship_unverified = 0
          AND evidence_grade = 'dev_significant_oos_consistent'
    )
    BEGIN
        SELECT RAISE(ABORT, 'strategies promotion requires a verified promotable trial');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_strategies_promote_requires_trial_update
    BEFORE UPDATE OF status ON strategies
    WHEN NEW.status = 'promoted'
    BEGIN
        SELECT CASE
            WHEN EXISTS (
                SELECT 1 FROM strategies
                WHERE key = NEW.key AND status = 'promoted' AND id != NEW.id
            )
                THEN RAISE(ABORT, 'strategies promotion conflict: another version is promoted')
            WHEN NOT EXISTS (
                SELECT 1 FROM strategy_trials
                WHERE spec_hash = NEW.spec_hash
                  AND protocol_version IN (
                      'strategy-proto-v1.0',
                      'strategy-proto-v1.1',
                      'strategy-proto-v1.2',
                      'strategy-proto-v1.3',
                      'strategy-proto-v1.4'
                  )
                  AND oos_start = '2022-12-01'
                  AND verdict = 'promotable'
                  AND mode = 'promote_check'
                  AND dev_pass = 1
                  AND fdr_pass = 1
                  AND oos_pass = 1
                  AND data_tier = 'tradeable_etf'
                  AND survivorship_unverified = 0
                  AND evidence_grade = 'dev_significant_oos_consistent'
            )
                THEN RAISE(ABORT, 'strategies promotion requires a verified promotable trial')
        END;
    END;
    """,
    # Migration #34 (v22.2): Enable `strategy-proto-v1.5` (drawdown cash-excess MinTRL fix &
    # v1.4+v1.5 pooled canonical family/FDR/lineage; v1.4 frozen read-only in app layer) while
    # preserving all v1.0..v1.4 rows, ids, sqlite_sequence, & hash chain byte-identically.
    """
    CREATE TABLE strategy_trials_v34 (
        id INTEGER PRIMARY KEY AUTOINCREMENT CHECK (typeof(id) = 'integer' AND id >= 1),
        created_at TEXT NOT NULL CHECK (typeof(created_at) = 'text'),
        engine_version TEXT NOT NULL CHECK (
            typeof(engine_version) = 'text' AND length(trim(engine_version)) > 0
        ),
        protocol_version TEXT NOT NULL CHECK (
            typeof(protocol_version) = 'text'
            AND protocol_version IN (
                'strategy-proto-v1.0',
                'strategy-proto-v1.1',
                'strategy-proto-v1.2',
                'strategy-proto-v1.3',
                'strategy-proto-v1.4',
                'strategy-proto-v1.5'
            )
        ),
        spec_hash TEXT NOT NULL CHECK (typeof(spec_hash) = 'text' AND length(spec_hash) = 64),
        spec_json TEXT NOT NULL CHECK (typeof(spec_json) = 'text'),
        hypothesis_family TEXT NOT NULL CHECK (
            typeof(hypothesis_family) = 'text' AND length(trim(hypothesis_family)) > 0
        ),
        objective_enum TEXT NOT NULL CHECK (
            typeof(objective_enum) = 'text'
            AND objective_enum IN ('risk_adjusted', 'drawdown', 'dip_buy')
        ),
        mode TEXT NOT NULL CHECK (typeof(mode) = 'text' AND mode IN ('explore', 'promote_check')),
        actor TEXT NOT NULL CHECK (typeof(actor) = 'text' AND actor IN ('human', 'agent')),
        actor_id TEXT CHECK (actor_id IS NULL OR typeof(actor_id) = 'text'),
        strategy_id INTEGER REFERENCES strategies(id) CHECK (
            strategy_id IS NULL OR typeof(strategy_id) = 'integer'
        ),
        data_fingerprint TEXT NOT NULL CHECK (typeof(data_fingerprint) = 'text'),
        data_tier TEXT NOT NULL CHECK (
            typeof(data_tier) = 'text'
            AND data_tier IN ('tradeable_etf', 'untradeable_index', 'synthetic_tr')
        ),
        survivorship_unverified INTEGER NOT NULL DEFAULT 0 CHECK (
            typeof(survivorship_unverified) = 'integer' AND survivorship_unverified IN (0, 1)
        ),
        dev_start TEXT CHECK (dev_start IS NULL OR typeof(dev_start) = 'text'),
        dev_end TEXT CHECK (dev_end IS NULL OR typeof(dev_end) = 'text'),
        oos_start TEXT NOT NULL CHECK (
            typeof(oos_start) = 'text' AND oos_start = '2022-12-01'
        ),
        oos_end TEXT CHECK (oos_end IS NULL OR typeof(oos_end) = 'text'),
        n_sessions_dev INTEGER CHECK (
            n_sessions_dev IS NULL OR typeof(n_sessions_dev) = 'integer'
        ),
        n_sessions_oos INTEGER CHECK (
            n_sessions_oos IS NULL OR typeof(n_sessions_oos) = 'integer'
        ),
        stat_obs REAL CHECK (stat_obs IS NULL OR typeof(stat_obs) IN ('integer', 'real')),
        p_value REAL CHECK (
            p_value IS NULL
            OR (typeof(p_value) IN ('integer', 'real') AND p_value >= 0.0 AND p_value <= 1.0)
        ),
        n_perm INTEGER CHECK (n_perm IS NULL OR typeof(n_perm) = 'integer'),
        perm_seed TEXT CHECK (perm_seed IS NULL OR typeof(perm_seed) = 'text'),
        is_first_for_hash INTEGER NOT NULL CHECK (
            typeof(is_first_for_hash) = 'integer' AND is_first_for_hash IN (0, 1)
        ),
        fdr_m INTEGER CHECK (fdr_m IS NULL OR typeof(fdr_m) = 'integer'),
        fdr_threshold REAL CHECK (
            fdr_threshold IS NULL
            OR (
                typeof(fdr_threshold) IN ('integer', 'real')
                AND fdr_threshold >= 0.0
                AND fdr_threshold <= 1.0
            )
        ),
        fdr_pass INTEGER CHECK (
            fdr_pass IS NULL OR (typeof(fdr_pass) = 'integer' AND fdr_pass IN (0, 1))
        ),
        dev_pass INTEGER CHECK (
            dev_pass IS NULL OR (typeof(dev_pass) = 'integer' AND dev_pass IN (0, 1))
        ),
        oos_pass INTEGER CHECK (
            oos_pass IS NULL OR (typeof(oos_pass) = 'integer' AND oos_pass IN (0, 1))
        ),
        oos_peek_count INTEGER NOT NULL DEFAULT 0 CHECK (
            typeof(oos_peek_count) = 'integer' AND oos_peek_count >= 0
        ),
        verdict TEXT NOT NULL CHECK (
            typeof(verdict) = 'text'
            AND verdict IN (
                'fail_dev', 'pass_dev', 'fail_fdr', 'fail_oos',
                'insufficient_oos', 'inconclusive_underpowered', 'promotable', 'error'
            )
        ),
        evidence_grade TEXT CHECK (
            evidence_grade IS NULL
            OR (
                typeof(evidence_grade) = 'text'
                AND evidence_grade = 'dev_significant_oos_consistent'
            )
        ),
        lineage_json TEXT NOT NULL CHECK (
            typeof(lineage_json) = 'text'
            AND json_valid(lineage_json) = 1
            AND json_type(lineage_json) = 'object'
        ),
        python_version TEXT NOT NULL CHECK (
            typeof(python_version) = 'text' AND length(trim(python_version)) > 0
        ),
        report_json TEXT NOT NULL CHECK (
            typeof(report_json) = 'text'
            AND json_valid(report_json) = 1
            AND json_type(report_json) = 'object'
        ),
        prev_row_hash TEXT CHECK (prev_row_hash IS NULL OR typeof(prev_row_hash) = 'text'),
        row_hash TEXT NOT NULL UNIQUE CHECK (
            typeof(row_hash) = 'text' AND length(row_hash) = 64
        ),
        CHECK (
            verdict != 'promotable' OR (
                mode IS 'promote_check'
                AND protocol_version IN (
                    'strategy-proto-v1.0',
                    'strategy-proto-v1.1',
                    'strategy-proto-v1.2',
                    'strategy-proto-v1.3',
                    'strategy-proto-v1.4',
                    'strategy-proto-v1.5'
                )
                AND oos_start IS '2022-12-01'
                AND dev_pass IS 1
                AND fdr_pass IS 1
                AND oos_pass IS 1
                AND p_value IS NOT NULL
                AND oos_peek_count BETWEEN 1 AND 3
                AND data_tier IS 'tradeable_etf'
                AND survivorship_unverified IS 0
                AND evidence_grade IS 'dev_significant_oos_consistent'
            )
        ),
        CHECK (
            verdict != 'pass_dev' OR (dev_pass IS 1 AND p_value IS NOT NULL)
        ),
        CHECK (
            verdict != 'fail_dev' OR (
                dev_pass IS 0
                AND fdr_pass IS NULL
                AND oos_pass IS NULL
                AND evidence_grade IS NULL
            )
        ),
        CHECK (
            verdict != 'fail_fdr' OR (
                mode IS 'promote_check'
                AND dev_pass IS 1
                AND fdr_pass IS 0
                AND oos_pass IS NULL
                AND p_value IS NOT NULL
            )
        ),
        CHECK (
            verdict NOT IN ('fail_oos', 'insufficient_oos', 'inconclusive_underpowered') OR (
                mode IS 'promote_check'
                AND dev_pass IS 1
                AND fdr_pass IS 1
                AND oos_pass IS 0
                AND p_value IS NOT NULL
            )
        ),
        CHECK (
            NOT (mode IS 'promote_check' AND oos_pass IS 0)
            OR verdict IN ('fail_oos', 'insufficient_oos', 'inconclusive_underpowered')
        ),
        CHECK (
            NOT (mode IS 'promote_check' AND verdict IS 'pass_dev')
            OR (
                dev_pass IS 1
                AND (data_tier != 'tradeable_etf' OR survivorship_unverified IS 1)
                AND (
                    (fdr_pass IS NULL AND oos_pass IS NULL)
                    OR (fdr_pass IS 1 AND oos_pass IS 1)
                )
            )
        ),
        CHECK (
            verdict != 'error' OR (
                dev_pass IS NULL
                AND fdr_pass IS NULL
                AND fdr_m IS NULL
                AND fdr_threshold IS NULL
                AND oos_pass IS NULL
                AND evidence_grade IS NULL
            )
        ),
        CHECK (
            mode != 'explore' OR (
                fdr_pass IS NULL
                AND oos_pass IS NULL
                AND evidence_grade IS NULL
                AND verdict IN ('fail_dev', 'pass_dev', 'error')
            )
        ),
        CHECK (
            evidence_grade IS NULL OR oos_pass IS 1
        ),
        CHECK (
            mode != 'promote_check' OR dev_pass != 1 OR p_value IS NOT NULL
        )
    );
    INSERT INTO strategy_trials_v34 (
        id, created_at, engine_version, protocol_version, spec_hash, spec_json,
        hypothesis_family, objective_enum, mode, actor, actor_id, strategy_id,
        data_fingerprint, data_tier, survivorship_unverified, dev_start, dev_end,
        oos_start, oos_end, n_sessions_dev, n_sessions_oos, stat_obs, p_value,
        n_perm, perm_seed, is_first_for_hash, fdr_m, fdr_threshold, fdr_pass,
        dev_pass, oos_pass, oos_peek_count, verdict, evidence_grade, lineage_json,
        python_version, report_json, prev_row_hash, row_hash
    )
    SELECT
        id, created_at, engine_version, protocol_version, spec_hash, spec_json,
        hypothesis_family, objective_enum, mode, actor, actor_id, strategy_id,
        data_fingerprint, data_tier, survivorship_unverified, dev_start, dev_end,
        oos_start, oos_end, n_sessions_dev, n_sessions_oos, stat_obs, p_value,
        n_perm, perm_seed, is_first_for_hash, fdr_m, fdr_threshold, fdr_pass,
        dev_pass, oos_pass, oos_peek_count, verdict, evidence_grade, lineage_json,
        python_version, report_json, prev_row_hash, row_hash
    FROM strategy_trials
    ORDER BY id ASC;
    DROP TRIGGER IF EXISTS trg_strategies_promote_requires_trial_insert;
    DROP TRIGGER IF EXISTS trg_strategies_promote_requires_trial_update;
    DROP TABLE strategy_trials;
    ALTER TABLE strategy_trials_v34 RENAME TO strategy_trials;
    CREATE INDEX IF NOT EXISTS idx_strategy_trials_spec_hash
        ON strategy_trials (spec_hash);
    CREATE INDEX IF NOT EXISTS idx_strategy_trials_family
        ON strategy_trials (hypothesis_family);
    CREATE INDEX IF NOT EXISTS idx_strategy_trials_gate_key
        ON strategy_trials (engine_version, protocol_version, spec_hash, data_fingerprint);
    CREATE INDEX IF NOT EXISTS idx_strategy_trials_proto_first
        ON strategy_trials (protocol_version, is_first_for_hash);
    CREATE INDEX IF NOT EXISTS idx_strategy_trials_fam_proto_verdict
        ON strategy_trials (hypothesis_family, protocol_version, verdict);
    CREATE TRIGGER IF NOT EXISTS trg_strategy_trials_no_update
    BEFORE UPDATE ON strategy_trials
    BEGIN
        SELECT RAISE(ABORT, 'strategy_trials is append-only');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_strategy_trials_no_delete
    BEFORE DELETE ON strategy_trials
    BEGIN
        SELECT RAISE(ABORT, 'strategy_trials is append-only');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_strategy_trials_family_immutable
    BEFORE INSERT ON strategy_trials
    WHEN EXISTS (
        SELECT 1 FROM strategy_trials
        WHERE spec_hash = NEW.spec_hash
          AND protocol_version = NEW.protocol_version
          AND hypothesis_family != NEW.hypothesis_family
    )
    BEGIN
        SELECT RAISE(ABORT, 'strategy spec_hash hypothesis_family is immutable');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_strategy_trials_append_only_insert
    BEFORE INSERT ON strategy_trials
    BEGIN
        SELECT CASE
            WHEN EXISTS (SELECT 1 FROM strategy_trials WHERE id = NEW.id)
                THEN RAISE(ABORT, 'strategy_trials is append-only: REPLACE is forbidden')
            WHEN EXISTS (SELECT 1 FROM strategy_trials WHERE row_hash = NEW.row_hash)
                THEN RAISE(ABORT, 'strategy_trials is append-only: duplicate row_hash is forbidden')
            WHEN NEW.id != -1
                THEN RAISE(ABORT, 'strategy_trials is append-only: explicit id is forbidden')
            WHEN NEW.protocol_version NOT IN (
                'strategy-proto-v1.0',
                'strategy-proto-v1.1',
                'strategy-proto-v1.2',
                'strategy-proto-v1.3',
                'strategy-proto-v1.4',
                'strategy-proto-v1.5'
            )
                THEN RAISE(ABORT, 'strategy_trials unsupported protocol_version')
            WHEN NEW.is_first_for_hash = 1 AND EXISTS (
                SELECT 1 FROM strategy_trials
                WHERE spec_hash = NEW.spec_hash
                  AND protocol_version = NEW.protocol_version
                  AND is_first_for_hash = 1
            )
                THEN RAISE(
                    ABORT, 'strategy_trials duplicate is_first_for_hash for protocol_version'
                )
            WHEN NEW.prev_row_hash IS NOT (
                SELECT row_hash FROM strategy_trials ORDER BY id DESC LIMIT 1
            )
                THEN RAISE(ABORT, 'strategy_trials hash chain mismatch on insert')
        END;
    END;

    CREATE TRIGGER IF NOT EXISTS trg_strategies_promote_requires_trial_insert
    BEFORE INSERT ON strategies
    WHEN NEW.status = 'promoted' AND NOT EXISTS (
        SELECT 1 FROM strategy_trials
        WHERE spec_hash = NEW.spec_hash
          AND protocol_version IN (
              'strategy-proto-v1.0',
              'strategy-proto-v1.1',
              'strategy-proto-v1.2',
              'strategy-proto-v1.3',
              'strategy-proto-v1.4',
              'strategy-proto-v1.5'
          )
          AND oos_start = '2022-12-01'
          AND verdict = 'promotable'
          AND mode = 'promote_check'
          AND dev_pass = 1
          AND fdr_pass = 1
          AND oos_pass = 1
          AND data_tier = 'tradeable_etf'
          AND survivorship_unverified = 0
          AND evidence_grade = 'dev_significant_oos_consistent'
    )
    BEGIN
        SELECT RAISE(ABORT, 'strategies promotion requires a verified promotable trial');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_strategies_promote_requires_trial_update
    BEFORE UPDATE OF status ON strategies
    WHEN NEW.status = 'promoted'
    BEGIN
        SELECT CASE
            WHEN EXISTS (
                SELECT 1 FROM strategies
                WHERE key = NEW.key AND status = 'promoted' AND id != NEW.id
            )
                THEN RAISE(ABORT, 'strategies promotion conflict: another version is promoted')
            WHEN NOT EXISTS (
                SELECT 1 FROM strategy_trials
                WHERE spec_hash = NEW.spec_hash
                  AND protocol_version IN (
                      'strategy-proto-v1.0',
                      'strategy-proto-v1.1',
                      'strategy-proto-v1.2',
                      'strategy-proto-v1.3',
                      'strategy-proto-v1.4',
                      'strategy-proto-v1.5'
                  )
                  AND oos_start = '2022-12-01'
                  AND verdict = 'promotable'
                  AND mode = 'promote_check'
                  AND dev_pass = 1
                  AND fdr_pass = 1
                  AND oos_pass = 1
                  AND data_tier = 'tradeable_etf'
                  AND survivorship_unverified = 0
                  AND evidence_grade = 'dev_significant_oos_consistent'
            )
                THEN RAISE(ABORT, 'strategies promotion requires a verified promotable trial')
        END;
    END;
    """,
    # 35: v23 Cross-Sectional Factor Engine (`cs_factor_defs`, `cs_scores`, `cs_factor_eval`,
    # and append-only SHA-256 hash-chained `cs_forward_ledger` for Tier B forward OOS freeze).
    # Zero mutation to existing `event_trials`, `strategy_trials`, or `strategies` rows/triggers.
    """
    CREATE TABLE IF NOT EXISTS cs_factor_defs (
        id TEXT PRIMARY KEY CHECK (typeof(id) = 'text' AND length(trim(id)) > 0),
        family TEXT NOT NULL CHECK (typeof(family) = 'text' AND length(trim(family)) > 0),
        spec_json TEXT NOT NULL CHECK (
            typeof(spec_json) = 'text'
            AND json_valid(spec_json) = 1
            AND json_type(spec_json) = 'object'
        ),
        tier TEXT NOT NULL CHECK (tier IN ('A', 'B', 'AB')),
        version TEXT NOT NULL CHECK (typeof(version) = 'text' AND length(trim(version)) > 0),
        sha256 TEXT NOT NULL CHECK (typeof(sha256) = 'text' AND length(sha256) = 64),
        preregistered_at TEXT NOT NULL CHECK (
            typeof(preregistered_at) = 'text' AND length(trim(preregistered_at)) > 0
        )
    );
    CREATE TABLE IF NOT EXISTS cs_scores (
        as_of TEXT NOT NULL CHECK (typeof(as_of) = 'text' AND length(as_of) = 10),
        tier TEXT NOT NULL CHECK (tier IN ('A', 'B')),
        symbol TEXT NOT NULL CHECK (typeof(symbol) = 'text' AND length(trim(symbol)) > 0),
        factor_id TEXT NOT NULL CHECK (typeof(factor_id) = 'text' AND length(trim(factor_id)) > 0),
        raw REAL CHECK (raw IS NULL OR typeof(raw) IN ('real', 'integer')),
        z_sector_neutral REAL CHECK (
            z_sector_neutral IS NULL OR typeof(z_sector_neutral) IN ('real', 'integer')
        ),
        rank_pct REAL CHECK (
            rank_pct IS NULL OR (
                typeof(rank_pct) IN ('real', 'integer')
                AND rank_pct >= 0.0
                AND rank_pct <= 1.0
            )
        ),
        decile INTEGER CHECK (
            decile IS NULL OR (typeof(decile) = 'integer' AND decile BETWEEN 1 AND 10)
        ),
        PRIMARY KEY (as_of, tier, symbol, factor_id)
    );
    CREATE INDEX IF NOT EXISTS idx_cs_scores_as_of_tier_factor
        ON cs_scores (as_of, tier, factor_id);
    CREATE INDEX IF NOT EXISTS idx_cs_scores_symbol_as_of
        ON cs_scores (symbol, as_of);
    CREATE TABLE IF NOT EXISTS cs_factor_eval (
        factor_id TEXT NOT NULL CHECK (typeof(factor_id) = 'text' AND length(trim(factor_id)) > 0),
        protocol TEXT NOT NULL CHECK (typeof(protocol) = 'text' AND length(trim(protocol)) > 0),
        split TEXT NOT NULL DEFAULT 'dev' CHECK (split IN ('dev', 'forward_oos')),
        tier TEXT NOT NULL DEFAULT 'A' CHECK (tier IN ('A', 'B')),
        n_dates INTEGER NOT NULL CHECK (typeof(n_dates) = 'integer' AND n_dates >= 0),
        median_n REAL CHECK (median_n IS NULL OR typeof(median_n) IN ('real', 'integer')),
        ic_mean REAL CHECK (ic_mean IS NULL OR typeof(ic_mean) IN ('real', 'integer')),
        ic_ir REAL CHECK (ic_ir IS NULL OR typeof(ic_ir) IN ('real', 'integer')),
        ic_hac_t REAL CHECK (ic_hac_t IS NULL OR typeof(ic_hac_t) IN ('real', 'integer')),
        mono_rho REAL CHECK (mono_rho IS NULL OR typeof(mono_rho) IN ('real', 'integer')),
        qspread_net_ann REAL CHECK (
            qspread_net_ann IS NULL OR typeof(qspread_net_ann) IN ('real', 'integer')
        ),
        qspread_hac_t REAL CHECK (
            qspread_hac_t IS NULL OR typeof(qspread_hac_t) IN ('real', 'integer')
        ),
        turnover REAL CHECK (turnover IS NULL OR typeof(turnover) IN ('real', 'integer')),
        decay63 REAL CHECK (decay63 IS NULL OR typeof(decay63) IN ('real', 'integer')),
        max_corr REAL CHECK (max_corr IS NULL OR typeof(max_corr) IN ('real', 'integer')),
        verdict TEXT NOT NULL CHECK (
            verdict IN ('promoted', 'diagnostic_pass', 'fail', 'insufficient_data')
        ),
        fail_json TEXT NOT NULL CHECK (
            typeof(fail_json) = 'text'
            AND json_valid(fail_json) = 1
            AND json_type(fail_json) = 'array'
        ),
        data_sha TEXT NOT NULL CHECK (typeof(data_sha) = 'text' AND length(data_sha) = 64),
        denom_basis TEXT CHECK (denom_basis IS NULL OR typeof(denom_basis) = 'text'),
        PRIMARY KEY (factor_id, protocol, split, tier),
        CHECK (tier != 'B' OR verdict != 'promoted')
    );
    CREATE TABLE IF NOT EXISTS cs_forward_ledger (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        created_at TEXT NOT NULL CHECK (
            typeof(created_at) = 'text' AND length(trim(created_at)) > 0
        ),
        as_of TEXT NOT NULL CHECK (typeof(as_of) = 'text' AND length(as_of) = 10),
        tier TEXT NOT NULL CHECK (tier = 'B'),
        factor_id TEXT NOT NULL CHECK (typeof(factor_id) = 'text' AND length(trim(factor_id)) > 0),
        universe_count INTEGER NOT NULL CHECK (
            typeof(universe_count) = 'integer' AND universe_count >= 0
        ),
        top_decile_json TEXT NOT NULL CHECK (
            typeof(top_decile_json) = 'text'
            AND json_valid(top_decile_json) = 1
            AND json_type(top_decile_json) = 'array'
        ),
        bottom_decile_json TEXT NOT NULL CHECK (
            typeof(bottom_decile_json) = 'text'
            AND json_valid(bottom_decile_json) = 1
            AND json_type(bottom_decile_json) = 'array'
        ),
        payload_json TEXT NOT NULL CHECK (
            typeof(payload_json) = 'text'
            AND json_valid(payload_json) = 1
            AND json_type(payload_json) = 'object'
        ),
        prev_row_hash TEXT CHECK (prev_row_hash IS NULL OR typeof(prev_row_hash) = 'text'),
        row_hash TEXT NOT NULL UNIQUE CHECK (
            typeof(row_hash) = 'text' AND length(row_hash) = 64
        ),
        UNIQUE (as_of, tier, factor_id)
    );
    CREATE TRIGGER IF NOT EXISTS trg_cs_forward_ledger_no_update
    BEFORE UPDATE ON cs_forward_ledger
    BEGIN
        SELECT RAISE(ABORT, 'cs_forward_ledger is append-only');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_cs_forward_ledger_no_delete
    BEFORE DELETE ON cs_forward_ledger
    BEGIN
        SELECT RAISE(ABORT, 'cs_forward_ledger is append-only');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_cs_forward_ledger_append_only_insert
    BEFORE INSERT ON cs_forward_ledger
    BEGIN
        SELECT CASE
            WHEN EXISTS (SELECT 1 FROM cs_forward_ledger WHERE id = NEW.id)
                THEN RAISE(ABORT, 'cs_forward_ledger is append-only: REPLACE is forbidden')
            WHEN EXISTS (SELECT 1 FROM cs_forward_ledger WHERE row_hash = NEW.row_hash)
                THEN RAISE(ABORT, 'cs_forward_ledger duplicate row_hash is forbidden')
            WHEN NEW.id != -1
                THEN RAISE(ABORT, 'cs_forward_ledger explicit id is forbidden')
            WHEN NEW.prev_row_hash IS NOT (
                SELECT row_hash FROM cs_forward_ledger ORDER BY id DESC LIMIT 1
            )
                THEN RAISE(ABORT, 'cs_forward_ledger hash chain mismatch on insert')
        END;
    END;
    """,
    # 36: v23 `strategy-proto-v1.6` strict Dev gates & `strategies.status =
    # 'archived_legacy_protocol'` for non-destructive retirement of legacy v1.0..v1.2 rows.
    # Rebuilds `strategies` and `strategy_trials` preserving ALL rows, IDs, indexes, FKs,
    # sequences, and SHA-256 ledger hash chains intact.
    """
    CREATE TABLE strategies_v36 (
        id INTEGER PRIMARY KEY AUTOINCREMENT CHECK (typeof(id) = 'integer' AND id >= 1),
        key TEXT NOT NULL CHECK (typeof(key) = 'text' AND length(trim(key)) > 0),
        version INTEGER NOT NULL CHECK (typeof(version) = 'integer' AND version >= 1),
        spec_hash TEXT NOT NULL CHECK (typeof(spec_hash) = 'text' AND length(spec_hash) = 64),
        status TEXT NOT NULL CHECK (
            typeof(status) = 'text'
            AND status IN (
                'draft', 'backtested', 'promoted', 'unpublished',
                'archived', 'archived_legacy_protocol'
            )
        ),
        definition_json TEXT NOT NULL CHECK (
            typeof(definition_json) = 'text'
            AND json_valid(definition_json) = 1
            AND json_type(definition_json) = 'object'
        ),
        latest_report_json TEXT CHECK (
            latest_report_json IS NULL
            OR (
                typeof(latest_report_json) = 'text'
                AND json_valid(latest_report_json) = 1
                AND json_type(latest_report_json) = 'object'
            )
        ),
        created_at TEXT NOT NULL CHECK (typeof(created_at) = 'text'),
        updated_at TEXT NOT NULL CHECK (typeof(updated_at) = 'text'),
        UNIQUE (key, version)
    );
    INSERT INTO strategies_v36 (
        id, key, version, spec_hash, status, definition_json,
        latest_report_json, created_at, updated_at
    )
    SELECT
        id, key, version, spec_hash, status, definition_json,
        latest_report_json, created_at, updated_at
    FROM strategies
    ORDER BY id ASC;
    CREATE TABLE strategy_trials_v36 (
        id INTEGER PRIMARY KEY AUTOINCREMENT CHECK (typeof(id) = 'integer' AND id >= 1),
        created_at TEXT NOT NULL CHECK (typeof(created_at) = 'text'),
        engine_version TEXT NOT NULL CHECK (
            typeof(engine_version) = 'text' AND length(trim(engine_version)) > 0
        ),
        protocol_version TEXT NOT NULL CHECK (
            typeof(protocol_version) = 'text'
            AND protocol_version IN (
                'strategy-proto-v1.0',
                'strategy-proto-v1.1',
                'strategy-proto-v1.2',
                'strategy-proto-v1.3',
                'strategy-proto-v1.4',
                'strategy-proto-v1.5',
                'strategy-proto-v1.6'
            )
        ),
        spec_hash TEXT NOT NULL CHECK (typeof(spec_hash) = 'text' AND length(spec_hash) = 64),
        spec_json TEXT NOT NULL CHECK (typeof(spec_json) = 'text'),
        hypothesis_family TEXT NOT NULL CHECK (
            typeof(hypothesis_family) = 'text' AND length(trim(hypothesis_family)) > 0
        ),
        objective_enum TEXT NOT NULL CHECK (
            typeof(objective_enum) = 'text'
            AND objective_enum IN ('risk_adjusted', 'drawdown', 'dip_buy')
        ),
        mode TEXT NOT NULL CHECK (typeof(mode) = 'text' AND mode IN ('explore', 'promote_check')),
        actor TEXT NOT NULL CHECK (typeof(actor) = 'text' AND actor IN ('human', 'agent')),
        actor_id TEXT CHECK (actor_id IS NULL OR typeof(actor_id) = 'text'),
        strategy_id INTEGER REFERENCES strategies(id) CHECK (
            strategy_id IS NULL OR typeof(strategy_id) = 'integer'
        ),
        data_fingerprint TEXT NOT NULL CHECK (typeof(data_fingerprint) = 'text'),
        data_tier TEXT NOT NULL CHECK (
            typeof(data_tier) = 'text'
            AND data_tier IN ('tradeable_etf', 'untradeable_index', 'synthetic_tr')
        ),
        survivorship_unverified INTEGER NOT NULL DEFAULT 0 CHECK (
            typeof(survivorship_unverified) = 'integer' AND survivorship_unverified IN (0, 1)
        ),
        dev_start TEXT CHECK (dev_start IS NULL OR typeof(dev_start) = 'text'),
        dev_end TEXT CHECK (dev_end IS NULL OR typeof(dev_end) = 'text'),
        oos_start TEXT NOT NULL CHECK (
            typeof(oos_start) = 'text' AND oos_start = '2022-12-01'
        ),
        oos_end TEXT CHECK (oos_end IS NULL OR typeof(oos_end) = 'text'),
        n_sessions_dev INTEGER CHECK (
            n_sessions_dev IS NULL OR typeof(n_sessions_dev) = 'integer'
        ),
        n_sessions_oos INTEGER CHECK (
            n_sessions_oos IS NULL OR typeof(n_sessions_oos) = 'integer'
        ),
        stat_obs REAL CHECK (stat_obs IS NULL OR typeof(stat_obs) IN ('integer', 'real')),
        p_value REAL CHECK (
            p_value IS NULL
            OR (typeof(p_value) IN ('integer', 'real') AND p_value >= 0.0 AND p_value <= 1.0)
        ),
        n_perm INTEGER CHECK (n_perm IS NULL OR typeof(n_perm) = 'integer'),
        perm_seed TEXT CHECK (perm_seed IS NULL OR typeof(perm_seed) = 'text'),
        is_first_for_hash INTEGER NOT NULL CHECK (
            typeof(is_first_for_hash) = 'integer' AND is_first_for_hash IN (0, 1)
        ),
        fdr_m INTEGER CHECK (fdr_m IS NULL OR typeof(fdr_m) = 'integer'),
        fdr_threshold REAL CHECK (
            fdr_threshold IS NULL
            OR (
                typeof(fdr_threshold) IN ('integer', 'real')
                AND fdr_threshold >= 0.0
                AND fdr_threshold <= 1.0
            )
        ),
        fdr_pass INTEGER CHECK (
            fdr_pass IS NULL OR (typeof(fdr_pass) = 'integer' AND fdr_pass IN (0, 1))
        ),
        dev_pass INTEGER CHECK (
            dev_pass IS NULL OR (typeof(dev_pass) = 'integer' AND dev_pass IN (0, 1))
        ),
        oos_pass INTEGER CHECK (
            oos_pass IS NULL OR (typeof(oos_pass) = 'integer' AND oos_pass IN (0, 1))
        ),
        oos_peek_count INTEGER NOT NULL DEFAULT 0 CHECK (
            typeof(oos_peek_count) = 'integer' AND oos_peek_count >= 0
        ),
        verdict TEXT NOT NULL CHECK (
            typeof(verdict) = 'text'
            AND verdict IN (
                'fail_dev', 'pass_dev', 'fail_fdr', 'fail_oos',
                'insufficient_oos', 'inconclusive_underpowered', 'promotable', 'error'
            )
        ),
        evidence_grade TEXT CHECK (
            evidence_grade IS NULL
            OR (
                typeof(evidence_grade) = 'text'
                AND evidence_grade = 'dev_significant_oos_consistent'
            )
        ),
        lineage_json TEXT NOT NULL CHECK (
            typeof(lineage_json) = 'text'
            AND json_valid(lineage_json) = 1
            AND json_type(lineage_json) = 'object'
        ),
        python_version TEXT NOT NULL CHECK (
            typeof(python_version) = 'text' AND length(trim(python_version)) > 0
        ),
        report_json TEXT NOT NULL CHECK (
            typeof(report_json) = 'text'
            AND json_valid(report_json) = 1
            AND json_type(report_json) = 'object'
        ),
        prev_row_hash TEXT CHECK (prev_row_hash IS NULL OR typeof(prev_row_hash) = 'text'),
        row_hash TEXT NOT NULL UNIQUE CHECK (
            typeof(row_hash) = 'text' AND length(row_hash) = 64
        ),
        CHECK (
            verdict != 'promotable' OR (
                mode IS 'promote_check'
                AND protocol_version IN (
                    'strategy-proto-v1.0',
                    'strategy-proto-v1.1',
                    'strategy-proto-v1.2',
                    'strategy-proto-v1.3',
                    'strategy-proto-v1.4',
                    'strategy-proto-v1.5',
                    'strategy-proto-v1.6'
                )
                AND oos_start IS '2022-12-01'
                AND dev_pass IS 1
                AND fdr_pass IS 1
                AND oos_pass IS 1
                AND p_value IS NOT NULL
                AND oos_peek_count BETWEEN 1 AND 3
                AND data_tier IS 'tradeable_etf'
                AND survivorship_unverified IS 0
                AND evidence_grade IS 'dev_significant_oos_consistent'
            )
        ),
        CHECK (
            verdict != 'pass_dev' OR (dev_pass IS 1 AND p_value IS NOT NULL)
        ),
        CHECK (
            verdict != 'fail_dev' OR (
                dev_pass IS 0
                AND fdr_pass IS NULL
                AND oos_pass IS NULL
                AND evidence_grade IS NULL
            )
        ),
        CHECK (
            verdict != 'fail_fdr' OR (
                mode IS 'promote_check'
                AND dev_pass IS 1
                AND fdr_pass IS 0
                AND oos_pass IS NULL
                AND p_value IS NOT NULL
            )
        ),
        CHECK (
            verdict NOT IN ('fail_oos', 'insufficient_oos', 'inconclusive_underpowered') OR (
                mode IS 'promote_check'
                AND dev_pass IS 1
                AND fdr_pass IS 1
                AND oos_pass IS 0
                AND p_value IS NOT NULL
            )
        ),
        CHECK (
            NOT (mode IS 'promote_check' AND oos_pass IS 0)
            OR verdict IN ('fail_oos', 'insufficient_oos', 'inconclusive_underpowered')
        ),
        CHECK (
            NOT (mode IS 'promote_check' AND verdict IS 'pass_dev')
            OR (
                dev_pass IS 1
                AND (data_tier != 'tradeable_etf' OR survivorship_unverified IS 1)
                AND (
                    (fdr_pass IS NULL AND oos_pass IS NULL)
                    OR (fdr_pass IS 1 AND oos_pass IS 1)
                )
            )
        ),
        CHECK (
            verdict != 'error' OR (
                dev_pass IS NULL
                AND fdr_pass IS NULL
                AND fdr_m IS NULL
                AND fdr_threshold IS NULL
                AND oos_pass IS NULL
                AND evidence_grade IS NULL
            )
        ),
        CHECK (
            mode != 'explore' OR (
                fdr_pass IS NULL
                AND oos_pass IS NULL
                AND evidence_grade IS NULL
                AND verdict IN ('fail_dev', 'pass_dev', 'error')
            )
        ),
        CHECK (
            evidence_grade IS NULL OR oos_pass IS 1
        ),
        CHECK (
            mode != 'promote_check' OR dev_pass != 1 OR p_value IS NOT NULL
        )
    );
    INSERT INTO strategy_trials_v36 (
        id, created_at, engine_version, protocol_version, spec_hash, spec_json,
        hypothesis_family, objective_enum, mode, actor, actor_id, strategy_id,
        data_fingerprint, data_tier, survivorship_unverified, dev_start, dev_end,
        oos_start, oos_end, n_sessions_dev, n_sessions_oos, stat_obs, p_value,
        n_perm, perm_seed, is_first_for_hash, fdr_m, fdr_threshold, fdr_pass,
        dev_pass, oos_pass, oos_peek_count, verdict, evidence_grade, lineage_json,
        python_version, report_json, prev_row_hash, row_hash
    )
    SELECT
        id, created_at, engine_version, protocol_version, spec_hash, spec_json,
        hypothesis_family, objective_enum, mode, actor, actor_id, strategy_id,
        data_fingerprint, data_tier, survivorship_unverified, dev_start, dev_end,
        oos_start, oos_end, n_sessions_dev, n_sessions_oos, stat_obs, p_value,
        n_perm, perm_seed, is_first_for_hash, fdr_m, fdr_threshold, fdr_pass,
        dev_pass, oos_pass, oos_peek_count, verdict, evidence_grade, lineage_json,
        python_version, report_json, prev_row_hash, row_hash
    FROM strategy_trials
    ORDER BY id ASC;
    DROP TRIGGER IF EXISTS trg_strategies_immutable_spec;
    DROP TRIGGER IF EXISTS trg_strategies_no_delete;
    DROP TRIGGER IF EXISTS trg_strategies_no_replace;
    DROP TRIGGER IF EXISTS trg_strategies_promote_requires_trial_insert;
    DROP TRIGGER IF EXISTS trg_strategies_promote_requires_trial_update;
    DROP TABLE strategy_trials;
    DROP TABLE strategies;
    ALTER TABLE strategies_v36 RENAME TO strategies;
    ALTER TABLE strategy_trials_v36 RENAME TO strategy_trials;
    CREATE INDEX IF NOT EXISTS idx_strategies_spec_hash
        ON strategies (spec_hash);
    CREATE UNIQUE INDEX IF NOT EXISTS idx_strategies_one_promoted_per_key
        ON strategies (key) WHERE status = 'promoted';
    CREATE INDEX IF NOT EXISTS idx_strategies_status_key_ver
        ON strategies (status, key, version DESC);
    CREATE INDEX IF NOT EXISTS idx_strategy_trials_spec_hash
        ON strategy_trials (spec_hash);
    CREATE INDEX IF NOT EXISTS idx_strategy_trials_family
        ON strategy_trials (hypothesis_family);
    CREATE INDEX IF NOT EXISTS idx_strategy_trials_gate_key
        ON strategy_trials (engine_version, protocol_version, spec_hash, data_fingerprint);
    CREATE INDEX IF NOT EXISTS idx_strategy_trials_proto_first
        ON strategy_trials (protocol_version, is_first_for_hash);
    CREATE INDEX IF NOT EXISTS idx_strategy_trials_fam_proto_verdict
        ON strategy_trials (hypothesis_family, protocol_version, verdict);
    CREATE TRIGGER IF NOT EXISTS trg_strategies_immutable_spec
    BEFORE UPDATE ON strategies
    WHEN NEW.id IS NOT OLD.id
      OR NEW.key IS NOT OLD.key
      OR NEW.version IS NOT OLD.version
      OR NEW.spec_hash IS NOT OLD.spec_hash
      OR NEW.definition_json IS NOT OLD.definition_json
      OR NEW.created_at IS NOT OLD.created_at
    BEGIN
        SELECT RAISE(ABORT, 'strategies identity and definition are immutable');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_strategies_no_delete
    BEFORE DELETE ON strategies
    BEGIN
        SELECT RAISE(ABORT, 'strategies rows are immutable; unpublish instead of delete');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_strategies_no_replace
    BEFORE INSERT ON strategies
    WHEN EXISTS (
        SELECT 1 FROM strategies
        WHERE id = NEW.id
           OR (key = NEW.key AND version = NEW.version)
           OR (NEW.status = 'promoted' AND key = NEW.key AND status = 'promoted')
    )
    BEGIN
        SELECT RAISE(ABORT, 'strategies version is immutable: REPLACE is forbidden');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_strategy_trials_no_update
    BEFORE UPDATE ON strategy_trials
    BEGIN
        SELECT RAISE(ABORT, 'strategy_trials is append-only');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_strategy_trials_no_delete
    BEFORE DELETE ON strategy_trials
    BEGIN
        SELECT RAISE(ABORT, 'strategy_trials is append-only');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_strategy_trials_family_immutable
    BEFORE INSERT ON strategy_trials
    WHEN EXISTS (
        SELECT 1 FROM strategy_trials
        WHERE spec_hash = NEW.spec_hash
          AND protocol_version = NEW.protocol_version
          AND hypothesis_family != NEW.hypothesis_family
    )
    BEGIN
        SELECT RAISE(ABORT, 'strategy spec_hash hypothesis_family is immutable');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_strategy_trials_append_only_insert
    BEFORE INSERT ON strategy_trials
    BEGIN
        SELECT CASE
            WHEN EXISTS (SELECT 1 FROM strategy_trials WHERE id = NEW.id)
                THEN RAISE(ABORT, 'strategy_trials is append-only: REPLACE is forbidden')
            WHEN EXISTS (SELECT 1 FROM strategy_trials WHERE row_hash = NEW.row_hash)
                THEN RAISE(ABORT, 'strategy_trials is append-only: duplicate row_hash is forbidden')
            WHEN NEW.id != -1
                THEN RAISE(ABORT, 'strategy_trials is append-only: explicit id is forbidden')
            WHEN NEW.protocol_version NOT IN (
                'strategy-proto-v1.0',
                'strategy-proto-v1.1',
                'strategy-proto-v1.2',
                'strategy-proto-v1.3',
                'strategy-proto-v1.4',
                'strategy-proto-v1.5',
                'strategy-proto-v1.6'
            )
                THEN RAISE(ABORT, 'strategy_trials unsupported protocol_version')
            WHEN NEW.is_first_for_hash = 1 AND EXISTS (
                SELECT 1 FROM strategy_trials
                WHERE spec_hash = NEW.spec_hash
                  AND protocol_version = NEW.protocol_version
                  AND is_first_for_hash = 1
            )
                THEN RAISE(
                    ABORT, 'strategy_trials duplicate is_first_for_hash for protocol_version'
                )
            WHEN NEW.prev_row_hash IS NOT (
                SELECT row_hash FROM strategy_trials ORDER BY id DESC LIMIT 1
            )
                THEN RAISE(ABORT, 'strategy_trials hash chain mismatch on insert')
        END;
    END;
    CREATE TRIGGER IF NOT EXISTS trg_strategies_promote_requires_trial_insert
    BEFORE INSERT ON strategies
    WHEN NEW.status = 'promoted' AND NOT EXISTS (
        SELECT 1 FROM strategy_trials
        WHERE spec_hash = NEW.spec_hash
          AND protocol_version IN (
              'strategy-proto-v1.0',
              'strategy-proto-v1.1',
              'strategy-proto-v1.2',
              'strategy-proto-v1.3',
              'strategy-proto-v1.4',
              'strategy-proto-v1.5',
              'strategy-proto-v1.6'
          )
          AND oos_start = '2022-12-01'
          AND verdict = 'promotable'
          AND mode = 'promote_check'
          AND dev_pass = 1
          AND fdr_pass = 1
          AND oos_pass = 1
          AND data_tier = 'tradeable_etf'
          AND survivorship_unverified = 0
          AND evidence_grade = 'dev_significant_oos_consistent'
    )
    BEGIN
        SELECT RAISE(ABORT, 'strategies promotion requires a verified promotable trial');
    END;
    CREATE TRIGGER IF NOT EXISTS trg_strategies_promote_requires_trial_update
    BEFORE UPDATE OF status ON strategies
    WHEN NEW.status = 'promoted'
    BEGIN
        SELECT CASE
            WHEN EXISTS (
                SELECT 1 FROM strategies
                WHERE key = NEW.key AND status = 'promoted' AND id != NEW.id
            )
                THEN RAISE(ABORT, 'strategies promotion conflict: another version is promoted')
            WHEN NOT EXISTS (
                SELECT 1 FROM strategy_trials
                WHERE spec_hash = NEW.spec_hash
                  AND protocol_version IN (
                      'strategy-proto-v1.0',
                      'strategy-proto-v1.1',
                      'strategy-proto-v1.2',
                      'strategy-proto-v1.3',
                      'strategy-proto-v1.4',
                      'strategy-proto-v1.5',
                      'strategy-proto-v1.6'
                  )
                  AND oos_start = '2022-12-01'
                  AND verdict = 'promotable'
                  AND mode = 'promote_check'
                  AND dev_pass = 1
                  AND fdr_pass = 1
                  AND oos_pass = 1
                  AND data_tier = 'tradeable_etf'
                  AND survivorship_unverified = 0
                  AND evidence_grade = 'dev_significant_oos_consistent'
            )
                THEN RAISE(ABORT, 'strategies promotion requires a verified promotable trial')
        END;
    END;
    """,
]

_INIT_LOCK = threading.Lock()
_INITIALIZED_FILES: set[tuple[str, int, int]] = set()
_LATEST_SCHEMA_CACHE: str | None = None
_BASE_SCHEMA_CACHE: str | None = None

READ_CACHE_KIB = -131072  # 128 MiB SQLite page cache
READ_MMAP_BYTES = 1073741824  # 1 GiB memory-mapped I/O
BUSY_TIMEOUT_MS = 5000
MAX_POOLED_READ_PATHS_PER_THREAD = 4


@dataclass
class _PooledReadEntry:
    ident: tuple[str, int, int]
    conn: sqlite3.Connection
    in_use: bool = False
    closed: bool = False


_POOL_LOCK = threading.Lock()
_POOL_EPOCH = 0
_READ_POOLS: dict[int, OrderedDict[str, _PooledReadEntry]] = {}


def db_path() -> Path:
    return Path(os.environ.get("TRADINGBOARD_DB", DEFAULT_PATH))


def _load_base_schema() -> str:
    global _BASE_SCHEMA_CACHE
    if _BASE_SCHEMA_CACHE is None:
        _BASE_SCHEMA_CACHE = SCHEMA.read_text(encoding="utf-8")
    else:
        pass
    return _BASE_SCHEMA_CACHE


def _load_latest_schema() -> str | None:
    global _LATEST_SCHEMA_CACHE
    if _LATEST_SCHEMA_CACHE is None and SCHEMA_LATEST.is_file():
        _LATEST_SCHEMA_CACHE = SCHEMA_LATEST.read_text(encoding="utf-8")
    else:
        pass
    return _LATEST_SCHEMA_CACHE


def _file_identity(path: Path) -> tuple[str, int, int] | None:
    try:
        st = path.stat()
    except OSError:
        return None
    return str(path), st.st_dev, st.st_ino


def _apply_pragmas(conn: sqlite3.Connection, *, readonly: bool, memory: bool) -> None:
    conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
    conn.execute("PRAGMA temp_store = MEMORY")
    if not memory:
        conn.execute(f"PRAGMA cache_size = {READ_CACHE_KIB}")
        conn.execute(f"PRAGMA mmap_size = {READ_MMAP_BYTES}")
    else:
        pass
    if readonly:
        conn.execute("PRAGMA query_only = ON")
    else:
        if not memory:
            conn.execute("PRAGMA synchronous = NORMAL")
        else:
            pass
        conn.execute("PRAGMA foreign_keys = ON")


def _ensure_schema(conn: sqlite3.Connection, *, memory: bool) -> None:
    if not memory:
        # Readers (the page) keep working while the daily refresh writes.
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
    else:
        pass
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version >= len(MIGRATIONS):
        conn.execute("PRAGMA foreign_keys = ON")
        return
    else:
        pass

    conn.execute("PRAGMA temp_store = MEMORY")
    if not memory:
        conn.execute("PRAGMA cache_size = -131072")
    else:
        pass

    has_tables = (
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' LIMIT 1"
        ).fetchone()
        is not None
    )
    latest_sql = _load_latest_schema() if (version == 0 and not has_tables) else None
    if latest_sql is not None:
        conn.executescript(latest_sql)
    else:
        conn.executescript(_load_base_schema())
        # Keep foreign keys off while migrations rebuild referenced tables (SQLite guidance).
        for i, script in enumerate(MIGRATIONS[version:], start=version + 1):
            conn.executescript(f"BEGIN; {script} PRAGMA user_version = {i}; COMMIT;")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.commit()


def _prune_dead_thread_pools_locked() -> list[sqlite3.Connection]:
    live_tids = {t.ident for t in threading.enumerate() if t.ident is not None}
    stale_tids = [tid for tid in _READ_POOLS if tid not in live_tids]
    to_close: list[sqlite3.Connection] = []
    for tid in stale_tids:
        bucket = _READ_POOLS.pop(tid, None)
        if bucket is not None:
            for entry in bucket.values():
                entry.closed = True
                if not entry.in_use:
                    to_close.append(entry.conn)
                else:
                    pass
        else:
            pass
    return to_close


def close_read_pool(path: Path | str | None = None) -> None:
    """Close pooled thread-local read-only SQLite connections (all paths or a single path)."""
    global _POOL_EPOCH
    target_key = str(Path(path).resolve()) if path is not None else None
    to_close: list[sqlite3.Connection] = []
    with _POOL_LOCK:
        _POOL_EPOCH += 1
        for tid in list(_READ_POOLS.keys()):
            bucket = _READ_POOLS[tid]
            if target_key is None:
                for entry in bucket.values():
                    entry.closed = True
                    if not entry.in_use:
                        to_close.append(entry.conn)
                    else:
                        pass
                _READ_POOLS.pop(tid, None)
            else:
                entry = bucket.pop(target_key, None)
                if entry is not None:
                    entry.closed = True
                    if not entry.in_use:
                        to_close.append(entry.conn)
                    else:
                        pass
                else:
                    pass
                if not bucket:
                    _READ_POOLS.pop(tid, None)
                else:
                    pass
    for conn in to_close:
        with suppress(sqlite3.Error):
            conn.close()


def optimize_db(path: Path | str | None = None) -> None:
    """Run SQLite `PRAGMA optimize` on shutdown/maintenance (no-op for missing/`:memory:` DBs)."""
    target = str(path if path is not None else db_path())
    if target == ":memory:":
        return
    else:
        pass
    resolved = Path(target).resolve()
    if not resolved.is_file() or resolved.stat().st_size <= 0:
        return
    else:
        pass
    with suppress(sqlite3.Error, OSError):
        conn = sqlite3.connect(str(resolved), check_same_thread=False)
        try:
            conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
            conn.execute("PRAGMA optimize")
            conn.commit()
        finally:
            conn.close()


def init_db(path: Path | str | None = None) -> Path | None:
    """Initialize schema and migrations once per file inode without writing if already current."""
    target = str(path if path is not None else db_path())
    if target == ":memory:":
        return None
    else:
        pass
    resolved = Path(target).resolve()
    resolved.parent.mkdir(parents=True, exist_ok=True)
    with _INIT_LOCK:
        ident = _file_identity(resolved)
        if ident is not None and ident in _INITIALIZED_FILES:
            return resolved
        else:
            pass
        existed = resolved.is_file() and resolved.stat().st_size > 0
        conn = sqlite3.connect(str(resolved), check_same_thread=False)
        try:
            conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
            version = conn.execute("PRAGMA user_version").fetchone()[0] if existed else 0
            if not existed or version < len(MIGRATIONS):
                _ensure_schema(conn, memory=False)
            else:
                pass
        finally:
            conn.close()
        new_ident = _file_identity(resolved)
        if new_ident is not None:
            _INITIALIZED_FILES.add(new_ident)
        else:
            pass
    return resolved


def reset_init_cache() -> None:
    """Clear the per-inode initialization cache and close pooled read connections (for tests)."""
    close_read_pool()
    with _INIT_LOCK:
        _INITIALIZED_FILES.clear()


def connect(path: Path | str | None = None, *, readonly: bool = False) -> sqlite3.Connection:
    target = str(path if path is not None else db_path())
    if target == ":memory:":
        conn = sqlite3.connect(target, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        _ensure_schema(conn, memory=True)
        _apply_pragmas(conn, readonly=readonly, memory=True)
        return conn
    else:
        pass
    resolved = Path(target).resolve()
    ident = _file_identity(resolved)
    if ident is None or ident not in _INITIALIZED_FILES:
        init_db(resolved)
    else:
        pass
    # Each request owns its connection and uses it sequentially, possibly on another pool thread.
    conn = sqlite3.connect(str(resolved), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    _apply_pragmas(conn, readonly=readonly, memory=False)
    return conn


def get_conn() -> Iterator[sqlite3.Connection]:
    """FastAPI write dependency: one read-write connection per mutating request."""
    conn = connect(readonly=False)
    try:
        yield conn
    finally:
        conn.close()


def _borrow_pooled_read_conn(resolved: Path) -> tuple[_PooledReadEntry | None, sqlite3.Connection]:
    """Borrow (or lazily open) this thread's cached read-only SQLite connection for `resolved`."""
    ident = _file_identity(resolved)
    if ident is None or ident not in _INITIALIZED_FILES:
        init_db(resolved)
        ident = _file_identity(resolved)
    else:
        pass
    if ident is None:
        return None, connect(resolved, readonly=True)
    else:
        pass

    key = str(resolved)
    tid = threading.get_ident()
    stale_conns: list[sqlite3.Connection] = []
    with _POOL_LOCK:
        epoch_before = _POOL_EPOCH
        stale_conns.extend(_prune_dead_thread_pools_locked())
        bucket = _READ_POOLS.get(tid)
        if bucket is not None:
            existing = bucket.get(key)
            if existing is not None:
                if existing.ident == ident and not existing.closed:
                    if not existing.in_use:
                        existing.in_use = True
                        bucket.move_to_end(key)
                        chosen: _PooledReadEntry | None = existing
                    else:
                        # Re-entrant checkout on same thread -> ephemeral connection.
                        chosen = None
                else:
                    bucket.pop(key, None)
                    existing.closed = True
                    if not existing.in_use:
                        stale_conns.append(existing.conn)
                    else:
                        pass
                    chosen = None
            else:
                chosen = None
        else:
            chosen = None
    for sc in stale_conns:
        with suppress(sqlite3.Error):
            sc.close()

    if chosen is not None:
        return chosen, chosen.conn
    else:
        pass

    fresh = sqlite3.connect(key, check_same_thread=False)
    fresh.row_factory = sqlite3.Row
    _apply_pragmas(fresh, readonly=True, memory=False)
    entry = _PooledReadEntry(ident=ident, conn=fresh, in_use=True)

    evicted_conns: list[sqlite3.Connection] = []
    with _POOL_LOCK:
        if epoch_before != _POOL_EPOCH:
            # `close_read_pool()` ran while opening `fresh`; keep it ephemeral.
            return None, fresh
        else:
            pass
        bucket = _READ_POOLS.setdefault(tid, OrderedDict())
        if key in bucket:
            # Another nested borrow already placed a pooled entry; keep `fresh` ephemeral.
            return None, fresh
        else:
            bucket[key] = entry
            while len(bucket) > MAX_POOLED_READ_PATHS_PER_THREAD:
                old_key, old_entry = bucket.popitem(last=False)
                if old_entry.in_use:
                    bucket[old_key] = old_entry
                    break
                else:
                    old_entry.closed = True
                    evicted_conns.append(old_entry.conn)
    for ec in evicted_conns:
        with suppress(sqlite3.Error):
            ec.close()
    return entry, fresh


def get_read_conn() -> Iterator[sqlite3.Connection]:
    """FastAPI read-only dependency: pooled query_only connection keeping SQLite page cache."""
    target = str(db_path())
    if target == ":memory:":
        conn = connect(target, readonly=True)
        try:
            yield conn
        finally:
            conn.close()
        return
    else:
        pass

    resolved = Path(target).resolve()
    entry, conn = _borrow_pooled_read_conn(resolved)
    try:
        yield conn
    finally:
        if entry is None:
            with suppress(sqlite3.Error):
                conn.close()
        else:
            with suppress(sqlite3.Error):
                if conn.in_transaction:
                    conn.rollback()
                else:
                    pass
            should_close = False
            with _POOL_LOCK:
                entry.in_use = False
                if entry.closed:
                    should_close = True
                else:
                    pass
            if should_close:
                with suppress(sqlite3.Error):
                    conn.close()
            else:
                pass
