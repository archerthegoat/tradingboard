"""CLI runner for zero-splice pre-2010 macro backfill (`make backfill-macro-history`)."""

from __future__ import annotations

import argparse
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from app.actions.backfill import LONG_HISTORY_START, backfill_macro_long_history
from app.data import fmp, fred
from app.db import connect


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Append-only pre-2010 macro/index history backfill with strict overlap checks."
    )
    parser.add_argument(
        "--start", default=LONG_HISTORY_START, help="Earliest ISO date (default 1990-01-01)"
    )
    parser.add_argument(
        "--symbols", nargs="*", default=None, help="Optional subset of symbols/keys"
    )
    parser.add_argument(
        "--csv-dir", default=None, help="Optional read-only directory of <SYMBOL>.csv files"
    )
    parser.add_argument("--skip-fmp", action="store_true", help="Skip FMP bar backfill")
    parser.add_argument("--skip-fred", action="store_true", help="Skip FRED bar/series backfill")
    args = parser.parse_args(argv)

    use_fmp = not args.skip_fmp and bool(os.environ.get("FMP_API_KEY", "").strip())
    use_fred = not args.skip_fred
    csv_path = Path(args.csv_dir) if args.csv_dir else None

    conn = connect()
    fmp_http = fmp.client() if use_fmp else None
    fred_http = fred.client() if use_fred else None
    try:
        report = backfill_macro_long_history(
            conn,
            datetime.now(UTC),
            fmp_http=fmp_http,
            fred_http=fred_http,
            start=args.start,
            symbols=args.symbols,
            csv_dir=csv_path,
        )
    finally:
        if fmp_http is not None:
            fmp_http.close()
        else:
            pass
        if fred_http is not None:
            fred_http.close()
        else:
            pass
        conn.close()

    failed = 0
    for item in report.results:
        detail = f" ({item.message})" if item.message else ""
        print(f"{item.symbol:10s} {item.status:9s} +{item.new_bars:5d}{detail}")
        if item.status == "failed":
            failed += 1
        else:
            pass
    return 1 if failed > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
