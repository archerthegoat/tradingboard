"""Targeted verification tests for TradingBoard Batch 1 (ops & data-truth fixes)."""

from __future__ import annotations

import json
import logging
import math
import os
import stat
import subprocess
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import get_args

import httpx
import pytest

from app import db
from app.actions.pipeline import bars as bars_pipeline
from app.actions.pipeline import common as pipe_common
from app.actions.pipeline import seam as pipe_seam
from app.data import freshness, massive, news_feeds, store
from app.domain import spx_path
from app.domain.bars import Bar
from app.screens import market as market_screen
from app.screens import options as options_screen
from app.screens import radar as radar_screen

REPO_ROOT = Path(__file__).resolve().parents[2]
REFRESH_SCRIPT = REPO_ROOT / "ops" / "systemd" / "refresh-job.sh"
DEPLOY_SCRIPT = REPO_ROOT / "scripts" / "deploy-linux.sh"
NOW = datetime(2026, 12, 22, 22, 0, tzinfo=UTC)
FAST_LIMITER = massive.MassiveRateLimiter(calls_per_minute=0.0)


def _write_exec(path: Path, body: str) -> None:
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


def _trading_days(count: int, end_day: date) -> list[str]:
    days: list[str] = []
    cur = end_day
    while len(days) < count:
        if spx_path.session_type_for_date(cur) is not None:
            days.append(cur.isoformat())
        else:
            pass
        cur -= timedelta(days=1)
    days.reverse()
    return days


def _make_bars_from_closes(days: list[str], closes: list[float]) -> list[Bar]:
    bars: list[Bar] = []
    prev = closes[0]
    for d, c in zip(days, closes, strict=True):
        op = prev
        hi = max(op, c) * 1.003
        lo = min(op, c) * 0.997
        bars.append(Bar(d, round(op, 2), round(hi, 2), round(lo, 2), round(c, 2), 1_000_000.0))
        prev = c
    return bars


# ---------------------------------------------------------------------------
# 1. Backup cap & free-disk guard (`refresh-job.sh`, `deploy-linux.sh`)
# ---------------------------------------------------------------------------


