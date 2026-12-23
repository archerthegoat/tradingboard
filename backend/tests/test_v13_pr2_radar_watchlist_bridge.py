"""v13 PR 2 unit & integration tests:
1. Pure zero-I/O US Macro Calendar (`app.domain.macro_calendar`) + `/api/screens/radar` merge/dedup
2. Unified TradingView SSOT parser (`app.domain.tv_parser`) & `tb watchlist sync-tv` CLI hardening
3. `PUT /api/watchlist/sync` `prune_buckets` partial-sync safety + `watchlist_synced_at` freshness
4. Hardened `scripts/sync_private_bridge.py` (chunking <=50, `source_url <= 500`, hash parity,
   HTTP 422 quarantine, partial `--prune` `prune_buckets`, post-add refresh) & ops templates
"""

from __future__ import annotations

import ast
import importlib.util
import io
import json
import re
import urllib.error
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import cli as tb_cli
from app import db
from app.actions import watchlist as watchlist_act
from app.cli import watchlist as wl_cli
from app.data import store
from app.deps import get_now
from app.domain import macro_calendar as mcal
from app.domain import tv_parser
from app.main import app as main_app
from app.screens import memo
from app.screens import news as news_screen
from app.screens import radar as radar_screen

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_bridge_module() -> Any:
    path = REPO_ROOT / "scripts" / "sync_private_bridge.py"
    spec = importlib.util.spec_from_file_location("tb_v13_pr2_sync_private_bridge", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _FakeHTTPResponse:
    def __init__(self, payload: Any, status: int = 200) -> None:
        self.status = status
        if isinstance(payload, (bytes, bytearray)):
            self._raw = bytes(payload)
        else:
            self._raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self) -> _FakeHTTPResponse:
        return self

    def __exit__(self, *args: object) -> None:
        return None


def _make_http_error(url: str, code: int, body: dict[str, Any]) -> urllib.error.HTTPError:
    raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
    return urllib.error.HTTPError(
        url=url,
        code=code,
        msg=f"HTTP {code}",
        hdrs=None,  # type: ignore[arg-type]
        fp=io.BytesIO(raw),
    )


@pytest.fixture
def isolated_pr2(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, Path]:
    db_file = tmp_path / "pr2.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    monkeypatch.setenv("TB_AGENT_TOKEN", "agent-pr2-secret")
    monkeypatch.delenv("TB_HUMAN_TOKEN", raising=False)
    monkeypatch.delenv("TB_WRITE_TOKEN", raising=False)
    memo.clear()
    conn = db.connect(db_file)
    try:
        watchlist_act.ensure_fixed(conn, datetime(2026, 6, 8, 12, 0, tzinfo=UTC))
    finally:
        conn.close()
    with TestClient(main_app) as client:
        yield client, db_file
    main_app.dependency_overrides.clear()
    memo.clear()


# ---------------------------------------------------------------------------
# 1. Deterministic US Macro Calendar + Radar 72h Catalysts Merge & Dedup
# ---------------------------------------------------------------------------


def test_macro_calendar_zero_io_window_upcoming_fallback_and_dst() -> None:
    cal_path = REPO_ROOT / "backend" / "app" / "domain" / "macro_calendar.py"
    tree = ast.parse(cal_path.read_text(encoding="utf-8"))
    forbidden_imports = {"urllib", "httpx", "requests", "sqlite3", "socket", "os", "pathlib"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] not in forbidden_imports
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            assert node.module.split(".")[0] not in forbidden_imports
        else:
            pass

    # EST winter check: 2026-01-13 CPI 08:30 ET == 13:30 UTC (UTC-5).
    now_est = datetime(2026, 1, 11, 12, 0, tzinfo=UTC)
    ev_est = mcal.upcoming_macro_calendar_events(now_est, window_hours=72, min_upcoming=2)
    assert len(ev_est) >= 2
    assert ev_est[0]["id"] == -10001
    assert ev_est[1]["id"] == -10002
    assert ev_est[0]["event_code"] == "CPI"
    assert ev_est[0]["published_at"] == "2026-01-13T13:30:00Z"
    assert ev_est[0]["expires_at"] == "2026-01-14T13:30:00Z"
    assert ev_est[0]["window_tag"] == "within_72h"
    assert "T+2日" in ev_est[0]["summary"]
    assert "美东 08:30（UTC 13:30）" in ev_est[0]["summary"]
    # Second event padded strictly after 72h window as "upcoming".
    assert ev_est[1]["window_tag"] == "upcoming"

    # EDT summer check: 2026-06-10 CPI 08:30 ET == 12:30 UTC (UTC-4).
    now_edt = datetime(2026, 6, 8, 12, 0, tzinfo=UTC)
    ev_edt = mcal.upcoming_macro_calendar_events(now_edt, window_hours=72, min_upcoming=2)
    assert ev_edt[0]["event_code"] == "CPI"
    assert ev_edt[0]["published_at"] == "2026-06-10T12:30:00Z"
    assert ev_edt[0]["window_tag"] == "within_72h"
    assert "美东 08:30（UTC 12:30）" in ev_edt[0]["summary"]

    # FOMC EST (19:00Z) vs FOMC EDT (18:00Z).
    fomc_est = mcal.upcoming_macro_calendar_events(
        datetime(2026, 1, 28, 12, 0, tzinfo=UTC), window_hours=24, min_upcoming=1
    )
    assert fomc_est[0]["event_code"] == "FOMC"
    assert fomc_est[0]["published_at"] == "2026-01-28T19:00:00Z"
    assert fomc_est[0]["pillar"] == "rates"
    assert "今日" in fomc_est[0]["summary"]
    assert "美东 14:00（UTC 19:00）决议" in fomc_est[0]["summary"]

    fomc_edt = mcal.upcoming_macro_calendar_events(
        datetime(2026, 6, 16, 15, 0, tzinfo=UTC), window_hours=48, min_upcoming=1
    )
    assert fomc_edt[0]["event_code"] == "FOMC"
    assert fomc_edt[0]["published_at"] == "2026-06-17T18:00:00Z"
    assert "明日" in fomc_edt[0]["summary"]
    assert "美东 14:00（UTC 18:00）决议" in fomc_edt[0]["summary"]

    # Past-12h inclusion: event released 3 hours ago is still in window!
    just_released = mcal.upcoming_macro_calendar_events(
        datetime(2026, 6, 10, 15, 30, tzinfo=UTC), window_hours=72, min_upcoming=2
    )
    assert just_released[0]["event_code"] == "CPI"
    assert just_released[0]["window_tag"] == "within_72h"
    assert "今日已公布" in just_released[0]["summary"]

    # Empty 72h window pads with >= min_upcoming future releases tagged "upcoming".
    quiet_now = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
    ev_quiet = mcal.upcoming_macro_calendar_events(quiet_now, window_hours=72, min_upcoming=2)
    assert len(ev_quiet) == 2
    assert all(e["window_tag"] == "upcoming" for e in ev_quiet)
    assert ev_quiet[0]["event_code"] == "PCE"
    assert ev_quiet[1]["event_code"] == "NFP"


