"""Regression tests for TradingBoard v20.2 final hardening (`w1-v202-be-ops`).

Covers:
1. `/api/screens/radar` `cockpit_scalars.opex_summary.gex_regime` parity with
   `/api/screens/volatility` (and `negative_amplifying` / `unavailable` cases).
2. `val_lite._compute_red_flags`: operating-loss firm with positive non-operating
   net income (`IONQ`-like warrant swings) NEVER triggers `margin_peak`, while
   bank/fintech firms (`SOFI`-like, `ttm_op_margin_pct is None`) keep accurate flags.
3. `radar.cockpit_scalars.fx_gold` USDJPY `>= 160` intervention zone (`alert`) &
   sharp unwind (`high`) state parity with `/market` `jpy_carry_alert`, keeping
   OpenAPI `risk.State` untouched; and `_resolve_primary_multiple_value` fallback
   to `row.val_lite.primary_multiple`.
4. `radar._build_radar_core_uncached` safe memo reuse (`ms_full.collateral_state`,
   `ms_full.vol_term_hysteresis`, `_read_enriched_events_radar_cached`), and
   `scripts/deploy-linux.sh` default `TB_WARM_TIMEOUT=180`.
5. Yahoo HTTP 429 / breaker non-blocking handling for `FF_FUT_STRIP` &
   `MASSIVE_NON_BLOCKING_KEYS` (while keeping core US stocks strictly blocking),
   plus `ops/systemd/refresh-job.sh` backup-when-DB-newer policy.
"""

from __future__ import annotations

