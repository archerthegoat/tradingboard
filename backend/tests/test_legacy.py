"""Legacy import from the old project's S&P 500 panel and the 4192 workstation database.

The panel row below is MU 2024-06-03 copied from the real panel file; 4192 saved that session's
split-adjusted OHLC as 128.13 / 128.84 / 125.15 / 128.17, which the import must reproduce.
"""

import json
import sqlite3
from pathlib import Path

import pytest

from app.data import legacy, store
from app.db import connect
from scripts import import_legacy as script

PANEL_HEADER = "date,symbol,open,high,low,close,vwap,volume,factor,adjustment_scale\n"
MU_PANEL_ROW = (
    "2024-06-03,MU,127.2300000000,127.9400000000,124.2700000000,127.2700000000,"
    "126.6766955996,16134335,1.0000000000,0.9929780759928220332371069673090427\n"
)


def write_panel(root: Path, symbol_dir: str, rows: str) -> None:
    path = root / "symbols" / symbol_dir / "bars.csv"
    path.parent.mkdir(parents=True)
    path.write_text(PANEL_HEADER + rows)


def write_workstation(path: Path, charts: list[dict]) -> None:
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE chart_current (symbol TEXT, version TEXT, published_at TEXT)")
    conn.execute("CREATE TABLE chart_versions (id TEXT, symbol TEXT, document TEXT)")
    for i, chart in enumerate(charts):
        symbol = chart["identity"]["symbol"]
        conn.execute("INSERT INTO chart_current VALUES (?, ?, '')", (symbol, f"v{i}"))
        conn.execute(
            "INSERT INTO chart_versions VALUES (?, ?, ?)", (f"v{i}", symbol, json.dumps(chart))
        )
    conn.commit()
    conn.close()


def chart(symbol: str, kind: str, name: str, sessions: list[tuple[str, float]]) -> dict:
    return {
        "identity": {"symbol": symbol, "kind": kind, "name": name},
        "daily": [
            {"session": s, "open": c, "high": c, "low": c, "close": c, "volume": None}
            for s, c in sessions
        ],
    }


@pytest.fixture
def sources(tmp_path: Path) -> tuple[Path, Path]:
    panel = tmp_path / "panel"
    write_panel(panel, "a1", MU_PANEL_ROW)
    workstation = tmp_path / "watchlist.sqlite3"
    write_workstation(
        workstation,
        [
            chart("MU", "stock", "Micron Technology, Inc.", [("2024-06-03", 128.17)]),
            chart("SPX", "index", "标普500指数", [("2026-11-04", 6800.5), ("2026-11-05", 6810.0)]),
        ],
    )
    return panel, workstation


def test_panel_prices_are_restored_to_split_adjusted_basis(sources):
    conn = connect(":memory:")
    legacy.import_legacy(conn, *sources, fetched_at="2026-11-06T00:00:00Z")

    (mu,) = store.get_bars(conn, "MU")
    assert (mu.open, mu.high, mu.low, mu.close) == pytest.approx(
        (128.13, 128.84, 125.15, 128.17), abs=0.005
    )
    assert mu.volume == 16134335


def test_workstation_fills_symbols_missing_from_panel(sources):
    conn = connect(":memory:")
    report = legacy.import_legacy(conn, *sources, fetched_at="2026-11-06T00:00:00Z")

    assert [b.close for b in store.get_bars(conn, "SPX")] == [6800.5, 6810.0]
    kind, name = conn.execute("SELECT kind, name FROM instruments WHERE symbol = 'SPX'").fetchone()
    assert (kind, name) == ("index", "标普500指数")
    assert (report.panel_symbols, report.workstation_symbols, report.bars) == (1, 1, 3)


