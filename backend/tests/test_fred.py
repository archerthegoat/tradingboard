"""FRED public CSV parsing and series refresh. The CSV shape matches fredgraph.csv on 2026-11-06:
header `observation_date,<ID>`, and missing observations are empty strings."""

from datetime import UTC, datetime

import httpx

from app.actions.refresh import refresh_series
from app.data import fred, store
from app.db import connect

NOW = datetime(2026, 11, 6, 15, 0, tzinfo=UTC)

CSV = "observation_date,VXVCLS\n2026-10-30,20.78\n2026-10-31,\n2026-11-02,21.60\n2026-11-03,21.27\n"


def fake_fred(responses: dict[str, str], seen: list[httpx.Request]) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        series = request.url.params["id"]
        if series not in responses:
            return httpx.Response(500, text="boom")
        return httpx.Response(200, text=responses[series])

    return httpx.Client(base_url="https://fred.test", transport=httpx.MockTransport(handler))


def test_csv_parsing_skips_missing_observations():
    assert fred.parse_csv(CSV) == [
        ("2026-10-30", 20.78),
        ("2026-11-02", 21.60),
        ("2026-11-03", 21.27),
    ]


def test_series_refresh_stores_points_and_fetches_from_last_date():
    conn = connect(":memory:")
    seen: list[httpx.Request] = []
    http = fake_fred({"VXVCLS": CSV, "BAMLH0A0HYM2": "observation_date,BAMLH0A0HYM2\n"}, seen)

    first = {r.symbol: r for r in refresh_series(conn, http, NOW)}
    assert (first["VIX3M"].status, first["VIX3M"].new_bars) == ("updated", 3)
    assert store.get_series(conn, "VIX3M")[-1] == ("2026-11-03", 21.27)
    assert seen[0].url.params["cosd"] == "2010-01-01"

    seen.clear()
    second = {r.symbol: r for r in refresh_series(conn, http, NOW)}
    assert second["VIX3M"].status == "unchanged"
    vix3m = next(r for r in seen if r.url.params["id"] == "VXVCLS")
    assert vix3m.url.params["cosd"] == "2026-10-27"


def test_series_failure_is_reported_per_series():
    conn = connect(":memory:")
    http = fake_fred({"VXVCLS": CSV}, [])
    by_key = {r.symbol: r for r in refresh_series(conn, http, NOW)}
    assert by_key["VIX3M"].status == "updated"
    assert by_key["HY_OAS"].status == "failed" and by_key["HY_OAS"].message
