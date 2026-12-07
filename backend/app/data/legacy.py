"""One-time read-only import of daily bars kept by the old mars-quant-lab project.

Price basis everywhere is split-adjusted without cash-dividend adjustment:
- The S&P 500 panel stores dividend-adjusted OHLC plus `adjustment_scale` (adjusted / unadjusted),
  so dividing by the scale restores the split-adjusted price. Its volume is kept.
- The 4192 workstation database already stores split-adjusted OHLC; its volume is mostly missing.
  It is used only for symbols the panel does not have.
s1-daily-live is not imported: it is dividend-adjusted without a scale to undo it.
"""

import csv
import json
import math
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote

from app.data import store
from app.domain.bars import Bar

PANEL_SOURCE = "legacy:fmp_sp500_panel"
WORKSTATION_SOURCE = "legacy:4192"
MISMATCH_TOLERANCE = 0.001


@dataclass
class ImportReport:
    panel_symbols: int = 0
    workstation_symbols: int = 0
    bars: int = 0
    overlap_checked: int = 0
    overlap_mismatches: dict[str, int] = field(default_factory=dict)


@dataclass
class LegacySourceSummary:
    kind: str
    path: str | None
    exists: bool
    readable: bool
    symbols: int = 0
    bars: int = 0
    invalid_rows: int = 0
    min_date: str | None = None
    max_date: str | None = None
    error: str | None = None


@dataclass
class LegacyCheckReport:
    legacy_dir: str | None
    panel: LegacySourceSummary
    workstation: LegacySourceSummary
    extra_sqlite_files: list[LegacySourceSummary] = field(default_factory=list)
    overlap_symbols: int = 0
    overlap_checked: int = 0
    overlap_mismatches: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def _sqlite_ro_uri(db: Path, *, immutable: bool = False) -> str:
    encoded = quote(str(db.resolve()), safe="/:")
    suffix = "?mode=ro&immutable=1" if immutable else "?mode=ro"
    return f"file:{encoded}{suffix}"


def open_sqlite_readonly(db: Path) -> sqlite3.Connection:
    """Open an external SQLite file strictly read-only (works even inside 0o555 directories)."""
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(_sqlite_ro_uri(db, immutable=False), uri=True)
        conn.execute("PRAGMA query_only = ON")
        conn.execute("SELECT name FROM sqlite_master LIMIT 1").fetchall()
        return conn
    except sqlite3.OperationalError:
        if conn is not None:
            conn.close()
        else:
            pass
        conn_imm = sqlite3.connect(_sqlite_ro_uri(db, immutable=True), uri=True)
        try:
            conn_imm.execute("PRAGMA query_only = ON")
            conn_imm.execute("SELECT name FROM sqlite_master LIMIT 1").fetchall()
        except sqlite3.Error:
            conn_imm.close()
            raise
        return conn_imm


def read_panel(root: Path) -> Iterator[tuple[str, list[Bar]]]:
    for path in sorted(root.glob("symbols/*/bars.csv")):
        with path.open() as f:
            rows = list(csv.DictReader(f))
        if not rows:
            continue
        else:
            pass
        bars = []
        for r in rows:
            scale = float(r["adjustment_scale"])
            prices = [float(r[k]) for k in ("open", "high", "low", "close")]
            if scale <= 0 or not all(math.isfinite(p) for p in [scale, *prices]):
                continue
            else:
                pass
            o, h, low, c = (p / scale for p in prices)
            bars.append(Bar(r["date"], o, h, low, c, float(r["volume"]) if r["volume"] else None))
        yield rows[0]["symbol"], bars


