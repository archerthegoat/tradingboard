"""Wave D1 adversarial tests: dual-token & fail-closed control-plane physical isolation.

Covers:
1. Fail-closed defaults (`resolve_oos_peek_policy() == "human_only"`,
   `resolve_request_actor(None) == "agent"`).
2. HTTP `TB_AGENT_TOKEN` succeeds on standard writes (`explore`, `simulate`, `dossier`,
   `watchlist`, `create`, `archive`, `unpublish`), and is PERMANENTLY denied (`403`) on
   `events promote-check`, `events publish`, `strategies promote-check`, `strategies promote`
   even with spoofed `X-TB-Actor: human`, body `actor="human"`, header smuggling
   (`X-TB-Human-Token: <agent>` / `Bearer <agent>`), or `TB_OOS_PEEK_POLICY=confirm`.
3. HTTP missing `TB_HUMAN_TOKEN` fails closed (`403`) on all 4 privileged endpoints under
   default `human_only`, even with spoofed `X-TB-Actor: human`.
4. HTTP valid `TB_HUMAN_TOKEN` succeeds on privileged endpoints via `X-TB-Human-Token` or
   `Authorization: Bearer`, cryptographically proving `actor="human"` even when `X-TB-Actor`
   is omitted; explicit `X-TB-Actor: agent` still fails closed (`403`).
5. Local `--db` CLI with bare `--actor human` (no `TB_HUMAN_TOKEN`) returns exit `14` on all
   4 privileged commands (`promote-check` / `publish` / `promote`).
6. Local `--db` CLI with `TB_AGENT_TOKEN` only (no `TB_HUMAN_TOKEN`), duplicate
   `TB_AGENT_TOKEN == TB_HUMAN_TOKEN`, or explicit `--actor agent` returns exit `14`.
7. Local `--db` CLI with valid `TB_HUMAN_TOKEN` succeeds and persists `actor="human"`.
8. HTTP `--api` CLI transport sends `X-TB-Agent-Token` on standard writes, NEVER upgrades
   `TB_AGENT_TOKEN` to `X-TB-Human-Token` on privileged commands (maps HTTP 403 -> exit `14`),
   and succeeds with `TB_HUMAN_TOKEN`.
9. Legacy `TB_WRITE_TOKEN` emits a throttled deprecation warning and is disabled once
   `TB_AGENT_TOKEN` or `TB_HUMAN_TOKEN` is configured.
"""

from __future__ import annotations

import json
import logging
import math
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import db, deps
from app.cli import main as cli_main
from app.cli import ops_cmd
from app.cli.errors import EXIT_AUTH_REQUIRED, EXIT_OK, CliError
from app.cli.transport import ActorContext, ApiClient, CliRuntime
from app.data import store
from app.domain.bars import Bar
from app.domain.events_validation import FINAL_OOS_START
from app.main import app
from app.screens import memo

NOW = datetime(2026, 12, 1, 15, 0, tzinfo=UTC)
AGENT_SECRET = "tb-d1-agent-secret-token"
HUMAN_SECRET = "tb-d1-human-secret-token"
LEGACY_SECRET = "tb-d1-legacy-write-token"


def _trading_days(start: date, count: int) -> list[str]:
    out: list[str] = []
    cur = start
    while len(out) < count:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        else:
            pass
        cur += timedelta(days=1)
    return out


def _make_bars(
    days: list[str],
    *,
    base: float = 100.0,
    drift: float = 0.0004,
    amp: float = 0.012,
    phase: int = 1,
) -> list[Bar]:
    bars: list[Bar] = []
    price = base
    for idx, day in enumerate(days):
        ret = drift + amp * math.sin((idx + phase) * 0.21)
        nxt = max(5.0, price * (1.0 + ret))
        hi = max(price, nxt) * 1.005
        lo = min(price, nxt) * 0.995
        bars.append(
            Bar(
                date=day,
                open=round(price, 4),
                high=round(hi, 4),
                low=round(lo, 4),
                close=round(nxt, 4),
                volume=1_000_000.0 + float((idx % 17) * 20_000),
            )
        )
        price = nxt
    return bars


