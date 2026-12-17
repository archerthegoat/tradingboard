"""Crowding stays off the market conclusion."""

from fastapi.testclient import TestClient

from app.data import store
from app.data.fmp import CotReport
from app.db import connect
from app.main import app


def test_an_extreme_percentile_is_labeled_without_changing_the_conclusion(tmp_path, monkeypatch):
    monkeypatch.setenv("TRADINGBOARD_DB", str(tmp_path / "test.sqlite"))
    with TestClient(app) as client:
        before = client.get("/api/screens/market").json()["summary"]["conclusion"]
        conn = connect()
        reports = [
            CotReport("2024-01-05", 1, 0),
            CotReport("2024-01-12", 2, 0),
            CotReport("2024-01-19", 3, 0),
            CotReport("2024-01-26", 4, 0),
            CotReport("2024-02-02", 10, 0),
        ]
        store.upsert_cot(conn, "ES", reports, "t")
        store.upsert_cot(
            conn,
            "NQ",
            [
                CotReport("2024-02-02", 2, 1),
                CotReport("2024-02-09", 4, 1),
                CotReport("2024-02-16", 3, 1),
            ],
            "t",
        )
        store.bump_generation(conn)
        conn.commit()
        conn.close()
        body = client.get("/api/screens/market").json()
    assert body["summary"]["conclusion"] == before
    rows = {row["label"]: row for row in body["positioning"]["rows"]}
    assert rows["标普 500 期货"]["crowd"] == "多头拥挤"
    assert rows["纳斯达克 100 期货"]["net"] == 2
    assert rows["纳斯达克 100 期货"]["crowd"] is None
    assert "拥挤" not in body["summary"]["conclusion"]["name"]