def test_radar_merges_external_briefs_first_and_deduplicates_calendar(
    isolated_pr2: tuple[TestClient, Path],
) -> None:
    client, db_file = isolated_pr2
    # Fixed clock: 2026-06-09T12:00:00Z -> CPI is tomorrow (2026-06-10T12:30:00Z, within_72h),
    # next is FOMC (2026-06-17T18:00:00Z, upcoming).
    ref_now = datetime(2026, 6, 9, 12, 0, tzinfo=UTC)
    main_app.dependency_overrides[get_now] = lambda: ref_now

    conn = db.connect(db_file)
    try:
        stamp = ref_now.isoformat(timespec="seconds").replace("+00:00", "Z")
        store.upsert_news_briefs(
            conn,
            [
                {
                    "dedup_hash": "a" * 64,
                    "scope": "macro",
                    "symbol": None,
                    "pillar": "rates",
                    "catalyst_type": "macro",
                    "sentiment": -1,
                    "importance": 3,
                    "title": "市场预期明日美国 CPI 同比维持黏性",
                    "summary": "核心服务通胀分项仍是债市定价焦点。",
                    "tags_json": json.dumps(["cpi", "inflation"]),
                    "source_name": "GrokBot",
                    "source_url": "https://example.org/cpi-preview",
                    "published_at": "2026-06-10T08:00:00Z",
                    "ingested_at": stamp,
                    "expires_at": "2026-09-09T12:00:00Z",
                },
                {
                    "dedup_hash": "b" * 64,
                    "scope": "macro",
                    "symbol": None,
                    "pillar": "credit",
                    "catalyst_type": "macro",
                    "sentiment": 0,
                    "importance": 2,
                    "title": "高收益债一级市场发行回暖",
                    "summary": "企业债利差小幅收窄。",
                    "tags_json": json.dumps(["credit"]),
                    "source_name": "MacroWire",
                    "source_url": "https://example.org/hy",
                    "published_at": "2026-06-09T09:00:00Z",
                    "ingested_at": stamp,
                    "expires_at": "2026-09-09T12:00:00Z",
                },
            ],
        )
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()
    memo.clear()

    resp = client.get("/api/screens/radar")
    assert resp.status_code == 200, resp.text
    cats = resp.json()["macro_catalysts"]

    # External news briefs MUST come FIRST.
    assert cats[0]["source_name"] == "GrokBot"
    assert cats[1]["source_name"] == "MacroWire"

    # Calendar CPI on 2026-06-10 is deduplicated by the external CPI brief on 2026-06-10!
    cal_items = [c for c in cats if c["source_name"] == "Macro Calendar"]
    assert len(cal_items) >= 1
    assert all(
        not ("cpi" in c["tags"] and c["published_at"][:10] == "2026-06-10") for c in cal_items
    )

    # Next non-duplicate calendar item (FOMC on 2026-06-17) carries full NewsBriefItem fields.
    fomc_cal = cal_items[0]
    assert fomc_cal["id"] < 0
    assert fomc_cal["scope"] == "macro"
    assert fomc_cal["symbol"] is None
    assert fomc_cal["catalyst_type"] == "macro"
    assert fomc_cal["sentiment"] == 0
    assert fomc_cal["importance"] == 3
    assert fomc_cal["provenance"] == "fact"
    assert fomc_cal["source_name"] == "Macro Calendar"
    assert fomc_cal["source_url"] is None
    assert fomc_cal["tags"] == ["calendar", "fomc", "upcoming"]
    assert fomc_cal["published_at"] == "2026-06-17T18:00:00Z"
    assert fomc_cal["expires_at"] == "2026-06-18T18:00:00Z"


