"""Offline synthetic tests for Wave A3: Data Hygiene, Quarantine Heal, SQLite Indexes & CI."""

from __future__ import annotations

import json
import logging
import sqlite3
import stat
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from app import db
from app.actions import massive_refresh, refresh
from app.cli import main as cli_main
from app.data import edgar, freshness, massive, store, yahoo
from app.domain import edgar_facts
from app.domain import strategy_spec as sp
from app.domain.bars import Bar
from app.universe import BASKET_MEMBERS, TRACKED

REPO_ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 2, 14, 0, tzinfo=UTC)


def _zero_sleep(_: float) -> None:
    return


FAST_MASSIVE_LIMITER = massive.MassiveRateLimiter(calls_per_minute=0.0)
FAST_EDGAR_LIMITER = edgar.EdgarRateLimiter(rate_per_sec=10.0, sleeper=_zero_sleep)
FAST_YAHOO_LIMITER = yahoo.YahooRateLimiter(rate_per_sec=100.0, sleeper=_zero_sleep)


def _seed_bars(
    conn: sqlite3.Connection,
    symbol: str,
    bars: list[Bar],
    *,
    kind: str = "stock",
    source: str = "massive",
) -> None:
    store.upsert_instrument(conn, symbol, kind, symbol)
    store.upsert_bars(conn, symbol, bars, source, "2026-12-01T22:00:00+00:00")


def _write_exec(path: Path, content: str) -> Path:
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


# ---------------------------------------------------------------------------
# 1. Cross-Asset ETF Universe & Automatic Dividend Sync + Massive Fallback
# ---------------------------------------------------------------------------


def test_cross_asset_etfs_promoted_and_dividend_eligible_symbols_queries_db():
    tracked_syms = [sym for sym, _, _ in TRACKED]
    assert len(tracked_syms) == len(set(tracked_syms))
    required_etfs = {"SHY", "LQD", "GLD", "SLV", "USO", "DBC", "UUP", "EFA", "EEM", "EWJ", "VGK"}
    assert required_etfs <= set(tracked_syms)
    assert required_etfs <= set(freshness.CORE_BAR_SYMBOLS)
    assert required_etfs <= set(refresh.dividend_eligible_symbols())

    conn = db.connect(":memory:")
    try:
        store.upsert_instrument(conn, "ETF_SYNTH_EXTRA", "etf", "Synthetic Extra ETF")
        store.upsert_instrument(conn, "MEM", "etf", "DRAM Basket")
        store.upsert_instrument(conn, "STOCK_SYNTH", "stock", "Synthetic Stock")
        conn.commit()
        eligible = set(refresh.dividend_eligible_symbols(conn))
        assert "ETF_SYNTH_EXTRA" in eligible
        assert required_etfs <= eligible
        assert "STOCK_SYNTH" not in eligible
        assert not (eligible & set(BASKET_MEMBERS))
    finally:
        conn.close()


def test_massive_dividends_parse_pagination_and_yahoo_429_fallback():
    pages_seen: list[str] = []

    def massive_handler(req: httpx.Request) -> httpx.Response:
        pages_seen.append(str(req.url))
        if req.url.path == "/v3/reference/dividends" and "cursor" not in req.url.params:
            return httpx.Response(
                200,
                json={
                    "status": "OK",
                    "results": [
                        {"ex_dividend_date": "2026-11-02", "cash_amount": 0.40},
                        {"ex_dividend_date": "2026-11-02", "cash_amount": 0.10},
                        {"ex_dividend_date": "2026-11-03", "cash_amount": -1.0},
                    ],
                    "next_url": "https://massive.test/v3/reference/dividends?cursor=page2",
                },
            )
        elif req.url.params.get("cursor") == "page2":
            return httpx.Response(
                200,
                json={
                    "status": "OK",
                    "results": [{"ex_dividend_date": "2026-11-04", "cash_amount": 0.75}],
                },
            )
        else:
            return httpx.Response(404)

    m_http = httpx.Client(
        base_url="https://massive.test", transport=httpx.MockTransport(massive_handler)
    )
    parsed = massive.fetch_dividends(
        m_http, "SYND", limiter=FAST_MASSIVE_LIMITER, sleeper=_zero_sleep
    )
    assert len(pages_seen) == 2
    assert [(d.ex_date, d.cash_amount, d.raw_count) for d in parsed] == [
        ("2026-11-02", 0.50, 2),
        ("2026-11-04", 0.75, 1),
    ]

    # Yahoo 429 rate-limit must fall back cleanly to Massive /v3/reference/dividends.
    conn = db.connect(":memory:")
    try:
        _seed_bars(
            conn,
            "SYND",
            [
                Bar("2026-11-02", 100.0, 101.0, 99.0, 100.0, 1000.0),
                Bar("2026-11-03", 100.5, 101.5, 99.5, 101.0, 1000.0),
                Bar("2026-11-04", 101.0, 102.0, 100.0, 101.5, 1000.0),
            ],
            kind="etf",
        )
        conn.commit()
        y_429 = httpx.Client(
            base_url=yahoo.BASE_URL,
            transport=httpx.MockTransport(lambda req: httpx.Response(429, request=req)),
        )
        res = refresh.refresh_dividends(
            conn,
            y_429,
            ["SYND"],
            NOW,
            limiter=FAST_YAHOO_LIMITER,
            breaker=yahoo.YahooCircuitBreaker(max_consecutive=1),
            backoff_seconds=(0.0,),
            massive_http=m_http,
            massive_stock_limiter=FAST_MASSIVE_LIMITER,
            massive_sleeper=_zero_sleep,
        )
        assert len(res) == 1
        assert res[0].symbol == "DIV_SYND"
        assert res[0].status == "updated"
        assert store.get_dividends(conn, "SYND") == [
            ("2026-11-02", 0.50),
            ("2026-11-04", 0.75),
        ]
        assert store.get_dividend_coverage(conn, "SYND") == (
            "2026-11-02",
            "2026-11-04",
            "massive",
        )
    finally:
        conn.close()


