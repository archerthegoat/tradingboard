"""v23 PR 2 Tests: Migration #35, Cross-Sectional Factor Engine, `factor-proto-v1`, API & CLI.

Covers:
1. Migration #35 (`user_version = 35`) parity with `schema_latest.sql`, live `v34 -> v35` upgrade,
   DB-level `CHECK (tier != 'B' OR verdict != 'promoted')`, and `cs_forward_ledger` SHA-256 chain.
2. Strict PIT truncation (`bars[:t]` and `filed < as_of` bit-identical under future mutation).
3. First-reported `filed + 1 session` lag (`10-Q/A`/`10-K/A` & same-day filings blocked).
4. F4 uniform panel denominator (`total_assets` >= 80% vs `book_capital_proxy`), `GrossProfit`
   fallback (`Rev - Cost`), negated accruals sign, and F6 `-delta_shares_12m` / `-SBC/Rev` signs.
5. Planted-factor power test (`factor-proto-v1` -> `promoted` for Tier A; fixed `hac_alpha_ok`).
6. Null size test (deterministic SHA-256 PCG64 seeds pass <= 5%).
7. Tier B cannot-promote invariant (even a planted perfect Tier B factor caps at `diagnostic_pass`).
8. API/CLI round-trip (`GET /api/quant/cross-section`, `GET /api/quant/factors`,
   `tb quant {compute,ranks,factors,freeze-tier-b}`, `tb ledger verify`, `tb schema quant ...`).
9. Pure `domain/cs_factors.py` zero-I/O, zero-`adjclose`, zero-global-RNG & `BARE_IF_LIMIT = 0`.
"""

from __future__ import annotations

import ast
import hashlib
import json
import sqlite3
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app import cli, db
from app.data import store
from app.domain import cs_factors as csf
from app.domain import factor_screen as fs
from app.domain import verify_core
from app.domain.bars import Bar
from app.domain.edgar_facts import FinancialFact
from app.main import app
from app.screens import factor_lab

REPO_ROOT = Path(__file__).resolve().parents[2]


def _biz_dates(start: date, count: int) -> list[str]:
    out: list[str] = []
    cur = start
    while len(out) < count:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        else:
            pass
        cur += timedelta(days=1)
    return out


def _rng_from_label(label: str) -> np.random.Generator:
    digest = hashlib.sha256(label.encode("utf-8")).digest()
    seed = int.from_bytes(digest[:16], "little")
    return np.random.Generator(np.random.PCG64(seed))


def _fact(
    sym: str,
    concept: str,
    start: str,
    end: str,
    value: float,
    *,
    unit: str = "USD",
    form: str = "10-Q",
    accn: str = "0001-20-000001",
    filed: str = "2020-05-01",
) -> FinancialFact:
    return FinancialFact(
        sym, "0000000001", "us-gaap", concept, start, end, value, unit, form, accn, filed
    )


# ---------------------------------------------------------------------------
# 1. Migration #35 & `cs_forward_ledger` hash-chain + DB constraint tests
# ---------------------------------------------------------------------------


def test_migration_35_parity_upgrade_and_invariants() -> None:
    c_mig = sqlite3.connect(":memory:")
    c_snap = sqlite3.connect(":memory:")
    try:
        c_mig.executescript(db.SCHEMA.read_text(encoding="utf-8"))
        for i, stmt in enumerate(db.MIGRATIONS, start=1):
            c_mig.executescript(f"BEGIN; {stmt} PRAGMA user_version = {i}; COMMIT;")
        c_snap.executescript(db.SCHEMA_LATEST.read_text(encoding="utf-8"))

        assert len(db.MIGRATIONS) == 36
        assert c_mig.execute("PRAGMA user_version").fetchone()[0] == 36
        assert c_snap.execute("PRAGMA user_version").fetchone()[0] == 36

        q = (
            "SELECT type, name, tbl_name, sql FROM sqlite_master "
            "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
        )
        assert c_mig.execute(q).fetchall() == c_snap.execute(q).fetchall()
    finally:
        c_mig.close()
        c_snap.close()

    # Live v34 -> v35 upgrade + DB-level Tier B promotion block + append-only ledger triggers.
    c_up = sqlite3.connect(":memory:")
    c_up.row_factory = sqlite3.Row
    try:
        c_up.executescript(db.SCHEMA.read_text(encoding="utf-8"))
        for i, stmt in enumerate(db.MIGRATIONS[:34], start=1):
            c_up.executescript(f"BEGIN; {stmt} PRAGMA user_version = {i}; COMMIT;")
        assert c_up.execute("PRAGMA user_version").fetchone()[0] == 34

        db._ensure_schema(c_up, memory=True)
        db._ensure_schema(c_up, memory=True)
        assert c_up.execute("PRAGMA user_version").fetchone()[0] == 36
        assert c_up.execute("PRAGMA foreign_key_check").fetchall() == []

        # SQLite itself MUST reject Tier B verdict='promoted'.
        with pytest.raises(sqlite3.IntegrityError):
            c_up.execute(
                "INSERT INTO cs_factor_eval "
                "(factor_id, protocol, split, tier, n_dates, verdict, fail_json, data_sha) "
                "VALUES ('F1_MOM', 'factor-proto-v1', 'dev', 'B', 150, 'promoted', '[]', ?)",
                ("a" * 64,),
            )

        # Tier B diagnostic_pass is permitted.
        c_up.execute(
            "INSERT INTO cs_factor_eval "
            "(factor_id, protocol, split, tier, n_dates, verdict, fail_json, data_sha) "
            "VALUES ('F1_MOM', 'factor-proto-v1', 'dev', 'B', 150, 'diagnostic_pass', '[]', ?)",
            ("b" * 64,),
        )

        # cs_forward_ledger append-only & hash-chain enforcement.
        h1 = "1" * 64
        c_up.execute(
            "INSERT INTO cs_forward_ledger "
            "(created_at, as_of, tier, factor_id, universe_count, top_decile_json, "
            "bottom_decile_json, payload_json, prev_row_hash, row_hash) "
            "VALUES ('2026-12-30T00:00:00Z', '2026-12-29', 'B', 'COMPOSITE', 20, "
            "'[\"AAA\"]', '[\"ZZZ\"]', '{}', NULL, ?)",
            (h1,),
        )
        # Wrong prev_row_hash rejected.
        with pytest.raises(sqlite3.IntegrityError, match="hash chain mismatch"):
            c_up.execute(
                "INSERT INTO cs_forward_ledger "
                "(created_at, as_of, tier, factor_id, universe_count, top_decile_json, "
                "bottom_decile_json, payload_json, prev_row_hash, row_hash) "
                "VALUES ('2026-12-30T00:00:00Z', '2026-12-30', 'B', 'COMPOSITE', 20, "
                "'[\"AAA\"]', '[\"ZZZ\"]', '{}', ?, ?)",
                ("0" * 64, "2" * 64),
            )
        # UPDATE & DELETE blocked.
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            c_up.execute("UPDATE cs_forward_ledger SET universe_count = 99")
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            c_up.execute("DELETE FROM cs_forward_ledger")

        # Existing event/strategy trial chains remain untouched and valid.
        ev_ok, ev_errs = store.verify_event_trial_chain(c_up)
        st_ok, st_errs = store.verify_strategy_trial_chain(c_up)
        assert ev_ok is True, ev_errs
        assert st_ok is True, st_errs
    finally:
        c_up.close()


