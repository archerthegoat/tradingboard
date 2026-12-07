"""Import daily bars from the old mars-quant-lab project (read-only) into tradingboard.

Source paths come from --panel / --workstation, falling back to the
TRADINGBOARD_LEGACY_PANEL / TRADINGBOARD_LEGACY_WORKSTATION environment variables.
There are no built-in defaults; both sources are opened read-only.
"""

import argparse
import os
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path

from app.data.legacy import import_legacy
from app.db import connect, db_path

PANEL_ENV = "TRADINGBOARD_LEGACY_PANEL"
WORKSTATION_ENV = "TRADINGBOARD_LEGACY_WORKSTATION"


def resolve_paths(
    argv: Sequence[str] | None = None, environ: Mapping[str, str] | None = None
) -> tuple[Path, Path]:
    """CLI flags win over env vars; exits non-zero with a clear message when a path is missing."""
    env = os.environ if environ is None else environ
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--panel", type=Path, help=f"old S&P 500 panel directory (env {PANEL_ENV})")
    parser.add_argument(
        "--workstation", type=Path, help=f"4192 watchlist.sqlite3 file (env {WORKSTATION_ENV})"
    )
    args = parser.parse_args(argv)
    panel = args.panel if args.panel is not None else _env_path(env, PANEL_ENV)
    workstation = (
        args.workstation if args.workstation is not None else _env_path(env, WORKSTATION_ENV)
    )
    missing = []
    if panel is None:
        missing.append(f"--panel (or set {PANEL_ENV})")
    else:
        pass
    if workstation is None:
        missing.append(f"--workstation (or set {WORKSTATION_ENV})")
    else:
        pass
    if missing:
        parser.error("missing legacy source path: pass " + " and ".join(missing))
    else:
        pass
    return panel, workstation


def _env_path(env: Mapping[str, str], name: str) -> Path | None:
    value = env.get(name, "").strip()
    return Path(value) if value else None


def main(argv: Sequence[str] | None = None, environ: Mapping[str, str] | None = None) -> None:
    panel, workstation = resolve_paths(argv, environ)
    conn = connect()
    report = import_legacy(
        conn, panel, workstation, fetched_at=datetime.now(UTC).isoformat(timespec="seconds")
    )
    print(f"database: {db_path()}")
    print(f"panel symbols: {report.panel_symbols}, 4192-only symbols: {report.workstation_symbols}")
    print(f"bars written: {report.bars}")
    print(f"overlapping closes checked: {report.overlap_checked}")
    print(f"closes differing by more than 0.1%: {report.overlap_mismatches or 'none'}")


if __name__ == "__main__":
    main()
else:
    pass
