"""Offline deterministic tests for Valuation Workbench v3.2 Slice B2 backend:
1. Objective `ValuationContext` (`macro_context` REAL10Y + risk regime & per-symbol `sector_context`
   RRG quadrant/RS), strict `?as_of=` anti-lookahead invariance (including mid-week `to_weekly`),
   negative REAL10Y percentile handling, and blocked-word hygiene (zero tailwind/headwind/buy_zone).
2. `filing_since_research` review-due freshness reason from `edgar_submissions` & `financial_facts`
   under live and historical `?as_of=` replay, plus `dossier/1` SHA-256 idempotency lock.
3. Version-derived `v1 -> v2 -> v3` immutable summary on `/api/valuation/dossiers/{sym}/versions`.
4. Extra edge-case coverage from B1 audit `consider` items (sub-penny `multiple_to_price`,
   `share_basis=conflict` fallback guard, `>210d` staleness, `sbc_ttm < 0`, CLI calc exit 1).

100% synthetic symbols & offline SQLite; zero network I/O and zero real holdings.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.cli import main as cli_main
from app.data import store
from app.db import connect
from app.deps import get_now
from app.domain import dossier as d
from app.domain import series_core as ev_domain
from app.domain import share_basis as sb
from app.domain import valuation as v
from app.domain.bars import Bar
from app.main import app
from app.screens import memo
from tests.test_valuation_multiple_history import _weekdays
from tests.test_valuation_screen import _seed_symbol, _synthetic_fundamentals

EXTRA_BANNED_TERMS_ZH = (
    "买点",
    "卖点",
    "加仓",
    "减仓",
    "建仓",
    "清仓",
    "抄底",
    "逃顶",
    "止损",
    "止盈",
    "目标仓位",
)


def _bars(dates: list[str], closes: list[float]) -> list[Bar]:
    return [Bar(day, c, c, c, c, 2_000_000.0) for day, c in zip(dates, closes, strict=True)]


def _collect_strings(obj: object) -> list[str]:
    if isinstance(obj, str):
        return [obj]
    if isinstance(obj, dict):
        out: list[str] = []
        for val in obj.values():
            out.extend(_collect_strings(val))
        return out
    if isinstance(obj, (list, tuple)):
        out = []
        for item in obj:
            out.extend(_collect_strings(item))
        return out
    return []


def _build_quarterly_fundamentals(
    *,
    sector: str = "Technology",
    industry: str = "Consumer Electronics",
    q_count: int = 20,
    start_year: int = 2021,
    shares: float = 1e9,
    rev_q_start: float = 18e9,
    rev_q_end: float = 26e9,
    gm_start: float = 0.44,
    gm_end: float = 0.48,
    net_margins: list[float] | None = None,
    fcf_q: float = 1.25e9,
    ocf_q: float = 2.0e9,
    sbc_q: float = 0.25e9,
    capex_q: float = -1.0e9,
    equity: float = 40e9,
    net_debt: float | None = -5e9,
    cash: float | None = 15e9,
    total_debt: float | None = 10e9,
    eps_fy: tuple[float, float] = (6.0, 7.0),
) -> dict:
    ends = ((3, 31), (6, 30), (9, 30), (12, 31))
    inc = []
    cf = []
    bs = []
    for i in range(q_count):
        yr = start_year + i // 4
        q_i = i % 4
        em, ed = ends[q_i]
        end_dt = date(yr, em, ed)
        if q_i == 0:
            start_dt = date(yr, 1, 1)
        else:
            pm, pd = ends[q_i - 1]
            start_dt = date(yr, pm, pd) + timedelta(days=1)
        filed_dt = end_dt + timedelta(days=25)
        frac = i / max(1, q_count - 1)
        rev = rev_q_start + (rev_q_end - rev_q_start) * frac
        gm = gm_start + (gm_end - gm_start) * frac
        nm = net_margins[i] if net_margins is not None else (0.18 + 0.04 * frac)
        ni = rev * nm
        inc.append(
            {
                "date": end_dt.isoformat(),
                "periodStart": start_dt.isoformat(),
                "filingDate": filed_dt.isoformat(),
                "period": f"Q{q_i + 1}",
                "revenue": rev,
                "grossProfit": rev * gm,
                "ebitda": rev * (max(nm, 0.0) + 0.08),
                "netIncome": ni,
                "epsDiluted": ni / shares,
                "weightedAverageShsOutDil": shares,
                "reportedCurrency": "USD",
            }
        )
        cf.append(
            {
                "date": end_dt.isoformat(),
                "periodStart": start_dt.isoformat(),
                "filingDate": filed_dt.isoformat(),
                "freeCashFlow": fcf_q,
                "operatingCashFlow": ocf_q,
                "stockBasedCompensation": sbc_q,
                "capitalExpenditure": capex_q,
            }
        )
        bs_row: dict[str, object] = {
            "date": end_dt.isoformat(),
            "filingDate": filed_dt.isoformat(),
            "totalStockholdersEquity": equity,
            "netReceivables": rev * 0.12,
        }
        if net_debt is not None:
            bs_row["netDebt"] = net_debt
        if total_debt is not None:
            bs_row["totalDebt"] = total_debt
        if cash is not None:
            bs_row["cashAndShortTermInvestments"] = cash
        bs.append(bs_row)

    last_end = date.fromisoformat(inc[-1]["date"])
    return {
        "income_quarter": inc,
        "cashflow_quarter": cf,
        "balance_quarter": bs,
        "profile": [
            {
                "companyName": "Synthetic B1 Corp",
                "sector": sector,
                "industry": industry,
                "beta": 1.0,
                "currency": "USD",
                "isAdr": False,
                "price": 120.0,
                "marketCap": 120.0 * shares,
            }
        ],
        "estimates": [
            {
                "date": (last_end + timedelta(days=180)).isoformat(),
                "epsAvg": eps_fy[0],
                "revenueAvg": rev_q_end * 4.2,
                "numAnalystsEps": 16,
            },
            {
                "date": (last_end + timedelta(days=545)).isoformat(),
                "epsAvg": eps_fy[1],
                "revenueAvg": rev_q_end * 4.8,
                "numAnalystsEps": 14,
            },
        ],
        "price_target": [{"targetLow": 100.0, "targetMedian": 135.0, "targetHigh": 170.0}],
    }


NOW = datetime(2026, 12, 9, 15, 0, tzinfo=UTC)


def _assert_hygiene(texts: list[str]) -> None:
    banned_zh = (
        *ev_domain.FORBIDDEN_PROMPT_WORDS,
        *d.FORBIDDEN_TEXT_WORDS_ZH,
        *EXTRA_BANNED_TERMS_ZH,
    )
    for txt in texts:
        for word in banned_zh:
            assert word not in txt, f"Banned word {word!r} leaked in {txt!r}"
        for label, pat in (*d.FORBIDDEN_TEXT_REGEXES_EN, *d.FORBIDDEN_REVIEW_NOTE_REGEXES_EN):
            assert not pat.search(txt), f"Banned regex {label!r} leaked in {txt!r}"


def _sample_dossier(
    symbol: str = "STOCK_GROWTH",
    *,
    research_as_of: str = "2026-09-01",
    review_by: str = "2027-02-01",
    method: str = "forward_pe",
    multiples: tuple[float, float, float] = (18.0, 22.0, 26.0),
    driver_value: float = 6.0,
    driver_label: str = "FY1 EPS",
    declared_base: float | None = 132.0,
    title: str = "合成深度研究 v1",
) -> dict:
    bear_m, base_m, bull_m = multiples
    return {
        "schema_version": "dossier/1",
        "symbol": symbol,
        "title": title,
        "source_label": "synthetic-worker",
        "research_as_of": research_as_of,
        "review_by": review_by,
        "business_model": "growth",
        "thesis": {
            "summary": "以合成财务事实检验点时新鲜度与版本演进时间轴",
            "pillars": [
                {
                    "id": "P1",
                    "title": "核心毛利率稳定",
                    "detail": "毛利率维持在 45% 以上区间",
                    "evidence": ["E1"],
                },
                {
                    "id": "P2",
                    "title": "现金流转化稳健",
                    "detail": "经营现金流持续覆盖净利润",
                    "evidence": ["E1"],
                },
            ],
            "variant_perception": "合成对照组基准假设用于测试版本对比",
        },
        "runway": {
            "horizon_months": 12,
            "drivers": [
                {
                    "metric": "gross_margin_pct",
                    "label": "毛利率",
                    "current": 53.8,
                    "target": 56.0,
                    "unit": "%",
                    "by": "2027-09-30",
                    "evidence": ["E1"],
                }
            ],
            "catalysts": [
                {
                    "window_start": "2026-10-01",
                    "window_end": "2026-11-30",
                    "label": "季报披露",
                    "skew": "binary",
                    "links": ["base"],
                    "evidence": ["E1"],
                }
            ],
        },
        "peers": {"basis": "forward_pe", "rows": []},
        "valuation": {
            "method": method,
            "target_horizon": "2027-09-30",
            "capital_structure": "live",
            "pinned": None,
            "scenarios": {
                "bear": {
                    "probability": 0.25,
                    "multiple": bear_m,
                    "driver_value": driver_value,
                    "driver_label": driver_label,
                    "narrative": "悲观情景假设",
                },
                "base": {
                    "probability": 0.50,
                    "multiple": base_m,
                    "driver_value": driver_value,
                    "driver_label": driver_label,
                    "narrative": "基准情景假设",
                    **({"declared_target": declared_base} if declared_base is not None else {}),
                },
                "bull": {
                    "probability": 0.25,
                    "multiple": bull_m,
                    "driver_value": driver_value,
                    "driver_label": driver_label,
                    "narrative": "乐观情景假设",
                },
            },
            "terminal_growth": 3.0,
            "years": 5,
        },
        "triggers": [
            {
                "id": "T1",
                "effect": "invalidate",
                "check": {
                    "kind": "metric",
                    "metric": "gross_margin_ttm_pct",
                    "op": "lt",
                    "value": 30.0,
                },
                "label": "毛利率跌破 30%",
                "review_note": "重新核算长期利润率假设",
            }
        ],
        "evidence": [
            {
                "id": "E1",
                "kind": "filing",
                "title": "合成季度报告",
                "publisher": "SEC",
                "as_of": research_as_of,
                "url": "https://example.invalid/filing",
            }
        ],
        "limitations": ["合成测试样本"],
    }


@pytest.fixture
def db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "valuation_v32_b2.sqlite"
    monkeypatch.setenv("TRADINGBOARD_DB", str(path))
    connect(path).close()
    memo.clear()
    return path


@pytest.fixture
def client(db_path: Path):
    app.dependency_overrides[get_now] = lambda: NOW
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _seed_macro_and_sector_series(
    conn: sqlite3.Connection,
    days: list[str],
    *,
    mutate_after: str | None = None,
) -> None:
    def _val(day: str, base: float) -> float:
        return base * 10.0 if mutate_after is not None and day > mutate_after else base

    # Macro & Risk channel series (SPY, SPX, VIX, MOVE, HYG, IEF, XLK, XLE, US10Y, REAL10Y, HY_OAS)
    series_specs = {
        "SPX": ("index", [4000.0 + 1.2 * i for i in range(len(days))]),
        "SPY": ("etf", [400.0 + 0.12 * i for i in range(len(days))]),
        "XLK": ("etf", [150.0 + 0.10 * i for i in range(len(days))]),
        "XLE": ("etf", [95.0 - 0.015 * i for i in range(len(days))]),
        "VIX": ("index", [14.0] * len(days)),
        "MOVE": ("index", [90.0] * len(days)),
        "HYG": ("etf", [80.0 + 0.01 * i for i in range(len(days))]),
        "IEF": ("etf", [100.0] * len(days)),
        "US10Y": ("rate", [4.2] * len(days)),
    }
    for sym, (kind, vals) in series_specs.items():
        store.upsert_instrument(conn, sym, kind, sym)
        store.upsert_bars(
            conn,
            sym,
            [
                Bar(d_str, _val(d_str, c), _val(d_str, c), _val(d_str, c), _val(d_str, c), 5e6)
                for d_str, c in zip(days, vals, strict=True)
            ],
            "fmp",
            "t",
        )

    # REAL10Y spanning negative (-0.8%) through positive (+2.1%) so negative values are tested!
    real_pts = [
        (d_str, _val(d_str, -0.8 + 2.9 * (i / max(1, len(days) - 1))))
        for i, d_str in enumerate(days)
    ]
    store.upsert_series(conn, "REAL10Y", real_pts, "fred", "t")
    store.upsert_series(
        conn,
        "HY_OAS",
        [(d_str, _val(d_str, 3.1)) for d_str in days],
        "fred",
        "t",
    )
    store.upsert_series(
        conn,
        "VIX3M",
        [(d_str, _val(d_str, 17.5)) for d_str in days],
        "fred",
        "t",
    )


def test_valuation_context_objective_facts_as_of_invariance_and_hygiene(client, db_path, capsys):
    days = _weekdays(date(2023, 1, 2), 620)
    # Pick a mid-week Wednesday cutoff to verify to_weekly() does not leak wall-clock completion!
    wed_candidates = [d_str for d_str in days[450:520] if date.fromisoformat(d_str).weekday() == 2]
    as_of = wed_candidates[0]

    conn = connect(db_path)
    _seed_macro_and_sector_series(conn, days, mutate_after=None)
    f_tech = _synthetic_fundamentals(sector="Technology", industry="Consumer Electronics")
    f_energy = _synthetic_fundamentals(sector="Energy", industry="Oil & Gas Integrated")
    f_unmapped = _synthetic_fundamentals(sector="Unknown Custom", industry="Misc")
    _seed_symbol(
        conn, "STOCK_GROWTH", [100.0 + 0.05 * i for i in range(len(days))], f_tech, dates_slice=days
    )
    _seed_symbol(
        conn, "STOCK_CYCLE", [60.0 + 0.01 * i for i in range(len(days))], f_energy, dates_slice=days
    )
    _seed_symbol(conn, "STOCK_UNMAPPED", [40.0] * len(days), f_unmapped, dates_slice=days)
    conn.commit()
    conn.close()
    memo.clear()

    # 1. Live view validates macro_context & sector_context objective fields.
    resp_live = client.get("/api/screens/valuation")
    assert resp_live.status_code == 200
    body_live = resp_live.json()
    mc = body_live["macro_context"]
    assert mc["real10y_level_pct"] == pytest.approx(2.1, abs=0.05)
    assert mc["real10y_percentile_5y"] == pytest.approx(100.0)
    assert mc["real10y_sample_days"] == len(days)
    assert mc["risk_conclusion_key"] == "calm"
    assert mc["risk_level"] == "normal"
    assert mc["risk_duration_days"] is not None and mc["risk_duration_days"] > 0

    by_live = {r["symbol"]: r for r in body_live["rows"]}
    sc_tech = by_live["STOCK_GROWTH"]["sector_context"]
    assert sc_tech["sector_etf"] == "XLK"
    assert sc_tech["mapping_source"] == "gics_sector"
    assert sc_tech["rrg_quadrant"] in {"领先", "转弱", "落后", "改善"}
    assert sc_tech["rs_ratio"] is not None and sc_tech["rs_momentum"] is not None
    assert sc_tech["rel_1m_pct"] is not None and sc_tech["rel_3m_pct"] is not None

    sc_energy = by_live["STOCK_CYCLE"]["sector_context"]
    assert sc_energy["sector_etf"] == "XLE"
    assert sc_energy["mapping_source"] == "gics_sector"
    assert sc_energy["rel_1m_pct"] is not None and sc_energy["rel_1m_pct"] < 0.0

    sc_unmapped = by_live["STOCK_UNMAPPED"]["sector_context"]
    assert sc_unmapped["sector_etf"] is None
    assert sc_unmapped["rrg_quadrant"] is None

    # 2. Strict `?as_of=` invariance under 10x future mutation across macro + sector + risk!
    resp_pit_clean = client.get("/api/screens/valuation", params={"as_of": as_of})
    assert resp_pit_clean.status_code == 200
    pit_clean = resp_pit_clean.json()
    assert pit_clean["macro_context"]["as_of"] <= as_of
    assert pit_clean["macro_context"]["real10y_as_of"] <= as_of
    assert pit_clean["rows"][0]["sector_context"]["as_of"] <= as_of

    conn = connect(db_path)
    _seed_macro_and_sector_series(conn, days, mutate_after=as_of)
    conn.commit()
    conn.close()
    memo.clear()

    resp_pit_mut = client.get("/api/screens/valuation", params={"as_of": as_of})
    assert resp_pit_mut.status_code == 200
    pit_mut = resp_pit_mut.json()
    assert pit_clean["macro_context"] == pit_mut["macro_context"]
    assert [r["sector_context"] for r in pit_clean["rows"]] == [
        r["sector_context"] for r in pit_mut["rows"]
    ]

    # 3. Blocked-word hygiene across macro_context, sector_context, and CLI markdown!
    _assert_hygiene(_collect_strings(body_live["macro_context"]))
    for row in body_live["rows"]:
        _assert_hygiene(_collect_strings(row["sector_context"]))

    code_md = cli_main(["valuation", "facts", "--db", str(db_path), "--format", "md"], now=NOW)
    out_md, err_md = capsys.readouterr()
    assert (code_md, err_md) == (0, "")
    assert "客观宏观背景" in out_md
    _assert_hygiene([out_md])


def test_filing_since_research_freshness_and_dossier_v1_hash_invariance(client, db_path, capsys):
    days = _weekdays(date(2025, 1, 2), 480)
    last_day = days[-1]

    # 1. Lock canonical_content_dict & content_sha256 invariance for dossier/1!
    raw_dos = _sample_dossier("STOCK_GROWTH", research_as_of="2026-09-01", review_by="2027-02-01")
    norm1, canon1, sha1 = d.validate_dossier(d.parse_content_dict(raw_dos))
    assert "filing_since_research" not in canon1
    assert "delta_log" not in canon1
    # Re-validating yields bit-identical canonical JSON and SHA-256.
    _, canon2, sha2 = d.validate_dossier(norm1)
    assert canon1 == canon2 and sha1 == sha2

    conn = connect(db_path)
    f_growth = _synthetic_fundamentals(sector="Technology", industry="Consumer Electronics")
    _seed_symbol(conn, "STOCK_GROWTH", [120.0] * len(days), f_growth, dates_slice=days)
    conn.commit()
    conn.close()
    memo.clear()

    put1 = client.put("/api/valuation/dossiers/STOCK_GROWTH", json=raw_dos)
    assert put1.status_code == 201
    # Re-PUTting identical dossier/1 payload MUST remain idempotent 200 (never spurious 201!).
    put_idem = client.put("/api/valuation/dossiers/STOCK_GROWTH", json=raw_dos)
    assert put_idem.status_code == 200
    assert put_idem.json()["dossier"]["content_sha256"] == sha1

    # Baseline: no earnings, no SEC filings after research_as_of -> fresh!
    view0 = client.get(
        "/api/valuation/dossiers/STOCK_GROWTH", params={"as_of": "2026-10-01"}
    ).json()
    assert view0["live"]["freshness"]["filing_since_research"] is False
    assert view0["live"]["freshness"]["state"] == "fresh"

    # Non-periodic form (8-K) must NOT trigger filing_since_research.
    conn = connect(db_path)
    store.upsert_edgar_submission(
        conn,
        symbol="STOCK_GROWTH",
        cik="0000000001",
        entity_name="Growth Corp",
        sic="3571",
        sic_description="Tech",
        latest_form="8-K",
        latest_accn="0001-26-000001",
        latest_filed="2026-09-20",
        is_ifrs_20f=False,
        checked_at="2026-09-21T00:00:00Z",
    )
    conn.commit()
    conn.close()
    view_8k = client.get(
        "/api/valuation/dossiers/STOCK_GROWTH", params={"as_of": "2026-10-01"}
    ).json()
    assert view_8k["live"]["freshness"]["filing_since_research"] is False
    assert view_8k["live"]["freshness"]["state"] == "fresh"

    # New 10-Q filed on 2026-10-15:
    # - With as_of=2026-10-01 (< filed): strictly False (zero future leakage!).
    # - With as_of=2026-10-20 (>= filed): True and state='review_due'!
    conn = connect(db_path)
    store.upsert_edgar_submission(
        conn,
        symbol="STOCK_GROWTH",
        cik="0000000001",
        entity_name="Growth Corp",
        sic="3571",
        sic_description="Tech",
        latest_form="10-Q",
        latest_accn="0001-26-000002",
        latest_filed="2026-10-15",
        is_ifrs_20f=False,
        checked_at="2026-10-16T00:00:00Z",
    )
    conn.commit()
    conn.close()

    view_before = client.get(
        "/api/valuation/dossiers/STOCK_GROWTH", params={"as_of": "2026-10-01"}
    ).json()
    assert view_before["live"]["freshness"]["filing_since_research"] is False
    assert view_before["live"]["freshness"]["state"] == "fresh"

    view_after = client.get(
        "/api/valuation/dossiers/STOCK_GROWTH", params={"as_of": "2026-10-20"}
    ).json()
    assert view_after["live"]["freshness"]["filing_since_research"] is True
    assert view_after["live"]["freshness"]["state"] == "review_due"

    list_after = client.get("/api/valuation/dossiers", params={"as_of": "2026-10-20"}).json()
    assert list_after["items"][0]["filing_since_research"] is True
    assert list_after["items"][0]["freshness_state"] == "review_due"

    val_after = client.post(
        "/api/valuation/dossiers/validate",
        params={"as_of": "2026-10-20"},
        json=raw_dos,
    ).json()
    assert val_after["live"]["freshness"]["filing_since_research"] is True
    assert val_after["live"]["freshness"]["state"] == "review_due"

    # Historical `?as_of=` fallback via `financial_facts` after `edgar_submissions` moves ahead!
    from app.domain.edgar_facts import FinancialFact

    conn = connect(db_path)
    store.upsert_financial_facts(
        conn,
        [
            FinancialFact(
                symbol="STOCK_GROWTH",
                cik="0000000001",
                taxonomy="us-gaap",
                concept="Revenues",
                start_date="2026-07-01",
                end_date="2026-09-30",
                value=25e9,
                unit="USD",
                form="10-Q",
                accn="0001-26-000002",
                filed="2026-10-15",
            )
        ],
    )
    store.upsert_edgar_submission(
        conn,
        symbol="STOCK_GROWTH",
        cik="0000000001",
        entity_name="Growth Corp",
        sic="3571",
        sic_description="Tech",
        latest_form="10-K",
        latest_accn="0001-26-000099",
        latest_filed="2026-11-25",
        is_ifrs_20f=False,
        checked_at="2026-11-26T00:00:00Z",
    )
    conn.commit()
    conn.close()
    view_hist = client.get(
        "/api/valuation/dossiers/STOCK_GROWTH", params={"as_of": "2026-10-20"}
    ).json()
    assert view_hist["live"]["freshness"]["filing_since_research"] is True

    # CLI markdown prints 期间10-Q/10-K申报=是
    rc = cli_main(
        [
            "valuation",
            "dossier",
            "get",
            "STOCK_GROWTH",
            "--db",
            str(db_path),
            "--as-of",
            last_day,
            "--format",
            "md",
        ],
        now=NOW,
    )
    out_md, err_md = capsys.readouterr()
    assert (rc, err_md) == (0, "")
    assert "期间10-Q/10-K申报=是" in out_md


def test_version_derived_timeline_summary_across_v1_v2_v3(client, db_path):
    days = _weekdays(date(2025, 1, 2), 450)
    conn = connect(db_path)
    _seed_symbol(
        conn,
        "STOCK_GROWTH",
        [100.0 + 0.05 * i for i in range(len(days))],
        _synthetic_fundamentals(sector="Technology", industry="Consumer Electronics"),
        dates_slice=days,
    )
    conn.commit()
    conn.close()

    v1 = _sample_dossier(
        research_as_of="2026-03-01",
        review_by="2026-08-15",
        method="forward_pe",
        multiples=(18.0, 22.0, 26.0),
        driver_value=6.0,
        declared_base=132.0,
        title="初版估值档案 v1",
    )
    v2 = _sample_dossier(
        research_as_of="2026-06-01",
        review_by="2026-11-15",
        method="forward_pe",
        multiples=(20.0, 25.0, 30.0),
        driver_value=6.5,
        declared_base=162.5,
        title="季报后增量更新 v2",
    )
    v3 = _sample_dossier(
        research_as_of="2026-09-01",
        method="ev_sales",
        multiples=(4.0, 6.0, 8.0),
        driver_value=100e9,
        driver_label="FY1 Revenue",
        declared_base=None,
        title="切换 EV/Sales 视角 v3",
    )
    res1 = client.put("/api/valuation/dossiers/STOCK_GROWTH", json=v1)
    assert res1.status_code == 201, res1.text
    res2 = client.put("/api/valuation/dossiers/STOCK_GROWTH", json=v2)
    assert res2.status_code == 201, res2.text
    res3 = client.put("/api/valuation/dossiers/STOCK_GROWTH", json=v3)
    assert res3.status_code == 201, res3.text

    res = client.get("/api/valuation/dossiers/STOCK_GROWTH/versions")
    assert res.status_code == 200
    versions = res.json()["versions"]
    assert [ver["version"] for ver in versions] == [3, 2, 1]
    by_v = {ver["version"]: ver for ver in versions}
    assert by_v[1]["method"] == "forward_pe"
    assert by_v[1]["base_multiple"] == pytest.approx(22.0)
    assert by_v[1]["base_declared_target"] == pytest.approx(132.0)
    assert by_v[1]["pillar_count"] == 2 and by_v[1]["trigger_count"] == 1
    assert by_v[2]["base_multiple"] == pytest.approx(25.0)
    assert by_v[2]["base_declared_target"] == pytest.approx(162.5)
    assert by_v[3]["method"] == "ev_sales"
    assert by_v[3]["base_multiple"] == pytest.approx(6.0)
    assert by_v[3]["base_declared_target"] is None


def test_b1_audit_consider_edge_cases(tmp_path: Path, capsys):
    # 2. share_basis.status == 'conflict' skips undated profile marketCap/price fallback.
    dates = _weekdays(date(2021, 1, 4), 1260)
    bars = _bars(dates, [100.0 + 0.02 * i for i in range(1260)])
    f_basic = _build_quarterly_fundamentals()
    conflict_basis = sb.ShareBasisReport(
        status="conflict",
        events=(),
        last_share_filed="2025-10-25",
        conflict_notes=("合成冲突测试",),
        conflict_cutoff_filed="2025-10-25",
    )
    res_conf = v.analyze_symbol(
        symbol="STOCK_GROWTH",
        name="Conflict Corp",
        bars=bars,
        fundamentals=f_basic,
        risk_free=4.2,
        as_of=dates[-1],
        share_basis=conflict_basis,
    )
    assert res_conf.shares is None

    # 6. CLI `tb valuation calc` omitting net_debt on ev_sales exits with semantic code 10.
    bad_spec = tmp_path / "missing_nd.json"
    bad_spec.write_text(
        json.dumps(
            {
                "method": "ev_sales",
                "price": 100.0,
                "revenue": 20e9,
                "shares": 1e9,
                "bear": 4.0,
                "base": 6.0,
                "bull": 8.0,
            }
        ),
        encoding="utf-8",
    )
    rc = cli_main(["valuation", "calc", "--spec", str(bad_spec)], now=NOW)
    _, err = capsys.readouterr()
    assert rc == 10
    assert "net_debt" in json.loads(err)["error"]["message"]