# ---------------------------------------------------------------------------
# 2. First-Reported `filed + 1 session` Lag & No `/A` Restatement Leakage
# ---------------------------------------------------------------------------


def test_first_reported_lag_and_no_amendment_leakage() -> None:
    facts = [
        # Original 10-Q filed on 2020-05-01.
        _fact(
            "AAA",
            "NetIncomeLoss",
            "2020-01-01",
            "2020-03-31",
            100.0,
            form="10-Q",
            accn="0001-20-000001",
            filed="2020-05-01",
        ),
        # Restatement 10-Q/A filed later on 2020-06-15 -> MUST be ignored!
        _fact(
            "AAA",
            "NetIncomeLoss",
            "2020-01-01",
            "2020-03-31",
            999.0,
            form="10-Q/A",
            accn="0001-20-000009",
            filed="2020-06-15",
        ),
        # Revised original-form row filed later -> first-reported (100.0) MUST win!
        _fact(
            "AAA",
            "NetIncomeLoss",
            "2020-01-01",
            "2020-03-31",
            250.0,
            form="10-Q",
            accn="0001-20-000020",
            filed="2020-08-01",
        ),
    ]

    # Same-day filing (2020-05-01) MUST NOT be visible!
    assert csf.filter_first_reported_facts(facts, as_of="2020-05-01") == []
    # Next session (2020-05-04 > 2020-05-01) sees strictly 100.0.
    vis_next = csf.filter_first_reported_facts(facts, as_of="2020-05-04")
    assert len(vis_next) == 1
    assert vis_next[0].value == 100.0
    # Months later, still first-reported 100.0 (neither 999.0 nor 250.0 leaked).
    vis_later = csf.filter_first_reported_facts(facts, as_of="2021-01-01")
    assert len(vis_later) == 1
    assert vis_later[0].value == 100.0


# ---------------------------------------------------------------------------
# 3. Point-in-Time Truncation Bit-Identity
# ---------------------------------------------------------------------------


