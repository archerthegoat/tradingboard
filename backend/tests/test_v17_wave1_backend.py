"""Deterministic unit & contract tests for Wave 1 Track 1A (`feat/v17-max-redesign`).

Covers (`BARE_IF_LIMIT = 0`, 100% synthetic offline data):
1. Freshness fail-closed (`MAX_INPUT_LAG_CALENDAR_DAYS = 10`) in Collateral 3-State Machine
   and `MacroNarrativeTimeline` milestone builder.
2. VIX source precedence (`_load_freshest_bar_or_series_pts`): fresh `CBOE_VIX` beats stale
   `daily_bars` `"VIX"` (and wins on date ties).
3. Neutral `verdict_slot` on `/api/screens/radar` + `unreviewed_dev_ready` alignment.
4. Tier-1 Chinese macro wire: low-signal bill auctions demoted to `importance=1`, excluded from
   `/radar`, zero `"Calendar"` in `source_name`, Layer 1 `macro_zh` localization for RSS & LB News.
5. FedWatch 12M invariant (`horizon_distributions` `"12m"` => `priced_cuts_12m_bp is not None`)
   plus `FF_FUT_STRIP` and `NEWS_BRIEFS` freshness registration.
6. `GET /api/calendar/macro` public deterministic calendar + strict 422 query guard, and
   `tb schema rotation-pullbacks --format json` metadata check.
7. Private-bridge deletion verified while `/api/screens/holdings` remains intact.
8. Ops hardening (`ops/systemd/refresh-job.sh` safe `.env` DeepSeek reads without `eval`,
   `ops/systemd/tb-research-loop.service.tmpl` factor-mining removal).
"""

from __future__ import annotations

import ast
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import db
from app.actions import watchlist as watchlist_act
from app.cli import main as cli_main
from app.data import freshness, news_feeds, store
from app.deps import get_now
from app.domain import fed_rate_path
from app.domain import macro_dimensions as md
from app.domain import radar_synthesis as rsynth
from app.domain.bars import Bar
from app.main import app as main_app
from app.screens import market as market_screen
from app.screens import memo
from app.screens import news as news_screen
from app.screens import radar as radar_screen

REPO_ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 16, 22, 0, tzinfo=UTC)


def _trading_days(count: int, end_day: date = date(2026, 12, 16)) -> list[str]:
    out: list[str] = []
    cur = end_day
    while len(out) < count:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        else:
            pass
        cur -= timedelta(days=1)
    out.reverse()
    return out


def _seed_bar_series(
    conn: Any, symbol: str, pts: list[tuple[str, float]], source: str = "syn"
) -> None:
    bars = [
        Bar(
            date=d,
            open=v,
            high=v * 1.01,
            low=v * 0.99,
            close=v,
            volume=1_000_000.0,
        )
        for d, v in pts
    ]
    store.ensure_instrument(conn, symbol, "index", symbol)
    store.upsert_bars(conn, symbol, bars, source, "2026-12-16T22:00:00Z")


# ---------------------------------------------------------------------------
# 1. P0 Freshness Fail-Closed (`MAX_INPUT_LAG_CALENDAR_DAYS = 10`)
# ---------------------------------------------------------------------------


def test_collateral_state_fail_closed_when_core_series_stale() -> None:
    assert md.MAX_INPUT_LAG_CALENDAR_DAYS == 10
    days = _trading_days(80, date(2026, 12, 16))
    stale_days = days[:-15]  # > 10 calendar days behind 2026-12-16

    spy_pts = [(d, 500.0 - (20.0 if i >= 75 else 0.0) - i * 0.1) for i, d in enumerate(days)]
    gld_pts = [(d, 250.0 - (15.0 if i >= 75 else 0.0)) for i, d in enumerate(days)]
    tlt_pts = [(d, 95.0 - i * 0.05) for i, d in enumerate(days)]
    # Make stale DXY & US10Y look like a violent state-2 dash-for-cash at their stale tail.
    dxy_stale = [
        (d, 100.0 + (8.0 if i >= len(stale_days) - 5 else 0.0)) for i, d in enumerate(stale_days)
    ]
    us10y_stale = [
        (d, 4.0 + (0.6 if i >= len(stale_days) - 5 else 0.0)) for i, d in enumerate(stale_days)
    ]

    res_stale_dxy = md.classify_collateral_state_from_series(
        dxy=dxy_stale,
        us10y=[(d, 4.2) for d in days],
        spy=spy_pts,
        gld=gld_pts,
        tlt=tlt_pts,
    )
    assert res_stale_dxy.state_code == "unknown"
    assert res_stale_dxy.tone == "neutral"
    assert res_stale_dxy.cashification_signals == ()
    assert res_stale_dxy.cashification_signal_codes == ()
    assert "DXY" in res_stale_dxy.summary_zh

    res_stale_u10 = md.classify_collateral_state_from_series(
        dxy=[(d, 104.0) for d in days],
        us10y=us10y_stale,
        spy=spy_pts,
        gld=gld_pts,
        tlt=tlt_pts,
    )
    assert res_stale_u10.state_code == "unknown"
    assert res_stale_u10.tone == "neutral"
    assert res_stale_u10.cashification_signals == ()
    assert res_stale_u10.cashification_signal_codes == ()
    assert "US10Y" in res_stale_u10.summary_zh


