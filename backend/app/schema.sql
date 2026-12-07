CREATE TABLE IF NOT EXISTS instruments (
    symbol TEXT PRIMARY KEY,
    name TEXT,
    kind TEXT NOT NULL CHECK (kind IN ('stock', 'etf', 'index'))
);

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