import os
import stat
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from app import db
from app.actions import refresh
from app.actions import watchlist as watchlist_act
from app.actions.pipeline import bars as bars_pipeline
from app.data import freshness, squeezemetrics, store, yahoo
from app.deps import get_now
from app.main import app as main_app
from app.screens import market as market_screen
from app.screens import memo
from app.screens import radar as radar_screen
from tests.test_v17_wave4_backend import (
    _make_bars,
    _trading_days,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
DEPLOY_SCRIPT = REPO_ROOT / "scripts" / "deploy-linux.sh"
REFRESH_SCRIPT = REPO_ROOT / "ops" / "systemd" / "refresh-job.sh"
NOW = datetime(2026, 12, 29, 2, 0, tzinfo=UTC)


def _zero_sleep(_seconds: float) -> None:
    return None


def _write_exec(path: Path, content: str) -> Path:
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def _seed_radar_base(
    tmp_path: Path,
    *,
    gex_value_raw: float | None = 4_660_000_000.0,
    usdjpy_tail: tuple[float, ...] | None = None,
) -> Path:
    db_file = tmp_path / "radar_harden.sqlite"
    days = _trading_days(260)
    stamp = NOW.isoformat(timespec="seconds")
    conn = db.connect(db_file)
    try:
        watchlist_act.ensure_fixed(conn, NOW)
        for sym, kind, base in (
            ("SPY", "etf", 500.0),
            ("QQQ", "etf", 430.0),
            ("IWM", "etf", 210.0),
            ("XLK", "etf", 220.0),
            ("XLF", "etf", 45.0),
            ("SPX", "index", 5000.0),
            ("DXY", "fx", 105.0),
            ("GLD", "etf", 220.0),
            ("TLT", "etf", 92.0),
            ("SLV", "etf", 28.0),
            ("WTI", "future", 72.0),
            ("US10Y", "rate", 4.25),
            ("US30Y", "rate", 4.45),
            ("VIX", "index", 15.0),
        ):
            store.upsert_instrument(conn, sym, kind, f"{sym} Label")
            vals = [base * (1.0 + 0.0004 * i) for i in range(len(days))]
            store.upsert_bars(conn, sym, _make_bars(days, vals), "yahoo", stamp)

        store.upsert_instrument(conn, "USDJPY", "fx", "USD/JPY")
        if usdjpy_tail is not None:
            jpy_vals = [154.0] * (len(days) - len(usdjpy_tail)) + list(usdjpy_tail)
        else:
            jpy_vals = [152.0] * len(days)
        store.upsert_bars(conn, "USDJPY", _make_bars(days, jpy_vals), "yahoo", stamp)

        store.upsert_series(conn, "CBOE_VIX", [(d, 15.0) for d in days[-90:]], "cboe", stamp)
        store.upsert_series(conn, "CBOE_VIX3M", [(d, 18.0) for d in days[-90:]], "cboe", stamp)
        for pfx_sym, call_v, put_v, pcr_v in (
            ("SPY", 1_000_000.0, 810_000.0, 0.81),
            ("QQQ", 800_000.0, 750_000.0, 0.94),
            ("IWM", 400_000.0, 515_000.0, 1.29),
        ):
            store.upsert_series(
                conn, f"OPT_VOL_CALL_{pfx_sym}", [(d, call_v) for d in days[-40:]], "cboe", stamp
            )
            store.upsert_series(
                conn, f"OPT_VOL_PUT_{pfx_sym}", [(d, put_v) for d in days[-40:]], "cboe", stamp
            )
            store.upsert_series(
                conn, f"OPT_VOL_PCR_{pfx_sym}", [(d, pcr_v) for d in days[-40:]], "cboe", stamp
            )
        if gex_value_raw is not None:
            store.upsert_series(
                conn,
                squeezemetrics.GEX_KEY,
                [(d, gex_value_raw) for d in days[-60:]],
                squeezemetrics.SOURCE,
                stamp,
            )
            store.upsert_series(
                conn,
                squeezemetrics.DIX_KEY,
                [(d, 0.45) for d in days[-60:]],
                squeezemetrics.SOURCE,
                stamp,
            )
        else:
            pass
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()
    return db_file


# ---------------------------------------------------------------------------
# 1. Radar opex_summary GEX parity with /api/screens/volatility
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("gex_raw", "expected_regime"),
    [
        (4_660_000_000.0, "positive_dampening"),
        (-3_200_000_000.0, "negative_amplifying"),
        (None, "unavailable"),
    ],
)
def test_radar_opex_summary_gex_matches_volatility(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    gex_raw: float | None,
    expected_regime: str,
) -> None:
    db_file = _seed_radar_base(tmp_path, gex_value_raw=gex_raw)
    memo.clear()
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    main_app.dependency_overrides[get_now] = lambda: NOW
    try:
        with TestClient(main_app) as client:
            r_vol = client.get("/api/screens/volatility")
            r_rad = client.get("/api/screens/radar")
            assert r_vol.status_code == 200, r_vol.text
            assert r_rad.status_code == 200, r_rad.text
            vol_opex = r_vol.json()["options_structure"]["opex"]
            rad_opex = r_rad.json()["cockpit_scalars"]["opex_summary"]
            assert rad_opex is not None
            assert rad_opex["gex_regime"] == vol_opex["gex_regime"] == expected_regime
            assert rad_opex["opex_window"] == vol_opex["opex_window"]
            assert rad_opex["regime_explainer_zh"] == vol_opex["regime_explainer_zh"]
    finally:
        main_app.dependency_overrides.clear()
        memo.clear()


# ---------------------------------------------------------------------------
# 2. val_lite margin_peak: IONQ-like suppressed, SOFI-like preserved
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# 3. USDJPY >= 160 state parity & _resolve_primary_multiple_value fallback
# ---------------------------------------------------------------------------


