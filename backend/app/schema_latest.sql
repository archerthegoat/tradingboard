-- Canonical squashed TradingBoard SQLite schema at user_version = 36.
-- Used exclusively for fresh/empty DB initialization (zero migration replay).
-- Existing v0..v35 databases continue to upgrade step-by-step via db.MIGRATIONS.

BEGIN;

CREATE TABLE daily_bars (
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

CREATE TABLE "watchlist" (
        symbol TEXT PRIMARY KEY REFERENCES instruments (symbol),
        list TEXT NOT NULL CHECK (list IN ('index', 'plan', 'portfolio', 'watch')),
        holding INTEGER NOT NULL DEFAULT 0,
        starred INTEGER NOT NULL DEFAULT 0,
        added_at TEXT NOT NULL
    );

CREATE TABLE series_points (
        series TEXT NOT NULL,
        date TEXT NOT NULL,
        value REAL NOT NULL,
        source TEXT NOT NULL,
        fetched_at TEXT NOT NULL,
        PRIMARY KEY (series, date)
    );

CREATE TABLE "instruments" (
        symbol TEXT PRIMARY KEY,
        name TEXT,
        kind TEXT NOT NULL CHECK (
            kind IN ('stock', 'etf', 'basket', 'index', 'future', 'rate', 'fx')
        ),
        full_history_at TEXT
    );

CREATE TABLE etf_holdings (
        etf TEXT NOT NULL,
        asset TEXT NOT NULL,
        name TEXT,
        weight REAL NOT NULL,
        as_of TEXT NOT NULL,
        fetched_at TEXT NOT NULL,
        PRIMARY KEY (etf, asset)
    );

CREATE TABLE basket_constituents (
        basket TEXT NOT NULL,
        asset TEXT NOT NULL,
        name TEXT,
        weight REAL NOT NULL,
        as_of TEXT NOT NULL,
        fetched_at TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'pure_play',
        PRIMARY KEY (basket, asset)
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

CREATE TABLE fundamentals (
        symbol TEXT NOT NULL,
        kind TEXT NOT NULL,
        payload TEXT NOT NULL,
        fetched_at TEXT NOT NULL,
        PRIMARY KEY (symbol, kind)
    );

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

CREATE TABLE valuation_snapshots (
        id INTEGER PRIMARY KEY,
        symbol TEXT NOT NULL,
        version TEXT NOT NULL,
        reported_date TEXT,
        payload TEXT NOT NULL,
        created_at TEXT NOT NULL
    );

CREATE TABLE earnings_calendar (
        symbol TEXT NOT NULL,
        report_date TEXT NOT NULL,
        fetched_at TEXT NOT NULL, timing TEXT, status TEXT, source TEXT NOT NULL DEFAULT 'fmp',
        PRIMARY KEY (symbol, report_date)
    );

CREATE TABLE estimate_snapshots (
        symbol TEXT NOT NULL,
        fiscal_year_end TEXT NOT NULL,
        snapshot_date TEXT NOT NULL,
        eps_avg REAL,
        revenue_avg REAL,
        num_analysts_eps INTEGER,
        fetched_at TEXT NOT NULL, source TEXT NOT NULL DEFAULT 'fmp',
        PRIMARY KEY (symbol, fiscal_year_end, snapshot_date)
    );

CREATE TABLE meta (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );

CREATE TABLE longbridge_symbol_budget (
        symbol TEXT PRIMARY KEY,
        last_used_date TEXT NOT NULL
    );

CREATE TABLE edgar_submissions (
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

CREATE TABLE "valuation_dossiers" (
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

CREATE TABLE event_trials (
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

CREATE TABLE dividends (
        symbol TEXT NOT NULL CHECK (typeof(symbol) = 'text' AND length(trim(symbol)) > 0),
        ex_date TEXT NOT NULL CHECK (typeof(ex_date) = 'text' AND length(ex_date) = 10),
        cash_amount REAL NOT NULL CHECK (
            typeof(cash_amount) IN ('integer', 'real') AND cash_amount > 0.0
        ),
        source TEXT NOT NULL CHECK (typeof(source) = 'text' AND length(trim(source)) > 0),
        fetched_at TEXT NOT NULL CHECK (typeof(fetched_at) = 'text'),
        PRIMARY KEY (symbol, ex_date)
    );

CREATE TABLE dividend_coverage (
        symbol TEXT PRIMARY KEY CHECK (typeof(symbol) = 'text' AND length(trim(symbol)) > 0),
        synced_from TEXT NOT NULL CHECK (typeof(synced_from) = 'text' AND length(synced_from) = 10),
        synced_to TEXT NOT NULL CHECK (typeof(synced_to) = 'text' AND length(synced_to) = 10),
        source TEXT NOT NULL CHECK (typeof(source) = 'text' AND length(trim(source)) > 0),
        fetched_at TEXT NOT NULL CHECK (typeof(fetched_at) = 'text'),
        CHECK (synced_from <= synced_to)
    );

CREATE TABLE "events" (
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

CREATE TABLE "strategies" (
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

CREATE TABLE simulation_runs (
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

CREATE TABLE "dataset_freshness" (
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

CREATE TABLE "strategy_trials" (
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

CREATE TABLE financial_concepts (
        concept_id INTEGER PRIMARY KEY,
        taxonomy TEXT NOT NULL,
        concept TEXT NOT NULL,
        UNIQUE (taxonomy, concept)
    );

CREATE TABLE "financial_facts" (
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

CREATE TABLE screening_audit (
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

CREATE TABLE splits (
        symbol TEXT NOT NULL,
        ex_date TEXT NOT NULL,
        ratio REAL NOT NULL CHECK (ratio > 0.0),
        source TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        PRIMARY KEY (symbol, ex_date)
    );

CREATE TABLE screen_snapshots (
        key TEXT PRIMARY KEY,
        generation INTEGER NOT NULL,
        session_day TEXT NOT NULL,
        etag TEXT NOT NULL,
        content_type TEXT NOT NULL,
        gzip_blob BLOB NOT NULL,
        updated_at TEXT NOT NULL
    );

CREATE TABLE "watchlist_triggers" (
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

CREATE TABLE pinned_portfolio_presets (
        preset_key TEXT PRIMARY KEY,
        strategy_ids_json TEXT NOT NULL CHECK (json_valid(strategy_ids_json)),
        weighting TEXT NOT NULL CHECK (weighting IN ('equal_weight', 'inverse_vol', 'erc')),
        rebalance TEXT NOT NULL CHECK (rebalance IN ('monthly', 'weekly')),
        cov_window INTEGER NOT NULL DEFAULT 126 CHECK (cov_window BETWEEN 60 AND 504),
        actor TEXT NOT NULL DEFAULT 'agent',
        updated_at TEXT NOT NULL
    );

CREATE TABLE sector_playbooks (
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

CREATE TABLE news_briefs (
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
    , title_en TEXT, summary_en TEXT, lang TEXT NOT NULL DEFAULT 'en' CHECK (lang IN ('en', 'zh')), translated_at TEXT);

CREATE TABLE theme_definitions (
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

CREATE TABLE theme_members (
        theme_symbol TEXT NOT NULL REFERENCES theme_definitions(symbol) ON DELETE CASCADE,
        member_symbol TEXT NOT NULL,
        role TEXT NOT NULL CHECK (role IN ('pure_play', 'supply_chain', 'ecosystem_giant')),
        note TEXT,
        added_at TEXT NOT NULL,
        PRIMARY KEY (theme_symbol, member_symbol)
    );

CREATE TABLE options_chain_snapshots (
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

CREATE INDEX idx_valuation_dossiers_symbol_status
        ON valuation_dossiers (symbol, status);

CREATE UNIQUE INDEX idx_valuation_dossiers_one_active
        ON valuation_dossiers (symbol) WHERE status = 'active';

CREATE INDEX idx_valuation_dossiers_status_published
        ON valuation_dossiers (status, published_at DESC);

CREATE INDEX idx_event_trials_spec_hash
        ON event_trials (spec_hash);

CREATE INDEX idx_event_trials_family
        ON event_trials (hypothesis_family);

CREATE INDEX idx_strategies_spec_hash
        ON strategies (spec_hash);

CREATE UNIQUE INDEX idx_strategies_one_promoted_per_key
        ON strategies (key) WHERE status = 'promoted';

CREATE UNIQUE INDEX idx_simulation_runs_dedup
        ON simulation_runs (spec_hash, data_fingerprint, config_hash);

CREATE INDEX idx_simulation_runs_strategy
        ON simulation_runs (strategy_id, created_at DESC, id DESC);

CREATE INDEX idx_simulation_runs_event
        ON simulation_runs (event_id, created_at DESC, id DESC);

CREATE INDEX idx_simulation_runs_spec_hash
        ON simulation_runs (spec_hash, created_at DESC, id DESC);

CREATE INDEX idx_instruments_kind
        ON instruments (kind);

CREATE INDEX idx_event_trials_ver_hash_id
        ON event_trials (events_version, spec_hash, id);

CREATE INDEX idx_event_trials_ver_first
        ON event_trials (events_version, is_first_for_hash);

CREATE INDEX idx_events_status_key_ver
        ON events (status, key, version DESC);

CREATE INDEX idx_strategies_status_key_ver
        ON strategies (status, key, version DESC);

CREATE INDEX idx_simulation_runs_engine_created
        ON simulation_runs (engine, created_at DESC);

CREATE INDEX idx_strategy_trials_spec_hash
        ON strategy_trials (spec_hash);

CREATE INDEX idx_strategy_trials_family
        ON strategy_trials (hypothesis_family);

CREATE INDEX idx_strategy_trials_gate_key
        ON strategy_trials (engine_version, protocol_version, spec_hash, data_fingerprint);

CREATE INDEX idx_strategy_trials_proto_first
        ON strategy_trials (protocol_version, is_first_for_hash);

CREATE INDEX idx_strategy_trials_fam_proto_verdict
        ON strategy_trials (hypothesis_family, protocol_version, verdict);

CREATE INDEX idx_financial_facts_symbol_filed
        ON financial_facts (symbol, filed);

CREATE INDEX idx_screening_audit_kind_family_stage
        ON screening_audit (kind, hypothesis_family, stage);

CREATE INDEX idx_watchlist_triggers_symbol_active
        ON watchlist_triggers (symbol, active);

CREATE INDEX idx_news_briefs_published_at
        ON news_briefs (published_at DESC);

CREATE INDEX idx_news_briefs_symbol_published_at
        ON news_briefs (symbol, published_at DESC);

CREATE INDEX idx_news_briefs_scope_importance_published_at
        ON news_briefs (scope, importance, published_at DESC);

CREATE INDEX idx_sector_playbooks_status_updated
        ON sector_playbooks (status, updated_at DESC);

CREATE INDEX idx_options_chain_snapshots_sym_kind_date
        ON options_chain_snapshots (symbol, snapshot_kind, as_of DESC);

CREATE TRIGGER trg_event_trials_no_update
    BEFORE UPDATE ON event_trials
    BEGIN
        SELECT RAISE(ABORT, 'event_trials is append-only');
    END;

CREATE TRIGGER trg_event_trials_no_delete
    BEFORE DELETE ON event_trials
    BEGIN
        SELECT RAISE(ABORT, 'event_trials is append-only');
    END;

CREATE TRIGGER trg_event_trials_family_immutable
    BEFORE INSERT ON event_trials
    WHEN EXISTS (
        SELECT 1 FROM event_trials
        WHERE spec_hash = NEW.spec_hash
          AND hypothesis_family != NEW.hypothesis_family
    )
    BEGIN
        SELECT RAISE(ABORT, 'spec_hash hypothesis_family is immutable');
    END;

CREATE TRIGGER trg_event_trials_append_only_insert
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

CREATE TRIGGER trg_strategies_immutable_spec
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

CREATE TRIGGER trg_strategies_no_delete
    BEFORE DELETE ON strategies
    BEGIN
        SELECT RAISE(ABORT, 'strategies rows are immutable; unpublish instead of delete');
    END;

CREATE TRIGGER trg_strategies_no_replace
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

CREATE TRIGGER trg_strategy_trials_no_update
    BEFORE UPDATE ON strategy_trials
    BEGIN
        SELECT RAISE(ABORT, 'strategy_trials is append-only');
    END;

CREATE TRIGGER trg_strategy_trials_no_delete
    BEFORE DELETE ON strategy_trials
    BEGIN
        SELECT RAISE(ABORT, 'strategy_trials is append-only');
    END;

CREATE TRIGGER trg_strategy_trials_family_immutable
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

CREATE TRIGGER trg_strategy_trials_append_only_insert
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

CREATE TRIGGER trg_strategies_promote_requires_trial_insert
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

CREATE TRIGGER trg_strategies_promote_requires_trial_update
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

CREATE TRIGGER trg_screening_audit_no_update
    BEFORE UPDATE ON screening_audit
    BEGIN
        SELECT RAISE(ABORT, 'screening_audit is append-only');
    END;

CREATE TRIGGER trg_screening_audit_no_delete
    BEFORE DELETE ON screening_audit
    BEGIN
        SELECT RAISE(ABORT, 'screening_audit is append-only');
    END;

CREATE TRIGGER trg_series_points_news_no_update
    BEFORE UPDATE ON series_points
    WHEN OLD.series LIKE 'NEWS\_%' ESCAPE '\'
      AND OLD.date < date('now', '-2 days')
    BEGIN
        SELECT RAISE(ABORT, 'NEWS_* series_points older than 2 days are immutable');
    END;

CREATE TRIGGER trg_series_points_news_no_delete
    BEFORE DELETE ON series_points
    WHEN OLD.series LIKE 'NEWS\_%' ESCAPE '\'
      AND OLD.date < date('now', '-2 days')
    BEGIN
        SELECT RAISE(ABORT, 'NEWS_* series_points older than 2 days are immutable');
    END;

INSERT OR IGNORE INTO meta (key, value) VALUES ('generation', '1');

CREATE TABLE cs_factor_defs (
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

CREATE TABLE cs_scores (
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

CREATE INDEX idx_cs_scores_as_of_tier_factor
        ON cs_scores (as_of, tier, factor_id);

CREATE INDEX idx_cs_scores_symbol_as_of
        ON cs_scores (symbol, as_of);

CREATE TABLE cs_factor_eval (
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

CREATE TABLE cs_forward_ledger (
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

CREATE TRIGGER trg_cs_forward_ledger_no_update
    BEFORE UPDATE ON cs_forward_ledger
    BEGIN
        SELECT RAISE(ABORT, 'cs_forward_ledger is append-only');
    END;

CREATE TRIGGER trg_cs_forward_ledger_no_delete
    BEFORE DELETE ON cs_forward_ledger
    BEGIN
        SELECT RAISE(ABORT, 'cs_forward_ledger is append-only');
    END;

CREATE TRIGGER trg_cs_forward_ledger_append_only_insert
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

PRAGMA user_version = 36;
COMMIT;
