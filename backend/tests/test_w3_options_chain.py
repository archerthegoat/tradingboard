"""Unit tests for Track 3A-A:
1. Migration #31 exact `sqlite_master` parity + live v30 -> v31 upgrade + constraints.
2. Store helpers (`upsert_options_chain_snapshot`, `get_latest_options_chain_snapshot`,
   `list_series_by_prefix` with LIKE wildcard escaping).
3. Longbridge banner-tolerant `_decode_cli_json`, `parse_capital`, `fetch_daily`,
   `parse_option_volume` / `fetch_option_volume`, and `parse_option_expiries` /
   `fetch_option_expiries`.
4. Pure options chain analytics (`bs_gamma`, dealer GEX, walls, Max Pain, Gamma Flip, OI PCR,
   per-expiry sorting), 3rd-Friday OPEX math across Dec -> Jan wrap, and volume PCR >= 20 obs.
5. `POST /api/options/chain-snapshot` auth (401/200/422) & `GET /api/options/summary`
   honest empty (`chain_available=False`) vs populated (`chain_available=True`) + cache reset.
"""

from __future__ import annotations

import json
import math
import sqlite3
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import db
from app import main as _main  # noqa: F401 — keep CompareOp/TriggerOp Literal order deterministic
from app.data import longbridge, squeezemetrics, store
from app.deps import get_now
from app.domain import options_chain
from app.screens import memo, options

NOW = datetime(2026, 12, 23, 18, 0, tzinfo=UTC)


def _make_options_client(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    agent_token: str | None = None,
) -> tuple[TestClient, Path]:
    db_path = tmp_path / "w3-options.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))
    monkeypatch.delenv("TB_WRITE_TOKEN", raising=False)
    monkeypatch.delenv("TB_HUMAN_TOKEN", raising=False)
    if agent_token is not None:
        monkeypatch.setenv("TB_AGENT_TOKEN", agent_token)
    else:
        monkeypatch.delenv("TB_AGENT_TOKEN", raising=False)
    db.reset_init_cache()
    memo.clear()
    db.init_db(db_path)

    test_app = FastAPI()
    test_app.include_router(options.router)
    test_app.dependency_overrides[get_now] = lambda: NOW
    return TestClient(test_app), db_path


# ---------------------------------------------------------------------------
# 1. Migration #31 Parity & Live v30 -> v31 Upgrade
# ---------------------------------------------------------------------------


def test_migration_31_schema_parity_live_upgrade_and_constraints() -> None:
    c_mig = sqlite3.connect(":memory:")
    c_snap = sqlite3.connect(":memory:")
    try:
        c_mig.executescript(db.SCHEMA.read_text(encoding="utf-8"))
        for i, stmt in enumerate(db.MIGRATIONS, start=1):
            c_mig.executescript(f"BEGIN; {stmt} PRAGMA user_version = {i}; COMMIT;")
        c_snap.executescript(db.SCHEMA_LATEST.read_text(encoding="utf-8"))

        assert len(db.MIGRATIONS) == 31
        assert c_mig.execute("PRAGMA user_version").fetchone()[0] == 31
        assert c_snap.execute("PRAGMA user_version").fetchone()[0] == 31

        q = (
            "SELECT type, name, tbl_name, sql FROM sqlite_master "
            "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
        )
        assert c_mig.execute(q).fetchall() == c_snap.execute(q).fetchall()
    finally:
        c_mig.close()
        c_snap.close()

    c_up = sqlite3.connect(":memory:")
    c_up.row_factory = sqlite3.Row
    try:
        c_up.executescript(db.SCHEMA.read_text(encoding="utf-8"))
        for i, stmt in enumerate(db.MIGRATIONS[:30], start=1):
            c_up.executescript(f"BEGIN; {stmt} PRAGMA user_version = {i}; COMMIT;")
        assert c_up.execute("PRAGMA user_version").fetchone()[0] == 30

        c_up.execute(
            "INSERT INTO theme_definitions "
            "(symbol, label, asset_class, cluster, active, sort_order, updated_at) "
            "VALUES ('EXB', 'Example Basket', 'basket', 'ai_infra', 1, 1, '2026-12-20T00:00:00Z')"
        )
        c_up.commit()

        db._ensure_schema(c_up, memory=True)
        db._ensure_schema(c_up, memory=True)
        assert c_up.execute("PRAGMA user_version").fetchone()[0] == 31
        assert c_up.execute("PRAGMA foreign_key_check").fetchall() == []
        assert (
            c_up.execute("SELECT label FROM theme_definitions WHERE symbol = 'EXB'").fetchone()[
                "label"
            ]
            == "Example Basket"
        )

        # CHECK constraint rejects invalid snapshot_kind.
        with pytest.raises(sqlite3.IntegrityError):
            store.upsert_options_chain_snapshot(
                c_up,
                symbol="SPY",
                as_of="2026-12-23",
                snapshot_kind="synthetic_fake",
                source="test",
                spot=580.0,
                expiries_json="[]",
                contracts_json=None,
                analytics_json=None,
                fetched_at="2026-12-23T18:00:00Z",
            )
    finally:
        c_up.close()