def test_narrative_timeline_suppresses_stale_milestones(tmp_path: Path) -> None:
    db_file = tmp_path / "stale_tl.sqlite"
    days = _trading_days(260, date(2026, 12, 16))
    stale_cut = 180

    conn = db.connect(db_file)
    try:
        # Fresh SPX/SPY/GLD/TLT dropping near the end.
        _seed_bar_series(
            conn, "SPX", [(d, 5500.0 - (400.0 if i > 220 else 0.0)) for i, d in enumerate(days)]
        )
        _seed_bar_series(
            conn, "SPY", [(d, 550.0 - (40.0 if i > 220 else 0.0)) for i, d in enumerate(days)]
        )
        _seed_bar_series(
            conn, "GLD", [(d, 250.0 - (25.0 if i > 220 else 0.0)) for i, d in enumerate(days)]
        )
        _seed_bar_series(
            conn, "TLT", [(d, 95.0 - (3.0 if i > 220 else 0.0)) for i, d in enumerate(days)]
        )
        # Stale DXY & US10Y ending >10 cal days before SPX shock, spiked upward at their stale end.
        dxy_pts = [
            (d, 100.0 + (5.0 if i >= stale_cut - 5 else 0.0))
            for i, d in enumerate(days[:stale_cut])
        ]
        u10_pts = [
            (d, 4.0 + (0.5 if i >= stale_cut - 5 else 0.0)) for i, d in enumerate(days[:stale_cut])
        ]
        _seed_bar_series(conn, "DXY", dxy_pts)
        _seed_bar_series(conn, "US10Y", u10_pts)
        # Stale VIX & HY_OAS stuck below threshold when stale, then never cross while fresh.
        _seed_bar_series(
            conn,
            "VIX",
            [(d, 35.0 if i == stale_cut - 1 else 15.0) for i, d in enumerate(days[:stale_cut])],
        )
        store.upsert_series(
            conn,
            "HY_OAS",
            [(d, 5.5 if i == stale_cut - 1 else 3.2) for i, d in enumerate(days[:stale_cut])],
            "fred",
            "t",
        )
        conn.commit()

        loader = market_screen.Loader(conn)
        tl = market_screen._build_narrative_timeline(loader, chart_range="1Y", as_of=days[-1])
        stale_cutoff_day = days[stale_cut]
        late_s2 = [
            p
            for p in tl.milestone_pins
            if p.kind == "collateral_state_2" and p.date > stale_cutoff_day
        ]
        late_vix = [
            p for p in tl.milestone_pins if p.kind == "vix_shock" and p.date > stale_cutoff_day
        ]
        late_hy = [
            p for p in tl.milestone_pins if p.kind == "hy_oas_stress" and p.date > stale_cutoff_day
        ]
        assert late_s2 == []
        assert late_vix == []
        assert late_hy == []
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 2. VIX Source Precedence
# ---------------------------------------------------------------------------