def test_split_heal_immediately_resyncs_dividends_and_warns_gracefully_on_error(
    caplog: pytest.LogCaptureFixture,
):
    conn = db.connect(":memory:")
    try:
        stored_bars = [
            Bar("2026-11-30", 200.0, 202.0, 198.0, 200.0, 1000.0),
        ]
        _seed_bars(conn, "SYNS", stored_bars, kind="etf")
        store.replace_dividends(
            conn,
            "SYNS",
            "2026-11-30",
            "2026-11-30",
            [("2026-11-30", 2.00)],
            "yahoo",
            "2026-11-30T22:00:00+00:00",
        )
        conn.commit()

        t_nov30 = int(datetime(2026, 11, 30, 12, 0, tzinfo=UTC).timestamp() * 1000)
        t_dec01 = int(datetime(2026, 12, 1, 12, 0, tzinfo=UTC).timestamp() * 1000)

        def ok_handler(req: httpx.Request) -> httpx.Response:
            if req.url.path == "/v3/reference/splits":
                return httpx.Response(
                    200,
                    json={
                        "status": "OK",
                        "results": [
                            {"execution_date": "2026-12-01", "split_from": 1, "split_to": 2}
                        ],
                    },
                )
            elif "/v2/aggs/ticker/SYNS/range/1/day/" in req.url.path:
                return httpx.Response(
                    200,
                    json={
                        "status": "OK",
                        "results": [
                            {
                                "o": 100.0,
                                "h": 101.0,
                                "l": 99.0,
                                "c": 100.0,
                                "v": 2000,
                                "t": t_nov30,
                            },
                            {
                                "o": 100.5,
                                "h": 102.0,
                                "l": 99.5,
                                "c": 101.0,
                                "v": 2200,
                                "t": t_dec01,
                            },
                        ],
                    },
                )
            elif req.url.path == "/v3/reference/dividends":
                return httpx.Response(
                    200,
                    json={
                        "status": "OK",
                        "results": [{"ex_dividend_date": "2026-11-30", "cash_amount": 1.00}],
                    },
                )
            else:
                return httpx.Response(404)

        m_http = httpx.Client(
            base_url="https://massive.test", transport=httpx.MockTransport(ok_handler)
        )
        post_bars = [
            Bar("2026-11-30", 100.0, 101.0, 99.0, 100.0, 2000.0),
            Bar("2026-12-01", 100.5, 102.0, 99.5, 101.0, 2200.0),
        ]
        res = massive_refresh._apply_massive_stock_bars(
            conn,
            m_http,
            "SYNS",
            post_bars,
            {b.date: b for b in stored_bars},
            "2026-12-01",
            NOW,
            "2026-12-02T14:00:00+00:00",
            stock_limiter=FAST_MASSIVE_LIMITER,
            sleeper=_zero_sleep,
        )
        assert res.status == "revised"
        # Immediate post-split re-sync replaced stale $2.00 with split-adjusted $1.00!
        assert store.get_dividends(conn, "SYNS") == [("2026-11-30", 1.00)]
        assert store.get_dividend_coverage(conn, "SYNS") == (
            "2026-11-30",
            "2026-12-01",
            "massive",
        )

        # Network error during dividend re-sync logs warning without failing bar heal.
        def div_err_handler(req: httpx.Request) -> httpx.Response:
            if req.url.path == "/v3/reference/dividends":
                return httpx.Response(503)
            else:
                return ok_handler(req)

        m_err = httpx.Client(
            base_url="https://massive.test", transport=httpx.MockTransport(div_err_handler)
        )
        with caplog.at_level(logging.WARNING):
            res2 = massive_refresh._apply_massive_stock_bars(
                conn,
                m_err,
                "SYNS",
                post_bars,
                {b.date: b for b in stored_bars},
                "2026-12-01",
                NOW,
                "2026-12-02T14:00:00+00:00",
                stock_limiter=FAST_MASSIVE_LIMITER,
                sleeper=_zero_sleep,
            )
        assert res2.status == "revised"
        assert store.get_dividend_coverage(conn, "SYNS") is None
        assert any("Post-split dividend re-sync" in rec.message for rec in caplog.records)
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 2. Quarantine Heal, SKHY, BRK.B/BRK-B, CLI `tb data unquarantine` & Deploy
# ---------------------------------------------------------------------------


def test_skhy_adr_routing_and_brk_share_class_normalization():
    assert "SKHY" not in massive.NON_US_EXPLICIT_SYMBOLS
    assert "YCA.L" in massive.NON_US_EXPLICIT_SYMBOLS
    assert massive.is_stock_symbol("SKHY") is True
    assert massive.is_stock_symbol("YCA.L") is False
    assert massive.canonical_stock_symbol("BRK.B") == "BRK-B"
    assert massive.canonical_stock_symbol("BRK-B") == "BRK-B"
    assert massive.canonical_stock_symbol("BF.B") == "BF-B"
    assert massive.canonical_stock_symbol("YCA.L") == "YCA.L"
    assert massive.canonical_stock_symbol("CCO.TO") == "CCO.TO"
    assert massive.to_stock_ticker("BRK.B") == "BRK.B"
    assert massive.to_stock_ticker("BRK-B") == "BRK.B"