# ---------------------------------------------------------------------------
# 2. Store Helpers
# ---------------------------------------------------------------------------


def test_store_options_snapshots_and_escaped_prefix_scan() -> None:
    conn = db.connect(":memory:")
    try:
        assert store.get_latest_options_chain_snapshot(conn, "SPY", "full_chain") is None
        store.upsert_options_chain_snapshot(
            conn,
            symbol="spy",
            as_of="2026-12-22",
            snapshot_kind="expiries_only",
            source="longbridge_cli",
            spot=None,
            expiries_json='["2026-12-24"]',
            contracts_json=None,
            analytics_json=None,
            fetched_at="2026-12-22T22:00:00Z",
        )
        store.upsert_options_chain_snapshot(
            conn,
            symbol="SPY",
            as_of="2026-12-23",
            snapshot_kind="expiries_only",
            source="longbridge_cli",
            spot=None,
            expiries_json='["2026-12-24","2027-01-15"]',
            contracts_json=None,
            analytics_json=None,
            fetched_at="2026-12-23T22:00:00Z",
        )
        # Overwrite same PK cleanly.
        store.upsert_options_chain_snapshot(
            conn,
            symbol="SPY",
            as_of="2026-12-23",
            snapshot_kind="expiries_only",
            source="longbridge_cli_v2",
            spot=None,
            expiries_json='["2026-12-24","2027-01-15","2027-02-19"]',
            contracts_json=None,
            analytics_json=None,
            fetched_at="2026-12-23T22:05:00Z",
        )
        latest = store.get_latest_options_chain_snapshot(conn, "SPY", "expiries_only")
        assert latest is not None
        assert latest["as_of"] == "2026-12-23"
        assert latest["source"] == "longbridge_cli_v2"
        assert json.loads(str(latest["expiries_json"])) == [
            "2026-12-24",
            "2027-01-15",
            "2027-02-19",
        ]

        # LIKE wildcard escaping: '_' must NOT match 'X'.
        store.upsert_series(
            conn, "OPT_VOL_PCR_SPY", [("2026-12-22", 1.1), ("2026-12-23", 1.2)], "lb", "t"
        )
        store.upsert_series(conn, "OPTXVOLXPCRXSPY", [("2026-12-23", 9.9)], "lb", "t")
        store.upsert_series(conn, "OPT%VOL_SPY", [("2026-12-23", 2.2)], "lb", "t")
        matched = store.list_series_by_prefix(conn, "OPT_VOL_")
        assert list(matched.keys()) == ["OPT_VOL_PCR_SPY"]
        assert matched["OPT_VOL_PCR_SPY"] == [("2026-12-22", 1.1), ("2026-12-23", 1.2)]
        assert list(store.list_series_by_prefix(conn, "OPT%").keys()) == ["OPT%VOL_SPY"]
        assert store.list_series_by_prefix(conn, "") == {}

        # PIT as_of filter on get_latest_options_chain_snapshot
        store.upsert_options_chain_snapshot(
            conn,
            symbol="SPY",
            as_of="2026-12-20",
            snapshot_kind="expiries_only",
            source="longbridge",
            spot=None,
            expiries_json='["2026-12-24"]',
            contracts_json=None,
            analytics_json=None,
            fetched_at="t1",
        )
        store.upsert_options_chain_snapshot(
            conn,
            symbol="SPY",
            as_of="2026-12-23",
            snapshot_kind="expiries_only",
            source="longbridge",
            spot=None,
            expiries_json='["2026-12-24","2027-01-15"]',
            contracts_json=None,
            analytics_json=None,
            fetched_at="t2",
        )
        conn.commit()
        pit_old = store.get_latest_options_chain_snapshot(
            conn, "SPY", "expiries_only", as_of="2026-12-21"
        )
        assert pit_old is not None and pit_old["as_of"] == "2026-12-20"
        pit_none = store.get_latest_options_chain_snapshot(
            conn, "SPY", "expiries_only", as_of="2026-12-19"
        )
        assert pit_none is None
        pit_latest = store.get_latest_options_chain_snapshot(conn, "SPY", "expiries_only")
        assert pit_latest is not None and pit_latest["as_of"] == "2026-12-23"
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 3. Longbridge Banner-Tolerant Decoders & Option Parsers
# ---------------------------------------------------------------------------