def test_panel_wins_for_shared_symbols_and_overlaps_are_checked(sources):
    conn = connect(":memory:")
    report = legacy.import_legacy(conn, *sources, fetched_at="2026-11-06T00:00:00Z")

    (row,) = conn.execute("SELECT source FROM daily_bars WHERE symbol = 'MU'").fetchall()
    assert row[0] == legacy.PANEL_SOURCE
    assert (report.overlap_checked, report.overlap_mismatches) == (1, {})
    name = conn.execute("SELECT name FROM instruments WHERE symbol = 'MU'").fetchone()[0]
    assert name == "Micron Technology, Inc."


def test_overlap_mismatch_beyond_tolerance_is_reported(tmp_path: Path):
    panel = tmp_path / "panel"
    write_panel(panel, "a1", MU_PANEL_ROW)
    workstation = tmp_path / "watchlist.sqlite3"
    write_workstation(workstation, [chart("MU", "stock", "Micron", [("2024-06-03", 130.0)])])

    report = legacy.import_legacy(connect(":memory:"), panel, workstation, "2026-11-06T00:00:00Z")
    assert report.overlap_mismatches == {"MU": 1}


def test_panel_history_is_marked_complete_and_4192_is_not(sources):
    conn = connect(":memory:")
    legacy.import_legacy(conn, *sources, fetched_at="2026-11-06T00:00:00Z")
    marked = dict(conn.execute("SELECT symbol, full_history_at FROM instruments").fetchall())
    assert marked == {"MU": "2026-11-06T00:00:00Z", "SPX": None}


def test_reimport_is_idempotent(sources):
    conn = connect(":memory:")
    legacy.import_legacy(conn, *sources, fetched_at="2026-11-06T00:00:00Z")
    legacy.import_legacy(conn, *sources, fetched_at="2026-11-06T00:00:00Z")
    assert conn.execute("SELECT COUNT(*) FROM daily_bars").fetchone()[0] == 3


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "import_legacy.py"


def test_cli_flags_override_env_vars():
    env = {script.PANEL_ENV: "/env/panel", script.WORKSTATION_ENV: "/env/ws.sqlite3"}
    panel, workstation = script.resolve_paths(
        ["--panel", "/cli/panel", "--workstation", "/cli/ws.sqlite3"], env
    )
    assert (panel, workstation) == (Path("/cli/panel"), Path("/cli/ws.sqlite3"))


def test_env_vars_are_used_when_flags_are_omitted():
    env = {script.PANEL_ENV: "/env/panel", script.WORKSTATION_ENV: "/env/ws.sqlite3"}
    assert script.resolve_paths(["--panel", "/cli/panel"], env) == (
        Path("/cli/panel"),
        Path("/env/ws.sqlite3"),
    )
    assert script.resolve_paths([], env) == (Path("/env/panel"), Path("/env/ws.sqlite3"))


def test_missing_flags_and_env_vars_exit_with_clear_error(capsys):
    with pytest.raises(SystemExit) as exc:
        script.resolve_paths([], {script.PANEL_ENV: "  "})
    assert exc.value.code != 0
    err = capsys.readouterr().err
    for hint in ("--panel", "--workstation", script.PANEL_ENV, script.WORKSTATION_ENV):
        assert hint in err


def test_missing_one_path_names_only_that_path(capsys):
    with pytest.raises(SystemExit) as exc:
        script.resolve_paths(["--panel", "/cli/panel"], {})
    assert exc.value.code != 0
    err = capsys.readouterr().err
    assert script.WORKSTATION_ENV in err
    assert script.PANEL_ENV not in err


def test_main_imports_from_resolved_paths_read_only(sources, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("TRADINGBOARD_DB", str(tmp_path / "board.sqlite3"))
    panel, workstation = sources
    before = workstation.read_bytes()
    script.main([], {script.PANEL_ENV: str(panel), script.WORKSTATION_ENV: str(workstation)})
    assert "bars written: 3" in capsys.readouterr().out
    assert workstation.read_bytes() == before


def test_import_script_has_no_personal_paths():
    text = SCRIPT.read_text()
    for marker in ("Path.home", "LocalProjects", ".codex", "/Users/", "~/"):
        assert marker not in text