def test_freshest_vix_source_prefers_fresh_cboe_vix_over_stale_bar(tmp_path: Path) -> None:
    db_file = tmp_path / "vix_prec.sqlite"
    conn = db.connect(db_file)
    try:
        stale_days = _trading_days(10, date(2026, 12, 1))
        fresh_days = _trading_days(10, date(2026, 12, 16))
        _seed_bar_series(conn, "VIX", [(d, 33.0) for d in stale_days])
        store.upsert_series(conn, "CBOE_VIX", [(d, 16.5) for d in fresh_days], "cboe", "t")
        store.upsert_series(conn, "CBOE_VIX3M", [(d, 19.0) for d in fresh_days], "cboe", "t")
        conn.commit()

        chosen = radar_screen._load_freshest_bar_or_series_pts(
            conn, bar_symbols=("VIX",), series_keys=("CBOE_VIX", "VIXCLS")
        )
        assert chosen[-1] == (fresh_days[-1], 16.5)

        vt = radar_screen._build_vol_term_hysteresis(conn)
        assert vt.as_of == fresh_days[-1]
        assert vt.ratio == pytest.approx(16.5 / 19.0, abs=1e-3)
        assert vt.term_state == "contango"

        # On exact date tie, series_keys ("CBOE_VIX") still beat daily_bars ("VIX").
        _seed_bar_series(conn, "VIX", [(d, 29.0) for d in fresh_days])
        conn.commit()
        tied = radar_screen._load_freshest_bar_or_series_pts(
            conn, bar_symbols=("VIX",), series_keys=("CBOE_VIX", "VIXCLS")
        )
        assert tied[-1] == (fresh_days[-1], 16.5)
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 3. `verdict_slot` & Tier-1 Macro Wire & OOS Reconciliation
# ---------------------------------------------------------------------------


def test_radar_verdict_slot_tier1_macro_wire_and_no_calendar_label(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_file = tmp_path / "radar_w1.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    memo.clear()
    main_app.dependency_overrides[get_now] = lambda: NOW
    conn = db.connect(db_file)
    try:
        watchlist_act.ensure_fixed(conn, NOW)
        stamp = NOW.isoformat(timespec="seconds").replace("+00:00", "Z")
        store.upsert_news_briefs(
            conn,
            [
                {
                    "dedup_hash": "1" * 64,
                    "scope": "macro",
                    "symbol": None,
                    "pillar": "rates",
                    "catalyst_type": "macro",
                    "sentiment": 0,
                    "importance": 1,
                    "title": "4-Week Bill Auction accepted bids",
                    "summary": "Low-signal bill auction.",
                    "tags_json": json.dumps(["rss"]),
                    "source_name": "CNBC Economy",
                    "source_url": "https://example.org/bill",
                    "published_at": "2026-12-16T18:00:00Z",
                    "ingested_at": stamp,
                    "expires_at": "2026-12-23T18:00:00Z",
                },
                {
                    "dedup_hash": "2" * 64,
                    "scope": "macro",
                    "symbol": None,
                    "pillar": "rates",
                    "catalyst_type": "macro",
                    "sentiment": 0,
                    "importance": 2,
                    "title": "Secondary housing survey",
                    "summary": "Importance 2 must be filtered out on /radar.",
                    "tags_json": json.dumps(["rss"]),
                    "source_name": "CNBC Economy",
                    "source_url": "https://example.org/housing",
                    "published_at": "2026-12-16T17:00:00Z",
                    "ingested_at": stamp,
                    "expires_at": "2026-12-23T17:00:00Z",
                },
                {
                    "dedup_hash": "3" * 64,
                    "scope": "macro",
                    "symbol": None,
                    "pillar": "rates",
                    "catalyst_type": "policy",
                    "sentiment": -1,
                    "importance": 3,
                    "title": "美联储维持利率区间不变",
                    "summary": "一级政策新闻。",
                    "tags_json": json.dumps(["fomc"]),
                    "source_name": "Federal Reserve",
                    "source_url": "https://example.org/fed",
                    "published_at": "2026-12-16T19:00:00Z",
                    "ingested_at": stamp,
                    "expires_at": "2026-12-23T19:00:00Z",
                },
            ],
        )
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()

    try:
        with TestClient(main_app) as client:
            resp = client.get("/api/screens/radar")
            assert resp.status_code == 200, resp.text
            body = resp.json()

            # Additive verdict_slot present, daily_verdict untouched, tone ONLY on state chip.
            assert body["daily_verdict"] is not None
            slot = body["verdict_slot"]
            assert slot["state"] in ("normal", "caution", "high", "unknown")
            assert isinstance(slot["line"], str) and slot["line"]
            for forbidden in rsynth.FORBIDDEN_PROMPT_WORDS:
                assert forbidden not in slot["line"]
                assert forbidden not in slot["state_label"]
            chips = slot["chips"]
            assert chips[0]["key"] == "state"
            for chip in chips[1:]:
                assert chip["tone"] == "neutral"

            # Zero unpromoted/eligible strategies or pass_dev unsealed events -> 0.
            assert body["backlog_counts"]["unreviewed_dev_ready"] == 0

            # Only importance=3 + localized calendar entries appear; zero literal "Calendar".
            cats = body["macro_catalysts"]
            assert all(c["importance"] >= 3 for c in cats)
            assert all("Bill Auction" not in c["title"] for c in cats)
            assert all("Secondary housing" not in c["title"] for c in cats)
            assert all("Calendar" not in c["source_name"] for c in cats)
            assert any(c["source_name"] == "美东宏观日程" for c in cats)
    finally:
        main_app.dependency_overrides.clear()
        memo.clear()


def test_news_feeds_demote_bill_auctions_and_localize_rss_lb_news() -> None:
    rss_xml = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b"<rss><channel>"
        b"<item><title>US 4-Week Bill Auction</title>"
        b"<description>Accepted bids and total competitive stats</description>"
        b"<pubDate>Wed, 16 Dec 2026 18:00:00 GMT</pubDate>"
        b"<link>https://example.org/4w</link></item>"
        b"<item><title>10-Year Note Auction</title>"
        b"<description>Long-end benchmark demand</description>"
        b"<pubDate>Wed, 16 Dec 2026 18:30:00 GMT</pubDate>"
        b"<link>https://example.org/10y</link></item>"
        b"</channel></rss>"
    )
    rss_prepared = news_feeds._parse_rss_xml_prepared(
        rss_xml,
        source_name="CNBC Economy",
        catalyst_type="macro",
        provenance="fact",
        now=NOW,
    )
    by_en = {p.title_en: p for p in rss_prepared}
    assert by_en["US 4-Week Bill Auction"].brief.importance == 1
    ten_y = by_en["10-Year Note Auction"]
    assert ten_y.brief.importance == 3
    assert ten_y.dict_covered is True
    assert ten_y.lang == "zh"
    assert "10 年期美债拍卖" in ten_y.brief.title
    assert ten_y.dedup_hash == news_screen.compute_brief_dedup_hash(
        "macro", None, "2026-12-16T18:30:00Z", "10-Year Note Auction"
    )

    lb_news_raw = json.dumps(
        [
            {
                "title": "US 13-Week Bill Auction",
                "url": "https://example.org/13w",
                "published_at": "2026-12-16T19:00:00Z",
            },
            {
                "title": "Core CPI MoM",
                "url": "https://example.org/cpi",
                "published_at": "2026-12-16T19:30:00Z",
            },
        ]
    )
    lb_prepared = news_feeds._fetch_longbridge_market_news_prepared(
        NOW, symbols=("SPY",), run=lambda _args: lb_news_raw
    )
    lb_by_en = {p.title_en: p for p in lb_prepared}
    assert lb_by_en["US 13-Week Bill Auction"].brief.importance == 1
    cpi = lb_by_en["Core CPI MoM"]
    assert cpi.brief.importance == 3
    assert cpi.dict_covered is True
    assert cpi.lang == "zh"
    assert "核心 CPI" in cpi.brief.title