def test_non_us_yahoo_429_is_non_blocking_and_refresh_exits_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from app.actions.pipeline import bars as bars_pipeline
    from scripts import refresh as refresh_script

    assert yahoo.provider_symbol("YCA.L") == "YCA.L"
    conn = db.connect(":memory:")
    try:
        _seed_bars(
            conn,
            "YCA.L",
            [Bar("2026-11-30", 100.0, 102.0, 99.0, 101.0, 1000.0)],
            kind="stock",
            source="yahoo",
        )
        conn.commit()
        y_429 = httpx.Client(
            base_url=yahoo.BASE_URL,
            transport=httpx.MockTransport(lambda req: httpx.Response(429, request=req)),
        )
        try:
            res, _ = bars_pipeline._yahoo_refresh_one(
                conn,
                y_429,
                "YCA.L",
                NOW,
                limiter=FAST_YAHOO_LIMITER,
                breaker=yahoo.YahooCircuitBreaker(max_consecutive=5),
                allow_longbridge_fallback=False,
                backoff_seconds=(0.0,),
            )
            assert res.symbol == "YCA.L"
            assert res.status == "failed"
            assert res.non_blocking is True
            assert refresh.has_blocking_failure([res]) is False
        finally:
            y_429.close()

        # Verify yahoo_tail_syms passes widened (2.0, 6.0, 15.0) backoff schedule.
        seen_backoffs: list[tuple[float, ...] | None] = []
        orig_yahoo_refresh = bars_pipeline._yahoo_refresh_one

        def spy_yahoo_refresh(*args, **kwargs):
            seen_backoffs.append(kwargs.get("backoff_seconds"))
            return orig_yahoo_refresh(*args, **kwargs)

        monkeypatch.setattr(bars_pipeline, "_yahoo_refresh_one", spy_yahoo_refresh)
        m_dummy = httpx.Client(
            base_url="https://massive.test",
            transport=httpx.MockTransport(lambda req: httpx.Response(200, json={"results": []})),
        )
        y_tail_429 = httpx.Client(
            base_url=yahoo.BASE_URL,
            transport=httpx.MockTransport(lambda req: httpx.Response(429, request=req)),
        )
        monkeypatch.setattr(yahoo, "fetch_daily_with_events", _raise_rate_limit)
        try:
            tail_res = bars_pipeline.refresh_symbols_massive(
                conn,
                m_dummy,
                ["YCA.L"],
                NOW,
                yahoo_http=y_tail_429,
                yahoo_limiter=FAST_YAHOO_LIMITER,
                yahoo_breaker=yahoo.YahooCircuitBreaker(max_consecutive=5),
            )
            assert seen_backoffs == [(2.0, 6.0, 15.0)]
            assert tail_res[0].symbol == "YCA.L"
            assert tail_res[0].non_blocking is True
            assert refresh.has_blocking_failure(tail_res) is False
        finally:
            m_dummy.close()
            y_tail_429.close()
    finally:
        conn.close()

    # End-to-end `scripts.refresh.main(["YCA.L", "--source", "yahoo"])` exits 0 on 429.
    db_file = tmp_path / "yca_429.sqlite"
    c_init = db.connect(db_file)
    try:
        _seed_bars(
            c_init,
            "YCA.L",
            [Bar("2026-12-01", 100.0, 102.0, 99.0, 101.0, 1000.0)],
            kind="stock",
            source="yahoo",
        )
        c_init.commit()
    finally:
        c_init.close()

    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    monkeypatch.setattr(refresh_script, "_now", lambda: NOW)
    monkeypatch.setattr(yahoo, "BACKOFF_SECONDS", (0.0,))
    monkeypatch.setattr(yahoo, "RATE_LIMITER", FAST_YAHOO_LIMITER)
    monkeypatch.setattr(
        refresh_script.yahoo,
        "client",
        lambda: httpx.Client(
            base_url=yahoo.BASE_URL,
            transport=httpx.MockTransport(lambda req: httpx.Response(429, request=req)),
        ),
    )
    assert refresh_script.main(["YCA.L", "--source", "yahoo"]) == 0


def _raise_rate_limit(*args, **kwargs):
    raise yahoo.YahooRateLimitError("Yahoo 限流重试耗尽（HTTP 429）")


