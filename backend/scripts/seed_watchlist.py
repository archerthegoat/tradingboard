"""First-run seed: the fixed index list and tracked instruments, plus the initial watch list."""

from datetime import UTC, datetime

from app.actions.watchlist import ensure_fixed, seed_initial
from app.db import connect

conn = connect()
now = datetime.now(UTC)
ensure_fixed(conn, now)
seed_initial(conn, now)
for row in conn.execute("SELECT list, SUM(holding), COUNT(*) FROM watchlist GROUP BY list"):
    print(f"{row[0]}: {row[2]} symbols, {row[1]} holdings")