# ---------------------------------------------------------------------------
# 5. FedWatch 12M Invariant & Freshness SLA Registration
# ---------------------------------------------------------------------------


def test_fedwatch_12m_invariant_and_freshness_registration(tmp_path: Path) -> None:
    res = fed_rate_path.build_fed_rate_path(
        as_of="2026-12-16",
        target_lower=4.00,
        target_upper=4.25,
        effr=4.13,
        sofr=4.10,
        iorb=4.15,
        ust_3m=("2026-12-16", 4.10),
        ust_6m=("2026-12-16", 3.85),
        ust_1y=("2026-12-16", 3.625),
        ust_2y=("2026-12-16", 3.70),
        futures_series={},
    )
    assert res.pricing_source == "ust_curve_fallback"
    assert any(h.horizon_key == "12m" for h in res.horizon_distributions)
    assert res.priced_cuts_12m_bp == pytest.approx(50.0)
    assert res.priced_cuts_12m_steps == pytest.approx(2.0)
    assert "美债短端估算" in res.stance_label_zh

    db_file = tmp_path / "fresh_w1.sqlite"
    conn = db.connect(db_file)
    try:
        days = _trading_days(5, date(2026, 12, 16))
        _seed_bar_series(conn, "SPY", [(d, 580.0) for d in days])
        store.upsert_series(conn, "FF_FUT_202706", [(days[-1], 3.75)], "yahoo_zq", "t")
        store.upsert_freshness(
            conn,
            dataset_key="NEWS_BRIEFS",
            dataset_group="news",
            source="rss_lb",
            as_of=days[-1],
            sla_sessions=1,
            state="ok",
            last_error=None,
            updated_at="2026-12-16T22:00:00Z",
        )
        conn.commit()

        snap = freshness.evaluate_freshness(conn, NOW, include_spx=False)
        by_key = {it.key: it for it in snap.all_items}
        assert "FF_FUT_STRIP" in by_key
        assert by_key["FF_FUT_STRIP"].group == "macro"
        assert by_key["FF_FUT_STRIP"].state == "ok"
        assert "NEWS_BRIEFS" in by_key
        assert by_key["NEWS_BRIEFS"].group == "macro"
        assert by_key["NEWS_BRIEFS"].state == "ok"
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 6. `GET /api/calendar/macro` & `tb schema rotation-pullbacks`
# ---------------------------------------------------------------------------