def read_workstation(db: Path) -> Iterator[tuple[str, str, str | None, list[Bar]]]:
    conn = open_sqlite_readonly(db)
    try:
        rows = conn.execute(
            "SELECT v.document FROM chart_current c JOIN chart_versions v ON v.id = c.version"
        ).fetchall()
    finally:
        conn.close()
    for (document,) in rows:
        try:
            doc = json.loads(document)
            identity = doc["identity"]
            bars = [
                Bar(d["session"], d["open"], d["high"], d["low"], d["close"], d.get("volume"))
                for d in doc["daily"]
            ]
            symbol = str(identity["symbol"])
            kind = str(identity["kind"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"workstation 历史记录格式损坏：{exc}") from exc
        yield symbol, kind, identity.get("name"), bars


def _count_mismatches(primary: list[Bar], other: list[Bar]) -> tuple[int, int]:
    closes = {b.date: b.close for b in primary}
    shared = [(closes[b.date], b.close) for b in other if b.date in closes]
    bad = sum(1 for a, b in shared if abs(a - b) > MISMATCH_TOLERANCE * abs(a))
    return len(shared), bad


def _update_bounds(min_d: str | None, max_d: str | None, day: str) -> tuple[str | None, str | None]:
    lo = day if min_d is None or day < min_d else min_d
    hi = day if max_d is None or day > max_d else max_d
    return lo, hi


def _inspect_panel(panel_dir: Path | None) -> tuple[LegacySourceSummary, dict[str, list[Bar]]]:
    if panel_dir is None:
        return LegacySourceSummary("panel", None, False, False), {}
    else:
        pass
    if not panel_dir.is_dir():
        return LegacySourceSummary("panel", str(panel_dir), False, False), {}
    else:
        pass

    summary = LegacySourceSummary("panel", str(panel_dir), True, True)
    loaded: dict[str, list[Bar]] = {}
    try:
        for path in sorted(panel_dir.glob("symbols/*/bars.csv")):
            with path.open("r", encoding="utf-8") as handle:
                rows = list(csv.DictReader(handle))
            if not rows:
                continue
            else:
                pass
            sym_bars: list[Bar] = []
            for r in rows:
                try:
                    scale = float(r["adjustment_scale"])
                    prices = [float(r[k]) for k in ("open", "high", "low", "close")]
                    vol_raw = r.get("volume", "")
                    vol = float(vol_raw) if vol_raw else None
                except (KeyError, TypeError, ValueError):
                    summary.invalid_rows += 1
                    continue
                if scale <= 0.0 or not all(math.isfinite(p) for p in [scale, *prices]):
                    summary.invalid_rows += 1
                    continue
                else:
                    pass
                o, h, low, c = (p / scale for p in prices)
                day = r["date"]
                sym_bars.append(Bar(day, o, h, low, c, vol))
                summary.min_date, summary.max_date = _update_bounds(
                    summary.min_date, summary.max_date, day
                )
            if sym_bars:
                symbol = (rows[0].get("symbol") or path.parent.name).strip()
                if not symbol:
                    summary.invalid_rows += len(sym_bars)
                    continue
                else:
                    pass
                loaded[symbol] = sym_bars
                summary.symbols += 1
                summary.bars += len(sym_bars)
            else:
                pass
    except OSError as exc:
        summary.readable = False
        summary.error = str(exc)
    return summary, loaded


def _inspect_workstation(
    workstation_db: Path | None,
) -> tuple[LegacySourceSummary, dict[str, list[Bar]]]:
    if workstation_db is None:
        return LegacySourceSummary("workstation", None, False, False), {}
    else:
        pass
    if not workstation_db.is_file():
        return LegacySourceSummary("workstation", str(workstation_db), False, False), {}
    else:
        pass

    summary = LegacySourceSummary("workstation", str(workstation_db), True, True)
    loaded: dict[str, list[Bar]] = {}
    try:
        conn = open_sqlite_readonly(workstation_db)
        try:
            rows = conn.execute(
                "SELECT v.document FROM chart_current c JOIN chart_versions v ON v.id = c.version"
            ).fetchall()
        finally:
            conn.close()
        for (document,) in rows:
            doc = json.loads(document)
            identity = doc["identity"]
            sym_bars: list[Bar] = []
            for d in doc.get("daily", []):
                try:
                    prices = [float(d[k]) for k in ("open", "high", "low", "close")]
                except (KeyError, TypeError, ValueError):
                    summary.invalid_rows += 1
                    continue
                if not all(math.isfinite(p) for p in prices):
                    summary.invalid_rows += 1
                    continue
                else:
                    pass
                day = str(d["session"])
                sym_bars.append(
                    Bar(day, prices[0], prices[1], prices[2], prices[3], d.get("volume"))
                )
                summary.min_date, summary.max_date = _update_bounds(
                    summary.min_date, summary.max_date, day
                )
            if sym_bars:
                loaded[str(identity["symbol"])] = sym_bars
                summary.symbols += 1
                summary.bars += len(sym_bars)
            else:
                pass
    except (OSError, sqlite3.Error, KeyError, ValueError) as exc:
        summary.readable = False
        summary.error = str(exc)
    return summary, loaded


def _inspect_extra_sqlite(db_file: Path) -> LegacySourceSummary:
    summary = LegacySourceSummary("sqlite", str(db_file), True, True)
    try:
        conn = open_sqlite_readonly(db_file)
        try:
            tables = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                ).fetchall()
            }
            if "daily_bars" in tables:
                agg = conn.execute(
                    "SELECT COUNT(DISTINCT symbol), COUNT(*), MIN(date), MAX(date) FROM daily_bars"
                ).fetchone()
                if agg is not None:
                    summary.symbols = int(agg[0] or 0)
                    summary.bars = int(agg[1] or 0)
                    summary.min_date = agg[2]
                    summary.max_date = agg[3]
                else:
                    pass
            else:
                pass
        finally:
            conn.close()
    except (OSError, sqlite3.Error) as exc:
        summary.readable = False
        summary.error = str(exc)
    return summary