def test_pit_truncation_bit_identical_scores() -> None:
    rng = _rng_from_label("pit-truncation-v23")
    dates = _biz_dates(date(2019, 1, 2), 400)
    syms = [f"S{i:02d}" for i in range(12)]
    sectors = ["XLK" if i < 6 else "XLF" for i in range(12)]
    rets = rng.normal(0.0003, 0.015, size=(len(dates), len(syms)))
    prices = 100.0 * np.cumprod(1.0 + rets, axis=0)

    # Build basic FY facts filed in 2020-03-02, plus future 2020-09-01 restatement/filings.
    base_facts: dict[str, list[FinancialFact]] = {}
    mut_facts: dict[str, list[FinancialFact]] = {}
    for idx, sym in enumerate(syms):
        f_list = [
            _fact(
                sym,
                "Revenues",
                "2019-01-01",
                "2019-12-31",
                1000.0 + idx * 100.0,
                form="10-K",
                filed="2020-02-20",
            ),
            _fact(
                sym,
                "CostOfRevenue",
                "2019-01-01",
                "2019-12-31",
                400.0 + idx * 20.0,
                form="10-K",
                filed="2020-02-20",
            ),
            _fact(
                sym,
                "NetCashProvidedByUsedInOperatingActivities",
                "2019-01-01",
                "2019-12-31",
                250.0 + idx * 15.0,
                form="10-K",
                filed="2020-02-20",
            ),
            _fact(
                sym,
                "NetIncomeLoss",
                "2019-01-01",
                "2019-12-31",
                200.0 + idx * 10.0,
                form="10-K",
                filed="2020-02-20",
            ),
            _fact(
                sym,
                "StockholdersEquity",
                "",
                "2019-12-31",
                500.0 + idx * 50.0,
                form="10-K",
                filed="2020-02-20",
            ),
        ]
        base_facts[sym] = list(f_list)
        # Mutate with future-filed facts after cutoff index t_cut=320.
        mut_facts[sym] = [
            *f_list,
            _fact(
                sym,
                "StockholdersEquity",
                "",
                "2020-06-30",
                99999.0 if idx % 2 == 0 else 1.0,
                form="10-Q",
                accn="0001-20-999999",
                filed="2020-08-15",
            ),
            _fact(
                sym,
                "NetIncomeLoss",
                "2019-01-01",
                "2019-12-31",
                88888.0,
                form="10-K/A",
                accn="0001-20-888888",
                filed="2020-08-15",
            ),
        ]

    t_cut = 320
    assert dates[t_cut] < "2020-08-15"
    prices_mut = prices.copy()
    prices_mut[t_cut + 1 :] = prices_mut[t_cut + 1 :] * 50.0 + 1000.0

    m_clean, b_clean = csf.compute_cs_panel_factors(
        dates[: t_cut + 1],
        syms,
        prices[: t_cut + 1],
        tier="B",
        sectors=sectors,
        facts_by_symbol=base_facts,
        date_indices=[t_cut],
    )
    m_mut, b_mut = csf.compute_cs_panel_factors(
        dates,
        syms,
        prices_mut,
        tier="B",
        sectors=sectors,
        facts_by_symbol=mut_facts,
        date_indices=[t_cut],
    )
    assert b_clean == "book_capital_proxy"
    assert b_mut == "book_capital_proxy"
    for fid in m_clean:
        np.testing.assert_allclose(
            m_clean[fid][0], m_mut[fid][0], rtol=0.0, atol=0.0, equal_nan=True
        )
        np.testing.assert_allclose(
            m_clean[fid][1], m_mut[fid][1], rtol=0.0, atol=0.0, equal_nan=True
        )


# ---------------------------------------------------------------------------
# 4. F4 Uniform Denominator Switch, `GrossProfit` Fallback & Signs
# ---------------------------------------------------------------------------


def test_f4_denom_basis_gp_fallback_and_signs() -> None:
    dates = ["2020-06-01"]
    syms = ["GOOD", "BAD", "DEBTFREE", "NOEQ"]
    sectors = ["XLK"] * 4
    prices = np.full((1, 4), 100.0)

    def _base_f(sym: str, rev: float, cost: float, ocf: float, ni: float) -> list[FinancialFact]:
        return [
            _fact(
                sym, "Revenues", "2019-01-01", "2019-12-31", rev, form="10-K", filed="2020-02-15"
            ),
            _fact(
                sym,
                "CostOfRevenue",
                "2019-01-01",
                "2019-12-31",
                cost,
                form="10-K",
                filed="2020-02-15",
            ),
            _fact(
                sym,
                "NetCashProvidedByUsedInOperatingActivities",
                "2019-01-01",
                "2019-12-31",
                ocf,
                form="10-K",
                filed="2020-02-15",
            ),
            _fact(
                sym,
                "NetIncomeLoss",
                "2019-01-01",
                "2019-12-31",
                ni,
                form="10-K",
                filed="2020-02-15",
            ),
        ]

    # Case 1: No `Assets` -> uniform `book_capital_proxy`; missing debt treated as 0 when equity ok.
    facts_proxy = {
        "GOOD": [
            *_base_f("GOOD", 1000.0, 200.0, 300.0, 100.0),  # GP=800, accruals=(100-300)=-200 (good)
            _fact(
                "GOOD",
                "StockholdersEquity",
                "",
                "2019-12-31",
                1000.0,
                form="10-K",
                filed="2020-02-15",
            ),
            _fact("GOOD", "LongTermDebt", "", "2019-12-31", 0.0, form="10-K", filed="2020-02-15"),
        ],
        "BAD": [
            *_base_f("BAD", 1000.0, 800.0, 50.0, 250.0),  # GP=200, accruals=(250-50)=+200 (bad)
            _fact(
                "BAD",
                "StockholdersEquity",
                "",
                "2019-12-31",
                1000.0,
                form="10-K",
                filed="2020-02-15",
            ),
            _fact("BAD", "LongTermDebt", "", "2019-12-31", 0.0, form="10-K", filed="2020-02-15"),
        ],
        "DEBTFREE": [
            *_base_f("DEBTFREE", 1000.0, 500.0, 150.0, 150.0),
            _fact(
                "DEBTFREE",
                "StockholdersEquity",
                "",
                "2019-12-31",
                1000.0,
                form="10-K",
                filed="2020-02-15",
            ),
        ],
        "NOEQ": [
            *_base_f("NOEQ", 1000.0, 500.0, 150.0, 150.0),
        ],
    }
    mats_p, basis_p = csf.compute_cs_panel_factors(
        dates,
        syms,
        prices,
        tier="B",
        sectors=sectors,
        facts_by_symbol=facts_proxy,
        date_indices=[0],
    )
    assert basis_p == "book_capital_proxy"
    f4_z = mats_p["F4_QUALITY"][1][0]
    assert f4_z[0] > f4_z[2] > f4_z[1]  # GOOD > DEBTFREE > BAD (negated accruals + GP fallback!)
    assert np.isfinite(f4_z[2])  # debt-free compounder retained!
    assert np.isnan(f4_z[3])  # missing equity -> None/NaN!

    # Case 2: >=80% Assets coverage -> switches uniformly to `total_assets`.
    facts_assets = {
        s: [
            *fl,
            _fact(s, "Assets", "", "2019-12-31", 2000.0, form="10-K", filed="2020-02-15"),
        ]
        for s, fl in facts_proxy.items()
    }
    _, basis_a = csf.compute_cs_panel_factors(
        dates,
        syms,
        prices,
        tier="B",
        sectors=sectors,
        facts_by_symbol=facts_assets,
        date_indices=[0],
    )
    assert basis_a == "total_assets"