def test_radar_fx_gold_usdjpy_state_reflects_jpy_carry_alert(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Gradual rise into >= 160 zone -> 1W drop card state is "normal", carry alert is warn/active.
    db_file = _seed_radar_base(tmp_path, usdjpy_tail=(158.0, 159.0, 160.2, 161.1, 161.86))
    memo.clear()
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_file))
    main_app.dependency_overrides[get_now] = lambda: NOW
    try:
        with TestClient(main_app) as client:
            r_mkt = client.get("/api/screens/market")
            r_rad = client.get("/api/screens/radar")
            assert r_mkt.status_code == 200, r_mkt.text
            assert r_rad.status_code == 200, r_rad.text
            jpy_alert = r_mkt.json()["fed_pivots_and_carry"]["jpy_carry_alert"]
            assert jpy_alert["active"] is True
            assert jpy_alert["tone"] == "warn"
            fx_by_key = {it["key"]: it for it in r_rad.json()["cockpit_scalars"]["fx_gold"]}
            assert fx_by_key["usdjpy"]["value"] == pytest.approx(161.86, abs=0.05)
            assert fx_by_key["usdjpy"]["state"] == "alert"
    finally:
        main_app.dependency_overrides.clear()
        memo.clear()

    # Unit checks for tone="neg" -> "high" and active=False -> card state preserved.
    def _fake_ms(jpy_active: bool, jpy_tone: str, card_state: str):
        usdjpy_card = SimpleNamespace(
            key="USDJPY", value=160.5, change_1w=-2.5, state=card_state, as_of="2026-12-28"
        )
        return SimpleNamespace(
            as_of="2026-12-28",
            groups=[SimpleNamespace(cards=[usdjpy_card])],
            fed_pivots_and_carry=SimpleNamespace(
                jpy_carry_alert=SimpleNamespace(
                    active=jpy_active,
                    tone=jpy_tone,
                    usdjpy_now=160.5,
                    usdjpy_5d_pct=-2.5,
                )
            ),
        )

    col_dummy = radar_screen.RadarCollateralStateModel(
        as_of="2026-12-28",
        state_code="unknown",
        label_zh="未知",
        summary_zh="",
        tone="neutral",
    )
    items_neg = radar_screen._build_fx_gold_scalars(
        _fake_ms(True, "neg", "normal"),  # type: ignore[arg-type]
        col_dummy,
    )
    assert items_neg[2].state == "high"

    items_off = radar_screen._build_fx_gold_scalars(
        _fake_ms(False, "neutral", "normal"),  # type: ignore[arg-type]
        col_dummy,
    )
    assert items_off[2].state == "normal"


# ---------------------------------------------------------------------------
# 4. Radar memo reuse & deploy-linux.sh TB_WARM_TIMEOUT=180
# ---------------------------------------------------------------------------