def test_longbridge_decode_cli_json_and_option_parsers() -> None:
    banner_before = (
        'New version 0.35.0 is available! Run upgrade.\n{"c": "6280505", "p": "7118115"}'
    )
    banner_after = '{"c": "100", "p": "250"}\nNew version 0.35.0 is available!'
    bogus_brace = (
        "[info] checking {cache} status\n"
        "New version 0.35.0 is available\n"
        '[{"expiry_date": "2027-01-15"}, {"expiry_date": "2026-12-24"}, '
        '{"expiry_date": "2026-12-24"}, {"expiry_date": "not-a-date"}]'
    )

    vol1 = longbridge.parse_option_volume("SPY.US", banner_before)
    assert vol1 == longbridge.OptionVolumeSnapshot(
        symbol="SPY",
        call_volume=6280505,
        put_volume=7118115,
        volume_pcr=round(7118115 / 6280505, 4),
    )

    vol2 = longbridge.parse_option_volume("QQQ", banner_after)
    assert vol2.volume_pcr == 2.5

    vol_alt = longbridge.parse_option_volume("IWM", '{"call_volume": 0, "put_volume": 42}')
    assert vol_alt == longbridge.OptionVolumeSnapshot(
        symbol="IWM", call_volume=0, put_volume=42, volume_pcr=None
    )

    for bad_payload in (
        '{"c": "-1", "p": "10"}',
        '{"c": "10", "p": -5}',
        '{"c": true, "p": 10}',
        '{"c": 10.5, "p": 10}',
        '{"c": "NaN", "p": 10}',
        "[]",
        "no json here",
    ):
        with pytest.raises(ValueError):
            longbridge.parse_option_volume("SPY", bad_payload)

    assert longbridge.parse_option_expiries(bogus_brace) == ["2026-12-24", "2027-01-15"]

    # Inline banner mini-JSON tokens must never hijack actual line-aligned CLI payload.
    assert longbridge.parse_option_volume(
        "SPY", 'Notice [1]: update ready\n{"c": "100", "p": "200"}\n'
    ) == longbridge.OptionVolumeSnapshot("SPY", 100, 200, 2.0)
    assert longbridge.parse_option_volume(
        "SPY", 'Notice {}: check cache\n{"c": "100", "p": "200"}\n'
    ) == longbridge.OptionVolumeSnapshot("SPY", 100, 200, 2.0)
    assert longbridge.parse_option_expiries(
        '[2026] update ready\n[{"expiry_date": "2027-01-15"}]\n'
    ) == ["2027-01-15"]
    assert longbridge.parse_option_expiries("[2026] update ready\n[]\n") == []

    # Reuse in parse_capital & fetch_daily with leading banner.
    cap_txt = (
        "New version 0.35.0 is available\n"
        '{"timestamp":"2026-12-23T21:00:00Z",'
        '"capital_in":{"large":"10","medium":"2","small":"1"},'
        '"capital_out":{"large":"4","medium":"1","small":"0"}}'
    )
    flow = longbridge.parse_capital(cap_txt)
    assert flow.large_in == 10.0 and flow.large_out == 4.0

    daily_txt = (
        "New version 0.35.0 is available\n"
        '[{"time":"2026-12-23T21:00:00Z","open":580,"high":582,"low":579,"close":581,"volume":1000}]'
    )
    bars = longbridge.fetch_daily("SPY", "2026-12-20", "2026-12-23", run=lambda _args: daily_txt)
    assert len(bars) == 1 and bars[0].close == 581.0

    seen_args: list[list[str]] = []

    def fake_run(args: list[str]) -> str:
        seen_args.append(args)
        if args[1] == "volume":
            return banner_before
        else:
            return bogus_brace

    fetched_vol = longbridge.fetch_option_volume("SPY", run=fake_run)
    fetched_exp = longbridge.fetch_option_expiries("SPY", run=fake_run)
    assert fetched_vol.symbol == "SPY"
    assert fetched_exp == ["2026-12-24", "2027-01-15"]
    assert seen_args[0] == ["option", "volume", "SPY.US", "--format", "json"]
    assert seen_args[1] == ["option", "chain", "SPY.US", "--format", "json"]
    assert "--date" not in seen_args[1]