def test_f6_issuance_sign_convention() -> None:
    dates = ["2020-06-01"]
    syms = ["BUYBACK", "DILUTER"]
    sectors = ["XLK", "XLK"]
    prices = np.full((1, 2), 100.0)
    facts = {
        "BUYBACK": [
            _fact(
                "BUYBACK",
                "EntityCommonStockSharesOutstanding",
                "",
                "2019-03-31",
                100.0,
                unit="shares",
                filed="2019-05-01",
            ),
            _fact(
                "BUYBACK",
                "EntityCommonStockSharesOutstanding",
                "",
                "2020-03-31",
                90.0,
                unit="shares",
                filed="2020-05-01",
            ),
            _fact(
                "BUYBACK",
                "Revenues",
                "2019-01-01",
                "2019-12-31",
                1000.0,
                form="10-K",
                filed="2020-02-15",
            ),
            _fact(
                "BUYBACK",
                "ShareBasedCompensation",
                "2019-01-01",
                "2019-12-31",
                10.0,
                form="10-K",
                filed="2020-02-15",
            ),
        ],
        "DILUTER": [
            _fact(
                "DILUTER",
                "EntityCommonStockSharesOutstanding",
                "",
                "2019-03-31",
                100.0,
                unit="shares",
                filed="2019-05-01",
            ),
            _fact(
                "DILUTER",
                "EntityCommonStockSharesOutstanding",
                "",
                "2020-03-31",
                120.0,
                unit="shares",
                filed="2020-05-01",
            ),
            _fact(
                "DILUTER",
                "Revenues",
                "2019-01-01",
                "2019-12-31",
                1000.0,
                form="10-K",
                filed="2020-02-15",
            ),
            _fact(
                "DILUTER",
                "ShareBasedCompensation",
                "2019-01-01",
                "2019-12-31",
                200.0,
                form="10-K",
                filed="2020-02-15",
            ),
        ],
    }
    mats, _ = csf.compute_cs_panel_factors(
        dates, syms, prices, tier="B", sectors=sectors, facts_by_symbol=facts, date_indices=[0]
    )
    f6_z = mats["F6_ISSUANCE"][1][0]
    assert f6_z[0] > f6_z[1]


# ---------------------------------------------------------------------------
# 5. Planted-Factor Power Test, Null Size Test & Tier B Cannot-Promote Invariant
# ---------------------------------------------------------------------------


def _make_planted_panel(
    *,
    n_sessions: int,
    n_assets: int,
    signal_loading: float,
    seed_label: str,
) -> tuple[list[str], list[str], np.ndarray, np.ndarray, np.ndarray]:
    rng = _rng_from_label(seed_label)
    dates = _biz_dates(date(2012, 1, 2), n_sessions)
    dates = [d for d in dates if d < verify_core.FINAL_OOS_START]
    t_len = len(dates)
    syms = ["SPY", *(f"A{i:03d}" for i in range(1, n_assets))]
    sig = rng.normal(0.0, 1.0, size=(t_len, n_assets))
    # Persistent cross-sectional signal held smoothly between steps so decay63 aligns.
    for t in range(1, t_len):
        if t % 63 != 0:
            sig[t] = 0.96 * sig[t - 1] + 0.04 * sig[t]
        else:
            pass
    mkt = rng.normal(0.0003, 0.008, size=(t_len, 1))
    idio = rng.normal(0.0, 0.012, size=(t_len, n_assets))
    rets = mkt + idio
    if signal_loading != 0.0:
        rets[1:] += signal_loading * sig[:-1]
    else:
        pass
    spy = rets[:, 0].copy()
    return dates, syms, sig, rets, spy