def test_refresh_job_backup_cap_low_disk_and_failed_eod_skip(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    backups = repo / "data" / "backups"
    backups.mkdir(parents=True)
    now_ts = time.time()
    created: list[Path] = []
    for idx in range(7):
        p = backups / f"2026121{idx}-070000.sqlite"
        p.write_bytes(f"bk-{idx}".encode())
        ts = now_ts - (7 - idx) * 3600
        os.utime(p, (ts, ts))
        created.append(p)

    stubs = tmp_path / "bin"
    stubs.mkdir()
    calls_log = tmp_path / "calls.log"
    _write_exec(
        stubs / "make",
        f"""#!/usr/bin/env bash
echo "make $*" >> "{calls_log}"
if [ "$1" = "backup" ]; then
  printf 'newest' > "{backups}/20261222-070000.sqlite"
fi
exit 0
""",
    )
    _write_exec(
        stubs / "df",
        """#!/usr/bin/env bash
echo "Filesystem 1M-blocks Used Available Capacity Mounted on"
echo "/dev/sda1 10000 9000 1024 90% /"
""",
    )
    log_file = repo / "data" / "logs" / "refresh.log"
    base_env = {
        "PATH": f"{stubs}:/usr/bin:/bin",
        "HOME": str(tmp_path),
        "TB_REPO_ROOT": str(repo),
        "TB_REFRESH_LOG": str(log_file),
        "TB_MAKE_BIN": str(stubs / "make"),
        "TB_SKIP_WARM": "1",
        "TB_SKIP_DIVIDENDS": "1",
        "TB_SKIP_MACRO_INTEL": "1",
        "TB_BACKUP_MAX_KEEP": "5",
        "TB_BACKUP_MIN_FREE_MB": "3072",
    }

    # Low free disk (1024MB < 3072MB): skips make backup AND still prunes 7 -> 5 newest.
    res = subprocess.run(
        ["/bin/bash", str(REFRESH_SCRIPT)], env=base_env, capture_output=True, text=True
    )
    assert res.returncode == 0, res.stderr
    assert "make backup" not in calls_log.read_text(encoding="utf-8")
    assert "WARN: skipping make backup due to low free disk" in log_file.read_text(encoding="utf-8")
    surviving = sorted(p.name for p in backups.glob("*.sqlite"))
    assert surviving == [p.name for p in created[2:]]

    # Invalid TB_BACKUP_MAX_KEEP / TB_BACKUP_MIN_FREE_MB rejected cleanly with exit code 2.
    bad_keep = subprocess.run(
        ["/bin/bash", str(REFRESH_SCRIPT)],
        env={**base_env, "TB_BACKUP_MAX_KEEP": "abc"},
        capture_output=True,
        text=True,
    )
    assert bad_keep.returncode == 2
    bad_mb = subprocess.run(
        ["/bin/bash", str(REFRESH_SCRIPT)],
        env={**base_env, "TB_BACKUP_MIN_FREE_MB": "-5"},
        capture_output=True,
        text=True,
    )
    assert bad_mb.returncode == 2

    # Sufficient disk + healthy EOD: runs make backup and caps to TB_BACKUP_MAX_KEEP=5.
    calls_log.write_text("", encoding="utf-8")
    _write_exec(
        stubs / "df",
        """#!/usr/bin/env bash
echo "Filesystem 1M-blocks Used Available Capacity Mounted on"
echo "/dev/sda1 20000 1000 19000 5% /"
""",
    )
    res_ok = subprocess.run(
        ["/bin/bash", str(REFRESH_SCRIPT)], env=base_env, capture_output=True, text=True
    )
    assert res_ok.returncode == 0, res_ok.stderr
    assert "make backup" in calls_log.read_text(encoding="utf-8").splitlines()
    surviving_after = sorted(p.name for p in backups.glob("*.sqlite"))
    assert len(surviving_after) == 5
    assert "20261222-070000.sqlite" in surviving_after
    assert "20261212-070000.sqlite" not in surviving_after


def test_deploy_linux_backup_cap_and_low_disk_skip(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "frontend").mkdir(parents=True)
    (repo / "backend").mkdir(parents=True)
    backups = repo / "data" / "backups"
    backups.mkdir(parents=True)
    (repo / ".env").write_text("SAMPLE=1\n", encoding="utf-8")
    (repo / "data" / "tradingboard.sqlite").write_bytes(b"db")
    now_ts = time.time()
    for idx in range(7):
        p = backups / f"2026121{idx}-010000.sqlite"
        p.write_bytes(b"bk")
        ts = now_ts - (7 - idx) * 3600
        os.utime(p, (ts, ts))

    stubs = tmp_path / "bin"
    stubs.mkdir()
    calls_log = tmp_path / "deploy_calls.log"
    _write_exec(
        stubs / "git",
        """#!/usr/bin/env bash
if [ "$1" = "status" ]; then exit 0; fi
if [ "$1" = "rev-parse" ] && [ "$2" = "--abbrev-ref" ]; then echo "main"; exit 0; fi
if [ "$1" = "rev-parse" ] && [ "$2" = "--short" ]; then echo "abc1234"; exit 0; fi
exit 0
""",
    )
    _write_exec(
        stubs / "make",
        f'#!/usr/bin/env bash\necho "make $*" >> "{calls_log}"\nexit 0\n',
    )
    _write_exec(stubs / "npm", "#!/usr/bin/env bash\nexit 0\n")
    _write_exec(stubs / "uv", "#!/usr/bin/env bash\nexit 0\n")
    _write_exec(stubs / "curl", "#!/usr/bin/env bash\nexit 0\n")
    _write_exec(
        stubs / "systemctl",
        """#!/usr/bin/env bash
if [ "$1" = "is-active" ]; then echo "inactive"; exit 0; fi
exit 0
""",
    )
    _write_exec(
        stubs / "df",
        """#!/usr/bin/env bash
echo "Filesystem 1M-blocks Used Available Capacity Mounted on"
echo "/dev/sda1 10000 9500 512 95% /"
""",
    )

    env = {
        "PATH": f"{stubs}:/usr/bin:/bin",
        "HOME": str(tmp_path),
        "TB_REPO_ROOT": str(repo),
        "TB_SYSTEMD_DIR": str(tmp_path / "no_systemd"),
        "TB_SYNC_TIMERS": "0",
        "TB_USE_SUDO": "0",
        "TB_SKIP_WARM": "1",
        "TB_BACKUP_MAX_KEEP": "5",
        "TB_BACKUP_MIN_FREE_MB": "3072",
    }
    res = subprocess.run(["/bin/bash", str(DEPLOY_SCRIPT)], env=env, capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    assert "DEPLOY PASS:" in res.stdout
    assert "WARN: skipping make backup due to low free disk (512MB < 3072MB)" in res.stderr
    assert "make backup" not in calls_log.read_text(encoding="utf-8")
    assert sorted(p.name for p in backups.glob("*.sqlite")) == [
        f"2026121{idx}-010000.sqlite" for idx in range(2, 7)
    ]


# ---------------------------------------------------------------------------
# 2. sec_nport holdings SLA = 110 while cftc stays 8 & frozen labels intact
# ---------------------------------------------------------------------------


def test_freshness_sec_nport_sla_110_while_cftc_stays_8() -> None:
    assert get_args(freshness.GroupKey) == (
        "bars",
        "macro",
        "iv",
        "positioning",
        "fundamentals",
    )
    assert freshness.GROUP_LABELS["positioning"] == "期货持仓(CFTC)"
    assert freshness.SLA_HOLDINGS_SEC_NPORT == 110
    assert freshness.SLA_CFTC_WEEKLY == 8
    assert freshness._default_sla_for_key("HOLDINGS_SMH") == 110
    assert freshness._default_sla_for_key("HOLDINGS_XLK") == 10

    conn = db.connect(":memory:")
    try:
        days = _trading_days(120, date(2026, 12, 22))
        store.ensure_instrument(conn, "SPY", "etf", "SPY")
        store.upsert_bars(
            conn,
            "SPY",
            _make_bars_from_closes(days, [500.0 + i * 0.1 for i in range(len(days))]),
            "yahoo",
            NOW.isoformat(),
        )
        # SMH (sec_nport) at lag = 80 NYSE sessions -> ok (<= 110).
        nport_day = days[-81]
        # COT_ES at lag = 15 NYSE sessions -> stale (> 8).
        cftc_day = days[-16]

        class _Holding:
            def __init__(self, asset: str, name: str, weight: float, as_of: str) -> None:
                self.asset = asset
                self.name = name
                self.weight = weight
                self.as_of = as_of

        class _CotRow:
            def __init__(self, row_date: str, long_qty: float, short_qty: float) -> None:
                self.date = row_date
                self.long = long_qty
                self.short = short_qty

        store.replace_holdings(conn, "SMH", [_Holding("NVDA", "Nvidia", 20.0, nport_day)], "now")
        store.upsert_cot(conn, "ES", [_CotRow(cftc_day, 100.0, 200.0)], "now")
        conn.commit()

        snap = freshness.evaluate_freshness(conn, NOW, include_spx=False)
        by_key = {it.key: it for it in snap.all_items}
        assert by_key["HOLDINGS_SMH"].source == "sec_nport"
        assert by_key["HOLDINGS_SMH"].sla_sessions == 110
        assert by_key["HOLDINGS_SMH"].lag_sessions == 80
        assert by_key["HOLDINGS_SMH"].state == "ok"

        assert by_key["COT_ES"].source == "cftc"
        assert by_key["COT_ES"].sla_sessions == 8
        assert by_key["COT_ES"].state == "stale"
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 3. Equity restatement auto-reconcile (<=5%) vs hard quarantine (>5% / seam)
# ---------------------------------------------------------------------------


def test_equity_restatement_auto_reconcile_vs_quarantine() -> None:
    assert pipe_common.PRICE_SPLICE_TOLERANCE == 0.003
    assert pipe_common.SCALE_BREAK_THRESHOLD == 0.08
    assert pipe_common.EQUITY_RESTATEMENT_MAX_DIFF == 0.05
    assert pipe_common.is_auto_reconcilable_equity("AAPL") is True
    for non_eq in ("SPX", "NDX", "VIX", "RUT", "US10Y", "WTI", "GOLD", "USDJPY", "DXY", "MOVE"):
        assert pipe_common.is_auto_reconcilable_equity(non_eq) is False

    conn = db.connect(":memory:")
    try:
        for sym, kind in (("EQOK", "stock"), ("EQBR", "stock"), ("MOVE", "index")):
            store.ensure_instrument(conn, sym, kind, sym)
            store.upsert_bars(
                conn,
                sym,
                [Bar("2026-12-21", 100.0, 101.0, 99.0, 100.0, 1000.0)],
                "massive" if kind == "stock" else "cnbc",
                "2026-12-21T22:00:00Z",
            )
        conn.commit()

        def handler(req: httpx.Request) -> httpx.Response:
            if "/v3/reference/splits" in req.url.path:
                return httpx.Response(200, json={"status": "OK", "results": []})
            else:
                return httpx.Response(404)

        http = httpx.Client(base_url="https://massive.test", transport=httpx.MockTransport(handler))
        try:
            # (a) Equity 1.8% restatement -> auto-reconciled `revised`, NOT quarantined.
            res_ok = bars_pipeline._apply_massive_stock_bars(
                conn,
                http,
                "EQOK",
                [
                    Bar("2026-12-21", 101.8, 102.5, 100.8, 101.8, 1100.0),
                    Bar("2026-12-22", 102.0, 103.0, 101.0, 102.5, 1200.0),
                ],
                {b.date: b for b in store.get_bars(conn, "EQOK")},
                "2026-12-22",
                NOW,
                NOW.isoformat(),
                stock_limiter=FAST_LIMITER,
                sleeper=lambda _: None,
            )
            assert res_ok.status == "revised"
            assert res_ok.new_bars == 1
            eq_bars = {b.date: b for b in store.get_bars(conn, "EQOK")}
            assert eq_bars["2026-12-21"].close == pytest.approx(101.8)
            assert eq_bars["2026-12-22"].close == pytest.approx(102.5)
            assert store.list_freshness(conn)["EQOK"]["state"] == "ok"

            # (b) Equity 12% unexplained scale break -> still hard quarantined.
            res_brk = bars_pipeline._apply_massive_stock_bars(
                conn,
                http,
                "EQBR",
                [
                    Bar("2026-12-21", 112.0, 113.0, 111.0, 112.0, 1100.0),
                    Bar("2026-12-22", 113.0, 114.0, 112.0, 113.0, 1200.0),
                ],
                {b.date: b for b in store.get_bars(conn, "EQBR")},
                "2026-12-22",
                NOW,
                NOW.isoformat(),
                stock_limiter=FAST_LIMITER,
                sleeper=lambda _: None,
            )
            assert res_brk.status == "failed"
            assert pipe_common.QUARANTINE_MESSAGE in (res_brk.message or "")
            assert store.get_bars(conn, "EQBR")[-1].close == pytest.approx(100.0)
            assert store.list_freshness(conn)["EQBR"]["state"] == "quarantined"
        finally:
            http.close()

        # (c) Index/seam > 0.3% (here 0.5%) -> still hard quarantined.
        res_seam = pipe_seam._refresh_seam_daily_bars(
            conn,
            "MOVE",
            "cnbc",
            lambda: [
                Bar("2026-12-21", 100.5, 101.0, 99.5, 100.5, 0.0),
                Bar("2026-12-22", 101.0, 102.0, 100.0, 101.0, 0.0),
            ],
            NOW,
            "2026-12-22",
            NOW.isoformat(),
            force=True,
        )
        assert res_seam is not None
        assert res_seam.status == "failed"
        assert pipe_common.QUARANTINE_MESSAGE in (res_seam.message or "")
        assert store.get_bars(conn, "MOVE")[-1].close == pytest.approx(100.0)
        assert store.list_freshness(conn)["MOVE"]["state"] == "quarantined"
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 4. FED_PRESS RSS hardening (browser UA, fallback URL, error isolation)
# ---------------------------------------------------------------------------


def _sample_rss(title: str, pub_rfc2822: str) -> bytes:
    return (
        f'<?xml version="1.0" encoding="UTF-8"?>'
        f'<rss version="2.0"><channel><title>Test</title>'
        f"<item><title>{title}</title>"
        f"<link>https://www.federalreserve.gov/newsevents/pressreleases/monetary.htm</link>"
        f"<pubDate>{pub_rfc2822}</pubDate>"
        f"<description>Federal Reserve monetary policy statement.</description>"
        f"</item></channel></rss>"
    ).encode()


def test_news_feeds_fed_press_ua_fallback_and_isolation(caplog: pytest.LogCaptureFixture) -> None:
    with news_feeds.client() as c:
        ua = c.headers.get("User-Agent", "")
        assert "Mozilla/5.0" in ua
        assert "TradingBoard/2.0" in ua

    pub_str = "Tue, 22 Dec 2026 19:00:00 GMT"
    for status_code in (403, 404):
        seen_urls: list[str] = []

        def handler(
            req: httpx.Request,
            code: int = status_code,
            urls: list[str] = seen_urls,
        ) -> httpx.Response:
            urls.append(str(req.url))
            if "press_all.xml" in str(req.url):
                return httpx.Response(code, request=req)
            elif "press_monetary.xml" in str(req.url):
                return httpx.Response(200, content=_sample_rss("FOMC Policy Release", pub_str))
            else:
                return httpx.Response(200, content=_sample_rss("CNBC Macro Item", pub_str))

        caplog.clear()
        with (
            caplog.at_level(logging.WARNING, logger=news_feeds.__name__),
            httpx.Client(transport=httpx.MockTransport(handler)) as http,
        ):
            collected: list = []
            errors: list[str] = []
            news_feeds._collect_rss_feeds_prepared(http, NOW, collected, errors)

        assert errors == []
        assert any("press_monetary.xml" in u for u in seen_urls)
        assert any(it.brief.source_name == "Federal Reserve" for it in collected)
        assert "trying fallback" in caplog.text

    # Both primary and fallback fail: logs warning, records error, other feeds still succeed.
    def all_fed_403(req: httpx.Request) -> httpx.Response:
        if "federalreserve.gov" in str(req.url):
            return httpx.Response(403, request=req)
        else:
            return httpx.Response(200, content=_sample_rss("CNBC Healthy Headline", pub_str))

    caplog.clear()
    with (
        caplog.at_level(logging.WARNING, logger=news_feeds.__name__),
        httpx.Client(transport=httpx.MockTransport(all_fed_403)) as http,
    ):
        collected2: list = []
        errors2: list[str] = []
        news_feeds._collect_rss_feeds_prepared(http, NOW, collected2, errors2)

    assert len(errors2) == 1 and errors2[0].startswith("FED_PRESS:")
    assert len(collected2) >= 1
    assert "FED_PRESS failed" in caplog.text


# ---------------------------------------------------------------------------
# 5. FED 12M sign, hero chip metadata & future news_latest_at clamp
# ---------------------------------------------------------------------------


def test_radar_fed_12m_sign_chip_metadata_and_no_future_news() -> None:
    hike_model = market_screen.FedRatePathModel(
        priced_cuts_12m_bp=-61.5,
        priced_cuts_12m_steps=-2.46,
        stance_label_zh="偏鹰加息预期",
        pricing_source="ust_curve_fallback",
    )
    cut_model = market_screen.FedRatePathModel(
        priced_cuts_12m_bp=62.0,
        priced_cuts_12m_steps=2.48,
        stance_label_zh="偏鸽降息预期",
        pricing_source="ff_futures",
    )
    flat_model = market_screen.FedRatePathModel(priced_cuts_12m_bp=0.0, priced_cuts_12m_steps=0.0)
    assert radar_screen._format_fed_12m_chip(hike_model) == "加62bp (2.5次)"
    assert radar_screen._format_fed_12m_chip(cut_model) == "降62bp (2.5次)"
    assert radar_screen._format_fed_12m_chip(flat_model) == "持平 0bp"

    summary = radar_screen.RadarMarketSummaryModel(
        as_of="2026-12-22",
        overall_state="normal",
        anchors=[
            radar_screen.RadarMarketAnchorModel(
                key="SPX",
                label="SPX",
                value=5980.0,
                unit="pt",
                change_1d=0.714,
                state="normal",
            )
        ],
    )
    verdict = radar_screen.RadarDailyVerdictModel(
        posture_code="balanced",
        posture_label="中性",
        headline="test",
    )
    ms_stub = type(
        "MsStub",
        (),
        {"macro_stress": None, "as_of": "2026-12-22", "fed_rate_path": hike_model},
    )()
    slot = radar_screen._build_verdict_slot(
        market_summary=summary,
        daily_verdict=verdict,
        combined_exposure_pct=None,
        warning_event_count=0,
        unreviewed_dev_ready=0,
        macro_catalyst_count=0,
        ms=ms_stub,
        now=NOW,
    )
    by_chip = {c.key: c for c in slot.chips}
    assert by_chip["spx"].subtext == "+0.71%"
    assert "偏鹰加息预期" in (by_chip["fed_12m"].tooltip or "")
    assert "（基于美债曲线近似，期货数据暂缺）" in (by_chip["fed_12m"].tooltip or "")

    # Negative zero cleaned to "0.00%".
    summary_zero = summary.model_copy(
        update={
            "anchors": [
                radar_screen.RadarMarketAnchorModel(
                    key="SPX",
                    label="SPX",
                    value=5980.0,
                    unit="pt",
                    change_1d=-0.001,
                    state="normal",
                )
            ]
        }
    )
    slot_zero = radar_screen._build_verdict_slot(
        market_summary=summary_zero,
        daily_verdict=verdict,
        combined_exposure_pct=None,
        warning_event_count=0,
        unreviewed_dev_ready=0,
        macro_catalyst_count=0,
        now=NOW,
    )
    assert {c.key: c for c in slot_zero.chips}["spx"].subtext == "0.00%"

    # Future scheduled news excluded from both MAX(published_at) and 72h count.
    conn = db.connect(":memory:")
    try:
        store.upsert_news_briefs(
            conn,
            [
                {
                    "dedup_hash": "h-past-ok",
                    "scope": "macro",
                    "pillar": "rates",
                    "catalyst_type": "macro",
                    "sentiment": 0,
                    "importance": 3,
                    "title": "Past CPI",
                    "summary": "Past release",
                    "tags_json": json.dumps(["rss"]),
                    "source_name": "Test",
                    "published_at": "2026-12-22T20:00:00Z",
                    "ingested_at": "2026-12-22T20:01:00Z",
                    "expires_at": "2026-12-29T20:00:00Z",
                },
                {
                    "dedup_hash": "h-future-auction",
                    "scope": "macro",
                    "pillar": "rates",
                    "catalyst_type": "macro",
                    "sentiment": 0,
                    "importance": 2,
                    "title": "Future 10Y Auction",
                    "summary": "Scheduled tomorrow",
                    "tags_json": json.dumps(["calendar"]),
                    "source_name": "Test",
                    "published_at": "2026-12-24T18:00:00Z",
                    "ingested_at": "2026-12-22T20:01:00Z",
                    "expires_at": "2026-12-31T18:00:00Z",
                },
            ],
        )
        conn.commit()
        latest_at, cnt_72h = radar_screen._read_news_freshness(
            conn,
            since_72h_iso="2026-12-19T22:00:00Z",
            now_iso="2026-12-22T22:00:00Z",
        )
        assert latest_at == "2026-12-22T20:00:00Z"
        assert cnt_72h == 1
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 6. SPX 5D Path Model: VRP shrinkage gate + conditional branch_origins
# ---------------------------------------------------------------------------


def test_spx_path_vrp_shrinkage_and_conditional_branch_origins() -> None:
    assert spx_path.SPX_PATH_MODEL_VERSION == "spx-path-v1"

    # Contango with IV <= RV must keep vrp_shrinkage_factor = 1.0.
    _, factor_neg_vrp = spx_path._blend_daily_sigma(0.008, 0.012, "contango")
    assert factor_neg_vrp == 1.0
    _, factor_zero_vrp = spx_path._blend_daily_sigma(0.010, 0.010, "contango")
    assert factor_zero_vrp == 1.0
    # Contango with positive VRP (IV > RV) applies 0.90x shrinkage.
    _, factor_pos_vrp = spx_path._blend_daily_sigma(0.015, 0.010, "contango")
    assert factor_pos_vrp == pytest.approx(0.90)

    # Full forecast check: conditional origins with >= 20 per branch vs fallback when sparse.
    days = _trading_days(900, date(2026, 12, 22))
    price = 4000.0
    closes: list[float] = []
    for idx in range(len(days)):
        wave = math.sin(idx * 0.55) * 0.011 + math.cos(idx * 0.19) * 0.006
        price = max(100.0, price * math.exp(0.00025 + wave))
        closes.append(price)
    for idx in range(890, 900):
        closes[idx] = closes[idx - 1] * 1.004
    bars = _make_bars_from_closes(days, closes)
    vix = [(d, 16.0) for d in days]
    vix3m = [(d, 20.0) for d in days]
    fc = spx_path.project_spx_path(
        bars, vix_series=vix, vix3m_series=vix3m, horizon_days=5, scorecard_days=120
    )
    assert fc.model_version == "spx-path-v1"
    tot_cond = fc.branch_probs.sample_count + 3.0 * fc.branch_probs.dirichlet_prior
    cond_counts = {
        k: round(getattr(fc.branch_probs, k) * tot_cond - fc.branch_probs.dirichlet_prior)
        for k in ("bear", "range", "bull")
    }
    assert all(v >= 20 for v in cond_counts.values()), cond_counts
    assert fc.scenario_paths is not None
    assert fc.scenario_paths.bear[-1] < fc.scenario_paths.range[-1] < fc.scenario_paths.bull[-1]

    # When current regime is rare (<20 matching origins per branch), falls back cleanly.
    days_short = _trading_days(260, date(2026, 12, 22))
    p2 = 5000.0
    closes_short: list[float] = []
    for idx in range(len(days_short)):
        step = math.sin(idx * 0.45) * 0.012 if idx < 252 else -0.015
        p2 = max(100.0, p2 * math.exp(step))
        closes_short.append(p2)
    bars_short = _make_bars_from_closes(days_short, closes_short)
    fc_fb = spx_path.project_spx_path(
        bars_short,
        vix_series=[(d, 17.0) for d in days_short],
        vix3m_series=[(d, 20.0) for d in days_short],
        horizon_days=5,
        scorecard_days=120,
    )
    tot_fb = fc_fb.branch_probs.sample_count + 3.0 * fc_fb.branch_probs.dirichlet_prior
    fb_counts = {
        k: round(getattr(fc_fb.branch_probs, k) * tot_fb - fc_fb.branch_probs.dirichlet_prior)
        for k in ("bear", "range", "bull")
    }
    assert any(v < 20 for v in fb_counts.values()), fb_counts
    assert fc_fb.scenario_paths is not None
    assert (
        fc_fb.scenario_paths.bear[-1]
        < fc_fb.scenario_paths.range[-1]
        < fc_fb.scenario_paths.bull[-1]
    )


# ---------------------------------------------------------------------------
# 7. Options expirations filter out dates < as_of
# ---------------------------------------------------------------------------


def test_options_structure_filters_expired_dates() -> None:
    conn = db.connect(":memory:")
    try:
        store.upsert_options_chain_snapshot(
            conn,
            symbol="SPY",
            as_of="2026-12-22",
            snapshot_kind="expiries_only",
            source="longbridge",
            spot=590.0,
            expiries_json=json.dumps(["2026-12-18", "2026-12-21", "2026-12-22", "2026-12-26"]),
            contracts_json=None,
            analytics_json=None,
            fetched_at="2026-12-22T22:00:00Z",
        )
        conn.commit()
        panel = options_screen.build_options_structure(conn, as_of="2026-12-22", symbol="SPY")
        assert panel.expiries == ["2026-12-22", "2026-12-26"]
        assert panel.chain_note == options_screen.CHAIN_EXPIRIES_ONLY_NOTE

        # When as_of is None, infers effective_as_of="2026-12-22" and still filters expired dates.
        panel_inferred = options_screen.build_options_structure(conn, as_of=None, symbol="SPY")
        assert panel_inferred.expiries == ["2026-12-22", "2026-12-26"]

        # When all stored expiries are before as_of, returns [] and honest CHAIN_MISSING_NOTE.
        panel_future = options_screen.build_options_structure(
            conn, as_of="2026-12-28", symbol="SPY"
        )
        assert panel_future.expiries == []
        assert panel_future.chain_note == options_screen.CHAIN_MISSING_NOTE

        # Full chain snapshot also filters expired dates.
        store.upsert_options_chain_snapshot(
            conn,
            symbol="QQQ",
            as_of="2026-12-22",
            snapshot_kind="full_chain",
            source="test",
            spot=510.0,
            expiries_json=json.dumps(["2026-12-19", "2026-12-26", "2027-01-15"]),
            contracts_json="[]",
            analytics_json=json.dumps({"basis": "test", "per_expiry": []}),
            fetched_at="2026-12-22T22:00:00Z",
        )
        conn.commit()
        qqq_panel = options_screen.build_options_structure(conn, as_of="2026-12-22", symbol="QQQ")
        assert qqq_panel.expiries == ["2026-12-26", "2027-01-15"]
    finally:
        conn.close()