def _seed_d1_db(db_path: Path) -> None:
    """Seed a 17-year synthetic database with strong Dev+OOS event & ETF series for D1 tests."""
    days = _trading_days(date(2010, 1, 4), 4300)
    oos_idx = next(i for i, d in enumerate(days) if d >= FINAL_OOS_START)

    dev_starts = [260 + i * 220 for i in range(13) if 260 + i * 220 + 80 < oos_idx]
    oos_starts = [
        oos_idx + 40 + i * 180 for i in range(4) if oos_idx + 40 + i * 180 + 80 < len(days)
    ]

    dxy_vals = [100.0] * len(days)
    boost_days: set[int] = set()
    for st in dev_starts + oos_starts:
        for k in range(12):
            if st + k < len(days):
                dxy_vals[st + k] = 160.0
            else:
                pass
        for k in range(1, 64):
            if st + k < len(days):
                boost_days.add(st + k)
            else:
                pass

    spx_bars: list[Bar] = []
    spy_bars: list[Bar] = []
    price = 1000.0
    for idx, day in enumerate(days):
        noise = 0.0004 * math.sin(idx * 0.37)
        ret = (0.0022 + noise) if idx in boost_days else (0.00025 + noise)
        nxt = max(50.0, price * (1.0 + ret))
        hi = max(price, nxt) * 1.004
        lo = min(price, nxt) * 0.996
        spx_bars.append(
            Bar(
                date=day,
                open=round(price, 4),
                high=round(hi, 4),
                low=round(lo, 4),
                close=round(nxt, 4),
                volume=2_000_000.0,
            )
        )
        spy_bars.append(
            Bar(
                date=day,
                open=round(price / 10.0, 4),
                high=round(hi / 10.0, 4),
                low=round(lo / 10.0, 4),
                close=round(nxt / 10.0, 4),
                volume=5_000_000.0,
            )
        )
        price = nxt

    dxy_bars = [
        Bar(
            date=day,
            open=v,
            high=v + 0.5,
            low=v - 0.5,
            close=v,
            volume=0.0,
        )
        for day, v in zip(days, dxy_vals, strict=True)
    ]

    conn = db.connect(db_path)
    try:
        stamp = NOW.isoformat(timespec="seconds")
        store.upsert_instrument(conn, "SPX", "index", "S&P 500")
        store.upsert_bars(conn, "SPX", spx_bars, "synthetic", stamp)
        store.upsert_instrument(conn, "DXY", "index", "US Dollar Index")
        store.upsert_bars(conn, "DXY", dxy_bars, "synthetic", stamp)
        store.upsert_instrument(conn, "SPY", "etf", "S&P 500 ETF")
        store.upsert_bars(conn, "SPY", spy_bars, "synthetic", stamp)
        store.upsert_instrument(conn, "XLK", "etf", "Tech ETF")
        store.upsert_bars(
            conn,
            "XLK",
            _make_bars(days, base=80.0, drift=0.0005, amp=0.011, phase=3),
            "synthetic",
            stamp,
        )
        store.upsert_instrument(conn, "STOCK_D1", "stock", "Synth D1 Corp")
        store.upsert_bars(
            conn,
            "STOCK_D1",
            _make_bars(days[-600:], base=120.0, drift=0.0005, amp=0.01, phase=2),
            "synthetic",
            stamp,
        )
        store.insert_watchlist(conn, "STOCK_D1", "watch", False, stamp)
        store.upsert_instrument(conn, "HYG", "etf", "HYG")
        store.upsert_bars(
            conn, "HYG", [Bar(d, 80.0, 80.0, 80.0, 80.0, 2e7) for d in days], "synthetic", stamp
        )
        store.upsert_instrument(conn, "IEF", "etf", "IEF")
        store.upsert_bars(
            conn, "IEF", [Bar(d, 95.0, 95.0, 95.0, 95.0, 2e7) for d in days], "synthetic", stamp
        )
        store.upsert_series(conn, "HY_OAS", [(d, 2.8) for d in days], "synthetic", stamp)
        store.upsert_series(conn, "US3M", [(d, 2.5) for d in days], "synthetic", stamp)
        store.replace_dividends(conn, "SPY", days[0], days[-1], [], "synthetic", stamp)
        store.replace_dividends(conn, "XLK", days[0], days[-1], [], "synthetic", stamp)
        store.bump_generation(conn)
        conn.commit()
    finally:
        conn.close()


def _event_spec(key: str = "d1_dxy_signal") -> dict[str, Any]:
    return {
        "key": key,
        "name": "D1 美元高位脉冲",
        "rationale": "用于验证 D1 物理隔离与 OOS 揭封权限",
        "conditions": [{"kind": "value", "reading": "DXY", "op": "ge", "threshold": 130.0}],
        "gate": {
            "metric": "return",
            "direction": "better",
            "primary_horizon": 63,
            "min_samples": 100,
            "min_spread_pp": 1.5,
            "min_independent_episodes": 4,
        },
        "prompt_active": "美元高位成立",
        "prompt_inactive": "美元高位未成立",
        "control_mode": "non_triggered",
        "invalidation_conditions": ["样本外超额收益转负"],
    }


def _strategy_spec() -> dict[str, Any]:
    return {
        "schema_version": "strategy/1",
        "name": "D1 Auth Isolation Strategy",
        "description": "Synthetic strategy verifying D1 dual-token physical isolation.",
        "category": "trend_following",
        "objective_enum": "risk_adjusted",
        "return_basis": "price_return_only",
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
        "sizing": {"mode": "single_asset", "max_single_weight": 1.0},
        "stops": {"mode": "atr_trail", "atr_window": 14, "k_atr": 3.0},
        "execution": {
            "fill_convention": "next_open",
            "cash_yield": "none",
            "commission_bps": 1.0,
            "spread_bps": 2.0,
            "slippage_bps": 3.0,
        },
    }