def test_planted_factor_power_tier_a_and_tier_b_cannot_promote() -> None:
    # Tier A: strong planted cross-sectional alpha -> MUST pass and promote.
    dates_a, syms_a, sig_a, rets_a, spy_a = _make_planted_panel(
        n_sessions=2600, n_assets=25, signal_loading=0.0035, seed_label="planted-tier-a"
    )
    ev_a = csf.evaluate_cs_factor_proto_v1(
        "F1_MOM",
        dates_a,
        syms_a,
        sig_a,
        rets_a,
        tier="A",
        spy_returns=spy_a,
        rebalance_step=5,
        one_way_cost_bps=10.0,
    )
    assert ev_a.verdict == "promoted", (ev_a.fail_reasons, ev_a.to_dict())
    assert ev_a.n_dates >= 120
    assert ev_a.median_n is not None and ev_a.median_n >= 20
    assert ev_a.qspread_hac_t is not None and ev_a.qspread_hac_t >= 2.0

    # Tier B: even a MASSIVE planted signal across >=200 names MUST cap at `diagnostic_pass`.
    dates_b, syms_b, sig_b, rets_b, spy_b = _make_planted_panel(
        n_sessions=2800, n_assets=205, signal_loading=0.005, seed_label="planted-tier-b"
    )
    # Pre-slice dates to ensure >=120 monthly dates before 2022-12-01.
    dates_b_long = _biz_dates(date(2010, 1, 4), len(dates_b))
    dates_b_long = [d for d in dates_b_long if d < verify_core.FINAL_OOS_START]
    n_b = len(dates_b_long)
    ev_b = csf.evaluate_cs_factor_proto_v1(
        "F3_VALUE",
        dates_b_long,
        syms_b,
        sig_b[:n_b],
        rets_b[:n_b],
        tier="B",
        spy_returns=spy_b[:n_b],
        rebalance_step=21,
        one_way_cost_bps=25.0,
    )
    assert ev_b.verdict == "diagnostic_pass", (ev_b.fail_reasons, ev_b.to_dict())
    assert ev_b.verdict != "promoted"
    assert ev_b.survivorship_status == csf.TIER_B_SURVIVORSHIP_STATUS


def test_null_size_false_positive_rate_le_5pct() -> None:
    n_trials = 40
    passed = 0
    dates = _biz_dates(date(2014, 1, 2), 1800)
    dates = [d for d in dates if d < verify_core.FINAL_OOS_START]
    t_len = len(dates)
    syms = ["SPY", *(f"N{i:02d}" for i in range(1, 25))]

    for idx in range(n_trials):
        rng = _rng_from_label(f"null-size-seed-{idx}")
        sig = rng.normal(0.0, 1.0, size=(t_len, 25))
        rets = rng.normal(0.0002, 0.012, size=(t_len, 25))
        ev = csf.evaluate_cs_factor_proto_v1(
            f"NULL_{idx}",
            dates,
            syms,
            sig,
            rets,
            tier="A",
            spy_returns=rets[:, 0],
            rebalance_step=5,
            one_way_cost_bps=10.0,
        )
        if ev.verdict == "promoted":
            passed += 1
        else:
            pass
    assert passed / n_trials <= 0.05


def test_factor_screen_fixed_hac_alpha_and_proto_v1_fields() -> None:
    dates, syms, _, rets, spy = _make_planted_panel(
        n_sessions=420, n_assets=8, signal_loading=0.0, seed_label="fs-fixed-hac"
    )
    bench = {"SPY": spy}
    res = fs.screen_factor_panel("cs_rank(roc(21))", dates, syms, rets, benchmark_returns=bench)
    assert res.valid is True
    payload = res.to_dict()
    assert "cs_ic_hac_t_stat" in payload
    assert "proto_v1_passed" in payload
    assert "proto_v1_verdict" in payload
    assert "proto_v1_fail_reasons" in payload


# ---------------------------------------------------------------------------
# 6. API + CLI Round-Trip (`compute`, `ranks`, `factors`, `freeze-tier-b`)
# ---------------------------------------------------------------------------