# ---------------------------------------------------------------------------
# 2. Unified TradingView SSOT Parser + `tb watchlist sync-tv` CLI Hardening
# ---------------------------------------------------------------------------


def test_tv_parser_ssot_bom_headers_csv_non_us_and_dedup() -> None:
    # Multi-column CSV with UTF-8 BOM, quoted comma description, non-US exchanges, & duplicates.
    csv_raw = (
        "\ufeffSymbol,Description,Price\n"
        '"NASDAQ:NVDA","NVIDIA Corp, Inc.",135.2\n'
        "NYSEARCA:SMH,Semiconductor ETF,240.0\n"
        "HKEX:0700,Tencent,400.0\n"
        "TSE:7203,Toyota,2500.0\n"
        "BINANCE:BTCUSDT,Bitcoin,90000\n"
        "CBOE:VIX,Volatility Index,15.2\n"
        "FRED:DGS10,10Y Yield,4.2\n"
        "NYSE:BRK.B,Berkshire Hathaway,460.0\n"
        "nvda,Duplicate Lowercase,135.2\n"
    )
    assert tv_parser.parse_tradingview_symbols(csv_raw) == ["NVDA", "SMH", "BRK.B"]

    # Single-column header & ### section lines.
    single_col = "\ufeffticker\n###CORE\nAMEX:SPY\nBATS:VOO\nCRYPTO:ETHUSD\nFX:EURUSD\nqqq\n"
    assert tv_parser.parse_tradingview_symbols(single_col) == ["SPY", "VOO", "QQQ"]

    # Inline comma-separated TradingView TXT with inline ### headers and invalid tokens.
    txt_raw = (
        "###SEMIS,NASDAQ:NVDA,NASDAQ:AVGO,HKEX:9988,LSE:AZN\n"
        "###FUTURES,CME:ES1!,NYMEX:CL1!,12345,BAD$SYM\n"
        "###ETFS\nNASDAQ:QQQ,NASDAQ:SMH,NASDAQ:NVDA\n"
    )
    assert tv_parser.parse_tradingview_symbols(txt_raw) == ["NVDA", "AVGO", "QQQ", "SMH"]

    # Reordered CSV column (`Note,Ticker`).
    reordered_csv = "Note,Ticker\nAI Leader,NASDAQ:NVDA\nHK Tech,HKEX:0700\nCloud,NASDAQ:MSFT\n"
    assert tv_parser.parse_tradingview_symbols(reordered_csv) == ["NVDA", "MSFT"]