def test_unquarantine_action_and_cli_clear_and_heal(tmp_path: Path, capsys):
    db_file = tmp_path / "unq.sqlite"
    conn = db.connect(db_file)
    try:
        _seed_bars(
            conn,
            "SYNQ",
            [
                Bar("2020-01-02", 50.0, 51.0, 49.0, 50.0, 1000.0),
                Bar("2026-11-30", 100.0, 102.0, 99.0, 100.0, 1000.0),
            ],
            kind="stock",
            source="yahoo",
        )
        _seed_bars(
            conn,
            "BRK-B",
            [Bar("2026-11-30", 480.0, 482.0, 478.0, 480.0, 1000.0)],
            kind="stock",
            source="yahoo",
        )
        store.upsert_freshness(
            conn,
            dataset_key="SYNQ",
            dataset_group="bars",
            source="massive",
            as_of="2026-11-30",
            sla_sessions=1,
            state="quarantined",
            last_error="未解释的价格尺度断点",
            updated_at="2026-12-01T22:00:00+00:00",
        )
        store.upsert_freshness(
            conn,
            dataset_key="BRK-B",
            dataset_group="bars",
            source="massive",
            as_of="2026-11-30",
            sla_sessions=1,
            state="quarantined",
            last_error="未解释的价格尺度断点",
            updated_at="2026-12-01T22:00:00+00:00",
        )
        conn.commit()

        # 1. Dry-run CLI leaves quarantined untouched.
        rc_dry = cli_main(
            ["data", "unquarantine", "--all", "--dry-run", "--db", str(db_file)],
            now=NOW,
        )
        assert rc_dry == 0
        dry_out = json.loads(capsys.readouterr().out)
        assert dry_out["command"] == "data unquarantine"
        assert dry_out["dry_run"] is True
        assert store.list_freshness(conn)["SYNQ"]["state"] == "quarantined"

        # 2. Invalid CLI flag combos exit 10.
        rc_missing = cli_main(["data", "unquarantine", "--db", str(db_file)], now=NOW)
        assert rc_missing == 10
        capsys.readouterr()
        rc_both = cli_main(
            ["data", "unquarantine", "--all", "--symbol", "SYNQ", "--db", str(db_file)],
            now=NOW,
        )
        assert rc_both == 10
        capsys.readouterr()

        # 3. CLI clear via dot alias `BRK.B` resolves to canonical `BRK-B` cleanly.
        rc_brk = cli_main(
            ["data", "unquarantine", "--symbol", "BRK.B", "--db", str(db_file)],
            now=NOW,
        )
        assert rc_brk == 0
        brk_out = json.loads(capsys.readouterr().out)
        assert brk_out["data"]["cleared"] == ["BRK-B"]
        brk_fresh = store.list_freshness(conn)["BRK-B"]
        assert brk_fresh["state"] == "stale"
        assert brk_fresh["last_error"] is None

        # 4. Action with `heal=True` reconciles from Massive window (preserving pre-2Y).
        t_nov30 = int(datetime(2026, 11, 30, 12, 0, tzinfo=UTC).timestamp() * 1000)
        t_dec01 = int(datetime(2026, 12, 1, 12, 0, tzinfo=UTC).timestamp() * 1000)

        def heal_handler(req: httpx.Request) -> httpx.Response:
            if "/v2/aggs/ticker/SYNQ/range/1/day/" in req.url.path:
                return httpx.Response(
                    200,
                    json={
                        "status": "OK",
                        "results": [
                            {
                                "o": 103.0,
                                "h": 104.0,
                                "l": 102.0,
                                "c": 103.0,
                                "v": 1100,
                                "t": t_nov30,
                            },
                            {
                                "o": 103.5,
                                "h": 105.0,
                                "l": 103.0,
                                "c": 104.5,
                                "v": 1200,
                                "t": t_dec01,
                            },
                        ],
                    },
                )
            elif req.url.path == "/v3/reference/splits":
                return httpx.Response(200, json={"status": "OK", "results": []})
            else:
                return httpx.Response(404)

        m_http = httpx.Client(
            base_url="https://massive.test", transport=httpx.MockTransport(heal_handler)
        )
        healed = refresh.unquarantine_symbols(
            conn,
            all_quarantined=True,
            heal=True,
            now=NOW,
            source="massive",
            massive_http=m_http,
            massive_stock_limiter=FAST_MASSIVE_LIMITER,
            sleeper=_zero_sleep,
        )
        assert healed["cleared"] == ["SYNQ"]
        assert len(healed["healed"]) == 1
        assert healed["healed"][0]["status"] == "revised"
        q1_bars = {b.date: b for b in store.get_bars(conn, "SYNQ")}
        assert sorted(q1_bars) == ["2020-01-02", "2026-11-30", "2026-12-01"]
        assert q1_bars["2026-11-30"].close == pytest.approx(103.0)
        assert q1_bars["2026-12-01"].close == pytest.approx(104.5)
        q1_fresh = store.list_freshness(conn)["SYNQ"]
        assert q1_fresh["state"] == "ok"
        assert q1_fresh["last_error"] is None
    finally:
        conn.close()