def _dossier_payload(symbol: str = "STOCK_D1") -> dict[str, Any]:
    return {
        "schema_version": "dossier/1",
        "symbol": symbol,
        "title": "D1 Synthetic Auth Dossier",
        "source_label": "trading-assistant",
        "research_as_of": "2026-11-20",
        "review_by": "2027-02-15",
        "business_model": "growth",
        "thesis": {
            "summary": "Synthetic dossier verifying agent write token access on dossier endpoints.",
            "pillars": [
                {
                    "id": "P1",
                    "title": "Recurring demand",
                    "detail": "Synthetic enterprise demand keeps retention stable.",
                    "evidence": ["E1"],
                },
            ],
            "variant_perception": "Synthetic FY2 EPS 8.0 vs consensus.",
        },
        "runway": {
            "horizon_months": 12,
            "drivers": [
                {
                    "metric": "revenue_growth_pct",
                    "label": "Revenue YoY",
                    "current": 14.0,
                    "target": 18.0,
                    "unit": "%",
                    "by": "FY2027",
                    "evidence": ["E1"],
                }
            ],
            "catalysts": [
                {
                    "window_start": "2027-01-20",
                    "window_end": "2027-01-31",
                    "label": "Q4 Earnings",
                    "skew": "binary",
                    "links": ["base", "bull"],
                    "evidence": ["E1"],
                }
            ],
        },
        "peers": {
            "basis": "forward_pe",
            "rows": [
                {
                    "symbol": "PEER_D1",
                    "role": "direct",
                    "rationale": "Direct synthetic peer.",
                    "authored_metrics": {
                        "forward_pe_fy1": {
                            "value": 22.0,
                            "as_of": "2026-11-20",
                            "evidence": "E1",
                        }
                    },
                },
            ],
        },
        "valuation": {
            "method": "forward_pe",
            "target_horizon": "2027-11-30",
            "capital_structure": "live",
            "pinned": None,
            "scenarios": {
                "bear": {
                    "probability": 0.25,
                    "multiple": 15.0,
                    "driver_value": 6.0,
                    "driver_label": "FY2 EPS",
                    "narrative": "Bear scenario.",
                },
                "base": {
                    "probability": 0.50,
                    "multiple": 20.0,
                    "driver_value": 8.0,
                    "driver_label": "FY2 EPS",
                    "narrative": "Base scenario.",
                },
                "bull": {
                    "probability": 0.25,
                    "multiple": 25.0,
                    "driver_value": 9.0,
                    "driver_label": "FY2 EPS",
                    "narrative": "Bull scenario.",
                },
            },
        },
        "triggers": [
            {
                "id": "T1",
                "effect": "invalidate",
                "check": {"kind": "manual", "check_by": "2027-02-01"},
                "label": "Manual invalidation check",
                "review_note": "Review valuation thesis.",
            }
        ],
        "evidence": [
            {
                "id": "E1",
                "kind": "filing",
                "title": "Synthetic D1 10-Q",
                "publisher": "SEC EDGAR",
                "as_of": "2026-11-20",
            }
        ],
        "limitations": ["Synthetic test fixture."],
    }


@pytest.fixture()
def d1_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    for var in (
        deps.AGENT_TOKEN_ENV,
        deps.HUMAN_TOKEN_ENV,
        deps.LEGACY_WRITE_TOKEN_ENV,
        deps.OOS_PEEK_POLICY_ENV,
        "TB_ACTOR",
        "TB_ACTOR_ID",
        "TRADINGBOARD_API_URL",
    ):
        monkeypatch.delenv(var, raising=False)
    deps._reset_legacy_write_token_warning()

    db_path = tmp_path / "d1_auth.sqlite"
    _seed_d1_db(db_path)
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))
    memo.clear()

    def _override_conn():
        c = db.connect(db_path)
        try:
            yield c
        finally:
            c.close()

    def _override_read_conn():
        c = db.connect(db_path, readonly=True)
        try:
            yield c
        finally:
            c.close()

    app.dependency_overrides[deps.get_conn] = _override_conn
    app.dependency_overrides[deps.get_read_conn] = _override_read_conn
    app.dependency_overrides[deps.get_now] = lambda: NOW
    client = TestClient(app)
    try:
        yield client, db_path
    finally:
        app.dependency_overrides.clear()
        memo.clear()
        deps._reset_legacy_write_token_warning()


def _fake_request(headers: dict[str, str] | None = None) -> Any:
    return SimpleNamespace(headers=headers or {})


# ---------------------------------------------------------------------------
# 1. Fail-Closed Policy & Actor Defaults
# ---------------------------------------------------------------------------


