import sqlite3
from concurrent.futures import ThreadPoolExecutor

from app.db import MIGRATIONS, connect


def test_remember_reuses_a_screen_until_the_database_changes(tmp_path):
    from app.screens.memo import remember

    conn = connect(tmp_path / "memo.sqlite")
    calls = 0

    def build() -> str:
        nonlocal calls
        calls += 1
        return "screen"

    assert remember(conn, "market", build) == "screen"
    assert remember(conn, "market", build) == "screen"
    assert calls == 1
    conn.execute("CREATE TABLE probe (n INTEGER)")
    conn.commit()
    assert remember(conn, "market", build) == "screen"
    assert calls == 2


def test_connection_can_be_used_from_another_thread(tmp_path):
    # FastAPI opens the per-request connection and runs the endpoint on different pool threads.
    conn = connect(tmp_path / "threads.sqlite")
    with ThreadPoolExecutor(1) as pool:
        assert pool.submit(lambda: conn.execute("SELECT 1").fetchone()[0]).result() == 1


def test_reads_are_not_blocked_by_an_open_write(tmp_path):
    path = tmp_path / "wal.sqlite"
    writer = connect(path)
    writer.execute("INSERT INTO instruments (symbol, kind) VALUES ('MU', 'stock')")
    reader = connect(path)
    assert reader.execute("SELECT COUNT(*) FROM instruments").fetchone()[0] == 0
    writer.commit()
    assert reader.execute("SELECT COUNT(*) FROM instruments").fetchone()[0] == 1


def test_new_database_is_at_latest_version(tmp_path):
    from app.data import store

    conn = connect(tmp_path / "new.sqlite")
    assert conn.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS)
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert "event_trials" in tables
    triggers = {
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'event_trials'"
        )
    }
    assert set(store.EVENT_TRIAL_TRIGGERS) <= triggers
    chain_ok, chain_errs = store.verify_event_trial_chain(conn)
    assert chain_ok is True
    assert chain_errs == []


def test_existing_database_is_migrated_and_keeps_rows(tmp_path):
    path = tmp_path / "old.sqlite"
    old = sqlite3.connect(path)
    old.executescript(
        "CREATE TABLE instruments (symbol TEXT PRIMARY KEY, name TEXT, kind TEXT NOT NULL);"
        "INSERT INTO instruments VALUES ('MU', 'Micron', 'stock');"
    )
    old.close()

    conn = connect(path)
    row = conn.execute("SELECT symbol, full_history_at FROM instruments").fetchone()
    assert tuple(row) == ("MU", None)
    connect(path)  # running migrations again is a no-op


def test_futures_rates_and_fx_are_valid_kinds_and_bars_survive_the_rebuild(tmp_path):
    from app.data import store
    from app.domain.bars import Bar

    path = tmp_path / "kinds.sqlite"
    conn = connect(path)
    store.upsert_instrument(conn, "MU", "stock", "Micron")
    store.upsert_bars(conn, "MU", [Bar("2026-11-05", 1, 1, 1, 1, None)], "fmp", "t")
    store.upsert_instrument(conn, "GOLD", "future", "黄金")
    store.upsert_instrument(conn, "US10Y", "rate", "10年美债收益率")
    store.upsert_instrument(conn, "USDJPY", "fx", "美元兑日元")
    conn.commit()

    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert [b.date for b in store.get_bars(connect(path), "MU")] == ["2026-11-05"]


def test_old_four_section_watchlist_becomes_index_and_watch(tmp_path):
    path = tmp_path / "v1.sqlite"
    old = sqlite3.connect(path)
    old.executescript(
        "CREATE TABLE instruments (symbol TEXT PRIMARY KEY, name TEXT, kind TEXT NOT NULL "
        "CHECK (kind IN ('stock', 'etf', 'index')), full_history_at TEXT);"
        "CREATE TABLE watchlist (symbol TEXT PRIMARY KEY REFERENCES instruments (symbol), "
        "section TEXT NOT NULL, starred INTEGER NOT NULL DEFAULT 0, added_at TEXT NOT NULL);"
        "INSERT INTO instruments (symbol, kind) VALUES ('SPX','index'),('XLK','etf'),"
        "('SMH','etf'),('AVGO','stock');"
        "INSERT INTO watchlist VALUES ('SPX','index',0,'t'),('XLK','sector',0,'t'),"
        "('SMH','holding',1,'t'),('AVGO','watch',0,'t');"
        "PRAGMA user_version = 1;"
    )
    old.close()

    rows = (
        connect(path)
        .execute("SELECT symbol, list, holding, starred FROM watchlist ORDER BY rowid")
        .fetchall()
    )
    assert [tuple(r) for r in rows] == [
        ("SPX", "index", 0, 0),
        ("SMH", "watch", 1, 1),
        ("AVGO", "watch", 0, 0),
    ]