def test_macro_calendar_endpoint_and_schema_rotation_pullbacks(
    capsys: pytest.CaptureFixture[str],
) -> None:
    main_app.dependency_overrides[get_now] = lambda: NOW
    try:
        with TestClient(main_app) as client:
            ok = client.get("/api/calendar/macro?days_back=7&days_ahead=45&as_of=2026-12-16")
            assert ok.status_code == 200, ok.text
            data = ok.json()
            assert data["schema_version"] == "tb.calendar_macro/1"
            assert data["contains_personal_positions"] is False
            codes = {e["event_code"] for e in data["events"]}
            assert "OPEX" in codes
            assert "PCE" in codes
            # 3rd Friday of Dec 2026 is 2026-12-18 (quarterly triple witching).
            dec_opex = [
                e for e in data["events"] if e["date"] == "2026-12-18" and e["event_code"] == "OPEX"
            ]
            assert len(dec_opex) == 1
            assert dec_opex[0]["is_quarterly_opex"] is True

            for bad_param in ("positions", "holdings", "cash", "foo"):
                bad = client.get(f"/api/calendar/macro?{bad_param}=1")
                assert bad.status_code == 422, f"{bad_param} should return 422"
    finally:
        main_app.dependency_overrides.clear()

    rc = cli_main(["schema", "rotation-pullbacks", "--format", "json"], now=NOW)
    out, err = capsys.readouterr()
    assert (rc, err) == (0, "")
    schema = json.loads(out)
    assert schema["x-schema-version"] == "tb.rotation_pullbacks/1"
    assert schema["x-envelope-version"] == "1.1"
    assert schema["x-stability"] == "experimental"


# ---------------------------------------------------------------------------
# 7 & 8. Private-Bridge Removal, Holdings Route Intact, & Ops Hardening
# ---------------------------------------------------------------------------


def test_private_bridge_deleted_holdings_intact_and_ops_hardened() -> None:
    deleted = (
        REPO_ROOT / "scripts" / "sync_private_bridge.py",
        REPO_ROOT / "ops" / "launchd" / "com.tradingboard.private-bridge.plist.tmpl",
        REPO_ROOT / "ops" / "systemd" / "tb-private-bridge.service.tmpl",
        REPO_ROOT / "ops" / "systemd" / "tb-private-bridge.timer.tmpl",
    )
    for path in deleted:
        assert not path.exists(), f"{path} should be deleted"

    paths = set(main_app.openapi()["paths"])
    assert "/api/screens/holdings" in paths
    assert "/api/calendar/macro" in paths

    refresh_sh = (REPO_ROOT / "ops" / "systemd" / "refresh-job.sh").read_text(encoding="utf-8")
    assert "DEEPSEEK_API_KEY" in refresh_sh
    assert "DEEPSEEK_KEY_FILE" in refresh_sh
    assert "DEEPSEEK_API_BASE" in refresh_sh
    assert "eval " not in refresh_sh

    loop_svc = (REPO_ROOT / "ops" / "systemd" / "tb-research-loop.service.tmpl").read_text(
        encoding="utf-8"
    )
    exec_lines = [ln for ln in loop_svc.splitlines() if ln.startswith("ExecStart=")]
    assert len(exec_lines) == 1
    assert "--factor-mining" not in exec_lines[0]
    assert "--factor-propose-cmd" not in exec_lines[0]
    assert "v17 /max D3" in loop_svc

    # Enforce BARE_IF_LIMIT = 0 on this new test file too.
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    bare_ifs = [n.lineno for n in ast.walk(tree) if isinstance(n, ast.If) and not n.orelse]
    assert bare_ifs == [], f"Bare if found at lines {bare_ifs}"