# ---------------------------------------------------------------------------
# 4. Pure Domain Analytics, OPEX Calendar & Volume PCR
# ---------------------------------------------------------------------------


def test_bs_gamma_and_chain_analytics() -> None:
    spot = 500.0
    t_years = 30.0 / 365.0
    iv = 0.20
    r = 0.045
    g = options_chain.bs_gamma(spot, 500.0, t_years, iv, r=r)
    assert g is not None
    expected_d1 = (math.log(1.0) + (r + 0.5 * iv * iv) * t_years) / (iv * math.sqrt(t_years))
    expected_g = (
        math.exp(-0.5 * expected_d1 * expected_d1)
        / math.sqrt(2.0 * math.pi)
        / (spot * iv * math.sqrt(t_years))
    )
    assert g == pytest.approx(expected_g, rel=1e-12)
    assert options_chain.bs_gamma(0.0, 500.0, t_years, iv) is None
    assert options_chain.bs_gamma(500.0, 500.0, 0.0, iv) is None
    assert options_chain.bs_gamma(500.0, 500.0, t_years, -0.1) is None
    assert options_chain.bs_gamma(500.0, 1.0, 0.01, 0.05) == 0.0  # |d1| > 40

    # High-strike calls (positive dealer GEX above spot) & low-strike puts (negative below spot)
    # produce a clean gamma flip between 460 and 540.
    contracts = [
        options_chain.OptionContractInput(
            expiry="2027-02-19", strike=460.0, right="put", oi=25000, iv=0.22
        ),
        options_chain.OptionContractInput(
            expiry="2027-02-19", strike=500.0, right="call", oi=10000, iv=0.18
        ),
        options_chain.OptionContractInput(
            expiry="2027-02-19", strike=500.0, right="put", oi=10000, iv=0.18
        ),
        options_chain.OptionContractInput(
            expiry="2027-01-15", strike=540.0, right="call", oi=30000, iv=0.16
        ),
    ]
    res = options_chain.compute_chain_analytics(500.0, "2026-12-23", contracts)
    assert res.basis == "eod_oi_dealer_long_call_short_put"
    assert res.call_wall == 540.0
    assert res.put_wall == 460.0
    assert res.max_pain == 500.0  # Payout at 500 = 0 vs 460 -> 40*0+... wait check exact!
    # At settle 500: call 500=0, put 500=0, put 460=0, call 540=0 => payout 0!
    assert res.oi_pcr == round(35000 / 40000, 4)
    assert res.gamma_flip is not None and 460.0 < res.gamma_flip < 540.0
    assert [e.expiry for e in res.per_expiry] == ["2027-01-15", "2027-02-19"]

    # Supplied gamma overrides BS gamma when present.
    direct = options_chain.compute_chain_analytics(
        500.0,
        "2026-12-23",
        [options_chain.OptionContractInput("2027-01-15", 500.0, "call", oi=1000, gamma=0.01)],
    )
    # 1.0 * 0.01 * 1000 * 100 * 500^2 * 0.01 / 1e9 = 0.0025 $B
    assert direct.total_net_gex_bn == pytest.approx(0.0025, abs=1e-6)
    assert direct.oi_pcr == 0.0
    assert direct.max_pain == 500.0

    # Zero-OI / put-only handles oi_pcr=None cleanly.
    put_only = options_chain.compute_chain_analytics(
        500.0,
        "2026-12-23",
        [options_chain.OptionContractInput("2027-01-15", 490.0, "put", oi=500)],
    )
    assert put_only.oi_pcr is None
    assert put_only.call_wall is None
    assert put_only.put_wall == 490.0
    assert put_only.gamma_flip is None


