"""v11.0 Portfolio / Watchlist / Radar / Freshness / Quick-Fact / Sidecar Backend Contract Tests.

Covers all 6 deliverables with 100% synthetic data (zero real user paths, tokens, or holdings):
1. Strict core-pool scoping (`portfolio`/`plan` only on `/radar`, ZERO legacy `watch` dump,
   `core_pool_empty` & `legacy_watch_count` metadata, `allow_watch_fallback=False` default).
2. `GET /api/screens/watchlist` 4-bucket support (`portfolio`, `plan`, `watch`, `index`) without
   `KeyError`, plus `sidecar/tool_harness.py` `tb_list_triggers_and_watchlist` compatibility.
3. Full Stock + ETF support in `portfolio`/`plan` (`POST /api/watchlist`,
   `PUT /api/watchlist/sync`), real ETF metrics on `/api/screens/radar` and
   `/api/screens/instruments/snapshot`, plus typed 72h `macro_catalysts`.
4. `GROUP_LABELS["positioning"] == "期货持仓(CFTC)"` disambiguation in `freshness.py` &
   `sidecar/context_pack.py` (plus `page="portfolio"` support).
5. `GET /api/screens/quick-fact/{symbol}` latency (`<1s` cold, `<500ms` cached), accurate `kind`
   (`stock` / `etf` / `basket` / `index`), and contradiction-free `system_alerts` matching Radar.
6. Hardened `scripts/sync_private_bridge.py` (`--prune-watch`, safe guidance, ETF sync).
"""

from __future__ import annotations

import importlib.util
import json
import sys
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import db
from app.actions import watchlist as watchlist_act
from app.data import freshness, store
from app.deps import get_now
from app.domain.bars import Bar
from app.domain.edgar_facts import FinancialFact
from app.main import app as main_app
from app.screens import memo
from app.universe import BASKET_MEMBERS

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
else:
    pass

from sidecar import context_pack, tool_harness  # noqa: E402

NOW = datetime(2026, 12, 16, 21, 0, tzinfo=UTC)
AGENT_TOKEN = "agent-v11-test-token"
AGENT_HEADERS = {"X-TB-Agent-Token": AGENT_TOKEN}