def test_deploy_linux_checks_all_refresh_services_and_installs_catchup_weekly_timers(
    tmp_path: Path,
):
    deploy_script = REPO_ROOT / "scripts" / "deploy-linux.sh"
    chk = subprocess.run(["/bin/bash", "-n", str(deploy_script)], capture_output=True, text=True)
    assert chk.returncode == 0, chk.stderr

    repo = tmp_path / "repo"
    (repo / "frontend").mkdir(parents=True)
    (repo / "ops" / "systemd").mkdir(parents=True)
    for fname in (
        "tradingboard-refresh-catchup.service.tmpl",
        "tradingboard-refresh-catchup.timer",
        "tradingboard-refresh-weekly.service.tmpl",
        "tradingboard-refresh-weekly.timer",
    ):
        src = REPO_ROOT / "ops" / "systemd" / fname
        (repo / "ops" / "systemd" / fname).write_text(
            src.read_text(encoding="utf-8"), encoding="utf-8"
        )

    systemd_dir = tmp_path / "etc_systemd"
    systemd_dir.mkdir()
    stubs = tmp_path / "bin"
    stubs.mkdir()
    calls_log = tmp_path / "calls.log"

    _write_exec(
        stubs / "git",
        """#!/usr/bin/env bash
case "$1" in
  status) exit 0 ;;
  rev-parse) if [ "$2" = "--abbrev-ref" ]; then echo "main"; else echo "abc1234"; fi ;;
  fetch|pull) exit 0 ;;
esac
""",
    )
    _write_exec(
        stubs / "systemctl",
        f"""#!/usr/bin/env bash
echo "systemctl $*" >> "{calls_log}"
if [ "$1" = "is-active" ]; then
  printf 'inactive\\ninactive\\ninactive\\n'
  exit 3
fi
exit 0
""",
    )
    _write_exec(stubs / "make", "#!/usr/bin/env bash\nexit 0\n")
    _write_exec(stubs / "npm", "#!/usr/bin/env bash\nexit 0\n")
    _write_exec(stubs / "curl", "#!/usr/bin/env bash\nexit 0\n")

    env = {
        "PATH": f"{stubs}:/usr/bin:/bin",
        "HOME": str(tmp_path),
        "TB_REPO_ROOT": str(repo),
        "TB_SYSTEMD_DIR": str(systemd_dir),
        "TB_SYSTEMD_OUT": str(tmp_path / "rendered"),
        "TB_SYSTEMD_USER": "tbuser",
        "TB_SYSTEMD_PATH": "/opt/uv/bin:/usr/bin:/bin",
        "TB_GIT_BIN": str(stubs / "git"),
        "TB_SYSTEMCTL_BIN": str(stubs / "systemctl"),
        "TB_MAKE_BIN": str(stubs / "make"),
        "TB_NPM_BIN": str(stubs / "npm"),
        "TB_CURL_BIN": str(stubs / "curl"),
        "TB_USE_SUDO": "0",
        "TB_HEALTH_RETRIES": "1",
        "TB_HEALTH_SLEEP": "0",
        "TB_REFRESH_WAIT_SECONDS": "0",
        "TB_REFRESH_POLL_SECONDS": "1",
    }
    res = subprocess.run(["/bin/bash", str(deploy_script)], env=env, capture_output=True, text=True)
    assert res.returncode == 0, res.stderr

    calls = calls_log.read_text(encoding="utf-8").splitlines()
    is_active_calls = [c for c in calls if c.startswith("systemctl is-active")]
    assert len(is_active_calls) == 2
    for call in is_active_calls:
        assert "tradingboard-refresh.service" in call
        assert "tradingboard-refresh-catchup.service" in call
        assert "tradingboard-refresh-weekly.service" in call
    assert any("daemon-reload" in c for c in calls)
    assert any(
        "enable --now tradingboard-refresh-catchup.timer tradingboard-refresh-weekly.timer" in c
        for c in calls
    )
    for installed in (
        "tradingboard-refresh-catchup.service",
        "tradingboard-refresh-catchup.timer",
        "tradingboard-refresh-weekly.service",
        "tradingboard-refresh-weekly.timer",
    ):
        unit_text = (systemd_dir / installed).read_text(encoding="utf-8")
        assert "__REPO__" not in unit_text
        assert "__USER__" not in unit_text
        assert "__PATH__" not in unit_text

    # Also verify catchup service `activating` blocks deploy (no restart).
    _write_exec(
        stubs / "systemctl",
        """#!/usr/bin/env bash
if [ "$1" = "is-active" ]; then
  printf 'inactive\\nactivating\\ninactive\\n'
  exit 3
fi
exit 0
""",
    )
    blocked = subprocess.run(
        ["/bin/bash", str(deploy_script)], env=env, capture_output=True, text=True
    )
    assert blocked.returncode != 0
    assert "still active" in blocked.stderr


# ---------------------------------------------------------------------------
# 3. EDGAR 40-F, `not_applicable`, Catchup Fundamentals, FRED Cross-Check & Earnings Upsert
# ---------------------------------------------------------------------------