def test_opex_third_friday_wrap_and_volume_pcr() -> None:
    # Dec 2026 3rd Friday is 2026-12-18; Jan 2027 3rd Friday is 2027-01-15.
    assert options_chain.next_monthly_opex_date(date(2026, 12, 17)) == date(2026, 12, 18)
    assert options_chain.next_monthly_opex_date(date(2026, 12, 18)) == date(2026, 12, 18)
    assert options_chain.next_monthly_opex_date(date(2026, 12, 19)) == date(2027, 1, 15)
    assert options_chain.previous_monthly_opex_date(date(2026, 12, 18)) == date(2026, 11, 20)
    assert options_chain.previous_monthly_opex_date(date(2026, 12, 23)) == date(2026, 12, 18)
    assert options_chain.previous_monthly_opex_date(date(2027, 1, 10)) == date(2026, 12, 18)

    ctx = options_chain.build_opex_context(date(2026, 12, 23), 2.5, "positive_dampening")
    assert ctx.opex_window == "post_opex"
    assert ctx.prev_monthly_opex == "2026-12-18"
    assert ctx.days_since_prev_opex == 5
    assert ctx.next_monthly_opex == "2027-01-15"
    assert "正 Gamma" in ctx.regime_explainer_zh

    ctx_neg = options_chain.build_opex_context(date(2027, 1, 15), -3.2, "negative_amplifying")
    assert ctx_neg.opex_window == "opex_day"
    assert ctx_neg.days_to_opex == 0
    assert "负 Gamma" in ctx_neg.regime_explainer_zh

    # Volume PCR 1Y percentile suppressed below 20 observations.
    short_days = [(date(2026, 12, 1) + timedelta(days=i)).isoformat() for i in range(19)]
    short_row = options_chain.build_volume_pcr_row(
        "SPY",
        "标普500 ETF",
        call_series=[(d, 100.0) for d in short_days],
        put_series=[(d, 120.0) for d in short_days],
        pcr_series=[(d, 1.2) for d in short_days],
    )
    assert short_row.volume_pcr == 1.2
    assert short_row.volume_pcr_1y_pct is None

    long_days = [(date(2026, 11, 1) + timedelta(days=i)).isoformat() for i in range(20)]
    long_row = options_chain.build_volume_pcr_row(
        "SPY",
        "标普500 ETF",
        call_series=[(d, 100.0) for d in long_days],
        put_series=[(d, float(100 + i)) for i, d in enumerate(long_days)],
        pcr_series=[(d, round((100 + i) / 100.0, 4)) for i, d in enumerate(long_days)],
    )
    assert long_row.volume_pcr_1y_pct == 100.0


# ---------------------------------------------------------------------------
# 5. HTTP Router Auth, Validation, Honest Empty & Populated Round-Trip
# ---------------------------------------------------------------------------