def _load_bridge_module():
    path = REPO_ROOT / "scripts" / "sync_private_bridge.py"
    spec = importlib.util.spec_from_file_location("tb_v11_sync_bridge", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["tb_v11_sync_bridge"] = mod
    spec.loader.exec_module(mod)
    return mod


def _trading_days(count: int, end_day: date = date(2026, 12, 16)) -> list[str]:
    days: list[str] = []
    cur = end_day
    while len(days) < count:
        if cur.weekday() < 5:
            days.append(cur.isoformat())
        else:
            pass
        cur -= timedelta(days=1)
    days.reverse()
    return days


def _seed_bars(
    conn,
    symbol: str,
    days: list[str],
    closes: list[float],
    *,
    kind: str = "stock",
    name: str | None = None,
) -> None:
    store.upsert_instrument(conn, symbol, kind, name or symbol)
    bars = [
        Bar(d, c * 0.995, c * 1.008, c * 0.992, c, 2_000_000.0)
        for d, c in zip(days, closes, strict=True)
    ]
    store.upsert_bars(conn, symbol, bars, "yahoo", NOW.isoformat(timespec="seconds"))


def _seed_edgar_stock(
    conn,
    symbol: str,
    *,
    end_year: int = 2026,
    q_rev: float = 20e9,
    q_ni: float = 8e9,
    shares: float = 2e9,
    extra_concepts: int = 0,
) -> None:
    facts: list[FinancialFact] = []
    base_concepts = [
        ("us-gaap", "Revenues", q_rev, "USD"),
        ("us-gaap", "NetIncomeLoss", q_ni, "USD"),
        ("us-gaap", "EarningsPerShareDiluted", q_ni / shares, "USD/shares"),
        ("us-gaap", "StockholdersEquity", 60e9, "USD"),
        ("us-gaap", "WeightedAverageNumberOfDilutedSharesOutstanding", shares, "shares"),
        ("us-gaap", "CashAndCashEquivalentsAtCarryingValue", 25e9, "USD"),
        ("us-gaap", "LongTermDebt", 8e9, "USD"),
        ("us-gaap", "OperatingIncomeLoss", q_ni * 1.15, "USD"),
        ("us-gaap", "NetCashProvidedByUsedInOperatingActivities", q_ni * 1.1, "USD"),
        ("us-gaap", "PaymentsToAcquirePropertyPlantAndEquipment", 1.2e9, "USD"),
        ("us-gaap", "GrossProfit", q_rev * 0.72, "USD"),
        ("us-gaap", "DepreciationDepletionAndAmortization", 0.5e9, "USD"),
        ("us-gaap", "AccountsReceivableNetCurrent", 8e9, "USD"),
        ("us-gaap", "ShareBasedCompensation", 0.8e9, "USD"),
        ("dei", "EntityCommonStockSharesOutstanding", shares, "shares"),
    ]
    for k in range(extra_concepts):
        base_concepts.append(("us-gaap", f"NonCuratedExtraTag{k}", 1e6, "USD"))

    for yr in range(end_year - 6, end_year + 1):
        for q in range(1, 5):
            if yr == end_year and q == 4:
                continue
            else:
                pass
            start_d = f"{yr}-{(q - 1) * 3 + 1:02d}-01"
            end_d = f"{yr}-{q * 3:02d}-28"
            filed_m = q * 3 + 1
            filed_y = yr if filed_m <= 12 else yr + 1
            filed_m = filed_m if filed_m <= 12 else 1
            filed = f"{filed_y}-{filed_m:02d}-15"
            accn = f"0001-{yr}-Q{q}"
            for tax, conc, val, unit in base_concepts:
                is_instant = conc in (
                    "StockholdersEquity",
                    "CashAndCashEquivalentsAtCarryingValue",
                    "LongTermDebt",
                    "AccountsReceivableNetCurrent",
                    "EntityCommonStockSharesOutstanding",
                )
                facts.append(
                    FinancialFact(
                        symbol=symbol,
                        cik="0001045810",
                        taxonomy=tax,
                        concept=conc,
                        start_date="" if is_instant else start_d,
                        end_date=end_d,
                        value=val,
                        unit=unit,
                        form="10-Q",
                        accn=accn,
                        filed=filed,
                    )
                )
    store.upsert_financial_facts(conn, facts)
    store.upsert_edgar_submission(
        conn,
        symbol=symbol,
        cik="0001045810",
        entity_name=f"{symbol} Corp",
        sic="3674",
        sic_description="Semiconductors",
        latest_form="10-Q",
        latest_accn=f"0001-{end_year}-Q3",
        latest_filed=f"{end_year}-10-15",
        is_ifrs_20f=False,
        checked_at=NOW.isoformat(timespec="seconds"),
        facts_synced_accn=f"0001-{end_year}-Q3",
        facts_synced_at=NOW.isoformat(timespec="seconds"),
    )


@pytest.fixture
def isolated_v11(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "v11.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    monkeypatch.setenv("TB_AGENT_TOKEN", AGENT_TOKEN)
    monkeypatch.delenv("TB_HUMAN_TOKEN", raising=False)
    monkeypatch.delenv("TB_WRITE_TOKEN", raising=False)
    memo.clear()
    main_app.dependency_overrides[get_now] = lambda: NOW
    with TestClient(main_app) as client:
        yield client, db_file
    main_app.dependency_overrides.clear()
    memo.clear()


# ---------------------------------------------------------------------------
# 1. Zero Legacy `watch` Pollution on `/radar` & Strict `watchlist_stocks`
# ---------------------------------------------------------------------------


def test_v11_radar_eliminates_legacy_watch_pollution_and_exposes_metadata(
    isolated_v11: tuple[TestClient, Path],
) -> None:
    client, db_file = isolated_v11
    days = _trading_days(260)
    stamp = NOW.isoformat(timespec="seconds")

    conn = db.connect(db_file)
    try:
        watchlist_act.ensure_fixed(conn, NOW)
        _seed_bars(conn, "SPY", days, [500.0 + i * 0.2 for i in range(len(days))], kind="etf")
        _seed_bars(conn, "SPX", days, [5000.0 + i * 2.0 for i in range(len(days))], kind="index")
        _seed_bars(conn, "VIX", days, [15.5] * len(days), kind="index")
        _seed_bars(conn, "US10Y", days, [4.25] * len(days), kind="rate")
        # Seed 65 legacy `watch` stocks and ZERO `portfolio` / `plan` rows.
        for idx in range(65):
            sym = f"LEG{idx:02d}"
            store.upsert_instrument(conn, sym, "stock", f"Legacy {idx}")
            store.insert_watchlist(conn, sym, "watch", False, stamp)
        # Seed 72h macro catalyst (importance=3) and low-importance noise (importance=1).
        store.upsert_news_briefs(
            conn,
            [
                {
                    "dedup_hash": "1" * 64,
                    "scope": "macro",
                    "symbol": None,
                    "pillar": "rates",
                    "catalyst_type": "policy",
                    "sentiment": -1,
                    "importance": 3,
                    "title": "FOMC 维持利率不变并重申数据依赖",
                    "summary": "点阵图维持年内一次降息中枢。",
                    "tags_json": json.dumps(["fomc", "rates"]),
                    "source_name": "Newswire",
                    "source_url": "https://example.org/fomc",
                    "published_at": "2026-12-15T19:00:00Z",
                    "ingested_at": stamp,
                    "expires_at": "2027-03-15T19:00:00Z",
                },
                {
                    "dedup_hash": "2" * 64,
                    "scope": "macro",
                    "symbol": None,
                    "pillar": "cross",
                    "catalyst_type": "macro",
                    "sentiment": 0,
                    "importance": 1,
                    "title": "低重要性宏观杂音",
                    "summary": "不应进入 macro_catalysts。",
                    "tags_json": json.dumps(["noise"]),
                    "source_name": "Newswire",
                    "source_url": None,
                    "published_at": "2026-12-15T20:00:00Z",
                    "ingested_at": stamp,
                    "expires_at": "2027-03-15T20:00:00Z",
                },
            ],
        )
        store.bump_generation(conn)
        conn.commit()

        # Default `watchlist_stocks` MUST NOT silently fall back to `'watch'`.
        assert store.watchlist_stocks(conn) == []
        assert len(store.watchlist_stocks(conn, allow_watch_fallback=True)) == 65
        assert len(store.watchlist_stocks(conn, lists=("watch",))) == 65
        assert store.watchlist_core_instruments(conn) == []
        assert store.count_watchlist_bucket(conn, "watch") == 65
    finally:
        conn.close()

    r_rad = client.get("/api/screens/radar")
    assert r_rad.status_code == 200, r_rad.text
    rad = r_rad.json()
    assert rad["watchlist_overview"] == []
    assert rad["watchlist_alerts"] == []
    assert rad["core_pool_empty"] is True
    assert rad["legacy_watch_count"] == 65
    ext_cats = [c for c in rad["macro_catalysts"] if c["source_name"] != "Macro Calendar"]
    cal_cats = [c for c in rad["macro_catalysts"] if c["source_name"] == "Macro Calendar"]
    assert len(ext_cats) == 1
    assert rad["macro_catalysts"][0]["title"] == "FOMC 维持利率不变并重申数据依赖"
    assert len(cal_cats) >= 2 and all(c["id"] < 0 for c in cal_cats)


# ---------------------------------------------------------------------------
# 2 & 3. 4-Bucket Watchlist (Zero KeyError), ETF Portfolio/Plan, & Snapshot API
# ---------------------------------------------------------------------------


def test_v11_watchlist_4_buckets_etf_support_radar_and_snapshot(
    isolated_v11: tuple[TestClient, Path],
) -> None:
    client, db_file = isolated_v11
    days = _trading_days(260)
    stamp = NOW.isoformat(timespec="seconds")

    conn = db.connect(db_file)
    try:
        watchlist_act.ensure_fixed(conn, NOW)
        _seed_bars(
            conn,
            "SPY",
            days,
            [500.0 + i * 0.3 for i in range(len(days))],
            kind="etf",
            name="标普500 ETF",
        )
        _seed_bars(
            conn,
            "QQQ",
            days,
            [420.0 + i * 0.25 for i in range(len(days))],
            kind="etf",
            name="纳指100 ETF",
        )
        _seed_bars(
            conn,
            "SMH",
            days,
            [210.0 + i * 0.2 for i in range(len(days))],
            kind="etf",
            name="半导体 ETF",
        )
        _seed_bars(
            conn,
            "GLD",
            days,
            [220.0 + i * 0.15 for i in range(len(days))],
            kind="etf",
            name="黄金 ETF",
        )
        _seed_bars(
            conn,
            "TLT",
            days,
            [95.0 - i * 0.02 for i in range(len(days))],
            kind="etf",
            name="20年美债 ETF",
        )
        _seed_bars(
            conn,
            "NVDA",
            days,
            [110.0 + i * 0.1 for i in range(len(days))],
            kind="stock",
            name="NVIDIA Corp",
        )
        _seed_bars(conn, "SPX", days, [5000.0 + i * 2.0 for i in range(len(days))], kind="index")
        _seed_bars(conn, "VIX", days, [16.0] * len(days), kind="index")
        _seed_bars(conn, "US10Y", days, [4.25] * len(days), kind="rate")
        store.upsert_instrument(conn, "STALE_WATCH", "stock", "Legacy Watch Stock")
        store.insert_watchlist(conn, "STALE_WATCH", "watch", False, stamp)
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()

    # Adding ETFs into `portfolio` and `plan` succeeds (201); non-investable indexes still 409.
    r_add_spy = client.post(
        "/api/watchlist",
        headers=AGENT_HEADERS,
        json={"symbol": "SPY", "kind": "etf", "list": "portfolio"},
    )
    assert r_add_spy.status_code == 201, r_add_spy.text
    r_add_smh = client.post(
        "/api/watchlist",
        headers=AGENT_HEADERS,
        json={"symbol": "SMH", "list": "plan"},
    )
    assert r_add_smh.status_code == 201, r_add_smh.text
    assert (
        client.post(
            "/api/watchlist",
            headers=AGENT_HEADERS,
            json={"symbol": "SPX", "list": "portfolio"},
        ).status_code
        == 409
    )
    assert (
        client.post(
            "/api/watchlist",
            headers=AGENT_HEADERS,
            json={"symbol": "VIX9D", "list": "plan"},
        ).status_code
        == 409
    )

    # Sync stocks + ETFs (`portfolio` + `plan`), keeping `STALE_WATCH` first to test 4 buckets.
    r_sync = client.put(
        "/api/watchlist/sync",
        headers=AGENT_HEADERS,
        json={"portfolio": ["NVDA", "SPY", "GLD"], "plan": ["QQQ", "TLT"], "prune": False},
    )
    assert r_sync.status_code == 200, r_sync.text

    # Add an active trigger on ETF SPY that fires (`price >= 500`).
    r_trig = client.post(
        "/api/watchlist/triggers",
        headers=AGENT_HEADERS,
        json={"symbol": "SPY", "metric": "price", "op": "ge", "value": 500.0, "note": "趋势复核位"},
    )
    assert r_trig.status_code == 201, r_trig.text

    # GET /api/screens/watchlist returns all 4 buckets with proper Chinese titles (ZERO KeyError!).
    r_wl = client.get("/api/screens/watchlist")
    assert r_wl.status_code == 200, r_wl.text
    wl_body = r_wl.json()
    assert [(lst["key"], lst["title"]) for lst in wl_body["lists"]] == [
        ("portfolio", "持仓 Portfolio"),
        ("plan", "待买计划 Plan"),
        ("watch", "旧观察池 Watch"),
        ("index", "基准指数 Index"),
    ]
    by_bucket = {lst["key"]: lst["rows"] for lst in wl_body["lists"]}
    assert {r["symbol"] for r in by_bucket["portfolio"]} == {"NVDA", "SPY", "GLD"}
    assert {r["symbol"] for r in by_bucket["plan"]} == {"SMH", "QQQ", "TLT"}
    assert [r["symbol"] for r in by_bucket["watch"]] == ["STALE_WATCH"]
    assert all(r["editable"] is True for r in by_bucket["portfolio"])
    assert all(r["editable"] is True for r in by_bucket["plan"])
    assert all(r["editable"] is False for r in by_bucket["index"])

    # Verify sidecar `tb_list_triggers_and_watchlist` works end-to-end against `/screens/watchlist`.
    class _DirectClient:
        def request_json(self, method: str, path: str, *, ring: int = 0, body: Any = None) -> Any:
            assert method == "GET" and ring == 0
            resp = client.get(path)
            assert resp.status_code == 200, resp.text
            return resp.json()

    th_data, th_summary, _card = tool_harness._execute_ring0_tool(
        "tb_list_triggers_and_watchlist",
        {"symbol": "SPY"},
        client=_DirectClient(),  # type: ignore[arg-type]
        inbox_reader=None,
        citation="[tb_data_hash:0123456789ab]",
    )
    assert "已读取 1 条触发器" in th_summary
    assert len(th_data["watchlist"]["lists"]) == 4

    # Radar emits BOTH stocks & ETFs in `portfolio`/`plan` with real metrics, ZERO `watch`!
    r_rad = client.get("/api/screens/radar")
    assert r_rad.status_code == 200, r_rad.text
    rad = r_rad.json()
    assert rad["core_pool_empty"] is False
    assert rad["legacy_watch_count"] == 1
    ov_by_sym = {row["symbol"]: row for row in rad["watchlist_overview"]}
    assert "STALE_WATCH" not in ov_by_sym
    assert set(ov_by_sym.keys()) == {"NVDA", "SPY", "GLD", "SMH", "QQQ", "TLT"}
    for etf_sym in ("SPY", "GLD", "SMH", "QQQ", "TLT"):
        item = ov_by_sym[etf_sym]
        assert item["kind"] == "etf"
        assert item["close"] is not None and item["close"] == item["price"]
        assert item["ret_1d_pct"] is not None
        assert item["ret_1m_pct"] is not None
        assert item["ma200_dist_pct"] is not None and item["ma200_dist_pct"] == item["ma200_pct"]
        assert item["dd_52w_pct"] is not None
        assert item["name"]
    assert ov_by_sym["NVDA"]["kind"] == "stock"
    assert ov_by_sym["SPY"]["fired_trigger_count"] == 1
    assert any(a["symbol"] == "SPY" and a["kind"] == "trigger_hit" for a in rad["watchlist_alerts"])

    # `prune_watch=True` removes ONLY legacy `watch` rows while preserving `portfolio`/`plan`!
    r_pw = client.put(
        "/api/watchlist/sync",
        headers=AGENT_HEADERS,
        json={"portfolio": ["NVDA", "SPY"], "plan": ["QQQ"], "prune": False, "prune_watch": True},
    )
    assert r_pw.status_code == 200, r_pw.text
    assert r_pw.json()["pruned"] == ["STALE_WATCH"]
    r_wl2 = client.get("/api/screens/watchlist").json()
    by_b2 = {lst["key"]: [r["symbol"] for r in lst["rows"]] for lst in r_wl2["lists"]}
    assert by_b2["watch"] == []
    assert "GLD" in by_b2["portfolio"]  # preserved because `prune=False`
    assert "SMH" in by_b2["plan"]  # preserved because `prune=False`

    # `/api/screens/instruments/snapshot` enriches arbitrary holdings_overlay ETFs & stocks.
    r_snap = client.get(
        "/api/screens/instruments/snapshot",
        params={"symbols": "SPY,QQQ,SMH,GLD,TLT,NVDA"},
    )
    assert r_snap.status_code == 200, r_snap.text
    snap = r_snap.json()
    assert snap["schema_version"] == "tb.instruments_snapshot/1"
    snap_map = {it["symbol"]: it for it in snap["items"]}
    assert set(snap_map.keys()) == {"SPY", "QQQ", "SMH", "GLD", "TLT", "NVDA"}
    for etf_sym in ("SPY", "QQQ", "SMH", "GLD", "TLT"):
        assert snap_map[etf_sym]["kind"] == "etf"
        assert snap_map[etf_sym]["close"] is not None
        assert snap_map[etf_sym]["ret_1d_pct"] is not None
        assert snap_map[etf_sym]["ret_1m_pct"] is not None
        assert snap_map[etf_sym]["ma200_dist_pct"] is not None
        assert snap_map[etf_sym]["dd_52w_pct"] is not None
    r_bad_snap = client.get("/api/screens/instruments/snapshot", params={"symbols": "bad!sym"})
    assert r_bad_snap.status_code == 422


# ---------------------------------------------------------------------------
# 4. `"期货持仓(CFTC)"` Freshness Label Disambiguation
# ---------------------------------------------------------------------------


def test_v11_freshness_positioning_label_and_sidecar_disambiguation(
    isolated_v11: tuple[TestClient, Path],
) -> None:
    client, _db_file = isolated_v11
    assert freshness.GROUP_LABELS["positioning"] == "期货持仓(CFTC)"

    r_status = client.get("/api/status")
    assert r_status.status_code == 200, r_status.text
    groups = {g["key"]: g for g in r_status.json()["freshness"]["groups"]}
    assert groups["positioning"]["label"] == "期货持仓(CFTC)"
    assert groups["positioning"]["label"] != "持仓"

    # Sidecar normalizes stale/mocked `"持仓"` positioning label & supports `page="portfolio"`.
    normalized = context_pack._normalize_status_freshness_labels(
        {
            "freshness": {
                "groups": [
                    {"key": "bars", "label": "日线", "fresh": 10, "total": 10},
                    {"key": "positioning", "label": "持仓", "fresh": 19, "total": 19},
                ]
            }
        }
    )
    pos_grp = next(g for g in normalized["freshness"]["groups"] if g["key"] == "positioning")
    assert pos_grp["label"] == "期货持仓(CFTC)"
    assert "portfolio" in context_pack.VALID_PAGES
    assert "期货持仓(CFTC)" in context_pack.ANTI_INJECTION_SYSTEM_PROMPT


# ---------------------------------------------------------------------------
# 5. Quick-Fact Latency (<1s cold, <500ms cached), Accurate `kind`, & `system_alerts`
# ---------------------------------------------------------------------------


def test_v11_quick_fact_latency_kind_and_contradiction_free_system_alerts(
    isolated_v11: tuple[TestClient, Path],
) -> None:
    client, db_file = isolated_v11
    days = _trading_days(1400)
    stamp = NOW.isoformat(timespec="seconds")

    conn = db.connect(db_file)
    try:
        watchlist_act.ensure_fixed(conn, NOW)
        _seed_bars(conn, "SPY", days, [450.0 + i * 0.08 for i in range(len(days))], kind="etf")
        _seed_bars(conn, "SPX", days, [4500.0 + i * 0.8 for i in range(len(days))], kind="index")
        _seed_bars(conn, "US10Y", days, [4.25] * len(days), kind="rate")
        # Seed NVDA with high prices for 5Y then sharp drop at end -> 5Y P/E percentile < P20!
        nvda_closes = [220.0 + (i % 20) * 1.5 for i in range(len(days) - 5)] + [
            95.0,
            92.0,
            90.0,
            88.0,
            85.0,
        ]
        _seed_bars(conn, "NVDA", days, nvda_closes, kind="stock", name="NVIDIA Corp")
        _seed_edgar_stock(conn, "NVDA", extra_concepts=60)
        store.insert_watchlist(conn, "NVDA", "portfolio", False, stamp)

        # Seed semiconductor peers (deliberately omit AVGO bars to test `recent_bars` ref_sym fix!)
        for peer_sym, base_px in (("AMD", 150.0), ("TXN", 185.0), ("QCOM", 170.0), ("AMAT", 190.0)):
            _seed_bars(
                conn,
                peer_sym,
                days,
                [base_px + i * 0.02 for i in range(len(days))],
                kind="stock",
                name=f"{peer_sym} Inc.",
            )
            _seed_edgar_stock(conn, peer_sym, q_rev=10e9, q_ni=3e9)

        # Seed 1500 earnings rows + NVDA upcoming earnings in 3 days.
        conn.executemany(
            "INSERT OR IGNORE INTO earnings_calendar (symbol, report_date, fetched_at) "
            "VALUES (?, ?, ?)",
            [
                (f"SYM{i % 300}", f"2026-{(i % 12) + 1:02d}-{(i % 28) + 1:02d}", stamp)
                for i in range(1500)
            ]
            + [("NVDA", "2026-12-19", stamp)],
        )

        # Seed 72h ticker catalyst for NVDA.
        store.upsert_news_briefs(
            conn,
            [
                {
                    "dedup_hash": "3" * 64,
                    "scope": "ticker",
                    "symbol": "NVDA",
                    "pillar": None,
                    "catalyst_type": "guidance",
                    "sentiment": 1,
                    "importance": 3,
                    "title": "NVDA 数据中心订单能见度延伸",
                    "summary": "云端资本开支指引维持高位。",
                    "tags_json": json.dumps(["ai"]),
                    "source_name": "Newswire",
                    "source_url": "https://example.org/nvda",
                    "published_at": "2026-12-16T10:00:00Z",
                    "ingested_at": stamp,
                    "expires_at": "2027-03-16T10:00:00Z",
                }
            ],
        )

        # Seed one basket symbol to verify `kind == "basket"`.
        sample_basket = next(iter(BASKET_MEMBERS))
        _seed_bars(conn, sample_basket, days[-260:], [100.0] * 260, kind="index")
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()

    # Cold hit must complete well under 1.0s!
    memo.clear()
    t0 = time.perf_counter()
    r_cold = client.get("/api/screens/quick-fact/NVDA")
    cold_sec = time.perf_counter() - t0
    assert r_cold.status_code == 200, r_cold.text
    assert cold_sec < 1.0, f"Cold quick-fact(NVDA) took {cold_sec:.3f}s (>=1.0s)"

    # Warm cached hit must complete well under 0.5s!
    t1 = time.perf_counter()
    r_warm = client.get("/api/screens/quick-fact/NVDA")
    warm_sec = time.perf_counter() - t1
    assert r_warm.status_code == 200, r_warm.text
    assert warm_sec < 0.5, f"Cached quick-fact(NVDA) took {warm_sec:.3f}s (>=0.5s)"

    qf = r_cold.json()
    assert qf["kind"] == "stock"
    assert qf["list_bucket"] == "portfolio"
    alert_kinds = {a["kind"] for a in qf["system_alerts"]}
    assert "valuation_extreme_low" in alert_kinds
    assert "earnings_soon" in alert_kinds
    assert "ticker_catalyst" in alert_kinds

    # Exact parity with `/api/screens/radar` watchlist_alerts for NVDA (zero contradiction!).
    r_rad = client.get("/api/screens/radar")
    assert r_rad.status_code == 200, r_rad.text
    rad_nvda_kinds = {a["kind"] for a in r_rad.json()["watchlist_alerts"] if a["symbol"] == "NVDA"}
    assert rad_nvda_kinds == alert_kinds

    # Accurate `kind` for ETF, index, and basket!
    assert client.get("/api/screens/quick-fact/SPY").json()["kind"] == "etf"
    assert client.get("/api/screens/quick-fact/SPX").json()["kind"] == "index"
    assert client.get(f"/api/screens/quick-fact/{sample_basket}").json()["kind"] == "basket"


# ---------------------------------------------------------------------------
# 6. Hardened `scripts/sync_private_bridge.py` (`--prune-watch` & ETF Sync)
# ---------------------------------------------------------------------------


def test_v11_sync_private_bridge_prune_watch_guidance_and_etf_sync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bridge = _load_bridge_module()
    monkeypatch.setenv("TB_AGENT_TOKEN", AGENT_TOKEN)

    tv_port = tmp_path / "portfolio.txt"
    tv_port.write_text(
        "###CORE\nAMEX:SPY,NYSEARCA:GLD,NASDAQ:NVDA,BATS:VOO\n###DROP\nCBOE:VIX,HKEX:0700\n",
        encoding="utf-8",
    )
    tv_plan = tmp_path / "plan.csv"
    tv_plan.write_text(
        "Symbol,Note\n"
        "NASDAQ:QQQ,Nasdaq ETF\n"
        "NASDAQ:SMH,Semis ETF\n"
        "NASDAQ:TLT,Bonds ETF\n"
        "NASDAQ:NVDA,Overlap\n",
        encoding="utf-8",
    )

    sent_payloads: list[dict[str, Any]] = []

    class _FakeResp:
        status = 200

        def __init__(self, body: dict[str, Any]) -> None:
            self._raw = json.dumps(body).encode("utf-8")

        def read(self) -> bytes:
            return self._raw

        def __enter__(self) -> _FakeResp:
            return self

        def __exit__(self, *args: object) -> None:
            return None

    def _opener(req: Any, timeout: float = 20.0) -> _FakeResp:
        sent_payloads.append(json.loads(req.data.decode("utf-8")))
        return _FakeResp({"ok": True, "pruned": ["LEGACY1", "LEGACY2"]})

    parser = bridge.build_parser()

    # Without --prune / --prune-watch: emits safe guidance recommending --prune-watch.
    args_default = parser.parse_args(
        ["--tv-portfolio", str(tv_port), "--tv-plan", str(tv_plan), "--dry-run"]
    )
    rep_default = bridge.run_bridge(args_default, now_iso="2026-12-16T12:00:00Z")
    wl_def = rep_default["lanes"]["watchlist_sync"]
    assert wl_def["portfolio_count"] == 4
    assert wl_def["plan_count"] == 3  # NVDA deduplicated via portfolio > plan
    assert wl_def["prune"] is False
    assert wl_def["prune_watch"] is False
    assert wl_def["guidance"] is not None and "--prune-watch" in wl_def["guidance"]

    # With --prune-watch: sends `prune_watch: True`, ETFs intact, clears guidance!
    args_pw = parser.parse_args(
        ["--tv-portfolio", str(tv_port), "--tv-plan", str(tv_plan), "--prune-watch"]
    )
    rep_pw = bridge.run_bridge(args_pw, opener=_opener, now_iso="2026-12-16T12:00:00Z")
    wl_pw = rep_pw["lanes"]["watchlist_sync"]
    assert wl_pw["prune"] is False
    assert wl_pw["prune_watch"] is True
    assert wl_pw["pruned_count"] == 2
    assert wl_pw["guidance"] is None
    assert sent_payloads == [
        {
            "plan": ["QQQ", "SMH", "TLT"],
            "portfolio": ["SPY", "GLD", "NVDA", "VOO"],
            "prune": False,
            "prune_watch": True,
        }
    ]