def inspect_legacy(
    *,
    legacy_dir: Path | None = None,
    panel_dir: Path | None = None,
    workstation_db: Path | None = None,
) -> LegacyCheckReport:
    """Strictly read-only audit of optional local legacy historical datasets (`mode=ro`)."""
    resolved_panel = panel_dir
    resolved_ws = workstation_db
    extra_dbs: list[LegacySourceSummary] = []

    if legacy_dir is not None and legacy_dir.is_dir():
        if resolved_panel is None:
            cand_panel = legacy_dir / "panel"
            if cand_panel.is_dir():
                resolved_panel = cand_panel
            elif (legacy_dir / "symbols").is_dir():
                resolved_panel = legacy_dir
            else:
                pass
        else:
            pass
        if resolved_ws is None:
            for name in ("watchlist.sqlite3", "workstation.sqlite3", "watchlist.sqlite"):
                cand = legacy_dir / name
                if cand.is_file():
                    resolved_ws = cand
                    break
                else:
                    pass
        else:
            pass
        resolved_ws_abs = resolved_ws.resolve() if resolved_ws is not None else None
        for pattern in ("*.sqlite", "*.sqlite3", "*.db"):
            for found in sorted(legacy_dir.glob(pattern)):
                if not found.is_file():
                    continue
                else:
                    pass
                if resolved_ws_abs is not None and found.resolve() == resolved_ws_abs:
                    continue
                else:
                    pass
                extra_dbs.append(_inspect_extra_sqlite(found))
    else:
        pass

    panel_summary, panel_bars = _inspect_panel(resolved_panel)
    ws_summary, ws_bars = _inspect_workstation(resolved_ws)

    overlap_symbols = 0
    overlap_checked = 0
    overlap_mismatches: dict[str, int] = {}
    for symbol, bars in ws_bars.items():
        if symbol in panel_bars:
            overlap_symbols += 1
            checked, bad = _count_mismatches(panel_bars[symbol], bars)
            overlap_checked += checked
            if bad:
                overlap_mismatches[symbol] = bad
            else:
                pass
        else:
            pass

    warnings: list[str] = []
    if legacy_dir is not None and not legacy_dir.is_dir():
        warnings.append(f"历史源目录不存在：{legacy_dir}")
    else:
        pass
    if panel_dir is not None and not panel_summary.exists:
        warnings.append(f"指定的 panel 目录不存在：{panel_dir}")
    else:
        pass
    if workstation_db is not None and not ws_summary.exists:
        warnings.append(f"指定的 workstation 数据库不存在：{workstation_db}")
    else:
        pass
    if not panel_summary.exists and not ws_summary.exists and not extra_dbs:
        warnings.append("未发现可读的本地历史源（可选数据；不影响主库运行）")
    else:
        pass
    if panel_summary.error:
        warnings.append(f"panel 读取失败：{panel_summary.error}")
    else:
        pass
    if ws_summary.error:
        warnings.append(f"workstation 只读打开失败：{ws_summary.error}")
    else:
        pass
    if panel_summary.invalid_rows > 0:
        warnings.append(f"panel 发现 {panel_summary.invalid_rows} 条无效/异常缩放日线已跳过")
    else:
        pass
    if ws_summary.invalid_rows > 0:
        warnings.append(f"workstation 发现 {ws_summary.invalid_rows} 条无效日线已跳过")
    else:
        pass
    if overlap_mismatches:
        warnings.append(
            f"panel 与 workstation 在 {len(overlap_mismatches)} 只重叠标的存在超过 0.1% 收盘价差异"
        )
    else:
        pass

    return LegacyCheckReport(
        legacy_dir=str(legacy_dir) if legacy_dir is not None else None,
        panel=panel_summary,
        workstation=ws_summary,
        extra_sqlite_files=extra_dbs,
        overlap_symbols=overlap_symbols,
        overlap_checked=overlap_checked,
        overlap_mismatches=overlap_mismatches,
        warnings=warnings,
    )


def load_legacy_bars(
    *,
    panel_dir: Path | None = None,
    workstation_db: Path | None = None,
) -> dict[str, list[Bar]]:
    """Read-only merge of legacy bars (panel wins on symbol overlap; never mutates source)."""
    merged: dict[str, list[Bar]] = {}
    if workstation_db is not None and workstation_db.is_file():
        for symbol, _, _, bars in read_workstation(workstation_db):
            merged[symbol] = bars
    else:
        pass
    if panel_dir is not None and panel_dir.is_dir():
        for symbol, bars in read_panel(panel_dir):
            merged[symbol] = bars
    else:
        pass
    return merged


def import_legacy(
    conn: sqlite3.Connection, panel_root: Path, workstation_db: Path, fetched_at: str
) -> ImportReport:
    report = ImportReport()
    panel: dict[str, list[Bar]] = {}
    for symbol, bars in read_panel(panel_root):
        store.upsert_instrument(conn, symbol, "etf" if symbol == "SPY" else "stock", None)
        report.bars += store.upsert_bars(conn, symbol, bars, PANEL_SOURCE, fetched_at)
        store.mark_full_history(conn, symbol, fetched_at)
        panel[symbol] = bars
        report.panel_symbols += 1

    for symbol, kind, name, bars in read_workstation(workstation_db):
        store.upsert_instrument(conn, symbol, kind, name)
        if symbol in panel:
            checked, bad = _count_mismatches(panel[symbol], bars)
            report.overlap_checked += checked
            if bad:
                report.overlap_mismatches[symbol] = bad
            else:
                pass
            continue
        else:
            pass
        report.bars += store.upsert_bars(conn, symbol, bars, WORKSTATION_SOURCE, fetched_at)
        report.workstation_symbols += 1

    store.bump_generation(conn)
    conn.commit()
    return report