def test_edgar_40f_not_applicable_and_catchup_fundamentals_retry():
    assert {"40-F", "40-F/A"} <= edgar_facts.IFRS_20F_FORMS

    sub_40f = edgar.parse_submissions(
        {
            "cik": "0001594805",
            "name": "Canadian MJDS Corp",
            "filings": {
                "recent": {
                    "form": ["6-K", "40-F", "40-F/A"],
                    "accessionNumber": ["0001-26-000001", "0001-26-000002", "0001-26-000003"],
                    "filingDate": ["2026-05-01", "2026-03-01", "2026-04-01"],
                }
            },
        }
    )
    assert sub_40f.is_ifrs_20f is True
    assert sub_40f.latest_form == "40-F/A"
    assert sub_40f.latest_filed == "2026-04-01"

    conn = db.connect(":memory:")
    try:
        for sym in ("SYN_US", "SYN_CA", "SYN_OTC"):
            store.upsert_instrument(conn, sym, "stock", sym)
            store.insert_watchlist(conn, sym, "watch", False, NOW.isoformat())
        _seed_bars(
            conn,
            "SPY",
            [Bar("2026-12-01", 500.0, 502.0, 498.0, 501.0, 1e6)],
            kind="etf",
        )
        conn.commit()

        facts_fail_once = [True]

        def edgar_handler(req: httpx.Request) -> httpx.Response:
            if req.url.path.endswith("/company_tickers.json"):
                return httpx.Response(
                    200,
                    json={
                        "0": {"cik_str": 111111, "ticker": "SYN_US", "title": "Synth US"},
                        "1": {"cik_str": 222222, "ticker": "SYN_CA", "title": "Synth Canada"},
                    },
                )
            elif "/submissions/CIK0000111111.json" in req.url.path:
                return httpx.Response(
                    200,
                    json={
                        "cik": "0000111111",
                        "name": "Synth US",
                        "filings": {
                            "recent": {
                                "form": ["10-K"],
                                "accessionNumber": ["0001-26-000100"],
                                "filingDate": ["2026-11-01"],
                            }
                        },
                    },
                )
            elif "/submissions/CIK0000222222.json" in req.url.path:
                return httpx.Response(
                    200,
                    json={
                        "cik": "0000222222",
                        "name": "Synth Canada",
                        "filings": {
                            "recent": {
                                "form": ["40-F"],
                                "accessionNumber": ["0002-26-000200"],
                                "filingDate": ["2026-03-15"],
                            }
                        },
                    },
                )
            elif "/companyfacts/CIK0000111111.json" in req.url.path:
                if facts_fail_once[0]:
                    facts_fail_once[0] = False
                    return httpx.Response(503)
                else:
                    return httpx.Response(
                        200,
                        json={
                            "facts": {
                                "us-gaap": {
                                    "Revenues": {
                                        "units": {
                                            "USD": [
                                                {
                                                    "start": "2025-10-01",
                                                    "end": "2026-09-30",
                                                    "val": 1_000_000_000.0,
                                                    "form": "10-K",
                                                    "accn": "0001-26-000100",
                                                    "filed": "2026-11-01",
                                                }
                                            ]
                                        }
                                    }
                                }
                            }
                        },
                    )
            else:
                return httpx.Response(404)

        e_http = httpx.Client(
            base_url="https://data.sec.gov", transport=httpx.MockTransport(edgar_handler)
        )
        res1 = refresh.refresh_fundamentals_edgar(
            conn,
            e_http,
            ["SYN_US", "SYN_CA", "SYN_OTC"],
            NOW,
            edgar_limiter=FAST_EDGAR_LIMITER,
            enable_yahoo_estimates=False,
        )
        by_sym = {r.symbol: r for r in res1}
        assert by_sym["FUND_SYN_US"].status == "failed"
        assert by_sym["FUND_SYN_CA"].status == "unchanged"
        assert "40-F" in (by_sym["FUND_SYN_CA"].message or "")
        assert by_sym["FUND_SYN_OTC"].status == "unchanged"

        # Non-SEC OTC ticker is marked `not_applicable` (NOT `missing`) and excluded from SLA total!
        freshness.record_fetch_errors(conn, res1, NOW)
        snap1 = freshness.evaluate_freshness(conn, NOW, include_spx=False)
        freshness.persist_freshness(conn, snap1, NOW)
        conn.commit()
        by_item1 = {it.key: it for it in snap1.all_items}
        assert by_item1["FUND_SYN_OTC"].state == "not_applicable"
        assert by_item1["FUND_SYN_CA"].state == "ok"
        assert by_item1["FUND_SYN_US"].state == "stale"
        assert "FUND_SYN_OTC" not in {it.key for it in snap1.stale}
        assert store.list_freshness(conn)["FUND_SYN_OTC"]["state"] == "not_applicable"
        fund_grp1 = next(g for g in snap1.groups if g.key == "fundamentals")
        assert (fund_grp1.fresh, fund_grp1.total, fund_grp1.state) == (1, 2, "late")

        # Catchup retries stale `FUND_SYN_US` and heals fundamentals to 2/2 ok!
        catchup_res = refresh.refresh_catchup(
            conn,
            None,
            None,
            None,
            None,
            NOW,
            edgar_http=e_http,
            edgar_limiter=FAST_EDGAR_LIMITER,
        )
        by_cu = {r.symbol: r for r in catchup_res}
        assert by_cu["FUND_SYN_US"].status == "updated"
        snap2 = freshness.evaluate_freshness(conn, NOW, include_spx=False)
        fund_grp2 = next(g for g in snap2.groups if g.key == "fundamentals")
        assert (fund_grp2.fresh, fund_grp2.total, fund_grp2.state) == (2, 2, "ok")
    finally:
        conn.close()


def test_daily_refresh_wires_non_fatal_fred_rate_crosscheck(
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
):
    conn = db.connect(":memory:")
    try:
        _seed_bars(
            conn,
            "US3M",
            [Bar("2026-11-30", 4.50, 4.55, 4.45, 4.50, None)],
            kind="rate",
            source="yahoo",
        )
        conn.commit()

        seen_ids: list[str] = []

        def fred_handler(req: httpx.Request) -> httpx.Response:
            sid = req.url.params.get("id", "")
            seen_ids.append(sid)
            if sid == "DGS3MO":
                # 50bp divergence (> 15bp threshold) triggers non-fatal warning log!
                return httpx.Response(200, text="observation_date,DGS3MO\n2026-11-30,4.00\n")
            else:
                return httpx.Response(200, text=f"observation_date,{sid}\n2026-11-30,10.0\n")

        monkeypatch.setattr(refresh, "refresh_symbols", lambda *a, **k: [])
        monkeypatch.setattr(refresh, "refresh_shiller", lambda *a, **k: [])
        monkeypatch.setattr(refresh, "refresh_cboe", lambda *a, **k: [])
        monkeypatch.setattr(refresh, "refresh_cftc", lambda *a, **k: [])
        monkeypatch.setattr(refresh, "refresh_squeezemetrics", lambda *a, **k: [])

        fr_http = httpx.Client(
            base_url="https://fred.test", transport=httpx.MockTransport(fred_handler)
        )
        dummy_http = httpx.Client(
            base_url="https://dummy.test",
            transport=httpx.MockTransport(lambda r: httpx.Response(404)),
        )
        with caplog.at_level(logging.WARNING):
            resp = refresh.refresh(
                conn,
                dummy_http,
                fr_http,
                dummy_http,
                dummy_http,
                dummy_http,
                dummy_http,
                NOW,
                None,
            )
        assert len(resp.results) > 0
        assert "DGS3MO" in seen_ids
        assert any("FRED rate basis divergence" in rec.message for rec in caplog.records)
    finally:
        conn.close()