def test_tb_watchlist_sync_tv_cli_non_us_and_prune_watch(
    isolated_pr2: tuple[TestClient, Path],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _client, db_file = isolated_pr2
    now_t1 = datetime(2026, 6, 10, 14, 0, tzinfo=UTC)
    stamp = now_t1.isoformat(timespec="seconds")

    conn = db.connect(db_file)
    try:
        for sym, bucket in (("OLDWATCH", "watch"), ("KEEPPLAN", "plan"), ("KEEPPORT", "portfolio")):
            store.upsert_instrument(conn, sym, "stock", sym)
            store.insert_watchlist(conn, sym, bucket, False, stamp)
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()

    # CSV with header + non-US tickers: MUST NOT crash (reuses SSOT tv_parser).
    port_csv = tmp_path / "portfolio.csv"
    port_csv.write_text(
        "\ufeffSymbol,Description\n"
        "NASDAQ:NVDA,Nvidia\n"
        "HKEX:0700,Tencent\n"
        "CBOE:VIX,VIX\n"
        "NASDAQ:SMH,Semis ETF\n",
        encoding="utf-8",
    )
    assert wl_cli.parse_tradingview_file(port_csv) == ["NVDA", "SMH"]

    # `--prune-watch` prunes ONLY legacy 'watch' rows, preserving KEEPPLAN & KEEPPORT & index!
    rc = tb_cli.main(
        [
            "watchlist",
            "sync-tv",
            "--db",
            str(db_file),
            "--portfolio",
            str(port_csv),
            "--prune-watch",
        ],
        now=now_t1,
    )
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["data"]["portfolio"] == ["NVDA", "SMH"]
    assert out["data"]["pruned"] == ["OLDWATCH"]

    ro = db.connect(db_file, readonly=True)
    try:
        assert store.watchlist_entry(ro, "OLDWATCH") is None
        assert store.watchlist_entry(ro, "KEEPPLAN") is not None
        assert store.watchlist_entry(ro, "KEEPPORT") is not None
        assert store.watchlist_entry(ro, "SPX") is not None
        assert store.get_meta(ro, "watchlist_synced_at") == stamp
    finally:
        ro.close()


# ---------------------------------------------------------------------------
# 3. `prune_buckets` Partial-Sync Safety & `watchlist_synced_at` Freshness
# ---------------------------------------------------------------------------


def test_watchlist_prune_buckets_and_idempotent_synced_at_freshness(
    isolated_pr2: tuple[TestClient, Path],
) -> None:
    client, db_file = isolated_pr2
    headers = {"X-TB-Agent-Token": "agent-pr2-secret"}

    t1 = datetime(2026, 6, 10, 10, 0, tzinfo=UTC)
    t2 = datetime(2026, 6, 10, 11, 30, tzinfo=UTC)
    t3 = datetime(2026, 6, 10, 15, 45, tzinfo=UTC)
    clock = {"now": t1}
    main_app.dependency_overrides[get_now] = lambda: clock["now"]

    # Seed legacy 'watch' row first.
    conn = db.connect(db_file)
    try:
        store.upsert_instrument(conn, "LEG1", "stock", "Legacy")
        store.insert_watchlist(conn, "LEG1", "watch", False, t1.isoformat(timespec="seconds"))
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()

    # Initial full sync at t1.
    r1 = client.put(
        "/api/watchlist/sync",
        headers=headers,
        json={"portfolio": ["NVDA", "SMH"], "plan": ["AVGO", "MSFT"], "prune": False},
    )
    assert r1.status_code == 200, r1.text
    assert set(r1.json()["added"]) == {"NVDA", "SMH", "AVGO", "MSFT"}

    # Partial sync at t2 with prune_buckets=["portfolio"]: removes SMH from portfolio,
    # NEVER wipes plan (AVGO, MSFT), legacy watch (LEG1), or index (SPX)!
    clock["now"] = t2
    r2 = client.put(
        "/api/watchlist/sync",
        headers=headers,
        json={
            "portfolio": ["NVDA"],
            "plan": [],
            "prune": True,
            "prune_buckets": ["portfolio"],
        },
    )
    assert r2.status_code == 200, r2.text
    assert r2.json()["pruned"] == ["SMH"]

    ro = db.connect(db_file, readonly=True)
    try:
        assert store.watchlist_entry(ro, "SMH") is None
        assert store.watchlist_entry(ro, "NVDA")["list"] == "portfolio"  # type: ignore[index]
        assert store.watchlist_entry(ro, "AVGO")["list"] == "plan"  # type: ignore[index]
        assert store.watchlist_entry(ro, "MSFT")["list"] == "plan"  # type: ignore[index]
        assert store.watchlist_entry(ro, "LEG1")["list"] == "watch"  # type: ignore[index]
        assert store.watchlist_entry(ro, "SPX")["list"] == "index"  # type: ignore[index]
    finally:
        ro.close()

    # Idempotent sync at t3 (0 added, 0 moved, 0 pruned) MUST STILL advance `watchlist_synced_at`
    # and appear in `/api/screens/radar` `feed_freshness.watchlist_updated_at`!
    clock["now"] = t3
    r3 = client.put(
        "/api/watchlist/sync",
        headers=headers,
        json={"portfolio": ["NVDA"], "plan": ["AVGO", "MSFT"], "prune": False},
    )
    assert r3.status_code == 200, r3.text
    body3 = r3.json()
    assert body3["added"] == [] and body3["moved"] == [] and body3["pruned"] == []

    r_rad = client.get("/api/screens/radar")
    assert r_rad.status_code == 200, r_rad.text
    ff = r_rad.json()["feed_freshness"]
    assert ff["watchlist_updated_at"] == t3.isoformat(timespec="seconds")

    # Sanity check direct helper read as well.
    ro2 = db.connect(db_file, readonly=True)
    try:
        ff_direct = radar_screen._build_feed_freshness(
            ro2,
            since_72h_iso=(t3 - timedelta(hours=72)).isoformat(timespec="seconds"),
        )
        assert ff_direct.watchlist_updated_at == t3.isoformat(timespec="seconds")
    finally:
        ro2.close()


# ---------------------------------------------------------------------------
# 4. Hardened `scripts/sync_private_bridge.py` + Templates & `refresh-job.sh`
# ---------------------------------------------------------------------------


def test_sync_private_bridge_contract_fixes_chunking_url_hash_422_prune_and_refresh(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bridge = _load_bridge_module()
    monkeypatch.setenv("TB_AGENT_TOKEN", "agent-pr2-bridge")

    # (a) Parser parity with backend SSOT tv_parser.
    tv_sample = (
        "\ufeffSymbol,Description\n"
        '"NASDAQ:NVDA","Nvidia, Inc."\n'
        "HKEX:0700,Tencent\n"
        "NYSEARCA:QQQ,Nasdaq ETF\n"
        "CBOE:VIX,Volatility\n"
    )
    assert bridge.parse_tradingview_symbols(tv_sample) == tv_parser.parse_tradingview_symbols(
        tv_sample
    )

    # (b) `source_url <= 500` & `dedup_hash` parity with `news.compute_brief_dedup_hash`.
    long_url = "https://example.org/news/" + ("a" * 600)
    norm_macro = bridge.normalize_news_brief(
        {
            "scope": "macro",
            "pillar": "rates",
            "catalyst_type": "policy",
            "sentiment": -1,
            "importance": 3,
            "title": "FOMC Minutes Show Sticky Inflation",
            "summary": "Rates repriced modestly higher.",
            "source_name": "GrokBot",
            "source_url": long_url,
            "published_at": "2026-06-10T18:00:00Z",
        },
        fallback_ts="2026-06-10T18:00:00Z",
    )
    assert norm_macro is not None
    assert norm_macro["source_url"] is not None
    assert len(norm_macro["source_url"]) == news_screen.MAX_SOURCE_URL_LEN == 500
    assert norm_macro["dedup_hash"] == news_screen.compute_brief_dedup_hash(
        "macro",
        None,
        "2026-06-10T18:00:00Z",
        "FOMC Minutes Show Sticky Inflation",
    )

    norm_ticker = bridge.normalize_news_brief(
        {
            "scope": "ticker",
            "symbol": "nvda",
            "catalyst_type": "earnings",
            "sentiment": 1,
            "importance": 2,
            "title": "NVDA Quarterly Revenue Beat",
            "summary": "Strong datacenter momentum.",
            "source_name": "GrokBot",
            "source_url": "https://example.org/has space",
            "published_at": "2026-06-10T21:00:00Z",
        },
        fallback_ts="2026-06-10T21:00:00Z",
    )
    assert norm_ticker is not None
    assert norm_ticker["source_url"] is None  # whitespace URL rejected
    assert norm_ticker["dedup_hash"] == news_screen.compute_brief_dedup_hash(
        "ticker",
        "NVDA",
        "2026-06-10T21:00:00Z",
        "NVDA Quarterly Revenue Beat",
    )

    # (c) Chunking (>50 -> 50 + 50 + 25 = 125) + HTTP 422 per-item quarantine!
    news_dir = tmp_path / "news_many"
    news_dir.mkdir()
    briefs_batch: list[dict[str, Any]] = []
    for idx in range(125):
        title = f"Macro Catalyst #{idx:03d}" if idx != 60 else "BAD_422_ITEM #060"
        briefs_batch.append(
            {
                "scope": "macro",
                "pillar": "rates",
                "catalyst_type": "macro",
                "sentiment": 0,
                "importance": 2,
                "title": title,
                "summary": f"Deterministic summary for item {idx}.",
                "source_name": "GrokBot",
                "published_at": "2026-06-10T10:00:00Z",
            }
        )
    (news_dir / "batch.json").write_text(json.dumps({"briefs": briefs_batch}), encoding="utf-8")
    state_file = tmp_path / "state.json"

    news_post_sizes: list[int] = []

    def _news_opener(req: Any, timeout: float = 20.0) -> _FakeHTTPResponse:
        body = json.loads(req.data.decode("utf-8"))
        items = body["briefs"]
        assert len(items) <= 50
        news_post_sizes.append(len(items))
        if any("BAD_422_ITEM" in str(it.get("title") or "") for it in items):
            raise _make_http_error(
                req.full_url,
                422,
                {"detail": "Validation error on BAD_422_ITEM"},
            )
        else:
            return _FakeHTTPResponse({"inserted": len(items), "updated": 0}, status=200)

    parser = bridge.build_parser()
    args_news = parser.parse_args(
        [
            "--api",
            "http://127.0.0.1:4200",
            "--grok-news-dir",
            str(news_dir),
            "--state-file",
            str(state_file),
        ]
    )
    rep_news = bridge.run_bridge(args_news, opener=_news_opener, now_iso="2026-06-10T12:00:00Z")
    gn = rep_news["lanes"]["grok_news"]
    assert gn["discovered"] == 125
    assert gn["pushed"] == 124
    assert gn["batches"] == 3
    assert gn["quarantined_count"] == 1
    assert len(gn["quarantined_reasons"]) == 1
    assert "BAD_422_ITEM" in gn["quarantined_reasons"][0]["title"]
    # Batch 1 (50 ok), Batch 2 (50 -> 422 -> 50 x 1-by-1 retries), Batch 3 (25 ok).
    assert news_post_sizes[0] == 50
    assert news_post_sizes[1] == 50
    assert news_post_sizes[-1] == 25
    assert max(news_post_sizes) == 50

    # State persisted ONLY the 124 accepted hashes (NOT the quarantined item!).
    saved_state = json.loads(state_file.read_text(encoding="utf-8"))
    assert len(saved_state["sent_news_hashes"]) == 124
    bad_hash = news_screen.compute_brief_dedup_hash(
        "macro", None, "2026-06-10T10:00:00Z", "BAD_422_ITEM #060"
    )
    assert bad_hash not in saved_state["sent_news_hashes"]

    # (d) Partial `--prune` sends `prune_buckets=[supplied_bucket]` (+ "watch" if `--prune-watch`)
    # AND post-add non-fatal `POST /api/data/refresh/symbols` chunks added > 5 cleanly!
    port_only = tmp_path / "port_only.txt"
    port_only.write_text(
        "NASDAQ:NVDA,NASDAQ:MSFT,NASDAQ:AVGO,NASDAQ:META,NASDAQ:AMZN,NASDAQ:GOOGL,NYSEARCA:SMH\n",
        encoding="utf-8",
    )
    wl_calls: list[tuple[str, str, dict[str, Any]]] = []

    def _wl_opener(req: Any, timeout: float = 20.0) -> _FakeHTTPResponse:
        body = json.loads(req.data.decode("utf-8"))
        wl_calls.append((req.get_method(), req.full_url, body))
        if req.full_url.endswith("/api/watchlist/sync"):
            return _FakeHTTPResponse(
                {
                    "plan": [],
                    "portfolio": body["portfolio"],
                    "added": ["NVDA", "MSFT", "AVGO", "META", "AMZN", "GOOGL", "SMH"],
                    "moved": [],
                    "pruned": ["OLDPORT"],
                    "generation": 12,
                },
                status=200,
            )
        elif req.full_url.endswith("/api/data/refresh/symbols"):
            # Simulate non-fatal failure on second chunk (2 symbols) to verify resilience!
            if len(body["symbols"]) == 2:
                raise _make_http_error(req.full_url, 503, {"detail": "Upstream busy"})
            else:
                return _FakeHTTPResponse({"results": []}, status=200)
        else:
            return _FakeHTTPResponse({"ok": True}, status=200)

    args_partial = parser.parse_args(
        [
            "--api",
            "http://127.0.0.1:4200",
            "--tv-portfolio",
            str(port_only),
            "--prune",
            "--prune-watch",
        ]
    )
    rep_partial = bridge.run_bridge(args_partial, opener=_wl_opener, now_iso="2026-06-10T12:00:00Z")
    wl_rep = rep_partial["lanes"]["watchlist_sync"]
    assert wl_rep["prune"] is True
    assert wl_rep["prune_watch"] is True
    assert wl_rep["prune_buckets"] == ["portfolio", "watch"]
    assert wl_rep["added_count"] == 7
    assert wl_rep["refresh_triggered"] == ["NVDA", "MSFT", "AVGO", "META", "AMZN"]
    assert len(wl_rep["refresh_errors"]) == 1

    # Verify HTTP call sequence: PUT /api/watchlist/sync + 2 chunked POST /api/data/refresh/symbols.
    assert len(wl_calls) == 3
    assert wl_calls[0][0] == "PUT"
    assert wl_calls[0][1].endswith("/api/watchlist/sync")
    assert wl_calls[0][2]["prune_buckets"] == ["portfolio", "watch"]
    assert wl_calls[1] == (
        "POST",
        "http://127.0.0.1:4200/api/data/refresh/symbols",
        {"symbols": ["NVDA", "MSFT", "AVGO", "META", "AMZN"]},
    )
    assert wl_calls[2] == (
        "POST",
        "http://127.0.0.1:4200/api/data/refresh/symbols",
        {"symbols": ["GOOGL", "SMH"]},
    )


def test_ops_templates_and_style_hygiene_pr2() -> None:
    plist = (
        REPO_ROOT / "ops" / "launchd" / "com.tradingboard.private-bridge.plist.tmpl"
    ).read_text(encoding="utf-8")
    svc = (REPO_ROOT / "ops" / "systemd" / "tb-private-bridge.service.tmpl").read_text(
        encoding="utf-8"
    )
    refresh_sh = (REPO_ROOT / "ops" / "systemd" / "refresh-job.sh").read_text(encoding="utf-8")

    assert "--prune-watch" in plist
    assert "TB_TV_PLAN_FILE" in plist and "TB_TV_PORTFOLIO_FILE" in plist
    assert "--prune-watch" in svc
    assert "TB_TV_PLAN_FILE" in svc and "TB_TV_PORTFOLIO_FILE" in svc
    assert "--max-time 30" in refresh_sh
    assert "/ai/daily-brief/warm" in refresh_sh

    # AST BARE_IF_LIMIT = 0 + zero literal personal home directories across all PR2 Python files.
    home_leak_re = re.compile(r"(?:^|[\s\"'=])(?:/[Uu]sers/|/[Hh]ome/)")
    py_targets = (
        REPO_ROOT / "backend" / "app" / "domain" / "macro_calendar.py",
        REPO_ROOT / "backend" / "app" / "domain" / "tv_parser.py",
        REPO_ROOT / "backend" / "app" / "actions" / "watchlist.py",
        REPO_ROOT / "backend" / "app" / "cli" / "watchlist.py",
        REPO_ROOT / "backend" / "app" / "screens" / "radar.py",
        REPO_ROOT / "scripts" / "sync_private_bridge.py",
        Path(__file__).resolve(),
    )
    for py_file in py_targets:
        text = py_file.read_text(encoding="utf-8")
        tree = ast.parse(text)
        bare_ifs = [
            node.lineno for node in ast.walk(tree) if isinstance(node, ast.If) and not node.orelse
        ]
        assert bare_ifs == [], f"Bare if found in {py_file}: lines {bare_ifs}"
        assert home_leak_re.search(text) is None, f"Forbidden home path literal in {py_file}"


def test_audit_regressions_cjk_dedup_csv_headerless_and_alert_sentiment(tmp_path: Path) -> None:
    from app.screens import news as news_screen
    from app.screens import radar as radar_screen

    def _brief(title: str, day: str) -> news_screen.NewsBriefItem:
        return news_screen.NewsBriefItem(
            id=1,
            dedup_hash="a" * 64,
            scope="macro",
            symbol=None,
            pillar="rates",
            catalyst_type="macro",
            sentiment=1,
            importance=3,
            title=title,
            summary=title,
            tags=[],
            source_name="GrokBot",
            source_url=None,
            published_at=f"{day}T12:00:00Z",
            ingested_at=f"{day}T12:00:00Z",
            expires_at=f"{day}T23:59:59Z",
            provenance="fact",
        )

    for code, headline in (
        ("CPI", "美国CPI超预期回升"),
        ("CPI", "5月CPI同比上涨3.2%"),
        ("PCE", "美国核心PCE物价指数超预期"),
        ("FOMC", "美联储FOMC会议维持利率不变"),
        ("NFP", "美国NFP就业数据意外走强"),
    ):
        assert radar_screen._external_briefs_cover_calendar_event(
            [_brief(headline, "2026-06-10")],
            event_code=code,
            release_date="2026-06-10",
        ), f"Expected unspaced CJK headline {headline!r} to dedup {code}"

    # Verify headerless multi-column `.csv` keeps ALL row cells matching tv_parser.py.
    bridge = _load_bridge_module()
    headerless_csv = tmp_path / "headerless.csv"
    headerless_csv.write_text("NASDAQ:NVDA,NYSE:MSFT\nAMEX:SPY,NASDAQ:QQQ\n", encoding="utf-8")
    assert bridge.load_tv_file(headerless_csv) == ["NVDA", "MSFT", "SPY", "QQQ"]

    # Verify RadarWatchlistAlertModel retains sentiment & provenance metadata.
    alert = radar_screen.RadarWatchlistAlertModel(
        symbol="NVDA",
        list_bucket="portfolio",
        kind="ticker_catalyst",
        severity="high",
        title="NVDA 催化：AI capex up",
        detail="Detail",
        metric_value=3.0,
        as_of="2026-06-10",
        sentiment=1,
        source_name="GrokBot",
        source_url="https://example.com/nvda",
        published_at="2026-06-10T10:00:00Z",
        provenance="fact",
    )
    assert alert.sentiment == 1
    assert alert.source_name == "GrokBot"
    assert alert.provenance == "fact"


def test_radar_endpoint_propagates_ticker_catalyst_sentiment_from_db(
    isolated_pr2: tuple[TestClient, Path],
) -> None:
    client, db_file = isolated_pr2
    ref_now = datetime(2026, 6, 9, 12, 0, tzinfo=UTC)
    main_app.dependency_overrides[get_now] = lambda: ref_now
    stamp = ref_now.isoformat(timespec="seconds").replace("+00:00", "Z")

    conn = db.connect(db_file)
    try:
        store.upsert_instrument(conn, "NVDA", "stock", "NVIDIA")
        store.insert_watchlist(conn, "NVDA", "portfolio", False, stamp)
        store.upsert_news_briefs(
            conn,
            [
                {
                    "dedup_hash": "c" * 64,
                    "scope": "ticker",
                    "symbol": "NVDA",
                    "pillar": None,
                    "catalyst_type": "guidance",
                    "sentiment": 1,
                    "importance": 3,
                    "title": "Blackwell demand raised",
                    "summary": "Guidance revised higher for next quarter.",
                    "tags_json": json.dumps(["ai"]),
                    "source_name": "GrokBot",
                    "source_url": "https://example.org/nvda-up",
                    "published_at": "2026-06-09T10:00:00Z",
                    "ingested_at": stamp,
                    "expires_at": "2026-09-09T12:00:00Z",
                }
            ],
        )
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()

    resp = client.get("/api/screens/radar")
    assert resp.status_code == 200
    body = resp.json()
    cat_alerts = [
        a
        for a in body["watchlist_alerts"]
        if a["symbol"] == "NVDA" and a["kind"] == "ticker_catalyst"
    ]
    assert len(cat_alerts) == 1
    assert cat_alerts[0]["sentiment"] == 1
    assert cat_alerts[0]["source_name"] == "GrokBot"
    assert cat_alerts[0]["source_url"] == "https://example.org/nvda-up"
    assert cat_alerts[0]["published_at"] == "2026-06-09T10:00:00Z"
    assert cat_alerts[0]["provenance"] in ("fact", "mixed", "attribution_hypothesis")


def test_three_bucket_watchlist_sync_and_radar_watch_overview_isolation(
    isolated_pr2: tuple[TestClient, Path],
) -> None:
    from datetime import date

    from app.domain.bars import Bar

    client, db_file = isolated_pr2
    ref_now = datetime(2026, 6, 9, 12, 0, tzinfo=UTC)
    main_app.dependency_overrides[get_now] = lambda: ref_now
    headers = {"X-TB-Agent-Token": "agent-pr2-secret"}
    stamp = ref_now.isoformat(timespec="seconds").replace("+00:00", "Z")

    # Seed historical bars & a stale watch symbol before sync.
    conn = db.connect(db_file)
    try:
        bars = [
            Bar(
                (date(2026, 1, 1) + timedelta(days=i)).isoformat(),
                100.0 + i * 0.2,
                101.0 + i * 0.2,
                99.0 + i * 0.2,
                100.0 + i * 0.2,
                1_000_000.0,
            )
            for i in range(60)
        ]
        for sym, kind in (
            ("STOCK_WATCH_A", "stock"),
            ("STOCK_OLD_W", "stock"),
            ("QQQ", "etf"),
        ):
            store.upsert_instrument(conn, sym, kind, sym)
            store.upsert_bars(conn, sym, bars, "synthetic", stamp)
        store.insert_watchlist(conn, "STOCK_OLD_W", "watch", False, stamp)
        # Add triggered alert & catalyst on watch stock: MUST NEVER leak into watchlist_alerts!
        store.create_watchlist_trigger(
            conn,
            symbol="STOCK_WATCH_A",
            metric="price",
            op="gt",
            value=1.0,
            note="Watch trigger isolation check",
            created_at=stamp,
        )
        store.upsert_news_briefs(
            conn,
            [
                {
                    "dedup_hash": "d" * 64,
                    "scope": "ticker",
                    "symbol": "STOCK_WATCH_A",
                    "pillar": None,
                    "catalyst_type": "guidance",
                    "sentiment": 1,
                    "importance": 3,
                    "title": "Synthetic watch catalyst",
                    "summary": "Must stay out of core watchlist alerts.",
                    "tags_json": json.dumps(["watch"]),
                    "source_name": "SynthWire",
                    "source_url": "https://example.org/watch",
                    "published_at": "2026-06-09T09:00:00Z",
                    "ingested_at": stamp,
                    "expires_at": "2026-09-09T12:00:00Z",
                }
            ],
        )
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()

    # 1) Watch-only sync with prune=True leaves portfolio/plan empty (core_pool_empty=True)
    #    while populating watch_overview and pruning STOCK_OLD_W!
    r_watch = client.put(
        "/api/watchlist/sync",
        headers=headers,
        json={"watch": ["STOCK_WATCH_A", "QQQ"], "prune": True},
    )
    assert r_watch.status_code == 200, r_watch.text
    bw = r_watch.json()
    assert bw["portfolio"] == []
    assert bw["plan"] == []
    assert bw["watch"] == ["STOCK_WATCH_A", "QQQ"]
    assert bw["pruned"] == ["STOCK_OLD_W"]

    r_rad1 = client.get("/api/screens/radar")
    assert r_rad1.status_code == 200, r_rad1.text
    d1 = r_rad1.json()
    assert d1["core_pool_empty"] is True
    assert d1["watchlist_overview"] == []
    assert d1["watchlist_alerts"] == []
    watch_syms = [item["symbol"] for item in d1["watch_overview"]]
    assert watch_syms == ["QQQ", "STOCK_WATCH_A"] or set(watch_syms) == {"QQQ", "STOCK_WATCH_A"}
    by_wsym = {item["symbol"]: item for item in d1["watch_overview"]}
    assert by_wsym["STOCK_WATCH_A"]["list_bucket"] == "watch"
    assert by_wsym["STOCK_WATCH_A"]["price"] is not None
    assert by_wsym["STOCK_WATCH_A"]["fired_trigger_count"] == 1
    assert by_wsym["QQQ"]["kind"] == "etf"
    assert by_wsym["QQQ"]["list_bucket"] == "watch"
    assert by_wsym["QQQ"]["price"] is not None

    # 2) Precedence `portfolio > plan > watch` strips overlapping symbols from lower buckets.
    r_prec = client.put(
        "/api/watchlist/sync",
        headers=headers,
        json={
            "portfolio": ["STOCK_PORT_A"],
            "plan": ["STOCK_PORT_A", "STOCK_PLAN_A"],
            "watch": ["STOCK_PORT_A", "STOCK_PLAN_A", "STOCK_WATCH_A"],
            "prune_watch": True,
        },
    )
    assert r_prec.status_code == 200, r_prec.text
    bp = r_prec.json()
    assert bp["portfolio"] == ["STOCK_PORT_A"]
    assert bp["plan"] == ["STOCK_PLAN_A"]
    assert bp["watch"] == ["STOCK_WATCH_A"]
    assert "QQQ" in bp["pruned"]

    # 3) Backward-compat when `watch` is omitted from request.
    r_compat = client.put(
        "/api/watchlist/sync",
        headers=headers,
        json={"portfolio": ["STOCK_PORT_A"], "plan": ["STOCK_PLAN_A"], "prune": False},
    )
    assert r_compat.status_code == 200, r_compat.text
    assert r_compat.json()["watch"] == []