def test_options_http_auth_honest_empty_and_populated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, db_path = _make_options_client(tmp_path, monkeypatch, agent_token="agent-secret-test")

    # Seed SPX GEX & expiries_only snapshot (still NO full_chain yet).
    conn = db.connect(db_path)
    try:
        store.upsert_series(
            conn, squeezemetrics.GEX_KEY, [("2026-12-23", 1.8)], "squeezemetrics", "t"
        )
        store.upsert_series(conn, "OPT_VOL_CALL_SPY", [("2026-12-23", 1000.0)], "lb", "t")
        store.upsert_series(conn, "OPT_VOL_PUT_SPY", [("2026-12-23", 1250.0)], "lb", "t")
        store.upsert_series(conn, "OPT_VOL_PCR_SPY", [("2026-12-23", 1.25)], "lb", "t")
        store.upsert_options_chain_snapshot(
            conn,
            symbol="SPY",
            as_of="2026-12-23",
            snapshot_kind="expiries_only",
            source="longbridge_cli",
            spot=None,
            expiries_json='["2026-12-24","2027-01-15"]',
            contracts_json=None,
            analytics_json=None,
            fetched_at="2026-12-23T17:00:00Z",
        )
        conn.commit()
    finally:
        conn.close()

    # Honest empty state: chain_available=False and every chain metric is None.
    r_empty = client.get("/api/options/summary?symbol=SPY")
    assert r_empty.status_code == 200
    body_empty = r_empty.json()
    assert body_empty["chain_available"] is False
    assert body_empty["total_net_gex_bn"] is None
    assert body_empty["gamma_flip"] is None
    assert body_empty["call_wall"] is None
    assert body_empty["put_wall"] is None
    assert body_empty["max_pain"] is None
    assert body_empty["oi_pcr"] is None
    assert body_empty["expiries"] == ["2026-12-24", "2027-01-15"]
    assert "expiries_only" in body_empty["chain_note"]
    spy_row = next(r for r in body_empty["volume_pcr"] if r["symbol"] == "SPY")
    assert spy_row["volume_pcr"] == 1.25
    assert spy_row["volume_pcr_1y_pct"] is None

    # POST auth checks: 401 without / wrong token.
    payload = {
        "symbol": "SPY",
        "as_of": "2026-12-23",
        "source": "public_eod_chain",
        "spot": 580.0,
        "contracts": [
            {"expiry": "2027-01-15", "strike": 550.0, "right": "put", "oi": 20000, "iv": 0.21},
            {"expiry": "2027-01-15", "strike": 600.0, "right": "call", "oi": 30000, "iv": 0.16},
            {"expiry": "2027-02-19", "strike": 580.0, "right": "call", "oi": 5000, "iv": 0.17},
        ],
    }
    assert client.post("/api/options/chain-snapshot", json=payload).status_code == 401
    assert (
        client.post(
            "/api/options/chain-snapshot",
            json=payload,
            headers={"X-TB-Agent-Token": "wrong"},
        ).status_code
        == 401
    )

    # Validation checks: 422 on bad source (local path), negative OI, and extra field.
    headers = {"X-TB-Agent-Token": "agent-secret-test"}
    bad_source = dict(payload, source="/".join(("", "home", "example", "private.csv")))
    assert (
        client.post("/api/options/chain-snapshot", json=bad_source, headers=headers).status_code
        == 422
    )
    bad_extra = dict(payload, unexpected=1)
    assert (
        client.post("/api/options/chain-snapshot", json=bad_extra, headers=headers).status_code
        == 422
    )
    bad_oi = dict(
        payload,
        contracts=[{"expiry": "2027-01-15", "strike": 580.0, "right": "call", "oi": -1}],
    )
    assert (
        client.post("/api/options/chain-snapshot", json=bad_oi, headers=headers).status_code == 422
    )

    # Valid ingest -> 200 and invalidates memo cache immediately.
    r_post = client.post("/api/options/chain-snapshot", json=payload, headers=headers)
    assert r_post.status_code == 200
    post_body = r_post.json()
    assert post_body["symbol"] == "SPY"
    assert post_body["contract_count"] == 3
    assert post_body["expiries_count"] == 2
    assert post_body["call_wall"] == 600.0
    assert post_body["put_wall"] == 550.0
    assert post_body["basis"] == "eod_oi_dealer_long_call_short_put"

    r_pop = client.get("/api/options/summary?symbol=SPY")
    assert r_pop.status_code == 200
    body_pop = r_pop.json()
    assert body_pop["chain_available"] is True
    assert body_pop["chain_source"] == "public_eod_chain"
    assert body_pop["call_wall"] == 600.0
    assert body_pop["put_wall"] == 550.0
    assert body_pop["oi_pcr"] == round(20000 / 35000, 4)
    assert len(body_pop["per_expiry"]) == 2
    etag = r_pop.headers["etag"]
    r_304 = client.get("/api/options/summary?symbol=SPY", headers={"If-None-Match": etag})
    assert r_304.status_code == 304

    # Invalid query symbol -> 422.
    assert client.get("/api/options/summary?symbol=bad!sym").status_code == 422