def test_replace_earnings_upserts_without_wiping_historical_dates():
    conn = db.connect(":memory:")
    try:
        store.replace_earnings(
            conn,
            [("SYN_A", "2026-01-28", "AMC", "confirmed", "nasdaq")],
            "2026-01-20T00:00:00+00:00",
        )
        store.replace_earnings(
            conn,
            [
                ("SYN_A", "2026-04-29", "BMO", "estimated", "nasdaq"),
                ("SYN_B", "2026-05-01", "AMC", "confirmed", "nasdaq"),
            ],
            "2026-04-20T00:00:00+00:00",
        )
        # Update existing row metadata without wiping other rows.
        store.replace_earnings(
            conn,
            [("SYN_A", "2026-04-29", None, "confirmed", "nasdaq")],
            "2026-04-25T00:00:00+00:00",
        )
        conn.commit()
        rows = store.earnings_rows(conn)
        assert rows == [
            ("SYN_A", "2026-01-28"),
            ("SYN_A", "2026-04-29"),
            ("SYN_B", "2026-05-01"),
        ]
        details = {(d["symbol"], d["report_date"]): d for d in store.earnings_details(conn)}
        # COALESCE preserved BMO timing when update passed None, while updating status!
        assert details[("SYN_A", "2026-04-29")]["timing"] == "BMO"
        assert details[("SYN_A", "2026-04-29")]["status"] == "confirmed"
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 4. SQLite Indexes, `get_bars` Date Pushdown, `verified_chain`, & No Full Scan
# ---------------------------------------------------------------------------


def test_sqlite_composite_indexes_migration_and_get_bars_date_pushdown(tmp_path: Path):
    # Upgrade a v21 DB -> latest (v22) preserving dataset_freshness rows and adding all 7+1 indexes.
    v21_path = tmp_path / "v21_upgrade.sqlite"
    raw = sqlite3.connect(v21_path)
    try:
        raw.executescript(db.SCHEMA.read_text())
        for idx, script in enumerate(db.MIGRATIONS[:21], start=1):
            raw.executescript(f"BEGIN; {script} PRAGMA user_version = {idx}; COMMIT;")
        raw.execute(
            "INSERT INTO dataset_freshness "
            "(dataset_key, dataset_group, source, as_of, sla_sessions, state, last_error, "
            "updated_at) "
            "VALUES ('SPY', 'bars', 'massive', '2026-12-01', 1, 'ok', NULL, '2026-12-01T22:00:00Z')"
        )
        raw.commit()
    finally:
        raw.close()

    conn = db.connect(v21_path)
    try:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == len(db.MIGRATIONS)
        assert store.list_freshness(conn)["SPY"]["state"] == "ok"

        indexes = {
            str(r[0])
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'").fetchall()
        }
        expected_indexes = {
            "idx_instruments_kind",
            "idx_event_trials_ver_hash_id",
            "idx_event_trials_ver_first",
            "idx_strategy_trials_proto_first",
            "idx_strategy_trials_fam_proto_verdict",
            "idx_events_status_key_ver",
            "idx_strategies_status_key_ver",
            "idx_simulation_runs_engine_created",
        }
        assert expected_indexes <= indexes

        # `get_bars` date pushdown returns exact slices using PK range seek.
        _seed_bars(
            conn,
            "SPY",
            [
                Bar("2026-11-25", 100.0, 101.0, 99.0, 100.0, 1e6),
                Bar("2026-11-27", 101.0, 102.0, 100.0, 101.0, 1e6),
                Bar("2026-11-30", 102.0, 103.0, 101.0, 102.0, 1e6),
                Bar("2026-12-01", 103.0, 104.0, 102.0, 103.0, 1e6),
            ],
            kind="etf",
        )
        conn.commit()
        assert [b.date for b in store.get_bars(conn, "SPY")] == [
            "2026-11-25",
            "2026-11-27",
            "2026-11-30",
            "2026-12-01",
        ]
        assert [b.date for b in store.get_bars(conn, "SPY", start_date="2026-11-27")] == [
            "2026-11-27",
            "2026-11-30",
            "2026-12-01",
        ]
        assert [b.date for b in store.get_bars(conn, "SPY", end_date="2026-11-30")] == [
            "2026-11-25",
            "2026-11-27",
            "2026-11-30",
        ]
        assert [
            b.date
            for b in store.get_bars(conn, "SPY", start_date="2026-11-27", end_date="2026-11-30")
        ] == ["2026-11-27", "2026-11-30"]
        plan = " ".join(
            str(r[3])
            for r in conn.execute(
                "EXPLAIN QUERY PLAN SELECT date, open, high, low, close, volume "
                "FROM daily_bars WHERE symbol = ? AND date >= ? AND date <= ? ORDER BY date",
                ("SPY", "2026-11-27", "2026-11-30"),
            ).fetchall()
        )
        assert "SEARCH daily_bars USING INDEX sqlite_autoindex_daily_bars_1" in plan
    finally:
        conn.close()