def test_fail_closed_defaults_for_policy_and_actor(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in (
        deps.OOS_PEEK_POLICY_ENV,
        deps.AGENT_TOKEN_ENV,
        deps.HUMAN_TOKEN_ENV,
        deps.LEGACY_WRITE_TOKEN_ENV,
    ):
        monkeypatch.delenv(var, raising=False)

    assert deps.resolve_oos_peek_policy() == "human_only"

    monkeypatch.setenv(deps.OOS_PEEK_POLICY_ENV, "   ")
    assert deps.resolve_oos_peek_policy() == "human_only"

    monkeypatch.setenv(deps.OOS_PEEK_POLICY_ENV, "allow_all_bogus")
    assert deps.resolve_oos_peek_policy() == "human_only"

    monkeypatch.setenv(deps.OOS_PEEK_POLICY_ENV, "confirm")
    assert deps.resolve_oos_peek_policy() == "confirm"

    # Actor defaults fail-closed to "agent" when missing, None, or invalid.
    assert deps.resolve_request_actor(None) == "agent"
    assert deps.resolve_request_actor(_fake_request({})) == "agent"
    assert deps.resolve_request_actor(_fake_request({"X-TB-Actor": "superuser"})) == "agent"
    assert deps.resolve_request_actor(_fake_request({"X-TB-Actor": "   "})) == "agent"
    assert deps.resolve_request_actor(_fake_request({"X-TB-Actor": "human"})) == "human"
    assert (
        deps.resolve_request_actor(_fake_request({"X-TB-Actor": "agent"}), explicit_actor="human")
        == "agent"
    )

    # Cryptographic tokens override/enforce actor identity.
    monkeypatch.setenv(deps.AGENT_TOKEN_ENV, AGENT_SECRET)
    monkeypatch.setenv(deps.HUMAN_TOKEN_ENV, HUMAN_SECRET)
    assert (
        deps.resolve_request_actor(
            _fake_request({"X-TB-Agent-Token": AGENT_SECRET, "X-TB-Actor": "human"}),
            explicit_actor="human",
        )
        == "agent"
    )
    assert deps.resolve_request_actor(_fake_request({"X-TB-Human-Token": HUMAN_SECRET})) == "human"
    assert (
        deps.resolve_request_actor(
            _fake_request({"X-TB-Human-Token": HUMAN_SECRET, "X-TB-Actor": "agent"})
        )
        == "agent"
    )


# ---------------------------------------------------------------------------
# 2, 3, 4. HTTP Dual-Token Physical Isolation
# ---------------------------------------------------------------------------


def test_http_agent_token_writes_pass_but_privileged_routes_permanently_403(
    d1_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _ = d1_env
    monkeypatch.setenv(deps.AGENT_TOKEN_ENV, AGENT_SECRET)
    monkeypatch.setenv(deps.HUMAN_TOKEN_ENV, HUMAN_SECRET)

    agent_hdr = {"X-TB-Agent-Token": AGENT_SECRET}
    human_hdr = {"X-TB-Human-Token": HUMAN_SECRET}

    # Missing or wrong token on standard write -> HTTP 401
    assert (
        client.post("/api/watchlist", json={"symbol": "STOCK_NEW", "kind": "stock"}).status_code
        == 401
    )
    assert (
        client.post(
            "/api/watchlist",
            json={"symbol": "STOCK_NEW", "kind": "stock"},
            headers={"X-TB-Agent-Token": "wrong"},
        ).status_code
        == 401
    )

    # Agent token SUCCEEDS on watchlist, dossier, simulate(save), create, explore, archive.
    assert (
        client.post(
            "/api/watchlist",
            json={"symbol": "STOCK_AGENT_OK", "kind": "stock"},
            headers=agent_hdr,
        ).status_code
        == 201
    )
    assert (
        client.patch(
            "/api/watchlist/STOCK_AGENT_OK",
            json={"starred": True},
            headers=agent_hdr,
        ).status_code
        == 204
    )
    assert client.delete("/api/watchlist/STOCK_AGENT_OK", headers=agent_hdr).status_code == 204

    r_dos_put = client.put(
        "/api/valuation/dossiers/STOCK_D1",
        json=_dossier_payload("STOCK_D1"),
        headers=agent_hdr,
    )
    assert r_dos_put.status_code == 201, r_dos_put.text
    r_dos_del = client.delete("/api/valuation/dossiers/STOCK_D1", headers=agent_hdr)
    assert r_dos_del.status_code == 204

    r_ev = client.post("/api/events", json=_event_spec(), headers=agent_hdr)
    assert r_ev.status_code == 200, r_ev.text
    ev_id = int(r_ev.json()["id"])

    r_st = client.post(
        "/api/strategies",
        json={"key": "d1_iso_strat", "spec": _strategy_spec()},
        headers=agent_hdr,
    )
    assert r_st.status_code == 201, r_st.text
    st_id = int(r_st.json()["id"])

    r_sim = client.post(
        "/api/simulations",
        json={
            "strategy_id": st_id,
            "method": "block_bootstrap",
            "n_paths": 128,
            "horizon_sessions": 63,
            "save": True,
        },
        headers=agent_hdr,
    )
    assert r_sim.status_code in (200, 201), r_sim.text

    # Explore with agent token SUCCEEDS and forces actor=="agent" even if body spoofs human.
    r_ev_exp = client.post(
        "/api/events/trials",
        json={
            "event_id": ev_id,
            "hypothesis_family": "d1_ev_fam",
            "mode": "explore",
            "actor": "human",
        },
        headers={**agent_hdr, "X-TB-Actor": "human"},
    )
    assert r_ev_exp.status_code == 200, r_ev_exp.text
    assert r_ev_exp.json()["trial"]["verdict"] == "pass_dev"
    assert r_ev_exp.json()["trial"]["actor"] == "agent"

    r_st_exp = client.post(
        "/api/strategies/trials",
        json={"strategy_id": st_id, "mode": "explore", "actor": "human"},
        headers={**agent_hdr, "X-TB-Actor": "human"},
    )
    assert r_st_exp.status_code == 200, r_st_exp.text
    assert r_st_exp.json()["trial"]["actor"] == "agent"

    # Adversarial attacks with TB_AGENT_TOKEN against ALL 4 privileged routes MUST return 403
    # across both `human_only` AND explicit `confirm`, regardless of header/body spoofing!
    spoof_variants = [
        agent_hdr,
        {**agent_hdr, "X-TB-Actor": "human"},
        {"X-TB-Human-Token": AGENT_SECRET, "X-TB-Actor": "human"},
        {"Authorization": f"Bearer {AGENT_SECRET}", "X-TB-Actor": "human"},
        {"X-TB-Write-Token": AGENT_SECRET, "X-TB-Actor": "human"},
        {"X-TB-Agent-Token": AGENT_SECRET, "X-TB-Human-Token": HUMAN_SECRET, "X-TB-Actor": "human"},
    ]
    for policy in ("human_only", "confirm"):
        monkeypatch.setenv(deps.OOS_PEEK_POLICY_ENV, policy)
        for hdrs in spoof_variants:
            r1 = client.post(
                "/api/events/trials",
                json={
                    "event_id": ev_id,
                    "hypothesis_family": "d1_ev_fam",
                    "mode": "promote_check",
                    "actor": "human",
                    "expected_peeks_used": 0,
                },
                headers=hdrs,
            )
            assert r1.status_code == 403, (
                f"events promote_check leaked under {policy} {hdrs}: {r1.text}"
            )

            r2 = client.post(
                f"/api/events/{ev_id}/publish",
                params={"actor": "human"},
                headers=hdrs,
            )
            assert r2.status_code == 403, f"events publish leaked under {policy} {hdrs}: {r2.text}"

            r3 = client.post(
                "/api/strategies/trials",
                json={
                    "strategy_id": st_id,
                    "mode": "promote_check",
                    "actor": "human",
                    "expected_peeks_used": 0,
                },
                headers=hdrs,
            )
            assert r3.status_code == 403, (
                f"strategies promote_check leaked under {policy} {hdrs}: {r3.text}"
            )

            r4 = client.post(
                f"/api/strategies/{st_id}/promote",
                params={"actor": "human"},
                headers=hdrs,
            )
            assert r4.status_code == 403, (
                f"strategies promote leaked under {policy} {hdrs}: {r4.text}"
            )

    # Duplicate misconfiguration (TB_AGENT_TOKEN == TB_HUMAN_TOKEN) MUST fail closed with 403!
    monkeypatch.setenv(deps.OOS_PEEK_POLICY_ENV, "human_only")
    monkeypatch.setenv(deps.HUMAN_TOKEN_ENV, AGENT_SECRET)
    assert (
        client.post(
            "/api/events/trials",
            json={
                "event_id": ev_id,
                "hypothesis_family": "d1_ev_fam",
                "mode": "promote_check",
                "expected_peeks_used": 0,
            },
            headers={"X-TB-Human-Token": AGENT_SECRET},
        ).status_code
        == 403
    )

    # Valid distinct TB_HUMAN_TOKEN SUCCEEDS without X-TB-Actor and proves actor="human"!
    monkeypatch.setenv(deps.HUMAN_TOKEN_ENV, HUMAN_SECRET)
    # Explicit X-TB-Actor: agent still blocks even with valid TB_HUMAN_TOKEN!
    assert (
        client.post(
            "/api/events/trials",
            json={
                "event_id": ev_id,
                "hypothesis_family": "d1_ev_fam",
                "mode": "promote_check",
                "expected_peeks_used": 0,
            },
            headers={**human_hdr, "X-TB-Actor": "agent"},
        ).status_code
        == 403
    )

    r_ev_prom = client.post(
        "/api/events/trials",
        json={
            "event_id": ev_id,
            "hypothesis_family": "d1_ev_fam",
            "mode": "promote_check",
            "expected_peeks_used": 0,
        },
        headers=human_hdr,
    )
    assert r_ev_prom.status_code == 200, r_ev_prom.text
    assert r_ev_prom.json()["trial"]["actor"] == "human"
    assert r_ev_prom.json()["trial"]["verdict"] == "promotable"

    # Authorization: Bearer <TB_HUMAN_TOKEN> also authorizes privileged publish.
    r_ev_pub = client.post(
        f"/api/events/{ev_id}/publish",
        headers={"Authorization": f"Bearer {HUMAN_SECRET}"},
    )
    assert r_ev_pub.status_code == 200, r_ev_pub.text
    assert r_ev_pub.json()["status"] == "published"

    # Strategy promote-check with valid human token reaches quant gate (200 or 409, never 401/403).
    r_st_prom = client.post(
        "/api/strategies/trials",
        json={"strategy_id": st_id, "mode": "promote_check", "expected_peeks_used": 0},
        headers=human_hdr,
    )
    assert r_st_prom.status_code in (200, 409), r_st_prom.text
    if r_st_prom.status_code == 200:
        assert r_st_prom.json()["trial"]["actor"] == "human"
    else:
        pass
    r_st_pub = client.post(f"/api/strategies/{st_id}/promote", headers=human_hdr)
    assert r_st_pub.status_code in (200, 409), r_st_pub.text

    # Unpublish is a privileged human action (agent -> 403; human -> 200); archive stays agent-ok.
    assert client.post(f"/api/events/{ev_id}/unpublish", headers=agent_hdr).status_code == 403
    assert client.post(f"/api/events/{ev_id}/unpublish", headers=human_hdr).status_code == 200
    assert client.post(f"/api/events/{ev_id}/archive", headers=agent_hdr).status_code == 200
    assert client.post(f"/api/strategies/{st_id}/archive", headers=agent_hdr).status_code == 200


def test_http_missing_human_token_fails_closed_by_default_and_agent_only_server_denies(
    d1_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _ = d1_env
    # No tokens configured at all -> standard writes open locally, privileged routes MUST 403!
    ev_id = int(client.post("/api/events", json=_event_spec("d1_no_tok_ev")).json()["id"])
    st_id = int(
        client.post(
            "/api/strategies", json={"key": "d1_no_tok_st", "spec": _strategy_spec()}
        ).json()["id"]
    )
    assert (
        client.post(
            "/api/events/trials",
            json={"event_id": ev_id, "hypothesis_family": "d1_nt", "mode": "explore"},
        ).status_code
        == 200
    )

    spoof_human_hdr = {"X-TB-Actor": "human"}
    assert (
        client.post(
            "/api/events/trials",
            json={
                "event_id": ev_id,
                "hypothesis_family": "d1_nt",
                "mode": "promote_check",
                "actor": "human",
            },
            headers=spoof_human_hdr,
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/events/{ev_id}/publish",
            params={"actor": "human"},
            headers=spoof_human_hdr,
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/strategies/trials",
            json={"strategy_id": st_id, "mode": "promote_check", "actor": "human"},
            headers=spoof_human_hdr,
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/strategies/{st_id}/promote",
            params={"actor": "human"},
            headers=spoof_human_hdr,
        ).status_code
        == 403
    )

    # Explicit TB_OOS_PEEK_POLICY=confirm without tokens still requires explicit actor="human".
    monkeypatch.setenv(deps.OOS_PEEK_POLICY_ENV, "confirm")
    assert (
        client.post(
            f"/api/events/{ev_id}/publish",
        ).status_code
        == 403
    )
    # Explicit actor="human" under confirm (no tokens) passes auth gate -> hits 409 quant gate.
    assert (
        client.post(
            f"/api/events/{ev_id}/publish",
            params={"actor": "human"},
            headers=spoof_human_hdr,
        ).status_code
        == 409
    )

    # Agent-token-only server (TB_AGENT_TOKEN set, TB_HUMAN_TOKEN unset) ALWAYS denies 403!
    monkeypatch.setenv(deps.AGENT_TOKEN_ENV, AGENT_SECRET)
    assert (
        client.post(
            f"/api/events/{ev_id}/publish",
            params={"actor": "human"},
            headers={"X-TB-Agent-Token": AGENT_SECRET, "X-TB-Actor": "human"},
        ).status_code
        == 403
    )


# ---------------------------------------------------------------------------
# 5, 6, 7. Local `--db` CLI Hardening
# ---------------------------------------------------------------------------


def test_local_db_cli_blocks_bare_actor_human_and_agent_only_and_allows_human_token(
    d1_env, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    client, db_path = d1_env
    ev_id = int(client.post("/api/events", json=_event_spec("d1_cli_ev")).json()["id"])
    st_id = int(
        client.post("/api/strategies", json={"key": "d1_cli_st", "spec": _strategy_spec()}).json()[
            "id"
        ]
    )
    assert (
        client.post(
            "/api/events/trials",
            json={"event_id": ev_id, "hypothesis_family": "d1_cli_fam", "mode": "explore"},
        ).status_code
        == 200
    )

    priv_cmds = [
        [
            "events",
            "promote-check",
            "--family",
            "d1_cli_fam",
            "--event",
            str(ev_id),
            "--confirm-oos-peek",
            "--expected-peeks-used",
            "0",
            "--actor",
            "human",
            "--db",
            str(db_path),
        ],
        [
            "events",
            "publish",
            str(ev_id),
            "--confirm-publish",
            "--actor",
            "human",
            "--db",
            str(db_path),
        ],
        [
            "strategies",
            "promote-check",
            "--strategy",
            str(st_id),
            "--confirm-oos-peek",
            "--expected-peeks-used",
            "0",
            "--actor",
            "human",
            "--db",
            str(db_path),
        ],
        [
            "strategies",
            "promote",
            str(st_id),
            "--confirm-publish",
            "--actor",
            "human",
            "--db",
            str(db_path),
        ],
    ]

    # 5. Bare `--actor human` WITHOUT TB_HUMAN_TOKEN -> exit code 14 on ALL 4 commands!
    for argv in priv_cmds:
        rc = cli_main(argv, now=NOW)
        out, err = capsys.readouterr()
        assert rc == EXIT_AUTH_REQUIRED and out == "", f"bare --actor human allowed for {argv}"
        assert json.loads(err)["error"]["http_status"] == 403

    # 6a. TB_AGENT_TOKEN only (no TB_HUMAN_TOKEN) -> exit code 14 EVEN under `confirm`!
    monkeypatch.setenv(deps.AGENT_TOKEN_ENV, AGENT_SECRET)
    for policy in ("human_only", "confirm"):
        monkeypatch.setenv(deps.OOS_PEEK_POLICY_ENV, policy)
        for argv in priv_cmds:
            rc = cli_main(argv, now=NOW)
            out, err = capsys.readouterr()
            assert rc == EXIT_AUTH_REQUIRED and out == "", (
                f"agent-only env allowed {argv} under {policy}"
            )
            assert json.loads(err)["error"]["http_status"] == 403

    # 6b. Duplicate TB_AGENT_TOKEN == TB_HUMAN_TOKEN -> exit code 14!
    monkeypatch.setenv(deps.OOS_PEEK_POLICY_ENV, "human_only")
    monkeypatch.setenv(deps.HUMAN_TOKEN_ENV, AGENT_SECRET)
    rc_dup = cli_main(priv_cmds[0], now=NOW)
    out_d, err_d = capsys.readouterr()
    assert rc_dup == EXIT_AUTH_REQUIRED and out_d == ""
    assert json.loads(err_d)["error"]["http_status"] == 403

    # 6c. Explicit `--actor agent` even WITH distinct TB_HUMAN_TOKEN -> exit code 14!
    monkeypatch.setenv(deps.HUMAN_TOKEN_ENV, HUMAN_SECRET)
    rc_exp_agent = cli_main(
        [
            "events",
            "promote-check",
            "--family",
            "d1_cli_fam",
            "--event",
            str(ev_id),
            "--confirm-oos-peek",
            "--expected-peeks-used",
            "0",
            "--actor",
            "agent",
            "--db",
            str(db_path),
        ],
        now=NOW,
    )
    out_ea, err_ea = capsys.readouterr()
    assert rc_exp_agent == EXIT_AUTH_REQUIRED and out_ea == ""
    assert json.loads(err_ea)["error"]["http_status"] == 403

    # 7. Valid distinct TB_HUMAN_TOKEN SUCCEEDS (even omitting --actor!) and records actor="human"!
    rc_prom = cli_main(
        [
            "events",
            "promote-check",
            "--family",
            "d1_cli_fam",
            "--event",
            str(ev_id),
            "--confirm-oos-peek",
            "--expected-peeks-used",
            "0",
            "--db",
            str(db_path),
        ],
        now=NOW,
    )
    out_p, err_p = capsys.readouterr()
    assert rc_prom == EXIT_OK, err_p
    prom_payload = json.loads(out_p)
    assert prom_payload["actor"]["type"] == "human"
    assert prom_payload["data"]["trial"]["actor"] == "human"
    assert prom_payload["data"]["trial"]["verdict"] == "promotable"

    rc_pub = cli_main(
        [
            "events",
            "publish",
            str(ev_id),
            "--confirm-publish",
            "--db",
            str(db_path),
        ],
        now=NOW,
    )
    out_pub, err_pub = capsys.readouterr()
    assert rc_pub == EXIT_OK, err_pub
    pub_payload = json.loads(out_pub)
    assert pub_payload["actor"]["type"] == "human"
    assert pub_payload["data"]["status"] == "published"

    # Strategies promote-check & promote also pass privilege gate with valid TB_HUMAN_TOKEN.
    rc_st_prom_dry = cli_main(
        [
            "strategies",
            "promote-check",
            "--strategy",
            str(st_id),
            "--confirm-oos-peek",
            "--expected-peeks-used",
            "0",
            "--dry-run",
            "--db",
            str(db_path),
        ],
        now=NOW,
    )
    out_sp, err_sp = capsys.readouterr()
    assert rc_st_prom_dry == EXIT_OK, err_sp
    assert json.loads(out_sp)["actor"]["type"] == "human"

    rc_st_pub_dry = cli_main(
        [
            "strategies",
            "promote",
            str(st_id),
            "--confirm-publish",
            "--dry-run",
            "--db",
            str(db_path),
        ],
        now=NOW,
    )
    out_spub, err_spub = capsys.readouterr()
    assert rc_st_pub_dry == EXIT_OK, err_spub
    assert json.loads(out_spub)["actor"]["type"] == "human"


# ---------------------------------------------------------------------------
# 8. CLI `--api` Transport Header Routing & Exit Code 14 Mapping
# ---------------------------------------------------------------------------


def test_cli_api_transport_token_routing_and_403_exit_14(
    d1_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _ = d1_env
    monkeypatch.setenv(deps.AGENT_TOKEN_ENV, AGENT_SECRET)
    monkeypatch.setenv(deps.HUMAN_TOKEN_ENV, HUMAN_SECRET)

    # Runtime header routing checks:
    rt_default = CliRuntime(
        output_format="json",
        compact=False,
        db_path=None,
        api_url="http://testserver",
        write_token_env="TB_WRITE_TOKEN",
        dry_run=False,
        actor=ActorContext(type="agent", id=None),
        explicit_db=False,
        explicit_api=True,
    )
    assert rt_default.resolve_write_headers(privileged=False) == {"X-TB-Agent-Token": AGENT_SECRET}
    assert rt_default.resolve_write_headers(privileged=True) == {"X-TB-Human-Token": HUMAN_SECRET}
    assert rt_default.resolve_effective_actor(privileged=True) == "human"

    # Verify `_client_for` emits exact token headers for normal vs privileged operations.
    std_headers = ops_cmd._client_for(rt_default, privileged=False)._headers()
    assert std_headers["X-TB-Agent-Token"] == AGENT_SECRET
    assert "X-TB-Human-Token" not in std_headers
    assert std_headers["X-TB-Actor"] == "agent"

    priv_headers = ops_cmd._client_for(rt_default, privileged=True)._headers()
    assert priv_headers["X-TB-Human-Token"] == HUMAN_SECRET
    assert "X-TB-Agent-Token" not in priv_headers
    assert priv_headers["X-TB-Actor"] == "human"

    # When ONLY TB_AGENT_TOKEN is set in client env, privileged command NEVER sends Human header.
    monkeypatch.delenv(deps.HUMAN_TOKEN_ENV, raising=False)
    assert rt_default.resolve_write_headers(privileged=True) == {"X-TB-Agent-Token": AGENT_SECRET}
    assert rt_default.resolve_effective_actor(privileged=True) == "agent"
    agent_only_priv_headers = ops_cmd._client_for(rt_default, privileged=True)._headers()
    assert agent_only_priv_headers["X-TB-Agent-Token"] == AGENT_SECRET
    assert "X-TB-Human-Token" not in agent_only_priv_headers
    assert agent_only_priv_headers["X-TB-Actor"] == "agent"

    # End-to-end HTTP via ApiClient: agent token succeeds on explore, gets exit 14 on promote-check!
    monkeypatch.setenv(deps.HUMAN_TOKEN_ENV, HUMAN_SECRET)
    ev_id = int(
        client.post(
            "/api/events", json=_event_spec("d1_api_ev"), headers={"X-TB-Agent-Token": AGENT_SECRET}
        ).json()["id"]
    )
    agent_api = ApiClient(
        "http://testserver",
        agent_token=AGENT_SECRET,
        actor="agent",
        client=client,
    )
    ns_exp = SimpleNamespace(family="d1_api_fam", event=ev_id, spec=None)
    _, exp_data, _, _, _ = ops_cmd.run_events_ops(
        "explore", rt_default, ns_exp, NOW, api_client=agent_api
    )
    assert exp_data["trial"]["verdict"] == "pass_dev"
    assert exp_data["trial"]["actor"] == "agent"

    # Agent ApiClient calling promote-check hits HTTP 403 -> CliError(exit_code=14)!
    ns_prom = SimpleNamespace(
        family="d1_api_fam",
        event=ev_id,
        spec=None,
        confirm_oos_peek=True,
        expected_peeks_used=0,
    )
    with pytest.raises(CliError) as exc_info:
        ops_cmd.run_events_ops("promote-check", rt_default, ns_prom, NOW, api_client=agent_api)
    assert exc_info.value.exit_code == EXIT_AUTH_REQUIRED
    assert exc_info.value.http_status == 403

    # Human ApiClient calling promote-check succeeds with actor="human"!
    human_api = ApiClient(
        "http://testserver",
        human_token=HUMAN_SECRET,
        actor="human",
        client=client,
    )
    _, prom_data, _, _, _ = ops_cmd.run_events_ops(
        "promote-check", rt_default, ns_prom, NOW, api_client=human_api
    )
    assert prom_data["trial"]["verdict"] == "promotable"
    assert prom_data["trial"]["actor"] == "human"


# ---------------------------------------------------------------------------
# 9. Legacy TB_WRITE_TOKEN Deprecation Notice & Dual-Token Precedence
# ---------------------------------------------------------------------------


def test_legacy_write_token_logs_deprecation_warning_and_yields_to_dual_tokens(
    d1_env, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    client, _ = d1_env
    monkeypatch.setenv(deps.LEGACY_WRITE_TOKEN_ENV, LEGACY_SECRET)
    deps._reset_legacy_write_token_warning()

    with caplog.at_level(logging.WARNING, logger="app.deps"):
        # Missing token -> 401 and logs deprecation warning once
        assert (
            client.post("/api/watchlist", json={"symbol": "STOCK_LEG", "kind": "stock"}).status_code
            == 401
        )
        # Valid legacy token -> 201 (and warning is throttled: still emitted only once!)
        assert (
            client.post(
                "/api/watchlist",
                json={"symbol": "STOCK_LEG", "kind": "stock"},
                headers={"X-TB-Write-Token": LEGACY_SECRET},
            ).status_code
            == 201
        )

    dep_warnings = [
        rec.message
        for rec in caplog.records
        if "TB_WRITE_TOKEN" in rec.message and "deprecated" in rec.message
    ]
    assert len(dep_warnings) == 1

    # Privileged route under legacy TB_WRITE_TOKEN requires explicit actor="human".
    ev_id = int(
        client.post(
            "/api/events",
            json=_event_spec("d1_leg_ev"),
            headers={"X-TB-Write-Token": LEGACY_SECRET},
        ).json()["id"]
    )
    assert (
        client.post(
            f"/api/events/{ev_id}/publish",
            headers={"X-TB-Write-Token": LEGACY_SECRET},
        ).status_code
        == 403
    )
    # Under default `human_only`, legacy TB_WRITE_TOKEN is REJECTED (403) even with actor=human.
    assert (
        client.post(
            f"/api/events/{ev_id}/publish",
            headers={"X-TB-Write-Token": LEGACY_SECRET, "X-TB-Actor": "human"},
        ).status_code
        == 403
    )
    # Only under explicit `TB_OOS_PEEK_POLICY=confirm`, legacy token + actor=human hits 409 gate.
    monkeypatch.setenv(deps.OOS_PEEK_POLICY_ENV, "confirm")
    assert (
        client.post(
            f"/api/events/{ev_id}/publish",
            headers={"X-TB-Write-Token": LEGACY_SECRET, "X-TB-Actor": "human"},
        ).status_code
        == 409
    )
    monkeypatch.delenv(deps.OOS_PEEK_POLICY_ENV, raising=False)

    # Once TB_AGENT_TOKEN is configured, legacy TB_WRITE_TOKEN is ignored (no legacy bypass).
    monkeypatch.setenv(deps.AGENT_TOKEN_ENV, AGENT_SECRET)
    assert (
        client.post(
            "/api/watchlist",
            json={"symbol": "STOCK_BYPASS", "kind": "stock"},
            headers={"X-TB-Write-Token": LEGACY_SECRET},
        ).status_code
        == 401
    )