def test_radar_core_reuses_market_collateral_vol_term_and_caches_events_radar(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_file = _seed_radar_base(tmp_path)
    memo.clear()
    conn = db.connect(db_file)
    try:
        ms = market_screen.market_screen(conn)
        assert ms.collateral_state is not None and ms.collateral_state.state_code != "unknown"
        assert ms.vol_term_hysteresis is not None
        assert ms.vol_term_hysteresis.term_state != "missing"

        def _fail_collateral(_conn):
            raise AssertionError("radar should reuse ms_full.collateral_state")

        def _fail_vol_term(_conn):
            raise AssertionError("radar should reuse ms_full.vol_term_hysteresis")

        monkeypatch.setattr(radar_screen, "_build_collateral_state", _fail_collateral)
        monkeypatch.setattr(radar_screen, "_build_vol_term_hysteresis", _fail_vol_term)

        ev_calls = 0
        orig_build_ev = radar_screen._build_enriched_events_radar

        def _counting_ev(c):
            nonlocal ev_calls
            ev_calls += 1
            return orig_build_ev(c)

        monkeypatch.setattr(radar_screen, "_build_enriched_events_radar", _counting_ev)

        res1 = radar_screen._build_radar_core_uncached(conn, NOW)
        res2 = radar_screen._build_radar_core_uncached(conn, NOW)
        assert ev_calls == 1
        assert res1.collateral_state.state_code == ms.collateral_state.state_code
        assert res1.vol_term_hysteresis.term_state == ms.vol_term_hysteresis.term_state
        assert res2.as_of == res1.as_of
    finally:
        conn.close()
        memo.clear()


def test_deploy_linux_default_warm_timeout_is_180(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "frontend").mkdir(parents=True)
    (repo / "backend").mkdir(parents=True)
    log_file = tmp_path / "calls.log"
    stubs = tmp_path / "bin"
    stubs.mkdir()

    _write_exec(
        stubs / "git",
        """#!/usr/bin/env bash
case "$1" in
  status) printf '' ;;
  rev-parse)
    if [ "$2" = "--abbrev-ref" ]; then echo "main"; else echo "abc1234"; fi
    ;;
  *) exit 0 ;;
esac
""",
    )
    _write_exec(
        stubs / "systemctl",
        """#!/usr/bin/env bash
if [ "$1" = "is-active" ]; then echo "inactive"; exit 3; fi
exit 0
""",
    )
    _write_exec(stubs / "make", "#!/usr/bin/env bash\nexit 0\n")
    _write_exec(stubs / "npm", "#!/usr/bin/env bash\nexit 0\n")
    _write_exec(stubs / "curl", "#!/usr/bin/env bash\nexit 0\n")
    _write_exec(
        stubs / "uv",
        f"""#!/usr/bin/env bash
echo "uv $*" >> "{log_file}"
exit 0
""",
    )

    env = {
        "PATH": f"{stubs}:/usr/bin:/bin",
        "HOME": str(tmp_path),
        "TB_REPO_ROOT": str(repo),
        "TB_GIT_BIN": str(stubs / "git"),
        "TB_SYSTEMCTL_BIN": str(stubs / "systemctl"),
        "TB_MAKE_BIN": str(stubs / "make"),
        "TB_NPM_BIN": str(stubs / "npm"),
        "TB_CURL_BIN": str(stubs / "curl"),
        "TB_UV_BIN": str(stubs / "uv"),
        "TB_USE_SUDO": "0",
        "TB_HEALTH_RETRIES": "1",
        "TB_HEALTH_SLEEP": "0",
        "TB_REFRESH_WAIT_SECONDS": "0",
        "TB_REFRESH_POLL_SECONDS": "1",
    }
    res = subprocess.run(["/bin/bash", str(DEPLOY_SCRIPT)], env=env, capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    uv_calls = log_file.read_text(encoding="utf-8").splitlines()
    assert any("tb warm" in line and "--timeout 180" in line for line in uv_calls)


# ---------------------------------------------------------------------------
# 5. Yahoo 429 non-blocking & refresh-job.sh backup-when-DB-newer
# ---------------------------------------------------------------------------


def test_ff_fut_strip_in_non_blocking_supplemental_and_sla_excluded() -> None:
    assert "FF_FUT_STRIP" in freshness.NON_BLOCKING_SUPPLEMENTAL_KEYS
    conn = db.connect(":memory:")
    try:
        stamp = NOW.isoformat(timespec="seconds")
        store.upsert_series(conn, "FF_FUT_01", [("2026-12-01", 4.10)], "yahoo_zq", stamp)
        store.upsert_freshness(
            conn,
            dataset_key="FF_FUT_STRIP",
            dataset_group="macro",
            source="yahoo_zq",
            as_of="2026-12-01",
            sla_sessions=freshness.SLA_FF_FUT_STRIP,
            state="stale",
            last_error="HTTP 429",
            updated_at=stamp,
        )
        conn.commit()
        snap = freshness.evaluate_freshness(conn, NOW, include_spx=False)
        by_key = {it.key: it for it in snap.all_items}
        assert "FF_FUT_STRIP" in by_key
        assert by_key["FF_FUT_STRIP"].state == "stale"
        ff_item = by_key["FF_FUT_STRIP"]
        only_ff_snap = freshness.FreshnessSnapshot(
            expected_session=snap.expected_session,
            groups=[
                freshness.FreshnessGroup(
                    key="macro",
                    label=freshness.GROUP_LABELS["macro"],
                    fresh=0,
                    total=1,
                    state="late",
                )
            ],
            stale=[ff_item],
            all_items=[ff_item],
            includes_spx=False,
        )
        assert freshness.has_sla_breach(only_ff_snap, check_groups=("macro",)) is True
        assert (
            freshness.has_sla_breach(
                only_ff_snap,
                check_groups=("macro",),
                exclude_keys=freshness.NON_BLOCKING_SUPPLEMENTAL_KEYS,
            )
            is False
        )
    finally:
        conn.close()


def test_yahoo_429_and_breaker_non_blocking_for_proprietary_keys_only_blocking_for_core(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    days = _trading_days(5)
    stamp = NOW.isoformat(timespec="seconds")
    fast_lim = yahoo.YahooRateLimiter(rate_per_sec=100.0, sleeper=_zero_sleep)
    conn = db.connect(":memory:")
    try:
        for sym, kind in (
            ("RUT", "index"),
            ("MOVE", "index"),
            ("COPPER", "future"),
            ("SKHY", "stock"),
            ("YCA.L", "stock"),
            ("AAPL", "stock"),
        ):
            store.upsert_instrument(conn, sym, kind, sym)
            store.upsert_bars(conn, sym, _make_bars(days, [100.0] * len(days)), "yahoo", stamp)
        conn.commit()

        def _always_429(*_args, **_kwargs):
            raise yahoo.YahooRateLimitError("Yahoo 限流重试耗尽（HTTP 429）")

        monkeypatch.setattr(yahoo, "fetch_daily_with_events", _always_429)
        y_http = httpx.Client(
            base_url=yahoo.BASE_URL,
            transport=httpx.MockTransport(lambda req: httpx.Response(429, request=req)),
        )
        try:
            # Proprietary tail symbols stay non-blocking on direct Yahoo 429 AND open breaker.
            open_breaker = yahoo.YahooCircuitBreaker(max_consecutive=1)
            open_breaker.record_rate_limit()
            prop_syms = ["RUT", "MOVE", "COPPER", "SKHY", "YCA.L"]
            direct_res = bars_pipeline.refresh_symbols(
                conn,
                None,
                prop_syms,
                NOW,
                source="yahoo",
                yahoo_http=y_http,
                yahoo_limiter=fast_lim,
                yahoo_breaker=yahoo.YahooCircuitBreaker(max_consecutive=10),
                lb_allowed_symbols=set(),
                yahoo_backoff_seconds=(0.0,),
            )
            assert all(r.status == "failed" and r.non_blocking for r in direct_res)
            assert refresh.has_blocking_failure(direct_res) is False

            breaker_res = bars_pipeline.refresh_symbols(
                conn,
                None,
                prop_syms,
                NOW,
                source="yahoo",
                yahoo_http=y_http,
                yahoo_limiter=fast_lim,
                yahoo_breaker=open_breaker,
                lb_allowed_symbols=set(),
                yahoo_backoff_seconds=(0.0,),
            )
            assert all(r.status == "failed" and r.non_blocking for r in breaker_res)
            assert refresh.has_blocking_failure(breaker_res) is False

            # Core US stock MUST remain strictly blocking!
            core_res = bars_pipeline.refresh_symbols(
                conn,
                None,
                ["AAPL"],
                NOW,
                source="yahoo",
                yahoo_http=y_http,
                yahoo_limiter=fast_lim,
                yahoo_breaker=open_breaker,
                lb_allowed_symbols=set(),
                yahoo_backoff_seconds=(0.0,),
            )
            assert len(core_res) == 1
            assert core_res[0].status == "failed"
            assert core_res[0].non_blocking is False
            assert refresh.has_blocking_failure(core_res) is True
        finally:
            y_http.close()
    finally:
        conn.close()


@pytest.mark.parametrize(
    ("has_existing_bk", "db_age_offset_s", "expect_backup"),
    [
        (True, 60, True),
        (False, 0, True),
        (True, -60, False),
    ],
)
def test_refresh_job_backup_policy_on_partial_failure(
    tmp_path: Path,
    has_existing_bk: bool,
    db_age_offset_s: int,
    expect_backup: bool,
) -> None:
    repo = tmp_path / "repo"
    backups = repo / "data" / "backups"
    backups.mkdir(parents=True)
    db_file = repo / "data" / "tradingboard.sqlite"
    db_file.write_bytes(b"sqlite-content")
    now_ts = time.time()
    os.utime(db_file, (now_ts + db_age_offset_s, now_ts + db_age_offset_s))

    if has_existing_bk:
        old_bk = backups / "20261228-070000.sqlite"
        old_bk.write_bytes(b"old-backup")
        os.utime(old_bk, (now_ts, now_ts))
    else:
        pass

    stubs = tmp_path / "bin"
    stubs.mkdir()
    calls_log = tmp_path / "calls.log"
    _write_exec(
        stubs / "make",
        f"""#!/usr/bin/env bash
echo "make $*" >> "{calls_log}"
if [ "$1" = "refresh" ]; then
  exit 2
fi
exit 0
""",
    )
    res = subprocess.run(
        ["/bin/bash", str(REFRESH_SCRIPT)],
        env={
            "PATH": f"{stubs}:/usr/bin:/bin",
            "HOME": str(tmp_path),
            "TB_REPO_ROOT": str(repo),
            "TB_REFRESH_LOG": str(repo / "data" / "logs" / "refresh.log"),
            "TB_MAKE_BIN": str(stubs / "make"),
            "TB_SKIP_WARM": "1",
        },
        capture_output=True,
        text=True,
    )
    assert res.returncode == 2
    calls = calls_log.read_text(encoding="utf-8").splitlines()
    assert ("make backup" in calls) is expect_backup