def test_evaluate_strategy_promote_eligibility_honors_verified_chain_kwarg(
    monkeypatch: pytest.MonkeyPatch,
):
    conn = db.connect(":memory:")
    try:
        raw_spec = {
            "schema_version": "strategy/1",
            "name": "Synth Chain Skip",
            "description": "Tests optional verified_chain kwarg",
            "category": "trend_following",
            "objective_enum": "risk_adjusted",
            "return_basis": "total_return",
            "universe": {"symbols": ["SPY"]},
            "regime": {
                "mode": "signal",
                "signal": {
                    "type": "primitive",
                    "kind": "close_above_sma",
                    "symbol": "SPY",
                    "window": 20,
                },
                "exposure_ladder": [0.0, 1.0],
            },
            "selection": {},
            "hysteresis": {"persist_days": 1, "min_hold_days": 0, "cooldown_days": 0},
            "sizing": {"mode": "single_asset", "max_single_weight": 1.0},
            "stops": {"mode": "none"},
            "execution": {"fill_convention": "next_open", "cash_yield": "US3M"},
        }
        parsed = sp.parse_strategy_spec(raw_spec)
        spec_json = json.dumps(raw_spec)
        spec_hash = parsed.spec_hash()

        calls = 0
        orig_verify = store.verify_strategy_trial_chain

        def spy_verify(c: sqlite3.Connection):
            nonlocal calls
            calls += 1
            return orig_verify(c)

        monkeypatch.setattr(store, "verify_strategy_trial_chain", spy_verify)

        # Passing `verified_chain=(False, ["tampered"])` short-circuits without calling verify.
        el_fail = store.evaluate_strategy_promote_eligibility(
            conn,
            engine_version="strategy-engine-v1.0",
            protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
            spec_hash=spec_hash,
            spec_json=spec_json,
            hypothesis_family="strategy:risk_adjusted:EQUITY_SPX",
            data_fingerprint="a" * 64,
            as_of="2026-12-01",
            verified_chain=(False, ["tampered"]),
        )
        assert el_fail.eligible is False
        assert el_fail.block_code == "ledger_chain_invalid"
        assert calls == 0

        # Passing `verified_chain=(True, [])` skips redundant verify and reaches normal G1 check.
        el_skip = store.evaluate_strategy_promote_eligibility(
            conn,
            engine_version="strategy-engine-v1.0",
            protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
            spec_hash=spec_hash,
            spec_json=spec_json,
            hypothesis_family="strategy:risk_adjusted:EQUITY_SPX",
            data_fingerprint="a" * 64,
            as_of="2026-12-01",
            verified_chain=(True, []),
        )
        assert calls == 0
        assert el_skip.block_code != "ledger_chain_invalid"

        # Default `verified_chain=None` preserves full verification call.
        store.evaluate_strategy_promote_eligibility(
            conn,
            engine_version="strategy-engine-v1.0",
            protocol_version=sp.STRATEGY_PROTOCOL_VERSION,
            spec_hash=spec_hash,
            spec_json=spec_json,
            hypothesis_family="strategy:risk_adjusted:EQUITY_SPX",
            data_fingerprint="a" * 64,
            as_of="2026-12-01",
        )
        assert calls == 1
    finally:
        conn.close()


def test_freshness_eliminates_daily_bars_full_scan_and_spy_full_history_load(
    monkeypatch: pytest.MonkeyPatch,
):
    conn = db.connect(":memory:")
    try:
        _seed_bars(
            conn,
            "SPY",
            [
                Bar("2026-11-30", 500.0, 502.0, 498.0, 500.0, 1e6),
                Bar("2026-12-01", 501.0, 503.0, 499.0, 502.0, 1e6),
            ],
            kind="etf",
        )
        _seed_bars(
            conn,
            "AAPL",
            [Bar("2026-12-01", 230.0, 232.0, 229.0, 231.0, 1e6)],
            kind="stock",
        )
        conn.commit()

        # Verify query plan for candidate SPX presence uses indexed PK lookup (zero table scan).
        plan_rows = conn.execute(
            "EXPLAIN QUERY PLAN "
            "WITH cand (symbol) AS (SELECT value FROM json_each(?1)) "
            "SELECT c.symbol FROM cand AS c "
            "WHERE EXISTS ("
            "  SELECT 1 FROM daily_bars AS b "
            "  WHERE b.symbol = c.symbol "
            "    AND b.source NOT IN ('basket', 'basket-v2:capped_cw')"
            ") ORDER BY c.symbol",
            (json.dumps(["AAPL", "MSFT"]),),
        ).fetchall()
        plan_text = " ".join(str(r[3]) for r in plan_rows)
        assert "SCAN daily_bars" not in plan_text
        assert "sqlite_autoindex_daily_bars_1 (symbol=?)" in plan_text

        # `evaluate_freshness` must NEVER call `store.get_bars` (no 8,000-bar SPY deserialization).
        def fail_get_bars(*args, **kwargs):
            raise AssertionError("evaluate_freshness must not call store.get_bars")

        monkeypatch.setattr(store, "get_bars", fail_get_bars)
        snap = freshness.evaluate_freshness(conn, NOW, include_spx=True)
        assert snap.expected_session == "2026-12-01"
        keys = {it.key for it in snap.all_items}
        assert "AAPL" in keys
        assert "MSFT" not in keys
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 5. CI Parallelism & Slow Perf Gate Marker Verification
# ---------------------------------------------------------------------------


def test_ci_workflow_uses_xdist_and_perf_gate_is_marked_slow():
    from tests import test_strategy_validation as tsv

    markers = [
        m.name
        for m in getattr(tsv.test_perf_gate_n50_t10000_within_5_minute_budget, "pytestmark", [])
    ]
    assert "slow" in markers
    ci_text = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    expected_cmd = (
        'uv run pytest -n auto --dist worksteal -m "not slow" -k "not perf_gate" -q '
        '&& uv run pytest -m "not slow" -k "perf_gate" -q'
    )
    assert expected_cmd in ci_text