def test_api_cli_cs_factors_and_freeze_round_trip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    db_path = tmp_path / "cs-factors-test.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(db_path))
    rng = _rng_from_label("api-cli-cs-v23")
    dates = _biz_dates(date(2021, 1, 4), 360)

    conn = db.connect(db_path)
    try:
        for idx, sym in enumerate(csf.TIER_A_ETFS[:22]):
            store.upsert_instrument(conn, sym, "etf", sym)
            closes = 100.0 * np.cumprod(1.0 + rng.normal(0.0002 * (idx % 3), 0.01, size=len(dates)))
            bars = [
                Bar(d, float(c), float(c * 1.01), float(c * 0.99), float(c), 1_000_000.0)
                for d, c in zip(dates, closes, strict=True)
            ]
            store.upsert_bars(conn, sym, bars, "synthetic", "2026-12-30T00:00:00Z")
        for idx in range(12):
            sym = f"STK{idx:02d}"
            store.upsert_instrument(conn, sym, "stock", sym)
            closes = 50.0 * np.cumprod(1.0 + rng.normal(0.0003, 0.015, size=len(dates)))
            bars = [
                Bar(d, float(c), float(c * 1.01), float(c * 0.99), float(c), 500_000.0)
                for d, c in zip(dates, closes, strict=True)
            ]
            store.upsert_bars(conn, sym, bars, "synthetic", "2026-12-30T00:00:00Z")
        # Add 2 custom baskets tagged in theme_definitions.
        for bsym in ("AIDC", "DEFENSE_TECH"):
            store.upsert_instrument(conn, bsym, "basket", bsym)
            closes = 100.0 * np.cumprod(1.0 + rng.normal(0.0005, 0.02, size=len(dates)))
            bars = [
                Bar(d, float(c), float(c * 1.01), float(c * 0.99), float(c), None)
                for d, c in zip(dates, closes, strict=True)
            ]
            store.upsert_bars(conn, bsym, bars, "basket", "2026-12-30T00:00:00Z")
        conn.commit()
    finally:
        conn.close()

    # CLI compute
    rc = cli.main(
        ["--db", str(db_path), "quant", "compute", "--tier", "all"],
        now=datetime(2026, 12, 30, 0, 0, tzinfo=UTC),
    )
    assert rc == 0
    comp_out = json.loads(capsys.readouterr().out)
    assert comp_out["schema_version"] == "tb.cs_compute/1"
    assert comp_out["data"]["oos_accessed"] is False
    assert comp_out["data"]["eval_count"] == 8  # 2 Tier A + 6 Tier B

    # CLI freeze-tier-b (first run + idempotent replay)
    rc_f1 = cli.main(
        ["--db", str(db_path), "quant", "freeze-tier-b"],
        now=datetime(2026, 12, 30, 0, 0, tzinfo=UTC),
    )
    assert rc_f1 == 0
    f1 = json.loads(capsys.readouterr().out)
    assert f1["schema_version"] == "tb.cs_freeze_tier_b/1"
    assert f1["data"]["idempotent_replay"] is False
    assert f1["data"]["tier"] == "B"

    rc_f2 = cli.main(
        ["--db", str(db_path), "quant", "freeze-tier-b"],
        now=datetime(2026, 12, 30, 0, 0, tzinfo=UTC),
    )
    assert rc_f2 == 0
    f2 = json.loads(capsys.readouterr().out)
    assert f2["data"]["idempotent_replay"] is True
    assert f2["data"]["row_hash"] == f1["data"]["row_hash"]

    # Verify forward ledger chain integrity + tb ledger verify green.
    conn_v = db.connect(db_path, readonly=True)
    try:
        ok_f, errs_f = factor_lab.verify_cs_forward_ledger_chain(conn_v)
        assert ok_f is True, errs_f
    finally:
        conn_v.close()

    rc_lv = cli.main(["--db", str(db_path), "ledger", "verify"])
    assert rc_lv == 0
    lv_out = json.loads(capsys.readouterr().out)
    assert lv_out["data"]["all_valid"] is True

    # HTTP read-only endpoints.
    with TestClient(app) as client:
        r_a = client.get("/api/quant/cross-section", params={"tier": "A", "factor": "composite"})
        assert r_a.status_code == 200, r_a.text
        ba = r_a.json()
        assert ba["schema_version"] == "tb.cs_ranks/1"
        assert ba["survivorship_status"] == "clean"
        assert ba["promotable"] is True
        assert ba["count"] == 22

        r_b = client.get("/api/quant/cross-section", params={"tier": "B", "factor": "F1"})
        assert r_b.status_code == 200, r_b.text
        bb = r_b.json()
        assert bb["survivorship_status"] == "live_rank_only_survivorship_unverified"
        assert bb["promotable"] is False
        assert any(row["asset_class"] == "basket" for row in bb["rows"])

        r_fac = client.get("/api/quant/factors")
        assert r_fac.status_code == 200, r_fac.text
        bf = r_fac.json()
        assert bf["schema_version"] == "tb.cs_factor_eval/1"
        assert bf["count"] == 8
        assert all(it["verdict"] != "promoted" for it in bf["items"] if it["tier"] == "B")

    # CLI schema lookup
    rc_s = cli.main(["schema", "quant ranks"])
    assert rc_s == 0
    s_out = json.loads(capsys.readouterr().out)
    assert s_out["x-schema-version"] == "tb.cs_ranks/1"


# ---------------------------------------------------------------------------
# 7. Pure Domain Zero-I/O, Zero-`adjclose`, Zero-Global-RNG & `BARE_IF_LIMIT = 0`
# ---------------------------------------------------------------------------


def test_pure_cs_factors_and_style_invariants() -> None:
    cs_path = REPO_ROOT / "backend" / "app" / "domain" / "cs_factors.py"
    source = cs_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(cs_path))
    doc_node = tree.body[0].value if tree.body and isinstance(tree.body[0], ast.Expr) else None
    for node in ast.walk(tree):
        if node is doc_node:
            continue
        elif isinstance(node, ast.Name):
            assert "adjclose" not in node.id.lower()
        elif isinstance(node, ast.Attribute):
            assert "adjclose" not in node.attr.lower()
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            assert "adjclose" not in node.value.lower()
        else:
            pass
    assert "default_rng" not in source
    assert "random." not in source

    forbidden_imports = {"os", "io", "sqlite3", "pathlib", "httpx", "requests", "urllib", "socket"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] not in forbidden_imports
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            assert node.module.split(".")[0] not in forbidden_imports
        else:
            pass

    for path in (
        cs_path,
        REPO_ROOT / "backend" / "app" / "domain" / "factor_screen.py",
        REPO_ROOT / "backend" / "app" / "screens" / "factor_lab.py",
        REPO_ROOT / "backend" / "app" / "cli" / "quant.py",
    ):
        ptree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        bare = [n.lineno for n in ast.walk(ptree) if isinstance(n, ast.If) and len(n.orelse) == 0]
        assert bare == [], f"bare if in {path.name}: lines {bare}"


# ---------------------------------------------------------------------------
# 8. Verifier #239 Regression Tests: Multi-Split, Multi-Class, Expiry, 3y Compounding
# ---------------------------------------------------------------------------


def test_multi_split_share_basis_alignment_and_q4_eps_derivation() -> None:
    """4:1 then 10:1 cumulative 40x splits keep F3/F6 continuous & never subtract EPS_FY-EPS_9M."""
    facts = [
        _fact(
            "NVX",
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            "2019-01-01",
            "2019-03-31",
            100.0,
            unit="shares",
            form="10-Q",
            accn="A-2019Q1",
            filed="2019-05-01",
        ),
        _fact(
            "NVX",
            "EarningsPerShareDiluted",
            "2019-01-01",
            "2019-03-31",
            10.0,
            unit="USD/shares",
            form="10-Q",
            accn="A-2019Q1",
            filed="2019-05-01",
        ),
        _fact(
            "NVX",
            "NetIncomeLoss",
            "2019-01-01",
            "2019-03-31",
            1000.0,
            unit="USD",
            form="10-Q",
            accn="A-2019Q1",
            filed="2019-05-01",
        ),
        _fact(
            "NVX",
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            "2019-04-01",
            "2019-06-30",
            100.0,
            unit="shares",
            form="10-Q",
            accn="A-2019Q2",
            filed="2019-08-01",
        ),
        _fact(
            "NVX",
            "EarningsPerShareDiluted",
            "2019-04-01",
            "2019-06-30",
            10.0,
            unit="USD/shares",
            form="10-Q",
            accn="A-2019Q2",
            filed="2019-08-01",
        ),
        _fact(
            "NVX",
            "NetIncomeLoss",
            "2019-04-01",
            "2019-06-30",
            1000.0,
            unit="USD",
            form="10-Q",
            accn="A-2019Q2",
            filed="2019-08-01",
        ),
        _fact(
            "NVX",
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            "2019-07-01",
            "2019-09-30",
            100.0,
            unit="shares",
            form="10-Q",
            accn="A-2019Q3",
            filed="2019-11-01",
        ),
        _fact(
            "NVX",
            "EarningsPerShareDiluted",
            "2019-07-01",
            "2019-09-30",
            10.0,
            unit="USD/shares",
            form="10-Q",
            accn="A-2019Q3",
            filed="2019-11-01",
        ),
        _fact(
            "NVX",
            "NetIncomeLoss",
            "2019-07-01",
            "2019-09-30",
            1000.0,
            unit="USD",
            form="10-Q",
            accn="A-2019Q3",
            filed="2019-11-01",
        ),
        # 2019 FY 10-K with poisoned FY EPS (999.0) to prove Q4 EPS never uses EPS_FY - EPS_9M.
        _fact(
            "NVX",
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            "2019-01-01",
            "2019-12-31",
            100.0,
            unit="shares",
            form="10-K",
            accn="A-2019FY",
            filed="2020-02-01",
        ),
        _fact(
            "NVX",
            "NetIncomeLoss",
            "2019-01-01",
            "2019-12-31",
            4000.0,
            unit="USD",
            form="10-K",
            accn="A-2019FY",
            filed="2020-02-01",
        ),
        _fact(
            "NVX",
            "EarningsPerShareDiluted",
            "2019-01-01",
            "2019-09-30",
            30.0,
            unit="USD/shares",
            form="10-Q",
            accn="A-2019Q3",
            filed="2019-11-01",
        ),
        _fact(
            "NVX",
            "EarningsPerShareDiluted",
            "2019-01-01",
            "2019-12-31",
            999.0,
            unit="USD/shares",
            form="10-K",
            accn="A-2019FY",
            filed="2020-02-01",
        ),
        # Post 4:1 split restatements filed 2020-08-01 (400M shares, EPS=$2.50).
        _fact(
            "NVX",
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            "2019-04-01",
            "2019-06-30",
            400.0,
            unit="shares",
            form="10-Q",
            accn="A-2020Q2",
            filed="2020-08-01",
        ),
        _fact(
            "NVX",
            "EarningsPerShareDiluted",
            "2019-04-01",
            "2019-06-30",
            2.5,
            unit="USD/shares",
            form="10-Q",
            accn="A-2020Q2",
            filed="2020-08-01",
        ),
        _fact(
            "NVX",
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            "2019-07-01",
            "2019-09-30",
            400.0,
            unit="shares",
            form="10-Q",
            accn="A-2020Q3",
            filed="2020-11-01",
        ),
        _fact(
            "NVX",
            "EarningsPerShareDiluted",
            "2019-07-01",
            "2019-09-30",
            2.5,
            unit="USD/shares",
            form="10-Q",
            accn="A-2020Q3",
            filed="2020-11-01",
        ),
        _fact(
            "NVX",
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            "2020-01-01",
            "2020-03-31",
            400.0,
            unit="shares",
            form="10-Q",
            accn="A-2020Q2",
            filed="2020-08-01",
        ),
        # Post 10:1 split restatements filed 2021-08-01 (4000M shares, EPS=$0.25).
        _fact(
            "NVX",
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            "2019-04-01",
            "2019-06-30",
            4000.0,
            unit="shares",
            form="10-Q",
            accn="A-2021Q2",
            filed="2021-08-01",
        ),
        _fact(
            "NVX",
            "EarningsPerShareDiluted",
            "2019-04-01",
            "2019-06-30",
            0.25,
            unit="USD/shares",
            form="10-Q",
            accn="A-2021Q2",
            filed="2021-08-01",
        ),
        _fact(
            "NVX",
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            "2020-01-01",
            "2020-03-31",
            4000.0,
            unit="shares",
            form="10-Q",
            accn="A-2021Q2",
            filed="2021-08-01",
        ),
    ]
    snap = csf.compute_pit_snapshot(facts, "2020-04-01")
    # 100M * 40 = 4000M shares; Q1+Q2+Q3+Q4_derived = 4 * $0.25 = $1.00 (NOT 999/40!).
    assert snap.shares == pytest.approx(4000.0, rel=1e-4)
    assert snap.eps_ttm == pytest.approx(1.0, rel=1e-4)
    assert snap.shares is not None and snap.eps_ttm is not None
    assert snap.shares * 2.50 == pytest.approx(10_000.0, rel=1e-4)
    assert snap.eps_ttm / 2.50 == pytest.approx(0.40, rel=1e-4)

    # Cross-split shares_4q_ago aligns identically: zero fake dilution!
    snap_post = csf.compute_pit_snapshot(facts, "2020-09-01")
    assert snap_post.shares == pytest.approx(4000.0, rel=1e-4)
    assert snap_post.shares_4q_ago == pytest.approx(4000.0, rel=1e-4)


def test_multiclass_cover_page_rejected_and_falls_back_to_diluted() -> None:
    facts = [
        _fact(
            "MCLS",
            "EntityCommonStockSharesOutstanding",
            "",
            "2020-03-31",
            300.0,
            unit="shares",
            form="10-Q",
            accn="G-2020Q1",
            filed="2020-05-01",
        ),
        _fact(
            "MCLS",
            "EntityCommonStockSharesOutstanding",
            "",
            "2020-03-31",
            50.0,
            unit="shares",
            form="10-Q",
            accn="G-2020Q1",
            filed="2020-05-01",
        ),
        _fact(
            "MCLS",
            "WeightedAverageNumberOfDilutedSharesOutstanding",
            "2020-01-01",
            "2020-03-31",
            350.0,
            unit="shares",
            form="10-Q",
            accn="G-2020Q1",
            filed="2020-05-01",
        ),
    ]
    snap = csf.compute_pit_snapshot(facts, "2020-06-01")
    assert snap.shares == pytest.approx(350.0, rel=1e-6)


def test_sequential_cache_matches_single_date_after_staleness_expiry() -> None:
    dates = ["2020-06-01", "2021-09-01"]
    syms = ["A", "B"]
    sectors = ["XLK", "XLK"]
    prices = np.full((2, 2), 100.0)
    facts = {
        "A": [
            _fact(
                "A", "Revenues", "2019-01-01", "2019-12-31", 1000.0, form="10-K", filed="2020-02-15"
            ),
            _fact(
                "A",
                "GrossProfit",
                "2019-01-01",
                "2019-12-31",
                600.0,
                form="10-K",
                filed="2020-02-15",
            ),
            _fact(
                "A",
                "StockholdersEquity",
                "",
                "2019-12-31",
                1000.0,
                form="10-K",
                filed="2020-02-15",
            ),
        ],
        "B": [
            _fact(
                "B", "Revenues", "2019-01-01", "2019-12-31", 1000.0, form="10-K", filed="2020-02-15"
            ),
            _fact(
                "B",
                "GrossProfit",
                "2019-01-01",
                "2019-12-31",
                200.0,
                form="10-K",
                filed="2020-02-15",
            ),
            _fact(
                "B",
                "StockholdersEquity",
                "",
                "2019-12-31",
                1000.0,
                form="10-K",
                filed="2020-02-15",
            ),
        ],
    }
    m_seq, _ = csf.compute_cs_panel_factors(
        dates, syms, prices, tier="B", sectors=sectors, facts_by_symbol=facts, date_indices=[0, 1]
    )
    m_single, _ = csf.compute_cs_panel_factors(
        dates, syms, prices, tier="B", sectors=sectors, facts_by_symbol=facts, date_indices=[1]
    )
    assert np.all(np.isfinite(m_seq["F4_QUALITY"][1][0]))
    assert np.all(np.isnan(m_seq["F4_QUALITY"][1][1]))
    np.testing.assert_allclose(
        m_seq["F4_QUALITY"][1][1], m_single["F4_QUALITY"][1][0], rtol=0.0, atol=0.0, equal_nan=True
    )


def test_rolling_3y_pos_frac_uses_compounded_return() -> None:
    """Alternating +200% / -80% spreads sum positive (+120%) yet compound negative (-40%)."""
    dates = _biz_dates(date(2014, 1, 2), 1800)
    dates = [d for d in dates if d < verify_core.FINAL_OOS_START]
    t_len = len(dates)
    syms = ["SPY", "L1", "M1", "M2", "H1"]
    sig = np.tile(np.asarray([-2.0, -1.0, 0.0, 1.0, 2.0], dtype=np.float64), (t_len, 1))
    rets = np.zeros((t_len, 5), dtype=np.float64)
    # Every 21-session rebalance window alternates +200% and -80% on top quintile (col 4).
    for reb_i, t_r in enumerate(range(0, t_len - 1, 21)):
        if reb_i % 2 == 0:
            rets[t_r + 1, 4] = 2.0
        else:
            rets[t_r + 1, 4] = -0.80
    ev = csf.evaluate_cs_factor_proto_v1(
        "CMP",
        dates,
        syms,
        sig,
        rets,
        tier="A",
        spy_returns=rets[:, 0],
        rebalance_step=21,
        one_way_cost_bps=0.0,
    )
    assert ev.rolling_3y_pos_frac == 0.0
    assert ev.checks["rolling_3y_ok"] is False
